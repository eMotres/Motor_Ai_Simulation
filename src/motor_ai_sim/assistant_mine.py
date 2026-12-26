"""Operations of the assistant that belong to no open project and no production (owner 2026-12-25): the person's own settings, a new project, Active / Parked / Archived in
the lists, a company or a person of the directory, the state of a support ticket.

Rules as in ``production.assistant_fields``: the server finds what the person named, the card shows was -> now, the person's press writes it through the same function as
the page, the right is asked again at the press.  The cards of one person stand in their own file.  Members, roles, bank data, passwords, agreements and consents are not
here: they stay on their pages."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import HTTPException

from motor_ai_sim import assistant_ops as ops, display_state as DS, json_store, users
from motor_ai_sim.development import access as project_access, assistant_projects as AP, project_tree, project_type, store as projects
from motor_ai_sim.production import access, assistant_fields as AF, assistant_orders as AO, assistant_store
from motor_ai_sim.production.assistant_orders import BY_ID, Choose, Refused
from motor_ai_sim.production.order import OrderError

LIST_STATE = {"active": ("Active", "进行中"), "parked": ("Parked", "暂停"), "archived": ("Archived", "已归档")}
TICKET_STATE = {"open": ("Open", "未处理"), "in_progress": ("In progress", "处理中"), "resolved": ("Resolved", "已解决"), "closed": ("Closed", "已关闭")}
TYPE = {"motor": ("Motor", "电机"), "controller": ("Controller", "控制器"), "propeller": ("Propeller", "螺旋桨"), "other": ("Other", "其他")}
ROLES = {"oem_producer": ("OEM producer", "OEM 生产商"), "supplier": ("Supplier", "供应商"), "customer": ("Customer", "客户"), "partner": ("Partner", "合作伙伴")}
LANGUAGE = {"en": ("English", "英文"), "zh-CN": ("Chinese", "中文")}
ON_OFF = {"on": ("on", "开启"), "off": ("off", "关闭")}
FIELDS = {"list_state": ("Shown in the lists as", "列表中的状态"), "reason": ("Reason", "原因"), "title": ("Name", "名称"), "type": ("Type", "类型"), "part_of": ("Part of", "隶属于"),
          "customer": ("Customer organisation", "客户组织"), "legal_name": ("Company", "公司"), "local_name": ("Local name", "本地名称"), "country": ("Country", "国家"),
          "address": ("Address", "地址"), "phone": ("Phone", "电话"), "website": ("Website", "网站"), "reg_no": ("Registration number", "注册号"), "vat_no": ("VAT number", "税号"),
          "roles": ("Role", "角色"), "notes": ("Notes", "备注"), "name": ("Name", "姓名"), "emails": ("E-mail", "电子邮件"), "ticket_state": ("State", "状态"),
          "language": ("Language", "语言"), "digest": ("Daily e-mail summary", "每日邮件摘要")}
TAB = {"list.state": "list", "project.new": "new_project", "company.card": "directory", "person.card": "directory", "ticket.state": "tickets", "my.settings": "mine"}


# ── who may ──────────────────────────────────────────────────────────────────

def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def _staff(user: dict) -> bool:
    return project_access.is_engineer(user)


def _person(user: dict) -> bool:
    """An account of a person: an agent account has no settings of its own here."""
    kept = users.get_user(_email(user)) if _email(user) else None
    return bool(kept) and kept.get("kind") != "agent"


def open_to(user: dict) -> list[str]:
    """The operations of this module this person has."""
    return [name for name, (right, _does) in OPS.items() if right(user)]


# ── the card and its file ────────────────────────────────────────────────────

def cards_file(email: str) -> Path:
    """The cards of one person; the address does not stand in the name of the file."""
    from motor_ai_sim.workspace import shared_root
    return shared_root() / "assistant_cards" / (hashlib.sha256(email.encode()).hexdigest()[:32] + ".json")


def _change(email: str, change: Callable[[dict], None]) -> None:
    path = cards_file(email)
    path.parent.mkdir(parents=True, exist_ok=True)
    json_store.mutate_json(path, change, default={"cards": []})


def _row(of: Any, field: str, was: Any, now: Any) -> dict:
    return {"of": AF._two(of) if of else None, "field": AF._pair(FIELDS[field]), "was": AF._two(was), "now": AF._two(now)}


def _card(user: dict, sid: str, op: str, rows: list[dict], body: dict, title: Any) -> dict:
    if not rows:
        raise Refused("already_so")
    card = assistant_store.new_card(op=op, by=_email(user), sid=sid, digest=hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(), body=body)
    _change(_email(user), lambda d: assistant_store.keep(d, card))
    return {"kind": "fields", "own": True, "id": card["id"], "title": AF._two(title), "tab": TAB[op], "rows": rows, "left_out": [], "expires_at": card["expires_at"]}


def _options(given: dict, key: str, found: dict[str, dict]) -> list[dict]:
    """``found``: ``{id: {"label", "note"}}``; each button is the same request with this one named exactly."""
    return [{**x, "input": {**given, key: BY_ID + i}} for i, x in found.items()]


def _pick(given: dict, key: str, about: str, names: dict[str, tuple], shown: Callable[[str], dict]) -> str:
    """The one thing the person named; several or none: the card asks."""
    hits = AO._meant(given[key], names) if key in given else []
    if len(hits) == 1:
        return hits[0]
    options = _options(given, key, {i: shown(i) for i in hits or names})
    raise Choose("not_found_" + about, options, word=AO._said(given[key])) if key in given and not hits else Choose(about, options)


# ── Active / Parked / Archived in the lists ──────────────────────────────────

def _legacy(key: str) -> tuple[str, Optional[dict]]:
    """``(kind, the project or production of a key)``."""
    kind, _, rest = key.partition(":")
    if kind == "project":
        return kind, projects.get_project(rest) if projects.valid_id(rest) else None
    die, _, config = rest.partition("/")
    return kind, access.load_production(die, config)


def _listed(request: Any, user: dict) -> dict[str, dict]:
    """``{key: record}`` of the projects and productions in this person's lists, the archived ones too."""
    from motor_ai_sim.production import routes as R
    out = {DS.object_key("project", project_id=p["id"]): p for p in projects.list_projects() if p.get("id") and project_access.can_view(user, p)}
    for p in R._production_list_for(_email(user), access.is_admin(user)):
        if p.get("die") and p.get("config") and AO._member(request, p)[1] is not None:
            out[DS.object_key("production", die=p["die"], config=p["config"])] = p
    return out


