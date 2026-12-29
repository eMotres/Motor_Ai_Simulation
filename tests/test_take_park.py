"""Park and resume a take over the real stack (owner 2026-12-25: between two commands no account is occupied): the working copy stays byte for byte, what the workspace held
beside it travels in the take's record, and the motor is loaded for real on the account that resumes it.  Generic fixtures only."""
from __future__ import annotations

import json
import threading

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim import takes as tk
from motor_ai_sim import workspace as W

DIE, CFG, CFG2 = "Generic Die 1", "L50", "L60"
ONE, TWO, BOSS, CUST = "agent1@motresres.com", "agent2@motresres.com", "boss@example.com", "customer@example.com"


@pytest.fixture()
def site(tmp_path, monkeypatch):
    from motor_ai_sim import agent_keys as K, auth, users as U
    from motor_ai_sim.api import app
    from motor_ai_sim.config import get_config
    from motor_ai_sim.routes import family
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-take-park-1234567890")
    monkeypatch.setenv("MCP_KEYS_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_WEB_API_ACCOUNTS", ONE + "," + TWO)
    monkeypatch.setenv("MCP_RATE_PER_MIN", "1000")
    K.reset_quotas()
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setenv(W.ENV_SHARED_ROOT, str(tmp_path / "shared"))
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    monkeypatch.setattr(tk, "path", lambda: tmp_path / "takes.json")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {BOSS})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(family, "_autolink_new_config", lambda *a, **k: None)
    for mail, role in ((ONE, "engineer"), (TWO, "engineer"), (BOSS, "admin"), (CUST, "user")):
        U.create_user(mail, None if role == "engineer" else "password-test-1", role=role, name=mail.split("@")[0])
        if role == "engineer":
            U.set_motor_grants(mail, all_motors=True, dies=[])
    full = yaml.safe_load(open(get_config().config_path if hasattr(get_config(), "config_path") else "config/motor_config.yaml", encoding="utf-8"))
    from motor_ai_sim.geometry.motor_geometry import refresh_derived_geometry
    geo = refresh_derived_geometry(dict(full["geometry"]))
    d = tmp_path / "shared" / "dies" / DIE
    d.mkdir(parents=True)
    (d / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": geo}, sort_keys=False), encoding="utf-8")
    for cfg in (CFG, CFG2):
        (d / f"{cfg}.yaml").write_text(yaml.safe_dump({"name": cfg, "die": DIE, "role": "motor", "locked": False, "geometry_overrides": {}, "winding": {"connection": "2S"},
                                                       "materials": {}, "duties": [{"name": "peak", "mode": "motor", "current_arms": 40.0, "rpm": 3000.0, "gamma_deg": 10.0}]},
                                                      sort_keys=False), encoding="utf-8")
    keys = {e: K.create_key(e, "take park test", scopes=["web_api"])[0] for e in (ONE, TWO)}
    c = TestClient(app)
    c.shared, c.root = d, tmp_path
    c.hdr = lambda e, **x: {"Authorization": "Bearer " + (keys.get(e) or U.issue_token(e)), **x}
    return c


def take(c, who=ONE, cfg=CFG, load=False, **more):
    return c.post("/api/take", json={"die": DIE, "config": cfg, "load": load, "label": "session A", "purpose": "recompute", **more}, headers=c.hdr(who))


def taken(c, *a, **k):
    r = take(c, *a, **k)
    assert r.status_code == 200, r.text
    return r.json()["take"]["id"]


def park(c, tid, who=ONE, **body):
    return c.post(f"/api/take/{tid}/park", json=body, headers=c.hdr(who))


def resume(c, tid, who=TWO, **body):
    return c.post(f"/api/take/{tid}/resume", json=body, headers=c.hdr(who))


def files(c, tid):
    """Every file of the layer with its bytes."""
    d = c.root / "shared" / "takes" / tid
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def code(r):
    return r.status_code, (r.json().get("detail") or {}).get("code")


def live(who):
    from motor_ai_sim.routes import family
    with W.use_workspace(W.workspace_for_identity(who)), W.use_caller({"id": who, "is_admin": False, "role": "engineer"}):
        return family._read_ctx() or {}, {k: family._plain(v) for k, v in family._live_cfg().items() if k in ("geometry", "simulation", "mesh", "winding")}


def test_the_work_goes_on_where_it_was_on_another_account(site):
    c = site
    tid = taken(c, load=True)
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    r = c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": {"name": "rated", "mode": "motor", "current_arms": 25.0, "rpm": 2000.0, "gamma_deg": 0.0}}, headers=mine)
    assert r.status_code == 200, r.text                          # saved into the working copy
    gap = live(ONE)[1]["geometry"]["air_gap"]
    r = c.put("/api/geometry", json={"air_gap": gap + 0.05}, headers=mine)
    assert r.status_code == 200, r.text                          # an edit that is NOT saved
    assert c.patch("/api/simulation/config", json={"rpm": 4321.0, "max_current": 33.0, "rotor_eddy": True}, headers=mine).status_code == 200
    from motor_ai_sim import api
    with W.use_workspace(W.workspace_for_identity(ONE)):
        api.update_mesh_config(api.MeshConfigPatch(gap_layers=2, mesh_size_mm=1.7))
    before, was = files(c, tid), live(ONE)[1]
    assert before

    r = park(c, tid, reason="the command ended")
    assert r.status_code == 200, r.text
    assert r.json()["parked"]["status"] == "parked" and r.json()["parked"]["park_reason"] == "the command ended"
    assert not live(ONE)[0].get("die")                            # the workspace holds no motor of a take
    lst = c.get("/api/takes", headers=c.hdr(TWO)).json()
    assert lst["takes"] == [] and [t["id"] for t in lst["parked"]] == [tid]
    assert c.get("/api/takes/workspace", headers=c.hdr(ONE)).json()["unsaved"] is False
    assert tk.read()["cleanup"] == {} and files(c, tid) == before

    r = resume(c, tid)
    assert r.status_code == 200, r.text
    t = r.json()["take"]
    assert (t["id"], t["holder"], t["status"], t["label"], t["loaded"]) == (tid, TWO, "active", "session A", True)
    assert files(c, tid) == before                               # byte for byte
    ctx, now = live(TWO)
    assert (ctx["die"], ctx["config"]) == (DIE, CFG)
    assert now["geometry"]["air_gap"] == pytest.approx(gap + 0.05) and now["geometry"] == was["geometry"]
    assert (now["simulation"]["rpm"], now["simulation"]["max_current"], now["simulation"]["rotor_eddy"]) == (4321.0, 33.0, True)
    assert (now["mesh"]["gap_layers"], now["mesh"]["mesh_size_mm"]) == (2, 1.7)
    assert now["winding"].get("connection") == was["winding"].get("connection")
    assert "rated" in json.dumps(c.get("/api/family/tree", headers=c.hdr(TWO, **{"X-Take-Id": tid})).json())
    assert "live" not in (tk.find(tid) or {}) or tk.find(tid)["live"] is None


def test_a_sheet_write_is_loaded_as_the_working_copy_after_park(site):
    """A die-sheet save leaves the workspace old until the take is resumed."""
    c = site
    tid = taken(c, load=True, scope="die")
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    old = live(ONE)[1]["geometry"]["air_gap"]
    new = old + 0.15
    r = c.patch(f"/api/family/die/{DIE}/geometry", json={"keys": {"air_gap": new}}, headers=mine)
    assert r.status_code == 200, r.text
    assert live(ONE)[1]["geometry"]["air_gap"] == pytest.approx(old)
    marks = tk.find(tid).get("live_behind")
    before = files(c, tid)
    parked = park(c, tid)
    assert parked.status_code == 200
    resumed = resume(c, tid)
    assert resumed.status_code == 200
    assert live(TWO)[1]["geometry"]["air_gap"] == pytest.approx(new)
    assert marks["geometry"]["air_gap"] == pytest.approx(old)
    assert "live_behind" not in r.json() and "live_behind" not in parked.json()["parked"]
    assert parked.json()["behind"] == ["geometry.air_gap"] and resumed.json()["behind"] == ["geometry.air_gap"]
    assert tk.find(tid).get("live_behind") is None
    assert files(c, tid) == before


def test_a_second_sheet_write_does_not_restore_the_first_sheet_on_resume(site):
    c = site
    tid = taken(c, load=True, scope="die")
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    first = live(ONE)[1]["geometry"]["air_gap"] + 0.15
    assert c.patch(f"/api/family/die/{DIE}/geometry", json={"keys": {"air_gap": first}}, headers=mine).status_code == 200
    assert park(c, tid).status_code == 200 and resume(c, tid).status_code == 200
    assert tk.find(tid).get("live_behind") is None
    second = first + 0.15
    mine = c.hdr(TWO, **{"X-Take-Id": tid})
    assert c.patch(f"/api/family/die/{DIE}/geometry", json={"keys": {"air_gap": second}}, headers=mine).status_code == 200
    before = files(c, tid)
    assert park(c, tid, who=TWO).status_code == 200 and resume(c, tid, who=ONE).status_code == 200
    assert live(ONE)[1]["geometry"]["air_gap"] == pytest.approx(second)
    assert tk.find(tid).get("live_behind") is None
    assert files(c, tid) == before


def test_a_live_edit_of_the_same_sheet_key_is_kept(site):
    c = site
    tid = taken(c, load=True, scope="die")
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    edited = live(ONE)[1]["geometry"]["air_gap"] + 0.11
    assert c.put("/api/geometry", json={"air_gap": edited}, headers=mine).status_code == 200
    written = edited + 0.11
    assert c.patch(f"/api/family/die/{DIE}/geometry", json={"keys": {"air_gap": written}}, headers=mine).status_code == 200
    assert park(c, tid).status_code == 200 and resume(c, tid).status_code == 200
    assert live(TWO)[1]["geometry"]["air_gap"] == pytest.approx(edited)


def test_a_live_edit_of_another_key_survives_a_sheet_write(site):
    c = site
    tid = taken(c, load=True, scope="die")
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    old = live(ONE)[1]["geometry"]
    edited = old["motor_length"] + 3
    assert c.put("/api/geometry", json={"motor_length": edited}, headers=mine).status_code == 200
    assert c.patch(f"/api/family/die/{DIE}/geometry", json={"keys": {"air_gap": old["air_gap"] + 0.15}}, headers=mine).status_code == 200
    assert park(c, tid).status_code == 200
    assert resume(c, tid).status_code == 200
    now = live(TWO)[1]["geometry"]
    assert now["air_gap"] == pytest.approx(old["air_gap"] + 0.15)
    assert now["motor_length"] == pytest.approx(edited)


def test_a_configuration_sheet_write_has_the_same_behind_protection(site):
    c = site
    from motor_ai_sim.routes import family
    tid = taken(c, load=True)
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    old = live(ONE)[1]["geometry"]["motor_length"]
    new = old + 4
    assert c.patch(f"/api/family/config/{DIE}/{CFG}/free_keys", json={"keys": {"motor_length": new}}, headers=mine).status_code == 200
    assert park(c, tid).status_code == 200 and resume(c, tid).status_code == 200
    with W.use_workspace(W.workspace_for_identity(TWO)):
        assert family._live_cfg()["geometry"]["motor_length"] == pytest.approx(new)


def test_repeated_writes_before_one_park_keep_the_first_live_value_behind(site):
    c = site
    tid = taken(c, load=True, scope="die")
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    old = live(ONE)[1]["geometry"]["air_gap"]
    for delta in (0.10, 0.15):
        assert c.patch(f"/api/family/die/{DIE}/geometry", json={"keys": {"air_gap": old + delta}}, headers=mine).status_code == 200
    assert "geometry.air_gap" in park(c, tid).json()["behind"]
    assert resume(c, tid).status_code == 200
    assert live(TWO)[1]["geometry"]["air_gap"] == pytest.approx(old + 0.15)


@pytest.mark.parametrize("key,scope,step", [("air_gap", "die", 0.15), ("motor_length", "config", 4)])
@pytest.mark.parametrize("locked", [False, True])
def test_review_p1_second_sheet_write_wins_after_live_alignment(site, key, scope, step, locked):
    c = site
    if locked:
        p = c.shared / "die.yaml"
        d = yaml.safe_load(p.read_text(encoding="utf-8")); d["locked"] = True
        p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    tid = taken(c, load=True, scope=scope)
    h = c.hdr(ONE, **{"X-Take-Id": tid})
    url = f"/api/family/die/{DIE}/geometry" if scope == "die" else f"/api/family/config/{DIE}/{CFG}/free_keys"
    old = live(ONE)[1]["geometry"][key]
    a, b = old + step, old + 2 * step
    assert c.patch(url, json={"keys": {key: a}}, headers=h).status_code == 200
    assert c.put("/api/geometry", json={key: a}, headers=h).status_code == 200
    assert c.patch(url, json={"keys": {key: b}}, headers=h).status_code == 200
    assert tk.find(tid)["live_behind"]["geometry"][key] == pytest.approx(a)
    before = files(c, tid)
    parked = park(c, tid); assert parked.status_code == 200
    resumed = resume(c, tid); assert resumed.status_code == 200, resumed.text
    assert files(c, tid) == before
    assert live(TWO)[1]["geometry"][key] == pytest.approx(b)
    assert f"geometry.{key}" in parked.json()["behind"]


@pytest.mark.parametrize("key,scope,step", [("air_gap", "die", 0.15), ("motor_length", "config", 4)])
@pytest.mark.parametrize("locked", [False, True])
def test_review_p2_unsaved_live_edit_back_is_preserved_and_locked_edit_is_refused(site, key, scope, step, locked):
    c = site
    if locked:
        p = c.shared / "die.yaml"
        d = yaml.safe_load(p.read_text(encoding="utf-8")); d["locked"] = True
        p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    tid = taken(c, load=True, scope=scope)
    h = c.hdr(ONE, **{"X-Take-Id": tid})
    url = f"/api/family/die/{DIE}/geometry" if scope == "die" else f"/api/family/config/{DIE}/{CFG}/free_keys"
    old = live(ONE)[1]["geometry"][key]
    assert c.patch(url, json={"keys": {key: old + step}}, headers=h).status_code == 200
    assert c.put("/api/geometry", json={key: old + step}, headers=h).status_code == 200
    if locked and key == "air_gap":
        refused = c.put("/api/geometry", json={key: old}, headers=h)
        assert refused.status_code == 423
        assert live(ONE)[1]["geometry"][key] == pytest.approx(old + step)
        before = files(c, tid)
        assert park(c, tid).status_code == 200
        assert resume(c, tid).status_code == 200
        assert files(c, tid) == before
        assert live(TWO)[1]["geometry"][key] == pytest.approx(old + step)
    else:
        assert c.put("/api/geometry", json={key: old}, headers=h).status_code == 200
        before = files(c, tid)
        assert park(c, tid).status_code == 200 and resume(c, tid).status_code == 200
        assert files(c, tid) == before
        assert live(TWO)[1]["geometry"][key] == pytest.approx(old)


@pytest.mark.parametrize("order,expected", [
    ("SEBPSEBP", (0, 0)), ("SESEBPBP", (0, 0)),
    ("SSEBPEBP", (0, 0)), ("SEPBSEBP", (1, 0)),
    ("SEBSPEBP", (0, 0)), ("SEBPEBSP", (0, 0)),
    ("SBSPBEEP", (2, 2)),
])
@pytest.mark.parametrize("key,scope,step", [("air_gap", "die", .15), ("motor_length", "config", 4)])
def test_review_action_orders_keep_the_explicit_sheet_value(site, order, expected, key, scope, step):
    c = site; tid = taken(c, load=True, scope=scope)
    owner = ONE
    url = f"/api/family/die/{DIE}/geometry" if scope == "die" else f"/api/family/config/{DIE}/{CFG}/free_keys"
    original = live(owner)[1]["geometry"][key]
    saved = original
    sheet_count = 0
    park_count = 0
    for op in order:
        h = c.hdr(owner, **{"X-Take-Id": tid})
        if op == "S":
            sheet_count += 1
            saved = original + step * sheet_count
            r = c.patch(url, json={"keys": {key: saved}}, headers=h)
            assert r.status_code == 200, r.text
        elif op in "EB":
            v = saved if op == "E" else original
            r = c.put("/api/geometry", json={key: v}, headers=h)
            assert r.status_code == 200, r.text
        else:
            park_count += 1
            before = files(c, tid)
            p = park(c, tid, who=owner)
            assert p.status_code == 200, p.text
            owner = TWO if owner == ONE else ONE
            r = resume(c, tid, who=owner)
            assert r.status_code == 200, r.text
            assert files(c, tid) == before
            assert live(owner)[1]["geometry"][key] == pytest.approx(original + step * expected[park_count - 1])
    assert park_count == 2


def test_review_holder_live_edit_without_take_header_clears_obsolete_mark(site):
    from motor_ai_sim import users as U
    c = site
    tid = taken(c, load=True, scope="config")
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    holder = c.hdr(ONE)                    # his own agent key, without the header of the take
    old = live(ONE)[1]["geometry"]["motor_length"]
    new = old + 4
    url = f"/api/family/config/{DIE}/{CFG}/free_keys"
    assert c.patch(url, json={"keys": {"motor_length": new}}, headers=mine).status_code == 200
    assert c.put("/api/geometry", json={"motor_length": new}, headers=holder).status_code == 200
    assert c.put("/api/geometry", json={"motor_length": old}, headers=holder).status_code == 200
    p = park(c, tid)
    assert p.status_code == 200, p.text
    assert "geometry.motor_length" not in p.json().get("behind", [])
    assert resume(c, tid).status_code == 200
    assert live(TWO)[1]["geometry"]["motor_length"] == pytest.approx(old)


def test_review_merge_rechecks_obsolete_mark_in_same_pass(site):
    c = site
    tid = taken(c, load=True, scope="config")
    old = live(ONE)[1]["geometry"]["motor_length"]
    context = {"die": DIE, "config": CFG}
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller({"id": ONE, "role": "engineer"}):
        tk.update(tid, live_behind={"context": context, "geometry": {"motor_length": old + 4}})
        tk.merge_live_behind(tid, context,
                             {"geometry": {"motor_length": old}},
                             {"geometry": {"motor_length": old + 8}},
                             {"geometry": {"motor_length": old}})
        assert tk.find(tid)["live_behind"]["geometry"]["motor_length"] == pytest.approx(old)
        tk.merge_live_behind(tid, context,
                             {"geometry": {}},
                             {"geometry": {"new_key": 1}},
                             {"geometry": {}})
        marks = (tk.find(tid).get("live_behind") or {}).get("geometry") or {}
        assert "new_key" not in marks


def test_review_live_prune_does_not_erase_newer_registry_mark(site):
    c = site
    tid = taken(c, load=True, scope="config")
    old = live(ONE)[1]["geometry"]["motor_length"]
    context = {"die": DIE, "config": CFG}
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller({"id": ONE, "role": "engineer"}):
        tk.update(tid, live_behind={"context": context, "geometry": {"motor_length": old + 4}})
        tk.prune_live_behind(ONE, context, {"geometry": {"motor_length": old}},
                             {tid: {"geometry": {"motor_length": old}}})
        assert tk.find(tid)["live_behind"]["geometry"]["motor_length"] == pytest.approx(old + 4)


def test_review_live_hook_skips_family_reads_without_matching_marks(site, monkeypatch):
    from motor_ai_sim.routes import family, takes as routes_takes
    c = site
    taken(c, load=True)
    calls = []
    def forbidden(*args, **kwargs):
        calls.append(True)
        return {}
    monkeypatch.setattr(family, "_read_ctx", forbidden)
    monkeypatch.setattr(family, "_live_cfg", forbidden)
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller({"id": ONE, "role": "engineer"}):
        routes_takes._live_changed()
    assert not calls


def test_review_live_hook_respects_holder_workspace_and_context(site, monkeypatch):
    from motor_ai_sim.routes import family, takes as routes_takes
    c = site
    tid = taken(c, load=True, scope="config")
    old = live(ONE)[1]["geometry"]["motor_length"]
    context = {"die": DIE, "config": CFG}
    tk.update(tid, live_behind={"context": context, "geometry": {"motor_length": old}})
    calls = []
    def forbidden(*args, **kwargs):
        calls.append(True)
        return {}
    monkeypatch.setattr(family, "_live_cfg", forbidden)
    with W.use_workspace(W.workspace_for_identity(TWO)), W.use_caller({"id": TWO, "role": "engineer"}):
        routes_takes._live_changed()
    with W.use_workspace(W.workspace_for_identity(TWO)), W.use_caller({"id": ONE, "role": "engineer"}):
        routes_takes._live_changed()
    tk.update(tid, live_behind={"context": {"die": DIE, "config": CFG2},
                                "geometry": {"motor_length": old}})
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller({"id": ONE, "role": "engineer"}):
        routes_takes._live_changed()
    assert tk.find(tid)["live_behind"]["geometry"]["motor_length"] == pytest.approx(old)
    assert not calls


def _review_save_config_field(c, tid, section, key, value):
    from motor_ai_sim import auth
    from motor_ai_sim.routes import family
    caller = auth.caller_identity(c.hdr(ONE)["Authorization"])
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller(caller):
        token = tk.set_request_take_id(tid)
        try:
            p = tk.dies_layer_dir(tid) / DIE / f"{CFG}.yaml"
            assert family._cfg_file(DIE, CFG) == p
            doc = family._load_yaml(p, "configuration")
            doc.setdefault(section, {})[key] = value
            family._save_yaml(p, doc)
        finally:
            tk.reset_request_take_id(token)


def test_review_material_edit_back_without_take_header_is_preserved(site):
    from motor_ai_sim import users as U
    from motor_ai_sim.routes import family
    c = site
    tid = taken(c, load=True)
    with W.use_workspace(W.workspace_for_identity(ONE)):
        old = family._live_cfg()["materials"]["slot_insulation"]
    new = "Al2O3" if old != "Al2O3" else "Nomex"
    _review_save_config_field(c, tid, "materials", "slot_insulation", new)
    holder = c.hdr(ONE)                    # his own agent key, without the header of the take
    for value in (new, old):
        r = c.patch("/api/materials", json={"part": "slot_insulation", "material": value}, headers=holder)
        assert r.status_code == 200, r.text
    p = park(c, tid)
    assert p.status_code == 200, p.text
    assert "materials.slot_insulation" not in p.json().get("behind", [])
    assert resume(c, tid).status_code == 200
    with W.use_workspace(W.workspace_for_identity(TWO)):
        assert family._live_cfg()["materials"]["slot_insulation"] == old


@pytest.mark.parametrize("route", ["/api/winding/config", "/api/simulation/config"])
def test_review_connection_edit_back_without_take_header_is_preserved(site, route):
    from motor_ai_sim import users as U
    from motor_ai_sim.winding import coils_per_phase, connection_label, slot_pole_counts
    c = site
    tid = taken(c, load=True)
    geo = live(ONE)[1]["geometry"]
    old = live(ONE)[1]["winding"]["connection"]
    coils = coils_per_phase(slot_pole_counts(geo)[0])
    new = connection_label(1, coils)
    if new == old:
        new = connection_label(coils, 1)
    assert new != old
    _review_save_config_field(c, tid, "winding", "connection", new)
    holder = c.hdr(ONE)                    # his own agent key, without the header of the take
    for value in (new, old):
        r = c.patch(route, json={"connection": value}, headers=holder)
        assert r.status_code == 200, r.text
    p = park(c, tid)
    assert p.status_code == 200, p.text
    assert "winding.connection" not in p.json().get("behind", [])
    assert resume(c, tid).status_code == 200
    assert live(TWO)[1]["winding"]["connection"] == old


def test_review_machine_load_invalidates_geometry_and_winding_marks(site):
    from motor_ai_sim import users as U
    from motor_ai_sim.routes.geometry import GeometryUpdateModel
    from motor_ai_sim.winding import coils_per_phase, connection_label, slot_pole_counts
    c = site
    tid = taken(c, load=True, scope="config")
    initial = live(ONE)[1]
    old_length = initial["geometry"]["motor_length"]
    old_connection = initial["winding"]["connection"]
    coils = coils_per_phase(slot_pole_counts(initial["geometry"])[0])
    new_connection = connection_label(1, coils)
    if new_connection == old_connection:
        new_connection = connection_label(coils, 1)
    assert new_connection != old_connection
    _review_save_config_field(c, tid, "geometry_overrides", "motor_length", old_length + 4)
    _review_save_config_field(c, tid, "winding", "connection", new_connection)
    assert {"motor_length": old_length} == tk.find(tid)["live_behind"]["geometry"]
    assert tk.find(tid)["live_behind"]["winding"]["connection"] == old_connection
    holder = c.hdr(ONE)                    # his own agent key, without the header of the take
    geometry = {k: v for k, v in initial["geometry"].items()
                if k in GeometryUpdateModel.model_fields}
    for length, connection in ((old_length + 4, new_connection), (old_length, old_connection)):
        geometry["motor_length"] = length
        r = c.put("/api/geometry/load", json={"geometry": geometry,
                                                "winding": {"connection": connection}}, headers=holder)
        assert r.status_code == 200, r.text
    p = park(c, tid)
    assert p.status_code == 200, p.text
    assert "geometry.motor_length" not in p.json().get("behind", [])
    assert "winding.connection" not in p.json().get("behind", [])
    assert resume(c, tid).status_code == 200
    now = live(TWO)[1]
    assert now["geometry"]["motor_length"] == pytest.approx(old_length)
    assert now["winding"]["connection"] == old_connection


def test_a_material_sheet_save_marks_the_old_assignment(site):
    """The YAML seam also covers a configuration material written without a live load."""
    from motor_ai_sim.routes import family
    c = site
    from motor_ai_sim import auth
    caller = auth.caller_identity(c.hdr(ONE)["Authorization"])
    tid = taken(c, load=True)
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller(caller):
        token = tk.set_request_take_id(tid)
        try:
            old = family.payload(DIE, CFG, None, None)["materials"]["slot_insulation"]
            new = "Al2O3"
            assert new != old
            p = tk.dies_layer_dir(tid) / DIE / f"{CFG}.yaml"
            assert W.is_agent_request() and family._in_take_layer(p)
            assert family._cfg_file(DIE, CFG) == p
            doc = family._load_yaml(p, "configuration")
            doc.setdefault("materials", {})["slot_insulation"] = new
            family._save_yaml(p, doc)
        finally:
            tk.reset_request_take_id(token)
    r = park(c, tid)
    assert r.status_code == 200 and "materials.slot_insulation" in r.json()["behind"]
    assert resume(c, tid).status_code == 200
    with W.use_workspace(W.workspace_for_identity(TWO)):
        assert family._live_cfg()["materials"]["slot_insulation"] == new


def test_a_winding_sheet_save_does_not_restore_the_old_live_winding(site):
    from motor_ai_sim.routes import family
    c = site
    from motor_ai_sim import auth
    caller = auth.caller_identity(c.hdr(ONE)["Authorization"])
    # Give the configuration an explicit baseline so the loaded and saved
    # winding have the same value before the later sheet write.
    p = c.shared / f"{CFG}.yaml"
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    doc["winding"]["layers"] = 1
    p.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    tid = taken(c, load=True)
    old = live(ONE)[1]["winding"].get("layers")
    assert old == 1
    new = 2 if old != 2 else 1
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller(caller):
        token = tk.set_request_take_id(tid)
        try:
            p = tk.dies_layer_dir(tid) / DIE / f"{CFG}.yaml"
            assert W.is_agent_request() and family._in_take_layer(p)
            assert family._cfg_file(DIE, CFG) == p
            doc = family._load_yaml(p, "configuration")
            doc.setdefault("winding", {})["layers"] = new
            family._save_yaml(p, doc)
        finally:
            tk.reset_request_take_id(token)
    parked = park(c, tid)
    assert parked.status_code == 200 and "winding.layers" in parked.json()["behind"]
    r = resume(c, tid)
    assert r.status_code == 200, r.text
    assert live(TWO)[1]["winding"]["layers"] == new


def test_a_saved_connection_excludes_the_old_simulation_mirror(site):
    from motor_ai_sim.routes import family
    from motor_ai_sim.winding import coils_per_phase, connection_label, slot_pole_counts
    c = site
    from motor_ai_sim import auth
    caller = auth.caller_identity(c.hdr(ONE)["Authorization"])
    tid = taken(c, load=True)
    geo = live(ONE)[1]["geometry"]
    old = live(ONE)[1]["winding"]["connection"]
    coils = coils_per_phase(slot_pole_counts(geo)[0])
    assert coils >= 2
    new = connection_label(1, coils)
    if new == old:
        new = connection_label(coils, 1)
    assert new != old
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller(caller):
        token = tk.set_request_take_id(tid)
        try:
            p = tk.dies_layer_dir(tid) / DIE / f"{CFG}.yaml"
            assert W.is_agent_request() and family._in_take_layer(p)
            assert family._cfg_file(DIE, CFG) == p
            doc = family._load_yaml(p, "configuration")
            doc.setdefault("winding", {})["connection"] = new
            family._save_yaml(p, doc)
        finally:
            tk.reset_request_take_id(token)
    before = files(c, tid)
    r = park(c, tid)
    assert r.status_code == 200 and {"winding.connection", "simulation.connection"} <= set(r.json()["behind"])
    rec = tk.find(tid)["live"]
    assert "connection" not in rec["winding"] and "connection" not in rec["simulation"]
    r = resume(c, tid)
    assert r.status_code == 200, r.text
    now = live(TWO)[1]
    assert now["winding"]["connection"] == new and now["simulation"]["connection"] == new
    assert files(c, tid) == before


def test_a_live_machine_save_does_not_mark_a_value_behind(site):
    c = site
    tid = taken(c, load=True)
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    old = live(ONE)[1]["geometry"]["motor_length"]
    new = old + 4
    assert c.put("/api/geometry", json={"motor_length": new}, headers=mine).status_code == 200
    assert c.patch(f"/api/family/config/{DIE}/{CFG}/free_keys", json={"keys": {"motor_length": new}}, headers=mine).status_code == 200
    assert tk.find(tid).get("live_behind") is None
    assert park(c, tid).json()["behind"] == []


def test_behind_marks_are_reported_and_drop_live_and_load_false_open_the_take(site):
    c = site
    tid = taken(c, load=True, scope="die")
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    old = live(ONE)[1]["geometry"]["air_gap"]
    assert c.patch(f"/api/family/die/{DIE}/geometry", json={"keys": {"air_gap": old + 0.15}}, headers=mine).status_code == 200
    parked = park(c, tid).json()["parked"]
    assert "geometry.air_gap" in parked.get("behind", [])
    assert code(c.post(f"/api/take/{tid}/discard", headers=c.hdr(TWO))) == (409, "parked")
    opened = resume(c, tid, drop_live=True)
    assert opened.status_code == 200 and "geometry.air_gap" in opened.json()["behind"]
    assert live(TWO)[1]["geometry"]["air_gap"] == pytest.approx(old + 0.15)
    assert park(c, tid, who=TWO).status_code == 200
    assert resume(c, tid, who=ONE, load=False).status_code == 200
    assert not live(ONE)[0].get("die")
    assert code(c.post(f"/api/take/{tid}/discard", headers=c.hdr(TWO))) == (403, "not_holder")
    assert c.post(f"/api/take/{tid}/discard", headers=c.hdr(ONE)).status_code == 200


def test_the_cooling_fields_travel_with_the_motor(site):
    c = site
    tid = taken(c, load=True)
    from motor_ai_sim.routes.panel_settings import motor_key
    key = motor_key(DIE, CFG)
    r = c.put("/api/panel_settings/thermal", json={"settings": {"coolT": "41"}, "motor": key}, headers=c.hdr(ONE, **{"X-Take-Id": tid}))
    assert r.status_code == 200, r.text
    from motor_ai_sim import thermal_settings as th

    def entry(who):
        with W.use_workspace(W.workspace_for_identity(who)):
            return th._entry_of(who)
    was = entry(ONE)
    assert park(c, tid).status_code == 200 and resume(c, tid).status_code == 200
    got = entry(TWO)
    assert was["settings"]["coolT"] == "41"
    assert got.get("motor") == key and got.get("settings") == was["settings"] and (got.get("by_motor") or {}).get(key) == (was.get("by_motor") or {}).get(key)


def test_the_account_is_free_for_another_motor(site):
    c = site
    tid = taken(c)
    assert code(take(c, cfg=CFG2)) == (409, "take_limit")
    assert park(c, tid).status_code == 200
    assert take(c, cfg=CFG2).status_code == 200


def test_who_parks_and_who_resumes(site):
    c = site
    tid = taken(c)
    assert code(park(c, tid, who=TWO)) == (403, "not_holder")
    assert park(c, tid, who=BOSS).status_code == 200              # an administrator
    assert park(c, tid).status_code == 200                        # a second park changes nothing
    assert len(tk.parked()) == 1 and tk.parked()[0]["parked_by"] == BOSS
    assert resume(c, tid, who=CUST).status_code in (401, 403)
    assert code(resume(c, "tk_nothing")) == (404, "not_found") and code(park(c, "tk_nothing")) == (404, "not_found")
    assert resume(c, tid, who=TWO).status_code == 200
    r = resume(c, tid, who=ONE)
    assert code(r) == (409, "held_by") and TWO in r.json()["detail"]["message"]


def test_two_sessions_resume_the_same_take(site):
    c = site
    tid = taken(c)
    park(c, tid)
    out, start = [], threading.Barrier(2)

    def go(who):
        start.wait()
        try:
            out.append(("ok", tk.resume(tid, who)["holder"]))
        except tk.TakeError as e:
            out.append((e.code, str(e)))
    th = [threading.Thread(target=go, args=(w,)) for w in (ONE, TWO)]
    [t.start() for t in th], [t.join() for t in th]
    won = [x[1] for x in out if x[0] == "ok"]
    lost = [x for x in out if x[0] != "ok"]
    assert len(won) == 1 and lost[0][0] == "held_by" and won[0] in lost[0][1]
    assert [t["holder"] for t in tk.active()] == won and tk.parked() == []


def test_a_crash_between_the_registry_and_the_workspace_is_repaired_by_the_next_action(site, monkeypatch):
    from motor_ai_sim.routes import takes as rt
    c = site
    tid = taken(c, load=True)
    real = rt._clean_owed
    monkeypatch.setattr(rt, "_clean_owed", lambda account: None)   # the process ends after the registry write
    assert park(c, tid).status_code == 200
    monkeypatch.setattr(rt, "_clean_owed", real)
    assert live(ONE)[0]["die"] == DIE and tk.owed_cleanup(ONE)["take"] == tid
    assert c.get("/api/takes/workspace", headers=c.hdr(ONE)).json()["unsaved"] is False
    assert not live(ONE)[0].get("die") and tk.owed_cleanup(ONE) is None
    # the other way round: resumed on the same account before the clean-up - the motor stays loaded
    assert resume(c, tid, who=ONE).status_code == 200
    monkeypatch.setattr(rt, "_clean_owed", lambda account: None)
    assert park(c, tid).status_code == 200
    assert resume(c, tid, who=ONE).status_code == 200
    monkeypatch.setattr(rt, "_clean_owed", real)
    c.get("/api/takes/workspace", headers=c.hdr(ONE))
    assert live(ONE)[0]["die"] == DIE and tk.owed_cleanup(ONE) is None


def test_a_resume_whose_motor_does_not_load_leaves_the_take_parked_with_all_it_kept(site, monkeypatch):
    from motor_ai_sim.routes import takes as rt
    c = site
    tid = taken(c, load=True)
    park(c, tid)
    before, kept = files(c, tid), tk.find(tid)["live"]
    from fastapi import HTTPException

    def boom(*a, **k):
        (tk.dies_layer_dir(tid) / DIE / f"{CFG}.yaml").write_text("half: written\n", encoding="utf-8")
        raise HTTPException(500, detail="no")
    monkeypatch.setattr(rt, "_load_into_workspace", boom)
    assert resume(c, tid).status_code == 500
    assert tk.active() == [] and tk.find(tid)["status"] == "parked" and tk.find(tid)["live"] == kept and files(c, tid) == before


def test_a_4xx_resume_names_both_exits_and_keeps_the_parked_record(site, monkeypatch):
    from fastapi import HTTPException
    from motor_ai_sim.routes import takes as rt
    c = site
    tid = taken(c, load=True, scope="die")
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    old = live(ONE)[1]["geometry"]["air_gap"]
    assert c.patch(f"/api/family/die/{DIE}/geometry", json={"keys": {"air_gap": old + 0.15}}, headers=mine).status_code == 200
    assert park(c, tid).status_code == 200
    kept, before = tk.find(tid)["live"], files(c, tid)
    old_marks, old_names = tk.find(tid).get("live_behind"), tk.find(tid).get("behind")
    real = rt._load_into_workspace

    def reject(*args, **kwargs):
        tk.update(tid, live_behind={"geometry": {"air_gap": 123}}, behind=["wrong.key"])
        raise HTTPException(422, detail="invalid combination")

    monkeypatch.setattr(rt, "_load_into_workspace", reject)
    refused = resume(c, tid)
    assert code(refused) == (422, "live_not_loadable")
    detail = refused.json()["detail"]
    assert detail["reason"] == "invalid combination"
    assert "drop_live: true" in detail["message"] and "load: false" in detail["message"]
    assert tk.find(tid)["status"] == "parked" and tk.find(tid)["live"] == kept and files(c, tid) == before
    assert tk.find(tid).get("live_behind") == old_marks and tk.find(tid).get("behind") == old_names
    monkeypatch.setattr(rt, "_load_into_workspace", real)
    assert resume(c, tid, drop_live=True).status_code == 200
    assert park(c, tid, who=TWO).status_code == 200
    monkeypatch.setattr(rt, "_load_into_workspace", reject)
    assert resume(c, tid, who=ONE, load=False).status_code == 200
    assert c.post(f"/api/take/{tid}/discard", headers=c.hdr(ONE)).status_code == 200


def test_a_take_without_a_sheet_write_has_no_behind_fields(site):
    from motor_ai_sim.routes import takes as rt
    c = site
    tid = taken(c, load=True)
    assert tk.find(tid).get("live_behind") is None
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller({"id": ONE, "is_admin": False, "role": "engineer"}):
        expected = rt._live_record(tk.find(tid), None)
    r = park(c, tid)
    assert r.status_code == 200 and r.json()["behind"] == []
    assert "behind" not in r.json()["parked"]
    assert "behind" not in tk.find(tid)["live"]
    assert tk.find(tid)["live"] == expected
    assert resume(c, tid).status_code == 200


def test_an_older_parked_record_can_be_opened_without_its_live_values(site, monkeypatch):
    from fastapi import HTTPException
    from motor_ai_sim.routes import takes as rt
    c = site
    tid = taken(c, load=True)
    assert park(c, tid).status_code == 200
    assert tk.find(tid).get("live_behind") is None
    real = rt._load_into_workspace

    def reject_kept(*args, **kwargs):
        if kwargs.get("live"):
            raise HTTPException(422, detail="kept record cannot load")
        return real(*args, **kwargs)

    monkeypatch.setattr(rt, "_load_into_workspace", reject_kept)
    assert code(resume(c, tid)) == (422, "live_not_loadable")
    assert resume(c, tid, drop_live=True).status_code == 200
    assert park(c, tid, who=TWO).status_code == 200
    assert resume(c, tid, who=ONE, load=False).status_code == 200


@pytest.mark.parametrize("escape", ({"drop_live": True}, {"load": False}))
def test_invalid_legacy_overlay_can_be_resumed_and_discarded(site, escape):
    c = site
    tid = taken(c, load=True)
    assert park(c, tid).status_code == 200
    rec = tk.find(tid)["live"]
    rec["geometry"]["air_gap"] = -1.0
    tk.update(tid, live=rec)
    before = files(c, tid)
    r = resume(c, tid)
    assert code(r) == (422, "live_not_loadable") and r.json()["detail"]["reason"]
    assert tk.find(tid)["status"] == "parked" and tk.find(tid)["live"] == rec and files(c, tid) == before
    assert code(c.post(f"/api/take/{tid}/discard", headers=c.hdr(TWO))) == (409, "parked")
    opened = resume(c, tid, **escape)
    assert opened.status_code == 200, opened.text
    if escape.get("load") is False:
        assert tk.find(tid)["live"] == rec and tk.find(tid)["loaded"] is False and files(c, tid) == before
    assert code(c.post(f"/api/take/{tid}/discard", headers=c.hdr(ONE))) == (403, "not_holder")
    assert c.post(f"/api/take/{tid}/discard", headers=c.hdr(TWO)).status_code == 200


@pytest.mark.parametrize("context", ("unloaded", "other_motor", "other_config"))
def test_unrelated_workspace_save_skips_payload(site, monkeypatch, context):
    from motor_ai_sim.routes import family
    c = site
    tid = taken(c, load=context != "unloaded", scope="die")
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller({"id": ONE, "is_admin": False, "role": "engineer"}):
        token = tk.set_request_take_id(tid)
        try:
            p = tk.dies_layer_dir(tid) / DIE / f"{CFG}.yaml"
            doc = family._load_yaml(p, "configuration")
            doc["note_for_test"] = "saved"
            if context == "other_motor":
                monkeypatch.setattr(family, "_read_ctx", lambda: {"die": "Another Generic Die", "config": CFG})
            elif context == "other_config":
                monkeypatch.setattr(family, "_read_ctx", lambda: {"die": DIE, "config": CFG2})
            monkeypatch.setattr(family, "payload", lambda *a, **k: pytest.fail("unloaded save called payload"))
            family._save_yaml(p, doc)
            assert family._load_yaml(p, "configuration")["note_for_test"] == "saved"
        finally:
            tk.reset_request_take_id(token)


def test_bookkeeping_failure_does_not_stop_a_sheet_save(site, monkeypatch):
    from motor_ai_sim.routes import takes as rt
    c = site
    tid = taken(c, load=True)
    monkeypatch.setattr(rt, "_sheet_saved", lambda *a: (_ for _ in ()).throw(RuntimeError("bookkeeping unavailable")))
    mine = c.hdr(ONE, **{"X-Take-Id": tid})
    old = live(ONE)[1]["geometry"]["motor_length"]
    r = c.patch(f"/api/family/config/{DIE}/{CFG}/free_keys", json={"keys": {"motor_length": old + 4}}, headers=mine)
    assert r.status_code == 200, r.text
    payload = c.get(f"/api/family/payload/{DIE}/{CFG}", headers=mine)
    assert payload.status_code == 200, payload.text
    assert payload.json()["geometry"]["motor_length"] == pytest.approx(old + 4)


def test_a_running_job_keeps_the_take_on_its_account(site, monkeypatch):
    from motor_ai_sim.routes import family
    c = site
    tid = taken(c, load=True)
    monkeypatch.setattr(family, "_jobs_running_here", lambda: [{"run_id": "r1", "kind": "coupled", "state": "running"}])
    r = park(c, tid)
    assert code(r) == (409, "job_running") and r.json()["detail"]["jobs"][0]["run_id"] == "r1"
    assert [t["id"] for t in tk.active()] == [tid]


def test_a_changed_catalogue_is_named_and_nothing_is_resumed_silently(site):
    c = site
    tid = taken(c, load=True)
    park(c, tid)
    p = c.shared / f"{CFG}.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("40.0", "41.0"), encoding="utf-8")
    r = resume(c, tid)
    assert code(r) == (409, "catalog_changed") and r.json()["detail"]["changed"]["files"] == [f"{CFG}.yaml"]
    assert tk.find(tid)["status"] == "parked"
    kept = tk.find(tid)["live"]
    r = resume(c, tid, accept_changes=True)                       # to read it; no motor is loaded, and the save is refused as before
    assert r.status_code == 200 and r.json()["live"] is None and r.json()["catalog_changed"]["files"] == [f"{CFG}.yaml"]
    assert not live(TWO)[0].get("die")
    assert park(c, tid, who=TWO).status_code == 200 and tk.find(tid)["live"] == kept
    assert c.get(f"/api/take/{tid}/check", headers=c.hdr(TWO)).json()["catalog_changed"] is True


def test_a_motor_with_a_parked_take_says_so_to_the_next_taker(site):
    c = site
    first = taken(c)
    park(c, first, reason="waits for the decision")
    r = take(c, who=TWO)
    assert code(r) == (409, "parked") and r.json()["detail"]["take"]["id"] == first and "session A" in r.json()["detail"]["message"]
    r = take(c, who=TWO, over_parked=True)
    assert r.status_code == 200 and r.json()["take"]["over_parked"]
    second = r.json()["take"]["id"]
    assert code(resume(c, first, who=ONE)) == (409, "held_by")    # not two at once on one motor
    r = c.post(f"/api/take/{first}/promote", json={"dry_run": True}, headers=c.hdr(ONE))
    assert code(r) == (409, "held_by")
    assert park(c, second, who=TWO).status_code == 200


def test_report_approval_and_save_of_a_parked_take(site):
    c = site
    tid = taken(c, load=True)
    r = c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": {"name": "rated", "mode": "motor", "current_arms": 25.0, "rpm": 2000.0, "gamma_deg": 0.0}},
               headers=c.hdr(ONE, **{"X-Take-Id": tid}))
    assert r.status_code == 200, r.text
    park(c, tid)
    assert c.get(f"/api/take/{tid}/report", headers=c.hdr(BOSS)).status_code == 200
    rep = c.get(f"/api/take/{tid}/report", headers=c.hdr(TWO)).json()
    assert c.get(f"/api/take/{tid}/report", headers=c.hdr(CUST)).status_code in (401, 403)
    r = c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.hdr(BOSS))
    assert r.status_code == 200, r.text
    assert tk.find(tid)["approval"]["hash"] == rep["hash"]
    assert tk.find(tid)["live"]["problems"] == []
    r = c.post(f"/api/take/{tid}/promote", json={"dry_run": True}, headers=c.hdr(TWO))
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=c.hdr(TWO))
    assert r.status_code == 200 and r.json()["saved"] is True, r.text
    assert "rated" in (c.shared / f"{CFG}.yaml").read_text(encoding="utf-8")
    assert tk.active() == [] and tk.parked() == [] and files(c, tid) == {}


