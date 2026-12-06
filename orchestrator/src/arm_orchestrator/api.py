"""HTTP interface for the orchestrator: chat, supervised purchase drafts and a page to use both.

Every recommendation the chat returns is kept in memory under its engine `request_id`, so a draft
can only be created for an option the engine really produced, and only after a human confirms it.
"""

import threading
from collections import OrderedDict
from datetime import date
from typing import Annotated, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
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

PAGE = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ARM - Asistente de reposición</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem; color: #1d2430; }
  header { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; }
  .provider { font-size: .85rem; padding: .2rem .6rem; border-radius: 999px; background: #eef2f7; }
  .provider.erpnext { background: #e3f4e8; color: #14532d; }
  #log { border: 1px solid #ccc; border-radius: 8px; padding: .75rem; min-height: 12rem; }
  .you { color: #045; margin: .5rem 0; font-weight: 600; }
  .arm { margin: .5rem 0 1rem; white-space: pre-wrap; }
  .meta { color: #666; font-size: .8rem; }
  .card { border: 1px solid #d5dbe3; border-radius: 8px; padding: .75rem; margin: .25rem 0 1.25rem; background: #fafbfc; }
  .card h3 { margin: 0 0 .4rem; font-size: 1rem; }
  .facts { font-size: .85rem; color: #333; margin: .2rem 0; }
  .badge { display: inline-block; font-size: .75rem; padding: .1rem .5rem; margin: .2rem .3rem .2rem 0; border-radius: 4px; background: #fff3cd; color: #7a4d00; border: 1px solid #f0d58a; }
  table { width: 100%; border-collapse: collapse; margin-top: .5rem; font-size: .85rem; }
  th, td { text-align: left; padding: .35rem .4rem; border-bottom: 1px solid #e3e7ec; }
  tr.recommended { background: #e8f1ff; font-weight: 600; }
  .note { font-size: .78rem; color: #555; margin-top: .4rem; }
  .draft { font-size: .8rem; }
  .draft a { display: block; margin-top: .2rem; }
  .error { color: #a40000; }
  form { display: flex; gap: .5rem; margin-top: 1rem; }
  input { flex: 1; padding: .5rem; }
</style>
</head>
<body>
<header>
  <h1>ARM</h1>
  <span id="provider" class="provider">ERP: ...</span>
</header>
<p>Pregunta qué hacer con un artículo del inventario.</p>
<div id="log" aria-live="polite"></div>
<form id="form">
  <input id="message" maxlength="1000" autocomplete="off" placeholder="¿Qué hago con el polietileno PE-200?" required>
  <button type="submit">Enviar</button>
</form>
<script>
const log = document.getElementById("log");
const WARNINGS = {
  SHORT_HISTORY: "Historial corto",
  MAX_STOCK_BLOCKS_ORDERS: "El stock máximo bloquea pedidos",
  SERVICE_LEVEL_NOT_ACHIEVABLE: "Nivel de servicio no alcanzable",
};
const METHODS = {flat: "plano", trend: "tendencia", seasonal: "estacional", "trend+seasonal": "tendencia + estacional"};

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}
function add(cls, text, meta) {
  const row = el("div", cls, text);
  if (meta) row.appendChild(el("div", "meta", meta));
  log.appendChild(row);
  return row;
}
function pct(value) { return (value * 100).toFixed(1) + " %"; }
function money(value, currency) { return Number(value).toFixed(2) + " " + currency; }

async function loadProvider() {
  const badge = document.getElementById("provider");
  try {
    const info = await (await fetch("/v1/info")).json();
    badge.textContent = "ERP: " + info.erp_provider;
    draftsEnabled = Boolean(info.drafts_enabled);
    if (info.erp_provider === "ERPNext") badge.classList.add("erpnext");
  } catch (error) {
    badge.textContent = "ERP: desconocido";
  }
}

async function createDraft(rec, option, cell, button) {
  const action = option.action;
  const question = "¿Confirmas crear un borrador de Solicitud de Material en ERPNext por "
    + action.order_qty + " " + rec.uom + " de " + rec.item_name + " para el " + action.order_date
    + "? Quedará en borrador para revisión humana; no se envía ninguna compra.";
  if (!window.confirm(question)) return;
  button.disabled = true;
  button.textContent = "Creando...";
  try {
    const response = await fetch("/v1/drafts", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({request_id: rec.request_id, option_id: option.option_id, confirmed: true}),
    });
    const body = await response.json();
    if (!response.ok) {
      button.disabled = false;
      button.textContent = "Crear borrador en ERPNext";
      cell.appendChild(el("div", "error", (body && body.detail) || "No pude crear el borrador."));
      return;
    }
    button.textContent = body.created ? "Borrador creado" : "Borrador ya existía";
    for (const other of cell.closest("table").querySelectorAll("button")) other.disabled = true;
    const link = el("a", null, "Abrir " + body.material_request + " en ERPNext");
    link.href = body.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    cell.appendChild(link);
  } catch (error) {
    button.disabled = false;
    button.textContent = "Crear borrador en ERPNext";
    cell.appendChild(el("div", "error", "No pude conectar con el servicio."));
  }
}

function renderCard(item, rec) {
  const card = el("div", "card");
  card.appendChild(el("h3", null, item.item_name + " (" + item.item_id + ")"));
  const a = rec.assumptions || {};
  card.appendChild(el("div", "facts", "Unidad: " + rec.uom + " · Moneda: " + rec.currency
    + " · Motor v" + rec.engine_version));
  card.appendChild(el("div", "facts", "Horizonte: " + a.horizon_weeks + " semanas · Pronóstico: "
    + (METHODS[a.forecast_method] || a.forecast_method || "n/d") + " · Demanda semanal media: "
    + a.forecast_weekly_demand_mean + " " + rec.uom + " (p10 " + a.forecast_weekly_demand_p10
    + ", p90 " + a.forecast_weekly_demand_p90 + ") · Historial: " + a.history_weeks
    + " semanas · Entrega media: " + a.lead_time_days_mean + " días"));
  for (const code of rec.warnings || []) {
    card.appendChild(el("span", "badge", (WARNINGS[code] || code) + " (" + code + ")"));
  }
  const table = el("table");
  const head = el("tr");
  for (const title of ["Opción", "Acción", "Cantidad", "Fecha", "Prob. sin quiebre", "Costo operativo esperado", ""]) {
    head.appendChild(el("th", null, title));
  }
  table.appendChild(head);
  const options = [...rec.options].sort((x, y) => x.rank - y.rank);
  for (const option of options) {
    const isOrder = option.action.type === "order";
    const row = el("tr", option.option_id === rec.recommended_option_id ? "recommended" : null);
    row.appendChild(el("td", null, option.option_id + (option.option_id === rec.recommended_option_id ? " (recomendada)" : "")));
    row.appendChild(el("td", null, isOrder ? "Pedir" : "No pedir"));
    row.appendChild(el("td", null, isOrder ? option.action.order_qty + " " + rec.uom : "-"));
    row.appendChild(el("td", null, isOrder ? option.action.order_date : "-"));
    row.appendChild(el("td", null, pct(option.metrics.probability_no_stockout)));
    row.appendChild(el("td", null, money(option.metrics.expected_total_cost, rec.currency)));
    const cell = el("td", "draft");
    if (isOrder && rec.drafts_enabled) {
      const button = el("button", null, "Crear borrador en ERPNext");
      button.type = "button";
      button.addEventListener("click", () => createDraft({...rec, item_name: item.item_name}, option, cell, button));
      cell.appendChild(button);
    }
    row.appendChild(cell);
    table.appendChild(row);
  }
  card.appendChild(table);
  card.appendChild(el("div", "note", "El costo operativo esperado incluye emisión del pedido, mantenimiento "
    + "de inventario y faltantes; excluye el costo de compra de la mercadería."));
  log.appendChild(card);
}

let draftsEnabled = false;
loadProvider();

document.getElementById("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = document.getElementById("message");
  const message = input.value.trim();
  if (!message) return;
  add("you", message);
  input.value = "";
  try {
    const response = await fetch("/v1/chat", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({message}),
    });
    const body = await response.json();
    if (!response.ok) { add("arm", "No pude procesar el mensaje."); return; }
    const meta = [body.kind, body.used_fallback ? "respuesta de plantilla" : null].filter(Boolean).join(" · ");
    add("arm", body.text, meta);
    if (body.recommendation && body.item) {
      renderCard(body.item, {...body.recommendation, drafts_enabled: draftsEnabled});
    }
  } catch (error) {
    add("arm", "No pude conectar con el servicio.");
  }
});
</script>
</body>
</html>
"""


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
        return PAGE

    return app
