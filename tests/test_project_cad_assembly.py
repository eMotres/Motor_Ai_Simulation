"""Public synthetic coverage for project CAD assembly pins."""
from __future__ import annotations

import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, users
from motor_ai_sim.development import cad_write_right as W
from motor_ai_sim.development import access, project_cad as PC, store
from motor_ai_sim.development import project_cad_assembly as PA
from motor_ai_sim.routes import cad_editor as CE

ADMIN, STAFF = "admin@example.test", "engineer@example.test"
OWNER, CUSTOMER = "owner@example.test", "customer@example.test"
FACTORY, AGENT, OUTSIDER = "factory@example.test", "agent@example.test", "outsider@example.test"
ROLES = {"admin": (ADMIN, "admin"), "staff": (STAFF, "engineer"),
         "owner": (OWNER, "user"), "customer": (CUSTOMER, "user"), "factory": (FACTORY, "oem"),
         "agent": (AGENT, "user"), "outsider": (OUTSIDER, "user")}


def plate(hole=6.0, **more):
    return json.dumps({"parameters": [{"name": "hole_d", "value": hole}],
                       "features": [{"type": "plate"}, {"type": "hole", "d": "hole_d"}], **more})


@pytest.fixture
def assembly_client(tmp_path, monkeypatch):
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
    monkeypatch.setattr(access, "_staff_account", lambda email: email in (ADMIN, STAFF))
    monkeypatch.setattr(auth, "solve_exempt_account", lambda email: email == AGENT)
    for pid, members in (("proj1", [{"email": OWNER, "role": "owner"}, {"email": CUSTOMER, "role": "customer"},
                                      {"email": AGENT, "role": "customer"}, {"email": STAFF, "role": "engineer"}]),
                         ("proj2", [{"email": CUSTOMER, "role": "customer"}])):
        store.create_project({"id": pid, "title": "Project " + pid, "customer_org": "Org", "status": "design",
                              "created_at": "t", "updated_at": "t", "owner_engineer": OWNER, "linked_motors": [],
                              "notes": "", "pending_invites": [],
                              "members": members})
    app = FastAPI()
    app.include_router(PC.router)
    assert sum(route.path.endswith("/versions/{number}/assembly") for route in app.routes) == 1
    assert sum(route.path.endswith("/models/{model_id}/parts") for route in app.routes) == 1
    client = TestClient(app)
    client.models = tmp_path / "shared/cad_editor/project_models"
    return client


def call(client, who, method, path, **kw):
    headers = {"Authorization": "Bearer " + who} if who else {}
    headers.update(kw.pop("headers", {}))
    return client.request(method, "/api/projects/proj1/cad/models" + path, headers=headers, **kw)


def new(client, project="proj1", title="Synthetic plate"):
    headers = {"Authorization": "Bearer admin"}
    response = client.post(f"/api/projects/{project}/cad/models", headers=headers,
                           json={"title": title, "text": plate(), "note": "first"})
    assert response.status_code == 200, response.text
    mid = response.json()["id"]
    # Preserve the pre-flag assembly fixtures, including legacy partial scenes.
    record = client.models / mid / "model.json"
    row = json.loads(record.read_text())
    row.pop("for_work", None)
    record.write_text(json.dumps(row))
    return mid


def ticket(client, mid):
    response = call(client, "admin", "POST", f"/{mid}/right", json={})
    assert response.status_code == 200, response.text
    return response.json()["ticket"]


def save(client, mid, based_on, text):
    return call(client, "admin", "PUT", f"/{mid}", json={"ticket": ticket(client, mid), "based_on": based_on, "text": text})


def pin(project_id, model_id, version=1, x=0, y=0, z=0, rx=0, ry=0, rz=0):
    return {"project_id": project_id, "model_id": model_id, "version": version,
            "place": {"position_mm": [x, y, z], "rotation_deg": [rx, ry, rz]}}


def assembly(client, mid, version=1, who="owner"):
    headers = {"Authorization": "Bearer " + who} if who else {}
    return client.get(f"/api/projects/proj1/cad/models/{mid}/versions/{version}/assembly", headers=headers)


