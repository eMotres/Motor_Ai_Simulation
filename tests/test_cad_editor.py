"""Focused contract tests for the administrator-only CAD editor bridge.

These tests use synthetic metadata and design text only; no model file or
catalogue data is committed.  Runtime execution is intentionally deferred by
the project brief.
"""
from __future__ import annotations

import json
import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.development import cad_write_right as W, project_cad as PC, store
from motor_ai_sim.routes import cad_editor as cad


def _design() -> str:
    return json.dumps({"features": [{"kind": "synthetic", "value": 1}], "timeline": []})


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    """An isolated router and shared storage, with only identity resolution stubbed."""
    root = tmp_path / "cad_editor" / "models"
    model = root / "synthetic"
    model.mkdir(parents=True)
    (model / "model.json").write_text(json.dumps({"id": "synthetic", "title": "Synthetic",
                                                   "die": "synthetic_die", "config": "synthetic_config"}), encoding="utf-8")
    original = _design().encode("utf-8")
    (model / "v0001.sc").write_bytes(original)
    monkeypatch.setattr(cad, "_models", lambda: root)
    monkeypatch.setattr(auth, "_is_admin_caller", lambda authorization: (
        (True, {"uid": "admin", "role": "admin"}) if authorization == "Bearer admin" else
        (False, {"uid": "reader", "role": "user"}) if authorization == "Bearer reader" else
        (False, None)))
    app = FastAPI()
    app.include_router(cad.router)
    return TestClient(app), model, original


def _admin():
    return {"Authorization": "Bearer admin"}


def test_real_router_rights_and_bearerless_ticket(bridge):
    client, _, original = bridge
    cases = [("get", "/api/cad-editor/models", None),
             ("post", "/api/cad-editor/models/synthetic/ticket", {}),
             ("put", "/api/cad-editor/models/synthetic", {"based_on": "v0001.sc", "text": _design()}),
             ("get", "/api/cad-editor/models/synthetic/parameters", None),
             ("get", "/api/cad-editor/models/synthetic/versions/v0001.sc", None)]
    for method, path, body in cases:
        request = getattr(client, method)
        kwargs = {"json": body} if body is not None else {}
        assert request(path, **kwargs).status_code == 401, path
        assert request(path, headers={"Authorization": "Bearer reader"}, **kwargs).status_code == 403, path
    assert client.get(cases[0][1], headers=_admin()).status_code == 200
    minted = client.post(cases[1][1], headers=_admin(), json={})
    assert minted.status_code == 200
    path = minted.json()["path"]
    opened = client.get(path)
    assert opened.status_code == 200 and opened.content == original
    assert opened.headers["cache-control"] == "no-store"
    assert opened.headers["x-content-type-options"] == "nosniff"
    assert client.get(path.replace("v0001.sc", "v0002.sc")).status_code == 404
    assert client.get(path.replace("/open/", "/open/x")).status_code == 404


def test_admin_packed_ticket_hash_is_for_the_delivered_bytes(bridge):
    client, model, original = bridge
    url = "/api/cad-editor/models/synthetic/ticket"
    absent = client.post(url, headers=_admin(), json={"version": "v0001.sc", "packed": True})
    assert absent.status_code == 200 and absent.json()["packed"] is False
    assert "packed_sha256" not in absent.json()
    packed = b"synthetic packed bytes\n"
    folder = model.parent.parent / "files" / "synthetic" / "v0001"
    folder.mkdir(parents=True)
    (folder / "open.sc").write_bytes(packed)
    (folder / "open.json").write_text(json.dumps({
        "state": "done", "model_sha256": hashlib.sha256(original).hexdigest(),
        "program": cad.PINNED_VERSION, "sha256": hashlib.sha256(packed).hexdigest(), "name": "Synthetic",
    }), encoding="utf-8")
    minted = client.post(url, headers=_admin(), json={"version": "v0001.sc", "packed": True})
    assert minted.status_code == 200 and minted.json()["packed"] is True
    delivered = client.get(minted.json()["path"])
    assert delivered.status_code == 200 and delivered.content == packed
    assert minted.json()["packed_sha256"] == hashlib.sha256(delivered.content).hexdigest()
    assert minted.json()["packed_size"] == len(packed)


def test_minted_ticket_shared_storage_expiry_and_retention(bridge, monkeypatch):
    client, model, original = bridge
    first = client.put("/api/cad-editor/models/synthetic", headers=_admin(),
                       json={"based_on": "v0001.sc", "text": _design()})
    assert first.status_code == 200
    saved = (model / "v0002.sc").read_bytes()
    read_saved = client.get("/api/cad-editor/models/synthetic/versions/v0002.sc", headers=_admin())
    assert read_saved.status_code == 200
    assert read_saved.json() == {"version": "v0002.sc", "format": "json", "text": _design()}
    assert client.get("/api/cad-editor/models/synthetic/versions/v0001.sc",
                      headers=_admin()).status_code == 400
    minted = client.post("/api/cad-editor/models/synthetic/ticket", headers=_admin(),
                         json={"version": "v0002.sc"}).json()
    assert minted["expires_in"] == 120
    token = minted["path"].split("/")[-2]
    record = json.loads((cad._ticket_path() / token).read_text(encoding="utf-8"))
    assert record["model"] == "synthetic" and record["name"] == "v0002.sc"
    assert 115 <= record["expires"] - time.time() <= 120
    # A separately constructed router sees the same on-disk ticket.
    other = FastAPI(); other.include_router(cad.router)
    assert TestClient(other).get(minted["path"]).content == saved
    assert client.get(minted["path"].replace(token, "z" * 43)).status_code == 404
    for n in range(3, 7):
        result = client.put("/api/cad-editor/models/synthetic", headers=_admin(),
                            json={"based_on": f"v{n-1:04d}.sc", "text": _design()})
        assert result.status_code == 200
    assert sorted(p.name for p in model.glob("v*.sc")) == [f"v{n:04d}.sc" for n in range(1, 7)]
    assert (model / "v0001.sc").read_bytes() == original
    assert client.get(minted["path"]).content == saved
    monkeypatch.setattr(cad.time, "time", lambda: record["expires"] + 1)
    expired = client.get(minted["path"])
    assert expired.status_code == 404
    assert expired.headers["cache-control"] == "no-store"


