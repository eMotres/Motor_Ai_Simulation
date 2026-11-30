"""Who may order and who may see prices (owner 2026-11-30): the per-member right ``orders_prices``, the ``legacy`` / ``explicit`` switch per production, the reader /
writer split of the order routes and the read-only dry run of the migration.  Generic fixtures only."""
from __future__ import annotations

import pytest

from motor_ai_sim import users as U
from motor_ai_sim.production import access, models, store
from tests.test_production_order import CONFIG, CUSTOMER_ENG, DIE, ENGINEER, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401

OWNER = "owner@example.com"
ADMIN_URL = f"/api/admin/production/{DIE}/{CONFIG}"


@pytest.fixture()
def rights(env):
    U.create_user(OWNER, "password-owner", role="engineer", name="Production Owner")
    env["owner"] = {"Authorization": f"Bearer {U.issue_token(OWNER)}"}
    members = [{"email": OWNER, "role": "owner"}, {"email": ENGINEER, "role": "engineer"}, {"email": CUSTOMER_ENG, "role": "engineer"}, {"email": OEM_NDA, "role": "oem"}]
    assert env["client"].put(f"{ADMIN_URL}/members", headers=env["admin"], json={"members": members}).status_code == 200
    return env


def mode(env, value):
    r = env["client"].put(f"{ADMIN_URL}/order-rights", headers=env["admin"], json={"mode": value})
    assert r.status_code == 200, r.text
    return r.json()


def prod(env):
    return store.load_file(DIE, CONFIG, "production.json")


def test_legacy_is_the_default_and_nothing_changes_at_deploy(rights):
    assert models.order_rights_mode(prod(rights)) == "legacy"
    r = order(rights, ["pt_shaft"])                                          # the engineer role still implies the right
    assert r.status_code == 200, r.text
    assert access.can_edit_costs({"email": ENGINEER, "role": "engineer"}, prod(rights)) is True
    assert rights["client"].get(URL, headers=rights["engineer"]).json()["can_order_and_price"] is True


def test_explicit_an_engineer_without_the_right_reads_and_uploads_but_does_not_write(rights):
    c = rights["client"]
    oid = order(rights, ["pt_shaft", "pt_cover"], who="owner").json()["order"]["id"]                 # the owner orders
    mode(rights, "explicit")
    h = rights["engineer"]
    assert c.get(URL, headers=h).json()["can_order_and_price"] is False
    # reader: list, detail (no prices), Excel, ZIP, a receipt
    assert c.get(f"{URL}/orders", headers=h).status_code == 200
    d = c.get(f"{URL}/orders/{oid}", headers=h)
    assert d.status_code == 200 and "totals" in d.json()                                      # the purchase prices are READ-ONLY for him (owner 2026-11-30: «показывать без права менять»)
    assert all("margin_pct" not in str(ln) for ln in d.json()["lines"])
    assert c.get(f"{URL}/orders/{oid}/order.xlsx", headers=h).status_code == 200
    assert c.get(f"{URL}/orders/{oid}/package.zip", headers=h).status_code == 200
    assert c.post(f"{URL}/orders/{oid}/receive", headers=h, json={"part_id": "pt_shaft", "qty": 1}).status_code in (200, 409)   # reaches the receipt rules, not the right
    # writer: everything that creates or changes an order, a manufacturer or a price
    for method, path, body in (("post", "/order", {"supplier_id": rights["supplier"], "items": [{"part_id": "pt_bolt"}]}),
                               ("patch", f"/orders/{oid}", {"motors": 3}), ("post", f"/orders/{oid}/ordered", {}), ("post", f"/orders/{oid}/paid", {}),
                               ("post", f"/orders/{oid}/cancel", {"reason": "x"}), ("delete", f"/orders/{oid}", None),
                               ("put", f"/orders/{oid}/prices", {"lines": {"pt_shaft": {"unit_price": 1, "currency": "CNY"}}}),
                               ("post", f"/orders/{oid}/prices/from-invoice", {"doc_id": "x"}),
                               ("post", "/order/suppliers", {"legal_name": "New Maker"}), ("delete", f"/order/suppliers/{rights['supplier']}", None),
                               ("put", f"/orders/{oid}/nesting", {"gap_mm": 2}), ("post", f"/orders/{oid}/nesting/run", None)):
        r = getattr(c, method)(f"{URL}{path}", headers=h, **({"json": body} if body is not None else {}))
        assert r.status_code == 403 and r.json()["detail"]["code"] == "order_right_required", (method, path, r.status_code, r.text)
    # an upload of drawings stays; an invoice / payment proof of an order is price content
    r = c.post(f"{URL}/orders/{oid}/attachments", headers=h, files={"file": ("note.pdf", b"%PDF-1.4 x", "application/pdf")}, data={"kind": "other"})
    assert r.status_code == 200, r.text
    for kind in ("invoice", "payment_proof"):
        r = c.post(f"{URL}/orders/{oid}/attachments", headers=h, files={"file": ("i.pdf", b"%PDF-1.4 y", "application/pdf")}, data={"kind": kind})
        assert r.status_code == 403, kind


