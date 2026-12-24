"""Loss in metal the 2-D mesh does not contain: a tube on the stator, a cover beside the rotor's ends.

Two aluminium parts of a built motor were in no result: nothing said so, and a
reader took the missing line for zero.  Now a described part has its own line
(an estimate from the solved field) and a part that is not described reads
"not computed", with what an aluminium part would take beside it.
"""
import json
import math

import numpy as np
import pytest

from motor_ai_sim.simulation import stray_losses as S

MU0 = 4e-7 * math.pi


# ── the wall ─────────────────────────────────────────────────────────────────

def _wall_by_field(f, s, t, x):
    """Loss per area at H = 1 A/m from the field inside the wall (E = a e^-gz + b e^gz), not from its impedance."""
    g = (1 + 1j) * math.sqrt(math.pi * f * MU0 * s)
    # H(z) = (g / (j w mu0)) (a e^-gz - b e^gz); H(0) = 1; E(t) = j x H(t) (open: H(t) = 0)
    y = g / (1j * 2 * math.pi * f * MU0)
    e = np.exp(-g * t)
    A = np.array([[y, -y], [y * e, -y / e] if math.isinf(x) else [e * (1 - 1j * x * y), (1 + 1j * x * y) / e]])
    a, b = np.linalg.solve(A, np.array([1.0, 0.0]))
    z = np.linspace(0.0, t, 20001)
    E = a * np.exp(-g * z) + b * np.exp(g * z)
    q = 0.5 * s * np.abs(E) ** 2
    return float(np.sum(0.5 * (q[1:] + q[:-1])) * (z[1] - z[0]))


@pytest.mark.parametrize("wall_mm", [0.5, 2.0, 4.0, 8.0])
@pytest.mark.parametrize("x", [math.inf, 6.2e-5, 0.0])
def test_the_wall_resistance_is_the_loss_inside_the_wall(wall_mm, x):
    f, s = 783.3, 2.1e7
    want = _wall_by_field(f, s, wall_mm * 1e-3, x)
    assert 0.5 * S.wall_resistance(f, s, wall_mm * 1e-3, x) == pytest.approx(want, rel=1e-5)


def test_the_limits_of_the_wall():
    f, s = 783.3, 2.1e7
    d = math.sqrt(1 / (math.pi * f * MU0 * s))
    assert S.wall_resistance(f, s) == pytest.approx(1 / (s * d))
    assert S.wall_resistance(f, s, 20 * d) == pytest.approx(1 / (s * d), rel=1e-6)
    # the current of a thin wall carries all of H: 1 / (sigma t), MORE than a thick wall
    assert S.wall_resistance(f, s, 0.05 * d) == pytest.approx(1 / (s * 0.05 * d), rel=1e-3)
    assert S.wall_resistance(f, s, 0.5 * d) > 1.5 * S.wall_resistance(f, s)
    assert S.wall_resistance(0.0, s, 1e-3) == 0.0 and S.wall_resistance(f, s, 0.0) == 0.0


# ── the back of the yoke ─────────────────────────────────────────────────────

R = 0.1
BH = [(0.0, 0.0), (1000.0, 1.0), (5000.0, 1.5)]


def _ring(n=24):
    """``n`` triangles with an edge on the back circle and ``n`` that touch it with one corner only."""
    a = np.linspace(0, math.pi / 6, n + 1)
    o = np.stack([R * np.cos(a), R * np.sin(a)]); i = 0.98 * o
    T1 = np.stack([o[:, :-1], o[:, 1:], i[:, :-1]], axis=1)
    T2 = np.stack([i[:, :-1], i[:, 1:], o[:, 1:]], axis=1)
    return np.concatenate([T1, T2], axis=2)


def _history(tri, amp, frames=48, radial=False):
    c = tri.mean(axis=1); r = np.hypot(*c)
    u = c / r if radial else np.stack([-c[1], c[0]]) / r
    w = amp * np.cos(2 * math.pi * np.arange(frames) / frames)
    return w[:, None] * u[0], w[:, None] * u[1]


