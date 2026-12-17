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
    for who in ("oem_nda", "oem_no_nda", "non_member"):
        assert c.get("/api/stock", headers=env[who]).status_code == 403, who
    assert c.get("/api/stock").status_code == 401
