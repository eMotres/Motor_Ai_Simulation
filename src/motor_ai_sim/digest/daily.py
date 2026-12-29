"""Durable per-person daily digest envelopes made from existing group drafts."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime
from email.message import EmailMessage
from email.parser import Parser
from email.policy import default
from email.utils import formatdate, make_msgid
from pathlib import Path
from zoneinfo import ZoneInfo

from motor_ai_sim import auth_email as E, comm_prefs as CP, json_store, mailing
from motor_ai_sim.digest import build as B, store as DS


def enabled():
    return str(os.environ.get("MOTRES_DAILY_ONE_LETTER", "on")).strip().lower() not in ("off", "0", "false", "no")


def day_for(now=None):
    return datetime.fromtimestamp(time.time() if now is None else now, ZoneInfo("Europe/Ljubljana")).date().isoformat()


def _id(day, email):
    return "d-" + hashlib.sha256((day + "|" + email.lower()).encode()).hexdigest()[:16]


def _path(day, email):
    return DS.root() / "daily" / day / (_id(day, email) + ".json")


def _quota_path(day, email):
    return DS.root() / "daily" / "quota" / day / (_id(day, email) + ".json")


def _report_path(day, email):
    return DS.root() / "daily" / "reports" / day / (_id(day, email) + ".json")


def _queue_report(day, email, report):
    path = _report_path(day, email)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"id": _id(day, email), "day": day, "email": email, "status": "pending",
           "subject": report.subject, "text": report.text, "html": report.html}
    json_store.mutate_json(path, lambda cur: cur.update(doc) if not cur else None, default={})


def _pending_reports(email):
    folder = DS.root() / "daily" / "reports"
    out = []
    if folder.is_dir():
        for day_dir in sorted(folder.iterdir()):
            if day_dir.is_dir():
                doc = json_store.read_json(_report_path(day_dir.name, email), None)
                if isinstance(doc, dict) and doc.get("status") == "pending":
                    out.append(doc)
    return out


def report_status(day, email):
    doc = json_store.read_json(_report_path(day, email), None)
    return doc.get("status") if isinstance(doc, dict) else None


def _render_reports(reports):
    if not reports:
        return None
    rich = reports[-1]["html"]
    if len(reports) > 1:
        earlier = "".join("<section><pre>" + html.escape(r["text"]) + "</pre></section>" for r in reports[:-1])
        opening = re.search(r"<body[^>]*>", rich, re.IGNORECASE)
        rich = rich[:opening.end()] + earlier + rich[opening.end():] if opening else earlier + rich
    return {"subject": reports[-1]["subject"], "text": "\n\n".join(r["text"] for r in reports), "html": rich}


def pending_report(email):
    """The owner's queued report, read-only and with the current audience check."""
    reports = _pending_reports(email)
    if not reports:
        return None
    from motor_ai_sim.owner_report import send as OS
    if email not in OS.recipients() or CP.is_unsubscribed_all(email):
        return None
    return _render_reports(reports)


def _ack_reports(doc, status="included"):
    for day in doc.get("report_days") or []:
        path = _report_path(day, doc["email"])
        if path.exists():
            json_store.mutate_json(path, lambda cur: cur.update({"status": status, "handled_at": DS.iso()}) if cur.get("status") != status else None,
                                   default={})


def _finish_sent(doc, sent_row):
    """Replay all post-SMTP bookkeeping; each operation is idempotent."""
    email = doc["email"]
    stamp = DS.iso(float(sent_row["ts"]))
    if doc.get("status") != "sent":
        _status(doc, "sent")
    json_store.mutate_json(_path(doc["day"], email), lambda cur: cur.update({"sent_at": stamp}), default={})
    _reserve_day(day_for(float(sent_row["ts"])), email, doc["id"])
    _ack_reports(doc)
    from motor_ai_sim.digest import notices
    notices.acknowledge([n["id"] for n in doc.get("notices") or []], status="included")
    from motor_ai_sim.digest.approval import _stamp_production_revisions
    for section in doc.get("sections") or []:
        draft = DS.load_draft(section["draft_id"])
        if draft:
            _stamp_production_revisions(draft, [email], stamp)


