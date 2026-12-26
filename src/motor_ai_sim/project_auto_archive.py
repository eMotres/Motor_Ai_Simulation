"""A customer project nobody opens goes to the archive by itself, and comes back by itself (owner 2026-12-26).

"Archive" is OUR display state (``display_state``), never the project's status: the customer sees no difference and keeps every right.

* A project counts when a customer is among its owners.  Own and internal projects, and closed ones, are left alone.
* A visit is a customer OWNER opening THIS project: its page, specification, files, model, contract or messages, here or in the chat.
  Being signed in, the project list and its cover pictures are not a visit; staff, agents and other members do not count.
* ``DAYS`` without a visit: Archived, by ``auto``.  A visit to a project archived by this rule sets it back to Active at once.  A project
  that a PERSON parked or archived stays as it is; one that a person set to Active counts from that moment.
* While something runs (``KEEP``, the one list of it) a project stays.  What cannot be checked counts as running.

One date per project and no list of visits, written at most once an hour, in ``<registry root>/project_visits.json`` beside the display
states: ``project.json`` and its ``updated_at`` never move.  Neither reading nor writing it can break a page.

The states live on the EU server; the other region records and archives nothing.

``MOTRES_PROJECT_AUTO_ARCHIVE`` = ``off`` (default) | ``dry`` (count only) | ``on``: the daily step of ``motor_ai_sim.retention``.  Visits
are recorded and wake a project whatever it says.  ``python -m motor_ai_sim.project_auto_archive`` prints every project the rule looks
at, what would happen to it and why, and changes nothing.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from motor_ai_sim import display_state as DS, json_store
from motor_ai_sim.message_reads import parse_time

log = logging.getLogger(__name__)

DAYS = 30
BY = "auto"
MODE_ENV = "MOTRES_PROJECT_AUTO_ARCHIVE"
WRITE_EVERY = timedelta(hours=1)
#: how long the chat's word about the last message of a room holds
CHAT_REPORT_HOLDS = timedelta(days=3)
WOKEN = "The customer opened it again"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _day(t: datetime) -> str:
    return f"{t.day} {t:%b %Y}"


def mode() -> str:
    value = (os.environ.get(MODE_ENV) or "").strip().lower()
    return value if value in ("dry", "on") else "off"


def here() -> bool:
    """The states live on the EU server only."""
    from motor_ai_sim.regions import config as RC
    return RC.local_region() == RC.DEFAULT_REGION


# ── the one date per project ─────────────────────────────────────────────────

def store_path() -> Path:
    return DS.registry_root() / "project_visits.json"


def load() -> Dict[str, Any]:
    """``since``: when counting started; ``projects``: ``{id: {opened_at, counted_from, back}}``; ``chat``: what the chat reported."""
    data = json_store.read_json(store_path(), default=None)
    data = data if isinstance(data, dict) else {}
    return {"since": data.get("since"), **{k: data[k] if isinstance(data.get(k), dict) else {} for k in ("projects", "chat")}}


def _write(change: Callable[[Dict[str, Any]], None], now: datetime) -> None:
    def apply(doc: Any) -> Dict[str, Any]:
        doc = doc if isinstance(doc, dict) else {}
        doc.setdefault("version", 1)
        doc.setdefault("since", _iso(now))
        for k in ("projects", "chat"):
            if not isinstance(doc.get(k), dict):
                doc[k] = {}
        change(doc)
        return doc
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    json_store.mutate_json(path, apply, default={})


def _row(doc: Dict[str, Any], project_id: str) -> Dict[str, Any]:
    row = doc["projects"].get(project_id)
    return row if isinstance(row, dict) else {}


# ── who is a customer owner ──────────────────────────────────────────────────

def is_customer(email: str) -> bool:
    """Not our staff (a switched-off staff account is still no customer), not an agent, not a factory, not an address of our own.  An
    owner without an account yet is a customer."""
    from motor_ai_sim import auth, users
    from motor_ai_sim.platform_agreement import _own_domains
    key = str(email or "").strip().lower()
    if not key or key in auth._ADMIN_EMAILS or key.rsplit("@", 1)[-1] in _own_domains():
        return False
    account = users.get_user(key) or {}
    return account.get("kind") != "agent" and str(account.get("role") or "").lower() not in ("admin", "engineer", "oem")


def customer_owners(project: Dict[str, Any]) -> List[str]:
    return [e for e in dict.fromkeys(str(m.get("email") or "").strip().lower() for m in project.get("members") or []
                                     if isinstance(m, dict) and m.get("role") == "owner") if e and is_customer(e)]


# ── a visit ──────────────────────────────────────────────────────────────────

def visit(user: Optional[Dict[str, Any]], project: Optional[Dict[str, Any]]) -> None:
    """``user`` opens ``project``: the date is kept when this is a visit of the rule, and a project archived by the rule is Active again.
    Called by the read routes AFTER their access check; never raises."""
    try:
        _visit(user or {}, project or {})
    except Exception as exc:                                 # noqa: BLE001 - a page never fails because of its bookkeeping
        log.warning("visit of project %s not recorded (%s: %s)", (project or {}).get("id"), type(exc).__name__, exc)


def _visit(user: Dict[str, Any], project: Dict[str, Any]) -> None:
    from motor_ai_sim import auth
    from motor_ai_sim.development import access
    email, pid = str(user.get("email") or "").strip().lower(), str(project.get("id") or "")
    if not pid or not here() or project.get("status") == "closed" or access.membership(email, project) != "owner" \
            or auth._AGENT_USER.get() is not None or access._agent_call() or access.is_engineer(user) or not is_customer(email):
        return
    now = _now()
    doc = load()
    row = _row(doc, pid)
    last = parse_time(row.get("opened_at"))
    key = DS.object_key("project", project_id=pid)
    asleep = _by_rule(DS.load()["states"].get(key))
    if not asleep and last is not None and now - last < WRITE_EVERY:
        return
    if asleep:                                               # first: a date that cannot be written must not keep it asleep
        DS.set_state(key, "active", by=BY, reason=WOKEN, at=_iso(now), when=_by_rule)
    away = last or parse_time(row.get("counted_from")) or now

    def put(doc: Dict[str, Any]) -> None:
        row = _row(doc, pid)
        row["opened_at"] = _iso(now)
        row.pop("counted_from", None)
        if asleep:
            row["back"] = {"at": _iso(now), "days": max(0, (now - away).days)}
        doc["projects"][pid] = row
    _write(put, now)


def _by_rule(rec: Any) -> bool:
    return isinstance(rec, dict) and rec.get("state") == "archived" and rec.get("by") == BY


# ── what the chat reports ────────────────────────────────────────────────────

def chat_report(rooms: Dict[str, Optional[datetime]]) -> None:
    """The time of the last message in the rooms of these projects (None: no message yet).  Only times; an unknown id is dropped.  Whether
    the files of a project are open in the chat (``chat_linked``) does not matter here: a room is in use with or without them."""
    from motor_ai_sim.development import store
    now = _now()
    known = {pid: t for pid, t in rooms.items() if store.valid_id(pid) and store.get_project(pid) is not None}
    if known:
        _write(lambda doc: doc["chat"].update({pid: {"message": _iso(min(t, now)) if t else None, "at": _iso(now)}
                                               for pid, t in known.items()}), now)
    elif rooms:
        log.warning("the chat reported %d projects and none of them is known here: nothing was kept", len(rooms))


# ── what holds a project: the one list ───────────────────────────────────────

class Look:
    """What one run has read, for all projects."""

    def __init__(self, now: datetime, projects: Iterable[Dict[str, Any]]) -> None:
        self.now = now
        self.projects = {str(p.get("id") or ""): p for p in projects}
        self.states = DS.load()["states"]
        self.doc = load()
        self.since = parse_time(self.doc["since"]) or now

    def shown(self, project_id: str) -> str:
        status = (self.projects.get(project_id) or {}).get("status")
        return DS.effective("project", DS.object_key("project", project_id=project_id), status, self.states)["state"]


def _jsonl(project_id: str, name: str) -> List[Dict[str, Any]]:
    from motor_ai_sim.development import store
    rows = []
    try:
        with (store.path_for(project_id) / name).open(encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except FileNotFoundError:
        pass
    return rows


def _from_customer(project: Dict[str, Any], email: Any) -> bool:
    from motor_ai_sim.development import access
    return access.membership(str(email or ""), project) is not None and is_customer(str(email or ""))


def _answer_after(project: Dict[str, Any], rows: List[Dict[str, Any]], at: datetime) -> bool:
    """Did our staff write to the customer after ``at``?  A note marked internal is no answer."""
    from motor_ai_sim.development import access
    return any(m.get("kind") != "resolution" and not m.get("staff_only") and access.is_staff_email(str(m.get("author_email") or ""))
               and (parse_time(m.get("created_at")) or at) > at for m in rows)


def _in_work(look: Look, project: Dict[str, Any]) -> bool:
    return project.get("status") in ("prototype", "production")


def _open_order(look: Look, project: Dict[str, Any]) -> bool:
    """Ordered or paid, and not received in full: at a factory or at a shop.  Read as stored: ``list_orders`` may number old orders."""
    from motor_ai_sim.production import order as O, order_bom, shop_orders, store as PS
    seen = set()
    for link in [*(project.get("linked_motors") or []), *(project.get("linked_productions") or [])]:
        die, config = (str(link.get("die") or ""), str(link.get("config") or "")) if isinstance(link, dict) else ("", "")
        if not die or not config or (die, config) in seen:
            continue
        seen.add((die, config))
        if any(o.get("status") not in ("received", "cancelled") for o in shop_orders.list_for(die, config)):
            return True
        orders = [O._normal(o) for o in (PS.load_file(die, config, O.ORDERS_FILE) or {}).get("orders") or [] if isinstance(o, dict)]
        totals = order_bom.received_total(die, config)
        if any(order_bom.active_orders(orders, totals, name, statuses=order_bom.PLACED) for name in {o.get("list") or "" for o in orders}):
            return True
    return False


def _order_request(look: Look, project: Dict[str, Any]) -> bool:
    from motor_ai_sim.development.order_requests import ACTIVE
    return any(isinstance(r, dict) and r.get("status") in ACTIVE for r in project.get("order_requests") or [])


def _contract(look: Look, project: Dict[str, Any]) -> bool:
    from motor_ai_sim.development import project_contract
    return (project_contract.load(project["id"]).get("status") or "draft") != "draft"


def _specification(look: Look, project: Dict[str, Any]) -> bool:
    """Submitted, and neither decided in the owner's queue nor answered in the messages while the project still stands at ``spec``."""
    from motor_ai_sim import owner_queue as OQ
    items = OQ.list_items(token_name=OQ.SPEC_SUBMIT_TOKEN, project_id=project["id"])
    if any(i.get("state") == "open" for i in items):
        return True
    last = _last_version(project["id"])
    if last is None or project.get("status") != "spec" or any(i.get("state") == "answered" for i in items):
        return False
    return not _answer_after(project, _jsonl(project["id"], "thread.jsonl"), last)


