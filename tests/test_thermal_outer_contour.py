"""The whole outer contour is cooled, on any mesh (owner 2026-11-04).

«вода омывает весь контур статора».  The film used to reach the notch walls only
above 0.9 R, by facet midpoint, so the same stator had 0.0270 m² on the sine mesh
and 0.0205 m² on the PWM mesh while its real contour is 0.0392 m².
"""
from __future__ import annotations

import math

import numpy as np
import pytest
from skfem import MeshTri

from motor_ai_sim.simulation.thermal_solver_2d import outer_contour_facets, wedge_cut_facets

R0, R1, R_NOTCH = 0.05, 0.10, 0.08
SPAN, N_NOTCH, HALF_WIDTH = math.pi / 2, 3, 0.05


def _notched_ring(nr: int, nth: int, span: float = SPAN, n_notch: int = N_NOTCH,
                  half_width: float = HALF_WIDTH):
    """An annular sector with radial notches cut from the outside down to R_NOTCH.

    The grid lines run along the notch edges, so the boundary is the same curve
    at every resolution and only the facet lengths change.
    """
    centres = [span * (i + 0.5) / n_notch for i in range(n_notch)]
    edges = [c + s * half_width for c in centres for s in (-1.0, 1.0)]
    m = MeshTri.init_tensor(np.unique(np.r_[np.linspace(R0, R1, nr), R_NOTCH]),
                            np.unique(np.r_[np.linspace(0.0, span, nth), edges]))
    keep = [tri for tri in m.t.T
            if not (m.p[0, tri].mean() > R_NOTCH
                    and any(abs(m.p[1, tri].mean() - c) < half_width for c in centres))]
    r, th = m.p[0], m.p[1]
    return MeshTri(np.vstack([r * np.cos(th), r * np.sin(th)]), np.array(keep).T).remove_elements(np.array([], int))


def _select(mesh):
    bnd = mesh.boundary_facets()
    cut = wedge_cut_facets(mesh, bnd)
    r = np.hypot(mesh.p[0], mesh.p[1])[mesh.facets[:, bnd]]
    seed = np.setdiff1d(bnd[r.mean(axis=0) > 0.9 * R1], cut)
    return bnd, cut, seed, outer_contour_facets(mesh, bnd, seed, cut)


def _length(mesh, facets):
    a, b = mesh.p[:, mesh.facets[0, facets]], mesh.p[:, mesh.facets[1, facets]]
    return float(np.hypot(*(a - b)).sum())


def test_the_walls_are_included_down_to_the_notch_bottom():
    mesh = _notched_ring(21, 241)
    _bnd, _cut, seed, contour = _select(mesh)
    r = np.hypot(mesh.p[0], mesh.p[1])
    assert contour.size > seed.size
    assert r[mesh.facets[:, contour]].min() == pytest.approx(R_NOTCH, abs=1e-3)


def test_no_cut_line_and_no_bore_in_the_contour():
    mesh = _notched_ring(21, 241)
    _bnd, cut, _seed, contour = _select(mesh)
    r = np.hypot(mesh.p[0], mesh.p[1])
    assert cut.size and not np.intersect1d(contour, cut).size
    assert r[mesh.facets[:, contour]].min() > R0 * 1.1


def test_the_contour_does_not_depend_on_the_mesh():
    exact = (R1 * (SPAN - 2 * N_NOTCH * HALF_WIDTH)            # the arcs
             + 2 * N_NOTCH * (R1 - R_NOTCH)                    # the walls
             + R_NOTCH * 2 * N_NOTCH * HALF_WIDTH)             # the notch bottoms
    for nr, nth in ((3, 41), (11, 121), (41, 481)):
        mesh = _notched_ring(nr, nth)
        assert _length(mesh, _select(mesh)[3]) == pytest.approx(exact, rel=0.01), (nr, nth)


def test_a_long_wall_facet_is_not_lost():
    """One wall facet reaching below 0.9 R by midpoint: the old rule dropped it."""
    mesh = _notched_ring(3, 241)        # one element spans r = 0.075..0.10
    _bnd, _cut, seed, contour = _select(mesh)
    r = np.hypot(mesh.p[0], mesh.p[1])
    mid = r[mesh.facets[:, contour]].mean(axis=0)
    assert (mid < 0.9 * R1).any()
    assert contour.size >= seed.size


