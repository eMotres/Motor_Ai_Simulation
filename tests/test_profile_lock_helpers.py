"""Helper dimensions that shape the stator, the rotor or the magnets are locked with the profile."""
from motor_ai_sim.cad import profile_lock as P

BASE = {"motor_length": "12 mm", "rotor_w": "motor_length", "wire_width": "3 mm", "wire_split": "1", "coil_w": "wire_split * wire_width",
        "bolt_d": "3 mm", "holder_h": "motor_length + 2 mm", "tooth_width": "4.6 mm", "stator_up_r": "40 mm"}


def design(**over):
    params = {**BASE, **over}
    return {"params": [{"name": k, "expr": v} for k, v in params.items()],
            "components": [{"id": 1, "name": "Rotor"}, {"id": 2, "name": "Stator"}, {"id": 3, "name": "Holder"}],
            "features": [
                {"id": 1, "name": "Outline", "type": "sketch", "component": 2, "sketch": {"constraints": [{"param": "coil_w"}]}},
                {"id": 2, "name": "Sheet", "type": "extrude", "component": 2, "sketch": 1, "extent": {"distance": "motor_length"}},
                {"id": 3, "name": "Pack", "type": "extrude", "component": 1, "extent": {"distance": "rotor_w", "start_offset": "-stator_up_r / 2"}},
                {"id": 4, "name": "Ring", "type": "extrude", "component": 3, "extent": {"distance": "holder_h"}, "bolt": "bolt_d"}]}


def refused(**over):
    return [(r["key"], r["old"], r["new"]) for r in P.compare({"id": "one"}, design(), design(**over))["changes"]]


def test_the_length_of_the_rotor_cannot_leave_the_stack():
    assert refused(rotor_w="14 mm") == [("rotor_w", 12.0, 14.0)]


def test_parts_that_belong_to_the_mechanics_stay_free():
    assert refused(bolt_d="4 mm") == [] and refused(holder_h="20 mm") == []


def test_a_winding_may_change_while_the_slot_stays():
    assert refused(wire_split="2", wire_width="1.5 mm") == []
    assert ("coil_w", 3.0, 4.0) in refused(wire_width="4 mm")


def test_the_page_locks_the_helpers_too():
    assert set(P.protected_names(design())) - set(P.PROFILE_KEYS) == {"rotor_w", "stator_up_r"}


def sheet(**over):
    """A sheet whose outline hangs on helpers that the server cannot work out (``sin``, ``sqrt``), beside a coil and a holder."""
    params = {"stator_diameter": "80 mm", "rotor_r": "22 mm", "half": "15 deg", "sleeve_thickness": "0 mm", "foot_x": "(rotor_r - sleeve_thickness) * sin(half)", "foot_y": "foot_x * cos(half)",
              "leg_root": "31 mm", "leg_y": "sqrt(leg_root^2 - foot_x^2)", "wire_width": "3 mm", "coil_w": "sqrt(wire_width^2)", "coil_gap": "0.5 mm",
              "coil_end": "coil_gap + 2 mm", "d7": "foot_y", **over}
    return {"params": [{"name": k, "expr": v} for k, v in params.items()],
            "components": [{"id": 1, "name": "Rotor"}, {"id": 2, "name": "Coil"}],
            "features": [{"id": 1, "name": "Plan", "type": "sketch", "component": 1, "sketch": {"constraints": [{"param": "d7"}, {"param": "leg_y"}, {"param": "coil_w"}]}},
                         {"id": 2, "name": "Loop", "type": "extrude", "component": 2, "extent": {"distance": "coil_end"}}]}


def typed(**over):
    return [r["key"] for r in P.compare({"id": "one"}, sheet(), sheet(**over))["changes"]]


def test_a_helper_with_a_formula_the_server_cannot_work_out_is_refused():
    assert typed(foot_x="9.9") == ["foot_x"]                 # sin(): the outline below it keeps its text
    assert typed(foot_x="rotor_r * sin(half) + 1 mm") == ["foot_x"]


def test_a_plain_number_behind_such_a_formula_is_refused():
    assert typed(leg_root="33 mm") == ["leg_root"]
    assert typed(leg_root="31.0 mm") == []                    # the same number in other words


def test_the_wire_and_the_coil_stay_free():
    assert typed(wire_width="2.5 mm") == typed(coil_gap="0.7 mm") == typed(coil_end="3 mm") == typed(sleeve_thickness="0.1 mm") == []
    assert typed(wire_width="wire_total / 2", wire_total="5 mm") == []


def test_formulas_are_named_for_the_page():
    doc = sheet(area="(2.5) mm", rough="1e-3", twice="2 * 1.5 mm", turn="360 deg / 12", tilt="9 mm / sin(15 deg)")
    doc["params"].append({"name": "step", "expr": "coil_gap", "unit": "cm"})
    assert P.formula_names(doc) == ["coil_end", "coil_w", "foot_x", "foot_y", "leg_y", "step", "tilt"]


def test_the_marks_of_a_newer_program_are_no_change_of_the_profile():
    from motor_ai_sim.cad import solidcraft
    assert P.OLD_FILE_MARKS == solidcraft.OLD_FILE_MARKS

    def marked(value, **over):
        doc = design(**over)
        doc["features"][0]["guessed_side_names"] = value
        doc["features"][1]["extent"]["to_guessed_end"] = value
        return doc
    model = {"id": "one"}
    assert P.compare(model, design(), marked(True))["changes"] == []
    assert P.compare(model, marked(True), design())["changes"] == []
    assert P.compare(model, design(), marked("2 mm"))["changes"] != []                       # only true is a mark
    assert [r["key"] for r in P.compare(model, design(), marked(True, tooth_width="5 mm"))["changes"]] == ["tooth_width"]
    moved = marked(True)
    moved["features"][1]["extent"]["start_offset"] = "1 mm"
    assert P.compare(model, design(), moved)["changes"] != []
