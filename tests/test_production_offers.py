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


# ── Astra round on #1175 (A1 - A3) and the areas it did not reach ────────────────────────────────────────────────────────────────

import pytest  # noqa: E402


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 1e400, -0.0, 2e9, "NaN", "Infinity"])
def test_a1_non_finite_or_out_of_range_numbers_are_refused_and_nothing_stored(env, bad):
    from motor_ai_sim.production import offers, store
    client, h = env
    import json as _json
    for body in ({**Q, "breaks": [{"qty": 10, "unit_price": bad}]}, {**Q, "breaks": [{"qty": bad, "unit_price": 1.0}]},
                 {**Q, "lead_time_days": bad}, {**Q, "moq": bad}, {**Q, "tooling_nre": bad}):
        if bad == -0.0 and (body.get("tooling_nre") == bad or body.get("lead_time_days") == bad) and isinstance(bad, float):
            continue                                                            # 0 (also written -0) is a valid NRE / lead time; price, qty, MOQ refuse it
        r = client.put(P + "/offers/mine/pt_cnc1", headers={**h[SUP], "Content-Type": "application/json"},
                       content=_json.dumps(body, allow_nan=True))
        assert r.status_code == 422, (bad, body, r.text)
    assert offers.load(D, C)["offers"] == [] and (store.load_file(D, C, offers.FILE) or {}).get("offers", []) == []
    assert client.get(P + "/offers", headers=h[ADMIN]).status_code == 200


def _quote_file(client, h):
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    up = client.post(P + "/offers/mine/pt_cnc1/file", headers=h[SUP], files={"file": ("quote.pdf", b"%PDF-1.4 quote", "application/pdf")})
    assert up.status_code == 200, up.text
    return up.json()["file"]["file_id"]


def test_a2_a_quotation_file_is_never_a_production_file(env):
    from motor_ai_sim.production import store
    client, h = env
    fid = _quote_file(client, h)
    for who in (ADMIN, ENG, OEM, SUP, SUP2):
        assert client.get(P + "/files/" + fid, headers=h[who]).status_code == 404, who
        assert client.get(P + "/files/" + fid + "/model.glb", headers=h[who]).status_code == 404, who
    for who in (ENG, OEM):
        assert fid not in json.dumps(client.get(P + "/documents", headers=h[who]).json())
        assert fid not in json.dumps(client.get(P + "/part_files", headers=h[who]).json())
        zf = zipfile.ZipFile(io.BytesIO(client.get(P + "/documents.zip", headers=h[who]).content))
        assert b"%PDF-1.4 quote" not in b"".join(zf.read(n) for n in zf.namelist())
    z = zipfile.ZipFile(io.BytesIO(client.get("/api/production/my-parts.zip", headers=h[SUP]).content))
    assert b"%PDF-1.4 quote" not in b"".join(z.read(n) for n in z.namelist())
    # attached to a thread or named in a revision by hand: still not served, not listed for him
    store.mutate_file(D, C, "threads.json", lambda d: [t["messages"][0].update(attachments=[{"file_id": fid, "name": "q.pdf"}])
                                                       for t in d["threads"] if t["id"] == "th_c"] and None)
    store.mutate_file(D, C, "revisions.json", lambda d: d["revisions"][0]["files"]["new"].append({"file_id": fid, "part_id": "pt_cnc1", "name": "q.pdf"}) or None)
    assert fid not in json.dumps(client.get(P + "/threads", headers=h[SUP]).json())
    assert fid not in json.dumps(client.get(P + "/revisions", headers=h[SUP]).json())
    assert client.get(P + "/files/" + fid, headers=h[ENG]).status_code == 404
    # the offers routes: his supplier, and the prices right only
    store.mutate_file(D, C, "production.json", lambda d: d.update(order_rights="explicit"))
    oid = client.get(P + "/offers", headers=h[ADMIN]).json()["parts"][0]["offers"][0]["id"]
    assert client.get(P + f"/offers/{oid}/file", headers=h[ADMIN]).status_code == 200
    assert client.get(P + f"/offers/{oid}/file", headers=h[ENG]).status_code == 404       # explicit mode, no right
    assert client.get(P + "/offers/mine/pt_cnc1/file", headers=h[SUP]).status_code == 200
    assert client.get(P + "/offers/mine/pt_cnc1/file", headers=h[SUP2]).status_code == 404
    # replaced and deleted quotations stay in the class
    up2 = client.post(P + "/offers/mine/pt_cnc1/file", headers=h[SUP], files={"file": ("quote2.pdf", b"%PDF-1.4 quote two", "application/pdf")})
    fid2 = up2.json()["file"]["file_id"]
    client.delete(P + "/offers/mine/pt_cnc1", headers=h[SUP])
    for f in (fid, fid2):
        assert client.get(P + "/files/" + f, headers=h[ADMIN]).status_code == 404


