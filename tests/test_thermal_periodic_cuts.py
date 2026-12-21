"""The cuts of a rotationally periodic thermal wedge are tied, not adiabatic (2026-12-21).

A stored quarter-machine map of a 24-slot / 20-pole stator (6 slots, 5 poles per quarter) stepped 2.4 K at every seam of the
full ring (owner: «очень странный рисунок, неравномерно по кругу, сшивка идёт кусками»).  The solver made both cuts
adiabatic, which is exact only for a source mirror-symmetric about the cut; this quarter is a rotational period, not a mirror.

Under test, on a two-ring machine (rotor + stator joined at a slip line, so the cuts carry the duplicated slip nodes too):
  * a periodic but NOT mirror-symmetric source: the wedge reproduces the full-ring solve node for node, and its two cuts
    carry the same temperatures; the old adiabatic cut does not (it is what the stored map showed);
  * a mirror-symmetric source: tied and adiabatic cuts give the same field;
  * cut meshes that do not turn onto each other stay adiabatic;
  * a full disk is untouched and the heat balance closes.
"""
from __future__ import annotations


import numpy as np
import pytest
from skfem import MeshTri

from motor_ai_sim.simulation import thermal_solver_2d as ts

R_ROT, R_SLIP, R_HOUS = 0.020, 0.032, 0.040
N = 4                                   # sectors of the machine
NTH = 24                                # angular cells per sector


def _ring(r0, r1, nr, th):
    m = MeshTri.init_tensor(np.linspace(r0, r1, nr), th)
    return np.vstack([m.p[0] * np.cos(m.p[1]), m.p[0] * np.sin(m.p[1])]), m.t


def _machine(span: float, nth: int, rotor_radii=None):
    th = np.linspace(0.0, span, nth + 1)
    pr, tr = _ring(R_ROT, R_SLIP, 5, th) if rotor_radii is None else _ring_radii(rotor_radii, th)
    ps, tt = _ring(R_SLIP, R_HOUS, 5, th)
    p = np.hstack([pr, ps])
    t = np.hstack([tr, tt + pr.shape[1]])
    tags = np.r_[np.full(tr.shape[1], 1), np.full(tt.shape[1], 2)]
    return p, t, tags


def _ring_radii(radii, th):
    m = MeshTri.init_tensor(np.asarray(radii, float), th)
    return np.vstack([m.p[0] * np.cos(m.p[1]), m.p[0] * np.sin(m.p[1])]), m.t


def _source(p, t, tags, phase):
    """Rotor eddy + stator loss varying round the machine with N-fold period; ``phase`` off a multiple of pi/N
    makes it NOT mirror-symmetric about the cuts."""
    c = p[:, t].mean(axis=1)
    a = np.arctan2(c[1], c[0])
    base = np.where(tags == 1, 1.0e5, 3.0e5)
    return base * (1.0 + 0.9 * np.cos(N * a - phase) + 0.4 * np.sin(2 * N * a - 2 * phase))


def _solve(p, t, tags, q, slip=True):
    """``slip``: the rotor and the stator meet at a slip line with duplicated nodes and a contact tie (the real mesh's
    shape); otherwise they are welded into one conforming body.  The tie's per-node conductance is a full-circle arc over
    the nodes it has, so a wedge and the full ring are only node-for-node comparable welded."""
    return ts.solve_steady_thermal(p, t, tags, np.where(tags == 1, 30.0, 25.0), q, drop_tags=[], r_housing_m=R_HOUS,
                                   rotor_outer_m=R_SLIP, stator_inner_m=R_SLIP, gap_k=0.5, h_conv=800.0, t_ambient=30.0,
                                   length_m=0.05, slip_r_m=R_SLIP if slip else 0.0)


def _seam(out):
    """max |T(end cut) - T(start cut)| over radius-matched node pairs (off the slip line)."""
    V = np.asarray(out["vertices"]); T = np.asarray(out["T_node"])
    r = np.hypot(V[:, 0], V[:, 1]); a = np.arctan2(V[:, 1], V[:, 0])
    lo = np.where(np.abs(a) < 1e-9)[0]; hi = np.where(np.abs(a - 2 * np.pi / N) < 1e-9)[0]
    lo = lo[np.abs(r[lo] - R_SLIP) > 1e-9]; hi = hi[np.abs(r[hi] - R_SLIP) > 1e-9]
    d = [abs(T[h] - T[lo[np.argmin(np.abs(r[lo] - r[h]))]]) for h in hi]
    return max(d)


def _vs_full(wedge, full):
    """max |T_wedge - T_full| at the wedge's own nodes (off the slip line, where each side has its copy)."""
    Vw = np.asarray(wedge["vertices"]); Tw = np.asarray(wedge["T_node"])
    Vf = np.asarray(full["vertices"]); Tf = np.asarray(full["T_node"])
    from scipy.spatial import cKDTree
    keep = np.abs(np.hypot(Vw[:, 0], Vw[:, 1]) - R_SLIP) > 1e-9
    dist, j = cKDTree(Vf).query(Vw[keep])
    assert dist.max() < 1e-9
    return float(np.abs(Tw[keep] - Tf[j]).max())