def _message(look: Look, project: Dict[str, Any]) -> bool:
    """The customer's last message has no answer of ours after it and was not marked resolved.  Having read it is not enough."""
    rows = _jsonl(project["id"], "thread.jsonl")
    resolved: Dict[str, bool] = {str(r.get("resolves_id")): bool(r.get("resolved", True)) for r in rows if r.get("kind") == "resolution"}
    for i in range(len(rows) - 1, -1, -1):
        m = rows[i]
        if m.get("kind") == "resolution" or not _from_customer(project, m.get("author_email")):
            continue
        return not resolved.get(str(m.get("id"))) and not _answer_after(project, rows[i + 1:], datetime.min.replace(tzinfo=timezone.utc))
    return False


def _chat_room(look: Look, project: Dict[str, Any]) -> bool:
    """A message in its room in the last ``DAYS``, as the chat reported it.  While the chat is silent about ALL projects, the old reports
    count as yes; an old report beside fresh ones is a room that is gone.  A project without a room is held only when its files are open
    in the chat (``chat_linked``)."""
    def fresh(row: Any) -> bool:
        at = parse_time(row.get("at")) if isinstance(row, dict) else None
        return at is not None and look.now - at <= CHAT_REPORT_HOLDS

    rows = look.doc["chat"]
    row = rows.get(project["id"])
    if row is not None and not fresh(row):
        if not any(fresh(r) for r in rows.values()):
            return True
        row = None
    if row is None:
        return project.get("chat_linked") is True
    message = parse_time(row.get("message"))
    return message is not None and look.now - message < timedelta(days=DAYS)


