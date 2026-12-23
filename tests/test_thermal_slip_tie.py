"""The slip-line tie measures the heat that crosses the gap and must not resist it (2026-12-23).

The rotor half and the stator half of the meshed air gap meet at the slip radius with duplicate nodes, joined by a tie.  The tie was a
fixed 0.1 mm layer of gap air, in series with the real gap: +15 % on a 0.65 mm gap, +40 % on a 0.25 mm one, so the rotor and the magnets
came out hotter than the gap makes them.  It also spread the FULL circle over the nodes of a wedge, so a quarter did not agree with its
own ring.  The heat balance closed perfectly either way.

Under test, against the exact ln law of concentric rings:
  * the temperature drop across the gap, for thin and thick gaps, on the full ring and on its half and quarter;
  * a wedge that carries the slip line is its own full ring, node for node.
"""
from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.spatial import cKDTree
from skfem import MeshTri

from motor_ai_sim.simulation.thermal_solver_2d import solve_steady_thermal

L, K_GAP, K_METAL, H_OUT = 0.05, 0.035, 25.0, 500.0
R_BORE = 0.050
Q_ROTOR = 100.0                          # W, whole machine


def _ring(radii, theta):
    m = MeshTri.init_tensor(np.asarray(radii, float), theta)
    return np.vstack([m.p[0] * np.cos(m.p[1]), m.p[0] * np.sin(m.p[1])]), m.t


def _solve(gap, sectors, source=None, nth=720):
    r_rot, r_slip = R_BORE - gap, R_BORE - 0.5 * gap
    th = np.linspace(0.0, 2.0 * math.pi / sectors, nth // sectors + 1)
    pr, tr = _ring(np.r_[np.linspace(r_rot - 0.012, r_rot, 7), np.linspace(r_rot, r_slip, 4)[1:]], th)
    ps, ts = _ring(np.r_[np.linspace(r_slip, R_BORE, 4), np.linspace(R_BORE, R_BORE + 0.012, 7)[1:]], th)
    p = np.hstack([pr, ps]); t = np.hstack([tr, ts + pr.shape[1]])
    c = p[:, t].mean(axis=1); rc = np.hypot(c[0], c[1])
    tags = np.where(rc < r_rot, 1, np.where(rc < R_BORE, 2, 3))
    e1, e2 = p[:, t[1]] - p[:, t[0]], p[:, t[2]] - p[:, t[0]]
    area = 0.5 * np.abs(e1[0] * e2[1] - e1[1] * e2[0])
    q = np.where(tags == 1, Q_ROTOR / sectors / (area[tags == 1].sum() * L), 0.0)
    if source is not None:
        q = q * source(np.arctan2(c[1], c[0]))
    out = solve_steady_thermal(p, t, tags, np.where(tags == 2, K_GAP, K_METAL), q, drop_tags=[], r_housing_m=R_BORE + 0.012,
                               rotor_outer_m=r_rot, stator_inner_m=R_BORE, gap_k=K_GAP, length_m=L, slip_r_m=r_slip,
                               surfaces=[{"name": "outer", "h": H_OUT, "t_sink": 20.0}])
    return out, r_rot, r_slip


@pytest.mark.parametrize("gap", [0.65e-3, 0.25e-3])
@pytest.mark.parametrize("sectors", [1, 2, 4])
def test_the_drop_across_the_gap_is_the_gaps_own(gap, sectors):
    out, r_rot, _ = _solve(gap, sectors)
    V = np.asarray(out["vertices"]); T = np.asarray(out["T_node"]); r = np.hypot(V[:, 0], V[:, 1])
    drop = T[np.abs(r - r_rot) < 1e-7].mean() - T[np.abs(r - R_BORE) < 1e-7].mean()
    exact = Q_ROTOR / L * math.log(R_BORE / r_rot) / (2.0 * math.pi * K_GAP)
    assert drop == pytest.approx(exact, rel=0.005)
    # …and the tie still measures the watts: everything the rotor makes crosses it
    assert out["n_slip_ties"] > 0
    assert out["gap_heat_W"] * sectors == pytest.approx(Q_ROTOR, rel=1e-3)
    assert abs(out["heat_residual_W"]) < 1e-6 * Q_ROTOR


def test_a_quarter_with_its_slip_line_is_the_full_ring():
    """A 4-fold source that is NOT mirror-symmetric about the cuts, on the shape the real mesh has (duplicated slip nodes)."""
    def source(a):
        return 1.0 + 0.9 * np.cos(4 * a - 0.7)
    full, _, r_slip = _solve(0.3e-3, 1, source, nth=240)
    quarter, _, _ = _solve(0.3e-3, 4, source, nth=240)
    assert quarter["cut_condition"] == "periodic"
    Vf, Tf = np.asarray(full["vertices"]), np.asarray(full["T_node"])
    Vq, Tq = np.asarray(quarter["vertices"]), np.asarray(quarter["T_node"])
    off = np.abs(np.hypot(Vq[:, 0], Vq[:, 1]) - r_slip) > 1e-9        # the slip circle itself carries two copies
    d, j = cKDTree(Vf).query(Vq[off])
    assert d.max() < 1e-9
    assert np.abs(Tq[off] - Tf[j]).max() < 1e-4
