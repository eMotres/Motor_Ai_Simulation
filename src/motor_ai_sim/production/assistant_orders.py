"""What the assistant's order operations answer: the server reads the BOM and the orders as the signed-in person and builds the card (owner 2026-12-25).

The input is the person's words as the model passed them on: it is looked up here, never trusted.  What does not fit exactly becomes a choice on the card, not a guess.
Nothing is written but the card itself; the order is made after the person's press (``assistant_routes.confirm``).  No price stands on a card, except
in ``assistant_purchase``: for the holder of the orders and prices right."""
from __future__ import annotations

import datetime
import re
from typing import Any, Iterable, Optional

from motor_ai_sim import assistant_day, assistant_ops as ops
from motor_ai_sim.production import access, assistant_store, assistant_words, board_sets, categories, models, order as O, order_bom, store

LISTS = ("", "tooling")
MAX_CHOICES = 40
YES = {"yes", "true", "1", "all", "everything"}
#: ``parts`` value that names one part of the BOM exactly (a button of the card); a word of the person never starts like this
BY_ID = "id:"
#: answered by ``development.assistant_projects``
PROJECT = ("project.fields", "project.motor", "project.document", "specification.fill", "specification.sheet", "message.prepare")
#: answered by ``assistant_mine``: they need no open project and no open production
PERSONAL = ("list.state", "project.new", "company.card", "person.card", "ticket.state", "my.settings")
PROJECT_PAGE, PRODUCTION_FILES = ("project.document", "specification.fill", "specification.sheet"), ("document.fill", "document.archive")


class Refused(Exception):
    def __init__(self, reason: str, **more: Any):
        super().__init__(reason)
        self.card = {"kind": "refused", "reason": reason, **more}


class Choose(Exception):
    """The card asks: each option is the same operation with a more exact input."""

    def __init__(self, about: str, options: list[dict], **more: Any):
        super().__init__(about)
        self.card = {"kind": "choose", "about": about, "options": options[:MAX_CHOICES], **({"more": len(options) - MAX_CHOICES} if len(options) > MAX_CHOICES else {}), **more}


# ── who may ──────────────────────────────────────────────────────────────────

def _member(request: Any, place: Any) -> tuple[Optional[dict], Optional[dict]]:
    """``(user, production)`` for a member with the full view (the NDA gate included), production None otherwise.  The chat route itself is not a production route,
    so its scope gate does not apply here: a scoped member is refused by the orders right."""
    user = access.require_signed_in(request)
    die, config = (place or {}).get("die"), (place or {}).get("config")
    if not isinstance(die, str) or not isinstance(config, str) or not die or not config:
        return user, None
    try:
        production = access.load_production(die[:120], config[:120])
    except ValueError:
        return user, None
    if not isinstance(production, dict):
        return user, None
    if not access.is_admin(user):
        if access.is_member(str(user.get("email") or ""), production) is None or access.full_view_denial(request, user, production) is not None:
            return user, None
    return user, production


def _productions(request: Any, user: dict, right) -> list[dict]:
    """The productions where this person has ``right``: signed NDA, not archived."""
    from motor_ai_sim.production import routes as R
    out = []
    for p in R._production_list_for(str(user.get("email") or ""), access.is_admin(user)):
        if p.get("status") == "archived":
            continue
        _u, production = _member(request, p)
        if production is not None and right(user, production):
            out.append(production)
    return out


def _title(production: dict) -> dict:
    t = production.get("title") if isinstance(production.get("title"), dict) else {}
    name = "%s / %s" % (production.get("die"), production.get("config"))
    return {"en": str(t.get("en") or t.get("zh") or name), "zh": str(t.get("zh") or t.get("en") or name)}


def _at(production: dict) -> dict:
    return {"die": production["die"], "config": production["config"]}


def _choose_production(request: Any, user: dict, right, given: dict) -> None:
    found = _productions(request, user, right)
    if not found:
        raise Refused("no_production")
    raise Choose("production", [{**_at(p), "label": _title(p), "note": "%s / %s" % (p["die"], p["config"]), "input": given} for p in found])


# ── the chat ─────────────────────────────────────────────────────────────────

