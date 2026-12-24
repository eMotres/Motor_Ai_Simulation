"""Every stress is judged at its own worst point of the element.

The recovery samples an element at its centroid and its three corners.  The
solver used to keep ONE of the four, the one with the largest von Mises stress,
and to read the magnets' principals and the band's hoop stress there.  Those
two criteria have nothing to do with von Mises: the largest tension of a magnet
and the largest hoop stress of a band can sit at another corner of the same
element, and were then lost.  The error is always on the unsafe side.
"""
from __future__ import annotations

import numpy as np
import pytest
from shapely import affinity
from shapely.geometry import Point, Polygon

from motor_ai_sim.simulation.mechanical import contact as ctc
from motor_ai_sim.simulation.mechanical import rotor_stress as rs

MPA = 1e6


def _pm(**kw) -> rs.PartMech:
    base = dict(part="magnet", material="x", density=7500.0, E=160e9, nu=0.24,
                strength=80.0 * MPA, strength_kind="tensile",
                compressive_strength=1000.0 * MPA)
    base.update(kw)
    return rs.PartMech(**base)


def _samples(*tensors) -> np.ndarray:
    """(3, 1, n) from (sxx, syy, sxy) tuples in MPa."""
    return np.array(tensors, dtype=float).T[:, None, :] * MPA


def _sf(pm, part, ws) -> float:
    return float(rs.element_safety_factor(
        pm, part, ws.vm, ws.p1, ws.p2, ws.radial_abs, ws.hoop)[0])


# ---------------------------------------------------------------------------
# by hand
# ---------------------------------------------------------------------------

def test_a_magnet_s_tension_is_not_lost_behind_a_compressed_corner():
    """Corners (-120, 0), (90, 90), (90, 90) MPa: von Mises 120, 90, 90.  The
    90 MPa of tension cracks a magnet of 80 MPa: 80 / 90 = 0.889, not
    1000 / 120 = 8.33."""
    s = _samples((20, 60, 0), (-120, 0, 0), (90, 90, 0), (90, 90, 0))
    ws = rs.worst_stress(s, np.array([0.3]))
    assert ws.vm[0] / MPA == pytest.approx(120.0)
    assert ws.p1[0] / MPA == pytest.approx(90.0)
    assert ws.p2[0] / MPA == pytest.approx(-120.0)
    assert _sf(_pm(), "magnet", ws) == pytest.approx(80.0 / 90.0, rel=1e-9)


def test_a_band_is_judged_on_its_largest_hoop_stress():
    """At polar angle 0 the hoop stress is syy.  The pressed inner corner has
    the largest von Mises stress (1249 MPa) at 1000 MPa of hoop, the free outer
    one 1200 MPa of hoop: a 2700 MPa fibre has 2.25, not 2.70."""
    s = _samples((-200, 1050, 0), (-400, 1000, 0), (0, 1200, 0), (0, 1000, 0))
    ws = rs.worst_stress(s, np.array([0.0]))
    assert ws.vm[0] / MPA == pytest.approx(np.sqrt(400**2 + 400 * 1000 + 1000**2))
    assert ws.hoop[0] / MPA == pytest.approx(1200.0)
    band = _pm(strength=2700.0 * MPA, compressive_strength=None)
    assert _sf(band, "sleeve", ws) == pytest.approx(2.25, rel=1e-9)
    # ... and its transverse strength against the largest |radial| stress
    band = _pm(strength=2700.0 * MPA, compressive_strength=None,
               strength_transverse=50.0 * MPA)
    assert _sf(band, "sleeve", ws) == pytest.approx(50.0 / 400.0, rel=1e-9)


def test_the_maps_keep_the_sign_of_a_compressed_element():
    s = _samples((-10, -300, 0), (-30, -500, 0), (0, 40, 0), (0, -200, 0))
    ws = rs.worst_stress(s, np.array([0.0]))
    assert ws.hoop[0] / MPA == pytest.approx(40.0)       # what a strength reads
    assert ws.hoop_map[0] / MPA == pytest.approx(-500.0)  # what a picture draws
    assert ws.radial_min[0] / MPA == pytest.approx(-30.0)
    assert ws.radial_max[0] / MPA == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# through the solver: a banded spoke rotor, against an independent recovery
# ---------------------------------------------------------------------------

R_BORE, R_OD, BAND = 20.0, 50.0, 2.0
ASSIGN = {"rotor_core": "20SW1200", "magnet": "F52SH_120C",
          "sleeve": "HM63_UD_60", "shaft": "Aluminium_7075"}


def _polys():
    disk = Point(0, 0).buffer(R_OD, resolution=64)
    rotor = disk.difference(Point(0, 0).buffer(R_BORE, resolution=48))
    magnets = []
    for k in range(4):
        slab = Polygon([(26, -4), (46, -4), (46, 4), (26, 4)])
        magnets.append((affinity.rotate(slab, 90.0 * k, origin=(0, 0)),
                        1 if k % 2 == 0 else -1))
    for mp, _pol in magnets:
        rotor = rotor.difference(mp)
    band = Point(0, 0).buffer(R_OD + BAND, resolution=64).difference(disk)
    return {"rotor": rotor, "magnets": magnets, "sleeve": band, "shaft": None,
            "sleeve_r_mm": (R_OD, R_OD + BAND)}


