"""Who may see WHICH motors of the shared catalog.

The catalog (config/dies) is one shared library; the accounts that read it are
not one audience.  Until 2026-09-02 a signed-in non-admin saw the motors that
happened to carry a passported catalog card — a marketing rule ("show only what
a visitor can actually open") standing in for an access rule, which is why the
owner's own second account could not see the two 85 mm dies.

Access is now REGISTRY data: `motors: {"all": bool, "dies": [names]}` on the
user record (motor_ai_sim.users).  Three answers:

* ``all``        — admins (role admin / ADMIN_EMAILS), any account granted
                   ``all``, and — when CATALOG_GRANT_ALL_REGISTERED is on —
                   every signed-in account.  Sees the whole catalog.
* ``granted``    — a signed-in account sees exactly its granted dies.  A new
                   account has no ``motors`` key at all and therefore sees
                   NOTHING until the vendor assigns motors to it.
* ``anonymous``  — no credentials: the public exhibit, still filtered by the
                   passport rule in routes/family.tree.  DELIBERATELY unchanged
                   here — it is the marketing landing, and the one place a
                   follow-up decision may flip (open everything to registered
                   users, or close the exhibit entirely).

CONFIGURATION-level access (owner 2026-10-15, two levels since 2026-10-16): each
configuration has its own status - ``inherit`` (default: follows the die),
``private`` (admins + accounts holding the ``"<die>/<config>"`` grant), or
``public`` (every signed-in account, even when the die is private).  A die is
visible when it is open itself OR at least one of its configurations is; then
only the visible configurations are shown.  ``config_visible`` is the one
answer, used by every route, tool and listing that can name a configuration; a
hidden configuration is indistinguishable from a non-existent one (404, not
listed, not counted).

That follow-up decision arrived on 2026-09-16, and it was "close it" — but NOT
here.  An internet-facing deployment sets ``PUBLIC_EXHIBIT=0`` and then no
anonymous request reaches this module at all: the door is one gate in
``auth.RoleGateMiddleware`` (``auth.public_exhibit`` / ``auth.anonymous_allowed``)
and it answers 401 before any route runs.  ``MODE_ANONYMOUS`` stays exactly as
it is because the workstation — where the variable is unset — still uses it, and
a second copy of the rule per route is how such rules drift apart.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Optional

from motor_ai_sim.auth import ANON_OWNER, caller_identity
from motor_ai_sim.config import DEFAULT_CONFIG_PATH
from motor_ai_sim.safe_paths import request_path

import contextlib as _contextlib
import contextvars as _contextvars

from starlette.requests import Request as _Request

#: The ``Authorization`` header of the HTTP request being served, bound by
#: :func:`config_path_gate` (it runs for EVERY route).  The workspace middleware
#: binds the caller only when multi-user layering is on; this makes the same
#: question answerable for a helper deep inside a handler on a single-user
#: install too.  ``_UNBOUND`` outside a request (a CLI, a nightly script, a
#: background thread): the configuration flag is then NOT enforced - there is
#: no caller to refuse.
_UNBOUND = object()
_REQ_AUTH: "_contextvars.ContextVar" = _contextvars.ContextVar(
    "motor_access_request_auth", default=_UNBOUND)

#: True while a STORED, permission-independent answer is being computed
#: (:func:`process_view`): the low-level readers' per-request hiding
#: (:func:`hidden_for_request`) is off, so the stored answer is the same whoever
#: happened to build it.  Every route that serves such an answer re-applies
#: :func:`config_visible` for its own caller after reading it.
_PROCESS_VIEW: "_contextvars.ContextVar" = _contextvars.ContextVar(
    "motor_access_process_view", default=False)


@_contextlib.contextmanager
def process_view():
    """Compute an answer as the PROCESS reads the catalog, not as the current caller.

    For stored answers only (``answer_store``): a view filtered for whoever built it
    must never be cached, because the next caller may hold different permissions
    (F1, pre-launch review 2026-10-20).  The caller of this context manager MUST
    filter the result per request before returning it."""
    tok = _PROCESS_VIEW.set(True)
    try:
        yield
    finally:
        _PROCESS_VIEW.reset(tok)

MODE_ALL = "all"
MODE_GRANTED = "granted"
MODE_ANONYMOUS = "anonymous"

_ENV_GRANT_ALL = "CATALOG_GRANT_ALL_REGISTERED"

VIS_PRIVATE = "private"
VIS_PUBLIC = "public"
VIS_SELECTED = "selected"
VISIBILITIES = frozenset({VIS_PRIVATE, VIS_PUBLIC, VIS_SELECTED})


def grant_all_registered() -> bool:
    """The 'later' mode the user asked to keep switchable: every REGISTERED
    account sees the whole catalog.  Read per call, so flipping the env (or a
    test monkeypatching it) takes effect without a restart.  Default OFF."""
    return os.environ.get(_ENV_GRANT_ALL, "0").strip().lower() in (
        "1", "true", "yes", "on")


def catalog_access(authorization: Optional[str] = None) -> dict:
    """`{"mode", "dies", "email", "is_admin"}` for the calling credentials.

    One identity resolution for the whole request — `is_admin` here is the same
    answer `caller_identity` gives every other route, so `can_write` and
    visibility can never drift apart.
    """
    who = None
    if not (isinstance(authorization, str) and authorization.strip()):
        # No header in hand (a helper deep in a request, an MCP tool): the
        # identity bound for THIS request is the caller - the same answer
        # ``caller_identity(header)`` gave at the door.
        try:
            from motor_ai_sim import workspace as _WS
            who = _WS.caller()
        except Exception:                           # noqa: BLE001
            who = None
        if not isinstance(who, dict):
            bound = _REQ_AUTH.get()
            if bound is not _UNBOUND:
                authorization = bound
    if not isinstance(who, dict):
        who = caller_identity(authorization)
    if who.get("is_admin"):
        return {"mode": MODE_ALL, "dies": frozenset(), "email": None,
                "is_admin": True, "configs": frozenset()}
    ident = str(who.get("id") or "")
    if not ident or ident == ANON_OWNER:
        return {"mode": MODE_ANONYMOUS, "dies": frozenset(), "email": None,
                "is_admin": False, "configs": frozenset()}
    return _granted_access(ident)


def _granted_access(ident: str) -> dict:
    """The access answer of a signed-in, non-admin account (shared by :func:`catalog_access` and :func:`access_for_email`)."""
    # Configuration grants ride with EVERY signed-in answer below: an ``all`` or
    # a grant-everyone account still sees a PRIVATE configuration only when it
    # was granted that configuration by name.
    from motor_ai_sim import users as _users
    grants = _users.get_motor_grants(ident)
    cfgs = frozenset(grants.get("configs") or [])
    if grant_all_registered():
        return {"mode": MODE_ALL, "dies": frozenset(), "email": ident,
                "is_admin": False, "configs": cfgs}
    if grants.get("all"):
        return {"mode": MODE_ALL, "dies": frozenset(), "email": ident,
                "is_admin": False, "configs": cfgs}
    return {"mode": MODE_GRANTED, "dies": frozenset(grants.get("dies") or []),
            "email": ident, "is_admin": False, "configs": cfgs}


def access_for_email(email: str) -> dict:
    """:func:`catalog_access` for a NAMED account, with no request in hand (background jobs: the activity digest asks, per
    recipient, whether that person may open a motor).  An unknown or disabled account gets NO grants (never the public-exhibit
    answer of an anonymous visitor)."""
    from motor_ai_sim import users as _users
    ident = str(email or "").strip().lower()
    rec = _users.get_user(ident) if ident else None
    if not rec or rec.get("disabled"):
        return {"mode": MODE_GRANTED, "dies": frozenset(), "email": ident or None, "is_admin": False, "configs": frozenset()}
    if str(rec.get("role") or "").lower() == "admin":
        return {"mode": MODE_ALL, "dies": frozenset(), "email": None, "is_admin": True, "configs": frozenset()}
    return _granted_access(ident)


def registered_access() -> dict:
    """:func:`catalog_access` of a signed-in account that was given NOTHING: what it sees is open to every account."""
    return {"mode": MODE_ALL if grant_all_registered() else MODE_GRANTED, "dies": frozenset(), "email": None, "is_admin": False, "configs": frozenset()}


#: What the duplicate routes answer (403) for a motor that :func:`may_be_copied` refuses.
NOT_COPIED = ("This motor was opened for you personally, so it is not copied into your space: a copy would stay after that access ends. "
              "Motors that are open to every account, and your own designs, can be copied.")


def may_be_copied(die: str, cfg: str) -> bool:
    """May the caller keep a copy of a configuration he sees?  The copy is his for good, so: his own designs and what is open to every account - not what
    he sees by something that can be taken back (a grant of the configuration, of its die or of all motors, the client list of a die).  Administrators see
    every motor by their role; the routes do not ask for them."""
    everybody = registered_access()
    return config_visible(everybody, die, cfg) and not namesake_hidden(everybody, die, cfg)


def die_open(access: dict, die: str) -> bool:
    """Is the DIE ITSELF open to this caller (not through one of its
    configurations)?

    Anonymous is allowed through here on purpose: the public exhibit is
    filtered where it is BUILT (routes/family.tree) and its per-die reads have
    always been open — closing them is the follow-up decision documented above,
    not part of the per-user grant work.  For a signed-in non-admin the answer
    is the grant, OR the die's own owner-set visibility (public / selected
    clients — see ``get_die_access`` below).
    """
    mode = access.get("mode")
    if mode in (MODE_ALL, MODE_ANONYMOUS):
        return True
    if str(die) in access.get("dies", frozenset()):
        return True
    da = get_die_access(die)
    vis = da.get("visibility")
    if vis == VIS_PUBLIC:
        return True
    if vis == VIS_SELECTED:
        email = (access.get("email") or "").strip().lower()
        return bool(email) and email in da.get("clients", ())
    return False


def may_see_die(access: dict, die: str) -> bool:
    """May THIS caller read the named die at all?

    :func:`die_open`, OR the caller can see at least one configuration of the
    die (a ``public`` configuration, or one whose ``"<die>/<cfg>"`` grant the
    caller holds — owner 2026-10-16: "keep the die private, open only L15").  A
    die opened only through its configurations shows ONLY those configurations:
    every reader that lists or opens a configuration asks
    :func:`config_visible`, where an ``inherit`` configuration needs
    ``die_open``.

    Hiding a motor in the tree is not cosmetic: the payload / datasheet /
    context routes 404 on it, and MCP tools (list_machines, check_fit) ask this
    same function.
    """
    if die_open(access, die):
        return True
    return _die_open_via_config(access, die)


def _die_open_via_config(access: dict, die: str) -> bool:
    """True when some configuration of ``die`` is open to the caller on its own
    (status ``public``, or the caller holds its grant)."""
    try:
        from motor_ai_sim.routes import family as _fam
        d = _fam._die_dir(str(die))
    except Exception:                           # noqa: BLE001 — bad name: nothing to open
        return False
    granted = access.get("configs") or frozenset()
    try:
        files = sorted(d.glob("*.yaml"))
    except OSError:
        return False
    for f in files:
        if f.name == "die.yaml":
            continue
        if config_grant_key(str(die), f.stem) in granted:
            return True
        if file_visibility(f) == CFG_PUBLIC:
            return True
    return False


# ── per-die access (public / selected clients) ───────────────────────────────
# A SECOND, ORTHOGONAL visibility rule on top of the per-user grant above: the
# grant says "this account may see its own list of dies"; this says "this die,
# regardless of who is asking, is public (any signed-in account) or shared
# with a short list of named accounts".  One admin-only store, keyed by die
# name, not duplicated per user — the owner sets it once on the die.
#
# Deliberately NOT anonymous-facing: "every signed-in user" is the whole
# promise here, same as the docstring above. The anonymous public exhibit
# stays exactly the passport-filtered set routes/family.tree already builds.
#
# Recipients are read-only: this module only ever answers "may see", nothing
# here grants write access to the owner's die (require_catalog_write is the
# separate, unaffected gate for that).

_DIE_ACCESS_FILE = Path(DEFAULT_CONFIG_PATH).parent / "die_access.json"
# Cross-process (deploy stage 2): the API writes this file (admin) and the US catalog mirror merges the public dies' entries into
# it from another process; the sidecar flock makes both read-modify-write cycles exclusive (file_lock.StoreLock, re-entrant).
from motor_ai_sim.file_lock import store_lock as _store_lock
_DA_LOCK = _store_lock(lambda: _DIE_ACCESS_FILE)


def die_access_file() -> Path:
    """The path itself, for callers (routes/family._tree_signature) that only
    need its mtime — kept as a function so tests can monkeypatch the module
    attribute and have both readers/writers and this follow along."""
    return _DIE_ACCESS_FILE


def _load_die_access() -> dict:
    try:
        with open(_DIE_ACCESS_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}
    except Exception:
        return {}          # unreadable → treat as "nothing set" (fail private)
    return d if isinstance(d, dict) else {}


def _save_die_access(d: dict) -> None:
    _DIE_ACCESS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = _DIE_ACCESS_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, ensure_ascii=False, sort_keys=True)
    tmp.replace(_DIE_ACCESS_FILE)


def normalize_die_access(raw: Optional[dict]) -> dict:
    raw = raw or {}
    vis = str(raw.get("visibility") or VIS_PRIVATE).strip().lower()
    if vis not in VISIBILITIES:
        vis = VIS_PRIVATE
    clients = raw.get("clients")
    if not isinstance(clients, (list, tuple, set)):
        clients = []
    return {"visibility": vis,
            "clients": sorted({str(c).strip().lower() for c in clients if str(c).strip()})}


def get_die_access(die: str) -> dict:
    return normalize_die_access(_load_die_access().get(str(die)))


def all_die_access() -> dict:
    """``{die_name: {"visibility", "clients"}}`` for every die that has a
    non-default entry — used by the admin list (dies with no entry are
    private by default and not worth a row of zeros in the store)."""
    return {k: normalize_die_access(v) for k, v in _load_die_access().items()}


def rename_die_access(old: str, new: str, *, dry_run: bool = False):
    """A die was renamed: its public / selected-clients entry follows.  Returns
    ``(had_entry, undo)`` - ``undo`` is ``None`` when nothing was written."""
    old, new = str(old).strip(), str(new).strip()
    with _DA_LOCK:
        store = _load_die_access()
        if old not in store:
            return False, None
        if new in store:
            raise ValueError(f"die access already has an entry for '{new}'")
        if dry_run:
            return True, None
        before = dict(store)
        store[new] = store.pop(old)
        _save_die_access(store)

    def undo() -> None:
        with _DA_LOCK:
            _save_die_access(before)
    return True, undo


def set_die_access(die: str, *, visibility: str, clients: Optional[list] = None) -> dict:
    """Replace one die's access.  Same atomic-write discipline as
    users.set_motor_grants: one writer, one lock, one file."""
    die = str(die).strip()
    entry = normalize_die_access({"visibility": visibility, "clients": clients or []})
    with _DA_LOCK:
        store = _load_die_access()
        if entry["visibility"] == VIS_PRIVATE and not entry["clients"]:
            store.pop(die, None)   # back to default — do not carry dead rows
        else:
            store[die] = entry
        _save_die_access(store)
    return get_die_access(die)


def drop_client(email: str) -> list[str]:
    """Take ``email`` out of the client list of every die (its account ended, ``account_rights``); returns those dies.  The visibility stays as set."""
    email = str(email or "").strip().lower()
    with _DA_LOCK:
        dies = sorted(die for die, entry in all_die_access().items() if email in entry["clients"])
        for die in dies:
            entry = get_die_access(die)
            set_die_access(die, visibility=entry["visibility"], clients=[c for c in entry["clients"] if c != email])
    return dies


# ── per-CONFIGURATION access (owner 2026-10-15, two levels since 2026-10-16) ─
# A configuration has its OWN access status, set beside the die's in Admin ·
# Motors access.  It lives IN the configuration file as one top-level line
# (``visibility: private|public``; no line = ``inherit``): it travels with the
# configuration (history, backups, duplicate) and there is no second store.
#
#   inherit  (no line)  follows the die: visible exactly when die_open().
#   private             admins and accounts holding the "<die>/<cfg>" grant.
#   public              every signed-in account, even when the die is Private.
#   selected            (admin view only) a private configuration with >= 1
#                       account holding its grant — the grant IS the client list.
#
#   config_visible(access, die, cfg) =
#       admin
#       OR the caller holds the "<die>/<cfg>" grant
#       OR status public
#       OR (status inherit AND die_open(access, die))
#
# Three deliberate edges:
#   * the caller's OWN workspace copy of a die is theirs (layering on, layer
#     ``workspace``): a file there is theirs, the status guards the SHARED catalog,
#     like every grant.  What the layers BEHIND the workspace hold under that name
#     is not theirs by the name alone (:func:`read_through_allowed`);
#   * the PUBLISHED (community) layer is open to every registered account, so
#     there only ``private`` hides a configuration (the route settles the die);
#   * an unreadable file is treated as PRIVATE (fail closed), a MISSING file is
#     ``inherit`` (there is nothing to hide, and the route 404s for its own reason).

CFG_INHERIT = "inherit"
CFG_PRIVATE = "private"
CFG_PUBLIC = "public"
CFG_STATUSES = (CFG_INHERIT, CFG_PRIVATE, CFG_PUBLIC)
#: The admin-facing fourth status: ``private`` + at least one account holding the grant.
CFG_SELECTED = "selected"

_CFG_VIS_RE = None
#: path -> (mtime_ns, size, status); a stat per lookup, a read only when the
#: file changed (a duty save rewrites the file, so it re-reads then).
_CFG_VIS_CACHE: dict = {}
_CFG_VIS_LOCK = threading.Lock()


def _scan_visibility(text: str) -> str:
    """The top-level ``visibility:`` scalar of a configuration document:
    ``"private"`` | ``"public"`` | ``"inherit"`` (no line, or a value that is
    neither - never read as more open than the die).

    A line scan, not a YAML parse: configuration files carry every duty and its
    saved results (megabytes), and this runs for every row of every tree
    request.  Only an UNINDENTED ``visibility:`` line counts, so a nested key of
    that name (a duty, a result) can never flip it.
    """
    global _CFG_VIS_RE
    if _CFG_VIS_RE is None:
        import re
        _CFG_VIS_RE = re.compile(r"^visibility[ \t]*:[ \t]*['\"]?([A-Za-z_-]*)",
                                 re.MULTILINE)
    # a leading BOM is not part of the first line (else "\ufeffvisibility: private" would read as no line)
    m = _CFG_VIS_RE.search(text[1:] if text.startswith("\ufeff") else text)
    if not m:
        return CFG_INHERIT
    v = m.group(1).strip().lower()
    if v == CFG_PRIVATE:
        return CFG_PRIVATE
    if v == CFG_PUBLIC:
        return CFG_PUBLIC
    return CFG_INHERIT


def file_visibility(path) -> str:
    """The stored status of one configuration FILE (cached by mtime)."""
    p = Path(str(path))
    try:
        st = p.stat()
    except FileNotFoundError:
        return CFG_INHERIT
    except OSError:
        return CFG_PRIVATE                    # cannot tell -> hide
    key = str(p)
    with _CFG_VIS_LOCK:
        hit = _CFG_VIS_CACHE.get(key)
        if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
    try:
        vis = _scan_visibility(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return CFG_PRIVATE
    with _CFG_VIS_LOCK:
        if len(_CFG_VIS_CACHE) > 4096:
            _CFG_VIS_CACHE.clear()
        _CFG_VIS_CACHE[key] = (st.st_mtime_ns, st.st_size, vis)
    return vis


def _die_layer_of(die: str, layer: Optional[str] = None) -> str:
    """The catalog layer ``die`` is read from, for the access rule: ``shared``
    whenever multi-user layering is off (there is one catalog, and it is the
    shared one), else ``layer`` when the caller knows it, else what the caller's
    catalog resolves the name to."""
    try:
        from motor_ai_sim.routes import family as _fam
        from motor_ai_sim import workspace as _WS
        if not _fam._ws_layering():
            return _WS.LAYER_SHARED
        if layer:
            return str(layer)
        return str(_fam._die_layer(str(die)))
    except Exception:                           # noqa: BLE001 — cannot tell: the strict rule
        return "shared"


def _own_workspace_die(die: str) -> bool:
    """True when ``die`` resolves into the CALLER'S OWN workspace (layering on)."""
    return _die_layer_of(die) == "workspace"