def _tree(look: Look, project: Dict[str, Any]) -> bool:
    """A part of a tree whose main project is not closed and shows as Active."""
    from motor_ai_sim.development import project_tree
    root, seen = project["id"], {project["id"]}
    while True:
        above = project_tree.of(look.projects.get(root))
        if not above or above in seen or above not in look.projects:
            break
        seen.add(above)
        root = above
    return root != project["id"] and look.projects[root].get("status") != "closed" and look.shown(root) == "active"


def _other_region(look: Look, project: Dict[str, Any]) -> bool:
    """This server does not see the visits of an owner whose home is the other one."""
    from motor_ai_sim import users
    from motor_ai_sim.regions import config as RC, store as RS
    away = RS.load_remote_directory().get("entries") or {}
    for email in customer_owners(project):
        account = users.get_user(email)
        entry = away.get(email)
        home = RS.effective_region(account) if account else RC.norm_region(entry.get("region") if isinstance(entry, dict) else None)
        if home is not None and home != RC.local_region():
            return True
    return False


#: Everything that holds a project, and what the list says about it.  A new reason is one line here.
KEEP: Tuple[Tuple[str, str, Callable[[Look, Dict[str, Any]], bool]], ...] = (
    ("status", "prototype or production", _in_work),
    ("order", "an open order in a linked production", _open_order),
    ("order_request", "an open order request", _order_request),
    ("contract", "a sent or signed contract", _contract),
    ("specification", "a submitted specification without our answer", _specification),
    ("message", "a message of the customer without our answer", _message),
    ("chat", "a message in its chat room in the last 30 days, or no report of the chat", _chat_room),
    ("tree", "a part of a project that is in work", _tree),
    ("region", "an owner on the other server", _other_region),
)