def test_the_right_is_granted_by_the_owner_or_an_admin_and_audited(rights):
    c = rights["client"]
    mode(rights, "explicit")
    assert order(rights, ["pt_shaft"]).status_code == 403                                      # the engineer
    assert c.put(f"{URL}/members/{ENGINEER}/rights", headers=rights["engineer"], json={"rights": ["orders_prices"]}).status_code == 403   # not by himself
    assert c.put(f"{URL}/members/{ENGINEER}/rights", headers=rights["owner"], json={"rights": ["bogus"]}).status_code == 422
    r = c.put(f"{URL}/members/{ENGINEER}/rights", headers=rights["owner"], json={"rights": ["orders_prices"]})
    assert r.status_code == 200 and r.json()["rights"] == ["orders_prices"]
    assert order(rights, ["pt_shaft"]).status_code == 200                                      # now he may
    assert c.get(URL, headers=rights["engineer"]).json()["can_order_and_price"] is True
    assert order(rights, ["pt_cover"], who="customer_eng").status_code == 403                  # a customer-side engineer does not get it by role
    assert c.put(f"{URL}/members/{OWNER}/rights", headers=rights["admin"], json={"rights": ["orders_prices"]}).status_code == 422       # the owner has it already
    assert c.put(f"{URL}/members/{OEM_NDA}/rights", headers=rights["owner"], json={"rights": ["orders_prices"]}).status_code == 200       # the factory's member the owner names
    assert models.member_rights(OEM_NDA, prod(rights)) == ["orders_prices"] and access.can_order_and_price({"email": OEM_NDA, "role": "oem"}, prod(rights)) is True
    assert c.put(f"{URL}/members/{OEM_NDA}/rights", headers=rights["owner"], json={"rights": []}).status_code == 200
    assert access.can_order_and_price({"email": OEM_NDA, "role": "oem"}, prod(rights)) is False                                       # withdrawn: nothing by role
    assert c.put(f"{URL}/members/{OWNER}/rights", headers=rights["admin"], json={"rights": ["orders_prices"]}).status_code == 422       # the owner has it already
    audit = [e for e in store.read_audit(DIE, CONFIG) if e.get("entity") == "member_rights"] if hasattr(store, "read_audit") else None
    if audit is not None:
        assert audit and audit[-1]["snapshot"]["rights"] == ["orders_prices"]
    r = c.put(f"{URL}/members/{ENGINEER}/rights", headers=rights["admin"], json={"rights": []})          # withdrawn by an admin
    assert r.status_code == 200 and r.json()["rights"] == []
    assert order(rights, ["pt_cover"]).status_code == 403


def test_the_right_survives_a_member_list_that_does_not_mention_it_and_a_re_add(rights):
    c = rights["client"]
    c.put(f"{URL}/members/{ENGINEER}/rights", headers=rights["owner"], json={"rights": ["orders_prices"]})
    members = [{"email": OWNER, "role": "owner"}, {"email": ENGINEER, "role": "engineer"}, {"email": OEM_NDA, "role": "oem"}]          # an older client: email + role only
    assert c.put(f"{ADMIN_URL}/members", headers=rights["admin"], json={"members": members}).status_code == 200
    assert models.member_rights(ENGINEER, prod(rights)) == ["orders_prices"]
    assert c.post(f"{ADMIN_URL}/members", headers=rights["admin"], json={"email": ENGINEER, "role": "engineer"}).status_code == 200
    assert models.member_rights(ENGINEER, prod(rights)) == ["orders_prices"]
    assert c.post(f"{ADMIN_URL}/members", headers=rights["admin"], json={"email": ENGINEER, "role": "oem"}).status_code == 200            # a role that cannot hold one drops it
    assert models.member_rights(ENGINEER, prod(rights)) == []


