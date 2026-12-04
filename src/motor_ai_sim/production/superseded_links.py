"""A part must not keep linking a file that a published revision superseded (owner 2026-12-04).

``swap`` is the one rule: every drawing / STEP link of a part that points at a superseded file leaves the part; when the replacing file is not linked yet it takes
the place.  The publish of a revision applies it to the files it supersedes; ``repair`` applies it once to what older publishes left behind.  Only the part's pointer
moves: the file, its bytes, its document row and the revision record that names it stay."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from motor_ai_sim.production import models, store


def replacements(revisions: Any) -> Dict[str, dict]:
    """``{superseded file_id: {file_id, name}}`` of the file that replaced it, over every published revision (a later revision wins)."""
    out: Dict[str, dict] = {}
    for r in revisions or []:
        files = r.get("files") if isinstance(r, dict) else None
        for row in (files.get("superseded") if isinstance(files, dict) else None) or []:
            new = row.get("replaced_by") if isinstance(row, dict) else None
            if isinstance(new, dict) and row.get("file_id") and new.get("file_id"):
                out[str(row["file_id"])] = {"file_id": str(new["file_id"]), "name": new.get("name")}
    for old, new in out.items():                        # A -> B and B -> C: A goes to C
        seen = {old}
        while new["file_id"] in out and new["file_id"] not in seen:
            seen.add(new["file_id"])
            new.update(out[new["file_id"]])
    return out


def superseded_file_ids(die: str, config: str) -> set:
    return set(replacements((store.load_file(die, config, "revisions.json") or {}).get("revisions")))


def swap(parts_doc: dict, repl: Dict[str, dict]) -> List[dict]:
    """Apply ``repl`` to the parts of ``parts_doc`` (in place); returns ``[{part_id, what, from, to, action}]`` of what moved ("dropped" = the replacement was linked
    already, "replaced" = it took the place)."""
    changes: List[dict] = []
    for p in parts_doc.get("parts") or []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id"))
        files = [f for f in p.get("drawing_files") or []]
        kept: list = []
        for f in files:
            new = repl.get(str(f.get("file_id"))) if isinstance(f, dict) else None
            if new is None:
                kept.append(f)
                continue
            have = {str(x.get("file_id")) for x in files if isinstance(x, dict)} | {str(x.get("file_id")) for x in kept if isinstance(x, dict)}
            if new["file_id"] in have:
                changes.append({"part_id": pid, "what": "drawing", "from": f.get("name") or f.get("file_id"), "to": new.get("name"), "action": "dropped"})
            else:
                kept.append({**f, "file_id": new["file_id"], "name": new.get("name") or f.get("name")})
                changes.append({"part_id": pid, "what": "drawing", "from": f.get("name") or f.get("file_id"), "to": new.get("name"), "action": "replaced"})
        if "drawing_files" in p or kept != files:
            p["drawing_files"] = kept
        step = p.get("optional_step")
        new = repl.get(str(step.get("file_id"))) if isinstance(step, dict) else None
        if new is not None:
            p["optional_step"] = {"file_id": new["file_id"], "name": new.get("name") or step.get("name")}
            changes.append({"part_id": pid, "what": "model", "from": step.get("name") or step.get("file_id"), "to": new.get("name"), "action": "replaced"})
    return changes


def repair(die: str, config: str, apply: bool = False, who: str = "system/repair") -> List[dict]:
    """The parts of one production that still link a superseded file.  A dry run unless ``apply``; a real run writes one audit entry."""
    repl = replacements((store.load_file(die, config, "revisions.json") or {}).get("revisions"))
    if not repl:
        return []
    parts = store.load_file(die, config, "parts.json") or {}
    probe = {"parts": [dict(p) for p in parts.get("parts") or [] if isinstance(p, dict)]}
    changes = swap(probe, repl)
    if not (apply and changes):
        return changes
    done: List[dict] = []

    def mut(d):
        done[:] = swap(d, replacements((store.load_file(die, config, "revisions.json") or {}).get("revisions")))

    with store.relink_scope(die, config):
        store.mutate_file(die, config, "parts.json", mut)
    if done:
        store.append_audit(die, config, models.audit_entry(who, "update", "parts", "superseded_links", {"changes": done}))
    return done


def repair_all(apply: bool = False, root: Optional[Any] = None) -> List[dict]:
    """Every production under the production root: ``[{die, config, changes}]`` for those that have something to repair."""
    from pathlib import Path
    base = Path(root) if root else store.production_root()
    out: List[dict] = []
    if not base.is_dir():
        return out
    for d in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for c in sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")):
            rec = store._read_json(c / "production.json", default={})
            if not isinstance(rec, dict) or not rec.get("die"):
                continue
            changes = repair(str(rec["die"]), str(rec.get("config") or c.name), apply)       # the stored names: the folders are the sanitised spelling
            if changes:
                out.append({"die": rec["die"], "config": rec.get("config") or c.name, "changes": changes})
    return out
