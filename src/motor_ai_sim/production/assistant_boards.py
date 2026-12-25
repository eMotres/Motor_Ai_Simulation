"""The assistant and circuit boards: record the file set of a revision, check the recorded one, note the shop's order number (owner 2026-12-25).

Rules as in ``assistant_orders``: the server proposes the set from the current files (as the page's form does), the card shows every file with its role and what looks
wrong, the person's press writes it through ``board_sets.record`` / ``order_flow.set_shop_order``, the functions of the page.  The model sees no file name.
A file is never uploaded, replaced or archived here, and the assembly variants of a board are given on its page."""
from __future__ import annotations

import datetime
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional

from motor_ai_sim import assistant_ops as ops
from motor_ai_sim.production import access, assistant_orders as AO, assistant_store, board_sets as B, categories, models, order as O, order_flow as F, store
from motor_ai_sim.production.assistant_orders import BY_ID, Choose, Refused

#: what a person calls a file of a board, beside its name
ROLE_WORDS = {"gerber": ("gerber", "光绘"), "drill": ("drill", "钻孔"), "bom": ("bom", "bill of materials", "物料清单"), "cpl": ("cpl", "placement", "pick and place", "贴片坐标"),
              "3d": ("3d", "step", "3d model", "三维模型"), "schematic": ("schematic", "原理图"), "notes": ("notes", "说明")}
#: words that say "a circuit board" and not which one
ANY_BOARD = {"board", "pcb", "circuit", "printed", "the", "плата", "платы", "плату", "плате", "печатная", "печатную", "печатной", "电路板", "线路板", "板"}
NO = {"no", "false", "0", "bare", "without"}


def may_edit(user: dict, production: dict) -> bool:
    """The right of the board's page: an editor of the production."""
    return access.can_edit(str(user.get("email") or ""), production, access.is_admin(user))


# ── which board ──────────────────────────────────────────────────────────────

def _boards(die: str, config: str) -> dict[str, dict]:
    """The circuit boards of the production: by category, or with a set already recorded."""
    known = {s.get("part_id") for s in (store.load_file(die, config, B.SETS_FILE) or {}).get("sets") or [] if isinstance(s, dict)}
    return {str(p.get("id")): p for p in B._load(die, config)[0]
            if str(p.get("kind") or "") != "assembly" and (p.get("id") in known or categories.describe(p)["effective"] == categories.BOARD)}


def _board(request: Any, user: dict, production: Optional[dict], given: dict) -> tuple[dict, dict]:
    """``(production, part)``: the board the person named, else the only one, else the person chooses."""
    if production is None:
        AO._choose_production(request, user, may_edit, given)
    if not may_edit(user, production):
        raise Refused("no_edit_right")
    found, asked = _boards(production["die"], production["config"]), given.get("board", "")
    if not found:
        raise Refused("no_board")
    names = {pid: O._bilingual(p.get("name")) for pid, p in found.items()}
    said = {w for w in AO._words(asked)} - ANY_BOARD if not asked.startswith(BY_ID) else {asked}
    hits = AO._meant(asked, {pid: (*n.values(), pid) for pid, n in names.items()}) if said else list(found)
    if len(hits) != 1:
        raise Choose("not_found_board" if said and not hits else "board", [{"label": names[p], "input": {**given, "board": BY_ID + p}} for p in hits or found], word=AO._said(asked) if said and not hits else "")
    return production, found[hits[0]]


def _named(part: dict) -> dict:
    return {"id": str(part["id"]), "name": O._bilingual(part.get("name"))}


# ── the set as it is proposed ────────────────────────────────────────────────

def _fresh(c: dict, now: Optional[dict]) -> bool:
    """A file of the board itself that came after the current set (the first set: any whose name says what it is)."""
    return bool(c["own"] and c["role"] and (now is None or c["uploaded_at"] > str(now.get("created_at") or "")))


def _files_meant(given: dict, key: str, files: dict[str, dict], first: set, unknown: list) -> set:
    """The files the words of one input mean: among ``first``, else among all of them."""
    out: set = set()
    for asked in AO._split(given.get(key)):
        names = {fid: (c["name"], Path(c["name"]).stem, *ROLE_WORDS.get(c["role"] or "", ())) for fid, c in files.items()}
        hits = AO._meant(asked, {f: n for f, n in names.items() if f in first}) or AO._meant(asked, names)
        if not hits:
            unknown.append({"name": AO._said(asked) or "?", "reason": "no_file"})
        out |= set(hits)
    return out


