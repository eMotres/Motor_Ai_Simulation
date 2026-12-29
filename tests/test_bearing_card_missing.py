"""Regression contract for bearing-card status (run by the coordinator)."""

from unittest.mock import patch

from tests.test_thermal_added_heat_zero_regression import _FAST, _real_em_map  # noqa: F401
from tests.test_thermal_routes import GEO_30MM


def test_missing_card_has_status_and_names_without_changing_loss_values():
    from motor_ai_sim.routes import thermal

    assignment = {"A": {"card": "Invented Card"},
                  "thermal_path": {"rotor_face_open_fraction": 0.3}}
    from motor_ai_sim.bearings import UnknownBearingError
    with patch("motor_ai_sim.mech_losses.machine_bearings", return_value=(assignment, None, None)), \
         patch("motor_ai_sim.mech_losses.live_geometry", return_value={}), \
         patch.object(thermal, "_live_fingerprint", return_value="synthetic"), \
         patch("motor_ai_sim.bearings.list_bearings", return_value=[]), \
         patch("motor_ai_sim.mech_losses.machine_mech_losses", side_effect=UnknownBearingError("Invented Card")):
        result = thermal._resolve_mech_losses(None, rpm=1200)
    assert result["bearings_status"] == "card_missing"
    assert result["missing_cards"] == ["Invented Card"]
    assert result["P_bearings_W"] == 0.0
    assert result.get("assignment") is None  # failure keeps the old thermal inputs
    warning = thermal._bearing_loss_warning(result["bearings_status"], result["missing_cards"])
    assert warning["code"] == "bearing_card_missing"
    assert "windage" in warning["message"]


def test_no_bearings_is_none_named_and_keeps_windage():
    from motor_ai_sim.routes import thermal

    with patch("motor_ai_sim.mech_losses.machine_bearings", return_value=({}, None, None)), \
         patch("motor_ai_sim.mech_losses.live_geometry", return_value={}), \
         patch("motor_ai_sim.mech_losses.machine_mech_losses", return_value=None), \
         patch.object(thermal, "_live_fingerprint", return_value="synthetic"), \
         patch("motor_ai_sim.bearings.windage_from_geometry", return_value={"P_gap_W": 2.0, "P_faces_W": 1.0}):
        result = thermal._resolve_mech_losses(None, rpm=1200)
    assert result["bearings_status"] == "none_named"
    assert result["P_windage_gap_W"] == 2.0
    assert result["P_windage_faces_W"] == 1.0
    assert thermal._bearing_loss_warning(result["bearings_status"]) is None


def test_only_absent_cards_are_named_and_lubricant_is_unresolved():
    from motor_ai_sim.routes import thermal
    from motor_ai_sim.bearings import UnknownBearingError

    assignment = {"A": {"card": "Known Card"},
                  "B": {"card": "Invented Card"}}
    with patch("motor_ai_sim.mech_losses.machine_bearings", return_value=(assignment, None, None)), \
         patch("motor_ai_sim.mech_losses.live_geometry", return_value={}), \
         patch.object(thermal, "_live_fingerprint", return_value="synthetic"), \
         patch("motor_ai_sim.bearings.list_bearings", return_value=["Known Card"]), \
         patch("motor_ai_sim.mech_losses.machine_mech_losses", side_effect=UnknownBearingError("missing")):
        missing = thermal._resolve_mech_losses(None, rpm=1200)
    assert missing["missing_cards"] == ["Invented Card"]
    assert missing["card_names"] == ["Known Card", "Invented Card"]
    with patch("motor_ai_sim.mech_losses.machine_bearings", return_value=(assignment, None, None)), \
         patch("motor_ai_sim.mech_losses.live_geometry", return_value={}), \
         patch.object(thermal, "_live_fingerprint", return_value="synthetic"), \
         patch("motor_ai_sim.bearings.list_bearings", return_value=["Known Card", "Invented Card"]), \
         patch("motor_ai_sim.mech_losses.machine_mech_losses", side_effect=UnknownBearingError("lubricant")):
        unresolved = thermal._resolve_mech_losses(None, rpm=1200)
    assert unresolved["bearings_status"] == "unresolved"
    assert unresolved["missing_cards"] == []


