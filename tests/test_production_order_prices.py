"""Prices of an order: the history of every change (a reason once the order is placed), owner 2026-11-30.  How the prices reach the BOM:
``test_production_order_bom_link.py``.  Generic fixtures only."""
from __future__ import annotations

from tests.test_production_access import prod_env  # noqa: F401
from tests.test_production_order import URL, env, mk  # noqa: F401

PRICES = {"lines": {"pt_shaft": {"unit_price": 12.5, "currency": "EUR"}, "pt_cover": {"unit_price": 3.0, "currency": "USD"}}}


def prices(env, oid, body, who="engineer"):
    return env["client"].put(f"{URL}/orders/{oid}/prices", headers=env[who], json=body)


def test_every_price_change_is_recorded_and_a_placed_order_needs_a_reason(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft", "pt_cover"])
    r = prices(env, o["id"], PRICES)                                                          # a draft: no reason needed
    assert r.status_code == 200, r.text
    hist = r.json()["lines"][0]["price"]["history"]
    assert len(hist) == 1 and hist[0]["old"] is None and hist[0]["new"] == {"unit_price": 12.5, "currency": "EUR"} and hist[0]["by"] and hist[0]["at"]
    assert len(prices(env, o["id"], PRICES).json()["lines"][0]["price"]["history"]) == 1     # the same price again records nothing
    c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={})
    change = {"lines": {"pt_shaft": {"unit_price": 13.0, "currency": "EUR"}}}
    r = prices(env, o["id"], change)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "reason_required"          # placed: a reason
    assert [ln["price"]["unit_price"] for ln in c.get(f"{URL}/orders/{o['id']}", headers=h).json()["lines"]][0] == 12.5          # nothing was written
    r = prices(env, o["id"], {**change, "reason": "supplier raised the price"})
    assert r.status_code == 200
    hist = next(ln for ln in r.json()["lines"] if ln["part_id"] == "pt_shaft")["price"]["history"]
    assert [x["new"]["unit_price"] for x in hist] == [12.5, 13.0] and hist[1]["old"]["unit_price"] == 12.5 and hist[1]["reason"] == "supplier raised the price"
    assert next(ln for ln in r.json()["lines"] if ln["part_id"] == "pt_cover")["price"]["history"][0]["new"]["unit_price"] == 3.0   # the other part untouched
    assert c.put(f"{URL}/orders/{o['id']}/prices", headers=env["oem_nda"], json={**change, "reason": "x"}).status_code == 403
