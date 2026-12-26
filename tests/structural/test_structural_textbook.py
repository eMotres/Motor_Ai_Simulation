"""The strength kernel against the textbook: every number within 2 % (most within 0.5 %)."""
import math

import numpy as np
import pytest

from motor_ai_sim.structural import fem
from motor_ai_sim.structural.solve import Problem, SolveError

from . import grid

E, NU, RHO = 210000.0, 0.3, 7850e-12


def near(value, exact, rel):
    print("computed %.6g  exact %.6g  %+.2f %%" % (value, exact, 100 * (value / exact - 1)))
    assert value == pytest.approx(exact, rel=rel)


def vm_at(problem, r, point):
    i = np.argmin(np.linalg.norm(problem.mesh.nodes[r["node"]] - np.asarray(point, float), axis=1))
    return float(r["vm"][i])


def test_cantilever_deflection_stress_and_first_modes():
    L, b, h, F = 200.0, 20.0, 10.0, 100.0
    m = grid.box(L, b, h, 40, 4, 3)
    p = Problem(m, None, grid.setup(supports=[{"kind": "fixed", "name": "S", "faces": [0]}], modes=3,
                                    loads=[{"kind": "force", "faces": [1], "vector": [0, 0, -F]}]), grid.geometry(m))
    c = p.static()[0]
    I, A, G = b * h ** 3 / 12, b * h, E / 2 / (1 + NU)
    tip = np.where(np.abs(m.nodes[:, 0] - L) < 1e-9)[0]
    near(-c["u"].reshape(-1, 3)[tip, 2].mean(), F * L ** 3 / 3 / E / I + F * L / (5 / 6 * G * A), 0.01)
    s = p.stresses(c["u"], c["dT"], 1.0)
    near(vm_at(p, s, (L / 2, b / 2, h)), F * (L / 2) * (h / 2) / I, 0.01)
    assert c["balance"] < 1e-6
    near(c["reactions"][0]["force"][2], F, 1e-6)
    f = p.modes(3)
    k = 1.875104 ** 2 / 2 / math.pi / L ** 2
    near(f[0]["hz"], k * math.sqrt(E * I / RHO / A), 0.01)
    near(f[1]["hz"], k * math.sqrt(E * h * b ** 3 / 12 / RHO / A), 0.02)         # the stiff direction: the slender-beam value is an upper one
    assert np.argmax(f[0]["share"][:3]) == 2 and np.argmax(f[1]["share"][:3]) == 1
    assert max(x["error"] for x in f) < 1e-3
    near(p.mass()[0], RHO * L * A, 1e-6)
    p.free()


def test_plate_with_a_hole():
    """A quarter of a strip, width 100, hole 20, pulled: Peterson's factor on the net section."""
    a, W, L, t = 10.0, 50.0, 100.0, 1.0
    nr, nt = 22, 24
    s = np.linspace(0, 1, nr + 1) ** 1.8
    th = np.linspace(0, math.pi / 2, nt + 1)
    xs = []
    for q in s:
        for w in th:
            c, d = math.cos(w), math.sin(w)
            R = min(L / max(c, 1e-12), W / max(d, 1e-12))
            xs += [[(a + q * (R - a)) * c, (a + q * (R - a)) * d, z] for z in (0.0, t)]
    # the corner of the strip must be a line of the grid
    T, _ = grid.block(nr, nt, 1)
    X = np.array(xs)
    corner = math.atan2(W, L)
    j = int(np.argmin(np.abs(th - corner)))
    for i, q in enumerate(s):
        for k in (0, 1):
            ang = th[j]
            tgt = np.array([L, W]) * q + (1 - q) * a * np.array([math.cos(ang), math.sin(ang)])
            X[(i * (nt + 1) + j) * 2 + k, :2] = tgt

    def curve(mid, p, q):
        r1, r2 = np.hypot(p[:, 0], p[:, 1]), np.hypot(q[:, 0], q[:, 1])
        on = (np.abs(r1 - a) < 1e-9) & (np.abs(r2 - a) < 1e-9)
        r = np.hypot(mid[on, 0], mid[on, 1])
        mid[on, :2] *= (a / r)[:, None]
        return mid
    m = grid.quadratic(X, T, curve=curve)
    c = m.nodes[m.tris[:, :3]]
    for f, (ax, v) in enumerate(((0, 0.0), (0, L), (1, 0.0), (1, W), (2, 0.0), (2, t))):
        m.tri_face[(np.abs(c[:, :, ax] - v) < 1e-9).all(axis=1)] = f
    p = Problem(m, None, grid.setup(supports=[{"kind": "roller", "name": "x", "faces": [0]}, {"kind": "roller", "name": "y", "faces": [2]},
                                              {"kind": "roller", "name": "z", "faces": [4]}],
                                    loads=[{"kind": "pressure", "faces": [1], "mpa": -10.0}]), grid.geometry(m))
    r = p.static()[0]
    st = p.stresses(r["u"], r["dT"], 0.01)
    x = 2 * a / (2 * W)
    near(vm_at(p, st, (0, a, 0)), (3 - 3.14 * x + 3.667 * x ** 2 - 1.527 * x ** 3) * 10.0 / (1 - x), 0.02)
    p.free()