def _reconcile_envelopes():
    blocked = set()
    folder = DS.root() / "daily"
    if not folder.is_dir():
        return blocked
    for day_dir in sorted(folder.iterdir()):
        if not day_dir.is_dir() or day_dir.name in ("quota", "reports"):
            continue
        for doc in list_day(day_dir.name):
            if not isinstance(doc, dict):
                continue
            sent_rows = [r for r in mailing.read_log(DS.sendlog_file(doc["id"]))
                         if r.get("status") == "sent" and r.get("user") == doc.get("email")]
            if sent_rows:
                try:
                    _finish_sent(doc, sent_rows[-1])
                except Exception:
                    # Do not plan this person's notices again until their
                    # previously delivered envelope has durable receipts.
                    blocked.add(doc["email"])
    return blocked


def _reserve_day(day, email, envelope):
    path = _quota_path(day, email)
    path.parent.mkdir(parents=True, exist_ok=True)
    json_store.mutate_json(path, lambda cur: cur.update({"envelope": envelope, "at": DS.iso()}) if not cur else None,
                           default={})


def _sent_today_from_log(day, email):
    folder = DS.root() / "daily"
    if not folder.is_dir():
        return False
    for day_dir in folder.iterdir():
        if not day_dir.is_dir() or day_dir.name == "quota":
            continue
        doc = preview(day_dir.name, email)
        if not isinstance(doc, dict):
            continue
        rows = mailing.read_log(DS.sendlog_file(doc["id"]))
        for row in rows:
            if row.get("status") == "sent" and row.get("user") == email:
                try:
                    if day_for(float(row["ts"])) == day:
                        _reserve_day(day, email, doc["id"])
                        return True
                except (KeyError, TypeError, ValueError):
                    continue
    return False


@contextmanager
def _run_lock():
    path = DS.root() / "daily" / "run.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            if not fh.read(1):
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise mailing.SendAborted("daily send already running") from exc
        else:
            import fcntl
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise mailing.SendAborted("daily send already running") from exc
        yield
    finally:
        if os.name == "nt":
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def preview(day, recipient):
    path = _path(day, str(recipient or "").lower())
    doc = json_store.read_json(path, None)
    if path.exists() and not isinstance(doc, dict):
        raise ValueError("unreadable daily envelope")
    return doc


def list_day(day):
    folder = DS.root() / "daily" / day
    if not folder.is_dir():
        return []
    rows = [json_store.read_json(p, None) for p in sorted(folder.glob("d-*.json"))]
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("unreadable daily envelope")
    return rows


def view_day(day):
    """Saved letters for a day, including older failed envelopes due for retry."""
    rows = list_day(day)
    if not enabled() or day < day_for():
        return rows
    have = {d["email"] for d in rows}
    folder = DS.root() / "daily"
    for day_dir in sorted(folder.iterdir()) if folder.is_dir() else []:
        if not day_dir.is_dir() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day_dir.name) or day_dir.name >= day:
            continue
        for doc in list_day(day_dir.name):
            if doc["email"] not in have and doc.get("status") in ("pending", "failed", "withheld"):
                if not _quota_path(day, doc["email"]).exists():
                    rows.append(doc)
                    have.add(doc["email"])
    return rows


def _save_once(doc):
    path = _path(doc["day"], doc["email"])
    path.parent.mkdir(parents=True, exist_ok=True)
    result = {}
    def mut(cur):
        if not cur:
            cur.update(doc)
        result.update(cur)
    json_store.mutate_json(path, mut, default={})
    return result


def _status(doc, value, reason=""):
    def mut(cur):
        cur["status"], cur["reason"], cur["updated_at"] = value, reason, DS.iso()
    json_store.mutate_json(_path(doc["day"], doc["email"]), mut, default={})


