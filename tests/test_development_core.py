from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from motor_ai_sim import auth, users
from motor_ai_sim.development import access, models, store
from motor_ai_sim.development.admin_routes import router as admin_router
from motor_ai_sim.development.routes import router
from motor_ai_sim.development import motors


@pytest.fixture
def project_root(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    return tmp_path / "projects"


def make_project(project_id="alpha", members=None):
    return {"id": project_id, "title": "Alpha", "customer_org": "Org", "status": "spec",
            "created_at": "t", "updated_at": "t", "owner_engineer": "eng@example.test",
            "members": members or [{"email": "eng@example.test", "role": "owner"},
                                    {"email": "customer@example.test", "role": "customer"}],
            "linked_motors": [], "notes": "internal", "pending_invites": []}


def test_store_create_mutate_list_is_atomic_and_none_mutator(project_root):
    store.create_project(make_project())
    def edit(doc):
        doc["title"] = "Changed"
        return None
    result = store.mutate_project("alpha", edit)
    assert result["title"] == "Changed"
    assert [p["id"] for p in store.list_projects()] == ["alpha"]
    with pytest.raises(FileExistsError):
        store.create_project(make_project())
    with pytest.raises(ValueError):
        store.path_for("../outside")


def test_store_mutator_none_return_does_not_serialize_null(project_root):
    store.create_project(make_project())
    result = store.mutate_project("alpha", lambda d: d.update({"x": 1}))
    assert result["x"] == 1
    assert json.loads((project_root / "alpha" / "project.json").read_text(encoding="utf-8"))["id"] == "alpha"


def test_create_project_rolls_back_when_membership_index_publish_fails(project_root, monkeypatch):
    monkeypatch.setattr(store, "sync_membership_index", lambda *args: (_ for _ in ()).throw(OSError("index fail")))
    with pytest.raises(OSError, match="index fail"):
        store.create_project(make_project())
    assert store.get_project("alpha") is None


def test_membership_endpoint_is_index_only(project_root, monkeypatch):
    current = {"email": "customer@example.test", "role": "user"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    store.create_project(make_project())
    monkeypatch.setattr(store, "list_projects", lambda: pytest.fail("membership endpoint scanned projects"))
    app = FastAPI(); app.include_router(router)
    response = TestClient(app).get("/api/projects/membership", headers={"Authorization": "Bearer dev"})
    assert response.status_code == 200
    assert response.json() == {"has_projects": True}


def test_member_role_change_keeps_project_motor_grants(project_root, monkeypatch):
    # Every project role sees the linked motors (owner 2026-10-26), so a re-role inside the
    # project neither drops a grant nor makes it a removal candidate.
    current = {"email": "eng@example.test", "role": "engineer"}
    grants = {"eng@example.test": {"all": False, "dies": [], "default": None, "configs": []},
              "a@example.test": {"all": False, "dies": [], "default": None, "configs": []},
              "b@example.test": {"all": False, "dies": [], "default": None, "configs": []}}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email": email, "email_verified": True} if email in grants else {"email": email})
    monkeypatch.setattr(motors.users, "get_user", users.get_user)
    monkeypatch.setattr(motors.users, "get_stored_motor_grants", lambda email: dict(grants[email]))
    def set_grants(email, *, all_motors, dies, default, configs):
        grants[email] = {"all": all_motors, "dies": dies, "default": default, "configs": configs}
    monkeypatch.setattr(motors.users, "set_motor_grants", set_grants)
    monkeypatch.setattr(motors, "_motor", lambda *args: (Path("."), Path("."), {"is_admin": True}, {}))
    project = make_project(members=[{"email": "eng@example.test", "role": "owner"},
                                    {"email": "a@example.test", "role": "customer"},
                                    {"email": "b@example.test", "role": "customer"}])
    store.create_project(project)
    motors.link_motor("alpha", "DIE", "A", Request({"type": "http", "headers": []}))
    app = FastAPI(); app.include_router(router)
    response = TestClient(app).post("/api/projects/alpha/members", headers={"Authorization": "Bearer dev"},
                                    json={"email": "a@example.test", "role": "engineer"})
    assert response.status_code == 200
    assert "DIE/A" in grants["a@example.test"]["configs"]
    assert "DIE/A" in grants["b@example.test"]["configs"]
    assert "DIE/A" in grants["eng@example.test"]["configs"]
    assert store.get_project("alpha").get("grant_removal_candidates", []) == []


def test_member_removal_rolls_back_if_membership_index_write_fails(project_root, monkeypatch):
    current = {"email": "eng@example.test", "role": "engineer"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    store.create_project(make_project())
    app = FastAPI(); app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)
    headers = {"Authorization": "Bearer dev"}
    index_before = store.load_membership_index()
    monkeypatch.setattr(store, "sync_membership_index", lambda *args: (_ for _ in ()).throw(OSError("index fail")))
    response = client.delete("/api/projects/alpha/members?email=customer%40example.test", headers=headers)
    assert response.status_code == 500
    assert any(m["email"] == "customer@example.test" for m in store.get_project("alpha")["members"])
    assert store.load_membership_index() == index_before


def test_concurrent_revision_mutations_one_wins(project_root):
    store.create_project(make_project())
    store.save_json("alpha", "draft.json", {"revision": 0, "draft": {}})
    barrier = threading.Barrier(2)
    outcomes = []
    def writer(value):
        barrier.wait()
        result = {"won": False}
        def mut(doc):
            if doc.get("revision", 0) != 0:
                return
            doc["revision"] = 1
            doc["writer"] = value
            result["won"] = True
        store.mutate_json("alpha", "draft.json", mut)
        outcomes.append(result["won"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(writer, ("a", "b")))
    assert sorted(outcomes) == [False, True]
    assert store.load_json("alpha", "draft.json", {})["revision"] == 1


def test_schema_covers_checklist_mission_and_production():
    data = models.schema()
    ids = {f["checklist_id"] for section in data["sections"] for f in section["fields"] if f.get("checklist_id")}
    expected = {f"{section}.{item}" for section, items in {
        "1": range(1, 11), "2": range(1, 13), "3": range(1, 6), "4": range(1, 10),
        "5": range(1, 5), "6": range(1, 6)}.items() for item in items}
    assert expected <= ids
    assert {"mission_profile", "production"} <= {s["id"] for s in data["sections"]}
    assert all("en" in f["label"] and "zh-CN" in f["label"] for s in data["sections"] for f in s["fields"])
    mission = next(s for s in data["sections"] if s["id"] == "mission_profile")["fields"][0]
    assert {c["id"] for c in mission["columns"]} == {"phase", "torque_Nm", "speed_rpm", "duration_s", "battery_voltage_V"}


def simulation_minimum_fields() -> dict:
    """The answers of the simulation minimum (owner 2026-11-11): "not known yet" cannot satisfy them."""
    filled = lambda value: {"status": "filled", "value": value}  # noqa: E731
    return {"key_points": filled([{"name": "Continuous", "torque_Nm": 10, "speed_rpm": 3000, "duration_s": "continuous"}]),
            "1_6": filled({"maximum_rpm": 4000}), "2_1": filled({"voltage_nominal_V": 48}),
            "3_1": filled({"cooling_medium": "air"}), "3_2": filled({"temperature_max_C": 40}),
            "3_3": filled("Closed, IP54")}


def _all_unknown_draft(simulation: bool = True):
    """Every field "not known yet" - except the simulation minimum, which must be real answers to submit."""
    fields = {}
    production = {}
    for section in models.schema()["sections"]:
        for field in section["fields"]:
            if field["id"] == "mission_profile":
                continue
            target = production if section["id"] == "production" else fields
            target[field["id"]] = {"value": None, "status": "not_known_yet"}
    if simulation:
        fields.update(simulation_minimum_fields())
    return {"schema_version": 2, "fields": fields, "mission_profile": [], "mission_profile_status": "not_known_yet",
            "production": production}


def test_completeness_and_submit_validation_required_or_not_known():
    draft = models.normalize_draft(_all_unknown_draft())
    stats = models.completeness(draft)
    assert stats["complete"] is True
    assert stats["filled_required"] == stats["total_required"]
    assert stats["sections"]["5"]["required"] == 0
    assert stats["sections"]["5"]["complete"] is True
    assert models.validation_errors(draft) == []
    draft["fields"].pop("1_1")
    assert any(e["field"] == "1_1" for e in models.validation_errors(draft))
    assert any(e["section"] == "1" for e in models.validation_errors(draft))


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), True, "12"])
def test_typed_numeric_fields_reject_bad_values(bad):
    with pytest.raises(ValueError):
        models.normalize_draft({"fields": {"1_6": {"value": {"maximum_rpm": bad}, "status": "filled"}}})


