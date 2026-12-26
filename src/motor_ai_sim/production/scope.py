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

import re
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
    # the placed orders of his own company, all lines, no price (offers_routes.py)
    ("GET", "/{die}/{config}/offers/orders"),
    ("POST", "/{die}/{config}/offers/orders/{order_id}/submit"),
    # his quotation file of one order: read into a proposal, checked, saved, submitted (quote_import.py)
    ("POST", "/{die}/{config}/offers/orders/{order_id}/quotation"),
    ("GET", "/{die}/{config}/offers/orders/{order_id}/quotation"),
    ("POST", "/{die}/{config}/offers/orders/{order_id}/quotation/{import_id}/accept"),
    ("GET", "/{die}/{config}/offers/orders/{order_id}/quotation/{import_id}/file"),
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


_COMPANY_ID = re.compile(r"[A-Za-z0-9_.:\-]{1,80}")


def clean_company(raw: Any, role: str) -> Optional[str]:
    """The ``company_id`` of a member row as stored (owner 2026-12-16: the "Supplier company" field of a factory member): a Directory company id on an
    ``oem`` row, None for anything else (another role, empty, not an id)."""
    if role != "oem" or not isinstance(raw, str):
        return None
    v = raw.strip()
    return v if _COMPANY_ID.fullmatch(v) else None


def member_company(email: str, production: Optional[dict]) -> Optional[str]:
    """The supplier company of a factory member of this production: the row's ``company_id``; when the row has none, his CONFIRMED company
    affiliation in the Directory (the one link ``offers.supplier_key`` groups his quotes by).  None when neither names one company."""
    e = str(email or "").strip().lower()
    row = next((m for m in (production or {}).get("members") or [] if isinstance(m, dict) and str(m.get("email") or "").strip().lower() == e), None)
    if row is None or str(row.get("role") or "") != "oem":
        return None
    explicit = clean_company(row.get("company_id"), "oem")
    if explicit:
        return explicit
    from motor_ai_sim.production import offers
    kind, _, ident = offers.supplier_key(e).partition(":")
    return ident if kind == "company" and ident else None


#: the order states a supplier sees: placed with him (a draft is still ours, a cancelled order is not his work)
SUPPLIER_ORDER_STATES = ("ordered", "paid")


def own_orders(die: str, config: str, company: Optional[str]) -> List[dict]:
    """The placed orders of this production whose supplier is ``company`` (none without a company)."""
    if not company:
        return []
    from motor_ai_sim.production import order as O
    return [o for o in O.list_orders(die, config)
            if o.get("status") in SUPPLIER_ORDER_STATES and str((o.get("supplier") or {}).get("id") or "") == company]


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


#: files an editor shared with part categories on purpose (``{"files": {file_id: [category ids]}}``), see ``routes.share_file``
SHARES_FILE = "file_shares.json"
#: the keys of a part a scoped supplier reads (an explicit projection: a new part field stays ours until it is listed here)
PART_KEYS = ("id", "name", "kind", "qty_per_motor", "per_order", "fixed_qty", "material", "spec", "material_i18n", "spec_i18n", "description", "revision", "category",
             "coating", "thickness_mm", "magnetisation", "number", "part_number")
#: an address in a text; the longest name before the @ is 64 characters, so a long word without one is passed over quickly
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,255}\.[A-Za-z]{2,}")
#: what a scoped supplier reads instead of another person's address (owner 2026-12-15: he does not learn who else is in the production)
LABEL_STAFF, LABEL_FACTORY, LABEL_SUPPLIER = "MOTRES engineer", "Factory", "Supplier"
NEUTRAL_SUMMARY = {"en": "Changes to your parts", "zh": "您的零件有变更"}
NEUTRAL_FIXED = {"en": "Marked fixed", "zh": "已标记为已修复", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}}


def thread_owner(t: dict) -> str:
    """Who a thread's attachments belong to in the file rule: its part, the supplier of its order (``_order:<company>``), or the General thread."""
    if t.get("order_id"):
        return "_order:%s" % (t.get("supplier_company") or "")
    if t.get("private_to"):
        return "_private:%s" % str(t["private_to"]).lower()    # a member's private thread: its files are that member's only, never the part's
    return str(t.get("part_id") or "") or "_general"


