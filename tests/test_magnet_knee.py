"""The knee a reader is shown: 2 % of Br lost for good.  One rule (demag_limit.knee_point) for the per-magnet report, the run summary, the
report sentence and the web pages; and the calculation of the loss itself never reads it."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from test_demag import _Mesh

from motor_ai_sim import materials as ML
from motor_ai_sim.demag_limit import BR_LOSS_LIMIT_PCT, knee_point
from motor_ai_sim.simulation import demag as D

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests/fixtures/magnet_knee_cases.json").read_text(encoding="utf-8"))
#: (card, temperature) of the library's real curves
CARDS = [("F52SH", 20.0), ("F52SH", 120.0), ("F52SH", 150.0), ("N52UH", 20.0), ("N52UH", 87.7), ("N52UH", 150.0), ("N45EH", 20.0),
         ("N45EH", 150.0), ("F45SH", 80.0), ("Ferrite_F45", 20.0), ("Ferrite_DM4433", 100.0)]


def _card(name, temp):
    return ML.get_magnet(name).at_temperature(temp)


@pytest.mark.parametrize("case", CASES["cases"], ids=lambda c: c["name"])
def test_the_common_cases(case):
    """web/src/lib/__tests__/magnetKnee.test.mjs holds the web's copy of the rule to the same file."""
    got = knee_point(case["curve"])
    if case["knee"] is None:
        assert got is None
    else:
        assert got == pytest.approx((case["knee"]["H"], case["knee"]["B"]), rel=1e-6, abs=1e-6)


@pytest.mark.parametrize("name,temp", CARDS)
def test_exactly_two_percent_do_not_come_back_from_the_knee(name, temp):
    """Independent of how the point is found: go back from it along the curve's own reversible slope, 2 % of Br are missing."""
    c = _card(name, temp)
    H, B = c.knee
    mat = SimpleNamespace(Mx=c.Br / D.MU0, My=0.0, mu_r=c.mu_rec, bh_curve=c.bh_curve)
    slope = D._descriptor(1, np.arange(1), mat)["mu_rec_c"] * D.MU0      # the solver's own recoil slope
    top = max(b for _h, b in c.bh_curve)
    assert (B - slope * H) / top == pytest.approx(1.0 - BR_LOSS_LIMIT_PCT / 100.0, abs=1e-9)
    hs, bs = np.array(sorted(c.bh_curve)).T
    assert B == pytest.approx(float(np.interp(H, hs, bs)), abs=1e-12), "a point of the curve itself"


def test_the_field_the_solver_reads_is_another_point():
    """It stays what it was; at that point most cards have hardly any magnet left."""
    c = _card("F52SH", 150.0)
    assert c.h_knee == c.bh_curve[1][0] and c.h_knee < c.knee[0] < 0.97 * c.h_knee
    assert float(np.interp(c.h_knee, *np.array(sorted(c.bh_curve)).T)) < c.knee[1] - 1.0


def _run(name, temp, seed):
    """A magnet of 40 elements driven through 60 fields, the bits of everything the rule keeps."""
    c = _card(name, temp)
    n = 40
    mat = SimpleNamespace(Mx=c.Br / D.MU0, My=0.0, mu_r=c.mu_rec, bh_curve=c.bh_curve)
    dm = D.MagnetDemag({1: np.arange(n)}, {1: mat}, _Mesh(n), np.ones(n))
    rng, moved = np.random.default_rng(seed), []
    for k in range(60):
        deep = c.Br * (1.0 - 2.2 * k / 60.0)
        moved.append(bool(dm.update(deep + 0.25 * rng.standard_normal(n), 0.1 * rng.standard_normal(n))))
    return ((dm.br.tobytes(), dm.H_first.tobytes(), dm.H_worst.tobytes(), repr(sorted(dm.seen.items())), tuple(moved)),
            float(dm.br.min()), dm.report())


@pytest.mark.parametrize("shown", [None, (-1.0, 0.0), (-9.9e9, -9.0)], ids=["none", "near zero", "far away"])
def test_the_calculated_loss_does_not_read_it_bit_for_bit(monkeypatch, shown):
    lost = 0
    for i, (name, temp) in enumerate(CARDS):
        monkeypatch.undo()
        bits, low, rep = _run(name, temp, i)
        monkeypatch.setattr(D, "knee_point", lambda *_a, **_k: shown)
        other, low2, rep2 = _run(name, temp, i)
        assert bits == other and low == low2, (name, temp)
        lost += low < 0.9
        if shown is not None:
            assert rep != rep2, "only the statement follows it"
    assert lost >= 8, "the runs do demagnetise"