PHASE = 0.7                     # not a multiple of pi/N: no mirror about the cuts


@pytest.fixture(scope="module")
def full():
    p, t, tags = _machine(2 * np.pi, N * NTH)
    return _solve(p, t, tags, _source(p, t, tags, PHASE), slip=False)


def test_a_periodic_source_the_wedge_is_the_full_ring(full):
    p, t, tags = _machine(2 * np.pi / N, NTH)
    out = _solve(p, t, tags, _source(p, t, tags, PHASE), slip=False)
    assert out["cut_condition"] == "periodic"
    assert out["n_periodic_pairs"] == 9                  # 9 radial nodes on each cut (welded at the slip radius)
    assert _seam(out) < 1e-9                             # the seams of the tiled ring meet
    assert _vs_full(out, full) < 1e-6                    # and the wedge IS the machine
    assert abs(out["heat_residual_W"]) < 1e-6 * out["q_generated_W"]
    # the full ring has no cut and is solved as before
    assert full["cut_condition"] is None and full["n_periodic_pairs"] == 0


def test_the_slip_line_copies_pair_side_by_side():
    """On the real mesh's shape each cut carries a rotor and a stator copy of the slip node: each pairs with its own side."""
    p, t, tags = _machine(2 * np.pi / N, NTH)
    out = _solve(p, t, tags, _source(p, t, tags, PHASE))
    assert out["n_slip_ties"] > 0
    assert out["cut_condition"] == "periodic" and out["n_periodic_pairs"] == 2 * 5
    assert _seam(out) < 1e-9
    assert abs(out["heat_residual_W"]) < 1e-6 * out["q_generated_W"]


def test_the_old_adiabatic_cut_steps_at_the_seam(full, monkeypatch):
    """What the stored 24s/20p map showed: with the cuts adiabatic the seam steps and the wedge is not the machine."""
    monkeypatch.setattr(ts, "wedge_periodic_pairs", lambda *a, **k: (np.array([], int), np.array([], int)))
    p, t, tags = _machine(2 * np.pi / N, NTH)
    out = _solve(p, t, tags, _source(p, t, tags, PHASE), slip=False)
    assert out["cut_condition"] == "adiabatic"
    assert _seam(out) > 0.1
    assert _vs_full(out, full) > 0.05


def test_a_mirror_symmetric_source_gives_the_same_field_either_way(monkeypatch):
    p, t, tags = _machine(2 * np.pi / N, NTH)
    c = p[:, t].mean(axis=1)
    # cos(N*a) is even about both cut angles, 0 and 2pi/N
    q = np.where(tags == 1, 1.0e5, 3.0e5) * (1.0 + 0.9 * np.cos(N * np.arctan2(c[1], c[0])))
    tied = _solve(p, t, tags, q)
    monkeypatch.setattr(ts, "wedge_periodic_pairs", lambda *a, **k: (np.array([], int), np.array([], int)))
    free = _solve(p, t, tags, q)
    assert tied["cut_condition"] == "periodic" and free["cut_condition"] == "adiabatic"
    # equal up to the mesh: init_tensor draws every diagonal the same way, so the discrete problem is not exactly mirrored
    # (0.013 K here, against the 0.1+ K seam step of the non-mirrored source above)
    assert np.abs(np.asarray(tied["T_node"]) - np.asarray(free["T_node"])).max() < 0.03


def test_cut_meshes_that_do_not_match_stay_adiabatic():
    """A wedge whose start cut is not the end cut turned (different node rows) is left adiabatic, not mis-tied."""
    p, t, tags = _machine(2 * np.pi / N, NTH)
    # move the interior radial nodes of the END cut only: the two cuts no longer match
    r = np.hypot(p[0], p[1]); a = np.arctan2(p[1], p[0])
    end = (np.abs(a - 2 * np.pi / N) < 1e-9) & (r > R_ROT + 1e-6) & (r < R_SLIP - 1e-6)
    p = p.copy(); p[:, end] *= 1.01
    out = _solve(p, t, tags, _source(p, t, tags, PHASE))
    assert out["n_cut_facets"] > 0
    assert out["cut_condition"] == "adiabatic" and out["n_periodic_pairs"] == 0


def test_no_pairs_is_the_plain_solve():
    from scipy.sparse import csr_matrix
    from scipy.sparse.linalg import spsolve
    K = csr_matrix(np.array([[2.0, -1.0, 0.0], [-1.0, 2.0, -1.0], [0.0, -1.0, 2.0]]))
    f = np.array([1.0, 0.0, 1.0])
    e = np.array([], int)
    assert np.array_equal(ts._solve_tied(K, f, e, e, spsolve), spsolve(K, f))
    # a tie: T[2] = T[0], the rows summed
    T = ts._solve_tied(K, f, np.array([2]), np.array([0]), spsolve)
    assert T[2] == T[0]