def test_pins_are_immutable_and_report_newer_version_and_place(assembly_client):
    parent, child = new(assembly_client), new(assembly_client)
    response = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(assembly_client, parent), "based_on": 1,
                          "parts": [pin("proj1", child, x=4, y=-2, z=7, rx=10, ry=-20, rz=30)], "note": "pin"})
    assert response.status_code == 200, response.text
    saved_child = save(assembly_client, child, 1, plate(8))
    assert saved_child.status_code == 200
    result = assembly(assembly_client, parent, version=2).json()
    assert result["parts"][0]["version"] == 1
    assert result["parts"][0]["newer_version"] == 2
    assert result["parts"][0]["place"]["position_mm"] == [4.0, -2.0, 7.0]
    assert result["parts"][0]["place"]["rotation_deg"] == [10.0, -20.0, 30.0]


def test_normal_source_save_carries_pins_and_child_bytes_are_not_copied(assembly_client):
    parent, child = new(assembly_client), new(assembly_client)
    child_source = next(assembly_client.models.glob(f"{child}/v0001.sc"), None)
    if child_source is None:
        child_source = assembly_client.models / child / "v0001.sc"
    before = child_source.read_bytes()
    response = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(assembly_client, parent), "based_on": 1, "parts": [pin("proj1", child)],
                          "note": "pin"})
    assert response.status_code == 200, response.text
    assert save(assembly_client, parent, 2, plate(9)).status_code == 200
    meta = json.loads((assembly_client.models / parent / "v0003.meta.json").read_text())
    assert meta["parts"][0]["model_id"] == child
    previous_meta = json.loads((assembly_client.models / parent / "v0002.meta.json").read_text())
    assert meta["assembly_sha256"] == PA.parts_digest(meta["sha256"], meta["parts"])
    assert meta["assembly_sha256"] != previous_meta["assembly_sha256"]
    assert child_source.read_bytes() == before
    assert hashlib.sha256(child_source.read_bytes()).hexdigest() == json.loads(
        (assembly_client.models / child / "v0001.meta.json").read_text())["sha256"]


def test_restricted_nested_child_is_omitted_with_restricted_flag(assembly_client):
    parent, middle = new(assembly_client), new(assembly_client)
    hidden = new(assembly_client, project="proj2")
    response = call(assembly_client, "admin", "PUT", f"/{middle}/parts",
                    json={"ticket": ticket(assembly_client, middle), "based_on": 1,
                          "parts": [pin("proj2", hidden)]})
    assert response.status_code == 200, response.text
    response = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(assembly_client, parent), "based_on": 1, "parts": [pin("proj1", middle, version=2)]})
    assert response.status_code == 200, response.text
    result = assembly(assembly_client, parent, version=2).json()
    assert result["parts"][0]["model_id"] == middle
    nested = result["scene"]["children"][0]
    assert nested["children"] == [] and nested["restricted"] is True and nested["complete"] is False
    assert result["restricted"] is True and result["scene"]["restricted"] is True and result["scene"]["complete"] is False
    assert hidden not in json.dumps(result) and "proj2" not in json.dumps(result)


def test_hidden_direct_children_do_not_reveal_count_or_placement(assembly_client):
    parent, shown = new(assembly_client), new(assembly_client)
    hidden_a = new(assembly_client, project="proj2")
    hidden_b = new(assembly_client, project="proj2")
    response = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(assembly_client, parent), "based_on": 1,
                          "parts": [pin("proj2", hidden_a, x=12345), pin("proj1", shown, x=2),
                                    pin("proj2", hidden_b, x=67890)]})
    assert response.status_code == 200, response.text
    result = assembly(assembly_client, parent, version=2).json()
    assert [part["model_id"] for part in result["parts"]] == [shown]
    scene = result["scene"]
    assert len(scene["children"]) == 1 and result["restricted"] is True and scene["complete"] is False
    serialized = json.dumps(result)
    for secret in (hidden_a, hidden_b, "proj2", "12345", "67890"):
        assert secret not in serialized
    for suffix in ("/versions", "/versions/2/files", "/right"):
        response = call(assembly_client, "owner", "GET", f"/{parent}{suffix}")
        assert response.status_code == 200
        assert all(secret not in response.text for secret in (hidden_a, hidden_b, "proj2", "12345", "67890"))
    assert call(assembly_client, "owner", "GET", f"/{parent}/versions/2").status_code == 403


