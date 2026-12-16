"""The take rule at the system writes that do not pass ``_require_die_write`` (owner 2026-11-30, PR 2): a result filed by a solve (``duty_results.record``) and the
die sync of a live geometry edit; plus the two callers that lost the take id.  Generic fixtures only."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from motor_ai_sim import duty_results as dr
from motor_ai_sim import takes
from motor_ai_sim import workspace as W

DIE, CFG = "Generic Die 1", "L50"


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)

    from contextlib import ExitStack

    def as_account(email, take_id=""):
        own = tmp_path / "ws" / email
        own.mkdir(parents=True, exist_ok=True)
        es = ExitStack()
        es.enter_context(W.use_workspace(W.Workspace(id="t." + email, email=email, root=own, shared_root=tmp_path)))
        tok = takes.set_request_take_id(take_id)
        es.callback(takes.reset_request_take_id, tok)
        return es
    return as_account


def _file(email, duty="rated"):
    with dr.using_store(dr.shared_store_path()):
        return dr.record(DIE, CFG, duty, "thermal", {"t_winding_c": 90.0})


def _rows(tmp_path):
    p = tmp_path / ".duty_results.json"
    return json.loads(p.read_text(encoding="utf-8")).get("results", {}) if p.is_file() else {}


def test_a_result_is_filed_for_the_holder_and_refused_for_everybody_else(ws, tmp_path):
    t = takes.create(DIE, CFG, "config", "agent1@example.com", "US · a", "recompute", "fp")
    with ws("agent2@example.com"):
        assert _file("agent2@example.com") is False                                      # another account's solve does not file into a held motor
    with ws("agent1@example.com"):
        assert _file("agent1@example.com") is False                                      # the holder's OWN request without the take id is refused too (one account, many sessions)
    assert _rows(tmp_path) == {}
    with ws("agent1@example.com", t["id"]):
        assert _file("agent1@example.com") is True                                       # only the request that carries the take id files
    assert _rows(tmp_path)[DIE][CFG]["rated"]["thermal"]["t_winding_c"] == 90.0


def test_a_motor_nobody_holds_is_filed_as_before_unless_a_take_is_required(ws, tmp_path, monkeypatch):
    with ws("agent2@example.com"):
        assert _file("agent2@example.com") is True                                       # no take, nothing enforced: unchanged
    monkeypatch.setenv("MOTRES_TAKE_ENFORCE", "all")                                     # a sandbox: a take is required for any catalogue write
    from motor_ai_sim.routes import family as fam
    monkeypatch.setattr(fam, "_is_free_new_motor", lambda die, ident: False)
    with ws("agent2@example.com"):
        assert _file("agent2@example.com", "peak") is False
    assert "peak" not in _rows(tmp_path)[DIE][CFG]
    t = takes.create(DIE, CFG, "config", "agent2@example.com", "US · b", "recompute", "fp")
    with ws("agent2@example.com", t["id"]):
        assert _file("agent2@example.com", "peak") is True                               # it took the motor and sends the id: now it files


def test_a_new_motor_nothing_is_attached_to_is_filed_freely_even_where_a_take_is_required(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_TAKE_ENFORCE", "all")
    from motor_ai_sim.routes import family as fam
    monkeypatch.setattr(fam, "_is_free_new_motor", lambda die, ident: True)
    with ws("agent3@example.com"):
        assert _file("agent3@example.com") is True


def test_a_workspace_ledger_is_not_the_catalogue_and_is_never_refused(ws, tmp_path):
    takes.create(DIE, CFG, "config", "agent1@example.com", "US · a", "recompute", "fp")
    with ws("agent2@example.com"):
        assert dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 1.0}) in (True, False)   # reached the write (own ledger), not refused by the take rule
        assert dr._take_refuses(DIE, CFG) is None


def test_forget_leaves_a_held_motors_results_alone(ws, tmp_path):
    with ws("agent1@example.com"):
        _file("agent1@example.com")
    takes.create(DIE, CFG, "config", "agent1@example.com", "US · a", "recompute", "fp")
    with ws("agent2@example.com"), dr.using_store(dr.shared_store_path()):
        assert dr.forget(DIE, CFG) is False
    assert DIE in _rows(tmp_path)


def test_the_two_direct_callers_pass_the_take_id_on():
    import inspect
    from motor_ai_sim.motor_tests import routes as mt
    from motor_ai_sim.routes import cogging
    assert "x-take-id" in inspect.getsource(mt.compute_points)
    assert "x_take_id" in inspect.getsource(cogging.run_cogging) and "require_catalog_write(authorization, x_take_id)" in inspect.getsource(cogging.run_cogging)


def test_the_die_sync_of_a_live_geometry_edit_leaves_a_held_die_alone(ws, tmp_path, monkeypatch):
    from motor_ai_sim.routes import family as fam
    from tests.test_duty_save_lamination_move import CFG as C2, DIE as D2, GEO, dies  # noqa: F401
    monkeypatch.setattr(W, "is_verified_admin_request", lambda: True)
    root = tmp_path / "dies"
    import yaml
    monkeypatch.setattr(fam, "_DIES_DIR", root)
    (root / D2).mkdir(parents=True)
    (root / D2 / "die.yaml").write_text(yaml.safe_dump({"name": D2, "locked": False, "geometry": dict(GEO)}, sort_keys=False), encoding="utf-8")
    (tmp_path / ".family_context.json").write_text(json.dumps({"die": D2, "config": C2}), encoding="utf-8")
    monkeypatch.setattr(fam, "_CTX_FILE", tmp_path / ".family_context.json")
    before = (root / D2 / "die.yaml").read_bytes()
    t = takes.create(D2, C2, "config", "agent1@example.com", "US · a", "recompute", "fp")
    edited = dict(GEO, air_gap=GEO["air_gap"] + 0.1)
    report: dict = {}
    with ws("agent2@example.com"):
        assert fam.sync_active_die_geometry(edited, dict(GEO), report=report) is None
    assert "held_by agent1@example.com" in report["take_refused"]
    assert (root / D2 / "die.yaml").read_bytes() == before                               # the die was not written
    report = {}
    with ws("agent1@example.com"):                                                       # the holder's account WITHOUT the take id: refused as well
        assert fam.sync_active_die_geometry(edited, dict(GEO), report=report) is None and "take_refused" in report
    report = {}
    with ws("agent1@example.com", t["id"]):
        fam.sync_active_die_geometry(edited, dict(GEO), report=report)
    assert "take_refused" not in report                                                  # the holder's edit syncs as before
