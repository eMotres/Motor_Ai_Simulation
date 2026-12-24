"""Admin routes for the production module: ``/api/admin/production/*``.

Contract: docs/PRODUCTION_MODULE_DESIGN.md section 5.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from motor_ai_sim import auth, users
from motor_ai_sim.production import MEMBER_ROLES, access, models, store
from motor_ai_sim.production import categories as part_categories
from motor_ai_sim.production.access import _is_admin, load_production

router = APIRouter(prefix="/api/admin/production", tags=["admin-production"])


def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def _production_list_admin() -> list[dict]:
    root = store.production_root()
    out = []
    if not root.is_dir():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for c in sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")):
            p = c / "production.json"
            if not p.is_file():
                continue
            rec = store._read_json(p, default={})
            if not isinstance(rec, dict) or not rec.get("die"):
                continue
            rec = dict(rec)
            rec["members_without_nda"] = _members_without_nda(rec)
            out.append(rec)
    return out


def _members_without_nda(production: dict) -> list[str]:
    from motor_ai_sim import model3d as M3
    out = []
    for m in production.get("members") or []:
        if not isinstance(m, dict):
            continue
        email = m.get("email", "")
        rec = users.get_user(email)
        identity = {"id": email, "is_admin": False, "role": m.get("role", "oem")}
        if not M3.can_download(identity, rec):
            out.append(email)
    return out


# order numbers unique across all productions (owner 2026-12-17): the duplicates left from the per-production counter, read-only, and the
# audited renumber of ONE draft no supplier has seen (dry run by default).  Declared before "/{die}/{config}" so the paths never collide.
@router.get("/order-numbers/duplicates")
def admin_order_number_duplicates(admin_user: dict = Depends(auth.require_admin)):
    from motor_ai_sim.production import order_numbers
    return {"duplicates": order_numbers.duplicates()}


@router.post("/order-numbers/renumber")
async def admin_order_renumber(request: Request, admin_user: dict = Depends(auth.require_admin)):
    from motor_ai_sim.production import order_numbers
    body = await request.json()
    if not isinstance(body, dict) or not all(isinstance(body.get(k), str) and body.get(k) for k in ("die", "config", "order_id")):
        raise HTTPException(status_code=422, detail="die, config and order_id are required")
    if load_production(body["die"], body["config"]) is None:
        raise HTTPException(status_code=404, detail="No such production")
    try:
        return order_numbers.renumber(body["die"], body["config"], body["order_id"], str(admin_user.get("email") or ""),
                                      dry_run=body.get("dry_run", True) is not False)
    except order_numbers.RenumberError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": str(e)})


@router.put("/{die}/{config}/confirmations")
async def admin_confirmations(request: Request, die: str, config: str, admin_user: dict = Depends(auth.require_admin)):
    """Switch the confirmation of changes on for one production: {mode: "A" (new revisions only) | "B" (also the current files),
    engineers: bool, dry_run: bool (default true)}.  The dry run returns how many items each member would get."""
    from motor_ai_sim.production import confirmations as C
    production = load_production(die, config)
    if production is None:
        raise HTTPException(status_code=404, detail="No such production")
    body = await request.json()
    body = body if isinstance(body, dict) else {}
    try:
        if C.settings(production)["enabled"] and "mode" not in body:
            # switched on already: the settings (engineers, exclude, switch off), never the switch-on time / mode / baseline
            return {"settings": C.update_settings(die, config, production, str(admin_user.get("email") or ""), body)}
        return C.switch_on(die, config, production, str(admin_user.get("email") or ""), str(body.get("mode") or "A"),
                           bool(body.get("engineers")), body.get("dry_run", True) is not False)
    except C.ConfirmError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": str(e)})


@router.get("")
def admin_list(admin_user: dict = Depends(auth.require_admin)):
    return {"productions": _production_list_admin()}


@router.post("/{die}/{config}")
async def admin_create(request: Request, die: str, config: str, admin_user: dict = Depends(auth.require_admin)):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON body")
    title = body.get("title")
    if not isinstance(title, dict):
        raise HTTPException(status_code=400, detail="title required")
    try:
        order_quantity = int(body.get("order_quantity") or 0)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=422, detail="order_quantity: a whole number") from None
    members = models.normalize_members(body.get("members"))
    share_costs = bool(body.get("share_costs_with_oem", False))
    from motor_ai_sim import config_archive as _CA
    try:                                   # an archived configuration gets no Production record; never interleaved with an archive
        with _CA.admission(die, config):
            return _admin_create_unlocked(die, config, body, title, order_quantity, members, share_costs, admin_user)
    except _CA.Archived:
        raise HTTPException(status_code=409, detail="This configuration is archived; restore it in the catalog first")


def _admin_create_unlocked(die, config, body, title, order_quantity, members, share_costs, admin_user):
    # CREATE only (2026-12-17): this writes a fresh production.json and EMPTY parts / BOM / costs / process / documents / threads /
    # proposals / revisions.  On an existing production that wiped it; it is refused and nothing is written.  A title is changed through
    # .../translate/confirm, members through the members routes; there is no force flag.
    if (store.path_for(die, config) / "production.json").is_file():
        raise HTTPException(status_code=409, detail={"code": "production_exists",
                                                     "message": "This production already exists; creating it again would erase its parts, BOM, "
                                                                "documents and threads. Nothing was changed."})
    production = models.normalize_production({
        "title": title,
        "order_quantity": order_quantity,
        "members": members,
        "share_costs_with_oem": share_costs,
        "product_type": body.get("product_type"),
    }, die, config)
    store.save_file(die, config, "production.json", production)
    store.save_file(die, config, "parts.json", {"parts": []})
    store.save_file(die, config, "bom.json", {"rows": []})
    store.save_file(die, config, "costs.json", {"rows": [], "extras": [], "margin_pct": 0.0})
    store.save_file(die, config, "process.json", {"sections": []})
    store.save_file(die, config, "documents.json", {"documents": []})
    store.save_file(die, config, "threads.json", {"threads": []})
    store.save_file(die, config, "proposals.json", {"proposals": []})
    store.save_file(die, config, "revisions.json", {"revisions": []})
    store.append_audit(die, config, models.audit_entry(_email(admin_user), "create", "production", f"{die}/{config}", production))
    return production


@router.put("/{die}/{config}/share_costs")
@router.put("/{die}/{config}/share-costs")
async def admin_set_share_costs(request: Request, die: str, config: str, admin_user: dict = Depends(auth.require_admin)):
    if load_production(die, config) is None:
        raise HTTPException(status_code=404, detail="Production not found")
    body = await request.json()
    flag = bool(body.get("share_costs_with_oem", False))
    store.mutate_file(die, config, "production.json", lambda d: d.update({"share_costs_with_oem": flag, "updated_at": models._now()}))
    store.append_audit(die, config, models.audit_entry(_email(admin_user), "update", "share_costs_with_oem", f"{die}/{config}", {"share_costs_with_oem": flag}))
    return {"share_costs_with_oem": flag}


@router.delete("/{die}/{config}")
def admin_delete(die: str, config: str, admin_user: dict = Depends(auth.require_admin)):
    if load_production(die, config) is None:
        raise HTTPException(status_code=404, detail="Production not found")
    import shutil
    p = store.path_for(die, config)
    shutil.rmtree(p, ignore_errors=True)
    return {}


def _check_company(raw, role: str, who: str) -> None:
    """The "Supplier company" of a factory member (owner 2026-12-16): a company of the Directory on an oem row; null / "" removes it.  An
    unknown id is REFUSED, never dropped."""
    if raw is None or raw == "":
        return
    from motor_ai_sim.production import scope
    if role != "oem":
        raise HTTPException(status_code=422, detail="Only a factory (oem) member has a supplier company.")
    cid = scope.clean_company(raw, "oem")
    from motor_ai_sim.directory import service
    if not cid or not isinstance(service.get_company(cid), dict):
        raise HTTPException(status_code=422, detail="company_id of %s: not a company of the Directory" % who)


@router.put("/{die}/{config}/members")
async def admin_set_members(request: Request, die: str, config: str, admin_user: dict = Depends(auth.require_admin)):
    if load_production(die, config) is None:
        raise HTTPException(status_code=404, detail="Production not found")
    body = await request.json()
    incoming = body.get("members") if isinstance(body, dict) else None
    if not isinstance(incoming, list):                         # an empty list removes everybody; a body without the list is a mistake
        raise HTTPException(status_code=422, detail="members: the complete list of members")
    # "Parts he sees": an unknown category id is REFUSED, never dropped (dropping one would widen or empty a scope silently)
    stored = {str(m.get("email") or "").strip().lower(): m for m in (load_production(die, config) or {}).get("members") or [] if isinstance(m, dict)}
    untouched: dict = {}
    for m in incoming if isinstance(incoming, list) else []:
        raw = m.get("categories") if isinstance(m, dict) else None
        em = str(m.get("email") or "").strip().lower() if isinstance(m, dict) else ""
        if raw is not None and "categories" in (stored.get(em) or {}) and raw == stored[em]["categories"]:
            untouched[em] = raw                               # an untouched legacy value stays exactly as stored (it reads fail-closed)
            continue
        if raw is not None and (not isinstance(raw, list) or any(part_categories.normalize(str(c).strip().lower()) is None for c in raw)):
            raise HTTPException(status_code=422, detail="categories of %s: a list of %s ([] = no part), or null to remove the limit"
                                % (m.get("email"), ", ".join(part_categories.known_ids())))
        if raw is not None and str(m.get("role") or "oem") != "oem":
            raise HTTPException(status_code=422, detail="Only a factory (oem) member is limited to part categories.")
    for m in incoming if isinstance(incoming, list) else []:
        if isinstance(m, dict) and "company_id" in m:
            _check_company(m.get("company_id"), str(m.get("role") or "oem"), str(m.get("email") or ""))

    def put(d):
        # a row that does not mention ``rights`` keeps the rights it has (an older client that sends only email + role must not strip them silently)
        have = {str(m.get("email") or "").strip().lower(): m for m in d.get("members") or [] if isinstance(m, dict)}
        rows = []
        for m in (incoming if isinstance(incoming, list) else []):
            old = have.get(str(m.get("email") or "").strip().lower(), {}) if isinstance(m, dict) else {}
            keep = {k: old[k] for k in ("rights", "company_id") if k not in m and old.get(k)}     # nor its supplier company
            if "categories" not in m and old.get("categories") is not None:       # a scope, even an empty one, stays unless null is sent (fail closed)
                keep["categories"] = old["categories"]
            rows.append({**m, **keep} if isinstance(m, dict) else m)
        members = models.normalize_members(rows)
        for row in members:                                                         # an untouched or omitted stored value: as stored, not cleaned
            old = have.get(row["email"]) or {}
            if row.get("role") == "oem" and old.get("categories") is not None and (row["email"] in untouched or not any(
                    isinstance(m, dict) and str(m.get("email") or "").strip().lower() == row["email"] and "categories" in m for m in incoming)):
                row["categories"] = old["categories"]
        d.update({"members": members, "updated_at": models._now()})
    store.mutate_file(die, config, "production.json", put)
    members = (load_production(die, config) or {}).get("members") or []
    store.append_audit(die, config, models.audit_entry(_email(admin_user), "update", "members", f"{die}/{config}", {"members": members}))
    return {}


@router.post("/{die}/{config}/members")
async def admin_add_member(request: Request, die: str, config: str, admin_user: dict = Depends(auth.require_admin)):
    if load_production(die, config) is None:
        raise HTTPException(status_code=404, detail="Production not found")
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON body")
    email = str(body.get("email") or "").strip().lower()
    role = str(body.get("role") or "oem")
    if not email:
        raise HTTPException(status_code=400, detail="email required")
    if role not in MEMBER_ROLES:
        raise HTTPException(status_code=400, detail="invalid role")
    # "Parts he sees" (scope.py): ``categories`` = a list of category ids for an oem member, [] / null = the whole production; absent = unchanged
    from motor_ai_sim.production import scope
    if "categories" in body:
        raw = body.get("categories")
        if raw is not None and (not isinstance(raw, list) or any(part_categories.normalize(str(c).strip().lower()) is None for c in raw)):
            raise HTTPException(status_code=422, detail="categories: a list of %s ([] = no part), or null to remove the limit"
                                % ", ".join(part_categories.known_ids()))
        if raw is not None and role != "oem":
            raise HTTPException(status_code=422, detail="Only a factory (oem) member is limited to part categories.")
    # "Supplier company": absent = unchanged, null / "" = removed, an id = a company of the Directory
    if "company_id" in body:
        _check_company(body.get("company_id"), role, email)
    seen: dict = {}

    def mut(d):
        members = list(d.get("members") or [])
        old_row = next((m for m in members if m.get("email") == email), None)
        seen["old"] = scope.clean_categories((old_row or {}).get("categories"), str((old_row or {}).get("role") or ""))
        members = [m for m in members if m.get("email") != email]
        row = {"email": email, "role": role}
        # an unscoped factory member keeps his orders right on an edit of his own row (a role CHANGE to factory still drops it)
        if old_row and old_row.get("rights") and (role in ("owner", "engineer") or (role == "oem" and old_row.get("role") == "oem")):
            row["rights"] = models.clean_rights(old_row.get("rights"), role)
        cats = scope.clean_categories(body.get("categories") if "categories" in body else (old_row or {}).get("categories"), role)
        if cats is not None:                                    # [] = scoped with no part; only an explicit null removes the limit
            row["categories"] = cats
            row.pop("rights", None)                             # a scoped supplier never holds the orders-and-prices right
        seen["new"] = cats
        company = scope.clean_company(body.get("company_id") if "company_id" in body else (old_row or {}).get("company_id"), role)
        if company:
            row["company_id"] = company
        seen["company"] = ((old_row or {}).get("company_id"), company)
        members.append(row)
        d["members"] = models._unique_members(members)
        d["updated_at"] = models._now()

    store.mutate_file(die, config, "production.json", mut)
    snap = {"role": role}
    if seen.get("old") != seen.get("new"):
        snap["categories"] = {"old": seen.get("old"), "new": seen.get("new")}
    if seen["company"][0] != seen["company"][1]:
        snap["company_id"] = {"old": seen["company"][0], "new": seen["company"][1]}
    store.append_audit(die, config, models.audit_entry(_email(admin_user), "update", "members", email, snap))
    return {}


@router.get("/{die}/{config}/scope-preview")
def admin_scope_preview(die: str, config: str, categories: Optional[str] = None, email: str = "", admin_user: dict = Depends(auth.require_admin)):
    """What a factory member limited to ``categories`` would see in this production: the exact parts and files, and the parts of those
    categories that are only PROPOSED (not confirmed, so hidden from him).  Three states, never mixed up: ``categories`` absent = All (the
    whole production), present but empty = NO part, comma separated ids = those.  With ``email`` of a member: also what he gains and loses
    against his current setting, and his STORED value as it is (``current_raw``, with ``current_unknown`` ids to repair).  Read only."""
    from motor_ai_sim.production import scope
    production = load_production(die, config)
    if production is None:
        raise HTTPException(status_code=404, detail="Production not found")
    cats = None if categories is None else [c for c in (part_categories.normalize(x.strip().lower()) for x in categories.split(",")) if c]
    out = scope.preview(die, config, cats) if cats is not None else {"categories": None, "whole_production": True}
    out["choices"] = [{"id": c["id"], "en": c["en"], "zh": c["zh"]} for c in part_categories.CATEGORIES]
    if email:
        cur = scope.member_categories(email, production)
        raw = next((m.get("categories") for m in production.get("members") or []
                    if isinstance(m, dict) and str(m.get("email") or "").strip().lower() == email.strip().lower()), None)
        out["current_raw"] = raw
        out["current_unknown"] = [str(x) for x in (raw if isinstance(raw, list) else [raw] if raw is not None else [])
                                  if part_categories.normalize(str(x).strip().lower()) is None]
        if cur is not None and cats is not None:
            before, after = scope.preview(die, config, cur), out
            ids = lambda pv, k: {x.get("id") if k == "parts" else x.get("file_id") for x in pv[k]}       # noqa: E731
            out["gains"] = {k: sorted(ids(after, k) - ids(before, k)) for k in ("parts", "files")}
            out["loses"] = {k: sorted(ids(before, k) - ids(after, k)) for k in ("parts", "files")}
        out["current"] = sorted(cur) if cur is not None else None
    return out


@router.delete("/{die}/{config}/members/{email}")
def admin_remove_member(die: str, config: str, email: str, admin_user: dict = Depends(auth.require_admin)):
    if load_production(die, config) is None:
        raise HTTPException(status_code=404, detail="Production not found")
    email = email.strip().lower()

    def mut(d):
        d["members"] = [m for m in d.get("members", []) if m.get("email") != email]
        d["updated_at"] = models._now()

    store.mutate_file(die, config, "production.json", mut)
    store.append_audit(die, config, models.audit_entry(_email(admin_user), "update", "members", email, {"removed": True}))
    return {}


# ── who may order and see prices: the switch per production and the dry run of the migration (owner 2026-11-30) ──

def _caps(production: dict, mode: str, email: str, role: str) -> dict:
    """What one member can do under ``mode``: write orders / prices, see the BOM's money, record a goods receipt."""
    p = {**production, "order_rights": mode}
    u = {"email": email, "role": "user"}
    return {"orders_and_prices": access.can_order_and_price(u, p), "cost_view": access.cost_view(u, p), "goods_receipt": access.can_receive_goods(u, p)}


