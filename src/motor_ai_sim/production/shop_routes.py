"""Routes of the shop orders (production.shop_orders; Orders design PR 2).  Created and edited by admins and the holders of the
orders-and-prices right of the production (``access.require_order_writer``); read by the order readers (``require_orders_reader``), with
the money only for who has the order-price view.  There is deliberately no send, mail, PO or supplier route for a shop order."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from motor_ai_sim.production import access, models, store
from motor_ai_sim.production import shop_orders as S

router = APIRouter(prefix="/api/production", tags=["production-shop-orders"])


def _fail(e: S.ShopOrderError) -> HTTPException:
    return HTTPException(status_code=e.status, detail={"code": e.code, "message": str(e)})


def _part_ids(die: str, config: str) -> set:
    return {str(p.get("id")) for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)}


def _target_check(user: dict):
    """An allocation to ANOTHER production: it exists, the caller may order and price there, and the part is one of its parts."""
    def check(die: str, config: str, part_id: str) -> None:
        production = access.load_production(die, config)
        if production is None or not (access.is_admin(user) or access.can_order_and_price(user, production)):
            raise S.ShopOrderError("bad_allocation", f"You cannot allocate to the production {die} / {config}.", 403)
        if part_id and part_id not in _part_ids(die, config):
            raise S.ShopOrderError("unknown_part", f"The production {die} / {config} has no such part.")
    return check


def _audit(who: str, die: str, config: str, action: str, order: dict, via: str = "") -> None:
    """Into the shop orders' OWN audit (``shop_orders_audit.jsonl``), never the production's ``audit.jsonl``: that one is read by the
    Changes tab, the digest e-mails and the owner report, which factory members and customers reach (review of #1215)."""
    S.append_audit(die, config, models.audit_entry(who, action, "shop_order", order["id"],
                                                       {"number": order.get("number"), "shop": order.get("shop"),
                                                        "shop_order_number": order.get("shop_order_number"), "status": order.get("status"),
                                                        "lines": len(order.get("lines") or []), "currency": order.get("currency"),
                                                        "total": S.total(order), **({"via": via} if via else {})}))


def record(user: dict, die: str, config: str, body, via: str = "") -> dict:
    """The save of ``create_shop_order``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    who = str(user.get("email") or "")
    o = S.create(die, config, who, body, _part_ids(die, config), _target_check(user))
    _audit(who, die, config, "create", o, via)
    return o


def change(user: dict, die: str, config: str, order_id: str, body, via: str = "") -> dict:
    """The save of ``update_shop_order``.  ``via``: as in ``record``."""
    who = str(user.get("email") or "")
    o = S.update(die, config, order_id, who, body, _part_ids(die, config), _target_check(user))
    _audit(who, die, config, "update", o, via)
    return o


@router.get("/{die}/{config}/shop-orders")
def list_shop_orders(request: Request, die: str, config: str):
    user, production = access.require_orders_reader(request, die, config)
    money = access.can_see_order_prices(user, production)
    return {"orders": [S.project(o, money) for o in reversed(S.list_for(die, config))], "money": money}


@router.get("/{die}/{config}/shop-orders/{order_id}")
def get_shop_order(request: Request, die: str, config: str, order_id: str):
    user, production = access.require_orders_reader(request, die, config)
    o = S.get(die, config, order_id)
    if o is None:
        raise HTTPException(status_code=404, detail="No such shop order.")
    return {"order": S.project(o, access.can_see_order_prices(user, production))}


@router.post("/{die}/{config}/shop-orders")
async def create_shop_order(request: Request, die: str, config: str):
    user, _production = access.require_order_writer(request, die, config)
    try:
        return {"order": S.project(record(user, die, config, await request.json()), True)}
    except S.ShopOrderError as e:
        raise _fail(e)


@router.patch("/{die}/{config}/shop-orders/{order_id}")
async def update_shop_order(request: Request, die: str, config: str, order_id: str):
    user, _production = access.require_order_writer(request, die, config)
    try:
        return {"order": S.project(change(user, die, config, order_id, await request.json()), True)}
    except S.ShopOrderError as e:
        raise _fail(e)


@router.get("/{die}/{config}/shop-costs")
def shop_costs(request: Request, die: str, config: str):
    """What this production's cost counts from shop purchases: its allocations (from any production's shop orders) with the landed cost -
    goods + its share of the fees - per currency, never summed across.  Money: the order-price view only."""
    user, production = access.require_orders_reader(request, die, config)
    if not access.can_see_order_prices(user, production):
        raise HTTPException(status_code=403, detail="The order prices are not shared with you.")
    rows = S.allocated_to(die, config)
    totals: dict = {}
    for r in rows:
        totals[r["currency"]] = totals.get(r["currency"], 0) + r["landed_cents"]
    return {"rows": rows, "totals": {c: v / 100 for c, v in sorted(totals.items())}}


@router.post("/{die}/{config}/shop-orders/parse")
async def parse_shop_lines(request: Request, die: str, config: str):
    """Lines from a pasted table or CSV (nothing is written)."""
    access.require_order_writer(request, die, config)
    body = await request.json()
    try:
        return S.parse_lines(body.get("text") if isinstance(body, dict) else "")
    except S.ShopOrderError as e:
        raise _fail(e)
