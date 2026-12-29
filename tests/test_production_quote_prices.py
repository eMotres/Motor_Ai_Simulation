"""The supplier SUBMITS his prices for an order; only then are they its Unit prices, and our side gets one mail (owner 2026-12-16: «изменения
вступают в силу когда ордер resubmit и тогда письмо», pressed by the supplier).  The Orders list shows each order's total.

Pinned, on the synthetic production of ``test_production_category_scope`` with the CNC supplier SUP linked to the Directory company Alpha:

* saving or changing a quote writes nothing into an order and sends nothing; he sees "not submitted" on his order lines;
* "Submit prices" puts his current price of every line into THAT order at once (break for the line's total quantity, his currency), fills
  empty lines at any status, replaces a typed price (history, "was X (typed)" until dismissed), writes audit rows and sends ONE mail to our
  side (admins, owners, non-factory holders of the price right) with every line old -> new;
* a re-submit keeps a price we set after his last submit unless his quote for that part changed since;
* lines without a price (no quote, expired, below the first break) are named to him and in the mail; a refused mail leaves the submit
  standing and our side sees it on the order;
* our quantity edit that moves a submitted line to another break is shown as waiting for his submit, never applied by itself;
* a quote given before the part changed is marked on the order line and in our quote view; its price applies;
* nothing of our prices reaches him; the Orders list totals only for who sees order prices; costs.json is never written.
Synthetic data only."""
from __future__ import annotations

import json

import pytest

from test_production_category_scope import ADMIN, C, D, ENG, OEM, P, SUP, SUP2, env as _scope_env  # noqa: F401

ADMIN_P = f"/api/admin/production/{D}/{C}"
MAILS: list = []
Q = {"breaks": [{"qty": 10, "unit_price": 30.0}, {"qty": 100, "unit_price": 24.5}], "currency": "CNY", "valid_until": "2099-01-31"}


@pytest.fixture()
def env(_scope_env, tmp_path, monkeypatch):
    from motor_ai_sim import auth_email
    from motor_ai_sim.directory import service
    from motor_ai_sim.production import order_quotes
    # Existing immediate-mail assertions exercise the rollback mode.
    monkeypatch.setenv("MOTRES_DAILY_ONE_LETTER", "off")
    monkeypatch.setenv("MOTRES_DIRECTORY_ROOT", str(tmp_path / "directory"))
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    MAILS.clear()
    monkeypatch.setattr(order_quotes, "SEND", lambda msg: MAILS.append(msg) or "sent")
    client, h = _scope_env
    a = service.create_company({"legal_name": "Alpha Machining Ltd", "country": "CN", "roles": ["supplier"], "notes": "Contact: Wang, sales@alpha.example.com"})
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP, "role": "oem", "company_id": a["id"]}).status_code == 200
    return client, h, a


def _order(client, h, a, items=("pt_cnc1", "pt_mag"), place=True):
    r = client.post(P + "/order", headers=h[ADMIN], json={"supplier_id": a["id"], "items": [{"part_id": p} for p in items]})
    assert r.status_code == 200, r.text
    oid = r.json()["order"]["id"]
    if place:
        assert client.post(P + f"/orders/{oid}/ordered", headers=h[ADMIN], json={}).status_code == 200
    return oid


def _receive_all(client, h, oid, pid):
    r = client.post(P + f"/orders/{oid}/receive", headers=h[ADMIN], json={"part_id": pid, "qty": _line(client, h, oid, pid)["qty"]})
    assert r.status_code == 200, r.text


def _line(client, h, oid, pid, who=ADMIN):
    return next(ln for ln in client.get(P + f"/orders/{oid}", headers=h[who]).json()["lines"] if ln["part_id"] == pid)


def _mine(client, h, oid):
    return next(o for o in client.get(P + "/offers/orders", headers=h[SUP]).json()["orders"] if o["id"] == oid)


def _submit(client, h, oid):
    return client.post(P + f"/offers/orders/{oid}/submit", headers=h[SUP])


def test_a_saved_quote_is_his_draft_until_he_submits(env):
    from motor_ai_sim.production import store
    client, h, a = env
    oid = _order(client, h, a)
    costs_before = store.load_file(D, C, "costs.json")
    assert client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q).status_code == 200
    assert _line(client, h, oid, "pt_cnc1")["price"] is None and MAILS == []                    # nothing in the order, no mail
    assert store.load_file(D, C, "costs.json") == costs_before                                  # nor in the BOM
    mine = _mine(client, h, oid)
    ln = next(x for x in mine["lines"] if x["part_id"] == "pt_cnc1")
    assert ln["pending"] is True and ln["price_now"] == {"unit_price": 30.0, "currency": "CNY", "qty_break": 10} and mine["pending"] == 1
    assert mine["submitted_at"] is None
    r = _submit(client, h, oid)
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == ["pt_cnc1"] and r.json()["without"] == [{"part_id": "pt_mag", "reason": "no_quote"}]
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert p["unit_price"] == 30.0 and p["source"] == "quote" and p["qty_break"] == 10
    mine = _mine(client, h, oid)
    assert mine["pending"] == 0 and mine["submitted_at"] and next(x for x in mine["lines"] if x["part_id"] == "pt_cnc1")["submitted"]["unit_price"] == 30.0
    assert len(MAILS) == 1
    # his next change is a draft again
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "breaks": [{"qty": 10, "unit_price": 28.0}]})
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 30.0 and _mine(client, h, oid)["pending"] == 1 and len(MAILS) == 1