def _eligible(d, email):
    if d.get("status") not in DS.OPEN_STATUSES:
        return "draft_closed"
    if email not in {str(r.get("email") or "").lower() for r in d.get("recipients") or []}:
        return "not_on_draft"
    settings = DS.get_settings(d["scope"])
    if settings["mode"] == "off":
        return "mode_off"
    if settings["mode"] == "approve" and not d.get("daily_approved"):
        return "approval_pending"
    group = B.get_group(d["scope"])
    if not group or not group.active:
        return "group_gone"
    current, _ = B.resolve_recipients(group, settings)
    recipient = next((r for r in current if r["email"] == email), None)
    if not recipient:
        return "no_longer_a_recipient"
    if int(d.get("more") or 0) and "more_requires" not in d:
        return "stale_access_requirements"
    needed = frozenset().union(*(frozenset(i.get("requires") or []) for i in d.get("items") or []))
    needed |= frozenset(d.get("more_requires") or [])
    if not needed <= group.caps(recipient["role"], email):
        return "access_changed"
    for item in d.get("items") or []:
        motor = item.get("motor")
        if motor and not B.motor_visible(email, motor[0], motor[1]):
            return "motor_access_changed"
    return ""


def _sort_key(d, groups):
    scope = d.get("scope", "")
    group = groups.get(scope)
    chain = [scope]
    seen = {scope}
    while group and isinstance(group.record, dict):
        parent = group.record.get("parent_project")
        parent_scope = DS.project_scope(str(parent)) if parent else ""
        if not parent_scope or parent_scope in seen:
            break
        seen.add(parent_scope)
        chain.insert(0, parent_scope)
        group = groups.get(parent_scope)
    return (0 if scope.startswith("project:") else 1, tuple(chain), scope)


def _message(doc, base, sender):
    sections, report = doc["sections"], doc.get("report")
    try:
        labels = json.loads((Path(__file__).parent / "i18n" / ((doc.get("lang") or "en") + ".json")).read_text(encoding="utf-8"))
    except Exception:
        labels = {"subject": "AeroStator: what changed {day} ({count} projects)", "new": "New for you",
                  "leave": "No longer about this project", "all": "All daily updates"}
    subject = sections[0]["subject"] if len(sections) == 1 and not report else (
        labels["subject"].format(day=doc["day"], count=len(sections)))
    if not sections and not report:
        subject = labels.get("noticeSubject", "AeroStator: your daily updates {day}").format(day=doc["day"])
    if report:
        subject = report["subject"]
    text = [report["text"]] if report else []
    markup = [report["html"]] if report else []
    if doc["notices"]:
        kinds = {}
        for notice in doc["notices"]:
            kinds.setdefault(notice.get("kind") or "update", []).append(notice)
        lines, bullets = [], []
        for rows in kinds.values():
            summaries, links = [], []
            for notice in rows:
                summaries.append(notice.get("subject") or notice["body"].split("\n", 1)[0])
                links.extend(re.findall(r'https?://[^\s<>"\x27]+', notice["body"]))
            summary = "; ".join(dict.fromkeys(summaries))
            links = list(dict.fromkeys(links))
            lines.append("- " + summary + (" — " + " ".join(links) if links else ""))
            bullets.append("<li>" + html.escape(summary) + " ".join(
                ' <a href="' + html.escape(url, quote=True) + '">' + html.escape(url) + "</a>" for url in links) + "</li>")
        text.append(labels["new"] + ":\n" + "\n".join(lines))
        markup.append("<h2>" + html.escape(labels["new"]) + "</h2><ul>" + "".join(bullets) + "</ul>")
    for s in sections:
        text.append(s["title"] + "\n" + s["text"])
        markup.append("<section><h2>" + html.escape(s["title"]) + "</h2>" + s["html"] + "</section>")
    content_end = len(markup)
    grouped_links = {s["scope"]: s["title"] for s in sections}
    for notice in doc["notices"]:
        if notice.get("group") and notice["group"] not in grouped_links:
            grouped_links[notice["group"]] = notice.get("subject") or labels["leave"]
    if grouped_links:
        links = [(title, B.unsub_url(doc["email"], scope, base)) for scope, title in grouped_links.items()]
        text.append(labels["leave"] + ":\n" + "\n".join("- " + title + ": " + url for title, url in links))
        markup.append("<p>" + html.escape(labels["leave"]) + ":</p><ul>" + "".join('<li><a href="' + html.escape(url, quote=True) + '">' + html.escape(title) + "</a></li>" for title, url in links) + "</ul>")
    all_url = CP.prefs_url(base, doc["email"], doc.get("lang") or "en", action="unsubscribe")
    text.append(labels["all"] + ": " + all_url)
    markup.append('<p><a href="' + html.escape(all_url, quote=True) + '">' + html.escape(labels["all"]) + "</a></p>")
    msg = EmailMessage(policy=default.clone(max_line_length=998))
    msg["From"], msg["To"], msg["Subject"] = sender, doc["email"], subject
    msg["Date"], msg["Message-ID"] = formatdate(localtime=False), make_msgid()
    msg["List-Unsubscribe"] = "<" + CP.one_click_url(base, doc["email"]) + ">"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg["List-Id"] = "AeroStator daily updates <daily.aerostator.com>"
    msg.set_content("\n\n".join(text))
    if report and "</body>" in report["html"].lower():
        close_at = report["html"].lower().rfind("</body>")
        rich = report["html"][:close_at] + "\n".join(markup[1:]) + report["html"][close_at:]
    else:
        rich = B.shell(subject, "\n".join(markup[:content_end]), "\n".join(markup[content_end:]), doc.get("lang") or "en")
    msg.add_alternative(rich, subtype="html")
    return msg