def config_visibility(die: str, cfg: str) -> str:
    """The stored status of ``<die>/<cfg>`` (``inherit`` | ``private`` |
    ``public``) as the CURRENT caller's catalog resolves it.  Not an access
    decision - :func:`config_visible` is."""
    try:
        from motor_ai_sim.routes import family as _fam
        path = _fam._cfg_file(str(die), str(cfg))
    except Exception:                           # noqa: BLE001 — bad name: nothing to hide
        return CFG_INHERIT
    return file_visibility(path)


def config_grant_key(die: str, cfg: str) -> str:
    return f"{die}/{cfg}"


def config_visible(access: dict, die: str, cfg: Optional[str], path=None, *,
                   layer: Optional[str] = None, _die_open_memo: Optional[dict] = None) -> bool:
    """THE configuration access rule - every reader that lists, counts or opens a
    configuration asks this (directly or through the wrappers below).

    ``cfg`` falsy = the question is about the die only (:func:`may_see_die`).
    ``path`` = the configuration file when the caller already holds it (the tree
    walks every file once); ``layer`` = the die's catalog layer when the caller
    already knows it (a listing over ``_iter_die_entries``).
    """
    if not cfg:
        return may_see_die(access, die)
    if access.get("is_admin"):
        return True
    lay = _die_layer_of(die, layer)
    if lay == "shared" and _cfg_archived(die, cfg):
        return False                            # an archived (or unknown) SHARED configuration reads exactly like a missing one
    if lay == "workspace":
        if _own_workspace_file(die, cfg, path):
            return True                         # the caller's own copy is theirs
        # no copy here: the name can only mean what the layers behind hold
        return all(config_visible(access, d, cfg, p, layer=l) for d, p, l in _config_behind(die, cfg))
    if config_grant_key(str(die), str(cfg)) in (access.get("configs") or frozenset()):
        return True
    status = file_visibility(path) if path is not None else config_visibility(die, cfg)
    if status == CFG_PRIVATE:
        return False
    if status == CFG_PUBLIC or lay == "published":
        return True
    # inherit: exactly when the die itself is open to the caller
    if _die_open_memo is not None:
        hit = _die_open_memo.get(str(die))
        if hit is None:
            hit = _die_open_memo[str(die)] = die_open(access, die)
        return hit
    return die_open(access, die)


