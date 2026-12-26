"""The faults the independent check of 26 December 2026 found: each one gave a number that looked good and was not, or said nothing.

Reference values are closed formulas or a beam of its own, never a stored result of the module."""
import json
import math

import numpy as np
import pytest

from motor_ai_sim.structural import analysis, child, setup
from motor_ai_sim.structural.solve import Problem, SolveError

from . import grid
from .grid import STEEL

cq = pytest.importorskip("cadquery")
from .test_structural_pipeline import ALU, compute, pick, read, step, two_blocks  # noqa: E402


def test_the_stress_beside_a_hole_is_not_left_out(tmp_path):
    """A quarter of a strip 100 wide with a hole of 10: Peterson 302 MPa.  The averaged stress left out the hottest mm³ and showed 145 to 268."""
    exact = (3 - 3.14 * .1 + 3.667 * .01 - 1.527e-3) * 100 / .9
    geo = read(tmp_path, step(tmp_path, cq.Workplane("XY").box(100, 50, 5, centered=False).cut(cq.Workplane("XY").circle(5).extrude(5))))
    rollers = [{"kind": "roller", "faces": pick(geo, normal=n, at=(ax, 0.0))} for n, ax in (((-1, 0, 0), 0), ((0, -1, 0), 1), ((0, 0, -1), 2))]
    for size in (8.0, 4.0):
        r, _ = compute(tmp_path, geo, {"bodies": [{"material": STEEL}], "supports": rollers, "modes": 0, "mesh": {"size": size},
                                       "loads": [{"kind": "pressure", "faces": pick(geo, normal=(1, 0, 0)), "mpa": -100.0}]})
        c = r["fine"]["cases"][0]
        assert c["stress"] == pytest.approx(exact, rel=0.03) and c["safety"] == pytest.approx(355 / exact, rel=0.03)
        assert c["edge"] is False and not any(q["mark"] for q in r["two_meshes"])


def test_a_whole_strip_with_a_hole(tmp_path):
    """The same without any support near the hole: only the averaging rule is left."""
    exact = (3 - 3.14 * .1 + 3.667 * .01 - 1.527e-3) * 100 / .9
    geo = read(tmp_path, step(tmp_path, cq.Workplane("XY").box(200, 100, 5).cut(cq.Workplane("XY").circle(5).extrude(5, both=True))))
    r, _ = compute(tmp_path, geo, {"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": pick(geo, normal=(-1, 0, 0), at=(0, -100.0))}], "modes": 0,
                                   "mesh": {"size": 8.0}, "loads": [{"kind": "pressure", "faces": pick(geo, normal=(1, 0, 0), at=(0, 100.0)), "mpa": -100.0}]})
    c = r["fine"]["cases"][0]
    assert c["stress"] == pytest.approx(exact, rel=0.04) and c["edge"] is False


def test_a_roller_that_ends_on_a_flat_face_is_still_left_out():
    """Half of the underside of a block on rollers: at the end of the roller the stress has no end, on a plane of symmetry it is the true one."""
    from motor_ai_sim.structural import solve
    m = grid.box(60, 20, 20, 12, 4, 4)
    edges = solve._edges(m)
    low = np.where(np.abs(m.nodes[m.tris][:, :, 2]).max(axis=1) < 1e-9)[0]
    half = low[m.nodes[m.tris[low]][:, :, 0].max(axis=1) < 30 + 1e-9]
    assert len(solve._roller_rim(edges, low, low, len(m.tris))) == 0
    rim = solve._roller_rim(edges, half, half, len(m.tris))
    assert len(rim) and np.allclose(m.nodes[rim][:, 0], 30)


def test_the_stress_at_a_sharp_inner_edge_is_named_as_such(tmp_path):
    """An L bracket without a radius: the stress has no end, whatever the two meshes say; an outer edge is harmless."""
    geo = read(tmp_path, step(tmp_path, cq.Workplane("XZ").polyline([(0, 0), (60, 0), (60, 10), (10, 10), (10, 60), (0, 60)]).close().extrude(20)))
    raw = {"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": pick(geo, normal=(0, 0, 1), at=(2, 60.0))}], "modes": 0,
           "loads": [{"kind": "force", "faces": pick(geo, normal=(1, 0, 0), at=(0, 60.0)), "vector": [0, 0, -500.0]}]}
    for size in (8.0, 3.0):
        r, _ = compute(tmp_path, geo, {**raw, "mesh": {"size": size}})
        c = r["fine"]["cases"][0]
        assert c["edge"] is True and c["at"][0] == pytest.approx(10, abs=size) and c["at"][2] == pytest.approx(10, abs=size)       # inside the first element
        assert next(q for q in r["two_meshes"] if q["what"] == "stress")["mark"] is True


