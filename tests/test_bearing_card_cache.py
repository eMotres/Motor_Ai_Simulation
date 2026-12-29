"""Bearing status changes the answer's provenance without changing its heat.

The small real EM map fixture redirects stores and avoids any live catalogue.
The coordinator runs these scientific tests; this worktree only syntax-checks.
"""

from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

from tests.test_thermal_added_heat_zero_regression import _FAST, _real_em_map  # noqa: F401
from tests.test_thermal_routes import GEO_30MM


@pytest.fixture
def synthetic_bearing_identity(monkeypatch):
    """Resolve invented cards to stable complete provenance, without a catalogue."""
    from motor_ai_sim import thermal_map_identity

    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]

    def identity(assignment):
        raw = dict(assignment or {})
        names = {str(raw[end]["card"]) for end in ("A", "B")
                 if isinstance(raw.get(end), dict) and raw[end].get("card")}
        return {"raw": digest(raw), "assignment": digest(raw),
                "cards": {name: digest({"synthetic_card": name}) for name in sorted(names)},
                "lubricants": {}}

    monkeypatch.setattr(thermal_map_identity, "effective_bearing_identity", identity)


def _solve(thermal, losses):
    # The resolver is patched by each test. This request is fixed so the only
    # relevant difference is the resolver's bearing state.
    return thermal.solve_thermal_field(
        **_FAST, geo=json.dumps(GEO_30MM), frame="open",
        cooling_mode="air", air_speed_mps=10.0,
        open_air_speed_mps=8.0, bearing_node="off")


def _losses(*, bearing_w=0.0, windage_w=0.0, assignment=None):
    return {"has_any": bool(bearing_w or windage_w),
            "has_bearings": bool(assignment),
            "P_bearings_W": bearing_w,
            "P_windage_gap_W": windage_w,
            "P_windage_faces_W": 0.0,
            "per_end_W": {}, "mech": None, "windage": None,
            "assignment": assignment or {}, "note": "synthetic resolver"}


@pytest.mark.parametrize("status,losses", [
    ("none_named", _losses(windage_w=2.0)),
    ("ok", _losses(bearing_w=4.0, windage_w=2.0,
                    assignment={"A": {"card": "Invented Good Card"}})),
])
def test_fine_status_reuses_legacy_cache_key_and_keeps_temperatures_and_entry(
        status, losses, _real_em_map, synthetic_bearing_identity, monkeypatch):
    from motor_ai_sim import duty_results as dr
    from motor_ai_sim.routes import thermal

    # Preserve the cached first answer until the status-bearing request. A
    # changed key would force a second solve and invalidate old stored maps.
    current = deepcopy(losses)
    monkeypatch.setattr(thermal, "_resolve_mech_losses",
                        lambda *a, **k: deepcopy(current))
    thermal._FIELD_CACHE.clear()
    before = _solve(thermal, current)
    keys_before = list(thermal._FIELD_CACHE)
    assert len(keys_before) == 1
    current["bearings_status"] = status
    after = _solve(thermal, current)
    assert list(thermal._FIELD_CACHE) == keys_before
    assert after["cached"] is True
    assert after["cooling"]["mech_losses"]["bearings_status"] == status
    assert before["T_max"] == after["T_max"]
    assert before["T_min"] == after["T_min"]
    assert before["components"] == after["components"]
    assert before["cooling"]["heat_budget"] == after["cooling"]["heat_budget"]
    assert not after.get("warnings")

    # A cached answer cannot by itself prove parity. Solve the status-bearing
    # request again after clearing the cache, then compare actual field values.
    thermal._FIELD_CACHE.clear()
    fresh = _solve(thermal, current)
    assert fresh.get("cached") is not True
    assert fresh["T_max"] == before["T_max"]
    assert fresh["T_min"] == before["T_min"]
    assert fresh["components"] == before["components"]
    assert fresh["cooling"]["heat_budget"] == before["cooling"]["heat_budget"]

    # Compaction is the report row that would pass through record(). Only the
    # added state may differ when the exact same watts and point are used.
    params = {"rpm": _FAST["rpm"], "I_phase_rms": _FAST["I_phase_rms"],
              "cooling_mode": "air", "ambient_temp": 25.0}
    old_entry = dr.compact_thermal(before, params, "test-fingerprint", "fixed-time")
    new_entry = dr.compact_thermal(after, params, "test-fingerprint", "fixed-time")
    assert new_entry.pop("bearings_status") == status
    assert new_entry == old_entry

    # File both in an isolated in-memory ledger and compare the actual row.
    stored = {"results": {}}
    monkeypatch.setattr(dr, "read_all", lambda: deepcopy(stored))
    monkeypatch.setattr(dr, "_take_refuses", lambda *a: None)
    monkeypatch.setattr(dr, "_solved_geometry_refuses", lambda *a: None)
    def save(doc):
        stored.clear()
        stored.update(deepcopy(doc))
        return True
    monkeypatch.setattr(dr, "_write_all", save)
    assert dr.record("Test Motor", "Config", "D1", "thermal", old_entry)
    old_row = deepcopy(stored["results"]["Test Motor"]["Config"]["D1"]["thermal"])
    assert dr.record("Test Motor", "Config", "D1", "thermal",
                     {**new_entry, "bearings_status": status})
    new_row = deepcopy(stored["results"]["Test Motor"]["Config"]["D1"]["thermal"])
    assert new_row.pop("bearings_status") == status
    assert new_row == old_row


