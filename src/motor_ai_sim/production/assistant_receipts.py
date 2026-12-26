"""The assistant prepares a goods receipt (owner 2026-12-25): which positions of a placed order came, how many and on which day.  Rules as in ``assistant_orders``: the
server finds the order and the parts, the card shows received -> now, the person's press writes it through ``order_flow.take``, the same function as the order's page.
Who may: whoever may press Receive there, that is whoever reads the orders of the production."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional

from motor_ai_sim import assistant_day, assistant_ops as ops
from motor_ai_sim.production import access, assistant_orders as AO, assistant_store, assistant_words, order as O, order_flow as F
from motor_ai_sim.production.assistant_orders import BY_ID, Choose, Refused
from motor_ai_sim.production.assistant_reads import _count, _on_the_way


def _words(given: dict) -> list[tuple[str, Optional[float]]]:
    """``[(the person's word, how many came)]``: ``shaft=10; cover`` - ten shafts, and all the covers that were still to come."""
    out: list[tuple[str, Optional[float]]] = []
    for said in AO._split(given.get("parts")):
        word, _eq, n = said.partition("=")
        out.append((word.strip(), _pieces(n) if _eq else None))
    n = _pieces(given["qty"]) if "qty" in given else None
    if n is None:
        return out
    if len(out) != 1:
        raise Refused("one_quantity", value="%g" % n)
    return [(out[0][0], out[0][1] or n)]


def _pieces(raw: str) -> float:
    raw = raw.strip()
    if not re.fullmatch(r"\d{1,7}(\.\d{1,3})?", raw) or not float(raw):
        raise Refused("bad_number", field="qty", value=raw[:40])
    return float(raw)


def _hits(bom: AO._Bom, order: dict, came: dict, word: str) -> list[str]:
    """The positions still to come that this word means, by their names in the order and in the BOM, else by their category."""
    lines = {ln["part_id"]: ln for ln in order["lines"] if ln["part_id"] in came}
    found = AO._meant(word, {pid: (*(ln.get("name") or {}).values(), *(bom.name(pid).values() if pid in bom.parts else ()), pid) for pid, ln in lines.items()})
    cid = None if len(found) == 1 or word.startswith(BY_ID) else AO._category(word)
    return list(dict.fromkeys([*found, *(pid for pid, ln in lines.items() if cid and ln.get("category") == cid)])) if cid else found


def _which(request: Any, user: dict, production: Optional[dict], given: dict, words: list) -> tuple[dict, AO._Bom, dict, dict]:
    """``(production, its BOM, order, {part_id: (ordered, came)})``: the numbered order, else the one that waits for the named parts, else the person chooses."""
    if production is not None and not access.can_read_orders(user, production):
        raise Refused("no_right")
    where = [production] if production is not None else AO._productions(request, user, access.can_read_orders)
    if not where:
        raise Refused("no_production")
    boms = [(p, AO._Bom(p["die"], p["config"])) for p in where]
    every, number = [(p, b, o) for p, b in boms for o in b.orders], given.get("number", "")
    if AO._digits(number):
        every = [x for x in every if AO._numbered(x[2], number)]
        if not every:
            raise Refused("order_not_found", value=number[:40])
    waiting = [(p, b, o, came) for p, b, o in every for came in [_on_the_way(o, b)] if came]
    if not waiting:
        status = every[0][2]["status"] if AO._digits(number) and len(every) == 1 else ""
        raise Refused({"": "nothing_on_the_way", "draft": "not_placed", "cancelled": "order_cancelled"}.get(status, "all_received"), value=str(every[0][2]["number"]) if status else "")
    if words:
        fits = [[bool(_hits(b, o, came, w)) for w, _n in words] for _p, b, o, came in waiting]
        found = [x for x, f in zip(waiting, fits) if all(f)] or [x for x, f in zip(waiting, fits) if any(f)]
        if not found:
            names = ", ".join(AO._said(w) for w, _n in words)
            tail = "=%g" % words[0][1] if len(words) == 1 and words[0][1] else ""
            raise Choose("not_found_receipt", [{**AO._at(p), "label": _with_number(ln["name"], o), "input": {**_without(given, "qty", "all"), "number": o["number"], "parts": BY_ID + ln["part_id"] + tail}}
                                               for p, _b, o, came in reversed(waiting) for ln in o["lines"] if ln["part_id"] in came], word=names)
        waiting = found
    if len(waiting) > 1:
        raise Choose("order", [{**AO._at(p), "label": _order_label(p if production is None else None, o), "input": {**given, "number": o["number"]}}
                                       for p, _b, o, came in reversed(waiting)])
    return waiting[0]


def _without(given: dict, *keys: str) -> dict:
    return {k: v for k, v in given.items() if k not in keys}


def _with_number(name: dict, order: dict) -> dict:
    return {k: "%s (%s)" % (name.get(k) or name.get("en") or name.get("zh") or "?", order.get("number")) for k in ("en", "zh")}


def _order_label(production: Optional[dict], order: dict) -> dict:
    from motor_ai_sim.production.assistant_edit import _draft_label
    label = _draft_label(order)
    return {k: "%s · %s" % (v, AO._title(production)[k]) for k, v in label.items()} if production else label


def _several(names: dict, given: dict, words: list, i: int, hits: list[str]) -> Exception:
    """Several positions fit one word: the same receipt again, with the position named exactly."""
    def with_(pids: list[str]) -> dict:
        said = [(w, n) for w, n in words[:i]] + [(BY_ID + p, words[i][1]) for p in pids] + words[i + 1:]
        return {**_without(given, "qty"), "parts": ";".join(w + ("=%g" % n if n else "") for w, n in said)}
    options = [{"label": names[p], "input": with_([p])} for p in hits]
    if not words[i][1] and len(with_(hits)["parts"]) <= ops.MAX_VALUE:                      # a number of pieces belongs to one position
        options.append({"all": len(hits), "input": with_(hits)})
    return Choose("part", options, word=AO._said(words[i][0]))


def receive(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    words, day = _words(given), AO._day(given.get("on", "")) or assistant_day.today().isoformat()
    production, bom, order, came = _which(request, user, production, given, words)
    names, picked, left = {ln["part_id"]: ln["name"] for ln in order["lines"]}, {}, []
    for i, (word, n) in enumerate(words):
        hits = _hits(bom, order, came, word)
        if not hits:
            left.append({"word": AO._said(word), "reason": "not_awaited"})
        elif len(hits) > 1 and (n or not AO._category(word)):
            raise _several(names, given, words, i, hits)
        for pid in hits:
            picked[pid] = n
    picked = picked or dict.fromkeys(came)                               # "the goods of PO-... came": everything that was still to come
    for pid, n in picked.items():
        rest = came[pid][0] - came[pid][1]
        if n and n > rest + 1e-9:
            raise Refused("more_than_ordered", names=[names[pid]], value="%g" % rest)
    if order.get("placed_on") and day < str(order["placed_on"]):
        raise Refused("before_order", value=str(order["placed_on"]))
    lines = [{"part_id": pid, "name": names[pid], "qty": _count(came[pid][0]), "came": _count(came[pid][1]), "now": _count(picked[pid] or came[pid][0] - came[pid][1])}
             for pid in names if pid in picked]
    body = {"order_id": order["id"], "lines": [[ln["part_id"], ln["came"], ln["now"]] for ln in lines], "on": day, "note": assistant_words.english("note", " ".join(given.get("note", "").split())[:300])[:300]}
    die, config = production["die"], production["config"]
    card = assistant_store.add(die, config, op="order.receive", by=str(user.get("email") or ""), sid=sid, digest=hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(), body=body)
    return {"kind": "receipt", "id": card["id"], **AO._at(production), "title": AO._title(production), "order": {k: order.get(k) for k in ("id", "number", "status")},
            "supplier": (order.get("supplier") or {}).get("name") or "", "on": day, "note": body["note"], "lines": lines,
            "open": sum(1 for pid, (qty, got) in came.items() if got + float(next((ln["now"] for ln in lines if ln["part_id"] == pid), 0)) + 1e-9 < qty),
            "left_out": left, "expires_at": card["expires_at"]}


@O.one_at_a_time
def write(die: str, config: str, who: str, card_id: str) -> tuple[dict, list[dict]]:
    """``(order, what was written)`` for the person's press.  Under the lock of the orders: a second press finds the card done and writes nothing, and a position that
    received something since the card was shown stops all of it."""
    card = assistant_store.get(die, config, card_id, who)
    if card is None:
        raise O.OrderError("card_not_found", "This card is not known here. Ask the assistant again.", status=404)
    body = card["body"]
    order = F._find(die, config, body["order_id"])
    if card["state"] == "done":
        return order, []
    if card["state"] != "open":
        raise O.OrderError("card_closed", "This card was closed. Ask the assistant again.", status=409)
    here = F.received_here(die, config, order)
    if any(abs(here.get(pid, 0.0) - was) > 1e-3 for pid, was, _now in body["lines"]):
        raise O.OrderError("received_meanwhile", "Goods of this order were received meanwhile. Nothing was written.", status=409)
    order, changes = F.take(die, config, body["order_id"], who, [(pid, now) for pid, _was, now in body["lines"]], body["on"], body["note"])
    assistant_store.close(die, config, card_id, "done", order["id"])
    return order, changes


def received(die: str, config: str, card: dict) -> Optional[dict]:
    """The order whose receipt this card wrote already; None when it did not."""
    return O.get_order(die, config, card["body"]["order_id"]) if card["state"] == "done" else None