def test_the_field_on_the_back_is_the_tangential_field_of_the_iron():
    tri = _ring()
    f = S.yoke_back_field(*_history(tri, 0.8), tri, BH)
    assert f["H"].shape == (24, 24)                       # 48 frames, the 24 elements with an edge on the circle
    assert f["radius_m"] == pytest.approx(R)
    assert f["H"][0] == pytest.approx(800.0, rel=1e-6)    # 0.8 T on the straight part of the curve
    assert np.abs(f["H"][1:]).max() < 1e-6
    assert f["len_m"].sum() == pytest.approx(R * math.pi / 6, rel=1e-3)
    assert np.abs(S.yoke_back_field(*_history(tri, 0.8, radial=True), tri, BH)["H"]).max() < 1e-6


def test_a_tube_has_its_line_and_no_tube_is_not_zero():
    tri = _ring(); f = S.yoke_back_field(*_history(tri, 0.8), tri, BH)
    kw = dict(f_elec_hz=783.3, pole_pairs=10, stack_length_m=0.05)
    none = S.stator_tube_loss(f, **kw)
    assert none["status"] == "not computed" and none["W"] is None and "wall" in none["reason"]
    thick = 2 * math.pi * R * 0.05 * 0.5 * S.wall_resistance(783.3, S.SIGMA_AL_WALL) * 800.0 ** 2
    assert none["if_aluminium_W"]["thick"] == pytest.approx(thick, rel=5e-3)
    assert none["if_aluminium_W"]["2 mm"] > none["if_aluminium_W"]["thick"]
    got = S.stator_tube_loss(f, tube={"wall_mm": 2.0}, **kw)
    assert got["status"] == "estimate" and got["W"] == pytest.approx(none["if_aluminium_W"]["2 mm"], rel=5e-3)
    # two electrical periods in the window: the same field, the same loss
    X, Y = _history(tri, 0.8)
    two = S.yoke_back_field(np.concatenate([X, X]), np.concatenate([Y, Y]), tri, BH)
    assert S.stator_tube_loss(two, n_periods=2, tube={"wall_mm": 2.0}, **kw)["W"] == pytest.approx(got["W"], rel=1e-6)
    for wall in (0, -1, None, "x", float("nan")):
        bad = S.stator_tube_loss(f, tube={"wall_mm": wall}, **kw)
        assert bad["status"] == "not computed" and bad["W"] is None and bad["reason"]


# ── the ends of the rotor ────────────────────────────────────────────────────

#: a 24s20p rotor, 200 mm: magnets from 55.15 to 71.75 mm, 0.9 of the circumference at the bottom, 0.45 at the top
_r = np.linspace(55.15e-3, 71.75e-3, 13); _r = 0.5 * (_r[1:] + _r[:-1])
POLES = {"pole_pairs": 10, "r_m": _r, "fill": np.interp(_r, [55.15e-3, 58.65e-3, 71.75e-3], [0.9, 0.9, 0.45]),
         "potential_A": 1198.0, "r_rotor_m": 72.55e-3, "r_bore_m": 73.2e-3}
#: mm from the end face -> W in one thick wall of 2.7e7 S/m at 783 Hz, from the application's own 3-D field
FIELD_3D = {5: 518.7, 8: 176.3, 10: 81.0, 12: 46.2, 15: 15.5, 20: 2.7}


def test_the_end_field_is_the_one_of_the_3d_solution():
    s = S.end_face_spectrum(POLES, 5e-3)
    for mm, want in FIELD_3D.items():
        got = S.end_face_loss_W(s, potential_A=1198.0, f_elec_hz=783.3, gap_m=mm * 1e-3, sigma=2.7e7)
        assert 0.85 < got / want < 1.25, (mm, got, want)