def _drafts(rows, day):
    ids = {str(r.get("draft_id")) for r in rows if r.get("draft_id")}
    return [d for d in DS.list_drafts() if d.get("status") in DS.OPEN_STATUSES
            and (d.get("id") in ids or d.get("daily_approved") or d.get("daily_claimed"))
            and ((DS.get_settings(d["scope"])["mode"] == "auto" and not d.get("daily_approved"))
                 or d.get("daily_approved"))]


def _receipt(draft_id, email):
    folder = DS.root() / "daily"
    if not folder.is_dir():
        return None
    for day_dir in sorted(folder.iterdir(), reverse=True):
        if not day_dir.is_dir():
            continue
        doc = preview(day_dir.name, email)
        if not isinstance(doc, dict):
            continue
        if (any(s["draft_id"] == draft_id for s in doc.get("sections") or []) or
                any(s["draft_id"] == draft_id for s in doc.get("skipped") or [])):
            if doc.get("status") in ("sent", "skipped"):
                return doc
    return None


def _close(drafts, day):
    for d in drafts:
        recipients = {str(r.get("email") or "").lower() for r in d.get("recipients") or []}
        complete = True
        for email in recipients:
            doc = _receipt(d["id"], email)
            if not doc or doc.get("status") not in ("sent", "skipped") or not (
                any(s["draft_id"] == d["id"] for s in doc.get("sections") or []) or
                any(s["draft_id"] == d["id"] for s in doc.get("skipped") or [])
            ):
                complete = False
                break
        if complete:
            d["status"] = "sent"
            skipped = list(d.get("skipped") or [])
            skipped.extend({"email": email, "reason": s.get("reason", "access_changed")}
                           for email in recipients for s in (_receipt(d["id"], email) or {}).get("skipped") or []
                           if s["draft_id"] == d["id"])
            d["sent"] = {"at": DS.iso(), "by": (d.get("daily_approved") or {}).get("by", "auto (daily 06:00)"),
                         "sent": sum(1 for email in recipients if any(s["draft_id"] == d["id"]
                         for s in (_receipt(d["id"], email) or {}).get("sections") or [])),
                         "skipped": skipped, "failed": 0}
            DS.save_draft(d)
            DS.set_state(d["scope"], cursor=d["period"]["end"], draft_id=None)
            if not any(r.get("event") == "sent" and r.get("draft_id") == d["id"] for r in DS.read_log(d["scope"])):
                DS.append_log({"event": "sent", "scope": d["scope"], "draft_id": d["id"], "by": d["sent"]["by"],
                               "sent": d["sent"]["sent"], "failed": 0, "skipped": len(skipped)})


def _reconcile_closed():
    for d in DS.list_drafts():
        if d.get("status") != "sent" or not d.get("daily_claimed"):
            continue
        if DS.get_state(d["scope"]).get("draft_id") == d["id"]:
            DS.set_state(d["scope"], cursor=d["period"]["end"], draft_id=None)
        if not any(r.get("event") == "sent" and r.get("draft_id") == d["id"] for r in DS.read_log(d["scope"])):
            sent = d.get("sent") or {}
            DS.append_log({"event": "sent", "scope": d["scope"], "draft_id": d["id"],
                           "by": sent.get("by", "auto (daily 06:00)"), "sent": sent.get("sent", 0),
                           "failed": 0, "skipped": len(sent.get("skipped") or []), "ts": sent.get("at", DS.iso())})


