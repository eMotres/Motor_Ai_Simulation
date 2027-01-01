"""The parametric models of a project behind the embedded editor: who may, drafts, the published mark (invented plate, no real model)."""
from __future__ import annotations

import json
import shutil
import time
import hashlib
import io
import zipfile

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from motor_ai_sim import auth, users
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
    monkeypatch.setattr(users, "get_user", lambda email: next(
        ({"email": address, "role": role} for address, role in ROLES.values() if address == email), None))
    monkeypatch.setenv("MOTRES_OBJECT_REGISTRY_ROOT", str(tmp_path / "registry"))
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
    app.include_router(CE.router)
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
    mid = r.json()["id"]
    # These pre-flag behavior regressions use a legacy record. Dedicated tests below
    # exercise the unmodified create response and persisted for_work default.
    record = c.models / mid / "model.json"
    row = json.loads(record.read_text())
    row.pop("for_work", None)
    record.write_text(json.dumps(row))
    return mid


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
    assert listed == {"models": [{"id": mid, "title": "Test plate", "version": 2, "published": 1, "projects": 1, "for_work": False,
                                  "right": {"editor": None, "since": None, "waiting": 0, "mine": False},
                                  "profile": {"unlock_expires_at": None}}], "can_edit": True, "can_publish": True}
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
    assert save(client, mid, 1, plate(9.0), tick=first).json()["detail"]["code"] == "another_window"
    seen = call(client, "reader", "GET", f"/{mid}/right").json()
    assert (seen["editor"], seen["waiting"], seen["version"]) == (ADMIN, 0, 1) and "ticket" not in seen
    saved = save(client, mid, 1, plate(7.0), tick=second)
    assert saved.status_code == 200 and saved.json()["right"]["editor"] is None
    late = save(client, mid, 1, plate(9.0), tick=second)
    assert late.status_code == 409 and late.json()["detail"]["code"] == "write_right"
    assert call(client, "staff", "GET", f"/{mid}/versions/2").status_code == 403
    text = call(client, "admin", "GET", f"/{mid}/versions/2").json()["text"]
    assert json.loads(text)["parameters"][0]["value"] == 7.0
    done = save(client, mid, 2, plate(9.0))
    assert done.status_code == 200 and (done.json()["number"], done.json()["author"], done.json()["based_on"]) == (3, ADMIN, 2)
    assert len(files(client)) == 3


def test_right_route_new_window_replaces_old_ticket_for_same_account(client):
    mid = new(client)
    first = call(client, "admin", "POST", f"/{mid}/right", json={}).json()
    second_response = call(client, "admin", "POST", f"/{mid}/right", json={})
    assert second_response.status_code == 200
    second = second_response.json()
    assert second["state"] == "editing" and second["place"] == 0 and second["ticket"] != first["ticket"]
    assert call(client, "admin", "GET", f"/{mid}/right").json()["waiting"] == 0
    stale = call(client, "admin", "POST", f"/{mid}/right", json={"ticket": first["ticket"]})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "another_window"
    assert save(client, mid, 1, plate(8), tick=first["ticket"]).json()["detail"]["code"] == "another_window"
    assert call(client, "admin", "POST", f"/{mid}/right/release", json={"ticket": first["ticket"]}).status_code == 200
    assert call(client, "admin", "POST", f"/{mid}/right", json={"ticket": second["ticket"]}).json()["state"] == "editing"
    assert save(client, mid, 1, plate(8), tick=second["ticket"]).status_code == 200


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
    assert client.post(two + "/right", headers=head, json={}).json()["state"] == "editing"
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
            ("POST", f"/{mid}/versions/1/packed", {}),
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


def test_only_who_may_edit_gets_the_source_and_a_given_turn_must_be_current(client, monkeypatch):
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
    assert call(client, "admin", "GET", f"/{mid}/versions/1").status_code == 200              # looking needs no turn (2026-12-29)
    assert save(client, mid, 1, plate(9.0), tick="t" * 43).status_code == 409                  # writing does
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
    assert [p for p in client.models.iterdir() if p.is_dir()] == []


def test_global_editor_lists_project_models_without_catalogue_fields(client):
    mid = new(client)
    rows = json.loads(CE.list_models({"email": ADMIN, "role": "admin"}).body)["models"]
    row = next(item for item in rows if item["id"] == mid)
    assert row["version"] == "v0001.sc" and row["format"] == "json"
    assert "die" not in row and "config" not in row