def _name_of(key: str, record: dict) -> dict:
    return AP._title(record) if key.startswith("project:") else AO._title(record)


def list_state(request: Any, user: dict, given: dict, sid: str, production: Optional[dict], project: Any) -> dict:
    state = AF._one_of(given, "state", LIST_STATE)
    if state is None:
        raise Refused("nothing_said")
    here = AP._open(user, AP._place(project))
    if "name" not in given and (production is not None or here is not None):
        key, record = (DS.object_key("production", die=production["die"], config=production["config"]), production) if production is not None \
            else (DS.object_key("project", project_id=here["id"]), here)
    else:
        found = _listed(request, user)
        if not found:
            raise Refused("no_project")
        names = {k: (p.get("title"), p.get("id"), p.get("customer_org")) if k.startswith("project:") else (*AO._title(p).values(), "%s / %s" % (p["die"], p["config"]))
                 for k, p in found.items()}
        key = _pick(given, "name", "listed", names, lambda k: {"label": _name_of(k, found[k]), "word": "project" if k.startswith("project:") else "production"})
        record = found[key]
    reason = AF._text(given, "reason", DS.REASON_MAX) or ""
    was = DS.effective(key.partition(":")[0], key, record.get("status"))["state"]
    if state == was:
        raise Refused("already_so")
    rows = [_row(None, "list_state", AF._pair(LIST_STATE[was]), AF._pair(LIST_STATE[state])), *([_row(None, "reason", "", reason)] if reason else [])]
    return _card(user, sid, "list.state", rows, {"key": key, "was": was, "new": state, "reason": reason}, _name_of(key, record))