def projected(day):
    """Read-only Admin view of sections waiting for the next daily run."""
    if not enabled() or day < day_for():
        return {}
    existing = {d.get("email") for d in view_day(day)}
    grouped = {}
    groups = {g.scope: g for g in B.list_groups()}
    for d in sorted(DS.list_drafts(), key=lambda row: _sort_key(row, groups)):
        if d.get("status") not in DS.OPEN_STATUSES:
            continue
        if DS.get_settings(d["scope"])["mode"] != "auto" and not d.get("daily_approved"):
            continue
        for r in d.get("recipients") or []:
            email = str(r.get("email") or "").lower()
            if not email or email in existing or _receipt(d["id"], email):
                continue
            if not _eligible(d, email):
                grouped.setdefault(email, []).append({"draft_id": d["id"], "scope": d["scope"],
                                                       "title": d.get("title") or d.get("subject")})
    try:
        from motor_ai_sim.digest import notices
        for email in notices.pending_recipients():
            if email not in existing:
                grouped.setdefault(email, [])
    except Exception:
        pass
    if (DS.root() / "daily" / "reports").is_dir():
        from motor_ai_sim.owner_report import send as OS
        for email in OS.recipients():
            if email not in existing and pending_report(email):
                grouped.setdefault(email, [])
    return grouped


def run(rows, *, now=None, deliver=None, sleep=time.sleep, delay_s=3.0, base_url=None, sender="", owner_report=None,
        owner_only=False):
    with _run_lock():
        return _run_locked(rows, now=now, deliver=deliver, sleep=sleep, delay_s=delay_s,
                           base_url=base_url, sender=sender, owner_report=owner_report, owner_only=owner_only)


