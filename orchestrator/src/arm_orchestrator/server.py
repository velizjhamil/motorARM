"""ASGI entry point:  uvicorn arm_orchestrator.server:app"""

import os

from .api import create_app
from .bootstrap import build_orchestrator

_PROVIDER_LABELS = {"fixture": "Fixture", "erpnext": "ERPNext"}

app = create_app(
    build_orchestrator,
    erp_provider=_PROVIDER_LABELS.get(os.environ.get("ARM_ERP_PROVIDER", "fixture").strip().lower(), "Fixture"),
)
