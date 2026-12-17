"""A solve that NAMES its machine solves that machine or nothing (coordinator 2026-12-17, ``jobs.check_named_target``): the run takes the
named configuration's coil edits and mechanical losses, so a name that does not resolve must never quietly fall back to the loaded context.

Over the real stack (``POST /api/coupled/run``, the queued wrapper); ``jobs.run_job`` is replaced by a recorder, so the gate runs for
real and nothing is solved.  Pinned per caller:
* an identified agent account: a visible configuration passes with its target unchanged; a hidden or a missing one is the same 404, no
  run; its own workspace copy passes; a seeded take on a configuration it has no grant on passes (not stricter than today);
* the admin: any existing configuration passes, a missing one is a 404;
* no bound caller (the headless optimiser's subprocess, an agent-job container): the target is kept, a missing configuration fails loudly;
* the check itself failing: the target is kept, never dropped;
* nothing named: unchanged.
Synthetic data only."""
from __future__ import annotations

import json

import pytest
import yaml
from fastapi import HTTPException
from fastapi.testclient import TestClient

from motor_ai_sim import jobs as J
from motor_ai_sim import takes
from motor_ai_sim import workspace as W

OWNER = "owner@example.com"
AGENT, AGENT2 = "agent7@motres.test", "agent8@motres.test"
DIE, VIS, HID = "Generic Die 1", "L50", "L51"
GEO = {"num_slots": 12, "num_poles": 14, "stator_diameter": 80, "motor_length": 50, "wire_width": 0.4, "wire_height": 0.49,
       "num_wires_per_slot": 60, "air_gap": 0.5}


def _cfg(name: str, private: bool = False) -> str:
    doc = {"name": name, "die": DIE, "role": "motor", "locked": False, "winding": {"connection": "4S"},
           "duties": [{"name": "peak", "mode": "motor", "current_arms": 40.0, "rpm": 3000.0, "gamma_deg": 10.0}]}
    return ("visibility: private\n" if private else "") + yaml.safe_dump(doc, sort_keys=False)


@pytest.fixture()
def stack(tmp_path, monkeypatch):
    from motor_ai_sim import agent_keys as K, auth, motor_access as MA, users as U
    from motor_ai_sim.api import app
    from motor_ai_sim.routes import family
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-solve-target-gate-1234")
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setenv(W.ENV_SHARED_ROOT, str(tmp_path / "shared"))
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)
    monkeypatch.delenv("CATALOG_GRANT_ALL_REGISTERED", raising=False)
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {OWNER})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(family, "live_target_problems", lambda d, c: {"ok": True, "context": None, "diffs": []})
    U.create_user(OWNER, "password-owner", role="admin", name="Owner")
    U.create_agent_user(AGENT, role="engineer")
    U.create_agent_user(AGENT2, role="engineer")
    d = tmp_path / "shared" / "dies" / DIE
    d.mkdir(parents=True)
    (d / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": dict(GEO)}, sort_keys=False), encoding="utf-8")
    (d / f"{VIS}.yaml").write_text(_cfg(VIS), encoding="utf-8")
    (d / f"{HID}.yaml").write_text(_cfg(HID, private=True), encoding="utf-8")
    monkeypatch.setattr(MA, "die_access_file", lambda: tmp_path / "die_access.json")
    MA.set_die_access(DIE, visibility="public")                     # the die is open; L51 is private (no grant), L50 inherits
    keys = {e: K.create_key(e, "solve target gate test", scopes=["web_api"])[0] for e in (AGENT, AGENT2)}
    seen: list = []

    def fake_run_job(kind, work, **k):                              # the gate ran before this; nothing is solved
        seen.append(dict(k.get("target") or {}))
        return {"stub": True, "target": k.get("target")}
    monkeypatch.setattr(J, "run_job", fake_run_job)
    c = TestClient(app)
    c.seen = seen
    c.tmp = tmp_path
    c.agent = lambda e=AGENT, **x: {"Authorization": "Bearer " + keys[e], **x}            # noqa: E731
    c.owner = lambda **x: {"Authorization": "Bearer " + U.issue_token(OWNER), **x}          # noqa: E731
    return c


def _run(c, headers, config, die=DIE):
    return c.post("/api/coupled/run", json={"die": die, "config": config, "duty": "peak"}, headers=headers)


def _missing(r, cfg):
    return r.status_code == 404 and r.json().get("detail") == f"configuration not found: {cfg}.yaml"


# ── (1) an identified agent account over the web API ──────────────────────────────────────────────────────────────────────────────────────────

def test_a_visible_named_configuration_runs_with_its_target_unchanged(stack):
    c = stack
    r = _run(c, c.agent(), VIS)
    assert r.status_code == 200, r.text
    assert c.seen == [{"die": DIE, "config": VIS, "duty": "peak"}]


def test_a_hidden_and_a_missing_configuration_answer_alike_and_nothing_runs(stack):
    c = stack
    hid, miss = _run(c, c.agent(), HID), _run(c, c.agent(), "L99")
    assert _missing(hid, HID), hid.text
    assert _missing(miss, "L99"), miss.text
    assert c.seen == []


def test_a_missing_die_is_a_404_too(stack):
    c = stack
    assert _missing(_run(c, c.agent(), VIS, die="No Such Die"), VIS)
    assert c.seen == []


def test_the_agents_own_workspace_copy_runs(stack):
    c = stack
    own = c.tmp / "workspaces" / W.workspace_id(AGENT) / "dies" / "Own Die 1"
    own.mkdir(parents=True)
    (own / "die.yaml").write_text(yaml.safe_dump({"name": "Own Die 1", "geometry": dict(GEO)}), encoding="utf-8")
    (own / "L1.yaml").write_text(_cfg("L1"), encoding="utf-8")
    r = _run(c, c.agent(), "L1", die="Own Die 1")
    assert r.status_code == 200, r.text
    assert c.seen == [{"die": "Own Die 1", "config": "L1", "duty": "peak"}]
    assert _missing(_run(c, c.agent(AGENT2), "L1", die="Own Die 1"), "L1")             # another account's copy does not exist for him


# ── (2) the take holder: not stricter than today ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_take_on_a_configuration_without_a_grant_is_refused_at_the_take_itself(stack):
    c = stack
    r = c.post("/api/take", json={"die": DIE, "config": HID, "load": False, "purpose": "recompute"}, headers=c.agent())
    assert r.status_code == 404                                                         # so through the API it cannot arise


def test_a_seeded_take_on_a_configuration_without_a_grant_still_runs(stack):
    c = stack
    t = takes.create(DIE, HID, "config", AGENT, "x", "recompute", "fp")                 # created internally, the grant missing
    takes.seed_yaml_layer(t)
    r = _run(c, c.agent(**{"X-Take-Id": t["id"]}), HID)
    assert r.status_code == 200, r.text
    assert c.seen == [{"die": DIE, "config": HID, "duty": "peak"}]


def test_a_take_on_a_visible_configuration_runs(stack):
    c = stack
    tid = c.post("/api/take", json={"die": DIE, "config": VIS, "load": False, "purpose": "recompute"}, headers=c.agent()).json()["take"]["id"]
    r = _run(c, c.agent(**{"X-Take-Id": tid}), VIS)
    assert r.status_code == 200, r.text
    assert c.seen == [{"die": DIE, "config": VIS, "duty": "peak"}]


# ── the admin ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_admin_runs_any_existing_configuration_and_never_a_missing_one(stack):
    c = stack
    assert _run(c, c.owner(), HID).status_code == 200
    assert _missing(_run(c, c.owner(), "L99"), "L99")
    assert c.seen == [{"die": DIE, "config": HID, "duty": "peak"}]


# ── (2b) no bound caller: the headless optimiser's subprocess, an agent-job container ─────────────────────────────────────────────────────────

@pytest.fixture()
def unbound(tmp_path, monkeypatch):
    """Layering off, the catalog is the folder MOTOR_AI_SIM_CONFIG names (what the job scripts build under /job/cfg), no caller bound."""
    from motor_ai_sim.routes import family
    monkeypatch.delenv(W.ENV_WORKSPACES_ROOT, raising=False)
    d = tmp_path / "cfg" / "dies" / DIE
    d.mkdir(parents=True)
    (d / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "geometry": dict(GEO)}), encoding="utf-8")
    (d / f"{HID}.yaml").write_text(_cfg(HID, private=True), encoding="utf-8")
    monkeypatch.setitem(family.__dict__, "_DIES_DIR", tmp_path / "cfg" / "dies")
    assert W.caller() is None
    return tmp_path


