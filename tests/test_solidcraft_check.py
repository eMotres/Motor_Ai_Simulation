"""The checker of SolidCraft models: made-up facts in, findings out.  The program itself is replaced by a small script."""
from __future__ import annotations

import copy
import json
import stat
import sys
import zipfile

import pytest

from motor_ai_sim.cad import solidcraft as S
from motor_ai_sim.cad import solidcraft_check as K

NAMES = {k: k for k in ("stator_diameter", "motor_length", "num_seg", "num_slots_per_segment", "num_poles_per_segment", "rotor_fill_r",
                        "sleeve_thickness", "wire_parallel")}
GEO = {"stator_diameter": 50, "motor_length": 10.0, "num_seg": 2, "num_slots_per_segment": 6, "num_poles_per_segment": 7, "rotor_fill_r": 0.2,
       "sleeve_thickness": 0, "wire_parallel": 1, "wire_omit": 0}
WINDING = {"layers": 1}


def comp(i, name, bodies=(), features=(), occurrences=1):
    return {"id": i, "name": name, "bodies": list(bodies), "features": list(features), "occurrences": ["%s:%d" % (name, n + 1) for n in range(occurrences)]}


def step(i, name, kind, **more):
    return {"id": i, "name": name, "type": kind, "error": None, "warning": None, "suppressed": False, "rolled_back": False, **more}


def pattern(name, count, features=()):
    return {"name": name, "definition": {"features": list(features)}, "inputs": [{"label": "Quantity", "expression": count}]}


@pytest.fixture
def facts():
    return {
        "parameters": [{"name": k, "value": float(GEO[k]), "error": None, "model": False} for k in NAMES],
        "edges": [["half", "stator_diameter"]] + [["Feature:S1", k] for k in NAMES if k not in ("stator_diameter", "sleeve_thickness", "wire_parallel")]
        + [["Feature:S1", "half"]],
        "components": [comp(0, "Motor"), comp(1, "Stator", ["B1"], ["E1"]), comp(2, "Rotor", ["B2"]), comp(3, "Magnet", ["B3"], occurrences=14),
                       comp(4, "Coil", ["B4"], occurrences=6)],
        "bodies": [{"name": "B1", "bbox": {"min": [-25, -25, -5], "max": [25, 25, 5]}}],
        "timeline": [step(1, "S1", "Sketch"), step(2, "E1", "ExtrudeFeature"), step(3, "O1", "OffsetFacesFeature")],
        "sketches": [{"name": "S1", "status": "solved", "dof": 0, "wires_ok": True}],
        "patterns": [pattern("P1", "num_seg * num_poles_per_segment", [2])],
    }


def found(facts, geo=GEO, **more):
    return [(f["level"], f["rule"], f["subject"]) for f in K.check(facts, geo, NAMES, WINDING, **more)["findings"]]


def test_a_model_of_the_motor_has_no_findings(facts):
    r = K.check(facts, GEO, NAMES, WINDING, rebuild_s=12.0)
    assert r["ok"] and r["findings"] == [] and r["equal"] == len(NAMES)
    assert K.text(r).startswith("OK: 8 of 8 values")


def test_another_value_a_missing_key_and_a_key_that_draws_nothing(facts):
    assert ("error", "values", "motor_length") in found(facts, {**GEO, "motor_length": 12})
    dead = copy.deepcopy(facts)
    dead["edges"] = [e for e in dead["edges"] if e[1] != "rotor_fill_r"]
    assert found(dead) == [("error", "drives", "rotor_fill_r")]
    facts["parameters"] = [p for p in facts["parameters"] if p["name"] != "rotor_fill_r"]
    assert found(facts) == [("error", "keys", "rotor_fill_r")]


def test_a_sleeve_that_is_there_must_be_drawn(facts):
    next(p for p in facts["parameters"] if p["name"] == "sleeve_thickness")["value"] = 0.5
    assert found(facts, {**GEO, "sleeve_thickness": 0.5}) == [("error", "drives", "sleeve_thickness")]


