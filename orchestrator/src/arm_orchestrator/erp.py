"""ERP access. `FixtureERP` stands in for ERPNext until the real client exists."""

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol

from .catalog import CatalogItem


@dataclass(frozen=True)
class ItemState:
    uom: str
    currency: str
    on_hand: float
    reserved: float
    on_order: list[dict]
    weekly_demand: list[dict]
    lead_time_days_samples: list[float]
    costs: dict
    constraints: dict


class ERPDataError(Exception):
    """The ERP answered, but the data needed for a recommendation is missing or invalid."""


class ERPUnavailableError(Exception):
    """The ERP could not be reached or returned an unexpected error."""


class ERPClient(Protocol):
    def list_items(self) -> list[CatalogItem]: ...

    def get_item_state(self, item_id: str, as_of: date) -> ItemState: ...


# item_id: (name, uom, base weekly demand, on hand, unit cost)
_FIXTURE = {
    "PE-200": ("Polietileno PE-200", "kg", 48, 120, 10.5),
    "PE-100": ("Polietileno PE-100", "kg", 30, 400, 9.8),
    "PP-300": ("Polipropileno PP-300", "kg", 22, 60, 12.0),
    "CT-48": ("Cinta de embalaje 48mm", "unidad", 150, 900, 1.2),
}


class FixtureERP:
    """Deterministic in-memory data for development and tests."""

    def list_items(self) -> list[CatalogItem]:
        return [CatalogItem(item_id, values[0]) for item_id, values in _FIXTURE.items()]

    def get_item_state(self, item_id: str, as_of: date) -> ItemState:
        _, uom, base, on_hand, unit_cost = _FIXTURE[item_id]
        last_week = as_of - timedelta(days=as_of.weekday()) - timedelta(weeks=1)
        weekly = [
            {
                "week_start": (last_week - timedelta(weeks=17 - i)).isoformat(),
                "qty": round(base * (1 + 0.1 * math.sin(i))),
            }
            for i in range(18)
        ]
        return ItemState(
            uom=uom,
            currency="USD",
            on_hand=on_hand,
            reserved=0,
            on_order=[],
            weekly_demand=weekly,
            lead_time_days_samples=[5, 6, 7, 6, 8],
            costs={
                "unit_cost": unit_cost,
                "holding_cost_per_unit_per_week": round(unit_cost * 0.02, 4),
                "stockout_cost_per_unit": round(unit_cost * 1.5, 4),
                "ordering_cost_per_order": 25.0,
            },
            constraints={"min_order_qty": 10, "order_multiple": 10, "min_service_level": 0.95},
        )
