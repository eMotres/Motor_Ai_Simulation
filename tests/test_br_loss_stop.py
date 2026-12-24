"""THE MAGNET'S Br LOSS AS A LIMIT (owner 2026-12-23): not more than 2 % by
volume, at a peak as well.

What can go wrong and is pinned here:

  (a) a point INSIDE the limit costs nothing and reads as before;
  (b) "to the limit" and S1 stop at the first of three — winding, magnet card,
      Br loss — and the S1 search accepts no current past the loss limit;
  (c) the limit temperature is found with at most `TEMP_MAX_PROBES` passes;
  (d) a solve starts from an UNDAMAGED magnet, `fresh` too, and says so;
  (e) a Br map is offered as a start only from a run whose result was accepted;
  (f) a magnet that is weakest COLD (ferrite) is judged at the coldest start the
      request names, and without one the record says it was not judged.

The solver is faked; its loss law is the measured shape (1.1 % at 169 °C,
4.5 % at 180 °C).
"""
from __future__ import annotations

import math

import pytest

from motor_ai_sim import demag_limit as dml
from motor_ai_sim import duty_class, duty_results
from tests.test_coupled_limited_state import (  # noqa: F401  (client fixture)
    LOOP_BODY, _run, _ttl_block, _ttl_block_magnet_limits, client)

_K = math.log(4.5 / 1.1) / 11.0
T_AT_LIMIT = 169.0 + math.log(2.0 / 1.1) / _K


def loss_at(t: float) -> float:
    return 1.1 * math.exp(_K * (t - 169.0))


# ---------------------------------------------------------------- arithmetic

def test_the_threshold_is_the_owners_two_percent():
    assert dml.BR_LOSS_LIMIT_PCT == 2.0
    assert not dml.over(2.0) and dml.over(2.001) and not dml.over(None)


def test_a_run_that_judged_no_demag_has_no_verdict():
    assert dml.verdict({}) is None
    assert dml.verdict({"demag": {"loss_pct": None}}) is None
    v = dml.verdict({"demag": {"loss_pct": 4.498}, "demag_start": "stored"})
    assert v == {"loss_pct": 4.498, "limit_pct": 2.0, "over": True,
                 "start": "stored"}


def test_the_limit_temperature_is_found_in_two_probes():
    trials = [(180.0, loss_at(180.0))]
    for _ in range(dml.TEMP_MAX_PROBES):
        t = dml.next_temperature(trials, floor_c=25.0)
        if t is None:
            break
        trials.append((t, loss_at(t)))
    t, _ = dml.limit_temperature(trials, floor_c=25.0)
    assert t <= T_AT_LIMIT and t == pytest.approx(T_AT_LIMIT, abs=1.5)


def test_a_loss_already_there_at_the_start_state_is_a_limit_at_the_start():
    trials = [(180.0, 9.0), (41.0, 5.0)]
    assert dml.next_temperature(trials, floor_c=41.0) is None
    assert dml.limit_temperature(trials, floor_c=41.0) == (41.0, True)


def test_the_next_current_stays_between_two_solved_points():
    i = dml.next_current([(60.0, 4.5), (50.0, 0.4)], magnet_rise_k=130.0)
    assert 50.0 < i < 60.0
    assert dml.next_current([(60.0, 4.5)], magnet_rise_k=130.0) < 60.0


# ---------------------------------------------------------- the coupled loop