def test_a_bonded_face_that_is_pulled_is_named(tmp_path):
    """A block that only stands on a plate and is pushed at its top would fall over; the bonded calculation holds it."""
    a = cq.Assembly()
    a.add(cq.Workplane("XY").box(80, 40, 10, centered=(True, True, False)).translate((0, 0, -10)), name="Plate")
    a.add(cq.Workplane("XY").box(40, 20, 60, centered=(True, True, False)), name="Block")
    geo = read(tmp_path, step(tmp_path, a))
    top = pick(geo, normal=(0, 0, 1), at=(2, 60.0))
    raw = {"bodies": [{"material": STEEL}] * 2, "supports": [{"kind": "fixed", "faces": pick(geo, normal=(0, 0, -1), at=(2, -10.0)), "k": [1e6] * 3}], "modes": 1, "mesh": {"size": 6.0},
           "loads": [{"kind": "force", "case": "sideways", "faces": top, "vector": [300, 0, 0]}, {"kind": "force", "case": "down", "faces": top, "vector": [0, 0, -300]}]}
    r, _ = compute(tmp_path, geo, raw)
    side, down = (c["pulls"][0] for c in r["fine"]["cases"])
    assert (side["a"], side["b"]) == (0, 1) and side["area"] == pytest.approx(800, rel=1e-6)
    # bending alone: the pulled half carries M / lever.  The lever is 2/3 of the length for a straight-line stress and pi/4 under a rigid block on a
    # deep base; no stress on the face can give more than the whole length
    assert side["opens"] is True and side["pull_area"] == pytest.approx(.5, abs=.05) and side["pull_n"] == pytest.approx(side["press_n"], rel=1e-6)
    assert 300 * 60 / 40 < side["pull_n"] < 1.03 * 300 * 60 / (40 * 2 / 3)
    # the mean over the pulled half: half of the straight-line edge value 3.375 MPa, or a little less
    assert 450 / 400 * .95 < side["pull_mpa"] < 1.05 * .5 * 300 * 60 * 20 / (20 * 40 ** 3 / 12)
    assert down["opens"] is False and down["press_n"] - down["pull_n"] == pytest.approx(300, rel=1e-6)
    # a bonded joint is stiffer than a real one: the frequency is an upper bound although no support is rigid
    assert r["upper_bound"] == [] and r["bonded"] == [[0, 1]]
    raw["joints"] = [{"a": 0, "b": 1, "k": [1e6, 1e6, 1e6]}]
    r, _ = compute(tmp_path, geo, raw)
    assert r["bonded"] == [] and r["fine"]["cases"][0]["pulls"] == []


def test_a_load_on_a_face_between_two_bodies_is_refused(tmp_path):
    """Such a face is no outer face any more: the pressure acted on nothing and the run ended with a stress of zero."""
    a = cq.Assembly()
    a.add(cq.Workplane("XY").box(40, 20, 10, centered=False), name="One")
    a.add(cq.Workplane("XY").box(40, 20, 10, centered=False).translate((40, 0, 0)), name="Two")
    geo = read(tmp_path, step(tmp_path, a))
    wall, inner, end = pick(geo, normal=(-1, 0, 0), at=(0, 0.0)), pick(geo, normal=(1, 0, 0), at=(0, 40.0)), pick(geo, normal=(1, 0, 0), at=(0, 80.0))
    for load in ({"kind": "pressure", "name": "Fit", "faces": inner, "mpa": 10}, {"kind": "force", "name": "Fit", "faces": inner + end, "vector": [100, 0, 0]}):
        with pytest.raises(child.ChildError, match="Fit: a picked face lies between two bodies that touch"):
            compute(tmp_path, geo, {"bodies": [{"material": STEEL}] * 2, "supports": [{"kind": "fixed", "faces": wall}], "modes": 0, "mesh": {"size": 6.0}, "loads": [load]})


def test_bodies_that_do_not_touch_are_named(tmp_path):
    """A gap of 0.05 mm: both are held, so the calculation runs, but no force goes from one to the other."""
    a = cq.Assembly()
    a.add(cq.Workplane("XY").box(40, 20, 10, centered=False), name="One")
    a.add(cq.Workplane("XY").box(40, 20, 10, centered=False).translate((40.05, 0, 0)), name="Two")
    geo = read(tmp_path, step(tmp_path, a))
    ends = pick(geo, normal=(-1, 0, 0), at=(0, 0.0)) + pick(geo, normal=(1, 0, 0), at=(0, 80.05))
    raw = {"bodies": [{"material": STEEL}, {"material": {**ALU, "yield_mpa": None}}], "supports": [{"kind": "fixed", "faces": ends}], "modes": 1, "mesh": {"size": 6.0},
           "loads": [{"kind": "g", "vector": [0, 0, -1]}]}
    r, _ = compute(tmp_path, geo, raw)
    assert r["apart"] == [[0], [1]] and r["no_yield"] == [1] and r["bonded"] == []
    raw["supports"][0]["faces"] = ends[:1]
    with pytest.raises(child.ChildError, match="Nothing holds the body Two"):
        compute(tmp_path, geo, raw)