def test_assembly_read_rejects_source_hash_mismatch(assembly_client):
    parent = new(assembly_client)
    source = assembly_client.models / parent / "v0001.sc"
    source.write_text(plate(99))
    result = assembly(assembly_client, parent)
    assert result.status_code == 500 and "hole_d" not in result.text


def test_assembly_read_rejects_changed_pin_metadata(assembly_client):
    parent, child = new(assembly_client), new(assembly_client)
    stored = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                  json={"ticket": ticket(assembly_client, parent), "based_on": 1,
                        "parts": [pin("proj1", child)]})
    assert stored.status_code == 200
    path = assembly_client.models / parent / "v0002.meta.json"
    meta = json.loads(path.read_text())
    meta["parts"][0]["place"]["position_mm"][0] = 100
    path.write_text(json.dumps(meta))
    assert assembly(assembly_client, parent, version=2).status_code == 500
    assert save(assembly_client, parent, 2, plate(9)).status_code == 500


def test_symlinked_child_source_is_never_followed(assembly_client):
    parent, child = new(assembly_client), new(assembly_client)
    source = assembly_client.models / child / "v0001.sc"
    saved = source.with_suffix(".saved")
    source.rename(saved)
    try:
        source.symlink_to(saved)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    response = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(assembly_client, parent), "based_on": 1,
                          "parts": [pin("proj1", child)]})
    assert response.status_code == 422
    assert len(list((assembly_client.models / parent).glob("v????.sc"))) == 1


def test_direct_child_glb_stays_denied_when_the_project_is_hidden(assembly_client):
    child = new(assembly_client, project="proj2")
    built = assembly_client.models.parent / "project_files" / child / "v0001"
    built.mkdir(parents=True)
    view = built / "view.glb"
    view.write_bytes(b"glTF synthetic")
    source = assembly_client.models / child / "v0001.sc"
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    view_hash = hashlib.sha256(view.read_bytes()).hexdigest()
    (built / "manifest.json").write_text(json.dumps({"model_sha256": source_hash,
        "files": {"view.glb": {"sha256": view_hash, "bytes": view.stat().st_size}}}))
    (built / "state.json").write_text(json.dumps({"state": "done"}))
    denied = assembly_client.get(f"/api/projects/proj2/cad/models/{child}/versions/1/view.glb",
                                 headers={"Authorization": "Bearer owner"})
    allowed = assembly_client.get(f"/api/projects/proj2/cad/models/{child}/versions/1/view.glb",
                                  headers={"Authorization": "Bearer admin"})
    assert denied.status_code == 404
    assert allowed.status_code == 200 and allowed.content == b"glTF synthetic"


