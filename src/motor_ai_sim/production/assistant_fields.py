"""The assistant fills in fields of a production (owner 2026-12-25): schedule, checklist, the fields of a part, its purchasing line, the number of motors, name, topic and
archive of a document.  Rules as in ``assistant_orders``: the server finds what the person named and reads the values, ONE kind of card shows was -> now, the person's
press writes it through the same function as the page.  A value that changed since the card was shown stops all of it."""
from __future__ import annotations

import datetime
import hashlib
import json
import re
from typing import Any, Callable, Iterable, Optional

from fastapi import HTTPException, Request

from motor_ai_sim import assistant_day, assistant_ops as ops
from motor_ai_sim.production import access, assistant_orders as AO, assistant_store, assistant_words, categories, checklist, checklist_routes, models, order as O, process_steps, scope, store
from motor_ai_sim.production.assistant_orders import BY_ID, Choose, Refused

MAX_ROWS = 40
#: inputs that keep ONE text, in English when the person speaks another language (Chinese stays); names of people, companies and shops stay as said
ENGLISH = {"note", "notes", "title", "reason", "location", "instrument"}
OFF = {"none", "no", "-", "empty", "无"}                                   # "take the coating off"
#: what the factory may set in the schedule (``routes.write_schedule``)
FACTORY_PHASES, FACTORY_FIELDS = ("ordering", "assembly", "testing"), ("actual_start", "actual_end", "status", "percent_complete")
PHASE_STATUS = {"not_started": ("Not started", "未开始"), "in_progress": ("In progress", "进行中"), "done": ("Done", "已完成"), "blocked": ("Blocked", "受阻")}
FIELDS = {
    "planned_start": ("Planned start", "计划开始"), "planned_end": ("Planned end", "计划结束"), "actual_start": ("Started", "实际开始"), "actual_end": ("Finished", "实际完成"),
    "status": ("Status", "状态"), "percent_complete": ("Complete, %", "完成度，%"), "note": ("Note", "备注"), "date": ("Date", "日期"), "done": ("Done", "已完成"),
    "name": ("Name", "名称"), "category": ("Category", "类别"), "material": ("Material / finish", "材料 / 表面"), "spec": ("Specification", "规格"), "coating": ("Coating", "涂层"),
    "thickness_mm": ("Thickness, mm", "厚度，mm"), "qty_per_motor": ("Per motor", "每台数量"),
    "supplier": ("Supplier", "供应商"), "lead_time_days": ("Lead time (days)", "供货周期（天）"), "need_by": ("Need by (assembly)", "装配需求日"),
    "requested_on": ("Requested date", "期望交期"), "confirmed_on": ("Supplier promised", "供应商承诺到货日"), "purchase_note": ("Procurement note", "采购备注"),
    "order_quantity": ("Number of motors", "电机数"),
    "file_name": ("File name", "文件名"), "topic": ("Topic", "主题"), "place": ("Place", "位置"), "reason": ("Reason", "原因"),
}
TAB = {"schedule.fill": "timeline", "checklist.set": "checklist", "part.fill": "bom", "part.purchase": "bom", "production.motors": "bom", "document.fill": "documents",
       "document.archive": "documents"}
#: the topics of the Documents tab (``docs.topic`` of the locale files)
TOPICS = {"process": ("Process & assembly", "工艺与装配"), "drawings": ("Part drawings & 3-D", "零件图纸与 3-D"), "tooling": ("Tooling", "工装"), "tests": ("Tests & measurements", "测试与测量"),
          "packaging": ("Packaging & labels", "包装与标签"), "photos": ("Photos", "照片"), "pcb": ("PCB", "电路板 (PCB)"), "general": ("General", "通用")}
CURRENT, ARCHIVE = ("Current documents", "当前文件"), ("Archive", "归档")
WHY = (("The file is out of date.", "文件已过时。"), ("This is the wrong file.", "上传了错误的文件。"), ("The file was uploaded twice.", "文件重复上传。"))


# ── who may ──────────────────────────────────────────────────────────────────

def _email(user: dict) -> str:
    return str(user.get("email") or "")


def _editor(user: dict, production: dict) -> bool:
    return access.can_edit(_email(user), production, access.is_admin(user))


def _whole(user: dict, production: dict) -> bool:
    """Not a supplier who sees only the parts of a category."""
    return access.is_admin(user) or not scope.is_scoped(user, production)


def _schedule_right(user: dict, production: dict) -> bool:
    return _whole(user, production) and (_editor(user, production) or access.is_member(_email(user), production) == "oem")


def _checklist_right(user: dict, production: dict) -> bool:
    return _whole(user, production) and checklist_routes._can_write(user, production)


def _purchase_right(user: dict, production: dict) -> bool:
    return _whole(user, production) and access.can_edit_procurement(_email(user), production, access.is_admin(user))