def _save_list_state(user: dict, body: dict, via: str) -> dict:
    kind, record = _legacy(body["key"])
    if record is None:
        raise OrderError("fields_changed", "It is not in the list any more. Ask the assistant again.", status=409)
    AF._same(DS.effective(kind, body["key"], record.get("status"))["state"], body["was"])
    DS.set_state(body["key"], body["new"], by=_email(user), reason=" ".join(x for x in (body["reason"], "(%s)" % via) if x) if len(body["reason"]) + len(via) + 3 <= DS.REASON_MAX else body["reason"])
    return {"project_id": record["id"]} if kind == "project" else {"die": record["die"], "config": record["config"]}


# ── a new project ────────────────────────────────────────────────────────────

def project_new(request: Any, user: dict, given: dict, sid: str, production: Optional[dict], project: Any) -> dict:
    from motor_ai_sim import platform_agreement
    title, customer, kind = AF._text(given, "title", 200), AF._text(given, "customer", 200), AF._one_of(given, "type", TYPE) or project_type.MOTOR
    if not title:
        raise Refused("no_title")
    try:                                                              # the agreement itself is accepted on its own page
        platform_agreement.require_accepted(user)
    except HTTPException:
        raise Refused("agreement_first")
    mine = {p["id"]: p for p in projects.list_projects() if p.get("id") and project_access.can_view(user, p)}
    if any(" ".join(str(p.get("title") or "").lower().split()) == title.lower() for p in mine.values()):
        raise Refused("project_exists", value=title[:80])
    parent = ""
    if "part_of" in given:
        parent = _pick(given, "part_of", "project_above", {i: (p.get("title"), i) for i, p in mine.items()},
                       lambda i: {"label": AP._title(mine[i]), "note": str(mine[i].get("customer_org") or "")})
        try:
            project_tree.check("", parent, projects.list_projects())
        except ValueError:
            raise Refused("project_above_no")
    rows = [_row(None, "title", "", title), _row(None, "type", "", AF._pair(TYPE[kind])), *([_row(None, "customer", "", customer)] if customer else []),
            *([_row(None, "part_of", "", AP._title(mine[parent]))] if parent else [])]
    return _card(user, sid, "project.new", rows, {"title": title, "customer_org": customer or "", "project_type": kind, "parent_project": parent}, title)


def _save_project(user: dict, body: dict, via: str) -> dict:
    from motor_ai_sim.development import routes
    return {"project_id": routes.create_project_for(user, dict(body), audit_details={"via": via})["id"]}


# ── the directory ────────────────────────────────────────────────────────────

COMPANY = ("local_name", "country", "address", "phone", "website", "reg_no", "vat_no", "roles", "notes")
PERSON = ("emails", "phone", "notes")


def _known(kind: str) -> dict[str, dict]:
    from motor_ai_sim.directory import service
    return {str(x["id"]): x for x in (service.list_companies() if kind == "company" else service.list_people()) if isinstance(x, dict) and x.get("id")}


def _names(kind: str, x: dict) -> tuple:
    return (x.get("legal_name"), x.get("local_name")) if kind == "company" else (x.get("name"), *(x.get("emails") or []))


def _which_card(given: dict, kind: str) -> tuple[str, Optional[dict], dict]:
    """``(name, the card of the directory or None for a new one, the rest of the request)``: a name close to a known one is asked about, not made twice."""
    known, asked = _known(kind), given.get(kind, "")
    if not asked:
        raise Refused("nothing_said")
    rest = {k: v for k, v in given.items() if k not in (kind, "new")}
    if asked.startswith(BY_ID):
        if asked[len(BY_ID):] not in known:
            raise Refused("not_in_directory")
        return "", known[asked[len(BY_ID):]], rest
    said = AF._text(given, kind, 200) or ""
    exact = [x for x in known.values() if any(" ".join(str(n or "").lower().split()) == said.lower() for n in _names(kind, x))]
    if len(exact) == 1:
        return said, exact[0], rest
    near = exact or [known[i] for i in AO._meant(said, {i: _names(kind, x) for i, x in known.items()})]
    if near and given.get("new", "").lower() not in AO.YES:
        options = _options(given, kind, {str(x["id"]): {"label": AF._two(_names(kind, x)[0]), "note": str(x.get("country") or "") if kind == "company" else ", ".join(x.get("emails") or [])} for x in near})
        raise Choose(kind, [*options, {"label": AF._two(said), "word": "new", "input": {**given, "new": "yes"}}])
    return said, None, rest


