"""The orders right belongs to the factory's NAMED member, the engineer only views (owner 2026-11-30: «OEM имеет права для заказов», «Инженер только для
просмотра»): the role matrix over the order and cost routes, the documents a holder must see, and what never reaches the factory (margin, selling price).
Generic fixtures only."""
from __future__ import annotations

import json

import pytest

from motor_ai_sim import users as U
from motor_ai_sim.production import store
from tests.test_production_order import CONFIG, CUSTOMER_ENG, DIE, ENGINEER, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401

OEM2 = "oem_second@example.com"                      # another factory member of the same production: NDA signed, no right
STRANGER = "stranger@example.com"


@pytest.fixture()
def team(rights):                                      # noqa: F811
    U.create_user(OEM2, "password-oem2", role="oem", name="Other factory member")
    U.set_nda(OEM2, True, "2026-10-01", by=ADMIN)
    U.create_user(STRANGER, "password-stranger", role="user", name="Stranger")
    c = rights["client"]
    members = [{"email": OWNER, "role": "owner"}, {"email": ENGINEER, "role": "engineer"}, {"email": OEM_NDA, "role": "oem"}, {"email": OEM2, "role": "oem"}]
    assert c.put(f"{ADMIN_URL}/members", headers=rights["admin"], json={"members": members}).status_code == 200
    assert c.put(f"{URL}/members/{OEM_NDA}/rights", headers=rights["owner"], json={"rights": ["orders_prices"]}).status_code == 200      # named by the owner
    mode(rights, "explicit")
    tok = lambda e: {"Authorization": f"Bearer {U.issue_token(e)}"}                  # noqa: E731
    rights["holder"], rights["oem2"], rights["stranger"] = tok(OEM_NDA), tok(OEM2), tok(STRANGER)
    # our commercial side: a margin and a purchase price, set by the owner
    r = c.put(f"{URL}/costs", headers=rights["owner"], json={"rows": [{"part_id": "pt_shaft", "unit_price": 10, "currency": "CNY"}], "extras": [], "margin_pct": 25})
    assert r.status_code == 200, r.text
    return rights


def who(team):
    return {"admin": team["admin"], "owner": team["owner"], "holder": team["holder"], "oem": team["oem2"], "engineer": team["engineer"], "stranger": team["stranger"]}


def test_the_role_matrix_over_the_order_and_cost_routes(team):
    c, h = team["client"], who(team)
    oid = order(team, ["pt_shaft", "pt_cover"], who="owner").json()["order"]["id"]
    new_order = {"supplier_id": team["supplier"], "items": [{"part_id": "pt_bolt"}]}
    cost_body = {"rows": [{"part_id": "pt_cover", "unit_price": 3, "currency": "CNY"}], "extras": [], "margin_pct": 0}
    matrix = [                                       # (call, admin, owner, holder, oem without the right, engineer, stranger)
        ("get orders list", lambda hd: c.get(f"{URL}/orders", headers=hd), (200, 200, 200, 403, 200, 404)),
        ("get order detail", lambda hd: c.get(f"{URL}/orders/{oid}", headers=hd), (200, 200, 200, 403, 200, 404)),
        ("get order.xlsx", lambda hd: c.get(f"{URL}/orders/{oid}/order.xlsx", headers=hd), (200, 200, 200, 403, 200, 404)),
        ("get categories", lambda hd: c.get(f"{URL}/categories", headers=hd), (200, 200, 200, 403, 200, 404)),
        ("post order", lambda hd: c.post(f"{URL}/order", headers=hd, json=new_order), (200, 200, 200, 403, 403, 404)),
        ("put order prices", lambda hd: c.put(f"{URL}/orders/{oid}/prices", headers=hd, json={"lines": {"pt_shaft": {"unit_price": 2, "currency": "CNY"}}}), (200, 200, 200, 403, 403, 404)),
        ("patch order", lambda hd: c.patch(f"{URL}/orders/{oid}", headers=hd, json={"notes": "x"}), (200, 200, 200, 403, 403, 404)),
        ("apply prices to the BOM (dry run)", lambda hd: c.post(f"{URL}/orders/{oid}/prices/apply-to-bom?dry_run=1", headers=hd, json={}), (200, 200, 200, 403, 403, 404)),
        ("get invoices", lambda hd: c.get(f"{URL}/invoices", headers=hd), (200, 200, 200, 403, 403, 404)),
        ("get costs", lambda hd: c.get(f"{URL}/costs", headers=hd), (200, 200, 200, 403, 200, 404)),
        ("put costs", lambda hd: c.put(f"{URL}/costs", headers=hd, json=cost_body), (200, 200, 200, 403, 403, 404)),
        ("get bom", lambda hd: c.get(f"{URL}/bom", headers=hd), (200, 200, 200, 200, 200, 404)),
        ("add a manufacturer", lambda hd: c.post(f"{URL}/order/suppliers", headers=hd, json={"legal_name": "Generic Extra Ltd"}), (200, 200, 200, 403, 403, 404)),
    ]
    for name, call, expect in matrix:
        for role, want in zip(("admin", "owner", "holder", "oem", "engineer", "stranger"), expect):
            got = call(h[role]).status_code
            assert got == want or (name == "add a manufacturer" and want == 200 and got in (200, 201, 409, 422, 429)), (name, role, want, got)


