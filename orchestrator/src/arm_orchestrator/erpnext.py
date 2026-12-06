"""ERPNext client: reads items, stock, purchases and demand history over the Frappe REST API.

ERPNEXT_URL         base URL, e.g. http://localhost:8080
ERPNEXT_API_KEY     API key of the integration user
ERPNEXT_API_SECRET  API secret of the integration user
ERPNEXT_COMPANY     optional; company whose default currency is used (default: first company)

Nothing is estimated here: missing costs or lead time samples raise ERPDataError.

Writes are limited to supervised drafts: a Material Request (Purchase) left at docstatus 0, keyed by
`arm_request_id` so the same recommendation never creates two drafts, plus one audit row in the
custom DocType `ARM Recommendation Log`. Nothing is ever submitted.
"""

import json
import os
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import httpx

from .catalog import CatalogItem
from .erp import ERPDataError, ERPUnavailableError, ItemState

# Item custom field -> engine key
COST_FIELDS = {
    "arm_holding_cost_per_week": "holding_cost_per_unit_per_week",
    "arm_stockout_cost_per_unit": "stockout_cost_per_unit",
    "arm_ordering_cost": "ordering_cost_per_order",
}
CONSTRAINT_FIELDS = {
    "arm_min_order_qty": "min_order_qty",
    "arm_order_multiple": "order_multiple",
    "arm_max_budget": "max_budget",
    "arm_max_stock": "max_stock",
    "arm_min_service_level": "min_service_level",
}
_CLOSED_PO_STATUSES = ["Closed", "Completed", "Cancelled"]
AUDIT_DOCTYPE = "ARM Recommendation Log"


def load_dotenv(path: Path | None = None) -> None:
    """Load KEY=VALUE lines from the repository .env without overriding the real environment."""
    path = path or Path(__file__).resolve().parents[3] / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


