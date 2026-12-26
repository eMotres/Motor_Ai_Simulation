"""Routes of the BOM Order mode (owner 2026-11-30).  Mounted by ``api.py`` next to the production router.

Rights: the production's editors (owner / engineer) and global admins, after the membership and NDA gate - the same check as every other design
edit (``require_editor_with_full_view``).  The factory (``oem``), a project viewer and a non-member are refused (403 / 404): the mode and its
routes are not for them.  A package is a DOWNLOAD only (nothing is sent); the order holds no price.  Every ZIP download writes one line per
file into the traced download log (who, company, NDA basis, sha256, the supplier and the order), exactly like a download of a single production
file (``_trace_file_read``), and one audit row per order step.  Logic: ``production/order.py``; categories: ``production/categories.py``.

What the existing STEP download rules ask for, and what this does about them (production files, not the model3d STEP): the production file route
needs a member (the factory behind the NDA gate), hides internal files from the factory and logs every read; it does not stamp the file.  An order
is made by editors only, includes no internal or superseded file, and logs every file it hands out.  The stamped, NDA-gated ``model3d`` STEP
(the motor model) is a different download and is not part of a package."""
from __future__ import annotations

import os
import tempfile
import urllib.parse
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from motor_ai_sim.production import access, board_sets, categories, models, order as O, order_files as OF, order_flow as F, order_nesting as NS, order_place as OP, order_quotes as OQ, order_send as OS, store
from motor_ai_sim.production import routes as R

router = APIRouter(prefix="/api/production", tags=["production"])


def _editor(request: Request, die: str, config: str) -> tuple[dict, dict]:
    """The READER of the orders: every owner / engineer / admin of the production and the holder of the orders right (the list, the detail without prices, the Excel / ZIP, the layout picture, a goods
    receipt).  Anything that creates or changes an order, a manufacturer or a price goes through ``_writer`` (the orders and prices right)."""
    return access.require_orders_reader(request, die, config)


def _writer(request: Request, die: str, config: str) -> tuple[dict, dict]:
    return access.require_order_writer(request, die, config)


def _fail(exc: O.OrderError):
    return HTTPException(status_code=exc.status, detail={**exc.extra, "code": exc.code, "message": str(exc)})


@router.get("/{die}/{config}/categories")
def get_categories(request: Request, die: str, config: str):
    """The category list and, for every part, the stored category, the proposal with its reason and the effective one."""
    _editor(request, die, config)
    parts = (store.load_file(die, config, "parts.json") or {}).get("parts", [])
    return {"categories": list(categories.CATEGORIES),
            "parts": {str(p.get("id")): categories.describe(p) for p in parts if isinstance(p, dict)}}


@router.get("/{die}/{config}/order/suppliers")
def get_suppliers(request: Request, die: str, config: str):
    """A global admin: every manufacturer / supplier of the Directory.  Any other editor: only the companies tied to this production (the Directory
    itself is admin-only; an order must not widen who reads its supplier list)."""
    user, production = _editor(request, die, config)
    return {"suppliers": O.allowed_suppliers(access.is_admin(user), production, die, config)}


@router.post("/{die}/{config}/order")
async def make_order(request: Request, die: str, config: str):
    """Body ``{"supplier_id", "items": [{"part_id", "qty"?}]}`` (``?list=tooling`` for the tooling list): records the order and its PO draft; the
    answer says whether a ZIP exists (some chosen part has a current drawing, STEP or DXF)."""
    user, production = _writer(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="A JSON object is expected.")
    created = await create_order(user, production, die, config, R._list_name(request), body)
    return {"order": created, **O.summary(created)}


async def create_order(user: dict, production: dict, die: str, config: str, list_name: str, body: dict, card: dict | None = None, via: str = "") -> dict:
    """THE way a draft order is made: the BOM page and the assistant's confirmed ``card`` (``via`` then says so in the audit).  The caller checked the right."""
    allowed = await run_in_threadpool(O.allowed_suppliers, access.is_admin(user), production, die, config)
    try:
        created = await run_in_threadpool(O.make_order, die, config, R._email(user), list_name, R._bom_file(list_name), body.get("supplier_id"),
                                          body.get("items"), R._list_order_qty(production, list_name), allowed, body.get("motors"), body.get("notes") or "", body.get("supplier_note") or "",
                                          card, body.get("boards"))
    except O.AlreadyMade as made:
        return made.order
    except O.OrderError as exc:
        raise _fail(exc)
    R._audit(R._email(user), die, config, "create", "order", created["id"],
             {"number": created["number"], "motors": created["motors"], "supplier": created["supplier"], "po": created["po"],
              "lines": [{"part_id": ln["part_id"], "qty": ln["qty"], "spares": ln["spares"], "edited": ln["qty_edited"]} for ln in created["lines"]], **({"via": via} if via else {})})
    R._touch(die, config)
    await run_in_threadpool(NS.schedule, die, config, created["id"])                  # laser parts: the nesting is made in the background
    return created


@router.get("/{die}/{config}/orders")
def list_orders(request: Request, die: str, config: str):
    """The orders, newest first.  Who sees order prices (``can_see_order_prices``) also gets each order's ``totals`` per currency and how many of
    its lines are priced (owner 2026-12-16: the total of an order in its row); nobody else gets either."""
    user, production = _editor(request, die, config)
    with_prices = access.can_see_order_prices(user, production)
    out = []
    for o in reversed(O.list_orders(die, config)):
        row = O.summary(o)
        if with_prices:
            prices = F.prices_of(die, config, o["id"])
            totals: dict = {}
            for ln in o.get("lines") or []:
                p = prices.get(ln["part_id"])
                if p:
                    totals[p["currency"]] = round(totals.get(p["currency"], 0.0) + p["unit_price"] * ln["qty"], 2)
            row.update(totals=totals, priced=sum(1 for ln in o.get("lines") or [] if prices.get(ln["part_id"])))
        out.append(row)
    return {"orders": out}