def test_an_old_name_is_wrong_only_with_a_value_of_its_own(facts):
    facts["parameters"].append({"name": "stator_up_r", "value": 25.0, "error": None, "model": False})
    assert found(facts) == [("error", "old names", "stator_up_r")]
    facts["edges"].append(["stator_up_r", "stator_diameter"])
    assert found(facts) == []


def test_what_the_calculation_draws_and_the_model_does_not_know(facts):
    assert found(facts, {**GEO, "wire_omit": 3}) == [("error", "keys", "wire_omit")]
    assert found(facts, {**GEO, "stator_outer_notches": 0}) == [("error", "keys", "stator_outer_notches")]


def test_components_counts_and_size(facts):
    facts["components"].append(comp(9, "Core"))
    facts["components"][3]["occurrences"] = facts["components"][3]["occurrences"][:12]
    facts["bodies"][0]["bbox"]["max"][2] = 6
    assert set(found(facts)) == {("error", "components", "Core"), ("error", "counts", "Magnet"), ("error", "size", "Stator")}


def test_history_patterns_and_sketches(facts):
    facts["timeline"][1].update(error="no profile")
    facts["timeline"].append(step(4, "E1", "BaseFeature"))
    facts["patterns"] = [pattern("P2", "14", [3])]
    facts["sketches"][0].update(status="conflict")
    assert set(found(facts, rebuild_s=42.0)) == {
        ("error", "history", "E1"), ("warning", "speed", "P2"), ("warning", "drives", "P2"), ("error", "sketches", "S1"), ("warning", "speed", "full rebuild")}


def test_a_probe_that_breaks_the_model_or_does_nothing(facts):
    rows = [{"name": "motor_length", "expression": "9.7 mm", "failed": ["Fillet4"], "changed": 3},
            {"name": "rotor_fill_r", "expression": "0.194 mm", "failed": [], "changed": 0},
            {"name": "stator_diameter", "expression": "48.5 mm", "failed": [], "changed": 1}]
    assert found(facts, probes=rows) == [("error", "follows", "motor_length"), ("error", "follows", "rotor_fill_r")]
    assert K.probe_changes(GEO, NAMES, {"motor_length": "mm"}, list(NAMES) + ["unknown"]) == {
        "stator_diameter": "48.5", "motor_length": "9.7 mm", "rotor_fill_r": "0.194"}


