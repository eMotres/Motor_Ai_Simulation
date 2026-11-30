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

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from motor_ai_sim.production import access, categories, order as O, store
from motor_ai_sim.production import routes as R

router = APIRouter(prefix="/api/production", tags=["production"])


def _editor(request: Request, die: str, config: str) -> tuple[dict, dict]:
    return access.require_editor_with_full_view(request, die, config)


def _fail(exc: O.OrderError):
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})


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
    user, production = _editor(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="A JSON object is expected.")
    list_name = R._list_name(request)
    allowed = await run_in_threadpool(O.allowed_suppliers, access.is_admin(user), production, die, config)
    try:
        created = await run_in_threadpool(O.make_order, die, config, R._email(user), list_name, R._bom_file(list_name), body.get("supplier_id"),
                                          body.get("items"), R._list_order_qty(production, list_name), allowed)
    except O.OrderError as exc:
        raise _fail(exc)
    R._audit(R._email(user), die, config, "create", "order", created["id"],
             {"supplier": created["supplier"], "lines": [{"part_id": ln["part_id"], "qty": ln["qty"]} for ln in created["lines"]], "po": created["po"]})
    R._touch(die, config)
    return {"order": created, **O.summary(created)}


@router.get("/{die}/{config}/orders")
def list_orders(request: Request, die: str, config: str):
    _editor(request, die, config)
    return {"orders": [O.summary(o) for o in reversed(O.list_orders(die, config))]}


@router.get("/{die}/{config}/orders/{order_id}")
def get_order(request: Request, die: str, config: str, order_id: str):
    _editor(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return found


def _order(request: Request, die: str, config: str, order_id: str) -> tuple[dict, dict, dict]:
    user, production = _editor(request, die, config)
    found = O.get_order(die, config, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return user, production, found


def _attachment(data: bytes, name: str, media: str) -> Response:
    return Response(content=data, media_type=media, headers={"Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
        "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in name), urllib.parse.quote(name)), "Cache-Control": "no-store"})


@router.get("/{die}/{config}/orders/{order_id}/order.xlsx")
def download_order_xlsx(request: Request, die: str, config: str, order_id: str):
    user, production, found = _order(request, die, config, order_id)
    data = O.build_xlsx(found, str((production.get("title") or {}).get("en") or "") if isinstance(production.get("title"), dict) else "")
    R._audit(R._email(user), die, config, "download", "order_xlsx", order_id, {"supplier": found["supplier"], "lines": len(found["lines"])})
    return _attachment(data, "order_%s.xlsx" % order_id[-8:], O_XLSX)


O_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/{die}/{config}/orders/{order_id}/package.zip")
async def download_order_zip(request: Request, die: str, config: str, order_id: str):
    """The ZIP of the order's files; 404 when no chosen part has a file (there is no ZIP then).  One log line per file BEFORE anything is sent."""
    user, _production, found = _order(request, die, config, order_id)
    try:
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
    return _attachment(data, "order_%s_package.zip" % order_id[-8:], "application/zip")


@router.post("/{die}/{config}/orders/{order_id}/placed")
async def order_placed(request: Request, die: str, config: str, order_id: str):
    """The explicit step: the order WAS placed with the supplier.  Body ``{"ordered_on"?: "YYYY-MM-DD"}``.  Writes the supplier, the order date
    and the ordered quantity into the procurement rows of the ordered parts."""
    user, _production = _editor(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    try:
        placed, changes = await run_in_threadpool(O.mark_placed, die, config, order_id, R._email(user), (body or {}).get("ordered_on") if isinstance(body, dict) else None)
    except O.OrderError as exc:
        raise _fail(exc)
    for ch in changes:
        R._audit(R._email(user), die, config, "update", "order_procurement", ch["part_id"], {"order_id": order_id, "old": ch["old"], "new": ch["new"]})
    R._audit(R._email(user), die, config, "update", "order", order_id, {"status": "placed", "placed_on": placed["placed_on"]})
    R._touch(die, config)
    return {"order": placed, "changes": changes}


@router.post("/{die}/{config}/orders/{order_id}/discard")
async def discard_order(request: Request, die: str, config: str, order_id: str):
    """Discard a draft order (a trial package): the order and its PO draft are marked cancelled, not deleted.  Editors only; audited."""
    user, _production = _editor(request, die, config)
    try:
        cancelled = await run_in_threadpool(O.cancel_order, die, config, order_id, R._email(user))
    except O.OrderError as exc:
        raise _fail(exc)
    R._audit(R._email(user), die, config, "update", "order", order_id, {"status": "cancelled", "po": cancelled.get("po")})
    return {"order": O.summary(cancelled)}


@router.post("/{die}/{config}/order/suppliers")
async def add_supplier(request: Request, die: str, config: str):
    """The editor adds the manufacturer she orders from (legal_name, local_name, country, city, contact_person, email, phone, role).  Creates the
    Directory company - flagged ``needs_review`` for the administrators - and ties it to THIS production, or ties an existing company of exactly that
    name.  The answer is ``{supplier: {id, name, roles}, created}``: nothing else of the Directory is shown."""
    user, _production = _editor(request, die, config)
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
    user, production = _editor(request, die, config)
    if not O.remove_supplier(die, config, company_id):
        raise HTTPException(status_code=404, detail="This company is not in the production's own list.")
    R._audit(R._email(user), die, config, "update", "order_supplier", company_id, {"removed": True})
    return {"suppliers": O.allowed_suppliers(access.is_admin(user), production, die, config)}
