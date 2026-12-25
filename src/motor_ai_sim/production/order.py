"""BOM "Order" mode (owner 2026-11-30): choose parts, choose the manufacturer, make an order package - an Excel list of positions and a ZIP
with the current drawings and 3-D models (and the DXF of laminations, copper plates and magnets, - the contours for the die maker, the laser and the magnet supplier).

A package is a DOWNLOAD only: nothing is sent to anyone.  It holds no price.  Making one records an order (``orders.json``) and a PO draft
in the Directory (commercial document kind PO, status open, no amounts); the production's procurement rows get the supplier and the order date
only in the separate "order placed" step.  The ZIP carries only current files (not superseded, not internal) that exist on disk; the order keeps
their sha256 and a download is refused if a file changed since the order was made.  Rights and logging are in ``order_routes.py``."""
from __future__ import annotations

import datetime
import functools
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from motor_ai_sim import json_store
from motor_ai_sim.production import categories, models, store

ORDERS_FILE = "orders.json"
MAX_LINES = 500
MAX_QTY = 10_000_000
MAX_ZIP_BYTES = 256 * 1024 * 1024
SUPPLIER_ROLES = ("oem_producer", "supplier")
PDF_EXT, STEP_EXT, DXF_EXT = (".pdf",), (".step", ".stp"), (".dxf",)


class OrderError(ValueError):
    """A refusal with a stable ``code`` (HTTP 422 unless ``status`` says otherwise); ``extra``: what the page needs beside the sentence."""

    def __init__(self, code: str, message: str, status: int = 422, extra: Optional[dict] = None):
        super().__init__(message)
        self.code, self.status, self.extra = code, status, extra or {}


class AlreadyMade(Exception):
    """The card of the assistant was confirmed before: ``order`` is what that press made (a second click, or a lost answer)."""

    def __init__(self, order: dict):
        super().__init__(order.get("id"))
        self.order = order


def one_at_a_time(fn: Callable) -> Callable:
    """The steps on the orders of ONE production wait for each other (two clicks, two people, two server processes).  A step reads the order, checks its state
    and then writes several files - the order, the procurement rows, the PO draft, the prices in the BOM -, so the next one must see what it left.  This lock is
    always the OUTER one: the locks of the files are taken inside it, and no mail is sent under it."""
    @functools.wraps(fn)
    def run(die: str, config: str, *args: Any, **kwargs: Any) -> Any:
        with json_store.lock_for(store.path_for(die, config) / "orders.flow"):
            return fn(die, config, *args, **kwargs)
    return run


