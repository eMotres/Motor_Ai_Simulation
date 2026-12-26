"""A BOM row ordered per ORDER, not per motor (owner 2026-12-04: three uncut gap-pad sheets cover a batch): the row keeps a fixed quantity, the order line takes it as
computed whatever the number of motors, the cost roll-up divides that line by the motors, the Excel files say "per order".  Existing rows are unchanged."""
from __future__ import annotations

import io

from openpyxl import load_workbook

from motor_ai_sim.production import bom_xlsx, models, order as O, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file, xlsx_cells  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401


def test_normalize_keeps_a_per_order_row_and_leaves_every_other_row_as_it_was():
    rows = models.normalize_bom_rows([{"part_id": "a", "qty_per_motor": 3, "order_total": 30},
                                      {"part_id": "b", "per_order": True, "fixed_qty": 3, "qty_per_motor": 9, "order_total": 99},
                                      {"part_id": "c", "per_order": True},
                                      {"part_id": "d", "per_order": "yes", "qty_per_motor": 2}], {"a", "b", "c", "d"})
    assert rows[0] == {"part_id": "a", "qty_per_motor": 3, "order_total": 30}                       # bit-identical: no new keys
    assert rows[1] == {"part_id": "b", "qty_per_motor": 0, "order_total": 3, "per_order": True, "fixed_qty": 3}
    assert rows[2]["fixed_qty"] == 1 and rows[2]["qty_per_motor"] == 0
    assert rows[3] == {"part_id": "d", "qty_per_motor": 2, "order_total": 0}                        # only a real true marks a row
    assert models.is_per_order(rows[1]) and not models.is_per_order(rows[0]) and models.fixed_qty(rows[1]) == 3 and models.fixed_qty(rows[0]) == 0


def test_the_order_line_takes_the_fixed_quantity_whatever_the_number_of_motors(env):
    def per_order(d):
        for r in d["rows"]:
            if r["part_id"] == "pt_cover":
                r.clear()
                r.update({"part_id": "pt_cover", "qty_per_motor": 0, "order_total": 3, "per_order": True, "fixed_qty": 3})
    store.mutate_file(DIE, CONFIG, "bom.json", per_order)
    lines = O.build_lines(DIE, CONFIG, "", "bom.json", [{"part_id": "pt_cover"}, {"part_id": "pt_shaft"}], 10)
    by = {ln["part_id"]: ln for ln in lines}
    assert by["pt_cover"]["qty"] == 3 and by["pt_cover"]["qty_computed"] == 3 and by["pt_cover"]["per_order"] is True and by["pt_cover"]["qty_per_motor"] == 0
    assert by["pt_shaft"]["qty"] == 20 and "per_order" not in by["pt_shaft"]                       # a normal row: 2 per motor x 10 motors
    spare = O.build_lines(DIE, CONFIG, "", "bom.json", [{"part_id": "pt_cover", "spares": 1}], 10)[0]
    assert spare["qty"] == 4 and spare["spares"] == 1


def test_the_cost_roll_up_divides_a_per_order_line_by_the_motors():
    bom = [{"part_id": "a", "per_order": True, "fixed_qty": 3}, {"part_id": "b"}]
    cost = [{"part_id": "a", "unit_price": 300.0, "currency": "CNY"}, {"part_id": "b", "unit_price": 10.0, "currency": "CNY"}]
    s = models.compute_cost_summary(bom, cost, [], 0.0, 10)
    assert s["cost_per_motor"] == 40.0 and s["order_cost_total"] == 400.0                           # 300 for the whole order = 30 per motor, + 10
    assert models.compute_cost_summary(bom, cost, [], 0.0, 0)["cost_per_motor"] == 310.0             # no order quantity: the line as it is