@router.get("/{die}/{config}/orders/{order_id}")
def get_order(request: Request, die: str, config: str, order_id: str):
    """The order with what is received; its prices and totals for who sees the purchase side (``can_see_order_prices``; changing them is the orders right), never in the downloads."""
    user, production = _editor(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return F.public(die, config, _draft_now(die, config, found), access.can_see_order_prices(user, production))


def _order(request: Request, die: str, config: str, order_id: str) -> tuple[dict, dict, dict]:
    user, production = _editor(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    found = _draft_now(die, config, found)
    found["nesting"] = NS.status(die, config, order_id)
    return user, production, found


def _draft_now(die: str, config: str, found: dict, keep_quantities: bool = False) -> dict:
    """A DRAFT with the CURRENT files, texts and BOM quantities of its parts (its spares and hand-typed totals stay): the page, the downloads, the mail and the
    placed order then say the same, and a file replaced since the draft was made never goes out.  An order that was placed keeps what was ordered.
    Its laser nesting is made again when it was cut from other lines (another quantity, DXF, material or thickness): the old sheet never rides along."""
    if found.get("status") != "draft":
        return found
    now = F.refresh_files(die, config, found["id"], found.get("list") or "", R._bom_file(found.get("list") or ""), keep_quantities)
    if now.get("status") == "draft" and NS.outdated(die, config, now):
        NS.schedule(die, config, now["id"])
    return now


def _attachment(data: bytes, name: str, media: str) -> Response:
    return Response(content=data, media_type=media, headers={"Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
        "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in name), urllib.parse.quote(name)), "Cache-Control": "no-store"})


@router.get("/{die}/{config}/orders/{order_id}/order.xlsx")
def download_order_xlsx(request: Request, die: str, config: str, order_id: str):
    user, production, found = _order(request, die, config, order_id)
    data = O.build_xlsx(found, str((production.get("title") or {}).get("en") or "") if isinstance(production.get("title"), dict) else "", models.product_type_of(production))
    R._audit(R._email(user), die, config, "download", "order_xlsx", order_id, {"supplier": found["supplier"], "lines": len(found["lines"])})
    return _attachment(data, "%s.xlsx" % (found.get("number") or order_id[-8:]), O_XLSX)


O_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/{die}/{config}/orders/{order_id}/package.zip")
async def download_order_zip(request: Request, die: str, config: str, order_id: str):
    """The ZIP of the order's files (``?set=N``: of that file set, ``order_files``, so a link keeps giving the files it was made for); 404 when no chosen part has a file (there is no ZIP then).  One log line per file BEFORE anything is sent."""
    user, _production, found = await run_in_threadpool(_order, request, die, config, order_id)
    try:
        found = OF.as_set(found, request.query_params.get("set"))
        files = await run_in_threadpool(O.package_files, die, config, found)
        if not files:
            raise HTTPException(status_code=404, detail="This order has no drawings or models: no package.")
        fd, tmp = tempfile.mkstemp(prefix="order_", suffix=".zip")
        os.close(fd)
        try:
            await run_in_threadpool(O.build_zip, files, __import__("pathlib").Path(tmp))
            data = open(tmp, "rb").read()
        finally:
            os.unlink(tmp)
    except O.OrderError as exc:
        raise _fail(exc)
    extra = {"supplier": found["supplier"], "order_id": order_id, "zip_sha256": __import__("hashlib").sha256(data).hexdigest()}
    for f in files:
        await run_in_threadpool(R._trace_file_read, request, user, die, config, f["file_id"], f["arcname"], f["path"].read_bytes(), "order_package", extra)
    R._audit(R._email(user), die, config, "download", "order_package", order_id,
             {"supplier": found["supplier"], "files": [{"file_id": f["file_id"], "name": f["name"], "sha256": f["sha256"]} for f in files]})
    return _attachment(data, "%s_package.zip" % (found.get("number") or order_id[-8:]), "application/zip")


def _package_list(die: str, config: str, order: dict) -> list[dict]:
    files = O.package_files(die, config, order)
    if not files:
        raise HTTPException(status_code=404, detail="This order has no drawings or models: no package.")
    return files


@router.get("/{die}/{config}/orders/{order_id}/files")
async def list_order_files(request: Request, die: str, config: str, order_id: str):
    """What the package holds, without the files: the name in the ZIP, the own name, the role and the sha256.  The files on a computer are compared with it before they are
    uploaded to a shop (``agent-account files-check``)."""
    _user, _production, found = await run_in_threadpool(_order, request, die, config, order_id)
    files = await run_in_threadpool(_flow, _package_list, die, config, _flow(OF.as_set, found, request.query_params.get("set")))
    return {"order_id": order_id, "number": found.get("number"), "status": found.get("status"),
            "files": [{**{k: f[k] for k in ("arcname", "name", "sha256", "part_id")}, "role": f.get("role") or "nesting"} for f in files]}


@router.get("/{die}/{config}/orders/{order_id}/SHA256SUMS.txt")
async def download_order_sums(request: Request, die: str, config: str, order_id: str):
    """The same list as a text file beside the ZIP (``sha256sum -c`` reads it in the unpacked package)."""
    user, _production, found = await run_in_threadpool(_order, request, die, config, order_id)
    files = await run_in_threadpool(_flow, _package_list, die, config, _flow(OF.as_set, found, request.query_params.get("set")))
    R._audit(R._email(user), die, config, "download", "order_sums", order_id, {"number": found.get("number"), "files": len(files)})
    return _attachment("".join("%s  %s\n" % (f["sha256"], f["arcname"]) for f in files).encode("utf-8"), "%s_SHA256SUMS.txt" % (found.get("number") or order_id[-8:]), "text/plain")


# ── one order line on its own (owner 2026-12-15: «мне нужно отдельно чертежи и степ-файлы на эти позиции») ───────────────────────────

def _line(request: Request, die: str, config: str, order_id: str, part_id: str) -> tuple[dict, dict, dict, dict, list]:
    """(user, production, order, line, files) of one line, read only (nothing of the order is written, also for a draft).  ``files`` = the
    part's CURRENT drawing (PDF) and STEP, one per kind, by the same resolver as the Parts tab (``routes._part_files``: superseded and
    archived files left out, internal ones hidden by the caller's own rule).  A circuit board: the files of the set the line was made from."""
    user, production = _editor(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    line = next((ln for ln in found.get("lines") or [] if str(ln.get("part_id")) == part_id), None)
    if line is None:
        raise HTTPException(status_code=404, detail="Order line not found")
    if (line.get("board") or {}).get("set_id"):
        return user, production, found, line, [{"file_id": f["file_id"], "name": f["name"], "kind": role} for role in board_sets.ROLES for f in (line.get("files") or {}).get(role) or []]
    per_part = {o["part_id"]: o["files"] for o in R._part_files(die, config, user, production, found.get("list") or "")}
    files, seen = [], set()
    if found.get("status") != "draft":                                          # a placed line: its own valid files; only a kind it was ordered without is read from the part
        files = OF.valid_files(die, config, found, part_id)
        seen = {f["kind"] for f in files}
    for f in per_part.get(part_id) or []:
        if f.get("kind") in ("pdf", "step") and f["kind"] not in seen:
            seen.add(f["kind"])
            files.append(f)
    return user, production, found, line, files


# ── the valid files of a placed order and their history (order_files) ─────────────────────────────────────────────────────────────

@router.get("/{die}/{config}/orders/{order_id}/file-history")
def order_file_history(request: Request, die: str, config: str, order_id: str):
    """The valid files per line, the ones a revision replaced, and for each whether it was issued to the manufacturer and confirmed by them."""
    _user, production = _editor(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return OF.view(die, config, found, production)


@router.post("/{die}/{config}/orders/{order_id}/file-history/renew")
async def renew_order_files(request: Request, die: str, config: str, order_id: str):
    """One placed order takes the files of the published revisions (an order placed before a publish did this by itself); the replaced ones go into its history."""
    user, production = _writer(request, die, config)
    found = await run_in_threadpool(_flow, OF.renew, die, config, order_id, R._email(user))
    if found:
        R._audit(R._email(user), die, config, "update", "order_files", order_id, {"revision": None, "changes": found})
        R._touch(die, config)
    return await run_in_threadpool(order_file_history, request, die, config, order_id)


@router.post("/{die}/{config}/orders/{order_id}/file-history/note")
async def note_order_file(request: Request, die: str, config: str, order_id: str):
    """A person writes down that the manufacturer got a file, or confirmed it, outside the application (``order_files.mark``)."""
    user, _production = _writer(request, die, config)
    row = await run_in_threadpool(_flow, OF.mark, die, config, order_id, R._email(user), await _json(request))
    R._audit(R._email(user), die, config, "update", "order_file_note", order_id, row)
    return await run_in_threadpool(order_file_history, request, die, config, order_id)


@router.get("/{die}/{config}/orders/{order_id}/lines/{part_id}")
def get_order_line(request: Request, die: str, config: str, order_id: str, part_id: str):
    """One line of an order: the part's name, revision and quantity as ordered, and its current drawing and STEP."""
    _user, _production, found, line, files = _line(request, die, config, order_id, part_id)
    return {"order_id": order_id, "number": found.get("number"), "status": found.get("status"), "part_id": part_id,
            "position": line.get("position"), "name": line.get("name"), "revision": line.get("revision"),
            "qty_per_motor": line.get("qty_per_motor"), "motors": line.get("motors"), "spares": line.get("spares"), "qty": line.get("qty"),
            "files": files}


@router.get("/{die}/{config}/orders/{order_id}/lines/{part_id}/package.zip")
async def download_order_line_zip(request: Request, die: str, config: str, order_id: str, part_id: str):
    """The ZIP of one line: its current drawing and STEP, named like the order package.  404 when the part has no such file."""
    user, _production, found, line, files = _line(request, die, config, order_id, part_id)
    if not files:
        raise HTTPException(status_code=404, detail="This position has no drawing or model.")
    import io
    import zipfile
    part = (line.get("name") or {}).get("en") or (line.get("name") or {}).get("zh") or part_id
    stem = "%02d_%s" % (int(line.get("position") or 0), O.zip_label(part))
    label = {"pdf": "drawing", "step": "model"}
    used: set = set()
    buf = io.BytesIO()
    read = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            path = store.read_uploaded_file(die, config, f["file_id"])
            if path is None:
                continue
            if f["kind"] in label:
                ext = __import__("pathlib").Path(f["name"]).suffix.lower() or {"pdf": ".pdf", "step": ".step"}[f["kind"]]
                rev = line.get("revision")
                arc = R._unique_zip_name(stem, "%s_%s%s" % (stem, label[f["kind"]] + (("_rev" + rev) if f["kind"] == "pdf" and rev else ""), ext), used)
            else:
                arc = R._unique_zip_name(stem, f["name"], used)
            data = path.read_bytes()
            zf.writestr(arc, data)
            read.append((f, arc, data))
    if not read:
        raise HTTPException(status_code=404, detail="This position has no drawing or model.")
    extra = {"supplier": found.get("supplier"), "order_id": order_id, "part_id": part_id}
    for f, arc, data in read:
        await run_in_threadpool(R._trace_file_read, request, user, die, config, f["file_id"], arc, data, "order_line_package", extra)
    R._audit(R._email(user), die, config, "download", "order_line_package", order_id, {"part_id": part_id, "files": [f["file_id"] for f, _a, _d in read]})
    return _attachment(buf.getvalue(), "%s_%s.zip" % (found.get("number") or order_id[-8:], stem), "application/zip")


def _flow(fn, *args):
    try:
        return fn(*args)
    except O.OrderError as exc:
        raise _fail(exc)


async def _json(request: Request):
    try:
        return await request.json()
    except ValueError:
        return {}


def _price_right(user: dict, production: dict) -> None:
    if not access.can_edit_costs(user, production):          # the alias of can_order_and_price (one test, one place)
        raise HTTPException(status_code=403, detail={"code": "order_right_required", "message": "Price access (the orders and prices right) required."})


@router.post("/{die}/{config}/orders/{order_id}/placed")
@router.post("/{die}/{config}/orders/{order_id}/ordered")
async def order_placed(request: Request, die: str, config: str, order_id: str):
    """Draft -> Ordered: the explicit step.  Body ``{"ordered_on"?: "YYYY-MM-DD"}``.  Writes the supplier, the order date, the TOTAL quantity and the
    order number into the procurement rows of the ordered parts (merged into the row)."""
    user, _production = _writer(request, die, config)
    body = await _json(request)
    found = O.get_order(die, config, order_id)
    if found is not None:                                                  # what is ordered is the current drawing; the quantities stay as the order shows them
        await run_in_threadpool(_draft_now, die, config, found, True)
    placed, changes = await run_in_threadpool(_flow, O.mark_placed, die, config, order_id, R._email(user), (body or {}).get("ordered_on") if isinstance(body, dict) else None)
    _audit_placed(user, die, config, order_id, placed, changes)
    R._touch(die, config)
    return {"order": O.summary(placed), "changes": changes}


def _audit_placed(user: dict, die: str, config: str, order_id: str, placed: dict, changes: list) -> None:
    for ch in changes:
        R._audit(R._email(user), die, config, "update", "order_procurement", ch["part_id"], {"order_id": order_id, "old": ch["old"], "new": ch["new"]})
    R._audit(R._email(user), die, config, "update", "order", order_id, {"status": "ordered", "number": placed.get("number"), "ordered_on": placed["placed_on"]})


@router.post("/{die}/{config}/orders/{order_id}/revert")
async def revert_order(request: Request, die: str, config: str, order_id: str):
    """Ordered -> Draft, for a MISTAKEN "ordered" (not paid, nothing received): body ``{"reason"}`` (required).  Puts the procurement fields that the "ordered" step
    wrote back from the values recorded at that step; refuses (409) when one of those rows was changed since, naming the parts."""
    user, production = _editor(request, die, config)
    _price_right(user, production)                                 # the orders and prices right: whoever may place an order may take it back
    body = await _json(request)
    try:
        reverted, restored = await run_in_threadpool(_flow, F.revert_to_draft, die, config, order_id, R._email(user), (body or {}).get("reason") if isinstance(body, dict) else None)
    except HTTPException:
        raise
    for r in restored:
        R._audit(R._email(user), die, config, "update", "order_procurement", r["part_id"], {"order_id": order_id, "reverted": True, "restored": r["restored"], "removed_row": r["removed_row"]})
    R._audit(R._email(user), die, config, "update", "order", order_id, {"status": "draft", "reverted_from": "ordered", "number": reverted.get("number"), "reason": (reverted.get("history") or [{}])[-1].get("reason")})
    R._touch(die, config)
    return F.public(die, config, reverted, access.can_see_order_prices(user, production))


async def change_order(user: dict, production: dict, die: str, config: str, order_id: str, body: dict, card: dict | None = None, via: str = "") -> dict:
    """THE way an order is edited: the order's page and the assistant's confirmed ``card`` (``via`` then says so in the audit).  The caller checked the right."""
    current = O.get_order(die, config, order_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Order not found")
    list_name = current.get("list") or ""
    allowed = await run_in_threadpool(O.allowed_suppliers, access.is_admin(user), production, die, config)
    try:
        updated = await run_in_threadpool(_flow, F.update_order, die, config, order_id, R._email(user), body, list_name, R._bom_file(list_name),
                                          R._list_order_qty(production, list_name), allowed, card)
    except O.AlreadyMade as made:
        return made.order
    R._audit(R._email(user), die, config, "update", "order", order_id, {"edited": sorted(k for k in (body or {}) if k in ("items", "motors", "quantities", "supplier_id", "notes", "supplier_note", "boards")),
                                                                       "number": updated.get("number"), "status": updated["status"], **({"via": via} if via else {})})
    if "quantities" in (body or {}):
        R._touch(die, config)
    if {"items", "motors", "quantities"} & set(body or {}):
        await run_in_threadpool(NS.schedule, die, config, order_id)                   # the quantities changed: nest again (the cache answers an unchanged set)
    return updated


@router.patch("/{die}/{config}/orders/{order_id}")
async def edit_order(request: Request, die: str, config: str, order_id: str):
    """A draft: ``items`` (positions with ``part_id``, ``spares``, ``qty``), ``motors``, ``supplier_id``, ``notes``.  Later: ``notes``, and ``quantities``
    (``{part_id: quantity}``, not below what is received).  ``version`` (from the order as it was read): 409 ``changed_meanwhile`` when it moved on since."""
    user, production = _writer(request, die, config)
    updated = await change_order(user, production, die, config, order_id, await _json(request))
    return F.public(die, config, updated, access.can_see_order_prices(user, production))


@router.delete("/{die}/{config}/orders/{order_id}")
def delete_order(request: Request, die: str, config: str, order_id: str):
    """Only a draft: it leaves the list, its PO draft is marked cancelled, the audit keeps the fact; an order that was placed gets 409."""
    user, _production = _writer(request, die, config)
    gone = _flow(F.delete_order, die, config, order_id, R._email(user))
    R._audit(R._email(user), die, config, "delete", "order", order_id, gone)
    return {"deleted": gone}


@router.post("/{die}/{config}/orders/{order_id}/cancel")
@router.post("/{die}/{config}/orders/{order_id}/discard")
async def cancel_order(request: Request, die: str, config: str, order_id: str):
    """Cancel (never delete): a draft freely, an ordered or paid order only with a ``reason``.  What the order wrote into the procurement rows stays."""
    user, _production = _writer(request, die, config)
    body = await _json(request)
    cancelled = await run_in_threadpool(_flow, O.cancel_order, die, config, order_id, R._email(user), (body or {}).get("reason", "") if isinstance(body, dict) else "")
    R._audit(R._email(user), die, config, "update", "order", order_id, {"status": "cancelled", "reason": cancelled.get("cancel_reason"), "po": cancelled.get("po")})
    return {"order": O.summary(cancelled)}


@router.post("/{die}/{config}/orders/{order_id}/paid")
async def order_paid(request: Request, die: str, config: str, order_id: str):
    """Ordered -> Paid, a STATUS MARK (``paid_on``, ``reference``, ``proof_doc_id`` of an attachment).  Only who passes ``can_edit_costs``."""
    user, production = _writer(request, die, config)
    _price_right(user, production)
    body = await _json(request)
    paid = await run_in_threadpool(_flow, F.mark_paid, die, config, order_id, R._email(user), body)
    R._audit(R._email(user), die, config, "update", "order", order_id, {"status": "paid", "paid_on": paid.get("paid_on"), "number": paid.get("number")})
    return F.public(die, config, paid, True)


async def note_shop_number(user: dict, die: str, config: str, order_id: str, body: dict, card: dict | None = None, via: str = "") -> dict:
    """THE way the shop's number is written: the order's page and the assistant's confirmed ``card`` (``via`` then says so in the audit).  The caller checked the right."""
    updated, was = await run_in_threadpool(_flow, F.set_shop_order, die, config, order_id, R._email(user), body, card)
    if updated.get("shop_order") != was:
        R._audit(R._email(user), die, config, "update", "order", order_id, {"shop_order": {"old": F.shop_note({"shop_order": was}), "new": F.shop_note(updated)},
                                                                           "number": updated.get("number"), **({"via": via} if via else {})})
    return updated


@router.post("/{die}/{config}/orders/{order_id}/shop-number")
async def order_shop_number(request: Request, die: str, config: str, order_id: str):
    """The number (and day) the shop gave this order: ``{"number", "on"}``, an empty number takes it off.  Nothing else of the order changes."""
    user, production = _writer(request, die, config)
    updated = await note_shop_number(user, die, config, order_id, await _json(request))
    return F.public(die, config, updated, access.can_see_order_prices(user, production))


def note_receipts(user: dict, die: str, config: str, order_id: str, changes: list[dict], via: str = "") -> None:
    """The audit rows of a goods receipt, from the order's page or from the assistant's confirmed card (``via``)."""
    for change in changes:
        R._audit(R._email(user), die, config, "update", "order_receipt", change["part_id"], {"order_id": order_id, "receipt": change["receipt"], **({"via": via} if via else {})})
    if changes:
        R._touch(die, config)


@router.post("/{die}/{config}/orders/{order_id}/receive")
async def order_receive(request: Request, die: str, config: str, order_id: str):
    """A goods receipt of one position (``part_id``, ``qty``, ``date``, ``note``) into the procurement row's own receipts."""
    user, production = _editor(request, die, config)
    body = await _json(request)
    updated, change = await run_in_threadpool(_flow, F.receive, die, config, order_id, R._email(user), body)
    note_receipts(user, die, config, order_id, [change])
    return F.public(die, config, updated, access.can_see_order_prices(user, production))


@router.post("/{die}/{config}/orders/{order_id}/attachments")
async def order_attachment(request: Request, die: str, config: str, order_id: str):
    """Attach the manufacturer's invoice (``kind=invoice``), a payment proof (``payment_proof``) or another document: stored as a production document
    that is internal and price-restricted, like an invoice.  Only who passes ``can_edit_costs``."""
    user, production = _editor(request, die, config)
    order = O.get_order(die, config, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.get("status") == "cancelled":                   # refused before the file and its document row are stored
        raise HTTPException(status_code=409, detail={"code": "cancelled", "message": "A cancelled order cannot get attachments."})
    R._check_upload_length(request, user)
    form = await request.form()
    uploaded = form.get("file")
    kind = str(form.get("kind") or "other")
    if uploaded is None or isinstance(uploaded, str) or kind not in ("invoice", "payment_proof", "other"):
        raise HTTPException(status_code=400, detail="A file and kind = invoice | payment_proof | other expected.")
    if kind in ("invoice", "payment_proof"):                 # price content: the orders and prices right; any other document is an upload like any drawing
        _price_right(user, production)
    file_id = await R._store_upload(user, die, config, uploaded)
    doc = models.normalize_document({}, file_id, R._email(user), str(uploaded.filename or "unnamed"), None)
    doc.update(internal=True, price_restricted=(kind != "other"), order_id=order_id, kind="invoice" if kind == "invoice" else "order_document", order_kind=kind)
    store.mutate_file(die, config, "documents.json", lambda d: d.setdefault("documents", []).append(doc))
    updated = await run_in_threadpool(_flow, F.add_attachment, die, config, order_id, R._email(user), doc, kind)
    R._audit(R._email(user), die, config, "create", "order_attachment", doc["id"], {"order_id": order_id, "kind": kind, "name": doc["name"]})
    return F.public(die, config, updated, True)


@router.put("/{die}/{config}/orders/{order_id}/prices")
async def order_prices(request: Request, die: str, config: str, order_id: str):
    """Prices per line, typed in (``{"lines": {part_id: {unit_price, currency}}}``): their own file, only for who passes ``can_edit_costs``.  The prices of a
    placed order go into the BOM (``order_bom``)."""
    user, production = _writer(request, die, config)
    _price_right(user, production)
    body = await _json(request)
    await run_in_threadpool(_flow, write_prices, die, config, order_id, user, body)
    return F.public(die, config, O.get_order(die, config, order_id), True)


def write_prices(die: str, config: str, order_id: str, user: dict, body: Optional[dict], via: str = "") -> None:
    """The save of ``order_prices``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    F.set_prices(die, config, order_id, R._email(user), body)
    R._audit(R._email(user), die, config, "update", "order_prices", order_id, {"parts": sorted(((body or {}).get("lines") or {})), **({"via": via} if via else {})})
    R._touch(die, config)


@router.post("/{die}/{config}/orders/{order_id}/prices/from-invoice")
async def order_prices_from_invoice(request: Request, die: str, config: str, order_id: str):
    """Fill the prices from the newest proposal of an invoice attached to this order (``{"doc_id"}``)."""
    user, production = _writer(request, die, config)
    _price_right(user, production)
    body = await _json(request)
    await run_in_threadpool(_flow, F.prices_from_invoice, die, config, order_id, R._email(user), str((body or {}).get("doc_id") or ""))
    R._audit(R._email(user), die, config, "update", "order_prices", order_id, {"from_invoice": str((body or {}).get("doc_id") or "")})
    R._touch(die, config)
    return F.public(die, config, O.get_order(die, config, order_id), True)


@router.post("/{die}/{config}/order/suppliers")
async def add_supplier(request: Request, die: str, config: str):
    """The editor adds the manufacturer she orders from (legal_name, local_name, country, city, contact_person, email, phone, role).  Creates the
    Directory company - flagged ``needs_review`` for the administrators - and ties it to THIS production, or ties an existing company of exactly that
    name.  The answer is ``{supplier: {id, name, roles}, created}``: nothing else of the Directory is shown."""
    user, _production = _writer(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = None
    typed = str(body.get("legal_name") or "")[:120] if isinstance(body, dict) else ""
    try:
        supplier, created = await run_in_threadpool(O.add_supplier, die, config, R._email(user), access.is_admin(user), body)
    except O.OrderError as exc:
        if exc.code in ("not_enabled", "daily_cap"):                  # a probe is visible: every refused lookup is audited with the typed name
            R._audit(R._email(user), die, config, "update", "order_supplier_attempt", "-", {"name": typed, "outcome": exc.code})
        raise _fail(exc)
    R._audit(R._email(user), die, config, "create" if created else "update", "order_supplier", supplier["id"],
             {"name": supplier["name"], "roles": supplier["roles"], "created": created, "outcome": "created" if created else "tied"})
    return {"supplier": supplier, "created": created}


@router.delete("/{die}/{config}/order/suppliers/{company_id}")
def remove_supplier(request: Request, die: str, config: str, company_id: str):
    """Untie a company from this production's own list: it leaves the list, the Directory record stays, an order already made keeps its supplier."""
    user, production = _writer(request, die, config)
    if not O.remove_supplier(die, config, company_id):
        raise HTTPException(status_code=404, detail="This company is not in the production's own list.")
    R._audit(R._email(user), die, config, "update", "order_supplier", company_id, {"removed": True})
    return {"suppliers": O.allowed_suppliers(access.is_admin(user), production, die, config)}


@router.put("/{die}/{config}/orders/{order_id}/nesting")
async def order_nesting_settings(request: Request, die: str, config: str, order_id: str):
    """The laser nesting settings of a DRAFT order: ``default_width_mm`` (500), ``sheet_width_mm`` {group: width}, ``gap_mm`` (1), ``mirror`` (true),
    Starts a new nesting."""
    user, _production = _writer(request, die, config)
    body = await _json(request)
    order = O.get_order(die, config, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order["status"] != "draft":
        raise HTTPException(status_code=409, detail={"code": "read_only", "message": "The nesting settings are changed in a draft."})
    try:
        settings = NS.normalize_settings(body, NS.settings_of(order))
    except NS.SettingsError as exc:
        raise HTTPException(status_code=422, detail={"code": "bad_settings", "message": str(exc)})

    def save(d):
        for o in d.get("orders", []):
            if o.get("id") == order_id:
                o["nesting_settings"] = settings
    store.mutate_file(die, config, O.ORDERS_FILE, save)
    R._audit(R._email(user), die, config, "update", "order_nesting", order_id, {"settings": settings})
    now = await run_in_threadpool(_draft_now, die, config, O.get_order(die, config, order_id))              # other settings: the nesting is made again
    return F.public(die, config, now, access.can_see_order_prices(user, _production))


@router.get("/{die}/{config}/orders/{order_id}/nesting/{index}/preview.png")
async def order_nesting_preview(request: Request, die: str, config: str, order_id: str, index: int):
    """The layout picture of one nesting group, to look at in the order (the same rights as the package: a production editor of the motor)."""
    user, _production = _editor(request, die, config)
    if O.get_order(die, config, order_id) is None:
        raise HTTPException(status_code=404, detail="Order not found")
    path = await run_in_threadpool(NS.preview_png, die, config, order_id, index)
    if path is None:
        raise HTTPException(status_code=404, detail="No preview")
    R._audit(R._email(user), die, config, "view", "order_nesting_preview", order_id, {"group": index})
    return Response(content=path.read_bytes(), media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.post("/{die}/{config}/orders/{order_id}/nesting/run")
async def order_nesting_run(request: Request, die: str, config: str, order_id: str):
    """Make the nesting again (for example after a DXF or a thickness changed); the cache answers an unchanged set."""
    user, production = _writer(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    await run_in_threadpool(_draft_now, die, config, found)                                                 # a draft: its current DXF and quantities
    await run_in_threadpool(NS.schedule, die, config, order_id, True)
    R._audit(R._email(user), die, config, "update", "order_nesting", order_id, {"run": True})
    return F.public(die, config, O.get_order(die, config, order_id), access.can_see_order_prices(user, production))


# ── send the order to the manufacturer by e-mail (owner 2026-12-04; production/order_send.py) ─────────────────────────────────────────────

@router.get("/{die}/{config}/orders/{order_id}/send/preview")
async def order_send_preview(request: Request, die: str, config: str, order_id: str):
    """What Send would send, exactly: To, CC, Reply-To, subject, body, the files with their sizes, prices yes / no, attachment or link, the earlier sends, and why Send is
    disabled.  Nothing is sent.  Only who may place the order."""
    user, production = _writer(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    try:
        return await run_in_threadpool(OS.preview, die, config, await run_in_threadpool(_draft_now, die, config, found), user, production)
    except O.OrderError as exc:
        raise _fail(exc)


@router.post("/{die}/{config}/orders/{order_id}/send")
async def order_send(request: Request, die: str, config: str, order_id: str):
    """Send the mail the preview showed.  Body ``{"digest"?, "cc": [...], "subject", "body", "confirm_resend"?}`` (the person's edits).  The answer is the stored record; the
    order's state does not change.  409 ``already_sent`` until ``confirm_resend`` is true, ``stale_preview`` when the order changed since the preview with this ``digest``,
    ``sending`` while another person's mail of this order is on its way."""
    user, production = _writer(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    body = await _json(request)
    body = body if isinstance(body, dict) else {}
    try:
        found = await run_in_threadpool(_draft_now, die, config, found)
        tied = {s["id"] for s in O.allowed_suppliers(access.is_admin(user), production, die, config)}
        record = await run_in_threadpool(OS.send, die, config, found, user, production, cc=body.get("cc"), subject=body.get("subject"), body=body.get("body"),
                                         confirm_resend=body.get("confirm_resend") is True, to=body.get("to"), save_address=body.get("save_address") is True,
                                         may_save_address=str((found.get("supplier") or {}).get("id") or "") in tied, shown=body.get("digest"))
    except OS.SendError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    except O.OrderError as exc:
        raise _fail(exc)
    R._audit(R._email(user), die, config, "send", "order_mail", order_id, {"to": record["to"], "cc": record["cc"], "result": record["result"], "sha256": record["sha256"],
                                                                         "mode": record["mode"], "files": record["files"]})
    R._touch(die, config)
    return record


@router.post("/{die}/{config}/orders/{order_id}/prices/{part_id}/dismiss-replaced")
def dismiss_replaced_price(request: Request, die: str, config: str, order_id: str, part_id: str):
    """Take the "was X (invoice)" note off a line whose price a supplier quote replaced (the price and its history stay)."""
    user, production = _writer(request, die, config)
    if O.get_order(die, config, order_id) is None or not OQ.dismiss_replaced(die, config, order_id, part_id):
        raise HTTPException(status_code=404, detail="Nothing to dismiss")
    R._audit(R._email(user), die, config, "update", "order_price", part_id, {"order_id": order_id, "dismissed": "replaced"})
    return F.public(die, config, O.get_order(die, config, order_id), access.can_see_order_prices(user, production))


# ── place the order and tell the supplier, in one confirmation (owner 2026-12-16; production/order_place.py) ──────────────────────────

@router.get("/{die}/{config}/orders/{order_id}/place/preview")
async def order_place_preview(request: Request, die: str, config: str, order_id: str):
    """What the place window shows: the mail exactly as Send would send it, the message of the order thread, who of the supplier reads it, why
    placing or mailing is not possible, and the ``digest`` the place step sends back.  Nothing is changed or sent."""
    user, production = _writer(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return await run_in_threadpool(OP.preview, die, config, await run_in_threadpool(_draft_now, die, config, found), user, production)


@router.post("/{die}/{config}/orders/{order_id}/place")
async def order_place(request: Request, die: str, config: str, order_id: str):
    """Draft -> Ordered, the message in the order thread and the mail to the supplier, after ONE confirmation of the shown texts.  Body
    ``{"digest", "ordered_on"?, "mail": {"send": bool, "cc", "subject", "body", "to"?, "save_address"?, "confirm_resend"?}}``.  Refused for an
    agent account (403 ``agent``) and when the order changed since the preview (409 ``stale_preview``).  A mail that cannot go is refused
    BEFORE anything changes.  The mail goes before the message: the message says "sent to you by e-mail" only when it was sent; a mail that
    fails at the mail server leaves the order placed and the message posted without that sentence, and the answer says so (Send again)."""
    user, production = _writer(request, die, config)
    if OP.is_agent(user):
        raise HTTPException(status_code=403, detail={"code": "agent", "message": "An agent account cannot place an order with a message to the supplier; use the plain Ordered step."})
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    body = await _json(request)
    body = body if isinstance(body, dict) else {}
    mail = body.get("mail") if isinstance(body.get("mail"), dict) else {}
    found = await run_in_threadpool(_draft_now, die, config, found)
    p = await run_in_threadpool(OP.preview, die, config, found, user, production)
    if p["disabled"]:
        raise HTTPException(status_code=409, detail={"code": "cannot_place", "message": "Not possible: %s." % ", ".join(p["disabled"])})
    if str(body.get("digest") or "") != p["digest"]:
        raise HTTPException(status_code=409, detail={"code": "stale_preview", "message": "The order changed since the preview; open the window again."})
    send = mail.get("send") is True
    if send:                                                              # everything that would refuse the mail is checked before the order moves
        if p["mail"]["disabled"]:
            raise HTTPException(status_code=422, detail={"code": "cannot_send", "message": "The mail cannot go: %s." % ", ".join(p["mail"]["disabled"])})
        if not p["mail"]["to"] and not OS.clean_addresses(mail.get("to")):
            raise HTTPException(status_code=422, detail={"code": "no_recipient", "message": "Type the supplier's e-mail address in To."})
        if OS.previous_sends(found) and mail.get("confirm_resend") is not True:
            raise HTTPException(status_code=409, detail={"code": "already_sent", "message": "This order was already sent; confirm to send it again."})
    placed, changes = await run_in_threadpool(_flow, O.mark_placed, die, config, order_id, R._email(user), body.get("ordered_on"), found)
    _audit_placed(user, die, config, order_id, placed, changes)
    record: dict = {"result": "skipped"}
    if send:                                                              # the mail first: the message says "sent by e-mail" only when it was
        try:
            tied = {s["id"] for s in O.allowed_suppliers(access.is_admin(user), production, die, config)}
            record = await run_in_threadpool(OS.send, die, config, O.get_order(die, config, order_id), user, production, cc=mail.get("cc"),
                                             subject=mail.get("subject"), body=mail.get("body"), confirm_resend=mail.get("confirm_resend") is True,
                                             to=mail.get("to"), save_address=mail.get("save_address") is True,
                                             may_save_address=str((placed.get("supplier") or {}).get("id") or "") in tied)
            R._audit(R._email(user), die, config, "send", "order_mail", order_id, {"to": record["to"], "cc": record["cc"], "result": record["result"],
                                                                                 "sha256": record["sha256"], "mode": record["mode"], "files": record["files"]})
        except (OS.SendError, O.OrderError) as exc:                       # the order is placed; the message goes without the e-mail sentence
            record = {"result": "failed", "code": exc.code, "message": str(exc)}
    text = p["message"]["mail" if record.get("result") == "sent" else "no_mail"]
    posted = await run_in_threadpool(OP.post_message, die, config, placed, R._email(user), text)
    posted["mailed_text"] = record.get("result") == "sent"
    if posted["new_thread"]:
        R._audit(R._email(user), die, config, "create", "thread", posted["thread_id"], {"order_id": order_id})
    R._audit(R._email(user), die, config, "create", "thread_message", posted["message_id"], {"thread_id": posted["thread_id"]})
    R._touch(die, config)
    return {"order": O.summary(placed), "changes": changes, "message": posted, "mail": record}


link_router = APIRouter(prefix="/api/order-links", tags=["production"])


def _link_notice(request: Request, die: str, config: str, newer: dict) -> Response:
    """The answer of a mailed link whose files are not the valid ones any more: 409, a short page for a browser and JSON (``order_link.newer_revision``) for a program,
    so that neither is ever saved as the ZIP.  It names the revision and its day, never a file."""
    import html
    from motor_ai_sim.api_errors import ApiError
    from motor_ai_sim.production import revision_alert
    number, day = newer["revision"], newer["date"]
    if "text/html" not in (request.headers.get("accept") or ""):
        raise ApiError(409, "order_link.newer_revision", "Revision %s of %s is valid for this order now. This link holds the ZIP that was sent before; add ?sent=1 to the link to download that ZIP." % (number, day),
                       {"revision": number, "date": day, "sent": "?sent=1"})
    e = html.escape
    page = ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><meta name=robots content=noindex>"
            "<title>Newer revision / 新版本</title><body style='font-family:sans-serif;max-width:640px;margin:3em auto;padding:0 1em;line-height:1.5'>"
            "<h2 style='color:#b45309'>Newer revision / 新版本</h2>"
            "<p>Revision <b>%s</b> of %s is valid for this order. It replaces files of the ZIP that was sent before; do not make parts from the replaced files.</p>"
            "<p lang=zh>本订单现行版本为 <b>%s</b>（%s）。它替换了之前发送的 ZIP 中的部分文件，请勿按被替换的文件制造零件。</p>"
            "<p><a href='%s' style='display:inline-block;background:#1d4ed8;color:#fff;padding:.7em 1.2em;border-radius:6px;text-decoration:none'>Open the valid revision / 打开现行版本</a></p>"
            "<p><a href='?sent=1' style='color:#6b7280'>Download the ZIP that was sent then / 下载当时发送的 ZIP</a></p></body></html>"
            % (e(number), e(day), e(number), e(day), e(revision_alert.link(die, config, number), quote=True)))
    return Response(content=page, status_code=409, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@link_router.get("/{token}")
async def order_link_download(request: Request, token: str):
    """The package of a sent order for the supplier: no login, an unguessable token, 14 days, every download logged.  Anything else is a plain 404.
    When a published revision replaced files of the order since, the link says that first (``_link_notice``); ``?sent=1`` gives the ZIP that was sent."""
    from motor_ai_sim.client_ip import from_request
    found = OS.find_link(token)
    if found and request.query_params.get("sent") != "1":
        looked = OS.open_link(found[0], found[1], token, count=False)
        newer = await run_in_threadpool(OF.newer_than_link, found[0], found[1], looked["meta"]) if looked else None
        if newer:
            R._audit("supplier-link", found[0], found[1], "view", "order_link", str(looked["meta"].get("order_id")), {"sha256": looked["meta"].get("sha256"), "newer_revision": newer["revision"]})
            return _link_notice(request, found[0], found[1], newer)
    opened = OS.open_link(found[0], found[1], token, from_request(request)) if found else None
    if opened is None:
        raise HTTPException(status_code=404, detail="This link is not valid (any more).")
    R._audit("supplier-link", found[0], found[1], "download", "order_link", str(opened["meta"].get("order_id")), {"sha256": opened["meta"].get("sha256")})
    return Response(content=opened["path"].read_bytes(), media_type="application/zip", headers={
        "Content-Disposition": "attachment; filename=\"%s\"" % "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in opened["name"]), "Cache-Control": "no-store"})