def test_unsaved_edits_of_a_parked_take_stop_the_save_until_it_is_resumed(site):
    c = site
    tid = taken(c, load=True)
    gap = live(ONE)[1]["geometry"]["air_gap"]
    assert c.put("/api/geometry", json={"air_gap": gap + 0.05}, headers=c.hdr(ONE, **{"X-Take-Id": tid})).status_code == 200
    park(c, tid)
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=c.hdr(ONE))
    assert code(r) == (409, "target_not_live") and "resume it" in r.json()["detail"]["message"]


def test_a_request_with_the_id_of_a_parked_take_is_told_to_resume_it(site):
    c = site
    tid = taken(c)
    park(c, tid)
    r = c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": {"name": "rated", "mode": "motor", "current_arms": 25.0, "rpm": 2000.0, "gamma_deg": 0.0}},
               headers=c.hdr(ONE, **{"X-Take-Id": tid}))
    assert code(r) == (409, "parked") and tid in r.json()["detail"]["message"]
    with W.use_workspace(W.workspace_for_identity(ONE)), W.use_caller({"id": ONE, "is_admin": False, "role": "engineer"}):
        tok = tk.set_request_take_id(tid)
        try:
            assert tk.system_write_refusal_info(DIE, CFG)["code"] == "parked"     # the filing of a solved result
        finally:
            tk.reset_request_take_id(tok)


