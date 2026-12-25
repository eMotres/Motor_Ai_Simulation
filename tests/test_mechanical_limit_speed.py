"""Limit speed (SF = 1) — the pure search, and the route.

Owner 2026-09-21: "we also need to find the maximum rotation speed, just
in case — it happens when SF reaches 1".

Three groups, cheapest first:

  (a) the pure search (``simulation.mechanical.limit_speed.find_limit_speed``)
      against a synthetic SF(rpm) curve — no FEM, milliseconds;
  (b) the route, with ``solve_rotor_stress`` monkeypatched to the same
      synthetic curve — exercises parameter parsing, the ``limit_speed`` block
      on the response, and ``/last``, without a real solve;
  (c) the report row — appears only when the block exists.
"""
from __future__ import annotations

import math

import pytest

from motor_ai_sim.simulation.mechanical.limit_speed import find_limit_speed


# ---------------------------------------------------------------------------
# (a) the pure search
# ---------------------------------------------------------------------------
# SF(rpm) = C / rpm**2 — a clean stand-in for "stress rises with the square of
# speed, safety factor is strength over stress" — with a KNOWN root at
# rpm = sqrt(C / target).

def _sf_curve(root_rpm: float, target: float = 1.0):
    """A synthetic solver: SF(rpm) = (root_rpm**2 * target) / rpm**2."""
    c = root_rpm ** 2 * target
    calls = []

    def solve(rpm: float):
        calls.append(rpm)
        sf = c / (rpm ** 2)
        part = "sleeve" if sf < target else "magnet"
        return sf, part, {part: {"averaged": sf}}

    return solve, calls


def test_brackets_upward_when_the_analysed_speed_is_still_safe():
    root = 20_000.0
    solve, calls = _sf_curve(root)
    rpm0 = 10_000.0
    sf0 = (root ** 2) / (rpm0 ** 2)
    out = find_limit_speed(solve, rpm0, sf0, tol_rel=0.005)
    assert out["reached"] is True
    assert out["rpm_sf1"] == pytest.approx(root, rel=0.01)
    assert out["bracket"][0] <= root <= out["bracket"][1]
    assert out["n_solves"] == len(calls)
    assert out["n_solves"] <= 12
    assert out["sf_at_rpm0"] == pytest.approx(sf0)
    # every candidate the search tried was ABOVE the analysed speed
    assert all(c >= rpm0 for c in calls)


def test_brackets_downward_when_the_analysed_speed_already_fails():
    root = 20_000.0
    solve, calls = _sf_curve(root)
    rpm0 = 30_000.0
    sf0 = (root ** 2) / (rpm0 ** 2)
    assert sf0 < 1.0
    out = find_limit_speed(solve, rpm0, sf0, tol_rel=0.005)
    assert out["reached"] is True
    assert out["rpm_sf1"] == pytest.approx(root, rel=0.01)
    assert all(c <= rpm0 for c in calls)


def test_limiting_part_is_the_one_named_at_the_failing_edge():
    root = 20_000.0
    solve, _calls = _sf_curve(root)
    rpm0 = 10_000.0
    sf0 = (root ** 2) / (rpm0 ** 2)
    out = find_limit_speed(solve, rpm0, sf0, tol_rel=0.01)
    assert out["limiting_part"] == "sleeve"   # sf < target on this curve


def test_not_reached_when_sf_never_crosses_target_within_max_factor():
    def always_safe(rpm: float):
        return 50.0, "magnet", {"magnet": {"averaged": 50.0}}

    out = find_limit_speed(always_safe, 10_000.0, 50.0, max_factor=3.0, max_solves=6)
    assert out["reached"] is False
    assert out["rpm_sf1"] is None
    assert out["bracket"] is None
    assert out["n_solves"] <= 6
    assert "max_factor" in out["note"]


def test_tolerance_narrows_the_bracket_to_within_tol_rel():
    root = 20_000.0
    solve, _calls = _sf_curve(root)
    rpm0 = 10_000.0
    sf0 = (root ** 2) / (rpm0 ** 2)
    out = find_limit_speed(solve, rpm0, sf0, tol_rel=0.02, max_solves=20)
    lo, hi = out["bracket"]
    rel_width = (hi - lo) / (0.5 * (hi + lo))
    assert rel_width <= 0.02 + 1e-9


def test_solve_budget_is_respected():
    root = 20_000.0
    solve, calls = _sf_curve(root)
    rpm0 = 10_000.0
    sf0 = (root ** 2) / (rpm0 ** 2)
    out = find_limit_speed(solve, rpm0, sf0, tol_rel=1e-6, max_solves=4)
    assert out["n_solves"] <= 4
    assert len(calls) == out["n_solves"]


def test_already_at_target_spends_no_solves():
    out = find_limit_speed(lambda rpm: (99.0, "x", {}), 15_000.0, 1.0, tol_rel=0.01)
    assert out["reached"] is True
    assert out["n_solves"] == 0
    assert out["rpm_sf1"] == pytest.approx(15_000.0)
    assert out["log"] == []


def test_omega_squared_cross_check_matches_the_pure_ratio():
    out = find_limit_speed(lambda rpm: (99.0, "x", {}), 10_000.0, 4.0, target=1.0)
    assert out["omega2_extrapolation_rpm"] == pytest.approx(10_000.0 * math.sqrt(4.0))


@pytest.mark.parametrize("rpm0,sf0", [(0.0, 1.0), (-1.0, 1.0), (10_000.0, 0.0),
                                      (10_000.0, -1.0), (float("nan"), 1.0)])