@pytest.mark.parametrize("body", [
    {"parts": [{"project_id": "proj1", "model_id": "bad", "version": 1,
                 "place": {"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]}}]},
    {"parts": [{"project_id": "proj1", "model_id": "prj-bad", "version": True,
                 "place": {"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]}}]},
    {"parts": [{"project_id": "proj1", "model_id": "prj-bad", "version": 1,
                 "place": {"position_mm": [0, 0, float("nan")], "rotation_deg": [0, 0, 0]}}]},
])
def test_denies_bad_part_references_and_non_admin_writes(assembly_client, body):
    parent = new(assembly_client)
    body = {"ticket": ticket(assembly_client, parent), "based_on": 1, **body}
    kwargs = {"content": json.dumps(body), "headers": {"Content-Type": "application/json"}}
    assert call(assembly_client, "admin", "PUT", f"/{parent}/parts", **kwargs).status_code in (403, 404, 422)
    assert call(assembly_client, "owner", "PUT", f"/{parent}/parts", **kwargs).status_code in (403, 404)


def test_rejects_stale_base_cycles_and_bounds_without_writing(assembly_client):
    parent, child = new(assembly_client), new(assembly_client)
    first = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                 json={"ticket": ticket(assembly_client, parent), "based_on": 1, "parts": []})
    assert first.status_code == 200
    current = ticket(assembly_client, parent)
    stale = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                 json={"ticket": current, "based_on": 1, "parts": []})
    assert stale.status_code == 409
    cycle = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                 json={"ticket": current, "based_on": 2, "parts": [pin("proj1", parent)]})
    assert cycle.status_code == 422
    bounded = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                   json={"ticket": current, "based_on": 2,
                         "parts": [pin("proj1", child)] * 65})
    assert bounded.status_code == 422


def test_an_assembly_stands_first_in_the_list(assembly_client):
    child, parent = sorted((new(assembly_client), new(assembly_client)))
    stored = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                  json={"based_on": 1, "parts": [pin("proj1", child)], "ticket": ticket(assembly_client, parent)})
    assert stored.status_code == 200, stored.text
    listed = call(assembly_client, "admin", "GET", "").json()["models"]
    assert [m["id"] for m in listed][0] == parent and {m["id"] for m in listed} >= {parent, child}


def test_only_current_write_ticket_can_create_an_assembly_version(assembly_client):
    parent, child = new(assembly_client), new(assembly_client)
    older, first = ticket(assembly_client, parent), ticket(assembly_client, parent)      # the same person in a second window
    body = {"based_on": 1, "parts": [pin("proj1", child)]}
    blocked = call(assembly_client, "admin", "PUT", f"/{parent}/parts", json={**body, "ticket": older})
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "another_window"
    stored = call(assembly_client, "admin", "PUT", f"/{parent}/parts", json={**body, "ticket": first})
    assert stored.status_code == 200 and stored.json()["number"] == 2
    expired = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                   json={"based_on": 2, "parts": [], "ticket": first})
    assert expired.status_code == 409 and expired.json()["detail"]["code"] == "write_right"


@pytest.mark.parametrize("who,allowed", [("admin", True), ("staff", True), ("owner", True),
                                          ("customer", True), ("factory", False), ("agent", False),
                                          ("outsider", False), (None, False)])
def test_assembly_safe_read_follows_project_access_and_hides_source(assembly_client, who, allowed):
    parent = new(assembly_client)
    response = assembly(assembly_client, parent, who=who)
    if allowed:
        assert response.status_code == 200
    else:
        assert response.status_code in ((401, 404) if who is None else (404,))
    assert "hole_d" not in response.text and "parameters" not in response.text


@pytest.mark.parametrize("who", ["staff", "owner", "customer", "factory", "agent", "outsider", None])
def test_assembly_write_is_denied_for_every_non_admin_role(assembly_client, who):
    parent, child = new(assembly_client), new(assembly_client)
    response = call(assembly_client, who, "PUT", f"/{parent}/parts",
                    json={"ticket": "t" * 43, "based_on": 1, "parts": [pin("proj1", child)]})
    assert response.status_code in (401, 403, 404)
    assert len(list((assembly_client.models / parent).glob("v????.sc"))) == 1


def test_editor_role_switch_controls_ticket_source_and_assembly_write(assembly_client, monkeypatch):
    parent, child = new(assembly_client), new(assembly_client)
    source_path = f"/{parent}/versions/1"
    parts_path = f"/{parent}/parts"
    assert call(assembly_client, "staff", "POST", f"/{parent}/right", json={}).status_code == 403
    assert call(assembly_client, "staff", "GET", source_path).status_code == 403
    assert call(assembly_client, "staff", "PUT", parts_path, json={"ticket": "t" * 43,
        "based_on": 1, "parts": [pin("proj1", child)]}).status_code == 403

    monkeypatch.setattr(PC, "EDITOR_ROLES", frozenset({"admin", "engineer"}))
    taken = call(assembly_client, "staff", "POST", f"/{parent}/right", json={})
    assert taken.status_code == 200 and taken.json()["state"] == "editing"
    current = taken.json()["ticket"]
    source = call(assembly_client, "staff", "GET", source_path, headers={"X-CAD-Ticket": current})
    assert source.status_code == 200 and source.json()["text"] == plate()
    saved = call(assembly_client, "staff", "PUT", parts_path,
                 json={"ticket": current, "based_on": 1, "parts": [pin("proj1", child)]})
    assert saved.status_code == 200 and saved.json()["number"] == 2


def test_nested_cycle_and_total_instance_cap(assembly_client):
    parent, middle, leaf = (new(assembly_client) for _ in range(3))
    middle_pin = call(assembly_client, "admin", "PUT", f"/{middle}/parts",
                      json={"ticket": ticket(assembly_client, middle), "based_on": 1,
                            "parts": [pin("proj1", parent)]})
    assert middle_pin.status_code == 200
    parent_ticket = ticket(assembly_client, parent)
    cyclic = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                  json={"ticket": parent_ticket, "based_on": 1,
                        "parts": [pin("proj1", middle, version=2)]})
    assert cyclic.status_code == 422
    # 64 direct instances, each with four leaves, exceeds the 256-instance cap.
    child = call(assembly_client, "admin", "PUT", f"/{middle}/parts",
                 json={"ticket": ticket(assembly_client, middle), "based_on": 2,
                       "parts": [pin("proj1", leaf)] * 4})
    assert child.status_code == 200
    excessive = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                     json={"ticket": parent_ticket, "based_on": 1,
                           "parts": [pin("proj1", middle, version=3)] * 64})
    assert excessive.status_code == 422
    assert len(list((assembly_client.models / parent).glob("v????.sc"))) == 1


