"""The motor BOM's price per motor and piece prices (2026-12-16).

On the motor list ``costs.json`` ``unit_price`` is the price of the line PER MOTOR (piece price x quantity per motor): the cost summary adds each row
once.  ``PUT .../costs`` also takes ``piece_price`` (converted with the quantity per motor); ``PUT .../bom`` keeps the piece price of a priced part whose
quantity per motor changes and rescales the stored price per motor.
"""
from __future__ import annotations

import json

import pytest

from motor_ai_sim.production import costs_write, models, store
from tests.test_production_access import CONFIG, DIE, prod_env  # noqa: F401
from tests.test_production_costs import setup_production_with_bom  # noqa: F401


def _url(tail: str) -> str:
    return f"/api/production/{DIE}/{CONFIG}/{tail}"


def _bom(s, p3_qty=1, p3_per_order=False):
    p3 = {"part_id": s["p3"]["id"], "per_order": True, "fixed_qty": 3} if p3_per_order else {"part_id": s["p3"]["id"], "qty_per_motor": p3_qty}
    return {"rows": [{"part_id": s["p1"]["id"], "qty_per_motor": 1}, {"part_id": s["p2"]["id"], "qty_per_motor": 28}, p3]}


def _row(client, h, pid):
    return next(r for r in client.get(_url("costs"), headers=h).json()["rows"] if r["part_id"] == pid)


def _audit(action_entity):
    lines = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines() if x.strip()]
    return [a for a in lines if a.get("entity") == action_entity]


def test_the_summary_adds_the_price_per_motor_once_and_a_piece_price_in_that_field_counts_one_piece():
    """The reported case: a part with 2 per motor.  The stored value is the line per motor, so it is added once; a piece price written into it counts
    one piece - by design, which is why ``piece_price`` exists."""
    bom = [{"part_id": "a", "qty_per_motor": 2}, {"part_id": "b", "qty_per_motor": 1}]
    per_motor = [{"part_id": "a", "unit_price": costs_write.stored_price(5.0, 2, False), "currency": "CNY"},
                 {"part_id": "b", "unit_price": 3.0, "currency": "CNY"}]
    assert models.compute_cost_summary(bom, per_motor, [], 0.0, 1)["parts_subtotal"] == 13.0        # 5 x 2 + 3
    piece_in_field = [{**per_motor[0], "unit_price": 5.0}, per_motor[1]]
    assert models.compute_cost_summary(bom, piece_in_field, [], 0.0, 1)["parts_subtotal"] == 8.0     # one piece only


def test_piece_price_is_converted_with_the_quantity_per_motor(prod_env, setup_production_with_bom):
    client, h, s = prod_env["client"], prod_env["engineer"], setup_production_with_bom
    r = client.put(_url("costs"), headers=h, json={"rows": [
        {"part_id": s["p1"]["id"], "unit_price": 120.0, "currency": "CNY"},
        {"part_id": s["p2"]["id"], "piece_price": 3.0, "currency": "CNY"},                         # 28 per motor
        {"part_id": s["p3"]["id"], "piece_price": 50.0, "unit_price": 50.0, "currency": "CNY"}],    # both, and they agree (1 per motor)
        "extras": [], "margin_pct": 0})
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["parts_subtotal"] == 120.0 + 84.0 + 50.0
    assert _row(client, h, s["p2"]["id"])["unit_price"] == 84.0
    stored = store.load_file(DIE, CONFIG, "costs.json")["rows"]
    assert all("piece_price" not in x for x in stored)                                           # the stored meaning stays unit_price per motor


@pytest.mark.parametrize("row, words", [
    ({"piece_price": 3.0, "unit_price": 3.0}, "disagrees"),                                        # 3 x 28 = 84, not 3
    ({"piece_price": "x"}, "must be a number"),
    ({"piece_price": -1}, "zero or more"),
])
def test_a_piece_price_that_cannot_be_stored_is_refused_and_nothing_changes(prod_env, setup_production_with_bom, row, words):
    client, h, s = prod_env["client"], prod_env["engineer"], setup_production_with_bom
    before = store.load_file(DIE, CONFIG, "costs.json")
    r = client.put(_url("costs"), headers=h, json={"rows": [{"part_id": s["p2"]["id"], "currency": "CNY", **row}], "extras": [], "margin_pct": 0})
    assert r.status_code == 422 and words in r.text, r.text
    assert store.load_file(DIE, CONFIG, "costs.json") == before