def _cfg_archived(die: str, cfg: Optional[str], *, admin: bool = False) -> bool:
    """Is the SHARED configuration ``<die>/<cfg>`` archived (``config_archive``)?  Callers ask only for the shared layer: the
    archive never touches a workspace or published copy.  FAIL CLOSED for readers: an unknown state (a damaged store) counts as
    archived - except for an ``admin`` listing, which keeps showing everything so the admin can see and restore it."""
    from motor_ai_sim import config_archive as _CA
    st = _CA.state(str(die), str(cfg) if cfg else None)
    return st == _CA.ARCHIVED or (st == _CA.UNKNOWN and not admin)


def _own_workspace_file(die: str, cfg: str, path=None) -> bool:
    try:
        from motor_ai_sim.routes import family as _fam
        return Path(str(path) if path is not None else _fam._dies_dir() / str(die) / f"{cfg}.yaml").is_file()
    except Exception:                           # noqa: BLE001 - bad name: nothing of theirs
        return False


def _config_behind(die: str, cfg: str) -> list:
    """``[(die as that layer addresses it, file, layer)]``: the configuration files the layers BEHIND the caller's workspace
    hold under this name.  The shared die of the plain name counts even when the caller's catalog does not resolve it,
    because the shared result ledgers are keyed by that name all the same."""
    try:
        from motor_ai_sim import workspace as _WS
        from motor_ai_sim.routes import family as _fam
        out = []
        src = _WS.source_die_dir(str(die))
        if src is not None:
            out.append((str(die), Path(str(src)) / f"{cfg}.yaml", str(_fam._classify_die_dir(Path(str(src)))[0])))
        plain = _WS.split_published_label(str(die))[0]
        shared = Path(str(_WS.shared_root())) / "dies" / plain / f"{cfg}.yaml"
        if all(row[1] != shared for row in out):
            out.append((plain, shared, _WS.LAYER_SHARED))
        return [row for row in out if row[1].is_file()]
    except Exception:                           # noqa: BLE001 - a bad name holds nothing
        return []