def test_discard_of_a_parked_take(site):
    c = site
    tid = taken(c)
    park(c, tid)
    before = files(c, tid)
    assert before
    for ask in (lambda who: c.post(f"/api/take/{tid}/discard", headers=c.hdr(who)), lambda who: c.delete(f"/api/take/{tid}", headers=c.hdr(who))):
        assert ask(CUST).status_code in (401, 403)
        for who in (TWO, ONE):                                    # another account of our own, and the one that parked it
            r = ask(who)
            assert code(r) == (409, "parked") and "resume it first" in r.json()["detail"]["message"] and r.json()["detail"]["take"]["id"] == tid
        assert tk.find(tid)["status"] == "parked" and files(c, tid) == before
    assert resume(c, tid).status_code == 200
    assert code(c.post(f"/api/take/{tid}/discard", headers=c.hdr(ONE))) == (403, "not_holder") and files(c, tid) == before
    assert c.post(f"/api/take/{tid}/discard", headers=c.hdr(TWO)).status_code == 200
    assert tk.find(tid) is None and files(c, tid) == {}


@pytest.mark.parametrize("ask", [lambda c, tid: c.post(f"/api/take/{tid}/discard", headers=c.hdr(BOSS)), lambda c, tid: c.delete(f"/api/take/{tid}", headers=c.hdr(BOSS))])
def test_an_administrator_throws_a_parked_take_away_at_once(site, ask):
    c = site
    tid = taken(c)
    park(c, tid)
    assert files(c, tid)
    assert ask(c, tid).status_code == 200
    assert tk.find(tid) is None and files(c, tid) == {}