def ring(ri, ro, h, nr, nz, nt=48):
    """A full ring; faces 0 bore, 1 outside, 2 z=0, 3 z=h."""
    r = np.linspace(ri, ro, nr + 1)
    T, _ = grid.block(nr, nt, nz)
    X = grid.points(r, 2 * math.pi * np.arange(nt + 1) / nt, np.linspace(0, h, nz + 1))
    P = np.stack([X[:, 0] * np.cos(X[:, 1]), X[:, 0] * np.sin(X[:, 1]), X[:, 2]], axis=1)
    idx = np.arange(len(P)).reshape(nr + 1, nt + 1, nz + 1)
    same = np.arange(len(P)); same[idx[:, nt].ravel()] = idx[:, 0].ravel()
    used, inv = np.unique(same, return_inverse=True)

    def curve(mid, p, q):
        rp, rq, rm = (np.hypot(v[:, 0], v[:, 1]) for v in (p, q, mid))
        mid[:, :2] *= ((rp + rq) / 2 / rm)[:, None]
        return mid
    m = grid.quadratic(P[used], inv[T], curve=curve)
    c = m.nodes[m.tris]
    rr = np.hypot(c[..., 0], c[..., 1])
    for f, hit in enumerate((np.abs(rr - ri) < 1e-6, np.abs(rr - ro) < 1e-6, np.abs(c[..., 2]) < 1e-9, np.abs(c[..., 2] - h) < 1e-9)):
        m.tri_face[hit.all(axis=1)] = f
    return m


def test_thick_ring_under_inside_pressure():
    a, b, q = 30.0, 60.0, 50.0
    m = ring(a, b, 10.0, 8, 2)
    # held on one end face across it only; three soft points would be needed for the rest, so the face stands on weak springs too
    p = Problem(m, None, grid.setup(supports=[{"kind": "fixed", "name": "soft", "faces": [2], "k": [1.0, 1.0, 1.0]}],
                                    loads=[{"kind": "pressure", "faces": [0], "mpa": q}]), grid.geometry(m))
    r = p.static()[0]
    n = m.nodes
    bore = np.abs(np.hypot(n[:, 0], n[:, 1]) - a) < 1e-6
    u = r["u"].reshape(-1, 3)
    near((u[bore, 0] * n[bore, 0] + u[bore, 1] * n[bore, 1]).mean() / a, q * a / E * ((a * a + b * b) / (b * b - a * a) + NU), 0.005)
    st = p.stresses(r["u"], r["dT"], 1.0)
    hoop, radial = q * (a * a + b * b) / (b * b - a * a), -q
    near(vm_at(p, st, (a, 0, 5)), math.sqrt(hoop ** 2 - hoop * radial + radial ** 2), 0.02)
    p.free()


