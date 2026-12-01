"""The production's ONE assembly cost per motor (owner 2026-12-01): entered by the factory's named member, the owner or an admin; read by whoever sees purchase prices;
a purchase-side number that never reveals margin or selling price; audited with before and after; in the cost summary, the order total and the BOM Excel.  Generic fixtures only."""
from __future__ import annotations

import io

import pytest

from motor_ai_sim.production import bom_xlsx, models, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

BODY = {"amount": 38.5, "currency": "CNY", "note": "two people, 40 min"}


def put(team, who_, body):
    return team["client"].put(f"{URL}/assembly-cost", headers=who(team)[who_], json=body)


def test_models_summary_adds_the_assembly_cost_once_per_motor_and_times_the_quantity():
    rows = [{"part_id": "a"}]
    s = models.compute_cost_summary(rows, [{"part_id": "a", "unit_price": 10.0, "currency": "CNY"}], [], 0.0, 10, assembly={"amount": 38.5, "currency": "CNY"})
    assert s["assembly_subtotal"] == 38.5 and s["order_assembly_total"] == 385.0 and s["cost_per_motor"] == 48.5 and s["order_cost_total"] == 485.0
    none = models.compute_cost_summary(rows, [{"part_id": "a", "unit_price": 10.0, "currency": "CNY"}], [], 0.0, 10)
    assert none["assembly_subtotal"] == 0.0 and none["cost_per_motor"] == 10.0
    mixed = models.compute_cost_summary(rows, [{"part_id": "a", "unit_price": 10.0, "currency": "CNY"}], [], 0.0, 1, assembly={"amount": 5.0, "currency": "EUR"})
    assert mixed["mixed_currency"] is True and mixed["cost_per_motor"] is None     # never added across currencies
    assert models.normalize_assembly_cost({"amount": ""}) is None and models.normalize_assembly_cost({"amount": "x"}) is None and models.normalize_assembly_cost({"amount": -1}) is None
    with pytest.raises(ValueError):
        models.normalize_assembly_cost({"amount": -1}, strict=True)


@pytest.mark.parametrize("who_,status", [("admin", 200), ("owner", 200), ("holder", 200), ("oem", 403), ("engineer", 403), ("stranger", 404)])
def test_the_rights_matrix_of_writing_it(team, who_, status):
    r = put(team, who_, BODY)
    assert r.status_code == status, r.text
    if status == 403:
        assert r.json()["detail"]["code"] == "order_right_required"                 # the same code as a BOM price
        assert (store.load_file(DIE, CONFIG, "costs.json") or {}).get("assembly_cost") is None
    if status == 200:
        assert store.load_file(DIE, CONFIG, "costs.json")["assembly_cost"] == {"amount": 38.5, "currency": "CNY", "note": "two people, 40 min"}


def test_readers_see_it_and_the_factory_never_gets_margin_or_selling_price(team):
    c = team["client"]
    assert put(team, "holder", BODY).status_code == 200
    for who_, margin_visible in (("owner", True), ("admin", True), ("holder", False), ("engineer", False)):
        d = c.get(f"{URL}/costs", headers=who(team)[who_])
        assert d.status_code == 200, (who_, d.text)
        j = d.json()
        assert j["assembly_cost"]["amount"] == 38.5, who_
        s = j["summary"]
        assert s["assembly_subtotal"] == 38.5 and s["order_assembly_total"] == 385.0 and s["cost_per_motor"] == 48.5, who_       # 10 CNY of parts + 38.5, 10 motors
        assert ("price_per_motor" in s) is margin_visible and ("margin_pct" in j) is margin_visible, who_
    assert c.get(f"{URL}/costs", headers=who(team)["oem"]).status_code in (403, 200) and "assembly_cost" not in c.get(f"{URL}/costs", headers=who(team)["oem"]).text
    assert c.get(f"{URL}/costs", headers=who(team)["stranger"]).status_code == 404


def test_every_change_is_audited_with_before_and_after(team):
    put(team, "holder", BODY)
    put(team, "holder", {**BODY, "amount": 40})
    lines = [ln for ln in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines() if "\"entity\": \"assembly_cost\"" in ln]
    assert len(lines) == 2 and "38.5" in lines[1] and "40" in lines[1] and "before" in lines[1] and "after" in lines[1]
    assert OEM_NDA in lines[0]                                                         # who


def test_clear_validate_default_currency_and_the_sheet_save_never_wipes_it(team):
    c = team["client"]
    assert put(team, "owner", {"amount": 12}).json()["assembly_cost"]["currency"] == "CNY"           # the sheet's own currency
    assert put(team, "owner", {"amount": -3}).status_code == 422
    assert put(team, "owner", {"amount": "abc"}).status_code == 422
    assert put(team, "owner", {"amount": 5, "currency": "XYZ"}).status_code == 422
    saved = c.put(f"{URL}/costs", headers=team["owner"], json={"rows": [], "extras": [], "margin_pct": 25})        # an older client sends no assembly_cost
    assert saved.status_code == 200 and saved.json()["assembly_cost"]["amount"] == 12.0
    saved = c.put(f"{URL}/costs", headers=team["owner"], json={"rows": [], "extras": [], "margin_pct": 25, "assembly_cost": {"amount": 20, "currency": "EUR"}})
    assert saved.json()["assembly_cost"] == {"amount": 20.0, "currency": "EUR", "note": None}
    cleared = put(team, "owner", {"amount": None})
    assert cleared.status_code == 200 and cleared.json()["assembly_cost"] is None
    assert c.put(f"{URL}/costs?list=tooling", headers=team["owner"], json={"rows": [], "extras": [], "margin_pct": 0, "assembly_cost": {"amount": 9}}).json().get("assembly_cost") is None


def test_the_bom_excel_has_it_on_its_own_sheet_and_still_imports_back(team):
    from openpyxl import load_workbook
    c = team["client"]
    put(team, "holder", BODY)
    r = c.get(f"{URL}/bom.xlsx", headers=team["owner"])
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["BOM", "Assembly cost"]
    row = [cell.value for cell in wb["Assembly cost"][2]]
    assert row[:4] == [38.5, "CNY", 10, 385.0] and row[4] == "two people, 40 min"
    parsed = bom_xlsx.parse_workbook(r.content)                                         # the import reads the first sheet with a BOM header only
    assert not parsed.get("error") and len(parsed["rows"]) == 6
    put(team, "owner", {"amount": None})
    assert load_workbook(io.BytesIO(c.get(f"{URL}/bom.xlsx", headers=team["owner"]).content)).sheetnames == ["BOM"]