@pytest.fixture(scope="module")
def solved():
    """One solve, with the displacement and the stiffness it was read from."""
    seen = {}
    real_f, real_a = ctc.interface_forces, rs.assemble_plane_stress

    def _forces(cs, sol, *a, **k):
        seen["u"], seen["mesh"] = np.array(sol.u, copy=True), cs.mesh
        return real_f(cs, sol, *a, **k)

    def _assemble(mesh, C_elem, rho_elem, eps0_elem=None, order=2):
        seen["C"], seen["eps0"] = C_elem, eps0_elem
        return real_a(mesh, C_elem, rho_elem, eps0_elem, order=order)

    ctc.interface_forces, rs.assemble_plane_stress = _forces, _assemble
    try:
        out = rs.solve_rotor_stress(
            _polys(), ASSIGN, 12000.0, 1.2, 0.05, stack_length_mm=50.0,
            mesh_size_mm=3.0, order=2, with_field=True,
            contacts={"magnet_rotor": ctc.ContactSpec("separation", 0.0),
                      "sleeve_rotor": ctc.ContactSpec("separation", 0.0)},
            lift_off_solves=0, case_mode="single", loads="centrifugal")
    finally:
        ctc.interface_forces, rs.assemble_plane_stress = real_f, real_a
    return out, seen


def _independent(seen):
    """(3, ne, 4) stress at the centroid and the corners, by its own gradient."""
    from skfem import Basis, ElementTriP2, ElementVector

    pts = np.array([[1 / 3, 0.0, 1.0, 0.0], [1 / 3, 0.0, 0.0, 1.0]])
    b = Basis(seen["mesh"], ElementVector(ElementTriP2()),
              quadrature=(pts, np.full(4, 0.25)))
    g = b.interpolate(seen["u"]).grad
    e = np.stack([g[0][0], g[1][1], g[0][1] + g[1][0]])
    if seen["eps0"] is not None:
        e = e - seen["eps0"].T[:, :, None]
    return np.einsum("nij,jnk->ink", seen["C"], e)


def test_the_solver_judges_every_element_at_its_worst_corner(solved):
    out, seen = solved
    case = out["cases"][out["primary_case"]]
    fld = out["field"]["cases"][out["primary_case"]]
    dom = np.asarray(out["field"]["domain_per_tri"])
    sxx, syy, sxy = _independent(seen) / MPA
    mid, rad = 0.5 * (sxx + syy), np.hypot(0.5 * (sxx - syy), sxy)
    p1, p2 = (mid + rad).max(axis=1), (mid - rad).min(axis=1)

    mag = dom == rs.PART_MAGNET
    pm = out["materials"]["magnet"]
    want = np.minimum(
        pm["strength_mpa"] / np.maximum(p1[mag], 1e-9),
        pm["compressive_strength_mpa"] / np.maximum(-p2[mag], 1e-9))
    got = np.asarray(fld["sf_per_tri"])[mag]
    low = want < 200.0                       # above that the map's own rounding
    assert low.sum() > 20
    assert got[low] == pytest.approx(want[low], rel=2e-3)
    assert np.asarray(fld["s_p1_per_tri"])[mag] == pytest.approx(p1[mag], abs=2e-3)
    assert out["cases"][out["primary_case"]]["sf_min_per_part"]["magnet"]["min"] \
        == pytest.approx(want.min(), rel=1e-6)

    band = dom == rs.PART_SLEEVE
    p, t = seen["mesh"].p, seen["mesh"].t
    phi = np.arctan2(p[1][t].mean(axis=0), p[0][t].mean(axis=0))[:, None]
    hoop = (sxx * np.sin(phi) ** 2 - 2 * sxy * np.cos(phi) * np.sin(phi)
            + syy * np.cos(phi) ** 2).max(axis=1)
    assert case["parts"]["sleeve"]["hoop_max_unaveraged_mpa"] == pytest.approx(
        hoop[band].max(), rel=1e-6)


def test_the_steel_answer_does_not_move(solved):
    """Von Mises already had its own peak, so the iron reads what it read."""
    out, seen = solved
    sxx, syy, sxy = _independent(seen) / MPA
    vm = np.sqrt(sxx ** 2 - sxx * syy + syy ** 2 + 3 * sxy ** 2).max(axis=1)
    iron = np.asarray(out["field"]["domain_per_tri"]) == rs.PART_ROTOR
    part = out["cases"][out["primary_case"]]["parts"]["rotor"]
    # `seen` has the stiffness per metre of stack, the answer is in the metal
    metal = out["materials"]["rotor"]["stacking_factor"]
    assert part["von_mises_max_unaveraged_mpa"] == pytest.approx(
        vm[iron].max() / metal, rel=1e-6)
