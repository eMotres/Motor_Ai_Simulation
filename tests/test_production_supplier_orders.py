"""The category-scoped supplier and the orders placed with his company (owner 2026-12-16).

Pinned, on the synthetic production of ``test_production_category_scope`` (CNC suppliers SUP and SUP2, limited to ``cnc``):

* a factory member row carries a "Supplier company" (``company_id``, a Directory company), set by an admin and audited; an unknown id or a
  company on a non-factory row is refused; a bulk write that does not mention it keeps it; without it, his CONFIRMED Directory affiliation is
  his company;
* ``GET …/offers/orders`` lists the PLACED orders (ordered / paid) of his own company only - not a draft, not a cancelled order, not another
  supplier's - with every line, also a part outside his categories, each line with his quote state and the count of lines without a valid
  quote; none of our prices, no internal note, no other member;
* he quotes every line of his own placed orders, also a part outside his categories; that opens only the quote - the part's files, thread
  and BOM row stay hidden; once the order is cancelled the part is closed again;
* "My parts" carries, per production, his orders with the count of lines still without his price.
Synthetic data only."""
from __future__ import annotations

import json

import pytest

from test_production_category_scope import ADMIN, C, D, ENG, F, OEM, P, SUP, SUP2, env as _scope_env  # noqa: F401

Q = {"breaks": [{"qty": 10, "unit_price": 30.0}], "currency": "CNY", "lead_time_days": 20, "valid_until": "2099-01-31"}
ADMIN_P = f"/api/admin/production/{D}/{C}"


def _line(pid: str, pos: int, name: str, qty: int) -> dict:
    return {"part_id": pid, "position": pos, "name": {"en": name, "zh": name}, "category": "cnc", "material": {"en": "", "zh": ""},
            "spec": {"en": "", "zh": ""}, "coating": {"en": "", "zh": ""}, "revision": "A", "qty": qty, "qty_per_motor": 1,
            "files": {"drawing": [{"file_id": F["MagDrw"], "name": "Magnet_M1_drawing_revA.pdf", "sha256": "f" * 64}]}}


@pytest.fixture()
def env(_scope_env, tmp_path, monkeypatch):
    """The scope fixture, a Directory with two supplier companies, SUP's member row linked to the first, and orders."""
    from motor_ai_sim.directory import service
    from motor_ai_sim.production import store
    monkeypatch.setenv("MOTRES_DIRECTORY_ROOT", str(tmp_path / "directory"))
    client, h = _scope_env
    a = service.create_company({"legal_name": "Alpha Machining Ltd", "country": "CN", "email": "sales@alpha.example.com"})
    b = service.create_company({"legal_name": "Beta Machining Ltd", "country": "CN"})
    r = client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP, "role": "oem", "company_id": a["id"]})
    assert r.status_code == 200, r.text
    sup = {"id": a["id"], "name": "Alpha Machining Ltd"}
    store.save_file(D, C, "orders.json", {"orders": [
        {"id": "or_1", "number": "PO-2026-001", "status": "ordered", "placed_on": "2026-12-16", "supplier": sup, "motors": 10,
         "notes": "internal: margin is thin", "supplier_note": "anodise grey", "created_by": ENG,
         "lines": [_line("pt_cnc1", 1, "Housing", 10), _line("pt_mag", 2, "Bearing 6002", 20)]},
        {"id": "or_2", "number": "PO-2026-002", "status": "draft", "supplier": sup, "lines": [_line("pt_none", 1, "End cap", 5)]},
        {"id": "or_3", "number": "PO-2026-003", "status": "cancelled", "supplier": sup, "lines": [_line("pt_none", 1, "End cap", 5)]},
        {"id": "or_4", "number": "PO-2026-004", "status": "paid", "placed_on": "2026-12-10", "supplier": {"id": b["id"], "name": "Beta"},
         "lines": [_line("pt_cnc2", 1, "Shaft", 10)]},
    ]})
    store.save_file(D, C, "order_prices.json", {"orders": {"or_1": {"pt_cnc1": {"unit_price": 77.7, "currency": "CNY"}}}})
    return client, h, a, b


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


