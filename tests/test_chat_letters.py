"""The letter the chat asks for: a fixed text, once per id, within the limits, and an answer that says nothing about the address."""
from __future__ import annotations

import hashlib
import re
import json
import secrets
import time
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import admin_audit as AA, auth_email as E, chat_calls as CC, chat_letters as L, users as U
from motor_ai_sim.regions import relay as RL
from motor_ai_sim.routes import chat_integration as CI

KEY = "k" * 40
PATH = "/api/integrations/chat/letters"
KNOWN, AGENT = "known@example.test", "agent@example.test"


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.delenv("ADMIN_AUDIT_FILE", raising=False)
    monkeypatch.setenv("MOTRES_CHAT_CALLS_SECRET", KEY)
    U.create_user(KNOWN, "Correct-horse-9-battery", name="Known", role="user")
    U.create_agent_user(AGENT)
    CC.reset_seen()
    app = FastAPI()
    app.include_router(CI.router)
    c = TestClient(app)
    c.out, c.dir = [], tmp_path
    monkeypatch.setattr(E, "deliver", c.out.append)
    yield c
    CC.reset_seen()


def letter(**kw):
    return {"letter_id": str(uuid.uuid4()), "project": "Pilot board", "invited_by": "Ann Example", "email": "new@example.test", **kw}


def call(web, d, *, key=KEY, n=None):
    raw, ts = json.dumps({**d, "n": n or secrets.token_urlsafe(18)}).encode(), str(int(time.time()))
    return web.post(PATH, content=raw, headers={
        CC.H_TS: ts, CC.H_SIG: CC.signature(key, "POST", PATH, ts, hashlib.sha256(raw).hexdigest())})


def template(web, query=None):
    target, ts = PATH + "/template?" + (query or "n=" + secrets.token_urlsafe(18)), str(int(time.time()))
    return web.get(target, headers={CC.H_TS: ts, CC.H_SIG: CC.signature(KEY, "GET", target, ts, hashlib.sha256(b"").hexdigest())})


def test_the_letter_as_the_person_gets_it(web):
    d = letter(project="Плата {email} 80 V", email="New.One@example.test")
    r = call(web, d)
    assert r.status_code == 200 and r.json() == {"letter_id": d["letter_id"], "status": "accepted"}
    assert r.headers["cache-control"] == "no-store"
    msg, = web.out
    assert msg["To"] == "New.One@example.test" and not msg["Cc"] and not msg["Bcc"] and not msg.is_multipart()
    assert msg["Subject"] == 'Invitation to the project "Плата {email} 80 V" in AeroStator Chat / 邀请您加入 AeroStator Chat 项目“Плата {email} 80 V”'
    assert msg.get_content() == (
        'Hello,\n\nAnn Example invites you to the project "Плата {email} 80 V" in AeroStator Chat.\n\n'
        "Open the chat: https://chat.aerostator.com\n"
        "Sign in with your AeroStator account or with Google, using this e-mail address: New.One@example.test\n"
        'No AeroStator account yet? Press "Sign in with AeroStator", then "Create account", and register with the same address.\n\n'
        "If you did not expect this letter, you can ignore it.\n\n"
        "您好，\n\nAnn Example 邀请您加入 AeroStator Chat 中的项目“Плата {email} 80 V”。\n\n"
        "打开聊天： https://chat.aerostator.com\n"
        "请使用此邮箱地址，通过您的 AeroStator 账户或 Google 登录：New.One@example.test\n"
        "还没有 AeroStator 账户？请点击“使用 AeroStator 登录”，然后点击“创建账户”，并使用同一邮箱地址注册。\n\n"
        "如果您没有预料到这封邮件，可以忽略它。\n\nAeroStator Chat\n")
    # one link, the chat's, once in each language; nothing else a mail program would turn into one
    assert re.findall(r"https?://\S+", msg.get_content()) == ["https://chat.aerostator.com"] * 2
    assert not L._LINK.search(msg.get_content().replace("https://chat.aerostator.com", ""))


def test_the_template_is_the_text_that_is_sent(web):
    t = template(web).json()
    assert call(web, letter()).status_code == 200
    names = {"project": "Pilot board", "invited_by": "Ann Example", "email": "new@example.test"}
    assert t["text"].format(**names) == web.out[0].get_content() and t["subject"].format(**names) == web.out[0]["Subject"]
    assert t["url"] == "https://chat.aerostator.com" and sorted(t["fields"]) == sorted(names)
    assert template(web, "n=" + "a" * 20 + "&x=1").status_code == 422


def test_only_the_chat_may_ask(web, monkeypatch):
    assert call(web, letter(), key="x" * 40).json() == {"error": "bad_signature"}
    assert call(web, letter(), n="b" * 20).status_code == 200 and call(web, letter(), n="b" * 20).json() == {"error": "replay"}
    monkeypatch.delenv("MOTRES_CHAT_CALLS_SECRET")
    assert call(web, letter()).status_code == 404 and template(web).status_code == 404
    assert len(web.out) == 1


@pytest.mark.parametrize("bad, code", [
    ({"note": "hi"}, "bad_request"), ({"letter_id": "7"}, "bad_request"), ({"letter_id": 7}, "bad_request"), ({"project": ""}, "bad_request"),
    ({"project": "a\nBcc: x@example.test"}, "bad_request"), ({"project": "a‮b"}, "bad_request"), ({"project": "x" * 201}, "bad_request"),
    ({"invited_by": "a\r\nb"}, "bad_request"), ({"invited_by": " a"}, "bad_request"), ({"project": "see https://x.example"}, "link_in_name"),
    ({"project": "win at prize.com now"}, "link_in_name"), ({"invited_by": "www.prize"}, "link_in_name"),
    ({"email": "a@example.test, b@example.test"}, "bad_email"), ({"email": "A <a@example.test>"}, "bad_email"), ({"email": "a@b"}, "bad_email"),
    ({"email": "a@example.test\nBcc: b@example.test"}, "bad_email")])
