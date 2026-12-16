"""An agent account (agent1..4, registry ``kind: agent``, role engineer, never admin) goes the WHOLE way of a motor change under its own take, without the owner's
account (owner 2026-12-02): take -> set -> report -> the owner's approval -> promote.  Over the real stack (key -> middleware -> route).  Generic fixtures only."""
from __future__ import annotations

import json

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim import duty_results as dr
from motor_ai_sim import takes
from motor_ai_sim import workspace as W

DIE, CFG = "Generic Die 1", "L50"
OWNER, AGENT, AGENT2, ENG = "owner@example.com", "agent7@example.com", "agent8@example.com", "engineer@example.com"
GEO = {"stator_diameter": 100.0, "num_slots": 12, "num_poles": 14, "core_thickness": 6.5, "slot_height": 19.3, "air_gap": 1.0, "magnet_height": 5.0,
       "rotor_house_height": 4.0, "tooth_width": 9.0, "slot_width": 7.74, "motor_length": 50}
CAD = {"thermal_path": {"rotor_face_open_fraction": 0.4}, "A": {"card": "6001"}, "temp_c": 40.0}      # the CAD basis a caller without the NDA never keeps in a workspace
DUTY = {"name": "rated", "mode": "motor", "current_arms": 55.0, "rpm": 2000.0, "gamma_deg": 0.0}
GATED = (("PUT", "/api/geometry/load"), ("PATCH", "/api/materials"), ("PATCH", "/api/simulation/config"))