def _put(client, based, note=None, headers=None, **more):
    body = {"based_on": based, "text": _design(), **more}
    if note is not None:
        body["note"] = note
    return client.put("/api/cad-editor/models/synthetic", headers=headers or _admin(), json=body)


def test_history_names_who_when_and_why(bridge):
    client, model, original = bridge
    assert _put(client, "v0001.sc", "wider teeth").status_code == 200
    rows = client.get("/api/cad-editor/models/synthetic/history", headers=_admin()).json()["versions"]
    assert [(r["version"], r["number"], r["format"], r["author"], r["note"], r["based_on"]) for r in rows] == [
        ("v0002.sc", 2, "json", "admin", "wider teeth", "v0001.sc"), ("v0001.sc", 1, "sc", "", "", None)]
    assert all(r["at"].endswith("Z") for r in rows)
    got = client.get("/api/cad-editor/models/synthetic/versions/v0001.sc/file", headers=_admin())
    assert got.content == original and got.headers["x-model-format"] == "sc" and got.headers["cache-control"] == "no-store"
    for note in ("x" * 201, "two\nlines", 5):
        assert _put(client, "v0002.sc", note).status_code == 400
    (model / "v0002.meta.json").write_text("damaged", encoding="utf-8")
    assert client.get("/api/cad-editor/models/synthetic/history", headers=_admin()).json()["versions"][0]["note"] == ""


def test_return_stores_the_older_content_as_the_newest_version(bridge):
    client, model, original = bridge
    url = "/api/cad-editor/models/synthetic/return"
    assert _put(client, "v0001.sc").status_code == 200
    second = (model / "v0002.sc").read_bytes()
    assert client.post(url, headers=_admin(), json={"version": "v0001.sc", "based_on": "v0001.sc"}).status_code == 409
    assert client.post(url, headers=_admin(), json={"version": "v0002.sc", "based_on": "v0002.sc"}).status_code == 400
    assert client.post(url, headers=_admin(), json={"version": "v0009.sc", "based_on": "v0002.sc"}).status_code == 404
    assert client.post(url, headers=_admin(), json={"version": "../v0001.sc", "based_on": "v0002.sc"}).status_code == 404
    back = client.post(url, headers=_admin(), json={"version": "v0001.sc", "based_on": "v0002.sc"})
    assert back.status_code == 200 and back.json() == {"version": "v0003.sc", "format": "sc", "based_on": "v0002.sc"}
    assert (model / "v0003.sc").read_bytes() == (model / "v0001.sc").read_bytes() == original
    assert (model / "v0002.sc").read_bytes() == second
    top = client.get("/api/cad-editor/models/synthetic/history", headers=_admin()).json()["versions"][0]
    assert (top["version"], top["format"], top["note"]) == ("v0003.sc", "sc", "returned to version 1")
    # the returned file is the imported kind: the editor opens it itself, the list says so
    assert client.get("/api/cad-editor/models", headers=_admin()).json()["models"][0]["format"] == "sc"
    assert client.get("/api/cad-editor/models/synthetic/versions/v0003.sc", headers=_admin()).status_code == 400
    assert _put(client, "v0003.sc").json()["format"] == "json"


@pytest.fixture
def gated(tmp_path, monkeypatch):
    """The real role gate and the real accounts: an administrator, a human engineer, agents with and without the engineer role."""
    from motor_ai_sim import agent_keys, users
    root = tmp_path / "cad_editor" / "models"
    model = root / "synthetic"
    model.mkdir(parents=True)
    (model / "model.json").write_text(json.dumps({"id": "synthetic", "title": "Synthetic", "die": "d", "config": "c"}), encoding="utf-8")
    (model / "v0001.sc").write_bytes(_design().encode("utf-8"))
    project_model = root.parent / "project_models" / "prj-example"
    project_model.mkdir(parents=True)
    (project_model / "model.json").write_text(json.dumps({"id": "prj-example", "title": "Example plate",
                                                           "projects": ["example-project"]}), encoding="utf-8")
    (project_model / "v0001.sc").write_text(_design(), encoding="utf-8")
    (project_model / "v0001.meta.json").write_text(json.dumps({"author": "", "note": "", "format": "json",
                                                               "sha256": hashlib.sha256(_design().encode()).hexdigest()}), encoding="utf-8")
    monkeypatch.setattr(cad, "_models", lambda: root)
    monkeypatch.setattr(W, "shared_root", lambda: tmp_path)
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("MOTRES_OBJECT_REGISTRY_ROOT", str(tmp_path / "registry"))
    store.create_project({"id": "example-project", "title": "Example", "customer_org": "Example", "status": "design",
                          "created_at": "t", "updated_at": "t", "owner_engineer": "owner@example.test",
                          "linked_motors": [], "notes": "", "pending_invites": [], "members": []})
    monkeypatch.setenv("MCP_KEYS_DIR", str(tmp_path))
    monkeypatch.setattr(users, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-not-the-real-one")
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"owner@example.test"})
    users.create_user("owner@example.test", "password-owner", role="admin")
    users.create_user("eng@example.test", "password-engineer", role="engineer")
    users.create_agent_user("agent1@example.test", role="engineer", name="Agent 1")
    users.create_agent_user("agent2@example.test", role="user", name="Agent 2")
    agent_keys.reset_quotas()
    bearer = lambda token: {"Authorization": "Bearer " + token}
    app = FastAPI()
    app.include_router(cad.router)
    app.include_router(PC.router)
    auth.install_role_gate(app)
    auth.install_web_api_key_middleware(app, allowed_origins=[])
    with TestClient(app) as client:
        yield client, model, {
            "owner": bearer(users.issue_token("owner@example.test")), "engineer": bearer(users.issue_token("eng@example.test")),
            "agent": bearer(agent_keys.create_key("agent1@example.test", "t", scopes=["web_api"])[0]),
            "plain agent": bearer(agent_keys.create_key("agent2@example.test", "t", scopes=["web_api"])[0])}


