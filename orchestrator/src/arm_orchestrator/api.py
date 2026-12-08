"""HTTP interface for the orchestrator: chat, supervised purchase drafts and a page to use both.

Every recommendation the chat returns is kept in memory under its engine `request_id`, so a draft
can only be created for an option the engine really produced, and only after a human confirms it.
"""

import threading
from collections import OrderedDict
from datetime import date
from pathlib import Path
from typing import Annotated, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool, StringConstraints

from .erp import ERPDataError, ERPUnavailableError
from .flow import Orchestrator, Reply

MAX_SNAPSHOTS = 1000
RECOMMENDATION_KEYS = (
    "request_id",
    "engine_version",
    "currency",
    "recommended_option_id",
    "options",
    "assumptions",
    "warnings",
)

STATIC_DIR = Path(__file__).parent / "static"


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class DraftRequest(BaseModel):
    request_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    option_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    confirmed: StrictBool = False


def recommendation_view(reply: Reply) -> dict | None:
    """The engine options the page needs; None for anything that is not a recommendation."""
    if reply.kind != "recommendation" or not reply.detail:
        return None
    response = reply.detail["engine_response"]
    view = {key: response[key] for key in RECOMMENDATION_KEYS}
    view["uom"] = reply.detail["engine_request"]["item"]["uom"]
    return view


def create_app(get_orchestrator: Callable[[], Orchestrator], erp_provider: str = "Fixture") -> FastAPI:
    """`get_orchestrator` is called on the first chat request, so importing or health-checking the
    service never needs the LLM or the engine to be reachable."""
    app = FastAPI(title="ARM Orchestrator")
    lock = threading.Lock()
    cache: dict[str, Orchestrator] = {}
    snapshots: OrderedDict[str, dict] = OrderedDict()
    drafts_enabled = erp_provider == "ERPNext"

    def orchestrator() -> Orchestrator:
        with lock:
            if "value" not in cache:
                cache["value"] = get_orchestrator()
            return cache["value"]

    def remember(reply: Reply, view: dict) -> None:
        snapshot = {
            "request_id": view["request_id"],
            "item": reply.detail["item"],
            "uom": view["uom"],
            "currency": view["currency"],
            "engine_version": view["engine_version"],
            "options": {option["option_id"]: option for option in view["options"]},
            "assumptions": view["assumptions"],
            "warnings": view["warnings"],
            "engine_request": reply.detail["engine_request"],
            "engine_response": reply.detail["engine_response"],
        }
        with lock:
            snapshots[view["request_id"]] = snapshot
            while len(snapshots) > MAX_SNAPSHOTS:
                snapshots.popitem(last=False)

    @app.get("/v1/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/v1/info")
    def info() -> dict:
        return {"erp_provider": erp_provider, "drafts_enabled": drafts_enabled}

    @app.post("/v1/chat")
    def chat(body: ChatRequest) -> dict:
        reply = orchestrator().handle(body.message)
        item = reply.detail.get("item") if reply.detail else None
        view = recommendation_view(reply)
        if view is not None:
            remember(reply, view)
        return {
            "kind": reply.kind,
            "text": reply.text,
            "used_fallback": reply.used_fallback,
            "item": item,
            "recommendation": view,
        }

    @app.post("/v1/drafts")
    def drafts(body: DraftRequest) -> dict:
        if body.confirmed is not True:
            raise HTTPException(400, "Se requiere confirmación humana explícita (confirmed: true).")
        with lock:
            snapshot = snapshots.get(body.request_id)
        if snapshot is None:
            raise HTTPException(404, "La recomendación no existe o expiró; vuelve a consultar el artículo.")
        option = snapshot["options"].get(body.option_id)
        if option is None:
            raise HTTPException(404, "La opción no pertenece a esa recomendación.")
        action = option["action"]
        if action.get("type") != "order":
            raise HTTPException(400, "La opción «no pedir» no genera ningún borrador.")
        erp = orchestrator().erp
        if not drafts_enabled or not hasattr(erp, "create_purchase_draft"):
            raise HTTPException(501, "El ERP activo no admite borradores; usa ARM_ERP_PROVIDER=erpnext.")
        item = snapshot["item"]
        try:
            draft = erp.create_purchase_draft(
                request_id=snapshot["request_id"],
                item_code=item["item_id"],
                qty=action["order_qty"],
                schedule_date=date.fromisoformat(action["order_date"]),
            )
            erp.log_recommendation(
                request_id=snapshot["request_id"],
                item_code=item["item_id"],
                item_name=item["item_name"],
                option=option,
                currency=snapshot["currency"],
                engine_version=snapshot["engine_version"],
                material_request=draft["name"],
                raw_payload={
                    "engine_request": snapshot["engine_request"],
                    "engine_response": snapshot["engine_response"],
                    "selected_option_id": body.option_id,
                },
            )
        except ERPDataError as error:
            raise HTTPException(422, f"Datos insuficientes en el ERP: {error}") from error
        except ERPUnavailableError as error:
            raise HTTPException(502, "No pude crear el borrador en el ERP en este momento.") from error
        return {
            "request_id": snapshot["request_id"],
            "option_id": body.option_id,
            "material_request": draft["name"],
            "url": draft["url"],
            "created": draft["created"],
        }

    @app.get("/", response_class=HTMLResponse)
    def page() -> str:
        return (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app