def test_simply_supported_plate():
    a, h, q = 200.0, 4.0, 0.02
    m = grid.box(a, a, h, 20, 20, 1)
    s = grid.setup(supports=[{"kind": "slide", "name": "x", "faces": [0, 1], "free": [1, 0, 0]}, {"kind": "slide", "name": "y", "faces": [2, 3], "free": [0, 1, 0]}],
                   loads=[{"kind": "pressure", "faces": [5], "mpa": q}], modes=1)
    p = Problem(m, None, s, grid.geometry(m))
    r = p.static()[0]
    D = E * h ** 3 / 12 / (1 - NU ** 2)
    i = int(np.argmin(np.linalg.norm(m.nodes - [a / 2, a / 2, h / 2], axis=1)))
    near(-r["u"].reshape(-1, 3)[i, 2], 0.0040624 * q * a ** 4 / D, 0.02)
    st = p.stresses(r["u"], r["dT"], 1.0)
    near(vm_at(p, st, (a / 2, a / 2, 0)), 6 * 0.04789 * q * a ** 2 / h ** 2, 0.02)
    near(p.modes(1)[0]["hz"], math.pi / a ** 2 * math.sqrt(D / RHO / h), 0.02)
    p.free()


def test_heat():
    """A free part grows without stress; one held at both ends carries E·alpha·dT."""
    m = grid.box(50, 10, 10, 10, 2, 2)
    heat = [{"kind": "temperature", "dT": 100.0}]
    p = Problem(m, None, grid.setup(loads=heat, supports=[{"kind": "roller", "name": n, "faces": [f]} for n, f in (("x", 0), ("y", 2), ("z", 4))]), grid.geometry(m))
    r = p.static()[0]
    near(r["u"].reshape(-1, 3)[:, 0].max(), 50 * 12e-6 * 100, 1e-6)
    assert p.stresses(r["u"], r["dT"], 1.0)["vm"].max() < 1e-6
    assert r["balance"] < 1e-6                                      # nothing is put on from outside: not noise over noise
    p.free()
    p = Problem(m, None, grid.setup(loads=heat, supports=[{"kind": "roller", "name": n, "faces": f} for n, f in (("x", [0, 1]), ("y", [2]), ("z", [4]))]), grid.geometry(m))
    r = p.static()[0]
    near(p.stresses(r["u"], r["dT"], 1.0)["vm"].max(), E * 12e-6 * 100, 1e-6)
    assert r["balance"] < 1e-6                                      # nothing is put on from outside: not noise over noise
    p.free()


@pytest.mark.parametrize("link", ["rigid", "spread"])
def test_a_remote_mass_at_the_end_of_a_light_beam(link):
    L, b, h, M = 200.0, 20.0, 10.0, 5.0
    m = grid.box(L, b, h, 30, 4, 3)
    s = grid.setup(supports=[{"kind": "fixed", "name": "S", "faces": [0]}], modes=1, cases=["g"], loads=[{"kind": "g", "case": "g", "vector": [0, 0, -1]}],
                   masses=[{"name": "M", "faces": [1], "kg": M, "inertia": [0.0, 1e-4, 1e-4], "centre": [L + 50, b / 2, h / 2], "link": link}])
    s["bodies"][0]["material"]["rho"] = 1e-3
    p = Problem(m, None, s, grid.geometry(m))
    I, k = b * h ** 3 / 12, 0.0
    # the end of the beam moves by F and by the moment F·50: stiffness of the point 50 mm further out
    e = 50.0
    k = 1 / (L ** 3 / 3 + e * L ** 2 + e * e * L) * E * I
    r = p.static()[0]
    near(r["applied"]["force"][2], -M * 9.80665, 1e-4)
    near(-r["reactions"][0]["force"][2], -M * 9.80665, 1e-4)
    assert r["balance"] < 1e-6
    near(p.modes(1)[0]["hz"], math.sqrt(k / (M * 1e-3)) / 2 / math.pi, 0.02)
    total, c, J, _ = p.mass()
    near(total * 1000, M, 1e-4)
    assert c[0] == pytest.approx(L + 50, abs=0.1)
    p.free()