def models_restricted(t: Any) -> bool:
    from motor_ai_sim.production import models as _M
    return _M.is_restricted_thread(t)


def order_thread_visible(user: Optional[dict], production: Optional[dict], t: Any) -> bool:
    """An order thread (owner 2026-12-16: the message of a placed order) is read by who reads the orders (editors, admins, the holder of the
    orders right) and by the members of the order's supplier company; never by another factory member or a project viewer.  Every other
    thread: True (this rule changes nothing else)."""
    from motor_ai_sim.production import models as _M
    if not _M.is_restricted_thread(t):
        return True
    from motor_ai_sim.production import access
    if t.get("private_to"):
        # a thread with ONE member (a disagreement, production.confirmations): that member, the production's owner / engineers and admins;
        # never another factory member, never a project viewer
        email = str((user or {}).get("email") or "").strip().lower()
        return bool(user) and (email == str(t["private_to"]).lower() or access.is_admin(user)
                               or access.can_edit(email, production or {}, False))
    if user and access.can_read_orders(user, production or {}):
        return True
    company = member_company(str((user or {}).get("email") or ""), production)
    return bool(company) and str(t.get("supplier_company") or "") == company


_HIDDEN_ORDER_FILES: Dict[tuple, frozenset] = {}


def hidden_order_files(die: str, config: str, user: Optional[dict], production: Optional[dict]) -> frozenset:
    """The attachments of the order threads ``user`` may not read (:func:`order_thread_visible`): a supplier answers there with his quotation
    or invoice, so for anybody outside that order such a file does not exist (404 on every read path, never in a zip).  Cached while
    ``threads.json`` is unchanged."""
    try:
        st = store._data_path(die, config, "threads.json").stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        return frozenset()
    email = str((user or {}).get("email") or "").lower()
    key = (str(store.path_for(die, config)), stamp, email, str((user or {}).get("role") or ""), json_key(production),
           member_company(email, production))                     # the company can come from the Directory: part of the key, never stale
    hit = _HIDDEN_ORDER_FILES.get(key)
    if hit is None:
        out = set()
        for t in (store.load_file(die, config, "threads.json") or {}).get("threads") or []:
            if models_restricted(t) and not order_thread_visible(user, production, t):
                for m in t.get("messages") or []:
                    for a in (m.get("attachments") or []) if isinstance(m, dict) else []:
                        if isinstance(a, dict) and a.get("file_id"):
                            out.add(str(a["file_id"]))
        if len(_HIDDEN_ORDER_FILES) > 256:
            _HIDDEN_ORDER_FILES.clear()
        hit = _HIDDEN_ORDER_FILES[key] = frozenset(out)
    return hit


def json_key(production: Optional[dict]) -> str:
    """The parts of a production record the order-thread rule reads (members with their role, company and rights; the order-rights mode)."""
    import json
    rec = production or {}
    return json.dumps([rec.get("members") or [], rec.get("order_rights")], sort_keys=True, default=str)


