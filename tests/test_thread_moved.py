"""The cut-over freeze of a project thread (ChatBot stage 4, option A).  Pinned: off by default and nothing written or returned then;
a global admin sets / clears the per-project link; while frozen post and resolve refuse with the link, reads stay; the global
environment link freezes every project and a malformed one still freezes without showing a link."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

ADMIN = "admin@example.com"
OWNER = "owner@example.com"
PID = "moved-project"
URL = "https://chat.example.com/rooms/7c1f"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from motor_ai_sim import auth, users as U
    from motor_ai_sim.api import app
    from motor_ai_sim.development import store as DS

    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-thread-moved-123456")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.delenv("MOTRES_THREAD_MOVED_URL", raising=False)
    U.create_user(ADMIN, "password-admin", role="admin", name="Admin")
    U.create_user(OWNER, "password-owner", role="user", name="Owner")
    U.set_nda(OWNER, True, "2026-10-01", by=ADMIN)
    DS.create_project({"id": PID, "title": "Moved", "members": [{"email": OWNER, "role": "owner"}], "linked_motors": []})
    client = TestClient(app)
    h = {e: {"Authorization": f"Bearer {U.issue_token(e)}"} for e in (ADMIN, OWNER)}
    return client, h, DS.path_for(PID) / "project.json"


def _post(client, h, who, text="hello"):
    return client.post(f"/api/projects/{PID}/thread", headers=h[who], json={"text": text})


def test_off_by_default_changes_nothing(env):
    client, h, pfile = env
    before = pfile.read_bytes()
    assert "thread_moved" not in client.get(f"/api/projects/{PID}", headers=h[OWNER]).json()
    assert _post(client, h, OWNER).status_code == 200
    assert pfile.read_bytes() == before


def test_admin_freezes_and_lifts(env):
    client, h, pfile = env
    mid = _post(client, h, OWNER).json()["id"]
    moved = f"/api/projects/{PID}/thread/moved"
    assert client.put(moved, headers=h[OWNER], json={"url": URL}).status_code in (401, 403)
    for bad in ("http://chat.example.com/x", "https://user:pw@chat.example.com/x", "javascript:alert(1)", "", "https://a b.com"):
        assert client.put(moved, headers=h[ADMIN], json={"url": bad}).status_code == 422
    assert client.put(moved, headers=h[ADMIN], json={"url": URL}).status_code == 200
    assert json.loads(pfile.read_text())["thread_moved"]["url"] == URL

    r = _post(client, h, OWNER)
    assert r.status_code == 409 and r.json()["detail"] == f"Conversation moved to {URL}"
    r = client.post(f"/api/projects/{PID}/thread/{mid}/resolve", headers=h[ADMIN], json={"resolved": True})
    assert r.status_code == 409 and URL in r.json()["detail"]
    assert [m["id"] for m in client.get(f"/api/projects/{PID}/thread", headers=h[OWNER]).json()["messages"]] == [mid]
    assert client.get(f"/api/projects/{PID}", headers=h[OWNER]).json()["thread_moved"] == {"url": URL}

    assert client.delete(moved, headers=h[OWNER]).status_code in (401, 403)
    assert client.delete(moved, headers=h[ADMIN]).status_code == 200
    assert client.delete(moved, headers=h[ADMIN]).status_code == 404
    assert "thread_moved" not in json.loads(pfile.read_text())
    assert _post(client, h, OWNER).status_code == 200
    audit = (pfile.parent / "audit.jsonl").read_text(encoding="utf-8")
    assert audit.count('"thread_moved"') == 2


def test_global_link_freezes_every_project(env, monkeypatch):
    client, h, _ = env
    monkeypatch.setenv("MOTRES_THREAD_MOVED_URL", "https://chat.example.com/")
    r = _post(client, h, OWNER)
    assert r.status_code == 409 and r.json()["detail"] == "Conversation moved to https://chat.example.com/"
    assert client.get(f"/api/projects/{PID}", headers=h[OWNER]).json()["thread_moved"] == {"url": "https://chat.example.com/"}
    client.put(f"/api/projects/{PID}/thread/moved", headers=h[ADMIN], json={"url": URL})
    assert _post(client, h, OWNER).json()["detail"] == f"Conversation moved to {URL}"          # the project's own link wins


def test_malformed_global_link_still_freezes(env, monkeypatch):
    client, h, _ = env
    monkeypatch.setenv("MOTRES_THREAD_MOVED_URL", "not a link")
    r = _post(client, h, OWNER)
    assert r.status_code == 409 and r.json()["detail"] == "Conversation moved"
    assert client.get(f"/api/projects/{PID}", headers=h[OWNER]).json()["thread_moved"] == {"url": ""}