def test_good_bearing_has_ok_status_without_changed_loss_inputs():
    from motor_ai_sim.routes import thermal

    assignment = {"A": {"card": "Invented Good Card"}}
    mech = {"P_bearings_W": 4.0, "bearings": [{"end": "A", "P_W": 4.0}],
            "windage": {"P_gap_W": 2.0, "P_faces_W": 1.0}}
    with patch("motor_ai_sim.mech_losses.machine_bearings", return_value=(assignment, None, None)), \
         patch("motor_ai_sim.mech_losses.live_geometry", return_value={}), \
         patch.object(thermal, "_live_fingerprint", return_value="synthetic"), \
         patch("motor_ai_sim.mech_losses.machine_mech_losses", return_value=mech):
        result = thermal._resolve_mech_losses(None, rpm=1200)
    assert result["bearings_status"] == "ok"
    assert result["assignment"] == assignment
    assert (result["P_bearings_W"], result["P_windage_gap_W"], result["P_windage_faces_W"]) == (4.0, 2.0, 1.0)
    assert thermal._bearing_loss_warning(result["bearings_status"]) is None


def test_missing_card_thermal_map_keeps_legacy_temperatures_and_reports_warning(
        _real_em_map, monkeypatch):
    import json
    from motor_ai_sim.routes import thermal as th

    # The old failed resolver supplied no assignment or heat. The named
    # thermal_path is diagnostic only: injecting it would change hub geometry.
    old_loss = {"has_any": False, "has_bearings": False,
                "P_bearings_W": 0.0, "P_windage_gap_W": 0.0,
                "P_windage_faces_W": 0.0, "per_end_W": {},
                "mech": None, "windage": None, "note": "loss unresolved"}
    kw = {**_FAST, "geo": json.dumps(GEO_30MM), "frame": "open",
          "cooling_mode": "air", "air_speed_mps": 10.0,
          "open_air_speed_mps": 8.0, "bearing_node": "auto"}
    monkeypatch.setattr(th, "_resolve_mech_losses", lambda *a, **k: dict(old_loss))
    th._FIELD_CACHE.clear()
    before = th.solve_thermal_field(**kw)
    changed = {**old_loss, "bearings_status": "card_missing",
               "missing_cards": ["Invented Card"],
               "card_names": ["Invented Card"]}
    monkeypatch.setattr(th, "_resolve_mech_losses", lambda *a, **k: dict(changed))
    th._FIELD_CACHE.clear()
    after = th.solve_thermal_field(**kw)
    assert before["T_max"] == after["T_max"]
    assert before["T_min"] == after["T_min"]
    assert before["components"] == after["components"]
    assert after["cooling"]["mech_losses"]["bearings_status"] == "card_missing"
    assert after["cooling"]["bearing_node"]["mode"] == "off"
    assert "names no bearings" not in " ".join(after["cooling"]["bearing_node"]["notes"])
    assert [w["code"] for w in after["warnings"]] == ["bearing_card_missing"]


def test_old_calibration_map_cannot_mask_missing_card(monkeypatch):
    from motor_ai_sim.routes import thermal as th

    point = {k: None for k in th._DC_POINT_KEYS}
    point["rpm"] = 1200.0
    entry = {"params": dict(point), "result": {
        "components": {"winding": {"avg": 80.0}},
        "cooling": {"heat_budget": {"input_W": 100.0},
                    "mech_losses": {"bearings_status": "none_named"}}}}
    monkeypatch.setattr(th, "_resolve_mech_losses", lambda *a, **k: {
        "bearings_status": "card_missing", "missing_cards": ["Invented Card"],
        "card_names": ["Invented Card"]})
    matches, reason = th._dc_map_match_result(
        entry, point=point, cooling={"slot_k": 0}, fp=None)
    assert matches is False
    assert "bearing loss status" in reason
