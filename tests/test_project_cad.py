"""The parametric models of a project behind the embedded editor: who may, drafts, the published mark (invented plate, no real model)."""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.development import access, store
from motor_ai_sim.development import project_cad as PC

ADMIN, STAFF, READER = "admin@example.test", "engineer@example.test", "reader@example.test"
OWNER, CUSTOMER, FACTORY, OUTSIDER = "owner@example.test", "customer@example.test", "factory@example.test", "outsider@example.test"
ROLES = {"admin": (ADMIN, "admin"), "staff": (STAFF, "engineer"), "reader": (READER, "engineer"), "owner": (OWNER, "user"),
         "customer": (CUSTOMER, "user"), "factory": (FACTORY, "oem"), "outsider": (OUTSIDER, "user")}
URL = "/api/projects/proj1/cad/models"


def plate(hole=6.0, **more):
    return json.dumps({"parameters": [{"name": "hole_d", "value": hole}], "features": [{"type": "plate"}, {"type": "hole", "d": "hole_d"}], **more})


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("CAD_DOWNLOAD_LOG", str(tmp_path / "downloads.jsonl"))

    def resolve(token, **_kw):
        if not token:
            return None
        email, role = ROLES[token.split()[-1]]
        return {"email": email, "role": role}

    monkeypatch.setattr(auth, "resolve_user", resolve)
    monkeypatch.setattr(access, "_staff_account", lambda email: email in (ADMIN, STAFF, READER))
    for pid in ("proj1", "proj2"):
        store.create_project({"id": pid, "title": "Project", "customer_org": "Org", "status": "design", "created_at": "t", "updated_at": "t",
                              "owner_engineer": OWNER, "linked_motors": [], "notes": "", "pending_invites": [],
                              "members": [{"email": OWNER, "role": "owner"}, {"email": CUSTOMER, "role": "customer"},
                                          {"email": STAFF, "role": "engineer"}, {"email": FACTORY, "role": "engineer"}]})
    app = FastAPI()
    app.include_router(PC.router)
    c = TestClient(app)
    c.root = tmp_path / "projects" / "proj1"
    c.downloads = tmp_path / "downloads.jsonl"
    return c


def call(c, who, method, path="", **kw):
    return c.request(method, URL + path, headers={"Authorization": "Bearer " + who}, **kw)


