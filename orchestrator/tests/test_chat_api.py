from datetime import date

from fastapi.testclient import TestClient

from arm_orchestrator.api import create_app
from arm_orchestrator.erp import FixtureERP
from arm_orchestrator.flow import Orchestrator
from arm_orchestrator.llm import LLMResponse
from fakes import EXAMPLE_RESPONSE, FakeEngine, FakeLLM, tool_call

GOOD = LLMResponse(
    text="Te recomiendo pedir 350 unidades el 3 de diciembre. "
    "Probabilidad de no quedarte sin stock: 92%. Costo esperado: 4.100 USD."
)


def app_with(*script):
    orchestrator = Orchestrator(
        llm=FakeLLM(*script),
        erp=FixtureERP(),
        engine=FakeEngine(200, EXAMPLE_RESPONSE),
        today=lambda: date(2026, 11, 28),
    )
    return TestClient(create_app(lambda: orchestrator))


def test_chat_returns_the_recommendation():
    client = app_with(tool_call("Polietileno PE-200"), GOOD)
    response = client.post("/v1/chat", json={"message": "¿Qué hago con el polietileno PE-200?"})
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "recommendation"
    assert body["text"] == GOOD.text
    assert body["used_fallback"] is False
    assert body["item"] == {"item_id": "PE-200", "item_name": "Polietileno PE-200"}


def test_chat_returns_non_recommendation_replies_without_an_item():
    client = app_with(LLMResponse(text="hola"))
    body = client.post("/v1/chat", json={"message": "hola"}).json()
    assert body["kind"] == "out_of_scope"
    assert body["item"] is None


def test_chat_does_not_leak_the_engine_payload():
    client = app_with(tool_call("Polietileno PE-200"), GOOD)
    body = client.post("/v1/chat", json={"message": "PE-200"}).json()
    assert set(body) == {"kind", "text", "used_fallback", "item", "recommendation"}
    assert "engine_request" not in body["recommendation"]
    assert "generated_at" not in body["recommendation"]


def test_empty_or_oversized_messages_are_rejected():
    client = app_with()
    assert client.post("/v1/chat", json={"message": ""}).status_code == 422
    assert client.post("/v1/chat", json={"message": "x" * 1001}).status_code == 422
    assert client.post("/v1/chat", json={}).status_code == 422


def test_health_does_not_need_the_orchestrator_or_the_llm():
    def boom():
        raise RuntimeError("must not be built")

    assert TestClient(create_app(boom)).get("/v1/health").json() == {"status": "ok"}


def test_the_chat_page_is_served():
    client = app_with()
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "/v1/chat" in response.text + client.get("/static/app.js").text
