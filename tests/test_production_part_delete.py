"""Deleting a production part never leaves anything pointing at it (2026-12-17: after parts were deleted, 14 BOM lines read "Unknown part"
and Make order listed raw ids).  Refused while an order that is not cancelled holds it or parts sit under it; its BOM lines (and their cost
rows) go with it only on ``?with_bom=1``; a repair route removes the lines left by earlier deletes; an order is never made from a deleted
part.  Synthetic data only."""
from __future__ import annotations

from motor_ai_sim.production import store

from tests.test_production_access import CONFIG, DIE, OEM_NDA, prod_env  # noqa: F401 - the fixture


def _setup(prod_env, parts, bom=(), tooling=(), costs=(), orders=()):  # noqa: F811
    body = {"title": {"en": "T", "zh": "T", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}}, "order_quantity": 5,
            "members": [{"email": OEM_NDA, "role": "oem"}]}
    assert prod_env["client"].post(f"/api/admin/production/{DIE}/{CONFIG}", headers=prod_env["admin"], json=body).status_code == 200
    store.save_file(DIE, CONFIG, "parts.json", {"parts": [dict(p) for p in parts]})
    store.save_file(DIE, CONFIG, "bom.json", {"rows": [{"part_id": p, "qty_per_motor": 2} for p in bom]})
    store.save_file(DIE, CONFIG, "bom_tooling.json", {"rows": [{"part_id": p, "qty_per_motor": 1} for p in tooling]})
    store.save_file(DIE, CONFIG, "costs.json", {"rows": [{"part_id": p, "unit_price": 1.0, "currency": "EUR"} for p in costs]})
    store.save_file(DIE, CONFIG, "orders.json", {"orders": [dict(o) for o in orders]})


def _part(pid, parent=None):
    return {"id": pid, "name": {"en": pid, "zh": pid}, "kind": "made", **({"parent_id": parent} if parent else {})}


def _ids(name):
    return [str(r.get("part_id")) for r in store.load_file(DIE, CONFIG, name).get("rows", [])]


def _del(prod_env, pid, with_bom=False):  # noqa: F811
    url = f"/api/production/{DIE}/{CONFIG}/parts/{pid}" + ("?with_bom=1" if with_bom else "")
    return prod_env["client"].delete(url, headers=prod_env["admin"])


def test_a_part_nothing_uses_is_deleted(prod_env):  # noqa: F811
    _setup(prod_env, [_part("pt_a"), _part("pt_b")])
    assert _del(prod_env, "pt_a").status_code == 200
    assert [p["id"] for p in store.load_file(DIE, CONFIG, "parts.json")["parts"]] == ["pt_b"]


def test_a_part_with_bom_lines_is_refused_unless_they_go_with_it(prod_env):  # noqa: F811
    _setup(prod_env, [_part("pt_a"), _part("pt_b")], bom=["pt_a", "pt_b"], tooling=["pt_a"], costs=["pt_a", "pt_b"])
    r = _del(prod_env, "pt_a")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "part_in_bom"
    assert r.json()["detail"]["bom"] == [{"list": "motor", "position": 1}, {"list": "tooling", "position": 1}]
    assert _ids("bom.json") == ["pt_a", "pt_b"]                                        # nothing removed by the refusal
    r = _del(prod_env, "pt_a", with_bom=True)
    assert r.status_code == 200 and {x["list"] for x in r.json()["bom_lines_removed"]} == {"motor", "tooling"}
    assert _ids("bom.json") == ["pt_b"] and _ids("bom_tooling.json") == [] and _ids("costs.json") == ["pt_b"]


def test_a_part_in_an_open_order_or_with_children_is_refused_even_with_its_bom(prod_env):  # noqa: F811
    order = {"id": "ord_1", "number": "PO-1", "status": "draft", "lines": [{"part_id": "pt_a", "qty": 2}]}
    _setup(prod_env, [_part("pt_a"), _part("pt_b"), _part("pt_c", parent="pt_b")], bom=["pt_a"], orders=[order])
    r = _del(prod_env, "pt_a", with_bom=True)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "part_in_use" and r.json()["detail"]["orders"][0]["number"] == "PO-1"
    r = _del(prod_env, "pt_b")
    assert r.status_code == 409 and r.json()["detail"]["children"] == ["pt_c"]
    assert len(store.load_file(DIE, CONFIG, "parts.json")["parts"]) == 3


