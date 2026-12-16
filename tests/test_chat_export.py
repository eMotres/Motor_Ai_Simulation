"""The thread exporter to ChatBot's ``motres-aerostator-v1`` format.  Synthetic projects only.  Pinned: the layout and the bounded
project subset, identities for members AND historical authors with the global role the access rules read, the two extra writers
normalised, a project the importer would refuse left out with a reason code, private file modes, read-only on the source, no
message text in the report."""
from __future__ import annotations

import json
import stat

import pytest

ADMIN = "admin@example.com"            # allowlisted, account role engineer -> admin
OWNER = "owner@example.com"
ENG = "eng@example.com"                # global engineer, project engineer
GONE = "gone@example.com"              # historical author, account disabled
AGENT = "agent@example.com"            # agent account, role engineer -> never staff
SPEC_SECRET = "SPEC-ONLY-TEXT"
T = "2026-12-01T10:00:00+00:00"


def _rows(pid):
    return [
        {"id": "m1", "author_email": OWNER, "created_at": T, "text": "first", "field_ref": None, "row_id": None, "version": None,
         "revision": None, "audit_intent": {"id": "i1", "action": "post"}},
        {"id": "m2", "author_email": ENG, "created_at": T, "text": "reply", "field_ref": "1_4", "row_id": None, "version": 2,
         "revision": 0, "reply_to": "m1", "staff_only": True},
        {"id": "r1", "kind": "resolution", "resolves_id": "m1", "resolved": True, "resolved_by": "Eng", "author_email": ENG,
         "created_at": T},
        {"id": "m3", "author_email": GONE, "created_at": T, "text": "old", "field_ref": None, "row_id": None, "version": None,
         "revision": None, "price_restricted": True},
        {"id": "m4", "author_email": AGENT, "created_at": T, "system": True, "text": "Order requested: X, 1 pcs", "field_ref": None,
         "row_id": None, "version": None, "revision": None},
        {"id": "note-" + pid, "author_email": OWNER, "created_at": T, "text": "legacy notes", "field_ref": None, "row_id": None,
         "version": None, "revision": None, "staff_only": True, "migrated_from": "project_notes"},
    ]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from motor_ai_sim import auth, users as U
    from motor_ai_sim.development import store as DS

    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    U.create_user(ADMIN, "password-admin", role="engineer", name="Admin")
    U.create_user(OWNER, "password-owner", role="user", name="Olga Owner")
    U.create_user(ENG, "password-eng", role="engineer", name="eng@example.com")      # a name that is the address: never exported
    U.create_user(GONE, "password-gone", role="user", name="Gone")
    U.create_agent_user(AGENT, role="engineer", name="Agent")
    users = json.loads((tmp_path / "users.json").read_text())
    users[GONE]["disabled"] = True
    (tmp_path / "users.json").write_text(json.dumps(users))

    def make(pid, rows, members=None):
        DS.create_project({"id": pid, "title": pid.title(), "members": members or [
            {"email": OWNER, "role": "owner"}, {"email": ENG, "role": "engineer", "sees_prices": True}],
            "linked_motors": [], "notes": SPEC_SECRET, "pending_invites": [{"email": "x@example.com"}], "customer_org": SPEC_SECRET})
        (DS.path_for(pid) / "thread.jsonl").write_text("".join(json.dumps(r) + "\r\n" for r in rows), encoding="utf-8")
        (DS.path_for(pid) / "draft.json").write_text(json.dumps({"draft": {"fields": {"x": SPEC_SECRET}}}))
    return tmp_path, make


