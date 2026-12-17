"""Stock (Orders design PR 4): the to_stock of received shop orders at their landed unit cost, plus an audited correction ledger.  Money only
for the orders-and-prices writers; factory members and customers see nothing.  Synthetic data only."""
from __future__ import annotations

import json

from motor_ai_sim.production import stock as K, store

from tests.test_production_access import prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_order import CONFIG, DIE, URL, env, order  # noqa: F401 - the fixture

SHOP = f"{URL}/shop-orders"


def _shop(env, status="received", to_stock=6):
    body = {"shop": "DigiKey", "shop_order_number": "DK-1", "currency": "USD", "status": status,
            "lines": [{"code": "WM1234-ND", "description": "Connector 4 pin", "qty": 10, "unit_price": "1.00",
                       "allocations": [{"die": DIE, "config": CONFIG, "qty": 10 - to_stock}], "to_stock": to_stock}],
            "fees": [{"label": "Shipping", "amount": 1.0}]}
    r = env["client"].post(SHOP, headers=env["admin"], json=body)
    assert r.status_code == 200, r.text
    return r.json()["order"]


def test_only_received_orders_fill_the_stock_at_their_landed_unit_cost(env):
    c = env["client"]
    _shop(env, status="ordered")
    assert c.get("/api/stock", headers=env["admin"]).json()["items"] == []            # not arrived: not in stock
    o = _shop(env)
    items = c.get("/api/stock", headers=env["admin"]).json()["items"]
    assert len(items) == 1 and items[0]["qty"] == 6 and items[0]["key"] == "wm1234-nd"
    assert items[0]["unit_cost"] == {"USD": 1.1}                                       # 6.00 goods + 0.60 of the fee, per piece
    assert items[0]["sources"][0]["number"] == o["number"]


def test_corrections_are_audited_need_a_reason_and_never_go_below_zero(env):
    c = env["client"]
    _shop(env)
    r = c.post("/api/stock/corrections", headers=env["admin"], json={"item": "WM1234-ND", "qty_delta": -2, "reason": "counted 4 on the shelf",
                                                                     "location": "Shelf B3"})
    assert r.status_code == 200
    it = c.get("/api/stock", headers=env["admin"]).json()["items"][0]
    assert it["qty"] == 4 and it["location"] == "Shelf B3" and it["corrections"] == 1
    assert c.post("/api/stock/corrections", headers=env["admin"], json={"item": "WM1234-ND", "qty_delta": -1}).json()["detail"]["code"] == "reason_required"
    assert c.post("/api/stock/corrections", headers=env["admin"], json={"item": "WM1234-ND", "qty_delta": -9, "reason": "x"}).status_code == 409
    ledger = [json.loads(x) for x in (store.production_root() / K.LEDGER_FILE).read_text().splitlines()]
    assert ledger[0]["by"] and ledger[0]["reason"] == "counted 4 on the shelf" and ledger[0]["qty_delta"] == -2


def test_who_sees_the_stock_and_its_money(env):
    c = env["client"]
    _shop(env)
    assert "unit_cost" in c.get("/api/stock", headers=env["engineer"]).json()["items"][0]          # legacy mode: the engineer holds the right
    assert c.put(f"/api/admin/production/{DIE}/{CONFIG}/order-rights", headers=env["admin"], json={"mode": "explicit"}).status_code == 200
    got = c.get("/api/stock", headers=env["engineer"]).json()
    assert got["money"] is False and "unit_cost" not in got["items"][0] and "landed_cents" not in got["items"][0]["sources"][0]
    assert c.post("/api/stock/corrections", headers=env["engineer"], json={"item": "WM1234-ND", "qty_delta": 1, "reason": "x"}).status_code == 403
    for who in ("oem_nda", "oem_no_nda", "non_member", "customer_eng"):
        assert c.get("/api/stock", headers=env[who]).status_code == 403, who
    assert c.get("/api/stock").status_code == 401


# ── review of #1217: one company-wide list, staff readers only ─────────────

OTHER = "Voltage meter"
NO_MONEY = ("unit_cost", "unit_cents", "landed_cents")


def _members(die, config, members):
    def put(d):
        d["members"] = members
    store.mutate_file(die, config, "production.json", put)


