"""A missing bearing card remains visible through rating and cycle filing.

These tests stub the heat and rating solvers: no mesh or catalogue card is used.
"""

from types import SimpleNamespace

from motor_ai_sim import duty_results as dr
from motor_ai_sim.routes import coupled, thermal
from motor_ai_sim import thermal_capacities


CARD = "Test Card 742"
WARNING = {"code": "bearing_card_missing", "missing_cards": [CARD],
           "message": "Bearing friction and windage are absent; result not saved."}
FIELD = {"cooling": {"mech_losses": {
    "bearings_status": "card_missing", "missing_cards": [CARD],
    "card_names": [CARD], "bearing_node_off": False}},
    "warnings": [WARNING]}


def _no_filing(monkeypatch):
    writes = []
    previous = {"results": {"Test Motor": {"Config": {"D1": {
        "continuous_rating": {"old": 1}, "duty_cycle": {"old": 2}}}}}}
    monkeypatch.setattr(dr, "active_context", lambda: ("Test Motor", "Config", "D1"))
    monkeypatch.setattr(dr, "read_all", lambda: previous)
    monkeypatch.setattr(dr, "_write_all", lambda doc: writes.append(doc) or True)
    monkeypatch.setattr(dr, "_take_refuses", lambda *args: None)
    monkeypatch.setattr(dr, "_solved_geometry_refuses", lambda *args: None)
    return previous, writes


def test_standalone_rating_carries_missing_card_and_refuses_filing(monkeypatch, caplog):
    """The only thermal field used by the rating must reach its returned row."""
    monkeypatch.setattr(coupled, "_cr_solve_map", lambda *a, **k: FIELD)
    monkeypatch.setattr(coupled, "_cr_em_summary", lambda: {"torque_Nm": 1})
    monkeypatch.setattr(thermal_capacities, "part_capacities", lambda *a, **k: {})
    monkeypatch.setattr(thermal, "_dc_side_areas", lambda *a, **k: {})
    monkeypatch.setattr(coupled, "_cr_speed_search_opts", lambda *a, **k: {})
    monkeypatch.setattr(coupled, "_cr_eddy_f0", lambda *a, **k: (0.0, "test"))
    monkeypatch.setattr(coupled._ccr, "rate", lambda **k: {"current_A": 2.0})
    monkeypatch.setattr(coupled._ccr, "headline", lambda block: "test rating")
    cond = SimpleNamespace(label="test cooling", merged=lambda defaults: {"cooling_mode": "air"})
    row = coupled._cr_one(cond, point={"rpm": 1000}, defaults={}, geom={}, mats={},
                          d_housing_m=0.1, duty="D1", mode="motor", limit_kw={})
    assert row["ok"] is True
    assert row["current_A"] == 2.0  # numeric answer survives the warning
    assert row["bearings_status"] == "card_missing"
    assert row["missing_cards"] == [CARD]
    assert [w["code"] for w in row["warnings"]] == ["bearing_card_missing"]

    previous, writes = _no_filing(monkeypatch)
    result = {"conditions": [row], "bearings_status": row["bearings_status"]}
    assert coupled._cr_record(result) is False
    assert previous["results"]["Test Motor"]["Config"]["D1"]["continuous_rating"] == {"old": 1}
    assert writes == []
    assert "bearing_card_missing" in caplog.text
    assert CARD not in caplog.text


def test_cycle_record_keeps_status_when_compacted_and_cannot_replace_old(monkeypatch, caplog):
    """A coupled cycle document must carry the calibration map's failing state."""
    cycle_doc = {"duty": "D1", "cycle": {"t_s": [0, 1], "winding_c": [30, 31]}}
    cycle_doc.update(coupled._bearing_result_fields(FIELD))
    compact = dr.compact_duty_cycle(cycle_doc, {}, None)
    assert compact["bearings_status"] == "card_missing"
    assert compact["missing_cards"] == [CARD]
    previous, writes = _no_filing(monkeypatch)
    assert dr.record("Test Motor", "Config", "D1", "duty_cycle", compact) is False
    assert previous["results"]["Test Motor"]["Config"]["D1"]["duty_cycle"] == {"old": 2}
    assert writes == []
    assert "bearing_card_missing" in caplog.text
    assert CARD not in caplog.text


def test_bearing_fields_preserve_explicitly_disabled_path():
    field = {"cooling": {"mech_losses": {
        "bearings_status": "unresolved", "card_names": [CARD],
        "bearing_node_off": True}}, "warnings": [{
            "code": "bearing_loss_unresolved", "card_names": [CARD],
            "bearing_node_off": True}]}
    state = coupled._bearing_result_fields(field)
    assert state["bearings_status"] == "unresolved"
    assert state["bearing_node_off"] is True
    assert state["warnings"][0]["code"] == "bearing_loss_unresolved"
    assert "bearing path" not in dr._bearing_loss_refuses(state)


def test_time_to_limit_keeps_missing_card_status_from_its_map(monkeypatch):
    """The transient limit block carries provenance from the map it judged."""
    monkeypatch.setattr(thermal, "_dc_geometry", lambda geo: ({"stator_diameter": 100}, None))
    monkeypatch.setattr(thermal, "_assignments", lambda: {})
    monkeypatch.setattr(thermal, "_dc_side_areas", lambda *a, **k: {})
    monkeypatch.setattr(thermal_capacities, "part_capacities", lambda *a, **k: {})
    monkeypatch.setattr(coupled, "_cycle_catalogue", lambda *a: ([], "D1"))
    monkeypatch.setattr(coupled, "_bearing_temp", lambda field: None)
    monkeypatch.setattr(coupled, "_winding_peak_limit_for", lambda body: 160.0)
    monkeypatch.setattr(coupled._ttl, "part_limits", lambda **k: [object()])
    monkeypatch.setattr(coupled._ttl, "solve", lambda **k: {"time_s": 12.0})
    monkeypatch.setattr(dr, "active_context", lambda: None)
    result = coupled._ttl_step({}, {}, {"torque_Nm": 1}, FIELD,
                               bearing_temp_c=None, runaway=False)
    assert result["time_s"] == 12.0
    assert result["bearings_status"] == "card_missing"
    assert result["missing_cards"] == [CARD]
    assert result["warnings"][0]["code"] == "bearing_card_missing"