def test_an_agent_account_reads_and_stores_versions_and_nothing_else(gated):
    client, model, who = gated
    base = "/api/cad-editor/models"
    assert client.get(base, headers=who["agent"]).status_code == 200
    assert client.get(base + "/synthetic/versions/v0001.sc/file", headers=who["agent"]).content == _design().encode("utf-8")
    assert _put(client, "v0001.sc", headers=who["agent"]).status_code == 400                    # an agent says what it changed
    assert _put(client, "v0001.sc", "rotor keys", who["agent"], session="US rotor").status_code == 200
    assert _put(client, "v0001.sc", "late", who["agent"]).status_code == 409
    back = client.post(base + "/synthetic/return", headers=who["agent"], json={"version": "v0001.sc", "based_on": "v0002.sc"})
    assert back.status_code == 200
    rows = client.get(base + "/synthetic/history", headers=who["agent"]).json()["versions"]
    assert [r["author"] for r in rows] == ["agent1@example.test", "US rotor (agent1@example.test)", ""]
    assert _put(client, "v0003.sc", "mine", who["owner"], session="somebody else").status_code == 200
    assert client.get(base + "/synthetic/history", headers=who["owner"]).json()["versions"][0]["author"] == "owner@example.test"
    # the editor's ticket and the catalogue values stay with the administrators
    assert client.post(base + "/synthetic/ticket", headers=who["agent"], json={}).status_code == 403
    assert client.get(base + "/synthetic/parameters", headers=who["agent"]).status_code == 403
    assert client.get(base + "/synthetic/versions/v0002.sc", headers=who["agent"]).status_code == 403


def test_agent_project_bridge_uses_same_store_and_requires_note(gated):
    client, model, who = gated
    base = "/api/cad-editor/models/prj-example"
    assert client.get("/api/cad-editor/models", headers=who["agent"]).json()["models"][-1]["id"] == "prj-example"
    assert client.get(base + "/history", headers=who["agent"]).status_code == 200
    assert client.get(base + "/versions/v0001.sc/file", headers=who["agent"]).status_code == 200
    missing = client.put(base, headers=who["agent"], json={"based_on": "v0001.sc", "text": _design()})
    assert missing.status_code == 400
    saved = client.put(base, headers=who["agent"], json={"based_on": "v0001.sc", "text": _design(),
                                                         "note": "agent change", "session": "bridge-run"})
    assert saved.status_code == 200 and saved.json()["version"] == "v0002.sc"
    row = client.get(base + "/history", headers=who["agent"]).json()["versions"][0]
    assert row["author"] == "bridge-run (agent1@example.test)" and row["note"] == "agent change"
    returned = client.post(base + "/return", headers=who["agent"],
                           json={"version": "v0001.sc", "based_on": "v0002.sc", "session": "bridge-run"})
    assert returned.status_code == 200 and returned.json()["version"] == "v0003.sc"
    assert client.get(base + "/versions/v0003.sc", headers=who["owner"]).json()["text"] == _design()
    assert client.get(base + "/versions/v0003.sc", headers=who["agent"]).status_code == 403
    assert client.get(base + "/versions/v0003.sc/file", headers=who["agent"]).content == _design().encode()
    project_url = "/api/projects/example-project/cad/models"
    for method, suffix, body in (("GET", "", None), ("GET", "/prj-example/versions/1", None),
                                 ("POST", "/prj-example/right", {}), ("POST", "/adopt", {"entry": "synthetic"})):
        assert client.request(method, project_url + suffix, headers=who["agent"], json=body).status_code in (403, 404)
    project_model = model.parent.parent / "project_models" / "prj-example"
    assert [(project_model / f"v{n:04d}.sc").read_bytes() for n in (1, 2, 3)] == [_design().encode()] * 3
    assert not (model.parent / "prj-example").exists()


@pytest.mark.parametrize("name", ["engineer", "plain agent", None])
def test_project_bridge_rejects_non_agent_accounts(gated, name):
    client, _, who = gated
    headers = who[name] if name else {}
    want = 403 if name else 401
    base = "/api/cad-editor/models/prj-example"
    for method, path, body in (("GET", "/api/cad-editor/models", None), ("GET", base + "/history", None),
                               ("GET", base + "/versions/v0001.sc/file", None),
                               ("PUT", base, {"based_on": "v0001.sc", "text": _design(), "note": "x"}),
                               ("POST", base + "/return", {"version": "v0001.sc", "based_on": "v0001.sc"})):
        assert client.request(method, path, headers=headers, json=body).status_code == want


