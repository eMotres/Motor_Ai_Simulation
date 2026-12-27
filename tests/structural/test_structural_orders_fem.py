"""Engine orders on a small box without a mesher: the soft support gives lower modes, and a run without an excitation carries nothing new."""
import numpy as np
import pytest

from motor_ai_sim.structural import analysis, orders
from motor_ai_sim.structural.solve import Problem

from . import grid

K = 2000.0                      # N/mm behind the support
EXC = {"orders": [2, 4, 6, 8], "rpm_min": 500, "rpm_max": 1500, "working": [1200, 1400], "margin_pct": 10}      # 8 x 1500 / 60 / 0.9 = 222 Hz: three modes are enough


def stiff_block():
    m = grid.box(40, 20, 20, 6, 3, 3)
    stiff = {**grid.STEEL, "E": 2e6}                                # the block is far stiffer than its springs: the modes are those of springs
    return m, grid.setup(bodies=[{"material": stiff}], modes=3, mesh={"size": 5.0}, supports=[{"kind": "fixed", "name": "S", "faces": [0], "k": [K, K, K]}],
                         loads=[{"kind": "force", "faces": [1], "vector": [10.0, 0, 0]}])


def save(folder, m):
    for name in ("coarse", "fine"):
        np.savez(folder / (name + ".npz"), nodes=m.nodes, tets=m.tets, body=m.body, tris=m.tris, tri_face=m.tri_face, tri_seat=np.full(len(m.tris), -1))


def test_the_soft_set_up_replaces_k_and_nothing_else():
    m, s = stiff_block()
    assert analysis.soft_setup(s) is None
    s["supports"][0]["k_soft"] = [K / 4] * 3
    soft = analysis.soft_setup(s)
    assert soft["supports"][0]["k"] == [K / 4] * 3 and "k_soft" not in soft["supports"][0]
    assert s["supports"][0]["k"] == [K] * 3 and soft["modes"] == s["modes"]


def test_a_softer_support_gives_lower_modes(tmp_path):
    m, s = stiff_block()
    s["supports"][0]["k_soft"] = [K / 4] * 3
    s["excitation"] = dict(EXC, name="Engine A")
    save(tmp_path, m)
    r = analysis.run(tmp_path, grid.geometry(m), s)
    stiff, soft = [q["hz"] for q in r["fine"]["modes"]], [q["hz"] for q in r["soft"]["modes"]]
    assert len(soft) == len(stiff) == 3 and all(a < b for a, b in zip(soft, stiff))
    # springs in a row: a quarter of the stiffness, half of the frequency
    assert [a / b for a, b in zip(soft, stiff)] == pytest.approx([0.5] * 3, rel=0.03)
    assert set(r["soft"]["modes"][0]) == {"hz", "share", "error"}
    t = r["orders"]
    assert t["two_supports"] is True and t["modes"] == 3
    # the table is the one of the stored modes, so a later change of the excitation gives the same numbers
    assert t == orders.from_result(r, s["excitation"])
    # the soft support on both meshes; here they are the same mesh, which proves nothing: no speed is clear
    assert len(r["soft"]["coarse"]) == 3 and [q["hz"] for q in r["soft"]["coarse"]] == pytest.approx(soft, rel=1e-6)
    assert r["same_mesh"] is True and [q["what"] for q in t["missing"]] == ["same_mesh"] and t["clear"] == []
    assert (tmp_path / "fields.bin").is_file()


def test_a_run_without_an_excitation_has_no_new_key(tmp_path):
    m, s = stiff_block()
    save(tmp_path, m)
    r = analysis.run(tmp_path, grid.geometry(m), s)
    assert "orders" not in r and "soft" not in r
    s["excitation"] = dict(EXC)                                     # an excitation without a soft stiffness: a table of one set, no second computation
    r2 = analysis.run(tmp_path, grid.geometry(m), s)
    assert "soft" not in r2 and r2["orders"]["two_supports"] is False
    assert set(r2) - {"orders"} == set(r)
    assert r2["fine"]["modes"] == r["fine"]["modes"]                  # the modes themselves are the same run of numbers


def test_a_run_without_an_excitation_asks_for_exactly_the_modes_of_the_set_up(tmp_path, monkeypatch):
    m, s = stiff_block()
    save(tmp_path, m)
    asked = []
    real = Problem.modes

    def spy(self, count, *a, **kw):
        asked.append(count)
        return real(self, count, *a, **kw)
    monkeypatch.setattr(Problem, "modes", spy)
    r = analysis.run(tmp_path, grid.geometry(m), s)
    assert asked == [3, 3] and len(r["fine"]["modes"]) == len(r["coarse"]["modes"]) == 3


def test_the_modes_grow_until_the_highest_order_is_reached(tmp_path, monkeypatch):
    """One mode asked for, order 8 at 9000 rpm needs 8 x 9000 / 60 = 1200 Hz: the count doubles on the same factorisation, both meshes end with the same number."""
    m, s = stiff_block()
    s["modes"] = 1
    s["excitation"] = {"orders": [8], "off": [], "rpm_min": 1000, "rpm_max": 9000, "working": [3000], "margin_pct": 0}
    save(tmp_path, m)
    asked = []
    real = Problem.modes

    def spy(self, count, *a, **kw):
        asked.append(count)
        return real(self, count, *a, **kw)
    monkeypatch.setattr(Problem, "modes", spy)
    r = analysis.run(tmp_path, grid.geometry(m), s)
    n = len(r["fine"]["modes"])
    assert n > 1 and n <= analysis.MAX_MODES and len(r["coarse"]["modes"]) == n
    assert r["fine"]["modes"][-1]["hz"] >= 1200 or n == analysis.MAX_MODES
    assert asked[0] == 1 and max(asked) > 1
    assert r["orders"]["modes"] == n and r["orders"]["needed_hz"] == pytest.approx(1200.0 / 0.9)
    # the orders that are switched off are not needed: order 2 only (300 Hz) is met by the first modes
    s["excitation"]["orders"], s["excitation"]["off"] = [2, 8], [8]
    r2 = analysis.run(tmp_path, grid.geometry(m), s)
    assert len(r2["fine"]["modes"]) < n and r2["orders"]["needed_hz"] == pytest.approx(300.0 / 0.9)
    # a soft stiffness: the soft modes are computed first and their count is the count of both meshes
    s["excitation"]["orders"], s["excitation"]["off"] = [8], []
    s["supports"][0]["k_soft"] = [K / 4] * 3
    r3 = analysis.run(tmp_path, grid.geometry(m), s)
    k = len(r3["fine"]["modes"])
    assert len(r3["soft"]["modes"]) == k == len(r3["coarse"]["modes"]) and r3["soft"]["modes"][-1]["hz"] >= 1200 or k == analysis.MAX_MODES