def prompt(request: Any, place: Any, project: Any = None) -> str:
    """The block of the system prompt with the operations open to this person here (``project``: the open project page); "" when it cannot be decided."""
    try:
        user, production = _member(request, place)
        from motor_ai_sim import assistant_mine
        from motor_ai_sim.development import assistant_projects, assistant_spec
        from motor_ai_sim.production import assistant_boards, assistant_fields, assistant_open
        if production is not None:
            here = [production]
        elif isinstance(place, dict) and place.get("die"):
            here = []                                                 # a production is open, but not to this person in full (no member, no signed NDA)
        else:
            here = _productions(request, user, lambda _u, _p: True)
        may = lambda right: any(right(user, p) for p in here)         # noqa: E731
        order = may(access.can_order_and_price)
        read, edit = order or may(access.can_read_orders), may(assistant_boards.may_edit)
        fill = [name for name, right in assistant_fields.RIGHTS.items() if may(right)]
        project_open, more = assistant_projects.open_here(user, project)
        skip = PROJECT_PAGE if production is not None else PRODUCTION_FILES if project_open else ()   # "the drawing" is a file of the open page, "the speed" a value of it
        fill = [name for name in [*fill, *more] if name not in skip] + assistant_mine.open_to(user)
        places = assistant_open.open_to(user, here, project) if here or not (isinstance(place, dict) and place.get("die")) else []
        if not (order or read or edit or fill or places or production is not None):
            return ""
        return ops.prompt(production_open=production is not None, project_open=project_open, may_order=order, may_read_orders=read, may_edit=edit, may_fill=fill, categories=categories.CATEGORIES,
                          places=places, questions=assistant_spec.words() if assistant_spec.NAME in fill else "",
                          sheet=assistant_projects.sheet_words(user, project) if project_open else ("", ""))
    except Exception:                                                 # noqa: BLE001 - without rights there are no operations; the answer still goes out
        return ""


def answer(request: Any, place: Any, name: Any, given: Any, sid: str, project: Any = None) -> dict:
    """The card for one named operation (``project``: the open project page).  Every refusal is a card too: the person always reads why."""
    return assistant_words.on(_answer(request, place, name, given, sid, project))


def _answer(request: Any, place: Any, name: Any, given: Any, sid: str, project: Any) -> dict:
    op = ops.working(name)
    given = {k: str(v)[:ops.most(k)] for k, v in given.items() if op and k in op.inputs and v not in (None, "")} if isinstance(given, dict) else {}
    production = None
    assistant_day.hear(request)
    assistant_words.begin(given)
    try:
        if op is not None and op.name == "page.open":
            from motor_ai_sim.production import assistant_open
            return {"name": op.name, **assistant_open.answer(request, place, project, given)}
        does = _answers().get(op.name) if op else None
        if does is None and (op is None or op.name not in PROJECT + PERSONAL):
            raise Refused("unknown_operation")
        user, production = _member(request, place)
        assistant_words.whose(user)
        if op.name in PERSONAL:
            from motor_ai_sim import assistant_mine
            return {"name": op.name, **assistant_mine.answer(request, user, op.name, given, sid, production, project)}
        if does is None:
            from motor_ai_sim.development import assistant_projects
            return {"name": op.name, **assistant_projects.answer(request, project, op.name, given, sid, production)}
        if production is None and isinstance(place, dict) and place.get("die"):
            raise Refused("no_right")
        card = does(request, user, production, given, sid)
    except (Refused, Choose) as exc:
        card = {**(_at(production) if production else {}), **exc.card}
    return {"name": str(name or "")[:60], **card}


# ── finding what the person named ────────────────────────────────────────────

def _words(text: Any) -> list[str]:
    """Lower-case words; a plural s is dropped, Chinese stays in one piece."""
    out = re.findall(r"[a-z]+|\d+(?:\.\d+)?|[^\W\da-z_]+", str(text or "").lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in out]


def _hit(asked: str, names: Iterable[Any]) -> int:
    """2 = the whole name, 1 = every word asked for stands in one name, 0 = not this one.  ``asked`` may be the person's word and its English one: ``端盖|end cover``."""
    names = list(names)
    return max(_hit_one(way, names) for way in asked.split("|"))


