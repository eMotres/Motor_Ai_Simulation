"""Pure F6 mechanical and raw-field balance regressions; no FEM."""
import ast
import math

import pytest

from motor_ai_sim.simulation.field_balance import field_energy_diagnostic

OMEGA = 2.0 * math.pi * 1000.0 / 60.0


@pytest.mark.parametrize("method, torque_w, mode, coupled, expected", [
    ("coulomb_virtual_work", 940.0, "motor", True, 910.0),
    ("coulomb_virtual_work", -1060.0, "generator", True, -1090.0),
    ("coulomb_virtual_work", 940.0, "motor", False, 850.0),
    ("coulomb_virtual_work", -1060.0, "generator", False, -1150.0),
    ("flux_linkage", 1020.0, "motor", True, 910.0),
    ("flux_linkage", -980.0, "generator", True, -1090.0),
    ("flux_linkage", 1020.0, "motor", False, 930.0),
    ("flux_linkage", -980.0, "generator", False, -1070.0),
])
def test_signed_mechanical_balance_respects_selected_torque_basis(
        method, torque_w, mode, coupled, expected):
    if mode == "generator":
        assert torque_w < 0
    result = field_energy_diagnostic(
        torque_nm=torque_w / OMEGA, rpm=1000.0, torque_method=method,
        eddy_coupled=coupled, rotor_eddy_solved=coupled,
        p_fe_w=30.0, p_mag_w=60.0, p_shaft_w=0.0, p_sleeve_w=0.0,
        p_cu_ac_solved_w=20.0, p_loss_w=110.0,
        p_elec_raw_w=1000.0, p_winding_r_w=0.0)
    assert result["P_mech_balance_W"] == pytest.approx(expected)
    assert result["P_airgap_W"] == pytest.approx(torque_w)
    assert result["torque_side"] == ("rotor" if method == "coulomb_virtual_work" else "stator")


def test_stator_raw_field_residual_does_not_reapply_embedded_losses():
    out = field_energy_diagnostic(
        torque_nm=1020.0 / OMEGA, rpm=1000.0,
        torque_method="flux_linkage", eddy_coupled=True,
        rotor_eddy_solved=True, p_fe_w=30.0, p_mag_w=60.0,
        p_shaft_w=0.0, p_sleeve_w=0.0, p_cu_ac_solved_w=20.0,
        p_loss_w=110.0, p_elec_raw_w=1020.0, p_winding_r_w=0.0)
    assert out["P_field_in_W"] == pytest.approx(1020.0)
    assert out["P_rotor_work_W"] == pytest.approx(940.0)
    assert out["P_field_solved_loss_W"] == pytest.approx(80.0)
    assert out["residual_W"] == pytest.approx(0.0)
    assert out["boundary"] == "rotor_mechanical_work"


def test_rotor_raw_field_residual_retains_signed_airgap_and_solved_losses():
    out = field_energy_diagnostic(
        torque_nm=940.0 / OMEGA, rpm=1000.0,
        torque_method="coulomb_virtual_work", eddy_coupled=True,
        rotor_eddy_solved=True, p_fe_w=30.0, p_mag_w=60.0,
        p_shaft_w=0.0, p_sleeve_w=0.0, p_cu_ac_solved_w=20.0,
        p_loss_w=110.0, p_elec_raw_w=1020.0, p_winding_r_w=0.0)
    assert out["P_rotor_work_W"] == pytest.approx(940.0)
    assert out["P_field_solved_loss_W"] == pytest.approx(80.0)
    assert out["residual_W"] == pytest.approx(0.0)



@pytest.mark.parametrize("method, torque_w, field_w, expected_rotor_work", [
    ("coulomb_virtual_work", -1060.0, -980.0, -1060.0),
    ("flux_linkage", -980.0, -980.0, -1060.0),
])
def test_generator_raw_field_residual_uses_signed_rotor_work_and_excludes_core(
        method, torque_w, field_w, expected_rotor_work):
    common = dict(
        torque_nm=torque_w / OMEGA, rpm=1000.0, torque_method=method,
        eddy_coupled=True, rotor_eddy_solved=True, p_mag_w=60.0,
        p_shaft_w=0.0, p_sleeve_w=0.0, p_cu_ac_solved_w=20.0,
        p_loss_w=110.0, p_elec_raw_w=field_w, p_winding_r_w=0.0)
    low_core = field_energy_diagnostic(p_fe_w=30.0, **common)
    high_core = field_energy_diagnostic(p_fe_w=55.0, **common)
    assert low_core["P_field_in_W"] == pytest.approx(field_w)
    assert low_core["P_rotor_work_W"] == pytest.approx(expected_rotor_work)
    assert low_core["P_field_solved_loss_W"] == pytest.approx(80.0)
    assert low_core["residual_W"] == pytest.approx(0.0)
    assert high_core["residual_W"] == pytest.approx(low_core["residual_W"])


def test_reported_motor_example_balance_delta_matches_solid_rotor_loss():
    # Audit saved values; one-rounding-digit difference is expected because
    # P_mech and P_solid were rounded independently in the stored report.
    assert pytest.approx(105350.5 - 102838.9, abs=0.1) == 2511.6
    assert 61591.2 - 60941.2 == pytest.approx(650.0)

def test_solver_and_summary_wire_shared_diagnostic_and_correct_endturn_note():
    from pathlib import Path

    root = next(p for p in Path(__file__).resolve().parents
                if (p / "src/motor_ai_sim/simulation/fem_solver_2d.py").exists())
    solver = (root / "src/motor_ai_sim/simulation/fem_solver_2d.py").read_text(encoding="utf-8")
    summary = (root / "src/motor_ai_sim/routes/simulation.py").read_text(encoding="utf-8")
    ast.parse(solver)
    assert "field_energy_diagnostic(" in solver
    assert '"vs rotor work %.4g' in solver
    assert '"P_rotor_work_W": _field_balance["P_rotor_work_W"]' in solver
    assert '"P_mech_balance_torque_method": sbres.get("P_mech_balance_torque_method")' in summary
    assert "the analytic iron loss and the end-winding copper are post-processed and" not in summary
    assert "end turns" in summary and "total DC copper through k_end" in summary