def test_bad_inputs_raise(rpm0, sf0):
    with pytest.raises(ValueError):
        find_limit_speed(lambda rpm: (1.0, None, {}), rpm0, sf0)


# ---------------------------------------------------------------------------
# (a1) v2 bracketing (2026-09-25) — owner, Ø30 L10: "Limit speed: not reached
# within the searched range (SF 10.38 at 15,000 rpm)".  v1's ×1.5 ladder
# stopped at 3.375× (the next step, 5.06×, passed max_factor 5), whatever SF
# said.  Real rotors carry a speed-independent stress (torque on the bridges,
# the shaft fit, thermal), so 1/SF = a + b·ω² — the crossing lies BEYOND the
# pure-ω² estimate.  The search must always bracket it.
# ---------------------------------------------------------------------------

def _affine_curve(rpm0, sf0, frac_const):
    """1/SF = a + b·rpm², calibrated so SF(rpm0) = sf0 and ``frac_const`` of
    the stress at rpm0 is speed-independent.  Returns (solve, calls, root)."""
    y0 = 1.0 / sf0
    a = frac_const * y0
    b = (y0 - a) / rpm0 ** 2
    root = math.sqrt((1.0 - a) / b)
    calls = []

    def solve(rpm):
        calls.append(rpm)
        sf = 1.0 / (a + b * rpm * rpm)
        return sf, "rotor", {"rotor": {"averaged": sf}}
    return solve, calls, root


def test_v1_regression_ciano14_30_10_crossing_beyond_old_range():
    """The measured Ø30 L10 shape (18.1 @ 15k, 10.3 @ 22.5k, 5.38 @ 33.75k,
    2.63 @ 50.6k → a ≈ 0.39 of the stress at 15k is speed-independent):
    SF = 1 at ≈ 5.6×, past anything v1 could reach."""
    solve, calls, root = _affine_curve(15_000.0, 18.14, 0.39)
    assert root / 15_000.0 > 5.0
    out = find_limit_speed(solve, 15_000.0, 18.14)
    assert out["reached"] is True
    assert out["rpm_sf1"] == pytest.approx(root, rel=0.01)
    assert out["bracket"][0] <= root <= out["bracket"][1]
    assert out["n_solves"] <= 6


@pytest.mark.parametrize("sf0", [10.38, 50.0, 300.0])
def test_owner_case_sf_10_38_and_far_larger_always_bracketed(sf0):
    for frac in (0.0, 0.3, 0.6):
        solve, _calls, root = _affine_curve(15_000.0, sf0, frac)
        if root > 20 * 15_000.0:
            continue            # beyond the runaway guard — tested below
        out = find_limit_speed(solve, 15_000.0, sf0)
        assert out["reached"] is True, (sf0, frac, out["note"])
        assert out["rpm_sf1"] == pytest.approx(root, rel=0.01)


def test_pure_omega2_is_found_in_very_few_solves():
    root = 48_300.0
    solve, calls = _sf_curve(root)
    sf0 = (root / 15_000.0) ** 2          # 10.37 — the owner's number
    out = find_limit_speed(solve, 15_000.0, sf0)
    assert out["reached"] is True
    assert out["rpm_sf1"] == pytest.approx(root, rel=0.005)
    assert out["n_solves"] <= 3


def test_contact_stiffening_curve_is_bracketed():
    """A separation joint that opens at 30k: below it the band shares the
    load (SF falls slowly), above it the part carries its own mass and SF
    drops much faster — non-linear in ω², still monotonic."""
    def sf_of(rpm):
        w2 = (rpm / 10_000.0) ** 2
        stress = 0.02 + 0.004 * w2 + (0.012 * ((rpm - 30_000.0) / 10_000.0) ** 2
                                      if rpm > 30_000.0 else 0.0)
        return 1.0 / stress
    calls = []

    def solve(rpm):
        calls.append(rpm)
        sf = sf_of(rpm)
        return sf, "magnet", {}
    lo, hi = 10_000.0, 200_000.0
    for _ in range(80):                   # the true root, by bisection
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if sf_of(mid) >= 1.0 else (lo, mid)
    root = 0.5 * (lo + hi)
    out = find_limit_speed(solve, 10_000.0, sf_of(10_000.0))
    assert out["reached"] is True
    assert out["rpm_sf1"] == pytest.approx(root, rel=0.01)
    assert out["bracket"][0] <= root <= out["bracket"][1]
    assert out["non_monotonic"] is False


def test_contact_softening_below_the_omega2_estimate_is_bracketed():
    """A curve whose crossing lies BELOW the pure-ω² estimate (stress rises
    faster than ω² once a joint lifts off) — the first aimed candidate
    overshoots, the refinement comes back down."""
    def sf_of(rpm):
        w = rpm / 10_000.0
        return 1.0 / (0.05 * w * w + 0.002 * w ** 4)
    out = find_limit_speed(lambda r: (sf_of(r), "sleeve", {}), 10_000.0,
                           sf_of(10_000.0))
    lo, hi = 10_000.0, 100_000.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if sf_of(mid) >= 1.0 else (lo, mid)
    assert out["reached"] is True
    assert out["rpm_sf1"] == pytest.approx(0.5 * (lo + hi), rel=0.01)
    assert out["rpm_sf1"] < out["omega2_extrapolation_rpm"]


