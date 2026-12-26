"""The valid files of a placed order and their history (owner 2026-12-26): a line shows only the files that are valid now; when a revision is published, the file
it replaces leaves the line and goes into the history of the order.  Nothing is deleted and a draft revision changes nothing.

SETS.  The files of an order at one time are a numbered set.  Set 1 is what was ordered; every change makes the next one.  ``order["file_sets"]`` keeps the sets
that are over, each with its lines and files as they were, so the package of any set is built again byte for byte (``as_set``).  A link names its set: it never
starts to give the files of a later one.  A link in a mail is a copy of the ZIP that was sent
(``order_send.create_link``) and never changes either; once the order has other files it says so first (``newer_than_link``).

WHEN.  ``on_revision`` runs with the publish of a revision, for the lines that hold a file this revision replaces.  An order placed before this existed, or one a
publish could not reach, is brought up to date one at a time by a person (``renew``).  Never changed: a draft (it takes the current files anyway), a cancelled
order, a line received in full (the parts were made from those files), and a circuit board (its files are one recorded set, chosen by a person).

ISSUED and CONFIRMED are two things and neither follows from the publish itself:

* issued: the file went out in a mail of this order, its revision was announced to the people of this supplier, or one of them opened the file - or a person
  wrote down that it was handed over in another way;
* confirmed: somebody of this supplier acknowledged the revision that brought the file, or agreed to the file - or a person wrote down the confirmation."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from motor_ai_sim.production import categories, models, order as O, store

STATES = ("issued", "confirmed")
OPEN = ("ordered", "paid")
MAX_MARKS = 500


def _docs(die: str, config: str) -> List[dict]:
    return [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]


def _replacements(docs: List[dict]) -> Dict[str, dict]:
    """``{file_id: {"file_id", "name", "revision"}}`` of every file a PUBLISHED revision replaced (only the publish writes ``superseded_by``)."""
    out = {}
    for d in docs:
        by = d.get("superseded_by")
        if d.get("file_id") and d.get("status") == "superseded" and isinstance(by, dict) and by.get("file_id") and by.get("revision"):
            out[str(d["file_id"])] = {"file_id": str(by["file_id"]), "name": str(by.get("name") or ""), "revision": str(by["revision"])}
    return out


def _successor(die: str, config: str, file_id: str, repl: Dict[str, dict], hidden: set) -> Optional[dict]:
    """The valid file that took the place of ``file_id``; ``{"file_id": None, "revision"}`` when the last one of the chain may not go out (internal, archived or
    gone); None when nothing replaced it."""
    seen, cur = {file_id}, repl.get(file_id)
    if cur is None:
        return None
    while cur["file_id"] in repl and cur["file_id"] not in seen:
        seen.add(cur["file_id"])
        cur = repl[cur["file_id"]]
    fid = cur["file_id"]
    path = None if fid in seen or fid in hidden or not store.valid_file_id(fid) else store.read_uploaded_file(die, config, fid)
    if path is None:
        return {"file_id": None, "revision": cur["revision"]}
    return {"file_id": fid, "name": cur["name"] or fid, "sha256": O._sha(path), "revision": cur["revision"]}


def _fixed(line: dict, received: float) -> bool:
    """A line whose files stay what they are: received in full, or a circuit board."""
    return received >= float(line.get("qty") or 0) or bool(line.get("board")) or line.get("category") == categories.BOARD


def changes(die: str, config: str, order: dict, only: Optional[set] = None) -> List[dict]:
    """What is no longer valid on the lines of a placed order: ``[{"part_id", "kind", "old", "new" | None, "revision"}]``.  ``only``: these files alone."""
    if order.get("status") not in OPEN:
        return []
    from motor_ai_sim.production import order_flow as F
    docs = _docs(die, config)
    repl = _replacements(docs)
    hidden = models.stale_file_ids(docs) | {str(d.get("file_id")) for d in docs if d.get("file_id") and d.get("internal")}
    got = F.received_here(die, config, order)
    out = []
    for ln in order.get("lines") or []:
        if _fixed(ln, got.get(ln["part_id"], 0.0)):
            continue
        for kind, files in (ln.get("files") or {}).items():
            for f in files:
                if only is not None and f["file_id"] not in only:
                    continue
                new = _successor(die, config, f["file_id"], repl, hidden)
                if new:
                    revision = new.pop("revision")
                    out.append({"part_id": ln["part_id"], "kind": kind, "old": dict(f), "new": new if new["file_id"] else None, "revision": revision})
    return out


def valid_files(die: str, config: str, order: dict, part_id: str) -> List[dict]:
    """The drawing and the model of one placed line as they are valid now, also while the order was not brought up to date yet: ``[{"file_id", "name", "kind"}]``."""
    now = {c["old"]["file_id"]: c["new"] for c in changes(die, config, order)}
    out = []
    for ln in order.get("lines") or []:
        for kind in ("pdf", "step") if ln.get("part_id") == part_id else ():
            f = next(iter((ln.get("files") or {}).get(kind) or []), None)
            f = now.get(f["file_id"], f) if f else None
            if f:
                out.append({"file_id": f["file_id"], "name": f["name"], "kind": kind})
    return out


def _apply(lines: List[dict], found: List[dict], parts: Dict[str, dict]) -> List[dict]:
    out = []
    for ln in lines:
        mine = {c["old"]["file_id"]: c for c in found if c["part_id"] == ln["part_id"]}
        if not mine:
            out.append(ln)
            continue
        files: Dict[str, list] = {}
        for kind, rows in (ln.get("files") or {}).items():
            files[kind] = []
            for f in rows:
                new = mine[f["file_id"]]["new"] if f["file_id"] in mine else f
                if new and new["file_id"] not in {x["file_id"] for x in files[kind]}:          # two old files replaced by one
                    files[kind].append(dict(new))
        part = parts.get(ln["part_id"])
        out.append({**ln, "files": files, **({"revision": str(part.get("revision") or "")} if part else {})})
    return out


@O.one_at_a_time
def _switch(die: str, config: str, order_id: str, who: str, revision: Optional[str], only: Optional[set]) -> List[dict]:
    from motor_ai_sim.production import order_nesting
    order = O.get_order(die, config, order_id)
    found = changes(die, config, order, only) if order else []
    if not found:
        return []
    parts = {str(p.get("id")): p for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)}
    over = {"at": models._now(), "by": who, "revision": revision, "changes": found, "nesting": order_nesting.status(die, config, order_id),
            "lines": [{k: ln.get(k) for k in ("part_id", "position", "name", "revision", "files")} for ln in order["lines"]]}

    def put(d):
        for o in d.get("orders", []):
            if isinstance(o, dict) and o.get("id") == order_id:
                o["lines"] = _apply(o.get("lines") or [], found, parts)
                o.setdefault("file_sets", []).append(over)
    store.mutate_file(die, config, O.ORDERS_FILE, put)
    return found


def _after(die: str, config: str, order_id: str, found: List[dict]) -> None:
    """Another DXF: the laser layout is made again, so that the old sheet never goes out with the new files."""
    from motor_ai_sim.production import order_nesting
    if any(c["kind"] == "dxf" for c in found) and order_nesting.status(die, config, order_id):
        order_nesting.schedule(die, config, order_id)


def renew(die: str, config: str, order_id: str, who: str) -> List[dict]:
    """Bring ONE placed order to the valid files; returns what changed."""
    found = _switch(die, config, order_id, who, None, None)
    _after(die, config, order_id, found)
    return found


def on_revision(die: str, config: str, revision: dict, who: str) -> Dict[str, List[dict]]:
    """A revision was published: every placed order that holds a file it replaces takes the new one.  Returns ``{order_id: changes}``."""
    old = {str(r["file_id"]) for r in (revision.get("files") or {}).get("superseded") or [] if isinstance(r, dict) and r.get("file_id")}
    out: Dict[str, List[dict]] = {}
    if not old or not (store.load_file(die, config, O.ORDERS_FILE) or {}).get("orders"):
        return out
    for o in O.list_orders(die, config):
        if o.get("status") in OPEN and any(f["file_id"] in old for ln in o["lines"] for rows in (ln.get("files") or {}).values() for f in rows):
            found = _switch(die, config, o["id"], who, str(revision.get("number")), old)
            if found:
                out[o["id"]] = found
                try:
                    _after(die, config, o["id"], found)
                except Exception as exc:                                   # noqa: BLE001 - the files are right; the layout is made again on its button
                    logging.getLogger(__name__).warning("order %s: laser layout after revision %s: %s", o["id"], revision.get("number"), exc)
    return out


# ── the sets ─────────────────────────────────────────────────────────────────

def current_set(order: dict) -> int:
    return len(order.get("file_sets") or []) + 1


def as_set(order: dict, number: Any) -> dict:
    """The order with the files of one of its sets, for the package; ``OrderError`` 404 for a set it never had.  No number, or the current one: the order itself."""
    if number in (None, ""):
        return order
    now = current_set(order)
    try:
        n = int(str(number))
    except ValueError:
        n = 0
    if not 1 <= n <= now:
        raise O.OrderError("no_file_set", "This order has no such file set.", status=404)
    if n == now:
        return order
    past = order["file_sets"][n - 1]
    return {**order, "lines": past["lines"], "nesting_record": past.get("nesting")}


def newer_than_link(die: str, config: str, meta: dict) -> Optional[dict]:
    """``{"revision", "date"}`` of the published revision that is valid for the order of a mailed link instead of the ZIP behind it; None while that ZIP is right."""
    order = O.get_order(die, config, str(meta.get("order_id") or ""))
    if order is None:
        return None
    past, made = order.get("file_sets") or [], str(meta.get("created_at") or "")
    later = past[meta["file_set"] - 1:] if isinstance(meta.get("file_set"), int) else [s for s in past if str(s.get("at") or "") > made]
    if later:
        numbers = [later[-1].get("revision") or ""] if later[-1].get("revision") else [c["revision"] for c in later[-1]["changes"]]
    elif order["status"] == "draft" or (meta["draft"] if "draft" in meta else made < str(order.get("placed_at") or "")):            # mailed as a draft: a draft takes new files without making a set
        sent = next((s.get("package_files") or [] for s in order.get("sends") or [] if s.get("sha256") == meta.get("sha256")), [])
        have, names = {(f.get("name"), f.get("sha256")) for f in sent}, {f.get("name") for f in sent}
        docs, numbers = _docs(die, config), []
        repl = _replacements(docs)
        for d in docs:
            if str(d.get("file_id")) in repl and d.get("name") in names:
                path = store.read_uploaded_file(die, config, str(d["file_id"]))
                if path is not None and (d.get("name"), O._sha(path)) in have:
                    numbers.append(repl[str(d["file_id"])]["revision"])
    else:
        return None
    if not numbers:
        return None
    number = max(numbers, key=lambda n: [int(x) if x.isdigit() else 0 for x in n.split(".")])
    rev = next((r for r in (store.load_file(die, config, "revisions.json") or {}).get("revisions", []) if isinstance(r, dict) and str(r.get("number")) == number), {})
    return {"revision": number, "date": str(rev.get("date") or (later[-1].get("at") if later else ""))[:10]}


# ── issued / confirmed ───────────────────────────────────────────────────────

def _brought_by(die: str, config: str) -> Dict[str, dict]:
    """``{file_id: revision}``: the published revision that brought a file."""
    revs = {str(r.get("number")): r for r in (store.load_file(die, config, "revisions.json") or {}).get("revisions", []) if isinstance(r, dict)}
    return {fid: revs[n] for fid, n in store.released_files(die, config).items() if n in revs}


def _first(rows: List[dict]) -> Optional[dict]:
    return min(rows, key=lambda r: str(r.get("at") or "~")) if rows else None


def _marks(order: dict, file_id: str) -> Dict[str, Optional[dict]]:
    """The last thing a person wrote down about a file, per state; None when it was taken back."""
    out: Dict[str, Optional[dict]] = {}
    for m in order.get("file_marks") or []:
        if isinstance(m, dict) and m.get("file_id") == file_id:
            out[m["state"]] = None if m.get("off") else {"at": m.get("on"), "how": "noted", "by": m.get("by"), "note": m.get("note") or ""}
    return out


def _states(file: dict, order: dict, people: List[str], rev: Optional[dict], views: Dict[tuple, str], answers: Dict[str, Dict[str, dict]]) -> Dict[str, Any]:
    from motor_ai_sim.production import order_send
    noted = _marks(order, file["file_id"])
    issued = [{"at": s.get("at"), "how": "mail", "by": s.get("to")} for s in order_send.previous_sends(order)
              if any(p.get("sha256") == file["sha256"] for p in s.get("package_files") or [] if isinstance(p, dict))]
    issued += [{"at": views[(p, file["file_id"])], "how": "opened", "by": p} for p in people if (p, file["file_id"]) in views]
    alert = (rev or {}).get("alert") if isinstance((rev or {}).get("alert"), dict) else {}
    told = {str(r.get("email") or "").lower() for r in alert.get("recipients") or [] if isinstance(r, dict)}
    issued += [{"at": alert.get("sent_at"), "how": "announced", "by": p} for p in people if p in told]
    issued += [noted["issued"]] if noted.get("issued") else []
    said = answers.get(file["file_id"], {})
    yes = [{"at": a.get("time"), "how": "acknowledged", "by": str(a.get("email")).lower()} for a in (rev or {}).get("acknowledgements") or []
           if isinstance(a, dict) and str(a.get("email") or "").lower() in people]
    yes += [{"at": a["at"], "how": "agreed", "by": p} for p, a in said.items() if p in people and a["state"] == "agreed"]
    yes += [noted["confirmed"]] if noted.get("confirmed") else []
    no = [{"at": a["at"], "how": "disagreed", "by": p, "note": a.get("reason") or ""} for p, a in said.items() if p in people and a["state"] == "disagreed"]
    return {"issued": _first(issued), "confirmed": None if no else _first(yes), "refused": _first(no)}


def _answers(die: str, config: str, docs: List[dict]) -> Dict[str, Dict[str, dict]]:
    """``{file_id: {email: last answer}}`` of the confirmations of files (item id ``<revision>:f:<doc_id>:<version>``)."""
    from motor_ai_sim.production import confirmations
    file_of = {str(d.get("id")): str(d.get("file_id")) for d in docs if d.get("id") and d.get("file_id")}
    out: Dict[str, Dict[str, dict]] = {}
    for r in confirmations.history(die, config):
        bits = str(r.get("item") or "").split(":")
        if r.get("state") in confirmations.ANSWERS and len(bits) > 2 and bits[1] == "f" and bits[2] in file_of:
            out.setdefault(file_of[bits[2]], {})[str(r.get("email") or "").lower()] = {"state": r["state"], "at": r.get("at"), "reason": r.get("reason")}
    return out


def view(die: str, config: str, order: dict, production: dict) -> Dict[str, Any]:
    """``{"set", "sets": [{"no", "from", "until", "revision"}], "active": [file], "history": [file], "behind": [change]}``; a file = ``{part_id, position, name, kind,
    file_id, file, set_from, set_until, revision, replaced_by, issued, confirmed, refused}``."""
    from motor_ai_sim.production import confirmations, order_place
    people = order_place.readers(production, str((order.get("supplier") or {}).get("id") or ""))
    docs, brought = _docs(die, config), _brought_by(die, config)
    views = confirmations._views(die, config) if people else {}
    answers = _answers(die, config, docs) if people else {}
    past = [s for s in order.get("file_sets") or [] if isinstance(s, dict)]
    sets, start = [], order.get("placed_at")
    for i, s in enumerate(past):
        sets.append({"no": i + 1, "from": start, "until": s.get("at"), "revision": s.get("revision")})
        start = s.get("at")
    sets.append({"no": len(past) + 1, "from": start, "until": None, "revision": None})

    def row(ln: dict, kind: str, f: dict) -> dict:
        rev = brought.get(f["file_id"])
        return {"part_id": ln["part_id"], "position": ln.get("position"), "name": ln.get("name"), "kind": kind, "file_id": f["file_id"], "file": f["name"],
                "revision": str(rev["number"]) if rev else None, **_states(f, order, people, rev, views, answers)}
    active = [row(ln, kind, f) for ln in order["lines"] for kind, files in (ln.get("files") or {}).items() for f in files]
    history = []
    for i, s in reversed(list(enumerate(past))):
        lines = {ln["part_id"]: ln for ln in s["lines"]}
        for c in s["changes"]:
            history.append({**row(lines[c["part_id"]], c["kind"], c["old"]), "set": i + 1, "until": s.get("at"), "replaced_by": (c["new"] or {}).get("name"),
                            "replaced_in": c.get("revision")})
    return {"set": len(past) + 1, "sets": sets, "active": active, "history": history,
            "behind": [{"part_id": c["part_id"], "kind": c["kind"], "old": c["old"]["name"], "new": (c["new"] or {}).get("name"), "revision": c["revision"]}
                       for c in changes(die, config, order)]}


@O.one_at_a_time
def mark(die: str, config: str, order_id: str, who: str, body: Any) -> dict:
    """A person writes down that the supplier has a file, or confirmed it, outside the application: ``{"file_id", "state": issued | confirmed, "on"?, "note"?, "off"?}``.
    Every note stays with who and when; ``off`` takes the last one back.  A confirmation needs its note: how the supplier confirmed."""
    order = O.get_order(die, config, order_id)
    if order is None:
        raise O.OrderError("not_found", "Order not found.", status=404)
    if order["status"] not in OPEN:
        raise O.OrderError("not_placed", "Only an order that is placed has issued files.", status=409)
    body = body if isinstance(body, dict) else {}
    fid, state, off = str(body.get("file_id") or ""), body.get("state"), body.get("off") is True
    known = {f["file_id"] for lines in (order["lines"], *(s["lines"] for s in order.get("file_sets") or [])) for ln in lines
             for rows in (ln.get("files") or {}).values() for f in rows}
    if fid not in known or state not in STATES:
        raise O.OrderError("bad_form", "file_id of this order and state = issued | confirmed expected.")
    note = " ".join(str(body.get("note") or "").split())[:300]
    if state == "confirmed" and not off and len(note) < 3:
        raise O.OrderError("note_required", "Say how the manufacturer confirmed this file.")
    now = models._now()
    day = str(body.get("on") or "") or now[:10]
    models.validate_iso_date(day, "on")
    if day > now[:10]:
        raise O.OrderError("bad_date", "The day cannot be in the future.")
    if len(order.get("file_marks") or []) >= MAX_MARKS:
        raise O.OrderError("too_many_marks", "This order has too many notes about its files.", status=409)
    row = {"file_id": fid, "state": state, "on": day, "at": now, "by": who, **({"note": note} if note else {}), **({"off": True} if off else {})}

    def put(d):
        for o in d.get("orders", []):
            if isinstance(o, dict) and o.get("id") == order_id:
                o.setdefault("file_marks", []).append(row)
    store.mutate_file(die, config, O.ORDERS_FILE, put)
    return row
