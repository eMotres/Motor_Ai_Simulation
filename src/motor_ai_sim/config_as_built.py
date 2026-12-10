"""AS BUILT - read only: ONE configuration of a die that has been built (owner: a built configuration becomes an archive-like
variant that stays VISIBLE and can be looked at, but is never changed again).

* The state lives in ONE sidecar file of the object registry (``<registry root>/config_as_built.json``, the folder of
  ``config_archive.store_path``; override ``MOTRES_OBJECT_REGISTRY_ROOT``), keyed ``<die>/<configuration>``::

      {"version": 1, "configs": {"<die>/<cfg>": {"since", "by", "reason"}},
       "history": [{"key", "action": "set" | "clear", "by", "at", "reason"}]}

  every change writes its history row in the SAME write (``_mutate``), plus the admin audit (the route).
* Admin only, reversible (set / clear), a reason is required; SHARED-catalog configurations only; allowed while a project
  or a Production record links it (that is the normal case: the motor was built for them).
* VISIBILITY IS UNCHANGED: nothing here is asked by ``motor_access`` or by a listing filter.  The views only carry the flag
  (:func:`view`).
* THE WRITE GUARD: ``routes.family._save_yaml`` (the one writer of die / configuration files) refuses a configuration file
  of an as-built configuration (:func:`refuse`, 409 ``config_as_built``) and a die sheet write that would change the build
  signature of one (``would_alter_as_built``); the writers that do not pass that seam ask :func:`is_as_built` themselves
  (rename / move / delete, the result ledgers, the stored fields, a take and its save).  ONE bypass: :func:`writes_allowed`,
  used by this module's own route and by a die rename (whose keys follow, :func:`publish_step` / :func:`rename_step`).
* FAIL CLOSED: a damaged store makes EVERY configuration count as as built for the write guard (every change of the shared
  catalogue is refused until it is repaired) and is never overwritten (its history must survive).
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from motor_ai_sim import json_store

log = logging.getLogger(__name__)

REASON_MAX = 200
HISTORY_MAX = 2000
CODE = "config_as_built"
CODE_SHEET = "would_alter_as_built"

_CACHE: Dict[str, Any] = {"sig": None, "doc": None}


def store_path() -> Path:
    from motor_ai_sim.display_state import registry_root
    return registry_root() / "config_as_built.json"


def _marker() -> Path:
    """Written the first time a configuration is marked (before the store): its presence says this catalogue HAS used the protection, so a missing
    store is a LOSS (fail closed), never a first start (review of #1151, P1-6).  Removing it is the administrator's explicit recovery."""
    return store_path().with_name("config_as_built.initialised")


def _lost_store() -> "AsBuiltUnavailable":
    return AsBuiltUnavailable("config_as_built.json is missing although this catalogue has marked configurations as built (%s exists): the protection "
                              "state was lost; restore the file from backup, or - to accept an empty state - remove that marker file" % _marker().name)


def _empty() -> Dict[str, Any]:
    return {"version": 1, "configs": {}, "history": []}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def key(die: str, cfg: str) -> str:
    if not die or not cfg:
        raise ValueError("die and configuration required")
    return f"{die}/{cfg}"


class AsBuiltUnavailable(Exception):
    """The store exists but cannot be read (damaged, wrong shape, unreadable).  FAIL CLOSED: every configuration counts as as
    built for the write guard, and nothing is written into the store until it is repaired."""


def _validate(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("configs"), dict) \
            or not isinstance(data.get("history"), list):
        raise AsBuiltUnavailable("config_as_built.json has the wrong shape")
    for k, v in data["configs"].items():
        d, _sep, c = str(k).partition("/")
        if not isinstance(k, str) or not d or not c or not isinstance(v, dict) \
                or not all(isinstance(v.get(f), str) for f in ("since", "by", "reason")):
            raise AsBuiltUnavailable("config_as_built.json has a malformed entry")
    for h in data["history"]:
        if not isinstance(h, dict) or not isinstance(h.get("key"), str) or h.get("action") not in ("set", "clear"):
            raise AsBuiltUnavailable("config_as_built.json has a malformed history row")
    return data


def load() -> Dict[str, Any]:
    """The store; an ABSENT file is an empty store, a damaged one raises :class:`AsBuiltUnavailable`."""
    path = store_path()
    if not path.exists():
        if _marker().exists():
            raise _lost_store()
        return _empty()
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw) if raw.strip() else None
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise AsBuiltUnavailable(f"config_as_built.json unreadable: {exc}") from exc
    if data is None:
        raise AsBuiltUnavailable("config_as_built.json is empty")
    return _validate(data)


