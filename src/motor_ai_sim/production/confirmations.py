"""Explicit confirmation of every production change (owner 2026-12-17: «нужно нам реализовать подтверждение всех изменений в производстве»;
«чтобы точно понимать что все ознакомлены и согласны или нет»).

ITEMS: each entry of a published revision - every new or replaced file (doc_id + version) and every change line - is one item; with the
switch-on option B the CURRENT files at switch-on are a "baseline" set of items.  A file that a later revision supersedes leaves the open
set (its answers stay in the history).  Revisions are immutable once published, so an item id never changes: ``<rev>:f:<doc_id>:<version>``,
``<rev>:c:<index>``, ``base:f:<doc_id>:<version>``.

WHO answers: the factory (oem) members, and the production's engineers / owner when the setting ``engineers`` is on; never a customer or a
project viewer; minus the per-member ``exclude``.  A category-scoped supplier answers only the items of his parts (``scope``); a change line
without a part is production-wide and not his to answer.

STATES per (item, member): pending -> seen -> agreed | disagreed (+ reason).  "Seen" of a FILE comes only from the server's own view /
download record of that file by that person after the item was published (no tap); a change line is seen when he opens it (``seen``).
Answers are appended to ``confirmations.jsonl`` (never rewritten); the current answer is the last one; an "agreed" after a "disagreed"
keeps the disagreement visible (``was``).  An agent never answers (person-only routes).

SETTINGS (production.json ``confirmations``): {enabled, enabled_at, enabled_by, mode "A"|"B", engineers, exclude, baseline}.
Mode A: only revisions published after the switch-on create items; B: the current files at switch-on too (``baseline``)."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from motor_ai_sim import json_store
from motor_ai_sim.production import models, store

FILE = "confirmations.jsonl"
ANSWERS = ("agreed", "disagreed")


class ConfirmError(ValueError):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


def settings(production: dict) -> Dict[str, Any]:
    s = (production or {}).get("confirmations")
    s = s if isinstance(s, dict) else {}
    return {"enabled": bool(s.get("enabled")), "enabled_at": s.get("enabled_at"), "enabled_by": s.get("enabled_by"),
            "after_rev": s.get("after_rev"),
            "mode": "B" if s.get("mode") == "B" else "A", "engineers": bool(s.get("engineers")),
            "exclude": [str(e).lower() for e in s.get("exclude") or [] if e], "baseline": [b for b in s.get("baseline") or [] if isinstance(b, dict)]}


# ── time and revision order (never compared as mixed-format strings) ─────────

def _ts(value: Any) -> Optional[float]:
    """A stored time as seconds; a bare day ("2026-12-17") is its midnight UTC; None when unreadable."""
    import datetime as _dt
    s = str(value or "").strip()
    if not s:
        return None
    try:
        d = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    return d.timestamp()


def _rev_key(number: Any) -> tuple:
    """Revision numbers in order ("1.10" after "1.9")."""
    out = []
    for p in str(number or "").split("."):
        out.append(int(p) if p.isdigit() else -1)
    return tuple(out)


# ── items ───────────────────────────────────────────────────────────────────

def _superseded_docs(revisions: List[dict]) -> set:
    out = set()
    for r in revisions:
        for f in ((r.get("files") or {}).get("superseded") or []) if isinstance(r.get("files"), dict) else []:
            if isinstance(f, dict) and f.get("doc_id"):
                out.add(str(f["doc_id"]))
    return out


def items(die: str, config: str, production: dict) -> List[Dict[str, Any]]:
    """The OPEN items of a production (nothing when the confirmation is not switched on)."""
    st = settings(production)
    if not st["enabled"]:
        return []
    revisions = [r for r in (store.load_file(die, config, "revisions.json") or {}).get("revisions", []) if isinstance(r, dict)]
    gone = _superseded_docs(revisions)
    out: List[Dict[str, Any]] = []
    for b in st["baseline"]:
        if str(b.get("doc_id")) not in gone:
            out.append({"id": "base:f:%s:%s" % (b.get("doc_id"), b.get("version") or ""), "kind": "file", "rev": "baseline",
                        "published_at": st["enabled_at"], "doc_id": b.get("doc_id"), "file_id": b.get("file_id"), "name": b.get("name"),
                        "version": b.get("version"), "part_id": b.get("part_id") or ""})
    after = st["after_rev"]
    for r in revisions:
        if after is not None and _rev_key(r.get("number")) <= _rev_key(after):
            continue                                        # existed at the switch-on: "not requested" (by NUMBER, never by date text);
                                                            # no revision at the switch-on (after_rev None): every revision is new
        rev = str(r.get("number"))
        files = r.get("files") if isinstance(r.get("files"), dict) else {}
        for f in files.get("new") or []:
            if isinstance(f, dict) and f.get("doc_id") and str(f["doc_id"]) not in gone:
                out.append({"id": "%s:f:%s:%s" % (rev, f["doc_id"], f.get("version") or ""), "kind": "file", "rev": rev, "published_at": r.get("date"),
                            "doc_id": f["doc_id"], "file_id": f.get("file_id"), "name": f.get("name"), "version": f.get("version"),
                            "part_id": f.get("part_id") or ""})
        for i, c in enumerate(r.get("changes") or []):
            if isinstance(c, dict):
                out.append({"id": "%s:c:%d" % (rev, i), "kind": "change", "rev": rev, "published_at": r.get("date"),
                            "text": {"en": c.get("en") or "", "zh": c.get("zh") or ""}, "part_id": c.get("part_id") or ""})
    return out


def _member_user(email: str) -> Dict[str, Any]:
    from motor_ai_sim import users
    rec = users.get_user(email) or {}
    return {"email": email, "role": str(rec.get("role") or "user"), "id": email}


def _full_view(user: dict, production: dict) -> bool:
    """The production's NDA / verification gate (access.full_view_denial) without a request: a factory member must have it."""
    from motor_ai_sim import model3d
    from motor_ai_sim.production import access, models as M
    if M.is_member(user["email"], production) != "oem" or access.is_admin(user):
        return True
    identity = {"id": user["email"], "is_admin": False, "role": user["role"]}
    return bool(model3d.can_download(identity, access._user_rec(user["email"])))


