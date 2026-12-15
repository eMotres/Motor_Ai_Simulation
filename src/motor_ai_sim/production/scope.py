"""The CATEGORY SCOPE of a factory member (owner 2026-12-15, TASK_oem_category_scope_and_quotes; design note
``docs/OEM_CATEGORY_SCOPE_AND_QUOTES.md``): a member row of role ``oem`` may carry ``categories: ["cnc", ...]``.  Such a member - a
supplier of one kind of part - sees ONLY the parts whose STORED category (``parts.json`` ``category``) is in that list: their files, their
BOM lines, their threads, proposals, revision lines and checklist items.  A row without ``categories`` is the whole production, exactly as
before (every function here is a no-op for it).

ONE place decides, deny by default:

* :func:`route_allowed` - the production routes a scoped member may call at all (:data:`SCOPED_ROUTES`); every other route answers 404
  for him from the access helpers (``access.require_member`` / ``require_reader``), so a route added later is closed to him until it is
  listed here on purpose;
* the listed routes filter what they return with :func:`for_request` / :class:`Scope` (part ids, file ids, thread ids);
* no money: ``access.cost_view`` is ``none`` and ``can_order_and_price`` is False for a scoped member whatever the production's flags or
  his rights - never our cost rows, order prices, margin or selling price;
* he does not learn who else is in the production (owner 2026-12-15): the header carries only his own member row, and the lists he gets
  carry no other member, maker or category count.

Pure reads of the production's stored files; nothing is cached, so a category change of a part moves it in or out at once."""
from __future__ import annotations

from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Set

from fastapi import HTTPException

from motor_ai_sim.production import categories as C, store

PREFIX = "/api/production"

#: (method, route template after the prefix) a scoped member may call.  Everything else of a production is 404 for him.
SCOPED_ROUTES: FrozenSet[tuple] = frozenset({
    ("GET", "/{die}/{config}"),
    ("GET", "/{die}/{config}/parts"),
    ("GET", "/{die}/{config}/bom"),
    ("GET", "/{die}/{config}/bom.xlsx"),
    ("GET", "/{die}/{config}/documents"),
    ("POST", "/{die}/{config}/documents"),
    ("GET", "/{die}/{config}/files/{file_id}"),
    ("GET", "/{die}/{config}/files/{file_id}/model.glb"),
    ("GET", "/{die}/{config}/part_files"),
    ("GET", "/{die}/{config}/documents.zip"),
    ("GET", "/{die}/{config}/threads"),
    ("POST", "/{die}/{config}/threads"),
    ("POST", "/{die}/{config}/threads/{thread_id}/read"),
    ("POST", "/{die}/{config}/threads/{thread_id}/messages"),
    ("PUT", "/{die}/{config}/threads/{thread_id}/messages/{message_id}/state"),
    ("GET", "/{die}/{config}/proposals"),
    ("POST", "/{die}/{config}/proposals"),
    ("GET", "/{die}/{config}/revisions"),
    ("POST", "/{die}/{config}/revisions/{rev_number}/ack"),
    ("GET", "/{die}/{config}/checklist"),
    ("PUT", "/{die}/{config}/checklist"),
    ("GET", "/{die}/{config}/checklist.xlsx"),
    # his own quotes (offers_routes.py)
    ("GET", "/{die}/{config}/offers/mine"),
    ("PUT", "/{die}/{config}/offers/mine/{part_id}"),
    ("DELETE", "/{die}/{config}/offers/mine/{part_id}"),
    ("POST", "/{die}/{config}/offers/mine/{part_id}/file"),
    ("GET", "/{die}/{config}/offers/mine/{part_id}/file"),
})


