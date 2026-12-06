"""Build the orchestrator from environment variables.

ARM_LLM_PROVIDER   bedrock (default) | ollama      (see llm.py for the model/host variables)
ARM_ENGINE_URL     base URL of the engine service; if unset, the engine library runs in-process
ARM_ENGINE_API_KEY sent as X-API-Key when set
ARM_ERP_PROVIDER   fixture (default) | erpnext    (see erpnext.py for the ERPNEXT_* variables)
"""

import os

from .engine_client import HttpEngineClient, InProcessEngine
from .erp import ERPClient, FixtureERP
from .flow import Orchestrator
from .llm import make_llm


def make_erp() -> ERPClient:
    provider = os.environ.get("ARM_ERP_PROVIDER", "fixture").strip().lower()
    if provider == "fixture":
        return FixtureERP()
    if provider == "erpnext":
        from .erpnext import ERPNextERP

        return ERPNextERP.from_env()
    raise ValueError(f"unknown ARM_ERP_PROVIDER: {provider!r} (expected fixture or erpnext)")


def build_orchestrator() -> Orchestrator:
    url = os.environ.get("ARM_ENGINE_URL")
    engine = HttpEngineClient(url, api_key=os.environ.get("ARM_ENGINE_API_KEY")) if url else InProcessEngine()
    return Orchestrator(llm=make_llm(), erp=make_erp(), engine=engine)
