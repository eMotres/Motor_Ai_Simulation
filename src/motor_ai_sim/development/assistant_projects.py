"""The assistant fills in fields of a project (owner 2026-12-25): name, customer, stage and staff notes; note, status and recommendation of a motor; folder, revision and
archive of a document.  Rules as in ``production.assistant_fields``: the server finds what the person named, the card shows was -> now, the person's press writes it
through the same function as the page.  The answers of the specification are in ``assistant_spec``, with a right of their own.  What this person cannot see on the page (a trial motor, an internal or price-restricted file) is never named on a card.

:func:`message` only prepares the text of a message, for a project or for the discussion of a production: the page opens with the text in its field, the person sends."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Optional

from fastapi import HTTPException

from motor_ai_sim import assistant_ops as ops, json_store
from motor_ai_sim.development import PROJECT_STATUSES, access, assistant_sheets, assistant_spec, documents, models, motors, project_type, store, status_change_allowed, thread_moved
from motor_ai_sim.production import assistant_fields as AF, assistant_orders as AO, assistant_store
from motor_ai_sim.production.assistant_orders import BY_ID, Choose, Refused
from motor_ai_sim.production.assistant_store import CARDS_FILE
from motor_ai_sim.production.order import OrderError

STAGE = dict(zip(PROJECT_STATUSES, (("Specification", "规格"), ("Design", "设计"), ("Simulation", "仿真"), ("Quote", "报价"), ("Prototype", "原型"), ("Production", "生产"), ("Closed", "已关闭"))))
MOTOR_STATUS = {"current": ("Current", "当前"), "trial": ("Trial / archived", "试用 / 归档")}
FOLDERS = {"kicad": ("KiCad", "电路板工程"), "fabrication": ("Fabrication", "生产文件"), "bom": ("BOM", "物料清单"), "3d": ("3-D models", "三维模型"), "docs": ("Drawings & docs", "图纸与文档"),
           "calculations": ("Calculations", "计算")}
YES_NO = {True: ("yes", "是"), False: ("no", "否")}
FIELDS = {"title": ("Name", "名称"), "customer_org": ("Customer organisation", "客户组织"), "status": ("Status", "状态"), "notes": ("Added to the notes", "添加到备注"),
          "note": ("Design-step note", "设计步骤备注"), "motor_status": ("Motor status", "电机状态"), "recommended": ("Recommended", "推荐"),
          "folder": ("Folder", "文件夹"), "revision": ("Revision", "版本"), "place": ("Place", "位置"), "replaced_by": ("Replaced by", "替换为")}
TAB = {"project.fields": "", "project.motor": "motors", "project.document": "documents", assistant_spec.NAME: "specification", assistant_sheets.NAME: "specification"}


# ── who may, and which project ───────────────────────────────────────────────

def _email(user: dict) -> str:
    return str(user.get("email") or "")


def _editor(user: dict, project: dict) -> bool:
    return access.is_engineer(user) or access.membership(_email(user), project) in ("owner", "engineer")


def _title(project: dict) -> dict:
    return AF._two(project.get("title") or project["id"])


def _open(user: dict, project_id: Any) -> Optional[dict]:
    """The project of the page, when this person may see it."""
    pid = str(project_id or "").strip().lower()[:120]
    project = store.get_project(pid) if store.valid_id(pid) else None
    return project if isinstance(project, dict) and access.can_view(user, project) else None


def _projects(user: dict, right: Callable[[dict, dict], bool]) -> dict[str, dict]:
    """The projects of this person where they have ``right``, the running ones first."""
    mine = [p for p in store.list_projects() if p.get("id") and access.can_view(user, p) and right(user, p)]
    return {p["id"]: p for p in sorted(mine, key=lambda p: (p.get("status") == "closed", str(p.get("title") or "").lower()))}


def _option(project: dict, given: dict) -> dict:
    return {"project_id": project["id"], "label": _title(project), "note": str(project.get("customer_org") or ""), "input": {k: v for k, v in given.items() if k != "project"}}


def _which(user: dict, project: Optional[dict], given: dict, right: Callable[[dict, dict], bool] = _editor) -> dict:
    """The project named, else the open one, else the card asks."""
    asked = given.get("project", "")
    if not asked and project is not None:
        if not right(user, project):
            raise Refused("no_right")
        return project
    found = _projects(user, right)
    if not found:
        raise Refused("no_project")
    hits = AO._meant(asked, {i: (p.get("title"), i, p.get("customer_org")) for i, p in found.items()}) if asked else []
    if len(hits) == 1:
        return found[hits[0]]
    options = [_option(found[i], given) for i in hits or found]
    raise Choose("not_found_project", options, word=AO._said(asked)) if asked and not hits else Choose("project", options)


# ── the card ─────────────────────────────────────────────────────────────────

def _row(of: Any, field: str, was: Any, now: Any) -> dict:
    return {"of": AF._two(of) if of else None, "field": AF._pair(FIELDS[field]), "was": AF._two(was), "now": AF._two(now)}


def _card(user: dict, project: dict, sid: str, op: str, rows: list[dict], body: dict, *, item: str = "", left: list[dict] = ()) -> dict:
    if not rows:
        raise Refused("already_so")
    body = {**body, "item": item}
    card = assistant_store.new_card(op=op, by=_email(user), sid=sid, digest=hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(), body=body)
    store.mutate_json(project["id"], CARDS_FILE, lambda d: assistant_store.keep(d, card), default={"cards": []})
    return {"kind": "fields", "id": card["id"], "project_id": project["id"], "title": _title(project), "tab": TAB[op], "rows": rows, "left_out": list(left), "expires_at": card["expires_at"]}


# ── the fields of the project ────────────────────────────────────────────────

def fields(user: dict, project: dict, given: dict, sid: str) -> dict:
    new: dict[str, Any] = {k: v for k, v in (("title", AF._text(given, "title", 200)), ("customer_org", AF._text(given, "customer", 200)),
                                              ("status", AF._one_of(given, "status", STAGE)), ("notes", AF._text(given, "note", 390))) if v is not None}
    if new.get("title") == "" or new.get("notes") == "":
        raise Refused("nothing_said")
    was = {k: str(project.get(k) or ("spec" if k == "status" else "")) for k in new}
    new = {k: v for k, v in new.items() if k == "notes" or v != was[k]}
    staff = access.is_engineer(user)
    if ("title" in new and not staff) or ("notes" in new and not access.is_staff(user)) or ("status" in new and not status_change_allowed(staff, was["status"], new["status"])):
        raise Refused("staff_field")
    rows = [_row(None, k, "", v) if k == "notes" else _row(None, k, AF._pair(STAGE.get(was[k], (was[k], was[k]))), AF._pair(STAGE[v])) if k == "status" else _row(None, k, was[k], v) for k, v in new.items()]
    return _card(user, project, sid, "project.fields", rows, {"new": new, "was": {k: was[k] for k in new if k != "notes"}})


def _save_fields(user: dict, project: dict, role: Optional[str], body: dict, via: str) -> None:
    from motor_ai_sim.development import routes
    AF._same({k: str(project.get(k) or ("spec" if k == "status" else "")) for k in body["was"]}, body["was"])
    new = dict(body["new"])
    if "notes" in new:                                                # a line more: what others wrote stays
        new["notes"] = "\n".join(x for x in (str(project.get("notes") or "").rstrip(), new["notes"]) if x)
    routes.write_project(user, project["id"], project, role, new, via)


# ── a motor of the project ───────────────────────────────────────────────────

def _motors(user: dict, project: dict) -> dict[str, dict]:
    """The motors of the project as this person sees them: a trial one only for the staff."""
    return {"%s/%s" % (m.get("die"), m.get("config")): m for m in access.visible_motor_links(user, project) if isinstance(m, dict) and m.get("die") and m.get("config")}


def _motor_now(m: dict) -> dict:
    return {"note": str(m.get("note") or ""), "status": "trial" if m.get("status") == "trial" else "current", "recommended": bool(m.get("recommended"))}


def motor(user: dict, project: dict, given: dict, sid: str) -> dict:
    new: dict[str, Any] = {k: v for k, v in (("note", AF._text(given, "note", motors.MAX_STEP_NOTE)), ("status", AF._one_of(given, "status", MOTOR_STATUS))) if v is not None}
    if "recommended" in given:
        new["recommended"] = given["recommended"].strip().lower() in AO.YES
    if set(new) - {"note"} and not access.is_engineer(user):
        raise Refused("staff_field")
    shown = _motors(user, project)
    if not shown:
        raise Refused("no_motors")
    asked = given.get("motor", "")
    hits = AO._meant(asked, {i: ("%s %s" % (m["die"], m["config"]), m["config"], m["die"]) for i, m in shown.items()}) if asked else list(shown)
    if len(hits) != 1:
        options = [{"label": AF._two("%s %s" % (shown[i]["die"], shown[i]["config"])), "input": {**given, "motor": BY_ID + i}} for i in hits or shown]
        raise Choose("which_motor", options) if hits else Choose("not_found_motor", options, word=AO._said(asked))
    key = hits[0]
    was, name = _motor_now(shown[key]), "%s %s" % (shown[key]["die"], shown[key]["config"])
    new = {k: v for k, v in new.items() if v != was[k]}
    show = {"note": lambda x: x, "status": lambda x: AF._pair(MOTOR_STATUS[x]), "recommended": lambda x: AF._pair(YES_NO[x])}
    rows = [_row(name, "motor_status" if k == "status" else k, show[k](was[k]), show[k](v)) for k, v in new.items()]
    other = [i for i, m in shown.items() if i != key and m.get("recommended")] if new.get("recommended") else []       # one motor of a project is the recommended one
    rows += [_row("%s %s" % (shown[i]["die"], shown[i]["config"]), "recommended", AF._pair(YES_NO[True]), AF._pair(YES_NO[False])) for i in other]
    return _card(user, project, sid, "project.motor", rows, {"motor": key, "new": new, "was": was, "other": other})


def _save_motor(user: dict, project: dict, role: Optional[str], body: dict, via: str) -> None:
    shown, key, new = _motors(user, project), body["motor"], body["new"]
    AF._same(_motor_now(shown[key]) if key in shown else None, body["was"])
    if new.get("recommended"):
        AF._same([i for i, m in shown.items() if i != key and m.get("recommended")], body["other"])
    at = {"die": shown[key]["die"], "config": shown[key]["config"]}
    if "note" in new:
        motors.write_motor_note(user, project["id"], motors.MotorNoteUpdate(**at, note=new["note"]), via)
    if "status" in new:
        motors.write_motor_status(user, project["id"], motors.MotorStatusUpdate(**at, status=new["status"]), via)
    if "recommended" in new:
        motors.write_link_flag(user, project["id"], motors.FlagUpdate(**at, value=new["recommended"]), "recommended", "motor.recommended", exclusive=True, via=via)


# ── a document of the project ────────────────────────────────────────────────

def _documents(user: dict, project: dict) -> dict[str, dict]:
    """The current files of the project as this person sees them there, the newest first."""
    rows = documents._visible(store.load_documents(project["id"]), documents._staff(user, None), False, documents._prices(user, project))
    return {str(d["id"]): d for d in sorted(rows, key=lambda d: str(d.get("uploaded_at") or ""), reverse=True) if d.get("id")}


def _doc_now(d: dict) -> dict:
    return {"name": str(d.get("name") or ""), "folder": str(d.get("folder") or ""), "revision": str(d.get("revision") or "")}


def document(user: dict, project: dict, given: dict, sid: str) -> dict:
    """Folder and revision, or into the archive: hidden there, never deleted (owner 2026-12-25)."""
    archive = "by" in given or given.get("archive", "").strip().lower() in AO.YES
    new: dict[str, Any] = {} if archive else {k: v for k, v in (("folder", AF._one_of(given, "folder", FOLDERS)), ("revision", AF._text(given, "revision", documents._REVISION_MAX))) if v is not None}
    shown = _documents(user, project)
    ids, left = AF._named(shown, given, "document", "which_document")
    by: list[str] = []
    if "by" in given:
        by, unknown = AF._named({i: d for i, d in shown.items() if i not in ids}, given, "by", "which_newer")
        if unknown or len(by) > 1:
            raise Refused("one_document")
    rows, changes = [], []
    for i in ids:
        was = _doc_now(shown[i])
        if archive:
            rows.append(_row(was["name"], "place", AF._pair(AF.CURRENT), AF._pair(AF.ARCHIVE)))
            rows += [_row(was["name"], "replaced_by", "", shown[b].get("name")) for b in by]
            changes.append({"doc_id": i, "was": was})
            continue
        changed = {k: v for k, v in new.items() if v != was[k]}
        rows += [_row(was["name"], k, *((AF._pair(FOLDERS.get(x, (x, x))) if k == "folder" else x) for x in (was[k], v))) for k, v in changed.items()]
        if changed:
            changes.append({"doc_id": i, "new": changed, "was": was})
    return _card(user, project, sid, "project.document", rows, {"new": changes, "archive": archive, "by": by[0] if by else ""}, item=ids[0] if len(ids) == 1 and not archive else "", left=left)


def _save_document(user: dict, project: dict, role: Optional[str], body: dict, via: str) -> None:
    shown = _documents(user, project)
    AF._same([_doc_now(shown[x["doc_id"]]) if x["doc_id"] in shown else None for x in body["new"]], [x["was"] for x in body["new"]])
    AF._same(not body["by"] or body["by"] in shown, True)              # the newer file is still there
    for x in body["new"]:
        if body["archive"]:
            documents.write_document_archive(user, project["id"], project, role, x["doc_id"], replaced_by=body["by"], via=via)
        else:
            documents.write_document(user, project["id"], project, role, x["doc_id"], dict(x["new"]), via)


# ── a message: the text only ─────────────────────────────────────────────────

def _writes(user: dict, project: dict) -> bool:
    return thread_moved.moved_to(project) is None


def message(request: Any, user: dict, production: Optional[dict], project: Optional[dict], given: dict) -> dict:
    """The text for the message field of the page.  Nothing is stored and nobody is told: the person reads it there, changes it and sends it."""
    text = re.sub(r"\n{3,}", "\n\n", given.get("text", "").replace("\\n", "\n").strip())
    if not text:
        raise Refused("no_text")
    if production is None or "project" in given:
        if project is None and "project" not in given:
            places = [{**AO._at(p), "label": AO._title(p), "note": "%s / %s" % (p["die"], p["config"]), "input": given} for p in AO._productions(request, user, lambda _u, _p: True)]
            places += [_option(p, given) for p in _projects(user, _writes).values()]
            if not places:
                raise Refused("no_project")
            raise Choose("message_place", places)
        if project is not None and "project" not in given and not _writes(user, project):
            raise Refused("messages_moved")
        project = _which(user, project, given, _writes)
        return {"kind": "message", "project_id": project["id"], "title": _title(project), "tab": "messages", "text": text}
    return {"kind": "message", **AO._at(production), "title": AO._title(production), "tab": "discussion", "text": text}


# ── the chat ─────────────────────────────────────────────────────────────────

#: the operation -> its function and the inputs of which it needs one
DOES = {"project.fields": (fields, {"title", "customer", "status", "note"}), "project.motor": (motor, {"note", "status", "recommended"}),
        "project.document": (document, {"folder", "revision", "by", "archive"}),
        assistant_spec.NAME: (assistant_spec.fill, {"set", "points"}), assistant_sheets.NAME: (assistant_sheets.fill, {"set", "rows"})}
#: the operations that need more than the edit right of the project
RIGHTS: dict[str, Callable[[dict, dict], bool]] = {assistant_spec.NAME: assistant_spec.right, assistant_sheets.NAME: assistant_sheets.right}


def _place(place: Any) -> Any:
    return place.get("project_id") if isinstance(place, dict) else None


def open_here(user: dict, place: Any) -> tuple[bool, list[str]]:
    """``(a project is open, the operations of this module open to this person here)``."""
    project = _open(user, _place(place))
    mine = [project] if project is not None else [] if _place(place) else store.list_projects()
    mine = [p for p in mine if access.can_view(user, p)]
    return project is not None, [*(name for name in DOES if any(RIGHTS.get(name, _editor)(user, p) for p in mine) and (project is not None or name != assistant_sheets.NAME)), *(["message.prepare"] if any(_writes(user, p) for p in mine) else [])]


def sheet_words(user: dict, place: Any) -> tuple[str, str]:
    """What the prompt says of the sheet of the open project: ``(its kind, its questions)``."""
    kind = project_type.of(_open(user, _place(place)))
    return (kind, assistant_sheets.words(kind)) if kind in assistant_sheets.KINDS else ("", "")


def answer(request: Any, place: Any, name: str, given: dict, sid: str, production: Optional[dict] = None) -> dict:
    """The card for one operation of this module."""
    user = access.require_signed_in(request)
    project = _open(user, _place(place))
    try:
        if name == "message.prepare":
            return message(request, user, production, project, given)
        if project is None and _place(place):
            raise Refused("no_right")
        does, needs = DOES[name]
        if name == assistant_spec.NAME and "project" not in given:
            assistant_spec.refuse(user, project)
        if name == assistant_sheets.NAME:
            assistant_sheets.refuse(user, project, given.pop("project", ""))
        if not needs & set(given):
            raise Refused("nothing_said")
        project = _which(user, project, given, RIGHTS.get(name, _editor))   # from here on a choice stands at this project
        return does(user, project, {k: v for k, v in given.items() if k != "project"}, sid)
    except (Refused, Choose) as exc:
        return {**({"project_id": project["id"]} if project is not None else {}), **exc.card}


# ── the person's press ───────────────────────────────────────────────────────

SAVES = {"project.fields": _save_fields, "project.motor": _save_motor, "project.document": _save_document, assistant_spec.NAME: assistant_spec.save,
         assistant_sheets.NAME: assistant_sheets.save}


def get(project_id: str, card_id: str, user: dict) -> Optional[dict]:
    return assistant_store.find(store.load_json(project_id, CARDS_FILE, {}), card_id, _email(user))


def close(project_id: str, card_id: str, state: str) -> None:
    store.mutate_json(project_id, CARDS_FILE, lambda d: assistant_store.mark(d, card_id, state), default={"cards": []})


def write(project_id: str, user: dict, card_id: str, via: str) -> dict:
    """Write what the card showed, the rights asked once more.  Under a lock of the project: a second press finds the card done and writes nothing."""
    with json_store.lock_for(store._file(project_id, "assistant.flow")):
        _user, project, role = access.project_for(user, project_id, edit=True)
        card = get(project_id, card_id, user)
        if card is None:
            raise OrderError("card_not_found", "This card is not known here. Ask the assistant again.", status=404)
        if card["state"] == "open":
            if assistant_store.expired(card):
                raise OrderError("card_expired", "This card is older than 30 minutes. Ask the assistant again.", status=409)
            SAVES[card["op"]](user, project, role, card["body"], via)
            close(project_id, card_id, "done")
        elif card["state"] != "done":
            raise OrderError("card_closed", "This card was closed. Ask the assistant again.", status=409)
    return {"tab": TAB[card["op"]], "item": card["body"].get("item") or ""}
