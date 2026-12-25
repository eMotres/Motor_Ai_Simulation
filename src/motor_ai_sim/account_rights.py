"""What an e-mail address may do beside its own account record, and the end of it when the account ends (owner 2026-12-24).

Several stores give a right to an ADDRESS, not to an account record:

* a project: the member row, an open invitation, the motor grants the project made for the member;
* a production: the member row with its rights, part categories and supplier company;
* the client list of a die (``die_access.json``);
* the application behind the 3-D downloads and its approval (``verification``);
* an NDA signed outside the platform and recorded for the address (``nda_preapproved.json``);
* the motors it holds and how many it may hold (``takes.json``);
* its own computing servers with their tokens, the computations that are on the way to a server and where new ones go (``compute_nodes``).

:func:`end` ends all of them in the step that deletes the account (``account_lifecycle.purge``) or withdraws its invitation, so an account opened later under the
same address starts with nothing.  Everything that ends is written line by line into the administrators' audit first (``user.rights_end``, with the role, the
motors and the project limit of the account record itself), so it can be given back by hand.

What stays: who wrote what (messages, documents, audit rows); that the person took part (``former_members.json`` beside the record of the project / production,
:func:`former_members`: read by the data-use rules of the platform agreement, never for access); a REFUSAL of the 3-D downloads; the working copy of a motor that
was held.

:func:`leftovers` counts what stands in these stores without an account.  It reads only.
"""
from __future__ import annotations

import logging
import textwrap
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

Put = Callable[[Any, str], None]
#: the administrators' audit keeps this much of one list (``admin_audit._scrub``): a longer listing goes into several rows
_ROW_LINES, _LINE_CHARS = 20, 200
FORMER = "former_members.json"


def _norm(email: Any) -> str:
    return str(email or "").strip().lower()


def _mine(doc: dict, key: str, email: str) -> List[dict]:
    return [m for m in doc.get(key) or [] if isinstance(m, dict) and _norm(m.get("email")) == email]


def _former_in(doc: Any, email: str, row: dict, reason: str) -> None:
    """Into the content of ``former_members.json``: one row per person, the newest."""
    from motor_ai_sim.development import models
    doc["members"] = [m for m in doc.get("members") or [] if _norm(m.get("email")) != email] + [{**row, "left_at": models.now(), "reason": reason}]


def former_members(record: dict) -> List[dict]:
    """The member rows of people whose account ended, for one project or production record.  They give no right."""
    from motor_ai_sim.development import store as projects
    from motor_ai_sim.production import store as productions
    if record.get("die") and record.get("config"):
        doc = productions.load_file(record["die"], record["config"], FORMER)
    else:
        doc = projects.load_json(record["id"], FORMER, {}) if projects.valid_id(record.get("id")) else {}
    return [m for m in (doc.get("members") if isinstance(doc, dict) else None) or [] if isinstance(m, dict)]


# ── one pair of functions per store: ``_x(put)`` names every address in it, ``_end_x(email, ...)`` takes one out ─────────────────────────────────────

def _projects(put: Put) -> None:
    from motor_ai_sim.development import store
    for p in store.list_projects():
        for key, text in (("members", "project %s: %s%s"), ("pending_invites", "project %s: open invitation as %s%s")):
            for m in p.get(key) or []:
                if isinstance(m, dict):
                    put(m.get("email"), text % (p.get("id"), m.get("role"), ", sees the prices" if m.get("sees_prices") is True else ""))


def _end_projects(email: str, actor: str, reason: str) -> None:
    from motor_ai_sim.development import store
    failed = []
    for p in store.list_projects():
        if _mine(p, "members", email) or _mine(p, "pending_invites", email):
            try:
                _leave_project(str(p["id"]), email, actor, reason)
            except Exception:                               # noqa: BLE001 - the other projects go on; the caller says what is left
                log.exception("account rights: a member of project %s could not be taken out", p.get("id"))
                failed.append(str(p.get("id")))
    if failed:
        raise RuntimeError("projects left: " + ", ".join(failed))