def test_the_factory_excel_says_per_order_and_the_editor_file_round_trips_the_fixed_quantity():
    parts = [{"id": "a", "name": {"en": "Gap pad sheet", "zh": "导热垫片"}, "kind": "purchased"}, {"id": "b", "name": {"en": "Shaft", "zh": "轴"}, "kind": "made"}]
    rows = [{"part_id": "a", "qty_per_motor": 0, "order_total": 3, "per_order": True, "fixed_qty": 3}, {"part_id": "b", "qty_per_motor": 2, "order_total": 20}]
    ws = load_workbook(io.BytesIO(bom_xlsx.build_factory_workbook(parts, rows, {}))).worksheets[0]
    body = {r[0]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    assert body["a"][9] == bom_xlsx.PER_ORDER_TEXT and body["a"][10] == 3 and body["b"][9] == 2 and body["b"][10] == 20
    wb = load_workbook(io.BytesIO(bom_xlsx.build_workbook(parts, rows, [], "", None, 10))).worksheets[0]
    assert {r[0]: r[4] for r in wb.iter_rows(min_row=2, values_only=True)} == {"a": 3, "b": 2}       # the editor's file carries the fixed quantity
    doc = {"rows": [dict(rows[0]), dict(rows[1])]}
    bom_xlsx.apply_to_bom(doc, {"rows": [{"part_id": "a", "add_row": False, "values": {"qty": 5}}]}, 10)
    assert doc["rows"][0] == {"part_id": "a", "qty_per_motor": 0, "order_total": 5, "per_order": True, "fixed_qty": 5}


def test_the_order_tracker_needs_the_fixed_quantity_of_a_per_order_line():
    """It took 1 per motor for such a line: three sheets for a batch of 10 motors showed "0 / 10" and one received sheet never counted as enough or as short."""
    row = {"part_id": "a", "qty_per_motor": 0, "order_total": 3, "per_order": True, "fixed_qty": 3}
    got = models.enrich_procurement_row({"part_id": "a", "receipts": [{"date": "2026-12-01", "qty": 3, "accepted": 3, "rejected": 0}]}, bom_row=row, part={"id": "a", "qty_per_motor": 1}, order_quantity=10)
    assert got["qty_needed"] == 3 and got["qty_per_motor"] == 0 and got["status"] == "received"
    assert models.enrich_procurement_row({"part_id": "a"}, bom_row={"part_id": "a", "qty_per_motor": 2}, part=None, order_quantity=10)["qty_needed"] == 20


def test_the_order_sheet_says_per_order_instead_of_zero_per_motor(env):
    def per_order(d):
        for r in d["rows"]:
            if r["part_id"] == "pt_cover":
                r.clear()
                r.update({"part_id": "pt_cover", "qty_per_motor": 0, "order_total": 3, "per_order": True, "fixed_qty": 3})
    store.mutate_file(DIE, CONFIG, "bom.json", per_order)
    made = order(env, ["pt_cover", "pt_shaft"]).json()["order"]
    rows = {str(r[1]).split("\n")[0]: r for r in xlsx_cells(env, made["id"]) if str(r[0] or "").isdigit()}
    assert rows["End cover"][6:10] == [bom_xlsx.PER_ORDER_TEXT, None, 0, 3]                          # it read "0 per motor, 10 motors, total 3"
    assert rows["Rotor shaft"][6:10] == [2, 10, 0, 20]


def test_an_order_without_a_delivery_time_is_late_only_by_a_date_somebody_set():
    row = {"part_id": "a", "ordered_on": "2026-12-01", "lead_time_days": 0}

    def got(**kw):
        return models.enrich_procurement_row({**row, **kw}, bom_row={"part_id": "a", "qty_per_motor": 1}, order_quantity=1, today="2026-12-20")
    assert (got()["status"], got()["expected_arrival"]) == ("ordered", None)
    assert got(need_by="2027-01-15")["status"] == "ordered"
    assert got(need_by="2026-12-10")["status"] == "late"
    assert got(lead_time_days=10)["status"] == "late"
    assert got(lead_time_days=40)["status"] == "ordered"