def test_a_submit_replaces_a_typed_price_and_mails_our_side_once(env):
    from motor_ai_sim.production import store
    client, h, a = env
    oid = _order(client, h, a)
    client.put(P + f"/orders/{oid}/prices", headers=h[ADMIN], json={"lines": {"pt_cnc1": {"unit_price": 50.0, "currency": "CNY"}}, "reason": "phone"})
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    client.put(P + "/offers/mine/pt_mag", headers=h[SUP], json=Q)                       # a line outside his categories, empty
    assert _submit(client, h, oid).status_code == 200
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert p["unit_price"] == 30.0 and p["replaced"]["unit_price"] == 50.0 and p["replaced"]["source"] == "typed"
    assert p["history"][-1]["old"]["unit_price"] == 50.0 and p["history"][-1]["source"] == "quote"
    assert _line(client, h, oid, "pt_mag")["price"]["unit_price"] == 30.0                        # an empty line of a placed order filled (Q1)
    assert len(MAILS) == 1
    to = [x.strip() for x in MAILS[0]["To"].split(",")]
    assert ADMIN in to and ENG in to and OEM not in to and SUP not in to and SUP2 not in to
    body = MAILS[0].get_content()
    assert "50 CNY (typed) -> 30 CNY" in body and "no price -> 30 CNY" in body
    audit = [json.loads(x) for x in store.audit_path(D, C).read_text(encoding="utf-8").splitlines() if x.strip()]
    assert [e for e in audit if e["entity"] == "supplier_prices" and e["action"] == "submit"]
    assert len([e for e in audit if e["entity"] == "order_price"]) == 2
    # the note is dismissed by who has the price right; the price and its history stay
    assert client.post(P + f"/orders/{oid}/prices/pt_cnc1/dismiss-replaced", headers=h[OEM]).status_code in (403, 404)
    assert client.post(P + f"/orders/{oid}/prices/pt_cnc1/dismiss-replaced", headers=h[ADMIN]).status_code == 200
    assert not _line(client, h, oid, "pt_cnc1")["price"].get("replaced")


def test_a_resubmit_keeps_our_later_price_unless_his_quote_changed(env):
    client, h, a = env
    oid = _order(client, h, a, items=("pt_cnc1", "pt_cnc2"))
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    _submit(client, h, oid)
    client.put(P + f"/orders/{oid}/prices", headers=h[ADMIN], json={"lines": {"pt_cnc1": {"unit_price": 26.37, "currency": "CNY"}}, "reason": "negotiated"})
    client.put(P + "/offers/mine/pt_cnc2", headers=h[SUP], json=Q)                       # he quotes another part and submits again
    r = _submit(client, h, oid)
    assert r.status_code == 200 and r.json()["changed"] == ["pt_cnc2"]
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 26.37                     # ours stays: his A quote did not change
    assert "kept 26.37 CNY (typed" in MAILS[-1].get_content()
    assert "26.37" not in json.dumps(r.json()) and "26.37" not in json.dumps(client.get(P + "/offers/orders", headers=h[SUP]).json())
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "breaks": [{"qty": 10, "unit_price": 27.0}]})
    _submit(client, h, oid)
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 27.0                      # his CHANGED quote, submitted, wins


def test_a_submit_touches_only_that_order_and_only_his_placed_orders(env):
    client, h, a = env
    o1 = _order(client, h, a, items=("pt_cnc1",))
    _receive_all(client, h, o1, "pt_cnc1")                                                      # the part is ordered again only after that
    o2 = _order(client, h, a, items=("pt_cnc1",))
    _receive_all(client, h, o2, "pt_cnc1")
    draft = _order(client, h, a, items=("pt_cnc1",), place=False)
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    assert _submit(client, h, o1).status_code == 200
    assert _line(client, h, o1, "pt_cnc1")["price"]["unit_price"] == 30.0 and _line(client, h, o2, "pt_cnc1")["price"] is None
    assert _submit(client, h, draft).status_code == 404                                         # a draft is not his yet
    assert client.post(P + f"/offers/orders/{o2}/submit", headers=h[SUP2]).status_code == 404   # not his company
    assert client.post(P + f"/offers/orders/{o2}/submit", headers=h[OEM]).status_code == 404    # not a scoped supplier