def test_empty_and_unknown_payloads_do_not_bypass_validation():
    for payload in ({"fields": {"unknown": {"value": "x", "status": "filled"}}},
                    {"fields": {}, "unexpected": True},
                    {"mission_profile": [{"phase": "takeoff", "unexpected": 1}]}):
        with pytest.raises(ValueError):
            models.normalize_draft(payload)
    blank = models.normalize_draft({"fields": {"1_1": {"value": "   ", "status": "filled"}}})
    assert blank["fields"]["1_1"]["status"] == "missing"
    partial = models.normalize_draft({"fields": {"2_1": {"value": {"chemistry": "LiPo"}, "status": "filled"}}})
    assert partial["fields"]["2_1"]["value"]["chemistry"] == "LiPo"
    assert not models.completeness(partial)["sections"]["2"]["complete"]
    assert any(e["field"] == "2_1.series_cells" for e in models.validation_errors(partial))
    blank_mission = models.normalize_draft({"mission_profile": [{"phase": "", "torque_Nm": ""}]})
    assert blank_mission["mission_profile_status"] == "filled"
    assert any(e["field"].startswith("mission_profile[") for e in models.validation_errors(blank_mission))
    ranged = models.normalize_draft({"fields": {"1_4": {"status": "filled", "value": {"torque_Nm": {"minimum": -5, "maximum": 5}, "speed_rpm": {"minimum": 100, "maximum": 200}}}}})
    assert ranged["fields"]["1_4"]["value"]["torque_Nm"]["minimum"] == -5
    with pytest.raises(ValueError):
        models.normalize_draft({"fields": {"1_4": {"status": "filled", "value": {"torque_Nm": {"minimum": 5, "maximum": -5}}}}})
    with pytest.raises(ValueError):
        models.normalize_draft({"production": {"quantities": {"status": "filled", "value": {"series_per_year": -1}}}})
    with pytest.raises(ValueError):
        models.normalize_draft({"fields": {"1_9": {"status": "filled", "value": {"minimum": 1, "maximum": 2}}}})


