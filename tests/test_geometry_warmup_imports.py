"""The geometry warm-up runs in a thread shortly after the application starts.  It must find shapely loaded whole, and what a build drew
simpler than asked, or did not draw at all, must not stay in the mesh cache."""
import os
import subprocess
import sys
import threading

import pytest
from fastapi import HTTPException

from motor_ai_sim.routes import geometry as G

PART = {"vertices": [0, 0, 0], "faces": [0, 0, 0]}


def test_shapely_is_loaded_before_the_warm_up_thread_starts():
    """A fresh interpreter: at the moment the warm-up is scheduled every shapely module the builders use is there and complete."""
    code = (
        "import sys, threading\n"
        "seen = []\n"
        "class Timer:\n"
        "    def __init__(self, delay, fn): pass\n"
        "    def start(self):\n"
        "        names = ['shapely'] + ['shapely.' + n for n in ('affinity', 'geometry', 'ops', 'prepared', 'strtree')]\n"
        "        seen.append(all(n in sys.modules and not getattr(sys.modules[n].__spec__, '_initializing', False) for n in names))\n"
        "threading.Timer = Timer\n"
        "import motor_ai_sim.routes.geometry\n"
        "print('warm-up scheduled, shapely whole:', seen)\n")
    env = {k: v for k, v in os.environ.items() if k not in ("SB_NO_MESH_WARMUP", "MOTRES_ROLE")}
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert "warm-up scheduled, shapely whole: [True]" in out.stdout, out.stdout + out.stderr


def test_the_test_run_itself_starts_no_warm_up():
    assert os.environ.get("SB_NO_MESH_WARMUP") == "1"
    assert not [t for t in threading.enumerate() if isinstance(t, threading.Timer) and t.function.__module__ == G.__name__]


@pytest.fixture
def viewer(monkeypatch, tmp_path):
    """The mesh routes on a stand-in motor and an empty cache; ``build(fallbacks, parts)`` says what the next build does."""
    from motor_ai_sim import cadquery_geometry as C
    monkeypatch.setitem(vars(G), "_MESH_DISK_DIR", tmp_path / "mesh")
    plan = {"fallbacks": [], "parts": {"stator_core": PART}, "builds": 0}

    class Motor:
        def __init__(self):
            self.build_fallbacks = []

        def set_parameters(self, params):
            pass

        def build_all(self):
            plan["builds"] += 1
            self.build_fallbacks.extend(plan["fallbacks"])

        def get_all_mesh_data(self):
            return dict(plan["parts"])

        def get_2d_mesh_data(self):
            plan["builds"] += 1
            return dict(plan["parts"])

    monkeypatch.setattr(C, "CadQueryMotor", Motor)
    monkeypatch.setattr(G, "_resolve_geo_dict", lambda geo: {"motor_length": 10.0})
    monkeypatch.setattr(G, "_refuse_infeasible_section", lambda p: None)

    def forget():
        for cache in (G._mesh_cache, G._mesh2d_cache):
            cache["hash"] = cache["data"] = None
    forget()
    plan["forget"] = forget                                             # what a restart does to the memory slots
    plan["disk"] = lambda: sorted(p.name.split(".")[0] for p in (tmp_path / "mesh").glob("*.gz"))
    yield plan
    forget()


def test_a_whole_3d_build_is_kept_on_disk(viewer):
    G.get_geometry_mesh(None)
    viewer["forget"]()
    G.get_geometry_mesh(None)
    assert viewer["disk"]() == ["mesh3d"] and viewer["builds"] == 1


def test_a_build_without_its_fillets_does_not_outlive_a_restart(viewer, caplog):
    viewer["fallbacks"] = ["magnet corner fillet: no attribute 'lib'"]
    with caplog.at_level("WARNING"):
        assert "stator_core" in G.get_geometry_mesh(None)
    assert viewer["disk"]() == [] and "without some of its fillets (magnet corner fillet" in caplog.text
    viewer["fallbacks"] = []
    viewer["forget"]()
    G.get_geometry_mesh(None)
    assert viewer["builds"] == 2 and viewer["disk"]() == ["mesh3d"]


def test_an_empty_cross_section_is_an_error_and_is_not_kept(viewer):
    viewer["parts"] = {}
    with pytest.raises(HTTPException) as e:
        G.get_geometry_mesh2d(None)
    assert e.value.status_code == 500 and "no parts" in e.value.detail
    assert viewer["disk"]() == []
    viewer["parts"] = {"stator_core": PART}
    assert "stator_core" in G.get_geometry_mesh2d(None)
    assert viewer["disk"]() == ["mesh2d"]


def test_the_magnet_builder_names_its_fallback(monkeypatch):
    """The real builder: a fillet that fails is drawn with sharp corners, and says so."""
    from motor_ai_sim import cadquery_geometry as C
    if not C.cadquery_probe()[0]:
        pytest.skip("no CAD kernel here")

    def broken(*a, **k):
        raise AttributeError("partially initialized module 'shapely' has no attribute 'lib'")
    motor = C.CadQueryMotor()
    motor._create_magnets(C.cq)
    assert motor.build_fallbacks == []
    monkeypatch.setattr(C, "_fillet_magnet_top_arc", broken)
    monkeypatch.setattr(C, "_magnet_poly_flat_or_rect", broken)
    motor._create_magnets(C.cq)
    assert len(motor.build_fallbacks) == 1 and motor.build_fallbacks[0].startswith("magnet corner fillet: partially")
