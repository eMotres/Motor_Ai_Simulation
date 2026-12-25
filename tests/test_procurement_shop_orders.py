"""Shop orders in the BOM's Procurement: what a shop order bought counts for its part; joined on reading, never stored.  Synthetic data only."""
from __future__ import annotations

import datetime
import json

import pytest

from motor_ai_sim.production import assistant_orders, models, shop_orders as S, store

from tests.test_production_access import prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_order import CONFIG, DIE, URL, env, order  # noqa: F401 - the fixture
from tests.test_shop_orders import OTHER, _other_production

Y = datetime.datetime.now(datetime.timezone.utc).year
SHOP = f"{URL}/shop-orders"
DAY = f"{Y}-06-10"


def buy(env, qty, part_id="pt_bolt", **line):
    r = env["client"].post(SHOP, headers=env["admin"], json={
        "shop": "Generic Shop", "shop_order_number": "GS-1", "ordered_on": DAY, "currency": "EUR", "fees": [],
        "lines": [{"code": "X1", "description": "Bought", "qty": qty, "unit_price": 7.77, "part_id": part_id, **line}]})
    assert r.status_code == 200, r.text
    return r.json()["order"]


def state(env, o, **body):
    r = env["client"].patch(f"{SHOP}/{o['id']}", headers=env["admin"], json=body)
    assert r.status_code == 200, r.text


def rows(env, who="engineer"):
    r = env["client"].get(f"{URL}/procurement", headers=env[who])
    assert r.status_code == 200, r.text
    return {x["part_id"]: x for x in r.json()["rows"]}


def test_a_shop_order_orders_its_part_and_nothing_is_written(env):
    before, stored = rows(env), store.load_file(DIE, CONFIG, "procurement.json")
    assert before["pt_bolt"]["status"] == "not_ordered" and "shop" not in before["pt_bolt"]
    o = buy(env, 20)
    after = rows(env)
    row = after["pt_bolt"]
    assert row["status"] == "ordered" and row["qty_needed"] == 20 and row["ordered_on"] is None            # the row's own field stays its own
    assert row["shop"] == {"qty": 20, "received_qty": 0, "covered_qty": 20, "covered": True, "ordered_on": DAY, "orders": [
        {"number": o["number"], "shop": "Generic Shop", "status": "ordered", "ordered_on": DAY, "received_on": None, "qty": 20}]}
    assert {k: v for k, v in after.items() if k != "pt_bolt"} == {k: v for k, v in before.items() if k != "pt_bolt"}
    assert store.load_file(DIE, CONFIG, "procurement.json") == stored


def test_fewer_pieces_than_needed_are_partly_ordered_and_two_orders_add_up(env):
    buy(env, 5)
    row = rows(env)["pt_bolt"]
    assert row["status"] == "partly_ordered" and row["shop"]["covered_qty"] == 5 and row["shop"]["covered"] is False
    buy(env, 15)
    row = rows(env)["pt_bolt"]
    assert row["status"] == "ordered" and row["shop"]["covered_qty"] == 20 and len(row["shop"]["orders"]) == 2


def test_the_state_of_the_shop_order_is_the_state_of_the_part(env):
    o = buy(env, 20)
    state(env, o, status="partly_received")
    row = rows(env)["pt_bolt"]
    assert row["status"] == "partial" and row["received_qty"] == 0                                         # how many arrived is not recorded
    state(env, o, status="received", received_on=f"{Y}-06-20")
    row = rows(env)["pt_bolt"]
    assert row["status"] == "received" and row["received_qty"] == 20 and row["received_on"] == f"{Y}-06-20"
    state(env, o, status="cancelled")
    row = rows(env)["pt_bolt"]
    assert row["status"] == "not_ordered" and "shop" not in row


def test_a_received_order_of_a_part_of_the_need_is_partial(env):
    state(env, buy(env, 5), status="received", received_on=f"{Y}-06-20")
    row = rows(env)["pt_bolt"]
    assert row["status"] == "partial" and row["received_qty"] == 5 and row["received_on"] is None


def test_only_the_pieces_allocated_here_count_not_stock_and_not_another_production(env):
    _other_production(env)
    buy(env, 30, allocations=[{"die": DIE, "config": CONFIG, "part_id": "pt_bolt", "qty": 8},
                              {"die": DIE, "config": OTHER, "part_id": "pt_board", "qty": 12}], to_stock=10)
    assert rows(env)["pt_bolt"]["shop"]["covered_qty"] == 8
    assert S.covering(DIE, OTHER)["pt_board"][0]["qty"] == 12 and list(S.covering(DIE, OTHER)) == ["pt_board"]


def test_a_part_chosen_after_the_allocation_and_a_line_older_than_allocations_count(env):
    buy(env, 20, allocations=[{"die": DIE, "config": CONFIG, "part_id": "", "qty": 20}])
    assert rows(env)["pt_bolt"]["status"] == "ordered"
    doc = store.load_file(DIE, CONFIG, "shop_orders.json")
    doc["orders"][0]["lines"][0].pop("allocations")
    store.save_file(DIE, CONFIG, "shop_orders.json", doc)
    assert rows(env)["pt_bolt"]["shop"]["covered_qty"] == 20


def test_a_row_marked_by_hand_may_be_the_same_purchase_and_is_not_counted_twice(env):
    r = env["client"].put(f"{URL}/procurement/pt_bolt", headers=env["engineer"], json={"ordered_on": DAY})
    assert r.status_code == 200, r.text
    buy(env, 5)
    row = rows(env)["pt_bolt"]
    assert row["shop"]["covered_qty"] == 20 and row["ordered_on"] == DAY


def test_a_placed_order_and_a_shop_order_are_two_purchases(env):
    c = env["client"]
    placed = order(env, ["pt_bolt"], qty={"pt_bolt": 12}).json()["order"]
    assert c.post(f"{URL}/orders/{placed['id']}/ordered", headers=env["engineer"], json={}).status_code == 200
    buy(env, 5)
    row = rows(env)["pt_bolt"]
    assert row["qty_needed"] == 20 and row["shop"]["covered_qty"] == 17 and row["shop"]["covered"] is False


@pytest.mark.parametrize("who, reads", [("admin", True), ("engineer", True), ("oem_nda", False)])
def test_the_number_and_the_shop_go_to_who_reads_the_orders_and_a_price_to_nobody(env, who, reads):
    o = buy(env, 20)
    r = env["client"].get(f"{URL}/procurement", headers=env[who])
    if r.status_code != 200:                                                                               # no view of the BOM at all
        assert not reads
        return
    row = {x["part_id"]: x for x in r.json()["rows"]}["pt_bolt"]
    assert row["status"] == "ordered" and row["shop"]["covered_qty"] == 20
    assert (o["number"] in r.text) is reads and ("Generic Shop" in r.text) is reads
    assert "7.77" not in r.text and "price" not in json.dumps(row)


def test_the_schedule_and_the_assistant_count_the_same_purchase(env):
    data = [{"part_id": "a", "status": "ordered", "ordered_on": DAY}, {"part_id": "b", "status": "ordered", "ordered_on": None, "shop": {"covered": True, "ordered_on": DAY}}]
    done = models.update_auto_milestones([{"id": "m", "rule": "all_pos_placed"}], [], data, False)
    assert done[0]["done"] is True
    data[1]["shop"]["covered"] = False
    assert not models.update_auto_milestones([{"id": "m", "rule": "all_pos_placed"}], [], data, False)[0].get("done")
    o = buy(env, 5)
    assert assistant_orders._bought(DIE, CONFIG)["pt_bolt"] == {"shop_qty": 5, "shop_orders": [o["number"]]}