def _reads_as_process() -> bool:
    """No caller to refuse: a CLI, a bare background thread, or a stored answer filtered per request afterwards."""
    return _PROCESS_VIEW.get() or not request_is_bound()


def read_through_allowed(die: str, cfg: str, access: Optional[dict] = None) -> bool:
    """May the current caller read what the layers behind their workspace STORE for ``<die>/<cfg>`` (results, fields, run
    sidecars)?  Those stores are keyed by name, so the workspace's own copy of that name proves nothing: only a configuration
    behind it that the caller may see opens them.  A die the caller reads straight from a shared layer has passed the ordinary
    gate already (``config_visible``)."""
    if _reads_as_process():
        return True
    acc = access if access is not None else catalog_access(None)
    if acc.get("is_admin") or _die_layer_of(str(die)) != "workspace":
        return True
    behind = _config_behind(str(die), str(cfg))
    return bool(behind) and all(config_visible(acc, d, str(cfg), p, layer=l) for d, p, l in behind)


def namesake_hidden(access: dict, die: str, cfg: str) -> bool:
    """Does a layer behind the caller's workspace hold a configuration of this name that the caller may not see?"""
    if access.get("is_admin") or _die_layer_of(str(die)) != "workspace":
        return False
    return not all(config_visible(access, d, str(cfg), p, layer=l) for d, p, l in _config_behind(str(die), str(cfg)))