def test_a_customer_side_owner_or_outside_engineer_of_one_production_gets_nothing(env):
    from tests.test_production_order import CUSTOMER_ENG
    c = env["client"]
    _shop(env)
    assert c.get("/api/stock", headers=env["customer_eng"]).status_code == 403               # an outside engineer-member (global role user)
    prod = store.load_file(DIE, CONFIG, "production.json")
    _members(DIE, CONFIG, [*(m for m in prod["members"] if m["email"] != CUSTOMER_ENG), {"email": CUSTOMER_ENG, "role": "owner"}])
    assert c.get("/api/stock", headers=env["customer_eng"]).status_code == 403               # ... even as the production's owner


def test_an_oem_member_of_any_production_is_refused_whatever_else_he_is(env):
    from tests.test_production_access import ENGINEER
    c = env["client"]
    _shop(env)
    assert c.get("/api/stock", headers=env["engineer"]).status_code == 200
    r = c.post(f"/api/admin/production/{DIE}/{OTHER}", headers=env["admin"],
               json={"title": {"en": "Meter", "zh": "表", "src_lang": "en"}, "order_quantity": 1, "members": [{"email": ENGINEER, "role": "oem"}]})
    assert r.status_code in (200, 201), r.text
    assert c.get("/api/stock", headers=env["engineer"]).status_code == 403                    # engineer in A, oem in B: never


def test_staff_without_the_right_sees_quantities_and_no_money_anywhere_and_no_foreign_sources(env):
    c = env["client"]
    _shop(env)
    assert c.post(f"/api/admin/production/{DIE}/{OTHER}", headers=env["admin"],
                  json={"title": {"en": "Meter", "zh": "表", "src_lang": "en"}, "order_quantity": 1, "members": []}).status_code in (200, 201)
    body = {"shop": "MISUMI", "shop_order_number": "MS-9", "currency": "EUR", "status": "partly_received",
            "lines": [{"code": "WM1234-ND", "description": "Connector 4 pin", "qty": 2, "unit_price": "2.00", "allocations": [], "to_stock": 2}]}
    other = c.post(f"/api/production/{DIE}/{OTHER}/shop-orders", headers=env["admin"], json=body).json()["order"]
    assert c.put(f"/api/admin/production/{DIE}/{CONFIG}/order-rights", headers=env["admin"], json={"mode": "explicit"}).status_code == 200
    r = c.get("/api/stock", headers=env["engineer"])
    assert r.status_code == 200 and r.json()["money"] is False
    assert not any(k in r.text for k in NO_MONEY)
    it = r.json()["items"][0]
    assert it["qty"] == 8 and it["partly_received"] is True
    foreign = [s for s in it["sources"] if s.get("shop") == "MISUMI"][0]
    assert foreign == {"shop": "MISUMI", "qty": 2, "status": "partly_received", "currency": "EUR"}          # no production, no order number
    assert other["number"] not in r.text and OTHER not in r.text


def test_two_corrections_at_once_never_take_the_stock_below_zero(env):
    import threading
    _shop(env)                                                                                  # 6 in stock
    got = []

    def take():
        try:
            got.append(K.correct("admin@example.test", {"item": "WM1234-ND", "qty_delta": -4, "reason": "used"}))
        except K.StockError as e:
            got.append(e.code)
    ts = [threading.Thread(target=take) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(x if isinstance(x, str) else "ok" for x in got) == ["negative", "ok"]
    assert [it["qty"] for it in K.items()] == [2]


def test_an_admin_listed_as_oem_somewhere_still_reads_the_stock_with_money(env):
    from tests.test_production_access import ADMIN
    c = env["client"]
    _shop(env)
    assert c.post(f"/api/admin/production/{DIE}/{OTHER}", headers=env["admin"],
                  json={"title": {"en": "Meter", "zh": "表", "src_lang": "en"}, "order_quantity": 1, "members": [{"email": ADMIN, "role": "oem"}]}).status_code in (200, 201)
    got = c.get("/api/stock", headers=env["admin"])
    assert got.status_code == 200 and got.json()["money"] is True and "unit_cost" in got.json()["items"][0]