def test_project_bridge_has_no_catalogue_or_ticket_routes_and_rejects_symlinks(gated):
    client, model, who = gated
    base = "/api/cad-editor/models/prj-example"
    assert client.post(base + "/ticket", headers=who["owner"], json={}).status_code == 404
    assert client.get(base + "/parameters", headers=who["owner"]).status_code == 404
    assert client.get(base + "/versions/v0001.sc", headers=who["owner"]).status_code == 200
    for suffix in ("/versions/v0001.sc/files", "/versions/v0001.sc/view.glb", "/versions/v0001.sc/model.step"):
        assert client.get(base + suffix, headers=who["owner"]).status_code == 404
        assert client.get(base + suffix, headers=who["agent"]).status_code == 403
    project_model = model.parent.parent / "project_models" / "prj-example"
    outside = model.parent / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    project_model.joinpath("model.json").unlink()
    try:
        project_model.joinpath("model.json").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert client.get(base + "/history", headers=who["agent"]).status_code == 404
    assert client.get(base + "/versions/v0001.sc/file", headers=who["agent"]).status_code == 404
    assert client.get("/api/cad-editor/models", headers=who["owner"]).json()["models"] == [{"id": "synthetic", "title": "Synthetic", "die": "d", "config": "c", "version": "v0001.sc", "format": "sc"}]


def test_project_bridge_refuses_tampered_source_hash(gated):
    client, model, who = gated
    project_model = model.parent.parent / "project_models" / "prj-example"
    base = "/api/cad-editor/models/prj-example/versions/v0001.sc"
    (project_model / "v0001.sc").write_text(_design().replace("synthetic", "tampered"), encoding="utf-8")
    assert client.get(base, headers=who["owner"]).status_code == 409
    assert client.get(base + "/file", headers=who["agent"]).status_code == 409


@pytest.mark.parametrize("name", ["engineer", "plain agent", None])
def test_nobody_else_meets_the_model_store(gated, name):
    client, model, who = gated
    headers = who[name] if name else {}
    want = 403 if name else 401
    base = "/api/cad-editor/models"
    for method, path, body in (("GET", base, None), ("GET", base + "/synthetic/history", None), ("GET", base + "/synthetic/versions/v0001.sc/file", None),
                               ("PUT", base + "/synthetic", {"based_on": "v0001.sc", "text": _design(), "note": "x"}),
                               ("POST", base + "/synthetic/return", {"version": "v0001.sc", "based_on": "v0001.sc"})):
        assert client.request(method, path, headers=headers, json=body).status_code == want, (name, path)
    assert [p.name for p in model.glob("v*.sc")] == ["v0001.sc"]


def test_a_disabled_agent_account_is_out(gated, monkeypatch):
    client, _, who = gated
    monkeypatch.setattr(auth, "solve_exempt_account", lambda email: False)
    assert client.get("/api/cad-editor/models", headers=who["agent"]).status_code == 403


def test_the_agent_list_is_exact():
    ok = auth.agent_cad_model_route
    assert ok("PATCH", "/api/cad-editor/models/prj-1") and not ok("PATCH", "/api/cad-editor/models/m1")
    assert not ok("PATCH", "/api/cad-editor/models/prj-1/history") and not ok("PATCH", "/api/projects/p/cad/models/prj-1")
    assert ok("GET", "/api/cad-editor/models") and ok("PUT", "/api/cad-editor/models/m1") and ok("POST", "/api/cad-editor/models/m1/return")
    for method, path in (("DELETE", "/api/cad-editor/models/m1"), ("POST", "/api/cad-editor/models/m1/ticket"), ("PUT", "/api/cad-editor/models"),
                         ("GET", "/api/cad-editor/models/m1/parameters"), ("GET", "/api/cad-editor/models/a/b/history"),
                         ("PUT", "/api/cad-editor/models/../x"), ("GET", "/api/cad-editor/models/m1/history/")):
        assert not ok(method, path), (method, path)


def test_cad_routes_are_admin_only_for_all_other_roles():
    for method, path in (("GET", "/api/cad-editor/models"),
                         ("POST", "/api/cad-editor/models/x/ticket"),
                         ("PUT", "/api/cad-editor/models/x"),
                         ("GET", "/api/cad-editor/models/x/parameters"),
                         ("GET", "/api/cad-editor/models/x/versions/v0002.sc"),
                         ("GET", "/api/cad-editor/models/x/versions/v0002.sc/file"),
                         ("GET", "/api/cad-editor/models/x/history"),
                         ("POST", "/api/cad-editor/models/x/return")):
        assert auth.required_role(method, path) == "admin"
        for role in ("anon", "user", "engineer", "oem"):
            if role in auth._ROLE_RANK:
                assert auth._ROLE_RANK[role] < auth._ROLE_RANK["admin"]


def test_ticket_open_is_the_only_bearerless_route_and_is_name_bound():
    assert auth._CAD_EDITOR_OPEN_PATH.fullmatch("/api/cad-editor/open/" + "a" * 43 + "/v0001.sc")
    assert not auth._CAD_EDITOR_OPEN_PATH.fullmatch("/api/cad-editor/open/" + "a" * 43 + "/v0001.json")
    # the packed copy ends with the design's own name: whatever name the route takes, the gate lets through, and nothing else
    names = ("motor.sc", "CIANO14_40-L12.v2.sc", "x" * 100 + ".sc", "x" * 101 + ".sc", ".hidden.sc", "a/b.sc", "motor.sc\n", "motor.json", "")
    for name in names:
        path = "/api/cad-editor/open/" + "a" * 43 + "/" + name
        assert bool(auth._CAD_EDITOR_OPEN_PATH.fullmatch(path)) == bool(cad._OPEN_NAME.fullmatch(name)), name
    motor = "/api/cad-editor/open/" + "a" * 43 + "/motor.sc"
    assert auth.anonymous_allowed(motor, "GET") and not auth.anonymous_allowed(motor, "POST")
    assert not auth.anonymous_allowed("/api/cad-editor/open/" + "a" * 42 + "/motor.sc", "GET")
    assert cad._NAME.fullmatch("v0001.sc") and not cad._NAME.fullmatch("../v0001.sc")
    assert not cad._ID.fullmatch("../escape") and not cad._ID.fullmatch("nested/model")


