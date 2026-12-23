"""A stator WITHOUT outer notches in still air, in a housing and in slow air: the
envelope and the iron arcs are the circle it already was, so the outer surface is
handed to the solver exactly as before 2026-12-23."""
from __future__ import annotations

import json
import time

import pytest

from tests.test_thermal_robotics import (FAST, L13_GEO, MATERIALS, ROBOT, _solve,
                                         sandbox)  # noqa: F401 — sandbox is a fixture
from tests.test_thermal_routes import store_em_run

ROUND = {**L13_GEO, "stator_outer_notches": False}


@pytest.fixture(scope="module")
def round_run(sandbox):  # noqa: F811
    from motor_ai_sim.material_context import set_request_materials

    set_request_materials(MATERIALS)
    try:
        info = store_em_run(ROUND, run_id="2026-12-23T09:00:00", phys=FAST)
    finally:
        set_request_materials(None)
    time.sleep(0.3)
    return info


@pytest.mark.parametrize("over", [{}, {"heat_path": "housing"},
                                  {"cooling_mode": "air", "bore_mode": "none", "air_speed_mps": 0.0}])
def test_the_surface_is_the_one_it_always_was(round_run, monkeypatch, over):
    from motor_ai_sim.routes import thermal as th
    from motor_ai_sim.simulation import thermal_solver_2d as ts

    seen, real = [], ts.solve_steady_thermal

    def spy(*a, **k):
        seen.append(dict(k["surfaces"][0]))
        return real(*a, **k)

    monkeypatch.setattr(ts, "solve_steady_thermal", spy)
    th._FIELD_CACHE.clear()
    o = _solve(**{**ROBOT, "geo": json.dumps(ROUND), **over})["cooling"]["outer"]
    keys = {"name", "h", "t_sink"} | ({"node"} if over.get("heat_path") else set())
    assert seen and all(set(s) == keys for s in seen), seen
    assert "contour_area_m2" not in o