def test_downward_affine_with_speed_independent_part():
    solve, calls, root = _affine_curve(40_000.0, 0.4, 0.2)
    out = find_limit_speed(solve, 40_000.0, 0.4)
    assert out["reached"] is True
    assert out["rpm_sf1"] == pytest.approx(root, rel=0.01)
    assert all(c <= 40_000.0 for c in calls)


def test_cap_hit_says_so_with_the_reason_and_how_far():
    def always_safe(rpm):
        return 50.0, "magnet", {}
    out = find_limit_speed(always_safe, 10_000.0, 50.0)
    assert out["reached"] is False
    assert out["stopped_by"] == "cap"
    assert out["searched_to_rpm"] == pytest.approx(200_000.0)   # 20× guard
    assert out["sf_at_searched_to"] == pytest.approx(50.0)
    assert "20x the analysed speed" in out["cap_reason"]
    assert "not reached up to 200,000 rpm" in out["note"]


def test_physical_rpm_cap_takes_over_with_its_own_words():
    def always_safe(rpm):
        return 50.0, "magnet", {}
    out = find_limit_speed(always_safe, 10_000.0, 50.0, rpm_cap=90_000.0,
                           rpm_cap_reason="the 1,500 m/s rim-speed bound")
    assert out["reached"] is False
    assert out["searched_to_rpm"] == pytest.approx(90_000.0)
    assert out["cap_reason"] == "the 1,500 m/s rim-speed bound"
    assert "rim-speed bound" in out["note"]


def test_fails_even_at_standstill_is_said_plainly():
    """sf0 < 1 and the speed-independent part alone is over the strength —
    no speed is safe; the search goes down to the guard and says why."""
    def solve(rpm):
        return 1.0 / (1.2 + 1e-10 * rpm * rpm), "rotor", {}
    sf0 = solve(20_000.0)[0]
    out = find_limit_speed(solve, 20_000.0, sf0)
    assert out["reached"] is False
    assert out["stopped_by"] == "cap"
    assert out["searched_to_rpm"] == pytest.approx(1_000.0)
    assert "speed-independent loads alone exceed the strength" in out["note"]


def test_tip_speed_cap_rpm():
    from motor_ai_sim.simulation.mechanical.limit_speed import tip_speed_cap_rpm
    # r = 8.7 mm (the Ø30 rotor) at 1500 m/s
    assert tip_speed_cap_rpm(8.7) == pytest.approx(1500 / 0.0087 * 60 / (2 * math.pi))
    assert tip_speed_cap_rpm(None) is None
    assert tip_speed_cap_rpm(0.0) is None


# ---------------------------------------------------------------------------
# (a2) non-monotonic SF near lift-off / a contact-state change (2026-09-21
# addendum — measured on the Ø50: 45,000 -> 1.51, 47,188 -> 5.78,
# 47,461 -> 0.86, 48,281 -> 0.75; a separation contact lands on a different
# branch between samples, so a plain bisection can report the WRONG, higher
# crossing).  The two helpers are unit-tested directly (deterministic), then
# one end-to-end run against the measured data.
# ---------------------------------------------------------------------------

def test_is_non_monotonic_flags_a_later_sample_reading_over_10pct_higher():
    from motor_ai_sim.simulation.mechanical import limit_speed as lsm

    monotonic = [(45_000.0, 1.51, "sleeve"), (47_461.0, 0.86, "sleeve"),
                (48_281.0, 0.75, "sleeve")]
    assert lsm._is_non_monotonic(monotonic) is False

    bumpy = [(45_000.0, 1.51, "magnet"), (47_188.0, 5.78, "magnet"),
            (47_461.0, 0.86, "sleeve"), (48_281.0, 0.75, "sleeve")]
    assert lsm._is_non_monotonic(bumpy) is True


def test_is_non_monotonic_ignores_a_bump_under_10_percent():
    from motor_ai_sim.simulation.mechanical import limit_speed as lsm

    # 1.05 is only 5 % above 1.00 — inside noise, not a branch change.
    almost = [(45_000.0, 1.00, "x"), (46_000.0, 1.05, "x"), (47_000.0, 0.9, "x")]
    assert lsm._is_non_monotonic(almost) is False


def test_conservative_crossing_brackets_the_lowest_failing_sample():
    from motor_ai_sim.simulation.mechanical import limit_speed as lsm

    pts = sorted([(45_000.0, 1.51, "magnet"), (47_188.0, 5.78, "magnet"),
                 (47_461.0, 0.86, "sleeve"), (48_281.0, 0.75, "sleeve")],
                key=lambda t: t[0])
    rpm_sf1, bracket, part, note = lsm._conservative_crossing(
        pts, 1.0, rpm_sf1=48_000.0, bracket=(47_188.0, 48_281.0),
        limiting_part="sleeve")
    # bracketed against the sample JUST BELOW the first failure (47,188, the
    # bump) and the first failure itself (47,461) — never the second,
    # deeper failure at 48,281 that a naive bisection might have landed near.
    assert bracket == (47_188.0, 47_461.0)
    assert 47_188.0 < rpm_sf1 < 47_461.0
    assert part == "sleeve"
    assert "contact state changes between 47,188 and 47,461" in note