def _fake(monkeypatch, *, law, block, stamp=None):
    from motor_ai_sim.routes import coupled as cp
    from motor_ai_sim.routes.simulation import _BACKGROUND_RUN
    seen = {"em": [], "br_limit": []}

    def _em(body, *, coil_temp_c, magnet_temp_c, **_k):
        t = 90.0 if magnet_temp_c is None else float(magnet_temp_c)
        seen["em"].append((round(float(coil_temp_c), 1), round(t, 1),
                           bool(_BACKGROUND_RUN.get())))
        return {"summary": {"P_loss_total_W": 700.0, "T_em_avg_Nm": 5.0,
                            "rpm": 1000.0, "coil_temp_C": float(coil_temp_c),
                            "demag": {"loss_pct": law(t)},
                            "demag_start": "undamaged",
                            **({"magnet_temp_used_c": t, **stamp}
                               if stamp else {})},
                "I_phase_rms_solved_A": 20.0}

    def _th(body, cooling, **_k):
        return {"ok": True,
                "components": {"winding": {"avg": 400.0, "max": 430.0},
                               "magnet": {"avg": 93.0, "max": 95.0}}}

    def _ttl(body, cooling, em_summary, field, *, br_limit=None, **_k):
        seen["br_limit"].append(br_limit)
        if not br_limit:
            return dict(block)
        t = float(br_limit["temperature_c"])
        cold = block["starts"]["cold"]
        state = {**cold["state_at_limit_c"], "magnet": t - 1.2}
        row = {"part": dml.PART, "node": "magnet", "limit_c": t,
               "quantity": "the magnet's Br loss", "offset_K": 1.2,
               "reaches": True, "time_to_limit_s": 30.0, "state_c": state}
        return {**block, "time_to_limit_s": 30.0, "limiting_part": dml.PART,
                "limits_c": {**block["limits_c"], dml.PART: t},
                "parts": [*block["parts"], row],
                "starts": {"cold": {**cold, "time_to_limit_s": 30.0,
                                    "limiting_part": dml.PART,
                                    "state_at_limit_c": state}}}

    monkeypatch.setattr(cp, "_em_run", _em)
    monkeypatch.setattr(cp, "_thermal_solve", _th)
    monkeypatch.setattr(cp, "_ttl_step", _ttl)
    monkeypatch.setattr(cp, "_attach_coupling", lambda em, block: False)
    monkeypatch.setattr(cp, "_remember_last", lambda out, **k: None)
    return seen


def test_a_limited_point_inside_the_loss_limit_is_solved_as_before(
        client, monkeypatch):
    seen = _fake(monkeypatch, law=lambda t: 0.02, block=_ttl_block())
    c = _run(client, solve_to="limits")
    assert [x[:2] for x in seen["em"]] == [(120.0, 90.0), (200.0, 48.2)]
    assert not any(seen["br_limit"])
    assert c["limited"]["part"] == "winding"
    assert c["br_loss"] == {"loss_pct": 0.02, "limit_pct": 2.0, "over": False,
                            "start": "undamaged"}


def test_the_peak_stops_at_the_br_loss_before_the_magnet_card(
        client, monkeypatch):
    seen = _fake(monkeypatch, law=loss_at, block=_ttl_block_magnet_limits())
    c = _run(client, solve_to="limits")
    assert c["mode"] == "limited"
    assert c["limited"]["part"] == dml.PART
    assert c["limited"]["t_cold_s"] == 30.0
    b = c["br_loss"]
    assert b["over"] is False and b["loss_pct"] <= 2.0
    assert b["loss_pct"] == pytest.approx(2.0, abs=0.35)
    assert c["magnet_temp_c"] == pytest.approx(T_AT_LIMIT, abs=2.0)
    assert b["search"]["points"]
    # the probes are background passes, the reported pass is not
    probes = [x for x in seen["em"] if x[2]]
    assert 1 <= len(probes) <= 2 * dml.TEMP_MAX_PROBES
    assert seen["em"][-1][2] is False
    assert len(seen["em"]) - 2 <= 4
    assert "Br" in c["limited"]["line"] and "2 %" in c["limited"]["line"]


