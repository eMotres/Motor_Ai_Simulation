"""Routes of the supplier quotes (``offers.py``) and of the scoped supplier's "My parts" (owner 2026-12-15, TASK_oem_category_scope_and_quotes
PR B).  Mounted by ``api.py`` next to the production router.

* ``…/offers/mine…``: the category-scoped supplier's own quotes for his parts (``scope.py``; the routes are in ``scope.SCOPED_ROUTES``) and
  for every line of the placed orders of his own company (owner 2026-12-16), also a line outside his categories - only the quote opens for
  such a part, its files, threads and BOM row stay hidden;
* ``…/offers/orders``: those orders, all lines, no price of ours, each line with his quote state;
* ``…/offers`` and ``…/offers/{id}/…``: our side - admins, the production's owner and the holder of the orders-and-prices right see every
  quote and copy one into the cost row; an engineer without the right sees only whether a part is quoted (prices are owner-only);
* ``/api/production/my-parts`` (+ ``.zip``): every production where the caller is a scoped supplier, his parts with files and his quote
  state, behind the NDA gate."""
from __future__ import annotations

import datetime as _dt
import io
import re
import zipfile
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from motor_ai_sim.production import access, costs_write, models, offers, scope, store

router = APIRouter(prefix="/api/production", tags=["production"])


def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def _supplier(request: Request, die: str, config: str):
    """(user, production, scope) of a category-scoped supplier behind the NDA gate; 404 for anybody else."""
    user, production = access.require_member_with_full_view(request, die, config)
    sc = scope.for_request(user, production, die, config)
    if sc is None:
        raise scope.not_found()
    return user, production, sc


def _order_parts(die: str, config: str, production: dict, email: str) -> Dict[str, dict]:
    """``{part_id: line}`` of the placed orders of his own company (``scope.member_company``); the first order naming a part wins."""
    out: Dict[str, dict] = {}
    for o in scope.own_orders(die, config, scope.member_company(email, production)):
        for ln in o.get("lines") or []:
            if isinstance(ln, dict) and ln.get("part_id"):
                out.setdefault(str(ln["part_id"]), ln)
    return out


def _may_quote(die: str, config: str, production: dict, email: str, sc: scope.Scope, part_id: str) -> bool:
    """A part of his categories, or a line of one of his own placed orders (a bought part ordered from him is priced by him too)."""
    return sc.has_part(part_id) or (bool(part_id) and str(part_id) in _order_parts(die, config, production, email))


def _part_row(p: dict, bom: Dict[str, dict], order_qty: int) -> Dict[str, Any]:
    row = bom.get(str(p.get("id"))) or {}
    per = 0 if models.is_per_order(row) else max(0, int(row.get("qty_per_motor") or 1)) if row else None
    return {"id": p.get("id"), "name": p.get("name"), "number": p.get("number") or p.get("part_number"), "revision": p.get("revision"),
            "material": p.get("material_i18n") or p.get("material"), "finish": p.get("spec_i18n") or p.get("spec"),
            "qty_per_motor": per, "order_total": (per * order_qty) if per else (int(row.get("order_total") or 0) or None)}


@router.get("/{die}/{config}/offers/mine")
def my_offers(request: Request, die: str, config: str):
    user, production, sc = _supplier(request, die, config)
    key = offers.supplier_key(_email(user))
    bom = {str(r.get("part_id")): r for r in store.load_file(die, config, "bom.json").get("rows", []) if isinstance(r, dict)}
    qty = int(production.get("order_quantity") or 0)
    mine = {o["part_id"]: offers.supplier_view(o) for o in offers.mine(die, config, key)}
    ordered = _order_parts(die, config, production, _email(user))
    # a line of his own placed order, also an assembly ordered from him (review of #1181: it is counted as unpriced, so he must be able to price it)
    extra = [p for p in sc.all_parts if str(p.get("id")) in ordered and str(p.get("id")) not in sc.part_ids]
    return {"currencies": list(offers.CURRENCIES), "order_quantity": qty,
            "parts": [{**_part_row(p, bom, qty), "offer": mine.get(str(p.get("id"))), "state": offers.state(mine.get(str(p.get("id")))),
                       **({"from_order": True} if p in extra else {})}
                      for p in [q for q in sc.parts if q.get("kind") != "assembly"] + extra]}


