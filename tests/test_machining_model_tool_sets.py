"""Model sharing preserves checked coverage, per-part time caps and route schemas."""
import copy
import json

import pytest

from motor_ai_sim.machining.model_tools import apply_model_result, select_model_routes


def candidate(tool, minutes, *, complete=True, coverage=True):
    operations = [{"id": "M1", "type": "roughing", "machine": "mill", "setup": "S1",
                   "tool": tool, "catalogue_id": tool, "stage": "rough", "tool_slots": [tool + ":rough"],
                   "regions": ["R1"], "region_weights": {"R1": 10.}},
                  {"id": "M2", "type": "milling", "machine": "mill", "setup": "S1",
                   "tool": tool, "catalogue_id": tool, "stage": "finish", "tool_slots": [tool + ":finish"],
                   "regions": ["R1"], "region_weights": {"R1": 10.}}]
    return {"operations": operations, "totals": {"total_min": minutes, "complete": complete,
            "tool_count": 2, "missing_tool_count": 0}, "coverage_complete": coverage,
            "milling_tool_ids": [tool], "optimality_proven": True}


def part(ident, *candidates):
    initial = copy.deepcopy(candidates[0])
    return {"id": ident, "name": ident, "verdict": "Can be made", "route": [{"id": "legacy", "minutes": {"nominal": 99}}],
            "selected_machine_route": "mill", "machine_routes": [{"id": "mill", "feasible": True,
            "operations": initial["operations"], "totals": initial["totals"], "optimality_proven": True,
            "candidate_frontier": list(candidates), "region_colors": {"R1": "#old"}}]}


def test_model_reuses_checked_cutter_within_each_part_time_cap():
    first = part("one", candidate("a", 10), candidate("shared", 11.5))
    second = part("two", candidate("shared", 12))
    result = select_model_routes([first, second])
    assert result["milling_tool_ids"] == ["shared"]
    assert result["machine_min"] == pytest.approx(23.5)
    assert first["machine_routes"][0]["operations"][0]["catalogue_id"] == "shared"
    assert first["machine_routes"][0]["totals"]["total_min"] == 11.5
    assert first["route"] == [{"id": "legacy", "minutes": {"nominal": 99}}]
    assert first["verdict"] == "Can be made"
    assert first["cutter_selection"]["growth_pct"] == pytest.approx(15)
    assert json.loads(json.dumps(result))["optimality_proven"]


def test_over_cap_incomplete_or_uncovered_alternatives_cannot_win():
    first = part("one", candidate("a", 10), candidate("shared", 11.5001),
                 candidate("shared", 1, complete=False), candidate("shared", 1, coverage=False))
    second = part("two", candidate("shared", 10))
    result = select_model_routes([first, second])
    assert result["milling_tool_ids"] == ["a", "shared"]
    assert first["machine_routes"][0]["totals"]["total_min"] == 10


def test_infeasible_machine_route_cannot_supply_a_cheaper_candidate():
    first = part("one", candidate("a", 10))
    bad = copy.deepcopy(first["machine_routes"][0])
    bad.update(id="lathe", feasible=False, candidate_frontier=[candidate("bad", .1)])
    first["machine_routes"].append(bad)
    assert select_model_routes([first])["milling_tool_ids"] == ["a"]


def test_model_sharing_can_choose_faster_checked_process_route():
    first = part("one", candidate("a", 10))
    alternative = copy.deepcopy(first["machine_routes"][0])
    alternative.update(id="lathe_mill", candidate_frontier=[candidate("shared", 1)])
    alternative["totals"]["total_min"] = 1
    first["machine_routes"].append(alternative)
    second = part("two", candidate("shared", 10))
    result = select_model_routes([first, second])
    assert first["selected_machine_route"] == "lathe_mill"
    assert first["cutter_selection"]["fastest_machine_min"] == 1
    assert result["milling_tool_ids"] == ["shared"]


def test_distinct_catalogue_ids_share_one_piece_across_stages_in_common_inventory():
    first = part("one", candidate("alloy", 10))
    second = part("two", candidate("steel", 10))
    catalogue = {"tools": [{"id": ident, "maker": "Maker", "article": ident, "diameter_mm": 4,
                             "kind": "square", "source_url": "https://example.invalid/tool"}
                            for ident in ("alloy", "steel")]}
    result = apply_model_result({}, [first, second], catalogue)
    assert result["common_tool_count"] == 2
    assert result["common_tool_pieces"] == 2
    assert result["common_cutters"][0]["stages"] == ["rough", "finish"]
    assert result["common_cutters"][0]["parts"] == ["one"]
    assert json.loads(json.dumps(result))["common_tool_pieces"] == 2