def test_nested_depth_limit_is_enforced_on_read_and_write(assembly_client):
    models = [new(assembly_client) for _ in range(18)]
    for current, following in zip(models, models[1:]):
        path = assembly_client.models / current / "v0001.meta.json"
        meta = json.loads(path.read_text())
        meta["parts"] = [pin("proj1", following)]
        meta["assembly_sha256"] = PA.parts_digest(meta["sha256"], meta["parts"])
        path.write_text(json.dumps(meta))
    assert assembly(assembly_client, models[0], who="admin").status_code == 500
    fresh = new(assembly_client)
    rejected = call(assembly_client, "admin", "PUT", f"/{fresh}/parts",
                    json={"ticket": ticket(assembly_client, fresh), "based_on": 1,
                          "parts": [pin("proj1", models[0])]})
    assert rejected.status_code == 422


@pytest.mark.parametrize("nested", [False, True])
def test_for_work_part_hides_the_entire_scene_and_all_view_routes(assembly_client, nested):
    parent, child = new(assembly_client), new(assembly_client)
    child_number = 1
    if nested:
        middle = new(assembly_client)
        response = call(assembly_client, "admin", "PUT", f"/{middle}/parts",
                        json={"ticket": ticket(assembly_client, middle), "based_on": 1, "parts": [pin("proj1", child)]})
        assert response.status_code == 200
        part, child_number = middle, 2
    else:
        part = child
    response = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(assembly_client, parent), "based_on": 1, "parts": [pin("proj1", part, child_number)]})
    assert response.status_code == 200
    assert call(assembly_client, "admin", "PATCH", f"/{child}", json={"for_work": True}).status_code == 200
    for who in ("owner", "customer"):
        response = assembly(assembly_client, parent, version=2, who=who)
        assert response.status_code == 200
        assert response.json()["parts"] == [] and response.json()["restricted"] is True
        assert response.json()["scene"]["children"] == [] and response.json()["scene"]["complete"] is False
        assert child not in response.text and part not in response.text
        for suffix, method in (("files", "GET"), ("view.glb", "GET"), ("packed", "POST")):
            response = call(assembly_client, who, method, f"/{parent}/versions/2/{suffix}")
            assert response.status_code == 404
            assert child not in response.text
        assert call(assembly_client, who, "GET", f"/{parent}/versions/2").status_code == 404
    assert assembly(assembly_client, parent, version=2, who="staff").json()["restricted"] is False
    assert call(assembly_client, "admin", "PATCH", f"/{child}", json={"for_work": False}).status_code == 200
    assert assembly(assembly_client, parent, version=2).json()["restricted"] is False


