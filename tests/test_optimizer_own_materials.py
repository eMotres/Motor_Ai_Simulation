"""The materials a run is asked for reach its evaluations, and a request that changes nothing changes no key.

The page sends its whole material assignment with a request (``mat=``): the stored machine's, with the choices of the duty or of a
user who does not write the shared machine over it.  The Simulation tab solves with it; the sweep and the searches took the stored
machine's materials whatever was sent.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import material_context as MC
from motor_ai_sim import materials as ML
from motor_ai_sim.config import get_material_assignments
from motor_ai_sim.routes import optimization as O
from motor_ai_sim.workspace import WorkspaceThreadPoolExecutor


@pytest.fixture(autouse=True)
def _no_materials_left():
    MC.set_request_materials(None)
    yield
    MC.set_request_materials(None)


def _stored():
    return {k: v for k, v in dict(get_material_assignments() or {}).items() if v}


def _other_magnet():
    have = _stored().get("magnet")
    return next(n for n in sorted(ML._load()["magnet"]) if ML.canonical_material_name(n) != ML.canonical_material_name(str(have)))


def test_the_page_of_an_ordinary_machine_changes_nothing():
    """The whole assignment as stored, the default ring, a shared card with the content of the library, every part included."""
    import dataclasses
    mag = _stored()["magnet"]
    card = {**dataclasses.asdict(ML.get_material("magnet", mag)), "category": "magnet"}
    assert O._own_materials(None) is None
    assert O._own_materials({"assignment": {**_stored(), **ML.DEFAULT_PART_MATERIAL}, "materials": {mag: card},
                             "parts": {}}) is None


def test_only_what_differs_is_kept():
    new = _other_magnet()
    assert O._own_materials({"assignment": {**_stored(), "magnet": new}}) == {"assignment": {"magnet": new}}
    own = {"category": "magnet", "br": 1.0}
    got = O._own_materials({"assignment": {**_stored(), "magnet": "MY_CARD"}, "materials": {"MY_CARD": own, "NOT_USED": own}})
    assert got == {"assignment": {"magnet": "MY_CARD"}, "materials": {"MY_CARD": own}}
    assert O._own_materials({"assignment": _stored(), "parts": {"shaft": "excluded"}}) == {"parts": {"shaft": "excluded"}}


def test_the_fingerprint_and_the_key_of_a_point_tell_the_materials_apart():
    fp = O._config_fingerprint()
    cards = O._physics_stamp.cards_digest()
    MC.set_request_materials({"assignment": {"magnet": _other_magnet()}})
    assert O._config_fingerprint() != fp
    assert O._physics_stamp.cards_digest() != cards          # the content of the other card is in the key as well
    MC.set_request_materials(None)
    assert O._config_fingerprint() == fp


def test_a_request_of_the_optimiser_carries_them_and_only_a_difference():
    app = FastAPI()
    seen = []

    @app.get("/probe", dependencies=[O.Depends(O._own_materials_dep)])
    def probe():
        seen.append(MC.get_request_materials())
        return {}
    c = TestClient(app)
    new = _other_magnet()
    c.get("/probe")
    c.get("/probe", params={"mat": json.dumps({"assignment": _stored(), "materials": {}})})
    c.get("/probe", params={"mat": json.dumps({"assignment": {**_stored(), "magnet": new}, "materials": {}})})
    assert seen == [None, None, {"assignment": {"magnet": new}}]
    assert any(d.dependency is O._own_materials_dep for d in O.router.dependencies)


class _Process:
    """Stands for the evaluation process: keeps what it was given."""
    specs: list = []
    pid = 0
    returncode = 0

    def __init__(self, *a, **k):
        pass

    def communicate(self, input=None, timeout=None):
        _Process.specs.append(json.loads(input))
        return "@@RESULT@@" + json.dumps({"ok": False, "error": "not solved here"}), ""

    def poll(self):
        return 0


@pytest.mark.parametrize("bind", ["sweep", "search"])
def test_a_campaign_thread_solves_with_the_materials_of_its_request(monkeypatch, bind):
    monkeypatch.setattr(subprocess, "Popen", _Process)
    monkeypatch.setenv("SOLVE_POOL", "0")
    _Process.specs = []

    def campaign():
        with WorkspaceThreadPoolExecutor(max_workers=1) as ex:   # an evaluation runs in a pool of the campaign
            ex.submit(O._subprocess_eval, {}, 1.0, 6, 100.0).result()
    wrap = O._bind_materials if bind == "sweep" else O._bind_run_settings
    own = {"assignment": {"magnet": _other_magnet()}}
    MC.set_request_materials(own)
    with_own = wrap(campaign)
    MC.set_request_materials(None)
    for run in (with_own, wrap(campaign)):
        t = threading.Thread(target=run)
        t.start()
        t.join()
    assert [s.get("materials") for s in _Process.specs] == [own, None]


def test_the_evaluation_process_reads_them():
    """A magnet that does not exist is refused by its name: the process looked for the one it was given."""
    spec = {"overrides": {}, "current_a": 1.0, "steps": 4, "materials": {"assignment": {"magnet": "NO_SUCH_MAGNET_CARD"}}}
    out = subprocess.run([sys.executable, "-m", "motor_ai_sim.optimization.refine_proc"], input=json.dumps(spec), text=True,
                         capture_output=True, timeout=600, env=dict(os.environ))
    res = json.loads(out.stdout.split("@@RESULT@@", 1)[1])
    assert res["ok"] is False and "NO_SUCH_MAGNET_CARD" in res["error"], res


def test_a_continued_sweep_finds_its_materials_in_the_journal():
    own = {"assignment": {"magnet": _other_magnet()}}
    MC.set_request_materials(own)
    started_on = O._config_fingerprint()
    MC.set_request_materials(None)
    assert O._bind_materials(O._config_fingerprint, own)() == started_on
    assert O._bind_materials(O._config_fingerprint, None)() == O._config_fingerprint() != started_on