def test_shared_physical_pieces_are_not_multiplied_by_part_count():
    parts = [part("one", candidate("shared", 10)), part("two", candidate("shared", 10))]
    result = apply_model_result({}, parts, {"tools": [{"id": "shared", "article": "shared"}]})
    assert result["common_tool_pieces"] == 1
    assert result["common_cutters"][0]["parts"] == ["one", "two"]


def test_empty_or_invalid_frontier_is_left_unchanged_and_disclosed():
    first = part("one", candidate("a", float("nan")))
    original = copy.deepcopy(first["route"])
    result = select_model_routes([first])
    assert result["parts_without_frontier"] == ["one"]
    assert not result["optimality_proven"]
    assert first["route"] == original


def test_zero_minute_baseline_does_not_remove_time_limit():
    first = part("one", candidate("a", 0), candidate("shared", .01))
    second = part("two", candidate("shared", 1))
    assert select_model_routes([first, second])["milling_tool_ids"] == ["a", "shared"]


def test_state_bound_is_disclosed_and_selected_choices_remain_safe():
    first = part("one", candidate("a", 10), candidate("b", 10))
    result = select_model_routes([first], max_states=1)
    assert result["truncated"] and not result["optimality_proven"]
    assert first["cutter_selection"]["selected_machine_min"] <= first["cutter_selection"]["time_limit_min"]


def test_part_without_frontier_still_contributes_its_fixed_tools():
    fixed = part("one", candidate("shared", 10))
    fixed["machine_routes"][0].pop("candidate_frontier")
    adjustable = part("two", candidate("a", 10), candidate("shared", 11))
    result = select_model_routes([fixed, adjustable])
    assert result["milling_tool_ids"] == ["shared"]
    assert result["machine_min"] == 21
    assert result["parts_without_frontier"] == ["one"]
    assert not result["optimality_proven"]


def test_worker_publishes_shared_routes_and_unique_summaries(tmp_path):
    from motor_ai_sim.machining import worker
    from motor_ai_sim.machining.parts import part_id
    from motor_ai_sim.machining.storage import atomic_json, read_json
    model = tmp_path / "models" / "prj-test"
    model.mkdir(parents=True)
    atomic_json(model / "model.json", {"id": model.name})
    atomic_json(model / "v0001.sc", {"components": [{"name": name, "material": "aluminium"}
                                                    for name in ("Plate", "Bracket")]})
    step = tmp_path / "files" / model.name / "v0001" / "model.step"
    step.parent.mkdir(parents=True)
    step.write_text("synthetic fixture")
    def extract(_step, target):
        target.mkdir(parents=True)
        rows = []
        for name in ("Plate", "Bracket"):
            path = target / (name + ".step")
            path.write_text(name)
            rows.append({"name": name, "step": str(path), "shape_hash": part_id(name),
                         "count": 1, "solids": 1, "translation_mm": [0, 0, 0]})
        return rows
    def engine(_step, destination, _rates, **kwargs):
        destination.mkdir()
        (destination / "scene.glb").write_bytes(b"glTF")
        shared = candidate("mitsubishi-c2mad0400", 11)
        choices = [candidate("mitsubishi-c2mad0500", 10), shared] if kwargs["name"] == "Plate" else [shared]
        payload = part(part_id(kwargs["name"]), *choices)
        atomic_json(destination / "part.json", payload)
        return payload
    out = tmp_path / "out"
    result = worker.process_model(model, tmp_path / "files", out, engine, extractor=extract)
    assert result["state"] == "ready", result
    assert {row["id"] for row in result["parts"]} == {part_id("Plate"), part_id("Bracket")}
    assert len(result["parts"]) == 2
    assert result["common_tool_count"] == 1
    assert result["common_tool_pieces"] == 1
    assert result["result_sha256"] == worker.canonical_hash({k: v for k, v in result.items() if k != "result_sha256"})
    payload = read_json(out / model.name / "v0001" / "generations" / result["generation"] / "parts" / part_id("Plate") / "part.json")
    assert payload["machine_routes"][0]["operations"][0]["catalogue_id"] == "mitsubishi-c2mad0400"
    assert payload["route"] == [{"id": "legacy", "minutes": {"nominal": 99}}]