def reasons(look: Look, project: Dict[str, Any]) -> List[str]:
    out = []
    for name, _text, holds in KEEP:
        try:
            if holds(look, project):
                out.append(name)
        except Exception as exc:                             # noqa: BLE001 - what cannot be checked holds the project
            log.warning("project %s: %s not checked (%s: %s)", project.get("id"), name, type(exc).__name__, exc)
            out.append(name)
    return out


# ── from which day the 30 days count ─────────────────────────────────────────

def _last_version(project_id: str) -> Optional[datetime]:
    from motor_ai_sim.development import store
    index = store.load_json(project_id, "spec/index.json", {"versions": []})
    return max(filter(None, (parse_time(v.get("created_at")) for v in index.get("versions") or [] if isinstance(v, dict))), default=None)


def _signed_in(owners: List[str], until: datetime) -> Optional[datetime]:
    """The last moment an owner was active in the application at all, up to ``until``."""
    from motor_ai_sim import activity
    days = [d["last_ts"] for email in owners for d in activity.user_days(email, activity.RETENTION_DAYS, now=until.timestamp())
            if d.get("last_ts")]
    return min(datetime.fromtimestamp(max(days), timezone.utc), until) if days else None


def counted_from(look: Look, project: Dict[str, Any]) -> datetime:
    """The latest of: the last visit, the day a person (or a visit) set it to Active, the project's creation, and the customer's last
    message or submitted specification.  For the time before visits were recorded the application only knows when an owner opened the
    project's page (its audit) or was signed in; when it knows neither, the 30 days start with the recording."""
    pid, since = project["id"], look.since
    owners = customer_owners(project)
    state = DS.effective("project", DS.object_key("project", project_id=pid), project.get("status"), look.states)
    messages = [parse_time(m.get("created_at")) for m in _jsonl(pid, "thread.jsonl")
                if m.get("kind") != "resolution" and _from_customer(project, m.get("author_email"))]
    created = parse_time(project.get("created_at"))
    visited = parse_time(_row(look.doc, pid).get("opened_at"))
    dates = [visited, created, _last_version(pid), *messages, parse_time(state["at"]) if state["state"] == "active" else None]
    if visited is None and (created is None or created <= since):
        opened = [parse_time(r.get("time")) for r in _jsonl(pid, "audit.jsonl")
                  if r.get("action") == "read" and str(r.get("actor_email") or "").lower() in owners]
        before = [t for t in (*opened, _signed_in(owners, since)) if t is not None and t <= since]
        dates.append(max(before) if before else since)
    return max(d for d in dates if d is not None)


