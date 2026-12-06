"""The text circuit: interpret -> resolve item -> read ERP -> engine -> narrate."""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Callable

from .catalog import CatalogItem, resolve_item
from .engine_client import EngineClient
from .erp import ERPClient, ERPDataError, ERPUnavailableError, ItemState
from .llm import LLMClient
from .narrate import narrate

TOOL_NAME = "request_replenishment_advice"
TOOL_SPEC = {
    "toolSpec": {
        "name": TOOL_NAME,
        "description": (
            "Get a replenishment recommendation for one inventory item: whether to order, "
            "how much and when."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "item_query": {
                        "type": "string",
                        "description": "The item exactly as the user named it (name or code).",
                    }
                },
                "required": ["item_query"],
            }
        },
    }
}
INTERPRET_SYSTEM = (
    "You are the intake step of an inventory assistant. When the user asks what to do about an "
    "item, whether to reorder it or how much to order, call the tool with the item exactly as "
    "the user named it, without inventing details. For anything else, answer in one short sentence."
)

OUT_OF_SCOPE = "Por ahora solo puedo ayudarte con recomendaciones de reposición de inventario."
ASK_ITEM = "¿De qué artículo quieres saber?"
LLM_DOWN = "No puedo interpretar tu consulta en este momento. Inténtalo de nuevo en unos minutos."
ENGINE_DOWN ="El motor de decisiones no responde en este momento. Inténtalo de nuevo en unos minutos."
ERP_DOWN = "No puedo consultar el ERP en este momento. Inténtalo de nuevo en unos minutos."
ERP_DATA = (
    "Faltan datos en el ERP para recomendar un pedido de {item} "
    "(costos configurados o recepciones de compra con tiempo de entrega)."
)
_ENGINE_ERRORS = {
    "INSUFFICIENT_HISTORY": "No hay suficiente historial de ventas de {item} para recomendar un pedido.",
    "INFEASIBLE_CONSTRAINTS": "Las restricciones configuradas para {item} no permiten ningún pedido posible.",
}
_ENGINE_ERROR_DEFAULT = "No pude evaluar las opciones para {item} en este momento."


@dataclass(frozen=True)
class Reply:
    kind: str
    text: str
    used_fallback: bool = False
    detail: dict | None = None


def build_engine_request(item: CatalogItem, state: ItemState, as_of: date) -> dict:
    return {
        "request_id": str(uuid.uuid4()),
        "as_of": as_of.isoformat(),
        "currency": state.currency,
        "item": {"item_id": item.item_id, "uom": state.uom},
        "current_state": {
            "on_hand": state.on_hand,
            "reserved": state.reserved,
            "on_order": state.on_order,
        },
        "history": {
            "weekly_demand": state.weekly_demand,
            "lead_time_days_samples": state.lead_time_days_samples,
        },
        "costs": state.costs,
        "constraints": state.constraints,
    }


class Orchestrator:
    def __init__(
        self,
        *,
        llm: LLMClient,
        erp: ERPClient,
        engine: EngineClient,
        today: Callable[[], date] = date.today,
    ):
        self.llm = llm
        self.erp = erp
        self.engine = engine
        self.today = today

    def handle(self, user_text: str) -> Reply:
        try:
            interpretation = self.llm.converse(
                system=INTERPRET_SYSTEM, user=user_text, tools=[TOOL_SPEC], max_tokens=300
            )
        except Exception:
            return Reply("llm_unavailable", LLM_DOWN)
        call = next((c for c in interpretation.tool_calls if c.name == TOOL_NAME), None)
        if call is None:
            return Reply("out_of_scope", OUT_OF_SCOPE)

        query = str(call.input.get("item_query", "")).strip()
        if not query:
            return Reply("clarification", ASK_ITEM)

        try:
            catalog = self.erp.list_items()
        except ERPUnavailableError:
            return Reply("erp_unavailable", ERP_DOWN)
        resolution = resolve_item(query, catalog)
        if resolution.status == "not_found":
            return Reply(
                "not_found",
                f"No encontré ningún artículo parecido a «{query}». ¿Puedes repetir el nombre o el código?",
            )
        if resolution.status == "ambiguous":
            if len(resolution.candidates) == 1:
                return Reply("clarification", f"¿Te refieres a {resolution.item.item_name}?")
            names = ", ".join(item.item_name for item in resolution.candidates)
            return Reply("clarification", f"Encontré varios artículos parecidos: {names}. ¿Cuál de ellos?")

        item = resolution.item
        try:
            state = self.erp.get_item_state(item.item_id, self.today())
        except ERPUnavailableError:
            return Reply("erp_unavailable", ERP_DOWN)
        except ERPDataError as error:
            return Reply(
                "erp_data_error", ERP_DATA.format(item=item.item_name), detail={"erp_error": str(error)}
            )
        request = build_engine_request(item, state, self.today())
        try:
            status, body = self.engine.evaluate_replenishment(request)
        except Exception:
            return Reply("engine_unavailable", ENGINE_DOWN)
        if status != 200:
            code = body.get("error", {}).get("code", "")
            text = _ENGINE_ERRORS.get(code, _ENGINE_ERROR_DEFAULT).format(item=item.item_name)
            return Reply("engine_error", text, detail={"engine_status": status, "engine_body": body})

        narration = narrate(self.llm, item_name=item.item_name, uom=state.uom, response=body)
        return Reply(
            "recommendation",
            narration.text,
            used_fallback=narration.used_fallback,
            detail={
                "item": {"item_id": item.item_id, "item_name": item.item_name},
                "engine_request": request,
                "engine_response": body,
            },
        )
