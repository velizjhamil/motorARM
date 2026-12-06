"""Seed a local ERPNext with the motorARM pilot items and 18 weeks of real history.

Idempotent: custom fields, the `ARM Recommendation Log` custom DocType (audit of approved drafts),
supplier and items are created only if missing, and the history
(purchase cycles + weekly issues) is created only for items that have none yet.

Usage (reads ERPNEXT_URL / ERPNEXT_API_KEY / ERPNEXT_API_SECRET / ERPNEXT_COMPANY, or the repo .env;
ARM_SEED_WAREHOUSE optionally picks the warehouse, otherwise the Stock Settings default is used):
    python scripts/seed_erpnext.py
"""

import json
import math
import os
import sys
from datetime import date, timedelta

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from arm_orchestrator.erpnext import load_dotenv, monday  # noqa: E402

SUPPLIER = "ARM Proveedor de Prueba"
SEED_MARK = "arm-seed"
HISTORY_WEEKS = 18
CYCLE_WEEKS = 3
LEAD_TIMES = [5, 6, 7, 6, 8, 7]  # days, one per purchase cycle

# item_code: (name, uom, weekly demand, unit cost, ordering cost, min qty, multiple, service level)
PILOT_ITEMS = {
    "PE-200": ("Polietileno PE-200", "Kg", 48, 10.5, 25.0, 10, 10, 0.95),
    "PE-100": ("Polietileno PE-100", "Kg", 30, 9.8, 25.0, 10, 10, 0.95),
    "PP-300": ("Polipropileno PP-300", "Kg", 22, 12.0, 30.0, 10, 5, 0.95),
    "CT-48": ("Cinta de embalaje 48mm", "Nos", 150, 1.2, 15.0, 50, 50, 0.9),
}

ITEM_FIELDS = [
    ("arm_holding_cost_per_week", "ARM costo de mantener por unidad y semana", "Currency"),
    ("arm_stockout_cost_per_unit", "ARM costo de faltante por unidad", "Currency"),
    ("arm_ordering_cost", "ARM costo de emitir un pedido", "Currency"),
    ("arm_min_order_qty", "ARM cantidad mínima de pedido", "Float"),
    ("arm_order_multiple", "ARM múltiplo de pedido", "Float"),
    ("arm_max_budget", "ARM presupuesto máximo por pedido", "Currency"),
    ("arm_max_stock", "ARM stock máximo", "Float"),
    ("arm_min_service_level", "ARM nivel de servicio mínimo (0-1)", "Float"),
]


class ERP:
    def __init__(self):
        load_dotenv()
        self.client = httpx.Client(
            base_url=os.environ["ERPNEXT_URL"].rstrip("/"),
            headers={
                "Authorization": f"token {os.environ['ERPNEXT_API_KEY']}:{os.environ['ERPNEXT_API_SECRET']}"
            },
            timeout=60.0,
        )

    def _check(self, response: httpx.Response) -> dict:
        if response.status_code >= 400:
            raise SystemExit(f"ERPNext {response.status_code} on {response.request.url}: {response.text[:500]}")
        return response.json().get("data")

    def get(self, doctype: str, name: str) -> dict | None:
        response = self.client.get(f"/api/resource/{doctype}/{name}")
        return None if response.status_code == 404 else self._check(response)

    def list(self, doctype: str, filters: list, fields=("name",)) -> list[dict]:
        params = {"filters": json.dumps(filters), "fields": json.dumps(list(fields)), "limit_page_length": 0}
        return self._check(self.client.get(f"/api/resource/{doctype}", params=params))

    def insert(self, doctype: str, doc: dict) -> dict:
        return self._check(self.client.post(f"/api/resource/{doctype}", json=doc))

    def ensure(self, doctype: str, name: str, doc: dict) -> None:
        if self.get(doctype, name) is None:
            self.insert(doctype, doc)
            print(f"  created {doctype} {name}")