def test_the_soft_support_has_its_own_difference_between_the_meshes(tmp_path):
    """A slender beam on two meshes that differ: every mode of both supports carries its own margin, and with it speeds can be clear."""
    s = grid.setup(bodies=[{"material": grid.STEEL}], modes=2, mesh={"size": 5.0}, supports=[{"kind": "fixed", "name": "S", "faces": [0], "k": [1e6] * 3, "k_soft": [1e5] * 3}],
                   loads=[{"kind": "force", "faces": [1], "vector": [10.0, 0, 0]}])
    s["excitation"] = {"name": "E", "orders": [2], "off": [], "rpm_min": 500, "rpm_max": 1500, "working": [1200], "margin_pct": 1}
    for name, n in (("coarse", (4, 1, 1)), ("fine", (10, 2, 2))):
        m = grid.box(200, 10, 12, *n)
        np.savez(tmp_path / (name + ".npz"), nodes=m.nodes, tets=m.tets, body=m.body, tris=m.tris, tri_face=m.tri_face, tri_seat=np.full(len(m.tris), -1))
    r = analysis.run(tmp_path, grid.geometry(m), s)
    t = r["orders"]
    by = {(q["support"], q["mode"]): q["mesh_pct"] for q in t["margins"]}
    assert by[("soft", 1)] == pytest.approx(abs(r["soft"]["coarse"][0]["hz"] / r["soft"]["modes"][0]["hz"] - 1) * 100, rel=1e-3)
    assert by[("stiff", 1)] == pytest.approx(abs(r["coarse"]["modes"][0]["hz"] / r["fine"]["modes"][0]["hz"] - 1) * 100, rel=1e-3) and by[("stiff", 1)] != by[("soft", 1)]
    assert r["same_mesh"] is False and t["missing"] == [] and t["enough"] is True


def test_the_modes_grow_again_when_the_stiff_support_differs_more_between_the_meshes(tmp_path, monkeypatch):
    """The soft support alone (no difference) asks for 111 Hz and stops at 2 modes; the stiff one differs by half, so 222 Hz are needed: a second
    round answers what would else be "not enough computed"."""
    s = grid.setup(bodies=[{"material": grid.STEEL}], modes=2, mesh={"size": 5.0}, supports=[{"kind": "fixed", "name": "S", "faces": [0], "k": [1e6] * 3, "k_soft": [1e5] * 3}],
                   loads=[{"kind": "force", "faces": [1], "vector": [10.0, 0, 0]}])
    s["excitation"] = {"name": "E", "orders": [1], "off": [], "rpm_min": 500, "rpm_max": 6000, "working": [1500], "margin_pct": 10}
    size = {}
    for name, n in (("coarse", (4, 1, 1)), ("fine", (10, 2, 2))):
        m = grid.box(200, 10, 12, *n)
        size[len(m.nodes)] = name
        np.savez(tmp_path / (name + ".npz"), nodes=m.nodes, tets=m.tets, body=m.body, tris=m.tris, tri_face=m.tri_face, tri_seat=np.full(len(m.tris), -1))
    hz = {("fine", 1e5): [50, 120, 300, 400], ("coarse", 1e5): [50, 120, 300, 400], ("fine", 1e6): [60, 130, 310, 410], ("coarse", 1e6): [90, 140, 310, 410]}
    asked = []

    class Given(Problem):
        def __init__(self, mesh, tri_seat, setup, *a, **kw):
            super().__init__(mesh, tri_seat, setup, *a, **kw)
            self.given = hz[size[len(mesh.nodes)], setup["supports"][0]["k"][0]]

        def modes(self, count, *a, **kw):
            asked.append(count)
            return [{**m, "hz": float(f)} for m, f in zip(super().modes(count, *a, **kw), self.given)]
    monkeypatch.setattr(analysis, "Problem", Given)
    r = analysis.run(tmp_path, grid.geometry(m), s)
    t = r["orders"]
    assert t["needed_hz"] == pytest.approx(100 / (0.5 * 0.9), rel=1e-6) and t["enough"] is True and t["missing"] == []
    lists = [r["fine"]["modes"], r["coarse"]["modes"], r["soft"]["modes"], r["soft"]["coarse"]]
    assert [len(v) for v in lists] == [4] * 4 and max(asked) == 4
    assert r["fine"]["modes"][0]["change"] == pytest.approx(60 / 90 - 1, rel=1e-6)
    # meshes that prove nothing do not make the run compute up to the limit
    hz["coarse", 1e6][0] = 150
    asked.clear()
    t = analysis.run(tmp_path, grid.geometry(m), s)["orders"]
    assert max(asked) == 2 and t["missing"][0]["what"] == "apart" and t["clear"] == []
