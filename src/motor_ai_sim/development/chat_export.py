"""Export project threads in the ChatBot import format ``motres-aerostator-v1`` (ChatBot stage 4, option A: mirror, then cut over;
owner 2026-12-14 «делай pr2 и 4»).  The contract is eMotres/ChatBot ``docs/aerostator-format.md``; its importer validates strictly
and fails the whole run on one bad record, so this exporter checks every project against the same rules and leaves out (with a
reason code) a project the importer would refuse.

Read-only on AeroStator data: it reads ``project.json``, ``thread.jsonl`` and the account registry, and writes only under ``--out``
(a new or empty folder, private modes).  It prints counts and reason codes, never message text.

    nice python -m motor_ai_sim.development.chat_export export --out DIR [--project ID ...] [--fallback-author EMAIL]

What goes out per project: ``project.json`` = ``id``, ``title``, ``members`` (email, role, ``sees_prices`` when stored) and
``identities`` (current members AND every historical author / resolver: email, ``user_id`` = the opaque author id the thread
reader already shows, ``global_role``, ``enabled``, ``display_name`` when the account has a clean name); ``thread.jsonl`` = the
native records as stored, ``audit_intent`` included.  No specification, notes, invites, grants or secrets.  No
``attachments.json``: a project thread carries no files.

Two writers outside the contract's post / resolve are normalised, each counted: the order-request line (``system: true``) and the
legacy internal-notes copy (``migrated_from``) lose that one marker key.  A notes copy written with no author (the project had no
owner engineer address) takes ``--fallback-author`` when given, else the project is left out."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

FORMAT = "motres-aerostator-v1"
KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+$")
COMMON = {"id", "kind", "author_email", "created_at", "audit_intent"}
MESSAGE = COMMON | {"text", "field_ref", "row_id", "version", "revision", "reply_to", "price_restricted", "staff_only",
                    "via", "agent"}            # "via": "mcp" + the agent's name: a message an MCP agent wrote for its person (agents task B)
RESOLUTION = COMMON | {"resolves_id", "resolved", "resolved_by"}
DROPPED = ("system", "migrated_from")        # markers of the order-request and notes-migration writers; the importer has no field
GLOBAL_ROLES = ("user", "customer", "oem", "engineer", "admin")
PROJECT_ROLES = ("owner", "engineer", "customer")


class Refused(ValueError):
    """The project would fail the importer; ``code`` says why (no message text)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def author_id(email: str) -> str:
    """The opaque author id the thread reader shows (``development.routes._author``)."""
    return hashlib.sha256(email.encode("utf-8")).hexdigest()[:20]


def _norm(value) -> str:
    return str(value or "").strip().lower()


def identity(email: str, registry: dict, admins: set) -> dict:
    """One identity from the account registry.  Global role as the access rules read it: an allowlisted admin address counts as
    admin unless its account is a factory (oem) account; an agent account is never staff (``user``); a missing account is disabled."""
    rec = registry.get(email) if isinstance(registry.get(email), dict) else None
    out = {"email": email, "user_id": author_id(email)}
    if rec is None:
        out.update(global_role="user", enabled=False)
        return out
    role = str(rec.get("role") or "user").lower()
    if role not in GLOBAL_ROLES:
        role = "user"
    if rec.get("kind") == "agent":
        role = "user"
    elif role != "oem" and email in admins:
        role = "admin"
    out.update(global_role=role, enabled=not rec.get("disabled"))
    name = str(rec.get("name") or "").strip()
    if name and "@" not in name and email not in name.lower() and len(name) <= 100:
        out["display_name"] = name
    return out


def _timestamp(value) -> None:
    try:
        if datetime.fromisoformat(str(value).replace("Z", "+00:00")).utcoffset() is None:
            raise ValueError
    except (TypeError, ValueError):
        raise Refused("timestamp_without_timezone")


def _read_thread(path: Path) -> tuple[list, int]:
    """The records the thread reader shows, and the count of lines it skips (a cut line, not JSON, not an object)."""
    if not path.is_file():
        return [], 0
    rows, skipped = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if isinstance(item, dict):
            rows.append(item)
        else:
            skipped += 1
    return rows, skipped


def normalise(records: list, fallback_author: str = "") -> tuple[list, dict]:
    """The records as the importer accepts them, with the counts of what was normalised.  Raises ``Refused``."""
    out, seen, messages, counts = [], set(), {}, {"dropped_markers": 0, "fallback_author": 0}
    for raw in records:
        row = dict(raw)
        kind = row.get("kind", "message")
        if kind not in ("message", "resolution"):
            raise Refused("unknown_record_kind")
        for key in DROPPED:
            if key in row:
                row.pop(key)
                counts["dropped_markers"] += 1
        allowed = MESSAGE if kind == "message" else RESOLUTION
        if set(row) - allowed:
            raise Refused("unsupported_field:" + ",".join(sorted(set(row) - allowed)))
        rid = row.get("id")
        if not isinstance(rid, str) or not rid.strip() or len(rid) > 128 or rid in seen:
            raise Refused("bad_or_duplicate_record_id")
        seen.add(rid)
        actor = _norm(row.get("author_email"))
        if not EMAIL.fullmatch(actor):
            if kind == "message" and fallback_author and "migrated_from" in raw:
                actor = fallback_author
                counts["fallback_author"] += 1
            else:
                raise Refused("record_without_author")
        row["author_email"] = actor
        _timestamp(row.get("created_at"))
        if "audit_intent" in row and not isinstance(row["audit_intent"], dict):
            raise Refused("bad_audit_intent")
        if kind == "message":
            text = row.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 10000:
                raise Refused("message_text_length")
            if row.get("field_ref") is not None and not isinstance(row["field_ref"], str):
                raise Refused("bad_field_ref")
            if row.get("row_id") is not None and (not isinstance(row["row_id"], str) or len(row["row_id"]) > 128):
                raise Refused("bad_row_id")
            for key, lower in (("version", 1), ("revision", 0)):
                if row.get(key) is not None and (type(row[key]) is not int or row[key] < lower):
                    raise Refused("bad_" + key)
            for key in ("price_restricted", "staff_only"):
                if key in row and type(row[key]) is not bool:
                    raise Refused("bad_" + key)
            parent = row.get("reply_to")
            if parent is not None and (not isinstance(parent, str) or parent not in messages):
                raise Refused("reply_before_parent")
            messages[rid] = actor
        else:
            if row.get("resolves_id") not in messages:
                raise Refused("resolution_before_target")
            if type(row.get("resolved")) is not bool:
                raise Refused("bad_resolved")
        out.append(row)
    return out, counts