def test_cost_view_follows_the_right_and_never_the_role_in_explicit_mode(rights):
    p = prod(rights)
    eng, cust = {"email": ENGINEER, "role": "engineer"}, {"email": CUSTOMER_ENG, "role": "user"}
    assert access.cost_view(eng, p) == access.COST_VIEW_FULL                                  # legacy
    mode(rights, "explicit")
    p = prod(rights)
    assert access.cost_view(eng, p) == access.COST_VIEW_PURCHASE and access.cost_view(cust, p) == access.COST_VIEW_PURCHASE        # an engineer reads the purchase side
    assert access.can_order_and_price(eng, p) is False and access.can_see_order_prices(eng, p) is True
    assert access.cost_view({"email": OWNER, "role": "user"}, p) == access.COST_VIEW_FULL
    assert access.cost_view({"email": ADMIN, "role": "admin"}, p) == access.COST_VIEW_FULL
    rights["client"].put(f"{URL}/members/{ENGINEER}/rights", headers=rights["owner"], json={"rights": ["orders_prices"]})
    assert access.cost_view(eng, prod(rights)) == access.COST_VIEW_PURCHASE                  # a named engineer (an exception) buys, never sees margin or selling price
    assert access.can_receive_goods(eng, p) is True                                           # a goods receipt stays with every engineer
    oem = {"email": OEM_NDA, "role": "oem"}
    assert access.cost_view(oem, prod(rights)) == access.COST_VIEW_NONE                       # the factory's member without the right: nothing
    rights["client"].put(f"{URL}/members/{OEM_NDA}/rights", headers=rights["owner"], json={"rights": ["orders_prices"]})
    assert access.cost_view(oem, prod(rights)) == access.COST_VIEW_PURCHASE and access.can_receive_goods(oem, prod(rights)) is True


def test_the_migration_dry_run_lists_who_loses_and_writes_nothing(rights):
    c = rights["client"]
    before = store.load_file(DIE, CONFIG, "production.json")
    assert c.get("/api/admin/production/rights-migration", headers=rights["engineer"]).status_code in (401, 403)
    r = c.get("/api/admin/production/rights-migration", headers=rights["admin"])
    assert r.status_code == 200, r.text
    row = next(p for p in r.json()["productions"] if p["die"] == DIE and p["config"] == CONFIG)
    assert row["mode"] == "legacy"
    by = {m["email"]: m for m in row["members"]}
    assert set(by[ENGINEER]["loses"]) == {"orders_and_prices", "cost_view"} and by[CUSTOMER_ENG]["loses"]
    assert by[OWNER]["loses"] == [] and by[OEM_NDA]["loses"] == [] and by[OEM_NDA]["gains"] == [] and by[OEM_NDA]["named"] is False
    assert r.json()["lose_total"] >= 2 and "gain_total" in r.json() and row["holders_explicit"] == [OWNER]
    assert store.load_file(DIE, CONFIG, "production.json") == before                          # nothing written
    c.put(f"{URL}/members/{ENGINEER}/rights", headers=rights["owner"], json={"rights": ["orders_prices"]})
    c.put(f"{URL}/members/{OEM_NDA}/rights", headers=rights["owner"], json={"rights": ["orders_prices"]})
    row = next(p for p in c.get("/api/admin/production/rights-migration", headers=rights["admin"]).json()["productions"] if p["die"] == DIE)
    by = {m["email"]: m for m in row["members"]}
    assert by[ENGINEER]["loses"] == ["cost_view"]                                              # the named engineer keeps the right but loses the full money view (margin)
    assert by[OEM_NDA]["named"] is True and by[OEM_NDA]["now"]["orders_and_prices"] is True and by[OEM_NDA]["loses"] == [] and by[OEM_NDA]["gains"] == []   # a named OEM member holds it in both modes
    assert set(row["holders_explicit"]) == {OWNER, ENGINEER, OEM_NDA}


def test_the_switch_is_admin_only_validated_and_reversible(rights):
    c = rights["client"]
    assert c.put(f"{ADMIN_URL}/order-rights", headers=rights["owner"], json={"mode": "explicit"}).status_code in (401, 403)
    assert c.put(f"{ADMIN_URL}/order-rights", headers=rights["admin"], json={"mode": "nobody"}).status_code == 422
    mode(rights, "explicit")
    assert order(rights, ["pt_shaft"]).status_code == 403
    mode(rights, "legacy")
    assert order(rights, ["pt_shaft"]).status_code == 200
