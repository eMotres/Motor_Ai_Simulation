"""Finish a revision publish that stopped half way (owner 2026-12-04: 1.6 of a live production had its record but no alert and a file that was not archived).

``finish_publish`` lists, and with ``apply`` does, ONLY what the revision lacks: the superseded files not yet archived and the links of the parts that still point at them,
the current revision of the production when it still names an older one, the files of the placed orders, and the standard alert (the Discussion line and the digest, or the urgent mail) when
neither the revision nor the audit has it.  A dry run unless ``apply``; nothing is sent in a dry run.  Done twice it finds nothing the second time."""
from __future__ import annotations

import copy
import json
from typing import Any, Dict, List

from motor_ai_sim.production import models, store, superseded_links


def _revision(die: str, config: str, number: str) -> dict:
    for r in (store.load_file(die, config, "revisions.json") or {}).get("revisions", []):
        if isinstance(r, dict) and str(r.get("number")) == str(number):
            return r
    raise ValueError("revision %s not found" % number)


def _has_alert_audit(die: str, config: str, number: str) -> bool:
    try:
        for line in store.audit_path(die, config).read_text(encoding="utf-8").splitlines():
            if '"revision_alert"' not in line:
                continue
            e = json.loads(line)
            if e.get("action") == "revision_alert" and str(e.get("entity_id")) == str(number):
                return True
    except (OSError, ValueError):
        pass
    return False


def finish_publish(die: str, config: str, number: str, apply: bool = False, urgent: bool = False, who: str = "system/finish_publish") -> Dict[str, Any]:
    """``{number, applied, todo: [{step, what, ...}]}``; see the module text."""
    from motor_ai_sim.production import routes
    rev = _revision(die, config, number)
    docs = (store.load_file(die, config, "documents.json") or {}).get("documents") or []
    stale_files = {str(d.get("file_id")) for d in docs if isinstance(d, dict) and models.is_stale_doc(d)}
    rows = [r for r in (rev.get("files") or {}).get("superseded") or [] if isinstance(r, dict) and r.get("file_id")]
    todo: List[dict] = []
    open_rows = [r for r in rows if str(r["file_id"]) not in stale_files]
    for r in open_rows:
        todo.append({"step": "archive", "what": "archive the superseded file %s (replaced by %s)" % (r.get("name"), (r.get("replaced_by") or {}).get("name"))})
    repl = {str(r["file_id"]): {"file_id": str(r["replaced_by"]["file_id"]), "name": r["replaced_by"].get("name")} for r in rows if isinstance(r.get("replaced_by"), dict) and r["replaced_by"].get("file_id")}
    probe = copy.deepcopy({"parts": (store.load_file(die, config, "parts.json") or {}).get("parts") or []})
    for c in superseded_links.swap(probe, repl):
        todo.append({"step": "relink", "what": "part %s: %s link %s -> %s (%s)" % (c["part_id"], c["what"], c["from"], c["to"], c["action"])})
    revisions = (store.load_file(die, config, "revisions.json") or {}).get("revisions") or []
    latest = max((str(r.get("number")) for r in revisions if isinstance(r, dict)), key=lambda n: [int(x) if x.isdigit() else 0 for x in n.split(".")], default="")
    if str(rev.get("number")) == latest and str((store.load_file(die, config, "production.json") or {}).get("current_revision")) != str(number):
        todo.append({"step": "current", "what": "set the production's current revision to %s" % number})
    if rev.get("order_files") == "due":
        todo.append({"step": "orders", "what": "give the placed orders the files of the revision; the replaced ones go into their history"})
    if not rev.get("alert") and not _has_alert_audit(die, config, number):
        todo.append({"step": "alert", "what": "post the 'Revision %s was published' line in the Discussion and the %s alert to the members" % (number, "urgent mail" if urgent else "daily-digest")})
    if not (apply and todo):
        return {"number": str(number), "applied": False, "todo": todo}
    steps = {t["step"] for t in todo}
    author = str(rev.get("author_email") or who)
    if "archive" in steps:
        routes._mark_superseded(die, config, open_rows, str(number))
    elif "relink" in steps:
        def fix(d):
            superseded_links.swap(d, repl)
        with store.relink_scope(die, config):
            store.mutate_file(die, config, "parts.json", fix)
    if "current" in steps:
        store.mutate_file(die, config, "production.json", lambda d: d.update({"current_revision": str(number), "updated_at": models._now()}))
    if "orders" in steps:
        routes._renew_order_files(die, config, rev, author)
    if "alert" in steps:
        routes._deliver_alert(die, config, str(number), rev, author, urgent)
    store.append_audit(die, config, models.audit_entry(who, "update", "revision", "finish_publish", {"number": str(number), "steps": sorted(steps)}))
    return {"number": str(number), "applied": True, "todo": todo}
