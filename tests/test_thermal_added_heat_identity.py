"""Physical ownership, exact source keys and input validation for added heat."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json

import pytest

from motor_ai_sim import thermal_map_identity as identity
from motor_ai_sim.thermal_added_heat import active_heat_key, normalize_added_heat


POINT = {"rpm": 2520.0, "I_phase_rms": 12.0, "gamma_deg": 0.0,
         "coil_temp_c": 120.0}
BEARINGS = {"raw": {"thermal_path": {"enabled": True}}, "assignment": {"A": "test"},
            "cards": {"test": {"seal": "contact"}},
            "lubricants": {"test grease": {"viscosity": 100.0}}}
MATERIALS = {"assignment": {"stator_core": "test"}, "cards": {"test": {"k": 20.0}},
             "insulation": {"liner_k": 0.2}, "slot_k": 0.0}
HEAT = [{"name": "first source", "W": 8.0, "into": "housing"},
        {"name": "second source", "W": 0.9, "into": "shaft"}]
COOLING = {"ambient_temp": 40.0, "cooling_mode": "robotics",
           "heat_path": "housing", "added_heat": HEAT,
           "arm_g_w_per_k": 0.2, "arm_temp_c": 30.0}


def snapshot(**over):
    args = dict(geometry_fingerprint="synthetic-machine", point=POINT,
                cooling=COOLING, bearings=BEARINGS, materials=MATERIALS)
    args.update(over)
    return identity.capture(**deepcopy(args))


def compare(a, b, **over):
    return identity.compare(a, b, **dict(point_matches=True, state_matches=True, **over))


def test_json_round_trip_and_renaming_keep_physical_ownership_without_mutation():
    old = snapshot()
    frozen = deepcopy(old)
    renamed = [{**row, "name": "new label"} for row in reversed(HEAT)]
    new = snapshot(cooling={**COOLING, "added_heat": renamed})
    assert compare(json.loads(json.dumps(old)), new) == (True, "")
    assert old == frozen
    assert active_heat_key(HEAT) == active_heat_key(renamed)


@pytest.mark.parametrize("field,value,clause", [
    ("ambient_temp", 41.0, "ambient temperature"),
    ("heat_path", "both", "heat_path"),
    ("cooling_mode", "air", "cooling"),
    ("arm_g_w_per_k", 0.200000001, "arm boundary"),
    ("arm_temp_c", 30.000000001, "arm boundary"),
    ("added_heat", [{"name": "first source", "W": 8.000000001, "into": "housing"}], "added heat"),
    ("added_heat", [{"name": "first source", "W": 8.0, "into": "shaft"}], "added heat"),
    ("slot_k", 0.3, "slot_k"),
])
def test_every_changed_cooling_or_source_input_refuses_the_old_map(field, value, clause):
    saved = snapshot()
    before = deepcopy(saved)
    ok, reason = compare(saved, snapshot(cooling={**COOLING, field: value}))
    assert not ok and clause in reason
    assert saved == before


@pytest.mark.parametrize("part,field,value,clause", [
    ("bearings", "cards", {"test": {"seal": "noncontact"}}, "bearings"),
    ("bearings", "lubricants", {"test grease": {"viscosity": 90.0}}, "lubrication"),
    ("bearings", "raw", {"thermal_path": {"enabled": False}}, "bearings"),
    ("materials", "cards", {"test": {"k": 22.0}}, "materials"),
    ("materials", "insulation", {"liner_k": 0.3}, "materials"),
    ("materials", "slot_k", 0.3, "materials"),
])
def test_effective_cards_and_paths_are_part_of_the_same_ownership_rule(part, field, value, clause):
    saved = snapshot()
    changed = deepcopy(saved)
    changed[part][field] = value
    ok, reason = compare(saved, changed)
    assert not ok and clause in reason


def test_missing_old_provenance_is_unknown_and_is_never_upgraded():
    for saved in (None, {}, {"schema": 0}, {"schema": 1, "machine": "synthetic-machine"}):
        before = deepcopy(saved)
        ok, reason = compare(saved, snapshot())
        assert not ok and "does not say" in reason
        assert saved == before
    saved = snapshot()
    for field in ("bearings", "materials"):
        changed = deepcopy(saved)
        changed[field] = {"unknown": True}
        assert not compare(saved, changed)[0]


def test_existing_point_and_state_decisions_cannot_be_bypassed_by_equal_ownership():
    same = snapshot()
    assert not identity.compare(same, same, point_matches=False, state_matches=True)[0]
    assert not identity.compare(same, same, point_matches=True, state_matches=False)[0]
    assert "machine" in compare(same, snapshot(geometry_fingerprint="another-machine"))[1]


def test_implicit_arm_ambient_and_numeric_strings_are_equivalent():
    a = snapshot(cooling={**COOLING, "arm_temp_c": None})
    b = snapshot(cooling={**COOLING, "ambient_temp": "40", "arm_g_w_per_k": "0.2",
                          "arm_temp_c": "40"})
    assert compare(a, b) == (True, "")


@pytest.mark.parametrize("watts", [-1, float("nan"), float("inf"), "not watts"])
def test_invalid_watts_refuse_by_source_name(watts):
    with pytest.raises(ValueError, match="named source"):
        normalize_added_heat([{"name": "named source", "W": watts, "into": "housing"}])


def test_overflow_and_unknown_destination_are_refused():
    with pytest.raises(ValueError, match="total non-finite"):
        normalize_added_heat([{"name": str(i), "W": 1e308, "into": "housing"} for i in range(2)])
    with pytest.raises(ValueError, match="named source"):
        normalize_added_heat([{"name": "named source", "W": 1, "into": "air"}])


def test_tiny_watt_changes_are_not_rounded_into_the_same_route_key():
    from motor_ai_sim.routes.thermal import _active_added_heat_identity
    a = {"added_heat": [{"name": "source", "W": 1.0, "into": "shaft"}]}
    b = {"added_heat": [{"name": "source", "W": 1.000000001, "into": "shaft"}]}
    assert _active_added_heat_identity(a) != _active_added_heat_identity(b)
    assert _active_added_heat_identity({}) == _active_added_heat_identity({
        "added_heat": [{"name": "zero", "W": 0.0, "into": "shaft"}],
        "arm_g_w_per_k": 0.0, "arm_temp_c": 99.0}) == {}


def test_effective_material_identity_uses_selected_card_values(monkeypatch):
    from motor_ai_sim import config, material_context, materials

    @dataclass
    class Card:
        k: float

    cards = {"selected": Card(20.0), "unused": Card(50.0)}
    monkeypatch.setattr(config, "get_config", lambda: {"materials": {}})
    monkeypatch.setattr(config, "get_material_assignments", lambda: {"stator_core": "selected"})
    monkeypatch.setattr(material_context, "get_request_materials", lambda: {})
    monkeypatch.setattr(materials, "get_material", lambda category, name: cards[name])
    a = identity.effective_material_identity(slot_k=0.25)
    assert not a.get("unknown")
    cards["unused"].k = 70.0
    assert identity.effective_material_identity(slot_k=0.25) == a
    cards["selected"].k = 21.0
    assert identity.effective_material_identity(slot_k=0.25) != a
    assert identity.effective_material_identity(slot_k=0.5)["slot_k"] == 0.5


def test_effective_bearing_identity_uses_selected_lubricant_values(monkeypatch):
    from motor_ai_sim import bearings

    @dataclass
    class Card:
        default_lubricant: str = "selected grease"

    @dataclass
    class Grease:
        viscosity: float = 100.0

    grease = Grease()
    raw = {"thermal_path": {"enabled": True}}
    monkeypatch.setattr(bearings, "resolve_assignment", lambda value: {"A": {"card": "selected"}})
    monkeypatch.setattr(bearings, "get_bearing", lambda name: Card())
    monkeypatch.setattr(bearings, "get_lubricant", lambda name: grease)
    a = identity.effective_bearing_identity(raw)
    assert not a.get("unknown") and "thermal_path" not in str(a)          # fingerprints, never the cards' own values
    assert identity.effective_bearing_identity({"thermal_path": {"enabled": False}})["raw"] != a["raw"]
    grease.viscosity = 90.0
    assert identity.effective_bearing_identity(raw) != a