@router.put("/{die}/{config}/offers/mine/{part_id}")
async def put_my_offer(request: Request, die: str, config: str, part_id: str):
    user, production, sc = _supplier(request, die, config)
    if not _may_quote(die, config, production, _email(user), sc, part_id):
        raise scope.not_found()
    try:
        values = offers.clean(await request.json())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    rec = offers.put(die, config, part_id, offers.supplier_key(_email(user)), _email(user), values)
    store.append_audit(die, config, models.audit_entry(_email(user), "update", "offer", str(rec.get("id")), {"part_id": part_id}))
    return offers.supplier_view(rec)                            # his draft: nothing goes into an order before he submits it (order_quotes.py)


@router.delete("/{die}/{config}/offers/mine/{part_id}")
def delete_my_offer(request: Request, die: str, config: str, part_id: str):
    user, production, sc = _supplier(request, die, config)
    if not _may_quote(die, config, production, _email(user), sc, part_id) or not offers.delete(die, config, part_id, offers.supplier_key(_email(user)), _email(user)):
        raise scope.not_found()
    store.append_audit(die, config, models.audit_entry(_email(user), "delete", "offer", part_id, {}))
    return {"ok": True}


@router.post("/{die}/{config}/offers/mine/{part_id}/file")
async def upload_my_offer_file(request: Request, die: str, config: str, part_id: str):
    """His quotation file (PDF, sheet, picture) on his quote of this part.  Stored with the production's files but listed nowhere else:
    only he and our side reach it, through these routes."""
    from motor_ai_sim.production.routes import _check_upload_length, _store_upload
    user, production, sc = _supplier(request, die, config)
    key = offers.supplier_key(_email(user))
    if not _may_quote(die, config, production, _email(user), sc, part_id) or not any(o.get("part_id") == part_id for o in offers.mine(die, config, key)):
        raise scope.not_found()
    _check_upload_length(request, user)
    form = await request.form()
    uploaded = form.get("file")
    if uploaded is None or isinstance(uploaded, str):
        raise HTTPException(status_code=400, detail="No file uploaded")
    file_id = await _store_upload(user, die, config, uploaded)
    rec = offers.set_file(die, config, part_id, key, _email(user), file_id, str(uploaded.filename or "quotation")[:180])
    store.append_audit(die, config, models.audit_entry(_email(user), "upload", "offer_file", part_id, {"file_id": file_id}))
    return offers.supplier_view(rec or {})