def test_global_editor_bridge_uses_filename_cas_and_respects_write_right(client):
    mid = new(client)
    url = f"/api/cad-editor/models/{mid}"
    head = {"Authorization": "Bearer admin"}
    assert client.get(url + "/history", headers=head).json()["versions"][0]["version"] == "v0001.sc"
    assert client.get(url + "/versions/v0001.sc", headers=head).json()["text"] == plate()
    assert client.get(url + "/versions/v0001.sc/file", headers=head).content == plate().encode()
    assert client.get(url + "/parameters", headers=head).status_code == 404
    held = ticket(client, mid)
    busy = client.put(url, headers=head, json={"based_on": "v0001.sc", "text": plate(7), "note": "second"})
    assert busy.status_code == 409 and ADMIN not in busy.text
    assert len(PC._versions(client.models / mid)) == 1
    W.release(mid, ADMIN, held)
    saved = client.put(url, headers=head, json={"based_on": "v0001.sc", "text": plate(7), "note": "second"})
    assert saved.status_code == 200 and saved.json() == {"version": "v0002.sc", "format": "json", "based_on": "v0001.sc"}
    assert client.put(url, headers=head, json={"based_on": 2, "text": plate(8)}).status_code == 409
    returned = client.post(url + "/return", headers=head, json={"version": "v0001.sc", "based_on": "v0002.sc"})
    assert returned.status_code == 200 and returned.json()["version"] == "v0003.sc"
    assert client.get(url + "/versions/v0003.sc", headers=head).json()["text"] == plate()
    assert audit(client).count("cad.save") == 1 and audit(client).count("cad.return") == 1


def test_adoption_converts_all_versions_and_blocks_old_writes(client):
    root = CE._models()
    source = root / "example"
    source.mkdir(parents=True)
    (source / "model.json").write_text(json.dumps({"id": "example", "title": "Example", "config": "example"}), encoding="utf-8")
    for number, content in ((1, plate()), (2, plate(7))):
        (source / f"v{number:04d}.sc").write_text(content, encoding="utf-8")
        (source / f"v{number:04d}.meta.json").write_text(json.dumps({"format": "json", "author": "example", "note": str(number)}), encoding="utf-8")
    originals = [(source / f"v{number:04d}.sc").read_bytes() for number in (1, 2)]
    response = call(client, "admin", "POST", "/adopt", json={"entry": "example"})
    assert response.status_code == 200, response.text
    mid = response.json()["id"]
    assert [(client.models / mid / f"v{number:04d}.sc").read_bytes() for number in (1, 2)] == originals
    assert [(source / f"v{number:04d}.sc").read_bytes() for number in (1, 2)] == originals
    assert json.loads((source / "model.json").read_text())["moved_to"] == mid
    assert "example" not in [row["id"] for row in json.loads(CE.list_models({"email": ADMIN, "role": "admin"}).body)["models"]]
    old = client.put("/api/cad-editor/models/example", headers={"Authorization": "Bearer admin"},
                     json={"based_on": "v0002.sc", "text": plate(8)})
    assert old.status_code == 409 and mid in old.text


