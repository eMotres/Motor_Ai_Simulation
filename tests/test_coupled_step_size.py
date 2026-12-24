"""How the coupled loop steps from pass to pass (review 2026-12-24).

With the gain g of one pass a full step leaves |g| of the error and a half step |1 + g| / 2: halving pays only when the
correction swings back by more than a third. The loop halved every step as soon as one of the two temperatures changed the
direction at all, which the magnets do whenever their start guess was too warm."""
from __future__ import annotations

import pytest

from tests.test_coupled import client, sandbox  # noqa: F401 (fixtures)
from tests.test_coupled_history import LOOP_BODY


def _machine(monkeypatch, *, coil, gain, magnet=90.0, follow=0.0):
    """A machine whose winding settles at ``coil`` with that gain, the magnets at ``magnet`` following the winding."""
    from motor_ai_sim.routes import coupled as cp
    seen = []

    def _em(body, *, coil_temp_c, magnet_temp_c, **_k):
        seen.append((float(coil_temp_c), float(magnet_temp_c)))
        return {"summary": {"P_loss_total_W": 90.0, "T_em_avg_Nm": 0.66, "rpm": 13000.0, "coil_temp_C": float(coil_temp_c)},
                "geo_fingerprint": "fake-fp", "computed_at": "2026-12-24T00:00:00+00:00"}

    def _th(body, cooling, *, coil_temp_c, magnet_temp_c, rpm, **_k):
        d = float(coil_temp_c) - coil
        w, m = coil + gain * d, magnet + follow * d
        return {"ok": True, "components": {"winding": {"avg": w, "max": w + 4.0}, "magnet": {"avg": m, "max": m + 0.5}}}

    monkeypatch.setattr(cp, "_em_run", _em)
    monkeypatch.setattr(cp, "_thermal_solve", _th)
    monkeypatch.setattr(cp, "_attach_coupling", lambda em, block: False)
    return seen


def _run(client, amps):
    body = {**LOOP_BODY, "I_phase_rms": amps, "coil_temp_c": 120.0, "magnet_temp_c": 90.0, "max_iter": 6, "tol_k": 2.0}
    r = client.post("/api/coupled/run", json=body)
    assert r.status_code == 200, r.text[:600]
    return r.json()["coupling"]


def test_the_magnets_start_guess_does_not_slow_the_winding(client, sandbox, monkeypatch):  # noqa: F811
    """The 40 mm motor of the catalogue, as its six passes were recorded: winding 160.3 with a gain of 0.296."""
    seen = _machine(monkeypatch, coil=160.3, gain=0.296, magnet=79.2, follow=0.11)
    c = _run(client, 22.01)
    assert c["converged"] is True
    assert [p[0] for p in seen] == [120.0, 148.4, 156.8, 159.3]         # six passes before, the last one at 158.1
    assert c["damping_final"] == 1.0
    assert abs(c["coil_temp_c"] - 160.3) < 1.1


def test_a_strong_swing_still_halves_the_step(client, sandbox, monkeypatch):  # noqa: F811
    seen = _machine(monkeypatch, coil=150.0, gain=-0.6)
    c = _run(client, 22.02)
    assert c["converged"] is True and c["damping_final"] == 0.5
    assert [p[0] for p in seen][:3] == [120.0, 168.0, 153.6]
    assert abs(c["coil_temp_c"] - 150.0) < 2.0


def test_a_growing_correction_halves_the_step(client, sandbox, monkeypatch):  # noqa: F811
    _machine(monkeypatch, coil=100.0, gain=1.3)                         # moves away from 100 for ever
    c = _run(client, 22.03)
    assert c["converged"] is False and c["damping_final"] == 0.5


def test_a_loop_out_of_passes_says_how_far_it_still_is(client, sandbox, monkeypatch):  # noqa: F811
    """The residual, 4.7 K, was offered as the uncertainty of a winding that has 47 K still to go."""
    from motor_ai_sim.report import coupled_warning_words
    _machine(monkeypatch, coil=200.0, gain=0.9)
    c = _run(client, 22.04)
    assert c["converged"] is False and c["residual_coil_K"] == pytest.approx(4.7, abs=0.1)
    assert c["warning"].startswith("stopped after 6 electromagnetic run(s) without settling inside 2 K")
    assert "the winding +47 K" in c["warning"] and c["warning"].endswith(" — raise max_iter")
    assert "+47 K" in coupled_warning_words(c) and "max_iter" not in coupled_warning_words(c)


def test_the_way_left_follows_the_step_that_was_taken():
    from motor_ai_sim.routes.coupled import _still_to_go
    row = dict(T_magnet_in=None, T_magnet_out=None)
    full = [dict(row, T_coil_in=120.0, T_coil_out=132.0, damping_used=1.0), dict(row, T_coil_in=132.0, T_coil_out=139.2)]
    half = [dict(row, T_coil_in=120.0, T_coil_out=132.0, damping_used=0.5), dict(row, T_coil_in=126.0, T_coil_out=135.6)]
    assert _still_to_go(full).endswith("the winding +18 K") and _still_to_go(half).endswith("the winding +24 K")    # both to 150
    assert _still_to_go(full[:1]) == "" and _still_to_go(None) == ""
    away = [dict(row, T_coil_in=120.0, T_coil_out=126.0), dict(row, T_coil_in=126.0, T_coil_out=134.0)]
    assert "do not get smaller" in _still_to_go(away)
    assert _still_to_go(full + [dict(row, phase="limit", T_coil_in=200.0, T_coil_out=None)]) == _still_to_go(full)


@pytest.mark.parametrize("gain", [-1 / 3 + 0.01, -1 / 3 - 0.01, -0.8, 0.3])
def test_the_bound_is_where_a_half_step_becomes_the_better_one(gain):
    from motor_ai_sim.routes import coupled as cp
    full, half = abs(gain), abs(1.0 + gain) / 2.0
    halves = gain < 0.0 and abs(gain) > cp.SWING_BACK_OK
    assert halves == (half < full)
