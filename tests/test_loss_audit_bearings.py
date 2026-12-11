"""F4 mechanical-loss completeness regressions; no FEM."""
from types import SimpleNamespace

import pytest

from motor_ai_sim.routes import simulation
from motor_ai_sim import bearings, mech_losses
from motor_ai_sim.report import shaft_view
from motor_ai_sim.shaft_convention import SHAFT_CONVENTION, summary_from_compact
from motor_ai_sim.duty_results import compact_em_run


def _windage_stub(geo, rpm, temp_c=None):
    return {"P_W": 5.0, "P_gap_W": 3.0, "P_faces_W": 2.0,
            "M_total_Nm": 0.01}


@pytest.mark.parametrize("mode, expected_net", [("motor", 895.0), ("generator", 905.0)])
def test_unassigned_bearings_keep_windage_but_mark_mechanical_total_incomplete(
        monkeypatch, mode, expected_net):
    monkeypatch.setattr(mech_losses, "machine_bearings", lambda: (None, None, None))
    monkeypatch.setattr(mech_losses, "live_geometry", lambda override: {"rotor": True})
    monkeypatch.setattr(mech_losses, "rotor_mass_from_summary", lambda summary: None)
    monkeypatch.setattr(bearings, "has_bearings", lambda assignment: False)
    monkeypatch.setattr(bearings, "windage_from_geometry", _windage_stub)
    out = simulation._mech_loss_fields(
        {}, geo_override=None, rpm=3000.0, p_mech_w=900.0,
        p_loss_w=100.0, efficiency=0.9, op_mode=mode, signed=True)
    assert out["mechanical_loss_complete"] is False
    assert out["P_windage_W"] == 5.0
    assert out["P_mech_extra_W"] == 5.0
    assert "P_bearings_W" not in out
    assert out["P_shaft_net_W"] == expected_net
    assert out["P_loss_total_incl_mech_W"] == 105.0
    assert out["efficiency_shaft"] is None



def test_missing_geometry_windage_stays_unknown(monkeypatch):
    monkeypatch.setattr(mech_losses, "machine_bearings", lambda: (None, None, None))
    monkeypatch.setattr(mech_losses, "live_geometry", lambda override: {})
    monkeypatch.setattr(mech_losses, "rotor_mass_from_summary", lambda summary: None)
    monkeypatch.setattr(bearings, "has_bearings", lambda assignment: False)
    monkeypatch.setattr(bearings, "windage_from_geometry", lambda *a, **kw: None)
    out = simulation._mech_loss_fields(
        {}, geo_override=None, rpm=3000.0, p_mech_w=900.0,
        p_loss_w=100.0, efficiency=0.9, op_mode="motor", signed=True)
    assert out["mechanical_loss_complete"] is False
    assert "unavailable from geometry" in out["mechanical_loss_note"]
    for key in ("P_windage_W", "P_mech_extra_W", "P_shaft_net_W",
                "P_loss_total_incl_mech_W"):
        assert key not in out
    assert out["efficiency_shaft"] is None


def test_complete_bearing_mechanics_preserve_previous_result(monkeypatch):
    monkeypatch.setattr(mech_losses, "machine_bearings", lambda: ({"ends": []}, "die", "cfg"))
    monkeypatch.setattr(mech_losses, "live_geometry", lambda override: {"rotor": True})
    monkeypatch.setattr(mech_losses, "rotor_mass_from_summary", lambda summary: None)
    monkeypatch.setattr(bearings, "has_bearings", lambda assignment: True)
    monkeypatch.setattr(mech_losses, "machine_mech_losses", lambda **kw: {
        "has_bearings": True, "P_bearings_W": 10.0, "P_windage_W": 5.0,
        "P_mech_extra_W": 15.0, "bearing_temp_c": 40.0})
    out = simulation._mech_loss_fields(
        {}, geo_override=None, rpm=3000.0, p_mech_w=900.0,
        p_loss_w=100.0, efficiency=0.9, op_mode="motor", signed=True)
    assert out["mechanical_loss_complete"] is True
    assert out["P_bearings_W"] == 10.0
    assert out["P_windage_W"] == 5.0
    assert out["P_mech_extra_W"] == 15.0
    assert out["P_shaft_net_W"] == 885.0
    assert out["P_loss_total_incl_mech_W"] == 115.0
    assert out["efficiency_shaft"] == pytest.approx(0.885)


def test_background_and_candidate_gates_add_no_mechanical_fields(monkeypatch):
    # coordinator review 2026-11-29: optimiser probes and candidate geometries stay exactly as before (no fields)
    token = simulation._BACKGROUND_RUN.set(True)
    try:
        bg = simulation._mech_loss_fields(
            {}, geo_override=None, rpm=3000.0, p_mech_w=900.0,
            p_loss_w=100.0, efficiency=0.9, op_mode="motor")
    finally:
        simulation._BACKGROUND_RUN.reset(token)
    assert bg == {}
    monkeypatch.setattr(simulation, "_geometry_fingerprint",
                        lambda override: "candidate" if override else "active")
    monkeypatch.setattr(simulation, "_geo_fp_module",
                        lambda: SimpleNamespace(same=lambda a, b: a == b))
    candidate = simulation._mech_loss_fields(
        {"geo_fingerprint": "candidate"}, geo_override={"candidate": True},
        rpm=3000.0, p_mech_w=900.0, p_loss_w=100.0,
        efficiency=0.9, op_mode="motor")
    assert candidate == {}