def _run_locked(rows, *, now=None, deliver=None, sleep=time.sleep, delay_s=3.0, base_url=None, sender="", owner_report=None,
                owner_only=False):
    now = time.time() if now is None else now
    recovery_blocked = _reconcile_envelopes()
    _reconcile_closed()
    day, base = day_for(now), base_url or E.app_url()
    sender = sender or E.mail_from() or "noreply@aerostator.com"
    drafts = _drafts(rows, day)
    if owner_only:
        from motor_ai_sim.owner_report import send as OS
        owner_targets = set(OS.recipients())
        drafts = [d for d in drafts if any(str(r.get("email") or "").lower() in owner_targets
                                         for r in d.get("recipients") or [])]
    for d in drafts:
        if not d.get("daily_claimed"):
            d["daily_claimed"] = {"at": DS.iso(now)}
            d["opened"] = d.get("opened") or {"at": DS.iso(now), "by": "daily"}
            DS.save_draft(d)
    groups = {g.scope: g for g in B.list_groups()}
    drafts.sort(key=lambda d: _sort_key(d, groups))
    people = {str(r.get("email") or "").lower() for d in drafts for r in d.get("recipients") or []}
    owners = set()
    if owner_report:
        from motor_ai_sim.owner_report import send as OS
        owners = set(OS.recipients())
        people.update(owners)
        for owner in owners:
            _queue_report(day, owner, owner_report)
    else:
        report_root = DS.root() / "daily" / "reports"
        if report_root.is_dir():
            for day_dir in report_root.iterdir():
                for path in day_dir.glob("d-*.json") if day_dir.is_dir() else []:
                    rec = json_store.read_json(path, None)
                    if isinstance(rec, dict) and rec.get("status") == "pending":
                        people.add(rec["email"])
    # A previous day's failed envelope is immutable and must be retried before
    # planning any newer content for the same recipient.
    retry = {}
    folder = DS.root() / "daily"
    if folder.is_dir():
        for day_dir in sorted(folder.iterdir()):
            if day_dir.is_dir() and day_dir.name <= day:
                for old in list_day(day_dir.name):
                    if isinstance(old, dict) and old.get("status") in ("pending", "failed", "withheld"):
                        address = old.get("email")
                        if address and address not in retry:
                            retry[address] = old
                            people.add(address)
    try:
        from motor_ai_sim.digest import notices
        notices.prune_invalid()
        people.update(notices.pending_recipients())
    except (AttributeError, ImportError):
        pass
    if owner_only:
        people = set(owners)
        retry = {email: doc for email, doc in retry.items() if email in owners}
    outcome = []
    attempted = 0
    for email in sorted(people):
        if email in recovery_blocked:
            outcome.append({"email": email, "status": "error", "reason": "receipt_recovery_pending"})
            continue
        try:
            _sent_today_from_log(day, email)
            quota = json_store.read_json(_quota_path(day, email), None)
            if quota and (email not in retry or quota.get("envelope") != retry[email].get("id")):
                outcome.append({"email": email, "status": "already_sent_today"})
                continue
            doc = retry.get(email) or preview(day, email)
            if not doc:
                sections, skipped = [], []
                for d in drafts:
                    if email not in {str(r.get("email") or "").lower() for r in d.get("recipients") or []}:
                        continue
                    if _receipt(d["id"], email):
                        continue
                    reason = _eligible(d, email)
                    if reason:
                        skipped.append({"draft_id": d["id"], "reason": reason})
                    else:
                        # The group's shared body is the disclosure boundary.
                        # Only its existing per-recipient confirmation block is
                        # appended; unsubscribe links are collected in one footer.
                        confirm_text, confirm_html = B.confirm_block(d, email, base=base)
                        rendered = {"subject": d["subject"],
                                    "text": d["text_body"] + ("\n" + confirm_text if confirm_text else ""),
                                    "html": d["html_body"] + confirm_html}
                        sections.append({"draft_id": d["id"], "scope": d["scope"], "title": d.get("title") or d["subject"],
                                         "subject": rendered["subject"], "text": rendered["text"], "html": rendered["html"]})
                try:
                    notice_rows = notices.pending_for(email)
                except (NameError, AttributeError):
                    notice_rows = []
                notices_snapshot = [{"id": n["id"], "kind": n.get("kind"), "body": n.get("body") or n.get("subject") or "",
                                     "group": n.get("group"), "subject": n.get("subject")} for n in notice_rows]
                if notices_snapshot:
                    notices.claim([n["id"] for n in notices_snapshot])
                reports = _pending_reports(email) if email in owners or not owner_report else []
                report = _render_reports(reports)
                lang = "zh-CN" if any(r.get("email") == email and r.get("lang") == "zh-CN"
                                      for d in drafts for r in d.get("recipients") or []) else CP.last_lang(email) or "en"
                if not (sections or notices_snapshot or report or skipped):
                    continue
                doc = _save_once({"id": _id(day, email), "day": day, "email": email, "created_at": DS.iso(),
                                  "status": "pending", "sections": sections, "skipped": skipped,
                                  "notices": notices_snapshot, "report": report,
                                  "report_days": [r["day"] for r in reports], "lang": CP.norm_lang(lang)})
                # Persist the exact MIME before SMTP is even attempted. A failed
                # delivery retries the same message, links and confirmation tokens.
                def freeze(cur):
                    if "mime" not in cur:
                        cur["mime"] = _message(cur, base, sender).as_string()
                doc = json_store.mutate_json(_path(day, email), freeze, default={})
            if not (doc["sections"] or doc["notices"] or doc.get("report")):
                _status(doc, "skipped", "all_sections_ineligible")
                outcome.append({"email": email, "status": "skipped"})
                continue
            if not doc.get("mime"):
                if mailing.read_log(DS.sendlog_file(doc["id"])):
                    outcome.append({"email": email, "status": "withheld", "reason": "missing_frozen_message"})
                    continue
                def freeze_recovered(cur):
                    cur["mime"] = _message(cur, base, sender).as_string()
                doc = json_store.mutate_json(_path(doc["day"], email), freeze_recovered, default={})
            # Recheck the frozen sections immediately before an attempt. A revoked
            # section cannot be taken out of an already attempted envelope safely.
            prior_state = mailing.log_state(mailing.read_log(DS.sendlog_file(doc["id"])), doc["id"]).get(email)
            if prior_state == "sent":
                sent_rows = [r for r in mailing.read_log(DS.sendlog_file(doc["id"]))
                             if r.get("status") == "sent" and r.get("user") == email]
                if sent_rows:
                    _finish_sent(doc, sent_rows[-1])
                outcome.append({"email": email, "status": "sent"})
                continue
            invalid = [s for s in doc["sections"] if (d := DS.load_draft(s["draft_id"])) is None
                       or _eligible(d, email)]
            notice_ids = {n["id"] for n in doc["notices"]}
            try:
                invalid_notice_ids = notice_ids - notices.valid_ids(email, list(notice_ids))
            except (NameError, AttributeError):
                invalid_notice_ids = notice_ids
            invalid_report = False
            if doc.get("report"):
                from motor_ai_sim.owner_report import send as OS
                invalid_report = email not in OS.recipients() or CP.is_unsubscribed_all(email)
            if invalid or invalid_notice_ids or invalid_report:
                if prior_state == "attempt":
                    _status(doc, "withheld", "access_changed_after_attempt")
                    outcome.append({"email": email, "status": "withheld"})
                    continue
                bad_ids = {s["draft_id"] for s in invalid}
                deferred_ids = {s["draft_id"] for s in invalid
                                if (d := DS.load_draft(s["draft_id"])) and _eligible(d, email) == "approval_pending"}
                if invalid_report:
                    _ack_reports(doc, status="dropped")
                def remove_revoked(cur):
                    cur["sections"] = [s for s in cur["sections"] if s["draft_id"] not in bad_ids]
                    cur["skipped"] += [{"draft_id": did, "reason": "access_changed"} for did in bad_ids - deferred_ids]
                    cur.setdefault("deferred", []).extend({"draft_id": did, "reason": "approval_pending"} for did in deferred_ids)
                    cur["notices"] = [n for n in cur["notices"] if n["id"] not in invalid_notice_ids]
                    if invalid_report:
                        cur["report"] = None
                        cur["report_days"] = []
                        cur["report_skip_reason"] = "no_longer_a_recipient"
                doc = json_store.mutate_json(_path(doc["day"], email), remove_revoked, default={})
                def refreeze(cur):
                    cur["mime"] = _message(cur, base, sender).as_string()
                doc = json_store.mutate_json(_path(doc["day"], email), refreeze, default={})
                if not (doc["sections"] or doc["notices"] or doc.get("report")):
                    _status(doc, "skipped", "all_sections_ineligible")
                    outcome.append({"email": email, "status": "skipped"})
                    continue
            log_file = DS.sendlog_file(doc["id"])
            plan = mailing.plan(doc["id"], [mailing.Recipient(email, "", doc.get("lang") or "en")], [], mailing.read_log(log_file), retry_failed=True)
            if not plan.to_send:
                status = mailing.log_state(mailing.read_log(log_file), doc["id"]).get(email)
                if status == "attempt":
                    _status(doc, "withheld", "delivery_outcome_unknown")
                if status == "sent":
                    sent_rows = [r for r in mailing.read_log(log_file) if r.get("status") == "sent" and r.get("user") == email]
                    if sent_rows:
                        _finish_sent(doc, sent_rows[-1])
                outcome.append({"email": email, "status": status or "skipped"})
                continue
            if attempted:
                sleep(delay_s)
            attempted += 1
            result = mailing.send(plan, deliver=deliver or E.deliver, log_file=log_file, base_url=base, api_base=base,
                                  sender=sender, delay_s=delay_s, sleep=sleep, now=lambda: now,
                                  build=lambda _r, doc=doc: Parser(policy=default).parsestr(doc["mime"]))
            status = mailing.log_state(mailing.read_log(log_file), doc["id"]).get(email)
            if status == "sent":
                sent_rows = [r for r in mailing.read_log(log_file) if r.get("status") == "sent" and r.get("user") == email]
                if sent_rows:
                    _finish_sent(doc, sent_rows[-1])
            else:
                _status(doc, "failed", result.get("aborted", ""))
            outcome.append({"email": email, "status": status, "sent": result["sent"], "failed": result["failed"]})
        except Exception as exc:
            outcome.append({"email": email, "status": "error", "reason": type(exc).__name__})
    _close(drafts, day)
    return outcome