def _program(tmp_path, body):
    p = tmp_path / "cli.py"
    p.write_text("import json, sys\na = sys.argv\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return "%s %s" % (sys.executable, p)


def test_the_program_is_only_asked_to_read_and_its_refusal_is_an_error(tmp_path):
    ok = _program(tmp_path, "json.dump([{'result': {'argv': a[1:]}}], open(a[a.index('--json-out') + 1], 'w'))\n")
    argv = S.run("m.sc", [{"command": "x", "params": {}}], {"tooth_width": "4 mm"}, cli=ok)[0]["argv"]
    assert "--save" not in argv and "--out" not in argv and argv[-1] == "tooth_width=4 mm"
    with pytest.raises(S.SolidCraftError, match="1 of 2"):
        S.run("m.sc", [{}, {}], cli=ok)
    bad = _program(tmp_path, "sys.exit('feature E1 failed')\n")
    with pytest.raises(S.SolidCraftError, match="E1 failed"):
        S.run("m.sc", [{}], cli=bad)


def test_every_probe_is_compared_with_the_unchanged_model(tmp_path):
    cli = _program(tmp_path, """
script = json.load(open(a[2]))["commands"]
assert "--allow-errors" in a
body = lambda v: {"name": "B1", "volume_mm3": v, "bbox": {"min": [0, 0, 0], "max": [1, 1, 1]}}
doc = lambda v, e: {"result": {"bodies": [body(v)], "timeline": [{"name": "F1", "error": e}, {"name": "Old", "error": "always"}]}}
inspects = [doc(1.0, None), doc(1.0, None), doc(2.0, "lost edge")]
joints = [{}, {}, {"errors": [{"joint": 7, "name": "Screw seat", "why": "the face is gone"}]}]
answer = {"document.inspect": inspects, "joint.list": [{"result": j} for j in joints]}
json.dump([answer[c["command"]].pop(0) if c["command"] in answer else {"result": {}} for c in script], open(a[a.index("--json-out") + 1], "w"))
""")
    assert S.probe("m.sc", {"x": "1 mm", "y": "2 mm"}, cli=cli) == [
        {"name": "x", "expression": "1 mm", "failed": [], "changed": 0, "added": 0, "still": ["B1"]},
        {"name": "y", "expression": "2 mm", "failed": ["F1", "Screw seat"], "changed": 1, "added": 0, "still": []}]


def test_an_unreadable_motor_is_code_2(tmp_path, capsys):
    assert K.main(["--model", "m.sc", "--die", "none", "--config", "L1", "--dies-dir", str(tmp_path), "--cli", "false"]) == 2
    assert "could not check" in capsys.readouterr().err


def test_the_stand_in_shaft_wall_is_a_note_and_is_not_probed(facts):
    names, geo = {**NAMES, "shaft_height": "shaft_height"}, {**GEO, "shaft_height": 1.9}
    facts["parameters"].append({"name": "shaft_height", "value": 1.9, "error": None, "model": False})
    found = [f for f in K.check(facts, geo, names, WINDING)["findings"] if f["subject"] == "shaft_height"]
    assert [(f["level"], f["rule"]) for f in found] == [("info", "drives")]
    assert "shaft_height" not in K.probe_changes(geo, names, {}, ["shaft_height", "stator_diameter"])


def test_a_value_the_model_does_not_take_is_a_finding_and_the_rest_is_still_probed(tmp_path, facts):
    cli = _program(tmp_path, """
script = json.load(open(a[2]))["commands"]
for i, c in enumerate(script):
    if c["command"] == "parameters.change" and c["params"]["name"] == "stator_diameter":
        sys.exit("error: step %d (parameters.change): sketch S1: the new values would flip the sketch over" % (i + 1))
v, out = 1.0, []
for c in script:
    v += c["command"] == "parameters.change"
    out.append({"result": {"bodies": [{"name": "B1", "volume_mm3": v, "bbox": {"min": [0], "max": [1]}}], "timeline": []}})
json.dump(out, open(a[a.index("--json-out") + 1], "w"))
""")
    rows = S.probe("m.sc", {"motor_length": "9.7 mm", "stator_diameter": "48.5 mm"}, cli=cli)
    assert [(r["name"], r["changed"], r.get("refused", "")[:9]) for r in rows] == [("stator_diameter", 0, "sketch S1"), ("motor_length", 1, "")]
    assert found(facts, probes=rows) == [("error", "follows", "stator_diameter")]


def test_the_radial_spacing_of_round_wire_is_a_note(facts):
    row = [{"name": "wire_spacing_y", "expression": "0.06 mm", "failed": [], "changed": 0}]
    assert found(facts, probes=row) == [("error", "follows", "wire_spacing_y")]
    facts["parameters"].append({"name": "wire_od", "value": 0.547, "error": None, "model": False})
    assert found(facts, probes=row) == [("info", "follows", "wire_spacing_y")]


def test_a_size_that_holds_the_small_step_only_is_a_warning(facts):
    row = {"name": "stator_diameter", "expression": "48.5 mm", "failed": ["Chamfer4"], "changed": 9}
    near = {"name": "stator_diameter", "expression": "49.5 mm", "failed": [], "changed": 9}
    assert found(facts, probes=[row]) == [("error", "follows", "stator_diameter")]
    assert found(facts, probes=[{**row, "near": near}]) == [("warning", "follows", "stator_diameter")]
    for bad in ({"failed": ["Chamfer4"]}, {"changed": 0}, {"refused": "no"}):
        assert found(facts, probes=[{**row, "near": {**near, **bad}}]) == [("error", "follows", "stator_diameter")]
    assert K.probe_changes(GEO, NAMES, {}, ["stator_diameter"], K.SMALL_STEP) == {"stator_diameter": "49.5"}


def test_a_joint_that_lost_its_place_is_an_error(facts):
    assert found({**facts, "joints": {"Screw seat": "the face is gone"}}) == [("error", "history", "Screw seat")]


def test_a_count_that_adds_no_wire_and_the_bodies_that_stay(facts):
    row = {"expression": "5", "failed": [], "changed": 3, "added": 0, "still": ["B2"]}
    assert found(facts, probes=[{**row, "name": "wire_split"}]) == [("warning", "follows", "wire_split")]
    assert found(facts, probes=[{**row, "name": "wire_split", "added": -72}]) == []
    assert found(facts, probes=[{**row, "name": "motor_length"}]) == [("info", "follows", "motor_length")]


def test_a_zero_corner_radius_and_a_key_nothing_reads_are_no_errors(facts):
    names = {**NAMES, "slot_hs": "slot_hs"}
    facts["edges"] = [e for e in facts["edges"] if e[1] != "rotor_fill_r"]
    next(p for p in facts["parameters"] if p["name"] == "rotor_fill_r")["value"] = 0.0
    facts["parameters"].append({"name": "slot_hs", "value": 0.15, "error": None, "model": False})
    r = K.check(facts, {**GEO, "rotor_fill_r": 0, "slot_hs": 0.2}, names, WINDING)
    assert r["ok"] and [(f["level"], f["rule"], f["subject"]) for f in r["findings"]] == [("warning", "values", "slot_hs")]


@pytest.mark.parametrize("name, expression, level", [("wire_split", "2", "warning"), ("wire_split", "5", "error"), ("motor_length", "2", "error")])
def test_only_a_second_strand_that_does_not_fit_is_a_limit(facts, name, expression, level):
    row = {"name": name, "expression": expression, "failed": [], "changed": 0, "added": 0, "still": [], "refused": "sketch S1 would flip"}
    assert found(facts, probes=[row]) == [(level, "follows", name)]


def test_a_surface_without_a_volume_is_compared_by_its_box():
    from motor_ai_sim.cad import solidcraft as SC
    def doc(z):
        return {"bodies": [{"name": "mask", "volume_mm3": None, "bbox": {"min": [0, 0, z], "max": [1, 1, z]}}]}
    assert SC._shape(doc(0)) == SC._shape(doc(0)) != SC._shape(doc(1))


def test_a_size_the_table_of_the_model_holds_switches_its_row_on(tmp_path):
    """The row sets the length and what belongs to it; a value that no row has stays a plain parameter."""
    m = tmp_path / "m.json"
    m.write_text(json.dumps({"configs": {"columns": [{"suppress_occurrence": 7}, {"param": "motor_length"}],
                                         "rows": [{"name": "L12", "cells": ["false", "12 mm"]}, {"name": "L20", "cells": ["true", "20 mm"]}]}}))
    first, more = S.sizes(str(m), {"motor_length": "20mm", "air_gap": "0.3 mm"})
    assert [c["params"]["row"] for c in first] == ["L20"] and more == ["--param", "air_gap=0.3 mm"]
    assert S.sizes(str(m), {"motor_length": "15 mm"}) == ([], ["--param", "motor_length=15 mm"])
    assert S.sizes(str(m), None) == ([], [])
    m.write_text("{}")
    assert S.sizes(str(m), {"motor_length": "20 mm"}) == ([], ["--param", "motor_length=20 mm"])
    with zipfile.ZipFile(m, "w") as z:                          # the packed form, written as soon as the model has drawings
        z.writestr("document.json", json.dumps({"configs": {"columns": [{"param": "motor_length"}], "rows": [{"name": "L20", "cells": ["20 mm"]}]}}))
    assert S.sizes(str(m), {"motor_length": "20 mm"})[0][0]["params"]["row"] == "L20"
    m.write_bytes(b"PK broken")
    with pytest.raises(S.SolidCraftError):
        S.sizes(str(m), {"motor_length": "20 mm"})
