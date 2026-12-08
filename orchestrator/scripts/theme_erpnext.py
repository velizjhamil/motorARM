"""Apply a subtle motorARM look to the local ERPNext desk, idempotently and reversibly.

Only REST API writes: Client Script records (one per doctype/view, named "ARM Desk Theme - ...")
and one "Abrir motorARM" entry in Navbar Settings > settings dropdown. Nothing is hidden or moved.

Usage (reads ERPNEXT_URL / ERPNEXT_API_KEY / ERPNEXT_API_SECRET, or the repo .env):
    python orchestrator/scripts/theme_erpnext.py           # apply / update
    python orchestrator/scripts/theme_erpnext.py --reset   # remove everything this script created
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from arm_orchestrator.erpnext import load_dotenv  # noqa: E402

PREFIX = "ARM Desk Theme"
MOTORARM_URL = os.environ.get("ARM_MOTORARM_URL", "http://localhost:8100")
DOCTYPES = ("Material Request", "ARM Recommendation Log", "Item")
BUTTON_DOCTYPES = ("Material Request", "ARM Recommendation Log")
NAVBAR_LABEL = "Abrir motorARM"

# Tokens copied from orchestrator/src/arm_orchestrator/static/styles.css (:root).
CSS = """
:root, [data-theme="light"] {
  --arm-brand:#1F4FD1; --arm-brand-hover:#1A43B3; --arm-brand-ink:#1B2A6B;
  --arm-brand-tint:#E8EEFC; --arm-brand-line:#B9C8F2;
  --arm-surface:#EEF1F5; --arm-panel-2:#F7F9FC; --arm-line:#D6DCE5;
  --arm-r-ctl:6px; --arm-r-card:10px; --arm-r-pill:999px;
  --arm-sh-card:0 1px 0 rgba(18,26,43,.04), 0 6px 18px -8px rgba(27,42,107,.18);
  --arm-ease:cubic-bezier(.2,.7,.2,1);
  --primary:var(--arm-brand); --primary-color:var(--arm-brand);
  --btn-primary:var(--arm-brand); --border-primary:var(--arm-brand);
  --bg-light-blue:var(--arm-brand-tint);
}
[data-theme="light"] .page-container, [data-theme="light"] .layout-main-section-wrapper { background-color:var(--arm-surface); }
.frappe-card, .widget, .form-section.card-section, .list-sidebar .sidebar-section, .frappe-list .result {
  border-radius:var(--arm-r-card); transition:box-shadow 120ms var(--arm-ease);
}
.frappe-card:hover, .widget:hover { box-shadow:var(--arm-sh-card); }
.btn { border-radius:var(--arm-r-ctl); transition:background-color 120ms var(--arm-ease), box-shadow 120ms var(--arm-ease); }
.btn-primary { background-color:var(--arm-brand); border-color:var(--arm-brand); }
.btn-primary:hover, .btn-primary:focus { background-color:var(--arm-brand-hover); border-color:var(--arm-brand-hover); }
.form-control, .awesomplete input, .frappe-control input { border-radius:var(--arm-r-ctl); }
.form-control:focus { box-shadow:0 0 0 2px var(--arm-brand-line); }
.indicator-pill, .badge, .filter-pill, .pill { border-radius:var(--arm-r-pill); }
.list-row-container, .grid-row { transition:background-color 120ms var(--arm-ease); }
.list-row-container:hover .list-row, .list-row:hover { background-color:var(--arm-panel-2); }
.frappe-control[data-fieldname="arm_request_id"] .control-input,
.frappe-control[data-fieldname="arm_request_id"] .control-value {
  background:var(--arm-brand-tint); border:1px solid var(--arm-brand-line);
  border-radius:var(--arm-r-ctl); color:var(--arm-brand-ink);
}
.btn.arm-open-motorarm { background:#fff; color:var(--arm-brand); border:1px solid var(--arm-brand-line); }
.btn.arm-open-motorarm:hover { background:var(--arm-brand-tint); }
"""


def script_for(doctype: str, view: str) -> str:
    style = (
        "(function(){if(document.getElementById('arm-desk-theme'))return;"
        "var s=document.createElement('style');s.id='arm-desk-theme';"
        f"s.textContent={json.dumps(CSS)};document.head.appendChild(s);}})();"
    )
    if view == "List":
        return f"{style}\nfrappe.listview_settings[{json.dumps(doctype)}] = frappe.listview_settings[{json.dumps(doctype)}] || {{}};\n"
    button = ""
    if doctype in BUTTON_DOCTYPES:
        button = (
            "    if (!frm.page.wrapper.find('.arm-open-motorarm').length) {\n"
            f"      frm.add_custom_button('Abrir motorARM', () => window.open({json.dumps(MOTORARM_URL)}, '_blank'))"
            ".addClass('btn-default arm-open-motorarm');\n"
            "    }\n"
        )
    return f"{style}\nfrappe.ui.form.on({json.dumps(doctype)}, {{\n  refresh(frm) {{\n{button}  }}\n}});\n"


class ERP:
    def __init__(self) -> None:
        load_dotenv()
        self.c = httpx.Client(
            base_url=os.environ["ERPNEXT_URL"].rstrip("/"),
            headers={"Authorization": f"token {os.environ['ERPNEXT_API_KEY']}:{os.environ['ERPNEXT_API_SECRET']}"},
            timeout=30,
        )

    def call(self, method: str, url: str, **kw) -> dict:
        r = self.c.request(method, url, **kw)
        if r.status_code >= 400:
            raise SystemExit(f"ERPNext {r.status_code} on {method} {url}: {r.text[:400]}")
        return r.json() if r.content else {}

    def exists(self, doctype: str, name: str) -> bool:
        return self.c.get(f"/api/resource/{doctype}/{name}").status_code == 200


def theme_scripts(erp: ERP) -> list[str]:
    rows = erp.call("GET", "/api/resource/Client Script",
                    params={"filters": json.dumps([["name", "like", f"{PREFIX}%"]]), "limit_page_length": 100})
    return [row["name"] for row in rows["data"]]


def apply(erp: ERP) -> None:
    for dt in DOCTYPES:
        if not erp.exists("DocType", dt):
            print(f"skip {dt}: doctype not found")
            continue
        for view in ("Form", "List"):
            name = f"{PREFIX} - {dt} - {view}"
            doc = {"dt": dt, "view": view, "enabled": 1, "script": script_for(dt, view)}
            if erp.exists("Client Script", name):
                erp.call("PUT", f"/api/resource/Client Script/{name}", json=doc)
                print(f"updated {name}")
            else:
                erp.call("POST", "/api/resource/Client Script", json={**doc, "name": name, "__newname": name})
                print(f"created {name}")
    navbar = erp.call("GET", "/api/resource/Navbar Settings/Navbar Settings")["data"]
    items = navbar.get("settings_dropdown") or []
    if not any(i.get("item_label") == NAVBAR_LABEL for i in items):
        items.append({"item_label": NAVBAR_LABEL, "item_type": "Action", "is_standard": 0,
                      "action": f"window.open({json.dumps(MOTORARM_URL)}, '_blank')"})
        erp.call("PUT", "/api/resource/Navbar Settings/Navbar Settings", json={"settings_dropdown": items})
        print("added navbar item")
    else:
        print("navbar item already present")


def reset(erp: ERP) -> None:
    for name in theme_scripts(erp):
        erp.call("DELETE", f"/api/resource/Client Script/{name}")
        print(f"deleted {name}")
    navbar = erp.call("GET", "/api/resource/Navbar Settings/Navbar Settings")["data"]
    items = navbar.get("settings_dropdown") or []
    kept = [i for i in items if i.get("item_label") != NAVBAR_LABEL]
    if len(kept) != len(items):
        erp.call("PUT", "/api/resource/Navbar Settings/Navbar Settings", json={"settings_dropdown": kept})
        print("removed navbar item")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset", action="store_true", help="remove everything this script created")
    args = parser.parse_args()
    erp = ERP()
    reset(erp) if args.reset else apply(erp)


if __name__ == "__main__":
    main()