RIGHTS: dict[str, Callable[[dict, dict], bool]] = {"schedule.fill": _schedule_right, "checklist.set": _checklist_right, "part.fill": _editor, "part.purchase": _purchase_right, "production.motors": _editor,
                                                  "document.fill": _editor, "document.archive": _editor}


def require(request: Request, die: str, config: str, op: str) -> tuple[dict, dict]:
    """The right of the operation, asked now, for a route."""
    user, production = access.require_member_with_full_view(request, die, config)
    if not RIGHTS[op](user, production):
        raise HTTPException(status_code=403, detail={"code": "field_right_required", "message": "Your account cannot change this in this production."})
    return user, production


def _here(request: Any, user: dict, production: Optional[dict], given: dict, op: str) -> dict:
    if production is None:
        AO._choose_production(request, user, RIGHTS[op], given)
    if not RIGHTS[op](user, production):
        raise Refused("no_right")
    return production


# ── reading what was said ────────────────────────────────────────────────────

def _planned(said: str) -> str:
    """A day of a plan, as YYYY-MM-DD: a date, a date without its year (the next one, unless it was within the last two months), today, tomorrow, +N days, a weekday (the
    next one).  The model does not know what day it is, so it passes the word on."""
    said = said.strip().lower()
    today = assistant_day.today()
    if not said:
        return ""
    if said in ("yesterday", "today", "tomorrow"):
        return (today + datetime.timedelta(days=("yesterday", "today", "tomorrow").index(said) - 1)).isoformat()
    if said in AO._WEEKDAYS:
        return (today + datetime.timedelta(days=(AO._WEEKDAYS.index(said) - today.weekday()) % 7)).isoformat()
    try:
        if re.fullmatch(r"\+\d{1,4}", said):
            return (today + datetime.timedelta(days=int(said))).isoformat()
        if re.fullmatch(r"\d{1,2}-\d{1,2}", said):
            month, date = (int(x) for x in said.split("-"))
            days = [datetime.date(y, month, date) for y in (today.year, today.year + 1) if not (month == 2 and date == 29 and y % 4)]
            return next(d for d in days if d >= today - datetime.timedelta(days=60)).isoformat()
        day = datetime.date.fromisoformat(said)
        if not 2000 <= day.year <= 2100:
            raise ValueError(said)
        return day.isoformat()
    except (ValueError, StopIteration):
        raise Refused("bad_date", value=said[:40])


def _whole_number(given: dict, key: str, low: int, high: int) -> Optional[int]:
    if key not in given:
        return None
    raw = given[key].strip().rstrip("%").strip()
    if not re.fullmatch(r"[+-]?\d{1,7}", raw) or not low <= int(raw) <= high:
        raise Refused("bad_number", field=key, value=given[key].strip()[:40])
    return int(raw)


def _one_of(given: dict, key: str, known: dict[str, tuple]) -> Optional[str]:
    """The id of a status: by its id or by one of its two names."""
    if key not in given:
        return None
    said = " ".join(given[key].replace("_", " ").lower().split())
    found = next((i for i, names in known.items() if said in (i.replace("_", " ").lower(), *(n.lower() for n in names))), None)
    if found is None:
        raise Refused("bad_number", field=key, value=given[key].strip()[:40])
    return found


def _text(given: dict, key: str, most: int) -> Optional[str]:
    """One line of text; "" when the person wants it empty."""
    if key not in given:
        return None
    said, most = " ".join(given[key].split()), min(most, ops.MAX_VALUE - 1)          # a longer value reaches this place cut off
    if len(given[key]) > most:
        raise Refused("too_long", field=key, value=str(most))
    if said.lower() in OFF:
        return ""
    if key in ENGLISH:
        said = assistant_words.english(key, said)
        if len(said) > most:
            raise Refused("too_long", field=key, value=str(most))
    return said


def _two(value: Any) -> dict:
    """A value as the card shows it: the same in both languages, or a text in two."""
    if isinstance(value, dict):
        en, zh = str(value.get("en") or ""), str(value.get("zh") or "")
        return {"en": en or zh, "zh": zh or en}
    text = "" if value is None else "%g" % value if isinstance(value, float) else str(value)
    return {"en": text, "zh": text}


def _pair(pair: Iterable[str]) -> dict:
    en, zh = pair
    return {"en": en, "zh": zh}


def _row(of: Any, field: str, was: Any, now: Any) -> dict:
    return {"of": _two(of) if of else None, "field": _pair(FIELDS[field]), "was": _two(was), "now": _two(now)}


def _several(key: str, given: dict, words: list[str], i: int, hits: dict[str, Any], about: str) -> Exception:
    """Several fit one word: the same request again, with the one meant named exactly."""
    def with_(ids: list[str]) -> dict:
        return {**given, key: ";".join([*words[:i], *(BY_ID + x for x in ids), *words[i + 1:]])}
    options = [{"label": _two(name), "input": with_([x])} for x, name in hits.items()]
    whole = with_(list(hits))
    if len(whole[key]) <= ops.MAX_VALUE:
        options.append({"all": len(hits), "input": whole})
    return Choose(about, options, word=AO._said(words[i]))


