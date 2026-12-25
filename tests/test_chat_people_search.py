"""Suggestions in the chat: from the first letter, only for an administrator of ours, and nothing that tells anybody else why it is empty."""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, chat_calls as CC, chat_people as P, users as U
from motor_ai_sim.regions import store as RS
from motor_ai_sim.routes import chat_integration as CI

KEY = "k" * 40
PATH = "/api/integrations/chat/people/search"
PW = "Correct-horse-9-battery"
ADMIN = "root@example.test"
PEOPLE = {"ann@example.test": "Ann Example", "bob@example.test": "Bob Annesley", "zed@example.test": "José Pérez-Lindt",
          "ivan@example.test": "Иван Петров", "fedor@example.test": "Фёдор Йорк", "wang@example.test": "王小明",
          "li@example.test": "李 雷", "nameless@example.test": "", "annex@example.test": "Carl Third"}


def _edit(email, **kw):
    d = U._load()
    d[email].update(kw)
    U._save(d)


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", set())
    monkeypatch.setenv("MOTRES_CHAT_CALLS_SECRET", KEY)
    monkeypatch.setattr(U, "_apply_pw", lambda rec, password: rec.update(has_password=True))
    U.create_user(ADMIN, PW, name="Main Person", role="admin")
    for email, name in PEOPLE.items():
        U.create_user(email, PW, name=name, role="user")
    CC.reset_seen()
    P.PER_PERSON.reset_all()
    app = FastAPI()
    app.include_router(CI.router)
    c = TestClient(app)
    c.admin = U.ensure_account_id(ADMIN)
    yield c
    CC.reset_seen()
    P.PER_PERSON.reset_all()


def call(web, q="a", person=None, *, key=KEY, n=None, **extra):
    d = {"q": q, "n": n or secrets.token_urlsafe(18), **extra}
    if "email" not in d or person is not None:
        d["person"] = web.admin if person is None else person
    raw, ts = json.dumps(d).encode(), str(int(time.time()))
    return web.post(PATH, content=raw, headers={
        CC.H_TS: ts, CC.H_SIG: CC.signature(key, "POST", PATH, ts, hashlib.sha256(raw).hexdigest())})


def found(web, q, person=None):
    r = call(web, q, person)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store" and set(r.json()) == {"people"}
    assert all(set(p) == {"name", "email"} for p in r.json()["people"])
    return [p["email"].split("@")[0] for p in r.json()["people"]]


def test_from_the_first_letter_by_name_family_name_or_address(web):
    assert call(web, "ann e").json() == {"people": [{"name": "Ann Example", "email": "ann@example.test"}]}
    assert found(web, "a") == ["ann", "annex", "bob"]              # whole name or address first, then the family name
    assert found(web, "ANN") == ["ann", "annex", "bob"]
    assert found(web, "nameless") == ["nameless"] and call(web, "nameless").json()["people"][0]["name"] == ""
    assert found(web, "ann@example.test") == ["ann"]
    assert found(web, "nn") == [] and found(web, "example.test") == [] and found(web, "@") == [] and found(web, "-") == []


def test_words_in_any_order_and_without_marks(web):
    assert found(web, "lindt jose") == found(web, " Pérez-L ") == found(web, "PEREZ") == ["zed"]
    assert found(web, "jose bob") == []


def test_cyrillic_and_chinese_names(web):
    assert found(web, "и") == ["ivan", "fedor"]                    # Й is compared as И
    assert found(web, "ПЕТ") == found(web, "пет ив") == ["ivan"]
    assert found(web, "федор") == found(web, "Фёд") == ["fedor"]
    assert found(web, "王") == found(web, "小明") == found(web, "王小") == ["wang"]
    assert found(web, "李雷") == found(web, "雷") == found(web, "李 雷") == ["li"]


def test_never_more_than_eight(web):
    for i in range(12):
        U.create_user(f"q{i:02}@example.test", PW, name="Quill Same", role="user")
    assert found(web, "q") == [f"q{i:02}" for i in range(8)]


def test_only_accounts_in_order(web, monkeypatch):
    U.create_agent_user("ann-agent@example.test", name="Ann Robot")
    U.create_user("ann-off@example.test", PW, name="Ann Off")
    U.update_user("ann-off@example.test", disabled=True)
    U.create_user("ann-new@example.test", PW, name="Ann New")
    _edit("ann-new@example.test", email_verified=False)
    U.create_user("ann-us@example.test", PW, name="Ann Us")
    _edit("ann-us@example.test", home_region="us")
    U.create_user("ann-gone@example.test", PW, name="Ann Gone")
    assert "ann-gone" in found(web, "ann")
    U.delete_user("ann-gone@example.test")
    assert found(web, "ann") == ["ann", "annex", "bob"]
    # an account that both regions name as their own belongs to nobody until that is settled
    monkeypatch.setattr(RS, "region_of_peer_entry", lambda e: "us" if e == "annex@example.test" else None)
    assert found(web, "ann") == ["ann", "bob"]


def _person(email, role="user", **kw):
    U.create_user(email, PW, name="Some One", role=role)
    sub = U.ensure_account_id(email)
    _edit(email, **kw)
    return sub


