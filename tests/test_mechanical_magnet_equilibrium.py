"""A magnet whose contact forces do not carry its load gives no safety factor.

The balance ``load + contact forces = 0`` of every magnet was formed only for a
pocket drawn with a clearance, only on the full rotor, without the gap shear on
an exposed magnet face, and its failure was a line in the log: the answer kept
its safety factor.  It is now formed for every separation magnet joint and a
magnet out of balance is a FAIL, like a contact that did not settle.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from shapely import affinity
from shapely.geometry import Point, Polygon

from motor_ai_sim.simulation.mechanical import contact as ctc
from motor_ai_sim.simulation.mechanical import pocket_clearance as pkc
from motor_ai_sim.simulation.mechanical import rotor_stress as rs

R_BORE, R_OD, R_MAG = 20.0, 50.0, 49.2    # mm
N_POLES, RPM, TORQUE = 4, 12000.0, 60.0
ASSIGN = {"rotor_core": "20SW1200", "magnet": "F52SH_120C",
          "shaft": "20SW1200"}


def _polys():
    """Four magnets under 0.8 mm lips; the slot between the lips leaves half of
    each magnet's top open to the air gap, where the gap shear acts on it."""
    iron = Point(0, 0).buffer(R_OD, quad_segs=64).difference(
        Point(0, 0).buffer(R_BORE, quad_segs=48))
    magnets = []
    for k in range(N_POLES):
        a = 360.0 * k / N_POLES
        slab = affinity.rotate(
            Polygon([(26, -4), (R_MAG, -4), (R_MAG, 4), (26, 4)]), a, origin=(0, 0))
        slot = affinity.rotate(
            Polygon([(R_MAG - 0.1, -2), (R_OD + 1, -2), (R_OD + 1, 2),
                     (R_MAG - 0.1, 2)]), a, origin=(0, 0))
        iron = iron.difference(slab).difference(slot)
        magnets.append((slab, 1 if k % 2 == 0 else -1))
    return {"rotor": iron, "magnets": magnets, "sleeve": None, "shaft": None,
            "sleeve_r_mm": (0.0, 0.0)}


def _solve(**kw):
    return rs.solve_rotor_stress(
        _polys(), ASSIGN, RPM, 1.0, 0.0, stack_length_mm=50.0, mesh_size_mm=2.0,
        order=2, with_field=False, lift_off_solves=0, case_mode="single",
        contacts={"magnet_rotor": ctc.ContactSpec("separation", 0.0)},
        **dict({"loads": "both", "torque_nm": TORQUE}, **kw))


def _case(out):
    return out["cases"][out["primary_case"]]


def test_the_limit_lies_between_round_off_and_a_wrong_answer():
    held = {"magnet_rotor": {"type": "separation", "n_facets": 8,
                             "open_fraction": 0.4, "pressure_max_mpa": 12.0,
                             "normal_max_mpa": 0.0}}
    sol = SimpleNamespace(converged=True, consistent=True, residual=0.0)
    ok = {"verdict": "retained"}
    why = lambda eq: rs.retention_fail_reasons(sol, held, ok, None, True, eq)  # noqa: E731
    assert why(None) == []
    assert why({"max_rel": 0.004}) == []
    assert any("magnet equilibrium" in r for r in why({"max_rel": 0.031}))


def test_every_magnet_is_balanced_without_a_drawn_clearance():
    """No clearance in the drawing, torque on, the magnet tops exposed."""
    case = _case(_solve())
    eq = case["contact"]["magnet_equilibrium"]
    assert len(eq["per_magnet_rel"]) == N_POLES
    assert eq["max_rel"] < 1e-3
    assert case["sf_min"] is not None


def test_the_check_sees_a_missing_load():
    """The same solution against a load without the gap shear: out of balance."""
    seen = {}
    real = pkc.magnet_equilibrium

    def _spy(cs, sol, basis, f, mid):
        seen["args"] = (cs, sol, basis, f, mid)
        return real(cs, sol, basis, f, mid)

    pkc.magnet_equilibrium = _spy
    try:
        _solve()
    finally:
        pkc.magnet_equilibrium = real
    cs, sol, basis, f, mid = seen["args"]
    dofs = np.unique(basis.element_dofs[:, mid == 0].ravel())
    short = f.copy()
    short[dofs] *= 0.95
    assert real(cs, sol, basis, short, mid)["max_rel"] > pkc.EQUILIBRIUM_FAIL


def test_a_sector_checks_the_magnets_that_do_not_touch_its_cut():
    out = _solve(symmetry="sector", num_poles=N_POLES)
    eq = _case(out)["contact"]["magnet_equilibrium"]
    assert eq["per_magnet_rel"] and eq["max_rel"] < 1e-3


def test_an_unbalanced_magnet_leaves_no_safety_factor(monkeypatch):
    monkeypatch.setattr(pkc, "magnet_equilibrium",
                        lambda *a, **k: {"max_rel": 0.05, "per_magnet_rel": [0.05]})
    out = _solve()
    case = _case(out)
    assert case["retention"]["status"] == "fail"
    assert any("magnet equilibrium" in r for r in case["retention"]["reasons"])
    assert case["sf_min"] is None and case["sf_info"]["sf_min"] is not None
    assert "5 %" in case["contact"]["magnet_equilibrium"]["warning"]


def test_a_tied_magnet_is_not_judged_by_its_contact_forces():
    out = rs.solve_rotor_stress(
        _polys(), ASSIGN, RPM, 1.0, 0.0, stack_length_mm=50.0, mesh_size_mm=2.0,
        order=2, with_field=False, lift_off_solves=0, case_mode="single",
        contacts={"magnet_rotor": ctc.ContactSpec("bonded", 0.0)},
        loads="centrifugal")
    assert "magnet_equilibrium" not in _case(out)["contact"]


@pytest.mark.parametrize("rel", [0.0, 5e-3])
def test_a_balanced_magnet_keeps_it(monkeypatch, rel):
    monkeypatch.setattr(pkc, "magnet_equilibrium",
                        lambda *a, **k: {"max_rel": rel, "per_magnet_rel": [rel]})
    assert _case(_solve())["retention"]["status"] == "pass"