def _said_fields(given: dict, keys: tuple) -> dict[str, Any]:
    """The values of a card of the directory as they will stand in it."""
    from motor_ai_sim.directory import matching
    from motor_ai_sim.directory.models import check_no_bank_fields
    out: dict[str, Any] = {}
    for key in keys:
        if key == "roles":
            words = [w.strip() for w in given.get("roles", "").split(";") if w.strip()]
            if words:
                out[key] = sorted({AF._one_of({"roles": w}, "roles", ROLES) for w in words})
        elif key == "emails":
            words = [w.strip().lower() for w in given.get("emails", "").replace(",", ";").split(";") if w.strip()]
            if any(not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", w) for w in words):
                raise Refused("bad_email")
            if words:
                out[key] = words
        elif (value := AF._text(given, key, 390)) is not None:
            if key == "country" and value and not re.fullmatch(r"[A-Za-z]{2}", value):
                raise Refused("bad_country", value=value[:40])
            out[key] = value.upper() if key == "country" else matching.clean_vat_no(value) if key == "vat_no" else value
    try:
        check_no_bank_fields(out)
    except ValueError:
        raise Refused("bank_data")
    return out


def _stands(x: Optional[dict], key: str) -> Any:
    now = (x or {}).get(key)
    return sorted(now or []) if key == "roles" else list(now or []) if key == "emails" else str(now or "")


def _readable(key: str, value: Any) -> Any:
    if key == "roles":
        return {"en": ", ".join(ROLES.get(r, (r, r))[0] for r in value), "zh": "、".join(ROLES.get(r, (r, r))[1] for r in value)}
    return ", ".join(value) if isinstance(value, list) else value


def _directory(user: dict, given: dict, sid: str, kind: str, keys: tuple) -> dict:
    name, kept, rest = _which_card(given, kind)
    new = _said_fields(rest, keys)
    if kept is not None and "emails" in new:                          # one address more: the known ones stay
        new["emails"] = [*_stands(kept, "emails"), *(e for e in new["emails"] if e not in _stands(kept, "emails"))]
    was = {k: _stands(kept, k) for k in new}
    new = {k: v for k, v in new.items() if v != was[k]}
    if kept is not None and not rest:
        raise Refused("nothing_said")
    head = "legal_name" if kind == "company" else "name"
    title = name if kept is None else str(_names(kind, kept)[0] or name)
    rows = [*([_row(None, head, "", name)] if kept is None else []), *(_row(None, k, _readable(k, was[k]), _readable(k, v)) for k, v in new.items())]
    return _card(user, sid, kind + ".card", rows, {"id": kept["id"] if kept else "", "name": name if kept is None else "", "new": new, "was": {k: was[k] for k in new}}, title)


def company(request: Any, user: dict, given: dict, sid: str, production: Optional[dict], project: Any) -> dict:
    return _directory(user, given, sid, "company", COMPANY)


def person(request: Any, user: dict, given: dict, sid: str, production: Optional[dict], project: Any) -> dict:
    return _directory(user, given, sid, "person", PERSON)


def _save_directory(kind: str) -> Callable[[dict, dict, str], dict]:
    def save(user: dict, body: dict, via: str) -> dict:
        from motor_ai_sim.directory import service
        make, change, head = (service.create_company, service.update_company, "legal_name") if kind == "company" else (service.create_person, service.update_person, "name")
        if body["id"]:
            kept = _known(kind).get(body["id"])
            AF._same({k: _stands(kept, k) for k in body["was"]} if kept else None, body["was"])
            change(body["id"], dict(body["new"]), actor=via)
            return {"item": body["id"]}
        if any(" ".join(str(_names(kind, x)[0] or "").lower().split()) == body["name"].lower() for x in _known(kind).values()) and kind == "company":
            raise OrderError("fields_changed", "This company is in the directory by now. Ask the assistant again.", status=409)
        return {"item": make({**body["new"], head: body["name"]}, actor=via)["id"]}
    return save


# ── a support ticket ─────────────────────────────────────────────────────────

def ticket(request: Any, user: dict, given: dict, sid: str, production: Optional[dict], project: Any) -> dict:
    from motor_ai_sim import ticket_store
    state = AF._one_of(given, "state", TICKET_STATE)
    if state is None:
        raise Refused("nothing_said")
    known = {str(t["id"]): t for t in ticket_store.list_all() if t.get("id")}
    if not known:
        raise Refused("no_tickets")
    may = {i: (t.get("title"), i, t.get("email")) for i, t in known.items() if "ticket" in given or t.get("status") not in ("resolved", "closed")}
    if not may:
        raise Refused("no_tickets")
    tid = _pick(given, "ticket", "ticket", may,
                lambda i: {"label": AF._two(str(known[i].get("title") or i)[:120]), "note": str(known[i].get("email") or "")})
    was = str(known[tid].get("status") or "open")
    rows = [_row(None, "ticket_state", AF._pair(TICKET_STATE.get(was, (was, was))), AF._pair(TICKET_STATE[state]))] if state != was else []
    return _card(user, sid, "ticket.state", rows, {"id": tid, "was": was, "new": state}, str(known[tid].get("title") or tid)[:120])


def _save_ticket(user: dict, body: dict, via: str) -> dict:
    from motor_ai_sim import ticket_store
    AF._same(next((str(t.get("status") or "open") for t in ticket_store.list_all() if t.get("id") == body["id"]), None), body["was"])
    ticket_store.set_status(body["id"], body["new"])
    _audit(user, "tickets.status", body["id"], {"status": body["new"], "via": via})
    return {"item": body["id"]}


# ── the person's own settings ────────────────────────────────────────────────

def _digests(user: dict) -> dict[str, tuple[str, bool]]:
    """``{scope: (title, on)}`` of the summaries this person can get."""
    from motor_ai_sim.digest import build as B, store as digest_store
    out = {}
    for g in B.list_groups():
        if any(e == _email(user) for e, _ in g.members):
            kept = digest_store.get_settings(g.scope)
            if kept["mode"] != "off":
                out[g.scope] = (g.title_en, _email(user) not in kept["optouts"])
    return out


def _language(email: str) -> str:
    from motor_ai_sim.routes import account
    return str((account._prefs_load().get(email) or {}).get("locale") or "")


def settings(request: Any, user: dict, given: dict, sid: str, production: Optional[dict], project: Any) -> dict:
    rows, new, was = [], {}, {}
    name, language, digest = AF._text(given, "name", 80), AF._one_of(given, "language", LANGUAGE), AF._one_of(given, "digest", ON_OFF)
    if name is not None:
        if not users.clean_person_name(name, _email(user)):
            raise Refused("bad_name")
        new["name"], was["name"] = name, str(users.get_user(_email(user)).get("name") or "")
        rows.append(_row(None, "name", was["name"], name))
    if language is not None:
        new["language"], was["language"] = language, _language(_email(user))
        rows.append(_row(None, "language", AF._pair(LANGUAGE.get(was["language"], ("", ""))), AF._pair(LANGUAGE[language])))
    if digest is not None:
        known = _digests(user)
        if not known:
            raise Refused("no_digest")
        which = given.get("which", "")
        scopes = list(known) if which.lower() in (*AO.YES, "all") or len(known) == 1 else \
            [_pick(given, "which", "digest", {s: (title,) for s, (title, _on) in known.items()}, lambda s: {"label": AF._two(known[s][0])})]
        scopes = [s for s in scopes if known[s][1] != (digest == "on")]
        new["digest"], was["digest"] = {s: digest == "on" for s in scopes}, {s: known[s][1] for s in scopes}
        rows += [_row(known[s][0], "digest", AF._pair(ON_OFF["on" if known[s][1] else "off"]), AF._pair(ON_OFF[digest])) for s in scopes]
    if not new:
        raise Refused("nothing_said")
    rows = [r for r in rows if r["was"] != r["now"]]
    return _card(user, sid, "my.settings", rows, {"new": new, "was": was}, {"en": "My settings", "zh": "我的设置"})


def _save_settings(user: dict, body: dict, via: str) -> dict:
    from motor_ai_sim.routes import account
    email, new, was = _email(user), body["new"], body["was"]
    known = _digests(user) if new.get("digest") else {}
    AF._same({**({"name": str(users.get_user(email).get("name") or "")} if "name" in was else {}), **({"language": _language(email)} if "language" in was else {}),
              **({"digest": {s: known[s][1] if s in known else None for s in was["digest"]}} if "digest" in was else {})}, was)
    if "name" in new:
        users.set_own_name(email, new["name"])
    if "language" in new:
        account.save_locale(email, new["language"])
    if new.get("digest"):
        from motor_ai_sim.digest import store as digest_store
        for scope, on in new["digest"].items():
            digest_store.set_optout(scope, email, not on, by=via)
    _audit(user, "user.update", email, {"fields": sorted(new), "via": via})
    return {"locale": new["language"]} if "language" in new else {}


def _audit(user: dict, action: str, what: str, details: dict) -> None:
    from motor_ai_sim.routes import admin
    admin._AA.record(admin._AA.actor_of(user), action, what, subject="", details=details)


# ── the chat, and the person's press ─────────────────────────────────────────

#: the operation -> who may, and what it does
OPS: dict[str, tuple[Callable[[dict], bool], Callable[..., dict]]] = {
    "list.state": (_staff, list_state), "project.new": (_staff, project_new), "company.card": (access.is_admin, company), "person.card": (access.is_admin, person),
    "ticket.state": (access.is_admin, ticket), "my.settings": (_person, settings)}
SAVES: dict[str, Callable[[dict, dict, str], dict]] = {"list.state": _save_list_state, "project.new": _save_project, "company.card": _save_directory("company"),
                                                       "person.card": _save_directory("person"), "ticket.state": _save_ticket, "my.settings": _save_settings}


def answer(request: Any, user: dict, name: str, given: dict, sid: str, production: Optional[dict] = None, project: Any = None) -> dict:
    """The card for one operation of this module; a refusal is a card too."""
    right, does = OPS[name]
    try:
        if not right(user):
            raise Refused("no_right")
        return does(request, user, given, sid, production, project)
    except (Refused, Choose) as exc:
        return {"own": True, **exc.card}


def get(user: dict, card_id: str) -> Optional[dict]:
    return assistant_store.find(json_store.read_json(cards_file(_email(user)), {}), card_id, _email(user))


def close(user: dict, card_id: str, state: str) -> None:
    _change(_email(user), lambda d: assistant_store.mark(d, card_id, state))


def _done(card: dict) -> dict:
    return {"tab": TAB[card["op"]], **(card.get("made") or {})}


def write(user: dict, card_id: str, via: str) -> dict:
    """Write what the card showed, the right asked once more.  Under a lock of the person: a second press finds the card done and writes nothing."""
    path = cards_file(_email(user))
    path.parent.mkdir(parents=True, exist_ok=True)
    with json_store.lock_for(path.with_suffix(".flow")):
        card = get(user, card_id)
        if card is None:
            raise OrderError("card_not_found", "This card is not known here. Ask the assistant again.", status=404)
        if card["state"] == "done":
            return _done(card)
        if card["state"] != "open":
            raise OrderError("card_closed", "This card was closed. Ask the assistant again.", status=409)
        if assistant_store.expired(card):
            raise OrderError("card_expired", "This card is older than 30 minutes. Ask the assistant again.", status=409)
        if not OPS[card["op"]][0](user):
            raise HTTPException(status_code=403, detail={"code": "no_right", "message": "This account may not do this."})
        card["made"] = SAVES[card["op"]](user, card["body"], via)

        def finish(d: dict) -> None:
            assistant_store.mark(d, card_id, "done")
            next(c for c in d["cards"] if c["id"] == card_id)["made"] = card["made"]
        _change(_email(user), finish)
        return _done(card)
