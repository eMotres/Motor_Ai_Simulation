"""Supplier quotes ("offers") and "My parts" of a category-scoped supplier (owner 2026-12-15, TASK_oem_category_scope_and_quotes PR B).

Pinned: the supplier writes, reads and deletes only HIS quotes, only for his parts; two suppliers on one part never see each other's; no
cost row, order price, margin, selling price or other supplier's key in anything he receives; our side (admin, owner, the orders right)
sees every quote side by side with a change log and copies a break into the cost row with the quote as its source; an engineer without
the right sees only the quote state; "My parts" lists his parts of every production with files and state, and its zip carries only his
files, behind the NDA gate.  Same synthetic production as ``test_production_category_scope``."""
from __future__ import annotations

import io
import json
import zipfile

from test_production_category_scope import ADMIN, C, D, ENG, F, OEM, P, SUP, SUP2, env  # noqa: F401 - the fixture

Q = {"breaks": [{"qty": 10, "unit_price": 30.0}, {"qty": 100, "unit_price": 24.5}], "currency": "CNY", "lead_time_days": 20,
     "moq": 10, "tooling_nre": 500, "valid_until": "2099-01-31", "note": "anodised included"}
FORBIDDEN_KEYS = {"margin_pct", "margin", "price_per_motor", "order_price_total", "selling_price", "sale_price", "price_source",
                  "supplier_key", "costs", "summary", "line_total", "log"}


def _keys(v, out=None):
    out = set() if out is None else out
    if isinstance(v, dict):
        for k, x in v.items():
            out.add(k)
            _keys(x, out)
    elif isinstance(v, list):
        for x in v:
            _keys(x, out)
    return out


def test_supplier_writes_only_his_quotes_for_his_parts(env):
    client, h = env
    r = client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "quoted" and r.json()["breaks"][1]["unit_price"] == 24.5
    assert client.put(P + "/offers/mine/pt_mag", headers=h[SUP], json=Q).status_code == 404
    assert client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "currency": "GBP"}).status_code == 422
    assert client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "breaks": [{"qty": 100, "unit_price": 1}, {"qty": 10, "unit_price": 2}]}).status_code == 422
    assert client.put(P + "/offers/mine/pt_cnc1", headers=h[OEM], json=Q).status_code == 404       # an unscoped factory member: no quote route
    mine = client.get(P + "/offers/mine", headers=h[SUP]).json()
    assert [p["id"] for p in mine["parts"]] == ["pt_cnc1", "pt_cnc2"]
    assert mine["parts"][0]["state"] == "quoted" and mine["parts"][1]["state"] == "not_quoted"
    assert mine["parts"][0]["qty_per_motor"] == 1 and mine["parts"][0]["order_total"] == 10
    assert client.delete(P + "/offers/mine/pt_cnc1", headers=h[SUP]).status_code == 200
    assert client.get(P + "/offers/mine", headers=h[SUP]).json()["parts"][0]["state"] == "not_quoted"


def test_two_suppliers_on_one_part_and_no_money_in_his_payloads(env):
    client, h = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP2], json={**Q, "breaks": [{"qty": 10, "unit_price": 99.0}]})
    for who, own in ((SUP, 30.0), (SUP2, 99.0)):
        mine = client.get(P + "/offers/mine", headers=h[who]).json()
        offer = mine["parts"][0]["offer"]
        assert offer["breaks"][0]["unit_price"] == own
        text = json.dumps(mine)
        assert ("99.0" in text) == (who == SUP2) and ("24.5" in text) == (who == SUP)
    payloads = [client.get(u, headers=h[SUP]).json() for u in (P, P + "/parts", P + "/bom", P + "/offers/mine", "/api/production/my-parts")]
    for pl in payloads:
        assert not (_keys(pl) & FORBIDDEN_KEYS), _keys(pl) & FORBIDDEN_KEYS
        assert "12.5" not in json.dumps(pl)                                                       # our cost row of the part
    assert client.get(P + "/offers", headers=h[SUP]).status_code == 404