def test_without_the_distance_the_end_loss_is_not_computed():
    none = S.end_metal_loss(POLES, f_elec_hz=783.3)
    assert none["status"] == "not computed" and none["W"] is None and "distance" in none["reason"]
    row = list(none["if_aluminium_on_both_ends_W"].values())
    assert row == sorted(row, reverse=True) and row[0] > 50 * row[-1] > 0      # it dies out within a pole pitch
    for gap in (0, -3, "x", [None, None], [12, -1]):
        bad = S.end_metal_loss(POLES, f_elec_hz=783.3, metal={"gap_mm": gap})
        assert bad["status"] == "not computed" and bad["W"] is None and bad["reason"], gap
    both = S.end_metal_loss(POLES, f_elec_hz=783.3, metal={"gap_mm": 10})
    assert both["status"] == "estimate" and both["W"] == pytest.approx(none["if_aluminium_on_both_ends_W"]["10 mm"], rel=5e-3)
    one = S.end_metal_loss(POLES, f_elec_hz=783.3, metal={"gap_mm": [10, None]})
    assert one["W"] == pytest.approx(0.5 * both["W"], rel=1e-3) and one["W_per_end"][1] == 0.0
    far = S.end_metal_loss(None, f_elec_hz=783.3, metal={"gap_mm": 10}, why_not="no poles here")
    assert far["status"] == "not computed" and far["W"] is None and far["reason"] == "no poles here"


def _magnets(radial=False, b=0.0, hc=9e5, h=6e-3, r0=0.05, r1=0.07, n=20):
    """One rectangular magnet of thickness ``h`` on the x axis, magnetised across it, as 2 n triangles."""
    x = np.linspace(r0, r1, n + 1); lo, hi = np.full(n + 1, -h / 2), np.full(n + 1, h / 2)
    A = np.stack([np.stack([x[:-1], lo[:-1]]), np.stack([x[1:], lo[1:]]), np.stack([x[:-1], hi[:-1]])], axis=1)
    B = np.stack([np.stack([x[1:], lo[1:]]), np.stack([x[1:], hi[1:]]), np.stack([x[:-1], hi[:-1]])], axis=1)
    tri = np.concatenate([A, B], axis=2); m = tri.shape[2]
    u = (1.0, 0.0) if radial else (0.0, 1.0)
    return dict(bx=np.full(m, b * u[0]), by=np.full(m, b * u[1]), hcx=np.full(m, hc * u[0]), hcy=np.full(m, hc * u[1]),
                mu_r=1.05, areas=np.full(m, 0.5 * h * (r1 - r0) / n), tri_xy=tri, pole_pairs=10, n_sectors=20,
                r_rotor_m=r1, r_bore_m=r1 + 6e-4)


def test_the_pole_potential_is_half_the_magnets_mmf():
    p = S.spoke_poles(**_magnets())
    assert p["potential_A"] == pytest.approx(0.5 * 9e5 * 6e-3, rel=1e-2)          # no B: H = Hc over 6 mm
    want = 20 * 6e-3 / (2 * math.pi * p["r_m"])                                   # 20 magnets of 6 mm on the circle
    assert p["fill"] == pytest.approx(want, rel=0.03)
    half = S.spoke_poles(**_magnets(b=0.5 * MU0 * 1.05 * 9e5))                    # B = half of Br
    assert half["potential_A"] == pytest.approx(0.5 * p["potential_A"], rel=1e-6)
    with pytest.raises(ValueError, match="spoke"):
        S.spoke_poles(**_magnets(radial=True))


