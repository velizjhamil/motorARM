import json
from datetime import date
from urllib.parse import unquote

import httpx
import jsonschema
import pytest

from arm_orchestrator.bootstrap import make_erp
from arm_orchestrator.catalog import CatalogItem
from arm_orchestrator.erp import ERPDataError, ERPUnavailableError, FixtureERP
from arm_orchestrator.erpnext import ERPNextERP, load_dotenv
from arm_orchestrator.flow import Orchestrator, build_engine_request
from arm_orchestrator.guard import looks_spanish
from arm_orchestrator.llm import LLMResponse
from fakes import CONTRACT, EXAMPLE_RESPONSE, FakeEngine, FakeLLM, tool_call

AS_OF = date(2026, 11, 26)  # Thursday; its week starts 2026-11-23, last full week 2026-11-16

ITEM = {
    "name": "PE-200",
    "item_name": "Polietileno PE-200",
    "stock_uom": "Kg",
    "valuation_rate": 10.5,
    "arm_holding_cost_per_week": 0.21,
    "arm_stockout_cost_per_unit": 15.75,
    "arm_ordering_cost": 25.0,
    "arm_min_order_qty": 10,
    "arm_order_multiple": 10,
    "arm_max_budget": 0,
    "arm_max_stock": None,
    "arm_min_service_level": 0.95,
}


def default_data():
    return {
        "Item": [{"name": "PE-200", "item_name": "Polietileno PE-200"}],
        "Item/PE-200": ITEM,
        "Company": [{"name": "Demo", "default_currency": "USD"}],
        "Bin": [{"actual_qty": 100, "reserved_qty": 5}, {"actual_qty": 20, "reserved_qty": 0}],
        "Purchase Order": [
            {"item_qty": 100, "item_received_qty": 40, "item_schedule_date": "2026-12-03"},
            {"item_qty": 50, "item_received_qty": 50, "item_schedule_date": "2026-12-01"},
        ],
        "PO dates": [
            {"name": "PO-1", "transaction_date": "2026-10-01"},
            {"name": "PO-2", "transaction_date": "2026-10-20"},
        ],
        "Purchase Receipt": [
            {"posting_date": "2026-10-07", "purchase_order": "PO-1"},
            {"posting_date": "2026-10-27", "purchase_order": "PO-2"},
        ],
        "Stock Ledger Entry": [
            {"posting_date": "2026-10-28", "actual_qty": -30},  # week 2026-10-26
            {"posting_date": "2026-10-29", "actual_qty": -12},  # same week
            {"posting_date": "2026-11-18", "actual_qty": -8},  # week 2026-11-16
        ],
    }