class Scope:
    """What a scoped member reaches in ONE production, read from its stored files at construction.

    Parts: those whose stored category is in his scope, never an assembly row.  Files (``file_ids``): a file is his only when EVERY place
    that links it - a part's drawing / STEP, a document row, a thread attachment, a revision line - belongs to one of his parts, and no
    document row marks it internal; a file also linked to a hidden part, to an assembly step, to the General thread or to nothing is not
    his, unless an editor shared that document with his category (``for_categories``).  Such files are listed for the admin preview
    (``shared_hidden``)."""

    def __init__(self, die: str, config: str, cats: FrozenSet[str], company: Optional[str] = None, email: Optional[str] = None):
        self.die, self.config, self.categories = die, config, frozenset(cats)
        self.company = company                                     # his supplier company (member_company): the order threads of its orders are his
        self.email = str(email or "").strip().lower()              # his address: his private thread (``private_to``) is his, nobody else's
        self.all_parts: List[dict] = [p for p in (store.load_file(die, config, "parts.json").get("parts") or []) if isinstance(p, dict)]
        self.parts: List[dict] = [p for p in self.all_parts
                                  if p.get("kind") != "assembly" and C.normalize(p.get("category")) in self.categories]
        self.part_ids: Set[str] = {str(p.get("id")) for p in self.parts if p.get("id")}
        self._file_ids: Optional[Set[str]] = None
        self._shared_hidden: Set[str] = set()
        self._thread_ids: Optional[Set[str]] = None

    def has_part(self, part_id: Any) -> bool:
        return bool(part_id) and str(part_id) in self.part_ids

    @property
    def thread_ids(self) -> Set[str]:
        if self._thread_ids is None:
            threads = (store.load_file(self.die, self.config, "threads.json") or {}).get("threads") or []
            self._thread_ids = {str(t.get("id")) for t in threads if isinstance(t, dict) and self.his_thread(t)}
        return self._thread_ids

    def his_thread(self, t: dict) -> bool:
        """A thread of one of his parts, the order thread of an order placed with his company (owner 2026-12-16), or HIS private thread."""
        if t.get("private_to"):
            return bool(self.email) and str(t["private_to"]).lower() == self.email
        if t.get("order_id"):
            return bool(self.company) and str(t.get("supplier_company") or "") == self.company
        return self.has_part(t.get("part_id"))

    def has_thread(self, thread_id: Any) -> bool:
        return str(thread_id or "") in self.thread_ids

    def _shares(self) -> Dict[str, List[str]]:
        if getattr(self, "_shares_cache", None) is None:
            raw = (store.load_file(self.die, self.config, SHARES_FILE) or {}).get("files") or {}
            self._shares_cache = {str(fid): [str(c) for c in cats] for fid, cats in raw.items() if isinstance(cats, list)}
        return self._shares_cache

    def _granted(self, d: dict) -> bool:
        """A document row shared with his category.  The FILE-level share (``file_shares.json``) is authoritative: once an editor set or
        cleared it, the legacy row mark ``for_categories`` is not read for that file any more."""
        shares = self._shares()
        fid = str(d.get("file_id") or "")
        if fid in shares:
            return bool(self.categories & set(shares[fid]))
        marked = d.get("for_categories")
        return isinstance(marked, list) and bool(self.categories & {str(x) for x in marked})

    def _shared_files(self) -> Set[str]:
        """The files an editor shared with one of his categories (``file_shares.json``: ``{file_id: [category ids]}``, ``share_file``)."""
        return {fid for fid, cats in self._shares().items() if self.categories & set(cats)}

    @property
    def file_ids(self) -> Set[str]:
        if self._file_ids is None:
            owners: Dict[str, Set[str]] = {}

            def own(fid: Any, owner: Any) -> None:
                if fid:
                    owners.setdefault(str(fid), set()).add(str(owner) if owner else "_none")
            for p in self.all_parts:
                owner = p.get("id") if p.get("kind") != "assembly" else "_assembly:%s" % p.get("id")
                for f in p.get("drawing_files") or []:
                    if isinstance(f, dict):
                        own(f.get("file_id"), owner)
                if isinstance(p.get("optional_step"), dict):
                    own(p["optional_step"].get("file_id"), owner)
            docs = [d for d in (store.load_file(self.die, self.config, "documents.json") or {}).get("documents") or [] if isinstance(d, dict)]
            internal, granted = set(), set(self._shared_files())
            for d in docs:
                owner = "_step" if d.get("step_id") else d.get("part_id")
                own(d.get("file_id"), owner)
                by = d.get("superseded_by") if isinstance(d.get("superseded_by"), dict) else {}
                own(by.get("file_id"), owner)                   # a replacement belongs to the row it replaced too (nested reference)
                if d.get("internal"):
                    internal.add(str(d.get("file_id")))
                elif self._granted(d):
                    granted.add(str(d.get("file_id")))
            for t in (store.load_file(self.die, self.config, "threads.json") or {}).get("threads") or []:
                for m in (t.get("messages") or []) if isinstance(t, dict) else []:
                    for a in (m.get("attachments") or []) if isinstance(m, dict) else []:
                        if isinstance(a, dict):
                            own(a.get("file_id"), thread_owner(t))
            for rev in (store.load_file(self.die, self.config, "revisions.json") or {}).get("revisions") or []:
                files = rev.get("files") if isinstance(rev, dict) and isinstance(rev.get("files"), dict) else {}
                for key in ("new", "superseded"):
                    for f in files.get(key) or []:
                        if isinstance(f, dict):
                            own(f.get("file_id"), f.get("part_id"))
                            if isinstance(f.get("replaced_by"), dict):
                                own(f["replaced_by"].get("file_id"), f.get("part_id"))      # nested: the replacement of that row
            from motor_ai_sim.production import offers
            quotations = offers.quotation_file_ids(self.die, self.config)
            mine: Set[str] = set()
            for fid, who in owners.items():
                if fid in internal or fid in quotations:
                    continue
                if who <= self.part_ids | self._order_owner() or fid in granted:
                    mine.add(fid)
                elif who & self.part_ids:
                    self._shared_hidden.add(fid)                # also linked to a part / place outside his scope: not his
            self._file_ids = mine
        return self._file_ids

    @property
    def shared_hidden(self) -> Set[str]:
        _ = self.file_ids
        return self._shared_hidden

    def doc_visible(self, d: dict) -> bool:
        """A document row he may see: of his part (or shared with his category), not internal, and its file is his."""
        if d.get("internal") or not (self.has_part(d.get("part_id")) or self._granted(d)
                                     or str(d.get("file_id") or "") in self._shared_files()):
            return False                                        # a General row of a file shared with his category is his too
        return self.has_file(d.get("file_id"))

    def has_file(self, file_id: Any) -> bool:
        return str(file_id or "") in self.file_ids

    # ── payload filters ─────────────────────────────────────────────────────────────────────────────────────────────────

    def rows(self, rows: Iterable[Any], key: str = "part_id") -> List[dict]:
        return [r for r in rows if isinstance(r, dict) and self.has_part(r.get(key))]

    def part_view(self, p: dict) -> Dict[str, Any]:
        """One part as he reads it: :data:`PART_KEYS`, its file links through :meth:`has_file`, the parent only when it is his too."""
        out = {k: p[k] for k in PART_KEYS if k in p}
        out["drawing_files"] = [f for f in p.get("drawing_files") or [] if isinstance(f, dict) and self.has_file(f.get("file_id"))]
        step = p.get("optional_step")
        out["optional_step"] = step if isinstance(step, dict) and self.has_file(step.get("file_id")) else None
        if self.has_part(p.get("parent_id")):
            out["parent_id"] = p["parent_id"]
        return out

    def threads(self, threads: Iterable[Any]) -> List[dict]:
        return [t for t in threads if isinstance(t, dict) and self.his_thread(t)]

    def _order_owner(self) -> Set[str]:
        """The owner keys of the threads that are his beyond his parts: his company's order threads and his own private thread."""
        return ({"_order:%s" % self.company} if self.company else set()) | ({"_private:%s" % self.email} if self.email else set())

    def revision_touches(self, rev: dict) -> bool:
        if any(isinstance(c, dict) and self.has_part(c.get("part_id")) for c in rev.get("changes") or []):
            return True
        files = rev.get("files") if isinstance(rev.get("files"), dict) else {}
        return any(isinstance(f, dict) and self.has_part(f.get("part_id")) for k in ("new", "superseded") for f in files.get(k) or [])

    def revision(self, rev: dict, email: str) -> dict:
        """A revision reduced to his parts: a neutral summary (the published one is production-wide text), the change lines and files of
        his parts, a replacement only when its file is his, and no list of who else acknowledged it."""
        out = {k: rev[k] for k in ("number", "date") if k in rev}
        out["summary"] = dict(NEUTRAL_SUMMARY)
        out["changes"] = self.rows(rev.get("changes") or [])
        files = rev.get("files") if isinstance(rev.get("files"), dict) else {}
        out_files: Dict[str, List[dict]] = {"new": [f for f in self.rows(files.get("new") or []) if self.has_file(f.get("file_id"))],
                                            "superseded": []}
        for f in self.rows(files.get("superseded") or []):
            if not self.has_file(f.get("file_id")):
                continue                                        # the OLD file follows the file rule too (internal now, or shared outside)
            by = f.get("replaced_by") if isinstance(f.get("replaced_by"), dict) else {}
            out_files["superseded"].append({**{k: v for k, v in f.items() if k != "replaced_by"},
                                            "replaced_by": by if by and self.has_file(by.get("file_id")) else None})
        out["files"] = out_files
        out["acknowledgements"] = [a for a in (rev.get("acknowledgements") or [])
                                   if isinstance(a, dict) and str(a.get("email") or "").strip().lower() == email]
        return out


    @property
    def visible_revisions(self) -> Set[str]:
        """Numbers of the revisions that touch his parts (the only ones he may see or name)."""
        if getattr(self, "_visible_revs", None) is None:
            revs = (store.load_file(self.die, self.config, "revisions.json") or {}).get("revisions") or []
            self._visible_revs = {str(r.get("number")) for r in revs if isinstance(r, dict) and self.revision_touches(r)}
        return self._visible_revs

    def _message_view(self, m: dict) -> dict:
        out = {k: v for k, v in m.items() if k != "number"}     # production-wide remark numbers count hidden remarks: left out
        out["attachments"] = [a for a in (m.get("attachments") or []) if isinstance(a, dict) and self.has_file(a.get("file_id"))]
        if out.get("fixed_in") and str(out["fixed_in"]) not in self.visible_revisions:
            out.pop("fixed_in")                                 # a revision of hidden parts only: "fixed", without its number
        sc = out.get("state_change") if isinstance(out.get("state_change"), dict) else None
        if sc and sc.get("fixed_in") and str(sc["fixed_in"]) not in self.visible_revisions:
            out["state_change"] = {k: v for k, v in sc.items() if k != "fixed_in"}
            out["text"] = dict(NEUTRAL_FIXED)                   # the generated notice names the revision: a neutral one instead
        return out

    def thread_view(self, t: dict) -> dict:
        """A thread of his part with the attachments he may not download left out (applied before the role labels)."""
        out = dict(t)
        out["messages"] = [self._message_view(m) if isinstance(m, dict) else m for m in t.get("messages") or []]
        return out

    def doc_view(self, d: dict, production: Optional[dict], me: str) -> dict:
        """A document row as he reads it: the replacement only when its file is his (else no replacement and no archive text, which may
        describe it), and other people as role labels."""
        out = {k: v for k, v in d.items() if k != "step_id"}   # an assembly step is never his
        if out.get("part_id") and not self.has_part(out["part_id"]):
            out.pop("part_id")                                  # a row admitted through a share: no hidden part named
        by = out.get("superseded_by") if isinstance(out.get("superseded_by"), dict) else None
        if by is not None and not self.has_file(by.get("file_id")):
            out.pop("superseded_by", None)
            out.pop("archive_reason", None)
        if str(out.get("uploader_email") or "").strip().lower() != str(me or "").strip().lower():
            out.pop("uploader_email", None)
        return people(out, production, me)


