"""Access control for the production module: membership, NDA gate and caller
identity.  Contract: docs/PRODUCTION_MODULE_DESIGN.md section 2."""
from __future__ import annotations

from typing import Optional

from fastapi import Header, HTTPException, Request

from motor_ai_sim import auth, model3d, users
from motor_ai_sim.production import models, store


def _identity_from_request(request: Request) -> dict:
    return auth.caller_identity(request.headers.get("authorization"))


def _user_rec(email: str) -> Optional[dict]:
    return users.get_user(email)


def load_production(die: str, config: str) -> Optional[dict]:
    if not store.production_exists(die, config):
        return None
    return store.load_file(die, config, "production.json")


def is_admin(user: dict) -> bool:
    return bool(user.get("role") == "admin")


_is_admin = is_admin


def is_member(email: str, production: dict) -> Optional[str]:
    return models.is_member(email, production)


def can_edit(email: str, production: dict, is_admin: bool) -> bool:
    if is_admin:
        return True
    role = is_member(email, production)
    return role in ("owner", "engineer")


def can_propose(email: str, production: dict, is_admin: bool) -> bool:
    if is_admin:
        return True
    role = is_member(email, production)
    return role in ("owner", "engineer", "oem")


#: Fields of a costs payload / cost summary that carry OUR commercial terms - the margin, the selling price, a markup or a
#: quote - and never only what the motor costs (owner 2026-11-02: the factory sees costs only where the production has
#: ``share_costs_with_oem`` on, and even then never our margin or our selling price).
COMMERCIAL_COST_FIELDS = frozenset({
    "margin_pct", "margin", "price_per_motor", "order_price_total", "factory_price_per_motor",
    "markup", "markup_pct", "price", "selling_price", "sale_price",
    "quote", "quotes", "quote_id", "quote_total", "quoted_price",
    "price_source",          # which order / invoice a BOM price came from: our commercial side, never the factory's
})

#: What a caller sees of the production's money: everything (margin and selling price included), the PURCHASE view of the orders-and-prices right (the cost rows, the
#: cost totals, the price sources - never margin or selling price), the cost rows and cost totals only (the factory with ``share_costs_with_oem``), or nothing at all.
COST_VIEW_FULL, COST_VIEW_PURCHASE, COST_VIEW_COST_ONLY, COST_VIEW_NONE = "full", "purchase", "cost", "none"

#: The one commercial field the PURCHASE view keeps: where a BOM purchase price came from (which order / invoice) - the right-holder maintains those prices.
PURCHASE_KEEPS = frozenset({"price_source"})


def full_cost_access(user: dict, production: dict) -> bool:
    """Our own commercial view (margin, selling price, the whole cost summary): global admins, the production's owner, and - only while the production is in ``legacy``
    mode, so nothing changes at deploy - its engineers.  A holder of the orders-and-prices right who is none of these (the factory's named member) never gets it."""
    if is_admin(user):
        return True
    role = is_member(str(user.get("email") or ""), production)
    return role == "owner" or (role == "engineer" and models.order_rights_mode(production) == "legacy")


def cost_view(user: dict, production: dict) -> str:
    """The ONE rule for production money: admins, the production's owner (and legacy-mode engineers) see everything; a holder of the orders-and-prices right and an
    engineer without it (read only) see the purchase side (cost rows, cost totals, price sources) without margin or selling price; the factory sees the cost rows and cost totals only, and only with
    ``share_costs_with_oem`` on; anybody else - a project "viewer" (project_link) included - sees no cost at all."""
    if full_cost_access(user, production):
        return COST_VIEW_FULL
    from motor_ai_sim.production import scope
    if scope.is_scoped(user, production):
        return COST_VIEW_NONE                                       # a category-scoped supplier sees no money of ours, whatever the flags
    if can_order_and_price(user, production) or is_member(str(user.get("email") or ""), production) in ("owner", "engineer"):
        return COST_VIEW_PURCHASE                                    # an engineer without the right READS the purchase side (owner 2026-11-30: «показывать без права менять»)
    role = is_member(str(user.get("email") or ""), production)
    if role == "oem" and bool(production.get("share_costs_with_oem")):
        return COST_VIEW_COST_ONLY
    return COST_VIEW_NONE


def can_see_order_prices(user: dict, production: dict) -> bool:
    """Prices and totals inside an order: whoever has the full or the purchase money view (the right to change them is ``can_order_and_price``).  The factory's
    shared cost-only view never includes the order prices."""
    return cost_view(user, production) in (COST_VIEW_FULL, COST_VIEW_PURCHASE)


def can_view_costs(user: dict, production: dict) -> bool:
    return cost_view(user, production) != COST_VIEW_NONE


def _strip_commercial(value, keep: frozenset = frozenset()):
    if isinstance(value, dict):
        return {k: _strip_commercial(v, keep) for k, v in value.items() if str(k) in keep or str(k) not in COMMERCIAL_COST_FIELDS}
    if isinstance(value, list):
        return [_strip_commercial(v, keep) for v in value]
    return value