def version_of(order: dict) -> str:
    """The state of what a person edits on an order (positions, quantities, motors, manufacturer, notes): the page sends back the version its edit was made on,
    and the edit is refused when somebody else changed the order since.  The files of the parts are not in it: a replaced drawing does not stand in the way of an edit."""
    basis = [order.get("status"), order.get("motors"), (order.get("supplier") or {}).get("id"), order.get("notes") or "", order.get("supplier_note") or "",
             [[ln.get("part_id"), ln.get("qty"), ln.get("spares"), bool(ln.get("qty_edited")), *([ln["board"]] if ln.get("board") else [])] for ln in order.get("lines") or []]]
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def lines_digest(lines: list[dict], asked: Iterable[str] = ()) -> str:
    """What a card of the assistant showed, position by position with the files: an order is made from the card only while it is still the same.  ``asked``: the
    circuit boards whose files the person still had to choose on the card; their answer is checked by :mod:`board_sets`."""
    asked = set(asked)
    if asked:
        lines = [{k: v for k, v in ln.items() if k not in ("board", "files")} if ln["part_id"] in asked else ln for ln in lines]
    return hashlib.sha256(json.dumps(lines, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


# ── the Directory side ───────────────────────────────────────────────────────

#: The deliberate choice "manufacturer: not chosen yet" (a draft the owner places himself later): the order has no manufacturer, no PO draft is written to the
#: Directory, and it cannot be marked as ordered until one is chosen.
NO_SUPPLIER = "none"


def chosen_supplier(company_id: Any, allowed: Optional[list] = None) -> dict:
    if str(company_id or "") == NO_SUPPLIER:
        return {"id": None, "name": ""}
    return supplier(str(company_id or ""), allowed)


def suppliers() -> list[dict]:
    """The Directory companies an order can go to (manufacturers and suppliers): ``id`` and a display name only."""
    from motor_ai_sim.directory import service
    out = []
    for c in service.list_companies():
        roles = [r for r in (c.get("roles") or []) if r in SUPPLIER_ROLES]
        if roles:
            out.append({"id": str(c.get("id")), "name": str(c.get("legal_name") or c.get("local_name") or c.get("id")), "roles": roles})
    return sorted(out, key=lambda c: c["name"].lower())


def tied_company_ids(production: dict, rows: list, die: str = "", config: str = "") -> set:
    """The Directory companies tied to THIS production: the companies (confirmed affiliations) of its members with role oem, and the companies
    that the supplier names already in its procurement rows resolve to (exact legal or local name, ignoring case)."""
    from motor_ai_sim.directory import service
    ids: set = set()
    emails = {str(m.get("email") or "").strip().lower() for m in (production or {}).get("members") or [] if isinstance(m, dict) and m.get("role") == "oem"}
    if emails:
        people = {p["id"] for e in emails for p in [service.find_person_by_email(e)] if p}
        ids |= {a.get("company_id") for a in service.list_affiliations() if a.get("person_id") in people and a.get("status") == "confirmed"}
    ids |= set(own_supplier_ids(die, config))                                           # the companies an editor added or tied to this production
    names = {str(r.get("supplier") or "").strip().lower() for r in rows if isinstance(r, dict)} - {""}
    if names:
        for c in service.list_companies():
            if {str(c.get("legal_name") or "").strip().lower(), str(c.get("local_name") or "").strip().lower()} & names:
                ids.add(c.get("id"))
    return {i for i in ids if i}


# ── the manufacturers an editor adds (owner 2026-11-30) ──────────────────────

SUPPLIERS_FILE = "order_suppliers.json"
MAX_CREATED_PER_DAY = 10           # name lookups per production per day (every attempt counts, not only creations)
MAX_ATTEMPTS_PER_USER_PER_DAY = 20  # the same, per person across productions
_FIELD_LIMIT = 120


def own_supplier_ids(die: str, config: str) -> list[str]:
    """The Directory companies tied to this production by an editor (explicit data of the production, not a side effect of procurement text)."""
    return [str(i) for i in (store.load_file(die, config, SUPPLIERS_FILE) or {}).get("ids", []) if i]


def _clean(v: Any) -> str:
    return " ".join(str(v or "").split())[:_FIELD_LIMIT]


def _key(name: Any) -> str:
    return " ".join(str(name or "").split()).lower()


def _count_attempt(die: str, config: str, who: str, is_admin: bool, name: str) -> None:
    """The name lookup of the add form tells a non-admin whether a company exists (created / tied / not enabled), so it is an oracle on the
    admin-only Directory.  Every attempt that reaches it is counted - one cap per production per day and one per person per day across
    productions - and refused with 429 over the cap (the route writes each attempt, with its outcome and the typed name, to the audit)."""
    if is_admin:
        return
    from motor_ai_sim import json_store
    from motor_ai_sim.directory import store as DS
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    now = models._now()
    path = DS.directory_root() / "order_add_attempts.json"
    state: dict = {}

    def person(doc):
        rows = [r for r in doc.get("attempts", []) if str(r.get("at", ""))[:10] == today]       # older days are dropped
        mine = [r for r in rows if r.get("by") == who]
        if len(mine) >= MAX_ATTEMPTS_PER_USER_PER_DAY:
            state["over"] = True
        else:
            rows.append({"at": now, "by": who, "production": "%s/%s" % (die, config)})
        return {"attempts": rows}
    json_store.mutate_json(path, person, default={"attempts": []})
    if state.get("over"):
        raise OrderError("daily_cap", "Too many attempts today; ask an administrator.", status=429)

    def production(d):
        rows = [r for r in d.get("attempts", []) if str(r.get("at", ""))[:10] == today]
        state["over"] = len(rows) >= MAX_CREATED_PER_DAY
        if not state["over"]:
            rows.append({"at": now, "by": who, "name": name})
        d["attempts"] = rows
    store.mutate_file(die, config, SUPPLIERS_FILE, production)
    if state["over"]:
        raise OrderError("daily_cap", "Too many attempts today for this production; ask an administrator.", status=429)


def add_supplier(die: str, config: str, who: str, is_admin: bool, body: Any) -> tuple[dict, bool]:
    """An editor adds the manufacturer she orders from: the Directory company is created (flagged for review) and tied to THIS production, or - when a
    company with exactly that legal or local name exists - tied instead of copied.  Returns ``({id, name, roles}, created)``: nothing else of a company
    is ever answered.  ``OrderError`` for a bad form, a company that has no manufacturer / supplier role (an administrator must enable it), the daily cap."""
    from motor_ai_sim.directory import service, store as DS
    from motor_ai_sim.directory.models import check_no_bank_fields
    if not isinstance(body, dict):
        raise OrderError("bad_form", "A form is expected.")
    try:
        check_no_bank_fields(body)
    except ValueError as exc:
        raise OrderError("bad_form", str(exc))
    legal = _clean(body.get("legal_name"))
    if not legal:
        raise OrderError("bad_form", "The legal name is required.")
    role = str(body.get("role") or "supplier")
    if role not in SUPPLIER_ROLES:
        raise OrderError("bad_form", "The role is a manufacturer (oem_producer) or a supplier.")
    _count_attempt(die, config, who, is_admin, legal)            # every attempt that reaches the name lookup counts, whatever its outcome
    local = _clean(body.get("local_name"))
    wanted = {_key(legal)} | ({_key(local)} if local else set())
    existing = next((c for c in DS.load_companies() if {_key(c.get("legal_name")), _key(c.get("local_name"))} & wanted - {""}), None)
    created = False
    if existing is not None:
        if not [r for r in existing.get("roles") or [] if r in SUPPLIER_ROLES]:
            raise OrderError("not_enabled", "This company cannot be added here; ask an administrator to enable it.")
        company_id, roles = str(existing["id"]), [r for r in existing.get("roles") or [] if r in SUPPLIER_ROLES]
        DS.append_audit(who, "company.tied_to_production", "company", company_id, {"production": "%s/%s" % (die, config)})
    else:
        contact = ", ".join(x for x in (_clean(body.get("contact_person")), _clean(body.get("email"))) if x)
        notes = "Added from the order of production %s / %s by %s.%s" % (die, config, who, (" Contact: " + contact) if contact else "")
        address = ", ".join(x for x in (_clean(body.get("city")), _clean(body.get("country"))) if x)
        company = service.create_company({"legal_name": legal, "local_name": local, "country": _clean(body.get("country"))[:2], "address": address,
                                          "phone": _clean(body.get("phone")), "roles": [role], "notes": notes[:600]}, actor=who)
        company_id, roles, created = company["id"], [role], True
        mail = re.fullmatch(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", _clean(body.get("email")))
        extra_fields = {**({"email": mail.group(0).lower()} if mail else {}), **({"contact_person": _clean(body.get("contact_person"))[:80]} if _clean(body.get("contact_person")) else {})}
        if extra_fields:                                           # the address the order mail goes to and the name of its greeting (production/order_send.py)
            service.update_company(company_id, extra_fields, actor=who)

        def flag(comps):
            for c in comps:
                if c.get("id") == company_id:
                    c.update(created_via="production_order", created_by=who, production="%s/%s" % (die, config), needs_review=True)
        DS.mutate_companies(flag)
    stamp = models._now()

    def put(d):
        d.setdefault("ids", [])
        if company_id not in d["ids"]:
            d["ids"].append(company_id)
        if created:
            d.setdefault("created", []).append({"id": company_id, "at": stamp, "by": who})
    store.mutate_file(die, config, SUPPLIERS_FILE, put)
    return {"id": company_id, "name": legal, "roles": roles}, created


def remove_supplier(die: str, config: str, company_id: str) -> bool:
    """Untie a company from this production's own list (the Directory record stays; an order already made keeps its supplier)."""
    found = []

    def put(d):
        if company_id in d.get("ids", []):
            d["ids"] = [i for i in d["ids"] if i != company_id]
            found.append(True)
    store.mutate_file(die, config, SUPPLIERS_FILE, put)
    return bool(found)


def allowed_suppliers(user_is_admin: bool, production: dict, die: str, config: str) -> list[dict]:
    """What the caller may order from.  A global admin: every manufacturer / supplier of the Directory (which only admins can read otherwise).  Any
    other editor: only the companies tied to this production - nothing else of the Directory is shown or can be written to."""
    everyone = suppliers()
    own = set(own_supplier_ids(die, config))
    everyone = [{**c, "own": c["id"] in own} for c in everyone]
    if user_is_admin:
        return everyone
    tied = tied_company_ids(production, (store.load_file(die, config, "procurement.json") or {}).get("rows", []), die, config)
    return [c for c in everyone if c["id"] in tied]


def supplier(company_id: str, allowed: Optional[list] = None) -> dict:
    found = next((s for s in (suppliers() if allowed is None else allowed) if s["id"] == company_id), None)
    if found is None:
        raise OrderError("unknown_supplier", "Choose a manufacturer or supplier of the Directory.")
    return found


# ── the files of a part ──────────────────────────────────────────────────────

def _ext(name: Any) -> str:
    return Path(str(name or "").lower()).suffix


def part_files(die: str, config: str, part: dict, docs: list, category: Optional[str]) -> dict[str, list[dict]]:
    """The CURRENT files of a part for an order: ``{"pdf": [...], "step": [...], "dxf": [...]}`` (``dxf`` only for a category that is laser cut).
    Not superseded, not internal, not archived, and on disk.  The drawing PDF and the STEP are the newest one each; every DXF is kept."""
    superseded = models.stale_file_ids(docs)                                        # replaced or archived: not current
    internal = {str(d.get("file_id")) for d in docs if d.get("file_id") and d.get("internal")}
    names = {str(d.get("file_id")): str(d.get("name") or "") for d in docs if d.get("file_id")}

    def usable(file_id: Any, name: str) -> Optional[dict]:
        fid = str(file_id or "")
        if not fid or fid in superseded or fid in internal or not store.valid_file_id(fid) or models.is_superseded({"name": name}):
            return None
        path = store.read_uploaded_file(die, config, fid)
        return {"file_id": fid, "name": name or fid, "path": path} if path is not None else None

    out: dict[str, list[dict]] = {"pdf": [], "step": [], "dxf": []}
    mine = sorted((d for d in docs if str(d.get("part_id") or "") == part.get("id") and not d.get("step_id") and not d.get("archived")
                   and not d.get("internal")), key=lambda d: str(d.get("uploaded_at") or ""))
    for d in part.get("drawing_files") or []:                                       # the part's own drawings: the last PDF is the current one
        if isinstance(d, dict) and d.get("kind") == "pdf":
            hit = usable(d.get("file_id"), str(d.get("name") or names.get(str(d.get("file_id"))) or ""))
            if hit:
                out["pdf"] = [hit]
    if not out["pdf"]:
        hits = [h for d in mine if _ext(d.get("name")) in PDF_EXT for h in [usable(d.get("file_id"), str(d.get("name") or ""))] if h]
        out["pdf"] = hits[-1:]
    step = part.get("optional_step")
    if isinstance(step, dict) and step.get("file_id"):
        hit = usable(step.get("file_id"), names.get(str(step.get("file_id"))) or "%s.step" % (part.get("id") or "part"))
        out["step"] = [hit] if hit else []
    if not out["step"]:
        hits = [h for d in mine if _ext(d.get("name")) in STEP_EXT for h in [usable(d.get("file_id"), str(d.get("name") or ""))] if h]
        out["step"] = hits[-1:]
    if categories.wants_dxf(category):
        out["dxf"] = [h for d in mine if _ext(d.get("name")) in DXF_EXT for h in [usable(d.get("file_id"), str(d.get("name") or ""))] if h]
    return out


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ── making an order ──────────────────────────────────────────────────────────

def _bilingual(v: Any) -> dict:
    return {"en": str(v.get("en") or ""), "zh": str(v.get("zh") or "")} if isinstance(v, dict) else {"en": str(v or ""), "zh": ""}


def default_qty(row: dict, order_qty: int, tooling: bool) -> int:
    """Motors x quantity per motor (the BOM row's own order total when it has one); a tooling list is ordered as a whole."""
    if models.is_per_order(row):
        return models.fixed_qty(row)                  # a "per order" row: its fixed quantity, whatever the number of motors
    per = max(0, int(row.get("qty_per_motor") or 0))
    if tooling:
        return per
    return int(row.get("order_total") or 0) or per * max(0, int(order_qty or 0))


def _whole(v: Any, low: int, what: str) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not low <= v <= MAX_QTY:
        raise OrderError("bad_qty", "%s must be a whole number%s." % (what, " above 0" if low > 0 else ""))
    return int(v)


def default_motors(order_qty: int, tooling: bool) -> int:
    """The motors of a new order: the production's order quantity, else 1 (the BOM totals are already for that many); a tooling list is one set."""
    return 1 if tooling else max(1, int(order_qty or 0))


def build_lines(die: str, config: str, list_name: str, bom_file: str, items: Any, motors: int, line_motors: Optional[dict] = None,
                boards: Any = None, was: Optional[list] = None, asked_boards: Optional[list] = None) -> list[dict]:
    """The lines of an order: every line carries its production (die, config) and its own motor count, so one order can later hold lines of
    several productions (stage 2) without a migration.  ``total = motors x per motor + spares``; a total typed by hand that differs from that is
    kept and marked ``qty_edited`` (the computed value stays beside it, never silently overwritten).
    A circuit board takes the files of its recorded set (``board_sets.for_line``): ``boards`` = the person's answers ``{part_id: {"set_id", "variant",
    "confirmed"}}``, ``was`` = the lines as they stand in the draft that is being changed.  ``asked_boards`` (a list, for a card that asks them itself) takes the
    open questions; those lines have no files yet."""
    from motor_ai_sim.production import board_sets
    if not isinstance(items, list) or not items:
        raise OrderError("no_items", "Choose at least one part.")
    if boards is not None and not isinstance(boards, dict):
        raise OrderError("bad_form", "boards: an object with an answer per part expected.")
    if len(items) > MAX_LINES:
        raise OrderError("too_many_items", "At most %d parts in one order." % MAX_LINES)
    rows = [r for r in (store.load_file(die, config, bom_file) or {}).get("rows", []) if isinstance(r, dict)]
    by_row = {str(r.get("part_id")): r for r in rows}
    parts = {str(p.get("id")): p for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)}
    position = {str(r.get("part_id")): i + 1 for i, r in enumerate(rows if list_name else categories.components_first(rows, parts.values()))}
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]
    seen: set = set()
    lines = []
    old = {str(ln.get("part_id")): ln for ln in was or []}
    questions: list[dict] = []
    for it in items:
        pid = str(it.get("part_id") or "") if isinstance(it, dict) else ""
        if pid not in by_row or pid not in parts:
            raise OrderError("unknown_part", "A chosen part is not in this BOM list.")
        if pid in seen:
            raise OrderError("repeated_part", "A part is chosen twice.")
        seen.add(pid)
        part = parts[pid]
        if str(part.get("kind") or "") == "assembly":
            raise OrderError("assembly_part", "An assembly is not ordered as a part; choose its parts.")
        per_order = models.is_per_order(by_row[pid])
        per = max(0, int(by_row[pid].get("qty_per_motor") or 0))
        n_motors = int((line_motors or {}).get(pid, motors))
        computed = models.fixed_qty(by_row[pid]) if per_order else (per if list_name else per * n_motors)
        spares = _whole(it.get("spares", 0), 0, "The spares") if it.get("spares") not in (None, "") else 0
        total = computed + spares
        edited = False
        if it.get("qty") is not None:
            asked = _whole(it["qty"], 1, "The quantity of a part")
            if asked != total:
                total, edited = asked, True
        if total <= 0:
            raise OrderError("bad_qty", "The quantity of a part must be a whole number above 0.")
        if total > MAX_QTY:
            raise OrderError("bad_qty", "The quantity of a part is too large.")
        info = categories.describe(part)
        before, answer = old.get(pid), (boards or {}).get(pid)
        mark = from_set = None
        if before is not None and not before.get("board") and answer is None:
            if not info["category"] and info["effective"] == categories.BOARD:                 # a line made before boards were a category stays what it was
                info = {**info, "effective": before.get("category"), "source": before.get("category_source")}
        else:
            mark, from_set, question = board_sets.for_line(die, config, part, info, docs, answer, (before or {}).get("board"))
            if question:
                questions.append(question)
                if asked_boards is None:
                    continue
                from_set = {}
        files = part_files(die, config, part, docs, info["effective"]) if from_set is None else {}
        lines.append({
            "part_id": pid, "production": {"die": die, "config": config}, "position": position[pid], "name": _bilingual(part.get("name")),
            "category": info["effective"], "category_source": info["source"], "material": _bilingual(part.get("material_i18n") or part.get("material")),
            "spec": _bilingual(part.get("spec_i18n") or part.get("spec")), "coating": _bilingual(part.get("coating")),
            "magnetisation": str(part.get("magnetisation") or ""), "revision": str(part.get("revision") or ""),
            "qty_per_motor": per, **({"per_order": True} if per_order else {}), "motors": n_motors, "spares": spares, "qty_computed": computed + spares, "qty": total, "qty_edited": edited,
            "files": {k: [{"file_id": f["file_id"], "name": f["name"], "sha256": _sha(f["path"])} for f in v] for k, v in files.items()} if from_set is None else from_set,
            **({"board": mark} if mark else {}),
        })
    if questions and asked_boards is None:
        raise board_sets.refusal(questions)
    if asked_boards is not None:
        asked_boards += questions
    lines.sort(key=lambda ln: ln["position"])
    return lines


def with_current_files(die: str, config: str, lines: list[dict]) -> list[dict]:
    """The same lines, each with the CURRENT files and revision of its part; names and quantities stay as recorded, a part that is gone keeps everything,
    and a circuit board keeps the files of its set."""
    parts = {str(p.get("id")): p for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)}
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]
    out = []
    for ln in lines:
        part = parts.get(str(ln.get("part_id")))
        if part is None or (ln.get("board") or {}).get("set_id"):
            out.append(ln)
            continue
        files = part_files(die, config, part, docs, categories.describe(part)["effective"])
        out.append({**ln, "revision": str(part.get("revision") or ""),
                    "files": {k: [{"file_id": f["file_id"], "name": f["name"], "sha256": _sha(f["path"])} for f in v] for k, v in files.items()}})
    return out