def test_conservative_crossing_is_a_no_op_when_no_earlier_passing_sample():
    from motor_ai_sim.simulation.mechanical import limit_speed as lsm

    # the LOWEST rpm sampled already fails — nothing below it to bracket
    # against, so the original answer is returned unchanged.
    pts = [(40_000.0, 0.5, "sleeve"), (42_000.0, 3.0, "sleeve"),
          (44_000.0, 0.4, "sleeve")]
    rpm_sf1, bracket, part, note = lsm._conservative_crossing(
        pts, 1.0, rpm_sf1=41_000.0, bracket=(40_000.0, 44_000.0),
        limiting_part="sleeve")
    assert rpm_sf1 == 41_000.0
    assert bracket == (40_000.0, 44_000.0)
    assert note == ""


def test_end_to_end_non_monotonic_measured_data_reports_conservative_and_flags():
    """The exact Ø50 measurement (owner 2026-09-21 addendum): whatever rpm the
    search actually queries, answered from the nearest of the four measured
    points — so the samples this run collects are always a realistic,
    non-monotonic subset of the real data, regardless of which exact rpms
    the bracket/bisection happen to try."""
    table = [(45_000.0, 1.51), (47_188.0, 5.78), (47_461.0, 0.86),
            (48_281.0, 0.75)]

    def solve(rpm):
        nearest = min(table, key=lambda t: abs(t[0] - rpm))
        sf = nearest[1]
        part = "sleeve" if sf < 1.0 else "magnet"
        return sf, part, {part: {"averaged": sf}}

    out = find_limit_speed(solve, 45_000.0, 1.51, tol_rel=0.01, max_solves=12)
    assert out["reached"] is True
    assert out["non_monotonic"] is True
    assert "contact state changes" in out["note"]
    # conservative: never past the second, deeper failure (48,281) — the
    # reported speed sits at or below the first place any sample failed.
    assert out["rpm_sf1"] <= 48_281.0
    assert out["bracket"] is not None


# ---------------------------------------------------------------------------
# (b) the route — solve_rotor_stress monkeypatched, no real FEM
# ---------------------------------------------------------------------------

@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from motor_ai_sim.api import app
    return TestClient(app)


def _fake_solve_rotor_stress(root_rpm=20_000.0):
    """A drop-in for ``rotor_stress.solve_rotor_stress`` shaped like the real
    one's ``cases`` dict, driven by the same SF(rpm) = C/rpm**2 curve."""
    def _solve(polys, assignments, rpm, overspeed_factor=1.2,
              interference_mm=0.0, *, stack_length_mm=0.0,
              material_overrides=None, mesh_size_mm=1.5, order=2,
              with_field=True, contacts=None, lift_off_solves=6,
              case_mode="three", loads="centrifugal", torque_nm=0.0,
              rotor_temp_c=20.0, sleeve_temp_c=20.0, ref_temp_c=20.0,
              part_temps_c=None, thermal_model="band_fit", symmetry="full",
              num_poles=None, progress=None, pull=None):
        c = root_rpm ** 2
        sf = c / (rpm ** 2)
        part = "sleeve" if sf < 1.0 else "magnet"
        name = f"{rpm:,.0f} rpm"
        return {
            "cases": {name: {
                "rpm": rpm, "sf_min": sf, "sf_min_part": part,
                "sf_min_per_part": {part: {"averaged": sf}},
                "parts": {}, "interfaces": {},
            }},
            "materials": {}, "lift_off_rpm": {},
        }
    return _solve


def test_route_reports_the_limit_speed_block(client, monkeypatch):
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm
    monkeypatch.setattr(rsm, "solve_rotor_stress", _fake_solve_rotor_stress(20_000.0))

    r = client.post("/api/mechanical/limit_speed",
                    params={"rpm": 10_000, "loads": "centrifugal", "torque_nm": 0})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "limit_speed" in body
    ls = body["limit_speed"]
    assert ls["reached"] is True
    assert ls["rpm_sf1"] == pytest.approx(20_000.0, rel=0.02)
    assert ls["target_sf"] == pytest.approx(1.0)
    assert ls["loads"] == "centrifugal"


def test_route_result_becomes_the_last_rotor_stress_result(client, monkeypatch):
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm
    monkeypatch.setattr(rsm, "solve_rotor_stress", _fake_solve_rotor_stress(20_000.0))

    r = client.post("/api/mechanical/limit_speed",
                    params={"rpm": 10_000, "loads": "centrifugal", "torque_nm": 0})
    assert r.status_code == 200, r.text

    last = client.get("/api/mechanical/last")
    assert last.status_code == 200, last.text
    entry = last.json()["rotor_stress"]
    assert entry is not None
    assert "limit_speed" in entry["result"]


def test_route_target_sf_is_configurable(client, monkeypatch):
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm
    monkeypatch.setattr(rsm, "solve_rotor_stress", _fake_solve_rotor_stress(20_000.0))

    r = client.post("/api/mechanical/limit_speed",
                    params={"rpm": 10_000, "loads": "centrifugal", "torque_nm": 0,
                            "target_sf": 2.0})
    assert r.status_code == 200, r.text
    ls = r.json()["limit_speed"]
    # SF = 2 at rpm = root/sqrt(2)
    assert ls["rpm_sf1"] == pytest.approx(20_000.0 / math.sqrt(2.0), rel=0.02)


def test_route_unknown_loads_is_a_422(client):
    r = client.post("/api/mechanical/limit_speed", params={"loads": "nonsense"})
    assert r.status_code == 422
    assert r.json()["detail"]["invalid_parameters"][0]["field"] == "loads"