def test_a3_a_copied_price_names_no_supplier_to_a_caller_without_the_right(env):
    from motor_ai_sim.production import store
    client, h = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    oid = client.get(P + "/offers", headers=h[ADMIN]).json()["parts"][0]["offers"][0]["id"]
    assert client.post(P + f"/offers/{oid}/copy-to-costs", headers=h[ADMIN], json={"qty": 120}).status_code == 200
    store.mutate_file(D, C, "production.json", lambda d: d.update(order_rights="explicit", share_costs_with_oem=True))

    def src(who, url):
        rows = client.get(url, headers=h[who]).json()
        rows = rows.get("rows") or (rows.get("costs") or {}).get("rows") or []
        return next((r for r in rows if r.get("part_id") == "pt_cnc1"), {})
    adm = src(ADMIN, P + "/costs")
    assert adm["price_source"]["supplier"] == SUP and adm["price_source"]["offer_id"] == oid
    eng = src(ENG, P + "/costs")                                                # explicit mode, no right: the purchase view
    assert eng["unit_price"] == 24.5 and eng["price_source"]["kind"] == "offer"
    assert not ({"supplier", "offer_id", "by"} & set(eng["price_source"])) and SUP not in json.dumps(client.get(P + "/costs", headers=h[ENG]).json())
    assert SUP not in json.dumps(client.get(P + "/bom", headers=h[ENG]).json())
    oem = src(OEM, P + "/costs")                                                # the factory with shared costs: the cost only
    assert "price_source" not in oem and SUP not in json.dumps(client.get(P + "/costs", headers=h[OEM]).json())


def test_copy_currency_and_per_order_rows(env):
    from motor_ai_sim.production import store
    client, h = env
    store.mutate_file(D, C, "bom.json", lambda d: [r.update(per_order=True, fixed_qty=1) for r in d["rows"] if r["part_id"] == "pt_cnc2"] and None)
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "currency": "USD"})
    client.put(P + "/offers/mine/pt_cnc2", headers=h[SUP], json={**Q, "breaks": [{"qty": 1, "unit_price": 900.0}], "currency": "EUR"})
    parts = {p["part_id"]: p for p in client.get(P + "/offers", headers=h[ADMIN]).json()["parts"]}
    for pid, qty in (("pt_cnc1", 10), ("pt_cnc2", 1)):
        oid = parts[pid]["offers"][0]["id"]
        assert client.post(P + f"/offers/{oid}/copy-to-costs", headers=h[ADMIN], json={"qty": qty}).status_code == 200
    rows = {r["part_id"]: r for r in store.load_file(D, C, "costs.json")["rows"]}
    assert rows["pt_cnc1"]["currency"] == "USD" and rows["pt_cnc1"]["unit_price"] == 30.0           # was CNY 12.5: the quote's currency
    assert rows["pt_cnc2"]["currency"] == "EUR" and rows["pt_cnc2"]["unit_price"] == 900.0         # a per-order line: the price as quoted
    assert client.post(P + f"/offers/{parts['pt_cnc1']['offers'][0]['id']}/copy-to-costs", headers=h[ADMIN], json={"qty": "x"}).status_code == 422


def test_my_parts_zip_names_do_not_collide_and_every_file_is_traced(env):
    from motor_ai_sim import model3d
    from motor_ai_sim.production import store

    def same_names(d):
        for p in d["parts"]:
            if p["id"] == "pt_cnc2":
                p["drawing_files"] = [{"file_id": F["CncDoc"], "name": "Housing_M1_drawing_revA.pdf"}]
    store.mutate_file(D, C, "parts.json", same_names)
    client, h = env
    z = client.get("/api/production/my-parts.zip", headers=h[SUP])
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert len(names) == len(set(n.lower() for n in names))
    log = [json.loads(x) for x in model3d.download_log_path().read_text().splitlines()]
    assert len([x for x in log if x.get("kind") == "my_parts_zip"]) == len(names)


def test_note_and_file_name_are_stored_as_text_and_the_download_name_is_safe(env):
    client, h = env
    note = '=HYPERLINK("http://x","y") <script>alert(1)</script>'
    r = client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "note": note})
    assert r.status_code == 200 and r.json()["note"] == note                    # plain text; the UI renders it as text
    client.post(P + "/offers/mine/pt_cnc1/file", headers=h[SUP], files={"file": ('=cmd|" x".pdf', b"%PDF-1.4 q", "application/pdf")})
    d = client.get(P + "/offers/mine/pt_cnc1/file", headers=h[SUP]).headers["content-disposition"]
    ascii_part = d.split("filename*=")[0]
    assert ascii_part.count('"') == 2 and "\n" not in d and "\r" not in d