def test_a_parked_take_whose_motor_changed_is_discarded_after_accept_changes(site):
    c = site
    tid = taken(c)
    park(c, tid)
    y = c.shared / f"{CFG}.yaml"
    y.write_text(y.read_text(encoding="utf-8") + "\nnote_x: 1\n", encoding="utf-8")
    assert code(resume(c, tid)) == (409, "catalog_changed")
    assert code(c.delete(f"/api/take/{tid}", headers=c.hdr(TWO))) == (409, "parked")
    assert resume(c, tid, accept_changes=True).status_code == 200
    assert c.delete(f"/api/take/{tid}", headers=c.hdr(TWO)).status_code == 200 and files(c, tid) == {}


def test_the_take_of_a_blocked_account_goes_on_elsewhere(site):
    from motor_ai_sim import users as U
    c = site
    tid = taken(c, load=True)
    assert code(resume(c, tid)) == (409, "held_by")
    U.update_user(ONE, disabled=True)
    before = files(c, tid)
    r = resume(c, tid)
    assert r.status_code == 200, r.text
    assert tk.find(tid)["holder"] == TWO and files(c, tid) == before and not live(ONE)[0].get("die")


def test_the_take_of_a_deleted_account_is_parked_for_the_next_one(site):
    from motor_ai_sim import account_rights as ar
    c = site
    tid = taken(c, load=True)
    before = files(c, tid)
    ar._end_takes(ONE, BOSS, "account deleted")
    t = tk.find(tid)
    assert t["status"] == "parked" and t["holder"] == "" and t["former_holder"] == ONE and files(c, tid) == before
    assert resume(c, tid).status_code == 200 and tk.find(tid)["holder"] == TWO