def new(c, who="admin", text=None, title="Test plate"):
    r = call(c, who, "POST", json={"title": title, "text": text or plate(), "note": "first"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def files(c):
    return {p.name: p.read_bytes() for p in (c.root / "cad/files").iterdir()}


def audit(c):
    return [json.loads(x)["action"] for x in (c.root / "audit.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def test_open_change_save_and_open_again_leaves_the_published_version_alone(client):
    mid = new(client)
    assert call(client, "admin", "POST", f"/{mid}/publish", json={"version": 1}).json()["published"] == 1
    before = files(client)
    opened = call(client, "admin", "GET", f"/{mid}/versions/1").json()
    assert opened["text"] == plate() and opened["format"] == "json" and opened["state"] == "published"

    saved = call(client, "admin", "PUT", f"/{mid}", json={"based_on": 1, "text": plate(8.0), "note": "larger hole"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["number"] == 2 and saved.json()["state"] == "draft" and saved.json()["based_on"] == 1
    again = call(client, "admin", "GET", f"/{mid}/versions/2").json()
    assert json.loads(again["text"])["parameters"][0]["value"] == 8.0

    listed = call(client, "admin", "GET").json()
    assert listed == {"models": [{"id": mid, "title": "Test plate", "version": 2, "published": 1}], "can_edit": True, "can_publish": True}
    history = call(client, "admin", "GET", f"/{mid}/versions").json()["versions"]
    assert [(v["number"], v["state"], v["note"], v["author"]) for v in history] == [
        (2, "draft", "larger hole", ADMIN), (1, "published", "first", ADMIN)]
    after = files(client)
    assert len(after) == 2 and all(after[k] == v for k, v in before.items())
    assert audit(client) == ["cad.create", "cad.publish", "cad.save"]
    assert [json.loads(x)["kind"] for x in client.downloads.read_text().splitlines()] == ["project_cad_source"] * 2


def test_a_second_window_cannot_cover_the_first(client):
    mid = new(client)
    assert call(client, "admin", "PUT", f"/{mid}", json={"based_on": 1, "text": plate(7.0)}).status_code == 200
    late = call(client, "admin", "PUT", f"/{mid}", json={"based_on": 1, "text": plate(9.0)})
    assert late.status_code == 409 and "Version 2" in late.json()["detail"]
    assert len(files(client)) == 2 and json.loads(call(client, "admin", "GET", f"/{mid}/versions/2").json()["text"])["parameters"][0]["value"] == 7.0


def every_call(mid):
    return [("GET", "", None), ("POST", "", {"title": "x", "text": plate()}), ("GET", f"/{mid}/versions", None), ("GET", f"/{mid}/versions/1", None),
            ("PUT", f"/{mid}", {"based_on": 1, "text": plate(9.0)}), ("POST", f"/{mid}/publish", {"version": 1})]


@pytest.mark.parametrize("who", ["staff", "reader", "owner", "customer", "factory", "outsider"])
def test_the_prototype_is_there_for_administrators_only(client, who):
    mid = new(client)
    for method, path, body in every_call(mid):
        r = call(client, who, method, path, json=body)
        assert r.status_code == 404, (who, method, path, r.status_code)
        assert mid not in r.text and "plate" not in r.text.lower()
    assert len(files(client)) == 1 and audit(client) == ["cad.create"]


def test_after_the_opening_staff_read_and_only_engineers_of_the_project_edit(client, monkeypatch):
    mid = new(client)
    monkeypatch.setattr(PC, "ENGINEERS_ALLOWED", True)
    assert call(client, "reader", "GET").json()["can_edit"] is False
    assert call(client, "reader", "GET", f"/{mid}/versions/1").status_code == 200
    assert call(client, "reader", "PUT", f"/{mid}", json={"based_on": 1, "text": plate(9.0)}).status_code == 403
    assert call(client, "reader", "POST", json={"title": "x", "text": plate()}).status_code == 403
    listed = call(client, "staff", "GET").json()
    assert listed["can_edit"] is True and listed["can_publish"] is False
    assert call(client, "staff", "PUT", f"/{mid}", json={"based_on": 1, "text": plate(9.0)}).status_code == 200
    assert call(client, "staff", "POST", f"/{mid}/publish", json={"version": 2}).status_code == 403
    for who in ("owner", "customer", "factory", "outsider"):
        for method, path, body in every_call(mid):
            assert call(client, who, method, path, json=body).status_code == 404, (who, method, path)
    monkeypatch.setattr(auth, "solve_exempt_account", lambda email: email == STAFF)     # an agent account is no person
    assert call(client, "staff", "GET").status_code == 404


def test_nobody_acts_through_an_ai_agent(client, monkeypatch):
    mid = new(client)
    monkeypatch.setattr(PC, "ENGINEERS_ALLOWED", True)
    monkeypatch.setattr(access, "_agent_call", lambda: True)
    for who in ("admin", "staff"):
        assert call(client, who, "GET", f"/{mid}/versions/1").status_code == 404


def test_a_model_of_another_project_is_not_found(client):
    mid = new(client)
    head = {"Authorization": "Bearer admin"}
    assert client.get(f"/api/projects/proj2/cad/models/{mid}/versions/1", headers=head).status_code == 404
    assert client.put(f"/api/projects/proj2/cad/models/{mid}", headers=head, json={"based_on": 1, "text": plate()}).status_code == 404
    assert client.get("/api/projects/proj2/cad/models", headers=head).json()["models"] == []
    assert not (client.root.parent / "proj2/cad/files").exists()


@pytest.mark.parametrize("body,code", [
    ({"based_on": 1, "text": "not json"}, 400), ({"based_on": 1, "text": "[]"}, 400), ({"based_on": 1}, 400), ({"text": plate()}, 422),
    ({"based_on": True, "text": plate()}, 422), ({"based_on": 1, "text": plate(), "note": "n" * 201}, 422)])
def test_a_bad_save_stores_nothing(client, body, code):
    mid = new(client)
    assert call(client, "admin", "PUT", f"/{mid}", json=body).status_code == code
    assert len(files(client)) == 1


@pytest.mark.parametrize("links,said", [({"1": {"path": "other plate.json", "feature": 3}}, "other plate.json"), ({"1": {"feature": 3}}, "without a name")])
def test_a_design_that_links_to_other_files_is_refused_by_name(client, links, said):
    mid = new(client)
    for r in (call(client, "admin", "PUT", f"/{mid}", json={"based_on": 1, "text": plate(links=links)}),
              call(client, "admin", "POST", json={"title": "Linked", "text": plate(links=links)})):
        assert r.status_code == 422 and said in r.json()["detail"]
    assert len(files(client)) == 1
    assert call(client, "admin", "PUT", f"/{mid}", json={"based_on": 1, "text": plate(links={})}).status_code == 200


def test_the_size_is_measured_as_the_editor_measures_it(client, monkeypatch):
    mid = new(client)
    text = plate(marks=['"'] * 400)
    raw, escaped = len(text.encode()), len(json.dumps(text).encode())
    monkeypatch.setattr(PC, "MAX_JSON", (raw + escaped) // 2)               # the text alone fits, the call of the editor would not
    assert call(client, "admin", "PUT", f"/{mid}", json={"based_on": 1, "text": text}).status_code == 413
    monkeypatch.setattr(PC, "MAX_REQUEST", 100)
    assert call(client, "admin", "PUT", f"/{mid}", json={"based_on": 1, "text": plate()}).status_code == 413
    assert len(files(client)) == 1


def test_a_damaged_file_is_not_opened(client):
    mid = new(client)
    next((client.root / "cad/files").iterdir()).write_text(plate(99.0))
    assert call(client, "admin", "GET", f"/{mid}/versions/1").status_code == 500


def test_without_the_row_the_file_goes_again(client, monkeypatch):
    mid = new(client)

    def broken(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(store, "mutate_json", broken)
    with pytest.raises(OSError):
        call(client, "admin", "PUT", f"/{mid}", json={"based_on": 1, "text": plate(9.0)})
    monkeypatch.undo()
    assert len(files(client)) == 1