def _card(user: dict, production: dict, sid: str, op: str, rows: list[dict], body: dict, *, item: str = "", left: Iterable[dict] = ()) -> dict:
    if not rows:
        raise Refused("already_so")
    die, config = production["die"], production["config"]
    body = {**body, "item": item}
    card = assistant_store.add(die, config, op=op, by=_email(user), sid=sid, digest=hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(), body=body)
    return {"kind": "fields", "id": card["id"], **AO._at(production), "title": AO._title(production), "tab": TAB[op], "rows": rows, "left_out": list(left), "expires_at": card["expires_at"]}


# ── the schedule ─────────────────────────────────────────────────────────────

def _stored_schedule(die: str, config: str) -> dict[str, dict[str, dict]]:
    """``{"phases": {id: phase}, "milestones": {id: milestone}}`` as they are stored, in their order (the defaults when nothing is)."""
    kept = store.load_file(die, config, "schedule.json")
    phases = [models.normalize_schedule_phase(p) for p in kept.get("phases") or models.DEFAULT_SCHEDULE_PHASES]
    milestones = [models.normalize_milestone(m) for m in kept.get("milestones") or models.DEFAULT_MILESTONES]
    return {"phases": {p["id"]: p for p in phases}, "milestones": {m["id"]: m for m in milestones}}


def _targets(given: dict, shown: dict) -> tuple[list[str], list[str]]:
    """The phases and the milestones the person named.  A name may stand in the wrong input ("tests passed" as a phase): it is looked for in the other list too."""
    names = {kind: {i: (*x["title"].values(), i, i.replace("_", " ")) for i, x in shown[kind].items()} for kind in shown}
    picked: dict[str, list[str]] = {"phases": [], "milestones": []}
    for key, first, other in (("phase", "phases", "milestones"), ("milestone", "milestones", "phases")):
        words = AO._split(given.get(key))
        for i, word in enumerate(words):
            if word.strip().lower() in ("all", "everything"):
                picked[first] += list(shown[first])
                continue
            kind, hits = first, AO._meant(word, names[first])
            if not hits:
                kind, hits = other, AO._meant(word, names[other])
            if len(hits) > 1:
                raise _several(key, given, words, i, {h: shown[kind][h]["title"] for h in hits}, "phase")
            if not hits:
                rest = {k: v for k, v in given.items() if k != key}
                raise Choose("not_found_phase", [{"label": x["title"], "input": {**rest, key: BY_ID + n}} for n, x in shown[first].items()], word=AO._said(word))
            picked[kind] += hits
    return list(dict.fromkeys(picked["phases"])), list(dict.fromkeys(picked["milestones"]))


def _moved(day: str, days: int) -> str:
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=days)).isoformat()


