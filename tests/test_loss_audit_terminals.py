"""F3 bridge-boundary terminal accounting regressions; no FEM or device solve."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from motor_ai_sim.routes import coupled, family


def _loop(monkeypatch, *, mode="motor", terminals=None):
    loop = coupled._ControllerLoop.__new__(coupled._ControllerLoop)
    loop.cfg = {
        "device": "synthetic", "devices_parallel": 1,
        "topology": "one_3ph", "set_split": "balanced",
        "h_bridge_modulation": "unipolar", "dead_time_us": 1.0,
        "v_gs_on_V": 10.0, "v_gs_off_V": 0.0,
        "e_oss_policy": "none", "r_tim_k_w": 0.0,
    }
    loop.inverter = {"v_dc_V": 100.0, "f_carrier_hz": 10000.0}
    loop.star_delta = "star"
    loop.rpm = 1000.0
    loop.pole_pairs = 2
    loop.t_j_c = 120.0
    loop.body_mode = mode
    loop.warnings = []
    loop.terminals_block = terminals
    loop.terminals_source = "test"
    monkeypatch.setattr("motor_ai_sim.config.get_config", lambda: {
        "geometry": {"num_slots": 12, "num_poles": 4},
        "winding": {"layers": 2, "n_parallel": 1},
    })
    return loop


def _em(mode="motor", *, complete=True):
    eta = 0.9
    p_loss = 100.0
    return {
        "I_phase_rms_solved_A": 10.0,
        "summary": {
            "I1_phase_rms_A": 10.0,
            "efficiency_shaft": eta if complete else None,
            "efficiency": eta,
            "P_loss_total_W": p_loss,
            "P_loss_total_incl_mech_W": p_loss,
            "P_elec_in_W": -900.0 if mode == "generator" else 1000.0,
            "mechanical_loss_complete": complete,
            "coil_temp_C": 60.0,
            "op_mode": mode,
        },
        "pwm": {"modulation_index": 0.7},
    }


@pytest.mark.parametrize("mode,expected_winding,expected_bridge,expected_eta", [
    ("motor", 1000.0, 1030.0, 900.0 / 1030.0),
    ("generator", 900.0, 870.0, 870.0 / 1000.0),
])
def test_external_board_loss_moves_bridge_boundary_for_both_directions(
        monkeypatch, mode, expected_winding, expected_bridge, expected_eta):
    loop = _loop(monkeypatch, mode=mode, terminals={"board_mohm": 100.0})
    req = loop._solve_request(_em(mode))
    assert req["p_ac_W"] == pytest.approx(expected_bridge)
    assert req["efficiency_shaft"] == pytest.approx(expected_eta)
    accounting = req["_terminal_accounting"]
    assert accounting["P_winding_ac_W"] == pytest.approx(expected_winding)
    assert accounting["P_board_W"] == pytest.approx(30.0)
    assert accounting["P_bridge_ac_W"] == pytest.approx(expected_bridge)
    assert accounting["temperature_C"] == 60.0
    assert accounting["temperature_source"] == "run coil temperature"


def test_zero_external_loss_preserves_winding_accounting_exactly(monkeypatch):
    baseline = _loop(monkeypatch)._solve_request(_em())
    loop = _loop(monkeypatch, terminals={"board_mohm": 0.0})
    req = loop._solve_request(_em())
    assert req["p_ac_W"] == baseline["p_ac_W"]
    assert req["efficiency_shaft"] == 0.9
    assert req["_terminal_accounting"]["P_leads_board_W"] == 0.0
    assert req["_terminal_accounting"]["basis"] == "bridge_ac_winding_only_v1"
    assert req["_terminal_accounting"]["temperature_source"] == "not_applicable"


def test_markerless_legacy_summary_keeps_completeness_unknown(monkeypatch):
    loop = _loop(monkeypatch, terminals={"board_mohm": 100.0})
    em = _em()
    del em["summary"]["mechanical_loss_complete"]
    req = loop._solve_request(em)
    assert req["_terminal_accounting"]["mechanical_loss_complete"] is None


def test_external_loss_does_not_claim_complete_shaft_efficiency(monkeypatch):
    loop = _loop(monkeypatch, terminals={"board_mohm": 100.0})
    req = loop._solve_request(_em(complete=False))
    assert req["p_ac_W"] == pytest.approx(1030.0)
    assert req["efficiency_shaft"] is None
    assert "bearing loss is unknown" in req["_efficiency_shaft_note"]


def test_actual_solved_rms_and_lead_temperature_set_external_loss(monkeypatch):
    from motor_ai_sim.terminals import rho_cu

    loop = _loop(monkeypatch, terminals={
        "lead_length_mm": 100.0, "lead_area_mm2": 1.0,
        "lead_temp_c": 0.0})
    em = _em()
    em["I_phase_rms_solved_A"] = 10.0
    em["summary"]["I1_phase_rms_A"] = 100.0
    req = loop._solve_request(em)
    expected = 3.0 * 10.0 ** 2 * rho_cu(0.0) * 0.1 / 1e-6
    assert req["_terminal_accounting"]["P_leads_board_W"] == pytest.approx(expected)
    assert req["_terminal_accounting"]["temperature_C"] == 0.0
    assert req["_terminal_accounting"]["temperature_source"] == "terminals.lead_temp_c"


def test_lowercase_coil_temperature_is_used_when_uppercase_is_null(monkeypatch):
    loop = _loop(monkeypatch, terminals={"board_mohm": 100.0})
    em = _em()
    em["summary"]["coil_temp_C"] = None
    em["summary"]["coil_temp_c"] = 30.0
    req = loop._solve_request(em)
    assert req["_terminal_accounting"]["temperature_C"] == 30.0


def test_solved_zero_current_is_not_replaced_by_summary_current(monkeypatch):
    loop = _loop(monkeypatch, terminals={"board_mohm": 100.0})
    em = _em()
    em["I_phase_rms_solved_A"] = 0.0
    assert loop._solve_request(em) is None


@pytest.mark.parametrize("terminals", [
    {"board_mohm": float("nan")},
    {"board_mohm": 1.0, "lead_temp_c": float("nan")},
])
def test_nonfinite_terminal_inputs_are_rejected(monkeypatch, terminals):
    loop = _loop(monkeypatch, terminals=terminals)
    assert loop._solve_request(_em()) is None


@pytest.mark.parametrize("terminals", [
    None,
    {"board_mohm": 0.0},
])
def test_irrelevant_nonfinite_coil_temp_does_not_break_zero_terminal_case(
        monkeypatch, terminals):
    loop = _loop(monkeypatch, terminals=terminals)
    em = _em()
    em["summary"]["coil_temp_C"] = float("nan")
    req = loop._solve_request(em)
    assert req is not None
    assert req["_terminal_accounting"]["P_leads_board_W"] == 0.0


@pytest.mark.parametrize("block", [
    {"board_mohm": float("nan")},
    {"board_mohm": 1.0, "lead_temp_c": float("nan")},
    {"lead_length_mm": 100.0, "lead_area_mm2": 1e-320},
])
def test_configured_nonfinite_terminal_values_are_http_422(monkeypatch, block):
    from motor_ai_sim import run_target

    monkeypatch.setattr(run_target, "job_machine", lambda: {"die": "d", "config": "c"})
    monkeypatch.setattr(family, "_check_name", lambda value, kind: value)
    monkeypatch.setattr(family, "_cfg_file", lambda die, cfg: (die, cfg))
    monkeypatch.setattr(family, "_load_yaml", lambda *a: {"terminals": block})
    with pytest.raises(HTTPException) as exc:
        coupled._controller_terminals({})
    assert exc.value.status_code == 422


def test_terminal_source_uses_job_target_and_request_override(monkeypatch):
    from motor_ai_sim import run_target

    loaded = {"die": "active", "config": "active_cfg"}
    frozen = {"die": "job", "config": "job_cfg"}
    monkeypatch.setattr(run_target, "job_machine", lambda: frozen)
    monkeypatch.setattr(run_target, "active", lambda: loaded)
    monkeypatch.setattr(run_target, "from_call", lambda call: {})
    monkeypatch.setattr(family, "_check_name", lambda value, kind: value)
    monkeypatch.setattr(family, "_cfg_file", lambda die, cfg: (die, cfg))
    monkeypatch.setattr(family, "_load_yaml", lambda path, kind: {
        "terminals": {"board_mohm": 3.0 if path[0] == "job" else 9.0}})
    block, source = coupled._controller_terminals({})
    assert source == "run_target_configuration"
    assert block == {"board_mohm": 3.0}
    request_block, request_source = coupled._controller_terminals(
        {"terminals": {"board_mohm": 5.0}})
    assert request_source == "request"
    assert request_block == {"board_mohm": 5.0}


def test_empty_frozen_job_target_does_not_borrow_active_machine(monkeypatch):
    from motor_ai_sim import run_target

    monkeypatch.setattr(run_target, "job_machine", lambda: {})
    monkeypatch.setattr(run_target, "active", lambda: {
        "die": "active", "config": "active_cfg"})
    monkeypatch.setattr(family, "_load_yaml", lambda *a: pytest.fail(
        "an empty registered target must not borrow the active machine"))
    block, source = coupled._controller_terminals({})
    assert block is None
    assert source == "not_stated"


def test_explicit_invalid_terminals_are_rejected(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        coupled._controller_terminals({"terminals": {"lead_length_mm": 10.0}})
    assert exc.value.status_code == 422


def test_terminal_configuration_changes_build_signature():
    die = {"geometry": {"stack_mm": 20}}
    base = {"winding": {"n_parallel": 1}}
    with_board = {"winding": {"n_parallel": 1},
                  "terminals": {"board_mohm": 2.0}}
    with_changed_board = {"winding": {"n_parallel": 1},
                          "terminals": {"board_mohm": 3.0}}
    assert family._build_sig_of(die, base, {}) == family._build_sig_of(
        die, base, {})
    assert family._build_sig_of(die, with_board, {}) != family._build_sig_of(
        die, with_changed_board, {})


@pytest.mark.parametrize("mode, expected_wall", [
    ("motor", 900.0 / 1050.0),
    ("generator", 850.0 / 1000.0),
])
def test_successful_controller_solve_persists_terminal_basis(
        monkeypatch, mode, expected_wall):
    loop = _loop(monkeypatch, mode=mode,
                 terminals={"board_mohm": 100.0})
    loop.card = SimpleNamespace(is_igbt=False)
    loop.passes = []
    loop.drop = SimpleNamespace(
        r_ds_on_ohm=0.01, v_sd_v0_V=0.0, v_sd_rd_ohm=0.0,
        dead_time_s=1e-6, v_on0_V=0.0, r_ds_on_mohm_device=10.0,
        device="synthetic", devices_parallel=1, as_dict=lambda: {})
    def solve_stub(req):
        p_ac = req["p_ac_W"]
        gen = req["power_direction"] == "generator"
        eta_inv = (p_ac - 20.0) / p_ac if gen else p_ac / (p_ac + 20.0)
        eta_shaft = req["efficiency_shaft"]
        return {
            "thermal": {"t_j_max_c": 120.0},
            "point": {"i_leg_rms_3ph_A": 10.0},
            "losses": {"total_W": 20.0},
            "efficiency": {
                "inverter": eta_inv,
                "shaft": eta_shaft,
                "wall_to_shaft": (None if eta_shaft is None
                                   else eta_inv * eta_shaft),
            },
        }
    monkeypatch.setattr("motor_ai_sim.inverter.losses.solve_controller", solve_stub)
    monkeypatch.setattr("motor_ai_sim.inverter.coupling.fit_device_drop",
                        lambda *a, **kw: loop.drop)
    out = loop.step(_em(mode), it=1)
    assert out == 0.0
    assert loop.solve["terminal_accounting"]["P_leads_board_W"] == 30.0
    assert loop.solve["efficiency"]["basis"] == "bridge_ac_external_terminals_v1"
    assert loop.solve["efficiency"]["wall_to_shaft"] == pytest.approx(expected_wall)
    state = loop.state()
    first_solve = loop.solve
    loop.terminals_block = {"board_mohm": 200.0}
    loop.step(_em(mode), it=2)
    assert loop.solve["terminal_accounting"]["P_leads_board_W"] == 60.0
    loop.solve = {}
    loop.restore(state)
    assert loop.solve is first_solve
    expected_bridge = 870.0 if mode == "generator" else 1030.0
    assert loop.solve["terminal_accounting"]["P_bridge_ac_W"] == pytest.approx(expected_bridge)
    record = loop.record(_em(mode))
    assert record["terminal_accounting"]["P_leads_board_W"] == 30.0


def test_incomplete_bearings_keep_system_efficiency_unknown(monkeypatch):
    loop = _loop(monkeypatch, terminals={"board_mohm": 100.0})
    loop.card = SimpleNamespace(is_igbt=False)
    loop.passes = []
    loop.drop = SimpleNamespace(
        r_ds_on_ohm=0.01, v_sd_v0_V=0.0, v_sd_rd_ohm=0.0,
        dead_time_s=1e-6, v_on0_V=0.0, r_ds_on_mohm_device=10.0,
        device="synthetic", devices_parallel=1, as_dict=lambda: {})
    monkeypatch.setattr("motor_ai_sim.inverter.losses.solve_controller",
                        lambda req: {"thermal": {"t_j_max_c": 120.0},
                                     "point": {"i_leg_rms_3ph_A": 10.0},
                                     "losses": {"total_W": 20.0},
                                     "efficiency": {"inverter": 0.98,
                                                     "wall_to_shaft": None}})
    monkeypatch.setattr("motor_ai_sim.inverter.coupling.fit_device_drop",
                        lambda *a, **kw: loop.drop)
    loop.step(_em(complete=False), it=1)
    assert loop.solve["efficiency"]["wall_to_shaft"] is None
    assert "bearing loss is unknown" in loop.solve["efficiency"]["note"]