def test_only_an_administrator_gets_people(web, monkeypatch):
    engineer, oem = _person("eng@example.test", "engineer"), _person("oem@example.test", "oem")
    others = [_person("plain@example.test"), engineer, oem, _person("off@example.test", "admin", disabled=True),
              _person("new@example.test", "admin", email_verified=False), _person("far@example.test", "admin", home_region="us"),
              _person("given@example.test", "admin", password_set_by_admin=True), _person("bot@example.test", "admin", kind="agent"),
              "nobody", ADMIN]
    nothing = call(web, "no such name")
    for sub in others:
        r = call(web, "ann", sub)
        assert (r.status_code, r.content, sorted(r.headers.items())) == (200, nothing.content, sorted(nothing.headers.items())), sub
    # the list of administrators of the server raises a person, never a factory account
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"eng@example.test", "oem@example.test"})
    assert found(web, "bob", engineer) == ["bob"] and found(web, "bob", oem) == []


def test_by_the_address_until_the_single_sign_in_is_on(web):
    _person("plain@example.test")
    _person("off@example.test", "admin", disabled=True)
    _person("bot@example.test", "admin", kind="agent")
    nothing = call(web, "no such name").content
    assert call(web, "bob", email=ADMIN).content == call(web, "bob", email=" Root@Example.TEST ").content == call(web, "bob").content != nothing
    for email in ("plain@example.test", "off@example.test", "bot@example.test", "stranger@example.test", web.admin):
        assert (call(web, "bob", email=email).status_code, call(web, "bob", email=email).content) == (200, nothing), email
    assert call(web, "bob", web.admin, email=ADMIN).status_code == 422                  # one of the two
    assert call(web, "bob", email="").status_code == call(web, "bob", email=None).status_code == 422


def test_everybody_costs_the_same_reads(web, monkeypatch):
    plain, reads = _person("plain@example.test"), []
    load, peer = U._load, RS.region_of_peer_entry
    monkeypatch.setattr(U, "_load", lambda: reads.append("accounts") or load())
    monkeypatch.setattr(RS, "region_of_peer_entry", lambda e: reads.append("peer") or peer(e))
    seen = []
    for sub in (web.admin, plain, "nobody"):
        reads.clear()
        call(web, "ann", sub)
        seen.append(list(reads))
    assert seen[0] == seen[1] == seen[2] and seen[0].count("accounts") == 1


def test_the_log_says_who_and_how_many_and_nothing_else(web, caplog):
    plain = _person("plain@example.test")
    with caplog.at_level(logging.DEBUG, logger="motor_ai_sim"):
        for sub in (web.admin, plain, "typed-by-a-stranger"):
            call(web, "annes", sub)
        call(web, "annes", email=ADMIN)
        call(web, "annes", email="stranger@example.test")
    assert [r.getMessage() for r in caplog.records if r.name.startswith("motor_ai_sim")] == [
        f"chat people search: person {web.admin}, found 1", f"chat people search: person {plain}, found 0",
        "chat people search: person unknown, found 0", f"chat people search: person {web.admin}, found 1",
        "chat people search: person unknown, found 0"]


def test_an_administrator_without_an_id_gets_one_for_the_log(web, caplog):
    U.create_user("second@example.test", PW, name="Second Main", role="admin")
    U.create_user("plain@example.test", PW, name="Some One")
    with caplog.at_level(logging.INFO, logger="motor_ai_sim.chat_people"):
        for email in ("second@example.test", "plain@example.test", "second@example.test"):
            call(web, "annes", email=email)
    sub = U._load()["second@example.test"]["account_id"]
    assert [r.getMessage() for r in caplog.records if r.name == "motor_ai_sim.chat_people"] == [
        f"chat people search: person {sub}, found 1", "chat people search: person unknown, found 0", f"chat people search: person {sub}, found 1"]
    assert not U._load()["plain@example.test"].get("account_id")


@pytest.mark.parametrize("q", ["", "   ", "a" * 65, "a\nb", "a\u0000", chr(0xD800), None, 7, ["a"]])
def test_what_cannot_be_typed_is_refused(web, q):
    r = call(web, q)
    assert (r.status_code, r.json()) == (422, {"error": "bad_request"})


def test_only_the_fields_of_the_contract(web):
    assert call(web, "a", agent="helper").status_code == 422
    assert call(web, "a", "").status_code == call(web, "a", "x" * 255).status_code == call(web, "a", 5).status_code == 422
    assert call(web, "a", note="x" * 5000).json() == {"error": "too_large"}
    assert found(web, "b" * 64) == []


def test_only_the_chat_may_ask_and_only_once(web, monkeypatch):
    assert call(web, key="x" * 40).json() == {"error": "bad_signature"}
    n = secrets.token_urlsafe(18)
    assert call(web, n=n).status_code == 200
    assert (call(web, n=n).status_code, call(web, n=n).json()) == (401, {"error": "replay"})
    monkeypatch.delenv("MOTRES_CHAT_CALLS_SECRET")
    assert call(web).status_code == 404


def test_the_number_of_calls_is_limited_per_person(web):
    plain = _person("plain@example.test")
    codes = [call(web, "a", plain).status_code for _ in range(P.PER_PERSON.max_hits + 1)]
    assert codes == [200] * P.PER_PERSON.max_hits + [429]
    r = call(web, "a", plain)
    assert r.json() == {"error": "too_many"} and r.headers["retry-after"] == str(P.RETRY_S) and r.headers["cache-control"] == "no-store"
    assert found(web, "bob") == ["bob"]                            # somebody else types on


def test_accounts_that_cannot_be_read(web):
    U._USERS_FILE.write_text("{", encoding="utf-8")
    assert (call(web).status_code, call(web).json()) == (503, {"error": "unavailable"})