def test_a_refused_pass_at_the_loss_limit_leaves_the_loops_current(
        client, monkeypatch):
    """The held torque needs less current with the colder magnets of the Br
    limit.  That pass is refused, so the record is the loop's own last pass —
    and the held current and its torque have to be that pass's too."""
    from fastapi import HTTPException
    from motor_ai_sim.routes import coupled as cp
    from motor_ai_sim.routes.simulation import _BACKGROUND_RUN
    from tests.test_coupled_hold_torque import _torque
    seen = _fake(monkeypatch, law=loss_at, block=_ttl_block_magnet_limits())
    refused = []

    def _em(body, *, coil_temp_c, magnet_temp_c, **_k):
        i, t = float(body["I_phase_rms"]), float(magnet_temp_c)
        if any(seen["br_limit"]) and not _BACKGROUND_RUN.get():
            refused.append(i)
            raise HTTPException(status_code=422, detail="no")
        return {"summary": {"P_loss_total_W": 700.0, "rpm": 1000.0,
                            "T_em_avg_Nm": _torque(i, t), "I_phase_rms_A": i,
                            "coil_temp_C": float(coil_temp_c),
                            "demag": {"loss_pct": loss_at(t)}}}
    monkeypatch.setattr(cp, "_em_run", _em)
    c = _run(client, solve_to="limits", torque_nm=8.0, max_iter=8)
    assert refused and "limited" not in c
    last = [r for r in c["history"] if not r.get("phase")][-1]
    assert abs(refused[-1] / last["I_phase_rms_A"] - 1.0) > 1e-3
    assert c["hold_torque"]["I_phase_rms_A"] == last["I_phase_rms_A"]
    assert c["hold_torque"]["torque_nm"] == pytest.approx(last["T_em_Nm"],
                                                          abs=1e-3)
    assert c["hold_torque"]["magnet_temp_c"] == last["T_magnet_in"]


def test_a_steady_run_only_marks_the_loss(client, monkeypatch):
    seen = _fake(monkeypatch, law=lambda t: 4.5, block=_ttl_block())
    c = _run(client)
    assert "limited" not in c and c["br_loss"]["over"] is True
    assert not any(x[2] for x in seen["em"])


# ------------------------------------------- a magnet that is weakest cold

_FERRITE = {"magnet_weakest_cold": True}


def _loss_grows_colder(t: float) -> float:
    return 0.1 if t > 0.0 else 3.2


def test_the_verdict_names_the_temperature_it_was_judged_at():
    v = dml.verdict({"demag": {"loss_pct": 1.0}, "magnet_temp_used_c": 118.4})
    assert v["magnet_temp_c"] == 118.4 and "cold_start" not in v


def test_only_a_card_that_grows_with_temperature_is_weakest_cold(monkeypatch):
    from types import SimpleNamespace
    from motor_ai_sim.routes import simulation as sim

    def _stamp(beta):
        card = SimpleNamespace(
            temperature_c=20.0, Br=0.4, h_knee=None, max_working_temp_c=None,
            beta_hcj_pct_per_k=beta)
        card.at_temperature = lambda t: card
        monkeypatch.setattr(sim, "_assigned_magnet_card",
                            lambda ov=None: ("card", card))
        return sim._magnet_temperature_stamp(60.0)
    assert _stamp(0.2)["magnet_weakest_cold"] is True
    assert "magnet_weakest_cold" not in _stamp(-0.5)
    assert "magnet_weakest_cold" not in _stamp(None)


def test_a_ferrite_without_a_start_temperature_is_not_judged_cold(
        client, monkeypatch):
    seen = _fake(monkeypatch, law=_loss_grows_colder, block=_ttl_block(),
                 stamp=_FERRITE)
    c = _run(client)
    assert c["br_loss"]["cold_start"] == {"judged": False}
    assert c["br_loss"]["over"] is False
    assert not any(x[2] for x in seen["em"])        # no pass was spent


def test_a_ferrite_fine_hot_is_over_from_the_cold_start(client, monkeypatch):
    seen = _fake(monkeypatch, law=_loss_grows_colder, block=_ttl_block(),
                 stamp=_FERRITE)
    c = _run(client, br_cold_start_c=-20)
    b = c["br_loss"]
    assert b["loss_pct"] == 0.1 and b["magnet_temp_c"] > 0.0
    assert b["cold_start"] == {"judged": True, "magnet_temp_c": -20.0,
                               "loss_pct": 3.2, "over": True,
                               "I_phase_rms_A": 20.0}
    assert b["over"] is True
    assert [x for x in seen["em"] if x[2]] == [(-20.0, -20.0, True)]
    assert duty_class._holds_its_current(
        {"br_loss": b, "time_to_limit": {"within_limits": True}}) is False