def make_client(data, seen=None, fail_with=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if fail_with is not None:
            return httpx.Response(fail_with, json={"exc": "boom"})
        path = unquote(request.url.path).removeprefix("/api/resource/")
        if path == "Purchase Order" and "transaction_date" in request.url.params.get("fields", ""):
            path = "PO dates"
        if path not in data:
            return httpx.Response(404, json={"exc_type": "DoesNotExistError"})
        return httpx.Response(200, json={"data": data[path]})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://erp.test")


def test_happy_path_maps_erpnext_data_to_the_engine_contract():
    state = ERPNextERP(make_client(default_data())).get_item_state("PE-200", AS_OF)

    assert state.uom == "Kg"
    assert state.currency == "USD"
    assert (state.on_hand, state.reserved) == (120, 5)
    assert state.on_order == [{"qty": 60, "expected_date": "2026-12-03"}]
    assert state.lead_time_days_samples == [6.0, 7.0]
    assert state.costs == {
        "unit_cost": 10.5,
        "holding_cost_per_unit_per_week": 0.21,
        "stockout_cost_per_unit": 15.75,
        "ordering_cost_per_order": 25.0,
    }
    # empty / zero optional constraints are omitted
    assert state.constraints == {"min_order_qty": 10, "order_multiple": 10, "min_service_level": 0.95}

    request = build_engine_request(CatalogItem("PE-200", "Polietileno PE-200"), state, AS_OF)
    schema = {"$ref": "#/components/schemas/ReplenishmentRequest", "components": CONTRACT["components"]}
    jsonschema.validate(request, schema)


def test_weeks_without_movement_are_filled_with_zero_up_to_last_week():
    state = ERPNextERP(make_client(default_data())).get_item_state("PE-200", AS_OF)
    assert state.weekly_demand == [
        {"week_start": "2026-10-26", "qty": 42.0},
        {"week_start": "2026-11-02", "qty": 0.0},
        {"week_start": "2026-11-09", "qty": 0.0},
        {"week_start": "2026-11-16", "qty": 8.0},
    ]


def test_stock_ledger_query_excludes_cancelled_and_current_week():
    seen = []
    ERPNextERP(make_client(default_data(), seen)).get_item_state("PE-200", AS_OF)
    sle = next(r for r in seen if "Stock Ledger Entry" in unquote(r.url.path))
    filters = json.loads(sle.url.params["filters"])
    assert ["is_cancelled", "=", 0] in filters
    assert ["actual_qty", "<", 0] in filters
    assert ["posting_date", "<", "2026-11-23"] in filters


def test_list_items_returns_active_stock_items():
    seen = []
    items = ERPNextERP(make_client(default_data(), seen)).list_items()
    assert items == [CatalogItem("PE-200", "Polietileno PE-200")]
    filters = json.loads(seen[0].url.params["filters"])
    assert ["disabled", "=", 0] in filters and ["is_stock_item", "=", 1] in filters


def test_missing_cost_raises_data_error():
    data = default_data()
    data["Item/PE-200"] = {**ITEM, "arm_stockout_cost_per_unit": None}
    with pytest.raises(ERPDataError, match="stockout_cost_per_unit"):
        ERPNextERP(make_client(data)).get_item_state("PE-200", AS_OF)


def test_no_lead_time_samples_raises_data_error():
    data = default_data()
    data["Purchase Receipt"] = []
    with pytest.raises(ERPDataError, match="lead time"):
        ERPNextERP(make_client(data)).get_item_state("PE-200", AS_OF)


def test_http_error_raises_unavailable():
    with pytest.raises(ERPUnavailableError):
        ERPNextERP(make_client({}, fail_with=500)).list_items()


def test_connection_error_raises_unavailable():
    def handler(request):
        raise httpx.ConnectError("refused")

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://erp.test")
    with pytest.raises(ERPUnavailableError):
        ERPNextERP(client).get_item_state("PE-200", AS_OF)


def test_configured_company_currency_is_used():
    data = default_data()
    data["Company/Mi Empresa"] = {"name": "Mi Empresa", "default_currency": "PEN"}
    state = ERPNextERP(make_client(data), company="Mi Empresa").get_item_state("PE-200", AS_OF)
    assert state.currency == "PEN"


def test_from_env_sends_the_token_header(monkeypatch):
    monkeypatch.setenv("ERPNEXT_URL", "http://erp.test/")
    monkeypatch.setenv("ERPNEXT_API_KEY", "k")
    monkeypatch.setenv("ERPNEXT_API_SECRET", "s")
    erp = ERPNextERP.from_env()
    assert erp.client.headers["authorization"] == "token k:s"


def test_dotenv_is_optional_and_does_not_override(tmp_path, monkeypatch):
    load_dotenv(tmp_path / "missing.env")  # no error
    env = tmp_path / ".env"
    env.write_text("# comment\nARM_TEST_A=from_file\nARM_TEST_B='quoted'\n", encoding="utf-8")
    monkeypatch.setenv("ARM_TEST_A", "real")
    monkeypatch.delenv("ARM_TEST_B", raising=False)
    load_dotenv(env)
    import os

    assert os.environ["ARM_TEST_A"] == "real"
    assert os.environ["ARM_TEST_B"] == "quoted"
    monkeypatch.delenv("ARM_TEST_B")


def test_provider_selector_defaults_to_fixture(monkeypatch):
    monkeypatch.delenv("ARM_ERP_PROVIDER", raising=False)
    assert isinstance(make_erp(), FixtureERP)
    monkeypatch.setenv("ARM_ERP_PROVIDER", "nope")
    with pytest.raises(ValueError):
        make_erp()


# --- flow handling -------------------------------------------------------------


class BrokenERP(FixtureERP):
    def __init__(self, error):
        self.error = error

    def get_item_state(self, item_id, as_of):
        raise self.error


def run(erp):
    llm = FakeLLM(tool_call("Polietileno PE-200"))
    engine = FakeEngine(200, EXAMPLE_RESPONSE)
    reply = Orchestrator(llm=llm, erp=erp, engine=engine, today=lambda: AS_OF).handle("¿PE-200?")
    return reply, engine


def test_flow_reports_missing_erp_data_without_calling_the_engine():
    reply, engine = run(BrokenERP(ERPDataError("item PE-200 is missing costs: unit_cost")))
    assert reply.kind == "erp_data_error"
    assert "Polietileno PE-200" in reply.text
    assert engine.requests == []


def test_flow_reports_unreachable_erp():
    reply, engine = run(BrokenERP(ERPUnavailableError("down")))
    assert reply.kind == "erp_unavailable"
    assert engine.requests == []


# --- language check ---------------------------------------------------------------


def test_language_check():
    assert looks_spanish("Te recomiendo pedir 350 unidades el 3 de diciembre.")
    assert not looks_spanish("I recommend you order 350 units on December 3, with a 92% probability.")


def test_an_english_narration_falls_back_to_the_spanish_template():
    english = LLMResponse(text="I recommend you order 350 units. The probability of no stockout is 92%.")
    llm = FakeLLM(tool_call("Polietileno PE-200"), english, english)
    engine = FakeEngine(200, EXAMPLE_RESPONSE)
    reply = Orchestrator(llm=llm, erp=FixtureERP(), engine=engine, today=lambda: AS_OF).handle("¿PE-200?")
    assert reply.kind == "recommendation"
    assert reply.used_fallback is True
    assert reply.text.startswith("Para Polietileno PE-200, recomiendo")


# --- supervised drafts and audit ---------------------------------------------


def write_client(existing_mr=(), existing_log=(), posted=None):
    """Mock ERPNext for the write path; records every POST body in `posted`."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        if request.method == "POST":
            body = json.loads(request.content)
            posted.append((path, body))
            name = "MAT-MR-2026-00001" if "Material Request" in path else "log-1"
            return httpx.Response(200, json={"data": {**body, "name": name, "docstatus": 0}})
        if path == "/api/method/frappe.auth.get_logged_user":
            return httpx.Response(200, json={"message": "Administrator"})
        resource = path.removeprefix("/api/resource/")
        data = {
            "Material Request": [{"name": n} for n in existing_mr],
            "ARM Recommendation Log": [{"name": n} for n in existing_log],
            "Company": [{"name": "Demo"}],
            "Stock Settings/Stock Settings": {"default_warehouse": "Stores - D"},
            "Warehouse": [{"name": "Transit - D", "warehouse_type": "Transit"}, {"name": "Stores - D"}],
        }
        if resource not in data:
            return httpx.Response(404, json={})
        return httpx.Response(200, json={"data": data[resource]})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://erp.test")


def test_create_purchase_draft_posts_an_unsubmitted_material_request():
    posted = []
    erp = ERPNextERP(write_client(posted=posted))
    result = erp.create_purchase_draft(
        request_id="r-1", item_code="PE-200", qty=350, schedule_date=date(2026, 12, 3), today=date(2026, 11, 28)
    )
    assert result == {
        "name": "MAT-MR-2026-00001",
        "url": "http://erp.test/app/material-request/MAT-MR-2026-00001",
        "created": True,
    }
    [(path, body)] = posted
    assert path == "/api/resource/Material Request"
    assert body["material_request_type"] == "Purchase"
    assert body["docstatus"] == 0
    assert body["arm_request_id"] == "r-1"
    assert body["items"] == [
        {"item_code": "PE-200", "qty": 350, "schedule_date": "2026-12-03", "warehouse": "Stores - D"}
    ]


def test_create_purchase_draft_never_schedules_in_the_past():
    posted = []
    ERPNextERP(write_client(posted=posted)).create_purchase_draft(
        request_id="r-1", item_code="PE-200", qty=10, schedule_date=date(2026, 11, 1), today=date(2026, 11, 28)
    )
    assert posted[0][1]["schedule_date"] == "2026-11-28"


def test_create_purchase_draft_is_idempotent_by_request_id():
    posted = []
    erp = ERPNextERP(write_client(existing_mr=["MAT-MR-OLD"], posted=posted))
    result = erp.create_purchase_draft(request_id="r-1", item_code="PE-200", qty=350, schedule_date=date(2026, 12, 3))
    assert result == {"name": "MAT-MR-OLD", "url": "http://erp.test/app/material-request/MAT-MR-OLD", "created": False}
    assert posted == []


def test_log_recommendation_writes_the_audit_row_with_the_logged_user():
    posted = []
    option = {
        "option_id": "opt-1",
        "action": {"type": "order", "order_qty": 350, "order_date": "2026-12-03"},
        "metrics": {"probability_no_stockout": 0.92, "expected_total_cost": 4100, "probability_overstock": 0.08},
    }
    ERPNextERP(write_client(posted=posted)).log_recommendation(
        request_id="r-1", item_code="PE-200", item_name="Polietileno PE-200", option=option, currency="USD",
        engine_version="1.0.0", material_request="MAT-MR-2026-00001", raw_payload={"a": 1},
    )
    [(path, body)] = posted
    assert path == "/api/resource/ARM Recommendation Log"
    assert body["approved_by"] == "Administrator"
    assert (body["recommended_qty"], body["recommended_date"]) == (350, "2026-12-03")
    assert (body["expected_cost"], body["probability_no_stockout"]) == (4100, 0.92)
    assert body["material_request"] == "MAT-MR-2026-00001"
    assert json.loads(body["raw_payload"]) == {"a": 1}


def test_log_recommendation_is_idempotent_by_request_id():
    posted = []
    result = ERPNextERP(write_client(existing_log=["log-old"], posted=posted)).log_recommendation(
        request_id="r-1", item_code="PE-200", item_name="x", option={}, currency="USD",
        engine_version="1.0.0", material_request="M", raw_payload={},
    )
    assert result == {"name": "log-old", "created": False}
    assert posted == []
