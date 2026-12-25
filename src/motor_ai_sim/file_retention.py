"""Old versions of production and project files: the current one and the two before it stay, older ones are removed (owner 2026-12-25).

One daily pass (a step of ``motor_ai_sim.retention``) over the documents of every production and every project.  Documents of the same
place - the same part (or project folder) and the same kind of file, told by the name without its version marks - form one slot.  Of a
slot the newest ``KEEP`` files stay; an older one goes only when ALL of this is true:

* the document is already archived or superseded: a file somebody still shows as current is never touched;
* nothing else in the shared store names the file or the document: orders and their packages, published revisions, parts, assembly steps,
  threads, invoices, shares, covers, public documents, ...  Every JSON store is searched for the id, so a store added later protects its
  files without a change here; a store that cannot be read stops the run;
* it is not an invoice, an order paper, a certification file, a step picture, a price-restricted file, nor named like a contract or a
  signed paper, nor part of a set marked frozen or released (such a set may be at a shop that no order here names);
* it does not belong to a circuit board: old board revisions stay in the archive for good (owner 2026-12-25), see :func:`board_rows`;
* its place is clear: a name that is nothing but a date or a number has no slot.

Only the bytes go (and the cached 3-D view).  The row stays with its name, revision, size, sha256 and ``file_deleted``; a download answers
410 with a sentence and the row cannot be restored.

``MOTRES_FILE_RETENTION`` = ``off`` (default) | ``dry`` (count only) | ``on``.  ``python -m motor_ai_sim.file_retention`` prints the list of
what would go and never deletes anything.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

log = logging.getLogger(__name__)

#: the current file and two before it
KEEP = 3
RULE = "current + 2 previous"
MODE_ENV = "MOTRES_FILE_RETENTION"
ACTOR = "retention"
GONE_CODE = "file.old_version_removed"

_MARKS = tuple(re.compile(p) for p in (
    r"(?<!\d)20\d\d[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:0[1-9]|[12]\d|3[01])(?!\d)",            # a date (never a size: 1005, 3216)
    r"(?<![a-z0-9])v\d+(?:\.\d+)*[a-z]?(?![a-z0-9])",                                         # v1.2
    r"(?<![a-z0-9])rev[ ._-]?(?:\d+(?:\.\d+)*[a-z]?|[a-z])(?![a-z0-9])",                      # rev B, rev0.3
    r"(?<![a-z0-9])r\d{1,2}[a-z]?(?![a-z0-9])",                                               # R05
    r"(?<=(?<![a-z0-9])[a-z]\d)[a-z](?![a-z0-9])",                                            # the letter of D1c
    r"(?<![a-z0-9])(?:draft|final|frozen)(?![a-z0-9])",
    r"\(\d+\)"))
_ARCHIVE_MARK = re.compile(r"^\[superseded[^\]]*\]\s*")
#: a name that says only "a picture" is no place
_NO_PLACE = frozenset("img image photo picture pic scan screenshot dsc file document doc unnamed wechat whatsapp mmexport untitled".split())
_LEGAL_WORDS = frozenset(
    "contract contracts agreement nda signed signature stamped certificate certificates certification cert declaration invoice proforma "
    "receipt payment quotation quote offer licence license warranty pogodba podpisan podpisano podpisana racun".split())
#: a set somebody closed: it went out of the house, or may have
_CLOSED_WORDS = frozenset(("frozen", "released", "ordered"))
_BOARD_WORDS = frozenset("gerber gerbers pcb pcba kicad cpl jlc jlcpcb pcbway schematic schematics".split())
_BOARD_EXT = frozenset("kicad_pro kicad_pcb kicad_sch pcbdoc schdoc brd gbr gbl gtl gbs gts gbo gto gko gm1 drl xln".split())
_LEGAL_CJK = ("合同", "协议", "签", "盖章", "发票", "证书", "声明", "报价", "付款", "收据")
_SKIP_DIRS = frozenset(("files", "viewcache", "node_modules", "__pycache__"))
_STORE_EXT = (".json", ".jsonl", ".yaml", ".yml")
_WORD = re.compile(r"[A-Za-z0-9_-]{8,}")


def mode() -> str:
    value = (os.environ.get(MODE_ENV) or "").strip().lower()
    return value if value in ("dry", "on") else "off"


# ── the slot ─────────────────────────────────────────────────────────────────

def name_key(name: Any) -> Optional[Tuple[str, str]]:
    """``(stem without version marks, extension)``, or None when nothing tells one file from another."""
    s = _ARCHIVE_MARK.sub("", str(name or "").strip().lower())
    stem, dot, ext = s.rpartition(".")
    if not dot or not stem:
        return None
    for rx in _MARKS:
        stem = rx.sub("", stem)
    stem = re.sub(r"[ _.\-()\[\]]+", "_", stem).strip("_")
    words = [w for w in stem.split("_") if not w.isdigit() and w not in _NO_PLACE]
    if sum(ch.isalpha() for ch in "".join(words)) < 3 and not re.search(r"[^\x00-\x7f]{2}", stem):
        return None
    return stem, ext


def is_kept_paper(row: dict) -> bool:
    """Papers the rule never touches, whatever their age."""
    from motor_ai_sim.production import models as PM
    if PM.is_certification(row) or row.get("kind") or row.get("order_id") or row.get("step_id") or row.get("price_restricted"):
        return True
    text = " ".join(str(row.get(k) or "") for k in ("name", "revision", "group", "topic"))
    if any(w in text for w in _LEGAL_CJK):
        return True
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))                  # "podpisan" with or without accents
    words = re.split(r"[^a-z]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", plain).lower())                                 # SignedContract = signed contract
    return bool(set(words) & (_LEGAL_WORDS | _CLOSED_WORDS))


def _is_board_file(row: dict) -> bool:
    name = str(row.get("name") or "").lower()
    return row.get("topic") == "pcb" or row.get("folder") == "kicad" or name.rpartition(".")[2] in _BOARD_EXT or bool(set(re.split(r"[^a-z]+", name)) & _BOARD_WORDS)


def board_rows(kind: str, rows: Iterable[dict]) -> Set[str]:
    """The document ids that belong to a circuit board.  In a production: every file of a part that has board files, and the files without a
    part beside it (assemblies with the board in them).  In a project, whose files name no part: all of them once one is a board file."""
    rows = list(rows)
    parts = {str(r.get("part_id") or "") for r in rows if _is_board_file(r)}
    if not parts:
        return set()
    return {str(r["id"]) for r in rows if kind != "production" or not r.get("part_id") or str(r["part_id"]) in parts}


def slot_of(kind: str, row: dict) -> Optional[tuple]:
    """The place of a document among the documents of its production or project; None = no clear place, never touched."""
    from motor_ai_sim.production import models as PM
    key = name_key(row.get("name"))
    if key is None:
        return None
    if kind == "production":
        part = str(row.get("part_id") or "")
        return (part, (PM.file_slot(row.get("name")) if part else None) or key[0], key[1])
    return (str(row.get("folder") or ""),) + key


def _stale(kind: str, row: dict) -> bool:
    from motor_ai_sim.production import models as PM
    return PM.is_stale_doc(row) if kind == "production" else bool(row.get("archived"))


def _older(members: List[dict]) -> List[dict]:
    """The rows of one slot behind its newest ``KEEP`` versions.  Files of one labelled release that differ in name only by their version
    mark (two variants of a part, both in release B) are ONE version: they never push each other out."""
    versions: List[Tuple[str, Set[str]]] = []
    out = []
    for r in sorted(members, key=lambda r: str(r["uploaded_at"]), reverse=True):
        label, name = str(r.get("revision") or "").strip(), str(r.get("name") or "")
        n = next((i for i, (lb, names) in enumerate(versions) if label and lb == label and name not in names), None)
        if n is None:
            versions.append((label, {name}))
            n = len(versions) - 1
        else:
            versions[n][1].add(name)
        if n >= KEEP:
            out.append(r)
    return out


def older_rows(kind: str, rows: Iterable[dict]) -> List[dict]:
    """The stale rows of ONE place that are older than the newest ``KEEP`` files of their slot (nothing about references yet)."""
    rows = [r for r in rows if isinstance(r, dict) and r.get("file_id") and r.get("id")]
    boards = board_rows(kind, rows)
    uses: Dict[str, int] = {}
    for r in rows:
        uses[str(r["file_id"])] = uses.get(str(r["file_id"]), 0) + 1
    slots: Dict[tuple, List[dict]] = {}
    for r in rows:
        if r.get("file_deleted") or not r.get("uploaded_at") or str(r["id"]) in boards:
            continue
        slot = slot_of(kind, r)
        if slot is not None:
            slots.setdefault(slot, []).append(r)
    out = []
    for members in slots.values():
        out += [r for r in _older(members) if _stale(kind, r) and uses[str(r["file_id"])] == 1 and not is_kept_paper(r)]
    return out


# ── where the documents live ─────────────────────────────────────────────────

class Place:
    """The documents of one production or one project."""

    def __init__(self, kind: str, folder: Path):
        self.kind, self.folder = kind, folder
        self.name = "%s/%s" % (folder.parent.name, folder.name) if kind == "production" else folder.name
        self.json = folder / "documents.json" if kind == "production" else folder / "documents" / "documents.json"
        self.files = folder / "files" if kind == "production" else folder / "documents" / "files"

    def rows(self) -> List[dict]:
        from motor_ai_sim import json_store
        data = json_store.read_json_strict(self.json, default={})                            # unreadable: stop, never "no documents"
        return [r for r in (data.get("documents") if isinstance(data, dict) else None) or [] if isinstance(r, dict)]

    def path(self, row: dict) -> Optional[Path]:
        from motor_ai_sim.production import store as PS
        fid = str(row.get("file_id") or "")
        p = self.files / fid
        return p if PS.valid_file_id(fid) and p.is_file() else None

    def released(self) -> Set[str]:
        """The files of published revisions, also of the early ones that carry no list of their files."""
        if self.kind != "production":
            return set()
        from motor_ai_sim import json_store
        from motor_ai_sim.production import store as PS
        for name in ("revisions.json", "parts.json"):
            json_store.read_json_strict(self.folder / name, default={})                        # the reader below takes a broken file for an empty one
        return set(PS.released_files(self.folder.parent.name, self.folder.name))


def places() -> List[Place]:
    from motor_ai_sim.development import store as DS
    from motor_ai_sim.production import store as PS
    out = [Place("production", d) for d in sorted(PS.production_root().glob("*/*"))
           if (d / "production.json").is_file() and PS.path_for(d.parent.name, d.name) == d.resolve()]
    root = DS.root()
    if root.is_dir():
        out += [Place("project", d) for d in sorted(root.iterdir()) if (d / "project.json").is_file()]
    return [p for p in out if p.json.is_file()]


# ── who names a file ─────────────────────────────────────────────────────────

def _roots() -> List[Path]:
    from motor_ai_sim.development import store as DS
    from motor_ai_sim.production import store as PS
    from motor_ai_sim.workspace import shared_root
    out: List[Path] = []
    for r in (Path(str(shared_root())).resolve(), PS.production_root().resolve(), DS.root().resolve()):
        if r.is_dir() and not any(r == o or o in r.parents for o in out):
            out.append(r)
    return out


def _stores(root: Path) -> Iterable[Path]:
    """Every JSON / YAML store below ``root``: no backups, no hidden folders, no audit and download logs (they tell what was, not what is)."""
    def refuse(exc: OSError) -> None:
        if not isinstance(exc, FileNotFoundError):
            raise exc
    for folder, dirs, names in os.walk(root, onerror=refuse):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".") and "backup" not in d.lower()]
        for n in names:
            low = n.lower()
            if low.endswith(_STORE_EXT) and "audit" not in low and "download" not in low and not n.startswith("."):
                yield Path(folder) / n


def references(ids: Set[str]) -> Dict[str, Set[str]]:
    """``{id: names of the stores that hold it}``.  The document lists themselves do not count (a replaced document names its successor
    there; two rows with one file are counted by :func:`older_rows`).  A store that cannot be read raises: without it nobody can say that
    a file is unused."""
    out: Dict[str, Set[str]] = {}
    if not ids:
        return out
    shortest = min(len(i) for i in ids)
    for root in _roots():
        for path in _stores(root):
            if path.name == "documents.json":
                continue
            try:
                text = path.read_bytes().decode("utf-8", errors="replace")
            except FileNotFoundError:
                continue                                    # removed while we looked
            words = {w for w in _WORD.findall(text) if len(w) >= shortest}
            hits = words & ids
            longer = "\n".join(w for w in words if w not in ids and len(w) > shortest)      # an id glued to other text
            if longer:
                hits |= {i for i in ids if i in longer}
            for i in hits:
                out.setdefault(i, set()).add(path.name)
    return out


# ── the pass ─────────────────────────────────────────────────────────────────

def _named(refs: Dict[str, Set[str]], row: dict) -> Set[str]:
    return refs.get(str(row["file_id"]), set()) | refs.get(str(row["id"]), set())


def plan() -> Dict[str, Any]:
    """What the rule would remove now, and what it leaves alone and why.  Reads only."""
    found = [(p, r) for p in places() for r in older_rows(p.kind, p.rows())]
    refs = references({str(r[k]) for _p, r in found for k in ("file_id", "id")})
    released = {p.json: p.released() for p, _r in found}
    remove, kept = [], []
    for p, r in found:
        path = p.path(r)
        if path is None:
            continue
        item = {"kind": p.kind, "place": p.name, "doc_id": r["id"], "file_id": r["file_id"], "name": r.get("name"),
                "folder": r.get("folder") or "", "revision": r.get("revision") or "", "uploaded_at": r.get("uploaded_at"), "size": path.stat().st_size}
        why = sorted(_named(refs, r) | ({"published revision"} if str(r["file_id"]) in released[p.json] else set()))
        if why:
            kept.append({**item, "named_in": why})
        else:
            remove.append(item)
    return {"remove": remove, "kept": kept}


def _summary(p: Dict[str, Any]) -> Dict[str, Any]:
    return {"files": len(p["remove"]), "bytes": sum(i["size"] for i in p["remove"]), "kept_because_named": len(p["kept"])}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _unlink(place: Place, file_id: str) -> None:
    (place.files / file_id).unlink(missing_ok=True)
    cache = place.folder / "viewcache"
    if cache.is_dir():
        for f in cache.iterdir():
            if f.name.startswith(file_id + "."):
                f.unlink(missing_ok=True)


def _remove_in(place: Place, items: List[dict]) -> Tuple[int, int]:
    """Mark the rows of one place under the lock of its document list, then remove the bytes.  A row that changed since the plan (restored,
    replaced, a file used again) is left alone."""
    from motor_ai_sim.development import store as DS
    from motor_ai_sim.development.project_uploads import flush_events, queue_event
    from motor_ai_sim.production import models as PM, store as PS
    wanted = {i["doc_id"]: i for i in items}
    refs = references({str(i[k]) for i in items for k in ("file_id", "doc_id")})             # again: an order may have been made since the plan
    released = place.released()
    done: List[dict] = []

    def apply(doc: dict) -> None:
        done.clear()
        for r in older_rows(place.kind, doc.get("documents") or []):
            i = wanted.get(r["id"])
            path = place.path(r)
            if i is None or path is None or r["file_id"] != i["file_id"] or _named(refs, r) or str(r["file_id"]) in released:
                continue
            r["file_deleted"] = {"at": PM._now(), "rule": RULE, "size": path.stat().st_size, "sha256": _sha256(path)}
            details = {"name": r.get("name"), "revision": r.get("revision"), "reason": "old version removed: " + RULE, **r["file_deleted"]}
            if place.kind == "project":
                queue_event(doc, ACTOR, "document.file_removed", "document", str(r["id"]), details)
            done.append({"id": r["id"], "file_id": str(r["file_id"]), "details": details})

    if place.kind == "production":
        die, config = place.folder.parent.name, place.folder.name
        PS.mutate_file(die, config, "documents.json", apply)
        for d in done:
            PS.append_audit(die, config, PM.audit_entry(ACTOR, "update", "document", str(d["id"]), {"file_removed": True, **d["details"]}))
    else:
        DS.mutate_json(place.folder.name, DS.DOCUMENTS_JSON, apply, default={"documents": []})
        flush_events(place.folder.name, DS.DOCUMENTS_JSON)
    for d in done:
        _unlink(place, d["file_id"])
    return len(done), sum(int(d["details"]["size"]) for d in done)


def _finish_interrupted() -> int:
    """A row says its file is gone but the bytes are still there (the pass was stopped in between): remove them now."""
    n = 0
    for p in places():
        rows = p.rows()
        in_use = {str(r.get("file_id")) for r in rows if not r.get("file_deleted")}
        for r in rows:
            if r.get("file_deleted") and str(r.get("file_id")) not in in_use and p.path(r) is not None:
                _unlink(p, str(r["file_id"]))
                n += 1
    return n


def run(*, dry_run: bool = False) -> Dict[str, Any]:
    """The daily step.  Nothing unless ``MOTRES_FILE_RETENTION`` says so; removes only with ``on`` and never in a dry run."""
    m = mode()
    if m == "off":
        return {"mode": m}
    p = plan()
    if m != "on" or dry_run:
        return {"mode": "dry", **_summary(p)}
    finished = _finish_interrupted()
    by_place: Dict[tuple, List[dict]] = {}
    for i in p["remove"]:
        by_place.setdefault((i["kind"], i["place"]), []).append(i)
    files = size = 0
    for place in places():
        items = by_place.get((place.kind, place.name))
        if items:
            n, b = _remove_in(place, items)
            files, size = files + n, size + b
    return {"mode": m, "files": files, "bytes": size, "kept_because_named": len(p["kept"]), "finished": finished}


# ── what the routes ask ──────────────────────────────────────────────────────

def refuse_removed(row: Any) -> None:
    """410 when the file of this document was removed by the rule (called after every access check, when the bytes are not there)."""
    if isinstance(row, dict) and row.get("file_deleted"):
        from motor_ai_sim.api_errors import ApiError
        raise ApiError(410, GONE_CODE, "This old version was removed: the current file and the two versions before it are kept.",
                       {"file": str(row.get("name") or "")})


def refuse_restore(row: Any) -> None:
    """409 for a restore: there is no file to bring back."""
    if isinstance(row, dict) and row.get("file_deleted"):
        from motor_ai_sim.api_errors import ApiError
        raise ApiError(409, GONE_CODE, "This old version was removed and cannot be restored: upload the file again.",
                       {"file": str(row.get("name") or "")})


def _main() -> int:
    p = plan()
    print(json.dumps({**_summary(p), **p}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":                                  # pragma: no cover
    sys.exit(_main())