def test_what_is_refused(web, bad, code):
    r = call(web, letter(**bad))
    assert (r.status_code, r.json()) == (422, {"error": code}) and web.out == []


@pytest.mark.parametrize("name", ["L90-2x3ph rev.B", "80 mm / 14 p, v2.1", "Müller & Co. <R&D>", "电机 28"])
def test_ordinary_names_pass(web, name):
    assert call(web, letter(project=name)).status_code == 200 and name in web.out[0].get_content()


def test_a_missing_field_and_a_large_body(web):
    d = letter()
    del d["invited_by"]
    assert call(web, d).status_code == 422
    assert call(web, letter(project="x" * 9000)).status_code == 413


def test_one_id_is_one_letter(web):
    d = letter()
    first, again = call(web, d), call(web, d)
    assert first.json() == again.json() and again.status_code == 200 and len(web.out) == 1
    r = call(web, {**d, "project": "Another"})
    assert (r.status_code, r.json()) == (409, {"error": "id_reused"}) and len(web.out) == 1


def test_a_failed_letter_may_be_asked_for_again(web, monkeypatch):
    d = letter()

    def down(_msg):
        raise OSError("mail server away")
    monkeypatch.setattr(E, "deliver", down)
    for _ in range(4):                                   # nothing went out, so nothing is counted
        r = call(web, d)
        assert (r.status_code, r.json()) == (502, {"error": "mail_failed"})
    monkeypatch.setattr(E, "deliver", web.out.append)
    assert call(web, d).status_code == 200 and call(web, d).status_code == 200 and len(web.out) == 1


def test_a_letter_on_its_way_is_not_sent_twice(web, monkeypatch):
    d, seen = letter(), []

    def slow(_msg):
        seen.append(call(web, d))
    monkeypatch.setattr(E, "deliver", slow)
    assert call(web, d).status_code == 200
    assert seen[0].status_code == 503 and seen[0].json() == {"error": "in_progress"} and seen[0].headers["retry-after"] == "30"


def test_three_a_day_to_one_address(web):
    d = letter()
    for x in (d, letter(), letter(email="NEW@example.test")):
        assert call(web, x).status_code == 200
    r = call(web, letter())
    assert (r.status_code, r.json()) == (429, {"error": "too_many"}) and 86000 < int(r.headers["retry-after"]) <= 86401
    assert call(web, d).status_code == 200 and call(web, letter(email="other@example.test")).status_code == 200
    assert len(web.out) == 4
    assert L.send(letter(), now=time.time() + L.DAY_S + 1)["status"] == "accepted"


def test_sixty_a_day_in_all(web):
    now = time.time()
    for i in range(60):
        L.send(letter(email=f"p{i}@example.test"), now=now + i)
    with pytest.raises(L.Refused) as e:
        L.send(letter(email="last@example.test"), now=now + 100)
    assert e.value.code == "too_many" and e.value.retry_after == L.DAY_S - 100 + 1
    L.send(letter(email="last@example.test"), now=now + 100 + e.value.retry_after)
    assert len(web.out) == 61


def test_the_answer_says_nothing_about_the_address(web):
    (web.dir / "mail_do_not_write.txt").write_text("# asked not to be written to\nquiet@example.test  # 2026\n@quiet.test\n", encoding="utf-8")
    seen = {}
    for who in (KNOWN, "stranger@example.test", AGENT, "Quiet@example.test", "any@quiet.test"):
        d = letter(email=who)
        r = [call(web, x) for x in (d, d, letter(email=who), letter(email=who), letter(email=who))]
        seen[who] = [(x.status_code, x.json().get("status") or x.json()["error"]) for x in r]
    assert len({json.dumps(v) for v in seen.values()}) == 1 and seen[KNOWN][-1] == (429, "too_many")
    assert {str(m["To"]) for m in web.out} == {KNOWN, "stranger@example.test"}


def test_a_list_that_cannot_be_read_stops_the_letter(web):
    (web.dir / "mail_do_not_write.txt").write_bytes(b"\xff\xfe\xff")
    d = letter()
    r = call(web, d)
    assert (r.status_code, r.json()) == (503, {"error": "unavailable"}) and web.out == []
    (web.dir / "mail_do_not_write.txt").unlink()
    assert call(web, d).status_code == 200 and len(web.out) == 1


def test_what_stays_behind(web):
    d = letter()
    assert call(web, d).status_code == 200
    kept = (web.dir / ".chat_letters.json").read_text(encoding="utf-8")
    assert d["letter_id"] in kept and not any(d[k] in kept for k in L.FIELDS)
    row, = [r for r in AA.read(50) if r["action"] == "chat.letter"]
    assert row["target"] == d["letter_id"] and row["details"] == {
        "ok": True, "error": "", "project": "Pilot board", "invited_by": "Ann Example",
        "to_sha256": hashlib.sha256(b"new@example.test").hexdigest()}
    assert "new@example.test" not in json.dumps(row)


def test_a_region_without_a_mail_server_hands_it_over(web, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(U, "_USERS_FILE", web.dir / "users.json")
    sent = []
    monkeypatch.setattr(E, "_relay", lambda: True)
    monkeypatch.setattr(RL, "send_mail", sent.append)
    L.send(letter())
    assert len(sent) == 1 and sent[0]["To"] == "new@example.test"
