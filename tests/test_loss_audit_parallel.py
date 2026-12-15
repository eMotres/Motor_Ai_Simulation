"""Targeted F8 branch-resistance regressions; no FEM solve."""
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from motor_ai_sim.simulation.drive import branch_resistance_ohm, circuit_residual_ll
from motor_ai_sim.simulation.fem_solver_2d import _step_voltage_series
from motor_ai_sim.simulation.field_ops import copper_loss_W
from motor_ai_sim.duty_results import compact_em_run

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "src/motor_ai_sim/simulation/fem_solver_2d.py").exists())
FEM = ROOT / "src/motor_ai_sim/simulation/fem_solver_2d.py"
SUMMARY = ROOT / "src/motor_ai_sim/routes/simulation.py"
DUTY = ROOT / "src/motor_ai_sim/duty_results.py"


def test_one_parallel_path_resistance_and_step_are_exactly_unchanged():
    r = 0.1
    assert branch_resistance_ohm(r, 1) == r
    psi = np.array([0.03, 0.02, -0.01])
    cur = np.array([5.0, -2.5, -2.5])
    dts = np.array([0.001, 0.001, 0.001])
    actual = _step_voltage_series(psi, cur, branch_resistance_ohm(r, 1), dts)
    expected = _step_voltage_series(psi, cur, r, dts)
    assert np.array_equal(actual[0], expected[0])
    assert np.array_equal(actual[1], expected[1])
    phases = {"A": 5.0, "B": -2.5, "C": -2.5}
    psi_prev = dict(A=0.0, B=0.0, C=0.0)
    voltage = {ph: r * phases[ph] for ph in phases}
    residual = circuit_residual_ll([0.0, 0.0, 0.0], phases["A"], phases["B"],
                                   phases, psi_prev, voltage, 1.0, r)
    expected_residual = np.array([
        (voltage["A"] - voltage["B"]) - 0.5 * r * (phases["A"] - phases["B"] + phases["A"] - phases["B"]),
        (voltage["B"] - voltage["C"]) - 0.5 * r * (phases["B"] - phases["C"] + phases["B"] - phases["C"]),
    ])
    assert np.array_equal(residual, expected_residual)


def test_two_paths_match_terminal_power_branch_drop_and_real_residual():
    npar, r_terminal, i_terminal = 2, 0.1, 10.0
    r_branch = branch_resistance_ohm(r_terminal, npar)
    i_branch = i_terminal / npar
    p_terminal = 3.0 * i_terminal**2 * r_terminal
    p_branch = 3.0 * npar * i_branch**2 * r_branch
    p_old = 3.0 * npar * i_branch**2 * r_terminal
    assert p_terminal == pytest.approx(30.0)
    assert p_branch == pytest.approx(p_terminal)
    assert p_old == pytest.approx(15.0)
    assert r_branch * i_branch == pytest.approx(1.0)
    assert r_terminal * i_branch == pytest.approx(0.5)

    psi = np.array([0.03, 0.02, -0.01])
    dts = np.array([0.001, 0.001, 0.001])
    v_terminal, i_mid_terminal = _step_voltage_series(
        psi, np.full(3, i_terminal), r_terminal, dts)
    v_branch, i_mid_branch = _step_voltage_series(
        psi, np.full(3, i_branch), r_branch, dts)
    assert np.array_equal(v_terminal, v_branch)
    assert np.array_equal(npar * i_mid_branch, i_mid_terminal)

    currents = {"A": 5.0, "B": -2.5, "C": -2.5}
    applied = {ph: r_branch * currents[ph] for ph in currents}
    prev_i = dict(currents)
    prev_psi = dict(A=0.0, B=0.0, C=0.0)
    new = circuit_residual_ll([0.0, 0.0, 0.0], currents["A"], currents["B"],
                              prev_i, prev_psi, applied, 1.0, r_branch)
    old = circuit_residual_ll([0.0, 0.0, 0.0], currents["A"], currents["B"],
                              prev_i, prev_psi, applied, 1.0, r_terminal)
    assert np.allclose(new, 0.0, atol=1e-15)
    assert old[0] == pytest.approx(0.75)


def test_two_path_branch_power_matches_copper_loss_producer():
    geom = {"wire_split": 1, "num_wires_per_slot": 1,
            "wire_width": 1.0, "wire_height": 1.0}
    machine = SimpleNamespace(num_slots=3, stack_length=0.01)
    p_cu, _, r_eq = copper_loss_W(machine, geom, 10.0, 2,
                                  coil_temp_c=20.0, end_winding_factor=1.0,
                                  copper_area_m2=3e-8)
    assert p_cu == pytest.approx(3.0 * 10.0**2 * r_eq, rel=1e-12)
    assert p_cu == pytest.approx(3.0 * 2 * 5.0**2 * branch_resistance_ohm(r_eq, 2), rel=1e-12)


def test_solver_wires_branch_resistance_and_summary_does_not_bless_old_runs():
    source = FEM.read_text(encoding="utf-8")
    summary = SUMMARY.read_text(encoding="utf-8")
    duty = DUTY.read_text(encoding="utf-8")
    assert "R_branch = _branch_resistance_ohm(R_phase, n_parallel)" in source
    for wiring in (
        "R_phase=R_branch", "R_branch - _w * _Lqd", "R_phase=float(R_branch)",
        "_tau_e = max(float(_Ldd), float(_Lqq)) / float(R_branch)",
        "_DcOrbitSolve(R_phase=float(R_branch)",
        "_step_voltage_series(psi, cur, R_branch", "np.sum(R_branch *",
        "float(n_parallel) * (float(R_phase) + _Rac1 * (_h ** 2))",
        "3.0 * _Ih * _Ih * _Rh * float(n_parallel)",
    ):
        assert wiring in source, wiring
    assert '"parallel_circuit_basis": "branch_current_resistance_v1"' in source
    assert '"parallel_circuit_basis": sbres.get("parallel_circuit_basis")' in summary
    assert '"parallel_circuit_basis"' in duty


def test_em_run_compact_storage_keeps_circuit_basis():
    compact = compact_em_run({"summary": {"parallel_circuit_basis": "branch_current_resistance_v1"}})
    assert compact["text"]["parallel_circuit_basis"] == "branch_current_resistance_v1"