def test_route_zero_rpm_is_a_422(client):
    r = client.post("/api/mechanical/limit_speed", params={"rpm": 0, "loads": "centrifugal"})
    assert r.status_code == 422
    assert r.json()["detail"]["invalid_parameters"][0]["field"] == "rpm"


# ---------------------------------------------------------------------------
# (b2) the coupled loop's AUTOMATIC search — owner 2026-09-21: "this maximum
# speed absolutely must be added to the report", every duty a coupled
# run saves, not only when the button was pressed.  Wired into
# `run_rotor_stress_at` only; cached per (geometry, loads/torque, contacts,
# temperatures, mesh, order); MECH_LIMIT_SPEED_AUTO=0 turns it off.
# ---------------------------------------------------------------------------

def _fake_out(fp: str = "fp-1", **overrides) -> dict:
    """The bare minimum `run_rotor_stress_at`/`_auto_limit_speed` need out of
    a rotor_stress answer — no real solve behind it."""
    out = {
        "geo_fingerprint": fp, "primary_case": "rated",
        "cases": {"rated": {"rpm": 10_000.0, "sf_min": 4.0,
                            "sf_min_part": "magnet"}},
        "loads": "centrifugal", "torque_nm": 0.0, "interference_mm": 0.0,
        "contacts": {}, "thermal": {"rotor_temp_c": 20.0, "sleeve_temp_c": 20.0},
        "mesh": {"mesh_size_mm": 1.5, "element_order": 2},
        "symmetry": {"mode": "full"},
    }
    out.update(overrides)
    return out


def test_limit_speed_auto_cache_key_is_stable_and_sensitive():
    from motor_ai_sim.routes import mechanical as M

    out = _fake_out(torque_nm=120.0, loads="both",
                    contacts={"sleeve_rotor": {"type": "separation", "mu": 0.2}},
                    thermal={"rotor_temp_c": 150.0, "sleeve_temp_c": 150.0})
    k1 = M._limit_speed_auto_cache_key(out["geo_fingerprint"], out)
    k2 = M._limit_speed_auto_cache_key(out["geo_fingerprint"], dict(out))
    assert k1 == k2   # same inputs -> same key, independent of dict identity

    assert M._limit_speed_auto_cache_key("fp-2", out) != k1        # geometry
    assert M._limit_speed_auto_cache_key(out["geo_fingerprint"],
        {**out, "torque_nm": 121.0}) != k1                          # torque
    # temperatures round to 5 K: 150 and 152 land on the same key, 150 and
    # 156 do not.
    assert M._limit_speed_auto_cache_key(out["geo_fingerprint"],
        {**out, "thermal": {"rotor_temp_c": 152.0, "sleeve_temp_c": 150.0}}) == k1
    assert M._limit_speed_auto_cache_key(out["geo_fingerprint"],
        {**out, "thermal": {"rotor_temp_c": 156.0, "sleeve_temp_c": 150.0}}) != k1


def test_auto_limit_speed_disabled_by_env(monkeypatch):
    from motor_ai_sim.routes import mechanical as M

    monkeypatch.setenv("MECH_LIMIT_SPEED_AUTO", "0")
    assert M._auto_limit_speed(_fake_out(), None) is None


def test_auto_limit_speed_disabled_env_never_calls_the_solver(monkeypatch):
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm

    monkeypatch.setenv("MECH_LIMIT_SPEED_AUTO", "off")
    calls = []
    monkeypatch.setattr(rsm, "solve_rotor_stress",
                        lambda *a, **kw: calls.append(1) or (0, None, None))
    assert M._auto_limit_speed(_fake_out(), None) is None
    assert calls == []


def test_auto_limit_speed_cache_hit_skips_the_search(monkeypatch):
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm

    M._LIMIT_SPEED_AUTO_CACHE.clear()
    fake = _fake_solve_rotor_stress(20_000.0)
    calls: list = []

    def counting(*a, **kw):
        calls.append(1)
        return fake(*a, **kw)
    monkeypatch.setattr(rsm, "solve_rotor_stress", counting)

    out = _fake_out(fp="fp-cache-1")
    block1 = M._auto_limit_speed(out, None)
    assert block1 is not None and block1["reached"] is True
    n1 = len(calls)
    assert n1 >= 1   # the search spent at least one solve — cost on the Ø50

    block2 = M._auto_limit_speed(dict(out), None)   # same inputs, a NEW dict
    assert block2 is not None
    assert len(calls) == n1                          # cache hit: zero extra
    assert block2["rpm_sf1"] == pytest.approx(block1["rpm_sf1"])


def test_auto_limit_speed_cache_miss_on_a_different_geometry(monkeypatch):
    """The owner's rule stated plainly: a second coupled run of the SAME
    machine must not repeat the search; a DIFFERENT geometry must."""
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm

    M._LIMIT_SPEED_AUTO_CACHE.clear()
    fake = _fake_solve_rotor_stress(20_000.0)
    calls: list = []

    def counting(*a, **kw):
        calls.append(1)
        return fake(*a, **kw)
    monkeypatch.setattr(rsm, "solve_rotor_stress", counting)

    M._auto_limit_speed(_fake_out(fp="fp-geo-A"), None)
    n1 = len(calls)
    M._auto_limit_speed(_fake_out(fp="fp-geo-B"), None)
    assert len(calls) > n1   # a different machine: a fresh search ran