def config_index() -> dict:
    """``{casefolded "<die> <config>": (die, config, path, layer)}`` of every
    configuration in the catalog the caller reads.  How a catalog CARD - which is
    tied to its machine only by that name - finds the configuration it describes."""
    out: dict = {}
    try:
        from motor_ai_sim.routes import family as _fam
        for e in _fam._iter_die_entries():
            die = str(e["name"])
            for f in Path(str(e["dir"])).glob("*.yaml"):
                if f.name == "die.yaml":
                    continue
                out.setdefault(f"{die} {f.stem}".casefold(),
                               (die, f.stem, f, str(e.get("layer") or "")))
    except Exception:                           # noqa: BLE001 - a listing, never fatal
        pass
    return out


def private_config_index() -> dict:
    """``{casefolded "<die> <config>": (die, config)}`` of every PRIVATE
    configuration in the catalog the caller reads (the caller's own workspace
    copies excluded)."""
    out: dict = {}
    for k, (die, cfg, path, layer) in config_index().items():
        if _die_layer_of(die, layer) == "workspace":
            continue
        if file_visibility(path) == CFG_PRIVATE:
            out[k] = (die, cfg)
    return out


def hidden_config_names(access: dict) -> set:
    """Casefolded ``"<die> <config>"`` names of every configuration the caller
    may NOT see (empty for admins)."""
    if access.get("is_admin"):
        return set()
    memo: dict = {}
    hidden = {k for k, (die, cfg, path, layer) in config_index().items()
              if not config_visible(access, die, cfg, path, layer=layer, _die_open_memo=memo)}
    return hidden | _hidden_behind_workspace(access)