def next_number(d: dict, year: Optional[int] = None) -> str:
    """The readable number of the next order: ``PO-<year>-<running number>``, unique across ALL productions and never reused, a deleted or
    failed order's number included (``order_numbers``, owner 2026-12-17).  ``d`` (this production's orders file) is no longer counted."""
    from motor_ai_sim.production import order_numbers
    return order_numbers.allocate(year)


@one_at_a_time
def make_order(die: str, config: str, who: str, list_name: str, bom_file: str, company_id: str, items: Any, order_qty: int,
               allowed: Optional[list] = None, motors: Any = None, notes: str = "", supplier_note: str = "", card: Optional[dict] = None,
               boards: Any = None) -> dict:
    """Validate, record the order and its PO draft; returns the stored order.  Raises ``OrderError``; a part that another order of this list still holds is
    refused with that order's number (one active order per BOM position, ``order_bom.active_orders``).  ``card`` = the confirmed card of the assistant
    ``{"id", "digest", "boards"?}``: its id stays in the order, so one card makes one order (``AlreadyMade``), and only what the card showed is written."""
    from motor_ai_sim.production import order_bom
    if card:
        made = order_of_card(die, config, card["id"])
        if made:
            raise AlreadyMade(made)
    company = chosen_supplier(company_id, allowed)              # an id outside the caller's set reads exactly like an unknown one
    n_motors = default_motors(order_qty, bool(list_name)) if motors is None else _whole(motors, 1, "The number of motors")
    lines = build_lines(die, config, list_name, bom_file, items, n_motors, boards=boards)
    if card and lines_digest(lines, card.get("boards") or ()) != card["digest"]:
        raise OrderError("card_changed", "The BOM or the drawings changed since the assistant showed this draft. Nothing was created; ask for it again.", status=409)
    order = {"id": models._new_id("ord"), "number": "", "created_at": models._now(), "created_by": who, "list": list_name, "status": "draft",
             "motors": n_motors, "notes": str(notes or "")[:2000], "supplier_note": str(supplier_note or "")[:2000], "supplier": {"id": company["id"], "name": company["name"]}, "lines": lines,
             "po": None, "history": [{"status": "draft", "at": models._now(), "by": who}], "attachments": [],
             "placed_at": None, "placed_by": None, "placed_on": None, **({"card": card["id"]} if card else {})}

    received = order_bom.received_total(die, config, {ln["part_id"] for ln in lines})

    def add(d):
        order_bom.refuse_second([_normal(o) for o in d.get("orders", []) if isinstance(o, dict)], received, list_name, lines)
        order["number"] = next_number(d)
        d.setdefault("orders", []).append(order)
    store.mutate_file(die, config, ORDERS_FILE, add)
    try:
        order["po"] = _po_draft(die, config, who, order) if company["id"] else None            # no manufacturer yet: no PO draft until one is set
    except (ValueError, KeyError, OSError) as exc:             # the Directory refused the PO draft: no order is left behind and the person gets the reason, not a 500
        def drop(d):
            d["orders"] = [o for o in d.get("orders", []) if o.get("id") != order["id"]]     # its number stays spent (never reused)
        store.mutate_file(die, config, ORDERS_FILE, drop)
        raise OrderError("po_failed", "The draft purchase order could not be saved in the Directory: %s" % str(exc)[:200], status=502) from None

    def keep_po(d):
        for o in d.get("orders", []):
            if o.get("id") == order["id"]:
                o["po"] = order["po"]
    store.mutate_file(die, config, ORDERS_FILE, keep_po)
    return order


