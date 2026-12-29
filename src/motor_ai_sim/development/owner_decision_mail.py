"""One mail to the OWNER when a calculation may start (owner 2026-12-10: «про новые проекты нужно сразу кидать мне письмо, когда они
появляются, что начинать расчет»).

The staff mail of ``_notify_staff`` goes to the NDA / support address and reads like a notification; the 2026-12-09 submit was not
noticed for a day.  This one is addressed directly To the owner, its subject reads as a decision, and its body carries what the owner
needs to answer the coordinator: who submitted, the key numbers, what the completeness check says is missing, the link, and the three
answers (simulate on existing sizes / optimise geometry / not now).  Sent at once on every NEW submitted version (an unchanged re-submit
creates no version and so sends nothing) and on a new CUSTOMER project (a staff member's own project sends nothing).

No prices (the target price, budget and every commercial field stay out), nothing is sent to the customer, and nothing here ever
raises: a mail failure only logs a warning.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

log = logging.getLogger(__name__)

ANSWERS = ("1) Simulate on existing sizes", "2) Optimise geometry", "3) Not now")
SUBJECT_SPEC = "[AeroStator] DECISION: new specification - start the calculation? {title}"
SUBJECT_PROJECT = "[AeroStator] DECISION: new customer project - start the calculation? {title}"
SUBJECT_UNSUBMITTED = "[AeroStator] DECISION: specification NOT SUBMITTED - start the calculation? {title}"
#: a draft with the key numbers that nobody changed for this long and that was never submitted is put to the owner (owner 2026-12-10:
#: «нужно обязательно реагировать на любой проект даже если он не засабмичен»)
STALE_HOURS = 24.0
NOTICE_FILE = "owner_decision_notice.json"


def owner_address() -> str:
    """The owner's own address: ``OWNER_DECISION_EMAIL``, else the first ``ADMIN_EMAILS`` entry, else the NDA / admin notification address.
    Empty (nothing configured) = no mail."""
    env = (os.environ.get("OWNER_DECISION_EMAIL") or "").strip()
    if env:
        return env
    first = [e.strip() for e in (os.environ.get("ADMIN_EMAILS") or "").split(",") if e.strip()]
    if first:
        return first[0]
    try:
        from motor_ai_sim import nda
        return nda.admin_address()
    except Exception:                                       # noqa: BLE001
        return ""


def _line(s: Any, limit: int = 200) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _quantities(draft: dict) -> str:
    q = (((draft or {}).get("production") or {}).get("quantities") or {}).get("value")
    if not isinstance(q, dict):
        return ""
    names = (("prototypes", "prototypes"), ("pre_series", "pre-series"), ("series_per_year", "series per year"))
    bits = []
    for key, label in names:
        v = q.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not v:
            continue
        bits.append(f"{v:g} {label}")
    return ", ".join(bits)


def _answers(recommended: Optional[str]) -> list:
    out = ["Your answer to the coordinator (one of):"]
    for a in ANSWERS:
        out.append(f"  {a}" + ("   <- the form says an existing size" if recommended == a else ""))
    return out


def _who(user: dict, project: dict) -> list:
    from motor_ai_sim.development import access
    email = " ".join(str(user.get("email") or "?").split())
    return [f"Submitted by: {email} ({'staff' if access.is_engineer(user) else 'customer'})",
            f"Organisation: {_line(project.get('customer_org') or '-')}"]


def build_spec(user: dict, project_id: str, version: dict, project: dict, *, base: str, changed: Optional[list] = None) -> tuple:
    """(subject, plain-text body) for one submitted specification version (pure)."""
    from motor_ai_sim import owner_queue_events as OQE
    from motor_ai_sim.development import models, spec_confirmation as SC
    draft = version.get("draft") or {}
    title = _line(project.get("title") or project_id, 120)
    n = int(version.get("version") or 1)
    comp = models.completeness(draft)
    lines = [f"New specification v{n} for \"{title}\" - decide whether the calculation starts.", "", *_who(user, project), ""]
    summary = SC.summary_lines(draft, "en")
    lines += ["Key numbers:", *(summary or ["- (nothing answered in the key fields yet)"])]
    qty = _quantities(draft)
    if qty:
        lines.append(f"- Quantities: {qty}")
    lines += ["", OQE.completeness_line(comp)]
    miss = comp.get("simulation_missing") or []
    if miss:
        lines.append("Missing for the simulation: " + ", ".join(_line(m.get("label") or m.get("field"), 60) for m in miss[:8])
                     + (f", +{len(miss) - 8}" if len(miss) > 8 else ""))
    if comp.get("invalid"):
        lines.append(f"Invalid or contradictory answers: {int(comp['invalid'])} (open the form)")
    if changed:
        lines.append(f"Changed since v{n - 1}: " + ", ".join(changed[:15]) + (f", +{len(changed) - 15}" if len(changed) > 15 else ""))
    rec = ANSWERS[0] if OQE.od_mode(draft) == "existing" else None
    lines += ["", f"{base}/projects/{project_id}/specification", "", *_answers(rec), ""]
    return SUBJECT_SPEC.format(title=title), "\n".join(lines)


def build_project(user: dict, project_id: str, project: dict, *, base: str) -> tuple:
    """(subject, plain-text body) for a new customer project, before any specification exists (pure)."""
    title = _line(project.get("title") or project_id, 120)
    lines = [f"A customer opened a new project \"{title}\" - no specification is submitted yet.", "", *_who(user, project), "",
             f"{base}/projects/{project_id}/specification", "",
             "The calculation can start once the specification is submitted; you get one more mail then.", "", *_answers(None), ""]
    return SUBJECT_PROJECT.format(title=title), "\n".join(lines)


def _send(subject: str, body: str, submitter: dict, project_id: str = "") -> bool:
    to = owner_address()
    if not to or "@" not in to:
        return False
    if str(submitter.get("email") or "").strip().lower() == to.lower():
        return False                                        # the owner's own action needs no mail to himself
    from motor_ai_sim import auth_email as E
    from motor_ai_sim.digest import notices
    if notices.enabled():
        notices.enqueue(to, "owner-decision", subject, body, project_id=project_id,
                        identity=f"decision:{subject}:{body}", valid={"project_id": project_id} if project_id else {})
        return True
    return bool(E.send(to, subject, body, kind="owner-decision"))


def spec_submitted(user: dict, project_id: str, version: dict, project: Optional[dict] = None) -> bool:
    """The mail for a NEW specification version.  Never raises."""
    try:
        from motor_ai_sim import auth_email as E, owner_queue_events as OQE
        from motor_ai_sim.development import store
        n = int(version.get("version") or 1)
        changed = None
        if n > 1:
            prev = store.load_json(project_id, f"spec/v{n - 1}.json", None)
            changed = OQE.changed_fields((prev or {}).get("draft"), version.get("draft") or {}) if isinstance(prev, dict) else None
        subject, body = build_spec(user, project_id, version, project or {}, base=E.app_url(), changed=changed)
        return _send(subject, body, user, project_id)
    except Exception:                                       # noqa: BLE001 - never block the submit
        log.warning("owner decision mail for the specification submit of %s failed", project_id, exc_info=True)
        return False


def project_created(user: dict, project_id: str, project: Optional[dict] = None) -> bool:
    """The mail for a new CUSTOMER project (staff's own projects send nothing).  Never raises."""
    try:
        from motor_ai_sim import auth_email as E
        from motor_ai_sim.development import access, store
        if access.is_engineer(user):
            return False
        subject, body = build_project(user, project_id, project or store.get_project(project_id) or {}, base=E.app_url())
        return _send(subject, body, user, project_id)
    except Exception:                                       # noqa: BLE001 - never block the project
        log.warning("owner decision mail for the new project %s failed", project_id, exc_info=True)
        return False


# ── a draft with the key numbers that is still not submitted (owner 2026-12-10) ──────────────────────────────────────────────

def _has_key_numbers(draft: dict) -> bool:
    """The application AND at least one operating point are answered (the numbers a calculation starts from)."""
    from motor_ai_sim.development import spec_confirmation as SC
    fields = (draft or {}).get("fields") or {}
    app = SC._active(fields, "1_1")
    pts = SC._points(SC._active(fields, "key_points"), SC.TEXTS["en"], "en")
    return bool(isinstance(app, str) and app.strip() and pts)


def _fingerprint(draft: dict) -> str:
    """What "changes materially" means: the key-number lines and the quantities of the mail (a typo in a free text is not one)."""
    import hashlib
    from motor_ai_sim.development import spec_confirmation as SC
    blob = "\n".join(SC.summary_lines(draft or {}, "en")) + "|" + _quantities(draft or {})
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _customer_project(project: dict) -> bool:
    """A project a customer opened and nobody has taken over yet (``create_project_for``: ``auto_title`` and no engineer in charge)."""
    return bool(project.get("auto_title")) and not str(project.get("owner_engineer") or "").strip()


def unsubmitted_rows(now: Optional[float] = None) -> list:
    """Every open customer project that has a draft with the key numbers and no submitted version: ``{id, title, org, who, age_h, last_change,
    fingerprint, draft, mailed}`` (``mailed`` = this very content was already put to the owner).  Read only; a project that cannot be read is
    skipped.  ``age_h`` = hours since the draft last changed."""
    import time as _time
    from motor_ai_sim.development import members, store
    from motor_ai_sim.owner_report.sources import ts_of
    now = _time.time() if now is None else float(now)
    out = []
    for project in store.list_projects():
        pid = str(project.get("id") or "")
        try:
            if not _customer_project(project) or str(project.get("status") or "") == "closed":
                continue
            idx = store.load_json(pid, "spec/index.json", {"versions": []})
            if (idx or {}).get("versions"):
                continue
            cur = store.load_json(pid, "draft.json", None)
            draft = (cur or {}).get("draft") if isinstance(cur, dict) else None
            if not isinstance(draft, dict) or not _has_key_numbers(draft):
                continue
            changed = ts_of((cur or {}).get("updated_at")) or ts_of(project.get("updated_at")) or now
            fp = _fingerprint(draft)
            notice = store.load_json(pid, NOTICE_FILE, {}) or {}
            who = next((str(m.get("email") or "") for m in members.own(project) if m.get("role") in ("owner", "customer")), "")
            out.append({"id": pid, "title": _line(project.get("title") or pid, 120), "org": _line(project.get("customer_org") or "-"), "who": who,
                        "age_h": max(0.0, (now - changed) / 3600.0), "last_change": changed, "fingerprint": fp, "draft": draft, "project": project,
                        "mailed": notice.get("fingerprint") == fp})
        except Exception:                                   # noqa: BLE001 - one broken project hides no other
            log.warning("unsubmitted drafts: project %s unreadable", pid, exc_info=True)
    return out


def build_unsubmitted(row: dict, *, base: str) -> tuple:
    """(subject, plain-text body) for a draft with the key numbers that is not submitted (pure)."""
    from motor_ai_sim import owner_queue_events as OQE
    from motor_ai_sim.development import models, spec_confirmation as SC
    draft, pid = row["draft"], row["id"]
    comp = models.completeness(draft)
    lines = [f"The customer project \"{row['title']}\" has a draft with the key numbers, but NO specification is submitted "
             f"(the draft did not change for {row['age_h']:.0f} h).", "", f"Account: {row['who'] or '-'} (customer)", f"Organisation: {row['org']}", ""]
    summary = SC.summary_lines(draft, "en")
    lines += ["Key numbers (from the draft):", *(summary or ["- (nothing answered in the key fields yet)"])]
    qty = _quantities(draft)
    if qty:
        lines.append(f"- Quantities: {qty}")
    lines += ["", OQE.completeness_line(comp)]
    miss = comp.get("simulation_missing") or []
    if miss:
        lines.append("Missing for the simulation: " + ", ".join(_line(m.get("label") or m.get("field"), 60) for m in miss[:8])
                     + (f", +{len(miss) - 8}" if len(miss) > 8 else ""))
    rec = ANSWERS[0] if OQE.od_mode(draft) == "existing" else None
    lines += ["", f"{base}/projects/{pid}/specification", "", *_answers(rec), "",
              "You get this mail once for this content; a new one only if the key numbers change and the draft stays unsubmitted again."]
    return SUBJECT_UNSUBMITTED.format(title=row["title"]), "\n".join(lines)


def send_unsubmitted(now: Optional[float] = None, hours: float = STALE_HOURS) -> list:
    """Mail the owner for every draft in :func:`unsubmitted_rows` that is at least ``hours`` old and whose content was not mailed yet; record
    the content print on the project (so once per content).  Returns the ids mailed.  Part of the scheduled daily run.  Never raises."""
    sent: list = []
    try:
        from motor_ai_sim import auth_email as E
        from motor_ai_sim.development import store
        import time as _time
        for row in unsubmitted_rows(now):
            if row["mailed"] or row["age_h"] < float(hours):
                continue
            try:
                subject, body = build_unsubmitted(row, base=E.app_url())
                if _send(subject, body, {"email": row["who"]}, row["id"]):
                    store.save_json(row["id"], NOTICE_FILE, {"fingerprint": row["fingerprint"], "sent_at": _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())})
                    sent.append(row["id"])
            except Exception:                               # noqa: BLE001 - one project never stops the others
                log.warning("owner decision mail for the unsubmitted draft %s failed", row["id"], exc_info=True)
    except Exception:                                       # noqa: BLE001
        log.warning("owner decision mails for unsubmitted drafts failed", exc_info=True)
    return sent


def report_lines(now: Optional[float] = None, hours: float = STALE_HOURS) -> list:
    """The lines of the daily owner report: one per unsubmitted draft with the key numbers (``(ts, text, project_id)``).  Never raises."""
    try:
        return [(r["last_change"], f"{r['title']} ({r['org']}): key numbers filled, NOT submitted - unchanged for {r['age_h']:.0f} h; "
                 + ("decision mail sent" if r["mailed"] else ("decision mail due" if r["age_h"] >= hours else f"decision mail after {hours:.0f} h")), r["id"])
                for r in unsubmitted_rows(now)]
    except Exception:                                       # noqa: BLE001
        log.warning("owner report: unsubmitted drafts unreadable", exc_info=True)
        return []


if __name__ == "__main__":
    # ``python -m motor_ai_sim.development.owner_decision_mail`` - the same scan the daily owner report runs; a host timer may call it every hour
    # so a draft is put to the owner soon after it has been unchanged for STALE_HOURS (the daily run alone does it at 06:00).
    import sys
    done = send_unsubmitted()
    print("owner decision mails for unsubmitted drafts: %s" % (", ".join(done) or "none"))
    sys.exit(0)