_COST_RANK = {"none": 0, "cost": 1, "purchase": 2, "full": 3}


def _worse(now: dict, then: dict) -> list:
    """What the member has now and would not have under the other mode (the orders-and-prices right, or a higher level of the cost view)."""
    out = []
    if now["orders_and_prices"] and not then["orders_and_prices"]:
        out.append("orders_and_prices")
    if _COST_RANK.get(now["cost_view"], 0) > _COST_RANK.get(then["cost_view"], 0):
        out.append("cost_view")
    return out


@router.get("/rights-migration")
def rights_migration(admin_user: dict = Depends(auth.require_admin)):
    """READ-ONLY: for every production, its members with what each can do today (the production's own mode) and under ``explicit``, and who LOSES (engineers: the
    right and the money view) or GAINS (nobody by role: a named OEM member already has the right in both modes) if it is switched.  Nothing is written."""
    out = []
    for rec in _production_list_admin():
        mode = models.order_rights_mode(rec)
        members = []
        for m in rec.get("members") or []:
            if not isinstance(m, dict):
                continue
            email, role = str(m.get("email") or ""), str(m.get("role") or "oem")
            now, then = _caps(rec, mode, email, role), _caps(rec, "explicit", email, role)
            members.append({"email": email, "role": role, "rights": models.clean_rights(m.get("rights"), role), "named": models.RIGHT_ORDERS_PRICES in models.clean_rights(m.get("rights"), role),
                            "now": now, "explicit": then, "loses": _worse(now, then), "gains": _worse(then, now)})
        out.append({"die": rec.get("die"), "config": rec.get("config"), "title": (rec.get("title") or {}).get("en") if isinstance(rec.get("title"), dict) else None,
                    "mode": mode, "members": members, "lose_count": sum(1 for x in members if x["loses"]), "gain_count": sum(1 for x in members if x["gains"]),
                    "holders_explicit": [x["email"] for x in members if x["explicit"]["orders_and_prices"]]})
    return {"productions": out, "lose_total": sum(x["lose_count"] for x in out), "gain_total": sum(x["gain_count"] for x in out)}


@router.put("/{die}/{config}/order-rights")
async def admin_set_order_rights(request: Request, die: str, config: str, admin_user: dict = Depends(auth.require_admin)):
    """``{"mode": "legacy" | "explicit"}`` - reversible; ``explicit`` only after the owner named who holds the right (``rights-migration`` lists who would lose it)."""
    if load_production(die, config) is None:
        raise HTTPException(status_code=404, detail="Production not found")
    body = await request.json()
    mode = (body or {}).get("mode") if isinstance(body, dict) else None
    if mode not in models.ORDER_RIGHTS_MODES:
        raise HTTPException(status_code=422, detail="mode is 'legacy' or 'explicit'.")
    store.mutate_file(die, config, "production.json", lambda d: d.update({"order_rights": mode, "updated_at": models._now()}))
    store.append_audit(die, config, models.audit_entry(_email(admin_user), "update", "order_rights", f"{die}/{config}", {"mode": mode}))
    return {"order_rights": mode}