def test_a_window_without_harmonics_says_so():
    tri = _ring(); X, Y = _history(tri, 0.8, frames=2)
    m = _magnets()
    kw = dict(iron_tri=tri, iron_bh=BH, magnet_tri=m["tri_xy"], magnet_hcx=m["hcx"], magnet_hcy=m["hcy"],
              magnet_areas=m["areas"], magnet_mu_r=1.05, r_rotor_m=0.07, r_bore_m=0.0706, pole_pairs=10, n_sectors=20,
              stack_length_m=0.05, stator_tube={"wall_mm": 2}, end_metal={"gap_mm": 10})
    few = S.losses_outside_the_mesh(iron_x=X, iron_y=Y, magnet_x=[m["bx"]] * 2, magnet_y=[m["by"]] * 2, f_elec_hz=783.3, **kw)
    X, Y = _history(tri, 0.8)
    M = dict(magnet_x=[m["bx"]] * 48, magnet_y=[m["by"]] * 48)
    still = S.losses_outside_the_mesh(iron_x=X, iron_y=Y, f_elec_hz=0.0, **M, **kw)
    for rep, word in ((few, "positions"), (still, "stands still")):
        for part in ("stator_tube", "end_metal"):
            assert rep[part]["status"] == "not computed" and rep[part]["W"] is None and word in rep[part]["reason"]
    good = S.losses_outside_the_mesh(iron_x=X, iron_y=Y, f_elec_hz=783.3, **M, **kw)
    assert all(b["status"] == "estimate" and b["W"] > 0 for b in good.values())
    # nothing in the estimate can stop a run: a rotor without magnets, a stator without iron
    kw.update(iron_tri=np.zeros((2, 3, 0)), magnet_tri=np.zeros((2, 3, 0)))
    gone = S.losses_outside_the_mesh(iron_x=np.zeros((48, 0)), iron_y=np.zeros((48, 0)), f_elec_hz=783.3, magnet_x=[], magnet_y=[], **kw)
    assert "iron" in gone["stator_tube"]["reason"] and "magnets" in gone["end_metal"]["reason"]


# ── in the solver ────────────────────────────────────────────────────────────

@pytest.mark.slow
def test_the_solver_reports_both_and_adds_only_what_is_described():
    """Two solves of the public 30 mm machine, without and with the two parts."""
    pytest.importorskip("skfem")
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.simulation import fem_solver_2d as F
    from tests import test_physics_regression as T

    def solve(**kw):
        F._SB_WARM_CACHE.clear()
        set_request_materials(json.loads(json.dumps(T.OVERRIDE)))
        tok = F._NO_WARM_CACHE_CTX.set(True)
        try:
            return F.fem_transient_sliding_band(geo_override=dict(T.GEO_30MM), rpm=T.RPM, connection=T.CONNECTION,
                                                end_winding_factor=T.K_END, **dict(T.CASES["p2_load"], **kw))
        finally:
            F._NO_WARM_CACHE_CTX.reset(tok)
            set_request_materials(None)
            F._SB_WARM_CACHE.clear()

    base = solve()
    rep = base["losses_outside_mesh"]
    for part in ("stator_tube", "end_metal"):
        assert rep[part]["status"] == "not computed" and rep[part]["W"] is None and rep[part]["reason"]
    assert rep["stator_tube"]["if_aluminium_W"]["thick"] > 0.0
    got = solve(stator_tube={"wall_mm": 2.0}, end_metal={"gap_mm": 2.0})
    new = got["losses_outside_mesh"]
    extra = sum(b["W"] for b in new.values())
    assert all(b["status"] == "estimate" for b in new.values()) and extra > 0.0
    # in the loss and off the shaft, and nowhere else
    assert got["P_loss_total_avg_W"] - base["P_loss_total_avg_W"] == pytest.approx(extra, abs=2e-3)
    assert base["P_mech_avg_W"] - got["P_mech_avg_W"] == pytest.approx(extra, abs=1e-6)
    assert np.asarray(got["P_loss_total_W"]) - np.asarray(base["P_loss_total_W"]) == pytest.approx(extra, abs=1e-6)
    assert got["P_airgap_W"] == base["P_airgap_W"] and got["P_fe_avg_W"] == base["P_fe_avg_W"]