def clean_categories(raw: Any, role: str) -> Optional[List[str]]:
    """The ``categories`` of a member row as stored.  FAIL CLOSED: on an ``oem`` row the KEY being present means scoped - its ids are read
    through ``categories.normalize`` (case and spaces: "CNC" is ``cnc``), in the list's order, and a value that cleans to nothing (an
    unknown id, an id removed from the list later, an empty list, a wrong type) is a scope with NO parts, never the whole production.
    ``None`` (no scope) only for an absent key or an explicit null, and for every other role."""
    if role != "oem" or raw is None:
        return None
    items = [raw] if isinstance(raw, str) else list(raw) if isinstance(raw, (list, tuple)) else []
    wanted = {C.normalize(str(x).strip().lower()) for x in items}
    return [c for c in C.known_ids() if c in wanted]


def member_categories(email: str, production: Optional[dict]) -> Optional[FrozenSet[str]]:
    """The category scope of ``email`` in this production: a frozenset of ids, or None (not scoped / not an oem member)."""
    e = str(email or "").strip().lower()
    for m in (production or {}).get("members") or []:
        if isinstance(m, dict) and str(m.get("email") or "").strip().lower() == e:
            cats = clean_categories(m.get("categories"), str(m.get("role") or ""))
            return frozenset(cats) if cats is not None else None
    return None


def categories_for(user: Optional[dict], production: Optional[dict]) -> Optional[FrozenSet[str]]:
    """The scope that applies to ``user``: None for a global admin and for every member without ``categories``."""
    if not user or user.get("role") == "admin":
        return None
    return member_categories(str(user.get("email") or ""), production)


def is_scoped(user: Optional[dict], production: Optional[dict]) -> bool:
    return categories_for(user, production) is not None


def not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Not found.")


def route_template(request: Any) -> Optional[tuple]:
    """(method, template after the production prefix) of the route serving ``request``; None when it is not known."""
    try:
        route = request.scope.get("route")
        path = getattr(route, "path", None) or getattr(route, "path_format", None)
        method = str(request.method or "").upper()
    except Exception:                                           # noqa: BLE001 - a request without a route is never allowed
        return None
    if not path or not path.startswith(PREFIX):
        return None
    return method, path[len(PREFIX):]


def route_allowed(request: Any) -> bool:
    t = route_template(request)
    return t is not None and t in SCOPED_ROUTES


def gate(request: Any, user: Optional[dict], production: Optional[dict]) -> None:
    """Raise 404 when a scoped member calls a production route that is not open to him (called by the access helpers)."""
    if is_scoped(user, production) and not route_allowed(request):
        raise not_found()


