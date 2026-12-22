"""BOM category "Tooling and setup" (owner 2026-12-22): costs of the ORDER that are no components (coil tooling, machine set-up).

Pinned: such a line is one BOM line and one order line like any other, paid once per order; it is totalled apart from the components; it is in no part
count, assembly, checklist, process step or nesting; a supplier limited to categories sees it only with the category.  Synthetic data only."""
from __future__ import annotations

import io

from openpyxl import load_workbook

from motor_ai_sim.production import bom_xlsx, categories as C, checklist, models, order as O, process_steps, scope, store
from tests.test_production_access import prod_env  # noqa: F401
from tests.test_production_order import CONFIG, DIE, URL, env, order  # noqa: F401
from tests.test_production_category_scope import D, P, SUP, SUP2, ADMIN as SCOPE_ADMIN, C as SC, env as scope_env  # noqa: F401

TOOL = {"name": {"en": "Coil tooling", "zh": "线圈模具"}, "kind": "purchased", "category": "tooling_setup"}


def add_tool(env, price=None):
    c, h = env["client"], env["engineer"]
    pid = c.post(f"{URL}/parts", headers=h, json=TOOL).json()["id"]
    if price is not None:
        rows = [{"part_id": pid, "unit_price": price, "currency": "CNY"}, {"part_id": "pt_shaft", "unit_price": 10.0, "currency": "CNY"}]
        store.save_file(DIE, CONFIG, "costs.json", {"rows": rows, "extras": [{"id": "x1", "name": {"en": "Labour"}, "amount": 5.0, "currency": "CNY"}]})
    return pid


def bom_row(pid):
    return next(r for r in store.load_file(DIE, CONFIG, "bom.json")["rows"] if r["part_id"] == pid)


def test_the_category_is_a_service_and_never_a_proposal():
    row = next(c for c in C.CATEGORIES if c["id"] == "tooling_setup")
    assert (row["en"], row["zh"]) == ("Tooling and setup", "模具与调试")
    assert not C.wants_dxf("tooling_setup") and not C.is_laser("tooling_setup")
    assert [c["id"] for c in C.CATEGORIES if C.is_service(c["id"])] == ["tooling_setup"]
    assert C.proposal({"name": {"en": "Coil tooling"}, "kind": "purchased"})[0] != "tooling_setup"
    assert C.service_part_ids([{"id": "a", "category": "tooling_setup"}, {"id": "b", "category": "cnc"}, {"id": "c"}]) == {"a"}


def test_the_summary_splits_the_lines_and_divides_the_order_price_by_the_motors():
    bom = [{"part_id": "t", "per_order": True, "fixed_qty": 1}, {"part_id": "sheet", "per_order": True, "fixed_qty": 3}, {"part_id": "a"}, {"part_id": "t2", "per_order": True}]
    cost = [{"part_id": "t", "unit_price": 500.0, "currency": "CNY"}, {"part_id": "sheet", "unit_price": 300.0, "currency": "CNY"},
            {"part_id": "a", "unit_price": 10.0, "currency": "CNY"}, {"part_id": "t2", "unit_price": 20.0, "currency": "EUR"}]
    extras = [{"id": "x", "name": {"en": "Labour"}, "amount": 5.0, "currency": "CNY"}]
    s = models.compute_cost_summary(bom, cost, extras, 0.0, 10, service_ids={"t", "t2"})
    cny, eur = ({b["currency"]: b for b in s["by_currency"]}[k] for k in ("CNY", "EUR"))
    assert (cny["parts_subtotal"], cny["tooling_subtotal"], cny["extra_subtotal"], cny["cost_per_motor"]) == (40.0, 50.0, 5.0, 95.0)
    assert (cny["order_parts_total"], cny["order_tooling_total"], cny["order_cost_total"]) == (400.0, 500.0, 950.0)    # a raw sheet stays a component
    assert eur["tooling_subtotal"] == 2.0 and eur["parts_subtotal"] == 0.0 and s["missing_prices_count"] == 0
    # without service lines every older number is what it was
    old = models.compute_cost_summary(bom[1:3], cost, extras, 0.0, 10)
    assert old["tooling_subtotal"] == 0.0 and old["parts_subtotal"] == 40.0 and old["cost_per_motor"] == 45.0