def test_nested_schema_values_validate_recursively_and_empty_required_arrays_are_incomplete():
    with pytest.raises(ValueError, match="3_1.airflow"):
        models.normalize_draft({"fields": {"3_1": {"status": "filled", "value": {
            "cooling_type": "air", "airflow": "not an object"}}}})
    with pytest.raises(ValueError, match="finite number"):
        models.normalize_draft({"fields": {"3_1": {"status": "filled", "value": {
            "cooling_type": "air", "airflow": {"speed_mps": "fast"}}}}})
    empty_points = models.normalize_draft({"fields": {"2_2": {"status": "filled", "value": {
        "operating_point_voltages": []}}}})
    assert not models.completeness(empty_points)["sections"]["2"]["complete"]
    assert any(e["field"].startswith("2_2") for e in models.validation_errors(empty_points))


def test_access_matrix(project_root, monkeypatch):
    p = make_project()
    store.create_project(p)
    customer = {"email": "customer@example.test", "role": "user"}
    engineer = {"email": "eng@example.test", "role": "user"}
    admin = {"email": "admin@example.test", "role": "admin"}
    stranger = {"email": "stranger@example.test", "role": "user"}
    assert access.can_view(customer, p)
    assert access.can_view(engineer, p)
    assert access.can_view(admin, p)
    assert not access.can_view(stranger, p)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": False})
    assert not access.can_edit_spec(customer, p)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True})
    # owner rule 2026-10-26: only the project owner and global admins edit the specification (being verified is not enough)
    assert not access.can_edit_spec(customer, p)
    p["members"].append({"email": "pe@example.test", "role": "engineer"})
    assert access.can_view({"email": "pe@example.test", "role": "user"}, p)
    assert not access.can_edit_spec({"email": "pe@example.test", "role": "user"}, p)  # a project engineer only views
    assert not access.can_edit_spec({"email": "gl@example.test", "role": "engineer"}, p)  # a global engineer only views
    assert access.can_edit_spec(engineer, p)
    assert access.can_edit_spec(admin, p)


