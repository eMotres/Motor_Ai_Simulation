"""A draft without a manufacturer and the undo of a mistaken "ordered" (owner 2026-11-30).  Generic fixtures only."""
from __future__ import annotations

import io

from openpyxl import load_workbook

from motor_ai_sim.production import store
from tests.test_production_access import prod_env  # noqa: F401
from tests.test_production_order import CONFIG, DIE, URL, env, mk, order  # noqa: F401


def proc(part_id):
    rows = (store.load_file(DIE, CONFIG, "procurement.json") or {}).get("rows", [])
    return next((dict(r) for r in rows if r.get("part_id") == part_id), None)


def detail(env, oid):
    return env["client"].get(f"{URL}/orders/{oid}", headers=env["engineer"]).json()


def test_a_draft_can_be_saved_without_a_manufacturer_and_is_not_orderable_until_one_is_chosen(env):
    c, h = env["client"], env["engineer"]
    r = c.post(f"{URL}/order", headers=h, json={"supplier_id": "none", "items": [{"part_id": "pt_shaft"}, {"part_id": "pt_cover"}]})
    assert r.status_code == 200, r.text
    o = r.json()["order"]
    assert o["supplier"] == {"id": None, "name": ""} and o["po"] is None and o["status"] == "draft"
    ws = load_workbook(io.BytesIO(c.get(f"{URL}/orders/{o['id']}/order.xlsx", headers=h).content)).active
    cells = [[x.value for x in row] for row in ws.iter_rows()]
    assert any(row and str(row[0]).startswith("Manufacturer") and "Not chosen" in str(row[1]) for row in cells)
    assert c.get(f"{URL}/orders/{o['id']}/package.zip", headers=h).status_code == 200
    bad = c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={})
    assert bad.status_code == 409 and bad.json()["detail"]["code"] == "no_supplier"
    assert proc("pt_shaft")["supplier"] == "Old Supplier"                                    # nothing was written
    # a manufacturer is set later: the PO draft is created then
    r = c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"supplier_id": env["supplier"]})
    assert r.status_code == 200 and r.json()["supplier"]["id"] == env["supplier"] and r.json()["po"]["doc_id"]
    # and may go back to "not chosen yet": the PO draft is cancelled
    r = c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"supplier_id": "none"})
    assert r.status_code == 200 and r.json()["supplier"]["id"] is None and r.json()["po"] is None
    c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"supplier_id": env["supplier"]})
    assert c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={}).status_code == 200


def test_revert_to_draft_restores_exactly_what_the_ordered_step_wrote(env):
    c, h = env["client"], env["engineer"]
    before = {p: proc(p) for p in ("pt_shaft", "pt_cover", "pt_lam")}                       # pt_lam has no procurement row yet
    assert before["pt_lam"] is None and before["pt_shaft"]["supplier"] == "Old Supplier"
    o = mk(env, ["pt_shaft", "pt_cover", "pt_lam"])
    assert c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={"ordered_on": "2026-11-30"}).status_code == 200
    assert proc("pt_shaft")["supplier"] != "Old Supplier" and proc("pt_lam")["po_number"] == o["number"]
    assert c.post(f"{URL}/orders/{o['id']}/revert", headers=h, json={}).status_code == 422                       # a reason is required
    r = c.post(f"{URL}/orders/{o['id']}/revert", headers=h, json={"reason": "pressed by mistake"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "draft" and d["placed_on"] is None and "placed_changes" not in d
    assert d["history"][-1]["reason"] == "pressed by mistake" and d["history"][-1]["reverted_from"] == "ordered"
    assert proc("pt_shaft") == before["pt_shaft"] and proc("pt_cover") == before["pt_cover"]                    # to the byte, stamps included
    assert proc("pt_lam") is None                                                                                  # the row the step created is gone again
    assert c.delete(f"{URL}/orders/{o['id']}", headers=h).status_code == 200                                      # the draft is deletable as usual


def test_revert_is_refused_when_a_row_changed_since_or_goods_arrived_or_it_is_paid(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft", "pt_cover"])
    c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={})
    rows = store.load_file(DIE, CONFIG, "procurement.json")
    for r in rows["rows"]:
        if r["part_id"] == "pt_cover":
            r["supplier"] = "Somebody Else"                                                   # changed by something else since
    store.save_file(DIE, CONFIG, "procurement.json", rows)
    r = c.post(f"{URL}/orders/{o['id']}/revert", headers=h, json={"reason": "mistake"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "rows_changed" and "pt_cover" in r.json()["detail"]["message"]
    assert detail(env, o["id"])["status"] == "ordered" and proc("pt_shaft")["supplier"] != "Old Supplier"           # nothing was reverted
    rows = store.load_file(DIE, CONFIG, "procurement.json")
    for r in rows["rows"]:
        if r["part_id"] == "pt_cover":
            r["supplier"] = detail(env, o["id"])["supplier"]["name"]
    store.save_file(DIE, CONFIG, "procurement.json", rows)
    assert c.post(f"{URL}/orders/{o['id']}/receive", headers=h, json={"part_id": "pt_shaft", "qty": 1}).status_code == 200
    r = c.post(f"{URL}/orders/{o['id']}/revert", headers=h, json={"reason": "mistake"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "received"
    o2 = mk(env, ["pt_lam"])
    c.post(f"{URL}/orders/{o2['id']}/ordered", headers=h, json={})
    c.post(f"{URL}/orders/{o2['id']}/paid", headers=h, json={})
    assert c.post(f"{URL}/orders/{o2['id']}/revert", headers=h, json={"reason": "mistake"}).json()["detail"]["code"] == "not_revertable"
    o3 = mk(env, ["pt_bolt"])
    assert c.post(f"{URL}/orders/{o3['id']}/revert", headers=h, json={"reason": "mistake"}).json()["detail"]["code"] == "not_revertable"      # a draft
    assert c.post(f"{URL}/orders/{o['id']}/revert", headers=env["oem_nda"], json={"reason": "x"}).status_code == 403


def test_an_order_placed_before_the_undo_record_existed_is_reverted_from_its_audit(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft", "pt_cover"])
    c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={"ordered_on": "2026-11-30"})
    doc = store.load_file(DIE, CONFIG, "orders.json")
    for x in doc["orders"]:
        x.pop("placed_changes", None)                                                         # as an order made by the previous build
    store.save_file(DIE, CONFIG, "orders.json", doc)
    r = c.post(f"{URL}/orders/{o['id']}/revert", headers=h, json={"reason": "test order"})
    assert r.status_code == 200, r.text
    assert proc("pt_shaft")["supplier"] == "Old Supplier" and proc("pt_shaft")["po_number"] == "" and not proc("pt_shaft").get("ordered_on")
    assert proc("pt_cover")["supplier"] == "generic machining ltd" and detail(env, o["id"])["status"] == "draft"
