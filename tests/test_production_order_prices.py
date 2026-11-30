"""Prices of an order: the history of every change (a reason once the order is placed) and *Apply prices to the BOM* through the one cost writer, with the price
source on the BOM row (owner 2026-11-30).  Generic fixtures only."""
from __future__ import annotations

import pytest

from motor_ai_sim.production import costs_write, store
from tests.test_production_access import prod_env  # noqa: F401
from tests.test_production_order import CONFIG, DIE, URL, env, mk  # noqa: F401

PRICES = {"lines": {"pt_shaft": {"unit_price": 12.5, "currency": "EUR"}, "pt_cover": {"unit_price": 3.0, "currency": "USD"}}}


def prices(env, oid, body, who="engineer"):
    return env["client"].put(f"{URL}/orders/{oid}/prices", headers=env[who], json=body)


def cost_row(pid, tooling=False):
    rows = (store.load_file(DIE, CONFIG, costs_write.cost_file(tooling)) or {}).get("rows", [])
    return next((r for r in rows if r.get("part_id") == pid), None)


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


def test_apply_prices_to_the_motor_bom_writes_piece_price_times_quantity_per_motor_and_names_the_order(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft", "pt_cover"])                                                     # the BOM has 2 per motor for both
    prices(env, o["id"], PRICES)
    plan = c.post(f"{URL}/orders/{o['id']}/prices/apply-to-bom?dry_run=1", headers=h, json={})
    assert plan.status_code == 200 and plan.json()["dry_run"] is True
    assert {x["part_id"]: x["new"]["unit_price"] for x in plan.json()["changes"]} == {"pt_shaft": 25.0, "pt_cover": 6.0}
    assert cost_row("pt_shaft") is None                                                        # a dry run writes nothing
    r = c.post(f"{URL}/orders/{o['id']}/prices/apply-to-bom", headers=h, json={"parts": ["pt_shaft"]})
    assert r.status_code == 200, r.text
    row = cost_row("pt_shaft")
    assert row["unit_price"] == 25.0 and row["currency"] == "EUR" and cost_row("pt_cover") is None
    assert row["price_source"]["kind"] == "order" and row["price_source"]["order_id"] == o["id"] and row["price_source"]["number"] == o["number"]
    again = c.post(f"{URL}/orders/{o['id']}/prices/apply-to-bom", headers=h, json={}).json()
    assert again["unchanged"] == ["pt_shaft"] and [x["part_id"] for x in again["changes"]] == ["pt_cover"]
    assert c.post(f"{URL}/orders/{o['id']}/prices/apply-to-bom", headers=h, json={"parts": ["pt_bolt"]}).status_code == 422       # no price in the order
    audit = [e for e in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines() if "order_to_bom" in e]
    assert audit and o["number"] in audit[0]
    assert c.post(f"{URL}/orders/{o['id']}/prices/apply-to-bom", headers=env["oem_nda"], json={}).status_code == 403


def test_the_tooling_list_stores_the_piece_price_and_a_part_without_quantity_is_reported(env):
    c, h = env["client"], env["engineer"]
    store.save_file(DIE, CONFIG, "bom_tooling.json", {"rows": [{"part_id": "pt_shaft", "qty_per_motor": 3, "order_total": 3}, {"part_id": "pt_cover", "qty_per_motor": 1, "order_total": 1}]})
    r = c.post(f"{URL}/order?list=tooling", headers=h, json={"supplier_id": env["supplier"], "items": [{"part_id": "pt_shaft"}, {"part_id": "pt_cover"}]})
    assert r.status_code == 200, r.text
    oid = r.json()["order"]["id"]
    prices(env, oid, PRICES)
    out = c.post(f"{URL}/orders/{oid}/prices/apply-to-bom", headers=h, json={}).json()
    assert out["list"] == "tooling" and {x["part_id"]: x["new"]["unit_price"] for x in out["changes"]} == {"pt_shaft": 12.5, "pt_cover": 3.0}      # per piece
    assert cost_row("pt_shaft", tooling=True)["price_source"]["kind"] == "order" and cost_row("pt_shaft") is None                                  # the motor list untouched
    o = mk(env, ["pt_cover", "pt_shaft"])
    prices(env, o["id"], PRICES)
    bom = store.load_file(DIE, CONFIG, "bom.json")                                           # the BOM row loses its quantity per motor after the order was made
    for row in bom["rows"]:
        if row["part_id"] == "pt_cover":
            row["qty_per_motor"] = 0
    store.save_file(DIE, CONFIG, "bom.json", bom)
    out = c.post(f"{URL}/orders/{o['id']}/prices/apply-to-bom", headers=h, json={}).json()
    assert out["skipped"] == [{"part_id": "pt_cover", "why": "no_quantity_per_motor"}] and [x["part_id"] for x in out["changes"]] == ["pt_shaft"]


def test_the_price_source_follows_the_row_only_while_the_row_keeps_that_price(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft"])
    prices(env, o["id"], {"lines": {"pt_shaft": {"unit_price": 12.5, "currency": "EUR"}}})
    c.post(f"{URL}/orders/{o['id']}/prices/apply-to-bom", headers=h, json={})
    got = c.get(f"{URL}/costs", headers=h).json()
    row = next(r for r in got["rows"] if r["part_id"] == "pt_shaft")
    assert row["unit_price"] == 25.0 and row["price_source"]["number"] == o["number"]
    payload = {"rows": [{"part_id": "pt_shaft", "unit_price": 25.0, "currency": "EUR", "note": "kept"}], "extras": [], "margin_pct": 0}
    assert c.put(f"{URL}/costs", headers=h, json=payload).status_code == 200                  # saved unchanged by the cost sheet: the source stays
    assert cost_row("pt_shaft")["price_source"]["order_id"] == o["id"]
    payload["rows"][0]["unit_price"] = 30.0                                                    # a price typed over it: no source any more
    assert c.put(f"{URL}/costs", headers=h, json=payload).status_code == 200
    assert "price_source" not in next(r for r in c.get(f"{URL}/costs", headers=h).json()["rows"] if r["part_id"] == "pt_shaft")
    assert costs_write.source_of_row({"unit_price": 1.0, "currency": "EUR", "price_source": {"unit_price": 2.0, "currency": "EUR"}}) is None