class Scope:
    """What a scoped member reaches in ONE production, read from its stored files at construction."""

    def __init__(self, die: str, config: str, cats: FrozenSet[str]):
        self.die, self.config, self.categories = die, config, frozenset(cats)
        self.parts: List[dict] = [p for p in (store.load_file(die, config, "parts.json").get("parts") or [])
                                  if isinstance(p, dict) and C.normalize(p.get("category")) in self.categories]
        self.part_ids: Set[str] = {str(p.get("id")) for p in self.parts if p.get("id")}
        self._file_ids: Optional[Set[str]] = None
        self._thread_ids: Optional[Set[str]] = None

    def has_part(self, part_id: Any) -> bool:
        return bool(part_id) and str(part_id) in self.part_ids

    @property
    def thread_ids(self) -> Set[str]:
        if self._thread_ids is None:
            threads = (store.load_file(self.die, self.config, "threads.json") or {}).get("threads") or []
            self._thread_ids = {str(t.get("id")) for t in threads if isinstance(t, dict) and self.has_part(t.get("part_id"))}
        return self._thread_ids

    def has_thread(self, thread_id: Any) -> bool:
        return str(thread_id or "") in self.thread_ids

    @property
    def file_ids(self) -> Set[str]:
        """Every file he may download: his parts' linked drawings / STEP, the non-internal documents of his parts, the documents an editor
        marked for one of his categories (``for_categories``), the attachments of his parts' threads and the files of his parts' revision lines."""
        if self._file_ids is None:
            ids: Set[str] = set()
            for p in self.parts:
                for f in p.get("drawing_files") or []:
                    if isinstance(f, dict) and f.get("file_id"):
                        ids.add(str(f["file_id"]))
                step = p.get("optional_step")
                if isinstance(step, dict) and step.get("file_id"):
                    ids.add(str(step["file_id"]))
            for d in (store.load_file(self.die, self.config, "documents.json") or {}).get("documents") or []:
                if isinstance(d, dict) and d.get("file_id") and not d.get("internal") and self.doc_visible(d):
                    ids.add(str(d["file_id"]))
            for t in (store.load_file(self.die, self.config, "threads.json") or {}).get("threads") or []:
                if isinstance(t, dict) and self.has_part(t.get("part_id")):
                    for m in t.get("messages") or []:
                        for a in (m.get("attachments") or []) if isinstance(m, dict) else []:
                            if isinstance(a, dict) and a.get("file_id"):
                                ids.add(str(a["file_id"]))
            for rev in (store.load_file(self.die, self.config, "revisions.json") or {}).get("revisions") or []:
                files = rev.get("files") if isinstance(rev, dict) and isinstance(rev.get("files"), dict) else {}
                for key in ("new", "superseded"):
                    for f in files.get(key) or []:
                        if isinstance(f, dict) and f.get("file_id") and self.has_part(f.get("part_id")):
                            ids.add(str(f["file_id"]))
            self._file_ids = ids
        return self._file_ids

    def doc_visible(self, d: dict) -> bool:
        """A document row he may see (internal ones are hidden by the caller's own rule as well)."""
        if self.has_part(d.get("part_id")):
            return True
        marked = d.get("for_categories")
        return isinstance(marked, list) and bool(self.categories & {str(x) for x in marked})

    def has_file(self, file_id: Any) -> bool:
        return str(file_id or "") in self.file_ids

    # ── payload filters ─────────────────────────────────────────────────────────────────────────────────────────────────

    def rows(self, rows: Iterable[Any], key: str = "part_id") -> List[dict]:
        return [r for r in rows if isinstance(r, dict) and self.has_part(r.get(key))]

    def threads(self, threads: Iterable[Any]) -> List[dict]:
        return [t for t in threads if isinstance(t, dict) and self.has_part(t.get("part_id"))]

    def revision_touches(self, rev: dict) -> bool:
        if any(isinstance(c, dict) and self.has_part(c.get("part_id")) for c in rev.get("changes") or []):
            return True
        files = rev.get("files") if isinstance(rev.get("files"), dict) else {}
        return any(isinstance(f, dict) and self.has_part(f.get("part_id")) for k in ("new", "superseded") for f in files.get(k) or [])

    def revision(self, rev: dict, email: str) -> dict:
        """A revision reduced to his parts: its change lines and files of his parts, no list of who else acknowledged it."""
        out = {k: rev[k] for k in ("number", "date", "summary") if k in rev}
        out["changes"] = self.rows(rev.get("changes") or [])
        files = rev.get("files") if isinstance(rev.get("files"), dict) else {}
        out["files"] = {k: self.rows(files.get(k) or []) for k in ("new", "superseded")}
        out["acknowledgements"] = [a for a in (rev.get("acknowledgements") or [])
                                   if isinstance(a, dict) and str(a.get("email") or "").strip().lower() == email]
        return out


_SOURCES = ("parts.json", "documents.json", "threads.json", "revisions.json")
_CACHE: Dict[tuple, Scope] = {}


def _stamp(die: str, config: str) -> tuple:
    out = []
    for name in _SOURCES:
        try:
            st = store._data_path(die, config, name).stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def cached(die: str, config: str, cats: FrozenSet[str]) -> Scope:
    """A :class:`Scope`, reused while none of its source files changed (stat only), so a per-file check in a loop stays cheap and a
    category change of a part is seen by the next request."""
    key = (str(store.path_for(die, config)), frozenset(cats), _stamp(die, config))
    sc = _CACHE.get(key)
    if sc is None:
        if len(_CACHE) > 64:
            _CACHE.clear()
        sc = _CACHE[key] = Scope(die, config, cats)
    return sc