def _leave_project(pid: str, email: str, actor: str, reason: str) -> None:
    """As ``DELETE /api/projects/{id}/members``, for an account that ends: nobody is asked for a right, and the row is remembered."""
    from motor_ai_sim import users as U
    from motor_ai_sim.development import access, grant_cleanup, models, motors, store
    rows: Dict[str, List[dict]] = {}

    def leave(doc: dict) -> None:
        for key in ("members", "pending_invites"):
            rows[key] = _mine(doc, key, email)
            doc[key] = [m for m in doc.get(key) or [] if m not in rows[key]]
        doc["updated_at"] = models.now()

    with motors.transaction(), U._LOCK:
        before = store.get_project(pid) or {}
        for row in _mine(before, "members", email):         # the row itself goes last: a stop before that leaves it to the next call
            store.mutate_json(pid, FORMER, lambda doc, row=row: _former_in(doc, email, row, reason))
        store.sync_membership_index(pid, [{"email": email}], [])
        project = store.mutate_project(pid, leave)
        ledgers = list(project.get("project_motor_grants") or {})
        for motor in ledgers:                               # the project made these grants for the member: they leave with him
            grant_cleanup.release_motor_grants(project, motor, reason="customer_membership_removed", emails={email}, actor=actor)
        if ledgers:
            store.mutate_project(pid, lambda doc: doc.update({k: project[k] for k in ("project_motor_grants", "grant_removal_candidates") if k in project}))
    held = [m for key in rows for m in rows[key]]
    if any(access.holds_price_grant(m) for m in held):
        store.append_audit(pid, actor, "sees_prices", "member", email, {"from": True, "to": False, "removed": True})
    store.append_audit(pid, actor, "remove", "member", email, {"reason": reason, "rows": rows})


def _production_records() -> List[dict]:
    from motor_ai_sim.production import store
    root = store.production_root()
    docs = [(f, store._read_json(f)) for f in (sorted(root.glob("*/*/production.json")) if root.is_dir() else [])]
    return [d for f, d in docs if isinstance(d, dict) and d.get("die") and d.get("config")          # the folder is the one its names lead to
            and store.path_for(d["die"], d["config"]) == f.parent.resolve()]


def _productions(put: Put) -> None:
    for d in _production_records():
        for m in d.get("members") or []:
            if isinstance(m, dict):
                more = [", ".join(str(r) for r in m.get("rights") or []), "" if m.get("categories") is None else "parts: " + (", ".join(
                    str(c) for c in m["categories"]) or "none"), "company " + str(m["company_id"]) if m.get("company_id") else ""]
                put(m.get("email"), "; ".join(["production %s / %s: %s" % (d["die"], d["config"], m.get("role"))] + [x for x in more if x]))


def _end_productions(email: str, actor: str, reason: str) -> None:
    from motor_ai_sim.production import models, store
    for d in _production_records():
        if not _mine(d, "members", email):
            continue
        gone: List[dict] = []

        def mut(doc: dict) -> None:
            gone[:] = _mine(doc, "members", email)
            if gone:
                doc["members"] = [m for m in doc["members"] if m not in gone]
                doc["updated_at"] = models._now()
        store.mutate_file(d["die"], d["config"], FORMER, lambda doc, row=_mine(d, "members", email)[0]: _former_in(doc, email, row, reason))
        store.mutate_file(d["die"], d["config"], "production.json", mut)
        if gone:
            store.append_audit(d["die"], d["config"], models.audit_entry(actor, "update", "members", email, {"removed": True, "reason": reason, "row": gone[0]}))


def _dies(put: Put) -> None:
    from motor_ai_sim import motor_access
    for die, entry in sorted(motor_access.all_die_access().items()):
        for email in entry["clients"]:
            put(email, "die %s: selected client" % die)


def _end_dies(email: str, actor: str, reason: str) -> None:
    from motor_ai_sim import motor_access
    motor_access.drop_client(email)


def _downloads(put: Put) -> None:
    from motor_ai_sim.verification import DENIED, service, store
    for c in store.list_cases():
        if c.get("status") != DENIED and not service.account_ended(c):
            put(c.get("user"), "3-D downloads: %s (case %s)" % ("approved" if (c.get("access") or {}).get("granted") else "application, " + str(c.get("status")), c["id"]))