def test_two_meshes_that_are_the_same_are_made_different(tmp_path):
    """Elements larger than the strip is wide: both meshes had the same 309 points, every change was 0.0 % and the 7th mode 11 % off."""
    geo = read(tmp_path, step(tmp_path, cq.Workplane("XY").box(400, 20, 4, centered=False)))
    r, meshes = compute(tmp_path, geo, {"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": pick(geo, normal=(-1, 0, 0))}], "modes": 6, "mesh": {"size": 40.0}})
    assert r["same_mesh"] is False and meshes["fine"]["nodes"] >= 1.3 * meshes["coarse"]["nodes"]
    assert all(isinstance(m["change"], float) for m in r["fine"]["modes"])


def test_the_comparison_says_when_it_compares_nothing():
    one = {"nodes": 309, "modes": [{"hz": 20.0}, {"hz": 100.0}], "cases": [{"case": "a", "u": 1.0, "stress": 5.0, "peak": 6.0}]}
    fine = json.loads(json.dumps(one)); fine["nodes"] = 320
    assert analysis.alike(one, fine) and all(q["mark"] for q in analysis.compare(one, fine))
    fine["nodes"] = 900; fine["modes"][1]["hz"] = 90.0
    analysis._modes_checked(one, fine)
    assert [m["mark"] for m in fine["modes"]] == [False, True] and not any(q["mark"] for q in analysis.compare(one, fine))


def test_a_surface_without_a_thickness_is_refused(tmp_path):
    p = tmp_path / "sheet.step"
    cq.exporters.export(cq.Workplane("XY").add(cq.Face.makePlane(20, 20)), str(p))
    with pytest.raises(child.ChildError, match="Surfaces without a thickness"):
        read(tmp_path, p)


@pytest.mark.parametrize("k", [1e-3, 10.0, 100.0])
def test_natural_modes_of_a_part_on_soft_springs(k):
    """A strip that hangs on springs: 6 slow movements and then the modes of a free beam, whatever the springs are.  Very soft springs gave
    frequencies that do not exist, without a word."""
    L, b, h, n = 200.0, 20.0, 10.0, 10
    m = grid.box(L, b, h, 24, 3, 2)
    p = Problem(m, None, grid.setup(supports=[{"kind": "fixed", "name": "S", "faces": [4], "k": [k, k, k]}], modes=n), grid.geometry(m))
    got = p.modes(n)
    # own free-free Timoshenko beam in the soft and in the stiff direction
    ref = sorted(f for w, d in ((b, h), (h, b)) for f in _free_beam(L, w, d)[:2])
    own = [q["hz"] for q in got if q["hz"] > 0.5 * ref[0] and q["share"][3] < .5][:2]
    assert own == pytest.approx(ref[:2], rel=0.02)
    assert max(q["error"] for q in got) < 1e-3
    slow = [q["hz"] for q in got[:6]]
    if k < 1e3:
        along = math.sqrt(k / (L * b * h * 7850e-12)) / 2 / math.pi
        assert min(abs(f / along - 1) for f in slow) < 0.02
    p.free()


def _free_beam(L, w, d, n=60):
    E, G, rho, A, I = 210000.0, 210000 / 2.6, 7850e-12, w * d, w * d ** 3 / 12
    h, N = L / n, n + 1
    K, M = np.zeros((2 * N, 2 * N)), np.zeros((2 * N, 2 * N))
    for e in range(n):
        q = [2 * e, 2 * e + 1, 2 * e + 2, 2 * e + 3]
        B, s = np.array([0, -1 / h, 0, 1 / h]), np.array([-1 / h, -.5, 1 / h, -.5])
        K[np.ix_(q, q)] += E * I * h * np.outer(B, B) + 5 / 6 * G * A * h * np.outer(s, s)
        c = h / 6 * np.array([[2, 1], [1, 2]])
        M[np.ix_(q[::2], q[::2])] += rho * A * c; M[np.ix_(q[1::2], q[1::2])] += rho * I * c
    from scipy.linalg import eigh
    f = np.sqrt(np.maximum(eigh(K, M, eigvals_only=True), 0)) / 2 / math.pi
    return [v for v in f if v > 1.0]