def test_auto_limit_speed_cache_miss_on_a_different_case(monkeypatch):
    """Same geometry, different torque (a different duty's case): also not a
    cache hit — the block would describe the wrong load."""
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm

    M._LIMIT_SPEED_AUTO_CACHE.clear()
    fake = _fake_solve_rotor_stress(20_000.0)
    calls: list = []

    def counting(*a, **kw):
        calls.append(1)
        return fake(*a, **kw)
    monkeypatch.setattr(rsm, "solve_rotor_stress", counting)

    M._auto_limit_speed(_fake_out(fp="fp-case", torque_nm=0.0), None)
    n1 = len(calls)
    M._auto_limit_speed(_fake_out(fp="fp-case", torque_nm=80.0), None)
    assert len(calls) > n1


def _pull_aware_solver(root_rpm=20_000.0, seen=None):
    """The fake solver with a rotor the field attracts: every MPa of pull takes
    half of the safety factor, so a search without the pull ends too high."""
    plain = _fake_solve_rotor_stress(root_rpm)

    def _solve(*a, pull=None, **kw):
        out = plain(*a, **kw)
        p_mpa = 0.0 if pull is None else round(pull.pressure_pa * 1e-6, 6)
        if seen is not None:
            seen.append(p_mpa)
        for case in out["cases"].values():
            case["sf_min"] *= 1.0 - 0.5 * p_mpa
        return out
    return _solve


def test_auto_limit_speed_keeps_the_magnetic_pull(monkeypatch):
    """The solve that was just made carried the pull; the search has to carry
    the same one.  Without it the speed was that of a rotor nothing attracts."""
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm

    M._LIMIT_SPEED_AUTO_CACHE.clear()
    seen: list = []
    monkeypatch.setattr(rsm, "solve_rotor_stress",
                        _pull_aware_solver(20_000.0, seen))
    free = M._auto_limit_speed(_fake_out(fp="fp-pull"), None)
    assert free["rpm_sf1"] == pytest.approx(20_000.0, rel=0.02)
    assert set(seen) == {0.0} and "pull" not in free

    seen.clear()
    out = _fake_out(fp="fp-pull")
    out["cases"]["rated"]["sf_min"] = 4.0 * (1.0 - 0.5 * 0.4)
    held = M._auto_limit_speed(out, None, {"pull": "uniform", "pull_mpa": 0.4})
    assert seen and set(seen) == {0.4}          # a new search, every solve of it
    assert held["rpm_sf1"] == pytest.approx(20_000.0 * 0.8 ** 0.5, rel=0.02)
    assert held["pull"] == {"pull": "uniform", "pull_mpa": 0.4}


def test_the_hook_hands_the_pull_to_the_search_and_files_it(monkeypatch):
    from motor_ai_sim.routes import mechanical as M

    got: dict = {}
    monkeypatch.setattr(M, "rotor_stress", lambda **kw: _fake_out(fp="fp-hook"))
    monkeypatch.setattr(M, "_auto_limit_speed",
                        lambda out, geo, pull=None: got.update(search=pull)
                        or {"reached": True, "rpm_sf1": 1.0})
    monkeypatch.setattr(M, "_remember_last",
                        lambda kind, out, params, fp: got.update(filed=params))
    M.run_rotor_stress_at({}, rpm=10_000, loads="centrifugal", torque_nm=0,
                          pull="uniform", pull_mpa=0.4)
    assert got["search"]["pull"] == "uniform"
    assert got["search"]["pull_mpa"] == 0.4
    assert got["filed"]["pull"] == "uniform"
    assert got["filed"]["pull_mpa"] == 0.4


def test_limit_speed_auto_cache_key_knows_the_materials_and_the_pull():
    """Another magnet, another steel or a pull in the SAME cross-section has
    another limit speed; the cached one of the first must not answer."""
    from motor_ai_sim.routes import mechanical as M

    card = {"material": "A", "density": 7600.0, "youngs_modulus_gpa": 200.0,
            "strength_mpa": 350.0}
    out = _fake_out(materials={"rotor": card})
    k = M._limit_speed_auto_cache_key("fp", out)
    for change in ({"material": "B"}, {"density": 7650.0},
                   {"strength_mpa": 300.0}, {"youngs_modulus_gpa": 180.0}):
        other = _fake_out(materials={"rotor": {**card, **change}})
        assert M._limit_speed_auto_cache_key("fp", other) != k, change
    assert M._limit_speed_auto_cache_key("fp", out, (("pull", "uniform", 4e5),)) != k
    faster = _fake_out(materials={"rotor": card})
    faster["cases"]["rated"]["rpm"] = 12_000.0
    assert M._limit_speed_auto_cache_key("fp", faster) != k


def test_auto_limit_speed_without_a_geometry_print_is_never_reused(monkeypatch):
    """No fingerprint = the rotor is not known, so its answer is nobody's."""
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm

    M._LIMIT_SPEED_AUTO_CACHE.clear()
    monkeypatch.setattr(rsm, "solve_rotor_stress", _fake_solve_rotor_stress(20_000.0))
    a = M._auto_limit_speed(_fake_out(fp=None), None)
    monkeypatch.setattr(rsm, "solve_rotor_stress", _fake_solve_rotor_stress(15_000.0))
    b = M._auto_limit_speed(_fake_out(fp=None), None)
    assert a["rpm_sf1"] == pytest.approx(20_000.0, rel=0.02)
    assert b["rpm_sf1"] == pytest.approx(15_000.0, rel=0.02)


