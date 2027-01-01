"""One model, one stored profile change, 15 minutes. Catalogue data is read only."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from motor_ai_sim import agent_actions, auth, json_store, users

GRANT_SECONDS = 15 * 60


def person_admin(user: dict | None, authorization: str | None = None, *, session: bool = False) -> bool:
    """Require a real registry person, and for creation a direct signed-in session."""
    if not isinstance(user, dict) or agent_actions.in_agent_call() or user.get("agent") or user.get("service"):
        return False
    email = str(user.get("email") or "").strip().lower()
    if not email or str(user.get("role") or "").lower() != "admin":
        return False
    if session:
        if not isinstance(authorization, str) or auth._is_agent_key_header(authorization):
            return False
        signed = auth.resolve_user(authorization)
        if not isinstance(signed, dict) or str(signed.get("email") or "").strip().lower() != email:
            return False
    return _registry_admin(email)


def _registry_admin(email: str) -> bool:
    """Check the grant issuer in the current registry, independently of the caller."""
    try:
        rec = users._load().get(str(email or "").strip().lower())
    except Exception:  # an unreadable registry cannot prove a person
        return False
    return (isinstance(rec, dict) and not rec.get("disabled") and rec.get("kind") != "agent"
            and str(rec.get("role") or "").lower() == "admin")


def _file(model_path: Path) -> Path:
    return model_path / ".profile-unlock.json"


def grant(model_path: Path, user: dict, unlock_name: str, version: str, reason: str,
          unlock_name_kind: str = "die") -> dict[str, Any]:
    now = time.time()
    record = {"email": str(user["email"]).strip().lower(), "unlock_name": unlock_name,
              "unlock_name_kind": unlock_name_kind,
              "version": version,
              "reason": reason, "at": now, "expires_at": now + GRANT_SECONDS, "used": False}
    json_store.atomic_write_json(_file(model_path), record)
    return record


def current(model_path: Path, user: dict | None, unlock_name: str, version: str,
            unlock_name_kind: str = "die") -> dict[str, Any] | None:
    if not isinstance(user, dict):
        return None
    saver = str(user.get("email") or user.get("uid") or "").strip().lower()
    if not saver:
        return None
    record = json_store.read_json(_file(model_path), None)
    if not isinstance(record, dict):
        return None
    try:
        # The registry last: the model list asks this for every model, and most records are used or over.
        valid = (not record.get("used") and float(record.get("expires_at", 0)) > time.time()
                 and record.get("version") == version
                 and record.get("unlock_name", record.get("die")) == unlock_name
                 and record.get("unlock_name_kind", "die") == unlock_name_kind
                 and _registry_admin(str(record.get("email") or "")))
    except (TypeError, ValueError):
        return None
    return record if valid else None


def follow(model_path: Path, grant_record: dict[str, Any], version: str) -> None:
    """A save that changed nothing locked leaves the unlock standing: it goes on from the new version, with the same end."""
    record = json_store.read_json(_file(model_path), None)
    if record == grant_record:
        json_store.atomic_write_json(_file(model_path), {**record, "version": version})


def consume(model_path: Path, grant_record: dict[str, Any]) -> None:
    record = json_store.read_json(_file(model_path), None)
    if record == grant_record:
        json_store.atomic_write_json(_file(model_path), {**record, "used": True})
