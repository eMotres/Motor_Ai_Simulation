"""Pending actions: what an MCP agent prepared and its PERSON confirms (owner 2026-12-17: «все сабмиты и подтверждения пускай пока
делают люди»; agent_actions.SUBMIT_CONFIRM).

Stored per project in ``agent_pending.json`` (``{"actions": [...]}``), one row per prepared action:
``{id, kind, project_id, person, agent: {agent, credential_id, credential_kind}, created_at, expires_at, status, payload, fingerprint,
decided_at, decided_by, result}``.

* ``person`` is the account the agent acted for: only that person confirms or rejects, signed in on the web (never with a key).
* ``payload`` is the EXACT content the agent prepared; ``fingerprint`` is a hash of the state it was prepared against.  A confirm whose
  state no longer matches is refused and nothing runs (the person reviews what is current and the agent prepares again).
* An action not decided within ``agent_actions.PENDING_TTL_S`` (7 days) reads as ``expired`` and can no longer be confirmed.

Kinds handled today: ``spec_submit`` (MCP ``submit_spec``).  A kind with no handler cannot be created (fail closed)."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any, Dict, List, Optional

from motor_ai_sim import agent_actions as AA
from motor_ai_sim.development import store

FILE = "agent_pending.json"
KINDS = ("spec_submit",)
OPEN, CONFIRMED, REJECTED, EXPIRED, FAILED = "pending", "confirmed", "rejected", "expired", "failed"


class PendingError(ValueError):
    """A confirm / reject that cannot happen, with the reason the person reads (``status`` = the HTTP code)."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def _now() -> float:
    return time.time()


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _email(v: Any) -> str:
    return str(v or "").strip().lower()


def spec_fingerprint(project_id: str) -> Dict[str, Any]:
    """The state a specification submit is prepared against: the draft's revision and a hash of its content."""
    from motor_ai_sim.development import spec_proposals
    wrapper = spec_proposals.draft_wrapper(project_id)
    draft = wrapper.get("draft") or {}
    h = hashlib.sha256(json.dumps(draft, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
    return {"revision": int(wrapper.get("revision", 0)), "draft_sha256": h}


def _with_status(row: dict, now: float) -> dict:
    if row.get("status") == OPEN and float(row.get("expires_at_s") or 0) <= now:
        row = {**row, "status": EXPIRED}
    return row


def create(project_id: str, *, kind: str, person: str, principal: Any, payload: dict, fingerprint: dict, what: str) -> dict:
    """Store a prepared action for ``person``; returns the stored row."""
    if kind not in KINDS:
        raise PendingError(f"no pending action of kind {kind!r}", 422)
    now = _now()
    row = {"id": "pa-" + secrets.token_hex(6), "kind": kind, "project_id": project_id, "person": _email(person),
           "agent": AA.agent_label(principal), "what": str(what)[:300],
           "created_at": _iso(now), "expires_at": _iso(now + AA.PENDING_TTL_S), "expires_at_s": now + AA.PENDING_TTL_S,
           "status": OPEN, "payload": dict(payload), "fingerprint": dict(fingerprint)}

    def mut(doc):
        rows = [r for r in (doc.get("actions") or []) if isinstance(r, dict)]
        rows.append(row)
        doc["actions"] = rows[-500:]
    store.mutate_json(project_id, FILE, mut, default={"actions": []})
    store.append_audit(project_id, row["person"], "prepare", "agent_pending", row["id"],
                       {"via": "mcp", **row["agent"], "kind": kind, "payload": row["payload"]})
    return row


def list_for(project_id: str, person: str, *, include_closed: bool = False) -> List[dict]:
    """The person's actions of this project (open first, newest first); closed ones only when asked."""
    now, who = _now(), _email(person)
    rows = [_with_status(r, now) for r in (store.load_json(project_id, FILE, {"actions": []}).get("actions") or [])
            if isinstance(r, dict) and _email(r.get("person")) == who]
    if not include_closed:
        rows = [r for r in rows if r.get("status") == OPEN]
    rows.sort(key=lambda r: (r.get("status") != OPEN, str(r.get("created_at") or "")), reverse=False)
    return [{k: v for k, v in r.items() if k != "expires_at_s"} for r in rows]


def _decide(project_id: str, action_id: str, person: str, status: str, result: Optional[dict] = None) -> dict:
    out: Dict[str, Any] = {}

    def mut(doc):
        for r in doc.get("actions") or []:
            if isinstance(r, dict) and r.get("id") == action_id:
                r.update(status=status, decided_at=_iso(_now()), decided_by=_email(person))
                if result is not None:
                    r["result"] = result
                out.update(r)
    store.mutate_json(project_id, FILE, mut, default={"actions": []})
    return out


def _open_row(project_id: str, action_id: str, person: str) -> dict:
    now = _now()
    for r in store.load_json(project_id, FILE, {"actions": []}).get("actions") or []:
        if isinstance(r, dict) and r.get("id") == action_id:
            if _email(r.get("person")) != _email(person):
                break                                                   # another person's action reads as missing
            r = _with_status(r, now)
            if r.get("status") != OPEN:
                raise PendingError(f"this action is {r.get('status')}; nothing was done", 409)
            return r
    raise PendingError("no such pending action", 404)


def reject(project_id: str, action_id: str, person: str) -> dict:
    row = _open_row(project_id, action_id, person)
    out = _decide(project_id, action_id, person, REJECTED)
    store.append_audit(project_id, _email(person), "reject", "agent_pending", action_id, {"via": "web", **(row.get("agent") or {})})
    return out


def confirm(project_id: str, action_id: str, user: dict) -> dict:
    """Run the prepared action AS the person, only if what it was prepared against is unchanged."""
    person = _email(user.get("email"))
    row = _open_row(project_id, action_id, person)
    if row["kind"] == "spec_submit":
        now_fp = spec_fingerprint(project_id)
        if now_fp != row.get("fingerprint"):
            raise PendingError("the specification changed after the agent prepared this submission; nothing was submitted - "
                               "review it and submit, or let the agent prepare it again", 409)
        from motor_ai_sim.development import routes
        audit = {"via": "mcp", **(row.get("agent") or {}), "confirmed_by": person, "pending_id": action_id}
        submitted = routes.submit_spec_for(user, project_id, int(row["payload"]["revision"]), audit_details=audit)
        result = {"spec_version": submitted["version"]["version"]}
    else:                                                               # pragma: no cover - create() refuses unknown kinds
        raise PendingError("this kind of action cannot be confirmed", 422)
    out = _decide(project_id, action_id, person, CONFIRMED, result)
    return out
