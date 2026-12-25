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

ME = {"user": {"email": "agent1@example.com", "role": "engineer"}, "is_admin": False}
OTHER = {"user": {"email": "agent2@example.com", "role": "engineer"}, "is_admin": False}
ADMIN = {"user": {"email": "owner@example.com"}, "is_admin": True}


@pytest.fixture(autouse=True)
def registry(tmp_path, monkeypatch, dies):
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    return tmp_path / "takes.json"


def _take(who=ME, die=DIE, cfg=CFG, scope="config", purpose="recompute L100"):
    fp = fam.catalog_fingerprint(die, cfg, scope)
    return takes.create(die, cfg, scope, fam._who_ident(who), "US · test", purpose, fp)


def _with_id(who):
    """``who`` as the route dependency builds it for a request that carries the take id (``X-Take-Id``) of the account's active take."""
    t = next((t for t in takes.active() if t["holder"] == who["user"]["email"]), None)
    return {**who, "take_id": t["id"]} if t else who


def _write_duty(who, name="peak"):
    who = _with_id(who)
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


def test_the_take_rule_is_one_rule_for_every_account_and_the_limit_is_the_same(monkeypatch, dies):
    from motor_ai_sim import auth
    monkeypatch.setattr(auth, "solve_exempt_account", lambda e: e.startswith("agent"))
    e = _refused(fam._require_die_write, DIE, ME, CFG)                                                # a flat install: every write is a catalogue write
    assert e.status_code == 403 and e.detail["code"] == "take_required"
    person = {"user": {"email": "person@example.com"}, "is_admin": False}
    fam._require_die_write(DIE, person, CFG)                          # while the switch is on 'agents' a person needs no take
    takes.set_setting("enforce", "all", "owner@example.com")           # the ONE switch: the same rule for every account
    assert _refused(fam._require_die_write, DIE, person, CFG).detail["code"] == "take_required"
    assert _refused(fam._require_die_write, DIE, ADMIN, CFG).detail["code"] == "take_required"
    takes.set_setting("enforce", "agents", "owner@example.com")
    _take(ME)
    fam._require_die_write(DIE, _with_id(ME), CFG)                                                    # the holder passes
    _write(dies / "OTHER" / "die.yaml", {"name": "OTHER", "geometry": {}})
    _write(dies / "OTHER" / "X.yaml", _cfg_doc("X", die="OTHER"))
    with pytest.raises(takes.TakeError) as t:
        _take(ME, die="OTHER", cfg="X")
    assert t.value.code == "take_limit"                             # the default limit (1) is the same for every account
    takes.set_limit("agent1@example.com", 2, "owner@example.com")
    _take(ME, die="OTHER", cfg="X")


def test_the_registry_survives_a_restart_and_a_take_changes_no_catalogue_file(dies, registry):
    before = _bytes(dies)
    t = _take(ME)
    assert _bytes(dies) == before                                  # takes.json only
    assert json.loads(registry.read_text(encoding="utf-8"))["active"][0]["id"] == t["id"]
    import importlib.util
    spec = importlib.util.spec_from_file_location("takes_of_a_new_process", takes.__file__)      # a new process reads the same file
    fresh = importlib.util.module_from_spec(spec)                  # not a reload: that would give the modules of this one two TakeError classes
    spec.loader.exec_module(fresh)
    fresh.path = lambda: registry
    assert fresh.covering(DIE, CFG)["holder"] == "agent1@example.com"


def _route(**kw):
    from motor_ai_sim.routes import takes as rt
    return rt.take_motor(rt.TakeRequest(die=DIE, config=CFG, **kw), authorization=None, _w=ME)


def test_the_route_records_the_take_and_a_failed_load_does_not_keep_it(monkeypatch):
    from motor_ai_sim.routes import takes as rt
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    fam._ctx_file().unlink()                                          # an empty workspace: the take loads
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
    fam._ctx_file().unlink()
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


def test_a_non_granted_account_gets_the_old_404_for_a_held_die_exactly_as_for_a_free_one(monkeypatch):
    monkeypatch.setattr(fam, "_ws_layering", lambda: True)

    def no_access(die, authorization, cfg=None, style="file"):
        raise HTTPException(404, detail="No such die.")
    monkeypatch.setattr(fam, "_require_die_access", no_access)
    free = _refused(fam._require_die_write, DIE, OTHER, CFG)
    _take(ME)
    held = _refused(fam._require_die_write, DIE, OTHER, CFG)
    assert (free.status_code, free.detail) == (held.status_code, held.detail) == (404, "No such die.")


