"""The tree of projects (owner 2026-12-24): a project may be a part of another one, several levels deep; staff arrange it, a main project
carries no key, and a caller learns about a parent only when the caller may open it."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, users
from motor_ai_sim.development import project_tree as TREE
from motor_ai_sim.development import store
from motor_ai_sim.development.routes import router

H = {"Authorization": "Bearer dev"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    current = {"email": "eng@example.test", "role": "engineer"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(current) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True})
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    for pid in ("car", "wheel", "motor", "gear"):
        r = client.post("/api/projects", headers=H, json={"id": pid, "title": pid, "customer_org": "Org"})
        assert r.status_code == 200, r.text
        assert "parent_project" not in r.json() and "parent_project" not in store.get_project(pid)
    return {"client": client, "who": current}


def _put(env, pid, parent):
    return env["client"].patch(f"/api/projects/{pid}", headers=H, json={"parent_project": parent})


def test_three_levels_are_stored_listed_and_taken_back(env):
    before = store.get_project("wheel")
    assert _put(env, "wheel", "car").json()["parent_project"] == "car"
    assert _put(env, "motor", "wheel").json()["parent_project"] == "wheel"
    listed = {p["id"]: p.get("parent_project") for p in env["client"].get("/api/projects", headers=H).json()["projects"]}
    assert listed == {"car": None, "wheel": "car", "motor": "wheel", "gear": None}
    r = _put(env, "wheel", None)
    assert r.status_code == 200 and "parent_project" not in r.json()
    drop = lambda d: {k: v for k, v in d.items() if k != "updated_at"}  # noqa: E731
    assert drop(store.get_project("wheel")) == drop(before)


def test_loops_unknown_parents_and_wrong_values_are_refused(env):
    assert _put(env, "wheel", "car").status_code == 200
    assert _put(env, "motor", "wheel").status_code == 200
    for pid, parent in (("car", "car"), ("car", "wheel"), ("car", "motor"), ("gear", "nowhere"), ("gear", 3)):
        assert _put(env, pid, parent).status_code == 422, (pid, parent)
        assert "parent_project" not in store.get_project(pid)


def test_the_depth_is_limited_with_the_parts_that_come_along():
    chain = [{"id": f"p{i}", **({"parent_project": f"p{i - 1}"} if i else {})} for i in range(TREE.MAX_LEVELS)]
    last = chain[-1]["id"]
    with pytest.raises(ValueError):
        TREE.check("new", last, chain + [{"id": "new"}])
    TREE.check("new", chain[-2]["id"], chain + [{"id": "new"}])
    with pytest.raises(ValueError):                                          # "new" brings a part of its own
        TREE.check("new", chain[-2]["id"], chain + [{"id": "new"}, {"id": "part", "parent_project": "new"}])


def test_staff_create_a_part_directly(env):
    r = env["client"].post("/api/projects", headers=H, json={"id": "board", "title": "B", "customer_org": "Org", "parent_project": "wheel"})
    assert r.status_code == 200 and r.json()["parent_project"] == "wheel"
    r = env["client"].post("/api/projects", headers=H, json={"id": "lost", "title": "B", "customer_org": "Org", "parent_project": "nowhere"})
    assert r.status_code == 422 and store.get_project("lost") is None


def test_a_customer_neither_moves_a_project_nor_learns_of_a_parent_he_cannot_open(env):
    assert _put(env, "wheel", "car").status_code == 200
    store.mutate_project("wheel", lambda d: d["members"].append({"email": "customer@example.test", "role": "owner"}))
    env["who"].update(email="customer@example.test", role="user")
    r = env["client"].get("/api/projects/wheel", headers=H)
    assert r.status_code == 200 and "parent_project" not in r.json() and '"car"' not in r.text
    assert _put(env, "wheel", None).status_code == 403
    store.mutate_project("car", lambda d: d["members"].append({"email": "customer@example.test", "role": "customer"}))
    assert env["client"].get("/api/projects/wheel", headers=H).json()["parent_project"] == "car"