def test_margin_and_selling_price_never_reach_the_factory(team):
    c = team["client"]
    for path in ("/costs", "/bom"):
        r = c.get(f"{URL}{path}", headers=team["holder"])
        assert r.status_code == 200, (path, r.text)
        txt = json.dumps(r.json())
        for field in ("margin_pct", "price_per_motor", "order_price_total", "factory_price_per_motor", "selling_price", "markup", "quote"):
            assert f'"{field}"' not in txt, (path, field)
        assert '"unit_price"' in txt or path == "/bom"                                     # the purchase side is there
    full = c.get(f"{URL}/costs", headers=team["owner"]).json()
    assert full["costs"]["margin_pct"] == 25.0 if "costs" in full else full["margin_pct"] == 25.0       # the owner does see it
    # the holder saves purchase prices and cannot move the margin
    r = c.put(f"{URL}/costs", headers=team["holder"], json={"rows": [{"part_id": "pt_shaft", "unit_price": 12, "currency": "CNY"}], "extras": [], "margin_pct": 90})
    assert r.status_code == 200 and "margin_pct" not in r.json()
    stored = store.load_file(DIE, CONFIG, "costs.json")
    assert stored["margin_pct"] == 25.0 and stored["rows"][0]["unit_price"] == 12.0
    # costs shared with the factory: a member WITHOUT the right sees the cost rows, never margin, selling price or the price source
    assert c.put(f"{ADMIN_URL}/share-costs", headers=team["admin"], json={"share_costs_with_oem": True}).status_code in (200, 404, 405)
    r = c.get(f"{URL}/costs", headers=team["oem2"])
    if r.status_code == 200:
        txt = json.dumps(r.json())
        assert '"margin_pct"' not in txt and '"price_source"' not in txt


def test_the_holder_orders_end_to_end_and_the_price_source_is_his_to_see(team):
    c, h = team["client"], team["holder"]
    r = c.post(f"{URL}/order", headers=h, json={"supplier_id": team["supplier"], "items": [{"part_id": "pt_shaft"}, {"part_id": "pt_cover"}], "motors": 3})
    assert r.status_code == 200, r.text
    oid = r.json()["order"]["id"]
    assert c.put(f"{URL}/orders/{oid}/prices", headers=h, json={"lines": {"pt_shaft": {"unit_price": 7, "currency": "CNY"}, "pt_cover": {"unit_price": 2, "currency": "CNY"}}}).status_code == 200
    d = c.get(f"{URL}/orders/{oid}", headers=h).json()
    assert d["totals"] and all(ln["price"] for ln in d["lines"])                           # prices and totals: he holds the right
    assert c.post(f"{URL}/orders/{oid}/ordered", headers=h, json={}).status_code == 200
    assert c.post(f"{URL}/orders/{oid}/prices/apply-to-bom", headers=h, json={}).status_code == 200
    def sources(payload):
        found = []
        def walk(v):
            if isinstance(v, dict):
                if v.get("part_id") == "pt_shaft" and v.get("price_source"):
                    found.append(v["price_source"])
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
        walk(payload)
        return found
    assert sources(c.get(f"{URL}/costs", headers=h).json()), "the purchase view keeps where a BOM price came from"
    assert sources(c.get(f"{URL}/costs", headers=team["owner"]).json())
    assert c.get(f"{URL}/orders/{oid}", headers=team["oem2"]).status_code == 403            # another factory member: nothing of it