def _hidden_behind_workspace(access: dict) -> set:
    """The same names for a die the caller has a workspace copy of: the copy holds only what it may see, and a catalog card
    names the configuration behind it."""
    out: set = set()
    try:
        from motor_ai_sim import workspace as _WS
        from motor_ai_sim.routes import family as _fam
        for e in _fam._iter_die_entries():
            die = str(e["name"])
            src = _WS.source_die_dir(die) if str(e.get("layer") or "") == "workspace" else None
            if src is None:
                continue
            for f in Path(str(src)).glob("*.yaml"):
                if f.name != "die.yaml" and not config_visible(
                        access, die, f.stem, f, layer=str(_fam._classify_die_dir(Path(str(src)))[0])):
                    out.add(f"{die} {f.stem}".casefold())
    except Exception:                           # noqa: BLE001 - a listing, never fatal
        pass
    return out


def drop_private_config_cards(cards: list, access: dict) -> list:
    """The catalog cards whose configuration the caller may see: a card named
    ``"<die> <config>"`` (or carrying ``die`` + ``config``) for a configuration
    :func:`config_visible` refuses is dropped.  Admins keep everything; a card
    that names no configuration of the catalog is left to the caller's own rule."""
    if access.get("is_admin") or not cards:
        return cards                             # an admin reads every card, an archived configuration's too (direct links)
    cards = _drop_archived_cards(cards)          # an archived configuration has no card (owner 2026-11-22)
    hidden = hidden_config_names(access)
    if not hidden:
        return cards
    keep = []
    for m in cards:
        name = str(m.get("name") or "").strip().casefold()
        if name in hidden:
            continue
        if m.get("die") and m.get("config") and \
                f"{m.get('die')} {m.get('config')}".casefold() in hidden:
            continue
        keep.append(m)
    return keep


def _drop_archived_cards(cards: list, *, admin: bool = False) -> list:
    """The cards whose configuration is not archived.  The archive is of the SHARED catalog only (round 3 of #820): a card is
    dropped only when its die resolves, for this caller, to the shared layer - a workspace or published namesake keeps its
    card.  A damaged archive store: no card of a shared die for a non-admin (fail closed), every card for an admin."""
    from motor_ai_sim import config_archive as _CA
    try:
        keys = _CA.archived_keys()
        damaged = False
    except _CA.ArchiveUnavailable:
        if admin:
            return cards
        keys, damaged = frozenset(), True
    if not keys and not damaged:
        return cards
    layer: dict = {}

    def shared(die: Optional[str]) -> bool:
        if not die:
            return False
        if die not in layer:
            layer[die] = _die_layer_of(str(die)) == "shared"
        return layer[die]
    index: dict = {}
    if damaged:
        try:
            from motor_ai_sim.routes import catalog as _cat
            index = _cat._machine_die_index()
        except Exception:                       # noqa: BLE001 - cannot tie a card to a die: it names no shared die
            index = {}
    by_name = {k.replace("/", " ", 1).casefold(): k.partition("/")[0] for k in keys}
    keep = []
    for m in cards:
        name = str(m.get("name") or "").strip().casefold()
        if damaged:
            if shared(m.get("die") or index.get(name)):
                continue
        elif name in by_name and shared(by_name[name]):
            continue
        elif m.get("die") and m.get("config") and f"{m.get('die')}/{m.get('config')}" in keys and shared(m.get("die")):
            continue
        keep.append(m)
    return keep


