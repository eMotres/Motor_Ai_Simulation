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


def _send(subject: str, body: str, submitter: dict) -> bool:
    to = owner_address()
    if not to or "@" not in to:
        return False
    if str(submitter.get("email") or "").strip().lower() == to.lower():
        return False                                        # the owner's own action needs no mail to himself
    from motor_ai_sim import auth_email as E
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
        return _send(subject, body, user)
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
        return _send(subject, body, user)
    except Exception:                                       # noqa: BLE001 - never block the project
        log.warning("owner decision mail for the new project %s failed", project_id, exc_info=True)
        return False