@pytest.fixture()
def stack(tmp_path, monkeypatch):
    from motor_ai_sim import agent_keys as K, auth, users as U
    from motor_ai_sim.api import app
    from motor_ai_sim.routes import family
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-agent-take-path-1234")
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setenv(W.ENV_SHARED_ROOT, str(tmp_path / "shared"))
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {OWNER})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(family, "_live_parts", lambda: {})
    monkeypatch.setattr(family, "_autolink_new_config", lambda *a, **k: None)
    monkeypatch.setattr(family, "live_target_problems", lambda d, c: {"ok": True, "context": None, "diffs": []})
    monkeypatch.setattr(family, "_require_die_access", lambda die, authorization, cfg=None, *a, **k: None)
    U.create_user(OWNER, "password-owner", role="admin", name="Owner")
    U.create_user(ENG, "password-eng", role="engineer", name="Engineer")
    U.create_agent_user(AGENT, role="engineer")
    U.create_agent_user(AGENT2, role="engineer")
    d = tmp_path / "shared" / "dies" / DIE
    d.mkdir(parents=True)
    (d / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": dict(GEO)}, sort_keys=False), encoding="utf-8")
    (d / f"{CFG}.yaml").write_text(yaml.safe_dump({"name": CFG, "die": DIE, "role": "motor", "locked": False, "geometry_overrides": {"motor_length": 50}, "winding": {"connection": "4S"},
                                                    "materials": {"magnet": "N52UH"}, "bearings": CAD,
                                                    "duties": [{"name": "peak", "mode": "motor", "current_arms": 40.0, "rpm": 3000.0, "gamma_deg": 10.0}]}, sort_keys=False), encoding="utf-8")
    (tmp_path / "shared" / ".duty_results.json").write_text(json.dumps({"version": dr.VERSION, "results": {DIE: {CFG: {"peak": {"coupled": {"computed_at": "2026-11-01T10:00:00", "torque_nm": 5.0, "efficiency_pct": 90.0}}}}}, "history": {}}), encoding="utf-8")
    keys = {e: K.create_key(e, "agent take path test", scopes=["web_api"])[0] for e in (AGENT, AGENT2)}
    c = TestClient(app)
    c.shared = d
    c.agent = lambda e=AGENT, **x: {"Authorization": "Bearer " + keys[e], **x}                        # noqa: E731
    c.owner = lambda **x: {"Authorization": "Bearer " + U.issue_token(OWNER), **x}                      # noqa: E731
    c.eng = lambda **x: {"Authorization": "Bearer " + U.issue_token(ENG), **x}                          # noqa: E731
    c.bytes = lambda: {p.name: p.read_bytes() for p in sorted(d.glob("*.yaml"))}
    return c


def _take(c, who=None, **kw):
    r = c.post("/api/take", json={"die": DIE, "config": CFG, "load": False, "purpose": "agent recompute", **kw}, headers=who or c.agent())
    assert r.status_code == 200, r.text
    return r.json()


def _gate_refused(r):
    return r.status_code == 403 and isinstance(r.json(), dict) and r.json().get("required_role") == "admin"


def _call(c, method, path, headers):
    return c.request(method, path, headers=headers, json={"rpm": 1000.0} if path.endswith("/config") else {"geometry": {}, "winding": {}} if path.endswith("/load") else {"part": "magnet", "material": "N52UH"})


# ── a) the three routes of the load, under the account's own take ───────────────────────────────────────────────────────────────────────────────────────────

def test_an_agent_without_a_take_is_refused_on_the_three_routes(stack):
    c = stack
    for m, p in GATED:
        assert _gate_refused(_call(c, m, p, c.agent())), (m, p)
        assert _gate_refused(_call(c, m, p, c.agent(**{"X-Take-Id": "tk_unknown"}))), (m, p)         # a header naming nothing selects nothing


def test_an_agent_under_its_own_take_passes_the_three_routes(stack):
    c = stack
    tid = _take(c)["take"]["id"]
    for m, p in GATED:
        assert not _gate_refused(_call(c, m, p, c.agent(**{"X-Take-Id": tid}))), (m, p)
    r = _call(c, "PATCH", "/api/simulation/config", c.agent(**{"X-Take-Id": tid}))
    assert r.status_code == 200, r.text


def test_another_accounts_take_id_does_not_open_them(stack):
    c = stack
    other = _take(c, c.agent(AGENT2))["take"]["id"]                                                     # agent8 holds it; agent7 sends its id
    for m, p in GATED:
        assert _gate_refused(_call(c, m, p, c.agent(AGENT, **{"X-Take-Id": other}))), (m, p)
    own = takes.create("Other Die", "A", "config", AGENT, "x", "x", "fp")
    assert not _gate_refused(_call(c, "PATCH", "/api/simulation/config", c.agent(AGENT, **{"X-Take-Id": own["id"]})))      # control: the account's own id does


def test_a_released_take_closes_them_again(stack):
    c = stack
    tid = _take(c)["take"]["id"]
    assert c.delete(f"/api/take/{tid}", headers=c.agent()).status_code == 200
    for m, p in GATED:
        assert _gate_refused(_call(c, m, p, c.agent(**{"X-Take-Id": tid}))), (m, p)


def test_a_plain_engineer_with_a_take_stays_closed_and_nothing_else_opens_for_the_agent(stack, monkeypatch):
    from motor_ai_sim import auth
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)                                                     # a session token meets the gate only while it is enforced (a key always does)
    c = stack
    t = takes.create("Another Die", "A", "config", ENG, "x", "x", "fp")
    for m, p in GATED:
        assert _gate_refused(_call(c, m, p, c.eng(**{"X-Take-Id": t["id"]}))), (m, p)                    # the exception is the agent accounts', not every engineer's
    tid = _take(c)["take"]["id"]
    h = c.agent(**{"X-Take-Id": tid})
    assert _gate_refused(c.post("/api/geometry/parameter", json={}, headers=h))                          # other routes of the same prefixes stay admin
    assert _gate_refused(c.patch("/api/mesh/config", json={}, headers=h))
    assert _gate_refused(c.post("/api/geometry/reset", json={}, headers=h))
    assert _gate_refused(c.patch("/api/materials/global", json={}, headers=h)) or c.patch("/api/materials/global", json={}, headers=h).status_code in (404, 405)