def _file_response(die: str, config: str, f: Optional[dict], request: Optional[Request] = None, user: Optional[dict] = None) -> Response:
    path = store.read_uploaded_file(die, config, str((f or {}).get("file_id") or ""))
    if path is None:
        raise HTTPException(status_code=404, detail="File not found")
    name = str((f or {}).get("name") or "quotation")
    if request is not None and user is not None:              # traced like every production file read (download log + audit)
        from motor_ai_sim.production.routes import _trace_file_read
        _trace_file_read(request, user, die, config, str(f["file_id"]), name, path.read_bytes(), "offer_file")
    safe = re.sub(r"[^A-Za-z0-9_.\-]+", "_", name) or "quotation"
    return Response(content=path.read_bytes(), media_type="application/octet-stream",
                    headers={"Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (safe, quote(name)), "Cache-Control": "no-store"})


@router.get("/{die}/{config}/offers/mine/{part_id}/file")
def my_offer_file(request: Request, die: str, config: str, part_id: str):
    user, production, sc = _supplier(request, die, config)
    o = next((o for o in offers.mine(die, config, offers.supplier_key(_email(user))) if o.get("part_id") == part_id), None)
    if not _may_quote(die, config, production, _email(user), sc, part_id) or o is None:
        raise scope.not_found()
    return _file_response(die, config, o.get("file"), request, user)


#: what a supplier reads of an order line: names, numbers and quantities, never a price, a cost source, a file hash or our internal note
ORDER_LINE_KEYS = ("part_id", "position", "name", "material", "spec", "coating", "revision", "qty")


def supplier_orders(die: str, config: str, production: dict, email: str, today: Optional[str] = None) -> List[Dict[str, Any]]:
    """His company's placed orders as he reads them: number, state, date, motors, the note TO the supplier and every line with his quote
    state.  An explicit projection: no price, no internal note, no other member, no file hash."""
    today = today or _dt.date.today().isoformat()
    mine = {o["part_id"]: o for o in offers.mine(die, config, offers.supplier_key(email))}
    out = []
    from motor_ai_sim.production import order_quotes
    for o in scope.own_orders(die, config, scope.member_company(email, production)):
        now = {r["part_id"]: r for r in order_quotes.lines_now(die, config, production, o, today)}
        lines = []
        for ln in o.get("lines") or []:
            if not isinstance(ln, dict):
                continue
            r = now.get(str(ln.get("part_id"))) or {}
            # HIS numbers only: his price now for this line, what he submitted last, whether it is waiting for his submit
            lines.append({**{k: ln.get(k) for k in ORDER_LINE_KEYS}, "state": offers.state(mine.get(str(ln.get("part_id"))), today),
                          "price_now": r.get("now"), "no_price": r.get("reason"), "submitted": r.get("submitted"), "pending": bool(r.get("pending"))})
        sub = order_quotes.last_submit(die, config, o["id"])
        out.append({"id": o.get("id"), "number": o.get("number"), "status": o.get("status"), "placed_on": o.get("placed_on"),
                    "motors": o.get("motors"), "supplier_note": o.get("supplier_note") or "", "lines": lines,
                    "unpriced": sum(1 for ln in lines if ln["state"] != "quoted"),
                    "pending": sum(1 for ln in lines if ln["pending"]), "submitted_at": sub.get("at")})
    return out


@router.get("/{die}/{config}/offers/orders")
def my_orders(request: Request, die: str, config: str):
    """The placed orders of his own company in this production, all lines (also a part outside his categories), each with his quote state;
    ``unpriced`` = lines still without a valid quote.  None of our prices."""
    user, production, _sc = _supplier(request, die, config)
    return {"orders": supplier_orders(die, config, production, _email(user))}


@router.post("/{die}/{config}/offers/orders/{order_id}/submit")
def submit_my_prices(request: Request, die: str, config: str, order_id: str):
    """"Submit prices" / "Submit again" (owner 2026-12-16): his current quotes go into THIS order of his company in one step, and our side
    gets one mail (production/order_quotes.py).  Only an order placed with his company; 404 for any other."""
    user, production, _sc = _supplier(request, die, config)
    return _do_submit(die, config, user, production, _own_order(die, config, user, production, order_id))


def _own_order(die: str, config: str, user: dict, production: dict, order_id: str) -> dict:
    """A placed order of his company (404 for anything else)."""
    order = next((o for o in scope.own_orders(die, config, scope.member_company(_email(user), production)) if o.get("id") == order_id), None)
    if order is None:
        raise scope.not_found()
    return order


def _do_submit(die: str, config: str, user: dict, production: dict, order: dict) -> dict:
    from motor_ai_sim.production import order_quotes
    order_id = order["id"]
    try:
        res = order_quotes.submit(die, config, production, order, _email(user))
    except order_quotes.SubmitError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    for c in res["changes"]:
        store.append_audit(die, config, models.audit_entry(_email(user), "update", "order_price", c["part_id"],
                                                           {"order_id": order_id, "old": c["old"], "new": c["new"], "source": "quote"}))
    store.append_audit(die, config, models.audit_entry(_email(user), "submit", "supplier_prices", order_id,
                                                       {"changes": len(res["changes"]), "kept": len(res["kept"]), "without": len(res["without"]),
                                                        "mail": res["mail"].get("result")}))
    # his answer: which lines took his price and which have none - nothing about a price of ours (a line that kept ours is just not "changed")
    return {"submitted_at": res["at"], "changed": [c["part_id"] for c in res["changes"]],
            "without": [{"part_id": w["part_id"], "reason": w["reason"]} for w in res["without"]],
            "orders": supplier_orders(die, config, production, _email(user))}


# ── his quotation FILE for one order: the site agent proposes, he checks, saves and submits (production/quote_import.py) ──────

@router.post("/{die}/{config}/offers/orders/{order_id}/quotation")
async def import_my_quotation(request: Request, die: str, config: str, order_id: str):
    """One PDF, picture or xlsx for this order of his company: stored as a quotation file, read by the site agent into a proposal per order
    line.  Nothing is saved into his prices or the order here."""
    from fastapi.concurrency import run_in_threadpool
    from motor_ai_sim.production import quote_import as QI
    from motor_ai_sim.production.routes import _check_upload_length, _store_upload
    user, production, _sc = _supplier(request, die, config)
    order = _own_order(die, config, user, production, order_id)
    _check_upload_length(request, user)
    form = await request.form()
    uploaded = form.get("file")
    if uploaded is None or isinstance(uploaded, str):
        raise HTTPException(status_code=400, detail="No file uploaded")
    try:
        QI._check_caps(die, config, order_id, _dt.datetime.now().timestamp(), QI._who(order, _email(user)))
    except QI.ImportError_ as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    file_id = await _store_upload(user, die, config, uploaded)
    QI.register_file(die, config, file_id)
    path = store.read_uploaded_file(die, config, file_id)
    data = path.read_bytes() if path is not None else b""
    try:
        rec = await run_in_threadpool(QI.read, die, config, order, _email(user), file_id, str(uploaded.filename or "quotation"), data)
    except QI.ImportError_ as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    store.append_audit(die, config, models.audit_entry(_email(user), "upload", "quotation_import", rec["id"],
                                                       {"order_id": order_id, "file_id": file_id, "status": rec["status"], "lines": len(rec.get("lines") or [])}))
    return QI.view(rec)


@router.get("/{die}/{config}/offers/orders/{order_id}/quotation")
def my_quotation_import(request: Request, die: str, config: str, order_id: str):
    """His latest read quotation of this order (the proposal he has not saved, or what he saved), or null."""
    from motor_ai_sim.production import quote_import as QI
    user, production, _sc = _supplier(request, die, config)
    _own_order(die, config, user, production, order_id)
    return {"import": QI.view(QI.latest_for(die, config, order_id, _email(user)))}


@router.post("/{die}/{config}/offers/orders/{order_id}/quotation/{import_id}/accept")
async def accept_my_quotation(request: Request, die: str, config: str, order_id: str, import_id: str):
    """Body ``{"lines": {part_id: quote values}, "submit": bool}``: the ticked lines become HIS quotes (a draft); with ``submit`` the order
    then takes his prices and our side gets one mail (the same step as Submit prices)."""
    from motor_ai_sim.production import quote_import as QI
    user, production, _sc = _supplier(request, die, config)
    order = _own_order(die, config, user, production, order_id)
    rec = QI.get(die, config, import_id)
    if rec is None or rec.get("order_id") != order_id or not QI.visible_to_supplier(rec, _email(user)) or rec.get("status") != "ready":
        raise scope.not_found()
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    try:
        saved = QI.accept(die, config, rec, _email(user), body.get("lines"))
    except QI.ImportError_ as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    for pid in saved:
        store.append_audit(die, config, models.audit_entry(_email(user), "update", "offer", pid, {"part_id": pid, "from_import": import_id}))
    if body.get("submit") is True:
        out = _do_submit(die, config, user, production, _order_now(die, config, order_id) or order)
        return {**out, "saved": saved}
    return {"saved": saved, "orders": supplier_orders(die, config, production, _email(user))}


def _order_now(die: str, config: str, order_id: str) -> Optional[dict]:
    from motor_ai_sim.production import order as O
    return O.get_order(die, config, order_id)


@router.get("/{die}/{config}/offers/orders/{order_id}/quotation/{import_id}/file")
def my_quotation_file(request: Request, die: str, config: str, order_id: str, import_id: str):
    """The quotation file he uploaded for this order (his own only)."""
    from motor_ai_sim.production import quote_import as QI
    user, production, _sc = _supplier(request, die, config)
    _own_order(die, config, user, production, order_id)
    rec = QI.get(die, config, import_id)
    if rec is None or rec.get("order_id") != order_id or not QI.visible_to_supplier(rec, _email(user)):
        raise scope.not_found()
    return _file_response(die, config, {"file_id": rec["file_id"], "name": rec.get("name")}, request, user)


@router.get("/{die}/{config}/orders/{order_id}/quotations")
def order_quotations(request: Request, die: str, config: str, order_id: str):
    """Our side (who sees order prices): the quotation files suppliers read for this order, with what each proposed and what he saved."""
    from motor_ai_sim.production import quote_import as QI
    user, production = access.require_member_with_full_view(request, die, config)
    if not access.can_see_order_prices(user, production):
        raise scope.not_found()
    return {"imports": [{**QI.view(x), "supplier": x.get("supplier"), "uploaded_by": x.get("uploaded_by")}
                        for x in QI.imports_of(die, config) if x.get("order_id") == order_id],
            "next": QI.OUR_UPLOAD_NEXT, "can_upload": _may_upload_ours(user, production)}


def _may_upload_ours(user: dict, production: dict) -> bool:
    """Our side uploads a supplier's file: the price right, never a factory member, never an agent account."""
    from motor_ai_sim.production import order_place
    return access.can_order_and_price(user, production) and access.is_member(_email(user), production) != "oem" and not order_place.is_agent(user)


@router.post("/{die}/{config}/orders/{order_id}/quotations")
async def upload_supplier_quotation(request: Request, die: str, config: str, order_id: str):
    """Our side uploads a supplier's quotation file (one he mailed) on a placed order: the same reader and caps as his own upload; the
    proposal is stored against the order, marked as uploaded by us.  Nothing goes into a price here."""
    from fastapi.concurrency import run_in_threadpool
    from motor_ai_sim.production import order as O, quote_import as QI
    from motor_ai_sim.production.routes import _check_upload_length, _store_upload
    user, production = access.require_member_with_full_view(request, die, config)
    if not _may_upload_ours(user, production):
        raise scope.not_found()
    order = O.get_order(die, config, order_id)
    if order is None or order.get("status") not in scope.SUPPLIER_ORDER_STATES or not (order.get("supplier") or {}).get("id"):
        raise HTTPException(status_code=409, detail={"code": "not_placed", "message": "Only a placed order with a supplier takes a supplier's quotation."})
    _check_upload_length(request, user)
    form = await request.form()
    uploaded = form.get("file")
    if uploaded is None or isinstance(uploaded, str):
        raise HTTPException(status_code=400, detail="No file uploaded")
    try:
        QI._check_caps(die, config, order_id, _dt.datetime.now().timestamp(), QI._who(order, ""))
    except QI.ImportError_ as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    file_id = await _store_upload(user, die, config, uploaded)
    QI.register_file(die, config, file_id)
    path = store.read_uploaded_file(die, config, file_id)
    try:
        rec = await run_in_threadpool(QI.read, die, config, order, "", file_id, str(uploaded.filename or "quotation"),
                                      path.read_bytes() if path is not None else b"", None, None, _email(user))
    except QI.ImportError_ as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    store.append_audit(die, config, models.audit_entry(_email(user), "upload", "quotation_import", rec["id"],
                                                       {"order_id": order_id, "file_id": file_id, "status": rec["status"], "by_us": True}))
    return {**QI.view(rec), "uploaded_by": rec.get("uploaded_by"), "next": QI.OUR_UPLOAD_NEXT}


@router.post("/{die}/{config}/orders/{order_id}/quotations/{import_id}/confirm")
async def confirm_supplier_quotation(request: Request, die: str, config: str, order_id: str, import_id: str):
    """Our person enters the prices read from a supplier's file into the order - only when the owner chose that our side confirms
    (``quote_import.OUR_UPLOAD_NEXT == "ours"``); 409 ``waiting_for_decision`` until then, ``supplier_confirms`` when it is his step.
    Body ``{"lines": {part_id: quote values}}``."""
    from motor_ai_sim.production import order as O, order_quotes, quote_import as QI
    user, production = access.require_member_with_full_view(request, die, config)
    if not _may_upload_ours(user, production):
        raise scope.not_found()
    if QI.OUR_UPLOAD_NEXT != "ours":
        code = "supplier_confirms" if QI.OUR_UPLOAD_NEXT == "supplier" else "waiting_for_decision"
        raise HTTPException(status_code=409, detail={"code": code, "message": "The supplier checks and submits these prices himself." if code == "supplier_confirms"
                                                     else "Who confirms prices read from a supplier's file is not decided yet."})
    order = O.get_order(die, config, order_id)
    rec = QI.get(die, config, import_id)
    if order is None or rec is None or rec.get("order_id") != order_id or not rec.get("uploaded_by") or rec.get("status") != "ready":
        raise scope.not_found()
    try:
        body = await request.json()
    except ValueError:
        body = {}
    picks = (body or {}).get("lines") if isinstance(body, dict) else None
    lines = {ln["part_id"]: ln for ln in rec.get("lines") or []}
    if not isinstance(picks, dict) or not picks or any(pid not in lines for pid in picks):
        raise HTTPException(status_code=422, detail={"code": "bad_lines", "message": "Tick lines of this quotation's proposal."})
    try:
        clean = {pid: offers.clean(v if isinstance(v, dict) else (lines[pid].get("values") or {})) for pid, v in picks.items()}
        res = order_quotes.apply_file(die, config, production, order, rec, clean, _email(user))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "bad_values", "message": str(exc)})
    except order_quotes.SubmitError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    for c in res["changes"]:
        store.append_audit(die, config, models.audit_entry(_email(user), "update", "order_price", c["part_id"],
                                                           {"order_id": order_id, "old": c["old"], "new": c["new"], "source": "supplier_file", "import_id": import_id}))
    return {"changed": [c["part_id"] for c in res["changes"]], "without": res["without"], "mail": res["mail"].get("result")}