def test_the_report_flags_what_lost_more_than_the_limit():
    c = _card("F52SH", 150.0)
    mat = SimpleNamespace(Mx=c.Br / D.MU0, My=0.0, mu_r=c.mu_rec, bh_curve=c.bh_curve)
    rows = []
    for B in np.linspace(1.0, 0.2, 81):
        dm = D.MagnetDemag({1: np.arange(4)}, {1: mat}, _Mesh(4), np.ones(4))
        for _ in range(80):
            dm.update(np.full(4, B), np.zeros(4))
        row = (dm.report() or [{}])[0]
        rows.append((float(dm.br.min()), row))
        if row:
            assert row["H_knee_kA_per_m"] == pytest.approx(c.knee[0] / 1e3, abs=0.06)
            assert row["demagnetised"] == (row["H_min_kA_per_m"] * 1e3 < c.knee[0]) or row["knee_proximity"] == 1.0
    assert any(r and not r["demagnetised"] for _k, r in rows), "a warning before the knee"
    # The worst field is taken on the recoil line of the UNDAMAGED magnet, a little deeper than where the weakened one settles:
    # the flag comes slightly early (F52SH: at 0.9 % lost), never late.
    assert all(r.get("demagnetised") for k, r in rows if k < 1.0 - BR_LOSS_LIMIT_PCT / 100.0)
    assert not any(r.get("demagnetised") for k, r in rows if k > 0.995)


# ── the summary of a run ────────────────────────────────────────────────────
def _stored(name, temp, **more):
    c = _card(name, temp)
    return {"T_avg_Nm": 1.0, "magnet_card": name, "magnet_temp_used_c": temp, "magnet_Br_used_T": round(c.Br, 4),
            "magnet_knee_used_kA_m": round(c.h_knee / 1e3, 0), **more}


@pytest.mark.parametrize("name,temp", CARDS)
def test_a_run_stored_before_gets_the_knee_on_a_copy(name, temp):
    s = _stored(name, temp)
    before = dict(s)
    got = ML.with_magnet_knee(s)
    assert s == before and got is not s
    assert got == {**before, "magnet_knee_kA_m": round(_card(name, temp).knee[0] / 1e3, 0)}
    assert ML.with_magnet_knee(got) is got, "said once"


@pytest.mark.parametrize("change", [{"magnet_card": "not in the library"}, {"magnet_Br_used_T": 1.1}, {"magnet_knee_used_kA_m": -500.0},
                                    {"magnet_temp_used_c": None}, {"magnet_temp_used_c": "x"}])
def test_a_card_that_is_not_the_one_of_the_run_adds_nothing(change):
    s = {**_stored("F52SH", 120.0), **change}
    assert ML.with_magnet_knee(s) is s
    assert ML.with_magnet_knee(None) is None


def test_the_stored_run_is_served_with_it():
    from motor_ai_sim.routes import family, simulation
    s = _stored("N52UH", 87.7)
    got = family._summary_with_full_mass(s, "no such die", "none")
    assert got["magnet_knee_kA_m"] == round(_card("N52UH", 87.7).knee[0] / 1e3, 0) and "magnet_knee_kA_m" not in s
    s["summary_shape_v"] = simulation._SUMMARY_SHAPE_V
    res = {"summary": s, "x": 1}
    assert simulation._refresh_summary_shape(res)["summary"]["magnet_knee_kA_m"] == got["magnet_knee_kA_m"]
    assert "magnet_knee_kA_m" not in res["summary"]


def test_a_new_run_states_both(monkeypatch):
    from motor_ai_sim.routes import simulation
    monkeypatch.setattr(simulation, "_assigned_magnet_card", lambda: ("F52SH", ML.get_magnet("F52SH")))
    out = simulation._magnet_temperature_stamp(120.0)
    c = _card("F52SH", 120.0)
    assert out["magnet_knee_used_kA_m"] == round(c.h_knee / 1e3, 0)
    assert out["magnet_knee_kA_m"] == round(c.knee[0] / 1e3, 0) > out["magnet_knee_used_kA_m"]


def test_the_report_sentence():
    from motor_ai_sim.report import em_demag_text
    txt = em_demag_text({"demag": {"br_kept_vol_pct": 99.5, "bh_loss_pct": 1.0}, "demag_report": [{"H_knee_kA_per_m": -697.2}]})
    assert "knee of the curve (2 % of Br lost for good) at -697.2 kA/m" in txt