def test_admin_project_routes_require_admin_and_return_management_summary(project_root, monkeypatch):
    project = make_project()
    project["grant_removal_candidates"] = [
        {"email": "customer@example.test", "die": "SYNTHETIC-DIE", "config": "A", "reason": "motor_unlinked"}
    ]
    store.create_project(project)
    store.save_json("alpha", "draft.json", {"draft": {}, "revision": 0})
    store.append_audit("alpha", "admin@example.test", "project.update", "project", "alpha", {})
    app = FastAPI(); app.include_router(admin_router)
    client = TestClient(app)
    monkeypatch.setattr(auth, "_is_admin_caller", lambda token: (False, {"email": "eng@example.test", "role": "engineer"}))
    denied = [
        client.get("/api/admin/projects"),
        client.post("/api/admin/projects", json={"id": "beta", "title": "Beta"}),
        client.post("/api/admin/projects/alpha/members", json={"email": "new@example.test", "role": "customer"}),
        client.delete("/api/admin/projects/alpha/members?email=customer%40example.test"),
        client.post("/api/admin/projects/alpha/motors", json={"die": "SYNTHETIC-DIE", "config": "A"}),
        client.delete("/api/admin/projects/alpha/motors?die=SYNTHETIC-DIE&config=A"),
        client.get("/api/admin/projects/alpha/grant-removal-candidates"),
    ]
    assert [response.status_code for response in denied] == [403] * len(denied)

    monkeypatch.setattr(auth, "_is_admin_caller", lambda token: (True, {"email": "admin@example.test", "role": "admin"}))
    monkeypatch.setattr(auth, "resolve_user", lambda token: {"email": "admin@example.test", "role": "admin"})
    response = client.get("/api/admin/projects")
    assert response.status_code == 200
    item = response.json()["projects"][0]
    assert item["completeness"]["complete"] is False
    assert item["members"] == project["members"]
    assert item["motors"] == item["linked_motors"] == []
    assert item["grant_removal_candidates"] == project["grant_removal_candidates"]
    assert item["last_activity"]

    created = client.post("/api/admin/projects", json={
        "id": "beta", "title": "Beta", "customer_org": "Synthetic Labs"})
    assert created.status_code == 200
    assert store.get_project("beta")["id"] == "beta"
    assert store.load_json("beta", "draft.json", {})["revision"] == 0
    create_events = [json.loads(line) for line in
                     (project_root / "beta" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert create_events[-1]["action"] == "create"
    assert client.post("/api/admin/projects", json={
        "id": "beta", "title": "Again", "customer_org": "Synthetic Labs"}).status_code == 409
    # owner 2026-11-11: nobody types an id - without one it comes from the title, with a suffix when taken
    auto = client.post("/api/admin/projects", json={"title": "Hydro Gen 80", "customer_org": "Synthetic Labs"})
    assert auto.status_code == 200 and auto.json()["id"] == "hydro-gen-80"
    again = client.post("/api/admin/projects", json={"title": "Hydro Gen 80", "customer_org": "Synthetic Labs"})
    assert again.status_code == 200 and again.json()["id"] == "hydro-gen-80-2"
    assert client.post("/api/admin/projects", json={"customer_org": "Synthetic Labs"}).status_code == 422

    monkeypatch.setattr(users, "get_user", lambda email: {"email": email, "disabled": False})
    response = client.post("/api/admin/projects/alpha/members",
                           json={"email": "new@example.test", "role": "customer"})
    assert response.status_code == 200
    events = [json.loads(line) for line in (project_root / "alpha" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events[-1]["action"] == "invite"


def test_admin_project_mutations_reuse_grants_and_audit_paths(project_root, monkeypatch, tmp_path):
    project = make_project()
    store.create_project(project)
    # a real (temp) account registry: the grants the project makes carry its origin, and leave with the motor
    registry = tmp_path / "users.json"
    registry.write_text(json.dumps({email: {"role": "user", "name": email}
                                    for email in ("eng@example.test", "customer@example.test", "new@example.test")}),
                        encoding="utf-8")
    monkeypatch.setattr(users, "_USERS_FILE", registry)

    def configs(email):
        return list(users.get_stored_motor_grants(email).get("configs") or [])
    monkeypatch.setattr(auth, "_is_admin_caller", lambda token: (
        True, {"email": "admin@example.test", "role": "admin"}))
    monkeypatch.setattr(auth, "resolve_user", lambda token: {
        "email": "admin@example.test", "role": "admin"})
    monkeypatch.setattr(motors, "_motor", lambda *args: (
        Path("."), Path("."), {"is_admin": True}, {"canonical_die": "SYNTHETIC-DIE"}))
    app = FastAPI(); app.include_router(admin_router)
    client = TestClient(app)

    linked = client.post("/api/admin/projects/alpha/motors",
                         json={"die": "SYNTHETIC-DIE", "config": "A"})
    assert linked.status_code == 200
    assert store.get_project("alpha")["linked_motors"] == [
        {"die": "SYNTHETIC-DIE", "config": "A", "status": "current"}]
    assert "SYNTHETIC-DIE/A" in configs("customer@example.test")

    added = client.post("/api/admin/projects/alpha/members",
                        json={"email": "new@example.test", "role": "customer"})
    assert added.status_code == 200
    assert "SYNTHETIC-DIE/A" in configs("new@example.test")
    removed = client.delete(
        "/api/admin/projects/alpha/members?email=new%40example.test")
    assert removed.status_code == 200
    assert configs("new@example.test") == []          # the member leaves, the project's grant leaves with them

    unlinked = client.delete(
        "/api/admin/projects/alpha/motors?die=SYNTHETIC-DIE&config=A")
    assert unlinked.status_code == 200
    assert store.get_project("alpha")["linked_motors"] == []
    assert configs("customer@example.test") == [] and configs("eng@example.test") == []
    candidates = client.get(
        "/api/admin/projects/alpha/grant-removal-candidates").json()["candidates"]
    assert candidates == []

    events = [json.loads(line) for line in
              (project_root / "alpha" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [event["action"] for event in events] == [
        "motor.link", "invite", "motor.grant_autoremove", "remove",
        "motor.grant_autoremove", "motor.grant_autoremove", "motor.unlink"]


def test_admin_member_remove_rolls_back_on_membership_index_failure(project_root, monkeypatch):
    store.create_project(make_project())
    before_project = store.get_project("alpha")
    before_index = store.load_membership_index()
    monkeypatch.setattr(auth, "_is_admin_caller", lambda token: (
        True, {"email": "admin@example.test", "role": "admin"}))
    monkeypatch.setattr(auth, "resolve_user", lambda token: {
        "email": "admin@example.test", "role": "admin"})
    monkeypatch.setattr(store, "sync_membership_index", lambda *args: (
        _ for _ in ()).throw(OSError("index fail")))
    app = FastAPI(); app.include_router(admin_router)
    response = TestClient(app, raise_server_exceptions=False).delete(
        "/api/admin/projects/alpha/members?email=customer%40example.test")
    assert response.status_code == 500
    # put back against the current document, not from a snapshot: only the time of the change is new
    assert {**store.get_project("alpha"), "updated_at": before_project["updated_at"]} == before_project
    assert store.load_membership_index() == before_index
    audit = project_root / "alpha" / "audit.jsonl"
    assert not audit.exists()


def test_customer_routes_private_project_and_versioned_submit(project_root, monkeypatch):
    current = {"email": "eng@example.test", "role": "engineer"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True})
    app = FastAPI()
    app.include_router(router)
    app.include_router(admin_router)
    app.dependency_overrides[auth.require_admin] = lambda: {"email": "admin@example.test", "role": "admin"}
    client = TestClient(app)
    created = client.post("/api/projects", headers={"Authorization": "Bearer dev"}, json={"id": "alpha", "title": "Alpha", "customer_org": "Org"})
    assert created.status_code == 200
    current.update(email="customer@example.test", role="user")
    invisible = client.get("/api/projects/alpha", headers={"Authorization": "Bearer dev"})
    assert invisible.status_code == 404
    project = store.get_project("alpha")
    project["members"].append({"email": "customer@example.test", "role": "customer"})
    store.save_json("alpha", "project.json", project)
    view = client.get("/api/projects/alpha", headers={"Authorization": "Bearer dev"})
    assert view.status_code == 200
    assert "notes" not in view.json()
    draft = _all_unknown_draft()
    denied = client.put("/api/projects/alpha/spec", headers={"Authorization": "Bearer dev"}, json={"draft": draft, "revision": 0})
    assert denied.status_code == 403  # owner rule 2026-10-26: a customer only views the specification
    current.update(email="eng@example.test", role="engineer")  # the project owner (creator) edits
    draft = _all_unknown_draft()
    saved = client.put("/api/projects/alpha/spec", headers={"Authorization": "Bearer dev"}, json={"draft": draft, "revision": 0})
    assert saved.status_code == 200
    assert saved.json()["revision"] == 1
    submitted = client.post("/api/projects/alpha/spec/submit", headers={"Authorization": "Bearer dev"}, json={"revision": 1})
    assert submitted.status_code == 200
    assert submitted.json()["version"] == 1
    assert (project_root / "alpha" / "spec" / "v1.json").exists()
    assert (project_root / "alpha" / "audit.jsonl").read_text(encoding="utf-8").count('"action": "submit"') == 1
    first_version = client.get("/api/projects/alpha/spec/versions/1", headers={"Authorization": "Bearer dev"})
    assert first_version.status_code == 200
    first_draft = first_version.json()["draft"]
    assert first_draft == models.normalize_draft(draft)
    # The same draft submitted again is no new version (owner 2026-11-06) ...
    same = client.post("/api/projects/alpha/spec/submit", headers={"Authorization": "Bearer dev"}, json={"revision": 2})
    assert same.status_code == 200 and same.json()["version"] == 1 and same.json()["unchanged"] is True
    assert not (project_root / "alpha" / "spec" / "v2.json").exists()
    # ... a changed draft and submit creates v2 while v1 remains immutable.
    draft["fields"]["startup_mode"] = {"value": "loaded", "status": "filled"}
    resaved = client.put("/api/projects/alpha/spec", headers={"Authorization": "Bearer dev"}, json={"draft": draft, "revision": 2})
    assert resaved.status_code == 200
    second = client.post("/api/projects/alpha/spec/submit", headers={"Authorization": "Bearer dev"}, json={"revision": 3})
    assert second.status_code == 200 and second.json()["version"] == 2
    assert first_draft == client.get("/api/projects/alpha/spec/versions/1", headers={"Authorization": "Bearer dev"}).json()["draft"]
    assert (project_root / "alpha" / "spec" / "v2.json").exists()
    duplicate = client.post("/api/projects/alpha/spec/submit", headers={"Authorization": "Bearer dev"}, json={"revision": 3})
    assert duplicate.status_code == 409


def test_membership_gate_uses_index_without_project_documents(project_root, monkeypatch):
    current = {"email": "customer@example.test", "role": "user"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    store.create_project(make_project())
    monkeypatch.setattr(store, "list_projects", lambda: pytest.fail("membership gate scanned project docs"))
    app = FastAPI(); app.include_router(router)
    response = TestClient(app).get("/api/projects/membership", headers={"Authorization": "Bearer dev"})
    assert response.status_code == 200
    assert response.json() == {"has_projects": True}


def test_draft_autosave_conflict_returns_409(project_root, monkeypatch):
    current = {"email": "eng@example.test", "role": "user"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True})
    store.create_project(make_project())
    store.save_json("alpha", "draft.json", {"draft": {"schema_version": 2, "fields": {}, "mission_profile": [], "mission_profile_status": "missing", "production": {}}, "schema_version": 2, "revision": 0, "version": None})
    app = FastAPI(); app.include_router(router)
    client = TestClient(app)
    draft = models.normalize_draft(_all_unknown_draft())
    okay = client.put("/api/projects/alpha/spec", headers={"Authorization": "Bearer dev"}, json={"draft": draft, "revision": 0})
    stale = client.put("/api/projects/alpha/spec", headers={"Authorization": "Bearer dev"}, json={"draft": draft, "revision": 0})
    assert okay.status_code == 200
    assert stale.status_code == 409


def test_partial_structured_row_autosaves_but_submit_requires_nested_cells(project_root, monkeypatch):
    current = {"email": "eng@example.test", "role": "user"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True})
    store.create_project(make_project())
    store.save_json("alpha", "draft.json", {"draft": {"schema_version": 2}, "schema_version": 2, "revision": 0, "version": None})
    app = FastAPI(); app.include_router(router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer dev"}
    draft = _all_unknown_draft()
    # 2_2 is optional in the compact specification: a partial row autosaves and stays stored.
    draft["fields"]["2_2"] = {"status": "filled", "value": {
        "operating_point_voltages": [{"operating_point": "", "voltage_V": None}]}}
    # A required S1 point with a speed but neither torque nor power must block the submit.
    draft["fields"].pop("key_points")  # nothing stored: the legacy S1 rules apply
    draft["fields"]["1_4"] = {"status": "filled", "value": {"speed_rpm": 3000}}

    saved = client.put("/api/projects/alpha/spec", headers=headers,
                       json={"draft": draft, "revision": 0})
    assert saved.status_code == 200
    rejected = client.post("/api/projects/alpha/spec/submit", headers=headers,
                           json={"revision": 1})
    assert rejected.status_code == 422
    assert any(error["field"].startswith("1_4.") for error in rejected.json()["detail"]["errors"])
    assert not any(error["field"].startswith("2_2") for error in rejected.json()["detail"]["errors"])

    draft["fields"]["1_4"]["value"]["power_W"] = 1200
    completed = client.put("/api/projects/alpha/spec", headers=headers,
                           json={"draft": draft, "revision": 1})
    assert completed.status_code == 200
    assert client.post("/api/projects/alpha/spec/submit", headers=headers,
                       json={"revision": 2}).status_code == 200


def test_project_access_denies_customer_metadata_and_unverified_spec_edits(project_root, monkeypatch):
    current = {"email": "customer@example.test", "role": "user"}
    verified = {"value": True}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": verified["value"]})
    store.create_project(make_project())
    app = FastAPI(); app.include_router(router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer dev"}
    assert client.patch("/api/projects/alpha", headers=headers, json={"notes": "leak"}).status_code == 403
    assert client.patch("/api/projects/alpha", headers=headers, json={"status": "design"}).status_code == 403
    assert client.post("/api/projects/alpha/members", headers=headers, json={"email": "x@example.test"}).status_code == 403
    verified["value"] = False
    draft = _all_unknown_draft()
    assert client.put("/api/projects/alpha/spec", headers=headers, json={"draft": draft, "revision": 0}).status_code == 403
    current["email"] = "stranger@example.test"
    assert client.patch("/api/projects/alpha", headers=headers, json={"notes": "leak"}).status_code == 404
    assert client.get("/api/projects/alpha", headers=headers).status_code == 404


def test_pending_invite_requires_explicit_reinvite_after_account_creation(project_root, monkeypatch):
    current = {"email": "eng@example.test", "role": "engineer"}
    accounts = set()
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email": email, "email_verified": True} if email in accounts else None)
    store.create_project(make_project(members=[{"email": "eng@example.test", "role": "owner"}]))
    app = FastAPI(); app.include_router(router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer dev"}
    pending = client.post("/api/projects/alpha/members", headers=headers,
                          json={"email": "new@example.test", "role": "customer"})
    assert pending.status_code == 200 and pending.json()["pending"] is True
    accounts.add("new@example.test")
    current.update(email="new@example.test", role="user")
    assert client.get("/api/projects/alpha", headers=headers).status_code == 404
    current.update(email="eng@example.test", role="engineer")
    accepted = client.post("/api/projects/alpha/members", headers=headers,
                           json={"email": "new@example.test", "role": "customer"})
    assert accepted.status_code == 200 and accepted.json()["pending"] is False
    current.update(email="new@example.test", role="user")
    assert client.get("/api/projects/alpha", headers=headers).status_code == 200
    assert not store.get_project("alpha")["pending_invites"]


def _invite_as(project_root, monkeypatch, inviter_role):
    """A project owner of the given account role, an address with an account and one without."""
    monkeypatch.setattr(auth, "resolve_user", lambda token: {"email": "eng@example.test", "role": inviter_role} if token else None)
    known = {"known@example.test": {"email": "known@example.test", "email_verified": True}}
    monkeypatch.setattr(users, "get_user", lambda email: known.get(email, {"email": email, "email_verified": True}
                                                                  if email == "eng@example.test" else None))
    store.create_project(make_project(members=[{"email": "eng@example.test", "role": "owner"}]))
    app = FastAPI(); app.include_router(router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer dev"}
    return lambda email: client.post("/api/projects/alpha/members", headers=headers, json={"email": email, "role": "customer"})


def test_a_project_owner_gets_one_answer_whether_the_address_has_an_account_or_not(project_root, monkeypatch):
    invite = _invite_as(project_root, monkeypatch, "user")
    known, unknown = invite("known@example.test"), invite("nobody@example.test")
    assert known.status_code == unknown.status_code == 200
    assert known.json() == {"invited": True, "email": "known@example.test", "role": "customer"}
    assert unknown.json() == {"invited": True, "email": "nobody@example.test", "role": "customer"}
    project = store.get_project("alpha")                                   # the invitations themselves still work as before
    assert {"email": "known@example.test", "role": "customer"} in project["members"]
    assert [m["email"] for m in project["pending_invites"]] == ["nobody@example.test"]


def test_a_project_owner_reads_the_same_about_an_address_with_and_without_an_account(project_root, monkeypatch):
    invite = _invite_as(project_root, monkeypatch, "user")
    assert invite("known@example.test").status_code == 200
    assert invite("nobody@example.test").status_code == 200
    project = store.get_project("alpha")
    project["project_motor_grants"] = {"DIE::A": {"grant_key": "DIE/A", "emails": ["known@example.test"]}}
    project["grant_removal_candidates"] = [{"email": "known@example.test", "die": "DIE", "config": "A", "reason": "x"}]
    store.save_json("alpha", "project.json", project)
    app = FastAPI(); app.include_router(router)
    view = TestClient(app).get("/api/projects/alpha", headers={"Authorization": "Bearer dev"})
    assert view.status_code == 200
    rows = {m["email"]: m for m in view.json()["member_switches"]}      # the price switches (owner 2026-11-22) name everybody invited
    assert rows["known@example.test"] == {**rows["nobody@example.test"], "email": "known@example.test"}
    rest = json.dumps({k: v for k, v in view.json().items() if k != "member_switches"})
    assert "known@example.test" not in rest and "nobody@example.test" not in rest
    assert view.json()["can_edit"] is True                                 # still the project's owner


@pytest.mark.parametrize("staff", ["engineer", "admin"])
def test_staff_still_see_whether_an_invite_is_pending(project_root, monkeypatch, staff):
    invite = _invite_as(project_root, monkeypatch, staff)
    known, unknown = invite("known@example.test").json(), invite("nobody@example.test").json()
    assert known["pending"] is False and known["member"]["email"] == "known@example.test"
    assert unknown["pending"] is True and unknown["member"] is None


def test_concurrent_submit_endpoint_has_one_winner(project_root, monkeypatch):
    current = {"email": "eng@example.test", "role": "user"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True})
    store.create_project(make_project())
    store.save_json("alpha", "draft.json", {"draft": {"schema_version": 2, "fields": {}, "mission_profile": [],
                    "mission_profile_status": "missing", "production": {}}, "schema_version": 2, "revision": 0, "version": None})
    app = FastAPI(); app.include_router(router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer dev"}
    saved = client.put("/api/projects/alpha/spec", headers=headers, json={"draft": _all_unknown_draft(), "revision": 0})
    assert saved.status_code == 200
    def submit(_):
        return client.post("/api/projects/alpha/spec/submit", headers=headers, json={"revision": 1}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(submit, (1, 2)))
    assert sorted(codes) == [200, 409]
    assert len(list((project_root / "alpha" / "spec").glob("v*.json"))) == 1
    log = (project_root / "alpha" / "audit.jsonl").read_text(encoding="utf-8")
    assert log.count('"action": "submit"') == 1
    assert log.count('"action": "submit_attempt"') == 2


def test_version_listing_recovers_version_written_before_index(project_root, monkeypatch):
    current = {"email": "customer@example.test", "role": "user"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    store.create_project(make_project())
    draft = models.normalize_draft(_all_unknown_draft())
    store.save_json("alpha", "draft.json", {"draft": draft, "revision": 4, "version": None})
    orphan = models.version_record(1, current["email"], draft, source_revision=4)
    store.save_json("alpha", "spec/v1.json", orphan)
    app = FastAPI(); app.include_router(router)
    response = TestClient(app).get("/api/projects/alpha/spec/versions", headers={"Authorization": "Bearer dev"})
    assert response.status_code == 200
    assert response.json()["versions"][0]["version"] == 1
    assert store.load_json("alpha", "spec/index.json", {})["versions"][0]["version"] == 1
    recovered = store.load_json("alpha", "draft.json", {})
    assert recovered["version"] == 1 and recovered["revision"] == 5



def test_customer_projection_hides_member_emails_from_metadata_thread_and_versions(monkeypatch):
    from motor_ai_sim.development.routes import _customer_spec, _summary
    monkeypatch.setattr(users, "get_user", lambda email: {"name": "Friendly Name"})
    project = {"id": "alpha", "title": "Alpha", "owner_engineer": "eng@example.test",
               "members": [{"email": "cust@example.test", "role": "customer"}],
               "linked_motors": [], "notes": "secret"}
    customer = {"email": "cust@example.test", "role": "user"}
    monkeypatch.setattr(store, "load_json", lambda *a, **k: {"draft": {}, "revision": 0})
    projection = _summary(project, customer)
    assert projection["owner_engineer"] == "Friendly Name"
    assert "eng@example.test" not in str(projection)
    answer = _customer_spec({"author_email": "eng@example.test", "draft": {"provenance": {
        "1_1": {"source": "C:/internal/customer.md", "sha256": "a" * 64}}}})
    assert "eng@example.test" not in str(answer)
    assert "C:/internal" not in str(answer) and answer["draft"]["provenance"] == {}
    assert answer["author_display_name"] == "Friendly Name"


def test_pending_invite_is_claimed_by_a_verified_sign_in(project_root, monkeypatch):
    from motor_ai_sim.development import routes as R
    store.create_project(make_project())
    accounts = {}
    monkeypatch.setattr(users, "get_user", lambda email: accounts.get(email))
    R._apply_member("alpha", "late@example.test", "owner")
    assert [m["email"] for m in store.get_project("alpha")["pending_invites"]] == ["late@example.test"]
    assert R.claim_pending_invites("late@example.test") == []          # still no account: stays pending
    accounts["late@example.test"] = {"email": "late@example.test"}
    assert R.claim_pending_invites("Late@Example.test") == ["alpha"]
    project = store.get_project("alpha")
    assert {"email": "late@example.test", "role": "owner"} in project["members"]
    assert project["pending_invites"] == []