def test_a_cancelled_order_does_not_hold_the_part(prod_env):  # noqa: F811
    order = {"id": "ord_1", "number": "PO-1", "status": "cancelled", "lines": [{"part_id": "pt_a", "qty": 2}]}
    _setup(prod_env, [_part("pt_a")], orders=[order])
    assert _del(prod_env, "pt_a").status_code == 200


def _repair(prod_env):  # noqa: F811
    r = prod_env["client"].post(f"/api/production/{DIE}/{CONFIG}/bom/remove-missing", headers=prod_env["admin"])
    assert r.status_code == 200, r.text
    return r.json()


def test_the_repair_removes_only_the_lines_of_missing_parts(prod_env):  # noqa: F811
    _setup(prod_env, [_part("pt_b")], bom=["pt_gone1", "pt_b", "pt_gone2"], tooling=["pt_gone1"], costs=["pt_gone1", "pt_b"])
    out = _repair(prod_env)
    assert (out["bom_lines_removed"], out["cost_rows_removed"]) == (3, 1)
    assert _ids("bom.json") == ["pt_b"] and _ids("bom_tooling.json") == [] and _ids("costs.json") == ["pt_b"]
    assert _repair(prod_env) == {"removed": [], "bom_lines_removed": 0, "cost_rows_removed": 0}      # idempotent


def test_a_row_without_a_part_id_is_left_alone(prod_env):  # noqa: F811
    """Only a NON-EMPTY part_id that names no part is missing; a row with none (an older format) is never guessed at."""
    _setup(prod_env, [_part("pt_b")])
    store.save_file(DIE, CONFIG, "bom.json", {"rows": [{"qty_per_motor": 1}, {"part_id": "", "qty_per_motor": 1}, {"part_id": None},
                                                         {"part_id": "pt_b", "qty_per_motor": 2}, {"part_id": "pt_gone", "qty_per_motor": 1}]})
    store.save_file(DIE, CONFIG, "costs.json", {"rows": [{"unit_price": 1.0}, {"part_id": "pt_gone", "unit_price": 2.0}]})
    out = _repair(prod_env)
    assert (out["bom_lines_removed"], out["cost_rows_removed"]) == (1, 1)
    rows = store.load_file(DIE, CONFIG, "bom.json")["rows"]
    assert len(rows) == 4 and [r.get("part_id") for r in rows] == [None, "", None, "pt_b"]
    assert store.load_file(DIE, CONFIG, "costs.json")["rows"] == [{"unit_price": 1.0}]


def test_cost_rows_of_deleted_parts_go_even_when_the_bom_was_already_cleaned(prod_env):  # noqa: F811
    """The BOM was cleaned by hand (PUT /bom with the surviving rows): the cost rows of the deleted parts were still there."""
    _setup(prod_env, [_part("pt_b")], bom=["pt_b"], costs=["pt_gone1", "pt_gone2", "pt_b"])
    out = _repair(prod_env)
    assert (out["bom_lines_removed"], out["cost_rows_removed"]) == (0, 2) and _ids("costs.json") == ["pt_b"]


def test_no_order_is_made_from_a_deleted_part():
    """(2) of the report: a selection holding a dangling id is refused by the order itself; no order, nothing for the supplier."""
    import pytest
    from motor_ai_sim.production import order as O
    store_rows = {"bom.json": {"rows": [{"part_id": "pt_gone", "qty_per_motor": 1}]}, "parts.json": {"parts": []}, "documents.json": {}}
    real = O.store.load_file
    O.store.load_file = lambda die, cfg, name: store_rows.get(name, {})
    try:
        with pytest.raises(O.OrderError) as e:
            O.build_lines("D", "C", "", "bom.json", [{"part_id": "pt_gone"}], 1)
        assert e.value.args and "not in this BOM list" in str(e.value)
    finally:
        O.store.load_file = real