def test_the_guard_applies_only_to_a_write_that_lands_in_the_shared_layer(monkeypatch):
    """Layered: a verified admin always writes the shared die (even with a same-named copy in his workspace); every other account's save is in its
    own workspace (in place, or a copy-on-write of a shared / published die) and is neither blocked by a take nor in need of one."""
    from motor_ai_sim import auth
    monkeypatch.setattr(fam, "_ws_layering", lambda: True)
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    monkeypatch.setattr(auth, "solve_exempt_account", lambda e: e.startswith("agent"))
    for layer in (fam._WS.LAYER_SHARED, fam._WS.LAYER_PUBLISHED, fam._WS.LAYER_WORKSPACE):     # whatever layer the caller READS the die from
        monkeypatch.setattr(fam, "_die_layer", lambda d, layer=layer: layer)
        fam._require_die_write(DIE, OTHER, CFG)                       # an agent account: no take_required either
    _take(ME)
    for layer in (fam._WS.LAYER_SHARED, fam._WS.LAYER_PUBLISHED, fam._WS.LAYER_WORKSPACE):
        monkeypatch.setattr(fam, "_die_layer", lambda d, layer=layer: layer)
        fam._require_die_write(DIE, OTHER, CFG)                       # held in the catalogue; this write is the caller's own copy
        assert _refused(fam._require_die_write, DIE, ADMIN, CFG).detail["code"] == "held_by"


def test_two_holders_of_two_configurations_do_not_stale_each_other(dies):
    _write(dies / DIE / "L200.yaml", _cfg_doc("L200"))
    _take(ME)
    _take(OTHER, cfg="L200")
    _write_duty(ME)                                                    # an ordinary duty save writes the configuration yaml only
    fam._require_die_write(DIE, _with_id(OTHER), "L200")             # B's fingerprint (die.yaml + L200) did not move
    p = dies / DIE / "die.yaml"                                        # a die.yaml write by a holder refreshes every take of the die it passed
    p.write_text(p.read_text(encoding="utf-8") + "\n# sheet edit\n", encoding="utf-8")
    fam._take_refresh(p)
    fam._require_die_write(DIE, _with_id(OTHER), "L200")


def _state(monkeypatch, ctx, live_geo):
    from motor_ai_sim.routes import takes as rt
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    if ctx:
        fam._ctx_file().write_text(json.dumps(ctx), encoding="utf-8")
    else:
        fam._ctx_file().unlink()
    monkeypatch.setattr(fam, "_live_cfg", lambda: {"geometry": live_geo, "simulation": {}, "winding": {}, "materials": {}})
    loaded = []
    monkeypatch.setattr(rt, "_load_into_workspace", lambda *a, **k: loaded.append(1) or {"ok": True})
    return rt, loaded


def test_the_take_keeps_the_workspace_when_it_holds_this_motor_with_unsaved_edits(monkeypatch):
    stored = fam.payload(DIE, CFG, None, None)["geometry"]
    rt, loaded = _state(monkeypatch, {"die": DIE, "config": CFG}, dict(stored, air_gap=stored["air_gap"] + 0.1))
    out = _route()
    assert loaded == [] and out["kept_workspace"] is True and out["edited"] == ["air_gap"]
    assert takes.active()[0]["working_keys"] == ["air_gap"]


def test_the_take_refuses_another_machines_unsaved_work_unless_replace_is_sent(monkeypatch, dies):
    _write(dies / "OTHER" / "die.yaml", {"name": "OTHER", "locked": False, "geometry": {"air_gap": 1.0, "stator_diameter": 100.0}})
    _write(dies / "OTHER" / "X.yaml", _cfg_doc("X", die="OTHER"))
    rt, loaded = _state(monkeypatch, {"die": "OTHER", "config": "X"}, {"air_gap": 1.5, "stator_diameter": 100.0})
    e = _refused(_route)
    assert e.status_code == 409 and e.detail["code"] == "unsaved_work" and e.detail["context"] == {"die": "OTHER", "config": "X"}
    assert takes.active() == [] and loaded == []                      # nothing was taken, nothing replaced
    _route(replace=True)
    assert loaded == [1] and len(takes.active()) == 1