def _snapshot(root):
    return {p: p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_export_layout_identities_and_normalisation(env):
    from motor_ai_sim.development import chat_export as CE
    tmp, make = env
    make("alpha", _rows("alpha"))
    make("beta", _rows("beta")[:1])
    before = _snapshot(tmp / "projects")
    out = tmp / "out"
    report = CE.export(out)
    assert _snapshot(tmp / "projects") == before                       # read-only on the source
    assert json.loads((out / "export.json").read_text()) == {"format": "motres-aerostator-v1", "projects": ["alpha", "beta"]}
    proj = json.loads((out / "alpha" / "project.json").read_text())
    assert set(proj) == {"id", "title", "members", "identities"}
    assert proj["members"] == [{"email": OWNER, "role": "owner"}, {"email": ENG, "role": "engineer", "sees_prices": True}]
    ids = {i["email"]: i for i in proj["identities"]}
    assert set(ids) == {OWNER, ENG, GONE, AGENT}
    assert ids[OWNER] == {"email": OWNER, "user_id": CE.author_id(OWNER), "global_role": "user", "enabled": True,
                          "display_name": "Olga Owner"}
    assert "display_name" not in ids[ENG] and ids[ENG]["global_role"] == "engineer"
    assert ids[GONE]["enabled"] is False and ids[AGENT]["global_role"] == "user"
    thread = [json.loads(l) for l in (out / "alpha" / "thread.jsonl").read_text().splitlines()]
    assert [r["id"] for r in thread] == ["m1", "m2", "r1", "m3", "m4", "note-alpha"]
    assert thread[0]["audit_intent"] == {"id": "i1", "action": "post"}
    assert not any("system" in r or "migrated_from" in r for r in thread)
    assert SPEC_SECRET not in "".join(p.read_text() for p in out.rglob("*") if p.is_file())
    assert stat.S_IMODE((out / "alpha" / "thread.jsonl").stat().st_mode) == 0o600
    assert report["exported"]["alpha"] == {"records": 6, "messages": 5, "resolutions": 1, "members": 2, "identities": 4,
                                           "dropped_markers": 2, "fallback_author": 0, "skipped_unreadable_lines": 0}
    assert "first" not in json.dumps(report)


def test_allowlisted_admin_counts_as_admin(env):
    from motor_ai_sim.development import chat_export as CE
    tmp, make = env
    make("gamma", _rows("gamma")[:1], members=[{"email": OWNER, "role": "owner"}, {"email": ADMIN, "role": "engineer"}])
    CE.export(tmp / "out")
    ids = {i["email"]: i for i in json.loads((tmp / "out" / "gamma" / "project.json").read_text())["identities"]}
    assert ids[ADMIN]["global_role"] == "admin"


def test_refused_projects_stay_out_with_a_reason(env):
    from motor_ai_sim.development import chat_export as CE
    tmp, make = env
    rows = _rows("ok")
    make("ok", rows)
    make("orphan", [dict(rows[1], reply_to="nowhere")])
    make("no-owner", rows[:1], members=[{"email": GONE, "role": "owner"}, {"email": ENG, "role": "engineer"}])
    make("unknown-field", [dict(rows[0], colour="red")])
    make("long", [dict(rows[0], text="x" * 10001)])
    make("no-author", [dict(rows[5], author_email="")])
    report = CE.export(tmp / "out")
    assert list(report["exported"]) == ["ok"]
    assert report["refused"] == {"long": "message_text_length", "no-author": "record_without_author", "no-owner": "no_enabled_owner",
                                 "orphan": "reply_before_parent", "unknown-field": "unsupported_field:colour"}
    assert json.loads((tmp / "out" / "export.json").read_text())["projects"] == ["ok"]
    assert not (tmp / "out" / "orphan").exists()


def test_fallback_author_and_project_filter(env):
    from motor_ai_sim.development import chat_export as CE
    tmp, make = env
    make("no-author", [dict(_rows("no-author")[5], author_email="")])
    make("other", _rows("other")[:1])
    report = CE.export(tmp / "out", ["no-author", "missing"], fallback_author=ENG)
    assert list(report["exported"]) == ["no-author"] and report["missing"] == ["missing"]
    assert report["exported"]["no-author"]["fallback_author"] == 1
    assert json.loads((tmp / "out" / "no-author" / "thread.jsonl").read_text())["author_email"] == ENG


def test_unreadable_line_is_skipped_and_counted_and_out_must_be_empty(env):
    from motor_ai_sim.development import chat_export as CE
    from motor_ai_sim.development import store as DS
    tmp, make = env
    make("cut", _rows("cut")[:1])
    with (DS.path_for("cut") / "thread.jsonl").open("a", encoding="utf-8") as f:
        f.write('{"id": "half\r\n')
    (tmp / "busy").mkdir()
    (tmp / "busy" / "x").write_text("x")
    with pytest.raises(ValueError):
        CE.export(tmp / "busy")
    assert CE.export(tmp / "out")["exported"]["cut"]["skipped_unreadable_lines"] == 1


def test_cli_prints_counts_only(env, capsys):
    from motor_ai_sim.development import chat_export as CE
    tmp, make = env
    make("alpha", _rows("alpha"))
    assert CE.main(["export", "--out", str(tmp / "out")]) == 0
    printed = capsys.readouterr().out
    assert json.loads(printed)["exported"]["alpha"]["records"] == 6 and "legacy notes" not in printed
