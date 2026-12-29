"""Durable queue for account notices that belong in the next daily letter.

The queue deliberately stores the already authorised text and recipient.  A
daily builder must never reconstruct an action with a broader audience.
"""
from __future__ import annotations

import os
import time
import uuid
from typing import Optional

from motor_ai_sim import json_store
from motor_ai_sim.digest import store


def enabled() -> bool:
    """Whether the one-letter policy is active (default on)."""
    return str(os.environ.get("MOTRES_DAILY_ONE_LETTER", "on")).strip().lower() not in {"off", "0", "false", "no"}


def queue_file():
    return store.root() / "notices.json"


def enqueue(email: str, kind: str, subject: str, body: str, *, project_id: str = "", group: str = "",
            identity: str = "", valid: Optional[dict] = None, urgent: bool = False, at: Optional[float] = None) -> dict:
    """Append one notice, coalescing repeats of the same kind and identity.

    ``valid`` is a small re-check descriptor consumed by :func:`pending`; it
    keeps stale member/project actions out after deletion or removal.
    """
    email = str(email or "").strip().lower()
    kind = str(kind or "").strip().lower()
    if not email or "@" not in email or not kind:
        raise ValueError("notice recipient and kind are required")
    row = {"id": uuid.uuid4().hex, "email": email, "kind": kind,
           "subject": str(subject or ""), "body": str(body or ""), "project_id": str(project_id or ""),
           "group": str(group or (store.project_scope(project_id) if project_id else "")), "identity": str(identity or project_id or ""),
           "valid": valid if isinstance(valid, dict) else {}, "urgent": bool(urgent),
           "created_at": float(at if at is not None else time.time()), "status": "pending"}
    result = {}
    def mutate(doc):
        rows = doc if isinstance(doc, list) else []
        for old in rows:
            if (isinstance(old, dict) and old.get("status") == "pending" and old.get("email") == email
                    and old.get("kind") == kind and old.get("identity") == row["identity"]):
                result["row"] = old
                return rows
        rows.append(row)
        result["row"] = row
        return rows
    json_store.mutate_json(queue_file(), mutate, default=[])
    return dict(result["row"])


def pending(*, email: Optional[str] = None) -> list[dict]:
    rows = json_store.read_json(queue_file(), [])
    out = [r for r in rows if isinstance(r, dict) and r.get("status") in ("pending", "claimed")
           and (email is None or str(r.get("email")).lower() == str(email).lower())]
    return sorted(out, key=lambda r: (str(r.get("email")), float(r.get("created_at") or 0)))


def _valid(row: dict) -> bool:
    """Recheck access at delivery time; an unavailable store fails closed."""
    v = row.get("valid") or {}
    if v.get("invalid") is True:
        return False
    from motor_ai_sim import comm_prefs, users
    account = users.get_user(row["email"])
    staff_kind = row.get("kind") in {"project-admin", "order-requested", "private-requested", "owner-decision"}
    if staff_kind:
        from motor_ai_sim import nda
        from motor_ai_sim.development import owner_decision_mail
        allowed = {str(nda.admin_address() or "").lower(), str(owner_decision_mail.owner_address() or "").lower()}
        if row["email"] not in allowed:
            return False
    elif row.get("kind") == "project-member" and v.get("member"):
        pass  # the pending invite authorises this address before account creation
    elif not account or account.get("disabled") or account.get("kind") == "agent" or not users.is_verified(account):
        return False
    if account and (account.get("disabled") or account.get("kind") == "agent"):
        return False
    if comm_prefs.is_unsubscribed_all(row["email"]):
        return False
    group = str(row.get("group") or "")
    if group:
        settings = store.get_settings(group)
        if settings.get("mode") == "off" or row["email"] in settings.get("optouts", []):
            return False
        if settings.get("recipients") == "chosen" and row["email"] not in settings.get("chosen", []):
            return False
    pid = str(v.get("project_id") or row.get("project_id") or "")
    if pid:
        from motor_ai_sim.development import store as projects
        project = projects.get_project(pid)
        if not project:
            return False
        if v.get("member"):
            from motor_ai_sim.development import members
            people = [*members.effective(project), *(project.get("pending_invites") or [])]
            if not any(str(m.get("email") or "").lower() == row["email"] for m in people if isinstance(m, dict)):
                return False
        if v.get("order_request"):
            if not any(str(r.get("id")) == str(v["order_request"]) for r in project.get("order_requests", []) if isinstance(r, dict)):
                return False
    production = v.get("production")
    if production:
        from motor_ai_sim.production import store as productions, revision_alert
        parsed = str(production).split("/", 1)
        if len(parsed) != 2:
            return False
        die, config = parsed
        doc = productions.load_file(die, config, "production.json")
        if not doc:
            return False
        production_members = {r["email"]: r["role"] for r in revision_alert.recipients(doc)}
        if not v.get("price_right") and row["email"] not in production_members:
            return False
        if v.get("revision") is not None:
            revisions = productions.load_file(die, config, "revisions.json").get("revisions") or []
            revision = next((r for r in revisions if str(r.get("number")) == str(v["revision"])), None)
            if not revision or any(str(a.get("email") or "").lower() == row["email"] for a in revision.get("acknowledgements") or []):
                return False
            from motor_ai_sim.production import scope
            cats = scope.member_categories(row["email"], doc)
            if cats is not None and (not scope.cached(die, config, cats).revision_touches(revision)
                                     or v.get("categories") != sorted(cats)):
                return False
            if row.get("kind") == "revision-alert" and cats is not None:
                scoped = scope.cached(die, config, cats).revision(revision, row["email"])
                if revision_alert.build(die, config, doc, scoped)["body"] != row.get("body"):
                    return False
            if production_members.get(row["email"]) == "oem":
                from motor_ai_sim.digest.build import _has_nda
                if not _has_nda(row["email"], "oem", account):
                    return False
        if v.get("price_right"):
            from motor_ai_sim.production import order_quotes
            if row["email"] not in order_quotes.recipients(doc):
                return False
            if v.get("order_id") and not any(str(o.get("id")) == str(v["order_id"])
                                             for o in productions.load_file(die, config, "orders.json").get("orders", [])
                                             if isinstance(o, dict)):
                return False
    return True


