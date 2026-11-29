"""Pure passport loss-balance regressions; no FEM or stored passport data."""
import math

import pytest


RPM = 1000.0
OMEGA = 2.0 * math.pi * RPM / 60.0


def _context(method="coulomb_virtual_work", mode="motor", *, basis=None):
    from motor_ai_sim.shaft_convention import SHAFT_CONVENTION

    return {
        "shaft_convention": basis or SHAFT_CONVENTION,
        "torque_method": method,
        "eddy_coupled": True,
        "rotor_eddy_solved": True,
        "op_mode": mode,
        "shaft_k3d": None,
        "P_cu_ac_solve_W": 50.0,
        "P_fe_W": 50.0,
        "P_mag_W": 100.0,
        "P_shaft_W": 0.0,
        "P_sleeve_W": 0.0,
    }


def test_report_example_uses_shared_balance_and_coupling_power():
    from motor_ai_sim.passport_v1.losses import efficiency_shaft

    out = efficiency_shaft(10.0, RPM, 200.0, 10.0,
                           balance_context=_context())
    assert out["basis"] == "fe_on_shaft_k3d_v1"
    assert out["P_shaft_W"] == pytest.approx(987.2, abs=0.1)
    assert out["P_elec_W"] == pytest.approx(1197.2, abs=0.1)
    assert out["eta_shaft"] == pytest.approx(0.8245903528702468, abs=1e-12)
    assert out["P_mech_pre_coupling_W"] == pytest.approx(997.2, abs=0.1)


@pytest.mark.parametrize("method, torque_nm", [
    ("coulomb_virtual_work", 10.0),
    ("flux_linkage", (OMEGA * 10.0 + 150.0) / OMEGA),
])
def test_new_balance_handles_rotor_and_stator_torque_sides(method, torque_nm):
    from motor_ai_sim.passport_v1.losses import efficiency_shaft

    out = efficiency_shaft(torque_nm, RPM, 200.0, 10.0,
                           balance_context=_context(method=method))
    assert out["P_gap_W"] == pytest.approx(OMEGA * 10.0 + 100.0)
    assert out["P_shaft_W"] == pytest.approx(987.2, abs=0.1)


def test_new_balance_supports_generator_sign_and_coupling_efficiency():
    from motor_ai_sim.passport_v1.losses import efficiency_shaft

    out = efficiency_shaft(-10.0, RPM, 200.0, 10.0,
                           balance_context=_context(mode="generator"))
    assert out["op_mode"] == "generator"
    assert out["P_gap_W"] == pytest.approx(OMEGA * 10.0 - 100.0)
    assert out["P_shaft_W"] == pytest.approx(OMEGA * 10.0 + 60.0)
    assert out["P_elec_W"] == pytest.approx(OMEGA * 10.0 - 150.0)
    assert out["eta_shaft"] == pytest.approx(out["P_elec_W"] / out["P_shaft_W"])


def test_legacy_unmarked_balance_keeps_exact_old_numbers_and_is_labeled():
    from motor_ai_sim.passport_v1.losses import efficiency_shaft

    out = efficiency_shaft(10.0, RPM, 200.0, 10.0,
                           balance_context=_context(basis="legacy_passport_v1"))
    assert out["basis"] == "legacy_passport_v1"
    assert out["P_shaft_W"] == pytest.approx(OMEGA * 10.0 - 10.0)
    assert out["P_in_W"] == pytest.approx(OMEGA * 10.0 + 200.0)
    assert out["eta_shaft"] == pytest.approx(
        (OMEGA * 10.0 - 10.0) / (OMEGA * 10.0 + 200.0))


def test_synthetic_case_compares_report_legacy_and_new_efficiencies():
    from motor_ai_sim.passport_v1.losses import efficiency_shaft

    old = efficiency_shaft(10.0, RPM, 200.0, 10.0)
    new = efficiency_shaft(10.0, RPM, 200.0, 10.0,
                           balance_context=_context())
    assert old["eta_shaft"] == pytest.approx(0.8316225045514884, abs=1e-12)
    assert new["eta_shaft"] == pytest.approx(0.8245903528702468, abs=1e-12)
    assert old["eta_shaft"] > new["eta_shaft"]


def test_loss_interpolation_carries_balance_context_and_rejects_mixed_basis():
    from motor_ai_sim.passport_v1.losses import GROUPS, interp_loss
    from motor_ai_sim.shaft_convention import SHAFT_CONVENTION

    point = {"rpm": 1000.0, "P_cu_ac_W": 50.0, "P_fe_stator_W": 50.0,
             "P_fe_rotor_W": 0.0, "P_mag_W": 100.0, "P_shaft_W": 0.0,
             "P_sleeve_W": 0.0, "P_cu_ac_solve_W": 50.0,
             "shaft_convention": SHAFT_CONVENTION,
             "torque_method": "coulomb_virtual_work", "eddy_coupled": True,
             "rotor_eddy_solved": True, "op_mode": "motor", "shaft_k3d": None}
    good = interp_loss(1000.0, 5.0, {5.0: [point]}, 0.0)
    assert good["balance_context"]["P_cu_ac_solve_W"] == pytest.approx(50.0)
    assert good["balance_context"]["torque_method"] == "coulomb_virtual_work"

    other = {**point, "torque_method": "flux_linkage"}
    mixed = interp_loss(1000.0, 5.0, {5.0: [point, other]}, 0.0)
    assert mixed["P_total_W"] is None
    assert any("incompatible" in note for note in mixed["notes"])


def test_new_solver_scalars_and_rated_point_carry_shared_basis():
    from motor_ai_sim.passport_v1.jobs import scalars
    from motor_ai_sim.passport_v1.card import loss_point_block
    from motor_ai_sim.shaft_convention import SHAFT_CONVENTION

    raw = {
        "T_avg_Nm": 10.0, "torque_method": "coulomb_virtual_work",
        "P_cu_W": 50.0, "P_cu_dc_W": 0.0, "P_cu_ac_solve_W": 50.0,
        "P_fe_W": 50.0, "P_fe_terms": {"stator": {"hysteresis_W": 50.0}},
        "P_mag_eddy_W": 100.0, "P_shaft_eddy_W": 0.0, "P_sleeve_eddy_W": 0.0,
        "eddy_coupled": True, "rotor_eddy_solved": True,
    }
    stored = scalars(raw)
    assert stored["shaft_convention"] == SHAFT_CONVENTION
    assert stored["rotor_eddy_solved"] is True
    assert stored["shaft_k3d"] is None

    recs = {"rated": {"r": stored, "kw": {"rpm": RPM,
                                              "I_phase_rms": 5.0,
                                              "gamma_deg": 0.0}}}
    blk = loss_point_block(recs, "rated", {"P_W": 10.0})
    assert blk["efficiency"]["basis"] == SHAFT_CONVENTION
    assert blk["efficiency"]["eta_shaft"] == pytest.approx(0.82459, abs=0.0001)