def test_a_new_line_is_per_order_and_the_page_gets_the_split(env):
    pid = add_tool(env, 500.0)
    assert bom_row(pid) == {"part_id": pid, "qty_per_motor": 0, "order_total": 1, "per_order": True, "fixed_qty": 1}
    c, h = env["client"], env["engineer"]
    s = c.get(f"{URL}/costs", headers=h).json()["summary"]
    assert (s["parts_subtotal"], s["tooling_subtotal"], s["extra_subtotal"], s["order_tooling_total"], s["order_cost_total"]) == (10.0, 50.0, 5.0, 500.0, 650.0)
    # a client that sends the line per motor cannot take it off "per order"; the other rows keep what was sent
    rows = [{"part_id": pid, "qty_per_motor": 1, "order_total": 10}, {"part_id": "pt_shaft", "qty_per_motor": 2, "order_total": 20}]
    assert c.put(f"{URL}/bom", headers=h, json={"rows": rows}).status_code == 200
    assert bom_row(pid)["per_order"] is True and bom_row(pid)["fixed_qty"] == 1 and "per_order" not in bom_row("pt_shaft")


def test_giving_the_category_to_a_part_keeps_the_cost_of_the_order(env):
    c, h = env["client"], env["engineer"]
    src = {"kind": "quote", "number": "Q1", "unit_price": 12.0}
    store.save_file(DIE, CONFIG, "costs.json", {"rows": [{"part_id": "pt_misc", "unit_price": 12.0, "currency": "CNY", "price_source": src}], "extras": []})
    before = c.get(f"{URL}/costs", headers=h).json()["summary"]["order_cost_total"]
    assert c.patch(f"{URL}/parts/pt_misc", headers=h, json={"category": "tooling_setup"}).status_code == 200
    assert bom_row("pt_misc")["per_order"] is True and bom_row("pt_misc")["fixed_qty"] == 1
    row = next(r for r in store.load_file(DIE, CONFIG, "costs.json")["rows"] if r["part_id"] == "pt_misc")
    assert row["unit_price"] == 120.0
    s = c.get(f"{URL}/costs", headers=h).json()["summary"]
    assert before == s["order_cost_total"] == s["order_tooling_total"] == 120.0
    # once is once: the same category again, or another field, changes no price
    c.patch(f"{URL}/parts/pt_misc", headers=h, json={"category": "tooling_setup"})
    assert next(r for r in store.load_file(DIE, CONFIG, "costs.json")["rows"] if r["part_id"] == "pt_misc")["unit_price"] == 120.0


def test_a_per_order_row_of_a_component_is_left_as_it_is(env):
    row = {"part_id": "pt_cover", "qty_per_motor": 0, "order_total": 3, "per_order": True, "fixed_qty": 3}
    store.mutate_file(DIE, CONFIG, "bom.json", lambda d: d.update(rows=[dict(row) if r["part_id"] == "pt_cover" else r for r in d["rows"]]))
    store.save_file(DIE, CONFIG, "costs.json", {"rows": [{"part_id": "pt_cover", "unit_price": 300.0, "currency": "CNY"}], "extras": []})
    c, h = env["client"], env["engineer"]
    s = c.get(f"{URL}/costs", headers=h).json()["summary"]
    assert s["parts_subtotal"] == 30.0 and s["tooling_subtotal"] == 0.0
    # a per-order row that gets the category keeps its quantity and its price (already the order's)
    c.patch(f"{URL}/parts/pt_cover", headers=h, json={"category": "tooling_setup"})
    assert bom_row("pt_cover") == row and c.get(f"{URL}/costs", headers=h).json()["summary"]["order_tooling_total"] == 300.0