def test_adoption_accepts_archive_extras_and_rejects_later_links_before_writes(client, monkeypatch):
    root = CE._models()
    source = root / "example_archive"
    source.mkdir(parents=True)
    (source / "model.json").write_text(json.dumps({"id": "example_archive", "title": "Example", "config": "example"}), encoding="utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("document.json", plate())
        archive.writestr("thumbnail.png", b"synthetic" * 1024)
    (source / "v0001.sc").write_bytes(buffer.getvalue())
    (source / "v0002.sc").write_text(plate(7, links=[{"path": "missing.sc"}]), encoding="utf-8")
    (source / "v0002.meta.json").write_text(json.dumps({"format": "json"}), encoding="utf-8")
    refused = call(client, "admin", "POST", "/adopt", json={"entry": "example_archive"})
    assert refused.status_code == 422 and (not client.models.exists() or [p for p in client.models.iterdir() if p.is_dir()] == [])
    assert "moved_to" not in json.loads((source / "model.json").read_text())
    (source / "v0002.sc").write_text(plate(7), encoding="utf-8")
    monkeypatch.setattr(CE, "MAX_DESIGN", 4096)  # archive exceeds this; document.json does not
    accepted = call(client, "admin", "POST", "/adopt", json={"entry": "example_archive"})
    assert accepted.status_code == 200, accepted.text
    target = client.models / accepted.json()["id"]
    assert (target / "v0001.sc").read_text(encoding="utf-8") == plate()
    assert (source / "v0001.sc").read_bytes() == buffer.getvalue()


def test_adoption_preserves_history_metadata_and_is_idempotent(client):
    source = CE._models() / "example_history"
    source.mkdir(parents=True)
    (source / "model.json").write_text(json.dumps({"id": "example_history", "title": "Example", "config": "example"}), encoding="utf-8")
    for number, content in ((1, plate()), (2, plate(7)), (3, plate(8))):
        (source / f"v{number:04d}.sc").write_text(content, encoding="utf-8")
        if number > 1:
            (source / f"v{number:04d}.meta.json").write_text(json.dumps({"format": "json", "author": f"author{number}",
                "note": f"note{number}", "at": f"2026-01-0{number}T00:00:00Z", "based_on": f"v{number-1:04d}.sc"}), encoding="utf-8")
    response = call(client, "admin", "POST", "/adopt", json={"entry": "example_history"})
    assert response.status_code == 200, response.text
    target = client.models / response.json()["id"]
    for number in (1, 2, 3):
        content = (target / f"v{number:04d}.sc").read_bytes()
        meta = CE._meta(target / f"v{number:04d}.sc")
        assert content == (source / f"v{number:04d}.sc").read_bytes()
        assert meta["sha256"] == hashlib.sha256(content).hexdigest() and meta["format"] == "json"
        assert meta["based_on"] == (f"v{number-1:04d}.sc" if number > 1 else None)
        if number > 1:
            assert (meta["author"], meta["note"], meta["at"]) == (f"author{number}", f"note{number}", f"2026-01-0{number}T00:00:00Z")
    assert call(client, "admin", "POST", "/adopt", json={"entry": "example_history"}).json()["id"] == response.json()["id"]
    assert len([p for p in client.models.iterdir() if p.is_dir()]) == 1
    with pytest.raises(HTTPException) as save_error:
        CE._save_locked(source, "v0003.sc", CE._check_design(plate(9)), "admin", "note")
    assert save_error.value.status_code == 409 and response.json()["id"] in str(save_error.value.detail)
    with pytest.raises(HTTPException) as return_error:
        CE._return_locked(source, "v0001.sc", "v0003.sc", "admin")
    assert return_error.value.status_code == 409 and response.json()["id"] in str(return_error.value.detail)


def test_adoption_failure_restores_exact_original_record_and_hides_destination(client, monkeypatch):
    source = CE._models() / "example_rollback"
    source.mkdir(parents=True)
    record = b'{"id":"example_rollback", "title":"Example", "config":"example"}\n'
    (source / "model.json").write_bytes(record)
    (source / "v0001.sc").write_text(plate(), encoding="utf-8")
    original_write = PC.json_store.atomic_write_json

    def fail_destination(path, data):
        if path.parent.parent == PC._root() and path.name == "model.json":
            raise OSError("synthetic storage failure")
        return original_write(path, data)

    monkeypatch.setattr(PC.json_store, "atomic_write_json", fail_destination)
    with pytest.raises(OSError):
        call(client, "admin", "POST", "/adopt", json={"entry": "example_rollback"})
    assert (source / "model.json").read_bytes() == record
    assert [p for p in client.models.iterdir() if p.is_dir()] == []


def test_bridge_save_preserves_current_pins_return_restores_historical_pins_and_audits_each_project(client):
    mid = new(client)
    child = new(client, title="Example child")
    p = client.models / mid
    first = p / "v0001.sc"
    meta = CE._meta(first)
    pins = [{"project_id": "proj1", "model_id": child, "version": 1,
             "place": {"position_mm": [1.0, 2.0, 3.0], "rotation_deg": [0.0, 0.0, 0.0]}}]
    meta["parts"] = pins
    meta["assembly_sha256"] = PC._assembly.parts_digest(meta["sha256"], pins)
    first.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert call(client, "admin", "POST", f"/{mid}/projects", json={"project_id": "proj2"}).status_code == 200
    assert call(client, "admin", "POST", f"/{mid}/publish", json={"version": 1}).status_code == 200
    url = f"/api/cad-editor/models/{mid}"
    head = {"Authorization": "Bearer admin"}
    saved = client.put(url, headers=head, json={"based_on": "v0001.sc", "text": plate(7), "note": "second"})
    assert saved.status_code == 200, saved.text
    second = p / "v0002.sc"
    second_meta = CE._meta(second)
    assert second_meta["parts"] == pins
    assert second_meta["assembly_sha256"] == PC._assembly.parts_digest(second_meta["sha256"], pins)
    assert second_meta["based_on"] == "v0001.sc" and second_meta["note"] == "second"
    # A later version has no assembly pins; returning to v1 must restore v1's pins.
    second_meta.pop("parts")
    second_meta.pop("assembly_sha256")
    second.with_suffix(".meta.json").write_text(json.dumps(second_meta), encoding="utf-8")
    assert client.put(url, headers=head, json={"based_on": "v0002.sc", "text": plate(8), "note": "third"}).status_code == 200
    assert "parts" not in CE._meta(p / "v0003.sc")
    returned = client.post(url + "/return", headers=head, json={"version": "v0001.sc", "based_on": "v0003.sc"})
    assert returned.status_code == 200, returned.text
    fourth_meta = CE._meta(p / "v0004.sc")
    assert fourth_meta["parts"] == pins
    assert fourth_meta["assembly_sha256"] == PC._assembly.parts_digest(fourth_meta["sha256"], pins)
    assert json.loads((p / "model.json").read_text())["published"] == 1
    for pid in ("proj1", "proj2"):
        log_path = client.root.parent / pid / "audit.jsonl"
        actions = [json.loads(line)["action"] for line in log_path.read_text(encoding="utf-8").splitlines()]
        assert actions.count("cad.save") == 2 and actions.count("cad.return") == 1


def test_bridge_busy_waiter_and_failed_writes_do_not_leave_an_automatic_claim(client, monkeypatch):
    mid = new(client)
    url = f"/api/cad-editor/models/{mid}"
    head = {"Authorization": "Bearer admin"}
    clock = {"now": 1000.0}
    monkeypatch.setattr(W, "_now", lambda: clock["now"])
    holder = W.take(mid, ADMIN)
    clock["now"] += 50
    waiter = W.take(mid, STAFF)
    clock["now"] += 50   # head expired, waiter still live
    for method, payload in (("put", {"based_on": "v0001.sc", "text": plate(7)}),
                            ("post", {"version": "v0001.sc", "based_on": "v0001.sc"})):
        suffix = "" if method == "put" else "/return"
        result = getattr(client, method)(url + suffix, headers=head, json=payload)
        assert result.status_code == 409 and ADMIN not in result.text and STAFF not in result.text
    assert len(PC._versions(client.models / mid)) == 1
    W.release(mid, STAFF, waiter["ticket"])
    bad = client.put(url, headers=head, json={"based_on": "v0000.sc", "text": plate(7)})
    assert bad.status_code == 409 and W.status(mid)["editor"] is None
    bad_return = client.post(url + "/return", headers=head, json={"version": "", "based_on": "v0001.sc"})
    assert bad_return.status_code == 404 and W.status(mid)["editor"] is None
    assert len(PC._versions(client.models / mid)) == 1


def test_bridge_storage_failure_releases_automatic_right(client, monkeypatch):
    mid = new(client)
    p = client.models / mid
    original = CE._atomic

    def fail_version(path, data):
        if path.parent == p and path.name == "v0002.sc":
            raise OSError("synthetic storage failure")
        return original(path, data)

    monkeypatch.setattr(CE, "_atomic", fail_version)
    with pytest.raises(OSError):
        client.put(f"/api/cad-editor/models/{mid}", headers={"Authorization": "Bearer admin"},
                   json={"based_on": "v0001.sc", "text": plate(7)})
    assert W.status(mid)["editor"] is None and len(PC._versions(p)) == 1


@pytest.mark.parametrize("kind", ["missing", "duplicate", "oversized", "bad_name"])
def test_adoption_rejects_bad_archive_before_publishing(client, monkeypatch, kind):
    source = CE._models() / "bad_archive"
    source.mkdir(parents=True)
    record = {"id": "bad_archive", "title": "Example", "config": "example"}
    (source / "model.json").write_text(json.dumps(record), encoding="utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        if kind == "missing":
            archive.writestr("other.json", plate())
        elif kind == "duplicate":
            archive.writestr("document.json", plate())
            archive.writestr("document.json", plate(7))
        elif kind == "bad_name":
            archive.writestr("document.json", plate())
            archive.writestr("../other.json", "{}")
        else:
            archive.writestr("document.json", plate() + " " * 5000)
            monkeypatch.setattr(CE, "MAX_DESIGN", 4096)
    (source / "v0001.sc").write_bytes(buffer.getvalue())
    response = call(client, "admin", "POST", "/adopt", json={"entry": "bad_archive"})
    assert response.status_code in (400, 413, 422)
    assert json.loads((source / "model.json").read_text()) == record
    assert not client.models.exists() or [p for p in client.models.iterdir() if p.is_dir()] == []


@pytest.mark.parametrize("linked", ["source", "meta"])
def test_adoption_rejects_symlinked_history_before_publishing(client, linked):
    source = CE._models() / "linked_history"
    source.mkdir(parents=True)
    record = {"id": "linked_history", "title": "Example", "config": "example"}
    (source / "model.json").write_text(json.dumps(record), encoding="utf-8")
    target = source / "safe.json"
    target.write_text(plate(), encoding="utf-8")
    path = source / ("v0001.sc" if linked == "source" else "v0001.meta.json")
    if linked == "meta":
        (source / "v0001.sc").write_text(plate(), encoding="utf-8")
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    response = call(client, "admin", "POST", "/adopt", json={"entry": "linked_history"})
    assert response.status_code in (404, 422)
    assert json.loads((source / "model.json").read_text()) == record
    assert not client.models.exists() or [p for p in client.models.iterdir() if p.is_dir()] == []


def test_bridge_return_revalidates_hash_valid_historical_links(client):
    mid = new(client)
    url = f"/api/cad-editor/models/{mid}"
    head = {"Authorization": "Bearer admin"}
    assert client.put(url, headers=head, json={"based_on": "v0001.sc", "text": plate(7)}).status_code == 200
    p = client.models / mid
    old = p / "v0001.sc"
    linked_text = plate(6, links=[{"path": "missing.sc"}])
    old.write_text(linked_text, encoding="utf-8")
    meta = CE._meta(old)
    meta["sha256"] = hashlib.sha256(linked_text.encode()).hexdigest()
    old.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
    response = client.post(url + "/return", headers=head,
                           json={"version": "v0001.sc", "based_on": "v0002.sc"})
    assert response.status_code == 422
    assert len(PC._versions(p)) == 2 and W.status(mid)["editor"] is None


def test_source_aliases_and_current_turn_are_denied(client):
    mid = new(client)
    aliases = (f"/{mid}/versions/1", f"/{mid}/versions/1/", f"/{mid}/versions/1?download=1")
    for who in (None, "owner", "customer", "staff", "reader", "factory", "outsider"):
        for path in aliases:
            assert call(client, who, "GET", path).status_code != 200
    first, current = ticket(client, mid), ticket(client, mid)
    assert call(client, "admin", "GET", aliases[0], headers={"X-CAD-Ticket": first}).status_code == 403
    assert call(client, "admin", "GET", aliases[0], headers={"X-CAD-Ticket": current}).status_code == 200
    assert call(client, "admin", "POST", f"/{mid}/right/release", json={"ticket": first}).status_code == 200
    assert call(client, "admin", "GET", aliases[0], headers={"X-CAD-Ticket": current}).status_code == 200


def test_the_packed_copy_has_the_same_rights_as_the_source_and_is_traced(client):
    mid = new(client)
    path, headers = f"/{mid}/versions/1/packed", {"X-CAD-Ticket": ticket(client, mid)}
    assert call(client, "admin", "POST", path, json={}, headers=headers).status_code == 404            # none yet: the page opens the text
    source, body = next(client.models.glob("*/v0001.sc")), b"PK synthetic"
    built = client.models.parent / "project_files" / mid / "v0001"
    built.mkdir(parents=True)
    (built / "open.sc").write_bytes(body)
    record = {"state": "done", "name": "../Мотор 80/12 v3", "model_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "program": "0.78.0",
              "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)}
    (built / "open.json").write_text(json.dumps(record))
    before = audit(client)
    assert call(client, "admin", "POST", path, json={}, headers={"X-CAD-Ticket": "t" * 43}).status_code == 403
    for who in ("staff", "reader", "owner", "customer"):
        assert call(client, who, "POST", path, json={}, headers=headers).status_code == 403
    for who in ("factory", "outsider"):
        assert call(client, who, "POST", path, json={}, headers=headers).status_code == 404
    assert audit(client) == before
    got = call(client, "admin", "POST", path, json={}, headers=headers)
    assert got.status_code == 200 and got.json()["number"] == 1 and got.json()["path"].endswith("/80_12_v3.sc")
    assert got.json()["name"] == "../Мотор 80/12 v3"                                                    # the page puts it back at the next save
    delivered = client.get(got.json()["path"]).content
    assert delivered == body
    assert got.json()["packed_sha256"] == hashlib.sha256(delivered).hexdigest()
    assert got.json()["packed_size"] == len(delivered)
    assert got.json()["packed_sha256"] != got.json()["sha256"]
    (built / "open.json").write_text(json.dumps({**record, "model_sha256": "0" * 64}))
    assert call(client, "admin", "POST", path, json={}, headers=headers).status_code == 404
    source.write_text(plate(9.0))                                                                      # a damaged version is never opened
    assert call(client, "admin", "POST", path, json={}, headers=headers).status_code == 500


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


@pytest.mark.parametrize("who", ["admin", "staff", "reader", "owner", "customer", "factory", "outsider", None])
def test_safe_build_status_and_glb_follow_project_access_without_source(client, who):
    mid = new(client)
    built = client.models.parent / "project_files" / mid / "v0001"
    built.mkdir(parents=True)
    view = built / "view.glb"
    view.write_bytes(b"glTF synthetic")
    source = next(client.models.glob(f"{mid}/v0001.sc"))
    manifest = {"model_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "files": {"view.glb": {"sha256": hashlib.sha256(view.read_bytes()).hexdigest(),
                                        "bytes": view.stat().st_size}}}
    (built / "manifest.json").write_text(json.dumps(manifest))
    (built / "state.json").write_text(json.dumps({"state": "done", "message": "private diagnostic path"}))
    allowed = who in {"admin", "staff", "reader", "owner", "customer"}
    files_response = call(client, who, "GET", f"/{mid}/versions/1/files")
    glb_response = call(client, who, "GET", f"/{mid}/versions/1/view.glb")
    denied = (404, 401) if who is None else (404,)
    if allowed:
        assert files_response.status_code == 200
        assert glb_response.status_code == 200
    else:
        assert files_response.status_code in denied
        assert glb_response.status_code in denied
    if allowed:
        assert files_response.json()["state"] == "done" and glb_response.content == b"glTF synthetic"
    assert "hole_d" not in files_response.text and "hole_d" not in glb_response.text
    assert "private diagnostic path" not in files_response.text


def test_source_parameter_path_is_not_a_safe_artifact(client):
    mid = new(client)
    built = client.models.parent / "project_files" / mid / "v0001"
    built.mkdir(parents=True)
    for name in ("model.sc", "manifest.json", "model.step"):
        (built / name).write_text(plate(), encoding="utf-8")
    for who in ("admin", "staff", "reader", "owner", "customer"):
        for suffix in ("/model.sc", "/manifest.json", "/model.step"):
            response = call(client, who, "GET", f"/{mid}/versions/1{suffix}")
            assert response.status_code == 404
            assert "hole_d" not in response.text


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


def test_a_motor_with_two_lengths_shows_its_main_one_and_gives_both(client, monkeypatch):
    from motor_ai_sim.cad import solidcraft_queue as Q
    sizes = {"L12": {"motor_length": "12 mm"}, "L20": {"motor_length": "20 mm"}}
    mid = new(client)
    p = client.models.parent / "project_models" / mid / "model.json"
    row = json.loads(p.read_text())
    p.write_text(json.dumps({**row, "die": "D", "config": "L12", "configs": sizes}))
    out = client.models.parent / "project_files"
    source = p.with_name("v0001.sc").read_bytes()
    assert call(client, "owner", "GET", f"/{mid}/versions/1/files").json()["state"] == "waiting"
    for name, values in sizes.items():
        d = Q.folder(out, mid, "v0001.sc", name)
        d.mkdir(parents=True)
        view = ("glTF " + name).encode()
        (d / "view.glb").write_bytes(view)
        (d / "manifest.json").write_text(json.dumps({"model_sha256": hashlib.sha256(source).hexdigest(), "bodies": 3, "built_at": "now", "files": {
            "view.glb": {"sha256": hashlib.sha256(view).hexdigest(), "bytes": len(view)}, "model.step": {"sha256": "0", "bytes": 1}}}))
        (d / "state.json").write_text(json.dumps({"state": "done", "parameters": values}))
    assert call(client, "owner", "GET", f"/{mid}/versions/1/files").json()["state"] == "done"
    assert call(client, "owner", "GET", f"/{mid}/versions/1/view.glb").content == b"glTF L12"
    listed = [m for m in json.loads(CE.list_models({"email": ADMIN, "role": "admin"}).body)["models"] if m["id"] == mid][0]
    assert (listed["die"], listed["config"], listed["configs"]) == ("D", "L12", sizes)
    assert CE._made(mid, "v0001.sc", "L20")[1]["state"] == "done" and CE._made(mid, "v0001.sc", "")[0]["config"] == "L12"
    p.write_text(json.dumps({**row, "configs": {"L12": {}}}))                  # written wrongly: no files, no crash
    assert call(client, "owner", "GET", f"/{mid}/versions/1/files").json()["state"] == "failed"


@pytest.mark.parametrize("outside_role", ["owner", "customer"])
def test_new_page_model_starts_for_work_with_outside_member(client, outside_role):
    store.mutate_project("proj1", lambda p: p.update(members=[{"email": OWNER, "role": outside_role}]))
    response = call(client, "admin", "POST", json={"title": "Work plate", "text": plate(), "note": "first"})
    assert response.status_code == 200 and response.json()["for_work"] is True
    mid = response.json()["id"]
    assert json.loads((client.models / mid / "model.json").read_text())["for_work"] is True
    assert call(client, "owner", "GET").json()["models"] == []
    assert call(client, "owner", "GET", f"/{mid}/versions").status_code == 404


def test_staff_only_project_new_model_keeps_customer_visibility_default(client):
    store.mutate_project("proj1", lambda p: p.update(members=[{"email": STAFF, "role": "owner"}]))
    response = call(client, "admin", "POST", json={"title": "Plate", "text": plate()})
    assert response.status_code == 200 and response.json()["for_work"] is False


@pytest.mark.parametrize("who,allowed", [("admin", True), ("staff", True), ("reader", True),
                                          ("owner", False), ("customer", False), ("factory", False), ("outsider", False)])
def test_work_model_every_project_route_hides_denied_model(client, who, allowed):
    mid = call(client, "admin", "POST", json={"title": "Work plate", "text": plate()}).json()["id"]
    listing = call(client, who, "GET")
    if allowed:
        assert listing.json()["models"][0]["id"] == mid
        assert call(client, who, "GET", f"/{mid}/versions").status_code == 200
        assert call(client, who, "GET", f"/{mid}/right").status_code == 200
        assert call(client, who, "GET", f"/{mid}/versions/1/files").status_code == 200
        assert call(client, who, "GET", f"/{mid}/versions/1").status_code == (200 if who == "admin" else 403)
        return
    assert mid not in listing.text
    routes = [(method, suffix, body) for method, suffix, body in every_call(mid) if suffix]
    routes += [("GET", f"/{mid}/versions/1/{suffix}", None) for suffix in ("files", "view.glb", "assembly")]
    routes += [("POST", f"/{mid}/versions/1/whole", {}), ("PATCH", f"/{mid}", {"for_work": False}),
               ("PUT", f"/{mid}/parts", {"parts": []})]
    for method, suffix, body in routes:
        response = call(client, who, method, suffix, json=body)
        assert response.status_code == 404, (who, suffix, response.text)
        assert "hole_d" not in response.text and "Work plate" not in response.text


def test_project_engineer_identity_and_revocation_do_not_widen_edit(client, monkeypatch):
    monkeypatch.setitem(ROLES, "member", ("member@example.test", "user"))
    store.mutate_project("proj1", lambda p: p["members"].append({"email": "member@example.test", "role": "engineer"}))
    mid = call(client, "admin", "POST", json={"title": "Work plate", "text": plate()}).json()["id"]
    assert call(client, "member", "GET", f"/{mid}/versions").status_code == 200
    assert call(client, "member", "GET", f"/{mid}/versions/1").status_code == 403
    assert call(client, "member", "POST", f"/{mid}/right", json={}).status_code == 403
    store.mutate_project("proj1", lambda p: p.update(members=[{**m, "role": "customer"} if m["email"] == "member@example.test" else m for m in p["members"]]))
    assert call(client, "member", "GET", f"/{mid}/versions").status_code == 404
    store.mutate_project("proj1", lambda p: p.update(members=[{**m, "role": "engineer"} if m["email"] == "member@example.test" else m for m in p["members"]]))
    monkeypatch.setattr(users, "get_user", lambda email: {"email": email, "role": "oem"})
    assert call(client, "member", "GET", f"/{mid}/versions").status_code == 404


def test_visibility_toggle_is_admin_only_strict_and_immediate(client):
    mid = call(client, "admin", "POST", json={"title": "Work plate", "text": plate()}).json()["id"]
    assert call(client, "staff", "PATCH", f"/{mid}", json={"for_work": False}).status_code == 403
    for body in ({}, {"for_work": "false"}, {"for_work": 0}, {"for_work": False, "title": "Other"}):
        assert call(client, "admin", "PATCH", f"/{mid}", json=body).status_code == 422
    assert call(client, "admin", "PATCH", f"/{mid}", json={"for_work": False}).json()["for_work"] is False
    assert call(client, "customer", "GET", f"/{mid}/versions").status_code == 200
    assert call(client, "customer", "PATCH", f"/{mid}", json={"for_work": True}).status_code == 403
    assert call(client, "admin", "PATCH", f"/{mid}", json={"for_work": True}).json()["for_work"] is True
    assert call(client, "customer", "GET", f"/{mid}/versions").status_code == 404


def test_rename_updates_shared_views_without_changing_versions(client, monkeypatch):
    mid = new(client)
    assert call(client, "admin", "POST", f"/{mid}/projects", json={"project_id": "proj2"}).status_code == 200
    assert call(client, "admin", "POST", f"/{mid}/publish", json={"version": 1}).status_code == 200
    assert save(client, mid, 1, plate(8), note="second").status_code == 200
    folder = client.models / mid
    before = {p.name: p.read_bytes() for p in folder.iterdir() if p.name != "model.json" and p.is_file()}
    original = json.loads((folder / "model.json").read_text())
    writes = []
    edit = PC._edit_record
    monkeypatch.setattr(PC, "_edit_record", lambda *args: (writes.append(True), edit(*args))[1])

    renamed = call(client, "admin", "PATCH", f"/{mid}", json={"title": "  Revised plate  "})
    assert renamed.status_code == 200 and renamed.json()["title"] == "Revised plate"
    after = json.loads((folder / "model.json").read_text())
    assert {k: v for k, v in after.items() if k != "title"} == {k: v for k, v in original.items() if k != "title"}
    assert {p.name: p.read_bytes() for p in folder.iterdir() if p.name != "model.json" and p.is_file()} == before
    for pid in ("proj1", "proj2"):
        path = f"/api/projects/{pid}/cad/models"
        headers = {"Authorization": "Bearer admin"}
        assert client.get(path, headers=headers).json()["models"][0]["title"] == "Revised plate"
        history = client.get(path + f"/{mid}/versions", headers=headers).json()["versions"]
        assert [v["number"] for v in history] == [2, 1]
        opened = client.get(path + f"/{mid}/versions/2", headers=headers)
        assert opened.json()["title"] == "Revised plate" and opened.json()["text"] == plate(8)
    assert audit(client).count("cad.rename") == 1
    for pid in ("proj1", "proj2"):                            # every project that shows the model has the line
        record = json.loads((client.root.parent / pid / "audit.jsonl").read_text().splitlines()[-1])
        assert record["action"] == "cad.rename"
        assert record["details"] == {"old_title": "Test plate", "new_title": "Revised plate"}
    assert "Revised plate v2" in client.downloads.read_text()
    bridge = f"/api/cad-editor/models/{mid}"
    headers = {"Authorization": "Bearer admin"}
    assert next(m for m in client.get("/api/cad-editor/models", headers=headers).json()["models"]
                if m["id"] == mid)["title"] == "Revised plate"
    assert [v["version"] for v in client.get(bridge + "/history", headers=headers).json()["versions"]] == ["v0002.sc", "v0001.sc"]
    assert client.get(bridge + "/versions/v0002.sc/file", headers=headers).content == plate(8).encode()
    assert call(client, "admin", "PATCH", f"/{mid}", json={"title": "Revised plate"}).status_code == 200
    assert writes == [True] and audit(client).count("cad.rename") == 1


def test_rename_permissions_and_exact_body_leave_record_untouched(client):
    mid = new(client)
    record = client.models / mid / "model.json"
    before = record.read_bytes()
    for who, status in (("staff", 403), ("reader", 403), ("outsider", 404)):
        assert call(client, who, "PATCH", f"/{mid}", json={"title": "Other"}).status_code == status
    for body in ({"title": "Other"}, {"for_work": False, "title": "Other"}):
        assert call(client, "outsider", "PATCH", f"/{mid}", json=body).status_code == 404
    for body in ({}, {"title": "Other", "for_work": False}, {"title": "Other", "extra": 1},
                 {"title": ""}, {"title": " "}, {"title": 1}, {"title": "x" * (PC._TITLE_MAX + 1)},
                 {"title": "bad\nname"}, {"title": "bad\u0085name"}):
        assert call(client, "admin", "PATCH", f"/{mid}", json=body).status_code == 422, body
        assert record.read_bytes() == before
    assert audit(client) == ["cad.create"]


def test_editor_role_switch_allows_rename_but_not_visibility(client, monkeypatch):
    mid = new(client)
    monkeypatch.setattr(PC, "EDITOR_ROLES", frozenset({"admin", "engineer"}))
    assert call(client, "staff", "PATCH", f"/{mid}", json={"title": "Engineer revision"}).status_code == 200
    assert call(client, "staff", "PATCH", f"/{mid}", json={"for_work": True}).status_code == 403
    assert call(client, "admin", "GET").json()["models"][0]["title"] == "Engineer revision"


def test_page_creation_and_link_share_the_model_cap(client, monkeypatch):
    monkeypatch.setattr(PC, "MAX_MODELS", 1)
    first = call(client, "admin", "POST", json={"title": "One", "text": plate()})
    assert first.status_code == 200
    assert call(client, "admin", "POST", json={"title": "Two", "text": plate()}).status_code == 409
    other = client.post("/api/projects/proj2/cad/models", headers={"Authorization": "Bearer admin"},
                        json={"title": "Other", "text": plate()}).json()["id"]
    assert client.post(f"/api/projects/proj2/cad/models/{other}/projects", headers={"Authorization": "Bearer admin"},
                       json={"project_id": "proj1"}).status_code == 409
    assert len(PC._all()) == 2


def test_packed_ticket_rechecks_disabled_issuer(client, monkeypatch):
    mid = new(client)
    source = client.models / mid / "v0001.sc"
    built = client.models.parent / "project_files" / mid / "v0001"
    built.mkdir(parents=True)
    data = b"PK synthetic packed"
    (built / "open.sc").write_bytes(data)
    (built / "open.json").write_text(json.dumps({"state": "done", "name": "plate", "model_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                                                "program": CE.PINNED_VERSION, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}))
    response = call(client, "admin", "POST", f"/{mid}/versions/1/packed")
    assert response.status_code == 200
    address = response.json()["path"]
    delivered = client.get(address).content
    assert delivered == data
    assert response.json()["packed_sha256"] == hashlib.sha256(delivered).hexdigest()
    assert response.json()["packed_size"] == len(delivered)
    monkeypatch.setattr(users, "get_user", lambda email: {"email": email, "role": "admin", "disabled": True})
    assert client.get(address).status_code == 404



def test_a_missing_packed_copy_says_whether_it_can_still_come(client):
    mid = new(client)
    ask = lambda n: call(client, "admin", "POST", f"/{mid}/versions/{n}/packed")
    built = client.models.parent / "project_files" / mid / "v0001"
    code = lambda n=1: (ask(n).status_code, ask(n).json()["detail"]["code"])
    assert code() == (404, "packed_building")                          # the newest one: the worker makes it
    built.mkdir(parents=True)
    state = lambda **rec: (built / "open.json").write_text(json.dumps(rec))
    state(state="building", at=time.time())
    assert code() == (404, "packed_building")
    state(state="building", at=time.time() - 3600)                       # the worker died over it
    assert code() == (404, "packed_failed")
    state(state="failed", message="refused")
    assert code() == (404, "packed_failed")
    state(state="done", model_sha256="0" * 64)                          # made of something else, and nobody makes it again
    assert code() == (404, "packed_failed")
    (built / "open.json").unlink()
    shutil.copy(client.models / mid / "v0001.sc", client.models / mid / "v0002.sc")
    assert code() == (404, "packed_failed")                            # overtaken: copies are made of the newest version alone


def test_hidden_and_missing_model_are_indistinguishable(client):
    mid = call(client, "admin", "POST", json={"title": "Work plate", "text": plate()}).json()["id"]
    for method, suffix, body in (("GET", "/versions", None), ("GET", "/versions/1", None),
                                 ("GET", "/versions/1/files", None), ("GET", "/right", None),
                                 ("PATCH", "", {"for_work": False}), ("POST", "/versions/1/packed", {}),
                                 ("POST", "/versions/1/whole", {}), ("GET", "/versions/1/assembly", None)):
        hidden = call(client, "owner", method, f"/{mid}{suffix}", json=body)
        missing = call(client, "owner", method, f"/prj-missing{suffix}", json=body)
        assert hidden.status_code == missing.status_code == 404
        assert hidden.json() == missing.json()
