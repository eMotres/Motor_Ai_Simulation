"""The mesh of a 3-D run built alone: what decides it, the rows over the gap, the route with a stand-in for the generator."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from motor_ai_sim.field3d import mesh_only as M, runner as R, store as ST
from motor_ai_sim.field3d.run_format import FormatError, Run, RunWriter
from test_config_visibility import DIE, env  # noqa: F401 - the accounts and the catalogue of the visibility tests
from test_field3d import BODY, REGIONS, client, folder  # noqa: F401

URL = "/api/static3d/runs/mesh"


def ring(rows, n=24, inner=10.0, gap=0.5, slit=False):
    """A quarter of an air gap in ``rows`` rows of squares cut in two, with an iron row on both sides."""
    r = [inner - 1.0, *np.linspace(inner, inner + gap, rows + 1), inner + gap + 1.0]
    a = np.linspace(0.0, 0.5 * math.pi, n + 1)
    p = np.array([[q * math.cos(w) for q in r for w in a], [q * math.sin(w) for q in r for w in a]])
    at = lambda i, k: i * (n + 1) + k                                                              # noqa: E731
    t, air = [], []
    for i in range(len(r) - 1):
        for k in range(n):
            t += [(at(i, k), at(i + 1, k), at(i, k + 1)), (at(i + 1, k), at(i + 1, k + 1), at(i, k + 1))]
            air += [0 < i < len(r) - 2 and not (slit and i == 1)] * 2
    return p, np.array(t).T, np.array(air), inner + 0.5 * gap, gap


@pytest.mark.parametrize("rows", [1, 2, 4])
def test_the_rows_over_the_gap_are_counted(rows):
    assert M.rows_over_the_gap(*ring(rows)) == rows


def test_the_two_halves_of_a_gap_that_slides_are_one_way():
    """The rotor side and the stator side of the middle ring hold their own points in the same places."""
    p, t, air, radius, gap = ring(2)
    outer = np.hypot(*p[:, t].mean(axis=1)) > radius
    twice = np.hstack([p, p])
    assert M.rows_over_the_gap(twice, np.where(outer, t + p.shape[1], t), air, radius, gap) == 2


def test_no_way_over_the_gap_is_no_number():
    assert M.rows_over_the_gap(*ring(3, slit=True)) is None
    p, t, air, radius, gap = ring(2)
    assert M.rows_over_the_gap(p, t, np.zeros_like(air), radius, gap) is None


PLAN = {"settings": {"solve_type": "period", "n_angles": 48, "tol": 0.003, "h_gap_mm": 0.3}, "override": None, "materials": {"assignment": {"magnet": "a"}}, "geometry": {"stack": 10},
        "inputs": {"die": "d", "config": "c", "rpm": 100}, "capabilities": {"version": "2"}}


def test_the_name_of_a_mesh_follows_what_decides_it():
    change = lambda **s: {**PLAN, "settings": {**PLAN["settings"], **s}}                                # noqa: E731
    name = M.name_of(PLAN, "motor")
    assert ST._ID.match(name) and name == M.name_of(change(tol=0.01), "motor")                            # the tolerance is of the solution
    others = [M.name_of(change(h_gap_mm=0.2), "motor"), M.name_of(change(n_angles=96), "motor"), M.name_of(change(solve_type="static"), "motor"), M.name_of(PLAN, "other"),
              M.name_of({**PLAN, "geometry": {"stack": 11}}, "motor"), M.name_of({**PLAN, "inputs": {**PLAN["inputs"], "config": "e"}}, "motor")]
    assert len({name, *others}) == 7
    assert M.name_of(change(solve_type="static"), "motor") == M.name_of(change(solve_type="static", n_angles=96), "motor")      # a rotor that stands has no angles


def made(folder, spec):
    w = RunWriter(folder, {**spec["head"], "inputs": spec["inputs"], "settings": spec["settings"], "geometry": spec["geometry"]})
    w.mesh_prism([[0, 1e-3, 0], [0, 0, 1e-3]], [[0], [1], [2]], [0, 1e-3, 2e-3], [[1], [0]], REGIONS,
                 {"sector_deg": 180, "antiperiodic": True, "half_length": True, "copies": [{"rot_deg": 0.0, "sign": 1, "mirror_z": False}]}, unknowns=9)
    M.finish(w, 1.5)


def test_a_mesh_without_cells_is_refused(tmp_path):
    with pytest.raises(FormatError):
        M.finish(RunWriter(tmp_path / "m", {}), 0.0)


@pytest.fixture
def builds(monkeypatch):
    seen = []

    def run(folder, spec, progress, cancelled, **kw):
        assert spec["head"]["solve_type"] == "mesh" and kw["limits"]["hours"] < 1
        seen.append(folder.name)
        made(folder, json.loads(json.dumps(spec)))
        return folder
    monkeypatch.setattr(R, "run", run)
    return seen


def test_the_route_builds_once_and_reads_after_that(env, folder, builds):                                   # noqa: F811
    h = env["admin"]
    a = client.post(URL, json=BODY, headers=h)
    assert a.status_code == 200, a.text
    a = a.json()
    assert a["mesh"]["cells"] == 2 and a["seconds"] == 1.5 and not a["has_coil"] and builds == [a["run_id"]]
    assert client.post(URL, json=BODY, headers=h).json()["run_id"] == a["run_id"] and len(builds) == 1
    m = client.get(f"/api/static3d/runs/{a['run_id']}/mesh.bin", headers=h)
    assert m.status_code == 200 and m.content[:4] == b"F3D1"
    assert client.get("/api/static3d/runs", headers=h).json()["runs"] == []                                  # it is no result
    settings = client.post("/api/static3d/runs/plan", json=BODY, headers=h).json()["settings"]
    b = client.post(URL, json={**BODY, "settings": {**settings, "h_end_mm": settings["h_end_mm"] + 0.1}}, headers=h).json()
    assert b["run_id"] != a["run_id"] and len(builds) == 2


def test_what_only_a_solution_needs_does_not_stop_a_mesh(env, folder, builds):                              # noqa: F811
    h, bare = env["admin"], {**BODY, "point": {"rpm": 100}}
    assert client.post("/api/static3d/runs", json=bare, headers=h).status_code == 422
    assert client.post(URL, json=bare, headers=h).status_code == 200
    settings = client.post("/api/static3d/runs/plan", json=BODY, headers=h).json()["settings"]
    wrong = client.post(URL, json={**BODY, "settings": {**settings, "h_gap_mm": 0}}, headers=h)
    assert wrong.status_code == 422 and wrong.json()["detail"]["problems"][0]["field"] == "h_gap_mm" and len(builds) == 1


def test_a_generator_that_fails_says_why_and_leaves_nothing(env, folder, monkeypatch):                      # noqa: F811
    def run(*a, **kw):
        raise R.RunFailed("the pocket is open")
    monkeypatch.setattr(R, "run", run)
    r = client.post(URL, json=BODY, headers=env["admin"])
    assert r.status_code == 422 and r.json()["detail"]["error"] == "the pocket is open"


def test_only_some_meshes_are_kept(folder):                                                                 # noqa: F811
    import os
    for n in range(5):
        d = ST.meshes_dir() / ("m3d-%020x" % n)
        d.mkdir(parents=True)
        os.utime(d, (n, n))
    ST.tidy_meshes(keep=2)
    assert sorted(d.name[-1] for d in ST.meshes_dir().iterdir()) == ["3", "4"]


def test_a_stored_mesh_is_whole_or_not_there(tmp_path):
    made(tmp_path / "m3d-0", {"head": {"solve_type": "mesh", "settings": {}}, "inputs": {}, "settings": {"n_angles": 48}, "geometry": {}})
    assert Run.open(tmp_path / "m3d-0").doc["mesh"]["cells"] == 2
    (tmp_path / "m3d-0" / "mesh.npz").write_bytes(b"cut off")
    with pytest.raises(FormatError):
        Run.open(tmp_path / "m3d-0")
