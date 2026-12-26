"""Saved-simulation library — snapshots of FEM transient runs for comparison.

Each entry bundles the INPUT parameters that were in effect (operating point +
mesh + geometry) and the RESULT summary (T_avg, ripple, losses, efficiency, …)
from one transient run.  The Compare tab loads several entries and shows only
the parameters that DIFFER between them, next to the key results.

PER-USER storage: the on-disk JSON is a dict ``{bucket: [sims]}`` where the
bucket is the signed-in user's Firebase uid (from the Bearer token the frontend
attaches automatically), or "local" when no token is present (local / anonymous
use).  So every user keeps their OWN permanent library; one user's saves are
never shown to (or deletable by) another.  READING is defensive: a missing or
corrupt store never crashes the backend, it lists nothing.  WRITING is not: a
save puts the whole document back, so a store that cannot be read is refused
and left as it is (``_load_for_write``).
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from motor_ai_sim.auth import resolve_user
from motor_ai_sim.file_lock import store_lock

router = APIRouter(prefix="/api/sims", tags=["saved-sims"])

_ROOT = Path(__file__).parent.parent.parent.parent
# Beside the config THIS PROCESS is pointed at (``MOTOR_AI_SIM_CONFIG``).  It was
# pinned to the repo's own config/, and `_save_all` WRITES it: a redirected
# process appended its sandbox runs to the user's real saved-simulation library.
# With no env var set this is byte-identical to `_ROOT / "config" / …`.
#
# Migration Stage 1: resolved PER CALL against the caller's workspace.  With
# none set that is the same folder and the same file.  The NAME survives for the
# completeness test and for tests/test_saved_sims_nested.py, which patches it.
def _store() -> Path:
    _ov = globals().get("_STORE")
    if _ov is not None:
        return Path(str(_ov))
    try:
        from motor_ai_sim.workspace import root as _ws_root
        return _ws_root() / "saved_simulations.json"
    except Exception:                   # noqa: BLE001 — never break a save
        return _ROOT / "config" / "saved_simulations.json"


def __getattr__(name):
    if name == "_STORE":
        return _store()
    raise AttributeError(name)
# Serialise read-modify-write so two near-simultaneous saves can't clobber each
# other: the request threadpool, and - where the API and the compute worker are two
# processes (`append_sim` runs in the worker) - the other process.
_LOCK = store_lock(lambda: _store())


def _load_all() -> Dict[str, list]:
    """Full store {bucket: [sims]}.  Migrates a legacy flat list → {'local': …}."""
    if not _store().exists():
        return {}
    try:
        data = json.loads(_store().read_text(encoding="utf-8"))
        if isinstance(data, list):           # legacy single-list format
            return {"local": data}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_for_write() -> Dict[str, list]:
    """The full store a write is about to put back whole.  Missing (or a file with nothing in it) = empty; one that holds something
    unreadable is REFUSED: written back as empty it took every user's library with it."""
    p = _store()
    try:
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        data = json.loads(text) if text.strip() else {}
    except Exception as e:                                      # noqa: BLE001
        raise HTTPException(status_code=500, detail="the library of saved simulations cannot be read (%s); nothing was changed - "
                                                    "restore the file first" % type(e).__name__) from e
    if isinstance(data, list):               # legacy single-list format
        return {"local": data}
    if not isinstance(data, dict):
        raise HTTPException(status_code=500, detail="the library of saved simulations is not a library; nothing was changed - "
                                                    "restore the file first")
    return data


def _save_all(store: Dict[str, list]) -> None:
    """Atomic (temp + replace).  Every caller already re-reads under `_LOCK`, so
    the merge is right; what was missing was that a plain `write_text` truncates
    in place, and `_load_all` answers `{}` to a parse error — so a reader landing
    inside that window reads an empty library and the next save persists it."""
    try:
        from motor_ai_sim.json_store import atomic_write_json
        atomic_write_json(_store(), store)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"failed to write store: {e}")


def _bucket(request: Request) -> str:
    """Per-user key: Firebase uid when signed in, else 'local'.  Never raises."""
    try:
        user = resolve_user(request.headers.get("authorization"))
        if user and user.get("uid"):
            return str(user["uid"])
    except Exception:
        pass
    return "local"


class SaveSimRequest(BaseModel):
    name: str
    params: Dict[str, Any] = Field(default_factory=dict)   # INPUT params snapshot
    results: Dict[str, Any] = Field(default_factory=dict)  # FEM result summary


class RenameRequest(BaseModel):
    name: str


def bucket_for(request: Request) -> str:
    """Public alias of the per-user bucket key, for server-side writers (the
    auto-optimizer stores its result point in the SAME library the Compare tab
    reads, and must file it under the user who launched the run)."""
    return _bucket(request)


def append_sim(bucket: str, name: str, params: Dict[str, Any],
               results: Dict[str, Any]) -> Dict[str, Any]:
    """Append a snapshot to ``bucket``'s library and return the stored entry.

    Same store, same lock and same id scheme as the POST route — so a point a
    background job files is indistinguishable from one the user saved by hand,
    and the two can never interleave into a lost write."""
    with _LOCK:
        store = _load_for_write()
        items = store.get(bucket, [])
        sid = "sim_%d_%d" % (int(time.time() * 1000), len(items))
        entry = {
            "id": sid,
            "name": (name or "untitled").strip()[:80] or "untitled",
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "params": params or {},
            "results": results or {},
        }
        items.insert(0, entry)
        store[bucket] = items
        _save_all(store)
    return entry


