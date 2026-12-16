"""A refused filing is said in the answer (owner 2026-11-30): ``recorded: false`` + ``not_recorded`` + ``X-Not-Recorded``; a normal answer is untouched."""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from motor_ai_sim import duty_results as dr
from motor_ai_sim import run_recording as rr
from motor_ai_sim import takes
from motor_ai_sim import workspace as W
from motor_ai_sim.not_recorded import NotRecordedMiddleware

DIE, CFG = "Generic Die 1", "L50"


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)
    a = FastAPI()
    a.add_middleware(NotRecordedMiddleware)

    def _as(email):
        own = tmp_path / "ws" / email
        own.mkdir(parents=True, exist_ok=True)
        return W.use_workspace(W.Workspace(id="t." + email, email=email, root=own, shared_root=tmp_path))

    @a.get("/plain")
    def plain():
        return {"answer": 42}

    @a.get("/solve/{email}")
    def solve(email: str, tid: str = ""):                            # a solve that files its result (in the threadpool, like a real route); tid = the X-Take-Id
        tok = takes.set_request_take_id(tid)
        try:
            with _as(email), dr.using_store(dr.shared_store_path()):
                ok = dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 90.0})
        finally:
            takes.reset_request_take_id(tok)
        return {"answer": 42, "ok": ok}

    @a.get("/text")
    def text():
        rr.note_not_recorded({"code": "take_required", "message": "m", "holder": None})
        return PlainTextResponse("not json")

    @a.get("/boom")
    def boom():
        rr.note_not_recorded({"code": "take_required", "message": "m", "holder": None})
        raise RuntimeError("x")
    return a


def test_a_normal_answer_is_untouched(app):
    r = TestClient(app).get("/plain")
    assert r.json() == {"answer": 42} and "x-not-recorded" not in r.headers


def test_a_result_the_take_rule_refused_says_so_in_the_answer_and_the_header(app, tmp_path):
    t = takes.create(DIE, CFG, "config", "agent1@example.com", "US · a", "recompute", "fp")
    r = TestClient(app).get("/solve/agent2@example.com")
    body = r.json()
    assert r.status_code == 200 and body["answer"] == 42 and body["ok"] is False                    # the solve answers
    assert body["recorded"] is False and body["not_recorded"]["code"] == "held_by" and body["not_recorded"]["holder"] == "agent1@example.com"
    assert "agent1@example.com" in body["not_recorded"]["message"] and body["not_recorded"]["message"].startswith("Result not stored")
    assert r.headers["x-not-recorded"] == "held_by" and r.headers["x-not-recorded-holder"] == "agent1@example.com"
    assert int(r.headers["content-length"]) == len(r.content)                                       # the answer was completed, the length is right
    r = TestClient(app).get("/solve/agent1@example.com")                                             # the holder's account WITHOUT the id: refused too, naming the label
    assert r.json()["not_recorded"]["code"] == "held_by" and "X-Take-Id" in r.json()["not_recorded"]["message"]
    r = TestClient(app).get("/solve/agent1@example.com?tid=" + t["id"])                              # the request that carries the id: its result IS stored, nothing said
    assert r.json()["ok"] is True and "recorded" not in r.json() and "x-not-recorded" not in r.headers


def test_a_required_take_says_take_required(app, monkeypatch):
    from motor_ai_sim.routes import family as fam
    monkeypatch.setenv("MOTRES_TAKE_ENFORCE", "all")
    monkeypatch.setattr(fam, "_is_free_new_motor", lambda die, ident: False)
    body = TestClient(app).get("/solve/agent2@example.com").json()
    assert body["not_recorded"]["code"] == "take_required" and "take the motor first" in body["not_recorded"]["message"]


def test_a_non_json_answer_gets_the_header_only_and_an_error_is_not_swallowed(app):
    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/text")
    assert r.text == "not json" and r.headers["x-not-recorded"] == "take_required"
    assert c.get("/boom").status_code == 500


def test_a_refusal_is_noted_only_inside_a_request():
    rr.note_not_recorded({"code": "take_required"})                                                  # no request: a script / a test - nothing to append to
    assert rr.not_recorded() == []
