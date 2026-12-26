"""The body of a request without a sign-in is short (``body_limit``); the list of a refused body is short too (``api_errors``)."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim import api_errors, auth, body_limit

OPEN = "/api/support/chat"


@pytest.fixture()
def client(monkeypatch):
    from motor_ai_sim.api import app
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    monkeypatch.setattr(body_limit, "MAX_OPEN_BODY", 20_000)
    monkeypatch.setattr(body_limit, "_signed_in", lambda scope: b"Bearer person" in dict(scope["headers"]).get(b"authorization", b""))
    return TestClient(app, raise_server_exceptions=False)


def _scope(method: str, path: str, **headers) -> dict:
    return {"type": "http", "method": method, "path": path,
            "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]}


@pytest.mark.parametrize("method, path, expected", [
    ("POST", "/api/support/chat", body_limit.MAX_OPEN_BODY),
    ("POST", "/api/auth/login", body_limit.MAX_OPEN_BODY),
    ("POST", "/api/peer/mail", body_limit.MAX_PEER_BODY),
    ("GET", "/api/health", None),                       # nothing to read
    ("POST", "/api/geometry/build", None),              # the role gate answers first
    ("POST", "/oauth/register", None),                  # not under /api: its own limit
])
def test_which_addresses_have_a_limit(monkeypatch, method, path, expected):
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    assert body_limit.limit_for(_scope(method, path)) == expected


def test_a_file_is_not_measured_here(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    assert body_limit.limit_for(_scope("POST", OPEN, content_type="multipart/form-data; boundary=x")) is None


def test_a_long_body_without_a_sign_in_is_refused_and_a_short_one_is_read(client):
    long = client.post(OPEN, content=json.dumps([{}] * 20_000), headers={"Content-Type": "application/json"})
    assert long.status_code == 413 and long.json()["code"] == "http.413"
    short = client.post(OPEN, content=json.dumps([{}] * 10), headers={"Content-Type": "application/json"})
    assert short.status_code == 422                     # read, and not a question


def test_a_body_without_a_declared_length_is_counted_as_it_comes(client):
    def parts():
        for _ in range(40):
            yield b" " * 1000
    r = client.post(OPEN, content=parts(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_a_signed_in_person_sends_a_long_conversation(client):
    r = client.post(OPEN, content=json.dumps([{}] * 20_000), headers={"Content-Type": "application/json", "Authorization": "Bearer person"})
    assert r.status_code != 413


def test_a_refused_body_is_listed_and_not_sent_back(client):
    r = client.post(OPEN, content=json.dumps(["x" * 5000]), headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and len(r.content) < 1500
    detail = r.json()["detail"]
    assert detail and all(set(d) == {"type", "loc", "msg"} for d in detail) and detail[0]["loc"][0] == "body"


def test_a_long_list_of_problems_is_cut():
    from fastapi import Body, FastAPI
    app = FastAPI()
    api_errors.install(app)

    @app.post("/x")
    def x(rows: list[int] = Body(...)):
        return rows
    r = TestClient(app).post("/x", json=["a"] * 500)
    assert r.status_code == 422 and len(r.json()["detail"]) == api_errors.MAX_LISTED