#: what a price copied from a supplier quote (``price_source`` kind "offer") never shows to a caller without the orders-and-prices right:
#: which supplier, which quote, who copied it.  The price itself follows the cost view as every purchase price does.
OFFER_IDENTITY = frozenset({"supplier", "offer_id", "by"})


def _strip_offer_identity(value):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "price_source" and isinstance(v, dict) and v.get("kind") == "offer":
                out[k] = {kk: vv for kk, vv in v.items() if kk not in OFFER_IDENTITY}
            else:
                out[k] = _strip_offer_identity(v)
        return out
    if isinstance(value, list):
        return [_strip_offer_identity(v) for v in value]
    return value


def costs_for_caller(user: dict, production: dict, payload: dict) -> dict:
    """Filter a response that carries costs (``/bom``, ``/costs``, a cost summary) for the caller: as it is for a full
    view, without any commercial field (recursively) for the factory, and empty for anybody else (fail closed - the
    routes refuse or strip earlier, this is the belt)."""
    level = cost_view(user, production)
    if level == COST_VIEW_FULL:
        return payload if can_order_and_price(user, production) else _strip_offer_identity(payload)
    if level == COST_VIEW_PURCHASE:
        out = _strip_commercial(payload, PURCHASE_KEEPS)
        return out if can_order_and_price(user, production) else _strip_offer_identity(out)
    if level == COST_VIEW_COST_ONLY:
        return _strip_commercial(payload)
    return {}


def can_order_and_price(user: dict, production: dict) -> bool:
    """THE right to create / edit / place / pay / cancel / delete orders and to see or change purchase prices (owner 2026-11-30, corrected the same day: «OEM имеет
    права для заказов», «Инженер только для просмотра»): a global admin, the production's owner, or a member NAMED with ``orders_prices`` - in practice the factory's
    (OEM) member the owner named; the right is never given by role, a production's other OEM members do not have it.  The engineer role alone implies it only while the
    production is in ``legacy`` mode (nothing changes at deploy); in ``explicit`` mode an engineer is view-only (orders, drawings, goods receipts) unless the owner
    named him as an exception."""
    if is_admin(user):
        return True
    email = str(user.get("email") or "")
    role = is_member(email, production)
    if role == "owner":
        return True
    if role == "engineer" and models.order_rights_mode(production) == "legacy":
        return True
    from motor_ai_sim.production import scope
    if scope.is_scoped(user, production):
        return False                                                # a category-scoped supplier never holds the price right (his quotes are separate)
    if role in ("engineer", "oem"):
        return models.RIGHT_ORDERS_PRICES in models.member_rights(email, production)
    return False


can_edit_costs = can_order_and_price                    # the price right IS the orders right (one test, one place)


def can_receive_goods(user: dict, production: dict) -> bool:
    """Recording a goods receipt (incoming inspection: quantities only) stays with every owner / engineer / admin of the production, as it is today, and with the
    holder of the orders right (this is the ONE place to change it)."""
    return can_edit(str(user.get("email") or ""), production, is_admin(user)) or can_order_and_price(user, production)


def can_read_orders(user: dict, production: dict) -> bool:
    """Who opens the orders (list, detail, files, layout): every owner / engineer / admin, and the holder of the orders right.  Prices inside only with the right."""
    return can_edit(str(user.get("email") or ""), production, is_admin(user)) or can_order_and_price(user, production)


def can_edit_procurement(email: str, production: dict, is_admin: bool) -> bool:
    if is_admin:
        return True
    role = is_member(email, production)
    return role in ("owner", "engineer", "oem")


def require_signed_in(request: Request) -> dict:
    user = auth.resolve_user(request.headers.get("authorization"))
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required.")
    return user


def require_member(request: Request, die: str, config: str) -> tuple[dict, dict]:
    user = require_signed_in(request)
    production = load_production(die, config)
    if production is None:
        raise HTTPException(status_code=404, detail="Production not found.")
    admin_flag = bool(user.get("role") == "admin")
    if not admin_flag and is_member(user["email"], production) is None:
        raise HTTPException(status_code=404, detail="Production not found.")
    from motor_ai_sim.production import scope
    scope.gate(request, user, production)                       # a category-scoped supplier: only the routes open to him, else 404
    return user, production


def full_view_denial(request: Request, user: dict, production: dict) -> Optional[dict]:
    """``None`` when ``user`` may open the production's content, else the 403 detail.  OEM members must have a signed NDA."""
    role = is_member(user["email"], production)
    if role == "oem" and not is_admin(user):
        identity = auth.caller_identity(request.headers.get("authorization"))
        rec = _user_rec(identity.get("id") or "")
        if not model3d.can_download(identity, rec):
            detail = model3d.denial_detail(identity, rec)
            return {"code": "nda_required", "message": str(detail)}
    return None


def require_member_with_full_view(request: Request, die: str, config: str) -> tuple[dict, dict]:
    user, production = require_member(request, die, config)
    denial = full_view_denial(request, user, production)
    if denial is not None:
        raise HTTPException(status_code=403, detail=denial, headers={"code": "nda_required"})
    return user, production