def test_no_part_count_assembly_checklist_or_step_has_the_line(env):
    c, h = env["client"], env["engineer"]
    before = c.get(f"{URL}/procurement", headers=h).json()
    pid = add_tool(env)
    after = c.get(f"{URL}/procurement", headers=h).json()
    assert after["summary"] == before["summary"] and pid in {r["part_id"] for r in after["rows"]}      # visible, not counted
    parts = store.load_file(DIE, CONFIG, "parts.json")["parts"]
    asm = c.get(f"{URL}/assembly", headers=h)
    assert asm.status_code == 200 and pid not in str(asm.json()["tree"])
    assert pid not in str(models.build_assembly_tree(parts, "motor"))
    kept = next(p for p in models.ensure_default_assembly(parts, DIE, CONFIG) if p["id"] == pid)
    assert not kept.get("parent_id")
    text = str(checklist.generate(DIE, CONFIG))
    assert "Rotor shaft" in text and "Coil tooling" not in text
    assert [p["id"] for p in process_steps.resolve_parts({"parts": [pid, "pt_shaft"]}, parts)] == ["pt_shaft"]


def test_an_order_is_one_list_with_components_and_the_line(env):
    pid = add_tool(env)
    r = order(env, ["pt_shaft", pid])
    assert r.status_code == 200, r.text
    lines = {ln["part_id"]: ln for ln in O.build_lines(DIE, CONFIG, "", "bom.json", [{"part_id": "pt_shaft"}, {"part_id": pid}], 10)}
    assert lines[pid]["qty"] == 1 and lines[pid]["per_order"] is True and lines["pt_shaft"]["qty"] == 20
    assert O.summary({"id": "o", "lines": list(lines.values())})["pieces"] == 20                     # the shaft only


def test_the_excel_lists_the_components_first():
    parts = [{"id": "t", "category": "tooling_setup", "name": {"en": "Set-up", "zh": ""}, "kind": "bought"}, {"id": "o", "name": {"en": "Label", "zh": ""}, "kind": "made"},
             {"id": "c", "category": "cnc", "name": {"en": "Shaft", "zh": ""}, "kind": "made"}]
    rows = [{"part_id": "t", "qty_per_motor": 0, "per_order": True, "fixed_qty": 1, "order_total": 1}, {"part_id": "o", "qty_per_motor": 1}, {"part_id": "c", "qty_per_motor": 1}]
    ws = load_workbook(io.BytesIO(bom_xlsx.build_factory_workbook(parts, rows, {}))).worksheets[0]
    ids = [r[0] for r in ws.iter_rows(min_row=2, values_only=True) if r[0] in ("t", "o", "c")]
    assert ids == ["c", "o", "t"]


def test_a_category_supplier_sees_the_line_only_with_the_category(scope_env):
    client, h = scope_env
    store.mutate_file(D, SC, "parts.json", lambda d: d["parts"].append({"id": "pt_tool", "name": {"en": "Coil tooling", "zh": "线圈模具"}, "kind": "purchased", "category": "tooling_setup"}))
    store.mutate_file(D, SC, "bom.json", lambda d: d["rows"].append({"part_id": "pt_tool", "qty_per_motor": 0, "order_total": 1, "per_order": True, "fixed_qty": 1}))
    r = client.post(f"/api/admin/production/{D}/{SC}/members", headers=h[SCOPE_ADMIN], json={"email": SUP2, "role": "oem", "categories": ["tooling_setup"]})
    assert r.status_code == 200, r.text

    def seen(who):
        parts = client.get(f"{P}/parts", headers=h[who])
        bom = client.get(f"{P}/bom", headers=h[who])
        assert parts.status_code == bom.status_code == 200
        return {p["id"] for p in parts.json()["parts"]}, {x["part_id"] for x in bom.json()["rows"]}
    assert seen(SUP) == ({"pt_cnc1", "pt_cnc2"},) * 2                                                 # the CNC supplier: not there at all
    assert "Coil tooling" not in client.get(f"{P}/parts", headers=h[SUP]).text
    assert seen(SUP2) == ({"pt_tool"},) * 2
    assert "unit_price" not in client.get(f"{P}/bom", headers=h[SUP2]).text


