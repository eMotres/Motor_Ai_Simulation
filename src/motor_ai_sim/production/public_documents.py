"""Production documents shown on the public site (owner 2026-12-23: one store, Production > Documents, read by the project and by the site).

A global admin marks a PDF of a production as the public ``manual`` / ``declaration`` / ``datasheet`` of one shop SKU.  The mark lives in one registry,
``<shared root>/public_documents/registry.json`` (override ``MOTRES_PUBLIC_DOCUMENTS_ROOT``), never in the document row: a copied production copies no mark.

* A slot is ``(sku, kind)`` and owns ONE random public id for ever: the link on the site and the QR code on the box survive a take-down, another document and
  every new version.
* What the visitor gets is the APPROVED file: its file id, revision and sha256, written when the admin said yes to the file he saw.  A document that replaces it
  in Production is not shown by itself: the slot answers with the approved file and the admin sees "a new version waits".
* Whether a slot is public is decided on EVERY request from the production's own rows (:func:`_live_file`): archived, internal, priced, gone or changed bytes =
  not public, at once.
* Only this server's region ``eu`` serves or marks (:func:`available`)."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from motor_ai_sim import json_store
from motor_ai_sim.production import models, store

VERSION = 1
KINDS = ("manual", "declaration", "datasheet")
LANGS = ("en", "sl", "zh")
TITLE_MAX = 160
MAX_BYTES = 50 * 1024 * 1024
HISTORY_MAX = 100
_SKU = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
_REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,11}")
PUBLIC_ID = re.compile(r"[0-9a-f]{32}")
#: a revision written in a file name: ``_revB``, ``-rev.2``, ``_v1.3``
_NAME_REVISION = re.compile(r"(?:^|[\s_.-])(?:rev(?:ision)?[\s_.-]?([A-Za-z]|\d+(?:\.\d+)*)|v(\d+(?:\.\d+)*))(?=$|[\s_.-])", re.IGNORECASE)


class Refused(ValueError):
    """The document cannot be public as asked; ``code`` for the web, ``status`` for the route."""

    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


def available() -> bool:
    from motor_ai_sim.regions import config as RC
    return RC.local_region() == "eu"


def store_path() -> Path:
    env = (os.environ.get("MOTRES_PUBLIC_DOCUMENTS_ROOT") or "").strip()
    if env:
        return Path(env).expanduser() / "registry.json"
    from motor_ai_sim.workspace import shared_root
    return Path(str(shared_root())) / "public_documents" / "registry.json"


def _slots() -> Dict[str, dict]:
    doc = json_store.read_json(store_path(), {})
    slots = doc.get("slots") if isinstance(doc, dict) else None
    return {k: v for k, v in slots.items() if isinstance(v, dict)} if isinstance(slots, dict) else {}


# -- the rows of a production -------------------------------------------------------------------------------------------------------

def _rows(die: str, config: str) -> List[dict]:
    return [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents") or [] if isinstance(d, dict)]


def _closed(row: dict) -> Optional[Tuple[str, str]]:
    """Why a row may never be public, whatever its mark says."""
    if row.get("archived"):
        return "archived", "The document is archived."
    if row.get("price_restricted") or row.get("order_id") or row.get("kind") in ("invoice", "order_document"):
        return "priced", "A document with prices or of an order is never public."
    if row.get("internal"):
        return "internal", "The document is internal. Take the internal mark off first."
    return None


def _file_closed(rows: List[dict], file_id: str) -> Optional[Tuple[str, str]]:
    """The same question for the FILE: another row of the same file may close it (an internal copy of the row)."""
    return next((why for r in rows if str(r.get("file_id")) == file_id for why in (_closed(r),) if why), None)


def _successor(rows: List[dict], row: dict) -> Optional[dict]:
    """The current document that replaced ``row`` (A -> B -> C gives C); None when nothing did."""
    by_file = {str(r.get("file_id")): r for r in rows}
    seen, cur = {str(row.get("file_id"))}, row
    while models.is_superseded(cur):
        nxt = str((cur.get("superseded_by") or {}).get("file_id") or "")
        if not nxt or nxt in seen or nxt not in by_file:
            return None
        seen.add(nxt)
        cur = by_file[nxt]
    return None if cur is row or models.is_stale_doc(cur) else cur


_SHA: Dict[tuple, str] = {}
_SHA_LOCK = threading.Lock()


def _sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size, st.st_ino)
    with _SHA_LOCK:
        if key in _SHA:
            return _SHA[key]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with _SHA_LOCK:
        if len(_SHA) > 500:
            _SHA.clear()
        _SHA[key] = digest
    return digest


def _live_file(slot: dict) -> Optional[Path]:
    """The approved file of a slot when it is public right now, else None."""
    src, ok = slot.get("source"), slot.get("approved")
    if not slot.get("active") or not isinstance(src, dict) or not isinstance(ok, dict):
        return None
    die, config, file_id = str(src.get("die") or ""), str(src.get("config") or ""), str(ok.get("file_id") or "")
    try:
        if not store.production_exists(die, config):
            return None
        rows = _rows(die, config)
        row = next((r for r in rows if r.get("id") == src.get("doc_id")), None)
        if row is None or str(row.get("file_id")) != file_id or _file_closed(rows, file_id):
            return None
        if models.is_superseded(row) and not (row.get("superseded_by") or {}).get("file_id"):
            return None                                         # retired without a replacement; a REPLACED one stays until the admin approves the new one
        path = store.read_uploaded_file(die, config, file_id)
        return path if path is not None and _sha256(path) == ok.get("sha256") else None
    except (OSError, ValueError):
        return None


# -- what the visitor gets ----------------------------------------------------------------------------------------------------------

def file_name(slot: dict) -> str:
    """Built from the SKU, the kind and the revision; the uploaded name never leaves the server."""
    return "%s_%s_rev%s.pdf" % (slot["sku"], slot["kind"], slot["approved"]["revision"])


def public_list(sku: str) -> List[dict]:
    want = str(sku or "").strip().casefold()
    if not want or not available():
        return []
    found = [(pid, s) for pid, s in _slots().items() if str(s.get("sku") or "").casefold() == want and _live_file(s) is not None]
    found.sort(key=lambda x: (x[1].get("order") or 0, KINDS.index(x[1]["kind"])))
    return [{"id": pid, "kind": s["kind"], "title": {k: str((s.get("title") or {}).get(k) or "") for k in LANGS}, "fileName": file_name(s),
             "revision": s["approved"]["revision"], "updatedAt": s["approved"]["at"], "bytes": s["approved"]["bytes"]} for pid, s in found]


def public_file(public_id: str) -> Optional[Tuple[bytes, str, str]]:
    """``(bytes, file name, sha256)`` of a public id, or None for unknown and not public alike."""
    if not available() or not PUBLIC_ID.fullmatch(str(public_id or "")):
        return None
    slot = _slots().get(public_id)
    path = _live_file(slot) if slot else None
    if path is None:
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if hashlib.sha256(data).hexdigest() != slot["approved"]["sha256"]:
        return None
    return data, file_name(slot), slot["approved"]["sha256"]


# -- the PDF itself, shown to the admin before he says yes ---------------------------------------------------------------------------

_PATH = re.compile(r"[A-Za-z]:[\\/]|\\\\[\w.-]+\\|file:/|(?:^|[\s\"'(>])/(?:home|Users|mnt|srv|tmp|var)/", re.IGNORECASE)
_MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PERSON_KEYS = ("author", "creator", "contributor", "manager", "lastmodifiedby")


def _flag(key: str, value: str, names: Tuple[str, ...]) -> Optional[str]:
    if _PATH.search(value):
        return "path"
    if _MAIL.search(value):
        return "email"
    if any(len(n) > 3 and n.casefold() in value.casefold() for n in names):
        return "internal_name"
    return "person" if key.casefold() in _PERSON_KEYS and key != "Creator" and value.strip() else None


def pdf_facts(data: bytes, names: Tuple[str, ...] = ()) -> dict:
    """``{pages, fields: [{key, value, flag}], attachments}`` of a PDF; ``flag`` = path | email | person | internal_name marks what a visitor should
    probably not read.  :class:`Refused` when it is no PDF, encrypted or unreadable."""
    if not data.lstrip()[:5] == b"%PDF-":
        raise Refused("not_pdf", "Only a PDF can be shown on the site.")
    if len(data) > MAX_BYTES:
        raise Refused("too_large", "The PDF is larger than %d MB." % (MAX_BYTES // (1024 * 1024)))
    import io
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        encrypted = reader.is_encrypted
    except Exception as e:                                       # noqa: BLE001 - whatever a broken file raises
        raise Refused("unreadable_pdf", "The PDF cannot be read (%s)." % type(e).__name__)
    if encrypted:
        raise Refused("encrypted_pdf", "The PDF is encrypted. Save it without a password or protection.")
    fields: List[dict] = []
    try:
        pages = len(reader.pages)
        if not pages:
            raise ValueError("no pages")
        for k, v in dict(reader.metadata or {}).items():
            key, value = str(k).lstrip("/"), str(v).strip()[:500]
            if value:                                            # "Creator" of the info block is the PROGRAM that wrote the file
                fields.append({"key": key, "value": value, "flag": _flag(key, value, names)})
        seen = {f["value"] for f in fields}
        for key, value in _xmp_texts(reader):
            flag = _flag(key, value, names)
            if value not in seen and (flag or key.casefold() in _PERSON_KEYS):
                seen.add(value)
                fields.append({"key": "XMP " + key, "value": value, "flag": flag or "person"})
        attachments = [str(n)[:200] for n in list(reader.attachments)[:50]]
    except Exception as e:                                       # noqa: BLE001
        raise Refused("unreadable_pdf", "The PDF cannot be read (%s)." % type(e).__name__)
    return {"pages": pages, "fields": fields, "attachments": attachments}


def _xmp_texts(reader: Any) -> List[Tuple[str, str]]:
    """``(tag, text)`` of the XMP packet: text and attribute values, read as text so that a broken packet hides nothing."""
    try:
        obj = reader.trailer["/Root"].get("/Metadata")
        raw = obj.get_object().get_data() if obj is not None else b""
    except Exception:                                            # noqa: BLE001 - no packet, or one no reader understands
        return []
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
    import html
    out: List[Tuple[str, str]] = []
    tag = ""
    for m in re.finditer(r"<([^<>!?/][^<>]*)>|([^<>]+)", text):
        if m.group(1):
            name = m.group(1).split()[0].rstrip("/").split(":")[-1]
            tag = tag if name in ("Seq", "Bag", "Alt", "li") else name      # <dc:creator><rdf:Seq><rdf:li>name
            out += [(a.split(":")[-1], html.unescape(v).strip()[:500]) for a, v in re.findall(r"([\w:.-]+)\s*=\s*[\"']([^\"']*)[\"']", m.group(1))
                    if not a.startswith("xmlns")]
        elif m.group(2).strip():
            out.append((tag, html.unescape(m.group(2)).strip()[:500]))
    return [(k, v) for k, v in out if v]


def revision_of_name(name: str) -> str:
    m = None
    for m in _NAME_REVISION.finditer(re.sub(r"\.pdf$", "", str(name or ""), flags=re.IGNORECASE)):
        pass                                                     # the last one: "_v2_drawing_revB" is revision B
    return (m.group(1) or m.group(2)).upper() if m else ""


# -- the mark -----------------------------------------------------------------------------------------------------------------------

def _slot_of(slots: Dict[str, dict], rows: List[dict], die: str, config: str, doc_id: str) -> Tuple[Optional[str], str]:
    """``(public id, state)`` of a document: ``live`` / ``blocked`` (marked, but closed right now) for the marked document itself, ``waiting`` for the
    current document that replaced it."""
    by_id = {r.get("id"): r for r in rows}
    for pid, s in slots.items():
        src = s.get("source") or {}
        if not s.get("active") or (src.get("die"), src.get("config")) != (die, config):
            continue
        if src.get("doc_id") == doc_id:
            return pid, "live" if _live_file(s) is not None else "blocked"
        old = by_id.get(src.get("doc_id"))
        nxt = _successor(rows, old) if old and not _closed(old) else None
        if nxt is not None and nxt.get("id") == doc_id:
            return pid, "waiting"
    return None, ""


def _mark_view(pid: str, slot: dict, state: str) -> dict:
    return {"id": pid, "state": state, "sku": slot["sku"], "kind": slot["kind"], "title": slot.get("title") or {}, "order": slot.get("order") or 0,
            "revision": slot["approved"]["revision"], "by": slot["approved"].get("by"), "at": slot["approved"].get("at")}


def _key(die: str, config: str) -> Tuple[str, str]:
    """The names the production itself carries (a URL may spell them another way), so that a rename finds the mark."""
    rec = store.load_file(die, config, "production.json") or {}
    names = str(rec.get("die") or die), str(rec.get("config") or config)
    return names if store.path_for(*names) == store.path_for(die, config) else (die, config)


def with_marks(die: str, config: str, documents: List[dict]) -> List[dict]:
    """The rows with ``public`` = the mark, for the admin's list."""
    slots = {k: s for k, s in _slots().items() if s.get("active")}
    if not slots or not available():
        return documents
    die, config = _key(die, config)
    rows = _rows(die, config)
    out = []
    for d in documents:
        pid, state = _slot_of(slots, rows, die, config, str(d.get("id"))) if isinstance(d, dict) else (None, "")
        out.append(dict(d, public=_mark_view(pid, slots[pid], state)) if pid else d)
    return out