def pending_for(email: str) -> list[dict]:
    """Pending recipient notices, excluding actions invalidated before the run."""
    result = []
    for row in pending(email=email):
        try:
            if row.get("kind") not in {"project-admin", "order-requested", "private-requested", "owner-decision", "project-member"}:
                from motor_ai_sim import users
                account = users.get_user(email)
                if account is None or not users.is_verified(account):
                    continue  # wait for the account; a pending invitation is still valid
            group = str(row.get("group") or "")
            if group and row.get("status") != "claimed" and store.get_settings(group).get("mode") == "approve":
                draft_id = store.get_state(group).get("draft_id")
                draft = store.load_draft(draft_id) if draft_id else None
                if not draft or not draft.get("daily_approved"):
                    continue
            if _valid(row):
                result.append(row)
        except Exception:
            # Missing access data must never leak a stored action into a letter.
            continue
    return result


def prune_invalid() -> int:
    """Record stale actions as dropped during the scheduled run."""
    stale = []
    for row in pending():
        try:
            if not _valid(row):
                stale.append(row["id"])
        except Exception:
            continue  # an unavailable access store is retryable, not a deletion
    if stale:
        acknowledge(stale, status="dropped", reason="no longer valid")
    return len(stale)


def claim(ids: list[str]) -> None:
    """Reserve reviewed occurrences just before saving the daily envelope."""
    wanted = set(ids)
    def mutate(rows):
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("id") in wanted and row.get("status") == "pending":
                row["status"] = "claimed"
        return rows
    json_store.mutate_json(queue_file(), mutate, default=[])


def pending_recipients() -> set[str]:
    """Addresses with at least one currently deliverable queued action."""
    return {email for email in {row["email"] for row in pending()} if pending_for(email)}


def valid_ids(email: str, ids: list[str]) -> set[str]:
    """Recheck a saved envelope immediately before transport, without changes."""
    wanted = set(ids)
    result = set()
    for row in pending(email=email):
        if row.get("id") not in wanted:
            continue
        # A transient access-store error must defer the frozen envelope;
        # it is not proof that the original notice became invalid.
        if _valid(row):
            result.add(row["id"])
    return result


def claim_first_invitation(email: str) -> bool:
    """Atomically reserve the sole immediate invitation for an address with no sign-in."""
    from motor_ai_sim import sessions, users
    email = str(email or "").strip().lower()
    try:
        sessions._load()  # list_all deliberately masks read errors; invitations must fail closed.
        if sessions.list_all(email):
            return False
        events = sessions.read_events(limit=1000000, email=email)
        if any(e.get("event") == "login" for e in events):
            return False
        account = users.get_user(email)
        if account:
            # The session registry is swept.  An existing account only qualifies
            # when the auth-event archive covers its whole lifetime.
            archive = sessions.read_events(limit=1000000)
            created = store.parse_ts(account.get("created_at") or account.get("created"))
            earliest = store.parse_ts(archive[-1].get("t") or archive[-1].get("ts")) if archive else None
            if created is None or earliest is None or earliest > created:
                return False
    except Exception:
        return False
    claimed = {"yes": False}
    path = store.root() / "first_invitations.json"
    def mutate(doc):
        if not isinstance(doc, dict):
            doc = {}
        key = email.strip().lower()
        if key not in doc:
            doc[key] = time.time()
            claimed["yes"] = True
        return doc
    json_store.mutate_json(path, mutate, default={})
    return claimed["yes"]


def mark_signed_in(email: str) -> None:
    """Keep sign-in history when the short-lived session registry is swept."""
    key = str(email or "").strip().lower()
    if not key:
        return
    path = store.root() / "first_invitations.json"
    def mutate(doc):
        if not isinstance(doc, dict):
            doc = {}
        doc[key] = "signed_in"
        return doc
    json_store.mutate_json(path, mutate, default={})


def acknowledge(ids: list[str], *, status: str = "included", reason: str = "") -> None:
    wanted = {str(x) for x in ids}
    def mutate(rows):
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict) and str(r.get("id")) in wanted:
                r["status"] = status
                r["handled_at"] = time.time()
                if reason: r["reason"] = reason
        return rows
    json_store.mutate_json(queue_file(), mutate, default=[])