def _po_draft(die: str, config: str, who: str, order: dict) -> dict:
    """The PO draft in the Directory: kind PO, status open, the lines with their quantities and NO amounts."""
    from motor_ai_sim.directory import service
    doc = service.add_document(order["supplier"]["id"], {
        "kind": "PO", "status": "open", "number": order.get("number") or "DRAFT-" + order["id"][-8:], "currency": "EUR", "total": 0.0,
        "lines": [{"description": "%s [%s]" % (ln["name"]["en"] or ln["name"]["zh"] or ln["part_id"], ln["part_id"]), "qty": ln["qty"],
                   "unit_price": 0.0, "amount": 0.0} for ln in order["lines"]],
        "terms": "Draft order from production %s / %s, order %s. No prices: the package is a download only." % (die, config, order["id"]),
    }, actor=who)
    return {"company_id": order["supplier"]["id"], "doc_id": doc["id"], "number": doc["number"]}


STATUS_ALIASES = {"placed": "ordered"}


def _normal(o: dict) -> dict:
    """An order as it is read: an older ``placed`` status is ``ordered``; fields added later have their defaults (the stored order is not rewritten)."""
    out = dict(o)
    out["status"] = STATUS_ALIASES.get(out.get("status"), out.get("status"))
    out.setdefault("motors", 1)
    out.setdefault("notes", "")                       # the INTERNAL note: never leaves the app
    out.setdefault("supplier_note", "")               # the note TO the supplier: goes into the order sheet and the mail
    out.setdefault("history", [])
    out.setdefault("attachments", [])
    out["lines"] = [{"qty_per_motor": ln.get("qty", 0), "spares": 0, "qty_computed": ln.get("qty", 0), "qty_edited": False, "motors": 1,
                     "production": {"die": "", "config": ""}, **ln} for ln in out.get("lines") or []]
    return out


