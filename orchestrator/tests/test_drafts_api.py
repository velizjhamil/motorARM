"""POST /v1/chat recommendation payload and POST /v1/drafts (supervised drafts + audit)."""

from datetime import date

from fastapi.testclient import TestClient

from arm_orchestrator.api import create_app
from arm_orchestrator.erp import ERPUnavailableError, FixtureERP
from arm_orchestrator.flow import Orchestrator
from arm_orchestrator.llm import LLMResponse
from fakes import EXAMPLE_RESPONSE, FakeEngine, FakeLLM, tool_call

GOOD = LLMResponse(
    text="Te recomiendo pedir 350 unidades el 3 de diciembre. "
    "Probabilidad de no quedarte sin stock: 92%. Costo esperado: 4.100 USD."
)
RID = EXAMPLE_RESPONSE["request_id"]


class RecordingERP(FixtureERP):
    """FixtureERP data plus in-memory draft / audit writes that mimic ERPNextERP."""

    def __init__(self, fail=False):
        self.drafts: dict[str, dict] = {}
        self.logs: dict[str, dict] = {}
        self.fail = fail

    def create_purchase_draft(self, *, request_id, item_code, qty, schedule_date):
        if self.fail:
            raise ERPUnavailableError("down")
        if request_id in self.drafts:
            return {**self.drafts[request_id], "created": False}
        name = f"MAT-MR-{len(self.drafts) + 1:04d}"
        self.drafts[request_id] = {
            "name": name,
            "url": f"http://erp.test/app/material-request/{name}",
            "item_code": item_code,
            "qty": qty,
            "schedule_date": schedule_date,
            "docstatus": 0,
        }
        return {**self.drafts[request_id], "created": True}

    def log_recommendation(self, **row):
        self.logs.setdefault(row["request_id"], {**row, "approved_by": "Administrator"})


def setup(provider="ERPNext", erp=None, chats=1):
    erp = erp or RecordingERP()
    script = []
    for _ in range(chats):
        script += [tool_call("Polietileno PE-200"), GOOD]
    orchestrator = Orchestrator(
        llm=FakeLLM(*script),
        erp=erp,
        engine=FakeEngine(200, EXAMPLE_RESPONSE),
        today=lambda: date(2026, 11, 28),
    )
    client = TestClient(create_app(lambda: orchestrator, erp_provider=provider))
    return client, erp


def chat(client):
    return client.post("/v1/chat", json={"message": "¿Qué hago con el PE-200?"}).json()


def draft(client, option_id="opt-1", confirmed=True, request_id=RID):
    return client.post(
        "/v1/drafts", json={"request_id": request_id, "option_id": option_id, "confirmed": confirmed}
    )


def test_chat_adds_the_recommendation_without_touching_existing_fields():
    client, _ = setup()
    body = chat(client)
    assert body["kind"] == "recommendation"
    assert body["text"] == GOOD.text
    assert body["item"] == {"item_id": "PE-200", "item_name": "Polietileno PE-200"}
    rec = body["recommendation"]
    assert set(rec) == {
        "request_id", "engine_version", "uom", "currency", "recommended_option_id",
        "options", "assumptions", "warnings",
    }
    assert rec["request_id"] == RID
    assert rec["uom"] == "kg"
    assert rec["currency"] == EXAMPLE_RESPONSE["currency"]
    assert rec["options"] == EXAMPLE_RESPONSE["options"]
    assert rec["assumptions"] == EXAMPLE_RESPONSE["assumptions"]


def test_recommendation_is_null_for_other_kinds():
    client_out = TestClient(
        create_app(lambda: Orchestrator(llm=FakeLLM(LLMResponse(text="hola")), erp=FixtureERP(),
                                        engine=FakeEngine(200, EXAMPLE_RESPONSE)))
    )
    body = client_out.post("/v1/chat", json={"message": "hola"}).json()
    assert body["kind"] == "out_of_scope"
    assert body["recommendation"] is None


def test_draft_is_created_for_a_real_option_and_audited():
    client, erp = setup()
    chat(client)
    response = draft(client)
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "request_id": RID,
        "option_id": "opt-1",
        "material_request": "MAT-MR-0001",
        "url": "http://erp.test/app/material-request/MAT-MR-0001",
        "created": True,
    }
    created = erp.drafts[RID]
    assert (created["item_code"], created["qty"], created["schedule_date"]) == ("PE-200", 350, date(2026, 12, 3))
    assert created["docstatus"] == 0
    log = erp.logs[RID]
    assert log["option"]["option_id"] == "opt-1"
    assert log["material_request"] == "MAT-MR-0001"
    assert log["engine_version"] == EXAMPLE_RESPONSE["engine_version"]
    assert log["raw_payload"]["engine_response"] == EXAMPLE_RESPONSE
    assert log["raw_payload"]["selected_option_id"] == "opt-1"


def test_draft_without_confirmation_is_rejected():
    client, erp = setup()
    chat(client)
    assert draft(client, confirmed=False).status_code == 400
    assert client.post("/v1/drafts", json={"request_id": RID, "option_id": "opt-1"}).status_code == 400
    assert draft(client, confirmed="true").status_code == 422
    assert erp.drafts == {} and erp.logs == {}


def test_no_order_option_is_rejected():
    client, erp = setup()
    chat(client)
    response = draft(client, option_id="opt-3")
    assert response.status_code == 400
    assert erp.drafts == {}


def test_unknown_request_or_option_is_rejected():
    client, erp = setup()
    assert draft(client).status_code == 404  # nothing recommended yet
    chat(client)
    assert draft(client, request_id="forged").status_code == 404
    assert draft(client, option_id="opt-99").status_code == 404
    assert erp.drafts == {}


def test_same_request_id_never_creates_two_drafts():
    client, erp = setup()
    chat(client)
    first = draft(client).json()
    second = draft(client).json()
    assert first["material_request"] == second["material_request"]
    assert (first["created"], second["created"]) == (True, False)
    assert len(erp.drafts) == 1 and len(erp.logs) == 1


def test_drafts_need_the_erpnext_provider():
    client, erp = setup(provider="Fixture")
    chat(client)
    assert draft(client).status_code == 501
    assert erp.drafts == {}


def test_erp_failure_maps_to_502():
    client, _ = setup(erp=RecordingERP(fail=True))
    chat(client)
    assert draft(client).status_code == 502


def test_info_reports_the_provider_and_page_has_the_draft_flow():
    client, _ = setup()
    assert client.get("/v1/info").json() == {"erp_provider": "ERPNext", "drafts_enabled": True}
    page = client.get("/").text + client.get("/static/app.js").text
    for needle in ("/v1/drafts", "Crear borrador en ERPNext", "confirm(", "excluye el costo de compra", "textContent"):
        assert needle in page
    assert "innerHTML" not in page