def test_a_clean_or_empty_workspace_is_simply_loaded(monkeypatch):
    stored = fam.payload(DIE, CFG, None, None)["geometry"]
    rt, loaded = _state(monkeypatch, None, dict(stored))
    out = _route()
    assert loaded == [1] and out["kept_workspace"] is False


def test_the_enforce_setting_is_admin_set_and_validated():
    from motor_ai_sim.routes import takes as rt
    assert rt.set_take_setting(rt.SettingRequest(name="enforce", value="all"), _a={"email": "owner@example.com"}) == {"settings": {"enforce": "all"}}
    with pytest.raises(HTTPException):
        rt.set_take_setting(rt.SettingRequest(name="enforce", value="nobody"), _a={"email": "owner@example.com"})


def test_a_held_motor_is_still_read_and_computed_payload_only_by_everybody(monkeypatch):
    """Batch / payload-only work is as free as today (owner 2026-11-30): the payload of a held motor is served to any account with access, and no read or
    solve route reaches the take guard - ``_take_guard`` is called by ``_require_die_write`` and by the history restore only."""
    import pathlib
    import re
    _take(ME)
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    out = fam.payload(DIE, CFG, None, "Bearer other")                 # another account reads the held motor
    assert out["die"] == DIE and out["geometry"]
    src = pathlib.Path(fam.__file__).parents[1]
    users = []
    for f in src.rglob("*.py"):
        if f.name in ("test_take_motor.py",):
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if re.search(r"\b_take_guard\(", line) and "def _take_guard" not in line:
                users.append((f.name, n))
    assert [u[0] for u in users] == ["family.py", "family.py"], users   # _require_die_write, and POST /history/restore (which has no catalogue-write dependency)


def test_a_write_must_carry_the_take_id_of_the_session_and_the_refusal_names_its_label():
    t = _take(ME)                                                      # label "US · test"
    e = _refused(fam._require_die_write, DIE, ME, CFG)                  # the holder's account WITHOUT the id (another session of the same account)
    assert e.status_code == 409 and e.detail["code"] == "held_by" and "[US · test]" in e.detail["message"] and "X-Take-Id" in e.detail["message"]
    assert _refused(fam._require_die_write, DIE, {**ME, "take_id": "tk_other"}, CFG).detail["code"] == "held_by"
    fam._require_die_write(DIE, {**ME, "take_id": t["id"]}, CFG)       # account + id: through


def test_the_environment_override_enforces_the_take_for_any_account(monkeypatch):
    person = {"user": {"email": "person@example.com"}, "is_admin": False}
    fam._require_die_write(DIE, person, CFG)                           # default switch 'agents': a person is free
    monkeypatch.setenv("MOTRES_TAKE_ENFORCE", "all")                   # the sandbox launcher sets it: wins over the registry setting
    assert _refused(fam._require_die_write, DIE, ADMIN, CFG).detail["code"] == "take_required"


def test_the_label_of_the_process_is_the_default_label_of_its_takes(monkeypatch):
    from motor_ai_sim.routes import takes as rt
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    monkeypatch.setenv("MOTRES_TAKE_LABEL", "US · sandbox 7")
    fam._ctx_file().unlink()
    monkeypatch.setattr(rt, "_load_into_workspace", lambda *a, **k: {"ok": True})
    out = _route()
    assert out["take"]["label"] == "US · sandbox 7"


def _stamp(dies, by, die=DIE):
    p = dies / die / "die.yaml"
    import yaml
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    d["created_by"] = by
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")


