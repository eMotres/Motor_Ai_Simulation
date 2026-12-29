"""One-letter policy, with temporary stores and an injected mailbox only.

Run on the coordinator's server. Local verification deliberately parses this file
without importing the application or running pytest.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

NOW = datetime(2026, 12, 29, 6, tzinfo=timezone.utc).timestamp()
READER = "reader@example.test"
SECOND = "second@example.test"
OWNER = "owner@example.test"


@pytest.fixture
def world(tmp_path, monkeypatch):
    from motor_ai_sim import auth_email as E, comm_prefs as CP, mailing, sessions, users as U
    from motor_ai_sim.development import store as PS
    from motor_ai_sim.digest import approval as AP, build as B, collect as C, store as DS
    from motor_ai_sim.production import access as PA

    monkeypatch.delenv("MOTRES_DAILY_ONE_LETTER", raising=False)
    monkeypatch.setenv("MOTRES_DIGEST_ROOT", str(tmp_path / "digests"))
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    monkeypatch.setenv("MOTRES_OWNER_REPORT_ROOT", str(tmp_path / "owner-report"))
    monkeypatch.setattr(sessions, "_SESSIONS_FILE", tmp_path / "sessions.json")
    monkeypatch.setattr(sessions, "_EVENTS_FILE", tmp_path / "auth-events.jsonl")
    accounts = {e: {"email": e, "name": "", "role": "customer", "nda": True,
                    "verified": True, "last_login": NOW - 86400} for e in (READER, SECOND, OWNER)}
    groups, activity, delivered, unsubscribed = {}, {}, [], set()
    monkeypatch.setattr(U, "get_user", lambda e: accounts.get(e))
    monkeypatch.setattr(U, "is_verified", lambda r: bool(r and r.get("verified")))
    monkeypatch.setattr(U, "is_agent", lambda e: False)
    monkeypatch.setattr(U, "contains_agent_recipient", lambda msg: False)
    monkeypatch.setattr(CP, "is_unsubscribed_all", lambda e: e in unsubscribed)
    monkeypatch.setattr(CP, "last_lang", lambda e: accounts.get(e, {}).get("lang", "en"))
    monkeypatch.setattr(CP, "prefs_url", lambda base, email, *a, **k: base + "/preferences?account=" + email)
    monkeypatch.setattr(CP, "one_click_url", lambda base, email: base + "/all-unsubscribe/" + email)
    monkeypatch.setattr(CP, "make_token", lambda email, **kw: "test-token-" + email)
    monkeypatch.setattr(B, "_locales", lambda: {e: r.get("lang", "en") for e, r in accounts.items()})
    monkeypatch.setattr(B, "_has_nda", lambda email, role, rec: bool(rec and rec.get("nda")))
    monkeypatch.setattr(B, "motor_visible", lambda email, die, config: True)
    monkeypatch.setattr(B, "list_groups", lambda: list(groups.values()))
    monkeypatch.setattr(B, "get_group", lambda scope: groups.get(scope))
    monkeypatch.setattr(PS, "get_project", lambda pid: groups.get("project:" + pid).record if "project:" + pid in groups else None)
    monkeypatch.setattr(PS, "list_projects", lambda: [g.record for g in groups.values() if g.kind == "project"])
    monkeypatch.setattr(PA, "load_production", lambda die, config: groups.get(f"production:{die}/{config}").record
                        if f"production:{die}/{config}" in groups else None)
    monkeypatch.setattr(C, "collect_project", lambda p, start, end, **kw: [i for i in activity.get("project:" + p["id"], []) if start <= i.ts < end])
    monkeypatch.setattr(C, "collect_production", lambda p, start, end: [i for i in activity.get(f"production:{p['die']}/{p['config']}", []) if start <= i.ts < end])
    monkeypatch.setattr(E, "app_url", lambda: "https://app.example.test")
    monkeypatch.setattr(E, "mail_from", lambda: "noreply@example.test")
    monkeypatch.setattr(E, "smtp_configured", lambda: True)
    monkeypatch.setattr(E, "deliver", lambda msg: delivered.append(msg))
    monkeypatch.setattr(B, "confirm_block", lambda *a, **k: ("", ""))
    monkeypatch.setattr(AP, "_stamp_production_revisions", lambda *a: None)

    def add(pid, recipients=(READER,), *, parent="", kind="project", roles=None, prices=(), staff=(), items=None,
            item_ts=None):
        scope = f"project:{pid}" if kind == "project" else f"production:{pid}/config"
        members = [(e, (roles or {}).get(e, "customer" if kind == "project" else "owner")) for e in recipients]
        record = {"id": pid, "title": "Group " + pid, "status": "design" if kind == "project" else "active",
                  "parent_project": parent, "members": [{"email": e, "role": role} for e, role in members],
                  "die": pid, "config": "config"}
        group = B.Group(scope, kind, record, "Group " + pid, "项目 " + pid, members,
                        price_emails=frozenset(prices), staff_emails=frozenset(staff))
        groups[scope] = group
        activity[scope] = items if items is not None else [C.Item("message", NOW - 3600 if item_ts is None else item_ts,
                                                                  "Update " + pid, "更新 " + pid)]
        return scope

    def run(now=NOW, **kw):
        return AP.run_daily(now, deliver=kw.pop("deliver", lambda msg: delivered.append(msg)),
                            delay_s=0, sleep=lambda _: None, **kw)

    return SimpleNamespace(**locals())


def plain(msg):
    return msg.get_body(preferencelist=("plain",)).get_content()


def rich(msg):
    return msg.get_body(preferencelist=("html",)).get_content()


def test_nine_groups_are_one_letter_in_tree_order(world):
    w = world
    # Deliberately insert child before parent and use opposing lexical order.
    w.add("a-child", parent="z-parent")
    w.add("z-parent")
    for i in range(7):
        w.add(f"group-{i}")
    w.run()
    assert len(w.delivered) == 1
    msg, = w.delivered
    assert msg["To"] == READER and "2026-12-29" in msg["Subject"] and "9" in msg["Subject"]
    text = plain(msg)
    assert text.index("Group z-parent") < text.index("Group a-child")
    assert all("Update " + g.record["id"] in text for g in w.groups.values())
    assert rich(msg).lower().count("<!doctype html>") <= 1


def test_only_own_sections_preserve_shared_text_price_nda_and_languages(world):
    w = world
    w.accounts[SECOND]["lang"] = "zh-CN"
    w.accounts[SECOND]["nda"] = False
    w.add("staff-only", prices=(READER,), staff=(READER,), items=[
        w.C.Item("message", NOW - 100, "Restricted price detail", "受限价格内容", requires=frozenset({w.C.PRICES}))])
    w.add("second-only", (SECOND,))
    shared = w.add("shared", (READER, SECOND), prices=(READER,), items=[
        w.C.Item("message", NOW - 100, "Shared update", "共同更新"),
        w.C.Item("message", NOW - 100, "Must stay hidden", "必须隐藏", requires=frozenset({w.C.PRICES}))])
    w.add("nda-closed", (SECOND,), kind="production", roles={SECOND: "oem"})
    w.run()
    assert len(w.delivered) == 2
    messages = {m["To"]: plain(m) for m in w.delivered}
    assert "Restricted price detail" in messages[READER]
    assert "staff-only" not in messages[SECOND] and "Restricted price" not in messages[SECOND]
    assert "second-only" not in messages[READER]
    for text in messages.values():
        assert "Shared update" in text and "共同更新" in text
        assert "Must stay hidden" not in text and "必须隐藏" not in text and "nda-closed" not in text
    original = next(d for d in w.DS.list_drafts() if d["scope"] == shared)
    assert all(original["text_body"] in text for text in messages.values())


def test_optout_removes_only_one_group_and_header_unsubscribes_all(world):
    w = world
    removed = w.add("removed")
    w.add("kept")
    w.DS.set_optout(removed, READER, True, by=READER)
    w.run()
    msg, = w.delivered
    assert "removed" not in plain(msg) and "Update kept" in plain(msg)
    assert "/all-unsubscribe/" in msg["List-Unsubscribe"]
    assert "/api/digest/unsubscribe/" in plain(msg)


def test_off_and_approve_wait_and_approval_queues_next_run(world):
    w = world
    off, manual = w.add("off"), w.add("manual")
    w.DS.set_settings(off, {"mode": "off"}, by=OWNER)
    w.DS.set_settings(manual, {"mode": "approve"}, by=OWNER)
    w.run()
    assert not w.delivered
    draft = next(d for d in w.DS.list_drafts() if d["scope"] == manual)
    w.AP.send_draft(draft["id"], approved_by=OWNER, content_hash=w.B.content_hash(draft),
                    deliver=lambda msg: w.delivered.append(msg), now=lambda: NOW, delay_s=0)
    assert not w.delivered
    w.run(NOW + 86400)
    assert len(w.delivered) == 1 and "Update manual" in plain(w.delivered[0])
    assert "Group off" not in plain(w.delivered[0])


def test_repeated_run_and_quiet_group_do_not_send_again(world):
    w = world
    w.add("active")
    w.add("quiet", items=[])
    w.run()
    w.run(NOW + 60)
    assert len(w.delivered) == 1 and "quiet" not in plain(w.delivered[0])


def test_crash_after_half_the_people_resumes_without_duplicate(world, monkeypatch):
    w = world
    people = tuple(f"recipient-{i}@example.test" for i in range(4))
    w.accounts.update({e: dict(w.accounts[READER], email=e) for e in people})
    w.add("shared", people)
    original, completed = w.mailing.send, []

    def interrupted(*a, **kw):
        result = original(*a, **kw)
        completed.append(result)
        if len(completed) == 2:
            raise KeyboardInterrupt("simulated process interruption after durable send result")
        return result

    monkeypatch.setattr(w.mailing, "send", interrupted)
    with pytest.raises(KeyboardInterrupt):
        w.run()
    monkeypatch.setattr(w.mailing, "send", original)
    w.run(NOW + 60)
    assert sorted(str(m["To"]) for m in w.delivered) == sorted(people)


def test_failed_address_does_not_stop_others_and_retries_frozen_content(world):
    w = world
    scope = w.add("shared", (READER, SECOND))
    attempts = []

    def flaky(msg):
        if msg["To"] == READER:
            attempts.append((plain(msg), rich(msg)))
            raise RuntimeError("mailbox unavailable")
        w.delivered.append(msg)

    w.run(deliver=flaky)
    assert [str(m["To"]) for m in w.delivered] == [SECOND]
    w.activity[scope].append(w.C.Item("message", NOW + 1, "Later update", "后续更新"))
    w.run(NOW + 60)
    retried = next(m for m in w.delivered if m["To"] == READER)
    assert (plain(retried), rich(retried)) == attempts[0]
    assert "Later update" not in plain(retried)
    assert len(w.delivered) == 2


def test_same_day_late_section_is_kept_for_next_day(world):
    w = world
    w.add("first")
    w.run()
    w.add("late")
    w.run(NOW + 60)
    assert len(w.delivered) == 1
    w.run(NOW + 86400)
    assert len(w.delivered) == 2 and "Update late" in plain(w.delivered[-1])


def test_confirmation_links_are_own_per_section_and_recipient(world, monkeypatch):
    w = world
    scopes = [w.add(pid, (READER, SECOND), kind="production") for pid in ("first", "second")]

    def confirmation(draft, email, **kw):
        token = f"confirm-{draft['scope']}-{email}"
        return token + "\n", f'<a href="https://app.example.test/confirm/{token}">Confirm</a>'

    monkeypatch.setattr(w.B, "confirm_block", confirmation)
    w.run()
    assert len(w.delivered) == 2
    for msg in w.delivered:
        for scope in scopes:
            assert f"confirm-{scope}-{msg['To']}" in plain(msg)
            assert f"confirm-{scope}-{msg['To']}" in rich(msg)
        other = SECOND if msg["To"] == READER else READER
        assert f"-{other}" not in plain(msg)


def test_switch_off_retains_separate_group_letters(world, monkeypatch):
    w = world
    monkeypatch.setenv("MOTRES_DAILY_ONE_LETTER", "off")
    w.add("first")
    w.add("second")
    w.run()
    assert len(w.delivered) == 2 and all(m["To"] == READER for m in w.delivered)
    assert all("AeroStator: what changed" not in m["Subject"] for m in w.delivered)


def test_three_member_additions_become_one_new_for_you_line(world, monkeypatch):
    w = world
    from motor_ai_sim import sessions
    from motor_ai_sim.development import routes
    from motor_ai_sim.digest import notices
    w.add("member", items=[])
    monkeypatch.setattr(sessions, "list_all", lambda email=None: [{"email": READER, "login_method": "password"}])
    monkeypatch.setattr(routes.access, "is_engineer", lambda user: True)
    immediate = []
    monkeypatch.setattr(w.E, "send", lambda *a, **k: immediate.append(a) or True)
    for _ in range(3):
        routes._notify_added_member("member", READER, {"email": OWNER, "role": "admin"})
    assert immediate == [] and len(notices.pending_for(READER)) == 1
    w.run()
    assert len(w.delivered) == 1
    assert "New for you" in plain(w.delivered[0]) and "member" in plain(w.delivered[0])
    assert notices.pending_for(READER) == []


def test_only_first_invitation_of_never_signed_in_account_is_immediate(world, monkeypatch):
    w = world
    from motor_ai_sim import sessions
    from motor_ai_sim.development import routes
    from motor_ai_sim.digest import notices
    fresh = "invited@example.test"
    w.add("first", (fresh,), items=[])
    w.add("second", (fresh,), items=[])
    monkeypatch.setattr(sessions, "list_all", lambda email=None: [])
    monkeypatch.setattr(sessions, "read_events", lambda *a, **k: [])
    monkeypatch.setattr(sessions, "_load", lambda: {})
    monkeypatch.setattr(routes.access, "is_engineer", lambda user: True)
    immediate = []
    monkeypatch.setattr(w.E, "send", lambda *a, **k: immediate.append(a) or True)
    for pid in ("first", "second", "second"):
        routes._notify_added_member(pid, fresh, {"email": OWNER, "role": "admin"})
    assert len(immediate) == 1
    assert immediate[0][0] == fresh
    pending = notices.pending_for(fresh)
    assert len(pending) == 1 and pending[0]["project_id"] == "second"
    w.run()
    assert len(w.delivered) == 1 and w.delivered[0]["To"] == fresh
    assert "second" in plain(w.delivered[0]) and "first" not in plain(w.delivered[0])


def test_removed_member_and_deleted_project_notices_are_dropped(world):
    w = world
    from motor_ai_sim.digest import notices
    scope = w.add("removed", items=[])
    notices.enqueue(READER, "project-member", "Added", "Only a member may see this", project_id="removed",
                    valid={"project_id": "removed", "member": True})
    w.groups[scope].record["members"] = []
    w.groups[scope].members.clear()
    assert notices.pending_for(READER) == []
    scope = w.add("deleted", items=[])
    notices.enqueue(READER, "project-member", "Added", "Deleted project", project_id="deleted",
                    valid={"project_id": "deleted", "member": True})
    w.groups.pop(scope)
    assert notices.pending_for(READER) == []
    w.run()
    assert w.delivered == []


def test_urgent_revision_is_still_immediate(world, monkeypatch):
    w = world
    from motor_ai_sim.production import revision_alert as RA, scope as PSC
    scope = w.add("urgent", (READER,), kind="production")
    production = w.groups[scope].record
    revision = {"number": "1.1", "summary": {"en": "Urgent change", "zh": "紧急变更"}, "changes": []}
    sent = []
    monkeypatch.setattr(RA, "SEND", lambda *a: sent.append(a) or "sent")
    monkeypatch.setattr(RA, "_post_discussion", lambda *a: {})
    monkeypatch.setattr(PSC, "member_categories", lambda *a: None)
    result = RA.deliver("urgent", "config", production, revision, OWNER, urgent=True)
    assert len(sent) == 1 and sent[0][0] == READER
    assert result["mode"] == "urgent" and result["recipients"][0]["mail"] == "sent"


def test_retry_after_day_change_keeps_content_and_uses_that_days_quota(world):
    w = world
    w.add("first")
    attempts = []

    def failed(msg):
        attempts.append((plain(msg), rich(msg)))
        raise RuntimeError("delivery unavailable")

    w.run(deliver=failed)
    w.add("next", item_ts=NOW + 60)
    w.run(NOW + 86400)
    assert len(w.delivered) == 1
    assert (plain(w.delivered[0]), rich(w.delivered[0])) == attempts[0]
    draft = next(d for d in w.DS.list_drafts() if d["scope"] == "project:next")
    assert draft["status"] == "pending" and draft.get("daily_claimed")
    w.run(NOW + 86460)
    assert len(w.delivered) == 1
    w.run(NOW + 2 * 86400)
    assert len(w.delivered) == 2 and "Update next" in plain(w.delivered[-1])
    final = w.DS.load_draft(draft["id"])
    assert final["status"] == "sent"
    assert w.DS.get_state("project:next") == {"cursor": final["period"]["end"], "draft_id": None}
    w.run(NOW + 2 * 86400 + 60)
    assert len(w.delivered) == 2


def test_revoke_after_failed_send_never_exposes_old_section(world):
    w = world
    scope = w.add("revoked")
    w.run(deliver=lambda msg: (_ for _ in ()).throw(RuntimeError("delivery unavailable")))
    w.groups[scope].members.clear()
    w.groups[scope].record["members"] = []
    w.run(NOW + 60)
    assert w.delivered == []


def test_owner_report_appears_first_in_same_letter(world, monkeypatch):
    w = world
    from motor_ai_sim.owner_report import send as OS
    monkeypatch.setattr(OS, "recipients", lambda: [OWNER])
    w.add("owned", (OWNER,))
    report = SimpleNamespace(subject="Daily report", text="Owner report first", html="<h1>Owner report first</h1>")
    w.run(owner_report=report)
    assert len(w.delivered) == 1
    text = plain(w.delivered[0])
    assert text.index("Owner report first") < text.index("Update owned")
    w.run(NOW + 60, owner_report=report)
    assert len(w.delivered) == 1


@pytest.mark.parametrize("staff_address", [OWNER, "staff@example.test"])
def test_action_producers_queue_to_original_recipients(world, monkeypatch, staff_address):
    w = world
    from motor_ai_sim import admin_audit, nda, platform_agreement
    from motor_ai_sim.development import routes, order_requests, owner_decision_mail, spec_confirmation
    from motor_ai_sim.digest import notices
    scope = w.add("actions", (READER,), items=[])
    project = w.groups[scope].record
    monkeypatch.setattr(nda, "admin_address", lambda: staff_address)
    monkeypatch.setattr(owner_decision_mail, "owner_address", lambda: OWNER)
    monkeypatch.setattr(admin_audit, "record", lambda *a, **k: None)
    monkeypatch.setattr(spec_confirmation, "build", lambda *a: ("Specification submitted", "Specification summary"))
    monkeypatch.setattr(spec_confirmation, "lang_for", lambda email: "en")
    immediate = []
    monkeypatch.setattr(w.E, "send", lambda *a, **k: immediate.append(a) or True)
    user = {"email": READER, "role": "customer"}
    routes._notify_staff("Customer opened project", "actions", user)
    owner_decision_mail._send("Owner decision", "Submitted details", user, "actions")
    spec_confirmation.notify_submitter(user, "actions", {"version": 1}, project)
    request = {"id": "request-1", "die": "sample", "config": "config", "quantity": 1, "note": ""}
    project["order_requests"] = [request]
    order_requests._notify_team("actions", project, request, user)
    platform_agreement.notify_private_request(READER, key="user:" + READER, company="", record_id="record-1", version="1")
    assert immediate == []
    queued = notices.pending()
    expected = [("owner-decision", OWNER), ("order-requested", staff_address),
                ("private-requested", staff_address), ("spec-submitted", READER)]
    if staff_address != OWNER:
        expected.append(("project-admin", staff_address))
    assert sorted((n["kind"], n["email"]) for n in queued) == sorted(expected)


def test_price_notice_loses_eligibility_when_price_right_revoked(world, monkeypatch):
    w = world
    from motor_ai_sim.production import order_quotes as OQ, store as PR
    from motor_ai_sim.digest import notices
    scope = w.add("prices", (READER, SECOND), kind="production")
    production = w.groups[scope].record
    allowed = [READER]
    monkeypatch.setattr(OQ, "recipients", lambda p: list(allowed))
    monkeypatch.setattr(PR, "load_file", lambda die, config, name: production if name == "production.json"
                        else {"orders": [{"id": "order-1"}]} if name == "orders.json" else {})
    monkeypatch.setattr(OQ, "mail_text", lambda *a: ("Order price changed", "Restricted original price text"))
    immediate = []
    monkeypatch.setattr(OQ, "SEND", lambda msg: immediate.append(msg) or "sent")
    OQ._mail("prices", "config", production, {"id": "order-1"}, OWNER, [], [], [])
    assert immediate == []
    assert len(notices.pending_for(READER)) == 1 and notices.pending_for(SECOND) == []
    allowed.clear()
    assert notices.pending_for(READER) == []
    notices.prune_invalid()
    assert notices.pending() == []


def test_notice_after_snapshot_is_not_consumed_by_earlier_ack(world):
    w = world
    from motor_ai_sim.digest import notices
    w.add("member", items=[])
    kw = dict(project_id="member", identity="same-membership", valid={"project_id": "member", "member": True})
    original = notices.enqueue(READER, "project-member", "Added", "Original", **kw)
    notices.claim([original["id"]])
    later = notices.enqueue(READER, "project-member", "Added", "Later", **kw)
    assert original["id"] != later["id"]
    notices.acknowledge([original["id"]])
    assert [n["id"] for n in notices.pending_for(READER)] == [later["id"]]


def test_crash_after_cross_day_retry_send_keeps_actual_send_day_quota(world, monkeypatch):
    w = world
    w.add("first")
    w.run(deliver=lambda msg: (_ for _ in ()).throw(RuntimeError("delivery unavailable")))
    w.add("later", item_ts=NOW + 60)
    original = w.mailing.send

    def interrupted(*a, **kw):
        original(*a, **kw)
        raise KeyboardInterrupt("crash after durable sent log before envelope receipt")

    monkeypatch.setattr(w.mailing, "send", interrupted)
    with pytest.raises(KeyboardInterrupt):
        w.run(NOW + 86400)
    monkeypatch.setattr(w.mailing, "send", original)
    w.run(NOW + 86460)
    w.run(NOW + 86520)
    assert len(w.delivered) == 1 and "Update later" not in plain(w.delivered[0])
    draft = next(d for d in w.DS.list_drafts() if d["scope"] == "project:later")
    assert draft["status"] == "pending" and draft.get("daily_claimed")
    w.run(NOW + 2 * 86400)
    assert len(w.delivered) == 2 and "Update later" in plain(w.delivered[1])
    final = w.DS.load_draft(draft["id"])
    assert final["status"] == "sent"
    assert w.DS.get_state("project:later") == {"cursor": final["period"]["end"], "draft_id": None}
    w.run(NOW + 2 * 86400 + 60)
    assert len(w.delivered) == 2


def test_global_optout_stops_owner_report_as_well_as_sections(world, monkeypatch):
    w = world
    from motor_ai_sim.owner_report import send as OS
    monkeypatch.setattr(OS, "recipients", lambda: [OWNER])
    w.add("owned", (OWNER,))
    w.unsubscribed.add(OWNER)
    report = SimpleNamespace(subject="Daily report", text="Owner report", html="<p>Owner report</p>")
    w.run(owner_report=report)
    assert w.delivered == []


def test_late_owner_report_waits_for_next_daily_letter(world, monkeypatch):
    w = world
    from motor_ai_sim.owner_report import send as OS
    monkeypatch.setattr(OS, "recipients", lambda: [OWNER])
    w.add("owned", (OWNER,))
    w.run()
    report = SimpleNamespace(subject="Daily report", text="Deferred owner report", html="<p>Deferred owner report</p>")
    w.run(NOW + 60, owner_report=report)
    assert len(w.delivered) == 1
    w.run(NOW + 86400)
    assert len(w.delivered) == 2 and "Deferred owner report" in plain(w.delivered[-1])


def test_crash_after_sent_status_recovers_notice_and_report_receipts(world, monkeypatch):
    w = world
    from motor_ai_sim.digest import daily as DL, notices
    from motor_ai_sim.owner_report import send as OS
    monkeypatch.setattr(OS, "recipients", lambda: [READER])
    w.add("member", items=[])
    notices.enqueue(READER, "project-member", "Membership update", "Original membership notice", project_id="member",
                    valid={"project_id": "member", "member": True})
    report = SimpleNamespace(subject="Daily report", text="Original owner report", html="<p>Original owner report</p>")
    original = DL._status

    def interrupted(doc, value, reason=""):
        original(doc, value, reason)
        if value == "sent":
            raise KeyboardInterrupt("crash before queue receipts")

    monkeypatch.setattr(DL, "_status", interrupted)
    with pytest.raises(KeyboardInterrupt):
        w.run(owner_report=report)
    monkeypatch.setattr(DL, "_status", original)
    w.add("later", item_ts=NOW + 60)
    w.run(NOW + 86400)
    assert len(w.delivered) == 2
    assert "Update later" in plain(w.delivered[-1])
    assert "Original membership notice" not in plain(w.delivered[-1])
    assert "Original owner report" not in plain(w.delivered[-1])
    assert notices.pending_for(READER) == []


def test_revoke_one_failed_section_retains_other_section(world):
    w = world
    revoked = w.add("revoked")
    w.add("retained")
    w.run(deliver=lambda msg: (_ for _ in ()).throw(RuntimeError("delivery unavailable")))
    w.groups[revoked].members.clear()
    w.groups[revoked].record["members"] = []
    w.run(NOW + 60)
    assert len(w.delivered) == 1
    assert "revoked" not in plain(w.delivered[0]) and "Update retained" in plain(w.delivered[0])


def test_admin_planned_and_sent_previews_are_read_only(world, monkeypatch):
    w = world
    from motor_ai_sim.digest import daily as DL, routes as DR
    monkeypatch.setattr(DL, "day_for", lambda now=None: "2026-12-29")
    w.add("preview", (READER,))
    w.B.run(NOW)
    before = {p: p.read_bytes() for p in w.DS.root().rglob("*.json")}
    result = DR.admin_daily("2026-12-29", {"email": OWNER})
    assert [r["email"] for r in result["people"]] == [READER]
    assert result["people"][0]["status"] == "planned"
    preview = DR.admin_daily_preview("2026-12-29", READER, {"email": OWNER})
    assert "Update preview" in preview["text"] and preview["to"] == READER
    assert before == {p: p.read_bytes() for p in w.DS.root().rglob("*.json")}
    assert DR.admin_daily("2026-12-28", {"email": OWNER})["people"] == []
    w.run()
    sent = DR.admin_daily_preview("2026-12-29", READER, {"email": OWNER})
    assert sent["text"] == plain(w.delivered[0]) and sent["html"] == rich(w.delivered[0])


def test_unknown_smtp_outcome_is_held_without_automatic_duplicate(world):
    w = world
    w.add("first")

    def interrupted(msg):
        w.delivered.append(msg)
        raise KeyboardInterrupt("SMTP accepted; process stopped before sent receipt")

    with pytest.raises(KeyboardInterrupt):
        w.run(deliver=interrupted)
    w.run(NOW + 60)
    w.add("later")
    w.run(NOW + 86400)
    assert len(w.delivered) == 1


def test_switch_to_approval_defers_only_that_failed_section(world):
    w = world
    manual = w.add("manual")
    w.add("automatic")
    w.run(deliver=lambda msg: (_ for _ in ()).throw(RuntimeError("delivery unavailable")))
    w.DS.set_settings(manual, {"mode": "approve"}, by=OWNER)
    w.run(NOW + 60)
    assert len(w.delivered) == 1
    assert "Update automatic" in plain(w.delivered[0]) and "Update manual" not in plain(w.delivered[0])
    draft = next(d for d in w.DS.list_drafts() if d["scope"] == manual)
    w.AP.send_draft(draft["id"], approved_by=OWNER, content_hash=w.B.content_hash(draft),
                    deliver=w.delivered.append, now=lambda: NOW + 60, delay_s=0)
    w.run(NOW + 86400)
    assert len(w.delivered) == 2 and "Update manual" in plain(w.delivered[-1])


def test_manual_owner_report_includes_owner_sections_without_sending_to_others(world, monkeypatch):
    w = world
    from motor_ai_sim.digest import daily as DL
    from motor_ai_sim.owner_report import send as OS
    monkeypatch.setattr(OS, "recipients", lambda: [OWNER])
    w.add("shared", (OWNER, READER))
    rows = w.B.run(NOW)
    report = SimpleNamespace(subject="Daily report", text="Owner report first", html="<p>Owner report first</p>")
    DL.run(rows, now=NOW, deliver=w.delivered.append, delay_s=0, owner_report=report, owner_only=True)
    assert [str(m["To"]) for m in w.delivered] == [OWNER]
    assert "Update shared" in plain(w.delivered[0])
    w.run(NOW + 60)
    assert [str(m["To"]) for m in w.delivered] == [OWNER, READER]