def answerers(die: str, config: str, production: dict) -> List[Dict[str, Any]]:
    """Who must answer: his scope, and the per-file rule of the documents route (``routes._file_download_allowed``) for him.  A factory
    member behind the NDA / verification gate answers nothing (he cannot open the production)."""
    from motor_ai_sim.production import revision_alert, scope
    st = settings(production)
    roles = ("oem", "owner", "engineer") if st["engineers"] else ("oem",)
    out = []
    for m in revision_alert.recipients(production):
        if m["role"] in roles and m["email"] not in st["exclude"]:
            user = _member_user(m["email"])
            if not _full_view(user, production):
                continue
            out.append({"email": m["email"], "role": m["role"], "user": user, "scope": scope.for_request(user, production, die, config),
                        "die": die, "config": config, "production": production, "_files": {}})
    return out


def _may_open(who: dict, file_id: str) -> bool:
    """EXACTLY the documents route's rule for this member and file (cached per member)."""
    cache = who.setdefault("_files", {})
    if file_id not in cache:
        from motor_ai_sim.production import routes as R
        if "_blocked" not in who:
            who["_blocked"] = R._blocked_file_ids(who["user"], who["production"], who["die"], who["config"])
        cache[file_id] = bool(file_id) and R._file_download_allowed(file_id, who["die"], who["config"], who["user"], who["production"],
                                                                   blocked_file_ids=who["_blocked"])
    return cache[file_id]