def schedule(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = _here(request, user, production, given, "schedule.fill")
    die, config = production["die"], production["config"]
    from motor_ai_sim.production import routes as R
    data, stored = R._get_schedule_data(die, config, production), _stored_schedule(die, config)
    shown = {kind: {x["id"]: x for x in data[kind]} for kind in ("phases", "milestones")}
    values: dict[str, Any] = {"planned_start": _planned(given.get("start", "")), "planned_end": _planned(given.get("end", "")),
                              "actual_start": AO._day(given.get("started", "")), "actual_end": AO._day(given.get("finished", ""))}
    values = {k: v for k, v in values.items() if v}
    status, percent, shift = _one_of(given, "status", PHASE_STATUS), _whole_number(given, "percent", 0, 100), _whole_number(given, "shift", -1000, 1000)
    note, date = _text(given, "note", 500), _planned(given.get("date", ""))
    done = None if "done" not in given else given["done"].strip().lower() in AO.YES
    status = status or ("done" if "actual_end" in values else None)
    percent = 100 if percent is None and status == "done" else percent
    values.update({k: v for k, v in (("status", status), ("percent_complete", percent), ("note", note)) if v is not None})
    if not values and not shift and not date and done is None:
        raise Refused("nothing_said")
    phases, milestones = _targets(given, shown)
    if not phases and not milestones:
        kinds = ["milestones"] if (date or done is not None) and not values and not shift else ["phases"]
        raise Choose("phase", [{"label": x["title"], "input": {**given, kind[:-1]: BY_ID + i}} for kind in kinds for i, x in shown[kind].items()])

    new: dict[str, dict[str, dict]] = {"phases": {}, "milestones": {}}
    for pid in phases:
        was, now = shown["phases"][pid], dict(values)
        if "actual_start" in now and status is None and was["status"] == "not_started":
            now["status"] = "in_progress"
        if shift and not (len(phases) > 1 and was["status"] == "done"):                  # "move everything": what is finished stays
            now.update({k: _moved(now.get(k) or was[k], shift) for k in ("planned_start", "planned_end") if now.get(k) or was[k]})
        new["phases"][pid] = now
    for mid in milestones:
        was, now = shown["milestones"][mid], {}
        day = date or values.get("planned_end") or values.get("planned_start") or ""
        if day or (shift and was["date"] and not (len(milestones) > 1 and was["done"])):
            now["date"] = _moved(day or was["date"], shift or 0)
        reached = done if done is not None else True if status == "done" else None
        if reached is not None:
            now["done"] = reached
            if not reached and was["done"] and not stored["milestones"].get(mid, {}).get("done"):
                raise Refused("milestone_auto", names=[_two(was["title"])])
            if reached and "actual_end" in values and not date:
                now["date"] = values["actual_end"]
        new["milestones"][mid] = now
    if shift and not any(new[k][i] for k in new for i in new[k]):
        raise Refused("no_plan")

    rows, was_stored = [], {}
    for kind in new:
        for i, now in new[kind].items():
            was = shown[kind][i]
            changed = {k: v for k, v in now.items() if v != was.get(k)}
            for a, b in (("planned_start", "planned_end"), ("actual_start", "actual_end")):
                begin, end = now.get(a) or was.get(a), now.get(b) or was.get(b)
                if (a in changed or b in changed) and begin and end and end < begin:
                    raise Refused("end_before_start", names=[_two(was["title"])], value="%s, %s" % (begin, end))
            if kind == "phases" and not _editor(user, production) and changed and (was.get("key") not in FACTORY_PHASES or not set(changed) <= set(FACTORY_FIELDS)):
                raise Refused("factory_schedule")
            new[kind][i] = changed
            was_stored.setdefault(kind, {})[i] = {k: stored[kind][i].get(k) for k in changed}
            for k, v in changed.items():
                show = (lambda x: _pair(PHASE_STATUS[x])) if k == "status" else (lambda x: _pair(("yes", "是") if x else ("no", "否"))) if k == "done" else (lambda x: x)
                rows.append(_row(was["title"], k, show(was.get(k)), show(v)))
    if new["milestones"] and any(new["milestones"].values()) and not _editor(user, production):
        raise Refused("factory_schedule")
    return _card(user, production, sid, "schedule.fill", rows, {"new": new, "was": was_stored})


def _save_schedule(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes as R
    stored, new = _stored_schedule(die, config), body["new"]
    _same({kind: {i: {k: stored[kind].get(i, {}).get(k) for k in old} for i, old in items.items()} for kind, items in body["was"].items()}, body["was"])
    if _editor(user, production):
        out = {kind: [{**x, **new[kind].get(i, {})} for i, x in stored[kind].items()] for kind in stored if any(new[kind].values())}
    else:
        out = {"phases": [{"id": i, **changed} for i, changed in new["phases"].items() if changed]}
    R.write_schedule(user, production, die, config, out, _editor(user, production), via)


# ── the checklist ────────────────────────────────────────────────────────────

def _items(user: dict, production: dict) -> list[dict]:
    return checklist.build(production["die"], production["config"], include_internal=checklist_routes._internal_ok(user, production))["items"]


def _numbers(word: str) -> Optional[range]:
    """``3``, ``#3`` or ``3-7``: the numbers the page shows."""
    m = re.fullmatch(r"(?:#|№|no\.?\s*)?(\d{1,4})(?:\s*[-–]\s*(\d{1,4}))?", word.strip().lower())
    return range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1) if m else None


def _item_label(it: dict) -> dict:
    """With the number of the LIST; an assembly step carries its own number in its text, two numbers in a row say nothing."""
    return {k: "%d. %s" % (it["no"], process_steps.strip_number(it["item"].get(k) or it["item"].get("en") or "")) for k in ("en", "zh")}


def checklist_set(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = _here(request, user, production, given, "checklist.set")
    items = {it["key"]: it for it in _items(user, production)}
    if not items:
        raise Refused("empty_checklist")
    status, note = _one_of(given, "status", checklist.STATUS_LABELS), _text(given, "note", 500)
    words, picked, left = AO._split(given.get("items")), [], []
    known = {c: (c, *names) for c, names in checklist.CATEGORIES.items()}
    wanted = [c for said in AO._split(given.get("category")) for c in AO._meant(said, known)]
    for i, word in enumerate(words):
        numbers = _numbers(word)
        if numbers is not None:
            hits = [k for k, it in items.items() if it["no"] in numbers]
        else:
            hits = AO._meant(word, {k: (*it["item"].values(), k) for k, it in items.items() if not wanted or it["category"] in wanted})
            if len(hits) > 1:
                raise _several("items", given, words, i, {k: _item_label(items[k]) for k in hits}, "item")
        if not hits:
            left.append({"word": AO._said(word), "reason": "not_in_checklist"})
        picked += hits
    if not words and (wanted or given.get("all", "").strip().lower() in AO.YES):
        picked = [k for k, it in items.items() if (not wanted or it["category"] in wanted) and it["status"] != status and (it["open"] or status not in checklist.CLOSED)]
        if not picked:
            raise Refused("already_so")
    if not picked:
        rest = {k: v for k, v in given.items() if k not in ("items", "category")}
        choice = [{"label": _item_label(it), "input": {**rest, "items": BY_ID + k}} for k, it in items.items() if it["open"]] or [
            {"label": _item_label(it), "input": {**rest, "items": BY_ID + k}} for k, it in items.items()]
        raise Choose("not_found_item" if left else "item", choice, word=", ".join(x["word"] for x in left))
    picked = list(dict.fromkeys(picked))
    if len(picked) > MAX_ROWS:
        raise Refused("too_many_rows", value=str(MAX_ROWS))
    if status is None and note is None:
        raise Choose("item_status", [{"label": _pair(names), "input": {**given, "status": s}} for s, names in checklist.STATUS_LABELS.items()])
    rows, new = [], []
    for k in picked:
        it, ev = items[k], items[k].get("evidence") or {}
        if note is not None and ev.get("hidden"):
            raise Refused("evidence_hidden", names=[_item_label(it)])
        to = status or it["status"]
        if to != it["status"]:
            rows.append(_row(_item_label(it), "status", _pair(checklist.STATUS_LABELS[it["status"]]), _pair(checklist.STATUS_LABELS[to])))
        if note is not None and note != (ev.get("note") or ""):
            rows.append(_row(_item_label(it), "note", ev.get("note") or "", note))
        elif to == it["status"]:
            continue
        new.append({"key": k, "status": to, "was": it["status"], "text": it["revision_hash"], "old_note": ev.get("note") or "",
                    **({"evidence": {"doc_id": ev.get("doc_id") or "", "note": note}} if note is not None else {})})
    return _card(user, production, sid, "checklist.set", rows, {"new": new}, left=left)


def _save_checklist(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    now = {it["key"]: it for it in _items(user, production)}
    _same([[x["key"], *((now[x["key"]]["status"], now[x["key"]]["revision_hash"], (now[x["key"]].get("evidence") or {}).get("note") or "") if x["key"] in now else ())] for x in body["new"]],
          [[x["key"], x["was"], x["text"], x["old_note"]] for x in body["new"]])
    for x in body["new"]:
        checklist_routes.write_status(user, production, die, config, {k: x[k] for k in ("key", "status", "evidence") if k in x}, via)


# ── a part: its own fields and its purchasing line ───────────────────────────

def _parts(bom: AO._Bom, given: dict) -> tuple[list[str], list[dict]]:
    """The parts the person named, assemblies too, and the words that are no part of this production."""
    if not bom.parts:
        raise Refused("empty_bom")
    words, picked, left = AO._split(given.get("part")), [], []
    names = {pid: (*bom.name(pid).values(), pid) for pid in bom.parts}
    for i, word in enumerate(words):
        hits = AO._meant(word, names)
        if not hits and not word.startswith(BY_ID) and AO._category(word):
            hits = [pid for pid in bom.parts if bom.about[pid]["effective"] == AO._category(word)]
        if len(hits) > 1:
            raise _several("part", given, words, i, {p: bom.name(p) for p in hits}, "part")
        if not hits:
            left.append({"word": AO._said(word), "reason": "not_in_bom"})
        picked += hits
    if not picked:
        raise Choose("not_found_part" if left else "which_part", [{"label": bom.name(p), "input": {**given, "part": BY_ID + p}} for p in bom.parts], word=", ".join(x["word"] for x in left))
    picked = list(dict.fromkeys(picked))
    if len(picked) > MAX_ROWS:
        raise Refused("too_many_rows", value=str(MAX_ROWS))
    return picked, left


def _part_now(bom: AO._Bom, pid: str, field: str) -> Any:
    part = bom.parts[pid]
    if field == "name":
        return bom.name(pid)
    if field in ("material", "spec"):
        return {k: str(v or "") for k, v in models.normalize_i18n_dict(part.get(field + "_i18n") or part.get(field) or "", default_zh=str(part.get(field) or "")).items()}
    if field == "coating":
        return models._text_pair(part.get("coating")) or {"en": "", "zh": ""}
    if field == "category":
        return bom.about[pid]["category"]
    if field == "qty_per_motor":
        name = next((n for n in AO.LISTS if pid in bom.rows[n]), None)
        return bom.per(name, pid) if name is not None else part.get(field)
    return part.get(field)


def _class_said(given: dict) -> dict[str, Any]:
    """The category and the thickness as said, only those that were said; None for one that is taken off."""
    new: dict[str, Any] = {}
    if "category" in given:
        said = given["category"].strip()
        new["category"] = None if said.lower() in OFF else AO._category(said)
        if new["category"] is None and said.lower() not in OFF:
            raise Refused("bad_number", field="category", value=said[:40])
        if categories.is_service(new["category"]):
            raise Refused("category_by_hand", categories=[AO._label(new["category"])])
    if "thickness" in given:
        raw = given["thickness"].strip().lower().replace(",", ".").removesuffix("mm").strip()
        off = raw in OFF
        if not off and not (re.fullmatch(r"\d{1,3}(\.\d{1,4})?", raw) and 0 < float(raw) <= 100):
            raise Refused("bad_number", field="thickness", value=given["thickness"].strip()[:40])
        new["thickness_mm"] = None if off else float(raw)
    return new


def part_fill(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    from motor_ai_sim.production import routes as R
    production = _here(request, user, production, given, "part.fill")
    bom = AO._Bom(production["die"], production["config"])
    texts = {k: _text(given, k, most) for k, most in (("name", 120), ("material", 200), ("spec", 400), ("coating", 200))}
    texts = {k: v for k, v in texts.items() if v is not None}
    new = _class_said(given)
    qty = _whole_number(given, "qty", 1, O.MAX_QTY)
    if qty is not None:
        new["qty_per_motor"] = qty
    if not new and not texts:
        raise Refused("nothing_said")
    pids, left = _parts(bom, given)
    if len(pids) > 1 and "name" in texts:
        raise Refused("one_part")
    if texts.get("name") == "":
        raise Refused("bad_number", field="name", value=given["name"].strip()[:40])
    for pid in pids:
        names = [bom.name(pid)]
        if new.get("thickness_mm") is not None and (new.get("category") or bom.about[pid]["effective"]) not in ("copper_plate", "fr4_insulation"):
            raise Refused("thickness_here", names=names)
        if qty is not None and any(models.is_per_order(bom.rows[n].get(pid)) for n in AO.LISTS):
            raise Refused("per_order", names=names)
        if qty is not None:
            try:
                R._quantity_sent(bom.die, bom.config, pid, qty)
            except HTTPException as exc:                              # the page would refuse it too
                raise Refused("not_possible", message=str(exc.detail))
        if "category" in new and categories.is_service(bom.about[pid]["category"]):
            raise Refused("category_by_hand", categories=[AO._label(bom.about[pid]["category"])])
    new.update(assistant_words.both(texts))
    rows, changes = [], []
    for pid in pids:
        was = {k: _part_now(bom, pid, k) for k in new}
        changed = {k: v for k, v in new.items() if (_two(v) != _two(was[k]) if k in texts else v != was[k])}
        for k in changed:
            show = (lambda x: AO._label(x) if x else "") if k == "category" else (lambda x: x)
            rows.append(_row(bom.name(pid), k, show(was[k]), show(changed[k])))
        if changed:
            changes.append({"part_id": pid, "new": changed, "was": {k: was[k] for k in changed}})
    return _card(user, production, sid, "part.fill", rows, {"new": changes}, item=pids[0] if len(pids) == 1 else "", left=left)


def _sent(field: str, value: Any) -> Any:
    """The value as the page sends it."""
    if field != "name":
        return value
    src = "zh" if models._CJK_RE.search(value["zh"]) and not value["en"] else "en"
    other = "en" if src == "zh" else "zh"
    return {**value, "src_lang": src, "status": {src: "confirmed", other: "machine" if value[other] else "pending"}}


def _save_part(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes as R
    bom = AO._Bom(die, config)
    _same([{k: _part_now(bom, x["part_id"], k) for k in x["was"]} if x["part_id"] in bom.parts else None for x in body["new"]], [x["was"] for x in body["new"]])
    for x in body["new"]:
        R.write_part(user, production, die, config, x["part_id"], {("%s_i18n" % k if k in ("material", "spec") else k): _sent(k, v) for k, v in x["new"].items()}, via)


def _lines(die: str, config: str) -> dict[str, dict]:
    return {str(r.get("part_id")): r for r in store.load_file(die, config, "procurement.json").get("rows") or [] if isinstance(r, dict)}


PURCHASE = {"need_by": "need_by", "requested": "requested_on", "confirmed": "confirmed_on"}


def purchase(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = _here(request, user, production, given, "part.purchase")
    bom, lines = AO._Bom(production["die"], production["config"]), _lines(production["die"], production["config"])
    new: dict[str, Any] = {field: "" if given[k].strip().lower() in OFF else _planned(given[k]) for k, field in PURCHASE.items() if k in given}
    new.update({k: v for k, v in (("supplier", _text(given, "supplier", 120)), ("lead_time_days", _whole_number(given, "lead", 0, 2000)), ("note", _text(given, "note", 500))) if v is not None})
    if not new:
        raise Refused("nothing_said")
    pids, left = _parts(bom, given)
    rows, changes = [], []
    for pid in pids:
        was = {k: _line_now(lines, pid, k) for k in new}
        changed = {k: v for k, v in new.items() if v != was[k]}
        rows += [_row(bom.name(pid), "purchase_note" if k == "note" else k, was[k], v) for k, v in changed.items()]
        if changed:
            changes.append({"part_id": pid, "new": changed, "was": {k: was[k] for k in changed}})
    return _card(user, production, sid, "part.purchase", rows, {"new": changes}, item=pids[0] if len(pids) == 1 else "", left=left)


def _line_now(lines: dict, pid: str, field: str) -> Any:
    value = (lines.get(pid) or {}).get(field)
    return int(value or 0) if field == "lead_time_days" else str(value or "")


def _save_purchase(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes as R
    lines, parts = _lines(die, config), AO._Bom(die, config).parts
    _same([{k: _line_now(lines, x["part_id"], k) for k in x["was"]} if x["part_id"] in parts else None for x in body["new"]], [x["was"] for x in body["new"]])
    for x in body["new"]:
        R.write_procurement_line(user, die, config, x["part_id"], {**(lines.get(x["part_id"]) or {}), **x["new"]}, via)      # the whole line: receipts and the order's own dates stay


# ── the number of motors ─────────────────────────────────────────────────────

def motors(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = _here(request, user, production, given, "production.motors")
    qty = _whole_number(given, "motors", 1, O.MAX_QTY)
    if qty is None:
        raise Refused("nothing_said")
    was = int(production.get("order_quantity") or 0)
    return _card(user, production, sid, "production.motors", [_row(None, "order_quantity", was, qty)] if qty != was else [], {"new": qty, "was": was})


def _save_motors(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes as R
    _same(int((store.load_file(die, config, "production.json") or {}).get("order_quantity") or 0), body["was"])
    R.write_order_quantity(user, die, config, body["new"], via)


# ── the documents ────────────────────────────────────────────────────────────

def _documents(user: dict, production: dict) -> dict[str, dict]:
    """The current files of the Documents tab as this person sees them there, the newest first."""
    from motor_ai_sim.production import routes as R
    rows = (store.load_file(production["die"], production["config"], "documents.json") or {}).get("documents") or []
    shown = [d for d in rows if isinstance(d, dict) and d.get("id") and not models.is_stale_doc(d) and not models.is_certification(d) and not R._hidden_doc(user, production, d)]
    return {str(d["id"]): d for d in sorted(shown, key=lambda d: str(d.get("uploaded_at") or ""), reverse=True)}


def _doc_option(d: dict, names: list[str]) -> dict:
    """A file on a button; the day it was uploaded only when another one has the same name."""
    name = str(d.get("name") or "")
    return _two("%s (%s)" % (name, str(d.get("uploaded_at") or "")[:10]) if names.count(name) > 1 else name)


def _named(shown: dict[str, dict], given: dict, key: str, about: str) -> tuple[list[str], list[dict]]:
    """The documents the person named, and the words that are none.  A file name may hold a comma: only ``;`` separates."""
    if not shown:
        raise Refused("no_documents")
    names = [str(d.get("name") or "") for d in shown.values()]
    words, picked, left = [w.strip() for w in re.split(r"[;\n]", given.get(key) or "") if w.strip()], [], []
    for i, word in enumerate(words):
        hits = AO._meant(word, {i_: (str(d.get("name") or ""),) for i_, d in shown.items()})
        if len(hits) > 1:
            raise _several(key, given, words, i, {h: _doc_option(shown[h], names) for h in hits}, about)
        if not hits:
            left.append({"word": AO._said(word), "reason": "no_document"})
        picked += hits
    if not picked:
        raise Choose("not_found_document" if left else about, [{"label": _doc_option(d, names), "input": {**given, key: BY_ID + i}} for i, d in shown.items()], word=", ".join(x["word"] for x in left))
    if len(set(picked)) > MAX_ROWS:
        raise Refused("too_many_rows", value=str(MAX_ROWS))
    return list(dict.fromkeys(picked)), left


def document_fill(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    from motor_ai_sim.production import routes as R
    production = _here(request, user, production, given, "document.fill")
    off = given.get("topic", "").strip().lower() in OFF | {"auto", "automatic"}
    topic, name = None if off else _one_of(given, "topic", TOPICS), _text(given, "name", 180)
    name = name and assistant_words.english("name", name)
    if "topic" not in given and name is None:
        raise Refused("nothing_said")
    shown = _documents(user, production)
    ids, left = _named(shown, given, "document", "which_document")
    if name is not None and len(ids) > 1:
        raise Refused("one_document")
    rows, changes = [], []
    label = lambda t: _pair(TOPICS[t]) if t in TOPICS else _pair(("Automatic", "自动"))          # noqa: E731
    for i in ids:
        doc, new = shown[i], {}
        old = str(doc.get("name") or "")
        if name is not None:
            ext = re.search(r"\.[^. ]+$", old)
            try:                                                      # the kind of the file stays: the person says the name, the extension is the file's own
                said = R._clean_file_name(name if not ext or name.lower().endswith(ext.group(0).lower()) else name + ext.group(0))
            except HTTPException:
                raise Refused("bad_number", field="name", value=given["name"].strip()[:40])
            if said != old:
                new["name"] = said
                rows.append(_row(old, "file_name", old, said))
        if "topic" in given and topic != (doc.get("topic") or None):
            new["topic"] = topic
            rows.append(_row(old, "topic", label(doc.get("topic")), label(topic)))
        if new:
            changes.append({"doc_id": i, "new": new, "was": {k: doc.get(k) or None for k in ("name", "topic")}})
    return _card(user, production, sid, "document.fill", rows, {"new": changes}, item=ids[0] if len(ids) == 1 else "", left=left)


def _save_documents(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes as R
    shown = _documents(user, production)
    _same([{k: shown[x["doc_id"]].get(k) or None for k in x["was"]} if x["doc_id"] in shown else None for x in body["new"]], [x["was"] for x in body["new"]])
    for x in body["new"]:
        R.write_document(user, die, config, x["doc_id"], x["new"], via)


def document_archive(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """Into the Archive, never deleted (owner 2026-12-25).  An invoice only by those who may read it, a file a revision released only by a new revision, as on the page."""
    production = _here(request, user, production, given, "document.archive")
    shown = _documents(user, production)
    ids, left = _named(shown, given, "document", "which_document")
    by: list[str] = []
    if "by" in given:
        by, unknown = _named({i: d for i, d in shown.items() if i not in ids}, given, "by", "which_newer")
        if unknown or len(by) > 1:
            raise Refused("one_document")
    if any(shown[i].get("kind") == "invoice" for i in ids) and not access.can_edit_costs(user, production):
        raise Refused("no_right")
    released = store.released_files(production["die"], production["config"])
    kept = [_two(shown[i].get("name")) for i in ids if str(shown[i].get("file_id") or "") in released and store._doc_protected(shown[i])]
    if kept:
        raise Refused("released_document", names=kept)
    reason = _text(given, "reason", 200) or ""
    if by:
        reason = "Replaced by %s.%s" % (shown[by[0]].get("name"), " " + reason if reason else "")
    if len(reason) < 3:
        raise Choose("archive_reason", [{"label": _pair(w), "input": {**given, "reason": w[0]}} for w in WHY])
    rows = []
    for i in ids:
        name = str(shown[i].get("name") or "")
        rows += [_row(name, "place", _pair(CURRENT), _pair(ARCHIVE)), _row(name, "reason", "", reason[:300])]
    return _card(user, production, sid, "document.archive", rows, {"new": [{"doc_id": i, "was": str(shown[i].get("name") or "")} for i in ids], "reason": reason[:300], "by": by[0] if by else ""}, left=left)


def _save_archive(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes as R
    shown = _documents(user, production)
    _same([str(shown[x["doc_id"]].get("name") or "") if x["doc_id"] in shown else None for x in body["new"]], [x["was"] for x in body["new"]])
    _same(not body["by"] or body["by"] in shown, True)                  # the newer file is still there: the last version never goes into the archive
    for x in body["new"]:
        R.write_document_archive(user, production, die, config, x["doc_id"], {"reason": body["reason"]}, via)


# ── the person's press ───────────────────────────────────────────────────────

SAVES = {"schedule.fill": _save_schedule, "checklist.set": _save_checklist, "part.fill": _save_part, "part.purchase": _save_purchase, "production.motors": _save_motors,
         "document.fill": _save_documents, "document.archive": _save_archive}


def _same(now: Any, shown: Any) -> None:
    if now != shown:
        raise O.OrderError("fields_changed", "These values were changed meanwhile. Nothing was written.", status=409)


@O.one_at_a_time
def write(die: str, config: str, user: dict, production: dict, card_id: str, via: str) -> dict:
    """Write what the card showed.  Under the lock of the production: a second press finds the card done and writes nothing."""
    card = assistant_store.get(die, config, card_id, _email(user))
    if card is None:
        raise O.OrderError("card_not_found", "This card is not known here. Ask the assistant again.", status=404)
    if card["state"] == "open":
        card["order_id"] = SAVES[card["op"]](user, production, die, config, card["body"], via) or card_id
        assistant_store.close(die, config, card_id, "done", card["order_id"])
    elif card["state"] != "done":
        raise O.OrderError("card_closed", "This card was closed. Ask the assistant again.", status=409)
    return _place(card)


def _place(card: dict) -> dict:
    """The tab, and the line in it; a part that was just added is that line itself."""
    made = str(card.get("order_id") or card["id"])
    return {"id": made, "tab": TAB[card["op"]], "item": made if card["op"] == "part.add" else card["body"].get("item") or ""}


def written(die: str, config: str, card: dict) -> Optional[dict]:
    """Where the values of this card stand; None when it did not write them yet."""
    return _place(card) if card["state"] == "done" else None


from motor_ai_sim.production import assistant_life, assistant_purchase  # noqa: E402,F401 - they add their operations to the tables above
