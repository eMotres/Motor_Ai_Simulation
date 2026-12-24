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


# ------------------------------------------------------------ every judged part

_CARDS = {"winding": 180.0, "magnet": 120.0}


def test_a_current_that_overheats_another_part_is_no_s1_current(monkeypatch):
    """The network named the coils; at that current the real map has the coils
    AT their limit and the magnets 13 K over their card."""
    _solver(monkeypatch)
    out = _verify(limits=_CARDS)
    assert out["verified"] is True
    assert out["limiting_part"] == "magnet" and out["limit_c"] == 120.0
    assert 119.0 <= out["readings_c"]["magnet"] <= 120.0
    assert out["readings_c"]["winding"] < 175.0
    assert -1.0 <= out["miss_K"] <= 0.0


def test_the_named_part_stands_when_no_other_is_over(monkeypatch):
    seen = _solver(monkeypatch)
    out = _verify(limits={"winding": 180.0, "magnet": 150.0})
    assert out["verified"] is True and out["limiting_part"] == "winding"
    assert out["passes"] == 1 and len(seen["em"]) == 1


def test_a_part_that_no_current_cools_leaves_s1_unverified(monkeypatch):
    _solver(monkeypatch, magnet=lambda i: 130.0)       # 133 at any current
    out = _verify(limits=_CARDS)
    assert out["verified"] is False and out["limiting_part"] == "magnet"
    assert out["miss_K"] == pytest.approx(13.0)


# --------------------------------------------------------- a pass against itself

def test_a_pass_solved_on_other_magnets_is_solved_again(monkeypatch):
    """The network put the magnets at 118 °C, the pass's own map at 133 °C:
    the record must not carry a machine solved 15 K beside its own map."""
    seen = _solver(monkeypatch)
    out = _verify(magnet_temp_c_guess=118.0)
    assert out["verified"] is True and out["settled"] is True
    assert [r["I"] for r in seen["em"]] == [60.0, 60.0]
    assert out["magnet_temp_c"] == pytest.approx(133.0)
    assert out["coil_temp_c"] == 180.0                 # the rated coils stay
    assert max(out["residual_K"].values()) <= cp.DEFAULT_TOL_K


def test_what_is_left_after_the_last_pass_is_said(monkeypatch):
    _solver(monkeypatch)
    out = _verify(magnet_temp_c_guess=118.0, max_passes=1)
    assert out["verified"] is True and out["settled"] is False
    assert out["residual_K"]["magnet"] == pytest.approx(15.0)


def test_the_settling_pass_is_not_taken_from_the_search(monkeypatch):
    """Magnets that heat the coils: at the map's own magnet temperature the
    first current is over the limit, and the search still has its passes."""
    seen = {"n": 0}

    def _em(b, *, coil_temp_c, magnet_temp_c, **_k):
        seen["n"] += 1
        return {"summary": {"I_phase_rms_A": float(b["I_phase_rms"])},
                "_m": float(magnet_temp_c)}
    _solver(monkeypatch)
    monkeypatch.setattr(cp, "_em_run", _em)

    def _th(b, cooling, *, magnet_temp_c, **_k):
        i = float(b["I_phase_rms"])
        w = _winding(i) + 0.2 * (float(magnet_temp_c) - 118.0)
        m = _magnet(i)
        return {"components": {"winding": {"avg": w, "max": w + 12.0},
                               "magnet": {"avg": m, "max": m + 3.0}}}
    monkeypatch.setattr(cp, "_thermal_solve", _th)
    out = _verify(magnet_temp_c_guess=118.0)
    assert out["verified"] is True and out["settled"] is True
    assert -1.0 <= out["miss_K"] <= 0.0
    assert out["I_cont_A_rms"] < 60.0