def test_stored_incomplete_marker_wins_over_later_live_bearing_assignment(monkeypatch):
    from motor_ai_sim.report import _bearing_losses
    monkeypatch.setattr(bearings, "has_bearings",
                        lambda assignment: (_ for _ in ()).throw(AssertionError("live assignment read")))
    summary = {"mechanical_loss_complete": False, "P_windage_W": 5.0,
               "P_mech_extra_W": 5.0, "rpm": 3000.0}
    stored = _bearing_losses({"ends": ["later-assigned"]}, {}, 3000.0,
                             1.0, 40.0, summary)
    assert stored is not None
    assert stored["mechanical_loss_complete"] is False
    assert stored["P_bearings_W"] is None
    assert stored["P_windage_W"] == 5.0


def test_incomplete_reader_never_turns_missing_windage_into_zero():
    stored = mech_losses.from_summary({"mechanical_loss_complete": False,
                                       "P_windage_W": None,
                                       "P_mech_extra_W": None})
    assert stored["mechanical_loss_complete"] is False
    assert stored["P_windage_W"] is None
    assert stored["P_mech_extra_W"] is None


def test_report_shaft_view_keeps_known_net_and_rejects_incomplete_eta():
    em = {"P_mech_W": 900.0, "P_loss_total_W": 100.0,
          "P_mech_extra_W": 5.0, "mechanical_loss_complete": False,
          "op_mode": "motor"}
    out = shaft_view(em, {"has_bearings": True, "P_mech_extra_W": 50.0}, "motor")
    assert out["P_shaft_W"] == 895.0
    assert out["eta_shaft"] is None
    # Even a caller that passes only a partial bearing block cannot revive eta.
    out2 = shaft_view({"P_mech_W": 900.0, "P_loss_total_W": 100.0},
                      {"has_bearings": False, "mechanical_loss_complete": False,
                       "P_mech_extra_W": 5.0}, "motor")
    assert out2["P_shaft_W"] == 895.0
    assert out2["eta_shaft"] is None


def test_compact_em_roundtrip_preserves_typed_incomplete_boolean():
    row = compact_em_run({"summary": {
        "shaft_convention": SHAFT_CONVENTION,
        "mechanical_loss_complete": False,
        "mechanical_loss_note": "bearing loss unknown",
    }})
    summary = summary_from_compact(row)
    assert summary["mechanical_loss_complete"] is False
    assert summary["mechanical_loss_note"] == "bearing loss unknown"



def test_compact_coupled_preserves_false_completeness():
    from motor_ai_sim.duty_results import compact_coupled
    row = compact_coupled({"coupling": {
        "mechanical_loss_complete": False,
        "mechanical_loss_note": "bearing loss unknown",
        "P_windage_W": 5.0,
    }})
    assert row["mechanical_loss_complete"] is False
    assert row["mechanical_loss_note"] == "bearing loss unknown"
    assert row["P_windage_W"] == 5.0


def test_sine_comparison_never_falls_back_to_em_eta_when_incomplete(monkeypatch):
    from motor_ai_sim.routes import coupled
    from motor_ai_sim.simulation import postproc
    monkeypatch.setattr(postproc, "fundamental_current", lambda em: {})
    incomplete = coupled._sine_cmp_values({"summary": {
        "mechanical_loss_complete": False, "efficiency": 0.9,
    }})
    legacy = coupled._sine_cmp_values({"summary": {"efficiency": 0.9}})
    assert incomplete["eta_shaft_pct"] is None
    assert legacy["eta_shaft_pct"] == pytest.approx(90.0)