def test_the_start_temperature_changes_nothing_on_a_neodymium_magnet(
        client, monkeypatch):
    seen = _fake(monkeypatch, law=lambda t: 0.02, block=_ttl_block())
    c = _run(client, br_cold_start_c=-20)
    assert "cold_start" not in c["br_loss"]
    assert not any(x[2] for x in seen["em"])


def test_no_colder_temperature_is_searched_on_a_ferrite(client, monkeypatch):
    seen = _fake(monkeypatch, law=lambda t: 4.0,
                 block=_ttl_block_magnet_limits(), stamp=_FERRITE)
    c = _run(client, solve_to="limits")
    assert c["br_loss"]["over"] is True and "search" not in c["br_loss"]
    assert not any(x[2] for x in seen["em"])


def test_a_refused_cold_pass_is_said_not_guessed(monkeypatch):
    from fastapi import HTTPException
    from motor_ai_sim.routes import coupled as cp

    def _em(*_a, **_k):
        raise HTTPException(status_code=422, detail="no")
    monkeypatch.setattr(cp, "_em_run", _em)
    assert cp._br_cold_start_step({}, {"I_phase_rms_solved_A": 5.0}, -20.0) == {
        "judged": False, "magnet_temp_c": -20.0}


def test_the_cold_pass_starts_undamaged_whatever_the_request_names(monkeypatch):
    # what the transient itself is asked for; that such a start takes nothing
    # from the hot pass is solved in test_warm_seed (hot, then cold)
    from motor_ai_sim.routes import coupled as cp
    seen = []

    def _call(_fn, kw):
        seen.append(kw)
        return {"summary": {"demag": {"loss_pct": 3.0}}}
    monkeypatch.setattr(cp, "_em_call", _call)
    out = cp._br_cold_start_step(
        {**LOOP_BODY, "demag_start": "stored", "I_phase_rms": 7.0},
        {"I_phase_rms_solved_A": 5.0}, -20.0)
    assert out["loss_pct"] == 3.0
    (kw,) = seen
    assert kw["demag_start"] == "undamaged" and kw["drive"] == "current"
    assert kw["magnet_temp_c"] == kw["coil_temp_c"] == -20.0
    assert kw["I_phase_rms"] == 5.0
    assert kw["ledger"] is False and kw["restore"] is False


def test_a_start_temperature_that_is_no_number_is_refused():
    from fastapi import HTTPException
    from motor_ai_sim.routes import coupled as cp
    assert cp._br_cold_start_c({}) is None
    assert cp._br_cold_start_c({"br_cold_start_c": "-40"}) == -40.0
    with pytest.raises(HTTPException) as e:
        cp._br_cold_start_c({"br_cold_start_c": "cold"})
    assert e.value.status_code == 422


# ------------------------------------------------------------------- the S1

def _s1(monkeypatch, loss_of_i, *, t_wdg=lambda i: 179.0 * (i / 60.0) ** 2):
    from motor_ai_sim.routes import coupled as cp
    seen = []

    def _em(b, **_k):
        i = float(b["I_phase_rms"])
        seen.append(i)
        return {"summary": {"I_phase_rms_A": i, "T_em_avg_Nm": 2.0,
                            "demag": {"loss_pct": loss_of_i(i)}},
                "I_phase_rms_solved_A": i}

    def _th(b, cooling, **_k):
        i = float(b["I_phase_rms"])
        w = t_wdg(i)
        m = 30.0 + 140.0 * (i / 60.0) ** 2
        return {"components": {"winding": {"avg": w, "mean": w, "max": w},
                               "magnet": {"avg": m, "max": m}}}

    monkeypatch.setattr(cp, "_em_run", _em)
    monkeypatch.setattr(cp, "_thermal_solve", _th)
    out = cp._s1_verify(
        {"I_phase_rms": 60.0}, cooling={"ambient_temp": 30.0}, rpm=3000.0,
        inverter=None, i_estimate=60.0, coil_temp_c_guess=179.0,
        magnet_temp_c_guess=172.0, limiting_part="winding", limit_c=180.0)
    return out, seen