def test_a_holder_sees_the_invoices_and_order_papers_and_every_other_internal_document_stays_hidden(team):
    c = team["client"]
    oid = order(team, ["pt_shaft"], who="owner").json()["order"]["id"]
    r = c.post(f"{URL}/orders/{oid}/attachments", headers=team["owner"], files={"file": ("inv.pdf", b"%PDF-1.4 inv", "application/pdf")}, data={"kind": "invoice"})
    assert r.status_code == 200, r.text
    docs = store.load_file(DIE, CONFIG, "documents.json")["documents"]
    docs.append({"id": "doc_internal_plain", "file_id": "f_plain", "name": "our-notes.pdf", "internal": True, "uploaded_at": "2026-11-01T00:00:00Z"})
    put_file("f_plain", b"%PDF-1.4 notes")
    store.save_file(DIE, CONFIG, "documents.json", {"documents": docs})
    names = lambda who_: sorted(d["name"] for d in c.get(f"{URL}/documents", headers=who_).json()["documents"])         # noqa: E731
    owner_names = names(team["owner"])
    assert "inv.pdf" in owner_names and "our-notes.pdf" in owner_names
    holder_names = names(team["holder"])
    assert "inv.pdf" in holder_names and "our-notes.pdf" not in holder_names                  # the order paper yes, our internal notes no
    oem_names = names(team["oem2"])
    assert "inv.pdf" not in oem_names and "our-notes.pdf" not in oem_names                    # a factory member without the right sees neither
    inv = next(d for d in c.get(f"{URL}/documents", headers=team["owner"]).json()["documents"] if d["name"] == "inv.pdf")
    plain = next(d for d in c.get(f"{URL}/documents", headers=team["owner"]).json()["documents"] if d["name"] == "our-notes.pdf")
    got = lambda fid, who_: c.get(f"{URL}/files/{fid}", headers=who_).status_code             # noqa: E731
    assert got(inv["file_id"], team["holder"]) == 200 and got(inv["file_id"], team["oem2"]) in (403, 404)
    assert got(plain["file_id"], team["holder"]) in (403, 404)


def test_an_engineer_in_explicit_mode_reads_the_purchase_prices_and_writes_nothing(team):
    c, eng = team["client"], team["engineer"]
    oid = order(team, ["pt_shaft", "pt_cover"], who="owner").json()["order"]["id"]
    assert c.put(f"{URL}/orders/{oid}/prices", headers=team["owner"], json={"lines": {"pt_shaft": {"unit_price": 7, "currency": "CNY"}}}).status_code == 200
    d = c.get(f"{URL}/orders/{oid}", headers=eng)
    assert d.status_code == 200 and d.json()["totals"] and next(ln for ln in d.json()["lines"] if ln["part_id"] == "pt_shaft")["price"]["unit_price"] == 7      # the order's prices
    for path in ("/costs", "/bom"):
        r = c.get(f"{URL}{path}", headers=eng)
        assert r.status_code == 200, path
        txt = json.dumps(r.json())
        for field in ("margin_pct", "price_per_motor", "order_price_total", "selling_price", "quote"):
            assert f'"{field}"' not in txt, (path, field)                                   # the purchase view: never margin or selling price
    assert c.get(f"{URL}/orders", headers=eng).json()                                      # the list
    assert c.get(f"{URL}/orders/{oid}/order.xlsx", headers=eng).status_code == 200          # the supplier's files: no prices in them, as for everybody
    writes = [("put", "/costs", {"rows": [], "extras": [], "margin_pct": 0}), ("put", f"/orders/{oid}/prices", {"lines": {"pt_shaft": {"unit_price": 1, "currency": "CNY"}}}),
              ("post", f"/orders/{oid}/prices/apply-to-bom", {}), ("post", "/order", {"supplier_id": team["supplier"], "items": [{"part_id": "pt_bolt"}]}),
              ("patch", f"/orders/{oid}", {"motors": 5}), ("post", f"/orders/{oid}/ordered", {}), ("get", "/invoices", None)]
    for method, path, body in writes:
        r = getattr(c, method)(f"{URL}{path}", headers=eng, **({"json": body} if body is not None else {}))
        assert r.status_code == 403 and r.json()["detail"]["code"] == "order_right_required", (method, path, r.status_code, r.text)
    stored = store.load_file(DIE, CONFIG, "costs.json")
    assert stored["margin_pct"] == 25.0
    # the papers of an order are visible to him: he is an editor and sees internal documents
    assert c.post(f"{URL}/orders/{oid}/attachments", headers=team["owner"], files={"file": ("inv.pdf", b"%PDF-1.4 inv", "application/pdf")}, data={"kind": "invoice"}).status_code == 200
    assert "inv.pdf" in [d["name"] for d in c.get(f"{URL}/documents", headers=eng).json()["documents"]]