def test_our_side_sees_all_and_copies_one_into_the_cost_row(env):
    from motor_ai_sim.production import store
    client, h = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "lead_time_days": 25})
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP2], json={**Q, "breaks": [{"qty": 10, "unit_price": 99.0}]})
    full = client.get(P + "/offers", headers=h[ADMIN]).json()
    row = next(p for p in full["parts"] if p["part_id"] == "pt_cnc1")
    assert full["prices"] is True and len(row["offers"]) == 2 and {o["supplier"] for o in row["offers"]} == {SUP, SUP2}
    upd = [x for x in full["log"] if x["action"] == "update"]
    assert upd and upd[-1]["old"]["lead_time_days"] == 20 and upd[-1]["new"]["lead_time_days"] == 25
    mine = next(o for o in row["offers"] if o["supplier"] == SUP)
    assert client.post(P + f"/offers/{mine['id']}/copy-to-costs", headers=h[ADMIN], json={"qty": 5}).status_code == 422
    r = client.post(P + f"/offers/{mine['id']}/copy-to-costs", headers=h[ADMIN], json={"qty": 120})
    assert r.status_code == 200, r.text
    cost = next(x for x in store.load_file(D, C, "costs.json")["rows"] if x["part_id"] == "pt_cnc1")
    assert cost["unit_price"] == 24.5 and cost["currency"] == "CNY"
    assert cost["price_source"]["kind"] == "offer" and cost["price_source"]["offer_id"] == mine["id"] and cost["price_source"]["qty_break"] == 100
    # an engineer without the orders right (explicit mode): the state only, no number, no supplier
    store.mutate_file(D, C, "production.json", lambda d: d.update(order_rights="explicit"))
    eng = client.get(P + "/offers", headers=h[ENG]).json()
    assert eng["prices"] is False and "log" not in eng
    e_row = next(p for p in eng["parts"] if p["part_id"] == "pt_cnc1")
    assert e_row == {"part_id": "pt_cnc1", "name": e_row["name"], "state": "quoted", "count": 2}
    assert client.post(P + f"/offers/{mine['id']}/copy-to-costs", headers=h[ENG], json={"qty": 120}).status_code == 404
    assert client.get(P + "/offers", headers=h[OEM]).status_code == 404


def test_quotation_file(env):
    client, h = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    up = client.post(P + "/offers/mine/pt_cnc1/file", headers=h[SUP], files={"file": ("quote.pdf", b"%PDF-1.4 quote", "application/pdf")})
    assert up.status_code == 200, up.text
    assert client.get(P + "/offers/mine/pt_cnc1/file", headers=h[SUP]).content == b"%PDF-1.4 quote"
    assert client.get(P + "/offers/mine/pt_cnc1/file", headers=h[SUP2]).status_code == 404
    oid = client.get(P + "/offers", headers=h[ADMIN]).json()["parts"][0]["offers"][0]["id"]
    assert client.get(P + f"/offers/{oid}/file", headers=h[ADMIN]).content == b"%PDF-1.4 quote"
    fid = up.json()["file"]["file_id"]
    assert client.get(P + "/files/" + fid, headers=h[OEM]).status_code in (200, 404)                  # not listed for anybody
    assert all(d.get("file_id") != fid for d in client.get(P + "/documents", headers=h[OEM]).json()["documents"])


def test_my_parts_and_zip(env):
    from motor_ai_sim import users as U
    client, h = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "valid_until": "2001-01-01"})
    mp = client.get("/api/production/my-parts", headers=h[SUP]).json()["productions"]
    assert len(mp) == 1 and mp[0]["nda"]["ok"] is True and [m["email"] for m in mp[0]["members"]] == [SUP]
    parts = {p["id"]: p for p in mp[0]["parts"]}
    assert set(parts) == {"pt_cnc1", "pt_cnc2"} and parts["pt_cnc1"]["state"] == "expired"
    assert {f["file_id"] for f in parts["pt_cnc1"]["files"]} == {F["CncDrw"], F["CncStp"], F["CncDoc"]}
    z = client.get("/api/production/my-parts.zip", headers=h[SUP])
    assert z.status_code == 200
    blob = b"".join(zipfile.ZipFile(io.BytesIO(z.content)).read(n) for n in zipfile.ZipFile(io.BytesIO(z.content)).namelist())
    assert F["CncDrw"].encode() in blob and F["MagDrw"].encode() not in blob and F["CncInt"].encode() not in blob
    assert client.get("/api/production/my-parts", headers=h[OEM]).json()["productions"] == []
    assert client.get("/api/production/my-parts.zip", headers=h[OEM]).status_code == 404
    U.set_nda(SUP, False, None, by=ADMIN)
    mp = client.get("/api/production/my-parts", headers=h[SUP]).json()["productions"]
    assert mp[0]["nda"]["ok"] is False and "parts" not in mp[0]
    assert client.get("/api/production/my-parts.zip", headers=h[SUP]).status_code == 404


def test_my_parts_follows_the_file_rule(env):
    """A STEP also linked to a hidden part, or an assembly drawing, is not in his My parts list nor in its zip (review F3)."""
    from test_production_category_scope import ASM, SHARED, _extra
    client, h = env
    _extra()
    mp = client.get("/api/production/my-parts", headers=h[SUP]).json()["productions"][0]
    ids = {f["file_id"] for p in mp["parts"] for f in p["files"]}
    assert SHARED not in ids and ASM not in ids and "pt_asm" not in {p["id"] for p in mp["parts"]}
    z = client.get("/api/production/my-parts.zip", headers=h[SUP]).content
    blob = b"".join(zipfile.ZipFile(io.BytesIO(z)).read(n) for n in zipfile.ZipFile(io.BytesIO(z)).namelist())
    assert SHARED.encode() not in blob and ASM.encode() not in blob
