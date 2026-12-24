"""One quantity per part: the part card, the assembly picture and the checklist show the quantity of the part's LINE in the list (the number that is
ordered and priced), and a change on the part card changes that line, with the piece price kept like in the table."""
from __future__ import annotations

import pytest

from motor_ai_sim.production import checklist, store
from tests.test_production_access import CONFIG, DIE, prod_env                                    # noqa: F401 - fixtures
from tests.test_production_costs import setup_production_with_bom                                  # noqa: F401

URL = f"/api/production/{DIE}/{CONFIG}"


@pytest.fixture()
def prod(prod_env, setup_production_with_bom):                                                     # noqa: F811
    client, head = prod_env["client"], prod_env["engineer"]
    ids = {k: setup_production_with_bom[k]["id"] for k in ("p1", "p2", "p3")}

    class P:
        magnet, shaft, core = ids["p2"], ids["p3"], ids["p1"]

        def part(self, pid):
            return next(p for p in client.get(f"{URL}/parts", headers=head).json()["parts"] if p["id"] == pid)

        def row(self, pid, name="bom.json"):
            return next((r for r in store.load_file(DIE, CONFIG, name)["rows"] if r["part_id"] == pid), None)

        def patch(self, pid, **body):
            return client.patch(f"{URL}/parts/{pid}", headers=head, json=body)

        def save_rows(self, change):
            rows = [{**r, **change.get(r["part_id"], {})} for r in store.load_file(DIE, CONFIG, "bom.json")["rows"]]
            for r in rows:
                r.pop("order_total", None)
            assert client.put(f"{URL}/bom", headers=head, json={"rows": rows}).status_code == 200

        def price(self, rows):
            assert client.put(f"{URL}/costs", headers=head, json={"rows": rows, "extras": [], "margin_pct": 0}).status_code == 200

        def costs(self, pid):
            return next(r for r in store.load_file(DIE, CONFIG, "costs.json")["rows"] if r["part_id"] == pid)["unit_price"]
    return P()


def _requirement(pid):
    return next(i for i in checklist.build(DIE, CONFIG)["items"] if i["key"] == "part:%s" % pid)["requirement"]


def test_a_quantity_changed_in_the_table_is_the_quantity_of_the_part_and_of_the_checklist(prod):
    prod.save_rows({prod.magnet: {"qty_per_motor": 56}})
    assert prod.part(prod.magnet)["qty_per_motor"] == 56                                           # was 28: the number the part was made with
    assert "Quantity per unit: 56;" in _requirement(prod.magnet)["en"] and "每台用量：56；" in _requirement(prod.magnet)["zh"]
    assert "Quantity per unit: 1;" in _requirement(prod.shaft)["en"]                               # an untouched part keeps its text (and its status)


def test_a_quantity_changed_on_the_part_card_changes_the_ordered_line_and_keeps_the_piece_price(prod):
    prod.price([{"part_id": prod.magnet, "unit_price": 56.0, "currency": "CNY", "note": None}])     # 28 magnets at 2.00
    r = prod.patch(prod.magnet, qty_per_motor=30)
    assert r.status_code == 200 and r.json()["qty_per_motor"] == 30
    assert (prod.row(prod.magnet)["qty_per_motor"], prod.row(prod.magnet)["order_total"]) == (30, 1500)            # 50 motors
    assert prod.costs(prod.magnet) == 60.0                                                          # still 2.00 a piece
    assert prod.row(prod.shaft)["qty_per_motor"] == 1 and prod.part(prod.magnet)["qty_per_motor"] == 30


@pytest.mark.parametrize("typed", ["abc", "1.5", -2, None, True, "1,000"])
def test_a_quantity_that_is_no_whole_number_is_refused_and_nothing_is_stored(prod, typed):
    r = prod.patch(prod.magnet, qty_per_motor=typed, spec="other")
    assert r.status_code == 422 and "whole number" in r.json()["detail"]
    assert prod.part(prod.magnet)["qty_per_motor"] == 28 and prod.part(prod.magnet)["spec"] != "other" and prod.row(prod.magnet)["qty_per_motor"] == 28


def test_no_quantity_at_all_is_refused_for_a_part_of_the_list(prod):
    assert prod.patch(prod.magnet, qty_per_motor=0).status_code == 422 and prod.row(prod.magnet)["qty_per_motor"] == 28


def test_the_old_number_of_a_page_opened_before_the_list_changed_does_not_take_the_list_back(prod):
    store.mutate_file(DIE, CONFIG, "bom.json", lambda d: [r.update(qty_per_motor=56, order_total=2800) for r in d["rows"] if r["part_id"] == prod.magnet] and None)
    r = prod.patch(prod.magnet, name={"en": "Magnet N48", "zh": "磁钢"}, qty_per_motor=28)
    assert r.status_code == 409 and "56 per motor" in r.json()["detail"] and prod.row(prod.magnet)["qty_per_motor"] == 56
    assert prod.patch(prod.magnet, qty_per_motor=56).status_code == 200                              # the number of the list: the record follows
    assert prod.patch(prod.magnet, qty_per_motor=28).status_code == 200 and prod.row(prod.magnet)["qty_per_motor"] == 28


def test_a_line_with_one_quantity_for_the_whole_order_says_so_and_is_changed_in_the_list_only(prod):
    prod.save_rows({prod.core: {"per_order": True, "fixed_qty": 3}})
    part = prod.part(prod.core)
    assert (part["qty_per_motor"], part["per_order"], part["fixed_qty"]) == (0, True, 3)
    assert "Quantity for the whole order: 3;" in _requirement(prod.core)["en"] and "整个订单用量：3；" in _requirement(prod.core)["zh"]
    assert prod.patch(prod.core, qty_per_motor=1, spec="new").status_code == 200                     # the number an open page still holds: nothing changes
    r = prod.patch(prod.core, qty_per_motor=4)
    assert r.status_code == 422 and "whole order" in r.json()["detail"] and prod.row(prod.core)["fixed_qty"] == 3
    assert "per_order" not in prod.part(prod.shaft)


def test_a_part_in_no_list_keeps_a_number_of_its_own(prod):
    store.mutate_file(DIE, CONFIG, "bom.json", lambda d: {"rows": [r for r in d["rows"] if r["part_id"] != prod.shaft]})
    assert prod.patch(prod.shaft, qty_per_motor="4").status_code == 200
    assert prod.part(prod.shaft)["qty_per_motor"] == 4 and prod.row(prod.shaft) is None