def test_lines_without_a_price_and_a_refused_mail(env, monkeypatch):
    from motor_ai_sim.production import order_quotes
    client, h, a = env
    oid = _order(client, h, a, items=("pt_cnc1", "pt_cnc2"))
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "breaks": [{"qty": 50, "unit_price": 20.0}]})     # qty 10 is below
    client.put(P + "/offers/mine/pt_cnc2", headers=h[SUP], json={**Q, "valid_until": "2001-01-01"})
    lines = {x["part_id"]: x for x in _mine(client, h, oid)["lines"]}
    assert lines["pt_cnc1"]["no_price"] == "below_break" and lines["pt_cnc2"]["no_price"] == "expired"
    assert _submit(client, h, oid).json()["detail"]["code"] == "no_price"
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    monkeypatch.setattr(order_quotes, "SEND", lambda msg: "failed")
    r = _submit(client, h, oid)
    assert r.status_code == 200 and r.json()["without"] == [{"part_id": "pt_cnc2", "reason": "expired"}]
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 30.0                      # the submit stands
    sub = client.get(P + f"/orders/{oid}", headers=h[ADMIN]).json()["supplier_submit"]
    assert sub["mail"] == "failed" and sub["by"] == SUP and sub["changes"] == 1


def test_our_quantity_edit_waits_for_his_submit(env):
    from motor_ai_sim.production import store
    client, h, a = env
    oid = _order(client, h, a, items=("pt_cnc1",))
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    _submit(client, h, oid)
    store.mutate_file(D, C, "orders.json", lambda d: d["orders"][0]["lines"][0].update(qty=150))       # a quantity change on our side
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert p["unit_price"] == 30.0 and p["break_moved"] is True and "breaks" not in p
    assert next(x for x in _mine(client, h, oid)["lines"] if x["part_id"] == "pt_cnc1")["pending"] is True       # 24.5 now, not submitted


def test_quoted_before_the_part_changed_is_marked_and_the_price_applies(env):
    from motor_ai_sim.production import offers, store
    client, h, a = env
    oid = _order(client, h, a, items=("pt_cnc1",))
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)

    def older(d):                                                          # the quote was given days ago (times are kept to the second)
        for o in d["offers"]:
            o["updated_at"] = "2026-12-10T00:00:00Z"                    # after the fixture's revision 1.1 of 2026-12-01
    store.mutate_file(D, C, offers.FILE, older)
    _submit(client, h, oid)
    assert not _line(client, h, oid, "pt_cnc1")["price"].get("part_changed")
    assert client.patch(P + "/parts/pt_cnc1", headers=h[ENG], json={"name": {"en": "Housing v2", "zh": "壳体 v2"}}).status_code == 200
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert p["part_changed"] is True and p["unit_price"] == 30.0
    offer = next(o for row in client.get(P + "/offers", headers=h[ADMIN]).json()["parts"] if row["part_id"] == "pt_cnc1" for o in row["offers"])
    assert offer["part_changed"] is True


def test_the_orders_list_total_only_for_who_sees_order_prices(env):
    from motor_ai_sim.production import store
    client, h, a = env
    oid = _order(client, h, a)
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    _submit(client, h, oid)
    row = client.get(P + "/orders", headers=h[ADMIN]).json()["orders"][0]
    assert row["totals"] == {"CNY": 300.0} and row["priced"] == 1 and row["lines"] == 2
    # the same rule as the order's own detail (can_see_order_prices): an engineer READS order prices (owner 2026-11-30, read only),
    # the factory without the right and the supplier get no order list at all
    store.mutate_file(D, C, "production.json", lambda d: d.update(order_rights="explicit"))
    assert client.get(P + "/orders", headers=h[ENG]).json()["orders"][0]["totals"] == {"CNY": 300.0}
    assert client.get(P + "/orders", headers=h[OEM]).status_code in (403, 404)
    assert client.get(P + "/orders", headers=h[SUP]).status_code == 404
    assert "300" not in json.dumps(client.get(P + "/offers/orders", headers=h[SUP]).json())


def test_a_submit_puts_the_price_into_the_bom_and_tells_him_nothing_of_it(env):
    """Owner 2026-12-22: the placed order's price is the BOM price; a saved quote is not a price yet."""
    from motor_ai_sim.production import store
    client, h, a = env
    oid = _order(client, h, a)
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    row = lambda: next((r for r in (store.load_file(D, C, "costs.json") or {}).get("rows", []) if r["part_id"] == "pt_cnc1"), {})     # noqa: E731
    before = row()
    assert (before.get("price_source") or {}).get("order_id") != oid                            # his draft
    r = _submit(client, h, oid)
    assert r.status_code == 200, r.text
    after = row()
    per = next(b for b in store.load_file(D, C, "bom.json")["rows"] if b["part_id"] == "pt_cnc1")["qty_per_motor"]
    assert after["price_source"]["order_id"] == oid and after["price_source"]["origin"] == "quote" and after["currency"] == "CNY"
    assert after["unit_price"] == after["price_source"]["piece_price"] * per if "piece_price" in after["price_source"] else after["unit_price"] in (30.0 * per, 24.5 * per)
    assert "bom" not in r.text.lower() and "price_source" not in r.text
    offer = next(o for p in client.get(P + "/offers", headers=h[ADMIN]).json()["parts"] if p["part_id"] == "pt_cnc1" for o in p["offers"])
    r = client.post(P + f"/offers/{offer['id']}/copy-to-costs", headers=h[ADMIN], json={"qty": 120})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "price_from_order"
