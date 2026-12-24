"""A pass whose bridge left too much direct current in the phases is never the answer of a coupled run (review 2026-12-24).

The loop refused such a later pass in words, but printed its torque, losses and temperatures; the pass at the limit was not
judged at all."""
from __future__ import annotations

import pytest

from tests.test_coupled_limited_state import _fake, _run, _ttl_block, client  # noqa: F401 (fixtures)
from tests.test_coupled_pwm import BODY, _fake_em, loop  # noqa: F401 (fixtures)

BRIDGE = {"f_carrier_hz": 24000.0, "v_phase_peak_V": 300.0, "v_dc_V": 750.0, "carriers_per_period": 40, "n_steps_per_period": 400,
          "target_I_phase_rms_A": 20.0, "i_tol_pct": 1.0, "v_phase_peak_max_V": 400.0, "v_phase_peak_max_uncompensated_V": 420.0,
          "schedule": "mixed", "v_delta_deg": 0.0, "modulation_index": 0.8, "waveform": "svpwm", "f_elec_hz": 100.0,
          "record_as": "", "sources": {}}


def test_a_later_pass_refused_for_its_dc_leaves_no_number_in_the_record(loop, monkeypatch):  # noqa: F811
    import motor_ai_sim.routes.simulation as sim
    cp, _seen = loop
    solved = []

    def _em(**kw):
        solved.append(kw["coil_temp_c"])
        d = _fake_em(dc_unconverged=len(solved) > 1)
        if len(solved) > 1:
            d["summary"].update(pwm_dc_residual_A=-175.0, T_em_avg_Nm=999.0, P_loss_total_W=55555.0)
        return d

    monkeypatch.setattr(sim, "get_fem_transient", _em)
    out = cp.run({**BODY, "drive": "pwm", "max_iter": 3, "inverter": {"target_I_phase_rms_A": 444.83}})
    c = out["coupling"]
    assert len(solved) == 2 and solved[1] != solved[0]
    assert c["warning_code"] == "last_pass_dc_unconverged"
    assert c["em"]["T_em_avg_Nm"] == 235.1 and c["em"]["P_loss_total_W"] == 9886.0
    assert c["coil_temp_c"] == pytest.approx(134.7)                     # the settled pass, not the refused one
    assert out["transient"]["summary"]["T_em_avg_Nm"] == 235.1


def _bridge(monkeypatch, verdict_at_200):
    from motor_ai_sim.routes import coupled as cp
    monkeypatch.setattr(cp, "_inverter_settings", lambda body, *, rpm: {**BRIDGE, "sources": {}})
    monkeypatch.setattr(cp, "_pwm_loss_map", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(cp, "_regulate_v1", lambda inv, i, pts: None)
    monkeypatch.setattr(cp, "_pwm_dc_verdict", lambda inv, s: (verdict_at_200 if s.get("coil_temp_C") == 200.0
                                                               else (True, True, 0.0, 1.0, "")))


def test_the_pass_at_the_limit_is_judged_on_its_dc(client, monkeypatch):  # noqa: F811
    seen = _fake(monkeypatch, ttl=_ttl_block())
    _bridge(monkeypatch, (False, False, -45.0, 2.0, "45 A of DC"))
    c = _run(client, solve_to="limits", drive="pwm")
    assert seen["coil_in"] == [120.0, 200.0]                            # it was solved …
    assert c.get("mode") != "limited" and not c.get("limited")          # … and is not the record
    assert c["coil_temp_c"] == 120.0
    assert c["warning_code"] == "limited_pass_refused" and "-45.0 A" in c["warning"]


def test_a_small_dc_at_the_limit_keeps_the_pass_and_marks_its_ripple(client, monkeypatch):  # noqa: F811
    _fake(monkeypatch, ttl=_ttl_block())
    _bridge(monkeypatch, (True, False, 0.7, 2.0, "0.7 A of DC: the ripple is not quotable"))
    c = _run(client, solve_to="limits", drive="pwm")
    assert c["mode"] == "limited" and c["coil_temp_c"] == 200.0
    assert c["dc_notes"] == ["0.7 A of DC: the ripple is not quotable"]