@router.get("/saved")
def list_saved(request: Request):
    """This user's saved simulation snapshots (newest first).  A snapshot of an archived configuration (its params name the
    die and the configuration) is left out for a non-admin, like the configuration itself (owner 2026-11-22)."""
    sims = _load_all().get(_bucket(request), [])
    from motor_ai_sim import motor_access as MA
    if not MA.catalog_access(request.headers.get("authorization")).get("is_admin"):
        sims = [s for s in sims if not _hidden_for_archive(s)]
    return {"sims": [_with_note(s) for s in sims]}


def _with_note(entry: dict) -> dict:
    """The row as the Compare tab shows it: one whose numbers were solved with the coils on other teeth (before 2026-12-26)
    says so in ``note``; two rows of one motor, one from before and one from after, are not two variants of it."""
    from motor_ai_sim.simulation.geometry_2d import OLDER_COILS_NOTE, merge_geo_override, older_coils, slots_of
    p, r = entry.get("params"), entry.get("results")
    if not (isinstance(p, dict) and isinstance(r, dict) and r.get("T_em_avg_Nm") is not None):
        return entry
    try:
        slots = slots_of(merge_geo_override({}, p))
    except Exception:                                       # noqa: BLE001 - a row without a readable machine is shown as it is
        return entry
    return {**entry, "note": OLDER_COILS_NOTE} if older_coils(slots, r.get("coil_placement")) else entry


def _hidden_for_archive(entry: dict) -> bool:
    """A non-admin does not see a snapshot of an archived SHARED configuration.  Only a snapshot that names its source - the
    die and the configuration (its ``source`` stamp, else what its params name) - can be hidden, and only when that source is
    in the shared layer (the stamped layer, else the reader's catalog resolves the die there).  A snapshot that names no source
    stays listed, with a healthy and with a damaged archive: the archive declutters the catalog, it does not hide results
    (round 4 of #820; no guessing by geometry)."""
    from motor_ai_sim import config_archive as CA
    from motor_ai_sim import motor_access as MA
    die, cfg = _source_of(entry)
    if not (die and cfg):
        return False
    src = entry.get("source") if isinstance(entry.get("source"), dict) else {}
    if MA._die_layer_of(die, str(src.get("layer") or "") or None) != "shared":
        return False
    return CA.is_archived(die, cfg)


def _source_of(entry: dict) -> tuple:
    """``(die, config)`` the snapshot was made from: its ``source`` (stamped at save since 2026-11-22), else what its params name;
    ``("", "")`` for an older snapshot that names none (it then belongs to no catalog configuration and stays listed)."""
    src = entry.get("source") if isinstance(entry.get("source"), dict) else {}
    params = entry.get("params") if isinstance(entry.get("params"), dict) else {}
    return (str(src.get("die") or params.get("die") or ""), str(src.get("config") or params.get("config") or ""))


def _active_source() -> dict:
    """The configuration open in the editor when the snapshot is saved (the family context), or ``{}``."""
    try:
        from motor_ai_sim.routes import family as F
        ctx = F._read_ctx() or {}
        if not ctx.get("config"):
            return {}
        from motor_ai_sim import motor_access as MA
        die = str(ctx.get("die") or "")
        return {"die": die, "config": str(ctx.get("config") or ""), "layer": MA._die_layer_of(die)}
    except Exception:                                       # noqa: BLE001 - a snapshot never fails for this
        return {}


@router.post("/saved")
def save_sim(req: SaveSimRequest, request: Request):
    """Append a new snapshot to THIS user's library and return it (with id)."""
    with _LOCK:
        store = _load_for_write()
        bucket = _bucket(request)
        items = store.get(bucket, [])
        sid = "sim_%d_%d" % (int(time.time() * 1000), len(items))
        entry = {
            "id": sid,
            "name": (req.name or "untitled").strip()[:80] or "untitled",
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "params": req.params or {},
            "results": req.results or {},
            "source": _active_source(),           # which configuration it was made from: an archived one's snapshots follow it
        }
        items.insert(0, entry)               # newest first
        store[bucket] = items
        _save_all(store)
    return entry


@router.patch("/saved/{sim_id}")
def rename_sim(sim_id: str, req: RenameRequest, request: Request):
    """Rename one of THIS user's snapshots."""
    new_name = (req.name or "untitled").strip()[:80] or "untitled"
    with _LOCK:
        store = _load_for_write()
        bucket = _bucket(request)
        items = store.get(bucket, [])
        hit = next((s for s in items if s.get("id") == sim_id), None)
        if hit is None:
            raise HTTPException(status_code=404, detail=f"sim '{sim_id}' not found")
        hit["name"] = new_name
        store[bucket] = items
        _save_all(store)
    return {"status": "ok", "id": sim_id, "name": new_name}


@router.delete("/saved/{sim_id}")
def delete_sim(sim_id: str, request: Request):
    """Delete one of THIS user's snapshots by id.

    Also sweeps the anonymous 'local' bucket for the same id.  Not a privacy
    hole — ids are minted per save, so a signed-in user can only ever match a
    'local' row that is their own earlier anonymous save (or one an offline
    script wrote into both buckets).  Without this, a row saved before signing
    in survives the delete and reappears on the next sign-out, which reads as
    "delete does not work".
    """
    with _LOCK:
        store = _load_for_write()
        bucket = _bucket(request)
        removed = 0
        for b in {bucket, "local"}:
            items = store.get(b, [])
            kept = [s for s in items if s.get("id") != sim_id]
            removed += len(items) - len(kept)
            store[b] = kept
        if not removed:
            raise HTTPException(status_code=404, detail=f"sim '{sim_id}' not found")
        _save_all(store)
    return {"status": "ok", "deleted": sim_id, "rows_removed": removed}


@router.delete("/saved")
def clear_saved(request: Request):
    """Delete every snapshot in THIS user's library."""
    with _LOCK:
        store = _load_for_write()
        store[_bucket(request)] = []
        _save_all(store)
    return {"status": "ok", "cleared": True}
