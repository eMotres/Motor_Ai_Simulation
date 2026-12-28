"""The parametric models of a project behind the embedded editor: who may, drafts, the published mark (invented plate, no real model)."""
from __future__ import annotations

import json
import hashlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.development import access, store
from motor_ai_sim.development import cad_write_right as W
from motor_ai_sim.development import project_cad as PC
from motor_ai_sim.routes import cad_editor as CE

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
    monkeypatch.setattr(CE, "shared_root", lambda: tmp_path / "shared")
    monkeypatch.setattr(W, "shared_root", lambda: tmp_path / "shared")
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
    c.models = tmp_path / "shared/cad_editor/project_models"
    c.downloads = tmp_path / "downloads.jsonl"
    return c


def call(c, who, method, path="", **kw):
    headers = {"Authorization": "Bearer " + who} if who else {}
    headers.update(kw.pop("headers", {}))
    return c.request(method, URL + path, headers=headers, **kw)


def new(c, who="admin", text=None, title="Test plate"):
    r = call(c, who, "POST", json={"title": title, "text": text or plate(), "note": "first"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def files(c):
    return {p.name: p.read_bytes() for p in c.models.glob("*/v????.sc")}


def ticket(c, mid, who="admin"):
    r = call(c, who, "POST", f"/{mid}/right", json={})
    assert r.status_code == 200, r.text
    return r.json()["ticket"]


def save(c, mid, based_on, text, who="admin", tick=None, **more):
    return call(c, who, "PUT", f"/{mid}", json={"ticket": tick or ticket(c, mid, who), "based_on": based_on, "text": text, **more})


def audit(c):
    return [json.loads(x)["action"] for x in (c.root / "audit.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def test_open_change_save_and_open_again_leaves_the_published_version_alone(client):
    mid = new(client)
    assert call(client, "admin", "POST", f"/{mid}/publish", json={"version": 1}).json()["published"] == 1
    before = files(client)
    read_ticket = ticket(client, mid)
    opened = call(client, "admin", "GET", f"/{mid}/versions/1", headers={"X-CAD-Ticket": read_ticket}).json()
    assert opened["text"] == plate() and opened["format"] == "json" and opened["state"] == "published"
    assert call(client, "admin", "POST", f"/{mid}/right/release", json={"ticket": read_ticket}).status_code == 200

    saved = save(client, mid, 1, plate(8.0), note="larger hole")
    assert saved.status_code == 200, saved.text
    assert saved.json()["number"] == 2 and saved.json()["state"] == "draft" and saved.json()["based_on"] == 1
    last = ticket(client, mid)
    again = call(client, "admin", "GET", f"/{mid}/versions/2", headers={"X-CAD-Ticket": last}).json()
    assert json.loads(again["text"])["parameters"][0]["value"] == 8.0
    assert call(client, "admin", "POST", f"/{mid}/right/release", json={"ticket": last}).status_code == 200

    listed = call(client, "admin", "GET").json()
    assert listed == {"models": [{"id": mid, "title": "Test plate", "version": 2, "published": 1, "projects": 1,
                                  "right": {"editor": None, "since": None, "waiting": 0, "mine": False}}], "can_edit": True, "can_publish": True}
    history = call(client, "admin", "GET", f"/{mid}/versions").json()["versions"]
    assert [(v["number"], v["state"], v["note"], v["author"]) for v in history] == [
        (2, "draft", "larger hole", ADMIN), (1, "published", "first", ADMIN)]
    after = files(client)
    assert len(after) == 2 and all(after[k] == v for k, v in before.items())
    assert audit(client) == ["cad.create", "cad.publish", "cad.save"]
    assert [json.loads(x)["kind"] for x in client.downloads.read_text().splitlines()] == ["project_cad_source"] * 2


def test_the_queue_hands_over_the_last_draft(client, monkeypatch):
    mid = new(client)
    first, second = ticket(client, mid), ticket(client, mid)
    assert save(client, mid, 1, plate(9.0), tick=second).json()["detail"]["code"] == "write_right"
    seen = call(client, "reader", "GET", f"/{mid}/right").json()
    assert (seen["editor"], seen["waiting"], seen["version"]) == (ADMIN, 1, 1) and "ticket" not in seen
    saved = save(client, mid, 1, plate(7.0), tick=first)
    assert saved.status_code == 200 and saved.json()["right"]["editor"] == ADMIN
    turn = call(client, "admin", "POST", f"/{mid}/right", json={"ticket": second}).json()
    assert turn["state"] == "editing" and turn["version"] == 2
    late = save(client, mid, 1, plate(9.0), tick=second)
    assert late.status_code == 409 and late.json()["detail"]["code"] == "version" and late.json()["detail"]["version"] == 2
    assert call(client, "staff", "GET", f"/{mid}/versions/2").status_code == 403
    text = call(client, "admin", "GET", f"/{mid}/versions/2", headers={"X-CAD-Ticket": second}).json()["text"]
    assert json.loads(text)["parameters"][0]["value"] == 7.0
    done = save(client, mid, 2, plate(9.0), tick=second)
    assert done.status_code == 200 and (done.json()["number"], done.json()["author"], done.json()["based_on"]) == (3, ADMIN, 2)
    assert len(files(client)) == 3


def test_a_window_that_lost_its_connection_cannot_save(client, monkeypatch):
    mid, now = new(client), {"t": 1000.0}
    monkeypatch.setattr(W, "_now", lambda: now["t"])
    old = ticket(client, mid)
    now["t"] += W.LIVE_S + 1
    for r in (save(client, mid, 1, plate(9.0), tick=old), call(client, "admin", "POST", f"/{mid}/right", json={"ticket": old})):
        assert r.status_code == 409 and r.json()["detail"]["code"] == "write_right"
    assert len(files(client)) == 1
    assert save(client, mid, 1, plate(9.0)).status_code == 200                      # asked again: nobody saved meanwhile


def test_one_model_in_two_projects_has_one_queue_and_two_models_have_two(client):
    mid, other = new(client), new(client, title="Second plate")
    head, two = {"Authorization": "Bearer admin"}, f"/api/projects/proj2/cad/models/{mid}"
    assert client.get(two + "/versions", headers=head).status_code == 404
    assert call(client, "admin", "POST", f"/{mid}/projects", json={"project_id": "proj2"}).json()["projects"] == 2
    ticket(client, mid)
    assert client.post(two + "/right", headers=head, json={}).json()["state"] == "waiting"
    assert call(client, "admin", "POST", f"/{other}/right", json={}).json()["state"] == "editing"
    assert [m["id"] for m in client.get("/api/projects/proj2/cad/models", headers=head).json()["models"]] == [mid]
    assert call(client, "admin", "POST", f"/{mid}/projects", json={"project_id": "nothing"}).status_code == 404


def test_giving_up_frees_the_right(client):
    mid = new(client)
    t = ticket(client, mid)
    assert call(client, "admin", "GET", f"/{mid}/right").json()["mine"] is True
    assert call(client, "admin", "POST", f"/{mid}/right/release", json={"ticket": t}).status_code == 200
    assert call(client, "admin", "GET", f"/{mid}/right").json()["editor"] is None


def every_call(mid):
    return [("GET", "", None), ("POST", "", {"title": "x", "text": plate()}), ("GET", f"/{mid}/versions", None), ("GET", f"/{mid}/versions/1", None),
            ("GET", f"/{mid}/right", None), ("POST", f"/{mid}/right", {}), ("POST", f"/{mid}/right/release", {"ticket": "t" * 43}),
            ("POST", f"/{mid}/projects", {"project_id": "proj2"}),
            ("PUT", f"/{mid}", {"ticket": "t" * 43, "based_on": 1, "text": plate(9.0)}), ("POST", f"/{mid}/publish", {"version": 1})]


@pytest.mark.parametrize("who", ["staff", "reader", "owner", "customer", "factory", "outsider", None])
def test_project_viewers_see_only_metadata_and_outsiders_see_nothing(client, who):
    mid = new(client)
    allowed = who in ("staff", "reader", "owner", "customer")
    for method, path, body in every_call(mid):
        r = call(client, who, method, path, json=body)
        if allowed and method == "GET" and path in ("", f"/{mid}/versions", f"/{mid}/right"):
            assert r.status_code == 200, (who, path, r.text)
        else:
            assert r.status_code in ((403, 404) if allowed else (401, 403, 404)), (who, method, path, r.status_code)
        assert "hole_d" not in r.text
    assert len(files(client)) == 1 and audit(client) == ["cad.create"]


def test_only_admin_with_current_turn_gets_source(client, monkeypatch):
    mid = new(client)
    assert call(client, "reader", "GET").json()["can_edit"] is False
    allowed = {("GET", ""), ("GET", f"/{mid}/versions"), ("GET", f"/{mid}/right")}
    for method, path, body in every_call(mid):
        r = call(client, "reader", method, path, json=body)
        assert r.status_code == (200 if (method, path) in allowed else 403), (method, path)
        assert "hole_d" not in r.text                                              # never a parameter
    listed = call(client, "staff", "GET").json()
    assert listed["can_edit"] is False and listed["can_publish"] is False
    assert save(client, mid, 1, plate(9.0), "staff", "t" * 43).status_code == 403
    assert call(client, "staff", "POST", f"/{mid}/publish", json={"version": 2}).status_code == 403
    for who in ("owner", "customer"):
        assert call(client, who, "GET", f"/{mid}/versions").status_code == 200
        assert call(client, who, "GET", f"/{mid}/versions/1").status_code == 403
    for who in ("factory", "outsider"):
        assert call(client, who, "GET").status_code == 404
    assert call(client, "admin", "GET", f"/{mid}/versions/1").status_code == 403
    current = ticket(client, mid)
    assert call(client, "admin", "GET", f"/{mid}/versions/1", headers={"X-CAD-Ticket": current}).status_code == 200
    monkeypatch.setattr(auth, "solve_exempt_account", lambda email: email == STAFF)     # an agent account is no person
    assert call(client, "staff", "GET").status_code == 404


def test_nobody_acts_through_an_ai_agent(client, monkeypatch):
    mid = new(client)
    monkeypatch.setattr(access, "_agent_call", lambda: True)
    for who in ("admin", "staff"):
        assert call(client, who, "GET", f"/{mid}/versions/1").status_code == 404


def test_a_model_of_another_project_is_not_found(client):
    mid = new(client)
    head = {"Authorization": "Bearer admin"}
    assert client.get(f"/api/projects/proj2/cad/models/{mid}/versions/1", headers=head).status_code == 404
    assert client.put(f"/api/projects/proj2/cad/models/{mid}", headers=head, json={"ticket": "t" * 43, "based_on": 1, "text": plate()}).status_code == 404
    assert client.get("/api/projects/proj2/cad/models", headers=head).json()["models"] == []


@pytest.mark.parametrize("body,code", [
    ({"based_on": 1, "text": "not json"}, 400), ({"based_on": 1, "text": "[]"}, 400), ({"based_on": 1}, 400), ({"text": plate()}, 422),
    ({"based_on": True, "text": plate()}, 422), ({"based_on": 1, "text": plate(), "note": "n" * 201}, 400),
    ({"based_on": 1, "text": plate(), "ticket": None}, 422)])
def test_a_bad_save_stores_nothing(client, body, code):
    mid = new(client)
    t = ticket(client, mid)
    assert call(client, "admin", "PUT", f"/{mid}", json={"ticket": t, **body}).status_code == code
    assert call(client, "admin", "GET", f"/{mid}/right").json()["editor"] == ADMIN       # and the right stays with the window
    assert len(files(client)) == 1


@pytest.mark.parametrize("links,said", [({"1": {"path": "other plate.json", "feature": 3}}, "other plate.json"), ({"1": {"feature": 3}}, "without a name")])
def test_a_design_that_links_to_other_files_is_refused_by_name(client, links, said):
    mid = new(client)
    for r in (save(client, mid, 1, plate(links=links)),
              call(client, "admin", "POST", json={"title": "Linked", "text": plate(links=links)})):
        assert r.status_code == 422 and said in r.json()["detail"]
    assert len(files(client)) == 1
    client.models.parent.joinpath("rights", mid + ".json").unlink()
    assert save(client, mid, 1, plate(links={})).status_code == 200


def test_the_size_is_measured_as_the_editor_measures_it(client, monkeypatch):
    mid = new(client)
    text = plate(marks=['"'] * 400)
    raw, escaped = len(text.encode()), len(json.dumps(text).encode())
    monkeypatch.setattr(PC, "MAX_JSON", (raw + escaped) // 2)               # the text alone fits, the call of the editor would not
    t = ticket(client, mid)
    assert save(client, mid, 1, text, tick=t).status_code == 413
    monkeypatch.setattr(PC, "MAX_REQUEST", 100)
    assert save(client, mid, 1, plate(), tick=t).status_code == 413
    assert len(files(client)) == 1


def test_a_damaged_file_is_not_opened(client):
    mid = new(client)
    next(client.models.glob("*/v0001.sc")).write_text(plate(99.0))
    assert call(client, "admin", "GET", f"/{mid}/versions/1", headers={"X-CAD-Ticket": ticket(client, mid)}).status_code == 500


def test_a_model_that_could_not_be_stored_leaves_nothing(client, monkeypatch):
    def broken(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(PC.json_store, "atomic_write_json", broken)
    with pytest.raises(OSError):
        call(client, "admin", "POST", json={"title": "x", "text": plate()})
    assert list(client.models.iterdir()) == []


def test_the_model_editor_of_the_motors_does_not_see_project_models(client):
    new(client)
    assert json.loads(CE.list_models({}).body)["models"] == []


def test_source_aliases_and_current_turn_are_denied(client):
    mid = new(client)
    aliases = (f"/{mid}/versions/1", f"/{mid}/versions/1/", f"/{mid}/versions/1?download=1")
    for who in (None, "owner", "customer", "staff", "reader", "factory", "outsider", "admin"):
        for path in aliases:
            assert call(client, who, "GET", path).status_code != 200
    first, waiting = ticket(client, mid), ticket(client, mid)
    assert call(client, "admin", "GET", aliases[0], headers={"X-CAD-Ticket": waiting}).status_code == 403
    assert call(client, "admin", "GET", aliases[0], headers={"X-CAD-Ticket": first}).status_code == 200
    assert call(client, "admin", "POST", f"/{mid}/right/release", json={"ticket": first}).status_code == 200
    assert call(client, "admin", "GET", aliases[0], headers={"X-CAD-Ticket": first}).status_code == 403


def test_view_needs_matching_source_and_output_hashes_and_hides_diagnostics(client):
    mid = new(client)
    source = next(client.models.glob("*/v0001.sc"))
    built = client.models.parent / "project_files" / mid / "v0001"
    built.mkdir(parents=True)
    view = built / "view.glb"
    view.write_bytes(b"glTF synthetic")
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    view_hash = hashlib.sha256(view.read_bytes()).hexdigest()
    manifest = {"model_sha256": source_hash, "files": {"view.glb": {"sha256": view_hash, "bytes": view.stat().st_size}}}
    (built / "manifest.json").write_text(json.dumps(manifest))
    (built / "state.json").write_text(json.dumps({"state": "done", "message": "private diagnostic path"}))
    path = f"/{mid}/versions/1"
    for who in ("owner", "customer", "staff", "reader", "admin"):
        assert call(client, who, "GET", path + "/files").json()["state"] == "done"
        assert call(client, who, "GET", path + "/view.glb").content == view.read_bytes()
    (built / "state.json").write_text(json.dumps({"state": "failed", "message": "private diagnostic path"}))
    for who in ("owner", "customer", "staff", "reader"):
        response = call(client, who, "GET", path + "/files")
        assert response.json()["message"] == "The view could not be built" and "private" not in response.text
        assert call(client, who, "GET", path + "/view.glb").status_code == 404
    (built / "state.json").write_text(json.dumps({"state": "done"}))
    for changed in ({"model_sha256": "0" * 64}, {"files": {"view.glb": {"sha256": "0" * 64, "bytes": view.stat().st_size}}}):
        (built / "manifest.json").write_text(json.dumps({**manifest, **changed}))
        assert call(client, "owner", "GET", path + "/files").json()["state"] == "lost"
        assert call(client, "owner", "GET", path + "/view.glb").status_code == 404
    (built / "manifest.json").write_text(json.dumps(manifest))
    view.write_bytes(b"glTF changed")
    assert call(client, "owner", "GET", path + "/view.glb").status_code == 404
    view.write_bytes(b"glTF synthetic")
    view.rename(built / "saved.glb")
    try:
        view.symlink_to(built / "saved.glb")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert call(client, "owner", "GET", path + "/view.glb").status_code == 404


def test_symlinked_model_and_view_are_refused(client, tmp_path):
    mid = new(client)
    current = ticket(client, mid)
    source = next(client.models.glob("*/v0001.sc"))
    source.rename(source.with_suffix(".saved"))
    try:
        source.symlink_to(source.with_suffix(".saved"))
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert call(client, "owner", "GET", f"/{mid}/versions").status_code == 404
    assert call(client, "admin", "GET", f"/{mid}/versions/1", headers={"X-CAD-Ticket": current}).status_code == 404
