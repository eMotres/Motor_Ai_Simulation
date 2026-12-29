"""The menu beside a room of the chat, project | production: who gets which pages, and that the factory never learns a project's id or title."""
from __future__ import annotations

import hashlib
import json
import secrets
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import agent_keys, chat_calls as CC, sessions as S, users as U
from motor_ai_sim.development import store
from motor_ai_sim.production import store as PS
from motor_ai_sim.routes import chat_integration as CI

KEY = "k" * 40
PATH = "/api/integrations/chat/projects/productions"
ADMIN, ENG, OTHER_ENG, CUST, FACTORY, FACTORY2, OUT = (x + "@example.test" for x in ("admin", "eng", "eng2", "cust", "factory", "factory2", "out"))
A, B, STAND, ALIEN = ("Die one", "L12"), ("Die one", "L20"), ("Stand", "R1"), ("Die two", "M1")
PROJECT, TITLE = "secret-customer-drone", "Secret Customer drone"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_keys, "_config_dir", lambda: tmp_path)
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(S, "_SESSIONS_FILE", tmp_path / ".sessions.json")
    for name, value in (("AUTH_SECRET", "a" * 64), ("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects")), ("MOTRES_CHAT_CALLS_SECRET", KEY),
                        ("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production")), ("MOTRES_OBJECT_REGISTRY_ROOT", str(tmp_path / "registry")),
                        ("MOTRES_REGION_DIRECTORY_FILE", str(tmp_path / "region_directory.json"))):
        monkeypatch.setenv(name, value)
    for name in ("MOTRES_REGION", "MOTRES_REGION_GUARD"):
        monkeypatch.delenv(name, raising=False)
    CC.reset_seen()
    sub = {}
    for email, role in ((ADMIN, "admin"), (ENG, "engineer"), (OTHER_ENG, "engineer"), (CUST, "user"), (FACTORY, "oem"), (FACTORY2, "oem"), (OUT, "user")):
        U.create_user(email, "Correct-horse-9-battery", name="N " + email.split("@")[0], role=role)
        U.mark_verified(email)
        sub[email] = U.ensure_account_id(email)
    link = lambda p: {"die": p[0], "config": p[1]}                                     # noqa: E731
    store.create_project({"id": PROJECT, "title": TITLE, "status": "spec", "created_at": "t", "updated_at": "t", "owner_engineer": ENG,
                          "linked_motors": [link(A), link(B), link(("Die one", "no production"))], "linked_productions": [link(STAND)],
                          "members": [{"email": CUST, "role": "customer"}, {"email": ENG, "role": "engineer"}]})
    for (die, config), members in ((A, [FACTORY]), (B, [FACTORY, FACTORY2]), (STAND, []), (ALIEN, [FACTORY])):
        PS.mutate_file(die, config, "production.json", lambda d, die=die, config=config, members=members: d.update(
            die=die, config=config, title={"en": TITLE}, members=[{"email": m, "role": "oem"} for m in members]))
    app = FastAPI()
    app.include_router(CI.router)
    c = TestClient(app)
    c.sub = sub
    yield c
    CC.reset_seen()


def ask(c, who=None, *, key=KEY, path=PATH, **body):
    d = {"n": secrets.token_urlsafe(18), **({"project": PROJECT} if path == PATH else {}), **({"person": c.sub.get(who, who)} if who else {}), **body}
    raw, ts = json.dumps(d).encode(), str(int(time.time()))
    return c.post(path, content=raw, headers={CC.H_TS: ts, CC.H_SIG: CC.signature(key, "POST", path, ts, hashlib.sha256(raw).hexdigest())})


def pages(r):
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    d = r.json()
    assert set(d) == {"project", "productions"} and all(set(p) == {"die", "config"} for p in d["productions"])
    return d["project"], [(p["die"], p["config"]) for p in d["productions"]]


def test_everybody_gets_what_the_pages_would_open(env):
    assert pages(ask(env, ADMIN)) == (True, [A, B, STAND])
    assert pages(ask(env, ENG)) == (True, [A, B, STAND])
    assert pages(ask(env, OTHER_ENG)) == (True, [])                # may read projects, is a member of neither
    assert pages(ask(env, CUST)) == (True, [])                     # a customer never sees the production
    assert pages(ask(env, FACTORY)) == (False, [A, B])             # its own, not the one of another project
    assert pages(ask(env, FACTORY2)) == (False, [B])
    assert pages(ask(env, OUT)) == (False, [])