# ── b) the take layer of an agent account: files, duties, results ────────────────────────────────────────────────────────────────────────────────────────────

def test_the_take_of_an_agent_seeds_the_die_files_into_its_layer(stack):
    c = stack
    body = _take(c)
    assert body["layer"]["files_copied"] == 2 and body["layer"]["configurations_copied"] >= 1                 # die.yaml + the configuration; the stored results
    assert sorted(p.name for p in (takes.dies_layer_dir(body["take"]["id"]) / DIE).glob("*.yaml")) == ["L50.yaml", "die.yaml"]


def test_the_agents_duty_save_lands_in_its_layer_and_the_catalogue_stays_as_before(stack):
    c = stack
    before = c.bytes()
    tid = _take(c)["take"]["id"]
    mine = c.agent(**{"X-Take-Id": tid})
    r = c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": DUTY}, headers=mine)
    assert r.status_code == 200, r.text
    assert c.bytes() == before                                                                          # the shared die folder is byte-for-byte what it was
    layer = yaml.safe_load((takes.dies_layer_dir(tid) / DIE / f"{CFG}.yaml").read_text(encoding="utf-8"))
    assert [d["name"] for d in layer["duties"]] == ["peak", "rated"]
    assert layer["bearings"] == CAD                                                                     # the CAD basis is NOT scrubbed out of the working copy that a promote writes back
    # everybody else - another account, the same account without the id - reads the catalogue
    assert '"rated"' not in json.dumps(c.get("/api/family/tree", headers=c.owner()).json())
    assert '"rated"' not in json.dumps(c.get("/api/family/tree", headers=c.agent()).json())
    assert '"rated"' in json.dumps(c.get("/api/family/tree", headers=mine).json())
    # no workspace copy of the die was made on the side
    assert not list((W.workspaces_root() or W.process_workspace().root).glob("*/dies/%s" % DIE))


def test_the_agents_stored_result_goes_to_its_layer_and_the_report_sees_it(stack):
    c = stack
    tid = _take(c)["take"]["id"]
    with W.use_workspace(W.workspace_for_identity(AGENT)), W.use_caller({"id": AGENT, "is_admin": False, "role": "engineer", "solve_exempt": True}):
        tok = takes.set_request_take_id(tid)
        try:
            assert dr.record(DIE, CFG, "peak", "coupled", {"computed_at": "2026-12-02T10:00:00", "torque_nm": 5.5, "efficiency_pct": 92.0}) is True
        finally:
            takes.reset_request_take_id(tok)
    shared = json.loads((c.shared.parent.parent / ".duty_results.json").read_text(encoding="utf-8"))
    assert shared["results"][DIE][CFG]["peak"]["coupled"]["torque_nm"] == 5.0                            # the catalogue's row is untouched
    rep = c.get(f"/api/take/{tid}/report", headers=c.agent()).json()
    assert [r["after"]["torque_nm"] for r in rep["results"]] == [5.5] and rep["class"] == "recompute"


def test_a_workspace_save_of_an_agent_without_a_take_is_still_scrubbed(stack):
    c = stack
    r = c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": DUTY}, headers=c.agent())
    assert r.status_code == 200, r.text                                                                 # as before: a copy in its own workspace, with no CAD basis
    copies = list((W.workspaces_root()).glob("*/dies/%s/%s.yaml" % (DIE, CFG)))
    assert len(copies) == 1 and "thermal_path" not in copies[0].read_text(encoding="utf-8")