def _end_downloads(email: str, actor: str, reason: str) -> None:
    from motor_ai_sim.verification import service
    service.end_for_account(email)


def _ndas(put: Put) -> None:
    from motor_ai_sim import nda_preapproval
    for email, entry in sorted(nda_preapproval.load().items()):
        put(email, "NDA recorded for the address: signed %s, %s" % (entry.get("date"), entry.get("reference")))


def _end_ndas(email: str, actor: str, reason: str) -> None:
    from motor_ai_sim import nda_preapproval
    nda_preapproval.remove(email)


def _takes(put: Put) -> None:
    from motor_ai_sim import takes
    doc = takes.read()
    for t in doc.get("active") or []:
        if isinstance(t, dict):
            put(t.get("holder"), "held motor: %s / %s (%s; its working copy is kept)" % (t.get("die"), t.get("config"), t.get("id")))
    for email, n in sorted((doc.get("limits") or {}).items()):
        put(email, "may hold %s motors at a time" % n)


def _end_takes(email: str, actor: str, reason: str) -> None:
    from motor_ai_sim import takes
    from motor_ai_sim.routes import takes as route
    for t in takes.of_holder(email):                        # the work is not the account's: it is parked, and any account of our own goes on with it
        try:
            route._park(t, actor, True, reason, force=True)
        except Exception:                                   # noqa: BLE001 - a workspace that cannot be read does not keep the account's rights alive
            log.exception("account rights: the workspace of take %s could not be read, only the registry is changed", t["id"])
            takes.park(t["id"], actor, True, reason)
    for t in takes.parked():                                # an account opened under this address later is not the one that held it
        if t.get("holder") == email:
            takes.update(t["id"], holder="", former_holder=email)
    if email in (takes.read().get("limits") or {}):
        takes.set_limit(email, None, actor)


def _nodes(put: Put) -> None:
    from motor_ai_sim import compute_nodes as CN
    for nid, n in sorted(CN._load("user_nodes.json").items()):
        put(n.get("owner"), "own computing server: %s (%s%s)" % (n.get("name"), nid, ", revoked" if n.get("revoked") else ""))
    for rid, j in sorted(CN._load("remote_jobs.json").items()):
        if j.get("state") in CN._OPEN:
            put(j.get("owner"), "computation on the way to a server: %s (%s)" % (j.get("kind"), rid))
    for email, pref in sorted(CN._load("node_prefs.json").items()):
        if pref != CN.DEFAULT_PREF:
            put(email, "computations go to: %s" % pref)


def _end_nodes(email: str, actor: str, reason: str) -> None:
    from motor_ai_sim import compute_nodes as CN
    for n in CN.list_nodes(email):
        CN.delete_node(n["id"], email)                      # its token is refused from now on
    for j in CN.list_jobs(email, limit=10 ** 9):
        if j["state"] in CN._OPEN:
            CN.cancel(j["run_id"], email)                   # the record stays: the other region hands a result back to it, and it is not filed
    if CN.get_pref(email) != CN.DEFAULT_PREF:
        CN.set_pref(email, CN.DEFAULT_PREF)


STORES = (("projects", _projects, _end_projects), ("productions", _productions, _end_productions), ("dies", _dies, _end_dies),
          ("downloads", _downloads, _end_downloads), ("ndas", _ndas, _end_ndas), ("takes", _takes, _end_takes),
          ("nodes", _nodes, _end_nodes))


def scan() -> Tuple[Dict[str, Dict[str, List[str]]], Dict[str, str]]:
    """Every address that holds something, ``{address: {store: [one readable line each]}}``, and the stores that could not be read.  Changes nothing."""
    held: Dict[str, Dict[str, List[str]]] = {}
    unread: Dict[str, str] = {}
    for name, read, _finish in STORES:
        try:
            read(lambda who, line, name=name: held.setdefault(_norm(who), {}).setdefault(name, []).append(line))
        except Exception as e:                              # noqa: BLE001 - one store does not hide the others; the caller says which
            unread[name] = type(e).__name__
            log.exception("account rights: %s cannot be read", name)
    return {e: v for e, v in held.items() if "@" in e}, unread


# ── the end ────────────────────────────────────────────────────────────────────