def ensure_custom_fields(erp: ERP) -> None:
    previous = "valuation_rate"
    for fieldname, label, fieldtype in ITEM_FIELDS:
        erp.ensure(
            "Custom Field",
            f"Item-{fieldname}",
            {"dt": "Item", "fieldname": fieldname, "label": label, "fieldtype": fieldtype, "insert_after": previous},
        )
        previous = fieldname
    erp.ensure(
        "Custom Field",
        "Material Request-arm_request_id",
        {
            "dt": "Material Request",
            "fieldname": "arm_request_id",
            "label": "ARM request id",
            "fieldtype": "Data",
            "unique": 1,
            "read_only": 1,
            "insert_after": "material_request_type",
        },
    )


AUDIT_DOCTYPE = "ARM Recommendation Log"
AUDIT_FIELDS = [
    {"fieldname": "request_id", "label": "Request ID", "fieldtype": "Data", "unique": 1, "reqd": 1, "in_list_view": 1},
    {"fieldname": "item_code", "label": "Item Code", "fieldtype": "Link", "options": "Item", "in_list_view": 1},
    {"fieldname": "item_name", "label": "Item Name", "fieldtype": "Data"},
    {"fieldname": "option_id", "label": "Option ID", "fieldtype": "Data"},
    {"fieldname": "recommended_qty", "label": "Recommended Qty", "fieldtype": "Float"},
    {"fieldname": "recommended_date", "label": "Recommended Date", "fieldtype": "Date"},
    {"fieldname": "currency", "label": "Currency", "fieldtype": "Data"},
    {"fieldname": "expected_cost", "label": "Expected Operating Cost", "fieldtype": "Float"},
    {"fieldname": "probability_no_stockout", "label": "Probability No Stockout", "fieldtype": "Float"},
    {"fieldname": "engine_version", "label": "Engine Version", "fieldtype": "Data"},
    {"fieldname": "approved_by", "label": "Approved By", "fieldtype": "Data", "in_list_view": 1},
    {"fieldname": "status", "label": "Status", "fieldtype": "Data", "in_list_view": 1},
    {"fieldname": "material_request", "label": "Material Request", "fieldtype": "Link", "options": "Material Request"},
    {"fieldname": "raw_payload", "label": "Raw Payload", "fieldtype": "Long Text"},
]


def ensure_audit_doctype(erp: ERP) -> None:
    erp.ensure(
        "DocType",
        AUDIT_DOCTYPE,
        {
            "name": AUDIT_DOCTYPE,
            "module": "Stock",
            "custom": 1,
            "autoname": "hash",
            "track_changes": 1,
            "fields": AUDIT_FIELDS,
            "permissions": [
                {"role": "System Manager", "read": 1, "write": 1, "create": 1, "delete": 1},
                {"role": "Stock Manager", "read": 1, "create": 1},
            ],
        },
    )


def company_and_warehouse(erp: ERP) -> tuple[str, str]:
    name = os.environ.get("ERPNEXT_COMPANY")
    company = erp.get("Company", name) if name else (erp.list("Company", [], ("name", "abbr")) or [None])[0]
    if not company:
        raise SystemExit("ERPNext has no company; finish the setup wizard first.")
    warehouses = erp.list(
        "Warehouse", [["company", "=", company["name"]], ["is_group", "=", 0]], ("name", "warehouse_type")
    )
    names = [w["name"] for w in warehouses if w.get("warehouse_type") != "Transit"]
    if not names:
        raise SystemExit(f"Company {company['name']} has no stock warehouse.")
    settings = erp.get("Stock Settings", "Stock Settings") or {}
    for preferred in (os.environ.get("ARM_SEED_WAREHOUSE"), settings.get("default_warehouse"),
                      f"Stores - {company['abbr']}"):
        if preferred in names:
            return company["name"], preferred
    return company["name"], names[0]


def leaf_group(erp: ERP, doctype: str, preferred: str) -> str:
    """ERPNext rejects group nodes as supplier/item groups; pick a leaf one."""
    names = [g["name"] for g in erp.list(doctype, [["is_group", "=", 0]])]
    if not names:
        raise SystemExit(f"ERPNext has no non-group {doctype}.")
    return preferred if preferred in names else names[0]