def label_for(email: str, production: Optional[dict]) -> str:
    """The role label a scoped supplier reads for another person: our staff, the factory, or another supplier."""
    e = str(email or "").strip().lower()
    for m in (production or {}).get("members") or []:
        if isinstance(m, dict) and str(m.get("email") or "").strip().lower() == e:
            if m.get("role") != "oem":
                return LABEL_STAFF
            return LABEL_SUPPLIER if clean_categories(m.get("categories"), "oem") is not None else LABEL_FACTORY
    return LABEL_STAFF


def people(value: Any, production: Optional[dict], me: str) -> Any:
    """``value`` with every e-mail address that is not ``me`` replaced by its role label, recursively; a ``names`` map keeps only ``me``."""
    me = str(me or "").strip().lower()
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "names" and isinstance(v, dict):
                out[k] = {e: n for e, n in v.items() if str(e).lower() == me}
                continue
            out[k] = people(v, production, me)
        return out
    if isinstance(value, list):
        return [people(v, production, me) for v in value]
    if isinstance(value, str) and _EMAIL.search(value) and value.strip().lower() != me:
        return _EMAIL.sub(lambda mm: mm.group(0) if mm.group(0).lower() == me else label_for(mm.group(0), production), value)
    return value


def scoped_for_motor(email: str, die: str, config: str) -> bool:
    """Is ``email`` a category-scoped supplier of a production of THIS motor (its die / configuration, or its specification
    configuration)?  The whole-motor model of that motor is refused to him; his other motors are not affected."""
    for rec in productions_of(email):
        if str(rec.get("die")) == str(die) and str(config) in {str(rec.get("config")), str(rec.get("spec_config") or "")}:
            return True
    return False