def _account(email: str) -> List[str]:
    """The rights in the account record: they go with the record and are only listed here."""
    from motor_ai_sim import users as U
    from motor_ai_sim.development import project_limits
    rec = U.get_user(email)
    if not isinstance(rec, dict):
        return []
    nda, grants, limit = U.normalize_nda(rec.get("nda")), U.get_stored_motor_grants(email), project_limits.get_override(email)
    made_by = grants.get("sources") or {}
    return (["account: role %s%s" % (rec.get("role") or "user", ", agent" if rec.get("kind") == "agent" else "")]
            + (["account: NDA signed %s (%s)" % (nda["date"] or "without a date", nda["by"] or "-")] if nda["signed"] else [])
            + (["motors: all"] if grants["all"] else []) + ["motors: die %s" % d for d in grants["dies"]]
            + ["motors: configuration %s%s" % (c, " (%s)" % ", ".join(made_by[c]) if made_by.get(c) else "") for c in grants.get("configs") or []]
            + (["projects: %s open ones at a time" % limit] if limit is not None else []))


def end(email: str, *, actor: str, reason: str, subject: str = "") -> Dict[str, int]:
    """End everything ``email`` holds outside its account record and list it in the administrators' audit.  Returns how much ended per store.

    ``subject``: how the audit names the person (the pseudonym of a deleted account; the address when left out).  Call it BEFORE the account record goes.  A store
    that cannot be read or changed does not stop the others; ``RuntimeError`` names it at the end, and a second call finishes the rest."""
    from motor_ai_sim import admin_audit as AA
    email = _norm(email)
    subject = subject or email
    held, failed = scan()
    found = held.get(email, {})
    lines = [part.replace(email, subject) for line in [*_account(email), *(x for v in found.values() for x in v)] for part in textwrap.wrap(line, _LINE_CHARS)]
    rows = [lines[i:i + _ROW_LINES] for i in range(0, len(lines), _ROW_LINES)]
    for n, row in enumerate(rows, 1):                       # written BEFORE anything ends: a stop in the middle loses no line
        AA.record(actor, "user.rights_end", subject, subject=subject, details={"reason": reason, "part": "%d/%d" % (n, len(rows)), "rights": row})
    for name, _read, finish in STORES:
        if found.get(name):
            try:
                finish(email, actor, reason)
            except Exception as e:                          # noqa: BLE001
                failed[name] = str(e) if isinstance(e, RuntimeError) else type(e).__name__
                log.exception("account rights: %s not ended", name)
    if failed:
        what = ["%s (%s)" % x for x in failed.items()]
        AA.record(actor, "user.rights_end", subject, subject=subject, details={"reason": reason, "not_ended": what})
        raise RuntimeError("not ended: " + "; ".join(what))
    return {name: len(v) for name, v in found.items()}


# ── the count ────────────────────────────────────────────────────────────────────────

def leftovers(register: Optional[Path] = None, *, names: bool = False) -> Dict[str, Any]:
    """Who holds something without the account it was given to.  Reads only: nothing here ends anything.  Three groups, each with the number of addresses and of
    rights per store:

    * ``deleted``: the address is on the register of deletions and has no account;
    * ``signed_up_again``: the address is on the register and has an account;
    * ``no_account``: neither - for example invited before a sign-up, or moved to the other server.

    ``names`` adds the addresses with their rights: for a person to read, not for a log."""
    from motor_ai_sim import account_lifecycle as AL
    from motor_ai_sim import users as U
    deleted = AL.deletions(register)
    held, unread = scan()
    out: Dict[str, Any] = {g: {"addresses": 0} for g in ("deleted", "signed_up_again", "no_account")}
    for email, found in sorted(held.items()):
        account, gone = U.get_user(email) is not None, AL.subject_hash(email) in deleted
        if account and not gone:
            continue
        group = out["signed_up_again" if account else "deleted" if gone else "no_account"]
        group["addresses"] += 1
        for name, lines in found.items():
            group[name] = group.get(name, 0) + len(lines)
        if names:
            group.setdefault("names", {})[email] = [x for v in found.values() for x in v]
    return {**out, "deletions_on_the_register": len(deleted), "stores_not_read": unread}