def may_see_config(access: dict, die: str, cfg: Optional[str]) -> bool:
    """May THIS caller read configuration ``cfg`` of ``die``?

    :func:`may_see_die` AND :func:`config_visible`.  For a shared die the second
    implies the first; the first keeps the die-level answer for the other layers
    exactly what it was.  Anonymous callers never hold a grant, so a private
    configuration is hidden from the public exhibit too.
    """
    if not may_see_die(access, die):
        return False
    if not cfg:
        return True
    # What this question opens is often keyed by the name in a shared store (a built 3-D model, a catalog card), so a
    # workspace copy under the name of a configuration hidden from the caller does not answer it.
    return config_visible(access, die, cfg) and not namesake_hidden(access, die, cfg)


def config_allowed(access: dict, die: str, cfg: Optional[str]) -> bool:
    """:func:`config_visible` for a caller that has settled the die question
    itself - the published (community) layer is open to every registered
    account, so ``may_see_die`` would be the wrong question there (and there
    only ``private`` hides a configuration).  For a shared die an ``inherit``
    configuration still needs the die itself open: a die visible only through
    ANOTHER configuration does not open its siblings."""
    return not cfg or config_visible(access, die, cfg)


def may_see_config_file(access: dict, die: str, cfg: str, path,
                        layer: Optional[str] = None) -> bool:
    """:func:`config_visible` for a caller that already holds the file ``path``
    (and, in a listing, the die's ``layer``).  Every LISTING asks this, so an archived configuration is left out of it for
    everybody, admins too (they reach it through its direct link and the die view's Archived group).  Only a SHARED-layer
    configuration is ever archived; while the store is damaged an admin's listing keeps everything (recovery)."""
    if cfg and _die_layer_of(die, layer) == "shared" and _cfg_archived(die, cfg, admin=bool(access.get("is_admin"))):
        return False
    return config_visible(access, die, cfg, path, layer=layer)


def require_config(die: str, cfg: Optional[str], authorization: Optional[str] = None,
                   *, access: Optional[dict] = None) -> dict:
    """404 unless the caller may read ``<die>/<cfg>`` — the SAME message a
    non-existent configuration of a visible die would get ("not found"), so a
    hidden configuration is not an oracle.  Returns the access dict."""
    from fastapi import HTTPException
    acc = access if access is not None else catalog_access(authorization)
    if cfg and not may_see_config(acc, die, cfg):
        raise HTTPException(404, detail=f"configuration not found: {cfg}.yaml")
    return acc