def _with(given: dict, key: str, picked: dict[str, set], fid: str) -> Optional[dict]:
    """The same operation with one file more in ``key`` (and out of the opposite one); None when it does not fit into an input."""
    now = {k: set(v) for k, v in picked.items()}
    now[key].add(fid)
    if key in ("add", "leave"):
        now["leave" if key == "add" else "add"].discard(fid)
    out = {**{k: v for k, v in given.items() if k not in now}, **{k: ";".join(BY_ID + f for f in sorted(v)) for k, v in now.items() if v}}
    return out if all(len(v) <= ops.MAX_VALUE for v in out.values()) else None


def record(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production, part = _board(request, user, production, given)
    die, config, pid = production["die"], production["config"], str(part["id"])
    given = {**given, "board": BY_ID + pid}
    now = B.current(die, config, pid)
    was = {f["file_id"]: f for f in (now or {}).get("files") or []}
    files = {c["file_id"]: {**c, "role": (was.get(c["file_id"]) or {}).get("role") or c["role"]} for c in B.candidates(die, config, pid)}
    use = {fid for fid, c in files.items() if fid in was or _fresh(c, now)}
    out: list[dict] = [{"name": f["name"], "role": f["role"], "reason": "replaced"} for fid, f in was.items() if fid not in files]

    picked = {"add": _files_meant(given, "add", files, set(files) - use, out)}
    for fid in [f for f in picked["add"] if not files[f]["role"]]:        # what it is, is said on the page
        picked["add"].discard(fid)
    use |= picked["add"]
    picked["leave"] = _files_meant(given, "leave", files, use, out)
    use -= picked["leave"]

    gerbers = sorted((files[f] for f in use if files[f]["role"] == "gerber" and files[f]["revision"]), key=lambda c: c["uploaded_at"])
    revision = re.sub(r"^(rev(ision)?[\s_.-]*|v(?=\d))", "", given.get("revision", "").strip(), flags=re.I) or (gerbers[-1]["revision"] if gerbers else (now or {}).get("revision") or "")
    plain = B._plain_revision(revision)
    same_revision = now is not None and B._plain_revision(now["revision"]) == plain
    revision = now["revision"] if same_revision else revision
    for role in B.ROLES[:-1]:                                             # a file of this revision stands: the one of another revision is not taken beside it
        mine = [f for f in use if files[f]["role"] == role]
        if any(files[f]["revision"] == plain for f in mine):
            use -= {f for f in mine if files[f]["revision"] not in (None, plain) and f not in picked["add"] and not (same_revision and f in was)}

    everyone = given.get("unchanged", "").strip().lower() in AO.YES
    other = {f for f in use if files[f]["revision"] not in (None, plain)}
    picked["unchanged"] = other if everyone else other & _files_meant(given, "unchanged", files, use, out)
    unchanged = picked["unchanged"] | {f for f in other if same_revision and (was.get(f) or {}).get("unchanged")}
    out += [{"file_id": f, "name": c["name"], "role": c["role"], "add": _with(given, "add", picked, f) if c["role"] else None,
             "reason": "no_role" if not c["role"] else "other_part" if not c["own"] else "other_revision" if c["revision"] not in (None, plain) else "left"}
            for f, c in files.items() if f not in use and (c["own"] or f in was or c["revision"] == plain)]

    said = given.get("assembly", "").strip().lower()
    tables = [files[f]["name"] for f in use if files[f]["role"] in ("bom", "cpl")]
    assembly = True if said in AO.YES else False if said in NO else bool(now["assembly"]) if now else bool(tables)
    params = {k: v for k, v in ((now or {}).get("params") or {}).items() if assembly or k != "sides"}
    several = any(sum(1 for f in use if files[f]["role"] == role) > 1 for role in ("bom", "cpl"))
    variants = bool(now and B.variants_of(now))
    blocked = ("no_gerber" if not any(files[f]["role"] == "gerber" for f in use) else "no_revision" if not plain
               else "variants" if (variants and set(was) != use) or (assembly and several and not variants) else "")
    card = {"kind": "board_set", "id": "", **AO._at(production), "title": AO._title(production), "part": _named(part), "revision_was": now["revision"] if now else "",
            "files_out": sorted(out, key=lambda f: f["name"].casefold()), "blocked": blocked, "set": None,
            "leave": {f: _with(given, "leave", picked, f) for f in use}, "unchanged": {f: _with(given, "unchanged", picked, f) for f in other - unchanged},
            "assembly": {**given, "assembly": "no" if assembly else "yes"}}
    if not use:
        return card
    body = {"revision": revision or "?", "assembly": assembly, "params": params,
            "files": [{"file_id": f, "role": files[f]["role"], "variants": (was.get(f) or {}).get("variants") or [], "unchanged": f in unchanged} for f in sorted(use)]}
    try:
        new = B.build(die, config, pid, str(user.get("email") or ""), body)
    except O.OrderError as exc:
        raise Refused("not_possible", message=str(exc))
    if now is not None and not blocked and B.same(now, new):
        card["blocked"] = blocked = "same"
    card["set"] = {**B.view(new, set()), "id": "", "revision": revision}
    if blocked:
        return card
    kept = assistant_store.add(die, config, op="board.record", by=str(user.get("email") or ""), sid=sid, digest=B.digest(new),
                               body={"part_id": pid, "was": now["id"] if now else "", "set": body})
    return {**card, "id": kept["id"], "expires_at": kept["expires_at"]}


def recorded(die: str, config: str, card: dict) -> Optional[dict]:
    """The set this card made already (or found made, by its page); None when it did not."""
    return next((s for s in B.sets_of(die, config, card["body"]["part_id"]) if s.get("card") == card["id"] or (card["state"] == "done" and s["id"] == card["order_id"])), None)


# ── is the recorded set still right ──────────────────────────────────────────

def check(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """The current set with its warnings, and the files that came after it.  Nothing is written."""
    production, part = _board(request, user, production, given)
    die, config, pid = production["die"], production["config"], str(part["id"])
    now, stale = B.current(die, config, pid), models.stale_file_ids(B._load(die, config)[1])
    have = {f["file_id"] for f in (now or {}).get("files") or []}
    newer = [{"name": c["name"], "role": c["role"], "revision": c["revision"]} for c in B.candidates(die, config, pid) if c["file_id"] not in have and _fresh(c, now)]
    return {"kind": "board_check", **AO._at(production), "title": AO._title(production), "part": _named(part), "set": B.view(now, stale) if now else None, "newer": newer,
            "offer": {"name": "board.record", "input": {"board": BY_ID + pid}} if newer or have & stale else None}


# ── the order number of the shop ─────────────────────────────────────────────

def _order(request: Any, user: dict, production: Optional[dict], given: dict) -> tuple[dict, dict, dict]:
    """``(production, order, given)``: the order the person numbered, else the one that waits for a number of the shop, else the person chooses."""
    if production is not None and not access.can_order_and_price(user, production):
        raise Refused("no_right")
    where = [production] if production is not None else AO._productions(request, user, access.can_order_and_price)
    if not where:
        raise Refused("no_production")
    every, number = [(p, o) for p in where for o in O.list_orders(p["die"], p["config"])], given.get("number", "")
    found = [(p, o) for p, o in every if AO._numbered(o, number)] if AO._digits(number) else []
    if number and not found:
        if given.get("shop"):
            raise Refused("order_not_found", value=number[:40])
        given = {**{k: v for k, v in given.items() if k != "number"}, "shop": number}      # one number was said and it is none of ours: it is the shop's
    if not given.get("shop"):
        raise Refused("no_shop_number")
    if not found:
        waiting = [(p, o) for p, o in every if not o.get("shop_order") and o.get("status") != "cancelled"]
        found = [(p, o) for p, o in waiting if o.get("status") != "draft"] or waiting
    if not found:
        raise Refused("no_order")
    if len(found) > 1:
        from motor_ai_sim.production.assistant_edit import _draft_label
        raise Choose("order", [{**AO._at(p), "label": _draft_label(o), "count": len(o["lines"]), "input": {**given, "number": o["number"]}} for p, o in reversed(found)])
    return (*found[0], given)


def shop_number(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production, order, given = _order(request, user, production, given)
    number, day = " ".join(given["shop"].split()), given.get("on", "").strip()
    if order["status"] == "cancelled":
        raise Refused("order_cancelled", value=str(order["number"]))
    if len(number) > F.MAX_SHOP_NUMBER:
        raise Refused("shop_number_long", value=str(F.MAX_SHOP_NUMBER))
    try:
        day = datetime.date.fromisoformat(day).isoformat() if day else ""
    except ValueError:
        raise Refused("bad_date", value=day[:40])
    was = F.shop_note(order)
    new = {"number": number, "on": day or (was["on"] if was and was["number"] == number else F._today())}
    if new == was:
        raise Refused("shop_number_same", value=number, words=[str(order["number"])])
    die, config = production["die"], production["config"]
    card = assistant_store.add(die, config, op="order.shop_number", by=str(user.get("email") or ""), sid=sid, digest=hashlib.sha256(json.dumps([order["id"], was, new]).encode()).hexdigest(),
                               body={"order_id": order["id"], "was": was, "shop": new})
    return {"kind": "shop_number", "id": card["id"], **AO._at(production), "title": AO._title(production), "order": {k: order.get(k) for k in ("id", "number", "status")},
            "supplier": (order.get("supplier") or {}).get("name") or "", "shop": new, "was": was, "expires_at": card["expires_at"]}


def numbered(die: str, config: str, card: dict) -> Optional[dict]:
    """The order whose number this card wrote already; None when it did not."""
    return O.get_order(die, config, card["body"]["order_id"]) if card["state"] == "done" else None