def test_elastic_support_and_elastic_joint():
    """A stiff block on springs, and two blocks with a spring joint between them: springs in a row."""
    k = 2000.0
    m = grid.box(20, 20, 20, 4, 4, 4, bodies=lambda i: (i >= 2).astype(int))
    geo = grid.geometry(m, ("Left", "Right"))
    stiff = {**grid.STEEL, "E": 2e6}
    s = grid.setup(bodies=[{"material": stiff}, {"material": stiff}], supports=[{"kind": "fixed", "name": "S", "faces": [0], "k": [k, k, k]}], modes=1,
                   loads=[{"kind": "force", "faces": [1], "vector": [100.0, 0, 0]}])
    p = Problem(m, None, s, geo)
    r = p.static()[0]
    end = np.abs(p.mesh.nodes[:, 0] - 20) < 1e-9
    near(r["u"].reshape(-1, 3)[end, 0].mean(), 100 / k, 0.01)
    near(r["reactions"][0]["force"][0], -100.0, 1e-6)
    p.free()
    s["joints"] = [{"name": "J", "a": 0, "b": 1, "k": [500.0, 500.0, 500.0]}]
    p = Problem(m, None, s, geo)
    assert p.mesh.n == m.n + 81
    r = p.static()[0]
    near(r["u"].reshape(-1, 3)[np.abs(p.mesh.nodes[:, 0] - 20) < 1e-9, 0].mean(), 100 / k + 100 / 500, 0.01)
    near(abs(r["joints"][0]["force"][0]), 100.0, 1e-5)
    assert r["balance"] < 1e-6
    p.free()


def test_bodies_that_meet_at_an_edge_stay_joined_where_they_are_bonded():
    """Three blocks in a row of an L: the joint is only between two of them, the third one holds both."""
    m = grid.box(20, 20, 10, 4, 4, 2, bodies=lambda i: (i >= 2).astype(int))
    c = m.nodes[m.tets[:, :4]].mean(axis=1)
    body = m.body.copy(); body[c[:, 1] > 10] = 2
    m = fem.TetMesh(m.nodes, m.tets, body, m.tris, m.tri_face)
    stiff = [{"material": dict(grid.STEEL)} for _ in range(3)]
    s = grid.setup(bodies=stiff, supports=[{"kind": "fixed", "name": "S", "faces": [0]}], loads=[{"kind": "force", "faces": [1], "vector": [0, 100.0, 0]}],
                   joints=[{"name": "J", "a": 0, "b": 1, "k": [0.0, 0.0, 0.0]}])
    p = Problem(m, None, s, grid.geometry(m, ("A", "B", "C")))
    lost = p.mesh.n - m.n
    face = (np.abs(m.nodes[:, 0] - 10) < 1e-9) & (m.nodes[:, 1] < 10 + 1e-9)
    edge = face & (np.abs(m.nodes[:, 1] - 10) < 1e-9)
    assert lost == int(face.sum() - edge.sum())
    assert p.static()[0]["balance"] < 1e-6
    p.free()


def test_a_part_that_can_still_move_is_refused_and_named():
    m = grid.box(40, 10, 10, 8, 2, 2)
    with pytest.raises(SolveError, match="can still move along [YZ]|can still turn about"):
        Problem(m, None, grid.setup(supports=[{"kind": "roller", "name": "S", "faces": [0]}], modes=1), grid.geometry(m))
    two = grid.box(40, 10, 10, 8, 2, 2, bodies=lambda i: (i >= 4).astype(int))
    s = grid.setup(bodies=[{"material": dict(grid.STEEL)}] * 2, supports=[{"kind": "fixed", "name": "S", "faces": [0]}], modes=1,
                   joints=[{"name": "J", "a": 0, "b": 1, "k": [0.0, 0.0, 0.0]}])
    with pytest.raises(SolveError, match="Nothing holds the body Loose"):
        Problem(two, None, s, grid.geometry(two, ("Held", "Loose")))