def _meant(asked: str, names: dict[str, Iterable[Any]]) -> list[str]:
    """The ids of ``{id: names}`` this word means: the exact name wins over names that only contain it."""
    if asked.startswith(BY_ID):
        pid = asked[len(BY_ID):]
        return [pid] if pid in names else []
    names = {pid: list(n) for pid, n in names.items()}
    hits = [(pid, _hit(asked, n)) for pid, n in names.items()]
    found = [p for p, h in hits if h == 2] or [p for p, h in hits if h == 1]
    if found or _category(asked):
        return found
    return [pid for pid, n in names.items() if any(_stands_in(title, way) for title in n for way in asked.split("|"))]


def _stands_in(title: Any, said: str) -> bool:
    """The whole title stands in the longer words of the person: "PT1000" in "the PT1000 sensor".  Chinese has no spaces: there the title must close the words
    (电机端盖 is an 端盖, 端盖螺丝 is not) and have two characters."""
    name, have = _words(title), _words(said)
    if not name or sum(map(len, name)) < 2 or not any(w[0].isalpha() for w in name):
        return False
    if len(name) == 1 and re.fullmatch(r"[\u4e00-\u9fff]{2,}", name[0]):
        return any(w.endswith(name[0]) for w in have)
    return any(have[i:i + len(name)] == name for i in range(len(have) - len(name) + 1))


def _said(asked: str) -> str:
    """The word to show: the person's own, not its translation."""
    return "" if asked.startswith(BY_ID) else asked.partition("|")[0].strip()[:80]


def _hit_one(asked: str, names: list) -> int:
    want, best = _words(asked), 0
    if not want:
        return 0
    for n in names:
        have = _words(n)
        if have == want:
            return 2
        if all(w in have or (not w.isascii() and any(w in h for h in have)) for w in want):
            best = 1
    return best


def _split(value: Any) -> list[str]:
    return [x.strip() for x in re.split(r"[;,\n]", str(value or "")) if x.strip()]


def _category(asked: str) -> Optional[str]:
    low = asked.strip().lower()
    if low in categories.known_ids():
        return low
    hits = [(c["id"], _hit(asked, (c["en"], c["zh"], c["id"].replace("_", " ")))) for c in categories.CATEGORIES]
    whole = [c for c, h in hits if h == 2] or [c for c, h in hits if h == 1]
    return whole[0] if len(whole) == 1 else None


def _number(given: dict, key: str, low: int) -> Optional[int]:
    if key not in given:
        return None
    raw = given[key].strip()
    if not re.fullmatch(r"[+-]?\d{1,7}", raw) or not low <= int(raw) <= O.MAX_QTY:
        raise Refused("bad_number", field=key, value=raw[:40])
    return int(raw)


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _day(said: str) -> str:
    """The day the person said, as YYYY-MM-DD: a date, a date without its year (the last one that was), today, yesterday, a weekday (the last one).  "" for nothing said.
    The model does not know what day it is, so it passes the word on.  A day to come is refused; one day ahead is somebody's today."""
    said = said.strip().lower()
    today = assistant_day.today()
    if not said:
        return ""
    if said in ("today", "yesterday"):
        return (today - datetime.timedelta(days=said == "yesterday")).isoformat()
    if said in _WEEKDAYS:
        return (today - datetime.timedelta(days=(today.weekday() - _WEEKDAYS.index(said)) % 7)).isoformat()
    try:
        if re.fullmatch(r"\d{1,2}-\d{1,2}", said):
            month, date = (int(x) for x in said.split("-"))
            day = next(d for d in (datetime.date(y, month, date) for y in (today.year, today.year - 1)) if d <= today + datetime.timedelta(days=1))
        else:
            day = datetime.date.fromisoformat(said)
    except (ValueError, StopIteration):
        raise Refused("bad_date", value=said[:40])
    if day > today + datetime.timedelta(days=1):
        raise Refused("day_to_come", value=day.isoformat())
    return day.isoformat()