# ── one run ──────────────────────────────────────────────────────────────────

def _depth(look: Look, project_id: str) -> int:
    from motor_ai_sim.development import project_tree
    seen: set = set()
    while project_id and project_id not in seen:
        seen.add(project_id)
        project_id = project_tree.of(look.projects.get(project_id))
    return len(seen)


def look_at(look: Look, project: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What the rule says about one project; None when it does not look at it: no customer owner, closed, or not Active now."""
    pid = str(project.get("id") or "")
    if not pid or project.get("status") == "closed" or look.shown(pid) != "active" or not customer_owners(project):
        return None
    start = counted_from(look, project)
    keep = reasons(look, project)
    over = look.now - start >= timedelta(days=DAYS)
    return {"project_id": pid, "title": str(project.get("title") or ""), "from": _iso(start), "keep": keep,
            "archive": over and not keep, "due": (start + timedelta(days=DAYS)).date().isoformat()}


def reason_text(start: datetime) -> str:
    return f"The customer has not opened it since {_day(start)}"


def _archive(look: Look, row: Dict[str, Any]) -> bool:
    """Under the lock of the states: only while nobody set another state and no visit came after this run had read the project."""
    pid = row["project_id"]
    key, start = DS.object_key("project", project_id=pid), parse_time(row["from"])
    was = look.states.get(key)
    seen = _row(look.doc, pid).get("opened_at")
    _write(lambda doc: doc["projects"].setdefault(pid, {}).update(counted_from=row["from"]), look.now)
    rec = DS.set_state(key, "archived", by=BY, reason=reason_text(start), at=_iso(look.now),
                       when=lambda now: now == was and _row(load(), pid).get("opened_at") == seen)
    if rec is None:
        return False
    look.states[key] = rec
    return True


def run(now: Optional[float] = None, *, dry_run: bool = False) -> Dict[str, Any]:
    """The daily step.  A second run on the same day finds nothing to do.  The day counting starts is kept whatever the switch says."""
    if not here():
        return {"mode": "off"}
    if not dry_run and not load()["since"]:                  # the first run of the release: from now on visits are recorded
        _write(lambda doc: None, _now() if now is None else datetime.fromtimestamp(now, timezone.utc))
    m = mode()
    if m == "off":
        return {"mode": m}
    rows = plan(None if now is None else datetime.fromtimestamp(now, timezone.utc), change=m == "on" and not dry_run)
    return {"mode": "dry" if dry_run else m, "looked_at": len(rows), "archived": [r["project_id"] for r in rows if r["archive"]]}


def plan(now: Optional[datetime] = None, *, change: bool = False) -> List[Dict[str, Any]]:
    """The main projects first, so that the parts of a tree see today's state of the main one."""
    from motor_ai_sim.development import store
    look = Look(now or _now(), store.list_projects())
    rows = []
    for pid in sorted(look.projects, key=lambda p: (_depth(look, p), p)):
        row = look_at(look, look.projects[pid])
        if row is None:
            continue
        if row["archive"]:
            if change:
                row["archive"] = _archive(look, row)
            else:
                look.states = {**look.states, DS.object_key("project", project_id=pid): {"state": "archived", "by": BY}}
        rows.append(row)
    return rows


# ── the daily report ─────────────────────────────────────────────────────────

def came_back() -> List[Tuple[datetime, str, int]]:
    """``(when, project id, days away)`` of the projects a customer woke."""
    out = []
    for pid, row in load()["projects"].items():
        back = row.get("back") if isinstance(row, dict) else None
        at = parse_time(back.get("at")) if isinstance(back, dict) else None
        if at is not None:
            out.append((at, pid, int(back.get("days") or 0)))
    return sorted(out)


def _main() -> int:
    said = {name: text for name, text, _holds in KEEP}
    for r in plan():
        what = "WOULD BE ARCHIVED" if r["archive"] else "stays: " + "; ".join(said[k] for k in r["keep"]) if r["keep"] else f"not before {r['due']}"
        print("\t".join((r["project_id"], r["title"], r["from"][:10], what)))
    return 0


if __name__ == "__main__":                                  # pragma: no cover
    sys.exit(_main())