def test_he_sees_the_placed_orders_of_his_company_only(env):
    client, h, a, _b = env
    r = client.get(P + "/offers/orders", headers=h[SUP])
    assert r.status_code == 200, r.text
    orders = r.json()["orders"]
    assert [o["number"] for o in orders] == ["PO-2026-001"]                       # no draft, no cancelled order, not Beta's
    o = orders[0]
    assert [ln["part_id"] for ln in o["lines"]] == ["pt_cnc1", "pt_mag"]           # the bearing outside his categories is listed too
    assert o["unpriced"] == 2 and {ln["state"] for ln in o["lines"]} == {"not_quoted"}
    assert o["supplier_note"] == "anodise grey"
    text = json.dumps(r.json())
    assert "77.7" not in text and "margin" not in text and ENG not in text and "sha256" not in text and F["MagDrw"] not in text
    assert not ({"price", "totals", "notes", "files", "created_by", "history"} & _keys(r.json()))
    # SUP2 has no company: no order; an unscoped factory member and a stranger get the route closed
    assert client.get(P + "/offers/orders", headers=h[SUP2]).json() == {"orders": []}
    assert client.get(P + "/offers/orders", headers=h[OEM]).status_code == 404


def test_he_quotes_every_line_of_his_order_and_nothing_else_opens(env):
    from motor_ai_sim.production import store
    client, h, _a, _b = env
    assert client.put(P + "/offers/mine/pt_mag", headers=h[SUP], json=Q).status_code == 200      # a line outside his categories
    assert client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q).status_code == 200
    o = client.get(P + "/offers/orders", headers=h[SUP]).json()["orders"][0]
    assert o["unpriced"] == 0 and {ln["state"] for ln in o["lines"]} == {"quoted"}
    mine = client.get(P + "/offers/mine", headers=h[SUP]).json()["parts"]
    assert [(p["id"], p.get("from_order", False)) for p in mine] == [("pt_cnc1", False), ("pt_cnc2", False), ("pt_mag", True)]
    up = client.post(P + "/offers/mine/pt_mag/file", headers=h[SUP], files={"file": ("quote.pdf", b"%PDF-1.4 q", "application/pdf")})
    assert up.status_code == 200, up.text
    assert client.get(P + "/offers/mine/pt_mag/file", headers=h[SUP]).content == b"%PDF-1.4 q"
    # only the quote opened: the magnet's drawing, thread and BOM row stay hidden
    assert client.get(P + "/files/" + F["MagDrw"], headers=h[SUP]).status_code == 404
    assert "th_m" not in {t["id"] for t in client.get(P + "/threads", headers=h[SUP]).json()["threads"]}
    assert client.post(P + "/threads/th_m/messages", headers=h[SUP], json={"text": {"en": "x"}}).status_code == 404
    assert "pt_mag" not in {r.get("part_id") for r in client.get(P + "/bom", headers=h[SUP]).json().get("rows", [])}
    assert "pt_mag" not in {p.get("id") for p in client.get(P + "/parts", headers=h[SUP]).json().get("parts", [])}
    # a draft's or another supplier's line is not his to quote; SUP2 (no company) cannot quote the bearing
    assert client.put(P + "/offers/mine/pt_none", headers=h[SUP], json=Q).status_code == 404
    assert client.put(P + "/offers/mine/pt_mag", headers=h[SUP2], json=Q).status_code == 404
    # the order cancelled: the bearing is closed again (his old quote stays ours to read, he can no longer change it)
    store.mutate_file(D, C, "orders.json", lambda d: d["orders"][0].update(status="cancelled"))
    assert client.put(P + "/offers/mine/pt_mag", headers=h[SUP], json=Q).status_code == 404
    assert client.get(P + "/offers/orders", headers=h[SUP]).json() == {"orders": []}
    assert "pt_mag" in {p["part_id"] for p in client.get(P + "/offers", headers=h[ADMIN]).json()["parts"] if p.get("offers")}


def test_my_parts_lights_up_an_order_without_his_prices(env):
    client, h, _a, _b = env
    mp = client.get("/api/production/my-parts", headers=h[SUP]).json()["productions"][0]
    assert mp["orders"] == [{"id": "or_1", "number": "PO-2026-001", "status": "ordered", "placed_on": "2026-12-16", "unpriced": 2, "pending": 0,
                             "submitted_at": None, "lines": 2}]
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "valid_until": "2001-01-01"})     # an expired quote is no price
    client.put(P + "/offers/mine/pt_mag", headers=h[SUP], json=Q)
    assert client.get("/api/production/my-parts", headers=h[SUP]).json()["productions"][0]["orders"][0]["unpriced"] == 1
    assert client.get("/api/production/my-parts", headers=h[SUP2]).json()["productions"][0]["orders"] == []


