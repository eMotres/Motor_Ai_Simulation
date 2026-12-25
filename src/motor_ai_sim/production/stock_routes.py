"""Stock routes (Orders design PR 4).  The stock is ONE company-wide list built from every production's shop orders, so its readers are
not decided by membership of a production (review of #1217):
* readers: admins and STAFF accounts (``development.access.is_staff``: an enabled account with the GLOBAL role admin or engineer, never an
  MCP agent, never a factory account, never a project role);
* an account that is a factory (oem) member of ANY production gets 403, whatever else it is, unless it is an admin; so does a customer;
* money (unit costs, landed costs) only for admins and staff who hold the orders-and-prices right in some production;
* a source names its production and order only to who may read that production's orders; otherwise it shows the shop and the quantity.
Corrections: admins and the staff holders of the right."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Request

from motor_ai_sim import auth
from motor_ai_sim.production import access, stock

router = APIRouter(prefix="/api/stock", tags=["stock"])


def _who(request: Request) -> tuple:
    """(user, money, readable): readable = the (die, config) whose orders the caller may read, None = all (admin).  403 for a non-reader."""
    user = auth.resolve_user(request.headers.get("authorization"))
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required.")
    money, readable = rights(user)
    return user, money, readable


def rights(user: dict) -> tuple:
    """(money, readable) of ``_who`` for a signed-in person.  403 for a non-reader."""
    from motor_ai_sim.development import access as DA
    from motor_ai_sim.production import models, routes as R
    email = str(user.get("email") or "").strip().lower()
    if access.is_admin(user):
        return True, None                             # FIRST: an admin once listed as oem somewhere (a test, a mistake) still reads
    member_of = [access.load_production(str(rec.get("die") or ""), str(rec.get("config") or "")) for rec in R._production_list_for(email, False)]
    member_of = [p for p in member_of if p is not None]
    if any(models.is_member(email, p) == "oem" for p in member_of):
        raise HTTPException(status_code=403, detail="The stock is not shared with this account.")       # a factory member: never, whatever else
    if not DA.is_staff(user):
        raise HTTPException(status_code=403, detail="The stock is not shared with this account.")
    readable = {(p.get("die"), p.get("config")) for p in member_of if access.can_read_orders(user, p)}
    money = any(access.can_order_and_price(user, p) for p in member_of)
    return money, readable


@router.get("")
def list_stock(request: Request):
    _user, money, readable = _who(request)
    return {"items": [stock.project(it, money, readable) for it in stock.items()], "money": money, "can_correct": money}


@router.post("/corrections")
async def correct_stock(request: Request):
    user, money, _readable = _who(request)
    if not money:
        raise HTTPException(status_code=403, detail="Correcting the stock needs the orders-and-prices right.")
    try:
        return {"entry": stock.correct(str(user.get("email") or ""), await request.json())}
    except stock.StockError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": str(e)})
