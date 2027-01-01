"""Physical-piece minimization before model sharing."""
from motor_ai_sim.machining.model_tools import apply_model_result, select_model_routes


def op(ident, stage, *, kind="milling", machine="mill", shared=False):
    suffix = "shared_small" if shared else stage if machine == "mill" else "piece"
    return {"id": f"{ident}-{stage}", "type": kind, "machine": machine,
            "catalogue_id": ident, "tool": ident, "stage": stage,
            "tool_slots": [f"{ident}:{suffix}"], "small_shared_piece": shared,
            "regions": [], "region_weights": {}}


def candidate(operations, minutes):
    return {"operations": operations, "totals": {"total_min": minutes, "complete": True},
            "coverage_complete": True, "optimality_proven": True}


def part(ident, *choices):
    return {"id": ident, "selected_machine_route": "mill", "machine_routes": [{
        "id": "mill", "feasible": True, "optimality_proven": True,
        "candidate_frontier": list(choices), "operations": choices[0]["operations"],
        "totals": choices[0]["totals"], "region_colors": {}}]}


def test_model_sharing_cannot_add_a_piece_to_a_part():
    lean = candidate([op("a", "rough"), op("a", "finish")], 10)
    common_but_extra = candidate([op("shared", "rough"), op("shared", "finish"),
                                  op("extra", "finish")], 10.1)
    first = part("one", lean, common_but_extra)
    second = part("two", candidate([op("shared", "rough"), op("shared", "finish")], 10))
    result = select_model_routes([first, second])
    assert first["cutter_selection"]["selected_piece_count"] == 1
    assert first["machine_routes"][0]["operations"][0]["catalogue_id"] == "a"
    assert result["physical_piece_count"] == 2


def test_drill_counts_toward_part_minimum_even_with_same_milling_types():
    two = candidate([op("a", "rough"), op("a", "finish")], 10)
    three = candidate([op("a", "rough"), op("a", "finish"),
                       op("drill", "other", kind="drilling")], 10)
    first = part("one", three, two)
    result = select_model_routes([first])
    assert result["parts"][0]["selected_piece_count"] == 1
    assert result["physical_piece_count"] == 1


def test_shared_small_is_one_common_piece_and_catalogue_membership_is_strict():
    small = [op("small", "rough", shared=True), op("small", "finish", shared=True)]
    first = part("one", candidate(small + [op("unknown", "other", kind="drilling")], 10))
    result = apply_model_result({}, [first], {"tools": [{"id": "small", "article": "S"}]})
    assert result["cutter_selection"]["physical_piece_count"] == 2
    assert result["common_tool_count"] == 1
    assert result["common_tool_pieces"] == 1
    assert result["common_cutters"][0]["physical_piece_slots"] == ["small"]
    assert result["common_cutters"][0]["stages"] == ["rough", "finish"]


def test_catalogue_type_union_wins_when_physical_piece_union_ties():
    # Legacy slots can be display names, so catalogue type membership is independent.
    a = op("a", "rough"); a["tool_slots"] = ["same:rough"]
    b = op("b", "rough"); b["tool_slots"] = ["same:rough"]
    first = part("one", candidate([a], 10), candidate([b], 10.1))
    second = part("two", candidate([b], 10))
    result = select_model_routes([first, second])
    assert result["milling_tool_ids"] == ["b"]
    assert result["physical_piece_count"] == 1
    assert first["machine_routes"][0]["operations"][0]["catalogue_id"] == "b"


def test_time_wins_when_piece_and_catalogue_counts_tie_regardless_of_radius():
    first = part("one", candidate([op("a", "rough")], 10))
    second = part("two", candidate([op("b", "rough")], 10))
    third = part("three", candidate([op("c", "rough")], 10),
                 candidate([op("d", "rough")], 10.5))
    catalogue = {"tools": [{"id": "a", "corner_radius_mm": 0.4},
                           {"id": "b", "corner_radius_mm": 0.4},
                           {"id": "c", "corner_radius_mm": 0.8},
                           {"id": "d", "corner_radius_mm": 0.4}]}
    result = select_model_routes([first, second, third], catalogue=catalogue)
    assert result["corner_radii_mm"] == [0.4, 0.8]
    assert third["machine_routes"][0]["operations"][0]["catalogue_id"] == "c"


def test_turning_two_stages_and_missing_required_tool_slots():
    rough = op("insert", "rough", kind="turning_rough", machine="lathe")
    finish = op("insert", "finish", kind="turning_finish", machine="lathe")
    missing = {"id": "missing", "type": "drilling", "machine": "mill",
               "required_tool": True, "diameter_mm": 2.0, "required_reach_mm": 20.0}
    first = part("one", candidate([rough, finish, missing], 10))
    result = select_model_routes([first])
    assert result["physical_piece_count"] == 2
    assert "insert" in result["physical_piece_slots"]
    assert any(slot.startswith("required:drilling") for slot in result["physical_piece_slots"])


def test_common_inventory_uses_catalogue_article_for_explicit_legacy_slots():
    rough = op("insert", "rough", kind="turning_rough", machine="lathe")
    finish = op("insert", "finish", kind="turning_finish", machine="lathe")
    rough["tool_slots"] = ["insert-physical"]
    finish["tool_slots"] = ["insert-physical"]
    first = part("one", candidate([rough, finish], 10))
    result = apply_model_result({}, [first], {"tools": [{"id": "insert"}]})
    assert result["common_tool_pieces"] == 1
    assert result["common_cutters"][0]["physical_piece_slots"] == ["insert"]


def test_global_time_cap_accepts_misflagged_route_exception_inside_cap():
    first = part("one", candidate([op("slow", "rough")], 11.6),
                 candidate([op("exception", "rough")], 10.1))
    route = first["machine_routes"][0]
    route["fastest_checked_machine_min"] = 10
    route["candidate_frontier"][1]["time_cap_exception"] = True
    original = list(route["operations"])
    result = select_model_routes([first])
    assert result["parts_without_frontier"] == []
    assert route["operations"] != original
    assert route["operations"][0]["catalogue_id"] == "exception"


def test_time_wins_equal_piece_count_before_bulk_rougher_metadata():
    small = op("small", "rough", shared=True)
    two_bulk = candidate([op("large", "rough"), op("medium", "rough"), small], 10)
    one_bulk = candidate([op("large", "rough"), op("finish", "finish"), small], 10.5)
    first = part("one", two_bulk, one_bulk)
    first["machine_routes"][0]["fastest_checked_machine_min"] = 10
    result = select_model_routes([first])
    assert result["parts"][0]["selected_bulk_rougher_count"] == 2
    assert result["milling_tool_ids"] == ["large", "medium", "small"]


def test_drill_catalogue_types_join_global_sharing_tiebreak():
    mill = op("mill", "rough")
    drill_a = op("drill_a", "other", kind="drilling")
    drill_b = op("drill_b", "other", kind="drilling")
    drill_a["tool_slots"] = ["same-drill-slot"]
    drill_b["tool_slots"] = ["same-drill-slot"]
    first = part("one", candidate([mill, drill_a], 10), candidate([mill, drill_b], 10.1))
    second = part("two", candidate([mill, drill_b], 10))
    result = select_model_routes([first, second])
    assert result["milling_tool_ids"] == ["mill"]
    assert result["different_cutters"] == 1
    assert result["all_tool_ids"] == ["drill_b", "mill"]
    assert result["different_tool_types"] == 2