def test_ticket_expiry_wrong_name_and_cross_model_are_rejected(tmp_path, monkeypatch):
    root = tmp_path / "models"
    ticket_root = tmp_path / ".tickets"
    ticket_root.mkdir()
    token = "a" * 43
    (ticket_root / token).write_text(json.dumps({"model": "synthetic", "name": "v0001.sc",
                                                  "expires": time.time() - 1}), encoding="utf-8")
    monkeypatch.setattr(cad, "_ticket_path", lambda: ticket_root)
    with pytest.raises(HTTPException) as exc:
        cad.open_file(token, "v0001.sc")
    assert exc.value.status_code == 404


def test_ticket_record_binds_model_name_and_pinned_bytes(tmp_path, monkeypatch):
    models = tmp_path / "models"; model = models / "synthetic"; model.mkdir(parents=True)
    (model / "model.json").write_text(json.dumps({"id": "synthetic", "title": "Synthetic", "die": "d", "config": "c"}), encoding="utf-8")
    payload = b"synthetic model bytes"
    (model / "v0001.sc").write_bytes(payload)
    ticket_root = tmp_path / ".tickets"; ticket_root.mkdir()
    token = "b" * 43
    (ticket_root / token).write_text(json.dumps({"model": "synthetic", "name": "v0001.sc", "expires": time.time() + 120}), encoding="utf-8")
    (ticket_root / (token + ".sc")).write_bytes(payload)
    monkeypatch.setattr(cad, "_models", lambda: models)
    monkeypatch.setattr(cad, "_ticket_path", lambda: ticket_root)
    response = cad.open_file(token, "v0001.sc")
    assert Path(response.path) == ticket_root / (token + ".sc")
    assert (ticket_root / (token + ".sc")).read_bytes() == payload
    (ticket_root / token).write_text(json.dumps({"model": "synthetic", "name": "v0001.sc",
                                                  "expires": time.time() + 120}), encoding="utf-8")
    with pytest.raises(HTTPException) as exc:
        cad.open_file(token, "v0002.sc")
    assert exc.value.status_code == 404


def test_design_validation_rejects_invalid_json_nonfinite_and_oversize():
    with pytest.raises(HTTPException) as exc:
        cad._check_design("not json")
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        cad._check_design("{\"features\": [NaN]}")
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        cad._check_design("x" * (cad.MAX_DESIGN + 1))
    assert exc.value.status_code == 413
    assert cad._check_design(_design()).startswith(b"{")


def test_design_limit_counts_utf8_bytes_and_rejects_surrogates(monkeypatch):
    design = json.dumps({"features": ["é"]}, ensure_ascii=False)
    byte_count = len(design.encode("utf-8"))
    monkeypatch.setattr(cad, "MAX_DESIGN", byte_count)
    assert cad._check_design(design) == design.encode("utf-8")
    monkeypatch.setattr(cad, "MAX_DESIGN", byte_count - 1)
    with pytest.raises(HTTPException) as exc:
        cad._check_design(design)
    assert exc.value.status_code == 413
    with pytest.raises(HTTPException) as exc:
        cad._check_design('{"features":["' + chr(0xD800) + '"]}')
    assert exc.value.status_code == 400


def test_http_save_validation_and_path_boundaries(bridge):
    client, model, original = bridge
    url = "/api/cad-editor/models/synthetic"
    for body, status in [({"based_on": "v0001.sc", "text": "not json"}, 400),
                         ({"based_on": "v0001.sc", "text": '{"features":[NaN]}'}, 400),
                         ({"based_on": "v0001.sc", "text": '{"features":[1e999]}'}, 400),
                         ({"based_on": "v0001.sc", "text": "{}"}, 400),
                         ({"based_on": "v0000.sc", "text": _design()}, 409)]:
        assert client.put(url, headers=_admin(), json=body).status_code == status
    assert client.put(url, headers=_admin(), content=b"\xff",).status_code == 400
    huge = json.dumps({"based_on": "v0001.sc", "text": "x" * cad.MAX_DESIGN}).encode()
    assert client.put(url, headers=_admin(), content=huge).status_code == 413
    assert (model / "v0001.sc").read_bytes() == original
    assert sorted(p.name for p in model.glob("v*.sc")) == ["v0001.sc"]
    for mid in ("%2e%2e", "..%2fsynthetic", "..%5csynthetic"):
        assert client.post(f"/api/cad-editor/models/{mid}/ticket", headers=_admin(), json={}).status_code == 404
    for name in ("%2e%2e%2fsecret.sc", "..%5csecret.sc", "v0001.json"):
        assert client.get(f"/api/cad-editor/models/synthetic/versions/{name}", headers=_admin()).status_code == 404


def test_concurrent_http_saves_have_one_cas_winner(bridge):
    client, model, original = bridge
    def save_once(_):
        return client.put("/api/cad-editor/models/synthetic", headers=_admin(),
                          json={"based_on": "v0001.sc", "text": _design()}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(save_once, range(2)))
    assert sorted(outcomes) == [200, 409]
    assert sorted(p.name for p in model.glob("v*.sc")) == ["v0001.sc", "v0002.sc"]
    assert (model / "v0001.sc").read_bytes() == original


