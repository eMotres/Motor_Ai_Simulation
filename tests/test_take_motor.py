"""TAKE a catalogue motor (owner 2026-11-30: one motor = one holder; whoever takes it computes it and saves the SAME motor).

PR 1 of the take design: the registry (``motor_ai_sim.takes``), ``/api/take``, and the guard every family write passes (``_require_die_write``).
Pinned here: two writers on one motor, an administrator is not let through silently, a stale overwrite, an agent account needs a take for a
shared-layer motor and may hold one motor at a time, the take loads the motor so the live machine IS the catalogue's, an admin release, and a
restart (the registry is a file).  A take changes nothing in the catalogue files.
"""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from motor_ai_sim import takes
from motor_ai_sim.routes import family as fam
from tests.test_duty_save_lamination_move import CFG, DIE, _bytes, _write, _cfg_doc, dies  # noqa: F401

ME = {"user": {"email": "agent1@example.com"}, "is_admin": False}
OTHER = {"user": {"email": "agent2@example.com"}, "is_admin": False}
ADMIN = {"user": {"email": "owner@example.com"}, "is_admin": True}


@pytest.fixture(autouse=True)
def registry(tmp_path, monkeypatch, dies):
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    return tmp_path / "takes.json"


def _take(who=ME, die=DIE, cfg=CFG, scope="config", agent=False, purpose="recompute L100"):
    fp = fam.catalog_fingerprint(die, cfg, scope)
    return takes.create(die, cfg, scope, fam._who_ident(who), "US · test", purpose, fp, agent)


def _write_duty(who, name="peak"):
    spec = fam.DutySpec(name=name, mode="motor", current_arms=100.0, rpm=1000.0, gamma_deg=0.0)
    return fam.upsert_duty(fam.DutyCreate(die=DIE, config=CFG, duty=spec), _w=who)


def _refused(fn, *a, **k) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        fn(*a, **k)
    return e.value


def test_two_writers_the_second_take_and_the_second_write_are_refused(dies):
    _take(ME)
    with pytest.raises(takes.TakeError) as t:
        _take(OTHER)
    assert t.value.code == "held_by" and "agent1@example.com" in str(t.value) and "recompute L100" in str(t.value)
    before = _bytes(dies)
    e = _refused(_write_duty, OTHER)
    assert e.status_code == 409 and e.detail["code"] == "held_by" and e.detail["take"]["holder"] == "agent1@example.com"
    assert _bytes(dies) == before                                  # nothing was written
    _write_duty(ME)                                                # the holder writes (and the take follows its own write)
    _write_duty(ME, "second")                                      # ... and again: its fingerprint was refreshed


def test_an_administrator_is_not_let_through_a_held_motor_and_can_release_it():
    t = _take(ME)
    e = _refused(_write_duty, ADMIN)
    assert e.status_code == 409 and e.detail["code"] == "held_by" and "DELETE /api/take/%s" % t["id"] in e.detail["release"]
    out = takes.release(t["id"], "owner@example.com", True, "forgotten")
    assert out["status"] == "released" and takes.covering(DIE, CFG) is None
    _write_duty(ADMIN)                                             # free again
    assert any(a["action"] == "admin_release" for a in takes.read()["audit"])


def test_only_the_holder_or_an_admin_releases():
    t = _take(ME)
    with pytest.raises(takes.TakeError) as e:
        takes.release(t["id"], "agent2@example.com", False)
    assert e.value.status == 403 and takes.covering(DIE, CFG) is not None


def test_a_stale_overwrite_is_refused_when_the_catalogue_changed_after_the_take(dies):
    _take(ME)
    p = dies / DIE / f"{CFG}.yaml"
    p.write_text(p.read_text(encoding="utf-8") + "\n# edited by somebody else\n", encoding="utf-8")
    e = _refused(_write_duty, ME)
    assert e.status_code == 409 and e.detail["code"] == "catalog_changed"


def test_a_die_level_take_holds_every_configuration_and_a_sheet_write_needs_it(dies):
    _write(dies / DIE / "L200.yaml", _cfg_doc("L200"))
    _take(ME, scope="die")
    assert takes.covering(DIE, "L200") is not None and takes.covering(DIE, None) is not None
    with pytest.raises(takes.TakeError):
        _take(OTHER, cfg="L200")
    e = _refused(fam._require_die_write, DIE, OTHER, "L200")
    assert e.detail["code"] == "held_by"


