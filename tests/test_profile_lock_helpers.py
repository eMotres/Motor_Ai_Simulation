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