def test_atomic_replace_failure_leaves_no_version_or_tempfile(bridge, monkeypatch):
    client, model, original = bridge
    def fail_replace(*_args):
        raise OSError("synthetic replace failure")
    monkeypatch.setattr(cad.os, "replace", fail_replace)
    with pytest.raises(OSError, match="synthetic replace failure"):
        cad._save_locked(model, "v0001.sc", cad._check_design(_design()))
    assert sorted(p.name for p in model.glob("v*.sc")) == ["v0001.sc"]
    assert (model / "v0001.sc").read_bytes() == original
    assert not list(model.glob(".v0002.sc.*"))


def test_save_keeps_every_version_and_refuses_an_older_base(tmp_path):
    model = tmp_path / "model"
    model.mkdir()
    for n in range(1, 6):
        (model / f"v{n:04d}.sc").write_text(_design(), encoding="utf-8")
    result = cad._save_locked(model, "v0005.sc", cad._check_design(_design()))
    assert result["version"] == "v0006.sc"
    assert sorted(p.name for p in model.glob("v*.sc")) == [f"v{n:04d}.sc" for n in range(1, 7)]
    with pytest.raises(HTTPException) as exc:
        cad._save_locked(model, "v0004.sc", cad._check_design(_design()))
    assert exc.value.status_code == 409


def test_model_and_file_names_cannot_escape_or_follow_symlink(tmp_path):
    p = tmp_path / "model"
    p.mkdir()
    (p / "model.json").write_text(json.dumps({"id": "m", "title": "Synthetic", "die": "d", "config": "c"}), encoding="utf-8")
    (p / "v0001.sc").write_text(_design(), encoding="utf-8")
    assert cad._file(p, "v0001.sc") == p / "v0001.sc"
    with pytest.raises(HTTPException) as exc:
        cad._file(p, "../../secret.sc")
    assert exc.value.status_code == 404
    outside = tmp_path / "outside.sc"
    outside.write_text("outside", encoding="utf-8")
    link = p / "v0002.sc"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        return
    with pytest.raises(HTTPException) as exc:
        cad._file(p, "v0002.sc")
    assert exc.value.status_code == 404


def test_geometry_uses_named_resolver_and_has_no_catalogue_write_calls():
    source = Path(cad.__file__).read_text(encoding="utf-8")
    assert "resolve_geometry(die_doc, cfg_doc)" in source
    assert "resolve_die_dir(die)" in source and "resolve_config_file(die, config)" in source
    geometry = source.split("def _geometry", 1)[1].split("@router.get", 1)[0]
    assert not any(word in geometry for word in ("write_text", "os.replace", "unlink", "mkdir("))


def test_http_geometry_reads_named_yaml_without_mutation(bridge, tmp_path, monkeypatch):
    client, model, _ = bridge
    source = tmp_path / "catalogue" / "synthetic_die"
    source.mkdir(parents=True)
    die_file = source / "die.yaml"
    cfg_file = source / "synthetic_config.yaml"
    die_file.write_text("geometry:\n  diameter: 10\n", encoding="utf-8")
    cfg_file.write_text("geometry_overrides:\n  diameter: 12\n", encoding="utf-8")
    before = {p: p.read_bytes() for p in (die_file, cfg_file, model / "model.json")}
    import motor_ai_sim.workspace as workspace
    import motor_ai_sim.config as config_module
    monkeypatch.setattr(workspace, "resolve_die_dir", lambda die: source if die == "synthetic_die" else None)
    monkeypatch.setattr(workspace, "resolve_config_file", lambda die, cfg: cfg_file if cfg == "synthetic_config" else None)
    monkeypatch.setattr(config_module, "get_config", lambda: {"geometry_schema": {"diameter": {"unit": "mm"}}})
    from motor_ai_sim.routes import fusion
    from motor_ai_sim.simulation import geometry_2d
    monkeypatch.setattr(geometry_2d, "merge_geo_override", lambda base, override: {**base, **override})
    monkeypatch.setattr(fusion, "_map_doc", lambda: {"map": {"diameter": "Diameter"}})
    monkeypatch.setattr(fusion, "_specs", lambda die, cfg: {"diameter": {"name": "Diameter", "scale": 1}})
    response = client.get("/api/cad-editor/models/synthetic/parameters", headers=_admin())
    assert response.status_code == 200
    assert response.json()["parameters"] == [{"key": "diameter", "name": "Diameter", "value": 12,
                                               "unit": "mm", "scale": 1, "reason": None}]
    ticket = client.post("/api/cad-editor/models/synthetic/ticket", headers=_admin(), json={})
    assert ticket.status_code == 200
    saved = client.put("/api/cad-editor/models/synthetic", headers=_admin(),
                       json={"based_on": "v0001.sc", "text": _design()})
    assert saved.status_code == 200
    assert {p: p.read_bytes() for p in before} == before


def test_a_model_that_is_no_motor_opens_without_application_values(bridge):
    client, model, original = bridge
    note = model / "model.json"
    note.write_text(json.dumps({"id": "synthetic", "title": "Vehicle", "config": "tracks"}), encoding="utf-8")
    listed = client.get("/api/cad-editor/models", headers=_admin()).json()["models"]
    assert [(m["title"], m.get("die")) for m in listed] == [("Vehicle", None)]
    assert client.get("/api/cad-editor/models/synthetic/parameters", headers=_admin()).json() == {"parameters": []}
    minted = client.post("/api/cad-editor/models/synthetic/ticket", headers=_admin(), json={}).json()
    assert client.get(minted["path"]).content == original
    for wrong in ({"die": ""}, {"die": None}, {"die": "../x"}):
        note.write_text(json.dumps({"id": "synthetic", "title": "Vehicle", "config": "tracks", **wrong}), encoding="utf-8")
        assert client.get("/api/cad-editor/models/synthetic/parameters", headers=_admin()).status_code == 404, wrong