def concerns(item: dict, who: dict) -> bool:
    """An item is his only when he may see it: a file only if the documents route would serve it to him; a change line, for a scoped
    supplier, only on one of his parts (never a production-wide line)."""
    if item["kind"] == "file" and not _may_open(who, str(item.get("file_id") or "")):
        return False
    sc = who.get("scope")
    if sc is None:
        return True
    return bool(item.get("part_id")) and sc.has_part(item["part_id"])


# ── answers and seen ────────────────────────────────────────────────────────

def _path(die: str, config: str):
    return store.path_for(die, config) / FILE


def history(die: str, config: str) -> List[dict]:
    p = _path(die, config)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _views(die: str, config: str) -> Dict[tuple, str]:
    """(email, file_id) -> the first time that person opened / downloaded that file (the production's own audit of reads)."""
    p = store.audit_path(die, config)
    out: Dict[tuple, str] = {}
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            a = json.loads(line)
        except ValueError:
            continue
        if isinstance(a, dict) and a.get("entity") == "document" and a.get("action") in ("view", "download"):
            key = (str(a.get("who") or "").lower(), str(a.get("entity_id") or ""))
            out[key] = str(a.get("time") or "")             # the LAST open counts: an open after a re-publication must count
    return out


def state_of(item: dict, email: str, rows: List[dict], views: Dict[tuple, str]) -> Dict[str, Any]:
    """The current state of one (item, member): pending | seen | agreed | disagreed, with when, the reason, and ``was`` = the last
    disagreement before a later agreement (never hidden)."""
    mine = [r for r in rows if r.get("item") == item["id"] and str(r.get("email") or "").lower() == email]
    answers = [r for r in mine if r.get("state") in ANSWERS]
    seen_at = None
    if item["kind"] == "file":
        t = views.get((email, str(item.get("file_id") or "")))
        if t and (_ts(t) or 0) >= (_ts(item.get("published_at")) or float("inf")):
            seen_at = t                                     # opened AFTER the item was published (parsed times, never text order)
    seen_rows = [r for r in mine if r.get("state") == "seen"]
    if seen_rows and not seen_at:
        seen_at = seen_rows[0].get("at")
    out: Dict[str, Any] = {"state": "seen" if seen_at else "pending", "seen_at": seen_at, "at": seen_at, "reason": None, "was": None}
    if answers:
        last = answers[-1]
        out.update(state=last["state"], at=last.get("at"), reason=last.get("reason"))
        if last["state"] == "agreed":
            prev = next((r for r in reversed(answers[:-1]) if r.get("state") == "disagreed"), None)
            if prev:
                out["was"] = {"state": "disagreed", "reason": prev.get("reason"), "at": prev.get("at")}
    return out


def answer(die: str, config: str, production: dict, email: str, item_id: str, state: str, reason: Any = None,
           doc_id: Optional[str] = None) -> Dict[str, Any]:
    """Record a person's answer: ``seen`` (a change line only), ``agreed``, or ``disagreed`` (reason required).  A file must have been opened
    or downloaded by him first.  Appended under the file's lock; never rewritten."""
    email = str(email or "").strip().lower()
    who = next((w for w in answerers(die, config, production) if w["email"] == email), None)
    item = next((i for i in items(die, config, production) if i["id"] == item_id), None)
    if who is None or item is None or not concerns(item, who):
        raise ConfirmError("not_found", "No such item for you to confirm.", 404)
    if state not in ("seen", *ANSWERS):
        raise ConfirmError("bad_state", "The answer is seen, agreed or disagreed.")
    if state == "seen" and item["kind"] == "file":
        raise ConfirmError("seen_by_opening", "A file counts as seen when you open or download it.", 409)
    text = " ".join(str(reason or "").split())[:1000]
    if state == "disagreed" and not text:
        raise ConfirmError("reason_required", "Say why you disagree.")
    p = _path(die, config)
    p.parent.mkdir(parents=True, exist_ok=True)
    with json_store.lock_for(p):
        cur = state_of(item, email, history(die, config), _views(die, config))
        if state in ANSWERS and item["kind"] == "file" and cur["seen_at"] is None:
            raise ConfirmError("not_seen", "Open the file before you answer.", 409)
        row = {"item": item_id, "email": email, "state": state, "at": models._now(),
               **({"reason": text} if text else {}), **({"doc_id": doc_id} if doc_id else {})}
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {**item, **state_of(item, email, history(die, config), _views(die, config))}