def test_a_config_take_blocks_a_write_to_the_die_itself():
    _take(ME)
    assert _refused(fam._require_die_write, DIE, OTHER, None).detail["code"] == "held_by"


def test_an_agent_account_needs_a_take_for_a_shared_motor_and_holds_one_motor(monkeypatch, dies):
    from motor_ai_sim import auth
    monkeypatch.setattr(auth, "solve_exempt_account", lambda e: e.startswith("agent"))
    monkeypatch.setattr(fam, "_ws_layering", lambda: True)
    monkeypatch.setattr(fam, "_die_layer", lambda d: fam._WS.LAYER_SHARED)
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    e = _refused(fam._require_die_write, DIE, ME, CFG)
    assert e.status_code == 403 and e.detail["code"] == "take_required"
    fam._require_die_write(DIE, {"user": {"email": "person@example.com"}, "is_admin": False}, CFG)   # a person needs no take
    _take(ME, agent=True)
    fam._require_die_write(DIE, ME, CFG)                                                              # the holder passes
    _write(dies / "OTHER" / "die.yaml", {"name": "OTHER", "geometry": {}})
    _write(dies / "OTHER" / "X.yaml", _cfg_doc("X", die="OTHER"))
    with pytest.raises(takes.TakeError) as t:
        _take(ME, die="OTHER", cfg="X", agent=True)
    assert t.value.code == "take_limit"
    takes.set_limit("agent1@example.com", 2, "owner@example.com")
    _take(ME, die="OTHER", cfg="X", agent=True)


def test_the_registry_survives_a_restart_and_a_take_changes_no_catalogue_file(dies, registry):
    before = _bytes(dies)
    t = _take(ME)
    assert _bytes(dies) == before                                  # takes.json only
    assert json.loads(registry.read_text(encoding="utf-8"))["active"][0]["id"] == t["id"]
    import importlib
    importlib.reload(takes)                                        # a new process reads the same file
    takes.path = lambda: registry
    assert takes.covering(DIE, CFG)["holder"] == "agent1@example.com"


def _route(**kw):
    from motor_ai_sim.routes import takes as rt
    return rt.take_motor(rt.TakeRequest(die=DIE, config=CFG, **kw), authorization=None, _w=ME)


def test_the_route_records_the_take_and_a_failed_load_does_not_keep_it(monkeypatch):
    from motor_ai_sim.routes import takes as rt
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    out = _route(load=False, purpose="check", label="US · x")
    assert out["take"]["holder"] == "agent1@example.com" and out["take"]["purpose"] == "check" and out["fingerprint"]
    assert [t["id"] for t in rt.list_takes(_w=ME)["takes"]] == [out["take"]["id"]]
    rt.release_take(out["take"]["id"], "done", _w=ME)
    assert takes.active() == []

    def boom(*a, **k):
        raise HTTPException(409, detail={"code": "job_running"})
    monkeypatch.setattr(rt, "_load_into_workspace", boom)
    with pytest.raises(HTTPException):
        _route()
    assert takes.active() == [] and takes.read()["closed"][-1]["release_reason"].startswith("load failed")


def test_a_take_loads_the_motor_so_the_live_machine_is_the_catalogues(monkeypatch, tmp_path):
    """After the take the live machine passes the #974 check for exactly this die / configuration."""
    from motor_ai_sim.routes import takes as rt
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    live = {}

    def load(die, cfg, who, authorization):
        p = fam.payload(die, cfg, None, authorization)
        live["geometry"] = dict(p["geometry"])
        monkeypatch.setattr(fam, "_live_cfg", lambda: {"geometry": live["geometry"], "simulation": {}, "winding": {}, "materials": {}})
        fam._ctx_file().write_text(json.dumps({"die": die, "config": cfg, "duty": None}), encoding="utf-8")
        return fam.live_target_problems(die, cfg)
    monkeypatch.setattr(rt, "_load_into_workspace", load)
    out = _route()
    assert out["take"]["loaded"] is True and out["live"]["ok"] is True
