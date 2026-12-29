"""The final coupled documents expose one incomplete-bearing warning."""

from tests.test_coupled_history import LOOP_BODY, _fake_the_halves
from tests.test_coupled import client, sandbox  # noqa: F401


def test_coupled_result_history_and_last_carry_one_warning(client, sandbox, monkeypatch):
    from motor_ai_sim.routes import coupled as cp

    calls = _fake_the_halves(monkeypatch)
    field_warning = {"code": "bearing_card_missing",
                     "message": "Bearing friction, the bearing path and windage are not in this result. The result was not saved.",
                     "missing_cards": ["Invented Card"],
                     "card_names": ["Invented Card"], "bearing_node_off": False}

    def thermal(*args, **kwargs):
        calls["th"] += 1
        return {"ok": True,
                "components": {"winding": {"avg": float(kwargs["coil_temp_c"]) + 10.0,
                                           "max": float(kwargs["coil_temp_c"]) + 20.0},
                               "magnet": {"avg": 90.0, "max": 95.0}},
                "cooling": {"mech_losses": {"bearings_status": "card_missing",
                                             "missing_cards": ["Invented Card"],
                                             "card_names": ["Invented Card"]}},
                "warnings": [field_warning]}

    monkeypatch.setattr(cp, "_thermal_solve", thermal)
    body = {**LOOP_BODY, "run_id": "invented-bearing-a", "I_phase_rms": 28.765}
    first = client.post("/api/coupled/run", json=body)
    assert first.status_code == 200, first.text[:600]
    result = first.json()
    assert [w["code"] for w in result["warnings"]] == ["bearing_card_missing"]
    assert [w["code"] for w in result["coupling"]["warnings"]] == ["bearing_card_missing"]
    assert result["recorded"] is False
    assert result["not_recorded"][0]["code"] == "bearing_card_missing"
    assert [w["code"] for w in cp._LAST["warnings"]] == ["bearing_card_missing"]
    assert cp._LAST["recorded"] is False
    second = client.post("/api/coupled/run", json={**body, "run_id": "invented-bearing-b"})
    assert second.status_code == 200, second.text[:600]
    loaded = second.json()
    assert loaded["served_from_history"] is True
    assert [w["code"] for w in loaded["warnings"]] == ["bearing_card_missing"]
    assert loaded["recorded"] is False
    assert calls["th"] == 1


def test_final_three_d_document_carries_one_bearing_warning():
    from motor_ai_sim.field3d.coupled import _carry_bearing_warning

    warning = {"code": "bearing_card_missing", "missing_cards": ["Invented Card"],
               "message": "Bearing friction, the bearing path and windage are not in this result. The result was not saved."}
    field = {"warnings": [warning],
             "cooling": {"mech_losses": {"bearings_status": "card_missing"}}}
    thermal = {"field": field}
    doc = {"warnings": ["sleeve_warning", warning],
           "thermal": {"file": "thermal.json"}}
    _carry_bearing_warning(field, thermal, doc)
    assert thermal["warnings"] == [warning]
    assert thermal["bearings_status"] == "card_missing"
    assert doc["warnings"] == ["sleeve_warning", warning]
    assert doc["thermal"]["warnings"] == [warning]


def test_sleeve_warning_parser_accepts_structured_bearing_warning():
    from motor_ai_sim.field3d.compare import _sleeve

    doc = {"warnings": [{"code": "bearing_card_missing"}],
           "solver": {"sleeve_conductivity_S_m": 0.0}}
    assert _sleeve(doc) == (False, False)