# ── c) approval and promote ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_whole_way_take_set_report_approve_promote(stack):
    c = stack
    tid = _take(c)["take"]["id"]
    mine = c.agent(**{"X-Take-Id": tid})
    assert c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": DUTY}, headers=mine).status_code == 200
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    assert rep["class"] == "design" and rep["needs_approval"] and not rep["approved"]
    # the agent neither approves its own change nor saves it before the owner's yes
    assert c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=mine).status_code == 403
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=mine)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "approval_required"
    # another account (even the owner) does not promote the agent's take: the holder only
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=c.owner())
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_holder"
    assert c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.owner()).status_code == 200
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=mine)
    assert r.status_code == 200, r.text
    saved = yaml.safe_load((c.shared / f"{CFG}.yaml").read_text(encoding="utf-8"))
    assert [d["name"] for d in saved["duties"]] == ["peak", "rated"] and saved["bearings"] == CAD       # the catalogue now holds the change, CAD basis intact
    assert not [t for t in takes.active() if t["id"] == tid]


def test_promote_honours_dry_run_in_the_query_and_never_saves_for_real_on_it(stack):
    c = stack
    tid = _take(c)["take"]["id"]
    mine = c.agent(**{"X-Take-Id": tid})
    c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": DUTY}, headers=mine)
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    assert c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.owner()).status_code == 200
    before = (c.shared / f"{CFG}.yaml").read_bytes()
    for q in ("1", "true"):
        r = c.post(f"/api/take/{tid}/promote?dry_run={q}", json={}, headers=mine)
        assert r.status_code == 200, r.text
        assert (c.shared / f"{CFG}.yaml").read_bytes() == before and [t for t in takes.active() if t["id"] == tid]
    r = c.post(f"/api/take/{tid}/promote?dry_run=maybe", json={}, headers=mine)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "bad_dry_run"
    assert (c.shared / f"{CFG}.yaml").read_bytes() == before
    r = c.post(f"/api/take/{tid}/promote?dry_run=0", json={}, headers=mine)                              # an explicit no is a real save
    assert r.status_code == 200 and (c.shared / f"{CFG}.yaml").read_bytes() != before


def test_an_approval_of_a_changed_list_does_not_carry_over_and_a_foreign_id_cannot_promote(stack):
    c = stack
    tid = _take(c)["take"]["id"]
    mine = c.agent(**{"X-Take-Id": tid})
    c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": DUTY}, headers=mine)
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    assert c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.owner()).status_code == 200
    c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": {**DUTY, "name": "second"}}, headers=mine)     # the list changed after the yes
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=mine)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "approval_required"
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=c.agent(AGENT2, **{"X-Take-Id": tid}))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_holder"


def test_an_agent_write_with_another_accounts_take_id_does_not_reach_that_layer(stack):
    c = stack
    other = _take(c, c.agent(AGENT2))["take"]["id"]                                                      # agent8 holds the motor
    before = c.bytes()
    r = c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": DUTY}, headers=c.agent(AGENT, **{"X-Take-Id": other}))
    assert r.status_code == 200, r.text                                                                 # the id selects nothing: a copy in agent7's own workspace, as before
    assert c.bytes() == before
    assert "rated" not in (takes.dies_layer_dir(other) / DIE / f"{CFG}.yaml").read_text(encoding="utf-8")


# ── c) what the workspace holds that a take would refuse to replace ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_workspace_probe_is_clean_for_a_fresh_account_and_reads_open_to_an_agent(stack):
    r = stack.get("/api/takes/workspace", headers=stack.agent())
    assert r.status_code == 200, r.text
    assert r.json() == {"unsaved": False, "context": None, "edited": []} or r.json()["unsaved"] is False