def test_a_new_motor_nothing_is_attached_to_is_free_and_every_doubt_means_existing(dies, monkeypatch):
    from motor_ai_sim import die_rename
    monkeypatch.setenv("MOTRES_TAKE_ENFORCE", "all")
    me = "owner@example.com"
    monkeypatch.setattr(die_rename, "linked_stores", lambda *a, **k: [])
    assert fam._is_free_new_motor(DIE, me) is False                    # no created_by stamp: an older die is an existing motor
    _stamp(dies, me)
    assert fam._is_free_new_motor(DIE, me) is True
    fam._require_die_write(DIE, ADMIN, CFG)                            # saving and re-saving it is free
    assert fam._is_free_new_motor(DIE, "somebody@example.com") is False   # created by another account
    _write(dies / DIE / "L2.yaml", _cfg_doc("L2"))                     # a second configuration is attached
    assert fam._is_free_new_motor(DIE, me) is False
    (dies / DIE / "L2.yaml").unlink()
    monkeypatch.setattr(die_rename, "linked_stores", lambda *a, **k: ["projects"])
    assert fam._is_free_new_motor(DIE, me) is False                    # a project names it
    monkeypatch.setattr(die_rename, "linked_stores", lambda *a, **k: 1 / 0)
    assert fam._is_free_new_motor(DIE, me) is False                    # a store that cannot be read: existing


def test_history_restore_and_config_move_refuse_a_held_motor(monkeypatch):
    _take(ME)
    monkeypatch.setattr(fam, "_require_die_access", lambda *a, **k: {})
    monkeypatch.setattr(fam, "_who_of_header", lambda a: {"user": {"email": "agent2@example.com"}, "is_admin": True, "authorization": a})
    req = fam.HistoryRestore(die=DIE, config=CFG, stamp="20260101-000000")
    assert _refused(fam.configuration_history_restore, req, "Bearer x", None).detail["code"] == "held_by"
    mv = fam.ConfigMove(target_die="OTHER")
    assert _refused(fam.move_config, DIE, CFG, mv, False, {"user": {"email": "agent2@example.com"}, "is_admin": True}).detail["code"] == "held_by"


def test_the_approver_setting_defaults_to_the_admins_and_is_a_named_list(monkeypatch):
    from motor_ai_sim import auth
    from motor_ai_sim.routes import takes as rt
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"owner@example.com", "second@example.com"})
    assert rt.is_approver("second@example.com") is True
    rt.set_take_setting(rt.SettingRequest(name="approvers", value=["owner@example.com"]), _a={"email": "owner@example.com"})
    assert rt.is_approver("second@example.com") is False and rt.is_approver("owner@example.com") is True
    with pytest.raises(HTTPException):
        rt.set_take_setting(rt.SettingRequest(name="approvers", value=[]), _a={"email": "owner@example.com"})


def test_the_takes_list_gives_an_approver_the_settings_the_admin_page_edits(monkeypatch):
    from motor_ai_sim import auth
    from motor_ai_sim.routes import takes as rt
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"owner@example.com"})
    takes.set_limit("agent1@example.com", 2, "owner@example.com")
    plain = rt.list_takes(_w=ME)
    assert plain["can_manage"] is False and "settings" not in plain and plain["me"] == "agent1@example.com"
    full = rt.list_takes(_w=ADMIN)
    assert full["can_manage"] is True and full["settings"]["enforce"] == "agents" and full["limits"] == {"agent1@example.com": 2} and full["default_limit"] == 1


def test_the_context_is_set_before_the_geometry_is_loaded(monkeypatch):
    """First real take (2026-11-30): another locked die was still the ACTIVE one and the geometry lock check refused the taken motor's own geometry with
    423.  The editor's order is activate -> geometry; the take follows it."""
    from motor_ai_sim import api as _api
    from motor_ai_sim.routes import geometry as _geo, simulation as _sim, takes as rt
    calls = []
    monkeypatch.setattr(fam, "payload", lambda *a, **k: {"geometry": {"air_gap": 1.0}, "winding": {"phases": 3}, "sim": {"connection": "8S"}, "materials": {"magnet": "N52UH"}})
    monkeypatch.setattr(fam, "activate", lambda req, who: calls.append(("activate", req.die, req.config)))
    monkeypatch.setattr(_geo, "load_machine", lambda body, request=None: calls.append(("geometry",)))
    monkeypatch.setattr(_api, "update_material", lambda a: calls.append(("material", a.part)))
    monkeypatch.setattr(_sim, "update_sim_config", lambda p: calls.append(("sim",)))
    monkeypatch.setattr(fam, "live_target_problems", lambda d, c: {"ok": True, "context": {"die": d, "config": c}, "diffs": []})
    assert rt._load_into_workspace(DIE, CFG, {}, None)["ok"] is True
    assert [c[0] for c in calls] == ["activate", "geometry", "material", "sim"]


