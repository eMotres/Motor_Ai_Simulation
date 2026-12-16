"""The order's own supplier's quote is the order's Unit price (owner 2026-12-16, answers Q1 a, Q2 b, Q3 b, Q4 a), and the Orders list shows
each order's total.

Pinned, on the synthetic production of ``test_production_category_scope`` with the CNC supplier SUP linked to the Directory company Alpha:

* a quote given before the order is created fills the new order's lines; a quote given after fills the lines of an order already placed;
* the break follows the line's total quantity (an order edit to another quantity takes another break); an expired quote gives nothing;
* a supplier's new price REPLACES a typed or invoice price at once (history row, "was X (typed)" kept until dismissed); a price we type
  after his quote stays until he gives a newer one;
* our side (the production's owners and the holders of the price right, never a factory member) gets one mail for a supplier's entries of
  a few minutes, listing the quotes and every replaced order price old -> new;
* a quote given before the part changed is marked on the order line and in our quote view, and its price applies;
* the Orders list carries totals per currency and the priced count only for who sees order prices; costs.json is never written.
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
    monkeypatch.setenv("MOTRES_DIRECTORY_ROOT", str(tmp_path / "directory"))
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    MAILS.clear()
    monkeypatch.setattr(order_quotes, "SEND", lambda msg: MAILS.append(msg) or "sent")
    client, h = _scope_env
    a = service.create_company({"legal_name": "Alpha Machining Ltd", "country": "CN", "roles": ["supplier"], "notes": "Contact: Wang, sales@alpha.example.com"})
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP, "role": "oem", "company_id": a["id"]}).status_code == 200
    return client, h, a


def _order(client, h, a, items=("pt_cnc1", "pt_mag")):
    r = client.post(P + "/order", headers=h[ADMIN], json={"supplier_id": a["id"], "items": [{"part_id": p} for p in items]})
    assert r.status_code == 200, r.text
    return r.json()["order"]["id"]


def _line(client, h, oid, pid, who=ADMIN):
    return next(ln for ln in client.get(P + f"/orders/{oid}", headers=h[who]).json()["lines"] if ln["part_id"] == pid)


def test_a_quote_before_the_order_fills_it(env):
    from motor_ai_sim.production import store
    client, h, a = env
    assert client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q).status_code == 200
    costs_before = store.load_file(D, C, "costs.json")
    oid = _order(client, h, a)
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert p["unit_price"] == 30.0 and p["currency"] == "CNY" and p["source"] == "quote" and p["qty_break"] == 10 and not p.get("replaced")
    assert _line(client, h, oid, "pt_mag")["price"] is None                              # no quote of his for the magnet
    assert store.load_file(D, C, "costs.json") == costs_before                           # the BOM costs only through "Apply prices to the BOM"
    # another quantity takes another break
    assert client.patch(P + f"/orders/{oid}", headers=h[ADMIN], json={"motors": 100}).status_code == 200
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 24.5


def test_a_quote_after_the_order_is_placed_fills_an_empty_line_and_replaces_a_typed_price(env):
    client, h, a = env
    oid = _order(client, h, a)
    assert client.post(P + f"/orders/{oid}/ordered", headers=h[ADMIN], json={}).status_code == 200
    r = client.put(P + f"/orders/{oid}/prices", headers=h[ADMIN], json={"lines": {"pt_cnc1": {"unit_price": 50.0, "currency": "CNY"}}, "reason": "phone"})
    assert r.status_code == 200, r.text
    assert client.put(P + "/offers/mine/pt_mag", headers=h[SUP], json=Q).status_code == 200      # a line outside his categories, empty
    assert _line(client, h, oid, "pt_mag")["price"]["unit_price"] == 30.0
    assert client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q).status_code == 200     # replaces our typed 50 at once (Q2 b)
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert p["unit_price"] == 30.0 and p["source"] == "quote"
    assert p["replaced"]["unit_price"] == 50.0 and p["replaced"]["source"] == "typed"
    assert p["history"][-1]["old"]["unit_price"] == 50.0 and p["history"][-1]["source"] == "quote"
    # his changed quote replaces his earlier one; the note still names what we had typed
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "breaks": [{"qty": 10, "unit_price": 28.0}]})
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert p["unit_price"] == 28.0 and p["replaced"]["unit_price"] == 50.0
    # dismissed by who has the price right; the price and its history stay
    assert client.post(P + f"/orders/{oid}/prices/pt_cnc1/dismiss-replaced", headers=h[OEM]).status_code in (403, 404)
    assert client.post(P + f"/orders/{oid}/prices/pt_cnc1/dismiss-replaced", headers=h[ADMIN]).status_code == 200
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert not p.get("replaced") and p["unit_price"] == 28.0 and len(p["history"]) >= 3


def test_a_price_typed_after_his_quote_stays_until_he_gives_a_newer_one(env):
    client, h, a = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    oid = _order(client, h, a)
    client.put(P + f"/orders/{oid}/prices", headers=h[ADMIN], json={"lines": {"pt_cnc1": {"unit_price": 26.0, "currency": "CNY"}}})
    assert client.patch(P + f"/orders/{oid}", headers=h[ADMIN], json={"motors": 12}).status_code == 200
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 26.0                      # our newer typed price stays
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "breaks": [{"qty": 10, "unit_price": 27.0}]})
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 27.0                      # his newer quote wins


def test_an_expired_quote_gives_no_price(env):
    client, h, a = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json={**Q, "valid_until": "2001-01-01"})
    oid = _order(client, h, a)
    assert _line(client, h, oid, "pt_cnc1")["price"] is None


def test_one_mail_for_his_entries_of_a_few_minutes_to_our_side_only(env):
    import time
    from motor_ai_sim.production import order_quotes
    client, h, a = env
    oid = _order(client, h, a)
    client.put(P + f"/orders/{oid}/prices", headers=h[ADMIN], json={"lines": {"pt_cnc1": {"unit_price": 50.0, "currency": "CNY"}}})
    t0 = time.time()
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    client.put(P + "/offers/mine/pt_cnc2", headers=h[SUP], json=Q)
    client.put(P + "/offers/mine/pt_cnc2", headers=h[SUP], json=Q)                  # the same values again: no entry
    assert order_quotes.flush_due(now=t0 + 10) == 0 and MAILS == []                 # still inside the window
    assert order_quotes.flush_due(now=t0 + order_quotes.MAIL_WINDOW_S + 5) == 1
    assert order_quotes.flush_due(now=t0 + order_quotes.MAIL_WINDOW_S + 99) == 0    # sent once
    msg = MAILS[0]
    to = [x.strip() for x in msg["To"].split(",")]
    assert ENG in to and OEM not in to and SUP not in to and SUP2 not in to
    body = msg.get_content()
    assert "Housing" in body and "Shaft" in body and "10 pcs: 30 CNY" in body
    assert "50 CNY (typed) -> 30 CNY" in body and body.count("- Shaft:") == 1


def test_quoted_before_the_part_changed_is_marked_and_the_price_applies(env):
    from motor_ai_sim.production import offers, store
    client, h, a = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)

    def older(d):                                                          # the quote was given yesterday (times are kept to the second)
        for o in d["offers"]:
            o["updated_at"] = "2026-12-10T00:00:00Z"                    # after the fixture's revision 1.1 of 2026-12-01
    store.mutate_file(D, C, offers.FILE, older)
    oid = _order(client, h, a)
    assert not _line(client, h, oid, "pt_cnc1")["price"].get("part_changed")
    assert client.patch(P + "/parts/pt_cnc1", headers=h[ENG], json={"name": {"en": "Housing v2", "zh": "壳体 v2"}}).status_code == 200
    p = _line(client, h, oid, "pt_cnc1")["price"]
    assert p["part_changed"] is True and p["unit_price"] == 30.0
    offer = next(o for row in client.get(P + "/offers", headers=h[ADMIN]).json()["parts"] if row["part_id"] == "pt_cnc1" for o in row["offers"])
    assert offer["part_changed"] is True


def test_the_orders_list_total_only_for_who_sees_order_prices(env):
    from motor_ai_sim.production import store
    client, h, a = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    _order(client, h, a)
    row = client.get(P + "/orders", headers=h[ADMIN]).json()["orders"][0]
    assert row["totals"] == {"CNY": 300.0} and row["priced"] == 1 and row["lines"] == 2
    # the same rule as the order's own detail (can_see_order_prices): an engineer READS order prices (owner 2026-11-30, read only),
    # the factory without the right and the supplier get no order list at all
    store.mutate_file(D, C, "production.json", lambda d: d.update(order_rights="explicit"))
    assert client.get(P + "/orders", headers=h[ENG]).json()["orders"][0]["totals"] == {"CNY": 300.0}
    assert client.get(P + "/orders", headers=h[OEM]).status_code in (403, 404)
    assert client.get(P + "/orders", headers=h[SUP]).status_code == 404
    assert "300" not in json.dumps(client.get(P + "/offers/orders", headers=h[SUP]).json())


def test_his_quote_of_another_part_does_not_replace_our_newer_typed_price(env):
    """Review of #1184: he quoted A, we then typed a negotiated price for A; his quote of B must not bring his old A price back."""
    from motor_ai_sim.production import offers, store
    client, h, a = env
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)

    def monday(d):
        for o in d["offers"]:
            o["updated_at"] = "2026-12-10T00:00:00Z"
    store.mutate_file(D, C, offers.FILE, monday)
    oid = _order(client, h, a, items=("pt_cnc1", "pt_cnc2"))
    client.put(P + f"/orders/{oid}/prices", headers=h[ADMIN], json={"lines": {"pt_cnc1": {"unit_price": 26.0, "currency": "CNY"}}})
    assert client.put(P + "/offers/mine/pt_cnc2", headers=h[SUP], json=Q).status_code == 200     # his quote of B
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 26.0                      # A keeps our typed price
    assert _line(client, h, oid, "pt_cnc2")["price"]["unit_price"] == 30.0


