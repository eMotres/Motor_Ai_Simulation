"""All orders across productions, one list (owner 2026-12-17: «Убери меню overview, а вместо нее сделай меню orders, где будут все выданные
ордера, чтобы можно было быстро смотреть, что заказано ... там проект, на который он ссылается, там сумма ордера ... кто исполнитель»).

``GET /api/orders`` returns only the rows and fields the caller may see, decided here per production by the existing rights (never a full
list filtered by the page):
* admins and the readers of a production's orders (owner / engineer / the holder of the orders-and-prices right): its orders; the money
  keys (``totals`` per currency, ``priced``) only with ``access.can_see_order_prices``;
* a factory member: only his own company's placed orders (``scope.own_orders``, the supplier view), never a total, never a project;
* anybody else (a customer, a project-only viewer): 403.
A production behind the NDA / verification gate the caller has not passed contributes nothing.  Totals are per currency, never summed across."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request

from motor_ai_sim import auth
from motor_ai_sim.production import access, models
from motor_ai_sim.production import order as O
from motor_ai_sim.production import shop_orders

router = APIRouter(prefix="/api/orders", tags=["orders"])

#: the money keys of a row: present only for who sees order prices
MONEY_KEYS = ("totals", "priced")


def _project_of(die: str, config: str) -> Optional[Dict[str, str]]:
    from motor_ai_sim.production import project_link
    try:
        p = project_link.linking_project(die, config)
    except Exception:                                       # noqa: BLE001 - no development store: no project
        return None
    return {"id": str(p.get("id") or ""), "title": str(p.get("title") or "")} if p else None


def _row(o: dict, production: dict, project: Optional[dict]) -> Dict[str, Any]:
    s = O.summary(o)
    return {"id": s["id"], "number": s["number"], "die": production.get("die"), "config": production.get("config"),
            "list": s.get("list") or "", "project": project, "supplier": (s.get("supplier") or {}).get("name") or "",
            "status": s.get("status"), "created_at": s.get("created_at"), "placed_on": s.get("placed_on"), "paid_on": s.get("paid_on"),
            "paid": s.get("status") == "paid", "lines": s["lines"], "pieces": s["pieces"],
            **({"shop_order_number": s["shop_order"]["number"]} if s.get("shop_order") else {})}


def _shop_row(o: dict, production: dict, project: Optional[dict], money: bool) -> Dict[str, Any]:
    lines = o.get("lines") or []
    row = {"id": o.get("id"), "number": o.get("number"), "die": production.get("die"), "config": production.get("config"), "list": "",
           "kind": "shop", "project": project, "supplier": o.get("shop") or "", "shop_order_number": o.get("shop_order_number") or "",
           "status": o.get("status"), "created_at": o.get("created_at"), "placed_on": o.get("ordered_on"), "paid_on": None, "paid": False,
           "received": o.get("status") == "received", "received_on": o.get("received_on"),
           "lines": len(lines), "pieces": sum(int(ln.get("qty") or 0) for ln in lines)}
    if money:
        row.update(totals={str(o.get("currency") or ""): shop_orders.total(o)}, priced=len(lines))
    return row


def _totals(die: str, config: str, o: dict) -> Dict[str, Any]:
    from motor_ai_sim.production import order_flow as F
    prices = F.prices_of(die, config, o["id"])
    totals: Dict[str, float] = {}
    for ln in o.get("lines") or []:
        p = prices.get(ln.get("part_id"))
        if p:
            totals[p["currency"]] = round(totals.get(p["currency"], 0.0) + p["unit_price"] * ln["qty"], 2)
    return {"totals": totals, "priced": sum(1 for ln in o.get("lines") or [] if prices.get(ln.get("part_id")))}


def rows_for(request: Request, user: dict) -> Optional[List[Dict[str, Any]]]:
    """The caller's rows, newest first; None = the caller reads no orders anywhere (403)."""
    from motor_ai_sim.production import routes as R, scope
    email = str(user.get("email") or "").strip().lower()
    admin = access.is_admin(user)
    out: List[Dict[str, Any]] = []
    reader = admin
    for rec in R._production_list_for(email, admin):
        die, config = str(rec.get("die") or ""), str(rec.get("config") or "")
        production = access.load_production(die, config)
        if production is None:
            continue
        try:
            if access.full_view_denial(request, user, production) is not None:
                continue
        except HTTPException:
            continue
        if access.can_read_orders(user, production):
            reader = True
            money = access.can_see_order_prices(user, production)
            project = _project_of(die, config)
            for o in O.list_orders(die, config):
                row = _row(o, production, project)
                if money:
                    row.update(_totals(die, config, o))
                out.append(row)
            for o in shop_orders.list_for(die, config):                 # purchases on an outside shop: order readers only, never a supplier
                out.append(_shop_row(o, production, project, money))
        else:
            company = scope.member_company(email, production)
            if company:
                reader = True
                for o in scope.own_orders(die, config, company):
                    out.append(_row(o, production, None))         # his company's placed orders: no project, no money
    if not reader:
        return None
    out.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return out


@router.get("/eur-rates")
def eur_rates(request: Request):
    """The ECB reference rates (units per 1 EUR) for the EUR column beside an order's own currency: the daily cache of the cost estimate, public figures, no
    order data.  ``date`` and ``rates`` are null when no rate is known."""
    if auth.resolve_user(request.headers.get("authorization")) is None:
        raise HTTPException(status_code=401, detail="Sign in required.")
    from motor_ai_sim.development import cost_estimate_fx as FX
    doc, status = FX.live_rates()
    return {"base": "EUR", "date": (doc or {}).get("date"), "rates": (doc or {}).get("rates"), "state": status["state"]}


@router.get("")
def all_orders(request: Request):
    user = auth.resolve_user(request.headers.get("authorization"))
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required.")
    rows = rows_for(request, user)
    if rows is None:
        raise HTTPException(status_code=403, detail="No production orders for this account.")
    return {"orders": rows}