def mine(die: str, config: str, production: dict, email: str) -> List[Dict[str, Any]]:
    """The items this person must answer, each with his state; open ones (not agreed) first, newest revision first."""
    email = str(email or "").strip().lower()
    who = next((w for w in answerers(die, config, production) if w["email"] == email), None)
    if who is None:
        return []
    rows, views = history(die, config), _views(die, config)
    out = [{**i, **state_of(i, email, rows, views)} for i in items(die, config, production) if concerns(i, who)]
    order = {"disagreed": 0, "pending": 1, "seen": 2, "agreed": 3}
    return sorted(out, key=lambda x: (order[x["state"]], str(x.get("published_at") or "")), reverse=False)


# ── status: one line per revision and per production ────────────────────────

def _member_summary(states: List[dict]) -> str:
    if not states:
        return "none"
    if any(s["state"] == "disagreed" for s in states):
        return "disagreed"
    if all(s["state"] == "agreed" for s in states):
        return "agreed"
    if all(s["state"] in ("seen", "agreed") for s in states):
        return "seen"
    if any(s["state"] != "pending" for s in states):
        return "partly"
    return "no_answer"


def _counts(members: List[dict]) -> Dict[str, int]:
    req = [m for m in members if m["summary"] != "none"]
    return {"required": len(req),
            "seen": sum(1 for m in req if m["summary"] in ("seen", "agreed")),
            "agreed": sum(1 for m in req if m["summary"] == "agreed"),
            "disagreed": sum(1 for m in req if m["summary"] == "disagreed"),
            "no_answer": sum(1 for m in req if m["summary"] == "no_answer")}


def status(die: str, config: str, production: dict, with_items: bool = False) -> Dict[str, Any]:
    """ONE status per revision and per production (who has seen, agreed, disagreed, not answered), each member's line, and with
    ``with_items`` the item x member matrix."""
    st = settings(production)
    if not st["enabled"]:
        return {"enabled": False, "settings": {k: st[k] for k in ("mode", "engineers", "exclude")}}
    its = items(die, config, production)
    who = answerers(die, config, production)
    rows, views = history(die, config), _views(die, config)
    matrix = {(i["id"], w["email"]): state_of(i, w["email"], rows, views) for i in its for w in who if concerns(i, w)}

    def block(sub: List[dict]) -> Dict[str, Any]:
        members = []
        for w in who:
            sts = [matrix[(i["id"], w["email"])] for i in sub if (i["id"], w["email"]) in matrix]
            last = max((s.get("at") or "" for s in sts), default="") or None
            members.append({"email": w["email"], "role": w["role"], "items": len(sts), "summary": _member_summary(sts), "last_at": last,
                            "disagreed": [{"item": i["id"], "reason": matrix[(i["id"], w["email"])]["reason"]} for i in sub
                                          if matrix.get((i["id"], w["email"]), {}).get("state") == "disagreed"]})
        return {"counts": _counts(members), "members": [m for m in members if m["summary"] != "none"]}

    revs: Dict[str, List[dict]] = {}
    for i in its:
        revs.setdefault(i["rev"], []).append(i)
    out: Dict[str, Any] = {"enabled": True, "settings": {k: st[k] for k in ("mode", "engineers", "enabled_at", "exclude", "after_rev")},
                           "production": block(its), "revisions": [{"rev": r, **block(sub)} for r, sub in revs.items()]}
    if with_items:
        out["items"] = [{**i, "states": {w["email"]: matrix[(i["id"], w["email"])] for w in who if (i["id"], w["email"]) in matrix}} for i in its]
    return out


