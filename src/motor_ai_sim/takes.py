"""The registry of TAKEN catalogue motors (owner 2026-11-30: «кто берет мотор, тот считает его ... сохраняется тот же мотор, который взял»).

A take says: this account holds this motor (die + configuration, or the whole die when the sheet may change) for this purpose, since this moment,
and the motor looked like THIS (a fingerprint of its files) when it was taken.  One active take per motor.  The registry is ONE file,
``<shared root>/takes.json``, written under the file lock of ``json_store`` (a take survives a restart and a deploy); taking a motor changes nothing in
the catalogue itself.  This module is the registry only - the routes, the loading of the motor into the taker's workspace and the write guard that
reads it are in ``routes/takes.py`` and ``routes/family.py``.

* holder identity = the ACCOUNT (e-mail); ``label`` (the session's name) is informational;
* every account may hold ``DEFAULT_TAKE_LIMIT`` motors at once unless the approver raised its limit (``limits``) - one rule for people and agents;
* ``settings.enforce`` = ``agents`` (default) | ``all``: whose writes into an existing catalogue motor need a take (one switch, one code path);
* a die-level take covers every configuration of the die, a configuration-level take only its own;
* a released take stays in ``closed`` (the last ``KEEP_CLOSED``) with who released it and why; every change is in ``audit``."""
from __future__ import annotations

import datetime
import secrets
from pathlib import Path
from typing import Any, Optional

from motor_ai_sim import json_store

DEFAULT_TAKE_LIMIT = 1      # motors one account may hold at once; the same for every account, raised per account by the approver
KEEP_CLOSED = 200
KEEP_AUDIT = 2000
IDLE_REMINDER_HOURS = 24


class TakeError(Exception):
    """A refusal with a stable ``code`` and an HTTP status the route answers with."""

    def __init__(self, code: str, message: str, status: int = 409, extra: Optional[dict] = None):
        super().__init__(message)
        self.code, self.status, self.extra = code, status, extra or {}


def path() -> Path:
    from motor_ai_sim import workspace as _ws
    return Path(str(_ws.shared_root())) / "takes.json"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty() -> dict:
    return {"active": [], "closed": [], "limits": {}, "settings": {}, "audit": []}


def read() -> dict:
    doc = json_store.read_json(path(), default=_empty())
    return doc if isinstance(doc, dict) else _empty()


def active() -> list[dict]:
    return [t for t in read().get("active", []) if isinstance(t, dict)]


def _covers(t: dict, die: str, cfg: Optional[str]) -> bool:
    if t.get("die") != die:
        return False
    return t.get("scope") == "die" or cfg is None or t.get("config") == cfg


def covering(die: str, cfg: Optional[str]) -> Optional[dict]:
    """The active take that holds ``die`` / ``cfg`` (a die-level take holds every configuration; ``cfg`` None = the die itself), or None."""
    return next((t for t in active() if _covers(t, die, cfg)), None)


def covering_all(die: str, cfg: Optional[str]) -> list[dict]:
    """Every active take that holds ``die`` / ``cfg`` (``cfg`` None = the die itself: every take on the die)."""
    return [t for t in active() if _covers(t, die, cfg)]


def of_holder(email: str) -> list[dict]:
    return [t for t in active() if t.get("holder") == email]