def test_a_failed_mail_is_tried_again_and_then_given_up(env, monkeypatch):
    import time
    from motor_ai_sim.production import order_quotes, store
    client, h, a = env
    results = ["failed", "sent"]
    monkeypatch.setattr(order_quotes, "SEND", lambda msg: MAILS.append(msg) or results.pop(0))
    t0 = time.time()
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    w = order_quotes.MAIL_WINDOW_S
    assert order_quotes.flush_due(now=t0 + w + 1) == 1                                  # failed: back in the queue
    assert order_quotes.flush_due(now=t0 + w + 2) == 0                                  # not before RETRY_S
    assert order_quotes.flush_due(now=t0 + w + 2 + order_quotes.RETRY_S) == 1          # sent on the retry
    assert order_quotes.flush_due(now=t0 + w + 9999) == 0 and len(MAILS) == 2
    # a mail server that keeps refusing: MAX_ATTEMPTS tries, then one "give_up" audit row, nothing left waiting
    monkeypatch.setattr(order_quotes, "SEND", lambda msg: "failed")
    client.put(P + "/offers/mine/pt_cnc2", headers=h[SUP], json=Q)
    t = t0 + 20000
    for _ in range(order_quotes.MAX_ATTEMPTS + 2):
        order_quotes.flush_due(now=t)
        t += order_quotes.RETRY_S + 1
    audit = [json.loads(x) for x in store.audit_path(D, C).read_text(encoding="utf-8").splitlines() if x.strip()]
    assert [e for e in audit if e["action"] == "give_up" and e["entity"] == "quote_mail"]
    assert not store.load_file(D, C, order_quotes.PENDING_FILE).get("batches")


def test_a_global_admin_who_is_no_member_gets_the_mail(env):
    import time
    from motor_ai_sim.production import order_quotes, store
    client, h, a = env
    assert ADMIN not in {m["email"] for m in store.load_file(D, C, "production.json")["members"]}
    t0 = time.time()
    client.put(P + "/offers/mine/pt_cnc1", headers=h[SUP], json=Q)
    order_quotes.flush_due(now=t0 + order_quotes.MAIL_WINDOW_S + 1)
    to = [x.strip() for x in MAILS[0]["To"].split(",")]
    assert ADMIN in to and ENG in to and OEM not in to and SUP not in to