def switch_on(die: str, config: str, production: dict, who: str, mode: str, engineers: bool, dry_run: bool) -> Dict[str, Any]:
    """Admin: switch the confirmation on for one production.  Mode A: only later revisions; B: also every CURRENT file now (a baseline).
    A dry run says how many items each member would get; nothing is written."""
    if mode not in ("A", "B"):
        raise ConfirmError("bad_mode", "The mode is A (new revisions only) or B (also the current files).")
    baseline = []
    if mode == "B":
        docs = (store.load_file(die, config, "documents.json") or {}).get("documents", [])
        for d in docs:
            if isinstance(d, dict) and d.get("file_id") and d.get("status") != "superseded" and not d.get("internal"):
                baseline.append({"doc_id": d.get("id"), "file_id": d.get("file_id"), "name": d.get("name"), "version": d.get("version") or "",
                                 "part_id": d.get("part_id") or ""})
    revisions = [r for r in (store.load_file(die, config, "revisions.json") or {}).get("revisions", []) if isinstance(r, dict)]
    after_rev = max((str(r.get("number")) for r in revisions), key=_rev_key, default=None)
    preview = {**production, "confirmations": {"enabled": True, "enabled_at": models._now(), "after_rev": after_rev, "mode": mode,
                                               "engineers": bool(engineers), "baseline": baseline, "exclude": settings(production)["exclude"]}}
    counts = {w["email"]: sum(1 for i in items(die, config, preview) if concerns(i, w)) for w in answerers(die, config, preview)}
    if dry_run:
        return {"dry_run": True, "mode": mode, "baseline_files": len(baseline), "items_per_member": counts}
    conf = {**preview["confirmations"], "enabled_by": who}

    def put(d):
        d["confirmations"] = conf
    store.mutate_file(die, config, "production.json", put)
    store.append_audit(die, config, models.audit_entry(who, "update", "confirmations", f"{die}/{config}",
                                                       {"enabled": True, "mode": mode, "engineers": bool(engineers), "baseline_files": len(baseline)}))
    return {"dry_run": False, "mode": mode, "baseline_files": len(baseline), "items_per_member": counts}


def update_settings(die: str, config: str, production: dict, who: str, body: dict) -> Dict[str, Any]:
    """Admin: change a switched-on production's settings - ``engineers`` (bool), ``exclude`` (member e-mails), or ``enabled: false`` (switch
    off; the answers stay, nothing is asked any more).  The switch-on time, the mode and the baseline never change here (a new switch-on
    does that).  Audited."""
    st = settings(production)
    if not st["enabled"]:
        raise ConfirmError("not_enabled", "The confirmation is not switched on for this production.", 409)
    members = {str(m.get("email") or "").lower() for m in production.get("members") or [] if isinstance(m, dict)}
    change: Dict[str, Any] = {}
    if "engineers" in body:
        change["engineers"] = bool(body["engineers"])
    if "exclude" in body:
        ex = body["exclude"]
        if not isinstance(ex, list) or any(str(e).lower() not in members for e in ex):
            raise ConfirmError("bad_exclude", "exclude is a list of this production's members.")
        change["exclude"] = sorted({str(e).lower() for e in ex})
    if body.get("enabled") is False:
        change["enabled"] = False
    if not change:
        raise ConfirmError("nothing", "Nothing to change.")

    def put(d):
        conf = dict(d.get("confirmations") or {})
        conf.update(change)
        d["confirmations"] = conf
    store.mutate_file(die, config, "production.json", put)
    store.append_audit(die, config, models.audit_entry(who, "update", "confirmations", f"{die}/{config}", change))
    return settings(store.load_file(die, config, "production.json"))


def list_badge(die: str, config: str, production: dict) -> Optional[Dict[str, int]]:
    """The production's counts for the Production list (None when switched off)."""
    if not settings(production)["enabled"]:
        return None
    return status(die, config, production)["production"]["counts"]


# ── a disagreement opens a thread for us (staff + that member only) ──────────