def test_a_piece_price_on_a_per_order_line_or_a_part_outside_the_list_is_refused(prod_env, setup_production_with_bom):
    client, h, s = prod_env["client"], prod_env["engineer"], setup_production_with_bom
    assert client.put(_url("bom"), headers=h, json=_bom(s, p3_per_order=True)).status_code == 200
    r = client.put(_url("costs"), headers=h, json={"rows": [{"part_id": s["p3"]["id"], "piece_price": 4.0, "currency": "CNY"}], "extras": [], "margin_pct": 0})
    assert r.status_code == 422 and "per-order" in r.text
    r = client.put(_url("costs"), headers=h, json={"rows": [{"part_id": "no-such-part", "piece_price": 4.0, "currency": "CNY"}], "extras": [], "margin_pct": 0})
    assert r.status_code == 422 and "in the BOM" in r.text


def test_the_tooling_list_stores_the_piece_price_as_it_is():
    out = costs_write.resolve_piece_prices([{"part_id": "t", "piece_price": 7.5, "currency": "EUR"}], [{"part_id": "t", "qty_per_motor": 4}], True)
    assert out == [{"part_id": "t", "unit_price": 7.5, "currency": "EUR"}]


def test_a_quantity_change_keeps_the_piece_price_and_says_so(prod_env, setup_production_with_bom):
    client, h, s = prod_env["client"], prod_env["engineer"], setup_production_with_bom
    pid = s["p3"]["id"]
    client.put(_url("costs"), headers=h, json={"rows": [
        {"part_id": s["p1"]["id"], "unit_price": 120.0, "currency": "CNY"}, {"part_id": pid, "unit_price": 50.0, "currency": "CNY"}],
        "extras": [], "margin_pct": 0})
    r = client.put(_url("bom"), headers=h, json=_bom(s, p3_qty=2))
    assert r.status_code == 200, r.text
    assert r.json()["rescaled"] == [{"part_id": pid, "qty": {"old": 1, "new": 2}, "piece_price": 50.0, "currency": "CNY",
                                     "old": {"unit_price": 50.0}, "new": {"unit_price": 100.0}}]
    assert _row(client, h, pid)["unit_price"] == 100.0
    assert _row(client, h, s["p1"]["id"])["unit_price"] == 120.0                                 # untouched
    (entry,) = _audit("costs_rescale")
    assert entry["snapshot"]["changes"][0]["part_id"] == pid and "piece price is kept" in entry["snapshot"]["why"]
    # the same rows again: nothing moves; an unpriced part (p2) never appears
    r = client.put(_url("bom"), headers=h, json={"rows": [*_bom(s, p3_qty=2)["rows"][:1], {"part_id": s["p2"]["id"], "qty_per_motor": 30},
                                                          {"part_id": pid, "qty_per_motor": 2}]})
    assert r.json()["rescaled"] == []


def test_a_per_order_switch_is_not_rescaled_and_existing_rows_never_change_by_themselves(prod_env, setup_production_with_bom):
    client, h, s = prod_env["client"], prod_env["engineer"], setup_production_with_bom
    pid = s["p3"]["id"]
    client.put(_url("costs"), headers=h, json={"rows": [{"part_id": pid, "unit_price": 50.0, "currency": "CNY"}], "extras": [], "margin_pct": 0})
    assert client.put(_url("bom"), headers=h, json=_bom(s, p3_per_order=True)).json()["rescaled"] == []
    assert client.put(_url("bom"), headers=h, json=_bom(s, p3_qty=1)).json()["rescaled"] == []       # back from per-order: no old quantity to scale from
    assert _row(client, h, pid)["unit_price"] == 50.0


def test_a_price_source_moves_with_the_rescaled_price(prod_env, setup_production_with_bom):
    client, h, s = prod_env["client"], prod_env["engineer"], setup_production_with_bom
    pid = s["p3"]["id"]
    costs_write.apply_piece_price(DIE, CONFIG, False, [{"part_id": pid, "piece_price": 50.0, "currency": "CNY", "qty_per_motor": 1}],
                                  {"kind": "order", "order_id": "o1", "number": "PO-1", "at": "2026-12-16T10:00:00Z", "by": "x@example.com"})
    assert _row(client, h, pid)["price_source"]["kind"] == "order"
    client.put(_url("bom"), headers=h, json=_bom(s, p3_qty=3))
    row = _row(client, h, pid)
    assert row["unit_price"] == 150.0 and row["price_source"]["kind"] == "order" and row["price_source"]["unit_price"] == 150.0