def test_a_full_disk_keeps_only_the_outer_ring():
    m = MeshTri.init_tensor(np.linspace(R0, R1, 6), np.linspace(0.0, 2 * math.pi, 73))
    r, th = m.p[0], m.p[1]
    p = np.vstack([r * np.cos(th), r * np.sin(th)])
    _, idx, inv = np.unique(np.round(p, 10), axis=1, return_index=True, return_inverse=True)
    mesh = MeshTri(p[:, idx], inv.ravel()[m.t])
    bnd = mesh.boundary_facets()
    rr = np.hypot(mesh.p[0], mesh.p[1])[mesh.facets[:, bnd]]
    seed = bnd[rr.mean(axis=0) > 0.9 * R1]
    contour = outer_contour_facets(mesh, bnd, seed, np.array([], int))
    assert np.array_equal(np.sort(contour), np.sort(seed))


def _solve_disc(mesh, **surface):
    """The notched wedge as a conducting sector, heated at a fixed total."""
    from motor_ai_sim.simulation.thermal_solver_2d import solve_steady_thermal

    a, b, c = (mesh.p[:, mesh.t[i]] for i in range(3))
    area = 0.5 * np.abs((b - a)[0] * (c - a)[1] - (b - a)[1] * (c - a)[0])
    q = np.full(mesh.t.shape[1], 100.0 / (area.sum() * 0.1))
    return solve_steady_thermal(
        mesh.p, mesh.t, np.ones(mesh.t.shape[1], int), np.full(mesh.t.shape[1], 25.0), q,
        drop_tags=[], r_housing_m=R1, rotor_outer_m=R0, stator_inner_m=R0, gap_k=0.0,
        h_conv=0.0, t_ambient=40.0, length_m=0.1,
        surfaces=[{"name": "outer", "h": 0.0, "t_sink": 40.0, **surface}])


def test_the_envelope_film_does_not_grow_with_the_notch_depth(monkeypatch):
    """Still air and radiation (2026-12-23): deeper notches lengthen the wall and
    give the room nothing more: same watts over the same area at the same film."""
    import tests.test_thermal_outer_contour as me

    a_env = 2.0 * math.pi * R1 * 0.1
    env = {"envelope": {"h": 10.0, "area_m2": a_env}, "symmetry_mult": 4}
    walls, contours, before = [], [], []
    for depth in (0.09, 0.08, 0.065):
        monkeypatch.setattr(me, "R_NOTCH", depth)
        mesh = me._notched_ring(20, 121)       # no grid line on a notch bottom
        s = _solve_disc(mesh, **env)["surfaces"][0]
        assert s["area_m2"] == pytest.approx(a_env / 4)
        assert s["h_conv"] == pytest.approx(10.0)
        assert s["heat_removed_W"] == pytest.approx(100.0, rel=1e-3)
        assert s["heat_removed_W"] == pytest.approx(
            s["h_conv"] * s["area_m2"] * (s["t_mean_c"] - 40.0), rel=1e-3)
        walls.append(s["t_mean_c"])
        contours.append(s["contour_area_m2"])
        before.append(_solve_disc(mesh, h=10.0)["surfaces"][0]["t_mean_c"])
    assert contours[0] < contours[1] < contours[2]
    assert max(walls) - min(walls) < 0.01             # the envelope does not see the depth
    assert before[0] > before[1] > before[2]          # the whole contour did


def test_a_strong_film_on_the_contour_is_not_the_envelope_s():
    """The larger of the two carries the heat, and says which one it was."""
    mesh = _notched_ring(20, 121)
    env = {"envelope": {"h": 7.0, "area_m2": 2.0 * math.pi * R1 * 0.1}, "symmetry_mult": 4}
    both, alone = _solve_disc(mesh, h=60.0, **env), _solve_disc(mesh, h=60.0)
    assert "contour_area_m2" not in both["surfaces"][0]
    assert both["surfaces"][0] == alone["surfaces"][0]
