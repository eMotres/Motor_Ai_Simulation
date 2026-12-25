"""``page.open``: which places of ``assistant_pages`` are open to this person, and the card that opens one (owner 2026-12-25).

The rule of a place is the rule by which the page shows its tab or its button.  Nothing is written here and the card is no permission: the page asks again."""
from __future__ import annotations

from typing import Any, Optional

from motor_ai_sim import assistant_pages as pages
from motor_ai_sim.production import access, order_bom, scope
from motor_ai_sim.production import assistant_orders as AO


def _role(user: dict) -> str:
    return str(user.get("role") or "").lower()


def _edit(user: dict, production: dict) -> bool:
    from motor_ai_sim.production import assistant_boards
    return assistant_boards.may_edit(user, production)


#: the tabs of a member with a category limit (``SCOPED_TABS`` of the page); he reads and uploads there
SCOPED = ("bom", "documents", "checklist", "discussion", "changes")

#: a production this person sees in full (``AO._member``) -> may he use the place
PRODUCTION = {
    "member": lambda _user, _p: True,
    "edit": _edit,
    "orders": access.can_order_and_price,
    "admin": lambda user, _p: access.is_admin(user),
    "tooling": lambda user, p: _edit(user, p) or bool(order_bom.bom_rows(p["die"], p["config"], True)),
    "motor": lambda _user, p: (p.get("product_type") or "motor") != "electronics",
}


def _in_production(p: pages.Place, user: dict, production: dict) -> bool:
    return PRODUCTION[p.right](user, production) and (p.view in SCOPED or not scope.is_scoped(user, production))


def _motors(user: dict, project: dict) -> bool:
    from motor_ai_sim.development import access as DA, project_type
    return project_type.of(project) in ("motor", "controller") or bool(DA.visible_motor_links(user, project))


def _staff(user: dict) -> bool:
    from motor_ai_sim.development import access as DA
    return DA.is_engineer(user)


def _production_link(user: dict, project: dict) -> bool:
    from motor_ai_sim.development import project_type
    return _staff(user) and not project_type.is_motor(project)


def _production_tab(user: dict, project: dict) -> bool:
    from motor_ai_sim.development import productions
    if _production_link(user, project):
        return True
    for link in [*(project.get("linked_motors") or []), *(project.get("linked_productions") or [])]:
        entry = productions._entry(user, project, link) if isinstance(link, dict) else None
        if entry is not None and entry["access"] != "none":
            return True
    return False


def _project_rules() -> dict:
    from motor_ai_sim.development import access as DA, assistant_projects as AP, certification, project_contract, project_type
    from motor_ai_sim.development.quote_routes import quote_shared
    return {
        "view": lambda _user, _p: True,
        "specification": DA.can_edit_spec,
        "editor": AP._editor,
        "admin": lambda user, _p: access.is_admin(user),
        "motors": _motors,
        "motors_admin": lambda user, p: access.is_admin(user) and _motors(user, p),
        "motors_staff": lambda user, p: _staff(user) and _motors(user, p),
        "motor_project": lambda _user, p: project_type.is_motor(p),
        "production": _production_tab,
        "production_link": _production_link,
        "contract": project_contract.may_read,
        "certification": certification.may_read,
        "quote": quote_shared,
    }


def _designer(user: dict) -> bool:
    from motor_ai_sim.design_agent import runner
    return runner.may_use({"id": str(user.get("email") or ""), "is_admin": access.is_admin(user), "role": _role(user)})


def _solve(user: dict) -> bool:
    from motor_ai_sim import auth
    return _staff(user) and (access.is_admin(user) or not auth.solve_admin_only() or auth.solve_exempt_account(str(user.get("email") or "")))


#: the tabs of the application, as ``web/src/lib/accessUi.ts`` opens them
APP = {
    "signed_in": lambda _user: True,
    "admin": lambda user: access.is_admin(user),
    "engineer": lambda user: _staff(user),
    "solve": lambda user: _solve(user),
    "producer": lambda user: access.is_admin(user) or _role(user) in ("engineer", "oem"),
    "designer": lambda user: _designer(user),
}


def open_to(user: dict, productions: list[dict], project: Any) -> list[str]:
    """The ids of the places open to this person here (``productions``: the open one, or all of his; ``project``: the open project page)."""
    from motor_ai_sim.development import access as DA, assistant_projects as AP, store
    rules = _project_rules()
    here = AP._open(user, AP._place(project))
    projects = [here] if here is not None else [] if AP._place(project) else [p for p in store.list_projects() if DA.can_view(user, p)]
    #: these two read files of every project: asked only when the person opens the place
    late = {"production", "quote"}
    out = []
    for p in pages.PLACES:
        if p.where == "production":
            may = any(_in_production(p, user, x) for x in productions)
        elif p.where == "project" and p.view != "new":
            may = any(True if p.right in late else rules[p.right](user, x) for x in projects)
        else:
            may = APP[p.right](user)
        if may:
            out.append(p.id)
    return out


def _card(p: pages.Place, **at: Any) -> dict:
    return {"kind": "page", "page": p.id, "where": p.where, "view": p.view, **at}


def answer(request: Any, place: Any, project: Any, given: dict) -> dict:
    """The card for ``page.open``: a button to the place, a choice of the production or project, or why not."""
    from motor_ai_sim.development import assistant_projects as AP
    at: dict = {}
    try:
        p = pages.place(given.get("page"))
        if p is None:
            raise AO.Refused("no_page")
        if p.where in ("app", "admin") or p.view == "new":
            user = access.require_signed_in(request)
            if not APP[p.right](user):
                raise AO.Refused("page_closed")
            return _card(p)
        if p.where == "production":
            user, production = AO._member(request, place)
            if production is None and isinstance(place, dict) and place.get("die"):
                raise AO.Refused("no_right")
            if production is None:
                AO._choose_production(request, user, lambda u, x: _in_production(p, u, x), {"page": p.id})
            at = AO._at(production)
            if not _in_production(p, user, production):
                raise AO.Refused("page_closed")
            return _card(p, **at, title=AO._title(production))
        user = access.require_signed_in(request)
        rule = _project_rules()[p.right]
        found: Optional[dict] = AP._open(user, AP._place(project))
        if found is None and AP._place(project) and "project" not in given:
            raise AO.Refused("no_right")
        if found is not None:
            at = {"project_id": found["id"]}
        if found is not None and "project" not in given and not rule(user, found):
            raise AO.Refused("page_closed")
        found = AP._which(user, found, {**given, "page": p.id}, rule)
        return _card(p, project_id=found["id"], title=AP._title(found))
    except (AO.Refused, AO.Choose) as exc:
        return {**at, **exc.card}