def for_request(user: Optional[dict], production: Optional[dict], die: str, config: str) -> Optional[Scope]:
    """The :class:`Scope` of ``user`` in this production, or None when he is not scoped (then nothing is filtered)."""
    cats = categories_for(user, production)
    return cached(die, config, cats) if cats is not None else None


#: what a scoped member reads of the production record: the production itself, never its member list or money flags
HEADER_KEYS = ("die", "config", "title", "status", "current_revision", "product_type", "order_quantity", "created_at", "updated_at",
               "product_revision")


def header(rec: dict, email: str) -> Dict[str, Any]:
    """The production header for a scoped member: :data:`HEADER_KEYS`, his OWN member row and his categories; no other member."""
    e = str(email or "").strip().lower()
    own = [m for m in rec.get("members") or [] if isinstance(m, dict) and str(m.get("email") or "").strip().lower() == e]
    out = {k: rec[k] for k in HEADER_KEYS if k in rec}
    out.update({"members": [{"email": e, "role": "oem"}] if own else [], "scope": {"categories": sorted(member_categories(e, rec) or ())},
                "can_order_and_price": False, "cost_view": "none"})
    return out


def preview(die: str, config: str, cats: Iterable[str]) -> Dict[str, Any]:
    """What a member with these categories would see (the Members screen, before inviting): the exact parts and files."""
    sc = Scope(die, config, frozenset(c for c in cats if c in C.known_ids()))
    docs = {str(d.get("file_id")): d for d in (store.load_file(die, config, "documents.json") or {}).get("documents") or []
            if isinstance(d, dict) and d.get("file_id")}
    names: Dict[str, str] = {}
    for p in sc.parts:
        for f in list(p.get("drawing_files") or []) + ([p["optional_step"]] if isinstance(p.get("optional_step"), dict) else []):
            if isinstance(f, dict) and f.get("file_id"):
                names[str(f["file_id"])] = str(f.get("name") or "")
    files = sorted(({"file_id": fid, "name": names.get(fid) or str((docs.get(fid) or {}).get("name") or fid),
                     "part_id": (docs.get(fid) or {}).get("part_id")} for fid in sc.file_ids), key=lambda x: (x["name"] or "").lower())
    parts = [{"id": p.get("id"), "name": p.get("name"), "number": p.get("number") or p.get("part_number"), "category": C.normalize(p.get("category"))}
             for p in sc.parts]
    all_parts = [p for p in (store.load_file(die, config, "parts.json").get("parts") or []) if isinstance(p, dict) and p.get("kind") != "assembly"]
    hidden = [{"id": p.get("id"), "name": p.get("name")} for p in all_parts
              if not C.normalize(p.get("category")) and C.describe(p).get("effective") in sc.categories]
    return {"categories": sorted(sc.categories), "parts": parts, "files": files, "part_count": len(parts), "file_count": len(files),
            "unconfirmed": hidden}


def productions_of(email: str) -> List[Dict[str, Any]]:
    """Every production where ``email`` is a member with a category scope: (die, config, record)."""
    root = store.production_root()
    out: List[Dict[str, Any]] = []
    if not root.is_dir():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for c in sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")):
            rec = store._read_json(c / "production.json", default={}) if (c / "production.json").is_file() else {}
            if isinstance(rec, dict) and rec.get("die") and member_categories(email, rec) is not None:
                out.append(rec)
    return out


__all__ = ["SCOPED_ROUTES", "Scope", "clean_categories", "member_categories", "categories_for", "is_scoped", "gate", "route_allowed",
           "for_request", "header", "preview", "productions_of", "not_found"]
