"""A zero-current (no-load) solve reports efficiency 0.0: there is no output power, so efficiency is
undefined.  The non-physical gate must not reject it - every Sweep "Cogging pp" solve was rejected on
exactly that (2026-12-08).  A loaded point with efficiency 0.0 is still rejected."""

import json

from motor_ai_sim.routes import optimization as opt

RES = {"T_em_Nm": 0.01, "mass_total_kg": 24.5, "efficiency": 0.0, "torque_per_mass_Nm_kg": 0.0004,
       "T_ripple_pct": 5000.0, "T_ripple_pp_Nm": 1.23, "P_loss_total_W": 900.0}


def _run(monkeypatch, current_a, ripple_pct_gate):
    class FakeProcess:
        pid = 987655
        returncode = 0

        def __init__(self, argv, **kwargs):
            pass

        def communicate(self, input=None, timeout=None):
            return "@@RESULT@@" + json.dumps({"ok": True, "res": RES}), ""

    import subprocess
    monkeypatch.setattr(subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(opt, "_eval_env_for", lambda threads: {})
    monkeypatch.setattr(opt, "_record_eval_seconds", lambda *a, **kw: None)
    monkeypatch.setattr(opt, "measured_eval_seconds", lambda *a, **kw: {"s_per_eval": 0.0})
    monkeypatch.setattr(opt, "_scan_worker_count", lambda: 1)
    return opt._subprocess_eval({}, current_a, 12, 20.0, _log=False, ripple_pct_gate=ripple_pct_gate)


def test_no_load_solve_with_zero_efficiency_is_kept(monkeypatch):
    out = _run(monkeypatch, 0.0, ripple_pct_gate=False)
    assert out.get("ok") is True, out
    assert out["res"]["T_ripple_pp_Nm"] == 1.23


def test_loaded_point_with_zero_efficiency_is_still_rejected(monkeypatch):
    out = _run(monkeypatch, 100.0, ripple_pct_gate=False)
    assert out.get("ok") is False and "efficiency" in out["error"]