def order_of_card(die: str, config: str, card_id: str) -> Optional[dict]:
    """The order that this card of the assistant made; None when it made none.  A draft deleted since is not made again."""
    doc = store.load_file(die, config, ORDERS_FILE) or {}
    if any(isinstance(e, dict) and e.get("card") == card_id for e in doc.get("deleted") or []):
        raise OrderError("card_deleted", "The draft made from this card was deleted. Ask for a new one.", status=409)
    return next((o for o in list_orders(die, config) if o.get("card") == card_id), None)


def list_orders(die: str, config: str) -> list[dict]:
    doc = store.load_file(die, config, ORDERS_FILE) or {}
    orders = [o for o in doc.get("orders", []) if isinstance(o, dict)]
    if any(not o.get("number") for o in orders):                    # orders made before the numbers existed get theirs once, in creation order
        def number(d):
            for o in d.get("orders", []):
                if isinstance(o, dict) and not o.get("number"):
                    o["number"] = next_number(d, int(str(o.get("created_at") or "")[:4] or 0) or None)
        store.mutate_file(die, config, ORDERS_FILE, number)
        orders = [o for o in (store.load_file(die, config, ORDERS_FILE) or {}).get("orders", []) if isinstance(o, dict)]
    return [_normal(o) for o in orders]


def get_order(die: str, config: str, order_id: str) -> Optional[dict]:
    return next((o for o in list_orders(die, config) if o.get("id") == order_id), None)


def summary(o: dict) -> dict:
    lines = o.get("lines") or []
    files = sum(len(v) for ln in lines for v in (ln.get("files") or {}).values())
    cats: dict = {}
    for ln in lines:
        cats[ln.get("category")] = cats.get(ln.get("category"), 0) + 1
    return {**{k: o.get(k) for k in ("id", "number", "created_at", "created_by", "list", "status", "supplier", "po", "motors", "placed_at", "placed_by",
                                     "placed_on", "cancelled_at", "cancel_reason", "paid_on")}, **({"shop_order": o["shop_order"]} if o.get("shop_order") else {}),
            "lines": len(lines), "pieces": sum(int(ln.get("qty") or 0) for ln in lines if not categories.is_service(ln.get("category"))), "categories": cats, "files": files, "has_package": files > 0}