def _candidate(die: str, config: str, doc_id: str) -> Tuple[dict, bytes]:
    """The row and the bytes of a document that MAY be public; :class:`Refused` with the reason otherwise."""
    from motor_ai_sim.production import offers
    rows = _rows(die, config)
    row = next((r for r in rows if r.get("id") == doc_id), None)
    if row is None:
        raise Refused("not_found", "Document not found", 404)
    file_id = str(row.get("file_id") or "")
    why = _file_closed(rows, file_id)
    if why:
        raise Refused(*why)
    if models.is_stale_doc(row):
        raise Refused("superseded", "The document was replaced. Mark the current one.")
    if file_id in offers.quotation_file_ids(die, config):
        raise Refused("priced", "A document with prices or of an order is never public.")
    path = store.read_uploaded_file(die, config, file_id)
    if path is None:
        raise Refused("not_found", "File not found", 404)
    if path.stat().st_size > MAX_BYTES:
        raise Refused("too_large", "The PDF is larger than %d MB." % (MAX_BYTES // (1024 * 1024)))
    return row, path.read_bytes()


def review(die: str, config: str, doc_id: str) -> dict:
    """What the admin sees before the yes: the PDF's own metadata, the present mark, a revision read off the file name, the sha256 his yes is bound to."""
    die, config = _key(die, config)
    row, data = _candidate(die, config, doc_id)
    slots = _slots()
    pid, state = _slot_of(slots, _rows(die, config), die, config, doc_id)
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "pdf": pdf_facts(data, (die, config)),
            "revision": revision_of_name(row.get("name")), "public": _mark_view(pid, slots[pid], state) if pid else None}


def _clean(body: Any, die: str) -> dict:
    if not isinstance(body, dict):
        raise Refused("bad_request", "An object is expected.")
    sku, revision = str(body.get("sku") or "").strip(), str(body.get("revision") or "").strip()
    if not _SKU.fullmatch(sku):
        raise Refused("bad_sku", "sku: letters, digits, '.', '_' and '-', 1 to 40 characters.")
    if body.get("kind") not in KINDS:
        raise Refused("bad_kind", "kind: %s expected." % " | ".join(KINDS))
    if not _REVISION.fullmatch(revision):
        raise Refused("bad_revision", "revision: letters, digits, '.' and '-', 1 to 12 characters.")
    raw = body.get("title")
    title = {k: " ".join(str((raw or {}).get(k) or "").split()) for k in LANGS} if isinstance(raw, dict) else {}
    if not title or not all(title.values()) or any(len(v) > TITLE_MAX for v in title.values()):
        raise Refused("bad_title", "title: en, sl and zh, up to %d characters each." % TITLE_MAX)
    if any(die.casefold() in v.casefold() for v in title.values()):
        raise Refused("die_name_in_title", "The title holds the internal name of the die.")
    order = body.get("order", 0)
    if isinstance(order, bool) or not isinstance(order, int) or not 0 <= order <= 999:
        raise Refused("bad_order", "order: a whole number from 0 to 999.")
    return {"sku": sku, "kind": body["kind"], "title": title, "order": order, "revision": revision}


def _log(slot: dict, who: str, action: str) -> None:
    ok = slot.get("approved") or {}
    slot["history"] = ([*(slot.get("history") or []), {"at": models._now(), "by": who, "action": action, "doc_id": (slot.get("source") or {}).get("doc_id"),
                                                      "revision": ok.get("revision"), "sha256": ok.get("sha256")}])[-HISTORY_MAX:]


def approve(die: str, config: str, doc_id: str, who: str, body: Any) -> dict:
    """The admin's yes: this document, with the bytes he saw (``sha256`` of :func:`review`), is the public document of ``(sku, kind)`` from now on.  The slot
    keeps its public id.  A slot held by an unrelated document needs ``replace: true``."""
    die, config = _key(die, config)
    mark = _clean(body, die)
    _row, data = _candidate(die, config, doc_id)
    pdf_facts(data)
    sha = hashlib.sha256(data).hexdigest()
    if body.get("sha256") != sha:
        raise Refused("file_changed", "The file is not the one that was shown. Open the window again.", 409)
    rows = _rows(die, config)
    out: dict = {}

    def mut(doc: dict) -> None:
        doc.setdefault("version", VERSION)
        slots = doc.setdefault("slots", {})
        mine, state = _slot_of(slots, rows, die, config, doc_id)
        want = (mark["sku"].casefold(), mark["kind"])
        pid = next((k for k, s in slots.items() if (str(s.get("sku")).casefold(), s.get("kind")) == want), None)
        if mine and mine != pid:
            raise Refused("marked_elsewhere", "The document is public as %s / %s. Take it down first." % (slots[mine]["sku"], slots[mine]["kind"]), 409)
        if pid and slots[pid].get("active") and mine != pid and body.get("replace") is not True:
            raise Refused("slot_taken", "Another document is public as %s / %s." % (slots[pid]["sku"], slots[pid]["kind"]), 409)
        if pid is None:
            pid = secrets.token_hex(16)
            slots[pid] = {"created_at": models._now()}
        slot, old = slots[pid], slots[pid].get("approved") or {}
        same = slot.get("active") and old.get("sha256") == sha and old.get("revision") == mark["revision"]
        slot.update({k: mark[k] for k in ("sku", "kind", "title", "order")}, active=True, source={"die": die, "config": config, "doc_id": doc_id},
                    approved={"file_id": str(_row["file_id"]), "sha256": sha, "bytes": len(data), "revision": mark["revision"],
                              "by": who if not same else old.get("by"), "at": models._now() if not same else old.get("at")})
        _log(slot, who, "edit" if same else "approve_new" if state == "waiting" else "approve")
        out.update(_mark_view(pid, slot, "live"))

    json_store.mutate_json(store_path(), mut)
    return out


def take_down(die: str, config: str, doc_id: str, who: str) -> dict:
    """Off the site at once.  The slot and its public id stay for the next document."""
    die, config = _key(die, config)
    rows = _rows(die, config)
    out: dict = {}

    def mut(doc: dict) -> None:
        slots = doc.setdefault("slots", {})
        pid, _state = _slot_of(slots, rows, die, config, doc_id)
        if pid is None:
            raise Refused("not_public", "The document is not on the site.", 404)
        slots[pid]["active"] = False
        _log(slots[pid], who, "take_down")
        out.update(_mark_view(pid, slots[pid], "off"))

    json_store.mutate_json(store_path(), mut)
    return out


# -- renames (die_rename, config_move) ----------------------------------------------------------------------------------------------

def _resourced(doc: Any, hit: Any, put: Any) -> int:
    n = 0
    for s in ((doc.get("slots") if isinstance(doc, dict) else None) or {}).values():
        src = s.get("source") if isinstance(s, dict) else None
        if isinstance(src, dict) and hit(src):
            put(src)
            n += 1
    return n


def rename_die_in(doc: Any, old: str, new: str) -> int:
    return _resourced(doc, lambda s: s.get("die") == old, lambda s: s.update(die=new))


def move_config_in(doc: Any, die: str, cfg: str, new_die: str, new_cfg: str) -> int:
    return _resourced(doc, lambda s: (s.get("die"), s.get("config")) == (die, cfg), lambda s: s.update(die=new_die, config=new_cfg))