def test_the_kind_word_bought_is_purchased(env):
    c, h = env["client"], env["engineer"]
    assert models.part_kind("bought") == "purchased" and models.part_kind("made") == "made" and models.part_kind("nonsense") is None
    store.mutate_file(DIE, CONFIG, "parts.json", lambda d: next(p for p in d["parts"] if p["id"] == "pt_misc").update(kind="bought"))
    assert next(p for p in c.get(f"{URL}/parts", headers=h).json()["parts"] if p["id"] == "pt_misc")["kind"] == "purchased"
    assert c.patch(f"{URL}/parts/pt_shaft", headers=h, json={"kind": "bought"}).json()["kind"] == "purchased"
    assert c.patch(f"{URL}/parts/pt_shaft", headers=h, json={"kind": "nonsense"}).status_code == 422


def test_the_category_changes_nothing_in_a_placed_order(env):
    c, h = env["client"], env["engineer"]
    ids = [r["part_id"] for r in store.load_file(DIE, CONFIG, "bom.json")["rows"]]
    first, rest = "pt_shaft", [i for i in ids if i != "pt_shaft"]
    store.mutate_file(DIE, CONFIG, "bom.json", lambda d: d["rows"].sort(key=lambda r: r["part_id"] != first))
    o = order(env, [first, "pt_cover"]).json()["order"]
    body = {"lines": {first: {"unit_price": 800.0, "currency": "CNY"}, "pt_cover": {"unit_price": 3.0, "currency": "CNY"}}}
    assert c.put(f"{URL}/orders/{o['id']}/prices", headers=h, json=body).status_code == 200
    assert c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={}).status_code == 200

    def stored():
        return next(x for x in store.load_file(DIE, CONFIG, "orders.json")["orders"] if x["id"] == o["id"])

    def shown():
        d = c.get(f"{URL}/orders/{o['id']}", headers=h).json()
        return [(ln["part_id"], ln["position"], ln["qty"], ln["category"], ln["price"]["unit_price"], ln["price"]["currency"]) for ln in d["lines"]]
    before, seen = stored(), shown()
    assert seen[0][:2] == (first, 1)
    assert c.patch(f"{URL}/parts/{first}", headers=h, json={"category": "tooling_setup"}).status_code == 200
    assert stored() == before and shown() == seen
    # a NEW order lists the components first, numbered from 1 without a gap, and this line after them
    lines = O.build_lines(DIE, CONFIG, "", "bom.json", [{"part_id": first}, {"part_id": "pt_cover"}], 10)
    assert [ln["part_id"] for ln in lines] == ["pt_cover", first] and lines[1]["position"] == len(ids)
    assert lines[0]["position"] == 1 + [r["part_id"] for r in store.load_file(DIE, CONFIG, "bom.json")["rows"] if r["part_id"] in rest].index("pt_cover")


def test_the_editors_excel_has_the_components_first_and_imports_back():
    parts = [{"id": "t", "category": "tooling_setup", "name": {"en": "Set-up", "zh": ""}, "kind": "purchased"}, {"id": "o", "name": {"en": "Label", "zh": ""}, "kind": "made"},
             {"id": "c", "category": "cnc", "name": {"en": "Shaft", "zh": ""}, "kind": "made"}]
    rows = [{"part_id": "t", "qty_per_motor": 0, "per_order": True, "fixed_qty": 1, "order_total": 1}, {"part_id": "o", "qty_per_motor": 1}, {"part_id": "c", "qty_per_motor": 1}]

    def ids(list_name):
        data = bom_xlsx.build_workbook(parts, rows, [], list_name)
        assert [r["part_id"] for r in bom_xlsx.parse_workbook(data)["rows"]] == [r[0] for r in load_workbook(io.BytesIO(data)).worksheets[0].iter_rows(min_row=2, values_only=True)]
        return [r["part_id"] for r in bom_xlsx.parse_workbook(data)["rows"]]
    assert ids("") == ["o", "c", "t"]                          # the list order is kept among the components
    assert ids("tooling") == ["t", "o", "c"]                   # the tooling list is not split