class ERPNextERP:
    def __init__(self, client: httpx.Client, company: str | None = None):
        self.client = client
        self.company = company

    @classmethod
    def from_env(cls) -> "ERPNextERP":
        load_dotenv()
        try:
            url = os.environ["ERPNEXT_URL"]
            key = os.environ["ERPNEXT_API_KEY"]
            secret = os.environ["ERPNEXT_API_SECRET"]
        except KeyError as missing:
            raise ERPUnavailableError(f"missing environment variable {missing}") from None
        client = httpx.Client(
            base_url=url.rstrip("/"),
            headers={"Authorization": f"token {key}:{secret}"},
            timeout=15.0,
        )
        return cls(client, company=os.environ.get("ERPNEXT_COMPANY") or None)

    # --- HTTP -----------------------------------------------------------------

    def _get(self, path: str, params: dict | None = None, *, not_found_ok: bool = False):
        try:
            response = self.client.get(path, params=params)
        except httpx.HTTPError as error:
            raise ERPUnavailableError(f"ERPNext unreachable: {error}") from error
        if response.status_code == 404 and not_found_ok:
            return None
        if response.status_code >= 400:
            raise ERPUnavailableError(f"ERPNext returned {response.status_code} for {path}")
        try:
            return response.json()["data"]
        except (ValueError, KeyError) as error:
            raise ERPUnavailableError(f"unexpected ERPNext response for {path}") from error

    def _list(self, doctype: str, fields: list[str], filters: list) -> list[dict]:
        params = {
            "fields": json.dumps(fields),
            "filters": json.dumps(filters),
            "limit_page_length": 0,
        }
        return self._get(f"/api/resource/{doctype}", params)

    # --- ERPClient ------------------------------------------------------------

    def list_items(self) -> list[CatalogItem]:
        rows = self._list(
            "Item", ["name", "item_name"], [["disabled", "=", 0], ["is_stock_item", "=", 1]]
        )
        return [CatalogItem(row["name"], row.get("item_name") or row["name"]) for row in rows]

    def get_item_state(self, item_id: str, as_of: date) -> ItemState:
        item = self._get(f"/api/resource/Item/{item_id}", not_found_ok=True)
        if item is None:
            raise ERPDataError(f"item {item_id} not found in ERPNext")
        on_hand, reserved = self._stock(item_id)
        return ItemState(
            uom=item.get("stock_uom") or "unidad",
            currency=self._currency(),
            on_hand=on_hand,
            reserved=reserved,
            on_order=self._on_order(item_id),
            weekly_demand=self._weekly_demand(item_id, as_of),
            lead_time_days_samples=self._lead_times(item_id),
            costs=self._costs(item),
            constraints=self._constraints(item),
        )

    # --- mapping --------------------------------------------------------------

    def _currency(self) -> str:
        if self.company:
            company = self._get(f"/api/resource/Company/{self.company}", not_found_ok=True)
            if company is None:
                raise ERPDataError(f"company {self.company} not found in ERPNext")
        else:
            companies = self._list("Company", ["name", "default_currency"], [])
            if not companies:
                raise ERPDataError("ERPNext has no company")
            company = companies[0]
        currency = company.get("default_currency") or ""
        if len(currency) != 3:
            raise ERPDataError("company has no valid default currency")
        return currency

    def _stock(self, item_id: str) -> tuple[float, float]:
        bins = self._list("Bin", ["actual_qty", "reserved_qty"], [["item_code", "=", item_id]])
        on_hand = sum(float(b.get("actual_qty") or 0) for b in bins)
        reserved = sum(float(b.get("reserved_qty") or 0) for b in bins)
        return max(on_hand, 0.0), max(reserved, 0.0)

    def _on_order(self, item_id: str) -> list[dict]:
        rows = self._list(
            "Purchase Order",
            [
                "`tabPurchase Order Item`.qty as item_qty",
                "`tabPurchase Order Item`.received_qty as item_received_qty",
                "`tabPurchase Order Item`.schedule_date as item_schedule_date",
            ],
            [
                ["docstatus", "=", 1],
                ["status", "not in", _CLOSED_PO_STATUSES],
                ["Purchase Order Item", "item_code", "=", item_id],
            ],
        )
        on_order = []
        for row in rows:
            pending = float(row.get("item_qty") or 0) - float(row.get("item_received_qty") or 0)
            if pending > 0 and row.get("item_schedule_date"):
                on_order.append({"qty": pending, "expected_date": str(row["item_schedule_date"])})
        return sorted(on_order, key=lambda o: o["expected_date"])

    def _weekly_demand(self, item_id: str, as_of: date) -> list[dict]:
        last_week = monday(as_of) - timedelta(weeks=1)
        rows = self._list(
            "Stock Ledger Entry",
            ["posting_date", "actual_qty"],
            [
                ["item_code", "=", item_id],
                ["is_cancelled", "=", 0],
                ["actual_qty", "<", 0],
                ["posting_date", "<", monday(as_of).isoformat()],
            ],
        )
        totals: dict[date, float] = defaultdict(float)
        for row in rows:
            week = monday(date.fromisoformat(str(row["posting_date"])))
            if week <= last_week:
                totals[week] += -float(row["actual_qty"])
        if not totals:
            return []
        weeks, week = [], min(totals)
        while week <= last_week:
            weeks.append({"week_start": week.isoformat(), "qty": round(totals.get(week, 0.0), 4)})
            week += timedelta(weeks=1)
        return weeks

    def _lead_times(self, item_id: str) -> list[float]:
        receipts = self._list(
            "Purchase Receipt",
            ["posting_date", "`tabPurchase Receipt Item`.purchase_order as purchase_order"],
            [
                ["docstatus", "=", 1],
                ["Purchase Receipt Item", "item_code", "=", item_id],
                ["Purchase Receipt Item", "purchase_order", "is", "set"],
            ],
        )
        names = sorted({r["purchase_order"] for r in receipts if r.get("purchase_order")})
        if not names:
            raise ERPDataError(f"no purchase receipts with lead time for {item_id}")
        orders = self._list(
            "Purchase Order", ["name", "transaction_date"], [["name", "in", names]]
        )
        ordered_on = {o["name"]: date.fromisoformat(str(o["transaction_date"])) for o in orders}
        samples = []
        for receipt in receipts:
            start = ordered_on.get(receipt.get("purchase_order"))
            if start is not None:
                days = (date.fromisoformat(str(receipt["posting_date"])) - start).days
                if days >= 0:
                    samples.append(float(days))
        if not samples:
            raise ERPDataError(f"no purchase receipts with lead time for {item_id}")
        return samples

    def _costs(self, item: dict) -> dict:
        unit_cost = item.get("valuation_rate") or item.get("standard_rate")
        costs = {"unit_cost": unit_cost}
        costs.update({key: item.get(field) for field, key in COST_FIELDS.items()})
        # Frappe returns 0 for an unset Float field, so 0 counts as "not configured".
        missing = [key for key, value in costs.items() if value in (None, "", 0)]
        if missing:
            raise ERPDataError(f"item {item.get('name')} is missing costs: {', '.join(sorted(missing))}")
        return {key: float(value) for key, value in costs.items()}

    def _constraints(self, item: dict) -> dict:
        constraints = {}
        for field, key in CONSTRAINT_FIELDS.items():
            value = item.get(field)
            if value not in (None, "", 0):
                constraints[key] = float(value)
        return constraints

    # --- supervised drafts and audit -------------------------------------------

    def _post(self, path: str, payload: dict) -> dict:
        try:
            response = self.client.post(path, json=payload)
        except httpx.HTTPError as error:
            raise ERPUnavailableError(f"ERPNext unreachable: {error}") from error
        if response.status_code >= 400:
            raise ERPUnavailableError(f"ERPNext returned {response.status_code} for {path}")
        try:
            return response.json()["data"]
        except (ValueError, KeyError) as error:
            raise ERPUnavailableError(f"unexpected ERPNext response for {path}") from error

    def _company_name(self) -> str:
        if self.company:
            return self.company
        companies = self._list("Company", ["name"], [])
        if not companies:
            raise ERPDataError("ERPNext has no company")
        return companies[0]["name"]

    def _warehouse(self, company: str) -> str:
        settings = self._get("/api/resource/Stock Settings/Stock Settings", not_found_ok=True) or {}
        rows = self._list(
            "Warehouse",
            ["name", "warehouse_type"],
            [["company", "=", company], ["is_group", "=", 0], ["disabled", "=", 0]],
        )
        names = [r["name"] for r in rows if r.get("warehouse_type") != "Transit"]
        if not names:
            raise ERPDataError(f"company {company} has no stock warehouse")
        default = settings.get("default_warehouse")
        return default if default in names else names[0]

    def draft_url(self, name: str) -> str:
        return f"{str(self.client.base_url).rstrip('/')}/app/material-request/{name}"

    def logged_user(self) -> str:
        try:
            response = self.client.get("/api/method/frappe.auth.get_logged_user")
        except httpx.HTTPError as error:
            raise ERPUnavailableError(f"ERPNext unreachable: {error}") from error
        if response.status_code >= 400:
            raise ERPUnavailableError(f"ERPNext returned {response.status_code} for get_logged_user")
        try:
            user = response.json()["message"]
        except (ValueError, KeyError) as error:
            raise ERPUnavailableError("unexpected ERPNext response for get_logged_user") from error
        if not user:
            raise ERPUnavailableError("ERPNext returned no logged user")
        return str(user)

    def create_purchase_draft(
        self, *, request_id: str, item_code: str, qty: float, schedule_date: date, today: date | None = None
    ) -> dict:
        """Return {"name", "url", "created"}; an existing draft for `request_id` is returned as is."""
        existing = self._list("Material Request", ["name"], [["arm_request_id", "=", request_id]])
        if existing:
            name = existing[0]["name"]
            return {"name": name, "url": self.draft_url(name), "created": False}
        today = today or date.today()
        schedule = max(schedule_date, today)
        company = self._company_name()
        warehouse = self._warehouse(company)
        doc = self._post(
            "/api/resource/Material Request",
            {
                "material_request_type": "Purchase",
                "company": company,
                "transaction_date": today.isoformat(),
                "schedule_date": schedule.isoformat(),
                "set_warehouse": warehouse,
                "arm_request_id": request_id,
                "docstatus": 0,
                "items": [
                    {
                        "item_code": item_code,
                        "qty": qty,
                        "schedule_date": schedule.isoformat(),
                        "warehouse": warehouse,
                    }
                ],
            },
        )
        if doc.get("docstatus") not in (0, None):
            raise ERPUnavailableError(f"ERPNext created {doc.get('name')} with docstatus {doc.get('docstatus')}")
        return {"name": doc["name"], "url": self.draft_url(doc["name"]), "created": True}

    def log_recommendation(
        self,
        *,
        request_id: str,
        item_code: str,
        item_name: str,
        option: dict,
        currency: str,
        engine_version: str,
        material_request: str,
        raw_payload: dict,
    ) -> dict:
        """Write one audit row per request_id (idempotent); approved_by is the ERPNext user of the API key."""
        existing = self._list(AUDIT_DOCTYPE, ["name"], [["request_id", "=", request_id]])
        if existing:
            return {"name": existing[0]["name"], "created": False}
        action = option.get("action", {})
        metrics = option.get("metrics", {})
        doc = self._post(
            f"/api/resource/{AUDIT_DOCTYPE}",
            {
                "request_id": request_id,
                "item_code": item_code,
                "item_name": item_name,
                "option_id": option.get("option_id"),
                "recommended_qty": action.get("order_qty"),
                "recommended_date": action.get("order_date"),
                "currency": currency,
                "expected_cost": metrics.get("expected_total_cost"),
                "probability_no_stockout": metrics.get("probability_no_stockout"),
                "engine_version": engine_version,
                "approved_by": self.logged_user(),
                "status": "Draft Created",
                "material_request": material_request,
                "raw_payload": json.dumps(raw_payload, ensure_ascii=False, sort_keys=True),
            },
        )
        return {"name": doc["name"], "created": True}