def test_unreadable_hidden_project_descendant_is_generic(assembly_client):
    parent, child = new(assembly_client), new(assembly_client, project="proj2")
    response = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(assembly_client, parent), "based_on": 1, "parts": [pin("proj2", child)]})
    assert response.status_code == 200
    (assembly_client.models / child / "model.json").unlink()
    response = assembly(assembly_client, parent, version=2)
    assert response.status_code == 200
    assert response.json()["parts"] == [] and response.json()["restricted"] is True
    assert response.json()["scene"]["children"] == [] and response.json()["scene"]["complete"] is False
    assert child not in response.text and "proj2" not in response.text

def test_pinned_only_manifest_shows_complete_scene_and_rejects_stale_hash(assembly_client):
    from motor_ai_sim.cad import solidcraft as SC
    from motor_ai_sim.cad import solidcraft_queue as Q

    parent, child = new(assembly_client), new(assembly_client)
    response = call(assembly_client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(assembly_client, parent), "based_on": 1,
                          "parts": [pin("proj1", child)]})
    assert response.status_code == 200, response.text
    models = assembly_client.models
    files_root = models.parent / "project_files"
    for model_id, version, empty in ((parent, 2, True), (child, 1, False)):
        source = models / model_id / f"v{version:04d}.sc"
        meta = json.loads(source.with_suffix(".meta.json").read_text())
        built = Q.folder(files_root, model_id, source.name)
        built.mkdir(parents=True)
        manifest = {"schema": SC.FILES_SCHEMA, "program": SC.PINNED_VERSION,
                    "model_sha256": meta["sha256"], "parameters": {}}
        if empty:
            manifest.update(state="empty", assembly_sha256=meta["assembly_sha256"], files={})
        else:
            view = built / "view.glb"
            view.write_bytes(b"glTF synthetic fixture")
            manifest["files"] = {"view.glb": {"sha256": hashlib.sha256(view.read_bytes()).hexdigest(),
                                                "bytes": view.stat().st_size}}
        (built / "manifest.json").write_text(json.dumps(manifest))
        Q._write_state(files_root, model_id, source.name, state="done", parameters={})
    status = call(assembly_client, "owner", "GET", f"/{parent}/versions/2/files")
    assert status.status_code == 200 and status.json()["state"] == "done" and status.json()["empty"] is True
    assert call(assembly_client, "owner", "GET", f"/{parent}/versions/2/view.glb").status_code == 404
    scene = assembly(assembly_client, parent, version=2, who="owner").json()["scene"]
    assert scene["complete"] is True and scene["children"][0]["complete"] is True
    parent_manifest = Q.folder(files_root, parent, "v0002.sc") / "manifest.json"
    original_manifest = json.loads(parent_manifest.read_text())
    for key, value in (("schema", -1), ("program", "other"), ("model_sha256", "0" * 64),
                       ("assembly_sha256", "0" * 64), ("parameters", {"x": "1 mm"}),
                       ("files", {"view.glb": {}})):
        changed = {**original_manifest, key: value}
        parent_manifest.write_text(json.dumps(changed))
        assert call(assembly_client, "owner", "GET", f"/{parent}/versions/2/files").json()["state"] == "lost"
    parent_manifest.write_text("[]")
    assert call(assembly_client, "owner", "GET", f"/{parent}/versions/2/files").json()["state"] == "lost"
    parent_manifest.write_text(json.dumps(original_manifest))
    held = parent_manifest.with_name("held.json")
    parent_manifest.rename(held)
    try:
        try:
            parent_manifest.symlink_to(held)
        except (OSError, NotImplementedError):
            pass
        else:
            assert call(assembly_client, "owner", "GET", f"/{parent}/versions/2/files").json()["state"] == "lost"
    finally:
        parent_manifest.unlink(missing_ok=True)
        held.rename(parent_manifest)
    record = models / parent / "v0002.meta.json"
    tampered = json.loads(record.read_text())
    tampered["assembly_sha256"] = "0" * 64
    record.write_text(json.dumps(tampered))
    answer = call(assembly_client, "owner", "GET", f"/{parent}/versions/2/files")
    assert answer.status_code >= 400 or answer.json()["state"] == "lost"      # a damaged record is refused, never shown as complete