def status_dates(o: dict) -> list[dict]:
    """When the order was placed, paid, cancelled or taken back, in order: ``[{"status", "at", "on"}]`` without the persons (``on`` = the day somebody typed).
    Empty for an order that was never placed; the drafts and the cancelling of a draft are not in it."""
    history = [h for h in o.get("history") or [] if isinstance(h, dict) and "quantities" not in h]        # a changed quantity repeats the status it was made in
    out: list[dict] = []
    if o.get("placed_at") and not any(STATUS_ALIASES.get(h.get("status"), h.get("status")) == "ordered" for h in history):
        out.append({"status": "ordered", "at": o["placed_at"], "on": o.get("placed_on")})          # placed before the history existed
    for h in history:
        status = STATUS_ALIASES.get(h.get("status"), h.get("status"))
        open_ = bool(out) and out[-1]["status"] not in ("withdrawn", "cancelled")
        if status == "ordered":
            out.append({"status": status, "at": h.get("at"), "on": h.get("ordered_on")})
        elif status in ("paid", "cancelled") and open_:
            out.append({"status": status, "at": h.get("at"), "on": h.get("paid_on")})
        elif status == "draft" and h.get("reverted_from") and open_:
            out.append({"status": "withdrawn", "at": h.get("at"), "on": None})
    return out


#: The procurement-row fields the "ordered" step writes (and a revert restores).
PLACED_FIELDS = ("supplier", "ordered_on", "qty_ordered", "po_number", "updated_by", "updated_at")


def side_of(who: str, production: dict) -> Optional[str]:
    """Whose order it is by the account that placed it: ``"us"`` (staff, or an agent account), ``"factory"`` (a producer: the role of the account, or its role in
    this production), ``None`` when neither can be said or the account does not exist any more.  Our own people are members of productions too, so the role of the
    account goes before the role in the production.  Accounts that cannot be read raise (503): that is not the same as an account that is gone."""
    from motor_ai_sim import auth, users
    email = str(who or "").strip().lower()
    try:
        account = users._load().get(email) if email else None
    except users.StoreUnavailable as e:
        raise json_store.StoreUnreadable("the accounts cannot be read") from e
    if not isinstance(account, dict):
        return None
    role = account.get("role")
    if account.get("kind") == "agent" or role in ("admin", "engineer"):
        return "us"
    if role == "oem":
        return "factory"
    if email in auth._ADMIN_EMAILS:
        return "us"
    return "factory" if models.is_member(email, production) == "oem" else None


def decide_sides(die: str, config: str) -> list[dict]:
    """The orders placed before the side was kept with them get it once, from the roles as they are now; returns the orders as they are read."""
    production = store.load_file(die, config, "production.json") or {}

    def put(d):
        for o in d.get("orders", []):
            if isinstance(o, dict) and o.get("status") != "draft" and "placed_side" not in o:
                o["placed_side"] = side_of(o.get("placed_by"), production)
    store.mutate_file(die, config, ORDERS_FILE, put)
    return list_orders(die, config)


@one_at_a_time
def mark_placed(die: str, config: str, order_id: str, who: str, ordered_on: Optional[str], shown: Optional[dict] = None) -> tuple[dict, list[dict]]:
    """The explicit "order placed" step: the supplier and the order date go to the procurement rows of the ordered parts (merged into the
    row, never replacing it), and the prices of its lines become the BOM prices (``order_bom``).  A part that was ordered and received before keeps its
    receipts: the line records how many were there (``received_before``) and the row's ordered quantity is the sum.  Returns
    ``(order, [{part_id, old, new}])``.  ``OrderError`` 409 when it was placed already, or when another placed order still holds one of its parts.
    ``shown``: the order as the person confirmed it; refused when the stored one says something else by now."""
    from motor_ai_sim.production import order_bom
    order = get_order(die, config, order_id)
    if order is None:
        raise OrderError("not_found", "Order not found.", status=404)
    if order.get("status") != "draft":
        raise OrderError("already_placed", "Only a draft can be marked as ordered.", status=409)
    if shown is not None and any(order.get(k) != shown.get(k) for k in ("lines", "motors", "supplier", "supplier_note")):
        raise OrderError("stale_preview", "The order changed since the preview; open the window again.", status=409)
    if not (order.get("supplier") or {}).get("id"):
        raise OrderError("no_supplier", "Choose the manufacturer of this order before it is marked as ordered.", status=409)
    from motor_ai_sim.production import board_sets
    questions = board_sets.open_questions(die, config, order)
    if questions:
        raise board_sets.refusal(questions)
    day = ordered_on or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    models.validate_iso_date(day, "ordered_on")
    ids = {ln["part_id"] for ln in order["lines"]}
    every = list_orders(die, config)
    order_bom.refuse_second(every, order_bom.received_total(die, config, ids), order.get("list") or "", order["lines"], order_id, order_bom.PLACED)
    stamp = models._now()
    side = side_of(who, store.load_file(die, config, "production.json") or {})
    changes: list[dict] = []
    written: list[dict] = []
    before: dict[str, float] = {}
    again = {ln["part_id"] for o in every if o.get("placed_at") and (o.get("list") or "") == (order.get("list") or "") for ln in o["lines"]} & ids

    def put(d):
        rows = d.setdefault("rows", [])
        for ln in order["lines"]:
            idx = next((i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("part_id") == ln["part_id"]), None)
            old = dict(rows[idx]) if idx is not None else {}
            receipts = [x for x in old.get("receipts") or [] if isinstance(x, dict)]
            # ordered again: the receipts of the earlier order stay in the row, so its order date stays the first one
            got = (sum(float(x.get("qty") or 0) for x in receipts) if receipts else float(old.get("qty_received") or 0)) if ln["part_id"] in again else 0.0
            before[ln["part_id"]] = got
            first = min([day, *(str(x) for x in (old.get("ordered_on"), old.get("received_on"), *(r.get("date") for r in receipts)) if x)]) if got > 0 else day
            row = models.normalize_procurement_line({**old, "part_id": ln["part_id"], "supplier": order["supplier"]["name"], "ordered_on": first,
                                                     "qty_ordered": ln["qty"] + (int(got) if got == int(got) else got), "po_number": order.get("number") or old.get("po_number", "")})
            row["updated_by"], row["updated_at"] = who, stamp
            if idx is None:
                rows.append(row)
            else:
                rows[idx] = row
            changes.append({"part_id": ln["part_id"], "old": {k: old.get(k) for k in ("supplier", "ordered_on", "qty_ordered")},
                            "new": {k: row.get(k) for k in ("supplier", "ordered_on", "qty_ordered")}})
            # what this step wrote, exactly, so that a mistaken "ordered" can be reverted to the byte (order_flow.revert_to_draft)
            written.append({"part_id": ln["part_id"], "existed": idx is not None,
                            "old": {k: old.get(k) for k in PLACED_FIELDS}, "new": {k: row.get(k) for k in PLACED_FIELDS},
                            "old_row": dict(old) if idx is not None else None, "new_row": dict(row)})
    store.mutate_file(die, config, "procurement.json", put)

    def done(d):
        for o in d.get("orders", []):
            if o.get("id") == order_id:
                o["status"], o["placed_at"], o["placed_by"], o["placed_on"] = "ordered", stamp, who, day
                o["placed_side"] = side                            # kept with the order: a role that changes later does not turn it round
                o["placed_changes"] = written
                for ln in o.get("lines") or []:
                    ln["received_before"] = before.get(ln["part_id"], 0.0)
                o.setdefault("history", []).append({"status": "ordered", "at": stamp, "by": who, "ordered_on": day})
    store.mutate_file(die, config, ORDERS_FILE, done)
    placed = get_order(die, config, order_id)
    order_bom.link_order(die, config, placed, None, who, "placed")
    return placed, changes