def test_a_temperature_follows_the_current_through_the_solved_maps():
    one = [(50.0, 110.0)]
    assert cp._temp_at_current(one, 50.0, 30.0) == 110.0
    assert cp._temp_at_current(one, 25.0, 30.0) == pytest.approx(50.0)
    # half of the rise is there without current: two maps know it
    two = [(50.0, 110.0), (40.0, 95.6)]
    assert cp._temp_at_current(two, 30.0, 30.0) == pytest.approx(84.4)


# -------------------------------------------------------- a voltage-fed S1 pass

def _voltage_machine(monkeypatch, *, k_line=1.0, summary=None):
    """V1 = 300 V + 2 V per winding ampere: mostly back-EMF, as a real machine.
    Its map follows the current it DREW; ``k_line`` = terminal over winding."""
    seen = {"target": [], "drawn": []}

    def _em(b, *, coil_temp_c, magnet_temp_c, inverter=None, **_k):
        i = (float(inverter["v_phase_peak_V"]) - 300.0) / 2.0
        seen["target"].append(float(inverter["target_I_phase_rms_A"]))
        seen["drawn"].append(i)
        return {"summary": {"I_phase_rms_A": float(b["I_phase_rms"]),
                            **(summary or {})},
                "I_phase_rms_solved_A": i}

    def _map(b, em, inv, **_k):
        return {"i": em["I_phase_rms_solved_A"] * k_line}, {"kind": "pwm_run"}

    def _th(b, cooling, *, em_map, **_k):
        w, m = _winding(em_map["i"]), _magnet(em_map["i"])
        return {"components": {"winding": {"avg": w, "max": w + 12.0},
                               "magnet": {"avg": m, "max": m + 3.0}}}
    monkeypatch.setattr(cp, "_em_run", _em)
    monkeypatch.setattr(cp, "_pwm_loss_map", _map)
    monkeypatch.setattr(cp, "_thermal_solve", _th)
    return seen


def _fed(i_wind):
    """The loop's inverter, settled on ``i_wind``."""
    v = 300.0 + 2.0 * i_wind
    return {"v_phase_peak_V": v, "v_phase_peak_seed_V": v, "i_tol_pct": 1.0,
            "target_I_phase_rms_A": i_wind, "n_steps_per_period": 96,
            "v_dc_V": 800.0, "f_carrier_hz": 20000.0}


@pytest.mark.parametrize("conn, k_line", [("star", 1.0),
                                          ("delta", math.sqrt(3.0))])
def test_a_voltage_fed_pass_is_judged_at_the_current_it_drew(
        monkeypatch, conn, k_line):
    """The setpoint is 80 A at the terminals, S1 60 A: the answer is a current
    the machine really drew, in terminal amperes, with the coils at 180 °C."""
    seen = _voltage_machine(monkeypatch, k_line=k_line)
    out = cp._s1_verify({"I_phase_rms": 80.0, "star_delta": conn},
                        cooling={"ambient_temp": AMB}, rpm=3000.0,
                        inverter=_fed(80.0 / k_line), i_estimate=60.0,
                        coil_temp_c_guess=180.0, magnet_temp_c_guess=133.0,
                        limiting_part="winding", limit_c=180.0,
                        winding_mean=True)
    assert out["verified"] is True and -1.0 <= out["miss_K"] <= 0.0
    assert out["I_cont_A_rms"] == pytest.approx(seen["drawn"][-1] * k_line,
                                                abs=1e-3)
    assert out["I_cont_A_rms"] == pytest.approx(60.0, abs=0.3)
    assert seen["target"][0] == pytest.approx(60.0 / k_line)
    assert out["inverter"]["v_phase_peak_V"] == pytest.approx(
        300.0 + 2.0 * seen["drawn"][-1])


def test_a_voltage_fed_pass_that_did_not_settle_is_refused(monkeypatch):
    from fastapi import HTTPException
    _voltage_machine(monkeypatch, summary={
        "pwm_dc_unconverged": True, "pwm_dc_residual_A": 40.0})
    with pytest.raises(HTTPException) as e:
        _verify(inverter=_fed(60.0))
    assert e.value.detail["error_code"] == "pwm_dc_unconverged"