def disagreement_thread(die: str, config: str, email: str, item: dict, reason: str) -> str:
    """The thread between us and THIS member about one item (scope.order_thread_visible: ``private_to``); a later disagreement with the
    same item adds a message to it.  Returns the thread id.  The production audit gets only the thread id (no text): the digest marks the
    message internal and reads its text from the thread."""
    email = str(email or "").strip().lower()
    label = item.get("name") if item.get("kind") == "file" else (item.get("text") or {}).get("en")
    # the reason is the member's own words: its language decides src_lang, so the translation runs the right way
    src = "zh" if any("\u4e00" <= ch <= "\u9fff" for ch in str(reason or "")) else "en"
    text = {"en": f"Disagrees with {item.get('rev')} - {label or item['id']}: {reason}",
            "zh": f"不同意 {item.get('rev')} - {label or item['id']}：{reason}", "src_lang": src}
    got: Dict[str, str] = {}

    def put(d):
        threads = d.setdefault("threads", [])
        t = next((x for x in threads if isinstance(x, dict) and x.get("private_to") == email and x.get("confirmation_item") == item["id"]), None)
        msg = models.normalize_message({"author_email": email, "text": text, "src_lang": src})
        if t is None:
            t = models.normalize_thread({"part_id": item.get("part_id") or None, "private_to": email, "confirmation_item": item["id"],
                                         "messages": []})
            threads.append(t)
        t.setdefault("messages", []).append(msg)
        got.update(thread=t["id"], message=msg["id"])
    store.mutate_file(die, config, "threads.json", put)
    store.append_audit(die, config, models.audit_entry(email, "create", "thread_message", got["message"], {"thread_id": got["thread"]}))
    return got["thread"]


# ── the digest: what THIS person still has to answer (his items only) ────────

def digest_block(die: str, config: str, production: dict, email: str, base: str, limit: int = 10) -> Optional[Dict[str, Any]]:
    """The per-person part of a production digest: his open items (never another member's state).  None when he has nothing open."""
    open_items = [i for i in mine(die, config, production, email) if i["state"] != "agreed"]
    if not open_items:
        return None
    from motor_ai_sim import return_path as RP
    lines = []
    for i in open_items[:limit]:
        label = i.get("name") if i["kind"] == "file" else (i.get("text") or {}).get("en")
        label_zh = i.get("name") if i["kind"] == "file" else ((i.get("text") or {}).get("zh") or label)
        lines.append((f"{i['rev']}: {label or i['id']}", f"{i['rev']}：{label_zh or i['id']}"))
    return {"count": len(open_items), "lines": lines, "more": max(0, len(open_items) - limit),
            "link": base.rstrip("/") + (RP.production_path(die, config) or "")}


# ── the MCP read tool: what the person still has to confirm (never answers) ──

def pending_for(user: dict) -> Dict[str, Any]:
    """For an agent (MCP ``get_confirmations``, READ): the items its person still has to answer in each of his productions - his own
    items only, behind the same NDA / document rules.  Answering is the person's, signed in to AeroStator."""
    from motor_ai_sim.production import access, routes as R
    email = str(user.get("email") or "").strip().lower()
    out = []
    for rec in R._production_list_for(email, False):
        die, config = str(rec.get("die") or ""), str(rec.get("config") or "")
        production = access.load_production(die, config)
        if production is None or not settings(production)["enabled"]:
            continue
        items_open = [i for i in mine(die, config, production, email) if i["state"] != "agreed"]
        if items_open:
            out.append({"die": die, "config": config, "open": len(items_open),
                        "items": [{"id": i["id"], "revision": i["rev"], "kind": i["kind"],
                                   "what": i.get("name") if i["kind"] == "file" else (i.get("text") or {}).get("en"),
                                   "state": i["state"], "published_at": i.get("published_at")} for i in items_open[:100]]})
    return {"productions": out,
            "note": "Only your person can confirm, signed in to AeroStator: open each file, then agree or disagree with a reason."}
