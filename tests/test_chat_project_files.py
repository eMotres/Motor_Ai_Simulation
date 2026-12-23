"""The files of a project for the chat server: the signature, whose rights count, and that nothing opens wider than on the project page."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from urllib.parse import urlencode

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import agent_keys, auth, chat_calls as CC, display_state as DS, model3d as M, sessions as S, users as U
from motor_ai_sim.development import admin_routes, store
from motor_ai_sim.production import step_glb
from motor_ai_sim.routes import chat_integration as CI

KEY = "k" * 40
BASE = "/api/integrations/chat/projects/p1/files"
CUST, STAFF, OUT, OEM = "cust@example.test", "staff@example.test", "out@example.test", "oem@example.test"
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"


def doc(i, name, revision="", at="2026-11-01T00:00:00", **kw):
    data = b"data-" + i.encode()
    return {"id": i, "file_id": i, "name": name, "folder": "", "revision": revision, "size": len(data), "uploaded_at": at,
            "sha256": hashlib.sha256(data).hexdigest(), "uploader": STAFF, "internal": False, "price_restricted": False, **kw}


DOCS = [doc("a" * 32, "gerber.zip", "A", "2026-10-01T00:00:00"), doc("b" * 32, "gerber.zip", "B"),
        doc("c" * 32, "notes.pdf", internal=True), doc("d" * 32, "quote.pdf", price_restricted=True),
        doc("e" * 32, "old.pdf", archived=True)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_keys, "_config_dir", lambda: tmp_path)
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(S, "_SESSIONS_FILE", tmp_path / ".sessions.json")
    monkeypatch.setenv("AUTH_SECRET", "a" * 64)
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("MOTRES_OBJECT_REGISTRY_ROOT", str(tmp_path / "registry"))
    monkeypatch.setenv("MOTRES_REGION_DIRECTORY_FILE", str(tmp_path / "region_directory.json"))
    monkeypatch.setenv("CAD_DOWNLOAD_LOG", str(tmp_path / "downloads.jsonl"))
    monkeypatch.setenv("MOTRES_CHAT_CALLS_SECRET", KEY)
    for v in ("MOTRES_REGION", "MOTRES_REGION_GUARD"):
        monkeypatch.delenv(v, raising=False)
    CC.reset_seen()
    sub = {}
    for email, role in ((CUST, "user"), (STAFF, "admin"), (OUT, "user"), (OEM, "oem")):
        U.create_user(email, "Correct-horse-9-battery", name="N " + email.split("@")[0], role=role)
        U.mark_verified(email)
        sub[email] = U.ensure_account_id(email)
    store.create_project({"id": "p1", "title": "Board", "customer_org": "Org", "status": "spec", "created_at": "t", "updated_at": "t",
                          "owner_engineer": STAFF, "linked_motors": [], "notes": "", "pending_invites": [], "chat_linked": True,
                          "members": [{"email": CUST, "role": "customer"}, {"email": OEM, "role": "customer"},
                                      {"email": STAFF, "role": "engineer"}]})
    store.mutate_documents("p1", lambda rows: rows.extend(dict(d) for d in DOCS))
    for d in DOCS:
        path = store.path_for("p1") / "documents" / d["id"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"data-" + d["id"].encode())
    monkeypatch.setattr(store, "read_document_file", lambda pid, fid: store.path_for(pid) / "documents" / fid)
    model = tmp_path / "m.step"
    model.write_bytes(STEP)
    rows = [{"id": "1" * 32, "name": "motor.step", "revision": "A", "size": len(STEP), "sha256": hashlib.sha256(STEP).hexdigest(),
             "uploaded_at": "2026-11-05T00:00:00", "uploader": STAFF, "visible_to_customer": True},
            {"id": "2" * 32, "name": "hidden.step", "revision": "A", "size": len(STEP), "sha256": "0" * 64,
             "uploaded_at": "2026-11-05T00:00:00", "uploader": STAFF, "visible_to_customer": False}]
    monkeypatch.setattr(CI.PM, "load_rows", lambda pid: [dict(r) for r in rows])
    monkeypatch.setattr(CI.PM, "_file_path", lambda pid, mid: model)
    monkeypatch.setattr(M, "can_download", lambda ident, rec=None: bool(ident.get("is_admin")))
    labels = []
    monkeypatch.setattr(step_glb, "glb_for_step", lambda path, fid, cache, timeout=0, *, labels=False, _l=labels: (_l.append(labels), b"glTF-x")[1])
    app = FastAPI()
    app.include_router(CI.router)
    app.include_router(admin_routes.router)
    c = TestClient(app)
    c.sub, c.tmp, c.labels = sub, tmp_path, labels
    yield c
    CC.reset_seen()


def call(c, who=CUST, path=BASE, *, key=KEY, ts=None, n=None, sign_as=None, headers=None, **query):
    q = {"person": c.sub.get(who, who), "n": n or secrets.token_urlsafe(18), **query}
    target = path + "?" + urlencode(q)
    ts = str(int(time.time()) if ts is None else ts)
    sig = CC.signature(key, "GET", sign_as or target, ts, hashlib.sha256(b"").hexdigest())
    return c.get(target, headers={CC.H_TS: ts, CC.H_SIG: sig, **(headers or {})})


def names(r):
    assert r.status_code == 200, r.text
    return {f["name"] + "/" + (f["revision"] or "") for f in r.json()["files"]}


def err(r):
    assert r.headers["cache-control"] == "no-store"
    return r.status_code, r.json()["error"]


def downloads(c):
    p = c.tmp / "downloads.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


# ── the signature ────────────────────────────────────────────────────────────
def test_the_signed_text_is_the_one_of_the_contract():
    import hmac
    empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    want = hmac.new(b"s", b"chat>aerostator\nGET\n/x?a=1\n100\n" + empty.encode(), hashlib.sha256).hexdigest()
    assert CC.signature("s", "get", "/x?a=1", "100", empty) == "sha256=" + want


@pytest.mark.parametrize("value", ["", "short"])
def test_without_a_secret_nothing_answers(env, monkeypatch, value):
    monkeypatch.setenv("MOTRES_CHAT_CALLS_SECRET", value)
    assert err(call(env, key=value)) == (404, "not_found")


def test_bad_calls_are_refused(env):
    assert err(call(env, key="x" * 40)) == (401, "bad_signature")
    assert err(call(env, sign_as=BASE + "?person=other")) == (401, "bad_signature")
    assert env.get(BASE).status_code == 401
    assert err(call(env, headers={CC.H_SIG: "sha256=é".encode("latin-1")})) == (401, "bad_signature")
    now = int(time.time())
    assert err(call(env, ts=now + 400)) == (401, "stale")
    assert err(call(env, ts=now - 400)) == (401, "stale")
    assert err(call(env, n="short")) == (422, "bad_request")
    assert err(call(env, role="admin")) == (422, "bad_request")
    assert err(call(env, agent=" ")) == (422, "bad_request")


def test_one_call_is_accepted_once_and_none_from_before_the_start(env, monkeypatch):
    n = secrets.token_urlsafe(18)
    assert call(env, n=n).status_code == 200
    assert err(call(env, n=n)) == (401, "replay")
    monkeypatch.setattr(CC, "_STARTED", time.time())
    assert err(call(env, ts=int(time.time()) - 10)) == (401, "stale")
    assert call(env).status_code == 200


def test_a_repeated_field_is_refused(env):
    target = BASE + "?" + urlencode([("person", env.sub[STAFF]), ("person", env.sub[CUST]), ("n", "n" * 20)])
    ts = str(int(time.time()))
    sig = CC.signature(KEY, "GET", target, ts, hashlib.sha256(b"").hexdigest())
    assert err(env.get(target, headers={CC.H_TS: ts, CC.H_SIG: sig})) == (422, "bad_request")


# ── whose rights ─────────────────────────────────────────────────────────────
def test_the_list_is_the_persons_own(env):
    assert names(call(env)) == {"gerber.zip/A", "gerber.zip/B", "motor.step/A"}
    assert names(call(env, STAFF)) == {"gerber.zip/A", "gerber.zip/B", "notes.pdf/", "motor.step/A", "hidden.step/A"}
    assert not any("quote" in x or "old" in x for x in names(call(env, STAFF)))
    # an agent of a member of staff: neither internal documents nor hidden models
    assert names(call(env, STAFF, agent="Helper")) <= names(call(env))
    # the factory sees no 3-D model on the page either
    assert "motor.step/A" not in names(call(env, OEM))


def test_a_row_says_what_may_be_done_and_shows_no_address(env):
    r = call(env)
    rows = {(f["name"], f["revision"]): f for f in r.json()["files"]}
    assert rows[("gerber.zip", "A")]["superseded"] and not rows[("gerber.zip", "A")]["download"]
    assert rows[("gerber.zip", "B")]["download"] and not rows[("gerber.zip", "B")]["superseded"]
    assert rows[("gerber.zip", "B")]["current"] and not rows[("gerber.zip", "A")]["current"]
    assert rows[("motor.step", "A")]["current"]         # the newest of the models this person sees, a hidden one does not count
    assert rows[("motor.step", "A")]["view"] and not rows[("motor.step", "A")]["download"]
    assert "@" not in r.text and "@" not in call(env, STAFF).text


def test_who_has_no_right_to_the_project(env):
    assert err(call(env, OUT)) == (404, "no_project")
    assert err(call(env, path=BASE.replace("p1", "nope"))) == (404, "no_project")
    stranger, missing = call(env, OUT), call(env, path=BASE.replace("p1", "nope"))
    store.mutate_project("p1", lambda p: p.update(chat_linked=False))
    unlinked = call(env)
    assert stranger.content == missing.content == unlinked.content
    assert dict(stranger.headers) == dict(missing.headers) == dict(unlinked.headers)
    store.mutate_project("p1", lambda p: p.update(chat_linked=True))
    assert err(call(env, "0" * 32)) == (403, "no_person")
    assert err(call(env, "")) == (403, "no_person")
    U.update_user(CUST, disabled=True)
    assert err(call(env)) == (403, "no_person")


def test_an_unlinked_closed_or_archived_project_is_not_there(env):
    for change in ({"chat_linked": False}, {"chat_linked": True, "status": "closed"}):
        store.mutate_project("p1", lambda p: p.update(change))
        assert err(call(env, STAFF)) == (404, "no_project")
        assert err(call(env, STAFF, BASE + "/d-" + "b" * 32)) == (404, "no_project")
    store.mutate_project("p1", lambda p: p.update(status="spec"))
    assert call(env).status_code == 200
    DS.set_state(DS.object_key("project", project_id="p1"), "archived", by=STAFF)
    assert err(call(env)) == (404, "no_project")


# ── the bytes ────────────────────────────────────────────────────────────────
def test_a_document_comes_with_its_trace(env):
    r = call(env, path=BASE + "/d-" + "b" * 32, agent="Helper")
    assert r.status_code == 200 and r.content == b"data-" + b"b" * 32
    assert r.headers["cache-control"] == "no-store" and "attachment" in r.headers["content-disposition"]
    row = downloads(env)[-1]
    assert row["via"] == "chat" and row["agent"] == "Helper" and row["sha256"] == DOCS[1]["sha256"]
    audit = [json.loads(x) for x in (store.path_for("p1") / "audit.jsonl").read_text().splitlines()]
    assert audit[-1]["action"] == "document.download" and audit[-1]["actor_email"] == CUST and audit[-1]["details"]["via"] == "chat"


def test_closed_documents_stay_closed(env):
    def get(i, who=CUST, **q):
        return err(call(env, who, BASE + "/d-" + i * 32, **q))
    assert get("a") == (403, "superseded")
    assert get("c") == (404, "no_file")
    assert get("c", STAFF, agent="Helper") == (404, "no_file")
    for i in "de":                                  # prices and archived files: for nobody
        assert get(i) == (404, "no_file") and get(i, STAFF) == (404, "no_file")
    assert get("f") == (404, "no_file")
    assert get("b", view="glb") == (404, "no_file")
    assert err(call(env, path=BASE + "/" + "b" * 32)) == (404, "no_file")
    assert downloads(env) == []
    assert call(env, STAFF, BASE + "/d-" + "c" * 32).status_code == 200


def test_no_trace_no_file(env, monkeypatch):
    def broken(rec):
        raise OSError("read-only")
    monkeypatch.setattr(M, "log_download", broken)
    assert err(call(env, path=BASE + "/d-" + "b" * 32)) == (503, "log_unavailable")
    assert err(call(env, path=BASE + "/m-" + "1" * 32, view="glb")) == (503, "log_unavailable")


def test_the_step_needs_the_nda_and_the_view_does_not(env):
    m = BASE + "/m-" + "1" * 32
    assert err(call(env, path=m)) == (403, "nda_required")
    r = call(env, path=m, view="glb")
    assert r.status_code == 200 and r.headers["content-type"] == "model/gltf-binary"
    assert r.headers["cache-control"] == "no-store" and "etag" not in r.headers
    assert env.labels[-1] is False
    row = downloads(env)[-1]
    assert row["kind"] == "project_model3d_view" and row["via"] == "chat"
    assert call(env, STAFF, m).content == STEP
    assert err(call(env, path=BASE + "/m-" + "2" * 32, view="glb")) == (404, "no_file")
    assert err(call(env, OEM, m, view="glb")) == (404, "no_file")
    assert err(call(env, path=m, view="step")) == (422, "bad_request")


# ── the link ─────────────────────────────────────────────────────────────────
def test_only_an_admin_links_a_project(env, monkeypatch):
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"admin@example.com"})       # as on the server: nobody is the local developer
    url = "/api/admin/projects/p1/chat"
    assert env.put(url, json={"linked": True}).status_code in (401, 403)
    env.app.dependency_overrides[auth.require_admin] = lambda: {"email": STAFF, "role": "admin"}
    assert env.put(url, json={"linked": "yes"}).status_code == 422
    assert env.put(url.replace("p1", "nope"), json={"linked": True}).status_code == 404
    assert env.put(url, json={"linked": False}).json() == {"linked": False}
    assert err(call(env)) == (404, "no_project")
    env.put(url, json={"linked": True})
    assert call(env).status_code == 200


def test_the_routes_are_reachable_without_a_session_and_only_these():
    assert "/api/integrations/chat" in auth._ANON_OK_PREFIXES
    assert not any(p in ("/api/integrations", "/api") for p in auth._ANON_OK_PREFIXES)