@router.get("/{die}/{config}/orders/{order_id}/quotations/{import_id}/file")
def order_quotation_file(request: Request, die: str, config: str, order_id: str, import_id: str):
    from motor_ai_sim.production import quote_import as QI
    user, production = access.require_member_with_full_view(request, die, config)
    rec = QI.get(die, config, import_id)
    if not access.can_see_order_prices(user, production) or rec is None or rec.get("order_id") != order_id:
        raise scope.not_found()
    return _file_response(die, config, {"file_id": rec["file_id"], "name": rec.get("name")}, request, user)


# ── our side ────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _sees_prices(user: dict, production: dict) -> bool:
    """Admins, the production's owner and the holder of the orders-and-prices right (``access.can_order_and_price``)."""
    return access.can_order_and_price(user, production)


@router.get("/{die}/{config}/offers")
def all_offers(request: Request, die: str, config: str):
    """Every quote of the production per part, side by side, with its change log (prices: owner, admins, the right's holder).  An editor
    without the right gets the quote STATE per part only, no number and no supplier."""
    user, production = access.require_member_with_full_view(request, die, config)
    full = _sees_prices(user, production)
    if not full and not access.can_edit(_email(user), production, access.is_admin(user)):
        raise scope.not_found()
    data = offers.load(die, config)
    quoted = {str(o.get("part_id")) for o in data["offers"]}
    # an assembly is listed only when a supplier quoted it (an assembly line of his order, owner 2026-12-16); otherwise as before
    parts = [p for p in store.load_file(die, config, "parts.json").get("parts", [])
             if isinstance(p, dict) and (p.get("kind") != "assembly" or str(p.get("id")) in quoted)]
    from motor_ai_sim.production import order_quotes
    changed = order_quotes.part_changes(die, config) if full else {}           # a quote given before the part changed is marked (Q4)
    by_part: Dict[str, List[dict]] = {}
    for o in data["offers"]:
        by_part.setdefault(str(o.get("part_id")), []).append(o)
    out = []
    for p in parts:
        rows = by_part.get(str(p.get("id"))) or []
        states = [offers.state(o) for o in rows]
        state = "quoted" if "quoted" in states else ("expired" if states else "not_quoted")
        row: Dict[str, Any] = {"part_id": p.get("id"), "name": p.get("name"), "state": state}
        if full:
            row["offers"] = [{**o, "supplier": offers.supplier_label(str(o.get("supplier_key"))), "state": offers.state(o),
                              **({"part_changed": True} if changed.get(str(p.get("id")), "") > str(o.get("updated_at") or "~") else {})}
                             for o in sorted(rows, key=lambda o: str(o.get("updated_at") or ""), reverse=True)]
        else:
            row["count"] = len(rows)
        out.append(row)
    res: Dict[str, Any] = {"parts": out, "prices": full}
    if full:
        res["log"] = data["log"][-500:]
    return res