def test_without_a_caller_an_existing_target_is_kept_even_if_marked_private(unbound):
    J.check_named_target({"die": DIE, "config": HID})                                   # no identity: no visibility question, no error


def test_without_a_caller_a_missing_configuration_fails_loudly(unbound):
    with pytest.raises(HTTPException) as e:
        J.check_named_target({"die": DIE, "config": "L99"})
    assert e.value.status_code == 404 and e.value.detail == "configuration not found: L99.yaml"


def test_nothing_named_is_unchanged(unbound):
    J.check_named_target({})


# ── the check failing keeps the target ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_failing_visibility_check_keeps_the_target(stack, monkeypatch):
    from motor_ai_sim.routes import family
    c = stack

    def boom(*a, **k):
        raise RuntimeError("grant store unreadable")
    monkeypatch.setattr(family, "_require_die_access", boom)
    r = _run(c, c.agent(), HID)
    assert r.status_code == 200, r.text
    assert c.seen == [{"die": DIE, "config": HID, "duty": "peak"}]


def test_a_failing_existence_check_keeps_the_target(stack, monkeypatch):
    from motor_ai_sim.routes import family
    c = stack
    monkeypatch.setattr(family, "_cfg_file", lambda d, cfg: (_ for _ in ()).throw(OSError("disk")))
    r = _run(c, c.agent(), VIS)
    assert r.status_code == 200, r.text
    assert c.seen == [{"die": DIE, "config": VIS, "duty": "peak"}]


def test_a_request_without_a_named_machine_runs_on_the_loaded_context(stack):
    c = stack
    root = c.tmp / "workspaces" / W.workspace_id(AGENT)
    root.mkdir(parents=True, exist_ok=True)
    (root / ".family_context.json").write_text(json.dumps({"die": DIE, "config": VIS}), encoding="utf-8")
    r = c.post("/api/coupled/run", json={"duty": "peak"}, headers=c.agent())
    assert r.status_code == 200, r.text
    assert c.seen == [{}]                                                               # resolved to the loaded context at registration, as before


def test_a_name_cut_by_the_target_is_not_judged(unbound):
    """``run_target.clean`` keeps 120 characters of a name (the live catalog's longest: die 50, configuration 28): a cut name cannot be
    looked up, so the target is kept as before instead of reading as missing."""
    J.check_named_target({"die": "D" * 120, "config": "L1"})
    J.check_named_target({"die": DIE, "config": "C" * 120})