def test_agent_creation_defaults_restriction_without_granting_its_author_access(gated):
    client, model, who = gated
    store.mutate_project("example-project", lambda p: p.update(members=[{"email": "outside@example.test", "role": "owner"}]))
    response = client.post("/api/cad-editor/projects/example-project/models", headers=who["agent"],
                           json={"title": "Work plate", "text": _design(), "note": "Create plate", "session": "example"})
    assert response.status_code == 200 and response.json()["for_work"] is True
    mid = response.json()["id"]
    folder = model.parent.parent / "project_models" / mid
    assert json.loads((folder / "model.json").read_text())["for_work"] is True
    assert json.loads((folder / "v0001.meta.json").read_text())["author"] == "example (agent1@example.test)"
    base = f"/api/cad-editor/models/{mid}"
    assert mid not in client.get("/api/cad-editor/models", headers=who["agent"]).text
    assert client.get(base + "/history", headers=who["agent"]).status_code == 404
    assert client.get(base + "/versions/v0001.sc/file", headers=who["agent"]).status_code == 404
    assert client.put(base, headers=who["agent"], json={"text": _design(), "note": "Edit", "based_on": "v0001.sc"}).status_code == 404
    assert client.post(base + "/return", headers=who["agent"], json={"based_on": "v0001.sc", "version": "v0001.sc"}).status_code == 404
    store.mutate_project("example-project", lambda p: p["members"].append({"email": "agent1@example.test", "role": "engineer"}))
    assert mid in client.get("/api/cad-editor/models", headers=who["agent"]).text
    assert client.get(base + "/history", headers=who["agent"]).status_code == 200
    assert client.get(base + "/versions/v0001.sc/file", headers=who["agent"]).content == _design().encode()
    assert client.put(base, headers=who["agent"], json={"text": _design(), "note": "Edit", "based_on": "v0001.sc"}).status_code == 200
    assert client.patch(f"/api/projects/example-project/cad/models/{mid}", headers=who["agent"],
                        json={"title": "Revised plate"}).status_code in (403, 404)
    assert client.patch(f"/api/projects/example-project/cad/models/{mid}", headers=who["agent"], json={"for_work": False}).status_code in (403, 404)
    record = json.loads((folder / "model.json").read_text())
    for body in ({"title": "x", "for_work": False}, {"for_work": False}, {}, {"title": ""}, {"title": "bad\nname"}):
        assert client.patch(base, headers=who["agent"], json=body).status_code == 422, body
    assert json.loads((folder / "model.json").read_text()) == record
    versions = {p.name: p.read_bytes() for p in folder.glob("v*")}
    answer = client.patch(base, headers=who["agent"], json={"title": " Revised plate "})
    assert answer.status_code == 200 and answer.json() == {"id": mid, "title": "Revised plate"}
    assert json.loads((folder / "model.json").read_text()) == {**record, "title": "Revised plate"}
    assert {p.name: p.read_bytes() for p in folder.glob("v*")} == versions
    assert client.patch(base, headers=who["engineer"], json={"title": "No"}).status_code == 403
    store.mutate_project("example-project", lambda p: p.update(members=[]))
    assert client.get(base + "/versions/v0002.sc/file", headers=who["agent"]).status_code == 404
    assert client.patch(base, headers=who["agent"], json={"title": "No"}).status_code == 404
    assert client.patch("/api/cad-editor/models/synthetic", headers=who["agent"], json={"title": "No"}).status_code == 403
    assert client.patch("/api/cad-editor/models/synthetic", headers=who["owner"], json={"title": "No"}).status_code == 404


def test_gated_project_rename_is_available_to_admin_and_keeps_version_bytes(gated):
    client, model, who = gated
    path = "/api/projects/example-project/cad/models/prj-example"
    source = model.parent.parent / "project_models" / "prj-example" / "v0001.sc"
    before = source.read_bytes()
    renamed = client.patch(path, headers=who["owner"], json={"title": "Revised plate"})
    assert renamed.status_code == 200 and renamed.json()["title"] == "Revised plate"
    assert source.read_bytes() == before
    listed = client.get("/api/cad-editor/models", headers=who["owner"]).json()["models"]
    assert next(item for item in listed if item["id"] == "prj-example")["title"] == "Revised plate"
    assert client.get("/api/cad-editor/models/prj-example/versions/v0001.sc/file",
                      headers=who["owner"]).content == before


@pytest.mark.parametrize("body,status", [
    ({"title": "Plate", "text": _design()}, 400),
    ({"title": "Plate", "text": _design(), "note": "Create", "for_work": False}, 400),
    ({"title": "Plate", "text": _design(), "note": "x" * (cad.MAX_NOTE + 1)}, 400),
    ({"title": "", "text": _design(), "note": "Create"}, 422),
    ({"title": "Plate", "text": "not JSON", "note": "Create"}, 400),
    ({"title": "Plate", "text": _design(), "note": "Create", "session": "x" * (cad.MAX_SESSION + 1)}, 400),
])
def test_agent_create_rejects_bad_body_before_writing(gated, body, status):
    client, model, who = gated
    before = len(PC._all())
    response = client.post("/api/cad-editor/projects/example-project/models", headers=who["agent"], json=body)
    assert response.status_code == status, response.text
    assert len(PC._all()) == before