def test_the_check_says_whether_a_take_is_ready_for_work(monkeypatch, dies):
    from motor_ai_sim.routes import takes as rt
    t = _take(ME)
    monkeypatch.setattr(fam, "live_target_problems", lambda d, c: {"ok": True, "context": {"die": d, "config": c}, "diffs": []})
    out = rt.check_take(t["id"], _w=ME)
    assert out["ready"] is True and out["catalog_changed"] is False and out["live"]["ok"] is True and out["mine"] is True
    monkeypatch.setattr(fam, "live_target_problems", lambda d, c: {"ok": False, "context": None, "diffs": ["tooth_width 9.0 -> 11.0"]})
    assert rt.check_take(t["id"], _w=ME)["ready"] is False                      # the loaded machine is another one
    p = dies / DIE / f"{CFG}.yaml"
    p.write_text(p.read_text(encoding="utf-8") + "\n# edited by somebody else\n", encoding="utf-8")
    monkeypatch.setattr(fam, "live_target_problems", lambda d, c: {"ok": True, "context": None, "diffs": []})
    out = rt.check_take(t["id"], _w=ME)
    assert out["catalog_changed"] is True and out["ready"] is False             # the catalogue moved under the take
    assert _refused(rt.check_take, t["id"], _w=OTHER).detail["code"] == "not_holder"
    assert rt.check_take(t["id"], _w=ADMIN)["mine"] is False                    # an administrator may look
    assert _refused(rt.check_take, "tk_nope", _w=ME).status_code == 404


# ── a workspace that holds an OLDER version of the motor than the catalogue's (2026-12-09: the die's insulation was changed, the take then showed the old value as the taker's edits) ──

def _change_the_die(dies, **geo):
    from tests.test_duty_save_lamination_move import _yaml
    doc = _yaml(dies / DIE / "die.yaml")
    doc["geometry"].update(geo)
    _write(dies / DIE / "die.yaml", doc)


def test_the_design_signature_follows_the_design_not_a_saved_duty(dies):
    before = fam.catalog_design_sig(DIE, CFG)
    _write_duty(ME)                                                # a duty save changes the configuration file, not the design
    assert fam.catalog_design_sig(DIE, CFG) == before
    _change_the_die(dies, air_gap=fam.payload(DIE, CFG, None, None)["geometry"]["air_gap"] + 0.1)
    assert fam.catalog_design_sig(DIE, CFG) != before


def test_a_workspace_older_than_the_catalogue_is_not_kept_as_the_takers_edits(monkeypatch, dies):
    old = fam.payload(DIE, CFG, None, None)["geometry"]
    sig_at_load = fam.catalog_design_sig(DIE, CFG)
    _change_the_die(dies, air_gap=old["air_gap"] + 0.1)           # somebody changes the stored die after the workspace loaded it
    rt, loaded = _state(monkeypatch, {"die": DIE, "config": CFG, "design_sig": sig_at_load}, dict(old))
    e = _refused(_route)
    assert e.status_code == 409 and e.detail["code"] == "workspace_older_than_catalogue" and "air_gap" in e.detail["edited"]
    assert takes.active() == [] and loaded == []                  # nothing was taken, nothing kept as "edits"
    out = _route(replace=True)
    assert loaded == [1] and out["kept_workspace"] is False and len(takes.active()) == 1
    assert takes.active()[0].get("working_keys") in (None, [])


def test_real_edits_on_an_unchanged_motor_are_still_kept_and_a_context_without_a_signature_behaves_as_before(monkeypatch):
    stored = fam.payload(DIE, CFG, None, None)["geometry"]
    edited = dict(stored, air_gap=stored["air_gap"] + 0.1)
    rt, loaded = _state(monkeypatch, {"die": DIE, "config": CFG, "design_sig": fam.catalog_design_sig(DIE, CFG)}, edited)
    out = _route()
    assert loaded == [] and out["kept_workspace"] is True and out["edited"] == ["air_gap"]
    takes.release(takes.active()[0]["id"], "agent1@example.com", False, "done")
    rt, loaded = _state(monkeypatch, {"die": DIE, "config": CFG}, edited)                 # a context written before the signature existed
    out = _route()
    assert loaded == [] and out["kept_workspace"] is True