def test_admin_sets_the_supplier_company(env):
    from motor_ai_sim.production import store
    client, h, a, b = env
    rows = {m["email"]: m for m in store.load_file(D, C, "production.json")["members"]}
    assert rows[SUP]["company_id"] == a["id"] and rows[SUP]["categories"] == ["cnc"] and "company_id" not in rows[SUP2]
    lines = [json.loads(x) for x in store.audit_path(D, C).read_text(encoding="utf-8").splitlines() if x.strip()]
    audit = [e for e in lines if e.get("entity") == "members" and e.get("entity_id") == SUP]
    assert audit[-1]["snapshot"]["company_id"] == {"old": None, "new": a["id"]}
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP2, "role": "oem", "company_id": "co_nope"}).status_code == 422
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": ENG, "role": "engineer", "company_id": a["id"]}).status_code == 422
    # a bulk write that does not mention it keeps it (and the scope); null removes it
    members = [{"email": m["email"], "role": m["role"]} for m in store.load_file(D, C, "production.json")["members"]]
    assert client.put(ADMIN_P + "/members", headers=h[ADMIN], json={"members": members}).status_code == 200
    rows = {m["email"]: m for m in store.load_file(D, C, "production.json")["members"]}
    assert rows[SUP]["company_id"] == a["id"] and rows[SUP]["categories"] == ["cnc"]
    bad = [{**m, "company_id": "co_nope"} if m["email"] == SUP else m for m in members]
    assert client.put(ADMIN_P + "/members", headers=h[ADMIN], json={"members": bad}).status_code == 422
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP, "role": "oem", "company_id": None}).status_code == 200
    rows = {m["email"]: m for m in store.load_file(D, C, "production.json")["members"]}
    assert "company_id" not in rows[SUP] and rows[SUP]["categories"] == ["cnc"]
    assert client.get(P + "/offers/orders", headers=h[SUP]).json() == {"orders": []}
    # his own production header still names no company and no other member
    head = client.get(P, headers=h[SUP]).json()
    assert [m["email"] for m in head["members"]] == [SUP] and "company_id" not in json.dumps(head)


def test_a_confirmed_directory_affiliation_is_his_company_when_the_field_is_empty(env):
    from motor_ai_sim.directory import service
    client, h, _a, b = env
    assert client.get(P + "/offers/orders", headers=h[SUP2]).json() == {"orders": []}
    aff = service.add_person_to_company_by_email(b["id"], SUP2, name="Cnc supplier two")["affiliation"]
    if aff.get("status") != "confirmed":
        service.confirm_affiliation(aff["id"])
    assert [o["number"] for o in client.get(P + "/offers/orders", headers=h[SUP2]).json()["orders"]] == ["PO-2026-004"]
    assert client.put(P + "/offers/mine/pt_cnc2", headers=h[SUP2], json=Q).status_code == 200
    # an explicit field wins over the affiliation
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP2, "role": "oem", "company_id": _a["id"]}).status_code == 200
    assert [o["number"] for o in client.get(P + "/offers/orders", headers=h[SUP2]).json()["orders"]] == ["PO-2026-001"]


def test_setting_the_company_keeps_an_unscoped_factory_members_rights(env):
    from motor_ai_sim.production import store
    client, h, a, _b = env
    def grant(d):
        for m in d["members"]:
            if m["email"] == OEM:
                m["rights"] = ["orders_prices"]
    store.mutate_file(D, C, "production.json", grant)
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": OEM, "role": "oem", "company_id": a["id"]}).status_code == 200
    row = next(m for m in store.load_file(D, C, "production.json")["members"] if m["email"] == OEM)
    assert row["rights"] == ["orders_prices"] and row["company_id"] == a["id"] and "categories" not in row
    # a scope still takes the right away (a scoped supplier never holds it)
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": OEM, "role": "oem", "categories": ["cnc"]}).status_code == 200
    row = next(m for m in store.load_file(D, C, "production.json")["members"] if m["email"] == OEM)
    assert "rights" not in row and row["company_id"] == a["id"]
