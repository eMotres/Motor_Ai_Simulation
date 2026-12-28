"""The mesh of a 3-D run built alone: what decides it, the rows over the gap, the route with a stand-in for the generator."""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.field3d import gap_rows as M, runner as R
from test_config_visibility import DIE, env  # noqa: F401 - the accounts and the catalogue of the visibility tests
from test_field3d import BODY, client, fake, folder, solver  # noqa: F401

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


def test_the_mesh_of_a_winding_that_does_not_fit_is_refused_in_the_words_of_the_geometry_page(env, folder, monkeypatch):      # noqa: F811
    from motor_ai_sim import geometry_validation as G

    def run(folder, spec, progress, cancelled, limits):
        assert spec["only"] == "mesh" and limits["hours"] < 1 and limits["memory_gb"] > 0
        raise R.RunFailed("the slot is empty")
    monkeypatch.setattr(R, "run", run)
    monkeypatch.setattr(G, "slot_mouth_infeasibility", lambda geo: {"code": "x"})
    d = client.post(URL, json=BODY, headers=env["admin"]).json()["detail"]
    assert d["error"] == "the slot is empty" and d["warnings"] == [{"code": "x"}]


def test_another_release_makes_its_own_mesh(env, folder, solver, monkeypatch):                            # noqa: F811
    ask = lambda: client.post(URL, json=BODY, headers=env["admin"]).json()["run_id"]                      # noqa: E731
    first = ask()
    assert ask() == first
    monkeypatch.setenv("MOTRES_BUILD_ID", "next")
    assert ask() != first