def ensure_items(erp: ERP) -> None:
    supplier_group = leaf_group(erp, "Supplier Group", "Raw Material")
    item_group = leaf_group(erp, "Item Group", "Raw Material")
    erp.ensure("Supplier", SUPPLIER, {"supplier_name": SUPPLIER, "supplier_group": supplier_group})
    for code, (name, uom, _, cost, ordering, min_qty, multiple, service) in PILOT_ITEMS.items():
        erp.ensure("UOM", uom, {"uom_name": uom})
        erp.ensure(
            "Item",
            code,
            {
                "item_code": code,
                "item_name": name,
                "item_group": item_group,
                "stock_uom": uom,
                "is_stock_item": 1,
                "valuation_rate": cost,
                "standard_rate": cost,
                "arm_holding_cost_per_week": round(cost * 0.02, 4),
                "arm_stockout_cost_per_unit": round(cost * 1.5, 4),
                "arm_ordering_cost": ordering,
                "arm_min_order_qty": min_qty,
                "arm_order_multiple": multiple,
                "arm_min_service_level": service,
            },
        )


def weekly_qty(base: float, week: int) -> float:
    return float(round(base * (1 + 0.1 * math.sin(week))))


def seed_history(erp: ERP, company: str, warehouse: str, today: date) -> None:
    this_week = monday(today)
    first_week = this_week - timedelta(weeks=HISTORY_WEEKS)
    for code, (_, uom, base, cost, *_rest) in PILOT_ITEMS.items():
        already = erp.list("Stock Entry", [["remarks", "=", f"{SEED_MARK} {code}"], ["docstatus", "=", 1]])
        if already:
            print(f"  history for {code} already seeded, skipping")
            continue
        # Purchase cycles: an order every 3 weeks starting one week before the first issue;
        # the first order also builds the opening stock. Each receipt lands before that week's issue.
        for cycle, lead_time in enumerate(LEAD_TIMES):
            ordered = first_week - timedelta(weeks=1) + timedelta(weeks=CYCLE_WEEKS * cycle)
            qty = round(base * 3.5) + (round(base * 2) if cycle == 0 else 0)
            received = ordered + timedelta(days=lead_time)
            item = {"item_code": code, "qty": qty, "rate": cost, "uom": uom, "warehouse": warehouse,
                    "schedule_date": received.isoformat()}
            po = erp.insert("Purchase Order", {
                "supplier": SUPPLIER, "company": company, "transaction_date": ordered.isoformat(),
                "schedule_date": received.isoformat(), "docstatus": 1, "items": [item],
            })
            erp.insert("Purchase Receipt", {
                "supplier": SUPPLIER, "company": company, "posting_date": received.isoformat(),
                "set_posting_time": 1, "docstatus": 1,
                "items": [{**item, "purchase_order": po["name"], "purchase_order_item": po["items"][0]["name"]}],
            })
        # Weekly issues, every Wednesday of the 18 weeks before the current one.
        for week in range(HISTORY_WEEKS):
            posting = first_week + timedelta(weeks=week, days=2)
            erp.insert("Stock Entry", {
                "stock_entry_type": "Material Issue", "company": company, "posting_date": posting.isoformat(),
                "set_posting_time": 1, "docstatus": 1, "remarks": f"{SEED_MARK} {code}",
                "items": [{"item_code": code, "qty": weekly_qty(base, week), "s_warehouse": warehouse,
                           "uom": uom, "basic_rate": cost}],
            })
        # One open order so on_order is not empty.
        expected = this_week + timedelta(days=7)
        erp.insert("Purchase Order", {
            "supplier": SUPPLIER, "company": company, "transaction_date": today.isoformat(),
            "schedule_date": expected.isoformat(), "docstatus": 1,
            "items": [{"item_code": code, "qty": round(base * 2), "rate": cost, "uom": uom,
                       "warehouse": warehouse, "schedule_date": expected.isoformat()}],
        })
        print(f"  seeded {len(LEAD_TIMES)} purchase cycles and {HISTORY_WEEKS} weeks of issues for {code}")


def main() -> None:
    erp = ERP()
    print("custom fields")
    ensure_custom_fields(erp)
    print("audit doctype")
    ensure_audit_doctype(erp)
    company, warehouse = company_and_warehouse(erp)
    print(f"items ({company}, {warehouse})")
    ensure_items(erp)
    print("history")
    seed_history(erp, company, warehouse, date.today())
    print("done")


if __name__ == "__main__":
    main()