class _Bom:
    """The two lists of the production with what is needed to pick positions."""

    def __init__(self, die: str, config: str):
        self.die, self.config = die, config
        self.parts = {str(p.get("id")): p for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)}
        self.rows = {name: {pid: r for pid, r in order_bom.bom_rows(die, config, bool(name)).items() if pid in self.parts} for name in LISTS}
        self.about = {pid: categories.describe(p) for pid, p in self.parts.items()}
        self.orders, self.received = O.list_orders(die, config), order_bom.received_total(die, config)
        self.held = {name: order_bom.active_orders(self.orders, self.received, name) for name in LISTS}
        self.placed = {name: {ln["part_id"] for o in self.orders if (o.get("list") or "") == name and o.get("status") in order_bom.PLACED for ln in o["lines"]} for name in LISTS}

    def name(self, pid: str) -> dict:
        return O._bilingual(self.parts[pid].get("name"))

    def assembly(self, pid: str) -> bool:
        return str(self.parts[pid].get("kind") or "") == "assembly"

    def board(self, pid: str) -> str:
        """Why a circuit board cannot go into an order now: ``board_no_set`` / ``board_no_gerber``, ``"board"`` = a person answers its variant or warnings first."""
        docs = [d for d in (store.load_file(self.die, self.config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]
        question, why = board_sets.asks(self.die, self.config, self.parts[pid], docs)
        return why or ("board" if question else "")

    def per(self, name: str, pid: str) -> int:
        row = self.rows[name][pid]
        return models.fixed_qty(row) if models.is_per_order(row) else max(0, int(row.get("qty_per_motor") or 0))

    def free(self, name: str, pid: str) -> bool:
        return pid not in self.held[name] and not self.assembly(pid) and self.per(name, pid) > 0

    def never_ordered(self, name: str, pid: str) -> bool:
        """What "not ordered yet" means: free, and neither ordered before nor received.  A part that came in full can be ordered again, but only when it is named."""
        return self.free(name, pid) and pid not in self.placed[name] and not self.received.get(pid)

    def unquantified(self, name: str) -> list[dict]:
        """The parts of the list that nobody ordered and that cannot be ordered as they stand: the BOM has no quantity."""
        return [{"part_id": p, "name": self.name(p), "reason": "no_quantity"} for p in self.rows[name]
                if p not in self.held[name] and not self.assembly(p) and not self.per(name, p)]

    def of_category(self, name: str, wanted: set) -> list[str]:
        return [pid for pid in self.rows[name] if self.about[pid]["effective"] in wanted]

    def named(self, name: str, asked: str) -> list[str]:
        """The parts of the list this word means."""
        return _meant(asked, {pid: (*self.name(pid).values(), pid) for pid in self.rows[name]})


def _pick(bom: _Bom, given: dict) -> tuple[str, list[str], list[dict]]:
    """``(list, the parts, what was named and is not in the BOM)``.  One card is for ONE list, as one order is: the motor BOM first, the Tooling list only when
    nothing of the motor BOM was meant."""
    cats, unknown = set(), []
    words = _split(given.get("parts"))
    for asked in _split(given.get("category")):
        cid = _category(asked)
        if cid:
            cats.add(cid)
        else:
            words.append(asked)                                       # not a category: perhaps a part
    everything = given.get("all", "").strip().lower() in YES
    if not any(bom.rows.values()):
        raise Refused("empty_bom")
    if not cats and not words and not everything:
        raise _what(bom, given)

    if everything and not cats and not words:
        for name in LISTS:
            picked = [pid for pid in bom.rows[name] if bom.never_ordered(name, pid)]
            if picked:                                                # what the person must know about although it is not in this draft
                tools = [] if name else [{"part_id": p, "name": bom.name(p), "reason": "other_list", "list": "tooling"} for p in bom.rows["tooling"] if bom.never_ordered("tooling", p)]
                return name, picked, bom.unquantified(name) + tools
        raise _nothing(bom)

    chosen = {name: bom.of_category(name, cats) for name in LISTS}
    if everything:                                                    # "all CNC parts that are not ordered"
        chosen = {name: [p for p in pids if bom.never_ordered(name, p)] for name, pids in chosen.items()}
    for i, asked in enumerate(words):
        main = bom.named("", asked)
        found_in, hits = ("", main) if main else ("tooling", bom.named("tooling", asked))
        if not hits:
            cid = None if asked.startswith(BY_ID) else _category(asked)   # the model put a category among the parts
            if cid:
                for name in LISTS:
                    chosen[name] += bom.of_category(name, {cid})
            else:
                unknown.append({"word": _said(asked), "reason": "not_in_bom"})
            continue
        if len(hits) > 1:
            def with_(ids: list[str]) -> dict:
                rest = {k: v for k, v in given.items() if k not in ("parts", "category")}
                return {**rest, **({"category": ";".join(sorted(cats))} if cats else {}), "parts": ";".join([*words[:i], *(BY_ID + p for p in ids), *words[i + 1:]])}
            options = [{"label": bom.name(p), "input": with_([p])} for p in hits]
            whole = with_(hits)
            if len(whole["parts"]) <= ops.MAX_VALUE:
                options.append({"all": len(hits), "input": whole})
            raise Choose("part", options, word=_said(asked))
        chosen[found_in] += hits
    name = "" if chosen[""] or not chosen["tooling"] else "tooling"
    other = "tooling" if name == "" else ""
    left = [{"part_id": p, "name": bom.name(p), "reason": "other_list", "list": other} for p in dict.fromkeys(chosen[other])]
    picked = list(dict.fromkeys(chosen[name]))
    if not picked:
        if unknown:
            raise _not_found(bom, given, [u["word"] for u in unknown if u["word"]])
        raise Refused("nothing_in_category", categories=[_label(c) for c in sorted(cats)])
    return name, picked, left + unknown


def _not_found(bom: _Bom, given: dict, words: list[str]) -> Exception:
    """None of the words is in the BOM: the person picks one of the parts that are still to order."""
    rest = {k: v for k, v in given.items() if k not in ("parts", "category", "all")}
    options = [{"label": bom.name(p), "input": {**rest, "parts": BY_ID + p}} for name in LISTS for p in bom.rows[name] if bom.never_ordered(name, p)]
    return Choose("not_found", options, word=", ".join(words)) if options else Refused("not_in_bom", words=words)


def _label(category_id: str) -> dict:
    c = next((c for c in categories.CATEGORIES if c["id"] == category_id), None)
    return {"en": c["en"], "zh": c["zh"]} if c else {"en": category_id, "zh": category_id}


def _nothing(bom: _Bom) -> Exception:
    """Nothing can be ordered: all of it is in orders already, or what is left has no quantity."""
    left = [x for name in LISTS for x in bom.unquantified(name)]
    return Refused("nothing_left", left_out=left) if left else Refused("all_ordered")


def _what(bom: _Bom, given: dict) -> Exception:
    """Nothing was named: the categories that still have something to order."""
    options = []
    for c in categories.CATEGORIES:
        n = max(sum(1 for p in bom.of_category(name, {c["id"]}) if bom.never_ordered(name, p)) for name in LISTS)
        if n:
            options.append({"label": _label(c["id"]), "count": n, "input": {**given, "category": c["id"]}})
    if not options:
        return _nothing(bom)
    options.append({"all": max(sum(1 for p in bom.rows[name] if bom.never_ordered(name, p)) for name in LISTS), "input": {**given, "all": "yes"}})
    return Choose("what", options)


# ── supplier, stock, what was bought already ─────────────────────────────────

def _supplier(user: dict, production: dict, given: dict, part_ids: list[str]) -> tuple[dict, str]:
    """``({id, name}, why not)``.  The one the person named, else the one that stands for ALL these parts in the schedule; anything else stays not chosen."""
    die, config = production["die"], production["config"]
    allowed = O.allowed_suppliers(access.is_admin(user), production, die, config)
    asked = given.get("supplier", "")
    if asked.startswith(BY_ID):
        found = [c for c in allowed if c["id"] == asked[len(BY_ID):]]
        return ({"id": found[0]["id"], "name": found[0]["name"]}, "") if found else ({"id": None, "name": ""}, "unknown")
    if asked:
        hits = [(c, _hit(asked, (c["name"],))) for c in allowed]
        found = [c for c, h in hits if h == 2] or [c for c, h in hits if h == 1]
        if len(found) > 1:
            raise Choose("supplier", [{"label": {"en": c["name"], "zh": c["name"]}, "input": {**given, "supplier": BY_ID + c["id"]}} for c in found], word=asked[:80])
        return ({"id": found[0]["id"], "name": found[0]["name"]}, "") if found else ({"id": None, "name": ""}, "unknown")
    rows = {str(r.get("part_id")): str(r.get("supplier") or "").strip().lower() for r in (store.load_file(die, config, "procurement.json") or {}).get("rows", [])
            if isinstance(r, dict)}
    names = {rows.get(p, "") for p in part_ids}
    if names == {""}:
        return {"id": None, "name": ""}, "none"
    if len(names) > 1:
        return {"id": None, "name": ""}, "differ"
    tied = O.tied_company_ids({}, [{"supplier": n} for n in names])
    found = [c for c in allowed if c["id"] in tied]
    return ({"id": found[0]["id"], "name": found[0]["name"]}, "") if len(found) == 1 else ({"id": None, "name": ""}, "unknown")


def _in_stock(request: Any) -> Optional[dict[str, int]]:
    """``{part_id: pieces}`` for who may read the stock, None for everybody else.  Never subtracted: the card only says what lies there."""
    from fastapi import HTTPException
    from motor_ai_sim.production import stock, stock_routes
    try:
        stock_routes._who(request)
    except HTTPException:
        return None
    out: dict[str, int] = {}
    for it in stock.items():
        if it.get("part_id") and int(it.get("qty") or 0) > 0:
            out[str(it["part_id"])] = out.get(str(it["part_id"]), 0) + int(it["qty"])
    return out


def _bought(die: str, config: str) -> dict[str, dict]:
    """What was got for a part without an order of the BOM: a purchase in a shop, or an order date typed in the schedule."""
    from motor_ai_sim.production import shop_orders
    out: dict[str, dict] = {}
    for pid, bought in shop_orders.covering(die, config).items():            # the same count as the BOM's Procurement
        out[pid] = {"shop_qty": sum(b["qty"] for b in bought), "shop_orders": [b["number"] for b in bought if b["number"]]}
    ours = {ln["part_id"] for o in O.list_orders(die, config) if o.get("placed_at") for ln in o.get("lines") or []}
    for r in (store.load_file(die, config, "procurement.json") or {}).get("rows", []):
        if isinstance(r, dict) and r.get("ordered_on") and str(r.get("part_id")) not in ours:
            out.setdefault(str(r["part_id"]), {})["marked_on"] = str(r["ordered_on"])
    return out


def _shown(ln: dict, bom: _Bom, in_stock: Optional[dict], bought: dict) -> dict:
    """One position on a card."""
    pid = ln["part_id"]
    return {"part_id": pid, "name": ln["name"], "category": _label(ln["category"]), "per_motor": ln["qty_per_motor"], "per_order": bool(ln.get("per_order")),
            "spares": ln["spares"], "qty": ln["qty"], "edited": ln["qty_edited"], "drawing": any(ln["files"].values()),
            "service": categories.is_service(ln["category"]), "stock": (in_stock or {}).get(pid, 0), "received": bom.received.get(pid, 0), **bought.get(pid, {})}


# ── the operations ───────────────────────────────────────────────────────────

def _draft(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    if production is None:
        _choose_production(request, user, access.can_order_and_price, given)
    if not access.can_order_and_price(user, production):
        raise Refused("no_right")
    die, config = production["die"], production["config"]
    motors, qty, spares = _number(given, "motors", 1), _number(given, "qty", 1), _number(given, "spares", 0) or 0
    bom = _Bom(die, config)
    list_name, picked, left = _pick(bom, given)
    items = []
    for pid in picked:
        line = {"part_id": pid, "name": bom.name(pid)}
        if bom.assembly(pid):
            left.append({**line, "reason": "assembly"})
        elif pid in bom.held[list_name]:
            held = bom.held[list_name][pid]
            left.append({**line, "reason": "in_order", "number": held.get("number"), "order_id": held.get("id"), "status": held.get("status")})
        elif not bom.per(list_name, pid) and not qty:
            left.append({**line, "reason": "no_quantity"})
        elif bom.board(pid) not in ("", "board"):
            left.append({**line, "reason": bom.board(pid)})
        else:
            items.append({"part_id": pid, "spares": spares, **({"qty": qty} if qty else {})})
    if not items:
        raise Refused("nothing_left", left_out=left)
    if qty and len(items) > 1:
        raise Refused("one_quantity", value=str(qty))
    if len(items) > O.MAX_LINES:
        raise Refused("too_many", value=str(O.MAX_LINES))
    n = 1 if list_name else motors or O.default_motors(int(production.get("order_quantity") or 0), False)
    from motor_ai_sim.production import routes as R
    questions: list = []                                                  # the circuit boards: the person answers them on the card
    try:
        lines = O.build_lines(die, config, list_name, R._bom_file(list_name), items, n, asked_boards=questions)
    except O.OrderError as exc:
        raise Refused("not_possible", message=str(exc))
    supplier, why = _supplier(user, production, given, [ln["part_id"] for ln in lines])
    in_stock, bought, asked = _in_stock(request), _bought(die, config), [q["part_id"] for q in questions]
    card = assistant_store.add(die, config, op="order_draft.create", by=str(user.get("email") or ""), sid=sid, digest=O.lines_digest(lines, asked),
                               body={"items": items, "motors": n, "supplier_id": supplier["id"] or O.NO_SUPPLIER, "list": list_name, **({"asked": asked} if asked else {})})
    return {"kind": "draft", "id": card["id"], **_at(production), "title": _title(production), "list": list_name, "motors": n,
            "motors_from": "person" if motors and not list_name else "production", "supplier": {**supplier, "why": why, **({"asked": given["supplier"][:80]} if why == "unknown" and given.get("supplier") else {})},
            "lines": [{**_shown(ln, bom, in_stock, bought), **({"drawing": True} if ln["part_id"] in asked else {})} for ln in lines], "boards": questions, "left_out": left, "stock_read": in_stock is not None, "expires_at": card["expires_at"]}


ACTIONS = ("place", "send", "pay", "revert", "cancel", "delete", "edit", "view")


def _digits(number: str) -> str:
    return re.sub(r"[^a-z0-9]", "", number.lower())


def _numbered(o: dict, number: str) -> bool:
    """The order this number means: as written, or only its last digits."""
    asked, tail = _digits(number), re.search(r"(\d+)$", str(o.get("number") or ""))
    return _digits(str(o.get("number") or "")) == asked or (asked.isdigit() and tail is not None and int(tail.group(1)) == int(asked))


def _opened(production: dict, o: Optional[dict], action: str) -> dict:
    return {"kind": "open", **_at(production), "title": _title(production), "action": action,
            "order": {"id": o["id"], "number": o.get("number"), "status": o.get("status")} if o else None}


def _open(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """The page of an order; the step itself is the person's press there."""
    action = given.get("action", "").strip().lower()
    action = action if action in ACTIONS else "view"
    number = given.get("number", "")
    if production is not None and not access.can_read_orders(user, production):
        raise Refused("no_right")
    if production is None and not _digits(number):
        _choose_production(request, user, access.can_read_orders, given)
    where = [production] if production is not None else _productions(request, user, access.can_read_orders)
    if not where:
        raise Refused("no_production")
    if not _digits(number):
        return _opened(production, None, action)
    cards = [_opened(p, o, action) for p in where for o in O.list_orders(p["die"], p["config"]) if _numbered(o, number)]
    if not cards:
        raise Refused("order_not_found", value=number[:40])
    return cards[0] if len(cards) == 1 else {"kind": "orders", "action": action, "orders": cards[:MAX_CHOICES]}


def _answers() -> dict:
    from motor_ai_sim.production import assistant_boards, assistant_edit, assistant_fields, assistant_life, assistant_purchase, assistant_reads, assistant_receipts
    return {"order_draft.create": _draft, "order_draft.edit": assistant_edit.edit, "orders.open": _open, "bom.not_ordered": assistant_reads.not_ordered,
            "bom.gaps": assistant_reads.gaps, "bom.awaited": assistant_reads.awaited, "bom.missing": assistant_reads.missing, "board.record": assistant_boards.record, "board.check": assistant_boards.check, "order.shop_number": assistant_boards.shop_number,
            "order.receive": assistant_receipts.receive, "schedule.fill": assistant_fields.schedule, "checklist.set": assistant_fields.checklist_set,
            "part.fill": assistant_fields.part_fill, "part.purchase": assistant_fields.purchase, "production.motors": assistant_fields.motors,
            "document.fill": assistant_fields.document_fill, "document.archive": assistant_fields.document_archive, **assistant_purchase.ANSWERS, **assistant_life.ANSWERS}