def test_controller_uses_em_loss_with_em_efficiency_when_mechanics_incomplete(monkeypatch):
    from motor_ai_sim.routes import coupled
    from motor_ai_sim import config

    monkeypatch.setattr(config, "get_config", lambda: {
        "geometry": {"num_slots": 12, "num_poles": 10},
        "winding": {"layers": 1, "n_parallel": 1},
    })
    loop = object.__new__(coupled._ControllerLoop)
    loop.rpm = 3000.0
    loop.pole_pairs = 5
    loop.star_delta = False
    loop.cfg = {
        "device": "test", "devices_parallel": 1, "topology": "3phase",
        "set_split": None, "h_bridge_modulation": "sine",
        "pwm_modulation": "sine", "mapping": None,
        "devices_parallel_by_bridge": None, "dead_time_us": 0.0,
        "v_gs_on_V": 10.0, "v_gs_off_V": 0.0,
        "e_oss_policy": "ignore", "r_tim_k_w": 0.0,
    }
    loop.inverter = {"v_dc_V": 48.0, "f_carrier_hz": 20000.0}
    loop.t_j_c = 25.0
    loop.body_mode = "motor"
    loop.warnings = []
    em = {
        "I_phase_rms_solved_A": 10.0,
        "pwm": {"modulation_index": 0.8},
        "summary": {
            "op_mode": "motor", "efficiency": 0.9, "efficiency_shaft": None,
            "mechanical_loss_complete": False,
            "P_loss_total_W": 100.0, "P_loss_total_incl_mech_W": 105.0,
            "P_windage_W": 5.0,
        },
    }
    req = loop._solve_request(em)
    assert req is not None
    assert req["p_ac_W"] == pytest.approx(1000.0)
    assert req["efficiency_shaft"] is None
    assert "bearing loss is unknown" in req["_efficiency_shaft_note"]
    assert any("bearing loss is unknown" in w for w in loop.warnings)



def test_pwm_sine_eta_respects_incomplete_coupled_block():
    from motor_ai_sim.report import pwm_sine_shaft_eta
    col = {
        "em": {"efficiency": 0.9, "mechanical_loss_complete": True},
        "res": {"coupled": {"mechanical_loss_complete": False,
                             "P_mech_extra_W": 5.0,
                             "P_shaft_net_W": 895.0}},
        "d": {"mode": "motor"},
    }
    assert pwm_sine_shaft_eta(col, {"has_bearings": True}) is None


def test_pwm_overlay_keeps_eta_unknown_and_adjusts_partial_known_power():
    from motor_ai_sim.coupled_pwm_final import apply_to_summary
    summary = {
        "shaft_convention": SHAFT_CONVENTION, "shaft_k3d": None,
        "torque_side": "rotor", "shaft_rotor_in_field": False,
        "P_torque_embedded_W": 0.0, "P_cu_ac_field_W": None,
        "P_shaft_drag_W": 30.0, "P_shaft_drag_terms": ["fe"],
        "P_field_W": 1047.2, "P_gap_W": 1047.2,
        "T_field_Nm": 10.0, "T_field_k_Nm": 10.0, "T_shaft_Nm": 8.88,
        "P_elec_W": 1147.2, "shaft_basis_note": "test",
        "op_mode": "motor", "rpm": 1000.0,
        "T_em_avg_Nm": 10.0, "P_mech_W": 1017.2,
        "P_core_W": 30.0, "P_mag_W": 0.0, "P_shaft_W": 0.0,
        "P_sleeve_W": 0.0, "P_loss_total_W": 100.0,
        "P_loss_total_incl_mech_W": 105.0, "P_mech_extra_W": 5.0,
        "P_shaft_net_W": 1012.2, "efficiency_shaft": None,
        "efficiency": 0.91, "mechanical_loss_complete": False,
    }
    out = apply_to_summary(summary, {"raw_W": 30.0, "selected_W": 31.0,
                                     "factor": 1.2, "candidate": "test"})
    assert out["P_loss_total_W"] == 101.0
    assert out["P_shaft_net_W"] == pytest.approx(out["P_mech_W"] - 5.0)
    assert out["efficiency_shaft"] is None


def test_incomplete_storage_and_reader_guards_are_wired():
    from pathlib import Path
    here = Path(__file__).resolve().parent
    root = here if (here / "src/motor_ai_sim/routes/simulation.py").exists() else here.parent
    summary = (root / "src/motor_ai_sim/routes/simulation.py").read_text(encoding="utf-8-sig")
    mech = (root / "src/motor_ai_sim/mech_losses.py").read_text(encoding="utf-8-sig")
    report = (root / "src/motor_ai_sim/report.py").read_text(encoding="utf-8-sig")
    datasheet = (root / "src/motor_ai_sim/datasheet.py").read_text(encoding="utf-8-sig")
    assert '"mechanical_loss_complete": complete' in summary
    assert 'if s.get("mechanical_loss_complete") is False:' in mech
    assert 'incomplete = (em.get("mechanical_loss_complete") is False' in report
    assert 'or coupled.get("mechanical_loss_complete") is False)' in report
    assert 'summary.get("mechanical_loss_complete") is False' in datasheet
    assert '"mechanical_loss_complete": c.get("mechanical_loss_complete")' in (
        root / "src/motor_ai_sim/duty_results.py").read_text(encoding="utf-8-sig")
    coupled = (root / "src/motor_ai_sim/routes/coupled.py").read_text(encoding="utf-8-sig")
    assert '"mechanical_loss_complete", "mechanical_loss_note")' in coupled
    mech_top_copy = coupled.split('for _k in ("bearing_temp_c"', 1)[1].split(':', 1)[0]
    assert '"mechanical_loss_complete"' in mech_top_copy
    assert '"mechanical_loss_note"' in mech_top_copy