@router.get("/{die}/{config}/offers/{offer_id}/file")
def offer_file(request: Request, die: str, config: str, offer_id: str):
    user, production = access.require_member_with_full_view(request, die, config)
    if not _sees_prices(user, production):
        raise scope.not_found()
    o = next((o for o in offers.load(die, config)["offers"] if o.get("id") == offer_id), None)
    if o is None:
        raise HTTPException(status_code=404, detail="Quote not found")
    return _file_response(die, config, o.get("file"), request, user)


@router.post("/{die}/{config}/offers/{offer_id}/copy-to-costs")
async def copy_offer_to_costs(request: Request, die: str, config: str, offer_id: str):
    """Body ``{qty}``: the unit price of the break that applies to ``qty`` pieces goes into the part's cost row of the motor list, in the
    quote's currency, through the one cost writer (``costs_write``) with the quote as its ``price_source`` (kept while the row holds it)."""
    user, production = access.require_member_with_full_view(request, die, config)
    if not _sees_prices(user, production):
        raise scope.not_found()
    body = await request.json()
    try:
        qty = int((body or {}).get("qty"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="qty: the number of pieces the price is for")
    o = next((o for o in offers.load(die, config)["offers"] if o.get("id") == offer_id), None)
    if o is None:
        raise HTTPException(status_code=404, detail="Quote not found")
    br = offers.break_for(o, qty)
    if br is None:
        raise HTTPException(status_code=422, detail="qty %d is below the quote's first quantity break" % qty)
    row = next((r for r in store.load_file(die, config, "bom.json").get("rows", []) if isinstance(r, dict) and r.get("part_id") == o.get("part_id")), None)
    if row is None:
        raise HTTPException(status_code=422, detail="the part is not in the motor BOM")
    per = 1 if models.is_per_order(row) else max(0, int(row.get("qty_per_motor") or 1))
    price = br["unit_price"] if models.is_per_order(row) else costs_write.stored_price(float(br["unit_price"]), per, False)
    who = _email(user)
    changes = costs_write.apply_cost_rows(die, config, False, [{
        "part_id": o["part_id"], "unit_price": price, "currency": o["currency"],
        "source": {"kind": "offer", "offer_id": o["id"], "supplier": offers.supplier_label(str(o.get("supplier_key"))),
                   "qty_break": br["qty"], "at": models._now(), "by": who}}])
    store.append_audit(die, config, models.audit_entry(who, "update", "costs_from_offer", str(o["id"]), {"changes": changes}))
    return {"changes": changes}


# ── "My parts": every production of a scoped supplier ───────────────────────────────────────────────────────────────────────

def _nda(request: Request, user: dict, rec: dict) -> Dict[str, Any]:
    denial = access.full_view_denial(request, user, rec)
    return {"ok": denial is None, "message": (denial or {}).get("message")}


@router.get("/my-parts")
def my_parts(request: Request):
    user = access.require_signed_in(request)
    email = _email(user)
    out = []
    today = _dt.date.today().isoformat()
    for rec in scope.productions_of(email):
        die, config = str(rec.get("die")), str(rec.get("config"))
        nda = _nda(request, user, rec)
        entry: Dict[str, Any] = {**scope.header(rec, email), "nda": nda}
        if nda["ok"]:
            sc = scope.cached(die, config, scope.member_categories(email, rec))
            bom = {str(r.get("part_id")): r for r in store.load_file(die, config, "bom.json").get("rows", []) if isinstance(r, dict)}
            qty = int(rec.get("order_quantity") or 0)
            mine = {o["part_id"]: o for o in offers.mine(die, config, offers.supplier_key(email))}
            docs = (store.load_file(die, config, "documents.json") or {}).get("documents", [])
            stale = models.stale_file_ids(docs)
            parts = []
            for p in sc.parts:
                if p.get("kind") == "assembly":
                    continue
                rp = models.resolve_part_files(p, [d for d in docs if isinstance(d, dict) and sc.doc_visible(d)], stale, False)
                files = [f for f in (rp.get("drawing_files") or []) if isinstance(f, dict) and not f.get("stale")]
                if isinstance(rp.get("optional_step"), dict) and not rp["optional_step"].get("stale"):
                    files.append({**rp["optional_step"], "kind": "step"})
                parts.append({**_part_row(p, bom, qty), "files": [{"file_id": f.get("file_id"), "name": f.get("name"), "kind": f.get("kind")}
                                                                   for f in files if sc.has_file(f.get("file_id"))],
                              "state": offers.state(mine.get(str(p.get("id"))), today)})
            entry["parts"] = parts
            # his company's placed orders here (owner 2026-12-16: an order still waiting for his prices lights up when he signs in)
            entry["orders"] = [{k: o[k] for k in ("id", "number", "status", "placed_on", "unpriced", "pending", "submitted_at")} | {"lines": len(o["lines"])}
                               for o in supplier_orders(die, config, rec, email, today)]
        out.append(entry)
    return {"productions": out}


@router.get("/my-todo")
def my_todo(request: Request):
    """What waits for this factory member over all his productions (``todo.py``): one row per thing to do and where it is done."""
    from motor_ai_sim.production import todo
    user = access.require_signed_in(request)
    return {"rows": todo.rows_for(request, user)}


@router.get("/my-parts.zip")
def my_parts_zip(request: Request, die: Optional[str] = None, config: Optional[str] = None):
    """One zip of the current files of his parts: one production (``?die=&config=``) or every production he is a scoped supplier of
    (a folder each).  Behind the NDA gate; every file passes the same per-file rule as a single download."""
    user = access.require_signed_in(request)
    email = _email(user)
    recs = [r for r in scope.productions_of(email) if (die is None or r.get("die") == die) and (config is None or r.get("config") == config)]
    if not recs:
        raise scope.not_found()
    buf = io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        used: set = set()
        for rec in recs:
            if not _nda(request, user, rec)["ok"]:
                continue
            d, c = str(rec["die"]), str(rec["config"])
            sc = scope.cached(d, c, scope.member_categories(email, rec))
            docs = (store.load_file(d, c, "documents.json") or {}).get("documents", [])
            stale = models.stale_file_ids(docs)
            names = {}
            for p in sc.parts:
                for f in list(p.get("drawing_files") or []) + ([p["optional_step"]] if isinstance(p.get("optional_step"), dict) else []):
                    if isinstance(f, dict) and f.get("file_id"):
                        names[str(f["file_id"])] = str(f.get("name") or f["file_id"])
            for doc in docs:
                if isinstance(doc, dict) and doc.get("file_id") and sc.doc_visible(doc) and not doc.get("internal"):
                    names.setdefault(str(doc["file_id"]), str(doc.get("name") or doc["file_id"]))
            folder = re.sub(r"[^\w.\-]+", "_", "%s_%s" % (d, c), flags=re.UNICODE)
            for fid, nm in sorted(names.items(), key=lambda kv: kv[1].lower()):
                if fid in stale or not sc.has_file(fid):
                    continue
                path = store.read_uploaded_file(d, c, fid)
                if path is None:
                    continue
                arc = "%s/%s" % (folder, re.sub(r"[\\/:*?\"<>|]+", "_", nm) or fid)
                k = 2
                while arc.lower() in used:
                    arc = "%s/%d_%s" % (folder, k, nm)
                    k += 1
                used.add(arc.lower())
                data = path.read_bytes()
                zf.writestr(arc, data)
                from motor_ai_sim.production.routes import _trace_file_read
                _trace_file_read(request, user, d, c, fid, arc, data, "my_parts_zip")      # one traced line per file, like the other zips
                n += 1
            store.append_audit(d, c, models.audit_entry(email, "download", "my_parts_zip", "%s/%s" % (d, c), {}))
    if n == 0:
        raise HTTPException(status_code=404, detail="No file to download")
    return Response(content=buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": "attachment; filename=\"my_parts.zip\"", "Cache-Control": "no-store"})