def test_missing_card_map_cannot_be_reused_after_card_becomes_available(
        _real_em_map, synthetic_bearing_identity, monkeypatch):
    from motor_ai_sim.routes import thermal

    missing = {**_losses(), "bearings_status": "card_missing",
               "missing_cards": ["Invented Missing Card"],
               "card_names": ["Invented Missing Card"]}
    current = deepcopy(missing)
    monkeypatch.setattr(thermal, "_resolve_mech_losses",
                        lambda *a, **k: deepcopy(current))
    thermal._FIELD_CACHE.clear()
    before = _solve(thermal, current)
    missing_keys = set(thermal._FIELD_CACHE)
    assert len(missing_keys) == 1
    assert before["warnings"][0]["code"] == "bearing_card_missing"

    current = {**_losses(bearing_w=4.0, windage_w=2.0,
                        assignment={"A": {"card": "Invented Missing Card"}}),
               "bearings_status": "ok"}
    after = _solve(thermal, current)
    good_keys = set(thermal._FIELD_CACHE)
    assert len(good_keys) == 2
    assert missing_keys < good_keys
    assert after.get("cached") is not True
    assert after["cooling"]["mech_losses"]["bearings_status"] == "ok"
    assert not after.get("warnings")


def test_at_rest_is_not_asked_and_em_without_bearings_has_no_new_keys(monkeypatch):
    from motor_ai_sim import mech_losses
    from motor_ai_sim.routes import simulation, thermal

    at_rest = thermal._resolve_mech_losses(None, rpm=0.0)
    assert at_rest["bearings_status"] == "not_asked"
    assert at_rest["P_bearings_W"] == 0.0
    monkeypatch.setattr(simulation, "_BACKGROUND_RUN", SimpleNamespace(get=lambda: False))
    monkeypatch.setattr(mech_losses, "machine_bearings",
                        lambda: ({}, None, None))
    args = dict(geo_override=None, rpm=1000.0, p_mech_w=100.0,
                p_loss_w=10.0, efficiency=0.9, op_mode="motor")
    assert simulation._mech_loss_fields({}, **args) == {}


def test_em_good_status_preserves_mechanical_numbers(monkeypatch):
    from motor_ai_sim import mech_losses
    from motor_ai_sim.routes import simulation

    monkeypatch.setattr(simulation, "_BACKGROUND_RUN", SimpleNamespace(get=lambda: False))
    monkeypatch.setattr(mech_losses, "machine_bearings",
                        lambda: ({"A": {"card": "Invented Good Card"}}, None, None))
    monkeypatch.setattr(mech_losses, "rotor_mass_from_summary", lambda *a: 1.0)
    monkeypatch.setattr(mech_losses, "machine_mech_losses", lambda **kw: {
        "P_bearings_W": 4.0, "P_windage_W": 2.0,
        "P_mech_extra_W": 6.0})
    result = simulation._mech_loss_fields(
        {}, geo_override=None, rpm=1000.0, p_mech_w=100.0,
        p_loss_w=10.0, efficiency=0.9, op_mode="motor")
    assert result["bearings_status"] == "ok"
    assert result["P_bearings_W"] == 4.0
    assert result["P_windage_W"] == 2.0
    assert result["P_mech_extra_W"] == 6.0
