"""Routes of the invoice proposal (owner 2026-11-30).  Mounted by ``api.py`` next to the production router.  Every route passes the SAME
check as ``PUT .../costs`` (``access.can_edit_costs``: global admins and the production's owner / engineer), after the usual membership
and NDA gate; the factory, a project viewer and a non-member never reach them.  Not exposed through MCP.  Logic: ``production/invoice.py``."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from motor_ai_sim.production import access, invoice, invoice_assist, models, store
from motor_ai_sim.production import routes as R
from motor_ai_sim.waiting import in_waiting_thread

router = APIRouter(prefix="/api/production", tags=["production"])

_STATUS = {"not_configured": 503, "empty_bom": 422, "file_missing": 404, "too_many_reads": 429}


def _price_editor(request: Request, die: str, config: str) -> tuple[dict, dict]:
    user, production = access.require_member_with_full_view(request, die, config)
    if not access.can_edit_costs(user, production):
        raise HTTPException(status_code=403, detail={"code": "order_right_required", "message": "Invoices and prices need the orders and prices right of this production."})
    return user, production


@router.get("/{die}/{config}/invoices")
def list_invoices(request: Request, die: str, config: str):
    _price_editor(request, die, config)
    return {"proposals": [invoice.summary(p) for p in reversed(invoice.list_proposals(die, config))]}


@router.get("/{die}/{config}/invoices/{proposal_id}")
def get_invoice_proposal(request: Request, die: str, config: str, proposal_id: str):
    _price_editor(request, die, config)
    prop = invoice.get_proposal(die, config, proposal_id)
    if prop is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    return prop


@router.post("/{die}/{config}/invoices/{doc_id}/read")
async def read_invoice(request: Request, die: str, config: str, doc_id: str):
    """Read one invoice document with the server agent and store the proposal (nothing else changes).  ``?list=tooling`` matches the
    tooling order list.  A failed read answers 200 with ``status: "failed"`` and the reason code; a missing key is 503."""
    user, production = _price_editor(request, die, config)
    doc = invoice.invoice_document(die, config, doc_id)
    if doc is None or doc.get("archived"):
        raise HTTPException(status_code=404, detail="Invoice document not found")
    list_name = R._list_name(request)
    try:
        record = await in_waiting_thread(invoice.create_proposal, die, config, doc, R._email(user), list_name,
                                         R._bom_file(list_name), R._list_order_qty(production, list_name))
    except invoice.InvoiceError as exc:
        raise HTTPException(status_code=_STATUS.get(exc.code, 422), detail={"code": exc.code, "message": str(exc)})
    R._audit(R._email(user), die, config, "create", "invoice_proposal", record["id"],
             {"doc_id": doc_id, "sha256": record["sha256"], "status": record["status"], "lines": len(record["lines"])})
    return record


@router.post("/{die}/{config}/invoices/{proposal_id}/confirm")
async def confirm_invoice(request: Request, die: str, config: str, proposal_id: str):
    """Body ``{"all": true}`` or ``{"lines": [{"line_id", "unit_price"?, "currency"?, "lead_time_days"?, "ordered_on"?, "part_id"?}]}``:
    the corrections are re-validated; prices go to the costs sheet, lead times to procurement (the timeline)."""
    user, _production = _price_editor(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = None
    try:
        done = await run_in_threadpool(invoice.confirm, die, config, proposal_id, R._email(user), body)
    except LookupError:
        raise HTTPException(status_code=404, detail="Proposal not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    for ch in done["changes"]:
        R._audit(R._email(user), die, config, "update", "invoice_" + ch["what"], ch["part_id"],
                 {"old": ch["old"], "new": ch["new"], **done["audit"]})
    R._touch(die, config)
    return done


@router.post("/{die}/{config}/invoices/{proposal_id}/discard")
def discard_invoice(request: Request, die: str, config: str, proposal_id: str):
    user, _production = _price_editor(request, die, config)
    prop = invoice.discard_proposal(die, config, proposal_id, R._email(user))
    if prop is None:
        raise HTTPException(status_code=404, detail="Proposal not found or not open")
    R._audit(R._email(user), die, config, "update", "invoice_proposal", proposal_id, {"status": "discarded"})
    return prop


@router.post("/{die}/{config}/invoices/{doc_id}/assist")
async def assist_invoice(request: Request, die: str, config: str, doc_id: str):
    """The help assistant's one step (owner 2026-11-30): read the invoice document, confirm the SAFE lines through the same confirm, answer what was read /
    set / left (production/invoice_assist.py).  Same right as every invoice route; a doubtful line is returned as a question, never written."""
    user, production = _price_editor(request, die, config)
    doc = invoice.invoice_document(die, config, doc_id)
    if doc is None or doc.get("archived"):
        raise HTTPException(status_code=404, detail="Invoice document not found")
    list_name = R._list_name(request)
    try:
        rep = await in_waiting_thread(invoice_assist.run, die, config, doc, R._email(user), list_name, R._bom_file(list_name),
                                      R._list_order_qty(production, list_name))
    except invoice.InvoiceError as exc:
        raise HTTPException(status_code=_STATUS.get(exc.code, 422), detail={"code": exc.code, "message": str(exc)})
    R._audit(R._email(user), die, config, "create", "invoice_proposal", rep["proposal_id"], {"doc_id": doc_id, "via": "assistant", "status": rep["status"]})
    for ch in rep.pop("changes", []):
        R._audit(R._email(user), die, config, "update", "invoice_" + ch["what"], ch["part_id"],
                 {"old": ch["old"], "new": ch["new"], **(rep.get("audit") or {}), "via": "assistant"})
    if rep["applied"]:
        R._touch(die, config)
    return rep


@router.post("/{die}/{config}/invoices/{proposal_id}/undo")
async def undo_invoice(request: Request, die: str, config: str, proposal_id: str):
    """Give back what this proposal's confirms changed (old prices and lead times from the history of the proposal); a row edited since is left."""
    user, _production = _price_editor(request, die, config)
    try:
        done = await run_in_threadpool(invoice_assist.undo, die, config, proposal_id, R._email(user))
    except LookupError:
        raise HTTPException(status_code=404, detail="Proposal not found")
    for r in done["restored"]:
        R._audit(R._email(user), die, config, "update", "invoice_undo_" + r["what"], r["part_id"], {"restored": r, "proposal_id": proposal_id})
    if done["restored"]:
        R._touch(die, config)
    return done