def test_run_rotor_stress_at_attaches_the_block_end_to_end(monkeypatch):
    """The full hook the coupled loop calls: a plain rotor-stress answer, plus
    `limit_speed` riding on it, from ONE call — no separate button press."""
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm

    M._LIMIT_SPEED_AUTO_CACHE.clear()
    monkeypatch.setattr(rsm, "solve_rotor_stress", _fake_solve_rotor_stress(20_000.0))
    out = M.run_rotor_stress_at({}, rpm=10_000, loads="centrifugal",
                                torque_nm=0, cases="single", field=False)
    assert "limit_speed" in out
    assert out["limit_speed"]["reached"] is True


def test_run_rotor_stress_at_env_off_attaches_nothing(monkeypatch):
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm

    monkeypatch.setenv("MECH_LIMIT_SPEED_AUTO", "0")
    monkeypatch.setattr(rsm, "solve_rotor_stress", _fake_solve_rotor_stress(20_000.0))
    out = M.run_rotor_stress_at({}, rpm=10_000, loads="centrifugal",
                                torque_nm=0, cases="single", field=False)
    assert "limit_speed" not in out


# ---------------------------------------------------------------------------
# (c) the report row — MANDATORY (owner 2026-09-21: "this maximum
# speed absolutely must be added to the report"), never blank, never omitted
# ---------------------------------------------------------------------------

_LS_BLOCK = {
    "reached": True, "rpm_sf1": 25412.3, "limiting_part": "sleeve",
    "sf_at_rpm0": 1.5, "target_sf": 1.0, "analysed_rpm": 20000.0,
    "loads": "both", "torque_nm": 120.0, "n_solves": 5,
    "omega2_extrapolation_rpm": 24494.9,
    "note": "held loads/contacts/temperatures/mesh as analysed",
}


def _mech_col(duty: str, extra_rotor_stress: dict) -> dict:
    return {"duty": duty, "em": {}, "d": {}, "res": {"rotor_stress": {
        "rpm": 20000.0, "case": "rated", "sf_min": 1.5, "sf_min_part": "sleeve",
        "parts": {}, **extra_rotor_stress,
    }}}


def test_report_row_is_mandatory_even_with_no_limit_speed_block_anywhere():
    from motor_ai_sim import report as R

    cols = [_mech_col("rated", {})]
    labels = [r[0] for r in R.mech_compare_rows(cols)[1]]
    assert "Speed at SF = 1 (same loads)" in labels


def test_report_row_flags_the_gap_when_mechanical_solved_but_no_block():
    from motor_ai_sim import report as R

    cols = [_mech_col("rated", {})]
    rows = {r[0]: r[1:] for r in R.mech_compare_rows(cols)[1]}
    # no instruction to the reader in a customer's report (#445)
    assert rows["Speed at SF = 1 (same loads)"] == ["not computed"]


def test_report_row_reads_plain_not_solved_when_mechanical_never_ran():
    from motor_ai_sim import report as R

    cols = [{"duty": "rated", "em": {}, "d": {}, "res": {}}]
    rows = {r[0]: r[1:] for r in R.mech_compare_rows(cols)[1]}
    # nothing mechanical was solved at all: the table says it once, in its first rows, and carries no unanswered row (#445)
    assert rows["Basis"] == [R.NOT_SOLVED]
    assert "Speed at SF = 1 (same loads)" not in rows


def test_report_row_present_and_names_the_limiting_part():
    from motor_ai_sim import report as R

    cols = [_mech_col("rated", {"limit_speed": _LS_BLOCK})]
    rows = {r[0]: r[1:] for r in R.mech_compare_rows(cols)[1]}
    key = "Speed at SF = 1 (same loads)"
    assert key in rows
    assert rows[key] == ["25,412 rpm — sleeve"]


def test_report_row_says_not_reached_when_the_search_did_not_bracket():
    from motor_ai_sim import report as R

    not_reached = {**_LS_BLOCK, "reached": False, "rpm_sf1": None,
                   "limiting_part": None}
    cols = [_mech_col("rated", {"limit_speed": not_reached})]
    rows = {r[0]: r[1:] for r in R.mech_compare_rows(cols)[1]}
    assert rows["Speed at SF = 1 (same loads)"] == ["not reached in the searched range"]


def test_report_row_flags_the_gap_per_duty_not_globally():
    """One duty has the block, the other only ran a plain Solve — the row is
    the real number for the first and the flagged gap for the second, never
    borrowed from its neighbour."""
    from motor_ai_sim import report as R

    cols = [_mech_col("rated", {"limit_speed": _LS_BLOCK}),
           _mech_col("peak", {})]
    rows = {r[0]: r[1:] for r in R.mech_compare_rows(cols)[1]}
    key = "Speed at SF = 1 (same loads)"
    assert rows[key][0] == "25,412 rpm — sleeve"
    assert rows[key][1] == "not computed"


# ---------------------------------------------------------------------------
# duty_results.compact_mechanical — the block survives compaction
# ---------------------------------------------------------------------------

def test_compact_mechanical_carries_the_limit_speed_block_through():
    from motor_ai_sim import duty_results as DR

    result = {
        "primary_case": "20,000 rpm",
        "cases": {"20,000 rpm": {"rpm": 20000.0, "sf_min": 1.5,
                                 "sf_min_part": "sleeve", "parts": {},
                                 "interfaces": {}}},
        "limit_speed": _LS_BLOCK,
    }
    compact = DR.compact_mechanical("rotor_stress", result, {}, None, None)
    assert compact["limit_speed"]["rpm_sf1"] == pytest.approx(25412.3)
    assert compact["limit_speed"]["limiting_part"] == "sleeve"
    assert compact["limit_speed"]["reached"] is True