def view(t: dict) -> dict:
    """A take as the routes show it (age and the idle reminder flag included)."""
    out = {k: t.get(k) for k in ("id", "die", "config", "scope", "holder", "label", "purpose", "taken_at", "status", "loaded", "rename")}
    ap = t.get("approval")
    if isinstance(ap, dict) and ap.get("by"):                    # who approved and when; the hash stays in the report (it says whether the approval still holds)
        out["approval"] = {"by": ap.get("by"), "at": ap.get("at")}
    try:
        age = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.strptime(t["taken_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc))
        out["age_hours"] = round(age.total_seconds() / 3600.0, 1)
        out["idle_reminder"] = age.total_seconds() >= IDLE_REMINDER_HOURS * 3600
    except (KeyError, ValueError):
        out["age_hours"], out["idle_reminder"] = None, False
    return out


def _log(doc: dict, who: str, action: str, **detail: Any) -> None:
    doc.setdefault("audit", []).append({"at": _now(), "by": who, "action": action, **detail})
    del doc["audit"][:-KEEP_AUDIT]


def limit_for(doc: dict, email: str) -> int:
    """How many motors an account may hold: its approver-set limit, else ``DEFAULT_TAKE_LIMIT`` (the same for people and agents)."""
    n = (doc.get("limits") or {}).get(email)
    return n if isinstance(n, int) and n >= 1 else DEFAULT_TAKE_LIMIT


def setting(name: str, default: Any = None) -> Any:
    return (read().get("settings") or {}).get(name, default)


def set_setting(name: str, value: Any, by: str) -> dict:
    def mutate(doc):
        for k, v in _empty().items():
            doc.setdefault(k, v)
        doc["settings"][name] = value
        _log(doc, by, "setting", name=name, value=value)
    return json_store.mutate_json(path(), mutate, default=_empty()).get("settings", {})


def create(die: str, cfg: str, scope: str, holder: str, label: str, purpose: str, fingerprint: str) -> dict:
    """Record a take.  ``TakeError`` 409 ``held_by`` when the motor (or, for a die-level take, any configuration of the die) is held, 409
    ``take_limit`` when the account already holds as many motors as it may."""
    if scope not in ("config", "die"):
        raise TakeError("bad_scope", "scope is 'config' or 'die'.", status=422)
    made: dict = {}

    def mutate(doc):
        for k, v in _empty().items():
            doc.setdefault(k, v)
        clash = next((t for t in doc["active"] if t.get("die") == die and (scope == "die" or t.get("scope") == "die" or t.get("config") == cfg)), None)
        if clash is not None:
            raise TakeError("held_by", "This motor is held by %s since %s (%s)." % (clash["holder"], clash["taken_at"], clash.get("purpose") or "no purpose given"),
                            extra={"take": view(clash)})
        lim = limit_for(doc, holder)
        mine = [t for t in doc["active"] if t.get("holder") == holder]
        if len(mine) >= lim:
            raise TakeError("take_limit", "This account already holds %d motor(s): %s. Release it first, or ask the approver to raise the limit."
                            % (len(mine), ", ".join("%s / %s" % (t["die"], t["config"]) for t in mine)), extra={"takes": [view(t) for t in mine]})
        t = {"id": "tk_" + secrets.token_urlsafe(9), "die": die, "config": cfg, "scope": scope, "holder": holder, "label": str(label or "")[:80],
             "purpose": " ".join(str(purpose or "").split())[:300], "taken_at": _now(), "status": "active", "fingerprint": fingerprint, "loaded": False}
        doc["active"].append(t)
        _log(doc, holder, "take", take=t["id"], die=die, config=cfg, scope=scope, purpose=t["purpose"])
        made.update(t)
    json_store.mutate_json(path(), mutate, default=_empty())
    return made


def release(take_id: str, by: str, is_admin: bool, reason: str = "") -> dict:
    """Release a take: its holder or an administrator.  ``TakeError`` 404 unknown, 403 for anybody else."""
    out: dict = {}

    def mutate(doc):
        for k, v in _empty().items():
            doc.setdefault(k, v)
        t = next((x for x in doc["active"] if x.get("id") == take_id), None)
        if t is None:
            raise TakeError("not_found", "No such active take.", status=404)
        if t.get("holder") != by and not is_admin:
            raise TakeError("not_holder", "Only the holder or an administrator releases a take.", status=403)
        doc["active"] = [x for x in doc["active"] if x.get("id") != take_id]
        t = {**t, "status": "released", "released_at": _now(), "released_by": by, "release_reason": " ".join(str(reason or "").split())[:200]}
        doc["closed"] = (doc.get("closed") or []) + [t]
        del doc["closed"][:-KEEP_CLOSED]
        _log(doc, by, "release" if t["holder"] == by else "admin_release", take=take_id, die=t["die"], config=t["config"], reason=t["release_reason"])
        out.update(t)
    json_store.mutate_json(path(), mutate, default=_empty())
    return out


def audit(action: str, by: str, **detail: Any) -> None:
    """One row in the registry's audit trail."""
    def mutate(doc):
        for k, v in _empty().items():
            doc.setdefault(k, v)
        _log(doc, by, action, **detail)
    json_store.mutate_json(path(), mutate, default=_empty())


def close_saved(take_id: str, by: str, summary: Optional[dict] = None) -> dict:
    """The take was written into the catalogue (promote): it leaves ``active`` with status ``saved`` and what was written."""
    out: dict = {}

    def mutate(doc):
        for k, v in _empty().items():
            doc.setdefault(k, v)
        t = next((x for x in doc["active"] if x.get("id") == take_id), None)
        if t is None:
            raise TakeError("not_found", "No such active take.", status=404)
        doc["active"] = [x for x in doc["active"] if x.get("id") != take_id]
        t = {**t, "status": "saved", "saved_at": _now(), "saved_by": by, "saved": summary or {}}
        doc["closed"] = (doc.get("closed") or []) + [t]
        del doc["closed"][:-KEEP_CLOSED]
        _log(doc, by, "promote", take=take_id, die=t["die"], config=t["config"], **(summary or {}))
        out.update(t)
    json_store.mutate_json(path(), mutate, default=_empty())
    return out


def update(take_id: str, **fields: Any) -> None:
    """Change fields of an ACTIVE take (the fingerprint after the holder's own write, the ``loaded`` mark)."""
    def mutate(doc):
        for t in doc.get("active", []):
            if t.get("id") == take_id:
                t.update(fields)
    json_store.mutate_json(path(), mutate, default=_empty())


def set_limit(email: str, n: Optional[int], by: str) -> dict:
    def mutate(doc):
        for k, v in _empty().items():
            doc.setdefault(k, v)
        if n is None or n < 1:
            doc["limits"].pop(email, None)
        else:
            doc["limits"][email] = int(n)
        _log(doc, by, "limit", account=email, limit=n)
    return json_store.mutate_json(path(), mutate, default=_empty()).get("limits", {})


def current_account() -> str:
    """The account of the running request: the verified CALLER of the request (it rides into a queued job with the copied context), else the workspace's e-mail.
    ``""`` for a script / the process."""
    from motor_ai_sim import workspace as _ws
    try:
        who = _ws.caller()
        if isinstance(who, dict):
            ident = str(who.get("id") or "").strip().lower()
            if ident and ident not in ("admin", "anonymous", "anon"):
                return ident
    except Exception:                                       # noqa: BLE001
        pass
    try:
        return str(getattr(_ws.workspace(), "email", "") or "").strip().lower()
    except Exception:                                       # noqa: BLE001
        return ""


def system_write_refusal_info(die: str, cfg: Optional[str]) -> Optional[dict]:
    """Why a SYSTEM write into the shared catalogue for this motor is refused, or None: a result filed by a solve (``duty_results.record``) and the die sync of a live
    geometry edit.  They run inside a request, but not through ``_require_die_write``, so they cannot carry the take id: the ACCOUNT is checked
    (:func:`current_account`).  A motor held by another account is refused (``held_by``); where a take is required (``MOTRES_TAKE_ENFORCE=all`` or ``settings.enforce``
    = all) a motor nobody holds is refused unless it is a new motor nothing is attached to (``take_required``).  The caller skips the write and SAYS so
    (``run_recording.note_not_recorded``); a solve is never failed by it."""
    import os
    ident = current_account()
    where = "%s / %s" % (die, cfg) if cfg else str(die)
    held = covering_all(die, cfg)
    if held:
        mine = take_of_request()                              # the take THIS request carries the id of
        if mine is not None and any(t.get("id") == mine["id"] for t in held):
            return None                                       # only the request that carries the id files into that take
        other = held[0]
        return {"code": "held_by", "holder": other.get("holder"), "label": other.get("label") or "", "purpose": other.get("purpose") or "", "motor": where,
                "message": "Result not stored: %s is held by %s%s - send its X-Take-Id." % (where, other.get("holder"), (" [%s]" % other["label"]) if other.get("label") else "")}
    enforced = os.environ.get("MOTRES_TAKE_ENFORCE", "").strip().lower() == "all" or setting("enforce", "agents") == "all"
    if enforced:
        from motor_ai_sim.routes import family as _fam
        if not _fam._is_free_new_motor(die, ident):
            return {"code": "take_required", "holder": None, "label": "", "purpose": "", "motor": where,
                    "message": "Result not stored: take the motor first (%s)." % where}
    return None


def system_write_refusal(die: str, cfg: Optional[str]) -> Optional[str]:
    """The short text of :func:`system_write_refusal_info` (None when the write is allowed)."""
    info = system_write_refusal_info(die, cfg)
    return None if info is None else ("held_by %s (%s)" % (info["holder"], info["purpose"] or "no purpose") if info["code"] == "held_by" else "take_required")


# ── the TAKE LAYER: which take a request works in, and where the holder's working copy lives (owner 2026-11-30) ──────────────────────────────────────────────────────
#
# Until the save, the catalogue and everything that reads it must look as before the take.  The holder's results are therefore filed into a LAYER of his own,
# ``<shared root>/takes/<take id>/``, which only the holder's requests read on top of the catalogue - the same mechanism as a non-admin's workspace layer
# (``duty_results`` reads the layers deepest first, the top one wins).  The layer is keyed by the TAKE ID, not by the account: two sessions of one account hold
# two takes and work in two layers.

import contextvars as _cv

_REQ_TAKE_ID: "_cv.ContextVar[str]" = _cv.ContextVar("motor_ai_sim_request_take_id", default="")


def set_request_take_id(value: str) -> "_cv.Token":
    return _REQ_TAKE_ID.set(str(value or "").strip())


def reset_request_take_id(token) -> None:
    try:
        _REQ_TAKE_ID.reset(token)
    except ValueError:
        _REQ_TAKE_ID.set("")


class TakeContextMiddleware:
    """Reads ``X-Take-Id`` once per request into a ContextVar (it rides into a queued job with the copied context, like the caller and the workspace)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        tid = ""
        for k, v in scope.get("headers") or []:
            if k.lower() == b"x-take-id":
                tid = v.decode("latin-1").strip()
                break
        token = set_request_take_id(tid)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_request_take_id(token)


def take_of_request() -> Optional[dict]:
    """The take this request works in: ONLY the one named by ``X-Take-Id``, and only when it is an ACTIVE take held by the caller's account.  No header, an unknown id
    or somebody else's id: no take - the request reads and writes exactly as if the account held nothing (the catalogue view; a write then meets the take guard).
    Never "the account's only take": the owner's own editor and every sandbox session are the SAME account, and a request that does not carry the id must not
    work inside another session's layer."""
    ident = current_account()
    tid = _REQ_TAKE_ID.get()
    if not ident or not tid:
        return None
    return next((t for t in active() if t.get("holder") == ident and t.get("id") == tid), None)


def covers(t: dict, die: str, cfg: Optional[str]) -> bool:
    return _covers(t, str(die), None if cfg is None else str(cfg))


def layer_dir(take_id: str) -> Path:
    from motor_ai_sim import workspace as _ws
    return Path(str(_ws.shared_root())) / "takes" / str(take_id)


def ledger_path(take_id: str) -> Path:
    """The holder's working copy of the result ledger (same file format as the catalogue's ``.duty_results.json``)."""
    return layer_dir(take_id) / ".duty_results.json"


def discard_layer(take_id: str) -> bool:
    """Drop the layer of a take (``takes/<id>/`` only: the catalogue was never touched, so nothing else is needed)."""
    import shutil
    d = layer_dir(take_id)
    if d.is_dir():
        shutil.rmtree(d, ignore_errors=True)
        return True
    return False


def dies_layer_dir(take_id: str) -> Path:
    """The take layer's own ``dies/`` folder (``workspace.take_dies_dir`` reads it first)."""
    return layer_dir(take_id) / "dies"


def seed_yaml_layer(take: dict) -> int:
    """Create the holder's working copy of the die FILES at the moment of the take: every YAML document of the taken die (``die.yaml`` and all its configurations) is copied
    from the catalogue into ``takes/<id>/dies/<die>/``, with the sha256 of each file at that moment in ``takes/<id>/manifest.json`` (the baseline the save compares
    against: only a file the holder changed - or added, or removed - goes back).  The stored runs / field sidecars are NOT copied (as in a workspace copy-on-write): they stay
    readable through the catalogue and what the holder solves lands beside his copy.  Returns the number of files copied; ``0`` when the die has none.  Never raises."""
    import hashlib
    import json
    import shutil
    try:
        from motor_ai_sim import workspace as _ws
        die = str(take["die"])
        src = Path(str(_ws.shared_root())) / "dies" / die
        if not (src / "die.yaml").is_file():
            return 0
        dst = dies_layer_dir(take["id"]) / die
        dst.mkdir(parents=True, exist_ok=True)
        base: dict = {}
        n = 0
        for p in sorted(src.glob("*.yaml")):
            shutil.copy2(p, dst / p.name)
            base[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
            n += 1
        tk = layer_dir(take["id"]) / "taken" / die                     # the baseline CONTENT (the manifest holds only hashes): the report shows before / after against it
        tk.mkdir(parents=True, exist_ok=True)
        for p in sorted(src.glob("*.yaml")):
            shutil.copy2(p, tk / p.name)
        (layer_dir(take["id"]) / "manifest.json").write_text(json.dumps({"die": die, "scope": take.get("scope"), "config": take.get("config"), "baseline": base}), encoding="utf-8")
        return n
    except Exception:                                       # noqa: BLE001 - a layer that cannot be seeded is not used
        shutil.rmtree(dies_layer_dir(take["id"]), ignore_errors=True)
        return 0


def layer_manifest(take_id: str) -> dict:
    import json
    p = layer_dir(take_id) / "manifest.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except ValueError:
        return {}


def layer_changes(take_id: str) -> list:
    """What the holder changed in his copy of the die files against the baseline taken at the take: ``[{file, die, status: changed | added | removed}]``.  The save
    (and its report) goes by this list - a file the holder did not touch is never promoted."""
    import hashlib
    man = layer_manifest(take_id)
    base = man.get("baseline") or {}
    die = man.get("die") or ""
    d = dies_layer_dir(take_id) / die
    out = []
    now = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*.yaml"))} if d.is_dir() else {}
    for name, sha in now.items():
        if name not in base:
            out.append({"file": name, "die": die, "status": "added"})
        elif base[name] != sha:
            out.append({"file": name, "die": die, "status": "changed"})
    for name in base:
        if name not in now:
            out.append({"file": name, "die": die, "status": "removed"})
    return out