def test_the_factory_never_gets_the_id_or_the_title_of_a_project(env):
    for who in (FACTORY, FACTORY2):
        said = ask(env, who).text.lower()
        assert PROJECT not in said and TITLE.lower() not in said and "customer" not in said


def test_the_answer_agrees_with_the_gate_of_the_production_page(env):
    from starlette.requests import Request
    from fastapi import HTTPException
    from motor_ai_sim import auth, model3d
    from motor_ai_sim.production import access as PA

    def opens(email, production):
        request = Request({"type": "http", "headers": [(b"authorization", f"Bearer {U.issue_token(email)}".encode())]})
        try:
            PA.require_reader(request, *production)
            return True
        except HTTPException as e:
            assert e.status_code in (403, 404)
            return e.status_code == 403                             # the page opens and asks for the signature of the NDA
    assert auth and model3d
    for who in (ADMIN, ENG, OTHER_ENG, CUST, FACTORY, FACTORY2, OUT):
        assert pages(ask(env, who))[1] == [p for p in (A, B, STAND) if opens(who, p)], who


def test_a_right_that_is_gone_is_gone_at_once(env):
    PS.mutate_file(*A, "production.json", lambda d: d.update(members=[]))
    assert pages(ask(env, FACTORY)) == (False, [B])
    store.mutate_project(PROJECT, lambda p: p.update(linked_motors=[]))
    assert pages(ask(env, FACTORY)) == (False, [])


def test_an_unknown_project_answers_like_a_strange_one(env):
    for name in ("no-such-project", "../x", "UPPER"):
        assert ask(env, ADMIN, project=name).json() == ask(env, OUT).json() == {"project": False, "productions": []}


def test_by_the_address_until_the_single_sign_in(env):
    assert pages(ask(env, email=FACTORY)) == (False, [A, B])
    assert ask(env, email="nobody@example.test").status_code == 403


def test_refusals(env, monkeypatch):
    err = lambda r: (r.status_code, r.json()["error"])                                  # noqa: E731
    assert err(ask(env, ADMIN, key="x" * 40)) == (401, "bad_signature")
    assert err(ask(env, "unknown-sub")) == (403, "no_person")
    U.update_user(FACTORY, disabled=True)
    assert err(ask(env, FACTORY)) == (403, "no_person")
    for bad in ({"project": ""}, {"project": 7}, {"project": "x" * 200}, {"extra": 1}, {"email": ADMIN}):
        assert err(ask(env, ADMIN, **bad)) == (422, "bad_request"), bad
    assert err(ask(env)) == (422, "bad_request")
    monkeypatch.delenv("MOTRES_CHAT_CALLS_SECRET")
    assert err(ask(env, ADMIN)) == (404, "not_found")


def test_the_link_on_a_production_finds_the_room_among_the_persons_own(env):
    OF = "/api/integrations/chat/projects/of-production"
    store.create_project({"id": "another", "title": "Another", "status": "spec", "created_at": "t", "updated_at": "t", "linked_motors": [], "members": []})
    find = lambda who, p, projects: ask(env, who, path=OF, die=p[0], config=p[1], projects=projects).json()   # noqa: E731
    for who in (ADMIN, ENG, FACTORY):
        assert find(who, A, ["another", PROJECT]) == {"project": PROJECT}
    assert find(FACTORY, ("die ONE", "l12"), [PROJECT]) == {"project": PROJECT}
    assert find(FACTORY, A, ["another"]) == find(FACTORY, A, []) == {"project": None}      # the project is not said: this person has no room of it
    assert find(FACTORY2, A, [PROJECT]) == find(CUST, A, [PROJECT]) == find(OUT, A, [PROJECT]) == {"project": None}
    assert find(FACTORY, ALIEN, [PROJECT]) == find(ADMIN, ("no", "such"), [PROJECT, "no-such"]) == {"project": None}
    for bad in ({"projects": PROJECT}, {"projects": [7]}, {"projects": ["x"] * 201}, {"die": ""}):
        assert ask(env, ADMIN, path=OF, **{"die": "a", "config": "b", "projects": [], **bad}).status_code == 422, bad