def project_export(project: dict, records: list, registry: dict, admins: set, fallback_author: str = "") -> tuple[dict, list, dict]:
    """``(project.json, thread records, counts)`` for one project.  Raises ``Refused``."""
    pid = str(project.get("id") or "")
    if not KEY.fullmatch(pid):
        raise Refused("project_id_not_a_key")
    title = str(project.get("title") or "").strip()
    if not title or len(title) > 200:
        raise Refused("title_length")
    thread, counts = normalise(records, fallback_author)
    members, emails = [], []
    for m in project.get("members", []):
        if not isinstance(m, dict):
            continue
        email = _norm(m.get("email"))
        if not EMAIL.fullmatch(email) or m.get("role") not in PROJECT_ROLES or email in emails:
            raise Refused("bad_or_duplicate_member")
        row = {"email": email, "role": m["role"]}
        if type(m.get("sees_prices")) is bool:
            row["sees_prices"] = m["sees_prices"]
        members.append(row)
        emails.append(email)
    if not members:
        raise Refused("no_members")
    people = list(emails) + [r["author_email"] for r in thread if r["author_email"] not in emails]
    identities = {e: identity(e, registry, admins) for e in dict.fromkeys(people)}
    if not any(m["role"] == "owner" and identities[m["email"]]["enabled"] and identities[m["email"]]["global_role"] != "oem"
               for m in members):
        raise Refused("no_enabled_owner")
    doc = {"id": pid, "title": title, "members": members, "identities": list(identities.values())}
    counts.update(records=len(thread), messages=sum(1 for r in thread if r.get("kind", "message") == "message"),
                  resolutions=sum(1 for r in thread if r.get("kind") == "resolution"), members=len(members),
                  identities=len(identities))
    return doc, thread, counts


def _write(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def export(out: Path, project_ids: list | None = None, fallback_author: str = "") -> dict:
    """Write the export under ``out`` (created; must be new or empty).  Returns the report (counts and reason codes only)."""
    from motor_ai_sim import auth, users
    from motor_ai_sim.development import store

    fallback_author = _norm(fallback_author)
    if fallback_author and not EMAIL.fullmatch(fallback_author):
        raise ValueError("--fallback-author must be an e-mail address")
    out = Path(out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("--out must be a new or empty folder")
    registry = users._load()                 # raises when the registry is unreadable: never export everyone as disabled
    admins = set(auth._ADMIN_EMAILS)
    wanted = list(dict.fromkeys(project_ids or []))
    projects = [p for p in store.list_projects() if not wanted or p.get("id") in wanted]
    missing = sorted(set(wanted) - {p.get("id") for p in projects})
    report: dict = {"format": FORMAT, "exported": {}, "refused": {}, "missing": missing}
    ready = []
    for project in projects:
        pid = str(project.get("id") or "")
        try:
            records, skipped = _read_thread(store.path_for(pid) / "thread.jsonl")
            doc, thread, counts = project_export(project, records, registry, admins, fallback_author)
        except (Refused, ValueError) as exc:
            report["refused"][pid] = getattr(exc, "code", "invalid_project")
            continue
        counts["skipped_unreadable_lines"] = skipped
        ready.append((pid, doc, thread))
        report["exported"][pid] = counts
    old = os.umask(0o077)
    try:
        out.mkdir(parents=True, exist_ok=True)
        for pid, doc, thread in ready:
            folder = out / pid
            folder.mkdir()
            _write(folder / "project.json", json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
            _write(folder / "thread.jsonl", "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in thread))
        if ready:
            _write(out / "export.json", json.dumps({"format": FORMAT, "projects": [pid for pid, _, _ in ready]}, indent=1) + "\n")
    finally:
        os.umask(old)
    return report


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m motor_ai_sim.development.chat_export")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("export", help="write the motres-aerostator-v1 export of project threads")
    cmd.add_argument("--out", required=True, help="new or empty folder")
    cmd.add_argument("--project", action="append", default=[], help="project id (repeat); all projects when omitted")
    cmd.add_argument("--fallback-author", default="", help="author of a notes copy written without one")
    args = parser.parse_args(argv)
    try:
        os.nice(10)                          # runs on the production host: low priority
    except (AttributeError, OSError):
        pass
    try:
        report = export(Path(args.out), args.project, args.fallback_author)
    except ValueError as exc:
        print("refused: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0 if report["exported"] and not report["missing"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