def set_config_visibility(die: str, cfg: str, visibility: str) -> str:
    """Write the status onto the configuration file (admin routes only):
    ``inherit`` | ``private`` | ``public``.

    A text-level edit of the single top-level line: the file is NOT re-dumped,
    so nothing else in it (key order, comments, saved results, line endings,
    BOM) is touched.  ``inherit`` removes the line (the default); ``private`` /
    ``public`` add or rewrite it.
    """
    from fastapi import HTTPException
    vis = str(visibility).strip().lower()
    if vis not in CFG_STATUSES:
        raise HTTPException(422, detail=f"status must be one of {list(CFG_STATUSES)}")
    from motor_ai_sim.routes import family as _fam
    # The file the (admin) caller READS is the one edited: an admin resolves the
    # curated shared catalog first, so this is the shared configuration.
    path = _fam._cfg_file(str(die), str(cfg))
    if not path.is_file():
        raise HTTPException(404, detail=f"configuration not found: {cfg}.yaml")
    import re
    raw = path.read_bytes()                       # bytes: the file's own line endings / BOM survive untouched
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    raw = raw[len(bom):]                          # (a line right after the BOM is a first line too)
    pat = re.compile(rb"^visibility[ \t]*:[^\r\n]*(?:\r?\n|$)", re.MULTILINE)
    raw = pat.sub(b"", raw)
    if vis != CFG_INHERIT:
        nl = b"\r\n" if b"\r\n" in raw[:4096] else b"\n"
        # the key goes first so it is easy to find (after a BOM, when the file has one)
        raw = b"visibility: " + vis.encode("ascii") + nl + raw
    raw = bom + raw
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_bytes(raw)
        tmp.replace(path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise HTTPException(409, detail=(
            f"the configuration file is not writable here ({exc.__class__.__name__}: {path}) - "
            f"set the single line `visibility: {vis}` at the top of it on the server"
            if vis != CFG_INHERIT else
            f"the configuration file is not writable here ({exc.__class__.__name__}: {path}) - "
            "remove the single `visibility:` line at the top of it on the server"))
    return vis


# ── the safety net: one dependency over EVERY route ──────────────────────────
# Routes that name a configuration in the PATH or the QUERY (``/payload/{die}/
# {cfg}``, ``?die=&config=``) are gated here once, before the handler runs, so a
# route added tomorrow cannot forget the rule.  Routes whose natural answer for a
# missing configuration is NOT a 404 (an empty 200, a different text) must give
# the same answer for a hidden one, so they gate themselves, in-route, with that
# route's own "missing" behaviour, and are listed in ``SELF_GATED_PREFIXES``.
# Body-addressed routes (``POST /duty`` ...) are gated in-route too.
SELF_GATED_PREFIXES = (
    "/api/controller",      # empty settings / point, like a missing configuration
    "/api/bearings",        # has_bearings:false, like a missing configuration
    "/api/propellers",      # its own 404 text / the cooling-options listing
    "/api/system",          # status "unknown", like a missing configuration
    "/api/model3d",         # "No 3D model for this motor."
    "/api/family/history/",  # an empty snapshot list, like a missing configuration
    "/api/production",      # production module gates itself (members, NDA gate)
    "/api/motor-tests",     # Tests: the production membership + NDA gate, in-route (motor_tests.access)
)
#: …and these single routes (their natural "missing" answer is a 200 with a reason).
SELF_GATED_SUFFIXES = ("/part_materials",)


_PROJECT_MOTOR_READ = re.compile(r"/api/projects/[^/]+/motors/(?:view|field|report|points|tests|sim|sim/run)")


def _project_motor_route(path: str) -> bool:
    """A project motor's read-only routes.  ``development.motors`` gates them (project membership, then the ordinary
    configuration gate on the LINKED motor) and answers a hidden motor exactly like one the project does not have; a
    refusal here would name the configuration and so tell the two apart."""
    return _PROJECT_MOTOR_READ.fullmatch(path) is not None


def request_is_bound() -> bool:
    """Is there a request / tool caller to refuse?  (False in a CLI or a bare
    background thread - those read the catalog as the process, not as a user.)"""
    try:
        from motor_ai_sim import workspace as _WS
        if isinstance(_WS.caller(), dict):
            return True
    except Exception:                               # noqa: BLE001
        pass
    return _REQ_AUTH.get() is not _UNBOUND


def hidden_for_request(die: str, cfg: Optional[str]) -> bool:
    """True when the CURRENT request's caller must not read ``<die>/<cfg>``
    (:func:`config_visible` refuses it).

    The check the low-level readers (``family.config_doc``, ``duty_results.get``)
    make, so every solve / report / controller route that reaches a configuration
    by name through them is covered without each one knowing the rule.  Cheap
    path first: a ``public`` configuration costs one cached file stat.
    """
    if not cfg or not request_is_bound() or _PROCESS_VIEW.get():
        return False
    if _die_layer_of(str(die)) == "shared" and _cfg_archived(die, cfg):   # BEFORE the public shortcut
        return not catalog_access(None).get("is_admin")
    if config_visibility(str(die), str(cfg)) == CFG_PUBLIC:
        return False
    return not config_visible(catalog_access(None), str(die), str(cfg))


async def config_path_gate(request: _Request) -> None:
    """FastAPI dependency (``FastAPI(dependencies=[Depends(...)])``): binds the
    request's credentials for :func:`catalog_access`, then refuses a path / query
    that names a configuration the caller may not see."""
    _REQ_AUTH.set(request.headers.get("authorization"))
    pp = request.path_params or {}
    qp = request.query_params
    if request.method not in ("GET", "HEAD") or not (
            (pp.get("die") or qp.get("die"))
            and (pp.get("cfg") or pp.get("config") or qp.get("cfg") or qp.get("config"))):
        return
    from starlette.concurrency import run_in_threadpool
    await run_in_threadpool(_config_path_check, request)


def _config_path_check(request) -> None:
    pp = request.path_params or {}
    qp = request.query_params
    die = pp.get("die") or qp.get("die")
    cfg = pp.get("cfg") or pp.get("config") or qp.get("cfg") or qp.get("config")
    if not die or not cfg:
        return
    # READS only.  A write names the configuration to CHANGE it: it is gated in
    # the route (``family._require_die_write``) AFTER the route's own auth
    # dependencies, so a refusal there reads exactly like the one a missing
    # configuration gets (403 before 404 for a non-admin).
    if request.method not in ("GET", "HEAD"):
        return
    path = request_path(request)
    if path.startswith(SELF_GATED_PREFIXES) or path.endswith(SELF_GATED_SUFFIXES) or _project_motor_route(path):
        return
    from fastapi import HTTPException
    acc = catalog_access(request.headers.get("authorization"))
    # (a published die is open to every registered account - config_allowed knows the layer)
    if config_allowed(acc, str(die), str(cfg)):
        return
    if path.startswith("/api/family/config/"):
        raise HTTPException(404, detail=f"configuration '{die}/{cfg}' not found")
    raise HTTPException(404, detail=f"configuration not found: {cfg}.yaml")