_SOURCES = ("parts.json", "documents.json", "threads.json", "revisions.json", "file_shares.json")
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


def cached(die: str, config: str, cats: FrozenSet[str], company: Optional[str] = None, email: Optional[str] = None) -> Scope:
    """A :class:`Scope`, reused while none of its source files changed (stat only), so a per-file check in a loop stays cheap and a
    category change of a part is seen by the next request."""
    key = (str(store.path_for(die, config)), frozenset(cats), company, str(email or "").lower(), _stamp(die, config))
    sc = _CACHE.get(key)
    if sc is None:
        if len(_CACHE) > 64:
            _CACHE.clear()
        sc = _CACHE[key] = Scope(die, config, cats, company, email)
    return sc


def for_member(die: str, config: str, email: str, production: Optional[dict]) -> Optional[Scope]:
    """The :class:`Scope` of a member by address (lists and counters that have no request), or None when he is not scoped."""
    cats = member_categories(email, production)
    return cached(die, config, cats, member_company(email, production), email) if cats is not None else None


def for_request(user: Optional[dict], production: Optional[dict], die: str, config: str) -> Optional[Scope]:
    """The :class:`Scope` of ``user`` in this production, or None when he is not scoped (then nothing is filtered)."""
    cats = categories_for(user, production)
    email = str((user or {}).get("email") or "")
    return cached(die, config, cats, member_company(email, production), email) if cats is not None else None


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
    for p in sc.all_parts:                                         # names of the files shared with hidden parts too
        for f in list(p.get("drawing_files") or []) + ([p["optional_step"]] if isinstance(p.get("optional_step"), dict) else []):
            if isinstance(f, dict) and f.get("file_id"):
                names.setdefault(str(f["file_id"]), str(f.get("name") or ""))
    row = lambda fid: {"file_id": fid, "name": names.get(fid) or str((docs.get(fid) or {}).get("name") or fid),     # noqa: E731
                       "part_id": (docs.get(fid) or {}).get("part_id")}
    files = sorted((row(fid) for fid in sc.file_ids), key=lambda x: (x["name"] or "").lower())
    shared = sorted((row(fid) for fid in sc.shared_hidden), key=lambda x: (x["name"] or "").lower())
    parts = [{"id": p.get("id"), "name": p.get("name"), "number": p.get("number") or p.get("part_number"), "category": C.normalize(p.get("category"))}
             for p in sc.parts]
    all_parts = [p for p in (store.load_file(die, config, "parts.json").get("parts") or []) if isinstance(p, dict) and p.get("kind") != "assembly"]
    hidden = [{"id": p.get("id"), "name": p.get("name")} for p in all_parts
              if not C.normalize(p.get("category")) and C.describe(p).get("effective") in sc.categories]
    return {"categories": sorted(sc.categories), "parts": parts, "files": files, "part_count": len(parts), "file_count": len(files),
            "unconfirmed": hidden, "shared_hidden": shared}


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