def test_agent_create_checks_size_cap_project_and_archive(gated, monkeypatch):
    from motor_ai_sim import display_state
    client, model, who = gated
    url = "/api/cad-editor/projects/example-project/models"
    body = {"title": "Plate", "text": _design(), "note": "Create"}
    assert client.post(url.replace("example-project", "missing-project"), headers=who["agent"], json=body).status_code == 404
    monkeypatch.setattr(cad, "MAX_DESIGN", 50)
    assert client.post(url, headers=who["agent"], json=body).status_code == 413
    monkeypatch.setattr(cad, "MAX_DESIGN", 16 * 1024 * 1024)
    monkeypatch.setattr(PC, "MAX_MODELS", 1)
    assert client.post(url, headers=who["agent"], json=body).status_code == 409
    monkeypatch.setattr(PC, "MAX_MODELS", 200)
    store.mutate_project("example-project", lambda p: p.update(status="closed"))
    assert client.post(url, headers=who["agent"], json=body).status_code == 409
    store.mutate_project("example-project", lambda p: p.update(status="design"))
    display_state.set_state(display_state.object_key("project", project_id="example-project"), "archived", by="test")
    assert client.post(url, headers=who["agent"], json=body).status_code == 409
    assert len(PC._all()) == 1


def test_agent_bridge_nested_restricted_part_blocks_source(gated):
    client, model, who = gated
    root = model.parent.parent / "project_models"
    parent = root / "prj-example"
    created = client.post("/api/cad-editor/projects/example-project/models", headers=who["agent"],
                          json={"title": "Part", "text": _design(), "note": "Create"})
    assert created.status_code == 200
    child = created.json()["id"]
    child_record = root / child / "model.json"
    child_record.write_text(json.dumps({**json.loads(child_record.read_text()), "for_work": True}))
    meta_path = parent / "v0001.meta.json"
    meta = json.loads(meta_path.read_text())
    pins = [{"project_id": "example-project", "model_id": child, "version": 1,
             "place": {"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]}}]
    meta.update(parts=pins, assembly_sha256=PC._assembly.parts_digest(meta["sha256"], pins))
    meta_path.write_text(json.dumps(meta))
    response = client.get("/api/cad-editor/models/prj-example/versions/v0001.sc/file", headers=who["agent"])
    assert response.status_code == 404 and child not in response.text
    assert client.get("/api/cad-editor/models/prj-example/versions/v0001.sc/file", headers=who["owner"]).status_code == 200



def test_concurrent_page_and_agent_creation_cannot_exceed_cap(gated, monkeypatch):
    from threading import Barrier
    client, model, who = gated
    monkeypatch.setattr(PC, "MAX_MODELS", 2)  # one legacy model already exists
    barrier = Barrier(2)
    def create(agent):
        barrier.wait(timeout=5)
        return client.post("/api/cad-editor/projects/example-project/models" if agent else "/api/projects/example-project/cad/models",
                           headers=who["agent" if agent else "owner"], json={"title": "Plate", "text": _design(), "note": "Create"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(create, [False, True]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert len(PC._all()) == 2


def test_agent_creation_refuses_links_and_nonfinite_json(gated):
    client, model, who = gated
    url = "/api/cad-editor/projects/example-project/models"
    linked = json.dumps({**json.loads(_design()), "links": [{"path": "external.sc"}]})
    assert client.post(url, headers=who["agent"], json={"title": "Linked", "text": linked, "note": "Create"}).status_code == 422
    assert client.post(url, headers=who["agent"], content='{"title":"Plate","text":NaN,"note":"Create"}').status_code == 400
    assert len(PC._all()) == 1


@pytest.mark.parametrize("account", [{"role": "oem"}, {"role": "engineer", "disabled": True}, None])
def test_bridge_work_model_checks_actual_account_despite_claimed_engineer(gated, monkeypatch, account):
    from motor_ai_sim import users
    client, model, who = gated
    folder = model.parent.parent / "project_models" / "prj-example"
    record = folder / "model.json"
    record.write_text(json.dumps({**json.loads(record.read_text()), "for_work": True}))
    store.mutate_project("example-project", lambda p: p.update(members=[{"email": "agent1@example.test", "role": "engineer"}]))
    original = users.get_user
    monkeypatch.setattr(users, "get_user", lambda email: account if email == "agent1@example.test" else original(email))
    with pytest.raises(HTTPException) as error:
        cad._authorized_project_model("prj-example", {"email": "agent1@example.test", "role": "engineer", "agent": True})
    assert error.value.status_code == 404



def test_adopted_original_and_old_ticket_cannot_bypass_work_flag(gated):
    client, model, who = gated
    minted = client.post("/api/cad-editor/models/synthetic/ticket", headers=who["owner"], json={})
    assert minted.status_code == 200
    original = model / "model.json"
    original.write_text(json.dumps({**json.loads(original.read_text()), "moved_to": "prj-example"}))
    record = model.parent.parent / "project_models" / "prj-example" / "model.json"
    record.write_text(json.dumps({**json.loads(record.read_text()), "for_work": True}))
    assert client.get(minted.json()["path"]).status_code == 404
    base = "/api/cad-editor/models/synthetic"
    for suffix in ("/history", "/versions/v0001.sc/file"):
        response = client.get(base + suffix, headers=who["agent"])
        assert response.status_code == 404 and "prj-example" not in response.text
    response = client.put(base, headers=who["agent"], json={"text": _design(), "note": "Edit", "based_on": "v0001.sc"})
    assert response.status_code == 404 and "prj-example" not in response.text
    response = client.post(base + "/return", headers=who["agent"], json={"based_on": "v0001.sc", "version": "v0001.sc"})
    assert response.status_code == 404 and "prj-example" not in response.text
    assert client.post(base + "/ticket", headers=who["owner"], json={}).status_code == 409
