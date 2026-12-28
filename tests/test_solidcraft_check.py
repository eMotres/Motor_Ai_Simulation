"""The checker of SolidCraft models: made-up facts in, findings out.  The program itself is replaced by a small script."""
from __future__ import annotations

import copy
import stat
import sys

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
json.dump([inspects.pop(0) if c["command"] == "document.inspect" else {"result": {}} for c in script], open(a[a.index("--json-out") + 1], "w"))
""")
    assert S.probe("m.sc", {"x": "1 mm", "y": "2 mm"}, cli=cli) == [
        {"name": "x", "expression": "1 mm", "failed": [], "changed": 0}, {"name": "y", "expression": "2 mm", "failed": ["F1"], "changed": 1}]


def test_an_unreadable_motor_is_code_2(tmp_path, capsys):
    assert K.main(["--model", "m.sc", "--die", "none", "--config", "L1", "--dies-dir", str(tmp_path), "--cli", "false"]) == 2
    assert "could not check" in capsys.readouterr().err