# ── the two downloads ────────────────────────────────────────────────────────

def _both(pair: dict) -> str:
    en, zh = pair.get("en", ""), pair.get("zh", "")
    return en if en == zh or not zh else (zh if not en else "%s\n%s" % (en, zh))


def unit_words(product_type: str = "motor") -> dict:
    """What an order counts: motors for a motor production, neutral "units 套" for any other product (a controller, an electronics board): the order sheet and the mail use these."""
    if product_type == "motor":
        return {"en": "motors", "en_one": "motor", "zh": "台电机", "head_total": "Motors 台数", "head_per": "Per motor 每台"}
    return {"en": "units", "en_one": "unit", "zh": "套", "head_total": "Units 套数", "head_per": "Per unit 每套"}


def count_text(n: Any, product_type: str = "motor") -> dict:
    """"1 motor" / "10 motors" (English singular for one; Chinese has no plural): the count of an order in the mail, its subject and its message."""
    w = unit_words(product_type)
    try:
        one = int(n) == 1
    except (TypeError, ValueError):
        one = False
    return {"en": "%s %s" % (n, w["en_one"] if one else w["en"]), "zh": "%s %s" % (n, w["zh"])}


def build_xlsx(order: dict, production_title: str = "", product_type: str = "motor") -> bytes:
    """The order list, bilingual (English / Chinese).  No price, cost or amount column or cell."""
    words = unit_words(product_type)
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from motor_ai_sim.production.bom_xlsx import PER_ORDER_TEXT
    from motor_ai_sim.spreadsheet_text import force_text_cells

    cat = {c["id"]: c for c in categories.CATEGORIES}
    wb = Workbook()
    ws = wb.active
    ws.title = "Order 订单"
    ws.append(["Order list 订货清单", production_title[:200]])
    ws.append(["Manufacturer 制造商", order["supplier"]["name"] or "Not chosen yet 尚未选定"])
    ws.append(["Order no. 订单号", order.get("number") or order["id"], "Date 日期", str(order["created_at"])[:10], words["head_total"], order.get("motors", 1)])
    if str(order.get("supplier_note") or "").strip():
        ws.append(["Note to supplier 给供应商的备注", str(order["supplier_note"]).strip()])
    ws.append([])
    head = ["No. 序号", "Part 零件", "Category 类别", "Material 材料", "Coating 涂层", "Magnetisation 充磁方向", words["head_per"], words["head_total"], "Spares 备品", "Total 合计", "Revision 版本",
            "Drawing 图纸", "STEP 3D模型", "DXF 切割文件", "Notes / spec 备注/规格"]
    ws.append(head)
    head_row = ws.max_row                                       # 5, or 6 when the order has a note to the supplier
    for c in ws[head_row]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="E5E7EB")
        c.alignment = Alignment(wrap_text=True, vertical="top")
    from motor_ai_sim.production import board_sets
    for ln in order["lines"]:
        f = ln.get("files") or {}
        c = cat.get(ln["category"]) or cat["other"]
        pdf = "; ".join(x["name"] for x in f.get("pdf", []))
        per, motors = (PER_ORDER_TEXT, "") if ln.get("per_order") else (ln.get("qty_per_motor", ""), ln.get("motors", ""))      # a fixed quantity, not 0 x motors
        ws.append(["%02d" % ln["position"], _both(ln["name"]), "%s / %s" % (c["en"], c["zh"]), _both(ln["material"]), _both(ln["coating"]),
                   ln.get("magnetisation", ""), per, motors, ln.get("spares", 0), ln["qty"], ln["revision"],
                   ("%s (rev %s)" % (pdf, ln["revision"])) if pdf else "", "; ".join(x["name"] for x in f.get("step", [])),
                   "; ".join(x["name"] for x in f.get("dxf", [])), "\n".join(x for x in (board_sets.sheet_text(ln), _both(ln["spec"])) if x)])
    for row in ws.iter_rows(min_row=head_row + 1):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    nest = order.get("nesting")
    if nest:                                                   # one line per nesting (owner 2026-11-30): sheet, used length, utilisation, gap, parts
        wn = wb.create_sheet("Nesting 套料")
        wn.append(["Laser nesting 激光套料", "Status 状态", {"ready": "ready 就绪", "queued": "queued 排队", "running": "running 进行中", "failed": "failed 失败", "blocked": "blocked 受阻"}.get(nest.get("status"), str(nest.get("status")))])
        wn.append([])
        wn.append(["Material 材料", "Thickness 厚度 mm", "Sheet width 板宽 mm", "Used length 用料长度 mm", "Utilisation 利用率 %", "Gap 间隙 mm", "Parts 件数", "DXF"])
        for c in wn[3]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="E5E7EB")
        for g in nest.get("groups") or []:
            wn.append([g["material"], g["thickness_mm"], g["width_mm"], g["length_mm"], round(100.0 * g["utilisation"], 1), g["gap_mm"], g["parts"], g["files"]["dxf"]["name"]])
        for h in nest.get("held") or []:
            wn.append([h["material"], h["thickness_mm"], "", "", "", "", "", "held 暂缓: " + "; ".join(h["reasons"])[:300]])
        for f in nest.get("failed") or []:
            wn.append([f["key"], "", "", "", "", "", "", "failed 失败: " + f["message"][:200]])
        for b in nest.get("blocked") or []:
            wn.append([b["name"], "", "", "", "", "", "", "blocked 受阻: " + b["message"][:200]])
        for col, width in zip("ABCDEFGH", (28, 14, 14, 16, 14, 12, 10, 60)):
            wn.column_dimensions[col].width = width
        force_text_cells(wn)
    for col, width in zip("ABCDEFGHIJKLMNO", (22, 34, 24, 22, 22, 18, 10, 9, 9, 10, 10, 34, 30, 30, 40)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A%d" % (head_row + 1)
    force_text_cells(ws)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def zip_label(name: str) -> str:
    """A part name as a folder / file stem of the ZIP: a slash or a backslash INSIDE the name becomes ``-`` (the text before it is kept - ``Shaft / hub``
    is ``Shaft - hub``, not ``hub``), the characters a file system refuses are dropped, trailing dots and spaces are cut."""
    from motor_ai_sim.production import routes as R
    flat = " ".join(str(name or "").replace("\\", "/").replace("/", " - ").split()).replace(" -  - ", " - ")
    return R._zip_component(flat, "part")


def package_files(die: str, config: str, order: dict) -> list[dict]:
    """The files of the package in ZIP order: ``{"arcname", "path", "file_id", "name", "sha256", "part_id", "role"}``.  ``OrderError`` 409 when a file
    is gone or changed since the order was made."""
    from motor_ai_sim.production import board_sets
    from motor_ai_sim.production import routes as R
    used: set = set()
    out = []
    label = {"pdf": "drawing", "step": "model", "dxf": "cut"}
    for ln in order["lines"]:
        part = ln["name"]["en"] or ln["name"]["zh"] or ln["part_id"]
        stem = "%02d_%s" % (ln["position"], zip_label(part))
        for kind in ("pdf", "step", "dxf", *board_sets.ROLES):
            for f in (ln.get("files") or {}).get(kind, []):
                path = store.read_uploaded_file(die, config, f["file_id"])
                if path is None or _sha(path) != f["sha256"]:
                    raise OrderError("file_changed", "A file of this order changed or is gone since the order was made; make a new order.", status=409)
                if kind in label:
                    ext = Path(f["name"]).suffix.lower() or {"pdf": ".pdf", "step": ".step", "dxf": ".dxf"}[kind]
                    base = "%s_%s%s" % (stem, label[kind] + (("_rev" + ln["revision"]) if kind == "pdf" and ln["revision"] else ""), ext)
                else:
                    base = f["name"]                                  # the files of a board keep their own names: they are what the shop gets, and what is compared
                arc = R._unique_zip_name(stem, base, used)
                out.append({"arcname": arc, "path": path, "file_id": f["file_id"], "name": f["name"], "sha256": f["sha256"], "part_id": ln["part_id"], "role": kind})
    from motor_ai_sim.production import order_nesting
    return out + order_nesting.package_entries(die, config, order)                   # a READY laser nesting rides in the same ZIP


def build_zip(files: list[dict], dest: Path) -> int:
    """Write the package to ``dest``; ``OrderError`` 413 over the size limit.  Returns its size."""
    total = sum(Path(f["path"]).stat().st_size for f in files)
    if total > MAX_ZIP_BYTES:
        raise OrderError("too_large", "The package is larger than %d MB; order fewer parts at a time." % (MAX_ZIP_BYTES // (1024 * 1024)), status=413)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f["path"], f["arcname"])
    return dest.stat().st_size


@one_at_a_time
def cancel_order(die: str, config: str, order_id: str, who: str, reason: str = "") -> dict:
    """Cancel an order (never deleted).  A draft is cancelled freely; an ordered or paid one only with a reason.  The PO draft in the Directory is
    marked cancelled.  What the order wrote into the procurement rows stays (supplier, order date, quantity): no silent rollback; the order shows
    cancelled with the reason and the audit has the row.  Its price stays in the BOM as the last known one and can be edited there again (``order_bom.release``)."""
    order = get_order(die, config, order_id)
    if order is None:
        raise OrderError("not_found", "Order not found.", status=404)
    if order["status"] == "cancelled":
        raise OrderError("already_cancelled", "This order is already cancelled.", status=409)
    reason = " ".join(str(reason or "").split())[:500]
    if order["status"] != "draft" and len(reason) < 3:
        raise OrderError("reason_required", "An order that was already placed is cancelled only with a reason.")
    po = order.get("po") or {}
    if po.get("company_id") and po.get("doc_id"):
        from motor_ai_sim.directory import service
        service.update_document(po["company_id"], po["doc_id"], {"status": "cancelled"}, actor=who)
    stamp = models._now()

    def done(d):
        for o in d.get("orders", []):
            if o.get("id") == order_id:
                o["status"], o["cancelled_at"], o["cancelled_by"], o["cancel_reason"] = "cancelled", stamp, who, reason
                o.setdefault("history", []).append({"status": "cancelled", "at": stamp, "by": who, "reason": reason})
    store.mutate_file(die, config, ORDERS_FILE, done)
    if order["status"] != "draft":
        from motor_ai_sim.production import order_bom
        order_bom.release(die, config, order, who, "cancelled")
    return get_order(die, config, order_id)