def test_a_rename_asked_by_an_agent_holder_leaves_the_new_file_in_the_shared_catalogue(stack):
    """The rename runs inside the agent's own request: it must write the catalogue die in place (not a copy-on-write workspace copy) and must not report 'done' without the new file."""
    c = stack
    new = "L50-16t"
    tid = _take(c)["take"]["id"]
    mine = c.agent(**{"X-Take-Id": tid})
    assert c.post(f"/api/take/{tid}/rename", json={"name": new}, headers=mine).status_code == 200
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    assert c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.owner()).status_code == 200
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=mine)
    assert r.status_code == 200, r.text
    assert r.json()["renamed"]["to"] == new
    assert (c.shared / f"{new}.yaml").is_file() and not (c.shared / f"{CFG}.yaml").exists()
    assert yaml.safe_load((c.shared / f"{new}.yaml").read_text(encoding="utf-8"))["name"] == new
    import glob
    manifest = json.loads(open(sorted(glob.glob(str(c.shared.parent.parent / ".config_moves" / "*")))[-1] + "/manifest.json", encoding="utf-8").read())
    assert manifest["status"] == "done"


def test_a_rename_whose_target_file_did_not_land_is_rolled_back_not_done(stack, monkeypatch):
    from motor_ai_sim import config_move as cm
    from motor_ai_sim.routes import family
    c = stack
    real = family._save_yaml
    monkeypatch.setattr(family, "_save_yaml", lambda p, d, *a, **k: None if p.name == "L50-16t.yaml" else real(p, d, *a, **k))     # a save that goes nowhere
    import pytest
    with pytest.raises(cm.MoveIncomplete):
        cm.run(family, DIE, CFG, DIE, src_dir=c.shared, dst_dir=c.shared, dry_run=False, copy=False, glob_scope=True, actor="x", new_cfg="L50-16t")
    assert (c.shared / f"{CFG}.yaml").is_file() and not (c.shared / "L50-16t.yaml").exists()


# ── c) the geometry write of an agent inside its own take (owner 2026-12-09: a configuration with other turns, wire, insulation through the interface) ─────────

WIRE = {"num_wires_per_slot": 25, "wire_height": 0.5, "insulation_thickness": 0.2}


def test_the_geometry_write_opens_only_inside_the_agents_own_active_take(stack):
    c = stack
    url = "/api/geometry?allow_die_transition=false"
    assert _gate_refused(c.put(url, json=WIRE, headers=c.agent()))                                      # no take
    assert _gate_refused(c.put(url, json=WIRE, headers=c.agent(**{"X-Take-Id": "tk_unknown"})))
    other = takes.create("Other Die", "A", "config", AGENT2, "x", "x", "fp")["id"]
    assert _gate_refused(c.put(url, json=WIRE, headers=c.agent(AGENT, **{"X-Take-Id": other})))         # another holder's id
    tid = _take(c)["take"]["id"]
    assert not _gate_refused(c.put(url, json=WIRE, headers=c.agent(**{"X-Take-Id": tid})))
    assert c.delete(f"/api/take/{tid}", headers=c.agent()).status_code == 200
    assert _gate_refused(c.put(url, json=WIRE, headers=c.agent(**{"X-Take-Id": tid})))                  # released


def test_an_agent_never_creates_a_die_through_the_geometry_write(stack):
    c = stack
    before = c.bytes()
    dies = sorted(p.name for p in c.shared.parent.iterdir())
    tid = _take(c)["take"]["id"]
    h = c.agent(**{"X-Take-Id": tid})
    for u in ("/api/geometry?allow_new_die=true", "/api/geometry?allow_new_die=1&allow_die_transition=true"):
        r = c.put(u, json=WIRE, headers=h)
        assert r.status_code == 403 and "never creates a die" in r.text, (u, r.status_code, r.text)
    r = c.put("/api/geometry", json=dict(WIRE, allow_new_die=True), headers=h)                          # the body flag is the same ask
    assert r.status_code == 403, r.text
    assert c.bytes() == before and sorted(p.name for p in c.shared.parent.iterdir()) == dies


def test_the_agents_geometry_write_changes_nothing_in_the_shared_catalogue(stack):
    c = stack
    before = c.bytes()
    tid = _take(c)["take"]["id"]
    r = c.put("/api/geometry?allow_die_transition=false", json=WIRE, headers=c.agent(**{"X-Take-Id": tid}))
    assert r.status_code == 200, r.text
    assert c.bytes() == before