def require_reader(request: Request, die: str, config: str) -> tuple[dict, dict, str, Optional[dict]]:
    """A production MEMBER (with the NDA gate for the factory), an admin, or a member of the project that links this
    motor (``project_link``: derived at request time, read-only).

    Returns ``(user, production, role, viewer_ctx)``: ``role`` is the production role (``owner`` / ``engineer`` /
    ``oem``), ``"admin"`` for a global admin who is not a member, or ``"viewer"`` for a project member; ``viewer_ctx`` is
    ``{"project_id", "project_role"}`` for a viewer and ``None`` otherwise.  Anybody else gets 404, exactly like a
    missing production.  Only the read routes a viewer may use call this; every other route keeps ``require_member``."""
    from motor_ai_sim.production import project_link
    user = require_signed_in(request)
    production = load_production(die, config)
    if production is None:
        raise HTTPException(status_code=404, detail="Production not found.")
    email = str(user.get("email") or "")
    role = is_member(email, production)
    if role is not None:
        from motor_ai_sim.production import scope
        scope.gate(request, user, production)
        denial = None if is_admin(user) else full_view_denial(request, user, production)
        if denial is not None:
            raise HTTPException(status_code=403, detail=denial, headers={"code": "nda_required"})
        return user, production, role, None
    if is_admin(user):
        return user, production, "admin", None
    ctx = project_link.viewer_context(email, die, config)
    if ctx is None:
        raise HTTPException(status_code=404, detail="Production not found.")
    return user, production, project_link.VIEWER, ctx


def viewer_download_denial(request: Request) -> Optional[dict]:
    """A project viewer downloads a production FILE only with the signed NDA - the same gate as the factory's."""
    identity = auth.caller_identity(request.headers.get("authorization"))
    rec = _user_rec(identity.get("id") or "")
    if not model3d.can_download(identity, rec):
        return {"code": "nda_required", "message": str(model3d.denial_detail(identity, rec))}
    return None


def require_editor(request: Request, die: str, config: str) -> tuple[dict, dict]:
    user, production = require_member(request, die, config)
    is_admin = bool(user.get("role") == "admin")
    if not can_edit(user["email"], production, is_admin):
        raise HTTPException(status_code=403, detail="Editor access required.")
    return user, production


def require_editor_with_full_view(request: Request, die: str, config: str) -> tuple[dict, dict]:
    user, production = require_member_with_full_view(request, die, config)
    is_admin = bool(user.get("role") == "admin")
    if not can_edit(user["email"], production, is_admin):
        raise HTTPException(status_code=403, detail="Editor access required.")
    return user, production


def require_orders_reader(request: Request, die: str, config: str) -> tuple[dict, dict]:
    """The read routes of the orders: an editor (owner / engineer / admin) or the holder of the orders right (the factory's named member), behind the NDA gate."""
    user, production = require_member_with_full_view(request, die, config)
    if not can_read_orders(user, production):
        raise HTTPException(status_code=403, detail="Editor access required.")
    return user, production


def require_order_writer(request: Request, die: str, config: str) -> tuple[dict, dict]:
    """The routes that create or change an order, a manufacturer or a price: the holder of the orders right (admin, owner, or a member named with it), behind the NDA gate."""
    user, production = require_member_with_full_view(request, die, config)
    if not can_order_and_price(user, production):
        raise HTTPException(status_code=403, detail={"code": "order_right_required", "message": "Creating and changing orders and prices needs the orders and prices right of this production."})
    return user, production


def require_proposer_or_editor(request: Request, die: str, config: str) -> tuple[dict, dict]:
    user, production = require_member_with_full_view(request, die, config)
    is_admin = bool(user.get("role") == "admin")
    if not (can_edit(user["email"], production, is_admin) or can_propose(user["email"], production, is_admin)):
        raise HTTPException(status_code=403, detail="Member access required.")
    return user, production


def require_procurement_editor(request: Request, die: str, config: str) -> tuple[dict, dict]:
    user, production = require_member_with_full_view(request, die, config)
    is_adm = is_admin(user)
    if not can_edit_procurement(user["email"], production, is_adm):
        raise HTTPException(status_code=403, detail="Procurement editor access required.")
    return user, production


def require_schedule_editor_or_oem(request: Request, die: str, config: str) -> tuple[dict, dict, bool]:
    """Returns (user, production, is_full_editor).

    Full editors: owner, engineer, admin.
    OEM member has limited schedule editing rights (actuals for Ordering, Assembly, Testing).
    """
    user, production = require_member_with_full_view(request, die, config)
    is_adm = is_admin(user)
    is_ed = can_edit(user["email"], production, is_adm)
    role = is_member(user["email"], production)
    is_oem = (role == "oem")
    if not (is_ed or is_oem):
        raise HTTPException(status_code=403, detail="Schedule editor access required.")
    return user, production, is_ed