def test_compact_mechanical_omits_limit_speed_when_absent():
    from motor_ai_sim import duty_results as DR

    result = {
        "primary_case": "20,000 rpm",
        "cases": {"20,000 rpm": {"rpm": 20000.0, "sf_min": 1.5,
                                 "sf_min_part": "sleeve", "parts": {},
                                 "interfaces": {}}},
    }
    compact = DR.compact_mechanical("rotor_stress", result, {}, None, None)
    assert "limit_speed" not in compact


# ---------------------------------------------------------------------------
# datasheet.py's DESIGN block — "Max mechanical speed (SF = 1)"
# ---------------------------------------------------------------------------

def test_datasheet_row_names_the_speed_and_limiting_part():
    from motor_ai_sim import datasheet as DS

    mech_by_duty = {"rated": {"rotor_stress": {"limit_speed": _LS_BLOCK}}}
    label, value, note, d = DS.limit_speed_datasheet_row(mech_by_duty)
    assert label == "Max mechanical speed (SF = 1)"
    assert value == pytest.approx(25412.3)
    assert "sleeve" in note
    assert d == 0


def test_datasheet_row_not_reached():
    from motor_ai_sim import datasheet as DS

    not_reached = {**_LS_BLOCK, "reached": False, "rpm_sf1": None}
    mech_by_duty = {"rated": {"rotor_stress": {"limit_speed": not_reached}}}
    label, value, note, d = DS.limit_speed_datasheet_row(mech_by_duty)
    assert value == "not reached"


def test_datasheet_row_not_solved_when_no_duty_has_the_block():
    from motor_ai_sim import datasheet as DS

    mech_by_duty = {"rated": {"rotor_stress": {"sf_min": 1.5}}}
    label, value, note, d = DS.limit_speed_datasheet_row(mech_by_duty)
    assert value == "not solved"
    assert "coupled loop" in note or "Limit speed" in note


def test_datasheet_row_not_solved_on_an_empty_store():
    from motor_ai_sim import datasheet as DS

    label, value, note, d = DS.limit_speed_datasheet_row({})
    assert value == "not solved"


def test_datasheet_pick_limit_speed_takes_any_duty_that_has_it():
    from motor_ai_sim import datasheet as DS

    mech_by_duty = {"continuous": {"rotor_stress": {"sf_min": 3.0}},
                    "peak": {"rotor_stress": {"limit_speed": _LS_BLOCK}}}
    assert DS.pick_limit_speed(mech_by_duty) == _LS_BLOCK


# ---------------------------------------------------------------------------
# v2 (2026-09-25): a search that hit its guard says how far it looked
# ---------------------------------------------------------------------------

_LS_CAPPED = {**_LS_BLOCK, "reached": False, "rpm_sf1": None,
              "limiting_part": None, "searched_to_rpm": 400_000.0,
              "sf_at_searched_to": 1.7, "stopped_by": "cap",
              "cap_reason": "20x the analysed speed (max_factor runaway guard)"}


def test_report_row_capped_search_names_how_far_it_looked():
    from motor_ai_sim import report as R

    cols = [_mech_col("rated", {"limit_speed": _LS_CAPPED})]
    rows = {r[0]: r[1:] for r in R.mech_compare_rows(cols)[1]}
    assert rows["Speed at SF = 1 (same loads)"] == [
        "> 400,000 rpm (search cap, SF 1.70 there)"]


def test_datasheet_row_capped_search_names_the_guard():
    from motor_ai_sim import datasheet as DS

    label, value, note, d = DS.limit_speed_datasheet_row(
        {"rated": {"rotor_stress": {"limit_speed": _LS_CAPPED}}})
    assert value == "not reached"
    assert "400,000 rpm" in note and "runaway guard" in note


def test_compact_mechanical_carries_the_v2_fields():
    from motor_ai_sim import duty_results as DR

    result = {"primary_case": "20,000 rpm",
              "cases": {"20,000 rpm": {"rpm": 20000.0, "sf_min": 30.0,
                                       "sf_min_part": "rotor", "parts": {},
                                       "interfaces": {}}},
              "limit_speed": _LS_CAPPED}
    c = DR.compact_mechanical("rotor_stress", result, {}, None, None)
    assert c["limit_speed"]["searched_to_rpm"] == pytest.approx(400_000.0)
    assert c["limit_speed"]["stopped_by"] == "cap"


def test_route_passes_the_rim_speed_bound(client, monkeypatch):
    from motor_ai_sim.routes import mechanical as M
    from motor_ai_sim.simulation.mechanical import limit_speed as lsm
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm
    monkeypatch.setattr(rsm, "solve_rotor_stress", _fake_solve_rotor_stress(20_000.0))
    seen = {}
    real = lsm.find_limit_speed

    def spy(*a, **kw):
        seen.update(kw)
        return real(*a, **kw)
    monkeypatch.setattr(lsm, "find_limit_speed", spy)
    r = client.post("/api/mechanical/limit_speed",
                    params={"rpm": 10_000, "loads": "centrifugal", "torque_nm": 0,
                            "fresh": True})
    assert r.status_code == 200, r.text
    assert seen.get("max_factor") == pytest.approx(20.0)
    assert seen.get("rpm_cap") and seen["rpm_cap"] > 0
    assert "rim-speed bound" in seen.get("rpm_cap_reason", "")
