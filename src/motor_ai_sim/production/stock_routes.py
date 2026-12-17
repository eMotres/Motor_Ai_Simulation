"""Stock routes (Orders design PR 4).  Who reads: admins, staff engineers and the order readers of any production who are not factory
members; money (unit costs) only for admins and the holders of the orders-and-prices right of some production.  Factory members and
customers: 403.  Corrections: admins and those holders."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Request

from motor_ai_sim import auth
from motor_ai_sim.production import access, stock

router = APIRouter(prefix="/api/stock", tags=["stock"])


def _who(request: Request) -> tuple:
    """(user, reader, writer): writer = may correct and sees money."""
    from motor_ai_sim.production import models, routes as R
    user = auth.resolve_user(request.headers.get("authorization"))
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required.")
    if access.is_admin(user):
        return user, True, True
    email = str(user.get("email") or "").strip().lower()
    reader = writer = False
    for rec in R._production_list_for(email, False):
        production = access.load_production(str(rec.get("die") or ""), str(rec.get("config") or ""))
        if production is None or models.is_member(email, production) == "oem":
            continue                                        # the factory never reads our stock
        if access.can_read_orders(user, production):
            reader = True
        if access.can_order_and_price(user, production):
            writer = True
    reader = reader or str(user.get("role") or "") == "engineer"
    return user, reader, writer


@router.get("")
def list_stock(request: Request):
    _user, reader, writer = _who(request)
    if not reader:
        raise HTTPException(status_code=403, detail="The stock is not shared with this account.")
    return {"items": [stock.project(it, writer) for it in stock.items()], "money": writer, "can_correct": writer}


@router.post("/corrections")
async def correct_stock(request: Request):
    user, _reader, writer = _who(request)
    if not writer:
        raise HTTPException(status_code=403, detail="Correcting the stock needs the orders-and-prices right.")
    try:
        return {"entry": stock.correct(str(user.get("email") or ""), await request.json())}
    except stock.StockError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": str(e)})
