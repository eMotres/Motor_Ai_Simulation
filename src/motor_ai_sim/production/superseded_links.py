"""A part links ONE current file per kind, and never a file a published revision superseded (owner 2026-12-04: "always leave only one drawing, no ambiguities").

``swap`` is the one rule: every drawing / STEP link of a part that points at a superseded file leaves the part; when the replacing file is not linked yet it takes
the place.  The publish of a revision applies it to the files it supersedes; ``repair`` applies it once to what older publishes left behind.  Only the part's pointer
moves: the file, its bytes, its document row and the revision record that names it stay."""
from __future__ import annotations

import copy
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
                nm = new.get("name") or f.get("name")
                kept.append({**f, "file_id": new["file_id"], "name": nm, "kind": models.link_kind(nm, f.get("kind"))})       # the kind follows the NEW file, not the old link
                changes.append({"part_id": pid, "what": "drawing", "from": f.get("name") or f.get("file_id"), "to": new.get("name"), "action": "replaced"})
        if "drawing_files" in p or kept != files:
            p["drawing_files"] = kept
        step = p.get("optional_step")
        new = repl.get(str(step.get("file_id"))) if isinstance(step, dict) else None
        if new is not None:
            p["optional_step"] = {"file_id": new["file_id"], "name": new.get("name") or step.get("name")}
            changes.append({"part_id": pid, "what": "model", "from": step.get("name") or step.get("file_id"), "to": new.get("name"), "action": "replaced"})
    return changes


def archive_replaced(die: str, config: str, pairs: list) -> None:
    """``pairs`` = ``[(old link, new link)]``: the document of every old link goes to the Archive ("replaced by <new name>"), kept and never deleted.  A file of a
    published revision is not touched here: it is replaced through a revision."""
    released = store.released_files(die, config)
    by_old = {str(old.get("file_id")): new for old, new in pairs if str(old.get("file_id")) not in released}
    if not by_old:
        return

    def mark(d):
        for doc in d.get("documents", []):
            new = by_old.get(str(doc.get("file_id"))) if isinstance(doc, dict) else None
            if new is not None and not models.is_stale_doc(doc):
                doc["status"], doc["archived_at"] = "superseded", models._now()
                doc["superseded_by"] = {"file_id": new.get("file_id"), "name": new.get("name"), "reason": "replaced by %s" % new.get("name")}

    store.mutate_file(die, config, "documents.json", mark)


#: actions that only inform: the apply writes nothing for them
INFO = frozenset({"needs_decision", "not_by_standard", "no_document"})


def plan(parts_doc: dict, docs: list, repl: Dict[str, dict], released: Dict[str, str]) -> tuple:
    """Bring the links of every part to the rule, IN PLACE.  Returns ``(changes, replaced_pairs)``; a change is ``{part_id, what, from, to, action, reason?}`` with
    action ``replaced`` / ``dropped`` (a superseded file, see ``swap``), ``fix_kind`` (the link kind follows the file), ``drop_stale`` (its document row exists and is
    archived), ``drop_duplicate`` (a newer file of the same STANDARD slot keeps the place), and the informational ``needs_decision`` (two files of one slot with no
    clear newest), ``no_document`` (a link with no document row at all) and ``not_by_standard`` (a name outside the file-name standard: never replaced, hidden or
    dropped).  ``replaced_pairs`` = the (old, keeper) links whose documents the apply archives."""
    changes = swap(parts_doc, repl)
    rows: Dict[str, List[dict]] = {}
    for d in docs:
        if isinstance(d, dict) and d.get("file_id"):
            rows.setdefault(str(d["file_id"]), []).append(d)
    pairs: list = []
    for p in parts_doc.get("parts") or []:
        if not isinstance(p, dict):
            continue
        pid, name_of = str(p.get("id")), (lambda f: f.get("name") or f.get("file_id"))
        keep: list = []
        for f in p.get("drawing_files") or []:
            fid = str(f.get("file_id"))
            if not rows.get(fid):
                changes.append({"part_id": pid, "what": "drawing", "from": name_of(f), "to": None, "action": "no_document", "reason": "no document row"})
            elif all(models.is_stale_doc(d) for d in rows[fid]):
                changes.append({"part_id": pid, "what": "drawing", "from": name_of(f), "to": None, "action": "drop_stale", "reason": "its document is archived"})
                continue
            kind = models.link_kind(f.get("name"), f.get("kind"))
            if kind != f.get("kind"):
                changes.append({"part_id": pid, "what": "drawing", "from": name_of(f), "to": kind, "action": "fix_kind", "reason": "kind %s -> %s" % (f.get("kind"), kind)})
                f["kind"] = kind
            if models.file_slot(f.get("name")) is None:
                changes.append({"part_id": pid, "what": "drawing", "from": name_of(f), "to": None, "action": "not_by_standard", "reason": "name outside the file-name standard"})
            keep.append(f)
        slots: Dict[str, list] = {}
        for f in keep:
            slot = models.file_slot(f.get("name"))
            if slot is not None:
                slots.setdefault(slot, []).append(f)
        drop: set = set()
        for slot, group in slots.items():
            if len(group) < 2:
                continue
            when = lambda f: max((str(d.get("uploaded_at") or "") for d in rows.get(str(f.get("file_id")), [])), default="")
            ranked = sorted(group, key=when)
            if when(ranked[-2]) and when(ranked[-1]) != when(ranked[-2]):
                for old in ranked[:-1]:
                    if not when(old):
                        continue
                    drop.add(id(old))
                    pairs.append((old, ranked[-1]))
                    changes.append({"part_id": pid, "what": "drawing", "from": name_of(old), "to": name_of(ranked[-1]), "action": "drop_duplicate", "reason": "newer %s file" % slot})
            else:
                for f in group:
                    changes.append({"part_id": pid, "what": "drawing", "from": name_of(f), "to": None, "action": "needs_decision", "reason": "%d files of slot %s, no clear newest" % (len(group), slot)})
        if "drawing_files" in p:
            p["drawing_files"] = [f for f in keep if id(f) not in drop]
    return changes, pairs


def repair(die: str, config: str, apply: bool = False, who: str = "system/repair") -> List[dict]:
    """The parts of one production whose links break the rule.  A dry run unless ``apply``; a real run writes one audit entry."""
    revisions = (store.load_file(die, config, "revisions.json") or {}).get("revisions")
    docs = (store.load_file(die, config, "documents.json") or {}).get("documents") or []
    released = store.released_files(die, config)
    parts = store.load_file(die, config, "parts.json") or {}
    probe = copy.deepcopy({"parts": [p for p in parts.get("parts") or [] if isinstance(p, dict)]})
    changes, _pairs = plan(probe, docs, replacements(revisions), released)
    if not (apply and [c for c in changes if c["action"] not in INFO]):
        return changes
    done: List[dict] = []
    pairs_done: list = []

    def mut(d):
        got, pr = plan(d, docs, replacements(revisions), released)
        done[:] = got
        pairs_done[:] = pr

    with store.relink_scope(die, config):
        store.mutate_file(die, config, "parts.json", mut)
    if pairs_done:
        archive_replaced(die, config, pairs_done)
    if [c for c in done if c["action"] not in INFO]:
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