def test_s1_inside_the_loss_limit_is_one_pass_as_before(monkeypatch):
    out, seen = _s1(monkeypatch, lambda i: 1.1)
    assert out["verified"] is True and seen == [60.0]
    assert out.get("limiting_part") != dml.PART and "br_loss_pct" not in out


def test_s1_accepts_no_current_past_the_loss_limit(monkeypatch):
    def law(i):
        return 4.9 * math.exp(0.35 * (i - 60.0))
    out, seen = _s1(monkeypatch, law)
    assert out["verified"] is True
    assert out["limiting_part"] == dml.PART
    assert law(out["I_cont_A_rms"]) <= 2.0
    assert out["I_cont_A_rms"] > 55.0
    assert len(seen) <= 2 + dml.CURRENT_MAX_EXTRA


def test_s1_is_unverified_when_every_current_loses_too_much(monkeypatch):
    out, _ = _s1(monkeypatch, lambda i: 9.0)
    assert out["verified"] is False and "Br loss" in out["note"]


# --------------------------------------------------------------- the records

def test_the_stored_record_keeps_the_verdict_and_old_ones_gain_nothing():
    b = {"loss_pct": 4.5, "limit_pct": 2.0, "over": True, "start": "undamaged"}
    assert duty_results.compact_coupled(
        {"coupling": {"converged": True, "br_loss": b}})["br_loss"] == b
    assert "br_loss" not in (duty_results.compact_coupled(
        {"coupling": {"converged": True}}) or {})


def test_the_loss_is_named_as_a_loss_not_as_a_part():
    assert dml.part_words(dml.PART) == "magnet Br loss 2 %"
    assert dml.part_words("winding") == "winding"


# ----------------------------------------------------------------- the start

@pytest.fixture()
def lib(tmp_path, monkeypatch):
    from motor_ai_sim.simulation import warm_library as wl
    monkeypatch.setenv("SB_WARM_LIB", "1")
    monkeypatch.setattr(wl, "lib_dir", lambda: tmp_path / "lib")
    return wl


def _store(wl, op, **meta):
    from tests.test_warm_catalog_store import KEY, _state
    import numpy as np
    wl.store(_state(np.random.default_rng(3)), key=KEY, op=op,
             origin="interactive", br_repro_op=op,
             extra_meta={"br_settled": True, "duty_state": True, **meta})
    return KEY


def test_a_failed_run_never_offers_its_br_map(lib):
    with lib.run_scope() as sc:
        key = _store(lib, "op1")
        assert len(lib.candidates(key)) == 1      # its own next pass sees it
        sc.keep()
    assert lib.candidates(key) == []
    assert not list(lib.lib_dir().glob("*.npz"))


def test_an_accepted_run_stores_the_pass_it_answers_with(lib):
    with lib.run_scope() as sc:
        key = _store(lib, "op1")
        first = sc.latest()
        _store(lib, "op2")
        sc.keep(first)
        sc.accept()
    (m,) = lib.candidates(key)
    assert m["op"] == "op1" and m["br_repro_op"] == "op1" and m["has_br"]
    assert "br_val" in lib.load(m) and "run" not in m


def test_a_map_from_before_the_mark_gives_its_eddy_history_only(lib):
    key = _store(lib, "op1")                       # no br_accepted
    (m,) = lib.candidates(key)
    assert m["has_br"] is False and m["br_repro_op"] == ""
    wc = lib.load(m)
    assert wc.get("br_val") is None and "A" in wc


def test_a_larger_currents_magnet_is_not_carried_down():
    from motor_ai_sim.simulation.fem_solver_2d import _br_carry_current_refusal
    assert _br_carry_current_refusal(60.0, 40.0)
    assert _br_carry_current_refusal(40.0, 60.0) is None
    assert _br_carry_current_refusal(60.0, 60.0) is None


def test_fresh_and_the_default_both_start_undamaged():
    import inspect
    from motor_ai_sim.routes import simulation as sim
    from motor_ai_sim.routes import coupled as cp
    p = inspect.signature(sim.get_fem_transient).parameters["demag_start"]
    assert p.default == "undamaged"
    assert '"undamaged"' in inspect.getsource(cp._em_run_in)
