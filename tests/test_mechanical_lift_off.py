"""The lift-off speed of a separation joint comes from SETTLED solves only.

The search used to read the open share of a joint off every solve it made,
settled or not.  A solve whose active set never settled says nothing about the
joint: one such midpoint with "60 % open" moved the upper end of the bracket
down, and the speed printed on the page was one at which no equilibrium had been
found.  And one ``None`` stood for five different answers.
"""
from __future__ import annotations

import dataclasses
import math

import pytest
from shapely.geometry import Point

from motor_ai_sim.simulation.mechanical import contact as ctc
from motor_ai_sim.simulation.mechanical import rotor_stress as rs
from tests._ring_closed_form import joint_pressure


# ---------------------------------------------------------------------------
# the search itself
# ---------------------------------------------------------------------------

def _joint(k_open):
    """A joint that is shut below ``k_open`` and open above it."""
    asked = []

    def solve_open(k):
        asked.append(k)
        return (0.9 if k > k_open else 0.1), "ok"
    return solve_open, asked


def test_the_search_brackets_the_opening():
    solve_open, asked = _joint(1.30)
    r = rs.lift_off_search({0.0: 0.1, 1.0: 0.1, 1.44: 0.9}, solve_open, 0.5)
    lo, hi = r["bracket"]
    assert r["status"] == "found" and lo < 1.30 <= hi == r["k"]
    assert hi - lo == pytest.approx(0.44 / 16)
    assert len(asked) == 4


def test_an_unsettled_midpoint_moves_neither_end():
    """Rated 10,000 rpm, overspeed 1.2: the midpoint is 11,045 rpm.  Its solve
    did not settle, so the answer stays the last settled bracket."""
    r = rs.lift_off_search({0.0: 0.1, 1.0: 0.1, 1.44: 0.9},
                           lambda k: (None, "failed"), 0.5)
    assert r["status"] == "found"
    assert r["bracket"] == (1.0, 1.44) and r["k"] == 1.44


def test_every_missing_number_says_why():
    never = lambda k: pytest.fail("no solve is needed")          # noqa: E731
    search = rs.lift_off_search
    assert search({0.0: 0.1, 1.0: 0.2}, never, 0.5)["status"] == "not_observed"
    assert search({0.0: 0.9, 1.0: 0.9}, never, 0.5)["status"] == "from_standstill"
    # the fastest case did not settle: "shut up to that speed" is not known
    assert search({0.0: 0.1, 1.0: 0.1, 1.44: None}, never, 0.5)["status"] == "failed"
    assert search({1.0: None}, never, 0.5)["status"] == "failed"
    # an unsettled case BELOW a settled shut one changes nothing
    assert search({0.0: 0.1, 1.0: None, 1.44: 0.1}, never, 0.5)["status"] == "not_observed"
    # open at the one solved speed, and nothing left to look further down with
    assert search({1.0: 0.9}, lambda k: (None, "budget"), 0.5)["status"] == "not_computed"
    assert search({1.0: 0.9}, lambda k: (None, "failed"), 0.5)["status"] == "failed"


# ---------------------------------------------------------------------------
# through the solver, against the closed solution of two shrunk rings
# ---------------------------------------------------------------------------

A, B, C = 20.0, 50.0, 54.0              # mm: bore, joint, outside of the band
FIT = 0.05                               # mm, radial
RPM = 30000.0
IRON = "20SW1200"
BAND = {"category": "insulator", "density": 7850.0, "youngs_modulus_gpa": 100.0,
        "poisson_ratio": 0.3, "tensile_strength_mpa": 2700.0, "cte_ppm_k": 12.0}


def _lift_off_exact() -> float:
    """rpm at which the pressure of the shrunk band has fallen to zero (Lame).
    It falls with the square of the speed."""
    fe = rs.part_mech("rotor", IRON)
    ring = (A, B, fe.E, fe.nu, fe.density)
    band = (B, C, BAND["youngs_modulus_gpa"] * 1e9, BAND["poisson_ratio"],
            BAND["density"])
    p0, p1 = (joint_pressure(ring, band, n, FIT) for n in (0.0, RPM))
    return RPM * math.sqrt(p0 / (p0 - p1))


def _solve(lift: int = 6):
    ring = lambda ri, ro: Point(0, 0).buffer(ro, resolution=48).difference(  # noqa: E731
        Point(0, 0).buffer(ri, resolution=48))
    polys = {"rotor": ring(A, B), "magnets": [], "sleeve": ring(B, C),
             "shaft": None, "sleeve_r_mm": (B, C)}
    return rs.solve_rotor_stress(
        polys, {"rotor_core": IRON, "magnet": "F52SH_120C", "shaft": IRON,
         "sleeve": "test band"},
        RPM, 1.0, FIT, stack_length_mm=50.0, mesh_size_mm=4.0, order=2,
        with_field=False, material_overrides={"test band": BAND},
        contacts={"sleeve_rotor": ctc.ContactSpec("separation", 0.0)},
        lift_off_solves=lift, case_mode="single", loads="centrifugal")


def test_the_band_lifts_off_where_the_closed_solution_says():
    exact = _lift_off_exact()
    assert 0.5 * RPM < exact < 0.95 * RPM
    out = _solve()
    st = out["lift_off_status"]["sleeve_rotor"]
    lo, hi = st["bracket_rpm"]
    assert st["status"] == "found"
    # The joint is judged by its node pairs, and the corner pairs of the
    # quadratic edges let go first: the printed speed lies a little under the
    # exact zero of the pressure.
    assert lo < hi < 1.10 * lo
    assert 0.95 * exact < hi <= 1.02 * exact
    assert out["lift_off_rpm"]["sleeve_rotor"] == pytest.approx(hi)


def test_unsettled_search_solves_do_not_name_a_speed(monkeypatch):
    """The same rotor; every solve the search adds is flagged unsettled except
    the one at standstill.  The only settled facts are "shut at rest" and "open
    at 30,000 rpm", so the answer is that bracket and not something inside it."""
    real, calls = ctc.solve_contact, []

    def flagged(*a, **kw):
        sol = real(*a, **kw)
        calls.append(1)
        return sol if len(calls) <= 2 else dataclasses.replace(sol, converged=False)

    monkeypatch.setattr(ctc, "solve_contact", flagged)
    out = _solve()
    assert len(calls) >= 3
    assert out["lift_off_rpm"]["sleeve_rotor"] == pytest.approx(RPM)
    st = out["lift_off_status"]["sleeve_rotor"]
    assert st["status"] == "found"
    assert st["bracket_rpm"] == pytest.approx([0.0, RPM])


def test_a_spent_budget_is_not_an_answer():
    out = _solve(lift=0)
    assert out["lift_off_rpm"]["sleeve_rotor"] is None
    assert out["lift_off_status"]["sleeve_rotor"]["status"] == "not_computed"
    assert out["lift_off_status"]["shaft_rotor"]["status"] == "absent"