def _configs() -> Dict[str, Dict[str, str]]:
    """``{key: record}``, read once per change of the file.  ``{}`` without a store (one stat: the guard costs nothing on a
    catalogue that never used this); raises :class:`AsBuiltUnavailable` for a damaged one."""
    path = store_path()
    try:
        st = path.stat()
        sig = (str(path), st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        if _marker().exists():
            raise _lost_store()
        return {}
    except OSError as exc:
        raise AsBuiltUnavailable(f"config_as_built.json not reachable: {exc}") from exc
    if _CACHE["sig"] != sig:
        try:
            doc: Any = dict(load().get("configs") or {})
        except AsBuiltUnavailable as exc:
            doc = exc
        _CACHE.update(sig=sig, doc=doc)
    if isinstance(_CACHE["doc"], AsBuiltUnavailable):
        raise _CACHE["doc"]
    return _CACHE["doc"]


def _same(a: Any, b: Any) -> bool:
    from motor_ai_sim import config_archive as _CA
    return _CA.same_name(a, b)


def _find(configs: Dict[str, Any], die: str, cfg: str) -> Optional[str]:
    k = f"{die}/{cfg}"
    if k in configs:
        return k
    for x in configs:
        d, _sep, c = x.partition("/")
        if _same(d, die) and _same(c, cfg):
            return x
    return None


def record(die: str, cfg: Optional[str]) -> Optional[Dict[str, str]]:
    """The stored record of ``<die>/<cfg>`` (``{since, by, reason}``) or None.  Raises :class:`AsBuiltUnavailable`."""
    if not die or not cfg:
        return None
    configs = _configs()
    if not configs:
        return None
    hit = _find(configs, str(die), str(cfg))
    return dict(configs[hit]) if hit else None


def is_as_built(die: str, cfg: Optional[str]) -> bool:
    """True when ``<die>/<cfg>`` is as built OR its state is unknown (damaged store: FAIL CLOSED for the write guard)."""
    try:
        return record(die, cfg) is not None
    except AsBuiltUnavailable as exc:
        log.error("config as-built store unavailable (%s): every shared configuration is read only until it is repaired", exc)
        return bool(die and cfg)


def configs_of(die: str) -> List[str]:
    """The as-built configuration names of ``die``.  Raises :class:`AsBuiltUnavailable` (the caller decides; the sheet guard
    refuses)."""
    out = []
    for k in _configs():
        d, _sep, c = k.partition("/")
        if _same(d, die):
            out.append(c)
    return sorted(out)


def view(die: str, cfg: Optional[str], *, full: bool) -> Optional[Dict[str, Any]]:
    """What a listing / card / header carries: ``None`` (not as built), ``{"since"}`` for a viewer, ``{"since", "by",
    "reason"}`` for an editor; ``{"since": None, "unknown": True}`` while the store cannot be read.  Never raises."""
    try:
        rec = record(die, cfg)
    except AsBuiltUnavailable:
        return {"since": None, "unknown": True}
    except Exception:                                       # noqa: BLE001 - a marker never breaks a page
        log.debug("config_as_built: view of %s/%s failed", die, cfg, exc_info=True)
        return None
    if rec is None:
        return None
    return {"since": rec.get("since"), **({"by": rec.get("by"), "reason": rec.get("reason")} if full else {})}


def listing(die: Optional[str] = None) -> List[Dict[str, Any]]:
    out = []
    for k, rec in sorted((load().get("configs") or {}).items()):
        d, _sep, c = k.partition("/")
        if die is None or d == die:
            out.append({"die": d, "config": c, **{f: rec.get(f) for f in ("since", "by", "reason")}})
    return out


def history(die: str, cfg: str) -> List[Dict[str, Any]]:
    k = key(die, cfg)
    return [h for h in load().get("history") or [] if isinstance(h, dict) and h.get("key") == k]


def protected_path(p: Any) -> bool:
    """Is the configuration file ``<...>/dies/<die>/<cfg>.yaml`` as built (or is that unknown)?  For the maintenance SCRIPTS, which write configuration
    files directly and run outside the application: the sidecar is looked for beside the data tree (``<root>/shared/object_registry``, ``<root>/object_registry``,
    ``MOTRES_OBJECT_REGISTRY_ROOT``), read straight from disk.  FAIL CLOSED: a sidecar that cannot be read, or is gone while its marker exists, protects
    everything (review of #1151, P1-5).  ``die.yaml`` and files that are not configurations are not protected here."""
    import os
    path = Path(str(p)).resolve()
    if path.name == "die.yaml" or path.suffix != ".yaml":
        return False
    die, cfg = path.parent.name, path.stem
    roots = []
    env = (os.environ.get("MOTRES_OBJECT_REGISTRY_ROOT") or "").strip()
    if env:
        roots.append(Path(env))
    for anc in list(path.parents)[:6]:
        roots += [anc / "shared" / "object_registry", anc / "object_registry"]
    for root in roots:
        f, m = root / "config_as_built.json", root / "config_as_built.initialised"
        if f.is_file():
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
                return _find(_validate(doc)["configs"], die, cfg) is not None
            except Exception:                           # noqa: BLE001 - unreadable = protected
                return True
        if m.exists():
            return True
    return False


def protected_pair(die: Any, cfg: Any, near: Any) -> bool:
    """Is the configuration ``die`` / ``cfg`` of the catalogue that ``near`` (any path inside or beside its tree) belongs to as built, or unknown?
    For maintenance scripts that name a configuration by record, not by file (passports, results).  A missing die or configuration name is not protected."""
    if not die or not cfg:
        return False
    return protected_path(Path(str(near)).resolve().parent / str(die) / (str(cfg) + ".yaml"))


def die_sheet_moves_protected(die_yaml: Any, new_die_doc: Dict[str, Any]) -> list:
    """For the maintenance SCRIPTS: the protected (as-built or unknown) configurations of the die beside ``die_yaml`` whose RESOLVED build the proposed die
    document would change (names; ``[]`` when none).  The current die document is read from disk; an unreadable one counts as moving every protected
    configuration (fail closed).  Review of #1151, P1-4: an authoritative sheet update must not move a protected build."""
    import yaml
    path = Path(str(die_yaml))
    moved = []
    try:
        old_die = yaml.safe_load(path.read_text(encoding="utf-8")) or {} if path.is_file() else {}
    except Exception:                                   # noqa: BLE001
        old_die = None
    for f in sorted(path.parent.glob("*.yaml")):
        if f.name == "die.yaml" or not protected_path(f):
            continue
        try:
            cdoc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            if old_die is None or resolved_build_sig(old_die, cdoc, path.parent.name, f.stem) != resolved_build_sig(new_die_doc, cdoc, path.parent.name, f.stem):
                moved.append(f.stem)
        except Exception:                               # noqa: BLE001
            moved.append(f.stem)
    return moved


# ── the bypass and the refusal ───────────────────────────────────────────────────────────────────────────────────────

_ALLOW: "contextvars.ContextVar[bool]" = contextvars.ContextVar("config_as_built_allow_write", default=False)


@contextlib.contextmanager
def writes_allowed() -> Iterator[None]:
    """THE one bypass of the write guard: this module's own set / clear route and a die rename (the configuration files are
    re-saved under the new die name; their keys follow).  Nothing else uses it."""
    tok = _ALLOW.set(True)
    try:
        yield
    finally:
        _ALLOW.reset(tok)


def bypassed() -> bool:
    return bool(_ALLOW.get())


def message(die: str, cfg: str) -> str:
    return (f"configuration '{die}/{cfg}' is as built and read only; load it into your workspace and save as a new "
            "configuration")


def detail(die: str, cfg: str) -> Dict[str, Any]:
    return {"code": CODE, "message": message(die, cfg), "die": die, "config": cfg}


def refuse(die: str, cfg: Optional[str]) -> None:
    """409 ``config_as_built`` when ``<die>/<cfg>`` is as built (or unknown); nothing inside :func:`writes_allowed`."""
    if bypassed() or not cfg:
        return
    if is_as_built(die, cfg):
        from fastapi import HTTPException
        raise HTTPException(409, detail=detail(str(die), str(cfg)))


def catalog_target(path: Any) -> bool:
    """Does a write of ``path`` land in the CATALOGUE (the shared dies, a take layer that is promoted over them, or a flat
    install that has one layer)?  A workspace or published copy is the writer's own and is not guarded."""
    from motor_ai_sim import workspace as _ws
    try:
        if not _ws.layering():
            return True
        p = Path(str(path)).resolve()
        roots = [Path(str(_ws.shared_root())) / "dies"]
        take = _ws.take_dies_dir()
        if take is not None:
            roots.append(Path(str(take)))
        return any(p.is_relative_to(r.resolve()) for r in roots)
    except Exception:                                       # noqa: BLE001 - cannot place it: treat as the catalogue
        return True


# ── the RESOLVED build: what the guard compares (review of #1151, P1-1 / P1-2) ─────────────────────────────────────────────────────

def effective_part_materials(die_doc: Dict[str, Any]) -> Dict[str, Any]:
    """The material of every non-active (mechanical) part as the build uses it: the die's own choice, else the documented default."""
    pm = dict((die_doc or {}).get("part_materials") or {})
    try:
        from motor_ai_sim import part_materials as _pm
        defaults = {k: (v or {}).get("material") for k, v in _pm.mechanical_parts().items()}
    except Exception:                                   # noqa: BLE001 - cannot read the defaults: the die's own choices still decide
        defaults = {}
    return {k: (pm.get(k) or defaults.get(k)) for k in sorted(set(defaults) | set(pm))}


def resolved_build(die_doc: Dict[str, Any], cfg_doc: Dict[str, Any], die: str = "", config: str = "") -> Dict[str, Any]:
    """The canonical RESOLVED physical build of a configuration: the machine the consumers build (die sheet + the configuration's pins, nulls say
    nothing, derived fields recomputed from the effective primaries), the three effective coil dimensions, the winding, the active materials, the
    per-part accounting, the CAD-only edits and the effective mechanical part materials.  A die sheet change of a key the configuration PINS leaves it
    unchanged (the build signature of a result stamp hashes the die and the pins separately and cannot say that)."""
    from motor_ai_sim import coil_build as _cb
    from motor_ai_sim.geometry.motor_geometry import identity_view, merge_machine, refresh_derived_geometry
    cfg_doc = cfg_doc or {}
    geo = merge_machine((die_doc or {}).get("geometry") or {}, cfg_doc.get("geometry_overrides") or {}, whole=False, keep_none=False)
    geo = identity_view(refresh_derived_geometry(geo))
    coil = _cb.coil_parameters(geo, die=die or "-", config=config or "-", cad_overrides=cfg_doc.get("cad_overrides") or {},
                               coil_overrides=cfg_doc.get("coil_overrides") or {})
    geo = {k: v for k, v in geo.items() if k not in _cb.COIL_KEYS}      # the coil dimensions are described ONCE, below, by their final precedence
    return {"geometry": geo, "coil": {k: round(float(coil[k]), 6) for k in _cb.COIL_KEYS}, "winding": cfg_doc.get("winding") or {},
            "materials": cfg_doc.get("materials") or {}, "parts": cfg_doc.get("parts") or {}, "cad_overrides": cfg_doc.get("cad_overrides") or {},
            "part_materials": effective_part_materials(die_doc)}


def merge_for_pin(die_doc: Dict[str, Any], cfg_doc: Dict[str, Any]) -> Dict[str, Any]:
    """The resolved geometry of a configuration as ``coil_build`` bills it (nothing removed): what a pin freezes."""
    from motor_ai_sim.geometry.motor_geometry import identity_view, merge_machine, refresh_derived_geometry
    geo = merge_machine((die_doc or {}).get("geometry") or {}, (cfg_doc or {}).get("geometry_overrides") or {}, whole=False, keep_none=False)
    return identity_view(refresh_derived_geometry(geo))


def resolved_build_sig(die_doc: Dict[str, Any], cfg_doc: Dict[str, Any], die: str = "", config: str = "") -> str:
    import hashlib
    return hashlib.sha1(json.dumps(resolved_build(die_doc, cfg_doc, die, config), sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


# ── set / clear ──────────────────────────────────────────────────────────────────────────────────────────────────────

class ProtectionLockUnavailable(Exception):
    """The inter-process lock of the protection could not be taken: nothing may be committed (FAIL CLOSED, review of #1151 finding 12)."""


class _StrictLock:
    """The protection lock: the generic ``file_lock.StoreLock`` (reentrant, one thread lock per path, an ``flock`` on a sidecar file when the deployment
    has several processes - ``roles.multi_process``) but FAIL CLOSED: where the generic lock logs and goes on without the process lock after its timeout
    (or an error), this one raises :class:`ProtectionLockUnavailable`.  A protection transaction is never committed without exclusion.  Windows (no
    ``fcntl``) is a single-process platform: the thread lock is the whole lock there."""

    def __init__(self, path_fn):
        from motor_ai_sim.file_lock import StoreLock
        self._lk = StoreLock(path_fn)

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        from motor_ai_sim import file_lock as _fl
        ok = self._lk.acquire(blocking, timeout)
        if ok:
            core = self._lk._held.stack[-1]
            if getattr(core.local, "depth", 0) == 1 and _fl._enabled() and getattr(core.local, "fd", None) is None:
                self._lk.release()
                raise ProtectionLockUnavailable("the inter-process lock of the as-built protection could not be taken; nothing was committed")
        return ok

    def release(self) -> None:
        self._lk.release()

    def __enter__(self) -> "_StrictLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


_STRICT: Dict[str, _StrictLock] = {}


def lock() -> _StrictLock:
    """THE protection lock (reentrant, cross-process, fail closed).  Global order of the catalogue locks: the archive lifecycle lock (``config_archive``)
    FIRST, then this one, then any store's own lock - use :func:`ordered_lock` for a transaction that needs both."""
    key = str(store_path().resolve())
    lk = _STRICT.get(key)
    if lk is None:
        lk = _STRICT[key] = _StrictLock(lambda k=key: k)
    return lk


@contextlib.contextmanager
def ordered_lock() -> Iterator[None]:
    """The archive lifecycle lock, then the protection lock: the one order every catalogue transaction takes them in (a die rename and a configuration
    move already hold the archive lock first; a take promotion, a mark, a pin and every catalogue commit now do too - review of #1151 finding 11)."""
    from motor_ai_sim import config_archive as _CA
    with _CA.lifecycle_lock():
        with lock():
            yield


def _mutate(fn) -> Dict[str, Any]:
    """Read-latest, validate, change, atomic write - under the store's lock.  A damaged store is never overwritten."""
    out: Dict[str, Any] = {}
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with lock():
        data = load()
        fn(data, out)
        if len(data["history"]) > HISTORY_MAX:
            del data["history"][: len(data["history"]) - HISTORY_MAX]
        data["generation"] = int(data.get("generation") or 0) + 1
        _marker().touch()                                   # BEFORE the store: a crash in between leaves "used", never "never used"
        json_store.atomic_write_json(path, data)
    return out


def _reason(reason: Any) -> str:
    r = " ".join(str(reason or "").split())[:REASON_MAX]
    if not r:
        raise ValueError("a reason is required")
    return r


def set_as_built(die: str, cfg: str, *, by: str, reason: str) -> Dict[str, Any]:
    """Mark ``<die>/<cfg>`` as built; the record and its history row are one write.  Returns the record."""
    k = key(die, cfg)
    rec = {"since": _now(), "by": str(by or ""), "reason": _reason(reason)}

    def fn(data, out):
        if _find(data["configs"], die, cfg) is not None:
            raise ValueError(f"'{k}' is as built already")
        data["configs"][k] = rec
        data["history"].append({"key": k, "action": "set", "by": rec["by"], "at": rec["since"], "reason": rec["reason"]})
        out["rec"] = rec
    return _mutate(fn)["rec"]


def clear_as_built(die: str, cfg: str, *, by: str, reason: str) -> bool:
    """Undo :func:`set_as_built`; True iff it was as built."""
    k = key(die, cfg)
    why = _reason(reason)

    def fn(data, out):
        hit = _find(data["configs"], die, cfg)
        if hit is not None:
            data["configs"].pop(hit)
            data["history"].append({"key": hit, "action": "clear", "by": str(by or ""), "at": _now(), "reason": why})
            out["hit"] = True
    return bool(_mutate(fn).get("hit"))


# ── a die rename: the keys follow (die_rename.py), the same two steps as config_archive ─────────────────────────────

def publish_step(ctx: Any, old_die: str, new_die: str, blocked: type = ValueError) -> None:
    """FIRST step of a die rename: an as-built configuration is as built under the new die name too before the new folder
    exists (a reader never sees the new name writable)."""
    from motor_ai_sim import config_archive as _CA
    with lock():
        try:
            doc = load()
        except AsBuiltUnavailable as exc:
            raise blocked(str(exc)) from exc
        try:
            added = _CA.publish_in(json.loads(json.dumps(doc)), old_die, new_die)
        except ValueError as exc:
            raise blocked(str(exc)) from exc
        if not added:
            return
        ctx.add("config_as_built", store_path(), f"an as-built configuration stays as built under the new die name ({len(added)})")
        ctx.as_built_published = True
        if getattr(ctx, "dry_run", False):
            return
        _mutate(lambda data, out: _CA.publish_in(data, old_die, new_die))
    ctx.undo.append(lambda: _mutate(lambda data, out: [data["configs"].pop(k, None) for k in added]))


def _rename(old_die: str, new_die: str, published: bool) -> int:
    from motor_ai_sim import config_archive as _CA
    if not store_path().is_file():
        return 0
    return int(_mutate(lambda data, out: out.update(n=_CA.rename_in(data, old_die, new_die, published=published))).get("n") or 0)


def rename_step(ctx: Any, old_die: str, new_die: str, blocked: type = ValueError) -> None:
    """LAST step of a die rename: the old keys go, the history follows.  Undo moves the keys back."""
    from motor_ai_sim import config_archive as _CA
    with lock():
        try:
            doc = load()
        except AsBuiltUnavailable as exc:
            raise blocked(str(exc)) from exc
        try:
            n = _CA.rename_in(json.loads(json.dumps(doc)), old_die, new_die, published=True)
        except ValueError as exc:
            raise blocked(str(exc)) from exc
        if not n:
            return
        if not getattr(ctx, "as_built_published", False):
            ctx.add("config_as_built", store_path(), f"an as-built configuration stays as built under the new die name ({n})")
        if getattr(ctx, "dry_run", False):
            return
        _rename(old_die, new_die, True)
    ctx.undo.append(lambda: _rename(new_die, old_die, False))