def test_a_new_configuration_with_other_wire_goes_the_whole_way_inside_a_whole_motor_take(stack):
    c = stack
    before = c.bytes()
    tid = _take(c, scope="die")["take"]["id"]
    h = c.agent(**{"X-Take-Id": tid})
    assert c.put("/api/geometry?allow_die_transition=false", json=WIRE, headers=h).status_code == 200
    r = c.post("/api/family/config", json={"die": DIE, "name": "L50-25T", "role": "motor"}, headers=h)
    assert r.status_code == 200, r.text
    assert c.bytes() == before                                                                          # the shared catalogue is untouched until the owner approves a promote
    layer = takes.dies_layer_dir(tid) / DIE
    made = sorted(layer.glob("L50-25T*.yaml"))                                                          # the name carries the account's suffix (the naming rule)
    assert len(made) == 1 and made[0].name == "%s.yaml" % r.json()["config"]
    new = yaml.safe_load(made[0].read_text(encoding="utf-8"))
    assert new["geometry_overrides"]["num_wires_per_slot"] == 25
    assert sorted(p.name for p in c.shared.parent.iterdir()) == [DIE]                                   # no die was created

# ── d) a material assigned inside a take lands in the layer's configuration (2026-12-09: promoted L150 kept its old magnet next to duties solved with the new one) ──

def _mat(c, h, material="N48H"):
    return c.patch("/api/materials", json={"part": "magnet", "material": material}, headers=h)


def test_a_material_assigned_inside_a_take_lands_in_the_layer_configuration_and_the_report_names_it(stack, monkeypatch):
    from motor_ai_sim import take_promote as tp
    from motor_ai_sim.routes import family
    monkeypatch.setattr(family, "_read_ctx", lambda: {"die": DIE, "config": CFG})                       # the machine the holder loaded
    c = stack
    before = c.bytes()
    tid = _take(c)["take"]["id"]
    h = c.agent(**{"X-Take-Id": tid})
    r = _mat(c, h)
    assert r.status_code == 200, r.text
    assert r.json()["take_config"] == {"die": DIE, "config": CFG, "part": "magnet", "before": "N52UH", "after": "N48H"}
    layer = yaml.safe_load((takes.dies_layer_dir(tid) / DIE / f"{CFG}.yaml").read_text(encoding="utf-8"))
    assert layer["materials"]["magnet"] == "N48H"
    assert c.bytes() == before                                                                          # the catalogue is the owner's until the promote
    rep = tp.report(next(t for t in takes.active() if t["id"] == tid))
    assert rep["class"] == "design" and rep["needs_approval"]
    assert [(k["group"], k["path"], k["before"], k["after"]) for k in rep["keys"]] == [("materials", "materials.magnet", "N52UH", "N48H")]


def test_a_material_assigned_without_a_take_or_into_a_locked_configuration_does_not_touch_the_catalogue(stack, monkeypatch):
    from motor_ai_sim.routes import family
    monkeypatch.setattr(family, "_read_ctx", lambda: {"die": DIE, "config": CFG})
    c = stack
    before = c.bytes()
    r = _mat(c, c.agent(**{"X-Take-Id": "tk_unknown"}))
    assert r.status_code in (200, 403) and "take_config" not in r.text
    assert c.bytes() == before
    tid = _take(c)["take"]["id"]
    lay = takes.dies_layer_dir(tid) / DIE / f"{CFG}.yaml"
    doc = yaml.safe_load(lay.read_text(encoding="utf-8")); doc["locked"] = True
    lay.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    r = _mat(c, c.agent(**{"X-Take-Id": tid}))
    assert r.status_code == 409 and "locked" in r.text, r.text
    assert yaml.safe_load(lay.read_text(encoding="utf-8"))["materials"]["magnet"] == "N52UH"
