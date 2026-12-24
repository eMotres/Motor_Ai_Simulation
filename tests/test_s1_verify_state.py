"""WHAT EACH PASS OF THE S1 CHECK IS SOLVED AT (review 2026-12-24).

``_s1_verify`` makes the S1 machine the record, so every one of its passes must
be solved at temperatures its own thermal map gives.  The maps here carry the
keys a real one does: a part has ``avg`` and ``max``, never ``mean``.
"""
from __future__ import annotations

import math

import pytest

from motor_ai_sim import demag_limit as dml
from motor_ai_sim import mech_losses as ml
from motor_ai_sim.routes import coupled as cp

AMB = 30.0


def _winding(i: float) -> float:
    """The coils' mean of the fake machine: 180 °C at 60 A."""
    return AMB + 150.0 * (i / 60.0) ** 2


def _magnet(i: float) -> float:
    return AMB + 100.0 * (i / 60.0) ** 2


def _solver(monkeypatch, *, loss=lambda i: 0.1, winding=_winding,
            magnet=_magnet, seat=None):
    """Fake EM and thermal solves; ``seen`` = what each was handed."""
    seen = {"em": [], "th": []}

    def _em(b, *, coil_temp_c, magnet_temp_c, **_k):
        i = float(b["I_phase_rms"])
        seen["em"].append({"I": i, "coil": coil_temp_c, "magnet": magnet_temp_c,
                           "bearing": ml.BEARING_TEMP_C.get()})
        return {"summary": {"I_phase_rms_A": i, "T_em_avg_Nm": 2.0,
                            "demag": {"loss_pct": loss(i)}},
                "I_phase_rms_solved_A": i}

    def _th(b, cooling, **k):
        i = float(b["I_phase_rms"])
        seen["th"].append({"I": i, "bearing": k.get("bearing_temp_c")})
        w, m = winding(i), magnet(i)
        comp = {"winding": {"avg": w, "max": w + 12.0},
                "magnet": {"avg": m, "max": m + 3.0}}
        if seat is not None:
            comp["shaft"] = {"avg": seat(i), "max": seat(i)}
        return {"components": comp}

    monkeypatch.setattr(cp, "_em_run", _em)
    monkeypatch.setattr(cp, "_thermal_solve", _th)
    return seen


def _verify(**kw):
    args = dict(cooling={"ambient_temp": AMB}, rpm=3000.0, inverter=None,
                i_estimate=60.0, coil_temp_c_guess=180.0,
                magnet_temp_c_guess=round(_magnet(60.0) + 3.0, 1),
                limiting_part="winding", limit_c=180.0, winding_mean=True)
    args.update(kw)
    return cp._s1_verify({"I_phase_rms": args["i_estimate"]}, **args)


def test_the_coils_follow_the_current_the_br_loss_brings_down(monkeypatch):
    """The Br loss limits, so the coils end far under their rated 180 °C: the
    reported pass must be solved near its own map's mean, not at the limit."""
    def law(i):
        return 4.9 * math.exp(0.35 * (i - 60.0))
    seen = _solver(monkeypatch, loss=law)
    out = _verify()
    assert out["limiting_part"] == dml.PART and out["verified"] is True
    assert seen["em"][0]["coil"] == 180.0
    i = out["I_cont_A_rms"]
    assert i < 58.5
    assert out["coil_temp_c"] == pytest.approx(_winding(i), abs=2.0)


# ------------------------------------------------------------- the bearing seat

def test_both_halves_of_a_pass_are_billed_at_one_bearing_seat(monkeypatch):
    """The friction the EM summary bills and the friction heat the map carries
    belong to one seat: the loop's on the first pass, the last map's after it."""
    seen = _solver(monkeypatch, seat=lambda i: 95.0 + i,
                   winding=lambda i: 1.10 * _winding(i))    # one correction
    out = _verify(bearing_temp_c=121.0)
    assert out["verified"] is True and len(seen["em"]) >= 2
    given = [r["bearing"] for r in seen["em"]]
    assert given == [r["bearing"] for r in seen["th"]]
    assert given[0] == 121.0
    assert given[1] == pytest.approx(95.0 + 60.0)
    assert ml.BEARING_TEMP_C.get() is None


def test_a_refused_pass_leaves_no_bearing_seat_behind(monkeypatch):
    from fastapi import HTTPException
    _solver(monkeypatch, seat=lambda i: 90.0)

    def _refused(*_a, **_k):
        assert ml.BEARING_TEMP_C.get() == 121.0
        raise HTTPException(status_code=422, detail="no")
    monkeypatch.setattr(cp, "_em_run", _refused)
    with pytest.raises(HTTPException):
        _verify(bearing_temp_c=121.0)
    assert ml.BEARING_TEMP_C.get() is None
