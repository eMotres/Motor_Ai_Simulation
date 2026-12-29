"""Design-optimization API — Pareto search over geometry + operating point.

POST /api/optimization/run runs a fast analytical Latin-Hypercube + Pareto
search and returns the scatter of evaluated designs, the non-dominated front
(torque density vs efficiency) and the baseline point.

This endpoint is READ-ONLY w.r.t. global state: it reads the current config as
the baseline but evaluates every candidate in-memory (motor_ai_sim.optimization
deep-copies the geometry per candidate).  It never writes motor_config.yaml and
never touches the simulation caches — so running an optimization cannot disturb
the Simulation tab.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import math
import os
import re
import threading
import contextvars
from collections.abc import MutableMapping
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Dict, Any, Tuple, Literal, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, model_validator

from motor_ai_sim import jobs as _JOBS
from motor_ai_sim import workspace as _WSP
from motor_ai_sim import sweep_journal as _sweep_journal
from motor_ai_sim import sweep_saves as _sweep_saves
from motor_ai_sim import machine_binding as _MB
from motor_ai_sim.config import get_config
from motor_ai_sim.optimization import run_pareto_search
from motor_ai_sim.optimization import pareto as _pareto
from motor_ai_sim.optimization import eval_log as _eval_log
from motor_ai_sim.optimization import physics_stamp as _physics_stamp
from motor_ai_sim.optimization import fast2d_policy as _fast2d
from motor_ai_sim.material_context import get_request_materials, set_request_materials

log = logging.getLogger(__name__)

# A campaign resolves the optional request against OPT_FAST2D once, before its
# worker is queued.  All evals, cache keys and dataset filters see that choice.
_FAST2D_CAMPAIGN = contextvars.ContextVar("optimization_fast2d_campaign", default=None)
_FAST2D_SEARCH_EXPLICIT = contextvars.ContextVar("optimization_fast2d_search_explicit", default=False)


def _campaign_fast2d(requested=None):
    held = _FAST2D_CAMPAIGN.get()
    return bool(held) if requested is None and held is not None else _fast2d.enabled(requested=requested)


def _campaign_search_profile():
    """Every enabled campaign uses the reduced search profile."""
    return bool(_FAST2D_SEARCH_EXPLICIT.get() and _campaign_fast2d())


def _bind_fast2d(fn, requested=None, *, search_requested=None):
    frozen = _campaign_fast2d(requested)
    explicit = frozen

    @functools.wraps(fn)
    def _run(*args, **kwargs):
        token = _FAST2D_CAMPAIGN.set(frozen)
        search_token = _FAST2D_SEARCH_EXPLICIT.set(explicit)
        try:
            return fn(*args, **kwargs)
        finally:
            _FAST2D_SEARCH_EXPLICIT.reset(search_token)
            _FAST2D_CAMPAIGN.reset(token)
    return _run


def _request_fast2d(req):
    value = getattr(req, "fast2d", None)
    nested = getattr(getattr(req, "run_settings", None), "fast2d", None)
    return value if value is not None else nested


def _campaign_choice(req, settings=None):
    """Freeze an ineligible baseline to the ordinary campaign before its first solve."""
    requested = _campaign_fast2d(_request_fast2d(req))
    if not requested:
        return False, None
    cfg = get_config()
    effective = req
    run_settings = getattr(req, "run_settings", None)
    if run_settings is not None:
        mode = "auto" if type(req).__name__ == "AutoOptRequest" else "descent"
        resolved = _resolve_run_settings(run_settings, mode, getattr(req, "magnet_temp_c", None))
        effective = _apply_run_settings(req, resolved)
    elif getattr(req, "preset", None):
        effective, _ = _with_preset(req)
    base = {"n_sectors": getattr(effective, "n_sectors", None),
            "element_order": getattr(effective, "element_order", 2),
            "airgap_macro": getattr(effective, "airgap_macro", False),
            "rpm": getattr(getattr(effective, "operating_point", None), "rpm",
                           getattr(effective, "rpm", None)),
            "torque_method": getattr(effective, "torque_method", None),
            "demag": getattr(effective, "demag", None)}
    if run_settings is not None:
        base.update(resolved["settings"])
    base.update(settings or {})
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    try:
        geo = merge_geo_override(dict(cfg.get("geometry") or {}), {})
    except (TypeError, ValueError, OverflowError) as exc:
        return False, "geometry cannot be resolved: " + str(exc)
    refusal = _fast2d.preflight(geo=geo,
                                winding=cfg.get("winding") or {},
                                sim=cfg.get("simulation") or {}, settings=base,
                                search_profile=True)
    return refusal is None, refusal


def _campaign_note(refusal):
    if refusal:
        return "Fast search is unavailable for this machine, so the full search is running."
    return ("In tested machines, fast search overstates shaft loss because it omits the "
            "stator reaction, so this loss estimate is conservative.")


def _refuse_unfinalized_search(req, endpoint):
    """Reduced search physics needs an automatic ordinary final shortlist."""
    if _campaign_fast2d(_request_fast2d(req)):
        raise HTTPException(status_code=422, detail=(
            "fast2d search profile requires Descent or Auto final validation; "
            + endpoint + " has no automatic full shortlist"))


def _own_materials(ov: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What the materials of a request (``?mat=``) change on the stored machine, or None when they change nothing.

    The page sends its whole assignment every time: the machine's, with the user's own choices and those of the chosen duty over
    it.  A run is bound to the stored machine (its fingerprint, the key of every evaluated point, the chart a point belongs to), so
    only a difference may count - a request without one must give exactly the machine it always gave."""
    if not ov:
        return None
    from motor_ai_sim import materials as _ml
    from motor_ai_sim import part_states as _ps
    from motor_ai_sim.config import get_material_assignments
    canon = lambda n: _ml.canonical_material_name(str(n))      # noqa: E731
    stored = {**_ml.DEFAULT_PART_MATERIAL, **{str(k): str(v) for k, v in (get_material_assignments() or {}).items() if v}}
    assign = {str(k): str(v) for k, v in (ov.get("assignment") or {}).items()
              if v and canon(v) != canon(stored.get(str(k), ""))}

    def _in_library(name: str, props: Dict[str, Any]) -> bool:
        """The library of the evaluation process gives this very card."""
        try:
            cat = props["category"]
            return _ml.get_material(cat, name) == _ml.material_from_dict(cat, name, props)
        except Exception:  # noqa: BLE001 - not in the library, or not comparable: the card travels with the request
            return False
    used = set(assign.values()) | set(stored.values())
    cards = {str(n): p for n, p in (ov.get("materials") or {}).items() if str(n) in used and not _in_library(str(n), p or {})}
    have = _ps.config_part_states()
    parts = {k: v for k, v in _ps.normalize_states(ov.get("parts")).items() if v != have.get(k, _ps.INCLUDED)}
    return {k: v for k, v in (("assignment", assign), ("materials", cards), ("parts", parts)) if v} or None


async def _own_materials_dep(mat: Optional[str] = Query(default=None)):
    """The materials of the page for every route of the optimiser, reduced to what they change (``_own_materials``).  They were
    read by no route here: a magnet or a steel chosen for a duty, or by a user who does not write the shared machine, was in the
    Simulation numbers and not in the search beside them.  A name nobody can resolve is not refused here - the evaluation refuses
    it, by name - because this also stands before the Stop button and the state of a running search."""
    from motor_ai_sim.routes._validation import parse_mat_override
    set_request_materials(_own_materials(parse_mat_override(mat)))


def _bind_materials(fn, held: Any = ...):
    """``fn`` run with the materials of the request that starts it (a campaign works in a thread of its own, whose context is empty;
    its evaluation threads copy it).  ``held``: these instead (a sweep continued after a restart has no request)."""
    own = get_request_materials() if held is ... else (held or None)

    @functools.wraps(fn)
    def _run(*a, **kw):
        before = get_request_materials()
        set_request_materials(own)
        try:
            return fn(*a, **kw)
        finally:
            set_request_materials(before)
    return _run


router = APIRouter(prefix="/api/optimization", tags=["optimization"], dependencies=[Depends(_own_materials_dep)])

# ── FEM background state ──────────────────────────────────────────────────────
# Migration Stage 3: ONE CAMPAIGN PER WORKSPACE, not one per server.  These four
# slots (refine / scan / DOE / descent) were the single most user-visible piece
# of shared state after the config file itself: a second account pressing Run
# got "a scan is already running" about somebody else's sweep, and its progress
# bar, its chart and its Stop button all addressed that stranger's run.  The
# state ownership moves here; the ADMISSION (one running job per user, a queue
# in front of the workers) is Stage 4 and deliberately not attempted here.
#
# Each is a small record with a fixed key set — seeded with exactly the literal
# it used to be initialised with — so the caps below are safety valves, not
# working limits, and nothing is ever evicted from them in practice.
#: A campaign record grows keys as a run progresses (`range_events`,
#: `boundary`, `grad`, `points`, `auto`, `result`, …) — around thirty at the
#: end of an auto run.  256 is an order of magnitude clear of that, because
#: what a cap costs here is not memory, it is a silently dropped key.
_CAMPAIGN_SLOT_MAX = 256

_refine_state = _WSP.ws_map("optimization.refine_state", _CAMPAIGN_SLOT_MAX,
                            seed=lambda: {
                                "running": False, "done": 0, "total": 0,
                                "results": [], "run_id": "", "error": None,
                                "cancel": False,
                            })
_refine_lock = _WSP.ws_lock("optimization.refine_lock")

_scan_state = _WSP.ws_map("optimization.scan_state", _CAMPAIGN_SLOT_MAX,
                          seed=lambda: {
                              "running": False, "done": 0, "total": 0,
                              "result": None, "run_id": "", "error": None,
                              "cancel": False, "cached": 0,
                          },
                          warm=lambda _s: _warm_scan_state())
_scan_lock = _WSP.ws_lock("optimization.scan_lock")

#: The live scan worker (a liveness guard, not state) — per workspace, because
#: "is a scan running" is a question about ONE account's campaign.
_SLOT_SCAN_THREAD = "optimization.scan_thread"
_UNSET_O = object()


def _scan_thread_get() -> Optional["threading.Thread"]:
    ov = globals().get("_scan_thread", _UNSET_O)
    if ov is not _UNSET_O:
        return ov
    return _WSP.state().flag(_SLOT_SCAN_THREAD)


def _scan_thread_set(th: Optional["threading.Thread"]) -> None:
    if "_scan_thread" in globals():
        globals()["_scan_thread"] = th
    else:
        _WSP.state().set_flag(_SLOT_SCAN_THREAD, th)


def _config_dir_o() -> str:
    """The config folder THIS PROCESS is pointed at — ``MOTOR_AI_SIM_CONFIG``
    included.  Resolved per call, exactly as ``_descent_store_path`` below and
    ``routes/panel_settings._store_path`` already do it.

    2026-09-15: the four sweep/eval stores under here were pinned to the repo's
    own config/ and all four are WRITTEN, so a redirected process overwrote the
    chart, the eval cache and the eval-rate history of the machine the user has
    open.  With no env var set this is byte-identical to the old expression.
    """
    try:
        # Stage 1: the caller's WORKSPACE, which with none set is
        # ``Path(DEFAULT_CONFIG_PATH).parent`` — the old expression exactly.
        from motor_ai_sim.workspace import root as _ws_root
        return str(_ws_root())
    except Exception:                   # noqa: BLE001
        return os.path.join(os.path.dirname(__file__), "..", "..", "..", "config")


def _scan_store_path() -> str:
    return os.path.abspath(os.path.join(_config_dir_o(), ".last_scan.json"))


def _machine_stamp(exclude_geo_keys=()) -> Dict[str, Any]:
    """WHICH MACHINE a sweep belongs to.

    User 2026-09-10: *"a glitch again, I ran a sweep of one set of parameters
    and got back an old sweep from a different motor"* — and the panel was
    showing exactly that: `.last_scan.json` is reloaded into the scan state
    every time the backend starts, and a restored chart looked like an answer.
    A sweep is only meaningful for the machine it was computed on, so it now
    carries that machine's identity and the client can refuse a foreign one.

    The fingerprint is the SAME one the eval cache is keyed by, so "the cache
    would miss" and "the chart is foreign" can never disagree.
    """
    stamp: Dict[str, Any] = {"fingerprint": _config_fingerprint(exclude_geo_keys),
                             "swept": sorted(str(k) for k in (exclude_geo_keys or ()))}
    try:
        ctx_path = os.path.abspath(os.path.join(_config_dir_o(),
                                                ".family_context.json"))
        if os.path.exists(ctx_path):
            with open(ctx_path, encoding="utf-8") as fh:
                ctx = json.load(fh) or {}
            for k in ("die", "config", "duty"):
                v = ctx.get(k)
                if v:
                    stamp[k] = str(v)
    except Exception:  # noqa: BLE001 - a label must never break a sweep
        pass
    return stamp


def _swept_geo_keys(result: Optional[Dict[str, Any]]) -> tuple:
    """Geometry names a sweep result varied — the ones its stamp blanks."""
    if not isinstance(result, dict):
        return ()
    out = []
    for v in (result.get("variables") or []):
        n = str((v or {}).get("name") or "") if isinstance(v, dict) else str(v or "")
        if n and n not in ("current_a", "rpm", "gamma_deg"):
            out.append(n)
    return tuple(out)


def _save_last_scan(result: Dict[str, Any]) -> None:
    """Persist the last completed sweep so its chart survives a reload / restart."""
    try:
        payload = dict(result)
        payload.setdefault("machine", _machine_stamp(_swept_geo_keys(result)))
        tmp = _scan_store_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, default=float)
        os.replace(tmp, _scan_store_path())
    except Exception as _e:  # noqa: BLE001
        log.warning("could not persist last scan: %s", _e)


def _archive_previous_scan() -> None:
    """File the sweep the scan slot holds (if it is not filed yet) before a new
    run replaces it.  Dated by when it ended (the mtime of ``.last_scan.json``).
    Best effort: never blocks a Run."""
    try:
        with _scan_lock:
            prev = _scan_state.get("result")
            prev = dict(prev) if isinstance(prev, dict) else None
        if not prev or _sweep_saves.computed_points(prev) < 1:
            return
        try:
            when = datetime.fromtimestamp(os.path.getmtime(_scan_store_path()), tz=timezone.utc)
        except OSError:
            when = None
        _sweep_saves.autosave(prev, state="previous", when=when)
    except Exception as _e:  # noqa: BLE001
        log.warning("previous sweep not filed before the new run: %s", _e)


def _warm_scan_state() -> None:
    """First touch of a workspace's scan slot: restore that workspace's own
    last sweep.  Guarded by a per-workspace flag so the import-time call below
    and this warm cannot both read the file."""
    if _WSP.state().flag("optimization.scan_restored"):
        return
    _load_last_scan()


def _load_last_scan() -> None:
    _WSP.state().set_flag("optimization.scan_restored", True)
    try:
        p = _scan_store_path()
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                _restored = json.load(fh)
            # It belongs to whatever run produced it, and to no request made
            # after this process started: mark it so the client can show it as
            # history but never adopt it as the result of a run it just fired.
            if isinstance(_restored, dict):
                _restored["restored_from_disk"] = True
            _scan_state["result"] = _restored
            log.info("restored last scan from %s (run_id=%s)", p,
                     (_restored or {}).get("run_id") if isinstance(_restored, dict) else None)
    except Exception as _e:  # noqa: BLE001
        log.warning("could not restore last scan: %s", _e)


_load_last_scan()   # repopulate the last sweep at startup (survives backend restart)


# ── Persistent FEM eval cache ────────────────────────────────────────────────
# A sweep point is a deterministic function of its inputs, so once computed it
# never needs recomputing.  We key each result by (eval inputs + a fingerprint
# of the physics config refine_proc reads) and persist it, so re-running a sweep
# after widening one variable's range REUSES the points already computed and only
# evaluates the genuinely new ones.  The config fingerprint deliberately EXCLUDES
# the operating-point fields (max_current / phase_offset) — the scan passes
# current & γ explicitly, so applying a design must NOT invalidate the cache.
#: Stage 3: per WORKSPACE, and it has to be — the key is a hash of one
#: machine's physics, so two accounts' caches sharing a dict is two machines'
#: answers in one namespace waiting for a collision.  The mirror
#: (``.scan_cache.jsonl``) has been per workspace since Stage 1.
#:
#: CAP 50 000 entries.  Each is a flat dict of ~25 scalars (~1 kB), so the
#: bound is ~50 MB per workspace; the live cache on this workstation holds
#: 5 651 after months of sweeping, so the cap is an order of magnitude above
#: real use and exists only so a runaway campaign cannot exhaust the box.
_EVAL_CACHE_MAX = 50_000
_EVAL_CACHE = _WSP.ws_map("optimization.eval_cache", _EVAL_CACHE_MAX,
                          warm=lambda _s: _warm_eval_cache())
_eval_cache_lock = _WSP.ws_lock("optimization.eval_cache_lock")


def _eval_cache_path() -> str:
    return os.path.abspath(os.path.join(_config_dir_o(), ".scan_cache.jsonl"))


def _winding_beyond_label(cfg) -> Dict[str, Any]:
    """What a solve reads from the winding block besides the connection: two coil sides per slot, a layout written by
    hand, the split into two three-phase sets.  Empty for an automatic single-layer three-phase winding, so the print of
    such a machine is the one its stored sweeps carry; except on the slot counts whose coils came onto their own teeth on
    2026-12-26 (``geometry_2d.coils_tag``): a sweep from before that is another machine's."""
    from motor_ai_sim.simulation.geometry_2d import build_winding_layout, coils_tag, slots_of
    w, g = dict(cfg.get("winding") or {}), dict(cfg.get("geometry") or {})
    out: Dict[str, Any] = {}
    layers = int(float(w.get("layers") or 1))
    if layers != 1:
        out["layers"] = layers
    raw = str(w.get("layout") or "").strip()
    if raw:
        seg = float(g.get("num_seg") or 0)
        slots = int(g.get("num_slots") or round(seg * float(g.get("num_slots_per_segment") or 0)))
        poles = int(g.get("num_poles") or round(seg * float(g.get("num_poles_per_segment") or 0)))
        if slots <= 0 or poles <= 0:
            out["layout"] = raw
        else:
            used, auto = (build_winding_layout(slots, poles // 2, single_layer=layers == 1, layout_str=s)
                          for s in (raw, None))
            if used != auto:                     # an explicit copy of the automatic winding is the automatic winding
                out["layout"] = "|".join(p if d > 0 else p.lower() for p, d in used)
    placed = coils_tag(slots_of(g))
    if placed:
        out["coil_placement"] = placed
    if int(float(w.get("phases") or 3)) == 6:
        out.update(phases=6, set1_paths=str(w.get("set1_paths") or ""),
                   set_neutrals=str(w.get("set_neutrals") or "isolated"))
    return out


def _parts_not_included() -> Dict[str, str]:
    """The parts of the machine that are not simply "included": an excluded part is solved as air, a reference part (the
    customer's) leaves the mass.  Empty for an ordinary machine."""
    from motor_ai_sim import part_states as _ps
    return {k: v for k, v in _ps.config_part_states().items()
            if v != _ps.INCLUDED and k not in _ps.ALWAYS_INCLUDED_PARTS}


def _config_fingerprint(exclude_geo_keys=()) -> str:
    """Hash the physics config a FEM eval depends on (geometry baseline, winding,
    materials, magnet, rpm) so a Geometry / Materials / speed edit invalidates the
    cache — but an operating-point change (current/γ, passed per-eval) does not."""
    try:
        cfg = get_config()
        # SEMANTIC, not raw.  The winding and simulation blocks used to be hashed
        # as they sit in the yaml, so ANY bookkeeping change — a new key written
        # by the panel, a value mirrored into a second block, a default made
        # explicit — re-fingerprinted the machine, the finished sweep on screen
        # was refused as "another motor's" and its points became cache misses
        # (user 2026-09-12: "my whole sweep disappeared somewhere", after
        # winding.star_delta appeared beside the simulation mirror).  What a
        # solve actually READS from these two blocks when the caller does not
        # pass it is a short list — the _effective_* resolvers in
        # routes/simulation.py are the authority — and only that list, resolved
        # to what the solve would use, is hashed.  Everything else in the blocks
        # (lastSolveCost, coupledAdopted, target kind, drive amplitudes the
        # sweep never uses, mirrors) is invisible here by construction.
        # ADD A KEY HERE when a new config field starts feeding the solve.
        from motor_ai_sim.routes.simulation import (
            _effective_rpm, _effective_winding, _effective_star_delta,
            _effective_bonding, _effective_daxis)
        _npar, _conn = _effective_winding(None, None)
        _dax = _effective_daxis(None)
        sim_res = {
            "rpm": round(float(_effective_rpm(None)), 3),
            "mode": str((cfg.get("simulation") or {}).get("mode") or "motor").strip().lower(),
            "daxis_deg": (None if _dax is None else round(float(_dax), 4)),
            "star_delta": _effective_star_delta(None),
            "strand_bonding": _effective_bonding(None) or "auto",
        }
        wind_res = {"connection": str(_conn or ""), "n_parallel": int(_npar or 1),
                    **_winding_beyond_label(cfg)}
        _parts = _parts_not_included()
        _own = get_request_materials()          # what a run has instead of the machine's own materials (None = nothing)
        # SWEPT KEYS ARE NOT THE MACHINE.  A sweep over magnet_height sets
        # magnet_height on every point; the base value in the config is not
        # part of anything the sweep measured.  With it in the hash, "sweep
        # it, pick the best, type it in" re-fingerprinted the machine and
        # hid the very chart the value came from (user 2026-09-12 17:56).
        # The stamp, the machine-now check and the eval cache key all pass
        # the swept names here, so a point's key depends on ITS override
        # value and not on whatever base happens to be in the file.
        _geo_fp = dict(cfg.get("geometry") or {})
        for _k in (exclude_geo_keys or ()):
            _geo_fp.pop(str(_k), None)
        phys = {"geometry": _geo_fp, "winding": wind_res,
                "materials": cfg.get("materials"), "magnet": cfg.get("magnet"),
                "rotor": cfg.get("rotor"), "stator": cfg.get("stator"), "sim": sim_res,
                # refine_proc feeds mesh.outer_air_factor and mesh.component_mesh
                # into every solve — without this block a Mesh-tab edit (e.g. a
                # per-component size) left .scan_cache.jsonl valid and re-sweeps
                # served stale-mesh results instantly and silently.
                "mesh": cfg.get("mesh"),
                **({"parts": _parts} if _parts else {}),
                **({"own_materials": _own} if _own else {})}
        from motor_ai_sim.materials import (resolve_winding_conductor,
                                            winding_resistivity_stamp)
        _winding_stamp = winding_resistivity_stamp(resolve_winding_conductor())
        if _winding_stamp:
            phys["winding_resistivity"] = _winding_stamp["winding_resistivity_fingerprint"]
        return hashlib.md5(json.dumps(phys, sort_keys=True, default=str).encode()).hexdigest()[:16]
    except ValueError:
        raise  # An invalid winding card must not collapse to a shared cache key.
    except Exception:  # noqa: BLE001
        return "nofp"


def _effective_demag(demag: Optional[bool]) -> bool:
    """The demag flag an eval will actually run with: the caller's, or the
    active config's when the caller left it unset (which is what refine_proc's
    run_one does)."""
    if demag is not None:
        return bool(demag)
    try:
        from motor_ai_sim.config import get_config
        return bool(get_config().get("simulation", {}).get("demag", False))
    except Exception:  # noqa: BLE001
        return False


def _sim_coil_temp_c(coil_temp_c: Optional[float]) -> float:
    """The copper temperature an eval runs at: the caller's when it pinned one,
    else the SIMULATION TAB's (`simulation.coil_temp_c`, which the panel saves
    on every Run and auto-save), else the labelled 120 C fallback.

    Owner 2026-10-30: «я запустил всё то же самое, на чём делал моделирование;
    я не мог поменять температуру в свипе».  The Sweep, the optimizer, the
    descent and the refine requests all defaulted to 120 C and no panel sent
    the field, so a sweep after a 150 C Simulation solved every point at
    another copper resistance than the run the owner was comparing against —
    and refused that run's warm state as "another coil temperature" on top.
    """
    if coil_temp_c is not None:
        try:
            v = float(coil_temp_c)
            if math.isfinite(v):
                return v
        except (TypeError, ValueError):
            pass
    try:
        v = float((get_config().get("simulation") or {}).get("coil_temp_c"))
        if math.isfinite(v):
            return v
    except Exception:  # noqa: BLE001 — a config hiccup falls back, labelled
        pass
    return 120.0


def _override_is_noop(key: str, value: Any) -> bool:
    """True when `key: value` equals the live geometry's own value for that
    parameter (within 1e-9 relative), i.e. the override does not change the
    machine.  Non-numeric or unknown keys are never no-ops.  Read per call —
    the fingerprint in the same key already tracks a mid-run config edit."""
    try:
        from motor_ai_sim.config import get_config
        base = (get_config().get("geometry") or {}).get(key)
        if base is None:
            return False
        b, v = float(base), float(value)
        return abs(v - b) <= 1e-9 * max(1.0, abs(b))
    except Exception:  # noqa: BLE001 — a key must never fail on a config hiccup
        return False


def _resolve_gap_layers(v):
    """Gap layers/side: the request's (Mesh tab), else the machine's saved Mesh
    setting, else the labelled fallback (mesh_settings, owner 2026-09-30)."""
    from motor_ai_sim.mesh_settings import resolve_gap_layers
    return resolve_gap_layers(v)


def _machine_mesh(cfg) -> Dict[str, float]:
    from motor_ai_sim.mesh_settings import resolve_mesh_settings
    return resolve_mesh_settings({}, cfg)[0]


def end_winding_pin(sim: Dict[str, Any]) -> float:
    """The k_end an optimization pins on EVERY candidate, from the saved
    Simulation block: the typed value when ``end_winding_typed`` says the user
    typed it, else 0.0 = each candidate's own built coil.  A block saved before
    the flag existed holds an auto-filled number, so it is not a pin."""
    if sim.get("end_winding_typed") is not True:
        return 0.0
    try:
        k = float(sim.get("end_winding_factor") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return k if math.isfinite(k) and k > 0.0 else 0.0


def _config_solve_inputs() -> Dict[str, Any]:
    """The inputs of an evaluation that come from the loaded machine's Simulation block and from no caller
    (``refine_proc.config_inputs``).  Never raises: a block the solve itself refuses is only another identity."""
    try:
        from motor_ai_sim.optimization.refine_proc import config_inputs
        return config_inputs(dict(get_config().get("simulation") or {}))
    except Exception as e:  # noqa: BLE001
        return {"unreadable": type(e).__name__}


def _eval_cache_key(overrides: Dict[str, float], current_a: float, steps: int,
                    coil_temp_c: float, n_periods: float, gamma_deg: float,
                    mesh_size_mm: float, min_size_mm: float, n_sectors: int,
                    pole_copy, torque_filter: bool, cfg_fp: str,
                    gap_layers: Optional[float] = None, end_winding_factor: float = 0.0,
                    rotor_eddy: bool = False, hi_fidelity: bool = False,
                    structured_gap: bool = False, airgap_macro: bool = False,
                    iron_template: bool = True, geo_mesh: bool = True,
                    element_order: int = 2, demag: Optional[bool] = None,
                    pins: Optional[Dict[str, Any]] = None,
                     sampling_purpose: Literal["standard", "optimization", "cogging_quality"] =
                     "optimization",
                     fast2d: Optional[bool] = None,
                     fp_excludes: Tuple[str, ...] = ()) -> str:
    """``fp_excludes``: the geometry keys ``cfg_fp`` was computed WITHOUT
    (``_config_fingerprint(exclude_geo_keys)``).  Their values exist nowhere
    in the key but in ``ov``, so they are never dropped as no-ops."""
    if sampling_purpose not in ("standard", "optimization", "cogging_quality"):
        raise ValueError("invalid sampling_purpose")
    payload = {
        # Key-format version.  Bumped when the MEANING of a component changes:
        # v2 = end_winding_factor is now honored by refine_proc (it used to be
        # zeroed, so every pre-v2 entry stored auto-k_end physics under whatever
        # ew the caller sent) and the fingerprint gained the mesh block.  The
        # bump orphans every pre-existing .scan_cache.jsonl entry at once —
        # cheaper than auditing which of them are poisoned.
        # v3 (2026-09-12): the SOLVER's default physics changed under an
        # unchanged config — a coil wound with k wires in hand is now solved as
        # the soldered-ends winding (kilowatts of copper on the Ø200), and a
        # delta machine's winding is driven at I_line/√3.  Every pre-v3 entry
        # for a multi-strand or delta machine carries the transposed / star
        # answer under a key that still matches its config, so the version is
        # the only honest way to retire them all.
        # v5 (2026-09-30): the reported torque is Coulomb virtual work by
        # default and a run whose Coulomb gap self-check fails is re-solved
        # with more gap layers per side — every v4 entry holds the hybrid
        # torque on the requested gap.
        # v6 (2026-09-30, owner): 1 gap layer per side by default and NO gap
        # refinement for optimization candidates — a v5 entry may hold a
        # candidate re-solved at more layers.
        # v7 (2026-10-30): ew = 0 (auto) is the BUILT COIL's k_end per
        # candidate (#507), not the semicircle — a v6 auto entry holds the
        # semicircle's end-turn copper, loss and mass.
        # v8 (2026-11-25, owner): the shaft-side convention
        # (motor_ai_sim.shaft_convention) - the core loss is a shaft load, the
        # sleeve loss is counted; a v7 entry holds the earlier efficiency,
        # power and torque per mass.  No conversion on read.
        # v9 (2026-12-24): the version is no longer how a change of the solver is told.  It was raised by hand and
        # was not raised when the resistance in the voltage equation, the loop loss of a delta and the end-winding
        # factor of a candidate changed, so a repeated sweep mixed points of both sides on one chart.  ``phys`` is
        # the digest of the solver's sources and of the material cards' content (optimization/physics_stamp), and
        # ``sim`` what the evaluation reads from the Simulation block because no caller passes it (the excitation,
        # the coupled eddy solve ...): a point solved with a block current was served for a sinusoidal one.
        # v10 (2026-12-24, owner): the iron loss is the sum over the harmonics of the card's measured table for every
        # steel (20SW1200 was on the three-coefficient formula, 20-30 % lower), and a delta winding's loop loss is in
        # the copper loss; an older entry ranks candidates by the earlier losses.  ``phys`` tells the two apart as well;
        # the version says it without the sources at hand.
        "v": (12 if _campaign_search_profile() and sampling_purpose == "optimization"
              else 11 if _campaign_fast2d(fast2d) and sampling_purpose == "optimization" else 10),
        "phys": _physics_stamp.identity(),
        "sim": _config_solve_inputs(),
        "sampling_purpose": sampling_purpose,
        # Physics the CALLER pinned for the whole run (rpm / connection / demag
        # / eddy from a descent plan).  A pinned run solves the pinned values no
        # matter what the live config says, so the key must carry them — without
        # this, a mid-run Simulation-tab edit changed the fingerprint while the
        # solve kept the pinned physics, and the entry was stored as if computed
        # with the NEW settings.
        "pins": {k: pins[k] for k in sorted(pins)} if pins else None,
        # EFFECTIVE overrides only: an override equal to the live geometry's
        # own value changes nothing about the machine, so it must not change
        # the key either.  User 2026-09-06: "I added one more parameter (the
        # bridge thickness) — why didn't it show the previous measurements on the chart?" —
        # the new sweep named rotor_house_height at its base value on a third
        # of its points, and that extra name alone made every key miss the
        # previous sweep's entries for the same machines.
        # …but ONLY where the fingerprint itself carries the base value.  A
        # sweep's fingerprint EXCLUDES its swept keys (_config_fingerprint), so
        # a swept value equal to the base was in neither half of the key — two
        # scans of one machine at 17 and at 16 turns per slot, each on a config
        # whose base was its own count, shared every key and the second was
        # served the first's torque and voltage (server, 2026-10-30, M1-L220-R3:
        # six 1400 rpm points identical, 104.509 / 103.467 / 101.615 N·m and
        # 425.88 / 421.98 / 418.05 V at both 16 and 17 turns).
        "ov": {k: round(float(v), 6) for k, v in sorted(overrides.items())
               if k in fp_excludes or not _override_is_noop(k, v)},
        "I": round(float(current_a), 4), "steps": int(steps),
        "ct": round(float(coil_temp_c), 2), "np": round(float(n_periods), 5),
        "g": round(float(gamma_deg), 4), "ms": round(float(mesh_size_mm), 4),
        "mn": round(float(min_size_mm), 4), "ns": int(n_sectors),
        "pc": pole_copy, "tf": bool(torque_filter), "cfg": cfg_fp,
        "gl": round(_resolve_gap_layers(gap_layers)[0], 2), "ew": round(float(end_winding_factor), 3),
        "re": bool(rotor_eddy), "hf": bool(hi_fidelity),
        "sg": bool(structured_gap), "am": bool(airgap_macro), "it": bool(iron_template),
        "gm": bool(geo_mesh), "eo": int(element_order),
        # Demag de-rates Br, so a demag point and a full-strength point are
        # DIFFERENT physics and must not share a cache entry.  None means the
        # eval will fall back to the config, so the KEY has to resolve the same
        # way — otherwise a demag run is served full-strength cached points.
        "dm": bool(_effective_demag(demag)),
        # ── SEEDED vs COLD is deliberately NOT in this key ─────────────────
        # (user 2026-09-06, the "once per sweep" rule).  MEASURED on the
        # sandbox 30 mm 12s14p eddy+demag case at 60 A / 12 steps, a cold run
        # against one seeded from that run's own published state:
        #   T_avg   0.393847 -> 0.392254 N·m   (-0.40 %)
        #   Br kept   97.889 ->   97.829 %     (-0.06 pp)
        #   discarded frames 15 (12 pre-pass) -> 3 (0), 204 s -> 49 s
        # i.e. inside the 0.5 % the physics-regression suite calls "the same
        # answer", and in the physically right direction: the seeded point
        # continues a magnet the parent already ratcheted, which is what a
        # sweep IS.  Keying on it would also be self-defeating — the seed state
        # changes at every point, so no two evals would ever share a key and
        # the scan cache would stop existing.  What makes this honest instead
        # of hidden is that every stored result CARRIES `demag_seeded`,
        # `warm_seeded` and `demag_seed_from` (fem_solver_2d), so a cached
        # point says for itself whose state it continued.
    }
    if sampling_purpose == "optimization" and _campaign_fast2d(fast2d):
        payload["fast2d_requested"] = True
        payload["evaluation_method"] = _fast2d.METHOD
        payload["evaluation_discretisation"] = _fast2d.DISCRETISATION
        payload["evaluation_profile"] = _fast2d.PROFILE
        if _campaign_search_profile():
            payload["search_profile"] = _fast2d.SEARCH_PROFILE
    # SLICED MAGNETS (2026-11-25): solved with sigma x factor in the field, no
    # longer full sigma + scaled watts, so an entry stored for a machine with
    # magnet_lamination > 0 before that change is other physics.  Only sliced
    # machines carry the tag; every other key is byte-identical.
    try:
        from motor_ai_sim.simulation.fem_solver_2d import (
            magnet_segmentation_cache_tag as _mseg_tag)
        _geo_eff = dict(get_config().get("geometry") or {})
        _geo_eff.update(overrides or {})
        _mseg = _mseg_tag(_geo_eff)
    except Exception:  # noqa: BLE001 — a key must never fail on a config hiccup
        _mseg = None
    if _mseg is not None:
        payload["mseg"] = _mseg
    if float(end_winding_factor or 0.0) <= 0.0:
        # THE COIL an automatic end-winding factor is billed at.  The configuration's own bend radius, overhang and leads
        # (``coil_overrides`` / ``cad_overrides``) move the copper length, its loss and its mass; they are no geometry key, so
        # two configurations of one sheet shared their points.  A tag only where such an edit applies to THIS geometry.
        try:
            from motor_ai_sim.coil_build import coil_identity, coil_parameters
            _geo_coil = dict(get_config().get("geometry") or {})
            _geo_coil.update(overrides or {})
            _coil = coil_identity(coil_parameters(_geo_coil))
        except Exception:  # noqa: BLE001 — a key must never fail on a config hiccup
            _coil = None
        if _coil is not None:
            payload["coil"] = _coil
    _cr_run = _RUN_COIL_REL.get()
    if _cr_run is not None:                      # a run at another wire cell than the stored block never shares an entry with one at it
        payload["cr"] = round(float(_cr_run), 4)
    return hashlib.md5(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _eval_healthy(out: Dict[str, Any]) -> bool:
    """True only for an eval whose FEM actually produced numbers.  A worker that
    dies mid-solve (or a solver that silently returns an empty field) can emit
    ok=true with NaN torque — caching that poisons every re-run of the sweep
    with instantly-"done" empty points, so gate both store AND load on it.

    Also rejects an eval whose nonlinear solve did NOT converge.  refine_proc
    raises on that case, so a fresh eval can never reach here unhealthy on this
    count; the check exists for cache lines and for any future path that returns
    the stamp instead of raising."""
    try:
        r = out.get("res") if isinstance(out.get("res"), dict) else out
        if r.get("nonlinear_converged") is False:
            return False
        # A mesh-build fallback (template → gmsh, structured gap → free gap)
        # produces numbers whose ripple floor is NOT comparable with a cleanly
        # built run — refine_proc rejects such evals outright, so a fresh one
        # cannot reach here; the check guards CACHE lines written before that
        # gate and any path that stores the stamp instead of raising.
        if r.get("mesh_build_events"):
            return False
        t = r.get("T_em_Nm")
        return isinstance(t, (int, float)) and math.isfinite(float(t))
    except Exception:  # noqa: BLE001
        return False


def _warm_eval_cache() -> None:
    """First touch of a workspace's eval cache: read its own jsonl mirror."""
    if _WSP.state().flag("optimization.eval_cache_loaded"):
        return
    _load_eval_cache()


def _load_eval_cache() -> None:
    _WSP.state().set_flag("optimization.eval_cache_loaded", True)
    try:
        p = _eval_cache_path()
        if os.path.exists(p):
            n_bad = 0
            with open(p, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                        if not _eval_log.servable_cache_record(rec):
                            # schema 2: a failed / infeasible / value-less
                            # line is a LOG row, never a cache hit.
                            continue
                        if not _eval_healthy(rec["v"]):
                            n_bad += 1
                            continue
                        _EVAL_CACHE[rec["k"]] = rec["v"]   # later lines win (re-computed)
                    except Exception:  # noqa: BLE001
                        pass
            # Lines written BEFORE the convergence gate carry no stamp, so they
            # cannot be checked — they are kept (re-running them costs hours of
            # FEM) but counted out loud, because "unverified" is not "converged".
            n_unver = sum(
                1 for v in _EVAL_CACHE.values()
                if not isinstance((v.get("res") if isinstance(v.get("res"), dict)
                                   else v).get("nonlinear_converged"), bool))
            log.info("loaded %d cached FEM evals from %s (skipped %d unhealthy, "
                     "%d predate the convergence gate — unverified, not proven "
                     "converged)", len(_EVAL_CACHE), p, n_bad, n_unver)
    except Exception as _e:  # noqa: BLE001
        log.warning("could not load eval cache: %s", _e)


_RES_KEYS = ("T_em_Nm", "efficiency", "torque_per_mass_Nm_kg", "T_ripple_pct",
             "P_loss_total_W", "P_cu_W", "P_cu_dc_W", "P_cu_ac_W", "P_fe_W",
             "P_mag_W", "P_shaft_W", "mass_total_kg", "V_peak",
             "V1_phase_V", "THD_pct", "THD_LL_pct", "Kt_Nm_per_Arms",
             # The eddy-settle verdict rides WITH the numbers it qualifies
             # (user, 2026-09-07).  This tuple is what a stored sweep is
             # reduced to when it re-seeds the eval cache; dropping the
             # verdict here would hand the panel a point that silently reads
             # as settled while its P_mag / P_shaft / η are start-up values.
             "eddy_settled", "eddy_capped", "eddy_settle_residual",
             "eddy_settle_tol",
             # …and the steady-state verdict / method of the eddy solve
             # (second Codex review 2026-10-03): a demag transient or an
             # experimental result must not re-seed the cache as a steady one
             "steady_state", "steady_state_note", "demag_settled", "demag_warning",
             "eddy_method", "eddy_method_requested", "eddy_method_note",
             "eddy_method_fallback_reason",
             "tdm_experimental", "qualified",
             "cogging_sampling_purpose", "cogging_target_raw_samples_per_cycle",
             "cogging_cycles_per_electrical_period",
             "cogging_min_required_steps_per_period",
             "cogging_final_quality_min_required_steps_per_period",
             "cogging_raw_samples_per_cycle", "cogging_sampling_sufficient",
             "cogging_sampling_final_quality_sufficient",
             "cogging_sampling_auto_raised", "cogging_sampling_reason",
             # The candidate's Coulomb gap self-check (never refined; flagged).
             "torque_method", "gap_layers_per_side", "n_steps_per_period_solved", "steps_snapped", "coil_rel_solved",
             "demag_prepass_frames", "ripple_self_check_rel",
             "ripple_mesh_limited", "gap_layers_persist", "gap_layers_note",
             # The end-winding factor the point was billed at and whose it was
             # (typed pin / the point's own coil), owner 2026-10-30.
             "k_end_used", "k_end_source", "method", "fast2d_requested",
             "fast2d_refusal", "fast2d", "fast2d_method", "fast2d_profile",
             "static_demag_state",
             "field_method", "axis_method", "axis_refusal", "daxis_source", "daxis_policy")


def _store_eval(key: str, res: Dict[str, Any]) -> None:
    if not _eval_healthy(res):   # never cache a NaN/empty eval (see _eval_healthy)
        return
    with _eval_cache_lock:
        if key in _EVAL_CACHE:   # same inputs already cached → no duplicate file write
            return
        _EVAL_CACHE[key] = res
        try:
            line = {"k": key, "v": res}
            try:
                # schema 2: provenance beside the value ("m"), optional for
                # readers -- the cache itself only ever reads "k" and "v".
                camp = _eval_log.current()
                line["m"] = _eval_log.build_meta(
                    status=_eval_log.STATUS_OK,
                    camp=(camp.snapshot() if camp else None),
                    res=(res.get("res") if isinstance(res.get("res"), dict)
                         else res))
                line["m"]["cfg_fp"] = _config_fingerprint()
            except Exception:  # noqa: BLE001 — provenance must not lose the value
                line.pop("m", None)
            # already inside `with _eval_cache_lock` -- do not re-take it.
            # "v" is stored verbatim (NaN/inf allowed, as before this change);
            # only the "m" provenance block is strict-JSON (build_meta cleans it).
            _eval_log.append_line(_eval_cache_path(), line, allow_nan=True)
        except Exception as _e:  # noqa: BLE001
            log.warning("could not persist eval: %s", _e)


def _log_eval_failure_cache(key: str, out: Optional[Dict[str, Any]], *,
                            overrides=None, current_a=None, gamma_deg=None,
                            pre_solve: bool = False,
                            cfg_fp: Optional[str] = None) -> None:
    """Append a failed / infeasible sweep point to ``.scan_cache.jsonl`` as a
    LOG line ``{"k", "m", "inputs"}`` -- no ``"v"``, so the cache loader skips it
    and it can never be served as a hit.  Never enters ``_EVAL_CACHE``."""
    try:
        if isinstance(out, dict) and (out.get("ok") or out.get("cancelled")):
            return
        status, eclass = _eval_log.classify_result(out)
        camp = _eval_log.current()
        m = _eval_log.build_meta(
            status=status, camp=(camp.snapshot() if camp else None),
            error=(out or {}).get("error"), error_class=eclass,
            pre_solve=pre_solve)
        m["cfg_fp"] = cfg_fp or _config_fingerprint()
        line = {"k": key, "m": m,
                "inputs": {"overrides": overrides, "current_a": current_a,
                           "gamma_deg": gamma_deg}}
        _eval_log.append_line(_eval_cache_path(), _eval_log.clean(line),
                              lock=_eval_cache_lock)
    except Exception as _e:  # noqa: BLE001
        log.debug("could not log failed sweep point: %s", _e)


_load_eval_cache()   # warm the cache from disk so it survives a backend restart
# Concurrent FEM subprocesses.  Each refine_proc is one process pinned to a
# single core, so this is effectively "how many cores the optimizer uses".
#
# RULE (fix C, 2026-09-24):  workers = min(8, max(2, physical_available − 2)).
#   * physical_available = PHYSICAL cores this process may actually run on —
#     its CPU affinity (a container's cpuset) mapped to distinct cores via
#     sysfs, capped by a cgroup CPU quota.  SMT siblings do not count: a
#     candidate is a memory-bound single-thread FEM solve, and two on one core
#     share its caches and FPU.
#   * − 2 keeps two cores for the uvicorn event loop, the descent daemon and
#     the owner's interactive Simulation run (the previous rule's reserve).
#   * ≤ 8: MEASURED throughput ceiling.  Ryzen AI 9 HX 370 (12 cores / 24
#     threads, dual-channel LPDDR5x), one wave of new-geometry candidates, 1
#     BLAS thread each: 8 workers 238 cand/h, 12 workers 208 (−12 %); with the
#     A+B candidates 575 vs 560.  Past ~8 concurrent solves the shared L3 and
#     the two memory channels are the limit, not the cores, and both machines
#     this runs on (the workstation, the Hetzner AX42 8C/16T Ryzen 7 PRO
#     8700GE) are dual-channel desktop platforms.  6 × 2 BLAS threads measured
#     worse than either, so the pool stays one thread per child.
#   Workstation → min(8, 12 − 2) = 8.  AX42 container (cpuset 0-11 = all 8
#   cores, quota 12 CPUs) → min(8, 8 − 2) = 6.
# FEM_SCAN_WORKERS overrides the rule.
_SCAN_WORKERS_CAP = 8


def _cgroup_cpu_quota() -> Optional[float]:
    """CPUs granted by a cgroup quota (v2 ``cpu.max`` / v1 cfs), or None."""
    try:
        with open("/sys/fs/cgroup/cpu.max") as fh:
            q, per = fh.read().split()[:2]
        if q != "max" and float(per) > 0:
            return float(q) / float(per)
        return None
    except (OSError, ValueError):
        pass
    try:
        with open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us") as fh:
            q = float(fh.read().strip())
        with open("/sys/fs/cgroup/cpu/cpu.cfs_period_us") as fh:
            per = float(fh.read().strip())
        return (q / per) if q > 0 and per > 0 else None
    except (OSError, ValueError):
        return None


def _physical_cores_available() -> int:
    """Physical cores this process may run on (affinity ∩ quota), ≥ 1."""
    logical = os.cpu_count() or 8
    n: Optional[int] = None
    try:
        allowed = sorted(os.sched_getaffinity(0))      # Linux only
    except (AttributeError, OSError):
        allowed = None
    if allowed:
        try:
            cores = set()
            for c in allowed:
                base = "/sys/devices/system/cpu/cpu%d/topology/" % int(c)
                with open(base + "core_id") as fh:
                    core = fh.read().strip()
                with open(base + "physical_package_id") as fh:
                    pkg = fh.read().strip()
                cores.add((pkg, core))
            n = len(cores) or None
        except OSError:
            n = None
        if n is None:                                   # no sysfs: SMT guess
            n = len(allowed) // 2 if len(allowed) > 4 else len(allowed)
    if n is None:
        try:
            import psutil as _ps
            n = _ps.cpu_count(logical=False) or None
        except Exception:                               # noqa: BLE001
            n = None
    if n is None:
        n = logical // 2 if logical > 4 else logical    # SMT/HT → physical ≈ logical/2
    q = _cgroup_cpu_quota()
    if q:
        n = min(n, max(1, int(q)))
    return max(1, int(n))


def _scan_worker_env_override() -> Optional[int]:
    """``FEM_SCAN_WORKERS`` as an int, or None when unset / unreadable."""
    env = os.environ.get("FEM_SCAN_WORKERS")
    if env:
        try:
            return max(1, int(env))
        except ValueError:
            pass
    return None


def _scan_worker_count() -> int:
    env = _scan_worker_env_override()
    if env is not None:
        return env
    return min(_SCAN_WORKERS_CAP, max(2, _physical_cores_available() - 2))
_SCAN_WORKERS = _scan_worker_count()   # 8 on the 12-core workstation, 6 on the AX42


# ── ONE CPU BUDGET FOR ALL CONCURRENT OPTIMIZER JOBS (2026-09-24, item 4) ────
# The rule above sizes ONE job for the machine.  The server runs the job queue
# with QUEUE_WORKERS=2, so two optimizations (a sweep and an auto run, or two
# accounts' descents) can run at once — and each sized itself for the whole
# box: 2 × 6 eval children on the AX42's 8 cores, every one of them a
# memory-bound single-thread FEM solve.  Past the core count that is not more
# throughput, it is every candidate running slower and the hang cap pricing
# them as hangs.
#
# So the rule is a BUDGET shared by the optimizer jobs that are running:
#     share = max(1, budget // active_optimizer_jobs)
# enforced per eval (not only per pool): every eval subprocess of a registered
# job takes a slot before it starts and gives it back when it ends, and a job
# may hold at most `share` slots.  The share is re-evaluated at every eval
# start, so when a second job starts the first one drains down to its share
# as its in-flight evals finish (nothing running is killed), and when the
# second job ends the first one grows back.  A job sizes its thread pool with
# the share it saw at start (wave arithmetic, quotes); the limiter is what
# actually holds the total at the budget.
#   Workstation, 1 job: 8.  AX42, 1 job: 6; 2 jobs: 3 + 3.
# FEM_SCAN_WORKERS still OVERRIDES: set, it is every job's own worker count
# and no sharing is applied — an explicit operator number is taken literally.
# Evals outside a registered job (a Sweep point's Apply check, the baseline
# line button, a picked point's re-check) are single solves and are not
# throttled, exactly like an interactive Simulation run.
import contextlib as _contextlib_o
import contextvars as _ctxv_o
import itertools as _itertools_o

_OPT_JOB = _ctxv_o.ContextVar("optimizer_job_token", default=None)
#: The magnet temperature [C] a Descent / Auto run was started with (typed in the Simulation tab), or None = the card as written.
#: Set by ``_OptimizerJob``; the pool workers run in a copy of the context, so every eval of the campaign reads it in ``_subprocess_eval``
#: when its caller passed none.  None changes nothing: the eval is the one it always was.
_RUN_MAGNET_T = _ctxv_o.ContextVar("optimizer_run_magnet_temp_c", default=None)
#: the range a magnet temperature may be asked for (the Simulation field's own); NaN / Infinity fail it
_MAGNET_T_MIN, _MAGNET_T_MAX = -60.0, 350.0
#: The objective settings (penalties, hard limits) of the run this thread works for: ``{group name: dict}``, set by ``_OptimizerJob``.
_RUN_SETTINGS = _ctxv_o.ContextVar("optimizer_run_settings", default=None)
_RUN_SETTING_GROUPS: "List[_RunSettings]" = []


class _RunSettings(MutableMapping):
    """One group of objective settings of a run, under its old module-level name.

    Several people may each have a run going (the job queue runs more than one campaign at a time), and a plain module dict was
    ONE for all of them: starting a second run replaced the limits and the ripple weight the first one was being judged by.
    Outside a run the group is the workspace's own (what ``begin_descent_state`` writes).  A run takes its own copy when it is
    started and every eval thread of it reads that copy; what the run changes (the ripple ramp) also shows in the workspace's."""

    def __init__(self, name: str, **defaults: Any) -> None:
        self._name = str(name)
        self._off = dict(defaults)
        self._ws = _WSP.ws_map("optimization.run_settings." + self._name, 16, seed=lambda: dict(defaults))
        _RUN_SETTING_GROUPS.append(self)

    def _target(self):
        run = _RUN_SETTINGS.get()
        return self._ws if run is None else run[self._name]

    def __getitem__(self, key):
        return self._target()[key]

    def __setitem__(self, key, value) -> None:
        self._ws[key] = value
        run = _RUN_SETTINGS.get()
        if run is not None:
            run[self._name][key] = value

    def __delitem__(self, key) -> None:
        del self._target()[key]

    def __iter__(self):
        return iter(list(self._target()))

    def __len__(self) -> int:
        return len(self._target())

    def __repr__(self) -> str:                                  # pragma: no cover
        return "<%s %r>" % (self._name, dict(self))


def _capture_run_settings(judged: bool = True) -> Dict[str, Dict[str, Any]]:
    """The objective settings as they stand for the caller, for the run it is about to start.  ``judged=False`` = none of them:
    a sweep, a refinement and a screening study only report, and the limits of a search must not reach their evaluations."""
    return {g._name: dict(g if judged else g._off) for g in _RUN_SETTING_GROUPS}


def _bind_run_settings(fn, judged: bool = True):
    """``fn`` run with the objective settings as they stand NOW (the worker may wait in the job queue for a long time);
    ``judged=False``: with none (see ``_capture_run_settings``).  The materials of the request go with them."""
    held = _capture_run_settings(judged)
    fn = _bind_materials(fn)

    @functools.wraps(fn)
    def _run(*a, **kw):
        tok = _RUN_SETTINGS.set(held)
        try:
            return fn(*a, **kw)
        finally:
            _RUN_SETTINGS.reset(tok)
    return _run


_opt_jobs_cond = threading.Condition()
_opt_jobs_inflight: Dict[int, int] = {}          # token -> evals in flight
_opt_jobs_kind: Dict[int, str] = {}              # token -> "scan" / "descent" / …
_opt_job_ids = _itertools_o.count(1)


def _optimizer_worker_budget() -> int:
    """The CPU budget (eval children) all optimizer jobs share."""
    return min(_SCAN_WORKERS_CAP, max(2, _physical_cores_available() - 2))


def _optimizer_active_jobs() -> int:
    with _opt_jobs_cond:
        return len(_opt_jobs_inflight)


def _optimizer_share(n_active: Optional[int] = None) -> int:
    """Eval children ONE job may run now (FEM_SCAN_WORKERS overrides)."""
    env = _scan_worker_env_override()
    if env is not None:
        return env
    if n_active is None:
        n_active = _optimizer_active_jobs()
    return max(1, _optimizer_worker_budget() // max(1, int(n_active)))


class _OptimizerJob:
    """Register the calling thread's optimizer job for the lifetime of a
    ``with`` block.  ``workers`` = the share at start (pool size / quotes)."""

    def __init__(self, kind: str, binding: "Optional[_MB.MachineBinding]" = None,
                 magnet_temp_c: Optional[float] = None):
        self.kind = str(kind or "")
        self._settings_tok = None
        self._magnet_t = magnet_temp_c
        self._magnet_tok = None
        self.token: Optional[int] = None
        self.workers = 1
        self._ctx_tok = None
        self._camp_cm = None
        self._binding = binding
        self._bind_tok = None

    def __enter__(self) -> "_OptimizerJob":
        with _opt_jobs_cond:
            self.token = next(_opt_job_ids)
            _opt_jobs_inflight[self.token] = 0
            _opt_jobs_kind[self.token] = self.kind
            n = len(_opt_jobs_inflight)
        self.workers = _optimizer_share(n)
        self._ctx_tok = _OPT_JOB.set(self.token)
        if self._magnet_t is not None:
            self._magnet_tok = _RUN_MAGNET_T.set(float(self._magnet_t))
        if _RUN_SETTINGS.get() is None:
            self._settings_tok = _RUN_SETTINGS.set(_capture_run_settings(judged=self.kind != "scan"))
        # THE MACHINE THIS RUN STARTED ON (incident 2026-10-29, see
        # machine_binding): every eval of the campaign - pool workers included,
        # they run in a copy of this context - is checked against it.  A caller
        # that knows the moment the run was REQUESTED (the scan route; the
        # campaign may wait in the job queue) hands its own capture in.
        if _MB.current() is None:
            self._bind_tok = _MB.CURRENT.set(self._binding or _MB.MachineBinding(
                lambda keys: _config_fingerprint(keys),
                what={"scan": "FEM scan"}.get(self.kind, "the %s run" % self.kind)))
        # One campaign id per optimisation / sweep run, visible to every pool
        # worker (WorkspaceThreadPoolExecutor copies the whole context) so
        # every eval row of the run carries it (eval_log, schema 2).
        self._camp_cm = _eval_log.campaign(
            self.kind, stage=(_eval_log.STAGE_SWEEP if self.kind == "scan"
                              else _eval_log.STAGE_FREE))
        self._camp_cm.__enter__()
        log.info("optimizer job %s started: %d concurrent optimizer job(s), "
                 "%d eval worker(s) for this one (budget %d%s)", self.kind, n,
                 self.workers, _optimizer_worker_budget(),
                 ", FEM_SCAN_WORKERS override" if _scan_worker_env_override()
                 is not None else "")
        return self

    def __exit__(self, *exc) -> None:
        if self._camp_cm is not None:
            try:
                self._camp_cm.__exit__(None, None, None)
            except Exception:    # noqa: BLE001 — logging must never break a run
                pass
            self._camp_cm = None
        try:
            _OPT_JOB.reset(self._ctx_tok)
        except (ValueError, RuntimeError):    # reset from another context
            pass
        if self._magnet_tok is not None:
            try:
                _RUN_MAGNET_T.reset(self._magnet_tok)
            except (ValueError, RuntimeError):
                pass
            self._magnet_tok = None
        if self._settings_tok is not None:
            try:
                _RUN_SETTINGS.reset(self._settings_tok)
            except (ValueError, RuntimeError):
                pass
            self._settings_tok = None
        if self._bind_tok is not None:
            try:
                _MB.CURRENT.reset(self._bind_tok)
            except (ValueError, RuntimeError):
                pass
            self._bind_tok = None
        with _opt_jobs_cond:
            _opt_jobs_inflight.pop(self.token, None)
            _opt_jobs_kind.pop(self.token, None)
            _opt_jobs_cond.notify_all()


def _optimizer_slot_acquire() -> Optional[int]:
    """Take one eval slot for the calling job (blocks while the job is at its
    share).  None when the caller is not inside a registered job."""
    token = _OPT_JOB.get()
    if token is None:
        return None
    with _opt_jobs_cond:
        while token in _opt_jobs_inflight and \
                _opt_jobs_inflight[token] >= _optimizer_share(len(_opt_jobs_inflight)):
            _opt_jobs_cond.wait(timeout=1.0)
        if token not in _opt_jobs_inflight:      # job ended under us: run anyway
            return None
        _opt_jobs_inflight[token] += 1
    return token


def _optimizer_slot_release(token: Optional[int]) -> None:
    if token is None:
        return
    with _opt_jobs_cond:
        if token in _opt_jobs_inflight:
            _opt_jobs_inflight[token] = max(0, _opt_jobs_inflight[token] - 1)
        _opt_jobs_cond.notify_all()


def _optimizer_job(kind: str):
    """Decorator: run a campaign worker as ONE registered optimizer job."""
    def deco(fn):
        import functools as _ft

        @_ft.wraps(fn)
        def _wrapped(*a, **kw):
            with _OptimizerJob(kind, binding=kw.pop("binding", None), magnet_temp_c=kw.pop("run_magnet_temp_c", None)):
                return fn(*a, **kw)
        return _wrapped
    return deco


def _job_workers() -> int:
    """Pool size for the job running on this thread: its share at job start
    (the limiter enforces the live share per eval).  Outside a job: the rule."""
    token = _OPT_JOB.get()
    if token is None:
        return _scan_worker_count()
    return _optimizer_share()


# ── Measured eval cost ───────────────────────────────────────────────────────
# Project rule: a run says what it COSTS before it starts.  The only honest
# number is one this machine measured, so every subprocess eval is timed and the
# MEDIAN is kept (median, not mean: one 300 s timeout must not triple the
# quote).  Persisted next to the config so the estimate survives a restart, and
# the sample count travels with it — a quote from 3 evals is labelled as such.
_EVAL_SECS: List[float] = []
# …and the same window for SEEDED evals kept apart (user 2026-09-06).  A point
# that continues the previous one's eddy field and Br map skips the warm-up
# march and the whole demag pre-pass period, so it is a different price — on the
# sandbox eddy+demag case 49 s against 204 s.  Pooling the two would quote a
# sweep's second-through-Nth points at a cost only its FIRST point pays.
_EVAL_SECS_SEEDED: List[float] = []
_eval_secs_lock = threading.Lock()
_EVAL_SECS_MAX = 200          # rolling window
_EVAL_RATE_FLUSH_EVERY = 10   # persist at most every N evals


def _eval_rate_path() -> str:
    return os.path.abspath(os.path.join(_config_dir_o(), ".eval_rate.json"))


def _load_eval_rate() -> None:
    try:
        p = _eval_rate_path()
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                blob = json.load(fh)
            secs = [float(x) for x in (blob.get("samples") or []) if float(x) > 0]
            # `samples_seeded` is absent in a file written before 2026-09-06 —
            # those samples stay in the combined pool, which is what they are.
            sec_s = [float(x) for x in (blob.get("samples_seeded") or [])
                     if float(x) > 0]
            with _eval_secs_lock:
                _EVAL_SECS.extend(secs[-_EVAL_SECS_MAX:])
                _EVAL_SECS_SEEDED.extend(sec_s[-_EVAL_SECS_MAX:])
    except Exception as _e:  # noqa: BLE001
        log.debug("no persisted eval rate: %s", _e)


def _save_eval_rate() -> None:
    try:
        with _eval_secs_lock:
            samples = list(_EVAL_SECS)
            samples_s = list(_EVAL_SECS_SEEDED)
        tmp = _eval_rate_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"samples": samples[-_EVAL_SECS_MAX:],
                       "samples_seeded": samples_s[-_EVAL_SECS_MAX:]}, fh)
        os.replace(tmp, _eval_rate_path())
    except Exception as _e:  # noqa: BLE001
        log.debug("could not persist eval rate: %s", _e)


def _record_eval_seconds(dt: float, seeded: bool = False) -> None:
    """Time ONE subprocess eval.  Best-effort; never breaks an eval.

    ``seeded`` = this eval continued a previous point's eddy + Br state, so it
    solved neither the warm-up march nor the demag pre-pass.  Its seconds go
    into their own window as well, because a quote built from a pool of both
    prices is a quote of neither."""
    try:
        if not (math.isfinite(dt) and dt > 0):
            return
        with _eval_secs_lock:
            _EVAL_SECS.append(float(dt))
            if len(_EVAL_SECS) > _EVAL_SECS_MAX:
                del _EVAL_SECS[:-_EVAL_SECS_MAX]
            if seeded:
                _EVAL_SECS_SEEDED.append(float(dt))
                if len(_EVAL_SECS_SEEDED) > _EVAL_SECS_MAX:
                    del _EVAL_SECS_SEEDED[:-_EVAL_SECS_MAX]
            n = len(_EVAL_SECS)
        if n % _EVAL_RATE_FLUSH_EVERY == 0:
            _save_eval_rate()
    except Exception:  # noqa: BLE001
        pass


# Fallback quote when this machine has never measured an eval.  A P2 honest eval
# is ~2× a plain transient at the same frame count; the perf work put a warm
# frame at ~1.2 s, so ~2.4 s/frame is the standing estimate.
_EVAL_S_PER_FRAME_DEFAULT = 2.4


#: steps/period an optimizer candidate screens at when the Simulation tab holds
#: only its eddy-run default (72) — the tab default screening has always used.
OPT_SCREEN_STEPS_PER_PERIOD = 40   # RETIRED: kept only so old imports resolve; the descent reads the Optimization preset


def measured_eval_seconds(steps_per_period: int = 36,
                          seeded: Optional[bool] = None) -> Dict[str, Any]:
    """Median measured seconds per FEM eval + how many samples back it.

    Returns ``{"s_per_eval", "n_samples", "source"}``.  source='measured' when
    this machine has timed evals, 'estimate' when the frame-count fallback is
    used — the caller SHOWS which, because a quote nobody measured is a guess
    and must not be printed as a measurement.

    ``seeded=True`` asks for the price of a point that CONTINUES the previous
    one's eddy + Br state — the price all but the first point of a sweep pays
    since 2026-09-06 — and falls back to the combined window until this machine
    has actually timed one, so a fresh install still quotes something measured
    rather than nothing.  source says 'measured-seeded' when the seeded window
    answered.
    """
    if seeded:
        with _eval_secs_lock:
            s_seeded = sorted(_EVAL_SECS_SEEDED)
        if s_seeded:
            mid = len(s_seeded) // 2
            med = (s_seeded[mid] if len(s_seeded) % 2
                   else 0.5 * (s_seeded[mid - 1] + s_seeded[mid]))
            return {"s_per_eval": round(float(med), 2),
                    "n_samples": len(s_seeded), "source": "measured-seeded"}
    with _eval_secs_lock:
        samples = sorted(_EVAL_SECS)
    if samples:
        mid = len(samples) // 2
        med = (samples[mid] if len(samples) % 2
               else 0.5 * (samples[mid - 1] + samples[mid]))
        return {"s_per_eval": round(float(med), 2), "n_samples": len(samples),
                "source": "measured"}
    return {"s_per_eval": round(_EVAL_S_PER_FRAME_DEFAULT * max(4, int(steps_per_period)), 2),
            "n_samples": 0, "source": "estimate"}


_load_eval_rate()


# ── One eval = one core, for real this time ──────────────────────────────────
# The pool above runs _SCAN_WORKERS eval subprocesses at once "each pinned to a
# single core".  Nothing was actually pinning them: BLAS/LAPACK inside each
# subprocess opened its own thread pool sized to the whole machine, so 10
# concurrent evals asked for ~10x the cores that exist and every one of them ran
# at a fraction of its solo speed.
#
# MEASURED (2026-08-05, 12 physical cores, 10 workers, the CIANO20 150_35 at
# 48 frames): a screening wave of 10 evals had not returned a single result
# after 18 minutes, while one eval running alongside it finished in 5.7 — the
# pool was thrashing, not computing.  Pinning each subprocess to one thread and
# letting the POOL provide the parallelism is what the design already claimed.
#
# It also buys reproducibility: a threaded BLAS reduction sums in whatever order
# the threads finish, so the same solve can differ in the last few ulp run to
# run.  At one thread the order is fixed and an eval is bit-identical to itself —
# which is what lets the screening descent treat its finite differences as exact
# and skip paying for replicate evaluations (docs/SCREENING_DESCENT.md).
# Built PER CALL by `_eval_env_for` — see `_base_eval_env` — and NOT captured at
# import.  It was a module constant snapshotted from `os.environ` the moment
# this file was first imported, which is wrong twice over: an env change after
# start-up never reached an eval, and (migration Stage 1) the subprocess
# inherited whatever `MOTOR_AI_SIM_CONFIG` the SERVER started with, so on a
# multi-user box every subprocess eval would have solved the OWNER'S machine
# while the caller waited for an answer about their own.
_EVAL_THREAD_KEYS = ("MKL_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                     "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")


# Evals a fan-out runs at the same time (set around its submits; the
# workspace pool copies the context into its workers).  None = a single eval.
_EVAL_SIBLINGS = _ctxv_o.ContextVar("eval_siblings", default=None)


@_contextlib_o.contextmanager
def _evals_together(n: int):
    """The evaluations submitted inside run up to ``n`` at a time.  Each one's memory guard then counts on the n-th part of the
    container and changes to the marching method when its solve does not fit.  Only the sweep said it: every other fan-out let each
    of its solves count on the whole container, and the container was killed with all of them (five searches, most of them in their
    final solves, after hours of work)."""
    tok = _EVAL_SIBLINGS.set(max(1, int(n)))
    try:
        yield
    finally:
        _EVAL_SIBLINGS.reset(tok)


def _free_memory_mb() -> Optional[float]:
    """Memory the evaluations may still take (MB): what is left under the container's limit or free on the machine, the smaller of
    the two.  ``None`` when neither can be read."""
    try:
        from motor_ai_sim.solve_pool import _mem_available
        left = _mem_available()
    except Exception:  # noqa: BLE001 - planning only
        return None
    return None if left is None else float(left) / 2.0 ** 20


def _fit_in_memory(n: int, need_mb: Any) -> int:
    """``n`` evaluations at a time, or as many as the free memory holds when each needs ``need_mb`` (MEASURED on one of them, at the
    same steps and gap rows); one at least.  The 0.85 is the share the solver's own guard allows, the 1.05 the spread of the meshes
    of neighbouring designs.  Need or memory unknown: ``n``."""
    need, free = _pareto._f(need_mb), _free_memory_mb()
    if not need or need <= 0 or not free or free <= 0:
        return max(1, int(n))
    return max(1, min(int(n), int(0.85 * free / (1.05 * need))))


# The wire cell (coil_rel) a RUN solves with when it is not the one in the machine's stored Mesh block: the Optimization / Simulation
# preset's own cell, or the user's override (owner 2026-11-24).  None = the stored block, exactly as before.  Set by
# ``_with_run_coil`` around the run's worker (the pool copies the context into its workers), written to the eval subprocess as
# MOTRES_RUN_COIL_REL by ``_base_eval_env`` and read in ``refine_proc.run_one``; part of ``_eval_cache_key``.  Never written to the
# machine's stored settings.
_RUN_COIL_REL = _ctxv_o.ContextVar("run_coil_rel", default=None)


def _run_coil_of(rec: Any) -> Optional[float]:
    """The per-run wire cell a settings record carries (``coil_rel_override``), or None."""
    try:
        v = rec.get("coil_rel_override") if isinstance(rec, dict) else None
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _with_run_coil(fn, rec):
    """``fn`` wrapped so that it runs with the record's per-run wire cell set (no wrapper when the record has none)."""
    cr = _run_coil_of(rec)
    if cr is None:
        return fn

    @functools.wraps(fn)
    def _run(*a, **k):
        tok = _RUN_COIL_REL.set(cr)
        try:
            return fn(*a, **k)
        finally:
            _RUN_COIL_REL.reset(tok)
    return _run


def _run_coil_worker(get_rec):
    """Decorator for a campaign WORKER: the worker itself establishes the run's wire cell from the run's own stored settings record
    (``get_rec(args, kwargs)``), before any cache access or evaluation, so every entry point (a live run, a resume after a restart,
    the headless runner) gets it, and nothing else has to wrap the call.  Removed again when the worker returns (a reused
    worker process starts its next job without it)."""
    def deco(fn):
        @functools.wraps(fn)
        def _w(*a, **k):
            try:
                rec = get_rec(a, k)
            except Exception:                    # noqa: BLE001 - no record, no override
                rec = None
            tok = _RUN_COIL_REL.set(_run_coil_of(rec))     # unconditional, None included: a nested unstamped worker must not inherit the outer cell
            try:
                return fn(*a, **k)
            finally:
                _RUN_COIL_REL.reset(tok)
        return _w
    return deco


def _descent_rec(a, k):
    with _descent_lock:
        return (_descent_state or {}).get("mesh_preset")


def _base_eval_env() -> Dict[str, str]:
    """The eval subprocess's environment, fresh, with the caller's WORKSPACE in it.

    ``refine_proc`` is a bare interpreter: no request, no ContextVar, nothing but
    what this dict says.  ``MOTOR_AI_SIM_CONFIG`` is the only channel it has, and
    ``config.config_path()`` is exactly the file the caller's workspace resolves
    to — so the subprocess reads the same machine the request is about.
    """
    env = dict(os.environ)
    env.update({k: "1" for k in _EVAL_THREAD_KEYS})
    try:
        from motor_ai_sim.config import config_path as _resolve_cfg_path
        env["MOTOR_AI_SIM_CONFIG"] = str(_resolve_cfg_path())
    except Exception as _exc:           # noqa: BLE001
        # SINGLE-USER: the env already names the only machine there is, so a
        # failure here changes nothing and must not cost an eval.
        # LAYERED: falling through would hand the subprocess whatever
        # ``MOTOR_AI_SIM_CONFIG`` the SERVER started with — the identity/starter
        # machine — and the eval would answer about a motor nobody asked about
        # (2026-09-20: six sweep points rejected against the starter's slot).
        # Never solve an impossible machine silently: refuse, loudly.
        if _WSP.layering():
            raise RuntimeError(
                "cannot resolve this caller's motor config for an eval "
                "subprocess (%s) — refusing to evaluate on the process "
                "machine" % _exc) from _exc
    env["SB_SEED_FROM_PREVIOUS"] = "1"
    # How many evals of this pool run together: the TDM memory guard divides
    # the container limit by it.  Unset outside a fan-out, so a single eval
    # reads the guard exactly as before.
    _sibs = _EVAL_SIBLINGS.get()
    if _sibs and int(_sibs) > 1:
        env["SB_TDM_SIBLINGS"] = str(int(_sibs))
    else:
        env.pop("SB_TDM_SIBLINGS", None)
    _cr = _RUN_COIL_REL.get()
    if _cr is not None:
        env["MOTRES_RUN_COIL_REL"] = repr(float(_cr))
    else:
        env.pop("MOTRES_RUN_COIL_REL", None)      # a value inherited from the server's own environment never reaches an eval
    from motor_ai_sim.simulation.pardiso_runtime import pardiso_subprocess_env
    return pardiso_subprocess_env(env)


def __getattr__(name):
    """``_EVAL_ENV`` survives as a NAME — tests/test_warm_seed.py reads it to
    pin ``SB_SEED_FROM_PREVIOUS`` — but it is now a fresh dict per read.

    ``_scan_thread`` likewise: per workspace since Stage 3, readable by name,
    and a plain assignment from outside shadows the slot for the rest of the
    process (the accessors above honour it), which is the old behaviour."""
    if name == "_EVAL_ENV":
        return _base_eval_env()
    if name == "_scan_thread":
        return _WSP.state().flag(_SLOT_SCAN_THREAD)
    raise AttributeError(name)


# ── EACH POINT CONTINUES THE PREVIOUS ONE ────────────────────────────────────
# User, 2026-09-06: "we already agreed that the demagnetization pass is done
# once per sweep only; the geometry changes are small, and each next
# calculation is seeded from the previous one."  Sweep points had regressed
# from 700-800 s to 1100-1700 s because every subprocess eval started COLD — a
# full eddy warm-up march from zero plus, with demag on, a whole extra
# electrical period of demag pre-pass.
#
# This flag is read by the solver (`fem_solver_2d._seed_from_previous`) and set
# HERE and nowhere else, so it applies to sweep / optimizer / descent evals and
# NOT to the interactive Simulation run, which keeps the 2026-09-05
# reproducibility behaviour bit for bit.  It only widens which cached state a
# run may CONTINUE; the settle test at the eddy handoff still decides whether
# the seed was usable, so a bad seed costs a warm-up period, never an answer.
# (Set in `_base_eval_env` above, on every env this module builds.)


def _eval_env_for(threads: Optional[int]) -> Dict[str, str]:
    """The eval subprocess environment: pinned to ONE thread (bit-identical
    evals, see above) unless the caller asks for more.

    The only caller that does is the sweep's SOLO seed point (2026-09-08, user:
    "why did the first point take so long to compute?" — 29 min alone on one core out of
    24 while nine workers sat idle).  That point runs by itself precisely so
    the others can continue its state, so letting it use several BLAS threads
    costs nobody a core; its numbers can move in the last ulp between runs,
    which is what the seed's settle test tolerates anyway.  Descent and DOE
    evals never pass ``threads`` and stay bit-identical."""
    env = _base_eval_env()
    if not threads or int(threads) <= 1:
        return env
    env.update({k: str(int(threads)) for k in (
        "MKL_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
        "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")})
    return env


# ── WHICH PURPOSE A FINAL-QUALITY RE-SOLVE USES (2026-09-24) ─────────────────
# Since 1883ba7 six raw samples per cogging cycle is the OPT-IN purpose
# "cogging_quality"; "standard" (like "optimization") now keeps the requested
# steps, i.e. solves the SAME frames the candidates were ranked on (48 on the
# Ø30 12s/14p, 40 on the 24s/28p).  A winner validation or Apply check at
# "standard" would therefore only repeat the candidate solve and certify no
# better angular sampling than the search had — the thing 110352a exists to
# add is the final-quality ripple.  So every final re-solve (winner shortlist,
# Sweep Apply, on-demand re-check) asks for "cogging_quality", and the
# acceptance test (_standard_quality) requires the 6-samples flag on a
# final-purpose result.  A "standard" result is accepted too when it already
# carries the flag (its requested steps met 6 samples/cycle), because then it
# IS the same resolution; the flag is what is certified, not the label.
_FINAL_PURPOSE = "cogging_quality"
#: A final (standard) re-solve costs ~6x a search eval (the "6x quality"
#: shortlist); its hang cap is priced at that, up to 4 h per solve.
_FINAL_COST_FACTOR = 6.0
_FINAL_CAP_MAX_S = 4 * 3600.0


def eval_hang_cap(median_s: float, expect_s: float, sampling_purpose: str) -> float:
    """The hang cap of one subprocess eval: 4x the measured median or 3x the frame
    estimate, floored at 300 s and capped at 1 h.  A FINAL (standard) re-solve
    costs ~6x a search eval, but the median was measured on search evals and the
    estimate priced the search's steps, so its cap was a search-eval cap: on the
    Ø400 (2026-10-25) baseline A took 2097 s, was killed as a "timeout" and failed
    the whole final validation.  The final is priced at its own cost, up to 4 h;
    the cap still only guards against hangs."""
    cap = min(3600.0, max(300.0, 4.0 * median_s, 3.0 * expect_s))
    if sampling_purpose == _FINAL_PURPOSE:
        cap = min(_FINAL_CAP_MAX_S, max(cap, _FINAL_COST_FACTOR * max(4.0 * median_s, 3.0 * expect_s)))
    return cap


_FINAL_OK_PURPOSES = ("cogging_quality", "standard")
#: Owner rule 2026-11-17 for everything that is stored or shown as a RESULT (a search runs at 48 steps and one row).
_FINAL_MIN_STEPS, _FINAL_MIN_ROWS = 96, 2.0


def _final_resolution(steps: int, gap_layers, overrides: Optional[Dict[str, Any]] = None) -> tuple[int, float]:
    """``(steps per electrical period, gap rows per side)`` a FINAL evaluation is ordered with: the Simulation preset's for this
    machine (96 or more steps, nine per cogging cycle; two rows) and never fewer than the run itself used.

    The finals kept the search's one row, and the solver raised their steps only to six per cogging cycle: 72 or 80 on a
    12-slot / 14-pole or 24-slot / 28-pole machine.  At 72 steps the ripple under load reads up to 14 % low and the cogging up
    to 19 % (steps-per-period study 2026-11-16); from 96 on the error is within 5 %."""
    from motor_ai_sim import mesh_presets as _MP
    geo = dict(get_config().get("geometry") or {}, **(overrides or {}))
    rows = float(_MP.load()["presets"]["simulation"]["gap_layers"]["value"])
    return (max(int(steps), int(_MP.steps_for("simulation", geo)), _FINAL_MIN_STEPS),
            max(float(_resolve_gap_layers(gap_layers)[0]), rows, _FINAL_MIN_ROWS))


#: What the second gap row costs beside the frames: 40 mm 12s14p 366 s at 48 / 1 against 1348 s at 108 / 2, 200 mm 24s28p 169 s
#: against 639 s (2026-12-24, periodic method, one thread) = 1.64 and 1.68 times the ratio of the frames.
_FINAL_ROWS_TIME = 1.65


def _final_solves_quote(s_per_eval: float, steps: int, gap_layers, workers: int, finalists: int = 3) -> Dict[str, Any]:
    """What the final validation of a run costs: baseline A alone, then baseline B and the finalists together, each at the final
    resolution.  A solve's time grows with its frames and with the finer gap; ``s_per_eval`` is the price of one evaluation of the
    search."""
    fs, rows = _final_resolution(int(steps), gap_layers)
    one = float(s_per_eval) * fs / float(max(1, int(steps)))
    if rows > float(_resolve_gap_layers(gap_layers)[0]) + 1e-9:
        one *= _FINAL_ROWS_TIME
    together = max(1, min(1 + int(finalists), int(workers)))
    return {"n_solves": 2 + int(finalists), "steps_per_period": fs, "gap_layers": rows, "s_per_solve": round(one, 2),
            "wall_seconds": int(round(one * (1 + math.ceil((1 + int(finalists)) / float(together))))),
            "cpu_seconds": int(round(one * (2 + int(finalists))))}


def _eval_resolution(purpose: str, steps: int, gap_layers, overrides: Optional[Dict[str, Any]] = None):
    """The pair ONE evaluation of a run is ordered with: the run's own for a candidate, ``_final_resolution`` for a final solve."""
    return _final_resolution(steps, gap_layers, overrides) if purpose in _FINAL_OK_PURPOSES else (int(steps), gap_layers)


def _final_sampling(r: Dict[str, Any]) -> tuple[bool, str]:
    """Is ``r`` sampled as a final result: a final purpose, six raw samples per cogging cycle, and the DELIVERED steps and gap
    rows (what the solver reports, never what was ordered) at the owner's minimum?"""
    if r.get("cogging_sampling_purpose") not in _FINAL_OK_PURPOSES:
        return False, "FEM result did not use final-quality (cogging) sampling"
    if r.get("cogging_sampling_final_quality_sufficient") is not True:
        return False, "raw angular sampling is below final-quality resolution"
    for key, least, what in (("n_steps_per_period_solved", _FINAL_MIN_STEPS, "steps per electrical period"),
                             ("gap_layers_per_side", _FINAL_MIN_ROWS, "gap rows per side")):
        got = _pareto._f(r.get(key))
        if got is None or got < least - 1e-9:
            return False, "solved with %s %s; a final result needs %g" % ("an unknown number of" if got is None else "%g" % got,
                                                                         what, least)
    return True, ""


# ── FIX E: a standard re-solve continues the optimization run's warm state ───
# The eddy warm seed is keyed on the SOLVED steps/period (a hard refusal in
# fem_solver_2d._warm_seed_accept), and optimization candidates solve fewer
# frames than a standard (final-quality) run: 48 vs 72 on the Ø30 12s/14p,
# 40 vs 120 on the 24s/28p.  So the first standard solve after a search —
# the winner validation's baseline A, every Sweep "Verify and apply" — found
# only a foreign-steps state and started COLD: the full eddy warm-up march
# plus a whole demag pre-pass period (review 2026-09-24: 155 s on m12, 552 s
# on m24, against ~65 / ~120 s seeded).
# With E the solver may accept that state for a STANDARD eval (only): every
# other meta term (periods, winding, coil temperature, magnet scale, sectors,
# speed) must still match, the same-angle reference gauge is withheld (its
# per-frame samples are at the other resolution), and the settle test at the
# handoff decides as for any seed — a state it does not accept costs the
# extension period, never an answer.  OPT_FINAL_WARM_START=1/0 overrides the
# default.  ON by owner decision (2026-09-24, docs/NO_FILTERS_2026-09-24.md):
# the A/B in docs/OPTIMIZER_ITEMS_DE_2026-09-24.md measured 41 of 42 values
# identical and the one last-digit difference on the COLD side's unsettled
# transient; cold final solves on the Ø30 12s/14p and the 24s/28p did not
# settle (2.5-3.1 % / 20-31 % against the 2 % tolerance), warm ones did.
_FINAL_WARM_START_DEFAULT = True


def _final_warm_start_enabled() -> bool:
    v = (os.environ.get("OPT_FINAL_WARM_START") or "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    return bool(_FINAL_WARM_START_DEFAULT)


def _solo_seed_threads() -> int:
    """How many threads the sweep's solo first point may use: a third of the
    machine, capped at 8 — the rest stays free for the user's own solve."""
    return max(1, min(8, (os.cpu_count() or 8) // 3))


#: (mtime_ns, size) -> identity.  Stage 3: per workspace — the file it memoises
#: (``.warm_cache.npz``) is per workspace, so a shared memo would answer one
#: account's question with another's stat().  Two slots ("tag", "val"); cap 8.
_warm_seed_memo = _WSP.ws_map("optimization.warm_seed_memo", 8)
_warm_seed_memo_lock = _WSP.ws_lock("optimization.warm_seed_memo_lock")


def _warm_seed_state() -> Optional[Dict[str, Any]]:
    """The IDENTITY of the state the next eval subprocess would find, or None.

    Read through the solver's own reader so there is one definition of the file
    format, and only the disk mirror: the consumer is an eval SUBPROCESS, which
    starts with an empty in-memory slot and reads config/.warm_cache.npz — this
    process's memory would answer for a reader that does not exist.

    MEMOISED on (mtime, size), and that is not an optimisation.  On Windows an
    open read handle blocks the atomic replace an eval subprocess publishes
    with (WinError 5), so asking this question once per eval — from ten worker
    threads — would race the very writes it is asking about.  One read per
    published state, and the solver retries its replace on top of that.
    Best-effort: never raises into a coordinator."""
    try:
        from motor_ai_sim.simulation import fem_solver_2d as _F
        p = _F._warm_cache_path()
        st = p.stat()
        tag = (int(st.st_mtime_ns), int(st.st_size))
    except Exception:  # noqa: BLE001 — no file is a legitimate answer
        return None
    with _warm_seed_memo_lock:
        if _warm_seed_memo.get("tag") == tag:
            return _warm_seed_memo.get("val")
    try:
        val = _F._warm_cache_meta()
    except Exception:  # noqa: BLE001
        return None
    with _warm_seed_memo_lock:
        _warm_seed_memo["tag"] = tag
        _warm_seed_memo["val"] = val
    return val


def _seed_usable_for(steps: int, coil_temp_c: float, rpm: Optional[float],
                     n_periods: float = 1.0,
                     need_br: bool = False,
                     n_sectors: Optional[int] = None) -> Tuple[bool, str]:
    """Would a queued eval find a state it can continue?  ``(ok, why_not)``.

    Deliberately checks only the terms this layer can KNOW without building a
    machine — steps/period, n_periods, symmetry, speed, and (when the
    run is a demag one) whether a Br map is there at all.  The winding and the
    magnet scale are resolved inside the eval, so a mismatch there shows up as
    a refused seed in the subprocess and simply makes that point a cold one.
    """
    wc = _warm_seed_state()
    if wc is None:
        return False, "no warm cache on this machine yet"
    m = wc.get("meta") or {}
    # `nspp_req` — the steps/period the parent run ASKED for.  The solver snaps
    # the count up to a divisor of the slip-node ring before it solves, and only
    # a built machine knows that number, so comparing this layer's request
    # against the SNAPPED one said "no usable seed" on every eval of a sweep
    # that was seeding perfectly (36 asked vs 54 published, measured).
    if int(wc.get("nspp_req", m.get("nspp", -1))) != int(steps):
        return False, "cached state was asked for %s steps/period, this run %d" % (
            wc.get("nspp_req", m.get("nspp")), int(steps))
    if abs(float(m.get("npd", -1)) - float(n_periods)) > 1e-9:
        return False, "cached state spans %s period(s), this run %g" % (
            m.get("npd"), float(n_periods))
    # Same gate the solver applies (fem_solver_2d._warm_seed_accept): a state
    # solved on another symmetry is refused in the subprocess, so pricing it
    # as seeded here is exactly the "10 of 10 timeout" of 2026-09-07.
    if n_sectors is not None and int(wc.get("nsect") or 0) > 0:
        _ns_run = 1 if int(n_sectors) <= 1 else int(n_sectors)
        if int(wc["nsect"]) != _ns_run:
            return False, "cached state was solved on %d sector(s), this run %d" % (
                int(wc["nsect"]), _ns_run)
    # The COIL TEMPERATURE is not a seed term any more (owner 2026-10-30; the
    # solver's own gate, fem_solver_2d._SEED_FIELD_FREE_META): on the current-
    # drive eddy path it changes the winding resistance, not the field state
    # the seed carries.  A 120 C sweep used to refuse a 150 C Simulation's
    # state here and pay the whole warm-up and pre-pass on its first point.
    if rpm:
        if abs(float(wc.get("rpm", 0.0)) - float(rpm)) > 0.05 * abs(float(rpm)):
            return False, "cached state is %.6g rpm, this run %.6g" % (
                float(wc.get("rpm", 0.0)), float(rpm))
    if need_br and not wc.get("has_br"):
        return False, "cached state carries no Br ratchet map"
    return True, ""


def _sweep_eddy_method() -> str:
    """The eddy method the sweep's evals resolve to (argument, SB_EDDY_METHOD, config, default)."""
    from motor_ai_sim.simulation.time_periodic import resolve_eddy_method
    try:
        return resolve_eddy_method(None, get_config().get("simulation"))
    except ValueError:
        return "tdm"


def serial_first_decision(n_tasks: int, n_workers: int, demag: bool,
                          rotor_eddy: bool, seed_ok: bool,
                          eddy_method: Optional[str] = None) -> Tuple[bool, str]:
    """Should the FIRST queued point be solved ALONE before the fan-out?

    The rule (user 2026-09-06, "the demagnetization pass is done once per
    sweep only"): the expensive one-off — the eddy warm-up march
    AND the demag pre-pass period — is paid ONCE, by the first point, whose
    published state every later point then continues.  Fanning out immediately
    with no seed makes all N workers pay it in parallel instead.

    Four cases, and the arithmetic behind the second one:
      * a usable seed already exists  -> fan out, nothing to pay for
      * no seed, tasks <= workers     -> fan out.  A serial first point would
        ADD its own runtime in front of a batch that was going to run in ONE
        parallel wave anyway, i.e. it lengthens the sweep instead of shortening
        it — the saving only exists when later WAVES can reuse the seed.
      * no seed, tasks > workers      -> solve the first point alone, then fan
        out; every remaining wave starts warm.
      * demag/eddy off                -> fan out.  There is no warm-up march
        and no pre-pass to amortise, so this is a rule about nothing.
    """
    if not (demag and rotor_eddy):
        return False, ("no coupled-eddy demag in this run — no warm-up or "
                       "pre-pass to amortise")
    if str(eddy_method or "").strip().lower() == "tdm":
        return False, ("TDM solves the periodic orbit and takes no seed "
                       "(warm_seeded is false there by design) — a solo first "
                       "point would only idle the other workers")
    if seed_ok:
        return False, "a usable seed already exists — every point starts warm"
    if int(n_tasks) <= int(n_workers):
        return False, ("%d task(s) fit in one parallel wave of %d worker(s) — "
                       "a serial first point would only make the sweep longer"
                       % (int(n_tasks), int(n_workers)))
    return True, ("%d task(s) over %d worker(s) and no usable seed — solving "
                  "the first point alone so the rest continue its eddy + Br "
                  "state" % (int(n_tasks), int(n_workers)))


def _nonphysical_result(res: Any, skip: Tuple[str, ...] = ()) -> Optional[str]:
    """Reason the metrics of an 'ok' eval are physically impossible, else None.

    Bounds are deliberately loose — orders of magnitude, not engineering
    judgement: this gate must never veto a merely BAD design (the optimizer is
    entitled to explore those), only a broken postprocess.  For scale, the best
    aerospace machines sit near ~50 Nm/kg; the cap leaves two orders of
    headroom before calling a number impossible."""
    if not isinstance(res, dict):
        return "result payload is not a dict"
    # efficiency == 0.0 is IMPOSSIBLE for a motor doing work (broken
    # postprocess) but LEGITIMATE for a generator whose input does not cover
    # its losses (refine_proc reports exactly 0.0 there) — a weak-but-solvable
    # generator candidate must rank BAD, not be vetoed as broken.
    _gen = str(res.get("op_mode", "")) == "generator"
    checks = (
        ("T_em_Nm",               lambda v: abs(v) < 1e4),
        ("mass_total_kg",         lambda v: 0.0 < v < 1e4),
        ("efficiency",            (lambda v: 0.0 <= v <= 1.0) if _gen
                                  else (lambda v: 0.0 < v <= 1.0)),
        ("torque_per_mass_Nm_kg", lambda v: abs(v) < 5e3),
        ("T_ripple_pct",          lambda v: 0.0 <= v < 1e4),
        ("P_loss_total_W",        lambda v: 0.0 <= v < 1e7),
    )
    for key, ok_fn in checks:
        if key in skip:
            continue
        v = res.get(key)
        if v is None:
            continue                    # absent metric is the consumer's problem
        try:
            f = float(v)
        except (TypeError, ValueError):
            return "{} is not a number: {!r}".format(key, v)
        if not math.isfinite(f):
            return "{} is not finite: {!r}".format(key, v)
        if not ok_fn(f):
            return "{} = {:g} is outside any physical range".format(key, f)
    return None


# ── Live eval subprocesses, by owner ─────────────────────────────────────────
# Stop used to set a flag the harvest loop polls between evals, and the evals
# already running just "finish in the background and are ignored" — up to an
# hour each, one core each.  Measured 2026-09-04 on the user's Ø200 machine:
# Stop + Run left 10 orphaned workers of the cancelled sweep computing beside
# the 10 of the new one, and the new sweep ran at half speed for nothing.
# Every eval registers its process here under the run kind that started it, so
# that kind's cancel can kill exactly its own workers and nobody else's.
# Migration Stage 4: the key is (WORKSPACE, kind), not the kind alone.  It was
# a process-global map and the kind is the string "scan" or "descent" — so on a
# multi-user server B pressing Stop on their own sweep killed A's ten eval
# subprocesses too, an hour of A's work each, silently.  ``_eval_owner`` is the
# only thing that changes; the registration and the kill are otherwise as they
# were.
_LIVE_EVAL_PROCS: Dict[int, Any] = {}          # pid → (Popen, owner)
_live_eval_lock = threading.Lock()


def _eval_owner(kind: str) -> str:
    """``"<ws_id>:scan"`` — the campaign a running eval subprocess belongs to."""
    try:
        return "%s:%s" % (_WSP.workspace().id, str(kind or ""))
    except Exception:                                   # noqa: BLE001
        return str(kind or "")


def _cancel_campaign(kind: str, run_id: str, state) -> str:
    """Owner-checked cancel for a campaign, by run id (Stage 4).

    ``run_id`` omitted = the campaign THIS workspace has in flight, which is
    what the Stop button has always meant.  Given, it must be the caller's own
    run or the caller must be an admin — otherwise 403, because with several
    accounts a stray id in a cancel is somebody else's afternoon.
    """
    rid = str(run_id or "")
    if not rid:
        try:
            rid = str(state.get("run_id") or "")
        except Exception:                               # noqa: BLE001
            rid = ""
    if not rid:
        return ""
    try:
        _JOBS.cancel_run(rid)
    except _JOBS.NotOwner:
        raise HTTPException(status_code=403,
                            detail="that run belongs to another account")
    except Exception as exc:                            # noqa: BLE001
        log.debug("%s cancel: queue said %s", kind, exc)
    return rid


def _kill_live_evals(owner: str) -> int:
    """Terminate every registered eval subprocess started by `owner`.  Returns
    the count.  The eval that owned the process sees no @@RESULT@@ and reports
    a failed eval, which its (already cancelled) harvest loop ignores.

    ``owner`` is a KIND ("scan" / "descent"); it is resolved against the calling
    workspace here, so a cancel can only ever reach that account's own workers.
    """
    want = _eval_owner(owner) if ":" not in str(owner) else str(owner)
    with _live_eval_lock:
        victims = [(pid, p) for pid, (p, o) in _LIVE_EVAL_PROCS.items() if o == want]
    n = 0
    try:
        # SOLVE POOL: the pool alone kills and reaps its workers.  Cancelling
        # the TAG withdraws the evals still waiting for a slot and makes each
        # running eval's owning thread kill its whole tree (Job Object /
        # process group) within one poll.  Never Popen.kill() here: a worker
        # killed from outside could be reaped before its owner saw the cancel,
        # and its grandchildren would be left behind (review 2026-09-30).
        from motor_ai_sim import solve_pool as _SP
        if _SP.enabled():
            n = _SP.cancel_tag(want)
            if n:
                log.info("%s cancel: %d running eval(s) handed to the solve "
                         "pool to kill", owner, n)
            return n
    except Exception:   # noqa: BLE001
        pass
    for pid, p in victims:
        try:
            if p.poll() is None:
                p.kill()
                n += 1
        except Exception:   # noqa: BLE001 — already gone
            pass
    if n:
        log.info("%s cancel: killed %d running eval subprocess(es)", owner, n)
    return n


def _subprocess_eval(overrides: Dict[str, float], current_a: float, steps: int,
                     coil_temp_c: float, n_periods: float = 1.0,
                     gamma_deg: float = 0.0, mesh_size_mm: float = 4.0,
                     min_size_mm: float = 0.3, n_sectors: int = -1,
                     _log: bool = True, pole_copy=None, torque_filter=False,
                     gap_layers: Optional[float] = None, end_winding_factor: float = 0.0,
                     rotor_eddy: bool = False, hi_fidelity: bool = False,
                     structured_gap: bool = False, airgap_macro: bool = False,
                     iron_template: bool = True, geo_mesh: bool = True,
                     element_order: int = 2,
                     rpm: Optional[float] = None,
                     n_parallel: Optional[int] = None,
                     connection: Optional[str] = None,
                     demag: Optional[bool] = None,
                     magnet_temp_c: Optional[float] = None,
                     owner: str = "",
                     threads: Optional[int] = None,
                     ripple_pct_gate: bool = True,
                     sampling_purpose: Literal["standard", "optimization", "cogging_quality"] =
                     "optimization",
                     fast2d: Optional[bool] = None,
                     optimizer_candidate: bool = True,
                     no_load: bool = False,
                     report_demag_loss: bool = False) -> Dict[str, Any]:
    """Evaluate ONE (geometry, current, γ) with the real sliding-band transient
    in an isolated subprocess (FEM/LLVM crash → failed design, not a dead API).
    Rebuilds the CadQuery geometry + gmsh mesh for the candidate in-memory.
    ``steps`` frames over ``n_periods`` of the electrical period.  n_sectors=-1
    = full disk (accurate ripple); 4 = ¼ sector (≈3× faster, for quick debug).

    ``optimizer_candidate`` (default True — every caller here is a sweep /
    descent / CMA / auto / screen candidate): skip the ψ_PM probe and reuse the
    run's baseline d-axis where the geometry change cannot move it (fixes A + B,
    see refine_proc.run_one).  Only ``sampling_purpose="optimization"`` evals
    are sent as candidates; a standard (final-validation / Apply) eval keeps
    both probes and re-calibrates its own d-axis."""
    import subprocess, sys, json, os as _os
    if sampling_purpose not in ("standard", "optimization", "cogging_quality"):
        raise ValueError("invalid sampling_purpose")
    fast2d = sampling_purpose == "optimization" and _campaign_fast2d(fast2d)
    search_profile = fast2d and _campaign_search_profile()
    if magnet_temp_c is None:
        magnet_temp_c = _RUN_MAGNET_T.get()      # the Descent / Auto run's typed magnet temperature; None = the card as written
    # THE RUN'S OWN MACHINE (machine_binding, incident 2026-10-29).  Inside a
    # campaign the live config is read by the eval subprocess when it STARTS, so
    # a point that starts after another machine was loaded would be solved on
    # that machine and filed under this run.  Refuse it before it costs a core;
    # nothing is logged - it was never computed.
    _mb = _MB.current()
    _own = get_request_materials()
    _bkeys = tuple(k for k in (overrides or {}) if k != "gamma_deg")
    _bound_fp = (_mb.fingerprint_full or None) if _mb is not None else None
    if _mb is not None:
        _why0 = _mb.changed(_bkeys)
        if _why0:
            return {"ok": False, "error": _why0, "source_changed": True}
    spec = json.dumps({"overrides": overrides, "current_a": current_a,
                       "sampling_purpose": sampling_purpose,
                       "steps": int(steps), "coil_temp_c": float(coil_temp_c),
                       "n_periods": float(n_periods), "gamma_deg": float(gamma_deg),
                       "mesh_size_mm": float(mesh_size_mm), "min_size_mm": float(min_size_mm),
                       "n_sectors": int(n_sectors), "pole_copy": pole_copy,
                       "torque_filter": bool(torque_filter),
                       "gap_layers": _resolve_gap_layers(gap_layers)[0],
                       "end_winding_factor": float(end_winding_factor),
                       "rotor_eddy": bool(rotor_eddy),
                       "hi_fidelity": bool(hi_fidelity),
                       "structured_gap": bool(structured_gap),
                       "airgap_macro": bool(airgap_macro),
                       "iron_template": bool(iron_template),
                       "geo_mesh": bool(geo_mesh),
                       "element_order": int(element_order),
                       "optimizer_candidate": bool(optimizer_candidate)
                       and sampling_purpose == "optimization",
                        "fast2d": bool(fast2d),
                       **({"search_profile": True} if search_profile else {}),
                       # DEMAG: omitted (None) = the candidate subprocess falls
                       # back to the active config's simulation.demag, exactly
                       # as before.  Passed, the caller's flag wins.
                       **({} if demag is None else {"demag": bool(demag)}),
                       # MAGNET TEMPERATURE: same rule — omitted (None) = the
                       # candidate is solved with the assigned magnet card
                       # exactly as the library quotes it, which is what every
                       # study so far did, so an omitted argument moves nothing.
                       **({} if magnet_temp_c is None
                          else {"magnet_temp_c": float(magnet_temp_c)}),
                       # SPEED: omitted (None) = the candidate subprocess reads
                       # the active config, exactly as before.  Passed, it pins
                       # the eval's speed so the solver's f_elec cannot drift
                       # from the operating point the caller means (F2).
                       **({} if rpm is None else {"rpm": float(rpm)}),
                       # WINDING: same rule — omitted = the candidate subprocess
                       # reads the active config's connection (F3).
                       **({} if n_parallel is None
                          else {"n_parallel": int(n_parallel)}),
                       **({} if connection is None
                          else {"connection": str(connection)}),
                       # opt-in unexcited no-load eval (Sweep "Cogging pp"); absent otherwise
                       **({"no_load": True} if no_load else {}),
                       # the run's own materials (absent: the stored machine's, read by the process itself)
                       **({"materials": _own} if _own else {}),
                       **({"report_demag_loss": True} if _reports_demag(report_demag_loss) else {})})
    import time as _t_eval
    # What this eval was solved WITH -- provenance for the eval log (schema 2).
    _solve_meta = {
        "steps": int(steps), "n_periods": float(n_periods),
        "coil_temp_c": float(coil_temp_c), "mesh_size_mm": float(mesh_size_mm),
        "min_size_mm": float(min_size_mm), "n_sectors": int(n_sectors),
        "gap_layers": _resolve_gap_layers(gap_layers)[0],
        "end_winding_factor": float(end_winding_factor),
        "rotor_eddy": bool(rotor_eddy), "hi_fidelity": bool(hi_fidelity),
        "structured_gap": bool(structured_gap), "airgap_macro": bool(airgap_macro),
        "iron_template": bool(iron_template), "geo_mesh": bool(geo_mesh),
        "element_order": int(element_order),
        "demag": (None if demag is None else bool(demag)),
        "rpm": (None if rpm is None else float(rpm)),
        "magnet_temp_c": (None if magnet_temp_c is None else float(magnet_temp_c)),
        "n_parallel": n_parallel, "connection": connection,
        **({"materials": {**_own, "materials": sorted(_own.get("materials") or {})}} if _own else {}),      # the cards by name
    }
    # One CPU budget across concurrent optimizer jobs (item 4): wait for this
    # job's slot BEFORE the clock starts, so a queued eval is neither timed nor
    # hang-capped for the time it spent waiting.
    _slot = _optimizer_slot_acquire()
    _t0_eval = _t_eval.monotonic()
    try:
        if _mb is not None:
            _why1 = _mb.changed(_bkeys)
            if _why1:
                return {"ok": False, "error": _why1, "source_changed": True}
        # Adaptive hang cap: 4x the MEASURED median eval, floored at 300 s and
        # capped at 30 min.  A fixed 300 s assumed "healthy = 1-2 min", but with
        # 10 concurrent evals the same solve stretches to a 231 s median (CPU
        # contention), and the fixed cap then rejected healthy candidates as
        # hangs — 8 of 12 in one generation, which starved CMA-ES into a false
        # flat-fitness stop.  Pathological meshes no longer need the cap anyway:
        # the mesh triangle budget kills them in seconds.
        # Note the ORDER: the seeded/cold question is asked before the median,
        # because the median it should compare against is the median of evals
        # of the SAME price (see measured_eval_seconds).
        _seeded, _seed_why = (
            _seed_usable_for(int(steps), float(coil_temp_c), rpm,
                             float(n_periods), need_br=bool(demag),
                             n_sectors=int(n_sectors))
            if rotor_eddy else (False, "not a coupled-eddy eval"))
        try:
            _med = float(measured_eval_seconds(int(steps), seeded=_seeded)
                         .get("s_per_eval") or 0.0)
        except Exception:  # noqa: BLE001
            _med = 0.0
        # …and a floor that KNOWS WHAT THIS EVAL COSTS.  The measured median is
        # empty on the first generation, and the 300 s floor was sized for a
        # magnetostatic 24-step point.  Turning on the switches the Simulation
        # tab uses changes that by an order of magnitude: demag prepends a whole
        # settling period and the coupled eddy solve adds its warm-up, so a
        # 40-step point solves ~123 frames, and ten of those run concurrently on
        # the same cores.  With the flat floor every single point of a sweep came
        # back "timeout" — 10 of 10 — and the chart was empty with nothing saying
        # why.  Estimate the frames this eval will actually solve, price them at
        # the measured per-frame rate (or a conservative 2 s), and let the
        # concurrency stretch that.
        # SEEDED vs COLD (user 2026-09-06).  Every optimizer eval now runs with
        # SB_SEED_FROM_PREVIOUS=1, so a point that finds a usable state in
        # config/.warm_cache.npz solves neither the long warm-up march (the
        # settle probe passes at the first try: 2-3 frames instead of the ~43
        # measured cold) nor the demag pre-pass period (the parent point
        # already paid it — one re-solved frame at the handoff instead of a
        # whole electrical period).  Quoting the cold cost for a seeded eval
        # inflated the hang cap by ~2x on a demag sweep; quoting the seeded
        # cost for a cold one would cut the cap under the real runtime, so the
        # question is asked per eval and answered from the cache that exists.
        _frames = float(steps) * float(n_periods)
        # The HANG CAP is priced at the COLD cost even for a seeded eval
        # (2026-09-07): the seed the coordinator sees on disk can still be
        # refused inside the subprocess (a foreign mesh, a failed seeded Newton
        # -> cold retry), and an eval that then honestly marches the cold path
        # must not be killed for it.  The cap guards against hangs, not against
        # solving; the seeded price stays what the UI quotes as the estimate.
        if demag:
            _frames += float(steps)          # full-period settling pre-pass
        if rotor_eddy:
            _frames += 43.0                  # eddy warm-up, measured cold
        _per_frame = float(_EVAL_S_PER_FRAME_DEFAULT)
        # Contention, not worker count: each eval is pinned to one thread and the
        # POOL provides the parallelism, so ten workers do not make one eval ten
        # times slower — the measured stretch on this machine was ~4x (60 s solo
        # -> 231 s median at 10 concurrent).
        _contention = min(4.0, max(1.0, float(_scan_worker_count()) / 2.5))
        _expect = _frames * _per_frame * _contention
        _cap = eval_hang_cap(_med, _expect, sampling_purpose)
        # Popen rather than subprocess.run, so the process can be REGISTERED
        # (and killed by its owner's Stop — see _kill_live_evals).  Same
        # semantics otherwise: stdin fed, both streams captured, the hang cap
        # kills and reports "timeout" exactly as run(timeout=) did.
        from types import SimpleNamespace as _NS
        _env_eval = _eval_env_for(threads)
        if sampling_purpose == _FINAL_PURPOSE and _final_warm_start_enabled():
            # Fix E: this standard re-solve may continue the optimization
            # run's warm state although it was solved at another steps/period
            # (see _final_warm_start_enabled).  Standard evals only.
            _env_eval["SB_SEED_ACROSS_STEPS"] = "1"
        else:
            _env_eval.pop("SB_SEED_ACROSS_STEPS", None)
        from motor_ai_sim import solve_pool as _SP
        if _SP.enabled():
            # THE SOLVE POOL (SOLVE_POOL=1): the same refine_proc command, but
            # the slot, the thread width and the priority come from the
            # machine-wide pool — fair across users and jobs, children at low
            # OS priority, the tree killed on Stop.  The process is still
            # registered here so _kill_live_evals keeps working unchanged; a
            # Stop while the eval WAITS for a slot cancels it by the same tag.
            # The hang cap counts from the start of the process, not the wait.
            _tag = _eval_owner(owner)

            def _reg(_pp, _tag=_tag):
                with _live_eval_lock:
                    _LIVE_EVAL_PROCS[_pp.pid] = (_pp, _tag)

            def _unreg(_pp):
                with _live_eval_lock:
                    _LIVE_EVAL_PROCS.pop(_pp.pid, None)

            _rid_eval = _JOBS.current_run_id() or ""
            _cr = _SP.run_command(
                [sys.executable, "-m", "motor_ai_sim.optimization.refine_proc"],
                input_text=spec, env=_env_eval, timeout=_cap, threads=threads,
                tag=_tag, label="refine_proc", on_spawn=_reg, on_exit=_unreg,
                cancel_check=(lambda: bool(_rid_eval)
                              and _JOBS.is_cancelled(_rid_eval)))
            if _cr.cancelled:
                # STOPPED, not failed: an eval cancelled while it waited for a
                # slot never ran, and one killed by Stop has no answer.  Neither
                # is a sample of what an eval costs, nor a data point for the
                # surrogate log, nor a rejected design.
                return {"ok": False, "cancelled": True,
                        "error": ("cancelled before it started"
                                  if _cr.cancelled_while_waiting
                                  else "cancelled")}
            proc = _NS(stdout=_cr.stdout, stderr=_cr.stderr,
                       returncode=_cr.returncode)
            if _cr.wall_s > 0:
                _record_eval_seconds(_cr.wall_s, seeded=_seeded)
        else:
            _p = subprocess.Popen(
                [sys.executable, "-m", "motor_ai_sim.optimization.refine_proc"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=_env_eval)
            with _live_eval_lock:
                _LIVE_EVAL_PROCS[_p.pid] = (_p, _eval_owner(owner))
            try:
                try:
                    _out, _err = _p.communicate(input=spec, timeout=_cap)
                except subprocess.TimeoutExpired:
                    _p.kill()
                    _p.communicate()
                    raise
            finally:
                with _live_eval_lock:
                    _LIVE_EVAL_PROCS.pop(_p.pid, None)
            proc = _NS(stdout=_out, stderr=_err, returncode=_p.returncode)
            # `_seeded` is what the cache said BEFORE this eval started, which
            # is what the eval then found — the two cannot disagree by more
            # than a concurrent publish, and a mis-filed sample is one sample
            # in a median.
            _record_eval_seconds(_t_eval.monotonic() - _t0_eval, seeded=_seeded)
        out = proc.stdout or ""
        m = out.rfind("@@RESULT@@")
        if m >= 0:
            _res = json.loads(out[m + len("@@RESULT@@"):])
            if _res.get("ok"):
                # Output sanity gate.  A degenerate-but-buildable candidate can
                # solve and still produce garbage metrics (seen live: a wafer
                # machine reported ok with td = -7.7e9 Nm/kg and efficiency
                # exactly 0.0 — the point then stretched every chart axis).
                # A non-physical RESULT is a rejected eval, said out loud —
                # never data.
                # A cogging screen (opt-in) solves points at ZERO current:
                # their mean torque is ~0, so a ripple PERCENT is undefined
                # and can be any size - not a broken postprocess.  No current
                # means no output power either: efficiency is undefined and
                # reported as 0.0 - that is not a broken postprocess (2026-12-08:
                # every Sweep "Cogging pp" no-load solve was rejected on it).
                _no_load = abs(float(current_a)) == 0.0
                _bad = _nonphysical_result(
                    _res.get("res"),
                    skip=((("T_ripple_pct",) if not ripple_pct_gate else ())
                          + ("efficiency",)) if _no_load else ())
                if _bad:
                    log.warning("eval REJECTED (non-physical result): %s | "
                                "I=%.3g A gamma=%.3g deg overrides=%s",
                                _bad, current_a, gamma_deg, overrides)
                    _res = {"ok": False,
                            "error": "non-physical result: " + _bad}
            if not _res.get("ok") and "unconverged FEM frames" in str(_res.get("error", "")):
                # Say it out loud and name the frames.  A rejected candidate that
                # vanishes with a generic "eval failed" looks like a mesh problem;
                # this one is the solver telling us the field is not usable.
                log.warning("eval REJECTED (nonlinear solve): %s | I=%.3g A "
                            "gamma=%.3g deg overrides=%s",
                            _res.get("error"), current_a, gamma_deg, overrides)
            # The machine may have been swapped WHILE this eval ran (the
            # subprocess read the live config when it started, or part-way
            # through).  Such an answer is not data for this run: a failed row
            # with the reason, stamped with the machine the run was meant for.
            if _mb is not None:
                _why2 = _mb.changed(_bkeys)
                if _why2:
                    _res = {"ok": False, "error": _why2, "source_changed": True,
                            "computed": True}
            if _log:
                _log_eval(overrides, current_a, gamma_deg, _res,   # accumulate surrogate dataset
                          solve=_solve_meta, sampling_purpose=sampling_purpose,
                          elapsed_s=_t_eval.monotonic() - _t0_eval,
                          cfg_fp=_bound_fp)
            return _res
        # No @@RESULT@@: say HOW the worker ended.  The last stderr line used
        # to be reported alone, and on 2026-09-06 that was a geometry-sanitiser
        # WARNING ("merged 2 coincident points…") standing in for a worker
        # that died with exit code %d — a native crash prints no traceback.
        _lines = [ln for ln in (proc.stderr or "").strip().splitlines()
                  if ln.strip() and "geometry sanitize" not in ln
                  and not ln.startswith("core loss")]
        _last = (_lines[-1] if _lines else "no stderr")[:160]
        _rc = getattr(proc, "returncode", None)
        _fail = {"ok": False,
                 "error": f"worker exited with code {_rc} without a result: {_last}"}
        if _log:
            _log_eval(overrides, current_a, gamma_deg, _fail, solve=_solve_meta,
                      sampling_purpose=sampling_purpose,
                      elapsed_s=_t_eval.monotonic() - _t0_eval,
                      cfg_fp=_bound_fp)
        return _fail
    except subprocess.TimeoutExpired:
        _fail = {"ok": False, "error": "timeout"}
        if _log:
            _log_eval(overrides, current_a, gamma_deg, _fail, solve=_solve_meta,
                      sampling_purpose=sampling_purpose,
                      elapsed_s=_t_eval.monotonic() - _t0_eval,
                      error_class="TimeoutExpired",
                      cfg_fp=_bound_fp)
        return _fail
    except Exception as e:  # noqa: BLE001
        _fail = {"ok": False, "error": str(e)}
        if _log:
            _log_eval(overrides, current_a, gamma_deg, _fail, solve=_solve_meta,
                      sampling_purpose=sampling_purpose,
                      elapsed_s=_t_eval.monotonic() - _t0_eval,
                      error_class=type(e).__name__,
                      cfg_fp=_bound_fp)
        return _fail
    finally:
        _optimizer_slot_release(_slot)


class OptVariable(BaseModel):
    name: str                       # geometry key, or 'gamma_deg' / 'current_a'
    min: float
    max: float
    mode: str = "optimize"          # 'optimize' = continuous, 'sweep' = grid
    step: float = 0.0               # grid step (used only for 'sweep')


class OptOperating(BaseModel):
    gamma_deg: float = 0.0
    current_a: float = 85.0
    rpm: float = 3950.0


class OptRequest(BaseModel):
    variables: List[OptVariable] = Field(default_factory=list)
    # One point per (geometry, operating-point); two points → a Pareto segment.
    operating_points: List[OptOperating] = Field(default_factory=lambda: [OptOperating()])
    ripple_max_pct: float = 100.0          # cogging-ripple selection gate [%]
    n_samples: int = 600                   # number of GEOMETRY samples
    coil_temp_c: Optional[float] = None   # None = the Simulation tab's (`_sim_coil_temp_c`)
    seed: int = 12345
    # A die-defining variable (stator Ø, segments, slots/poles per segment —
    # routes/family.DIE_IDENTITY_KEYS) is refused while a die is active unless
    # this is set: varying it makes a NEW lamination, and the apply of such a
    # result released the die context with nowhere to save (2026-09-20 12:47).
    allow_new_lamination: bool = False
    fast2d: Optional[bool] = None


def _refuse_die_defining(req) -> None:
    """The family gate, on the request's variable names.  422 with the reason
    when a die is active and a die-defining key is varied without consent."""
    from motor_ai_sim.routes.family import refuse_die_defining_variables
    refuse_die_defining_variables(
        [v.name for v in (getattr(req, "variables", None) or [])],
        bool(getattr(req, "allow_new_lamination", False)))


@router.post("/run")
def run_optimization(req: OptRequest):
    """Run the Pareto design search and return points + segments + front."""
    _refuse_die_defining(req)
    _refuse_unfinalized_search(req, "Pareto")
    try:
        cfg = get_config()
        geo = dict(cfg.get("geometry", {}))
        wind = dict(cfg.get("winding", {}))
        sim = dict(cfg.get("simulation", {}))
        variables = [{"name": v.name, "min": float(v.min), "max": float(v.max),
                      "mode": v.mode, "step": float(v.step)}
                     for v in req.variables]
        ops = [{"gamma_deg": float(o.gamma_deg), "current_a": float(o.current_a),
                "rpm": float(o.rpm)} for o in (req.operating_points or [])]
        if not ops:
            ops = [{"gamma_deg": 0.0, "current_a": float(sim.get("max_current", 85.0)),
                    "rpm": float(sim.get("rpm", 3950.0))}]
        n = max(20, min(int(req.n_samples), 5000))
        res = run_pareto_search(
            geo, wind, sim, variables, ops,
            n_samples=n, ripple_max_pct=float(req.ripple_max_pct),
            coil_temp_c=_sim_coil_temp_c(req.coil_temp_c), seed=int(req.seed))
        return res
    except Exception as e:  # noqa: BLE001
        log.exception("optimization run failed")
        raise HTTPException(status_code=500, detail=f"optimization failed: {e}")


@router.get("/variables")
def list_optimizable_variables():
    """Geometry params (from the config schema) that can be optimized, plus the
    two operating-point variables, with sensible default ranges (schema
    min/max).  The frontend uses this to offer a variable picker."""
    cfg = get_config()
    schema = cfg.get("geometry_schema", {})
    geo = cfg.get("geometry", {})
    out = []
    # numeric geometry params (skip integer topology that breaks slot/pole count)
    skip = {"num_seg", "num_slots_per_segment", "num_poles_per_segment",
            # …and wire_parallel: it is not a range, it is a DIVISOR of
            # num_wires_per_slot (a continuous sweep of it builds fractional
            # turns), so it is a build choice, never an optimizer variable.
            "num_wires_per_slot", "wire_parallel"}
    from motor_ai_sim.routes.family import DIE_IDENTITY_KEYS
    for name, meta in schema.items():
        if name in skip or name not in geo:
            continue
        try:
            cur = float(geo[name])
        except (TypeError, ValueError):
            continue
        lo = float(meta.get("min", cur * 0.5))
        hi = float(meta.get("max", cur * 1.5))
        out.append({"name": name, "label": meta.get("label", name),
                    "unit": meta.get("unit", ""), "group": meta.get("group", ""),
                    "current": cur, "min": lo, "max": hi,
                    # die-defining: varying it makes a new lamination — the
                    # picker flags it and the routes refuse it under an active
                    # die without `allow_new_lamination`.
                    "die_defining": name in DIE_IDENTITY_KEYS})
    # operating-point variables
    out.append({"name": "gamma_deg", "label": "Load angle γ", "unit": "°",
                "group": "operating", "current": float(cfg.get("simulation", {}).get("phase_offset_deg", 0.0)),
                "min": -30.0, "max": 45.0})
    out.append({"name": "current_a", "label": "Phase current", "unit": "Arms",
                "group": "operating", "current": float(cfg.get("simulation", {}).get("max_current", 85.0)),
                "min": 20.0, "max": 120.0})
    return {"variables": out}


# ─────────────────────────────────────────────────────────────────────────────
# FEM refinement — re-evaluate selected designs with the real sliding-band
# transient (period-averaged T, losses, efficiency, HONEST ripple).  Each design
# is evaluated in-memory via geo_override, so the global config / Simulation
# state is never touched.  Runs in a background thread; the UI polls /progress.
# ─────────────────────────────────────────────────────────────────────────────
class RefineDesign(BaseModel):
    overrides: Dict[str, float] = Field(default_factory=dict)  # geometry keys
    current_a: float = 85.0
    rpm: float = 3950.0


class RefineRequest(BaseModel):
    designs: List[RefineDesign] = Field(default_factory=list)
    steps_per_period: int = 40
    coil_temp_c: Optional[float] = None   # None = the Simulation tab's (`_sim_coil_temp_c`)
    run_id: str = ""
    fast2d: Optional[bool] = None


def _refine_worker(designs: List[Dict[str, Any]], steps: int, coil_temp_c: float,
                   run_id: str) -> None:
    """Evaluate each design in an ISOLATED subprocess (the FEM stack can crash
    the LLVM JIT; a subprocess crash yields a failed design, not a dead API)."""
    with _eval_log.campaign("refine", stage=_eval_log.STAGE_FINAL):
        _refine_worker_body(designs, steps, coil_temp_c, run_id)


def _refine_worker_body(designs: List[Dict[str, Any]], steps: int,
                        coil_temp_c: float, run_id: str) -> None:
    for i, dz in enumerate(designs):
        if _refine_state["cancel"]:
            break
        ov = {k: float(v) for k, v in (dz.get("overrides") or {}).items()}
        I = float(dz.get("current_a", 85.0))
        payload = _subprocess_eval(ov, I, steps, coil_temp_c,
                                   sampling_purpose="optimization")
        if payload.get("ok"):
            res = {**payload["res"], "overrides": ov, "current_a": I,
                   "fem": True, "feasible": True, "eligible": True}
        else:
            res = {"overrides": ov, "current_a": I, "fem": True,
                   "feasible": False, "error": payload.get("error", "eval failed")}
        with _refine_lock:
            _refine_state["results"].append(res)
            _refine_state["done"] = i + 1
    with _refine_lock:
        _refine_state["running"] = False


@router.post("/refine")
def refine_designs(req: RefineRequest):
    """Start a background FEM-transient refinement of up to 60 designs."""
    _refuse_unfinalized_search(req, "Refine")
    with _refine_lock:
        if _refine_state["running"]:
            raise HTTPException(status_code=409, detail="a refinement is already running")
        designs = [d.model_dump() if hasattr(d, "model_dump") else d.dict()
                   for d in (req.designs or [])][:60]
        if not designs:
            raise HTTPException(status_code=400, detail="no designs to refine")
        _refine_state.update({"running": True, "done": 0, "total": len(designs),
                              "results": [], "run_id": req.run_id, "error": None,
                              "cancel": False,
                              "fast2d_requested": _campaign_fast2d(_request_fast2d(req))})
    steps = max(8, min(int(req.steps_per_period), 180))
    t = threading.Thread(target=_WSP.bind(_JOBS.as_job(          # Stage 4: queue slot
                             "optimizer.refine",
                             priority=_JOBS.Priority.CAMPAIGN,
                             run_id=req.run_id)(_bind_fast2d(_bind_run_settings(_refine_worker, judged=False), _request_fast2d(req)))),
                         args=(designs, steps, _sim_coil_temp_c(req.coil_temp_c), req.run_id),
                         daemon=True)
    t.start()
    return {"started": True, "total": len(designs), "steps_per_period": steps}


@router.get("/refine/progress")
def refine_progress():
    with _refine_lock:
        return _json_sane(dict(_refine_state))


@router.post("/refine/cancel")
def refine_cancel(run_id: str = ""):
    """Stop the refinement.  Owner-checked by run id since Stage 4."""
    with _refine_lock:
        _refine_state["cancel"] = True
    return {"cancelled": True,
            "run_id": _cancel_campaign("refine", run_id, _refine_state)}


# ─────────────────────────────────────────────────────────────────────────────
# FEM SCAN — every Pareto point is a REAL sliding-band transient (geometry +
# mesh rebuilt per candidate), at a low step count by default (fast); the front
# can then be refined at a higher step count.  Geometries are enumerated from
# the variables (sweep → grid, optimize → linspace), capped, and each geometry
# is evaluated at both operating currents in parallel isolated subprocesses.
# ─────────────────────────────────────────────────────────────────────────────
class RunSettingsIn(BaseModel):
    """The run settings of an optimisation panel (``run_settings.py``): a preset button and the overrides typed after it.
    The route resolves them with the SAME function the panel's display uses; ``expect_sig`` is the digest the panel showed,
    a different one is refused (409) rather than run with settings the user did not see."""
    preset: Optional[str] = "optimization"   # "optimization" | "simulation" | "tab": a tab request carries the visible Mesh / Simulation values in ``overrides`` and is labelled by match (run_settings.TAB_REQUIRED)
    overrides: Dict[str, Any] = Field(default_factory=dict)
    expect_sig: Optional[int] = None
    expect_token: Optional[str] = None   # the complete resolution token the panel showed (run_settings.resolution_token)
    magnet_temp_c: Optional[float] = Field(None, ge=-60.0, le=350.0)   # the Simulation tab's magnet temperature when it holds a number (None = the card as written); finite, -60..350 C
    fast2d: Optional[bool] = None


class ScanRequest(BaseModel):
    variables: List[OptVariable] = Field(default_factory=list)
    operating_points: List[OptOperating] = Field(default_factory=lambda: [OptOperating()])
    steps_per_period: int = 6              # FEM frames per electrical period
    preset: Optional[str] = None           # "optimization" | "simulation" (mesh_presets.py): fills the settings the request does not state; opt-in
    run_settings: Optional[RunSettingsIn] = None   # the panel's resolved run settings: when present they are the ONLY source of the settings below
    ripple_max_pct: float = 100.0
    max_geometries: int = 24               # cap on enumerated geometries
    coil_temp_c: Optional[float] = None   # None = the Simulation tab's (`_sim_coil_temp_c`)
    mesh_size_mm: float = 4.0              # mesh resolution (set from Mesh tab) — coarser = faster scan
    min_size_mm: float = 0.3
    pole_copy: Optional[bool] = None       # mesh mode (Mesh tab "Periodic")
    torque_filter: bool = False            # band-limit ripple — honest default: RAW
    n_sectors: int = 1                     # FEM symmetry — SINGLE SOURCE: Mesh tab (same build as Simulation)
    gap_layers: Optional[float] = None     # air-gap layers/side — SINGLE SOURCE: Mesh tab; None = the machine's saved Mesh setting
    end_winding_factor: float = 0.0        # end-winding k_end — SINGLE SOURCE: Simulation (drives copper loss / eff; 0 = auto)
    rotor_eddy: bool = False                # field-based magnet/shaft eddy — SINGLE SOURCE: Simulation (drives magnet loss / eff vs slab estimate)
    hi_fidelity: bool = False               # 2× slip nodes + finer mesh + ≥4 gap layers — SINGLE SOURCE: Mesh tab (smoother raw torque, ~3-5× slower)
    structured_gap: bool = False            # belt (mapped concentric-ring) gap mesh — SINGLE SOURCE: Mesh tab "Structured"; honest ripple, ¼-sector == full disk
    airgap_macro: bool = False              # harmonic gap coupling — SINGLE SOURCE: Mesh tab "Harmonic gap"; RAW ripple step-independent (full ring + sectors)
    iron_template: bool = True              # deterministic template iron mesh (fallback: gmsh)
    geo_mesh: bool = True                   # geometry-driven CDT mesh — SINGLE SOURCE: Mesh tab (same build as Simulation)
    element_order: int = 2                  # 2 = P2 — the only basis: energy-consistent mean torque + mesh-convergent ripple.  P1 is deleted; any other value raises.
    demag: bool = False                     # per-element irreversible demagnetisation — SINGLE SOURCE: Simulation (de-rates Br → torque/EMF; doubles the frames per point)
    # Opt-in magnet temperature of every point (°C).  None = the assigned
    # magnet card's own temperature, exactly as before (a cogging screen at
    # 20 °C on a 120 °C card needs it).
    magnet_temp_c: Optional[float] = Field(None, ge=_MAGNET_T_MIN, le=_MAGNET_T_MAX)
    # Opt-in cogging screen: points at ZERO current are not rejected for an
    # out-of-range ripple PERCENT (undefined at ~0 mean torque); their result
    # is the cogging peak-to-peak in N·m.  Off = the sanity gate as before.
    cogging_screen: bool = False
    # Opt-in "Cogging pp" (owner 2026-11-22): ONE extra no-load (I = 0) solve per
    # GEOMETRY, at the loaded points' own magnet temperature, steps, mesh and rotor
    # positions, shared by every operating point of that geometry and cached.  Its
    # peak-to-peak torque [N*m] rides on each loaded point next to T_ripple_pct; the
    # loaded points themselves are never replaced.  Off = nothing changes.
    cogging_pp: bool = False
    # Opt-in limit on that value [N*m] (0 = off): a point above it is not eligible.
    # Only together with a floor on efficiency or torque (never cogging alone).
    cogging_max_nm: float = Field(0.0, ge=0.0)
    efficiency_min_pct: float = Field(0.0, ge=0.0, le=100.0)   # floor on efficiency [%] (0 = off)
    torque_min_nm: float = Field(0.0, ge=0.0)                  # floor on the point torque [N*m] (0 = off)
    # The BASELINE point (the current motor, un-varied, at operating point 0)
    # is an extra full FEM eval that used to run unconditionally and LAST —
    # the user stopped every sweep at "22/23" to skip it (2026-09-04).  Opt-in.
    with_baseline: bool = False
    seed: int = 12345
    run_id: str = ""
    # See OptRequest.allow_new_lamination.
    allow_new_lamination: bool = False
    fast2d: Optional[bool] = None

    @model_validator(mode="after")
    def _cogging_never_alone(self):
        if float(self.cogging_max_nm) > 0.0:
            _refuse_cogging_alone(bool(self.cogging_pp))
        return self


def _refuse_cogging_alone(measured: bool) -> None:
    """Owner 2026-11-22: a cogging limit exists only beside the sweep's own torque-per-mass /
    efficiency ranking (the Pareto front, always kept) and needs the no-load solve that
    measures it.  Raises ValueError (a 422 on a route)."""
    if not measured:
        raise ValueError("a cogging limit needs cogging_pp = true (the no-load solve that measures it)")


def _sweep_axis(lo: float, hi: float, step: float) -> List[float]:
    """The values of one swept variable: from ``lo`` in steps, never past ``hi``, as the page counts them (``buildGrid``).  A
    value a rounding error away from ``hi`` is ``hi``.  Half a step was allowed beyond it: 1.0 to 2.0 in steps of 0.35 solved
    2.05, a value nobody had asked for."""
    n = int(math.floor((hi - lo) / step + 1e-3))
    vals = [lo + i * step for i in range(n + 1)]
    if abs(vals[-1] - hi) < step * 1e-3:
        vals[-1] = hi
    return vals


def _refuse_cut_grid(variables: List[Dict[str, Any]], max_geom: int) -> None:
    """422 when the variables define more geometries than the sweep may solve.  The grid was cut at the limit without a word, and
    the chart of the first ``max_geom`` geometries looked like the whole range."""
    n = 1
    for v in variables:
        if v.get("name") in ("current_a", "rpm"):
            continue
        lo, hi, st = float(v["min"]), float(v["max"]), float(v.get("step") or 0.0)
        n *= 1 if hi <= lo else (len(_sweep_axis(lo, hi, st)) if v.get("mode") == "sweep" and st > 0 else 4)
    if n > max_geom:
        raise HTTPException(status_code=422, detail=(
            "this sweep has %d geometries, %d are allowed: take larger steps, narrower ranges or fewer variables" % (n, max_geom)))


def _enumerate_geometries(variables: List[Dict[str, Any]], max_geom: int,
                          n_opt: int, seed: int) -> List[Dict[str, float]]:
    """Build the candidate geometry list: sweep vars take their grid values
    (min:step:max), optimize vars take n_opt evenly-spaced values; the Cartesian
    product, at most ``max_geom`` (a request beyond it is refused before it gets here: ``_refuse_cut_grid``)."""
    import numpy as np, itertools
    gvars = [v for v in variables if v.get("name") not in ("current_a", "rpm")]
    if not gvars:
        return [{}]
    axes = []
    for v in gvars:
        lo, hi = float(v["min"]), float(v["max"])
        if v.get("mode") == "sweep" and float(v.get("step", 0)) > 0 and hi > lo:
            vals = _sweep_axis(lo, hi, float(v["step"]))
        elif hi > lo:
            vals = list(np.linspace(lo, hi, max(2, int(n_opt))))
        else:
            vals = [lo]
        axes.append([(v["name"], round(float(x), 4)) for x in vals])
    total = 1
    for a in axes:
        total *= len(a)
    # Enumerate the EXACT grid (sweep min:step:max × optimize spread), in order,
    # up to the safety cap — no rounding, no random subsampling, so the user
    # gets precisely the points their Sweep Variables define.
    combos: List[Dict[str, float]] = []
    for c in itertools.product(*axes):
        combos.append(dict(c))
        if len(combos) >= max_geom:
            break
    return combos


def _geometry_reject(ov: Dict[str, float]) -> Optional[str]:
    """The reason text of ``_geometry_reject_detail`` (None = solvable)."""
    d = _geometry_reject_detail(ov)
    return None if d is None else d[0]


def _geometry_reject_detail(ov: Dict[str, float]):
    """``(text, violations)`` for a grid geometry that must NOT be solved, or None.

    ``text`` carries EVERY violation with its overlap pair (no "... and N more" cut); ``violations``
    is the structured list ``[{code, part_a, part_b, likely_params, overlap_area_mm2}]`` the Sweep
    banner groups by (a closed-form bound is ``code = "bound"`` with its target in ``likely_params``).

    Engineer-readable reason this grid geometry must NOT be solved, or None.

    A SWEEP is an explicit list of values the user asked for.  Silently pulling
    one back to its feasibility bound and solving that instead answers a
    question nobody asked: a wire_height grid of 0.4/0.5/0.6 on a 6.6 mm slot
    with 10 conductors used to return three points of which the third was solved
    at 0.52 mm — a duplicate wearing a value the machine never had.  So a point
    outside an analytic bound is REJECTED here, before any FEM time is spent, and
    comes back feasible=False carrying the arithmetic; the panel's build-failure
    box already surfaces those and names the offending values.

    Two screens, cheapest first, and they are the SAME two ``_auto_prefence``
    runs for the optimizer — a point must not be judged differently depending on
    which algorithm asked for it:
      1. closed-form bounds (pure arithmetic, microseconds);
      2. the real region check on the built polygons — overlapping domains, a
         magnet crossing the air gap, a collapsed contour.  It costs ~1 s of
         polygon building per GEOMETRY (memoised by the caller, once per geom_id
         regardless of how many operating points ride on it) and saves a full
         FEM eval per operating point, which is minutes.

    HONESTY, same rule as the optimizer's pre-fence: a false "invalid" silently
    deletes a reachable design and is far worse than a wasted eval, so anything
    this cannot decide — an exception while building the polygons — is NOT a
    reject; the subprocess then gives the real verdict.
    """
    try:
        from motor_ai_sim.config import get_config
        from motor_ai_sim.geometry_constraints import violation_message as _vmsg
        geo = {**dict(get_config().get("geometry", {})),
               **{k: v for k, v in ov.items() if k != "gamma_deg"}}
        why = _vmsg(geo)
        if why:
            from motor_ai_sim.geometry_constraints import violations as _viol
            return why, [{"code": "bound", "part_a": str(r.get("target")), "part_b": "",
                          "likely_params": [str(r.get("target"))], "overlap_area_mm2": 0.0}
                         for r in _viol(geo)]
    except Exception:                      # cannot decide → not a reject
        return None
    try:
        from motor_ai_sim.geometry_validation import validate_geometry as _vgeo
        res = _vgeo(geo)
        if res.ok:
            return None
        return res.summary(limit=60), [
            {"code": v.code, "part_a": v.part_a, "part_b": v.part_b,
             "likely_params": list(v.likely_params),
             "overlap_area_mm2": round(float(v.overlap_area_mm2), 6)} for v in res.errors]
    except Exception as _e:                # noqa: BLE001 — cannot decide
        log.debug("sweep gate could not build a candidate's polygons (%s) — "
                  "deferring to the eval subprocess", _e)
        return None


def _point_from_eval(out: Dict[str, Any], ov: Dict[str, float], I: float,
                     gi: int, oi: int, ripple_max: float) -> Dict[str, Any]:
    # ``ov`` IS what was solved: an infeasible candidate is rejected upstream
    # (_geometry_reject / _auto_prefence) and refine_proc.run_one raises rather
    # than substituting a clamped one, so the label and the machine agree.
    if out.get("ok"):
        r = out["res"]
        # `{**r}` carries the whole refine_proc payload, so the eddy-settle
        # verdict (eddy_settled / eddy_capped / eddy_settle_residual, added
        # 2026-09-07) reaches the panel with no per-field plumbing.  An
        # unsettled point stays feasible and eligible on purpose — it IS a
        # point, just one whose P_mag / P_shaft / η are start-up values, and
        # the panel flags it rather than the coordinator vetoing it.
        return {**r, "overrides": ov, "current_a": I, "geom_id": gi,
                "op_index": oi, "fem": True, "feasible": True,
                "final_validation_status": "preliminary", "apply_eligible": False,
                "eligible": bool(_defined_ripple_pct(r) is not None
                                  and _defined_ripple_pct(r) <= ripple_max)}
    return {"overrides": ov, "current_a": I, "geom_id": gi, "op_index": oi,
            "fem": True, "feasible": False, "eligible": False,
            "final_validation_status": "failed", "apply_eligible": False,
            # the machine was changed under the sweep: no verdict on this geometry (the points never started say the same)
            **({"source_changed": True} if out.get("source_changed") else {}),
            "error": out.get("error", "eval failed")}


def _scan_owns(run_id) -> bool:
    """True while THIS run still owns the shared scan state.

    There is ONE `_scan_state` and it was written by whoever was running.  Stop
    + Run starts run B while run A is still winding down (A only notices the
    cancel between tasks, and with ten concurrent evals that can be minutes), and
    then A's `finally` cleared `running` for B: the panel saw running=False with
    `done` still climbing, stopped waiting, and showed nothing at all while 10 of
    13 points had already been computed.  Progress, points, the result and the
    running flag now belong to a named run, and a run that no longer owns the
    state keeps its hands off it.  Caller holds `_scan_lock`.
    """
    return str(_scan_state.get("run_id") or "") == str(run_id or "")


def _scan_pins(rpm=None, magnet_temp_c=None, cogging_screen=False) -> Optional[Dict[str, Any]]:
    """The eval-cache pins of a Sweep point: its speed, and the magnet
    temperature only when the request set one (so every key of a Sweep
    without it is what it always was)."""
    pins: Dict[str, Any] = {}
    if rpm:
        pins["rpm"] = float(rpm)
    if magnet_temp_c is not None:
        pins["magnet_temp_c"] = round(float(magnet_temp_c), 2)
    if cogging_screen:
        pins["cogging_screen"] = True
    return pins or None


_COG_PP_FINAL_STEPS = 120      # owner rule: cogging is final from 120 steps per period ...
_COG_PP_FINAL_TEMP_C = 20.0    # ... at 20 C magnets


#: Above this share of Br lost irreversibly at load (demag on) a geometry's Cogging pp carries a note
#: (owner 2026-11-29: the value is always reported, zero current, same settings; never refused).
COGGING_DEMAG_REFUSE_FRACTION = 0.005
#: The basis every Cogging pp value is stated on.
COGGING_BASIS = "no_load_full_strength"
COGGING_BASIS_TEXT = "no-load, full-strength magnets (demagnetisation at load not applied)"


class _CogIdentityError(RuntimeError):
    """A cogging identity failure with a FIXED public reason code (build_unknown,
    material_not_assigned, material_library_unreadable); the message is for the server log only."""
    def __init__(self, code: str, msg: str):
        super().__init__(msg)
        self.code = code


def _cogging_identity() -> Dict[str, Any]:
    """The build and material identity a stored Cogging pp value stands on; RAISES when either is not
    really known (fail closed: no cache, no value).  Build = a real code version (not "unknown",
    not the release label alone); materials = the content of every assigned card of the parts the
    no-load field sees (a card that cannot be resolved, or resolves to nothing, raises)."""
    from motor_ai_sim import duty_results as _dr
    stamp = dict(_dr.solver_stamp() or {})
    cv = str(stamp.get("code_version") or "")
    if not cv or cv == "unknown":
        raise _CogIdentityError("build_unknown", "the solver build is not identified (no code version)")
    from motor_ai_sim.config import get_material_assignments
    from motor_ai_sim import materials as _ml
    from motor_ai_sim.material_context import get_request_materials
    import dataclasses as _dc
    import hashlib as _hl
    _ml_default = dict(getattr(_ml, "DEFAULT_PART_MATERIAL", {}) or {})
    asg = dict(get_material_assignments() or {})
    ov = get_request_materials() or {}
    asg.update({k: v for k, v in (ov.get("assignment") or {}).items() if v})
    ov_props = ov.get("materials") or {}
    cards: Dict[str, Any] = {}
    for part in ("stator_core", "rotor_core", "magnet", "shaft", "sleeve"):
        # the SAME default-material rule the solver uses: an unassigned part with a default card
        # (the sleeve: DEFAULT_PART_MATERIAL) is solved with that card, so it is part of the identity
        name = asg.get(part) or _ml_default.get(part)
        if not name:
            if part in ("stator_core", "magnet"):
                raise _CogIdentityError("material_not_assigned", "no %s material is assigned" % part)
            continue
        name = str(name)
        if name in ov_props and isinstance(ov_props[name], dict) and ov_props[name]:
            props = ov_props[name]
        else:
            obj = _ml.resolve_assigned(part, name)        # raises when the library / overlay lacks it
            props = _dc.asdict(obj) if _dc.is_dataclass(obj) else dict(vars(obj))
        if not props:
            raise _CogIdentityError("material_library_unreadable", "the %s card %r resolved to no content" % (part, name))
        cards[part] = [name, props]
    digest = _hl.md5(json.dumps(cards, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return {"build": cv, "image": stamp.get("image"), "materials": digest}


def _cogging_identity_code(e: BaseException) -> str:
    """The fixed public reason code of an identity failure (never the exception text)."""
    if isinstance(e, _CogIdentityError):
        return e.code
    if isinstance(e, (OSError, KeyError, ValueError)):     # library / card missing or unparsable
        return "material_library_unreadable"
    return "error"


_COG_STATUS: Dict[str, Any] = {"t": 0.0, "v": None}


def cogging_identity_status(max_age_s: float = 60.0) -> Dict[str, Any]:
    """Whether the Cogging pp identity can be formed right now (code version known AND the assigned
    material cards readable).  Never raises; cached for ``max_age_s`` (health polls it)."""
    import time as _t
    now = _t.monotonic()
    if _COG_STATUS["v"] is not None and now - _COG_STATUS["t"] < max_age_s:
        return dict(_COG_STATUS["v"])
    try:
        _cogging_identity()
        v: Dict[str, Any] = {"ok": True, "reason": None}
    except Exception as e:                                  # noqa: BLE001
        v = {"ok": False, "reason": _cogging_identity_code(e)}
        logging.getLogger(__name__).error("cogging identity unavailable (%s): %s", v["reason"], e)
    _COG_STATUS["t"], _COG_STATUS["v"] = now, v
    return dict(v)


def _cogging_sig(parts: List[Any]) -> int:
    """A numeric digest of every setting two Cogging pp values must share to be compared (it rides in
    the numbers-only applied metrics; two values compare only when both sigs are KNOWN and equal)."""
    import hashlib as _hl
    return int(_hl.md5(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:12], 16)


def _cogging_pp_fields(out: Optional[Dict[str, Any]], steps_requested: int,
                       magnet_temp_c_resolved: Optional[float],
                       missing: Optional[str] = None,
                       demag_at_load: bool = False,
                       identity: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The fields a loaded sweep point carries from its geometry's no-load solve ``out``.

    Provenance is the EFFECTIVE one: the steps the solver really reported (it may snap them), the
    RESOLVED magnet temperature (the card's own when the request named none), the mesh it really
    built.  ``cogging_final`` is true only for a SUCCESSFUL measurement at >= 120 effective steps,
    20 C and sufficient cogging sampling; anything else (48 steps, a missing value) is a ranking
    value or missing, never final.  A value that is missing is None - never 0 - and says why."""
    pp, err, enough, prov = None, missing, False, {}
    if missing is None:
        if isinstance(out, dict) and out.get("ok") and isinstance(out.get("res"), dict):
            r = out["res"]
            prov = r.get("no_load_provenance") if isinstance(r.get("no_load_provenance"), dict) else {}
            try:
                v = float(r.get("T_ripple_pp_Nm"))
                pp = v if math.isfinite(v) else None
            except (TypeError, ValueError):
                pp = None
            if pp is None:
                err = "no-load solve gave no finite peak-to-peak torque"
            elif not prov:
                pp, err = None, "no-load solve carried no provenance (not an unexcited no-load run)"
            enough = r.get("cogging_sampling_final_quality_sufficient") is True
        else:
            logging.getLogger(__name__).warning("cogging no-load solve failed: %s", (out or {}).get("error") or "no result")
            err = "no-load solve failed"
    eff_steps = prov.get("steps_per_period_effective") if prov else None
    # the temperature the SOLVE used (from its result), never the request or a pre-solve guess
    eff_temp = prov.get("magnet_temp_c_effective") if prov else None
    final = bool(pp is not None and isinstance(eff_steps, int) and eff_steps >= _COG_PP_FINAL_STEPS
                 and enough and isinstance(eff_temp, (int, float))
                 and abs(float(eff_temp) - _COG_PP_FINAL_TEMP_C) < 1e-9)
    f: Dict[str, Any] = {
        "cogging_pp_Nm": pp,
        "cogging_steps_per_period": eff_steps if pp is not None else None,
        "cogging_steps_requested": int(steps_requested),
        # the basis is explicit and never silent: the solve is demag OFF whatever the loaded points do
        "cogging_basis": COGGING_BASIS, "cogging_demag_at_load": bool(demag_at_load),
        "cogging_magnet_temp_c": (float(eff_temp) if isinstance(eff_temp, (int, float)) else None),
        "cogging_final": final}
    if pp is not None:
        f.update(cogging_gap_layers=prov.get("gap_layers_effective"),
                 cogging_n_sectors=prov.get("n_sectors"),
                 cogging_mesh_mm=prov.get("mesh_size_effective_mm"),
                 cogging_rotor_eddy=bool(prov.get("rotor_eddy")), cogging_eddy=bool(prov.get("eddy")))
        ident = identity or {}
        if ident.get("build") and ident.get("materials"):
            f["cogging_build"], f["cogging_materials"] = ident["build"], ident["materials"]
            f["cogging_sig"] = _cogging_sig([
                eff_steps, eff_temp, prov.get("mesh_size_effective_mm"), prov.get("gap_layers_effective"),
                prov.get("n_sectors"), COGGING_BASIS, bool(demag_at_load), bool(prov.get("rotor_eddy")),
                bool(prov.get("eddy")), ident["build"], ident["materials"]])
    if err:
        f["cogging_error"] = err
    return f


class _SweepCogging:
    """ONE no-load solve per geometry for a whole sweep (shared by every operating point).

    ``key_of(geo_ov)`` is the eval-cache key (geometry + resolved settings, current 0) and may
    raise (fail closed: the point stays, its value is missing); ``solve(geo_ov)`` runs the no-load
    eval.  A concurrent second point of the same geometry waits for the first; the outcome - a
    value OR a failure - is remembered for the sweep, so a refused geometry is attempted once, not
    once per current.  Only successes enter the persistent eval cache.  ``refuse`` is a reason this
    sweep cannot share one no-load solve at all (nothing is solved, every value is missing).
    ``solves`` counts the real solves of this run."""

    def __init__(self, key_of, solve, steps: int, magnet_temp_c_resolved: Optional[float],
                 refuse: Optional[str] = None, demag_at_load: bool = False,
                 identity: Optional[Dict[str, Any]] = None):
        self._key_of, self._solve = key_of, solve
        self.identity = identity
        self.demag_at_load = bool(demag_at_load)
        self.steps, self.temp = int(steps), magnet_temp_c_resolved
        self.refuse = refuse
        self.solves = 0
        self._memo: Dict[str, Dict[str, Any]] = {}
        self._locks: Dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _missing(self, why: str) -> Dict[str, Any]:
        return _cogging_pp_fields(None, self.steps, self.temp, missing=why,
                                  demag_at_load=self.demag_at_load, identity=self.identity)

    def cached(self, geo_ov: Dict[str, float]) -> Optional[Dict[str, Any]]:
        if self.refuse:
            return self._missing(self.refuse)
        try:
            key = self._key_of(geo_ov)
        except Exception as e:                      # noqa: BLE001 - fail closed
            logging.getLogger(__name__).warning("cogging cache key unavailable: %s", e)
            return self._missing("cache key unavailable")
        if key in self._memo:
            return self._memo[key]
        out = _EVAL_CACHE.get(key)
        return None if out is None else _cogging_pp_fields(
            out, self.steps, self.temp, demag_at_load=self.demag_at_load, identity=self.identity)

    def fields(self, geo_ov: Dict[str, float]) -> Dict[str, Any]:
        if self.refuse:
            return self._missing(self.refuse)
        try:
            key = self._key_of(geo_ov)
        except Exception as e:                      # noqa: BLE001 - fail closed
            logging.getLogger(__name__).warning("cogging cache key unavailable: %s", e)
            return self._missing("cache key unavailable")
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            if key in self._memo:
                return self._memo[key]
            out = _EVAL_CACHE.get(key)
            if out is None:
                try:
                    out = self._solve(geo_ov)
                except Exception as e:              # noqa: BLE001
                    logging.getLogger(__name__).warning("cogging no-load solve raised: %s", e, exc_info=True)
                    out = {"ok": False, "error": "solve raised"}
                self.solves += 1
                if out and out.get("ok"):
                    _store_eval(key, out)
            f = self._memo[key] = _cogging_pp_fields(
                out, self.steps, self.temp, demag_at_load=self.demag_at_load, identity=self.identity)
        return f


def _cogging_no_load_refusal() -> Optional[str]:
    """Why ONE no-load solve cannot stand for the loaded points of this sweep (None = it can).

    Only an excitation that is not the sinusoidal current drive (block current, applied voltage,
    PWM allowed): the no-load eval is forced unexcited, but it would then not be the same machine
    state.  Demag does NOT refuse here: the no-load solve is always demag OFF, full-strength
    magnets, and says so (`cogging_basis`); a geometry whose loaded points lose Br irreversibly
    above COGGING_DEMAG_REFUSE_FRACTION is refused later, per geometry (`_cogging_refuse_demagged`)."""
    try:
        from motor_ai_sim.optimization.refine_proc import _excitation_args
        drive = _excitation_args(dict(get_config().get("simulation") or {})).get("drive")
    except Exception as e:                          # noqa: BLE001
        logging.getLogger(__name__).warning("cogging excitation unresolved: %s", e)
        return "the loaded excitation could not be resolved"
    if drive != "current":
        return ("the loaded points run on the %s drive: one unexcited no-load solve cannot be "
                "guaranteed to be the same machine state" % drive)
    return None


def _geo_identity(p: Dict[str, Any]) -> tuple:
    """The PHYSICAL geometry of a point: its overrides without gamma - the identity the no-load memo
    uses, so the gamma rows of one geometry are one geometry here too."""
    try:
        return tuple(sorted((str(k), round(float(v), 6)) for k, v in (p.get("overrides") or {}).items()
                            if k != "gamma_deg"))
    except (TypeError, ValueError):
        return ("?", id(p))


def _cogging_refuse_demagged(points: List[Dict[str, Any]], cogging_max_nm: float = 0.0) -> int:
    """Per PHYSICAL geometry (gamma rows together): record the worst irreversible magnet loss of its
    loaded points (`demag_loss_pct`, % of the Br volume) next to its Cogging pp value.

    Owner 2026-11-29: cogging is ALWAYS reported, from the same settings at zero current, whatever the
    loaded points do to the magnets.  A loss above COGGING_DEMAG_REFUSE_FRACTION no longer removes the
    value; it only adds `cogging_demag_note` (the value is the full-strength no-load figure).
    Idempotent; returns the number of geometries above the fraction (noted, not refused).  The name is
    kept for the callers."""
    limit_pct = 100.0 * COGGING_DEMAG_REFUSE_FRACTION
    worst: Dict[Any, float] = {}
    for p in points:
        try:
            v = float(p.get("demag_loss_pct"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(v):
            g = _geo_identity(p)
            worst[g] = max(worst.get(g, 0.0), v)
    bad = {g for g, v in worst.items() if v > limit_pct}
    for p in points:
        if "cogging_pp_Nm" not in p:
            continue
        g = _geo_identity(p)
        p["cogging_demag_loss_pct"] = worst.get(g)
        if g in bad:
            p["cogging_demag_note"] = ("the loaded points lose %.2f %% of Br irreversibly (above %.2f %%); "
                                       "this value is the no-load figure with full-strength magnets"
                                       % (worst[g], limit_pct))
    return len(bad)


from motor_ai_sim.shaft_convention import SHAFT_CONVENTION as _SHAFT_CONVENTION  # noqa: E402
#: The shaft-side fields a stored sweep point carries into the eval cache with its numbers.
_SHAFT_RES_KEYS = ("shaft_convention", "op_mode", "T_shaft_Nm", "P_mech_W", "P_shaft_drag_W",
                   "P_shaft_drag_terms", "torque_side", "shaft_k3d", "shaft_basis_note", "P_sleeve_W")


def _cogging_limits_ok(pt: Dict[str, Any], cogging_max_nm: float, eff_min_pct: float,
                       torque_min_nm: float) -> bool:
    """The opt-in limits of a cogging sweep on one point (a limit that is on and whose value is
    missing counts as broken, never as met)."""
    def _v(k):
        try:
            x = float(pt.get(k))
            return x if math.isfinite(x) else None
        except (TypeError, ValueError):
            return None
    if cogging_max_nm > 0.0:
        c = _v("cogging_pp_Nm")
        if c is None or c > cogging_max_nm:
            return False
    if eff_min_pct > 0.0:
        e = _v("efficiency")
        if e is None or e * 100.0 < eff_min_pct:
            return False
    if torque_min_nm > 0.0:
        # a motor point on the shaft-side convention is gated on its SHAFT torque
        # (owner Q3, 2026-11-25); a generator on what it defined before (the
        # field torque)
        t = (_v("T_shaft_Nm") if (pt.get("shaft_convention") and pt.get("op_mode") != "generator"
                                  and _v("T_shaft_Nm") is not None) else _v("T_em_Nm"))
        if t is None or abs(t) < torque_min_nm:
            return False
    return True


@_optimizer_job("scan")
@_run_coil_worker(lambda a, k: k.get("mesh_preset"))
def _scan_worker(variables, operating_points, steps, coil_temp_c, ripple_max,
                 max_geom, seed, run_id, mesh_size_mm=4.0, min_size_mm=0.3,
                 pole_copy=None, torque_filter=False, n_sectors=1, gap_layers=None,
                 end_winding=0.0, rotor_eddy=False, hi_fidelity=False,
                 structured_gap=False, airgap_macro=False, iron_template=True,
                 geo_mesh=True, element_order=2, demag=False,
                 with_baseline=False, magnet_temp_c=None, cogging_screen=False,
                 cogging_pp=False, cogging_max_nm=0.0, efficiency_min_pct=0.0,
                 torque_min_nm=0.0, mesh_preset=None) -> None:
    import numpy as np  # noqa: F401
    from concurrent.futures import wait, FIRST_COMPLETED
    # Workspace-carrying pool — see workspace.WorkspaceThreadPoolExecutor.
    from motor_ai_sim.workspace import (WorkspaceThreadPoolExecutor
                                        as ThreadPoolExecutor)
    from motor_ai_sim.optimization.optimizer import _pareto_front

    # THE MACHINE THIS SWEEP WAS STARTED ON (machine_binding).  Captured by the
    # route when the sweep was requested - the campaign may have waited in the
    # job queue - and completed here with the baselines of the override key sets
    # the grid uses.  Everything below compares against it, never against its
    # own start, and the record is stamped from it, never from the machine that
    # happens to be loaded when the sweep ends.
    _bind = _MB.current()
    _swept_names = tuple(str(v["name"]) for v in variables
                         if v.get("name") not in ("current_a", "rpm", "gamma_deg"))
    _machine0: Optional[Dict[str, Any]] = None
    _bind_why: Optional[str] = None
    if _bind is not None:
        try:
            _geos0 = _enumerate_geometries(variables, int(max_geom), n_opt=4, seed=seed)
            _bind_why = _bind.prime(
                [tuple(k for k in ov if k != "gamma_deg") for ov in _geos0]
                + [_swept_names])
        except Exception as _e_prime:   # noqa: BLE001 - cannot decide = not a refusal
            log.debug("sweep: machine binding not primed (%s)", _e_prime)
        if not _bind_why:
            _machine0 = {**_bind.stamp(),
                         "fingerprint": _bind.fingerprint_for(_swept_names),
                         "swept": sorted(_swept_names)}
    if _machine0 is not None:
        # The progress payload names the machine the RUNNING sweep was started
        # on, so the points it streams before the result exists are attributed
        # (the Sweep tab no longer has to guess from the machine loaded now).
        with _scan_lock:
            if _scan_owns(run_id):
                _scan_state["machine"] = _machine0
    if _bind_why:
        # Another machine was loaded between "Run" and the first point.
        with _scan_lock:
            if _scan_owns(run_id):
                _scan_state["error"] = _bind_why
                _scan_state["source_changed"] = _bind_why
                _scan_state["running"] = False
        return

    # SWEEP JOURNAL: create and update as we progress
    _sweep_journal_record = None
    _resumed_info = None
    try:
        _cfg_fp = _config_fingerprint()
        _owner = _WSP.workspace().id if _WSP.workspace() else "process"

        # Check if this is a resume (journal already exists with this run_id)
        _existing_journal = _sweep_journal.load_sweep_journal(_config_dir_o())
        if _existing_journal and _existing_journal.sweep_id == str(run_id):
            _sweep_journal_record = _existing_journal
            _resumed_info = _existing_journal.resumed_from_restart
            log.info("resuming sweep %s: %d/%d points already done",
                     run_id, len(_existing_journal.done_points), _existing_journal.total_points)
        else:
            # Build request body for journal.  MUST carry every solver knob
            # _scan_worker takes, not just the ones a resume "usually" needs:
            # a resume that dropped mesh_size_mm/hi_fidelity/demag/etc back to
            # this function's defaults would silently solve the remaining
            # points with different physics than the ones already cached —
            # same bug class as a sweep reading its geometry from the wrong
            # source, just for solver settings instead.
            _req_body = {
                "variables": [{"name": v["name"], "min": v["min"], "max": v["max"],
                              "mode": v.get("mode", "optimize"), "step": v.get("step", 0)}
                             for v in variables],
                "operating_points": operating_points,
                "steps_per_period": steps,
                "ripple_max_pct": ripple_max,
                "max_geometries": max_geom,
                "coil_temp_c": coil_temp_c,
                "seed": seed,
                "mesh_size_mm": mesh_size_mm, "min_size_mm": min_size_mm,
                "pole_copy": pole_copy, "torque_filter": torque_filter,
                "n_sectors": n_sectors, "gap_layers": gap_layers,
                "end_winding": end_winding, "rotor_eddy": rotor_eddy,
                "hi_fidelity": hi_fidelity, "structured_gap": structured_gap,
                "airgap_macro": airgap_macro, "iron_template": iron_template,
                "geo_mesh": geo_mesh, "element_order": element_order,
                "demag": demag, "with_baseline": with_baseline,
                "mesh_preset": mesh_preset,
                "fast2d": bool(_campaign_fast2d()),
            }
            if _campaign_search_profile():
                _req_body["fast2d_search_explicit"] = True
            if cogging_pp:          # absent unless asked: a resume reproduces the opt-in
                _req_body.update({"cogging_pp": True, "cogging_max_nm": float(cogging_max_nm),
                                  "efficiency_min_pct": float(efficiency_min_pct),
                                  "torque_min_nm": float(torque_min_nm)})
            # Both change the SOLVE of a point and belong to every sweep that set them: they were kept only beside cogging_pp (the
            # temperature) or never (the screen), so a continued sweep solved its second half with other magnets.
            if magnet_temp_c is not None:
                _req_body["magnet_temp_c"] = float(magnet_temp_c)
            if cogging_screen:
                _req_body["cogging_screen"] = True
            if get_request_materials():         # the sweep's own materials: a continued one has no request to read them from
                _req_body["materials"] = get_request_materials()
            _total_pts = len(_enumerate_geometries(variables, int(max_geom), n_opt=4, seed=seed)) * len(operating_points)
            if with_baseline:
                _total_pts += 1
            _sweep_journal_record = _sweep_journal.create_sweep_journal(
                _config_dir_o(),
                sweep_id=str(run_id),
                request_body=_req_body,
                total_points=_total_pts,
                owner=_owner,
                machine_fp=_cfg_fp,
            )
    except Exception as _e_journal:
        log.debug("sweep journal creation failed: %s", _e_journal)

    try:
        geos = _enumerate_geometries(variables, int(max_geom), n_opt=4, seed=seed)
        tasks = []  # (geom_id, op_index, overrides, current, op_gamma, op_rpm)
        for gi, ov in enumerate(geos):
            for oi, op in enumerate(operating_points):
                # rpm rides on the task: the request accepted a per-operating-
                # point rpm, echoed it into the result — and never passed it to
                # a single eval, so every point solved at the config speed while
                # labeled with the requested one.  None = "the config's speed",
                # so an omitted rpm changes nothing.
                _rpm = op.get("rpm")
                tasks.append((gi, oi, ov, float(op.get("current_a", 85.0)),
                              float(op.get("gamma_deg", 0.0)),
                              float(_rpm) if _rpm else None))
        # ORDER: all points at the LOWEST current first, then the next current,
        # … (user rule 2026-08-21: the low-current family maps the whole
        # picture early, and a couple of high-current points at the end are
        # enough to complete it — so an early Stop still leaves a usable
        # result).  Within one current group, γ then geometry order.  The same
        # grouping also maximises the eddy warm-cache hit rate: the queue
        # neighbour almost always shares the operating point, so its seed
        # passes the same-angle settle test and the extra warm-up period is
        # skipped.
        tasks.sort(key=lambda t: (t[3],
                                  float(t[2].get("gamma_deg", t[4])), t[0]))
        with _scan_lock:
            if not _scan_owns(run_id):
                return                      # superseded before we even started
            _scan_state.update(total=len(tasks) + (1 if with_baseline else 0), done=0)
        points: List[Any] = [None] * len(tasks)

        # Sweep a FULL electrical period: the iron/magnet eddy losses are
        # computed from dB/dt and need the whole period for a correct frequency
        # content (a 1/6-period window inflated them ~2-5× → wrong efficiency).
        # ``steps`` frames/period — 18 gives 3 samples per 6·k ripple cycle.
        _NPER = 1.0

        def _cache_key(geo_ov, I, g, rpm=None):
            # Fingerprint PER CALL, not once for the scan: each eval subprocess
            # reads the config fresh, so a mid-sweep config edit changes the
            # remaining points' physics — computing the fingerprint once stored
            # those points under the PRE-edit fingerprint, and a later sweep on
            # the old config got cache hits carrying new-config physics.  The
            # hash is microseconds against a multi-minute FEM eval.
            _excl = tuple(geo_ov.keys())
            _cfg_fp = _config_fingerprint(_excl)
            return _eval_cache_key(geo_ov, I, steps, coil_temp_c, _NPER, g,
                                 mesh_size_mm, min_size_mm, n_sectors, pole_copy, torque_filter, _cfg_fp,
                                 gap_layers, end_winding, rotor_eddy, hi_fidelity, structured_gap, airgap_macro,
                                 iron_template=iron_template, geo_mesh=geo_mesh,
                                 element_order=element_order, demag=demag,
                                 pins=_scan_pins(rpm, magnet_temp_c, cogging_screen),
                                 sampling_purpose="optimization",
                                 fp_excludes=_excl)

        # MAGNET TEMPERATURE of this sweep as the server resolves it (requested / used / source / card): stamped on every point and
        # in scan_params.  Blank = the card as written; nothing about the solve changes.
        _mag_rec = _magnet_record(magnet_temp_c)
        _phys0 = _physics_stamp.identity()      # the solver and the material cards this sweep starts with

        def _mk_point(out, ov, I, gi, oi, g, rpm=None, source_fp=None):
            pt = _point_from_eval(out, ov, I, gi, oi, ripple_max)
            if _mag_rec.get("used_c") is not None:
                pt["magnet_temp_used_c"] = float(_mag_rec["used_c"])
            if not (cogging_pp and demag):
                # a shared-cache entry stored by an opt-in run carries the loaded Br loss; an option-OFF
                # sweep returns exactly the payload it always did
                pt.pop("demag_loss_pct", None)
            pt["gamma_deg"] = g    # stamp γ so the chart can group/connect without the request
            pt["source_cfg_fp"] = source_fp or _config_fingerprint(
                tuple(k for k in ov if k != "gamma_deg"))
            # Stamp the SOLVED speed too: the frontend re-derives P = T·ω from
            # its live sim.rpm when the point carries none, which is wrong the
            # moment the user changes speed after the sweep.
            try:
                pt["rpm"] = float(rpm) if rpm else float(
                    get_config().get("simulation", {}).get("rpm", 0.0) or 0.0)
            except Exception:   # noqa: BLE001
                pass
            return pt

        # Threads for the eval subprocess: None (= one, bit-identical) for the
        # fanned-out points; the SOLO seed point below sets it while it runs
        # alone (see _eval_env_for).
        _solo_ctx = {"threads": None}

        # ── COGGING pp (opt-in): one no-load solve per geometry ────────────
        # Same steps, n_periods (so the same rotor positions), mesh, gap layers
        # and magnet temperature as the loaded points; current 0, gamma 0, the
        # config speed (at I = 0 the speed only sets the time axis), rotor eddy
        # and demag off (nothing to eddy / de-rate without current).  The key
        # carries the geometry + these settings and NOT the operating point, so
        # both currents of a geometry (and a later sweep) share one solve.
        _cog = None
        if cogging_pp:
            from motor_ai_sim.simulation.fem_solver_2d import _run_magnet_temp_c as _mt_res
            _mt_resolved = _mt_res(magnet_temp_c)
            try:
                _cog_ident = _cogging_identity()      # fail closed: no identity = no cache, no value
                _cog_ident_err = None
            except Exception as _e_id:                # noqa: BLE001
                _code = _cogging_identity_code(_e_id)
                logging.getLogger(__name__).warning("cogging identity unavailable (%s): %s", _code, _e_id)
                _cog_ident, _cog_ident_err = None, "build / material identity unavailable (%s)" % _code

            def _cog_key(geo_ov):
                _excl = tuple(geo_ov.keys())
                _fp = _config_fingerprint(_excl)
                if _fp == "nofp":
                    raise RuntimeError("the config fingerprint is unavailable")
                if _cog_ident is None:
                    raise RuntimeError("the build / material identity is unavailable")
                _sim = dict(get_config().get("simulation") or {})
                return _eval_cache_key(geo_ov, 0.0, steps, coil_temp_c, _NPER, 0.0,
                                       mesh_size_mm, min_size_mm, n_sectors, pole_copy,
                                       torque_filter, _fp,
                                       gap_layers, end_winding, rotor_eddy, hi_fidelity,
                                       structured_gap, airgap_macro,
                                       iron_template=iron_template, geo_mesh=geo_mesh,
                                       element_order=element_order, demag=False,
                                       pins={**(_scan_pins(None, magnet_temp_c) or {}),
                                             "cogging_pp": True, "no_load": True,
                                             "basis": COGGING_BASIS,
                                             "drive": "current",
                                             "eddy": bool(_sim.get("eddy", False)),
                                             "magnet_temp_resolved": _mt_resolved,
                                             "materials": _cog_ident["materials"],
                                             "solver": _cog_ident["build"],
                                             "image": _cog_ident.get("image")},
                                       sampling_purpose="optimization",
                                       fp_excludes=_excl)

            def _cog_solve(geo_ov):
                # Unexcited (no_load: current drive, zero current and voltage, no PWM / block
                # current), rotor eddy as the loaded points have it, demag OFF with the magnets at
                # the loaded points' temperature: the stated basis is "no-load, full-strength
                # magnets".  rpm = the config speed (time axis only).
                return _subprocess_eval(geo_ov, 0.0, steps, coil_temp_c, n_periods=_NPER,
                                        gamma_deg=0.0, mesh_size_mm=mesh_size_mm,
                                        min_size_mm=min_size_mm, pole_copy=pole_copy,
                                        torque_filter=torque_filter, n_sectors=n_sectors,
                                        gap_layers=gap_layers, end_winding_factor=end_winding,
                                        rotor_eddy=rotor_eddy, hi_fidelity=hi_fidelity,
                                        structured_gap=structured_gap, airgap_macro=airgap_macro,
                                        iron_template=iron_template, geo_mesh=geo_mesh,
                                        element_order=element_order, demag=False,
                                        owner="scan", magnet_temp_c=magnet_temp_c,
                                        ripple_pct_gate=False, sampling_purpose="optimization",
                                        no_load=True)
            _cog = _SweepCogging(_cog_key, _cog_solve, steps, _mt_resolved,
                                 refuse=(_cog_ident_err or _cogging_no_load_refusal()),
                                 demag_at_load=bool(demag), identity=_cog_ident)

        def _with_cogging(pt, geo_ov, cached_only=False):
            """Add the geometry's Cogging pp to a loaded point and apply the opt-in limits.
            A point that did not solve keeps no value (its error says why)."""
            if _cog is None or not pt.get("feasible"):
                return pt
            f = _cog.cached(geo_ov) if cached_only else _cog.fields(geo_ov)
            if f is None:
                return pt
            pt.update(f)
            if pt.get("eligible") and not _cogging_limits_ok(
                    pt, float(cogging_max_nm), float(efficiency_min_pct), float(torque_min_nm)):
                pt["eligible"] = False
            return pt

        def _pub():
            """The live list of finished points; the 0.5 % Br-loss rule (per PHYSICAL geometry, gamma rows
            together) is applied to it BEFORE it is published, so neither the chart nor a live Apply ever
            sees a value the rule would refuse."""
            lst = [p for p in points if p is not None]
            if _cog is not None:
                _cogging_refuse_demagged(lst, float(cogging_max_nm))
            return lst

        # a cache-hit point that still lacks its Cogging pp: its loaded eval is
        # reused, only the (shared) no-load solve is missing
        _hit_out: Dict[int, Dict[str, Any]] = {}

        def _do(i_t):
            # COMPUTE path — only cache MISSES reach here (hits are pre-filled
            # before the pool starts, see below).  γ as a swept variable
            # overrides the operating-point γ; it is NOT a geometry key.
            i, (gi, oi, ov, I, opg, oprpm) = i_t
            g = float(ov.get("gamma_deg", opg))
            geo_ov = {k: v for k, v in ov.items() if k != "gamma_deg"}
            # The fingerprint the sweep STARTED with, not this point's start:
            # a point that starts after another machine was loaded must not
            # compare the new machine with itself (incident 2026-10-29).
            fp_before = (_bind.fingerprint_for(tuple(geo_ov)) if _bind is not None
                         else _config_fingerprint(tuple(geo_ov)))
            if i in _hit_out:
                # loaded eval already cached: only the no-load solve is missing
                return i, _with_cogging(_mk_point(_hit_out[i], ov, I, gi, oi, g, oprpm, fp_before),
                                        geo_ov)
            out = _subprocess_eval(geo_ov, I, steps, coil_temp_c,
                                   n_periods=_NPER, gamma_deg=g,
                                   mesh_size_mm=mesh_size_mm, min_size_mm=min_size_mm,
                                   pole_copy=pole_copy, torque_filter=torque_filter,
                                   n_sectors=n_sectors, gap_layers=gap_layers,
                                   end_winding_factor=end_winding, rotor_eddy=rotor_eddy,
                                   hi_fidelity=hi_fidelity, structured_gap=structured_gap,
                                   airgap_macro=airgap_macro,
                                   iron_template=iron_template, geo_mesh=geo_mesh,
                                   element_order=element_order, demag=demag,
                                   rpm=oprpm, owner="scan",
                                    threads=_solo_ctx["threads"],
                                    magnet_temp_c=magnet_temp_c,
                                    **({"ripple_pct_gate": False} if cogging_screen else {}),
                                    **({"report_demag_loss": True} if cogging_pp and demag else {}),
                                    sampling_purpose="optimization")
            if _config_fingerprint(tuple(geo_ov)) != fp_before:
                out = {"ok": False, "error": "source config changed during FEM scan",
                       "source_changed": True, "computed": True}
            if isinstance(out, dict) and out.get("source_changed"):
                # The machine is no longer the one this sweep started on: the
                # sweep stops here (the supervising loop sees ``tripped``).
                with _scan_lock:
                    if _scan_owns(run_id):
                        _scan_state["source_changed"] = out.get("error")
                if out.get("computed"):
                    # Solved, then discarded: kept as a LOG line (no value, can
                    # never be served as a hit) under the machine it was meant for.
                    _log_eval_failure_cache(_cache_key(geo_ov, I, g, oprpm), out,
                                            overrides=geo_ov, current_a=I,
                                            gamma_deg=g,
                                            cfg_fp=(_bind.fingerprint_full if _bind else None))
            elif out and out.get("ok"):
                _store_eval(_cache_key(geo_ov, I, g, oprpm), out)   # cache successful evals only
            else:
                # The negative result goes to the LOG, never to the cache.
                _log_eval_failure_cache(_cache_key(geo_ov, I, g, oprpm), out,
                                        overrides=geo_ov, current_a=I,
                                        gamma_deg=g)
            return i, _with_cogging(_mk_point(out, ov, I, gi, oi, g, oprpm, fp_before), geo_ov)

        def _dead(i_t, exc):
            """The failed point of an evaluation that raised: it stays on the chart and in the count with its reason, like any
            other point that did not solve.  It used to vanish, and the sweep ended with fewer points than it was asked for."""
            i, (gi, oi, ov, I, opg, _oprpm) = i_t
            log.warning("sweep point %s at %.4g A failed: %s: %s", ov, I, type(exc).__name__, exc)
            return i, dict(_point_from_eval({"ok": False, "error": "the evaluation failed: %s" % (str(exc) or type(exc).__name__)},
                                            ov, I, gi, oi, ripple_max), gamma_deg=float(ov.get("gamma_deg", opg)))

        # PREFILL: instantly plot every point already in the cache (from prior
        # sweeps — survives a backend restart via .scan_cache.jsonl) with NO FEM
        # re-run, then compute ONLY the misses.  This is what makes a re-run's
        # already-computed points appear on the chart immediately (0 s) instead
        # of trickling through the worker, and shrinks the work to the new points.
        # GEOMETRY GATE (before the cache, before any FEM): a grid point that
        # breaks a closed-form feasibility bound — a winding that cannot fit the
        # slot being the one that bites — is REJECTED, not clamped-and-solved.
        # One check per geometry, memoised by geom_id; pure arithmetic.
        _rej: Dict[int, Any] = {}
        misses = []
        n_rejected = 0
        for i, t in enumerate(tasks):
            gi, oi, ov, I, opg, oprpm = t
            g = float(ov.get("gamma_deg", opg))
            geo_ov = {k: v for k, v in ov.items() if k != "gamma_deg"}
            if gi not in _rej:
                _rej[gi] = _geometry_reject_detail(ov)
            if _rej[gi]:
                _why, _viol = _rej[gi]
                points[i] = {"overrides": ov, "current_a": I, "geom_id": gi,
                             "op_index": oi, "gamma_deg": g, "fem": False,
                             "feasible": False, "eligible": False,
                             "geometry_rejected": True, "error": _why,
                             "geometry_violations": _viol}
                n_rejected += 1
                _log_prefence_reject(geo_ov, I, g, _why)
                continue
            out = _EVAL_CACHE.get(_cache_key(geo_ov, I, g, oprpm))
            if out is not None:
                points[i] = _mk_point(out, ov, I, gi, oi, g, oprpm)
                if _cog is not None and points[i].get("feasible"):
                    _with_cogging(points[i], geo_ov, cached_only=True)
                    if "cogging_pp_Nm" not in points[i]:
                        _hit_out[i] = out          # computed below, loaded eval reused
                        misses.append((i, t))
                        points[i] = None
            else:
                misses.append((i, t))
        if n_rejected:
            log.info("sweep: %d of %d points rejected before solving — %s",
                     n_rejected, len(tasks),
                     next(m[0] for m in _rej.values() if m))
        n_cached = sum(1 for p in points if p is not None) - n_rejected
        with _scan_lock:
            if _scan_owns(run_id):
                _scan_state["cached"] = n_cached
                _scan_state["rejected"] = n_rejected
                # A rejected point IS done — nothing will ever be computed for
                # it — so it counts towards progress, or the bar stalls short of
                # total for the whole run.
                _scan_state["done"] = n_cached + n_rejected
                _scan_state["points"] = _pub()   # instant plot
        # SWEEP JOURNAL: mark all prefilled/rejected points as done — by their
        # ACTUAL task index (wherever `points[i]` got filled above), not by
        # `range(n_cached + n_rejected)`: a cache hit is rarely the first N
        # tasks in the list (the queue is sorted by current/γ/geometry, not by
        # cache membership), so range() stamped the wrong indices as done and
        # `resumed_from_restart.done_before` under-reported what was actually
        # already on disk.
        if _sweep_journal_record:
            for i, _p in enumerate(points):
                if _p is not None:
                    _sweep_journal.update_sweep_journal(_config_dir_o(), str(run_id), i)
            # Update the progress state with resume info if this is a resume
            if _resumed_info and _scan_owns(run_id):
                with _scan_lock:
                    _scan_state["resumed_from_restart"] = {
                        "at": _resumed_info.at,
                        "done_before": _resumed_info.done_before,
                        "total": _resumed_info.total,
                    }

        # Manual executor so a Stop can cancel the not-yet-started tasks; the
        # already-running subprocesses are killed by scan_cancel through the
        # live-eval registry (owner "scan"); the partial results computed so
        # far are kept and shown.
        # ── ONCE PER SWEEP, THEN FAN OUT (user 2026-09-06) ────────────────
        # The eddy warm-up march and the demag pre-pass are a one-off that the
        # queue's FIRST point can pay for everybody: it publishes its settled
        # eddy field and its Br map, and every later point continues them
        # (SB_SEED_FROM_PREVIOUS in _EVAL_ENV).  Fanning out cold makes all
        # _SCAN_WORKERS pay it at once instead.  The decision — and the four
        # cases it distinguishes — is `serial_first_decision`; the reason is
        # logged either way, because "why is the first point alone" is exactly
        # the question a watched sweep raises.
        done = n_cached + n_rejected
        _sf_rpm = next((t[5] for _i, t in misses if t[5]), None)
        _seed_ok, _seed_why = _seed_usable_for(
            int(steps), float(coil_temp_c), _sf_rpm, _NPER,
            need_br=bool(demag))
        _serial_first, _sf_why = serial_first_decision(
            len(misses), _job_workers(), bool(demag), bool(rotor_eddy),
            _seed_ok, eddy_method=_sweep_eddy_method())
        log.info("sweep seeding: %s — %s%s",
                 "FIRST POINT SOLO, then fan out" if _serial_first
                 else "fan out immediately", _sf_why,
                 "" if _seed_ok else " (%s)" % _seed_why)
        if _serial_first and misses and not _scan_state["cancel"]:
            # The solo point has the machine to itself: give it several BLAS
            # threads (2026-09-08: 29 min on one core while 9 workers idled).
            _solo_ctx["threads"] = _solo_seed_threads()
            log.info("sweep seeding: the solo first point runs with %d threads",
                     _solo_ctx["threads"])
            try:
                i0, pt0 = _do(misses[0])
                points[i0] = pt0
                done += 1
            except Exception as _e_sf:   # noqa: BLE001 — a dead first point: the rest fan out cold
                if not _scan_state["cancel"]:
                    i0, pt0 = _dead(misses[0], _e_sf)
                    points[i0] = pt0
                    done += 1
            finally:
                _solo_ctx["threads"] = None      # the fan-out stays one-thread
            misses = misses[1:]
            with _scan_lock:
                if _scan_owns(run_id):
                    _scan_state["done"] = done
                    _scan_state["points"] = _pub()

        _n_pool = _job_workers()
        ex = ThreadPoolExecutor(max_workers=_n_pool)
        _sib_tok = _EVAL_SIBLINGS.set(min(len(misses), _n_pool))
        try:
            futs = {ex.submit(_do, it): it for it in misses}
        finally:
            _EVAL_SIBLINGS.reset(_sib_tok)
        try:
            # Poll with a 1 s timeout instead of blocking on as_completed(): a Stop
            # must take effect within ~1 s EVEN IF the in-flight subprocess evals
            # are slow or hung — otherwise as_completed() blocks waiting for a
            # future that never completes, the cancel is never seen, and
            # _scan_state["running"] stays True (→ "a scan is already running" 409
            # on the next Run).  On cancel we stop harvesting and shut down; the
            # ~few running subprocesses finish/timeout on their own in the
            # background and are ignored.
            pending = set(futs)
            while pending:
                if _scan_state["cancel"]:
                    break
                if _bind is not None and _bind.poll():
                    # Another machine was loaded: stop dispatching and kill the
                    # evals in flight - they would be discarded anyway.  A point
                    # that ended before this look keeps its own answer (one that
                    # was solved across the change says so itself).
                    just_done, pending = {f for f in pending if f.done()}, set()
                    _kill_live_evals("scan")
                else:
                    just_done, pending = wait(pending, timeout=1.0,
                                              return_when=FIRST_COMPLETED)
                for fut in just_done:
                    try:
                        i, pt = fut.result()
                    except Exception as exc:  # noqa: BLE001 - a single dead eval must not stall the sweep
                        if _scan_state["cancel"]:
                            continue          # ended by Stop: no failure
                        i, pt = _dead(futs[fut], exc)
                    points[i] = pt
                    done += 1
                    # SWEEP JOURNAL: mark this point as done
                    if _sweep_journal_record:
                        _sweep_journal.update_sweep_journal(_config_dir_o(), str(run_id), i)
                with _scan_lock:
                    if _scan_owns(run_id):
                        _scan_state["done"] = done
                    # live-stream the points computed so far so the chart fills in
                    # as the sweep runs (not only at the end).
                    if _scan_owns(run_id):
                        _scan_state["points"] = _pub()
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        _src_changed = (_bind.tripped if _bind is not None else None)
        if _src_changed:
            # THE SWEEP STOPPED BECAUSE ITS MACHINE CHANGED.  Every point that
            # was not finished is a failed point carrying the reason - on the
            # chart and in the table - instead of vanishing from the count.
            with _scan_lock:
                if _scan_owns(run_id):
                    _scan_state["source_changed"] = _src_changed
            for _i, (_gi, _oi, _ov, _I, _opg, _orpm) in enumerate(tasks):
                if points[_i] is None:
                    points[_i] = {"overrides": _ov, "current_a": _I, "geom_id": _gi,
                                  "op_index": _oi,
                                  "gamma_deg": float(_ov.get("gamma_deg", _opg)),
                                  "fem": False, "feasible": False, "eligible": False,
                                  "final_validation_status": "failed",
                                  "apply_eligible": False, "source_changed": True,
                                  "error": _src_changed}
            log.warning("sweep %s stopped: %s", run_id, _src_changed)
        points = [p for p in points if p is not None]
        _n_demag_refused = (_cogging_refuse_demagged(points, float(cogging_max_nm))
                            if _cog is not None else 0)

        # segments: the two operating points of one geometry
        by_geom: Dict[int, List[int]] = {}
        for idx, p in enumerate(points):
            by_geom.setdefault(p["geom_id"], []).append(idx)
        segments = [v for v in by_geom.values() if len(v) == 2]

        elig = [(idx, p) for idx, p in enumerate(points) if p.get("eligible")]
        # Fall back to all FEASIBLE points if the ripple gate excluded everything
        # (FEM ripple at a low step count is coarse) — the front always shows.
        pool = elig if elig else [(idx, p) for idx, p in enumerate(points) if p.get("feasible")]
        obj = [(p["torque_per_mass_Nm_kg"], p["efficiency"]) for _, p in pool]
        front_local = _pareto_front(obj) if obj else []
        pareto_indices = sorted([pool[i][0] for i in front_local],
                                key=lambda i: points[i]["torque_per_mass_Nm_kg"])

        # baseline = current motor at operating point 0 (real FEM) — skipped on
        # a Stop so the partial result shows immediately, and skipped unless the
        # request asked for it (with_baseline; a cached eval is still attached).
        # "The current motor at operating point 0" is at that point's SPEED as well: it was solved at the speed of the loaded
        # configuration, and an anchor at 3000 rpm beside a family swept at 9000 rpm says nothing about the family.
        _bR = float(operating_points[0]["rpm"]) if operating_points[0].get("rpm") else None
        _bck0 = _cache_key({}, float(operating_points[0].get("current_a", 85.0)),
                           float(operating_points[0].get("gamma_deg", 0.0)), _bR)
        if (_scan_state["cancel"] or _src_changed
                or (not with_baseline and _EVAL_CACHE.get(_bck0) is None)):
            baseline = {"feasible": False, "fem": True, "overrides": {}}
        else:
            _bI = float(operating_points[0].get("current_a", 85.0))
            # The baseline anchors the chart as "the current motor at operating
            # point 0" — so it must run AT operating point 0, γ included.  It
            # used to hardcode γ=0 while every grid point ran the op's γ: with
            # op γ = 12° the anchor was a different operating point than the
            # family it anchors, labeled as the same one.
            _bG = float(operating_points[0].get("gamma_deg", 0.0))
            _bck = _cache_key({}, _bI, _bG, _bR)
            base_out = _EVAL_CACHE.get(_bck)
            if base_out is None:
                base_out = _subprocess_eval({}, _bI, steps, coil_temp_c, n_periods=_NPER,
                                            gamma_deg=_bG,
                                            mesh_size_mm=mesh_size_mm, min_size_mm=min_size_mm,
                                            pole_copy=pole_copy, torque_filter=torque_filter,
                                            n_sectors=n_sectors, gap_layers=gap_layers,
                                            end_winding_factor=end_winding, rotor_eddy=rotor_eddy,
                                            hi_fidelity=hi_fidelity, structured_gap=structured_gap,
                                       airgap_macro=airgap_macro,
                                       iron_template=iron_template, geo_mesh=geo_mesh,
                                       element_order=element_order, demag=demag,
                                       rpm=_bR, owner="scan",
                                       magnet_temp_c=magnet_temp_c,
                                       **({"ripple_pct_gate": False} if cogging_screen else {}),
                                       **({"report_demag_loss": True} if cogging_pp and demag else {}),
                                       sampling_purpose="optimization")
                if base_out and base_out.get("ok"):
                    _store_eval(_bck, base_out)
            baseline = _point_from_eval(base_out, {}, _bI, -1, 0, ripple_max)
            baseline["gamma_deg"] = _bG
            baseline["rpm"] = _bR or float((get_config().get("simulation") or {}).get("rpm", 0.0) or 0.0)
            if not (cogging_pp and demag):
                baseline.pop("demag_loss_pct", None)
            if _cog is not None and baseline.get("feasible"):
                _with_cogging(baseline, {})
                _cogging_refuse_demagged([baseline], float(cogging_max_nm))
        with _scan_lock:
            if _scan_owns(run_id):
                _scan_state["done"] = len(tasks) + (1 if with_baseline else 0)

        n_built = sum(1 for p in points if p.get("feasible"))
        result = {
            "points": points, "segments": segments, "pareto_indices": pareto_indices,
            "baseline": baseline, "n_total_points": len(points),
            "n_built": n_built, "n_failed": len(points) - n_built,
            "n_eligible_points": len(elig), "n_geometries": len(geos),
            # min/max/STEP of every swept variable — the frontend restores the
            # sweep's variable cards from this after a reload (user 2026-09-04:
            # after a crash everything came back except the swept variables).
            "variables": [{"name": v["name"], "min": float(v["min"]), "max": float(v["max"]),
                           "step": float(v.get("step") or 0.0)}
                          for v in variables if v.get("name") not in ("current_a", "rpm")],
            "operating_points": operating_points, "ripple_max_pct": float(ripple_max),
            "objective": "pareto_torque_density_vs_efficiency_FEM",
            "steps_per_period": int(steps), "fem": True,
            # the preset the sweep ran at and the EFFECTIVE steps / gap rows (a sweep stored before this key is labelled
            # from its stored request by sweep_settings_of)
            **({"mesh_preset": _stamp_solved(mesh_preset, points)} if mesh_preset else {}),
            "final_validation_status": "preliminary",
            # WHICH RUN THIS IS.  The panel polls one endpoint for "is my run
            # done" and "here is the result", and those were only ever the same
            # thing by luck: after a restart the state holds the RESTORED last
            # scan with running=False, so a poll that arrives before the new run
            # flips the flag reads someone else's result as its own — a sweep of
            # magnet_height/rotor_hole showed a table of slot_height points.
            # Stamped here so the client can refuse a result it did not ask for.
            "run_id": str(run_id or ""),
            # The eval-log campaign of this run: every row it wrote to
            # ``.opt_dataset.jsonl`` / ``.scan_cache.jsonl`` carries this id, so
            # a saved sweep can be tied back to (and rebuilt from) those rows.
            "campaign_id": str(getattr(_eval_log.current(), "id", "") or ""),
            # solver params for this scan → lets the cache be re-seeded from this
            # result later with the exact same key inputs (see /scan/seed_cache).
            # The list must be COMPLETE: seed_cache once rebuilt keys from just
            # five of these plus defaults for the rest, so a sweep run with
            # rotor_eddy/demag/n_sectors set was re-filed under the default-
            # physics key — and the next default sweep served its numbers as if
            # computed without those settings.  The run-time fingerprint is
            # stored too: seeding after a config edit must not stamp old-config
            # results as current.
             "scan_params": {"coil_temp_c": float(coil_temp_c), "magnet": _mag_rec, "mesh_size_mm": float(mesh_size_mm),
                            "min_size_mm": float(min_size_mm), "pole_copy": pole_copy,
                            "torque_filter": bool(torque_filter),
                            "n_sectors": int(n_sectors), "gap_layers": _resolve_gap_layers(gap_layers)[0],
                            "end_winding": float(end_winding), "rotor_eddy": bool(rotor_eddy),
                            "hi_fidelity": bool(hi_fidelity), "structured_gap": bool(structured_gap),
                            "airgap_macro": bool(airgap_macro), "iron_template": bool(iron_template),
                            "geo_mesh": bool(geo_mesh), "element_order": int(element_order),
                             # the machine the sweep STARTED on, not the one
                             # loaded when it ends (incident 2026-10-29)
                             "demag": bool(demag),
                             "cfg_fp": (_bind.fingerprint_full if _bind is not None
                                        else _config_fingerprint()),
                             "validation_provenance_version": 1,
                             # the solver and the material cards the sweep started with (seed_cache)
                             "physics": _phys0,
                             "sampling_purpose": "optimization"},
        }
        if _cog is not None:        # absent unless asked: the saved sweep keeps what was measured
            _feas = [p for p in points if p.get("feasible")]
            _cp = [p for p in _feas if "cogging_pp_Nm" in p]
            _meas = [p for p in _cp if p.get("cogging_pp_Nm") is not None]
            result["cogging_pp"] = {
                "steps_requested": int(steps),
                "steps_effective": sorted({p["cogging_steps_per_period"] for p in _meas
                                           if p.get("cogging_steps_per_period") is not None}),
                "magnet_temp_c": _cog.temp, "refused": _cog.refuse,
                "basis": COGGING_BASIS, "basis_text": COGGING_BASIS_TEXT,
                "demag_at_load": bool(demag), "demag_refuse_fraction": COGGING_DEMAG_REFUSE_FRACTION,
                "n_geometries_refused_by_demag": 0,
                "n_geometries_demag_noted": int(_n_demag_refused),
                "no_load_solves": int(_cog.solves), "n_geometries": len(geos),
                "n_measured": len(_meas), "n_missing": len(_cp) - len(_meas),
                # final only when EVERY point carries a successful final measurement
                # final only when EVERY feasible point carries a successful final measurement
                "final": bool(_feas and len(_cp) == len(_feas) and len(_meas) == len(_cp)
                              and all(p.get("cogging_final") for p in _meas)),
                "limit_nm": float(cogging_max_nm), "efficiency_min_pct": float(efficiency_min_pct),
                "torque_min_nm": float(torque_min_nm)}
        if _src_changed:
            result["source_changed"] = _src_changed
        # WHICH MACHINE: the start-of-run stamp (die / config / duty +
        # fingerprint).  The client compares it with the machine on screen and
        # refuses a chart that belongs to another motor - with the end-of-run
        # stamp a stopped sweep of machine A would have read as machine B's.
        if _machine0 is not None:
            result["machine"] = _machine0
        with _scan_lock:
            if _scan_owns(run_id):
                result.setdefault("machine", _machine_stamp(_swept_geo_keys(result)))
                _scan_state["result"] = result
        # A run that computed NOTHING (Stopped at 0/N) must not replace the last
        # sweep on disk - the owner lost a 7/8-point sweep that way (2026-10-30).
        if _sweep_saves.computed_points(result) >= 1:
            _save_last_scan(result)   # persist so it survives reload / restart
        # File the run in the workspace's saved sweeps (it ended with computed
        # points, finished or Stopped) so the next Run cannot destroy it.
        _sweep_saves.autosave(
            result,
            state=("machine-changed" if _src_changed
                   else "cancelled" if _scan_state.get("cancel") else "finished"),
            n_planned=len(tasks))
        # SWEEP JOURNAL: mark as finished
        if _sweep_journal_record:
            _sweep_journal.finish_sweep_journal(_config_dir_o(), str(run_id))
    except Exception as e:  # noqa: BLE001
        log.exception("FEM scan failed")
        with _scan_lock:
            if _scan_owns(run_id):
                _scan_state["error"] = str(e)
    finally:
        # SWEEP JOURNAL: cancel if user stopped the sweep
        if _sweep_journal_record:
            with _scan_lock:
                # A sweep that stopped because its machine changed must not be
                # auto-resumed after a restart onto whatever is loaded then.
                if _scan_state.get("cancel") or (_bind is not None and _bind.tripped):
                    _sweep_journal.cancel_sweep_journal(_config_dir_o(), str(run_id))
        with _scan_lock:
            # ONLY if we are still the current run — otherwise this clears the
            # flag for the run that superseded us, which is the bug above.
            if _scan_owns(run_id):
                _scan_state["running"] = False


_PRESET_REQUEST_KEYS = ("steps_per_period", "gap_layers", "mesh_size_mm", "min_size_mm", "n_sectors")


def _with_preset(req):
    """``(request, record)``: a request that names a ``preset`` is completed from it for the machine that is loaded.

    Only the settings the request does NOT state are filled (a stated one stays and is listed as overridden = "custom").
    The outer-air factor and the per-part sizes are not request fields of the optimiser: they come from the machine's
    stored Mesh block, and the record says so (``not_applied``).  No preset = the request unchanged, record ``None``."""
    name = getattr(req, "preset", None)
    if not name:
        return req, None
    from motor_ai_sim import mesh_presets as _MP
    stated = {k: getattr(req, k) for k in req.model_fields_set
              if k in _PRESET_REQUEST_KEYS and getattr(req, k) is not None}
    try:
        done = _MP.fill_body(name, stated, dict(get_config().get("geometry") or {}), steps_key="steps_per_period")
    except _MP.PresetError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    body = done["body"]
    new = req.model_copy(update={k: body[k] for k in _PRESET_REQUEST_KEYS if k in body})
    rec = dict(done["record"])
    rec["not_applied"] = ["outer_air_factor", "component_mesh"]
    return new, rec


def _optimization_preset_steps(geometry=None) -> int:
    """Steps per electrical period of the Optimization preset for the loaded machine (read from the stored preset)."""
    from motor_ai_sim import mesh_presets as _MP
    g = dict(geometry if geometry is not None else (get_config().get("geometry") or {}))
    try:
        return int(_MP.steps_for("optimization", g))
    except _MP.PresetError as exc:
        raise HTTPException(status_code=422, detail="the Optimization preset cannot be resolved: %s" % exc)


def _resolve_run_settings(rs, mode: str, body_magnet=None):
    """The run settings from the panel's ``{preset, overrides}`` (``run_settings.resolve``), for the loaded machine: steps per
    period and gap rows are what the run uses, the other keys are shown read-only.  A bad record is a 422; a record whose digest differs from the one the panel displayed is a 409."""
    from motor_ai_sim import run_settings as _RS
    # the magnet temperature: the run settings' own, or the request body's (then the digest, the token and the stamp are resolved WITH it,
    # so a number typed only in the body is part of the identity like one typed in the panel); two different numbers are refused
    mt = rs.magnet_temp_c
    if body_magnet is not None:
        if mt is not None and abs(float(body_magnet) - float(mt)) > 1e-9:
            raise HTTPException(status_code=422, detail="magnet_temp_c %g differs from the run settings' %g" % (float(body_magnet), float(mt)))
        mt = float(body_magnet)
    try:
        out = _RS.resolve(rs.preset, rs.overrides, get_config(), mode, magnet_temp_c=mt)
    except _RS.RunSettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if mt is not None:
        from motor_ai_sim.routes.simulation import typed_magnet_temp_refusal
        _why = typed_magnet_temp_refusal(mt)      # the same limit the Simulation run refuses
        if _why:
            raise HTTPException(status_code=422, detail=_why)
    # What the FINAL designs of this run are solved with (a sweep has none).  A display note: not part of the digest or the token.
    _st = out["settings"]
    _n, _rows = _final_resolution(_st["steps_per_period"], _st["gap_layers"])
    out["finalist_note"] = (None if mode == "sweep" or (_n, _rows) == (int(_st["steps_per_period"]), float(_st["gap_layers"])) else
                            {"min_steps": _n, "run_steps": int(_st["steps_per_period"]), "min_rows": _rows,
                             "run_rows": float(_st["gap_layers"]), "reason": "simulation_preset"})
    if rs.expect_token is not None and str(rs.expect_token) != str(out["token"]):
        raise HTTPException(status_code=409, detail=(
            "the run settings changed since the panel showed them (the machine now resolves to other settings, e.g. the sectors); "
            "the panel refreshes them, check them and press Run again"))
    if rs.expect_sig is not None and int(rs.expect_sig) != int(out["sig"]):
        raise HTTPException(status_code=409, detail=(
            "the run settings changed since the panel showed them (the steps per period or the gap rows differ now); "
            "the panel refreshes them, check them and press Run again"))
    return out


def _apply_run_settings(req, resolved):
    """The request with the settings the run takes from the resolved record (steps and gap rows are never read from another tab)."""
    st = resolved["settings"]
    fields = type(req).model_fields
    upd = {"steps_per_period": int(st["steps_per_period"]), "gap_layers": float(st["gap_layers"]),
           "mesh_size_mm": float(st["mesh_size_mm"]), "min_size_mm": float(st["min_size_mm"]),
           "n_sectors": int(st["n_sectors"]), "rotor_eddy": bool(st["rotor_eddy"]), "demag": bool(st["demag"]),
           "hi_fidelity": bool(st["hi_fidelity"]), "element_order": int(st["element_order"])}
    return req.model_copy(update={k: v for k, v in upd.items() if k in fields})


def _run_settings_stamp(rs, resolved):
    """The record a run stores about its settings: the label (about steps and gap rows only), what differs, the resolved settings
    shown read-only and the steps-and-gap digest."""
    return {"name": resolved["label"], "label": resolved["preset_label"] if not resolved["custom"] else "custom",
            "version": resolved["version"], "custom": resolved["custom"], "differs": resolved["differs"],
            "run_settings": {"preset": resolved["preset"], "overrides": resolved["overrides"]},
            "settings": resolved["settings"], "sources": resolved["sources"], "clamps": resolved["clamps"],
            "sig": resolved["sig"], "sig_scope": resolved["sig_scope"], "coil_rel": resolved["coil_rel"],
            "coil_rel_stored": resolved["coil_rel_stored"], "coil_rel_override": resolved["coil_rel_override"],
            "magnet": resolved.get("magnet")}


def _run_cache_pins(rpm, conn, magnet_temp_c=None) -> Dict[str, Any]:
    """The eval-cache pins of an Auto (screen) run: speed and connection as always, and the typed magnet temperature ONLY when one was
    typed (an empty field keeps today's key, so its cached points stay valid; a typed run neither reads nor writes the card-temperature
    entries)."""
    pins: Dict[str, Any] = {"rpm": float(rpm) if rpm is not None else None, "connection": str(conn) if conn else None}
    if magnet_temp_c is not None:
        pins["magnet_temp_c"] = round(float(magnet_temp_c), 2)
    return pins


def _effective_magnet_temp(body_value, resolved) -> Optional[float]:
    """The magnet temperature a run takes: the body's ``magnet_temp_c`` or the one in its run settings (the panel sends both, equal).
    None = the card as written.  Two different numbers are refused (422) rather than one picked silently."""
    rs_val = ((resolved or {}).get("magnet") or {}).get("requested")
    if body_value is not None and rs_val is not None and abs(float(body_value) - float(rs_val)) > 1e-9:
        raise HTTPException(status_code=422, detail="magnet_temp_c %g differs from the run settings' %g" % (float(body_value), float(rs_val)))
    v = body_value if body_value is not None else rs_val
    if v is not None and body_value is not None:          # a number typed in the body only: the same grade limit the run settings check
        from motor_ai_sim.routes.simulation import typed_magnet_temp_refusal
        _why = typed_magnet_temp_refusal(v)
        if _why:
            raise HTTPException(status_code=422, detail=_why)
    return None if v is None else float(v)


def _magnet_record(requested) -> Dict[str, Any]:
    """What a stored run says about its magnet temperature: requested (None = blank), used, source ("typed" / "card") and the card.
    A record without this block (every run before the field existed) is read as the card as written, source "card"."""
    from motor_ai_sim.run_settings import magnet_block
    return magnet_block(requested)


@router.post("/run-settings/resolve")
def run_settings_resolve(rs: RunSettingsIn, mode: str = "sweep"):
    """The run settings for the loaded machine: the steps per period and gap rows the run receives (what the panel displays), and
    the other keys read-only with their source."""
    return _resolve_run_settings(rs.model_copy(update={"expect_sig": None, "expect_token": None}), mode)


def _settings_class(*, steps, gap_layers, mesh_size_mm, min_size_mm, n_sectors, rotor_eddy, demag,
                    preset_rec=None, geometry=None) -> Dict[str, Any]:
    """Which preset the settings of a run equal ("optimization" / "simulation"), or "custom" with what differs from the
    Optimization preset (the default one).  Every preset-controlled setting is compared (``mesh_presets.yaml``: steps, gap
    rows, mesh sizes, sectors, rotor eddy, demag; the Simulation preset reads "96 steps or more")."""
    from motor_ai_sim import mesh_presets as _MP
    g = dict(geometry if geometry is not None else (get_config().get("geometry") or {}))
    sect = max(1, int(n_sectors)) if int(n_sectors) > 0 else 1
    cur = {"steps_per_period": float(steps), "gap_layers": float(gap_layers), "mesh_size_mm": float(mesh_size_mm),
           "min_size_mm": float(min_size_mm), "n_sectors": sect, "rotor_eddy": bool(rotor_eddy), "demag": bool(demag)}
    out: Dict[str, Any] = {"name": "custom", "custom": True, "differs": {}}
    for name in ("optimization", "simulation"):
        try:
            v = _MP.resolve(name, g)["values"]
        except _MP.PresetError:
            continue
        want = {"steps_per_period": v["n_steps_per_period"], "gap_layers": v["gap_layers"],
                "mesh_size_mm": v["mesh_size_mm"], "min_size_mm": v["min_size_mm"], "n_sectors": v["n_sectors"],
                "rotor_eddy": v["rotor_eddy"], "demag": v["demag"]}
        diff = {}
        for k, w in want.items():
            c = cur[k]
            if k == "steps_per_period" and name == "simulation":
                same = c >= float(w) - 1e-9
            elif isinstance(w, bool):
                same = bool(c) == bool(w)
            else:
                same = _MP._same(c, w)
            if not same:
                diff[k] = {"preset": w, "current": c}
        if not diff:
            return {"name": name, "label": _MP.resolve(name, g)["label"], "version": _MP.version(), "custom": False,
                    "differs": {}}
        if name == "optimization":
            out["differs"] = diff
    return out


def _sweep_settings_record(preset_rec, steps, gap_layers, cls=None):
    """What a Sweep stores about its own settings: the label (a preset, or custom with what differs), the steps and gap rows it
    ASKED for (``requested``) and ``effective`` with a source per field (``requested`` until points are solved,
    ``_stamp_solved`` then replaces it by what the solver reports)."""
    rec = dict(preset_rec or {})
    if cls:
        rec.update({k: v for k, v in cls.items() if k in ("name", "label", "version", "custom", "differs")})
        if cls.get("custom"):
            rec["name"] = "custom"
    rec["requested"] = {"steps_per_period": int(steps), "gap_layers": float(gap_layers)}
    rec["effective"] = dict(rec["requested"])
    rec["effective_source"] = {"steps_per_period": "requested", "gap_layers": "requested"}
    if rec.get("coil_rel") is not None:          # a run-settings stamp also names the wire cell the run asked for
        rec["requested"]["coil_rel"] = round(float(rec["coil_rel"]), 4)
        rec["effective"]["coil_rel"] = rec["requested"]["coil_rel"]
        rec["effective_source"]["coil_rel"] = "requested"
    return rec


def _stamp_solved(rec, points):
    """The sweep's settings record with ``effective`` taken from the SOLVED points, per field and marked ``solved`` /
    ``requested`` / ``mixed``: ``solved`` only when EVERY point reports the field and they agree; ``requested`` when none
    reports it (the solve returned nothing); ``mixed`` (value None) when the points disagree or only some report.  A solved
    value that differs from the request, or a mixed one, makes the record ``custom`` (name ``custom``, no digest): it is
    never called by a preset's name and is never ranked against other sweeps."""
    if not rec:
        return rec
    rec = dict(rec)
    req_eff = dict(rec.get("requested") or {})
    pts = [p for p in points if isinstance(p, dict) and p.get("fem") is not False and p.get("feasible", True)]
    eff, src = dict(req_eff), {}
    spec = (("steps_per_period", "n_steps_per_period_solved", int), ("gap_layers", "gap_layers_per_side",
                                                                     lambda x: round(float(x), 4)))
    if "coil_rel" in req_eff:                    # the cell the MESHER used, reported by each point
        spec = spec + (("coil_rel", "coil_rel_solved", lambda x: round(float(x), 4)),)
    mixed = differs = False
    n_rep = 0
    for field, key, conv in spec:
        vals = [conv(p[key]) for p in pts if p.get(key) is not None]
        n_rep = max(n_rep, len(vals))
        if not vals:
            src[field] = "requested"
        elif len(vals) == len(pts) and len(set(vals)) == 1:
            src[field] = "solved"
            eff[field] = vals[0]
            want = req_eff.get(field)
            if want is not None and abs(float(vals[0]) - float(want)) > 1e-9:
                differs = True
        else:
            src[field] = "mixed"
            eff[field] = None
            mixed = True
    rec["effective"], rec["effective_source"], rec["n_points_reporting"] = eff, src, n_rep
    if not all(src.get(f) == "solved" for f in ("steps_per_period", "gap_layers") + (("coil_rel",) if "coil_rel" in req_eff else ())):
        rec["sig"] = None           # the identity needs BOTH numbers verified by the solve; one requested value makes it unknown
    if differs:
        rec["solved_differs"] = True
    if mixed:
        rec["mixed"] = True
    if differs or mixed:
        rec["custom"], rec["name"], rec["label"] = True, "custom", "custom"
        rec["sig"] = None
    return rec


def _mesh_sizes(req, preset_rec):
    """``(mesh_size, min_size, clamped)`` for a Sweep / Descent request.  The upper caps (12 / 3 mm) are unchanged.  The lower
    floors of 1.0 / 0.1 mm are for a request WITHOUT a preset, as always; a request that names a preset takes the sizes the
    preset resolved for THIS machine (0.15 mm on the 12 mm die), so the floors there are only a sanity bound (0.02 / 0.002 mm).
    ``clamped`` lists a size the bounds changed (requested / used), empty when none did."""
    lo_ms, lo_mn = (0.02, 0.002) if preset_rec else (1.0, 0.1)
    ms_req, mn_req = float(req.mesh_size_mm), float(req.min_size_mm)
    ms, mn = max(lo_ms, min(ms_req, 12.0)), max(lo_mn, min(mn_req, 3.0))
    clamped = {}
    if ms != ms_req:
        clamped["mesh_size_mm"] = {"requested": ms_req, "used": ms}
    if mn != mn_req:
        clamped["min_size_mm"] = {"requested": mn_req, "used": mn}
    return ms, mn, clamped


def _unused_key_reason(name: str) -> Optional[str]:
    """Why a requested variable can never change a design: the geometry builder does not read it (``slot_hs``, owner 2026-09-14 and
    2026-09-30: "not used at all").  None for every other name.  Said out loud instead of a silent drop - and refused even if it is
    ever whitelisted, because a variable the builder ignores gives N identical designs."""
    from motor_ai_sim.geometry.motor_geometry import UNUSED_GEOMETRY_KEYS
    if name in UNUSED_GEOMETRY_KEYS:
        return "not read by the geometry builder (it cannot change a design)"
    return None


def prepare_scan(req: ScanRequest) -> Dict[str, Any]:
    """Turn a ScanRequest into everything a Sweep needs, with no web process
    and no side effect: the whitelisted variables, the operating points, the
    clamped eval settings, the initial scan state and the worker arguments.

    Shared by ``scan_designs`` and the headless runner.  ``dropped`` lists the
    requested variables the whitelist left out (the route ignores it, as it
    always did, and answers 400 only when none is left; the runner refuses)."""
    _rs_stamp = None
    if req.run_settings is not None:
        _resolved = _resolve_run_settings(req.run_settings, "sweep", req.magnet_temp_c)
        req = _apply_run_settings(req, _resolved)
        _rs_stamp = _run_settings_stamp(req.run_settings, _resolved)
        req = req.model_copy(update={"magnet_temp_c": _effective_magnet_temp(req.magnet_temp_c, _resolved)})
        _preset_rec = {"name": _resolved.get("record_name", _resolved["preset"]), "label": _resolved["preset_label"], "version": _resolved["version"]}
    else:
        req, _preset_rec = _with_preset(req)
        if req.magnet_temp_c is not None:
            req = req.model_copy(update={"magnet_temp_c": _effective_magnet_temp(req.magnet_temp_c, None)})
    wl = get_config().get("sweep_whitelist", None)
    allowed = set(wl or [])
    variables = [{"name": v.name, "min": float(v.min), "max": float(v.max),
                  "mode": v.mode, "step": float(v.step)} for v in req.variables
                 if _unused_key_reason(v.name) is None and ((not allowed) or v.name == "gamma_deg" or v.name in allowed)]
    dropped = [{"name": v.name, "reason": _unused_key_reason(v.name) or "not in sweep_whitelist"} for v in req.variables
               if _unused_key_reason(v.name) is not None
               or (allowed and v.name != "gamma_deg" and v.name not in allowed)]
    ops = [{"gamma_deg": float(o.gamma_deg), "current_a": float(o.current_a),
            "rpm": float(o.rpm)} for o in (req.operating_points or [])] or \
          [{"gamma_deg": 0.0, "current_a": 85.0, "rpm": 3950.0}]
    steps = max(4, min(int(req.steps_per_period), 180))
    # The explicit optimization purpose selects its topology-dependent
    # raw cogging minimum in FEM after whole-node slip snapping. A fixed
    # 48-frame floor here would mask that policy. Independent PWM/carrier
    # resolution guards remain in place.
    max_geom = max(1, min(int(req.max_geometries), 400))
    _refuse_cut_grid(variables, max_geom)
    mesh_size, min_size, _mesh_clamped = _mesh_sizes(req, _preset_rec)
    # FEM symmetry — single source: the Mesh tab (same build the Simulation uses),
    # so the sweep's ripple matches the Simulation for an identical geometry.
    # "Full"(1) MUST mean the full ring (-1), exactly like the Simulation transient
    # route (simulation.py: n_sectors ≤1 → -1).  Passing raw 1 made the solver build
    # an invalid NS=4 wedge (90°) — broken for any motor whose pole count is not a
    # multiple of 4 (e.g. 14 poles → 3.5/sector) → spurious tooth-width torque slope
    # + scattered ripple.  This was the sweep-vs-Simulation mismatch vs commercial FEM.
    n_sectors = -1 if int(req.n_sectors) <= 1 else int(req.n_sectors)
    # Air-gap mesh layers — single source: the Mesh tab.  gap_layers drives the
    # air-gap field resolution → torque ripple + magnet eddy; the Simulation uses
    # mesh.gapLayers, so the sweep must too or its numbers won't reproduce in Sim.
    gap_layers = max(1.0, min(_resolve_gap_layers(req.gap_layers)[0], 8.0))
    # End-winding k_end — single source: the Simulation tab.  Drives copper loss
    # → efficiency; the Simulation sends its value, so the sweep must too.
    end_winding = max(0.0, float(req.end_winding_factor))
    # Field-based rotor eddy — single source: the Simulation (fieldLosses toggle).
    # Slab vs field magnet-eddy differs ~3×, so the sweep must use the same model.
    rotor_eddy = bool(req.rotor_eddy)
    # Hi-fidelity torque — single source: the Mesh tab toggle.  2× slip-ring nodes +
    # finer angular mesh + ≥4 gap layers → less per-mesh mean-torque scatter (smoother
    # tooth-width trend), at ~3-5× the runtime.  Same bundle the Simulation tab uses.
    hi_fidelity = bool(req.hi_fidelity)
    # Belt (mapped concentric-ring) gap mesh — single source: the Mesh tab
    # "Structured" toggle.  Honest ripple (¼-sector == full disk), same build
    # the Simulation tab uses.
    structured_gap = bool(req.structured_gap)
    airgap_macro = bool(req.airgap_macro)
    iron_template = bool(getattr(req, 'iron_template', True))
    # Geometry-driven CDT mesh — single source: the Mesh tab toggle.  The
    # Simulation sends it explicitly; without it the sweep fell back to the
    # gmsh moving mesh under airgap_macro (template+macro raises) and its
    # assembly noise read as 58-75% ripple vs the Simulation's honest value.
    geo_mesh = bool(getattr(req, 'geo_mesh', True))
    # P2 elements.  refine_proc.run_one applies the same coercions the
    # Simulation route does (force belt, auto natural-symmetry sector, keep
    # rotor_eddy), so a sweep point matches a Simulation run at the SAME
    # geometry/operating point.  P2 is the only basis, so this is a constant
    # in all but name; kept as a field because the request carries it.
    element_order = int(getattr(req, 'element_order', 2) or 2)
    # Per-element irreversible demagnetisation — single source: the
    # Simulation tab's toggle.  It de-rates Br, i.e. it changes the machine,
    # so a sweep that ignores it ranks full-strength designs against a
    # Simulation the user is reading de-rated.  Costs a whole extra period
    # of frames per point.
    demag = bool(getattr(req, 'demag', False))
    # THE RUN SHOWS A PULSE FROM SECOND ONE.  A sweep point with the
    # panel's physics is minutes of silent subprocess work, and "0/7" for
    # ten minutes reads as a hang ("nothing is showing signs of life") — so the
    # progress carries when the scan started, how many workers solve, and
    # the measured per-point rate, and the panel can render a live
    # elapsed/ETA line while the first point is still cooking.
    import time as _t_scan
    _rate0 = {}
    try:
        # A coupled-eddy sweep pays the cold price ONCE — its first point
        # publishes the state every later point continues (user
        # 2026-09-06) — so the per-point rate this panel renders is the
        # SEEDED one.  `measured_eval_seconds` falls back to the combined
        # window until this machine has timed a seeded eval, and its
        # `source` says which window answered.
        _rate0 = measured_eval_seconds(int(steps), seeded=bool(rotor_eddy))
    except Exception:
        pass
    init_state = {"running": True, "done": 0, "total": 0, "result": None,
                        **({"mesh_preset": _preset_rec} if _preset_rec else {}),
                        "points": [], "run_id": req.run_id, "error": None, "cancel": False,
                        "cached": 0, "source_changed": None, "machine": None,
                        "ts_start": _t_scan.time(),
                        # the share this job gets beside the optimizer
                        # jobs already running (item 4)
                        "workers": int(_optimizer_share(_optimizer_active_jobs() + 1)),
                        "s_per_eval": float(_rate0.get("s_per_eval", 0.0) or 0.0),
                        # A fresh, user-started run is NOT a resume — clear
                        # whatever a previous resumed run left here, or the
                        # panel would keep showing "sweep resumed after a
                        # restart" on a run nobody restarted anything for.
                        "resumed_from_restart": None}
    args = (variables, ops, steps, _sim_coil_temp_c(req.coil_temp_c),
           float(req.ripple_max_pct), max_geom, int(req.seed), req.run_id,
           mesh_size, min_size, req.pole_copy, bool(req.torque_filter),
           n_sectors, gap_layers, end_winding, rotor_eddy, hi_fidelity,
           structured_gap, airgap_macro, iron_template, geo_mesh,
           element_order, demag, bool(req.with_baseline))
    # absent unless asked: the default worker call is unchanged
    kwargs = ({} if req.magnet_temp_c is None
              else {"magnet_temp_c": float(req.magnet_temp_c)})
    if req.cogging_screen:
        kwargs["cogging_screen"] = True
    if req.cogging_pp:               # absent unless asked: the default worker call is unchanged
        kwargs.update(cogging_pp=True, cogging_max_nm=float(req.cogging_max_nm),
                      efficiency_min_pct=float(req.efficiency_min_pct),
                      torque_min_nm=float(req.torque_min_nm))
    _sweep_rec = _sweep_settings_record(
        _rs_stamp or _preset_rec, steps, gap_layers,
        None if _rs_stamp else _settings_class(
            steps=steps, gap_layers=gap_layers, mesh_size_mm=mesh_size, min_size_mm=min_size,
            n_sectors=int(req.n_sectors), rotor_eddy=rotor_eddy, demag=demag))
    kwargs["mesh_preset"] = _sweep_rec
    init_state["mesh_preset"] = _sweep_rec
    response = {"started": True, "mesh_preset": _sweep_rec, "gap_layers": gap_layers,
                "steps_per_period": steps, "max_geometries": max_geom,
                "mesh_size_mm": mesh_size, "min_size_mm": min_size,
                **({"mesh_clamped": _mesh_clamped} if _mesh_clamped else {}),
                # a requested variable that was left out is said in the answer (it used to be dropped silently); absent when none was
                **({"dropped": dropped} if dropped else {})}
    return {"variables": variables, "dropped": dropped, "ops": ops, "args": args,
            "kwargs": kwargs, "init_state": init_state, "response": response}


@router.post("/scan")
def scan_designs(req: ScanRequest):
    """Start a background FEM scan — every point is a real transient."""
    # BEFORE the running guard and before any state is touched: a die-defining
    # variable under an active die is refused with the reason (422).
    _refuse_die_defining(req)
    _frozen_explicit = _request_fast2d(req) is True
    _frozen_fast2d = _campaign_fast2d(_request_fast2d(req))
    if req.run_id:
        _journal = _sweep_journal.load_sweep_journal(_config_dir_o())
        if _journal and _journal.sweep_id == str(req.run_id):
            _frozen_fast2d = bool((_journal.request_body or {}).get("fast2d", False))
            _frozen_explicit = bool((_journal.request_body or {}).get("fast2d_search_explicit", False))
    if _frozen_fast2d:
        raise HTTPException(status_code=422, detail=(
            "fast2d search profile requires Descent or Auto final validation; "
            "Scan has no automatic full shortlist"))
    req = req.model_copy(update={"fast2d": _frozen_fast2d})
    # Start guard (done OUTSIDE the param lock so the wait can't deadlock the
    # worker's finally, which needs _scan_lock to clear "running"):
    #  • genuinely running scan, no Stop pending → 409;
    #  • Stop already requested (cancel set) → the worker is winding down; WAIT
    #    up to ~6 s for it to finish, then start fresh — so "Stop then Run" is
    #    NOT a race that 409s (the reported bug);
    #  • dead/stale worker → clear the flag and start.
    import time as _time
    _deadline = _time.time() + 6.0
    while True:
        with _scan_lock:
            _running = _scan_state["running"]
            _live = _scan_thread_get()
            _alive = _live is not None and _live.is_alive()
            _cancelling = bool(_scan_state.get("cancel"))
            if not _running or not _alive:
                _scan_state["running"] = False          # clear stale / dead worker
                break
            if not _cancelling:
                raise HTTPException(status_code=409, detail="a scan is already running")
            # else: a Stop is in progress — fall through and wait for wind-down
        if _time.time() >= _deadline:
            with _scan_lock:
                _scan_state["running"] = False           # took too long → force clear
            break
        _time.sleep(0.15)
    # A new Run replaces the scan slot (and, when it ends, `.last_scan.json`):
    # file whatever the tab still holds first, so an earlier sweep is never lost
    # to a later one (owner 2026-10-30).
    _archive_previous_scan()
    plan = prepare_scan(req)
    if req.variables and not plan["variables"]:
        raise HTTPException(status_code=400,
                            detail="no scan variables are in the sweep whitelist")
    with _scan_lock:
        _scan_state.update(plan["init_state"])
        _scan_state["fast2d_requested"] = _frozen_fast2d
    # Stage 3: the worker runs in a fresh thread, whose context is empty — bind
    # it to THIS caller's workspace so the campaign it drives, the evals it
    # spawns and the stores it writes are all that caller's.
    _new_scan_thread = threading.Thread(target=_WSP.bind(_JOBS.as_job(
                         "optimizer.scan", priority=_JOBS.Priority.CAMPAIGN,
                         run_id=req.run_id)(_bind_fast2d(_bind_materials(_scan_worker), _request_fast2d(req),
                                                         search_requested=_frozen_explicit))),
                     args=plan["args"],
                     # The machine the sweep is requested ON: the worker may
                     # wait in the job queue and must not adopt whatever is
                     # loaded when it finally starts (machine_binding).
                     kwargs={**plan["kwargs"], "binding": _MB.MachineBinding(
                         lambda keys: _config_fingerprint(keys), what="FEM scan")},
                     daemon=True)
    _scan_thread_set(_new_scan_thread)
    _new_scan_thread.start()
    return plan["response"]


def _json_sane(obj):
    """Replace NaN/Inf floats with None recursively — FastAPI's strict JSON
    encoder 500s on them ('Out of range float values are not JSON compliant'),
    which blinded the whole Sweep progress panel when ONE eval produced a NaN."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_sane(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_sane(v) for v in obj]
    return obj


@router.get("/scan/progress")
def scan_progress():
    with _scan_lock:
        out = dict(_scan_state)
    # The machine as it is RIGHT NOW, beside whatever result is being carried.
    # The client compares it with the result's own stamp and refuses a chart
    # that belongs to another motor (2026-09-10) — a restored `.last_scan.json`
    # after a backend restart is the case that made this necessary.
    # Blank the SAME keys the carried result's stamp blanked, so a base
    # value typed in from the sweep itself does not make it "another motor".
    _res = out.get("result") if isinstance(out.get("result"), dict) else None
    _sw = tuple(((_res or {}).get("machine") or {}).get("swept") or ()) or _swept_geo_keys(_res)
    if not _sw and isinstance(out.get("machine"), dict):
        # a RUNNING sweep: blank the keys it was started with, like its stamp did
        _sw = tuple(out["machine"].get("swept") or ())
    out["machine_now"] = _machine_stamp(_sw)
    # Include resume info from journal if present
    if out.get("resumed_from_restart"):
        resume = out["resumed_from_restart"]
        if isinstance(resume, dict):
            out["resumed_from_restart"] = {
                "at": resume.get("at", ""),
                "done_before": int(resume.get("done_before", 0)),
                "total": int(resume.get("total", 0)),
            }
    return _json_sane(out)


class ScanValidateRequest(BaseModel):
    run_id: str
    geom_id: int
    op_index: int


# The solver knobs a stored Sweep must carry to be re-solved exactly as it was
# run (every one feeds the eval; a missing one cannot be defaulted honestly).
_SCAN_SOLVE_PARAMS = (
    "coil_temp_c", "mesh_size_mm", "min_size_mm", "pole_copy",
    "torque_filter", "n_sectors", "gap_layers", "end_winding",
    "rotor_eddy", "hi_fidelity", "structured_gap", "airgap_macro",
    "iron_template", "geo_mesh", "element_order", "demag",
)
# …plus the provenance a Sweep run since 0f973bb stamps.  A stored Sweep
# WITHOUT these (every one before 2026-09-24, the owner's 22 Sep sweep among
# them) is not refused any more: the Apply check IS a fresh standard solve of
# the stored point on the machine as it is now, so it is re-checked on demand
# with the machine stamp (swept keys excluded) as the identity test, and the
# answer says it was a legacy re-check.
_SCAN_VALIDATION_PARAMS = _SCAN_SOLVE_PARAMS + (
    "cfg_fp", "sampling_purpose", "validation_provenance_version",
)


def _machine_label(m: Optional[Dict[str, Any]]) -> str:
    parts = [str((m or {}).get(k)) for k in ("die", "config", "duty") if (m or {}).get(k)]
    return " / ".join(parts)


def _machine_changed_detail(then: Optional[Dict[str, Any]], swept: tuple = ()) -> str:
    """The 409 text when a Sweep point's machine is not the machine loaded now.

    Owner 2026-10-30: after a reload the Apply of a sweep point answered only
    "Machine/configuration changed" - he could not tell whether another motor
    was loaded or the same motor had been edited.  Two different situations,
    two different sentences."""
    was = _machine_label(then)
    now = _machine_label(_machine_stamp(swept))
    if was and now and was != now:
        return (f"This sweep was computed on {was}; the machine loaded now is {now}. "
                f"Load {was} to apply one of its points, or rerun the sweep on {now}.")
    name = was or now or "the loaded machine"
    return (f"{name} was edited after this sweep ran (geometry other than the swept "
            "variables, winding, materials, magnet, rotor, stator, speed or mesh), so "
            "its points no longer describe the machine as it is now. Undo the edit or rerun the sweep.")


def _running_scan_view(state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The still-RUNNING sweep as a result a point can be applied from.

    While a sweep runs ``_scan_state["result"]`` is empty and the computed
    points are streamed in ``_scan_state["points"]`` - so Apply of one of those
    answered "Sweep run changed" and the panel had to keep the button off
    (owner 2026-10-30: a reload mid-sweep left Apply dead).  Every streamed
    point carries its own ``source_cfg_fp``, so the same machine check holds."""
    if not state.get("running") or not state.get("run_id"):
        return None
    return {"run_id": str(state["run_id"]), "machine": state.get("machine"),
            "points": list(state.get("points") or []),
            "scan_params": {"validation_provenance_version": 1}, "running": True}


def _scan_validation_inputs(result: Dict[str, Any], req: ScanValidateRequest
                            ) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """Read the exact finished scan point and pinned solve settings, or refuse.

    No client-supplied geometry, current, or solver option is trusted here.

    IDENTITY.  The machine the point was solved on is the sweep's machine stamp
    — the config fingerprint with the SWEPT keys excluded — and, for a point
    stamped since 0f973bb, its own ``source_cfg_fp`` (the same exclusion).
    The FULL fingerprint (``scan_params.cfg_fp``) is deliberately NOT compared:
    applying one point of a sweep writes that point's swept values into the
    config, which changes the full fingerprint and used to refuse every other
    point of the same sweep with 409 — although nothing but the swept keys had
    moved, and those are exactly what each point overrides.

    LEGACY sweeps (no ``validation_provenance_version``) are re-checked on
    demand under the machine stamp alone; ``provenance`` says which case.
    """
    if not isinstance(result, dict) or not req.run_id or result.get("run_id") != req.run_id:
        raise HTTPException(status_code=409, detail="Sweep run changed; select a point from the current run")
    sp = result.get("scan_params")
    if not isinstance(sp, dict) or any(k not in sp for k in _SCAN_SOLVE_PARAMS):
        raise HTTPException(status_code=422, detail="Sweep lacks its pinned solver settings; run it again")
    pinned = sp.get("validation_provenance_version") == 1
    if pinned and sp.get("sampling_purpose") not in (None, "optimization"):
        raise HTTPException(status_code=422, detail="Sweep sampling provenance is unreadable; run it again")
    steps = result.get("steps_per_period")
    ops = result.get("operating_points")
    machine = result.get("machine")
    if not isinstance(steps, int) or steps < 1 or not isinstance(ops, list) or \
            not isinstance(machine, dict) or not machine.get("fingerprint"):
        raise HTTPException(status_code=422, detail="Sweep lacks the original operating point or machine stamp")
    if not 0 <= req.op_index < len(ops) or not isinstance(ops[req.op_index], dict):
        raise HTTPException(status_code=422, detail="Selected operating point is absent")
    hits = [p for p in (result.get("points") or []) if isinstance(p, dict) and
            p.get("geom_id") == req.geom_id and p.get("op_index") == req.op_index]
    if len(hits) != 1 or hits[0].get("feasible") is not True:
        raise HTTPException(status_code=422, detail="Selected feasible Sweep point is absent or ambiguous")
    point = dict(hits[0])
    ov = point.get("overrides")
    if not isinstance(ov, dict):
        raise HTTPException(status_code=422, detail="Sweep point lacks its geometry; run it again")
    if pinned and not point.get("source_cfg_fp"):
        raise HTTPException(status_code=422, detail="Sweep point lacks source geometry provenance; run it again")
    geo_ov = {k: v for k, v in ov.items() if k != "gamma_deg"}
    op = ops[req.op_index]
    try:
        current = float(op["current_a"])
        gamma = float(ov.get("gamma_deg", op["gamma_deg"]))
        rpm = float(op["rpm"])
        if not all(math.isfinite(v) for v in (current, gamma, rpm)) or rpm <= 0:
            raise ValueError("non-finite operating point")
        # A legacy point may lack its own γ / rpm stamps; when present they
        # must agree with the operating point it is filed under.
        if not math.isclose(float(point["current_a"]), current) or \
                (point.get("gamma_deg") is not None
                 and not math.isclose(float(point["gamma_deg"]), gamma)) or \
                (point.get("rpm") is not None
                 and not math.isclose(float(point["rpm"]), rpm)):
            raise ValueError("point does not match request")
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"Sweep point operating provenance is incomplete: {exc}") from exc
    swept = tuple(machine.get("swept") or _swept_geo_keys(result))
    machine_ok = machine["fingerprint"] == _machine_stamp(swept)["fingerprint"]
    if pinned:
        source_fp = _config_fingerprint(tuple(geo_ov))
        machine_ok = machine_ok and source_fp != "nofp" and \
            point["source_cfg_fp"] == source_fp
    if not machine_ok:
        raise HTTPException(status_code=409, detail=_machine_changed_detail(machine, swept))
    steps, rows = _final_resolution(steps, sp["gap_layers"], geo_ov)      # a point that is validated is a final point
    args = {"overrides": geo_ov, "current_a": current, "steps": steps,
            "coil_temp_c": sp["coil_temp_c"], "n_periods": 1.0,
            "gamma_deg": gamma, "rpm": rpm,
            "mesh_size_mm": sp["mesh_size_mm"], "min_size_mm": sp["min_size_mm"],
            "pole_copy": sp["pole_copy"], "torque_filter": sp["torque_filter"],
            "n_sectors": sp["n_sectors"], "gap_layers": rows,
            "end_winding_factor": sp["end_winding"], "rotor_eddy": sp["rotor_eddy"],
            "hi_fidelity": sp["hi_fidelity"], "structured_gap": sp["structured_gap"],
            "airgap_macro": sp["airgap_macro"], "iron_template": sp["iron_template"],
            "geo_mesh": sp["geo_mesh"], "element_order": sp["element_order"],
            "demag": sp["demag"], "owner": "scan-validation"}
    _mag_req = (sp.get("magnet") or {}).get("requested") if isinstance(sp.get("magnet"), dict) else None
    if _mag_req is not None:                  # a typed sweep is validated at its own magnet temperature
        args["magnet_temp_c"] = float(_mag_req)
    point["_provenance"] = ("pinned" if pinned else "legacy_machine_stamp")
    return point, args


def _scan_point_for_apply(result: Dict[str, Any], req: ScanValidateRequest) -> Dict[str, Any]:
    """Read one finished Sweep point exactly as the Sweep computed it, refusing
    only if the machine has changed since the Sweep ran.

    2026-09-25 (owner): Apply must not re-solve a picked Sweep point at
    standard/cogging_quality resolution before writing it into the machine —
    a pick applies its OWN (screening-resolution) numbers immediately; the
    standard-resolution answer comes from the owner's next Electromagnetic
    run of the applied machine.  This keeps only the machine-mismatch
    protection ``_scan_validation_inputs`` also enforces (the config
    fingerprint with the swept keys excluded, plus the point's own source
    fingerprint for sweeps stamped since 0f973bb) — it does not require the
    sweep's pinned solver knobs (those exist only to reproduce an eval, which
    nothing here does) and it never calls ``_subprocess_eval``.
    """
    if not isinstance(result, dict) or not req.run_id or result.get("run_id") != req.run_id:
        raise HTTPException(status_code=409, detail="Sweep run changed; select a point from the current run")
    machine = result.get("machine")
    if not isinstance(machine, dict) or not machine.get("fingerprint"):
        raise HTTPException(status_code=422, detail="Sweep lacks its machine stamp; run it again")
    hits = [p for p in (result.get("points") or []) if isinstance(p, dict) and
            p.get("geom_id") == req.geom_id and p.get("op_index") == req.op_index]
    if len(hits) != 1 or hits[0].get("feasible") is not True:
        raise HTTPException(status_code=422, detail="Selected feasible Sweep point is absent or ambiguous")
    point = dict(hits[0])
    ov = point.get("overrides")
    if not isinstance(ov, dict):
        raise HTTPException(status_code=422, detail="Sweep point lacks its geometry; run it again")
    geo_ov = {k: v for k, v in ov.items() if k != "gamma_deg"}
    sp = result.get("scan_params") if isinstance(result.get("scan_params"), dict) else {}
    pinned = sp.get("validation_provenance_version") == 1
    swept = tuple(machine.get("swept") or _swept_geo_keys(result))
    machine_ok = machine["fingerprint"] == _machine_stamp(swept)["fingerprint"]
    if pinned:
        if not point.get("source_cfg_fp"):
            raise HTTPException(status_code=422, detail="Sweep point lacks source geometry provenance; run it again")
        source_fp = _config_fingerprint(tuple(geo_ov))
        machine_ok = machine_ok and source_fp != "nofp" and point["source_cfg_fp"] == source_fp
    if not machine_ok:
        raise HTTPException(status_code=409, detail=_machine_changed_detail(machine, swept))
    point["_provenance"] = "pinned" if pinned else "legacy_machine_stamp"
    # γ, when swept, rides as its own top-level `gamma_deg` (stamped by the
    # scan worker) — strip it back out of `overrides` so Apply never sends it
    # to the GEOMETRY endpoint as if it were a shape variable (mirrors
    # `_scan_validation_inputs`'s `geo_ov`, which is what the old re-solve
    # path applied).
    point["overrides"] = geo_ov
    return point


@router.post("/scan/apply_point")
def scan_apply_point(req: ScanValidateRequest):
    """Return one picked Sweep point's own (screening-resolution) result for
    DIRECT Apply — no re-solve.  Identity is still enforced: the point is
    refused if the machine it was solved on (fingerprint with the swept keys
    excluded) does not match the machine as it is now.  The standard-
    resolution answer comes from the owner's next Electromagnetic run of the
    applied machine (see ``/descent/validate_point`` for the unrelated
    Descent/Auto on-demand re-check, unchanged by this)."""
    with _scan_lock:
        result = _scan_state.get("result")
        live = _running_scan_view(_scan_state)
        if live is not None and live["run_id"] == req.run_id:
            result = live          # a point of the sweep still running
        point = _scan_point_for_apply(result, req)
    return _json_sane({"point": point, "run_id": req.run_id,
                        "provenance": point.get("_provenance")})


@router.post("/scan/validate_point")
def scan_validate_point(req: ScanValidateRequest):
    """Re-solve one picked screening point at final angular resolution."""
    with _scan_lock:
        if _scan_state.get("running"):
            raise HTTPException(status_code=409, detail="Wait for the Sweep to finish before applying")
        if _scan_state.get("validation_running"):
            raise HTTPException(status_code=409, detail="A Sweep point is already being validated")
        result = _scan_state.get("result")
        point, args = _scan_validation_inputs(result, req)
        validation_key = (req.run_id, req.geom_id, req.op_index)
        _scan_state["validation_running"] = validation_key
    try:
        # The purpose is named HERE, not carried inside `args`, so the one
        # place that decides a Sweep point's final quality is readable (and
        # checked by tests/test_sampling_purpose_flow.py).
        # at the wire cell the sweep used (its stored stamp), not the machine's block as it is now
        out = _with_run_coil(_subprocess_eval, (result or {}).get("mesh_preset"))(sampling_purpose="cogging_quality", **args)
        good, reason = _standard_quality(out)
        if not good:
            raise HTTPException(status_code=422, detail=f"Standard 6× validation failed: {reason}")
        with _scan_lock:
            # A different run may have started during the (minutes-long) FEM solve.
            if _scan_state.get("running") or _scan_state.get("result") is not result:
                raise HTTPException(status_code=409, detail="Sweep changed during standard validation")
            _scan_validation_inputs(result, req)  # re-check live config after solve
        r = out["res"]
        if args["rotor_eddy"] and r.get("eddy_settled") is not True:
            raise HTTPException(status_code=422, detail="Standard coupled-eddy result is not settled")
        for key in ("T_em_Nm", "T_ripple_pct", "efficiency", "mass_total_kg",
                    "torque_per_mass_Nm_kg", "P_loss_total_W", "P_mech_W",
                    "power_per_mass_W_kg", "V_peak", "V_line_peak_V",
                    "KV_rpm_per_V_line", "P_cu_W", "P_fe_W"):
            if not isinstance(r.get(key), (int, float)) or not math.isfinite(float(r[key])):
                raise HTTPException(status_code=422, detail=f"Standard result lacks finite {key}")
        return _json_sane({"point": {**r, "overrides": args["overrides"],
                                     "current_a": point["current_a"],
                                     "gamma_deg": args["gamma_deg"], "rpm": args["rpm"],
                                     "geom_id": req.geom_id, "op_index": req.op_index,
                                     "feasible": True, "fem": True,
                                     "final_validation_status": "certified",
                                     "apply_eligible": True},
                           "run_id": req.run_id, "sampling_purpose": "cogging_quality",
                           # "pinned" = the point carried its own source
                           # fingerprint; "legacy_machine_stamp" = a Sweep from
                           # before 2026-09-24, re-checked on demand under the
                           # sweep's machine stamp.
                           "provenance": point.get("_provenance")})
    finally:
        with _scan_lock:
            if _scan_state.get("validation_running") == validation_key:
                _scan_state["validation_running"] = None


@router.post("/scan/cancel")
def scan_cancel(run_id: str = ""):
    # Set the cancel flag (the worker's 1 s poll loop sees it and stops within
    # ~1 s).  Belt-and-suspenders: if the worker thread is already dead but the
    # flag is stale, clear "running" here too so the next Run isn't blocked.
    with _scan_lock:
        _scan_state["cancel"] = True
        _live = _scan_thread_get()
        if _live is None or not _live.is_alive():
            _scan_state["running"] = False
    # …and the evals already running: Stop means stop, not "let the ten
    # workers finish an hour of work nobody will read while the next sweep
    # shares the cores with them".  Only this sweep's own processes.
    killed = _kill_live_evals("scan")
    return {"cancelled": True, "killed_workers": killed,
            "run_id": _cancel_campaign("scan", run_id, _scan_state)}


class SeedCacheRequest(BaseModel):
    # Only used for OLD results that predate scan_params storage; new results carry
    # their own params (which take precedence) so the keys match exactly.
    coil_temp_c: Optional[float] = None   # None = the Simulation tab's (`_sim_coil_temp_c`)
    mesh_size_mm: float = 4.0
    min_size_mm: float = 0.3
    pole_copy: Optional[bool] = None
    torque_filter: bool = False


@router.post("/scan/seed_cache")
def seed_cache(req: SeedCacheRequest):
    """Seed the eval cache from the LAST completed sweep so a re-run (e.g. after
    widening a variable's range) reuses those points instead of recomputing them.
    Each key is rebuilt exactly as the scan worker would — the scan's own solver
    params (stored on the result; request used only as a fallback for old results)
    plus the CURRENT config fingerprint."""
    with _scan_lock:
        result = _scan_state.get("result")
    if not result or not isinstance(result.get("points"), list) or not result["points"]:
        return {"seeded": 0, "error": "no completed sweep to seed from"}
    steps = int(result.get("steps_per_period", 60))
    sp = result.get("scan_params") or {}
    # Seeding rebuilds the key the ORIGINAL scan stored under, so it needs the
    # scan's COMPLETE solver settings.  It used to reconstruct the key from just
    # five of them plus defaults for the rest — a sweep run with rotor_eddy /
    # demag / n_sectors set was re-filed under the default-physics key, and the
    # next default-settings sweep served its numbers as if computed without
    # those settings.  Results that predate the full record cannot be re-keyed
    # honestly, so they are simply not seeded (they cost one re-solve; a
    # poisoned cache costs a wrong answer).
    _FULL = ("n_sectors", "gap_layers", "end_winding", "rotor_eddy", "hi_fidelity",
             "structured_gap", "airgap_macro", "iron_template", "geo_mesh",
             "element_order", "demag", "cfg_fp", "sampling_purpose")
    if not all(k in sp for k in _FULL):
        return {"seeded": 0, "cache_size": len(_EVAL_CACHE),
                "error": "the stored sweep predates the full scan_params record "
                         "— its exact solver settings are unknown, so seeding "
                         "it would file the points under the wrong key. Re-run "
                         "the sweep once; new results seed fine."}
    if sp.get("physics") != _physics_stamp.identity():
        return {"seeded": 0, "cache_size": len(_EVAL_CACHE),
                "error": "the stored sweep was solved by another version of the solver or with other material cards; "
                         "its points are not the answer of the present one. Re-run the sweep."}
    if isinstance(sp.get("magnet"), dict) and sp["magnet"].get("requested") is not None:
        return {"seeded": 0, "cache_size": len(_EVAL_CACHE),
                "error": "the stored sweep was solved at a typed magnet temperature (%g C); its cache keys carry it and are not "
                         "rebuilt here, so seeding would file the points under the card-temperature key. Re-run the sweep." % float(sp["magnet"]["requested"])}
    coil = float(sp.get("coil_temp_c", _sim_coil_temp_c(req.coil_temp_c)))
    mesh = float(sp.get("mesh_size_mm", req.mesh_size_mm))
    mn = float(sp.get("min_size_mm", req.min_size_mm))
    pc = sp.get("pole_copy", req.pole_copy)
    tf = bool(sp.get("torque_filter", req.torque_filter))
    if sp["sampling_purpose"] != "optimization":
        return {"seeded": 0, "cache_size": len(_EVAL_CACHE),
                "error": "the stored sweep has a different sampling purpose"}
    # The fingerprint RECORDED AT SCAN TIME — never the current one: seeding
    # after a config edit must not stamp old-config results as current (they
    # will simply miss, which is the honest outcome).
    fp = str(sp["cfg_fp"])
    seeded = 0
    for p in result["points"]:
        if not p.get("feasible") or p.get("current_a") is None or p.get("gamma_deg") is None:
            continue
        # a point of the earlier shaft convention never enters the v8 cache: it
        # would be served as a current eval (owner Q4: no conversion on read)
        if p.get("shaft_convention") != _SHAFT_CONVENTION:
            continue
        geo_ov = {k: v for k, v in (p.get("overrides") or {}).items() if k != "gamma_deg"}
        res = {k: p[k] for k in _RES_KEYS + _SHAFT_RES_KEYS if k in p}
        key = _eval_cache_key(geo_ov, float(p["current_a"]), steps, coil, 1.0,
                              float(p["gamma_deg"]), mesh, mn,
                              int(sp["n_sectors"]), pc, tf, fp,
                              gap_layers=_resolve_gap_layers(sp["gap_layers"])[0],
                              end_winding_factor=float(sp["end_winding"]),
                              rotor_eddy=bool(sp["rotor_eddy"]),
                              hi_fidelity=bool(sp["hi_fidelity"]),
                              structured_gap=bool(sp["structured_gap"]),
                              airgap_macro=bool(sp["airgap_macro"]),
                              iron_template=bool(sp["iron_template"]),
                              geo_mesh=bool(sp["geo_mesh"]),
                              element_order=int(sp["element_order"]),
                              demag=bool(sp["demag"]),
                              sampling_purpose="optimization")
        before = len(_EVAL_CACHE)
        _store_eval(key, {"ok": True, "res": res})
        seeded += int(len(_EVAL_CACHE) > before)
    return {"seeded": seeded, "cache_size": len(_EVAL_CACHE), "steps": steps,
            "params": {"coil": coil, "mesh": mesh, "min": mn, "pole_copy": pc, "torque_filter": tf}}


@router.post("/scan/clear_cache")
def clear_cache():
    """Wipe the persistent FEM eval cache (memory + .scan_cache.jsonl) so the NEXT
    sweep recomputes EVERY point from scratch.  The cache normally makes re-running
    the same grid instant (deterministic inputs → same outputs; a change of the solver or
    of a material card is part of the key); this is the explicit "give me fresh numbers"
    button.  Wired to the sweep panel's "Clear result" button, so Clear → Run always recomputes."""
    with _eval_cache_lock:
        n = len(_EVAL_CACHE)
        _EVAL_CACHE.clear()
        removed = False
        try:
            p = _eval_cache_path()
            if os.path.exists(p):
                os.remove(p); removed = True
        except Exception as _e:   # noqa: BLE001
            log.warning("could not delete eval cache file: %s", _e)
    log.info("eval cache cleared: %d entries dropped (file removed=%s)", n, removed)
    return {"cleared": n, "file_removed": removed, "cache_size": len(_EVAL_CACHE)}


# ─────────────────────────────────────────────────────────────────────────────
# DOE SCREENING — Latin-Hypercube sample the design box at a FIXED current,
# FEM-evaluate each, and compute UNBIASED global variable importance (which knobs
# move ripple / torque / efficiency).  Wraps motor_ai_sim.optimization.doe (was
# CLI-only) in a background job so the UI can launch it + show the importance.
# ─────────────────────────────────────────────────────────────────────────────
_doe_lock = _WSP.ws_lock("optimization.doe_lock")
_doe_state = _WSP.ws_map("optimization.doe_state", _CAMPAIGN_SLOT_MAX,
                         seed=lambda: {"running": False, "done": 0, "total": 0,
                                       "importance": None, "error": None,
                                       "n_ok": 0})


class DoeRequest(BaseModel):
    n: int = 60                  # LHS sample count
    current_a: float = 150.0     # fixed current (torque varies → modelable)
    band: float = 0.3            # ± fraction of baseline per variable
    steps_per_period: int = 18
    fast2d: Optional[bool] = None
    n_sectors: int = -1          # -1 = full disk (accurate ripple)
    pole_copy: Optional[bool] = None      # mesh mode (Mesh tab "Periodic")
    torque_filter: bool = False           # band-limit ripple — honest default: RAW


@router.post("/doe/start")
def doe_start(req: DoeRequest):
    _refuse_unfinalized_search(req, "DOE")
    with _doe_lock:
        if _doe_state["running"]:
            raise HTTPException(status_code=409, detail="a DOE is already running")
        _doe_state.update({"running": True, "done": 0, "total": int(req.n),
                           "importance": None, "error": None, "n_ok": 0,
                           "fast2d_requested": _campaign_fast2d(_request_fast2d(req))})

    def _worker():
        import re as _re
        try:
            from motor_ai_sim.optimization import doe as _doe, surrogate as _S

            def _log(msg):   # parse "  DOE 5/60  (ok 4)" → live progress
                m = _re.search(r"DOE (\d+)/(\d+)\s+\(ok (\d+)\)", str(msg))
                if m:
                    with _doe_lock:
                        _doe_state["done"] = int(m.group(1))
                        _doe_state["total"] = int(m.group(2))
                        _doe_state["n_ok"] = int(m.group(3))

            recs = _doe.run_doe(n=int(req.n), current_a=float(req.current_a),
                                band=float(req.band), n_sectors=int(req.n_sectors),
                                steps=int(req.steps_per_period),
                                pole_copy=req.pole_copy, torque_filter=bool(req.torque_filter),
                                log=_log)
            vi = _S.variable_importance(recs, min_samples=15, filter_op=False)
            with _doe_lock:
                _doe_state["importance"] = vi
                _doe_state["n_ok"] = len(recs)
                _doe_state["running"] = False
        except Exception as e:  # noqa: BLE001
            with _doe_lock:
                _doe_state["error"] = str(e)
                _doe_state["running"] = False

    threading.Thread(target=_WSP.bind(_JOBS.as_job(          # Stage 3 + Stage 4
        "optimizer.doe", priority=_JOBS.Priority.CAMPAIGN)(_bind_fast2d(_bind_run_settings(_worker, judged=False), _request_fast2d(req)))),
        daemon=True).start()
    return {"started": True, "n": int(req.n)}


@router.get("/doe/progress")
def doe_progress():
    with _doe_lock:
        return dict(_doe_state)


# ─────────────────────────────────────────────────────────────────────────────
# GRADIENT / COORDINATE DESCENT — fixed current+rpm, vary the whitelisted
# geometry knobs.  At each iteration every variable is perturbed ±step (central
# finite difference, evaluated in parallel) to estimate ∂cost/∂var; we then step
# downhill along the normalised gradient with a backtracking line search.
#
#   F    = (efficiency/eff0)^w_eff · (torque_per_mass/td0)^w_td   (both maximised)
#   cost = −F + λ·max(0, V_peak − V_limit)                        (voltage penalty)
#
# Ripple is NOT in the objective — the optimizer purely maximises efficiency ×
# torque-density (2 criteria); ripple is filtered post-hoc on the results chart
# (the on-chart "ripple ≤ X%" slider).  The only feasibility penalty left is the
# inverter voltage budget — a design the DC bus physically can't drive at the
# operating point is repelled.  Every evaluation is a real sliding-band FEM
# transient in an isolated subprocess.
# ─────────────────────────────────────────────────────────────────────────────
_descent_state = _WSP.ws_map(
    "optimization.descent_state", _CAMPAIGN_SLOT_MAX,
    seed=lambda: {
        "running": False, "iter": 0, "max_iters": 0, "n_evals": 0,
        "best": None, "current": None, "history": [], "baseline": None,
        "final_validation_status": "preliminary", "apply_eligible": False,
        "baseline_line": None,
        "phase": "", "run_id": "", "error": None, "cancel": False,
    },
    warm=lambda _s: _warm_descent_state())
_descent_lock = _WSP.ws_lock("optimization.descent_lock")

# ── Persist the last optimization (descent / CMA-ES) to disk ─────────────────
# So the objective-space plot + best design SURVIVE a page reload or a back-end
# restart (the run otherwise lived only in memory).  One entry (the latest),
# written next to the config and reloaded into _descent_state at import — mirrors
# the transient persistence in routes/simulation.py.
import json as _json_o
import os as _os_o


def _descent_store_path() -> str:
    try:
        from motor_ai_sim.workspace import root as _ws_root
        _base = str(_ws_root())
    except Exception:
        _base = _os_o.path.join(_os_o.path.dirname(__file__), "..", "..", "..", "config")
    return _os_o.path.abspath(_os_o.path.join(_base, ".last_descent.json"))


import threading as _threading_o
_dataset_lock = _threading_o.Lock()


def _dataset_path() -> str:
    """JSONL of every FEM eval (geometry overrides + metrics) — the training data
    for the surrogate / variable-importance model.  Accumulates across ALL runs so
    future optimizations can be warm-started / Bayesian-guided from it."""
    return _descent_store_path().replace(".last_descent.json", ".opt_dataset.jsonl")


def _log_eval(overrides, current_a, gamma_deg, result, *, solve=None,
              sampling_purpose=None, elapsed_s=None, error_class=None,
              pre_solve=False, cfg_fp=None) -> None:
    """Append one evaluation to the optimization dataset.  Thread-safe,
    append-only (one atomic line), best-effort (never breaks an eval).  Called
    for every _subprocess_eval.

    Schema 2 (eval_log): EVERY outcome is a row -- ``status`` ok | infeasible |
    failed -- with the campaign id, stage, timestamp, objective, constraint
    verdicts, build fingerprint and (for failures) a short sanitised error.  A
    cancelled eval is a Stop, not a design, and is not logged.  The legacy
    metric keys of an ok row are unchanged; a failed row has none of them, so
    every consumer that needs metrics (surrogate, warm start) skips it."""
    try:
        if isinstance(result, dict) and result.get("cancelled"):
            return
        status, eclass = _eval_log.classify_result(result, error_class)
        r = (result.get("res") if status == _eval_log.STATUS_OK else None) or {}
        camp = _eval_log.current()
        meta = _eval_log.build_meta(
            status=status, camp=(camp.snapshot() if camp else None),
            sampling_purpose=sampling_purpose, elapsed_s=elapsed_s,
            error=(result or {}).get("error"),
            error_class=eclass,
            res=r, solve=solve, pre_solve=pre_solve)
        rec = {
            "overrides": overrides, "current_a": current_a, "gamma_deg": gamma_deg,
        }
        if status == _eval_log.STATUS_OK:
            rec.update({
                "ripple": r.get("T_ripple_pct"), "torque": r.get("T_em_Nm"),
                "eff": r.get("efficiency"), "td": r.get("torque_per_mass_Nm_kg"),
                "mass": r.get("mass_total_kg"), "v_peak": r.get("V_peak"),
                "p_loss": r.get("P_loss_total_W"),
                # Waveform quality (CIANO FOC spec) — lets the surrogate screen THD.
                "thd_ll": r.get("THD_LL_pct"), "kt": r.get("Kt_Nm_per_Arms"),
                # the shaft-power convention of eff / td (1 = core loss on the shaft);
                # a row without it is the earlier convention and never warm-starts a v8 run
                **({"shaft_conv": 1} if r.get("shaft_convention") == _SHAFT_CONVENTION else {}),
            })
        # WHICH MACHINE produced this row.  ``overrides`` is a DELTA on the
        # active baseline geometry, so without the baseline's fingerprint a
        # row from a 40 mm motor is indistinguishable from a 30 mm one — and
        # warm-starting a search from another machine's optimum is exactly
        # the stale-machine failure this repo refuses everywhere else.  Same
        # fingerprint the FEM eval cache is keyed by (geometry + winding +
        # materials + magnet + speed; operating point deliberately excluded,
        # it travels next to it as current_a / gamma_deg).
        # ``cfg_fp``: the machine the RUN was started on, when the caller knows
        # it (machine_binding) - a point that failed because the machine changed
        # mid-run belongs to the machine it was meant for, not to the one loaded
        # when it failed.
        rec["cfg_fp"] = cfg_fp or _config_fingerprint()
        rec.update(meta)
        _eval_log.append_line(_dataset_path(), _eval_log.clean(rec),
                              lock=_dataset_lock)
    except Exception:
        pass


def _log_prefence_reject(overrides, current_a, gamma_deg, why) -> None:
    """A candidate the in-process geometry screen refused BEFORE any FEM was
    started is still a negative result: log it as ``infeasible``."""
    _log_eval(overrides, current_a, gamma_deg,
              {"ok": False, "error": "geometry violation: %s" % (why,)},
              pre_solve=True)


def _descent_json_default(o):
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "item"):
        return o.item()
    return float(o)


def _public_campaign_state(state: Dict[str, Any]) -> Dict[str, Any]:
    """Keep reduced search estimates in the worker, never in saved/UI figures."""
    snap = dict(state)
    if snap.get("fast2d_requested") is not True:
        return snap
    snap["points"] = [p for p in (snap.get("points") or [])
                      if p.get("sampling_quality") == "standard"
                      and (p.get("fast2d_profile") or {}).get("search_applied") is not True]
    snap["history"] = []
    snap["grad"] = {}
    snap["current"] = None
    snap.pop("screening_best", None)
    snap.pop("trajectory", None)
    snap.pop("sensitivity", None)
    if isinstance(snap.get("auto"), dict):
        auto = dict(snap["auto"])
        auto.pop("trajectory", None)
        auto.pop("sensitivity", None)
        snap["auto"] = auto
    if isinstance(snap.get("result"), dict):
        result = dict(snap["result"])
        result["history"] = []
        result.pop("screening_best", None)
        result.pop("trajectory", None)
        result.pop("sensitivity", None)
        result["current"] = None
        if "points" in result:
            result["points"] = [p for p in (result.get("points") or [])
                                if p.get("sampling_quality") == "standard"
                                and (p.get("fast2d_profile") or {}).get("search_applied") is not True]
        if (result.get("final_validation") or {}).get("status") != "certified":
            result["best"] = None
            result["baseline"] = None
            result["baseline_line"] = None
        snap["result"] = result
    if (snap.get("final_validation") or {}).get("status") != "certified":
        snap["best"] = None
        snap["baseline"] = None
        snap["baseline_line"] = None
    return snap


def _save_descent_state() -> None:
    """Best-effort atomic snapshot of the last optimization to disk."""
    try:
        snap = _public_campaign_state({k: v for k, v in _descent_state.items() if k != "cancel"})
        p = _descent_store_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            _json_o.dump(snap, fh, default=_descent_json_default)
        _os_o.replace(tmp, p)
    except Exception as _e:   # noqa: BLE001
        log.warning("could not persist descent state: %s", _e)


def _archive_descent_run(state: Dict[str, Any]) -> Optional[str]:
    """Keep a FINISHED run's whole state — its cloud above all — under its own
    name, because the live store holds exactly one run.

    A nine-hour free search produced 383 evaluated designs; starting the next
    run overwrote every one of them, and the eval cache cannot bring them back
    (it stores metrics under a hash, not the geometry that made them).  The
    finished cloud IS the deliverable of a stage-1 search — the whole two-stage
    method is "look at the cloud, then descend from its best points" — so it
    outlives the run that produced it.

    Best-effort: an archive that fails must never take a completed run with it.
    """
    try:
        import re as _re_a
        import time as _time_o
        name = str(((state.get("auto") or {}).get("point_name")) or "run")
        name = _re_a.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:60] or "run"
        stamp = _time_o.strftime("%Y%m%d_%H%M%S", _time_o.gmtime())
        d = _os_o.path.join(_os_o.path.dirname(_descent_store_path()),
                            ".descent_runs")
        _os_o.makedirs(d, exist_ok=True)
        p = _os_o.path.join(d, "%s__%s.json" % (name, stamp))
        snap = _public_campaign_state({k: v for k, v in state.items() if k != "cancel"})
        with open(p, "w", encoding="utf-8") as fh:
            _json_o.dump(snap, fh, default=_descent_json_default)
        log.info("archived finished run to %s (%d points)",
                 p, len(state.get("points") or []))
        return p
    except Exception as _e:   # noqa: BLE001
        log.warning("could not archive the finished run: %s", _e)
        return None


def _ov_sig(ov: Dict[str, Any]) -> tuple:
    """Identity of a geometry: its override map, γ excluded (γ is the operating
    point, and it travels next to the design, not inside it)."""
    out = []
    for k, v in (ov or {}).items():
        if k == "gamma_deg":
            continue
        f = _pareto._f(v)
        if f is None:
            continue
        out.append((str(k), round(f, 9)))
    return tuple(sorted(out))


def _backfill_point_metrics(points: List[Dict[str, Any]]) -> int:
    """Restore `torque` / `mass` on cloud points published before `_pt` carried
    them (runs started before 2026-08-05 — including the 110-eval run whose card
    then drew ZERO dots, because the chart keys on torque).

    Where from: `config/.opt_dataset.jsonl`, which logs every FEM eval with its
    overrides, current AND torque/mass.  That file is the CROSS-RUN accumulator,
    so it is used here for ONE thing only — filling two missing fields on a point
    that is already in this run's own array.  The match key is exact: same
    override map, same current, and the eff / td / ripple it already carries must
    agree to 1e-9.  No new point is ever added, and a point that does not match
    is left alone.  Returns how many were repaired."""
    need = [p for p in points or []
            if isinstance(p, dict) and p.get("overrides")
            and (p.get("torque") is None or p.get("mass") is None)]
    if not need:
        return 0
    try:
        path = _dataset_path()
        if not _os_o.path.exists(path):
            return 0
        idx: Dict[tuple, List[Dict[str, Any]]] = {}
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = _json_o.loads(line)
                except Exception:      # noqa: BLE001 — a torn last line
                    continue
                if not (isinstance(r, dict) and _eval_log.is_ok_row(r)):
                    continue           # schema 2: failed rows carry no metrics
                cur = _pareto._f(r.get("current_a"))
                if cur is None:
                    continue
                idx.setdefault((_ov_sig(r.get("overrides") or {}), round(cur, 6)),
                               []).append(r)
    except Exception as _e:            # noqa: BLE001
        log.debug("point backfill unavailable: %s", _e)
        return 0
    fixed = 0
    for p in need:
        cur = _pareto._f(p.get("current_a"))
        if cur is None:
            continue
        rows = idx.get((_ov_sig(p.get("overrides") or {}), round(cur, 6))) or []
        hit = None
        for r in rows:
            same = True
            for pk, rk in (("eff", "eff"), ("td", "td"), ("ripple", "ripple")):
                a, b = _pareto._f(p.get(pk)), _pareto._f(r.get(rk))
                if a is None or b is None or abs(a - b) > 1e-9:
                    same = False
                    break
            if same:
                hit = r
                break
        if hit is None:
            continue
        if p.get("torque") is None and _pareto._f(hit.get("torque")) is not None:
            p["torque"] = _pareto._f(hit.get("torque"))
        if p.get("mass") is None and _pareto._f(hit.get("mass")) is not None:
            p["mass"] = _pareto._f(hit.get("mass"))
        fixed += 1
    if fixed:
        log.info("restored torque/mass on %d cloud point(s) from the eval log", fixed)
    return fixed


def _warm_descent_state() -> None:
    """First touch of a workspace's descent slot: restore its own checkpoint."""
    if _WSP.state().flag("optimization.descent_restored"):
        return
    _load_descent_state()


def _load_descent_state() -> None:
    _WSP.state().set_flag("optimization.descent_restored", True)
    try:
        p = _descent_store_path()
        if not _os_o.path.exists(p):
            return
        with open(p, encoding="utf-8") as fh:
            blob = _json_o.load(fh)
        if isinstance(blob, dict):
            _backfill_point_metrics(blob.get("points") or [])
            _descent_state.update(blob)
            # A checkpoint saved with running=True was written WHILE a worker
            # thought it was still going — every NORMAL finish (or cancel)
            # writes running=False together with its final phase/result in the
            # SAME save (see the `finally` blocks in _auto_worker /
            # _screen_worker / the descent worker), so running=True here can
            # only mean the process that owned it never got to finish —
            # a restart cut it off mid-run.  2026-09-19 (production): an
            # interrupted Ø200 descent kept reading "done" after a restart —
            # this must never be silently presented as a normal finish.
            was_running = bool(blob.get("running"))
            _descent_state["running"] = False   # a reloaded run is not in flight
            _descent_state["cancel"] = False
            _descent_state["interrupted_by_restart"] = (
                {"at": datetime.utcnow().isoformat() + "Z",
                 "n_evals": blob.get("n_evals"), "iter": blob.get("iter"),
                 "phase_at_interrupt": blob.get("phase")}
                if was_running else None)
            # Sync the disk-checkpoint watermark to what was JUST loaded, so
            # the first `/auto/status` poll's `_refresh_descent_state_from_disk`
            # does not treat this same file as a brand-new checkpoint and
            # re-derive `running` from `fresh` (a 5-minute window where a
            # genuinely-dead run could read `running: true` again right after
            # this function had already, correctly, set it False).
            try:
                _descent_disk_mtime[0] = _os_o.path.getmtime(p)
            except Exception:
                pass
            log.info("restored last optimization from %s%s", p,
                     " (was interrupted mid-run, not finished)" if was_running else "")
    except Exception as _e:   # noqa: BLE001
        log.warning("could not restore descent state: %s", _e)


# mtime of the checkpoint the in-memory state was last taken from (per workspace)
_descent_disk_mtime = _WSP.ws_list("optimization.descent_disk_mtime",
                                   seed=lambda: [0.0])
# True while the in-memory `running` flag was ADOPTED from the checkpoint file
# (a run hosted outside this process) rather than owned by a worker thread in
# this process.  An adopted flag must expire with the file — see
# _refresh_descent_state_from_disk.
_descent_external = _WSP.ws_list("optimization.descent_external",
                                 seed=lambda: [False])

# MUST run after _descent_disk_mtime exists: _load_descent_state syncs it to
# the checkpoint's own mtime so the FIRST /auto/status poll's
# _refresh_descent_state_from_disk does not re-process the same file as a
# brand-new checkpoint (see the comment inside _load_descent_state).
_load_descent_state()   # repopulate at import (startup)


def _refresh_descent_state_from_disk() -> None:
    """Adopt a checkpoint written by a run hosted OUTSIDE this process.

    The optimizer is a plain function, so a long run can be driven from its own
    process to survive a web-server restart — and `_cmaes_worker` checkpoints to
    this same file every generation.  Without picking that up, the progress
    endpoint would keep serving the snapshot taken at import and the UI would look
    frozen for the whole run.  The file's `running` flag is only believed while the
    file is still being touched: a stale one means that process is gone.
    """
    import time as _t
    try:
        p = _descent_store_path()
        m = _os_o.path.getmtime(p)
    except Exception:      # noqa: BLE001 — no checkpoint yet
        return
    fresh = (_t.time() - m) < 300.0
    if m <= _descent_disk_mtime[0]:
        # No new checkpoint since the last look.  An ADOPTED `running` must
        # expire with the file: the hosting process checkpoints every
        # generation, so a silent file means that process is gone.  Without
        # this, a crashed run's last checkpoint (written with running=True)
        # latched the flag forever — the refresh that would correct it only
        # ran while running was False.  Seen live: a backend restart mid-run
        # reported "running, iter 9/9" for a day.
        if _descent_external[0] and not fresh and _descent_state.get("running"):
            _descent_state["running"] = False
            _descent_external[0] = False
            if not _descent_state.get("error"):
                _descent_state["error"] = (
                    "the optimizer process stopped without finishing — its "
                    "checkpoint went silent. The numbers shown are the last "
                    "generation it completed, not a final result.")
            # Same rule as _load_descent_state: a run that went silent without
            # a normal finish must not be readable as "done" by whoever polls
            # phase/n_evals alone.
            if not _descent_state.get("interrupted_by_restart"):
                _descent_state["interrupted_by_restart"] = {
                    "at": datetime.utcnow().isoformat() + "Z",
                    "n_evals": _descent_state.get("n_evals"),
                    "iter": _descent_state.get("iter"),
                    "phase_at_interrupt": _descent_state.get("phase")}
            log.warning("adopted optimizer run declared dead: checkpoint %s "
                        "silent for %.0f s", p, _t.time() - m)
        return
    _descent_disk_mtime[0] = m
    try:
        with open(p, encoding="utf-8") as fh:
            blob = _json_o.load(fh)
    except Exception as _e:   # noqa: BLE001 — mid-write; the next poll retries
        log.debug("descent checkpoint unreadable: %s", _e)
        return
    if not isinstance(blob, dict):
        return
    _backfill_point_metrics(blob.get("points") or [])
    _descent_state.update(blob)
    _descent_state["running"] = bool(blob.get("running")) and fresh
    _descent_external[0] = bool(_descent_state["running"])
    _descent_state["cancel"] = False


class DescentRequest(BaseModel):
    variables: List[OptVariable] = Field(default_factory=list)   # names (+optional bounds/step)
    operating_point: OptOperating = Field(default_factory=OptOperating)
    ripple_max_pct: float = 5.0
    w_eff: float = 1.0                # weight on efficiency ratio
    w_td: float = 1.0                 # weight on torque-density ratio
    penalty_lambda: float = 1.0       # ripple-violation penalty
    max_iters: int = 8
    run_settings: Optional[RunSettingsIn] = None   # the panel's resolved run settings: when present they are the ONLY source of steps, gap rows, mesh, sectors, rotor eddy
    magnet_temp_c: Optional[float] = Field(None, ge=_MAGNET_T_MIN, le=_MAGNET_T_MAX)   # opt-in: the Simulation tab's typed magnet temperature (None = the card as written)
    fast2d: Optional[bool] = None
    steps_per_period: int = 24        # FEM frames/period (higher → cleaner ripple gradient)
    preset: Optional[str] = None      # "optimization" | "simulation" (mesh_presets.py): fills the settings the request does not state; opt-in
    coil_temp_c: Optional[float] = None   # None = the Simulation tab's (`_sim_coil_temp_c`)
    mesh_size_mm: float = 4.0
    min_size_mm: float = 0.3
    # Air-gap mesh layers — SINGLE SOURCE: the Mesh tab. The dominant driver of the
    # Arkkio torque + ripple; MUST match Simulation or a selected design won't
    # reproduce in the Simulation tab.
    gap_layers: Optional[float] = None     # layers/side; None = the machine's saved Mesh setting
    # Belt (mapped concentric-ring) gap mesh — SINGLE SOURCE: the Mesh tab
    # "Structured" toggle.  Honest ripple (¼-sector == full disk), same build
    # as the Simulation tab.
    structured_gap: bool = False
    # Harmonic gap coupling — SINGLE SOURCE: Mesh tab "Harmonic gap".  RAW
    # ripple becomes step-count independent; full ring AND sector models.
    airgap_macro: bool = False
    iron_template: bool = True
    # Geometry-driven CDT mesh — SINGLE SOURCE: Mesh tab (same build as Simulation).
    geo_mesh: bool = True
    # P2 quadratic elements — the only basis.  Each candidate is SCORED on the
    # honest ripple, so a ripple-gated optimization targets the real ripple and
    # not the retired P1 basis's mesh staircase.  run_one applies the P2 belt +
    # natural-symmetry-sector coercions per eval.
    element_order: int = 2
    # Pole/slot mesh mode from the UI (Mesh tab "Periodic (identical poles)").
    # None = solver env default; the optimizer must mesh the SAME way Simulation does.
    pole_copy: Optional[bool] = None
    # Band-limit T(t) to the physical 6·k orders — from Simulation's torque-filter toggle.
    torque_filter: bool = False
    # Loss model — SINGLE SOURCE: Simulation, so the optimizer's efficiency matches
    # the Simulation tab exactly. Without these the eval drops the field-based magnet/
    # shaft eddy loss and the end-winding copper → η reads several points too high.
    rotor_eddy: bool = True             # field-based magnet/shaft eddy (vs slab estimate)
    end_winding_factor: float = 0.0     # k_end end-winding copper (0 = solver auto)
    # 'cmaes' = Covariance-Matrix-Adaptation ES (derivative-free, noise-robust,
    # default); 'gradient' = the original finite-difference gradient descent.
    algorithm: str = "cmaes"
    # FEM symmetry for the evaluation: -1 = full disk (accurate ripple, default);
    # 4 = ¼ sector (~3× faster, for quick algorithm debugging).
    n_sectors: int = -1
    # Rated-duty constraints (off = 0 / 1e9): target_torque_nm makes each geometry
    # be evaluated at the current that delivers this shaft torque (not a fixed
    # current); v_peak_limit caps the peak phase voltage (inverter DC-bus ×
    # modulation factor) so the bus can actually drive the design.
    target_torque_nm: float = 0.0
    v_peak_limit: float = 1e9
    # Optimize the load angle γ (MTPA) for the starting geometry BEFORE the search.
    optimize_gamma: bool = True
    # Surrogate (Bayesian) warm-start: seed the search from the best geometry the
    # RandomForest surrogate predicts over current-convention accumulated evals (config/.opt_dataset.jsonl).
    # Falls back to the current geometry if there isn't enough data yet (<20 evals).
    surrogate_seed: bool = False
    # Box-walking: when a variable ends pinned at a window edge, re-centre the
    # ±deviation window on the optimum and re-run, server-side, until everything
    # settles inside / hits a physical limit / max_rounds.  Fully unattended.
    # Default ON (per Vadim 2026-07-02): a variable pinned at its window edge
    # auto-extends the window in that direction and keeps optimizing — the run
    # never stalls just because the user's initial range was too narrow.
    auto_expand: bool = True
    max_rounds: int = 5
    # >0 → the cost actively penalises T_ripple_pct above ripple_max_pct
    # (λ_r·overshoot/100).  0 (default) keeps the old behaviour: ripple is only
    # a post-hoc chart gate, never felt by the optimizer.
    ripple_penalty_lambda: float = 0.0
    # >0 → the cost penalises THD_LL_pct (line-to-line voltage THD, non-triplen
    # harmonics — what a wye-connected FOC drive fights) above thd_max_pct, same
    # λ·overshoot/100 scale as the ripple penalty.  CIANO spec: THD_LL < 5 % for
    # the FOC variant.  0 (default) = THD is reported but not constrained.
    thd_penalty_lambda: float = 0.0
    thd_max_pct: float = 5.0
    boundary_margin: float = 0.05
    run_id: str = ""
    # ── Objective mode ──────────────────────────────────────────────────────
    #  'baseline_line' (default): maximise the signed PERPENDICULAR DISTANCE above
    #    the "current-only" baseline line.  Two FEM sims of the START geometry — at
    #    current I and I·(1+current_bump_pct/100) — give points A and B in
    #    (T/mass, efficiency) space; the line A–B is the trade-off you get by just
    #    cranking current.  Its slope sets the eff / (T/mass) weights AUTOMATICALLY
    #    (no manual guessing): w on T/mass = ΔEff (efficiency lost to +current),
    #    w on efficiency = ΔT/mass (torque-density gained from +current).  A design
    #    ABOVE the line beats the current-only trade-off; farther above = better.
    #  'product': the legacy (efficiency/eff0)^w_eff · (T/mass/td0)^w_td.
    #  'min_ripple' (opt-in): minimise T_ripple_pct at the operating point.  Use it with the hard
    #    limits below; no baseline line is measured.
    #  'min_cogging' (opt-in): minimise the no-load cogging torque (pk-pk, N*m) of each candidate,
    #    measured by the extra solve described at cogging_max_nm, BESIDE the torque / efficiency
    #    ranking (the product ranking stays in the cost: cogging is never the only objective); the
    #    hard limits below still apply.  No baseline line is measured.
    objective: str = "baseline_line"
    current_bump_pct: float = 10.0    # 2nd baseline current = I·(1 + pct/100)
    # Opt-in HARD limits (0 = off): a design that breaks one never beats a feasible design.
    efficiency_min_pct: float = Field(0.0, ge=0.0, le=100.0)   # floor on efficiency [%]
    j_max_a_mm2: float = Field(0.0, ge=0.0)                    # cap on the coil current density [A/mm2]
    v_ll_peak_max_v: float = Field(0.0, ge=0.0)                # cap on the line-line peak voltage [V]
    # Opt-in cogging torque (owner 2026-11-19).  When cogging_max_nm > 0 or objective is
    # 'min_cogging', every candidate geometry gets ONE extra no-load solve in its own worker:
    # 0 A, magnets at 20 C (owner rule: cogging at 20 C), cogging_steps_per_period steps
    # (>= 120, owner rule; never the 48 of the load eval), eddy / rotor eddy / demag off, the
    # run's mesh.  cogging_max_nm is a HARD cap on that pk-pk value [N*m], 0 = off.
    cogging_max_nm: float = Field(0.0, ge=0.0)
    cogging_steps_per_period: int = Field(144, ge=120)
    # Opt-in HARD limit on the rotor's mechanics (owner 2026-11-27: a max-torque run drove magnet_fill_down to 1.0, a rotor
    # that cannot be meshed, and a 0.92 cap left SF 1.87 against the required 2).  sf_min > 0: every candidate geometry gets
    # ONE rotor_stress solve (centrifugal, 20 C, ONE case at mech_rpm, the app's own module), memoised per geometry; the
    # averaged safety factor must reach sf_min.  A rotor that cannot be meshed or is not retained counts as failed, never as
    # feasible.  0 = off (the run is exactly as before).
    sf_min: float = Field(0.0, ge=0.0, le=100.0)
    mech_rpm: float = Field(0.0, ge=0.0, le=1.0e6)
    mech_mesh_mm: float = Field(1.0, gt=0.1, le=10.0)
    # Opt-in wall-clock cap on that ONE rotor_stress solve per candidate [s] (owner request 2026-12-06, the ferrite spoke rotor: a magnet that is not
    # retained took 25-47 min before "not retained" instead of 9-40 s, and the whole descent waited).  > 0: a solve still running after this long stops
    # at its next contact iteration and the candidate counts as failed, exactly like a rotor that is not retained (``rotor_sf`` 0, ``rotor_sf_error``
    # says "timeout").  Needs sf_min.  0 = off (the run is exactly as before).
    mech_timeout_s: float = Field(0.0, ge=0.0, le=86400.0)
    # Opt-in HARD limit on the demagnetisation (owner 2026-12-05, the ferrite traction project: a ferrite loses 16-20 % of its magnet area at
    # load).  demag_max_pct > 0: the share of the magnet AREA whose Br factor fell below 0.99 at the eval's magnet temperature
    # (``demag_share_pct`` of the eval) must not exceed it, else the design is infeasible like j_max / v_ll.  Needs the run's demag ON
    # (Simulation preset / the machine's simulation.demag): refused otherwise.  0 = off (the run is exactly as before).
    demag_max_pct: float = Field(0.0, ge=0.0, le=100.0)
    # See OptRequest.allow_new_lamination.
    allow_new_lamination: bool = False
    # Opt-in: the MTPA pre-sweep solves its angles with THIS run's eval
    # switches (rotor eddy, gap mesh, k_end, speed) instead of the eval
    # defaults.  Off = the angle choice exactly as before.
    mtpa_run_settings: bool = False

    @model_validator(mode="after")
    def _cogging_never_alone(self):
        # Owner 2026-11-22: cogging is an additional objective or a limit BESIDE the torque /
        # efficiency ranking, never alone and never instead of it.  baseline_line / product ARE
        # that ranking; min_cogging keeps the product ranking in its cost (_descent_cost);
        # min_ripple is a ripple-only objective: no ranking there, so no cogging beside it.
        # An efficiency floor is a limit, not a ranking, and does not make cogging allowed.
        if str(self.objective or "") == "min_cogging":
            # the product ranking is what keeps cogging from being the only objective: both weights
            # must be finite and positive (zero would erase the ranking, negative would invert it)
            for w in (self.w_eff, self.w_td):
                if not (math.isfinite(float(w)) and float(w) > 0.0):
                    raise ValueError("min_cogging keeps the torque / efficiency ranking: w_eff and w_td "
                                     "must be finite and positive")
        if str(self.objective or "") == "min_ripple" and float(self.cogging_max_nm) > 0.0:
            raise ValueError("cogging is used only beside the torque / efficiency ranking "
                             "(baseline_line, product or min_cogging), never with min_ripple")
        return self

    @model_validator(mode="after")
    def _rotor_sf_needs_a_speed(self):
        if float(self.sf_min) > 0.0 and not float(self.mech_rpm) > 0.0:
            raise ValueError("sf_min needs mech_rpm: the speed the rotor safety factor is checked at")
        if float(self.mech_timeout_s) > 0.0 and not float(self.sf_min) > 0.0:
            raise ValueError("mech_timeout_s caps the rotor stress check: it needs sf_min")
        return self


class BaselineRequest(BaseModel):
    """Compute ONLY the current-only baseline line (2 sims of the current geometry
    at I and I·(1+bump)) — so the chart can draw it up-front, before running a full
    optimization.  Same eval params as a descent so the line is consistent."""
    operating_point: OptOperating = Field(default_factory=OptOperating)
    current_bump_pct: float = 10.0
    steps_per_period: int = 24
    coil_temp_c: Optional[float] = None   # None = the Simulation tab's (`_sim_coil_temp_c`)
    mesh_size_mm: float = 4.0
    min_size_mm: float = 0.3
    gap_layers: Optional[float] = None     # layers/side; None = the machine's saved Mesh setting
    structured_gap: bool = False   # Mesh tab "Structured" toggle (belt gap mesh)
    airgap_macro: bool = False     # Mesh tab "Harmonic gap" (step-independent RAW ripple; full ring + sectors)
    iron_template: bool = True     # deterministic template iron mesh (fallback: gmsh)
    geo_mesh: bool = True          # geometry-driven CDT mesh (Mesh tab; same as Simulation)
    pole_copy: Optional[bool] = None
    torque_filter: bool = False
    rotor_eddy: bool = True
    end_winding_factor: float = 0.0
    n_sectors: int = -1
    element_order: int = 2         # P2 by default — the baseline line must use the same basis as the descent
    run_settings: Optional[RunSettingsIn] = None   # the Descent panel's resolved run settings: when present the ONLY source of steps, gap rows, mesh sizes, sectors, rotor eddy, element order
    magnet_temp_c: Optional[float] = Field(None, ge=_MAGNET_T_MIN, le=_MAGNET_T_MAX)   # opt-in: the Simulation tab's typed magnet temperature (None = the card as written)


def _static_screen_summary(m: Dict[str, Any]) -> Dict[str, Any]:
    """Keep chart history small while retaining the static screen decision."""
    screen = m.get("demag_static_screen")
    if not isinstance(screen, dict):
        return {}
    keys = ("status", "reject_candidate", "min_margin_Apm",
            "below_static_knee_count", "worst_element", "magnet_temp_c",
            "settled_static", "settled", "screen_agrees", "passes", "max_delta_br",
            "tolerance_br")
    return {"demag_static_screen": {k: screen[k] for k in keys if k in screen}}


def _msum(m: Dict[str, Any]) -> Dict[str, Any]:
    """Compact metric snapshot for history / progress."""
    return {
        **{k: m[k] for k in ("method", "field_method", "axis_method", "axis_refusal",
                           "fast2d_requested", "fast2d_refusal", "fast2d_profile",
                           "search_loss_model") if k in m},
        **_static_screen_summary(m),
        **({"static_demag_state": m["static_demag_state"]}
           if "static_demag_state" in m else {}),
        "T_em_Nm":         m.get("T_em_Nm"),
        "efficiency":      m.get("efficiency"),
        "torque_per_mass": m.get("torque_per_mass_Nm_kg"),
        "T_ripple_pct":    m.get("T_ripple_pct"),
        "mass_total_kg":   m.get("mass_total_kg"),
        "P_loss_total_W":  m.get("P_loss_total_W"),
        # The loss BREAKDOWN, thermal loading and densities the eval already
        # computes.  Dropping them here used to leave every optimizer design with
        # blank Fe/Cu/magnet/J columns in Compare, so an optimum could not be read
        # against a Simulation run of the same geometry.
        "P_core_W":        m.get("P_core_W"),        # laminated iron
        "P_stranded_W":    m.get("P_stranded_W"),    # copper
        "P_solid_W":       m.get("P_solid_W"),       # magnet + shaft eddy
        "P_mech_W":        m.get("P_mech_W"),
        "J_coil_A_per_mm2": m.get("J_coil_A_per_mm2"),
        "KV_rpm_per_V_line": m.get("KV_rpm_per_V_line"),
        "power_per_mass_W_kg": m.get("power_per_mass_W_kg"),
        "loss_density_W_kg":   m.get("loss_density_W_kg"),
        "V_peak":          m.get("V_peak"),
        "V_line_peak_V":   m.get("V_line_peak_V"),   # DC-bus sizing number
        "I_phase_rms_A":   m.get("I_phase_rms_A"),
        "THD_LL_pct":      m.get("THD_LL_pct"),      # line-to-line voltage THD (FOC)
        "Kt_Nm_per_Arms":  m.get("Kt_Nm_per_Arms"),
        # the shaft-power convention of these numbers (motor_ai_sim.shaft_convention)
        "shaft_convention": m.get("shaft_convention"),
        "T_shaft_Nm":      m.get("T_shaft_Nm"),
        "op_mode":         m.get("op_mode"),
        "current_a":       m.get("current_a"),   # current the design was solved at
        # the steps (as snapped) and gap rows (as used) the solver reports: the run's solved pair is stamped from these
        "n_steps_per_period_solved": m.get("n_steps_per_period_solved"),
        "gap_layers_per_side": m.get("gap_layers_per_side"),
        "cogging_sampling_purpose": m.get("cogging_sampling_purpose"),
        "cogging_raw_samples_per_cycle": m.get("cogging_raw_samples_per_cycle"),
        "cogging_cycles_per_electrical_period": m.get("cogging_cycles_per_electrical_period"),
        "cogging_sampling_final_quality_sufficient": m.get(
            "cogging_sampling_final_quality_sufficient"),
                                                 # (auto-adjusted to hit the target torque)
        # The no-load cogging torque of an opt-in cogging run (absent otherwise).
        **({k: m.get(k) for k in ("cogging_pp_Nm", "cogging_steps_per_period", "cogging_error")
            if k in m} if "cogging_pp_Nm" in m else {}),
        # The rotor safety factor of an opt-in mechanics-limit run (absent otherwise).
        **({k: m.get(k) for k in ("rotor_sf", "rotor_sf_rpm", "rotor_sf_error", "rotor_sf_note") if k in m} if "rotor_sf" in m else {}),
        # The demag share of the magnet area (Br factor < 0.99) of a demag-limit run (absent otherwise).
        **({"demag_share_pct": m.get("demag_share_pct")} if "demag_share_pct" in m else {}),
    }


def _pt(out: Dict[str, Any], kind: str):
    """One evaluated design as a point in objective space (torque-density vs
    efficiency), for the 2-D projection.  None if the eval failed."""
    if not out or not out.get("ok"):
        return None
    r = out["res"]
    # Attach the design (geometry overrides + solved current) so the chart can
    # apply a USER-PICKED point — click a point on the scatter → Apply that exact
    # geometry, not just the optimiser's auto-best.
    ov = out.get("overrides") or r.get("overrides") or {}
    return {"td": r.get("torque_per_mass_Nm_kg"), "eff": r.get("efficiency"),
            **{k: r[k] for k in ("method", "field_method", "axis_method", "axis_refusal",
                                 "fast2d_requested", "fast2d_refusal", "fast2d_profile",
                                 "search_loss_model") if k in r},
            **_static_screen_summary(r),
            **({"static_demag_state": r["static_demag_state"]}
               if "static_demag_state" in r else {}),
            "ripple": r.get("T_ripple_pct"), "kind": kind,
            # Field torque; shaft power travels separately on marked results.  Without it
            # the auto card's torque×ripple cloud could only plot the per-generation
            # BEST history (6 rows), not the run's 50+ measured designs.
            "torque": r.get("T_em_Nm"),
            **({"P_mech_W": r.get("P_mech_W")} if r.get("shaft_convention") == _SHAFT_CONVENTION else {}),
            "T_shaft_Nm": r.get("T_shaft_Nm"),
            "shaft_conv": 1 if r.get("shaft_convention") == _SHAFT_CONVENTION else None,
            # Mass travels with the point too: torque and torque density differ
            # ONLY by it, so with all three present the Pareto report can state
            # both axes for the same design (and a point that somehow lost one
            # of them can still be reconstructed instead of dropped).
            "mass": r.get("mass_total_kg"),
            "thd": r.get("THD_LL_pct"),      # line-to-line voltage THD (FOC quality)
            # what the solver reported for this point (steps as snapped, gap rows as used): the run's solved pair
            "n_steps_per_period_solved": r.get("n_steps_per_period_solved"),
            "gap_layers_per_side": r.get("gap_layers_per_side"),
            # The columns the run's own table shows.  A cloud point used to carry
            # only what the 2-D scatter plots, so the table under it could not
            # say WHY a design scored well — losses, terminal voltage and current
            # density are the first things an engineer asks of a candidate, and
            # they are already in the eval result.  ~40 bytes more per point.
            "p_loss_w": r.get("P_loss_total_W"),
            "v_peak": r.get("V_peak"),
            "v_line_peak": r.get("V_line_peak_V"),     # what the voltage limit of a run is checked on
            "j_coil": r.get("J_coil_A_per_mm2"),
            "overrides": {k: v for k, v in ov.items() if k != "gamma_deg"},
            "current_a": out.get("current_a") or r.get("current_a"),
            "gamma_deg": ov.get("gamma_deg"),
            # "standard" is the UI's label for FINAL quality (``_final_sampling``).
            "sampling_quality": ("standard" if _final_sampling(r)[0]
                                 and (r.get("fast2d_profile") or {}).get("search_applied") is not True
                                 else "preliminary"),
            # Only in a run that measures cogging (absent otherwise: the point is unchanged).
            **({"cogging_pp": r.get("cogging_pp_Nm")} if "cogging_pp_Nm" in r else {}),
            **({k: r[k] for k in ("rotor_sf", "rotor_sf_note") if k in r} if "rotor_sf" in r else {}),
            **({"demag_share_pct": r.get("demag_share_pct")} if "demag_share_pct" in r else {})}


# ─────────────────────────────────────────────────────────────────────────────
# OBJECTIVE-SPACE CLOUD — publication policy.
#
# INVARIANT (Vadim, 2026-08-05: "we need to output all the points, I can
# filter them by ripple later, there's a slider for that too"): EVERY eval that produced metrics is
# published to `points`.  Nothing is filtered server-side — not by ripple, not by
# the objective, not by "is it the incumbent".  The chart's ripple slider does the
# trimming, visually, where the user can move it.  A run that shows the user 51 of
# its 52 measured designs makes them conclude it found nothing.
#
# The only things NOT in the cloud are things that have no metrics to plot:
#   • candidates the in-process geometry pre-fence rejected (no FEM ran),
#   • evals that failed in the FEM (no `res`),
#   • the MTPA γ-sweep, which is a DIFFERENT operating point — see _descent_cost's
#     note: a design measured at another current/γ is another problem, and mixing
#     it into this run's cloud is exactly the misreading that started this fix.
#
# BOUND: _POINTS_CAP points, ~200 bytes each → ≲1 MB of state, which is also what
# /descent/progress serialises on every poll.  Above the cap the OLDEST ordinary
# point is dropped; the two baseline anchors (A and the current-bumped B that
# define the perpendicular reference line) are never evicted, or the chart loses
# the line it measures everything against.  At ~10 min/eval, 4000 points is ~28
# CPU-days of evaluation — no real run reaches it.
_POINTS_CAP = 4000
_PT_ANCHOR_KINDS = ("baseline", "baseline_bump")


def _pub_pt(all_pts: List[Dict[str, Any]], out: Dict[str, Any],
            kind: str, cap: int = _POINTS_CAP,
            F: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Publish ONE evaluated design into the run's objective-space cloud.

    The single place a point may enter `points`, so the invariant above is
    checkable in one function instead of at nine call sites.  Returns the point
    (or None when the eval carries no metrics)."""
    p = _pt(out, kind)
    if p is None:
        return None
    # The objective's verdict ON THIS ROW, stored with it.  Without it the table
    # of evaluated designs can show what a candidate measured but not what the
    # search thought of it — and "what is it optimising" is exactly that column.
    if F is not None and math.isfinite(float(F)):
        p["F"] = round(float(F), 6)
    all_pts.append(p)
    while len(all_pts) > max(2, int(cap)):
        for i, q in enumerate(all_pts):
            if q.get("kind") not in _PT_ANCHOR_KINDS:
                all_pts.pop(i)
                break
        else:                       # nothing but anchors — cannot happen, but
            all_pts.pop(0)          # never loop forever if it does
    return p


def _make_bline(base_m: Dict[str, Any], bump_m: Dict[str, Any],
                bump_pct: float) -> Dict[str, Any]:
    """Build the 'current-only' baseline line from points A (start geometry at
    current I) and B (same geometry at I·(1+bump_pct/100)) in (T/mass, efficiency)
    space.  The line's slope sets the objective weights automatically:
      w on T/mass = Eff_A − Eff_B   (efficiency lost to the +current)
      w on eff    = T/mass_B − T/mass_A   (torque-density gained from +current)
    The signed perpendicular distance of any point P above this line is then
    [w_td·(td_P − td_A) + w_eff·(eff_P − eff_A)] / hypot(w_td, w_eff)."""
    td_a  = float(base_m.get("torque_per_mass_Nm_kg", 0.0) or 0.0)
    eff_a = float(base_m.get("efficiency", 0.0) or 0.0)
    td_b  = float(bump_m.get("torque_per_mass_Nm_kg", 0.0) or 0.0)
    eff_b = float(bump_m.get("efficiency", 0.0) or 0.0)
    w_td  = eff_a - eff_b          # efficiency given up per +current
    w_eff = td_b - td_a            # torque-density gained per +current
    # SIGN GUARD.  The construction assumes +current trades efficiency FOR
    # torque density (w_td > 0, w_eff > 0).  Below the copper-loss crossover a
    # lightly loaded baseline can IMPROVE efficiency at +10 % current → w_td < 0
    # → maximising F then actively rewards LOWER torque density while chasing
    # efficiency, and the run reports normally.  A machine whose bump gains
    # both is simply operated below its natural point — the honest weight is
    # "flat in that axis", not a negative one.
    if w_td < 0.0 or w_eff < 0.0:
        log.warning("baseline line: +%.0f%% current moved (td, eff) by (%+.4g, "
                    "%+.4g) — the '+current trades eff for td' assumption does "
                    "not hold at this operating point; clamping the negative "
                    "weight to 0 so the objective cannot invert",
                    float(bump_pct), td_b - td_a, eff_b - eff_a)
        w_td, w_eff = max(0.0, w_td), max(0.0, w_eff)
    norm  = ((w_td * w_td + w_eff * w_eff) ** 0.5) or 1.0
    return {"td_a": td_a, "eff_a": eff_a, "td_b": td_b, "eff_b": eff_b,
            "w_td": w_td, "w_eff": w_eff, "norm": norm,
            "bump_pct": float(bump_pct),
            "current_a": float(base_m.get("current_a", 0.0) or 0.0),
            "current_b": float(bump_m.get("current_a", 0.0) or 0.0),
            **({"shaft_conv": 1} if base_m.get("shaft_convention") == "fe_on_shaft_k3d_v1" else {})}


def _end_without_reference(reason: str) -> None:
    """A run that ends because one of its two reference solves (the baseline A, or B at the higher current) gave no result.  When
    it was STOPPED the solve was killed: nothing is wrong with the design, and the run ends without an error."""
    with _descent_lock:
        _descent_state["error"] = None if _descent_state.get("cancel") else reason


def _bumped_current(base: Dict[str, Any], requested: float, bump_pct: float) -> float:
    """The current of point B of the baseline line: ``bump_pct`` above the one point A was SOLVED at.  A run with a torque
    target solves A at the current that gives the torque; B above the REQUESTED current was then 5 to 20 % above A, not 10."""
    return float(base.get("current_a") or requested) * (1.0 + max(0.0, float(bump_pct)) / 100.0)


_RIPPLE_PEN_LAM = _RunSettings("ripple_penalty", v=0.0, v0=0.0)
# "v"  = the LIVE ripple-penalty weight _descent_cost reads (escalated across
#        box-walk rounds by the continuation ramp below).
# "v0" = the run's INITIAL weight from DescentRequest.ripple_penalty_lambda; the
#        ramp is disabled when v0 == 0 (ripple then stays a chart-only gate).
# This group and the ones below belong to ONE run (``_RunSettings``): runs of other people go on at the same time.
_RIPPLE_RAMP      = 2.0    # ×λ per box-walk round while ripple is still over the gate
_RIPPLE_RAMP_CAP  = 16.0   # λ never exceeds v0·cap (bounded escalation)
_RIPPLE_OVER_TOL  = 0.3    # %-points slack before a design counts as "over the gate"
_THD_PEN = _RunSettings("thd_penalty", lam=0.0, max=5.0)   # >0 → _descent_cost penalises THD_LL_pct over
                                      # thd_max_pct
# Opt-in objective + HARD limits (0 = off).  A design that
# breaks a limit costs _HARD_LIMIT_COST plus its relative overshoot, so it never beats a feasible
# one and the search still sees which way to go.  "mode" None/"" = the request's own objective.
_RUN_LIMITS = _RunSettings("limits", mode="", eff_min=0.0, j_max=0.0, vll_max=0.0)
_HARD_LIMIT_COST = 1000.0
# Opt-in cogging measurement of the run: steps 0 = not measured,
# max 0 = no cap.  Set together with _RUN_LIMITS by begin_descent_state, cleared with it.
_COG_LIMIT = _RunSettings("cogging_limit", max=0.0, steps=0)
# Opt-in rotor mechanics limit: sf_min 0 = off.
_MECH_LIMIT = _RunSettings("mech_limit", sf_min=0.0, rpm=0.0, mesh_mm=1.0, timeout_s=0.0)
# Opt-in demagnetisation limit: max_pct 0 = off.
_DEMAG_LIMIT = _RunSettings("demag_limit", max_pct=0.0)


def _reports_demag(asked: bool) -> bool:
    """Does an eval report its demag numbers (``demag_loss_pct``, ``demag_share_pct``)?  When the caller asks, or the run carries a demag limit."""
    return bool(asked) or float(_DEMAG_LIMIT["max_pct"]) > 0.0


def _reset_run_limits() -> None:
    _DEMAG_LIMIT.update(max_pct=0.0)
    _RUN_LIMITS.update(mode="", eff_min=0.0, j_max=0.0, vll_max=0.0)
    _COG_LIMIT.update(max=0.0, steps=0)
    _MECH_LIMIT.update(sf_min=0.0, rpm=0.0, mesh_mm=1.0, timeout_s=0.0)


def _cogging_on() -> bool:
    """The run measures each candidate's no-load cogging torque (cap or objective set)."""
    return int(_COG_LIMIT["steps"]) > 0


def _defined_cogging(m: Dict[str, Any]) -> Optional[float]:
    """Finite measured cogging pk-pk [N*m], or None (missing / failed: never assumed met)."""
    try:
        value = float(m.get("cogging_pp_Nm"))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


_COGGING_TEMP_C = 20.0     # owner rule: cogging is measured at 20 C
_COG_SCALE_FLOOR_NM = 1e-3  # smallest reference cogging [N*m] the min_cogging objective is normalised by
_COGGING_RPM = 100.0       # no current, no eddy: the speed only sets the time axis


def _attach_cogging(o: Dict[str, Any], dd: Dict[str, float], memo: Dict[tuple, Dict[str, Any]],
                    lock, eval_kw: Dict[str, Any]) -> Dict[str, Any]:
    """Add the candidate's no-load cogging torque to a successful load eval (opt-in run only).

    One extra solve per GEOMETRY and number of gap rows (memo: the target-torque rescale and the baseline reuse it; a final
    re-solve has its own two rows), run in the caller's own worker, so it never adds a parallel process.  The
    value is kept only at final sampling quality (>= 6 raw samples per cogging cycle) and with every ordered step delivered;
    otherwise ``cogging_pp_Nm`` is None and a cap or the objective treats the design as broken.  ``cogging_steps_per_period``
    is the number the solver delivered."""
    if not _cogging_on() or not isinstance(o, dict) or not o.get("ok") \
            or not isinstance(o.get("res"), dict):
        return o
    geo = {k: v for k, v in dd.items() if k != "gamma_deg"}
    key = (eval_kw.get("gap_layers"),) + tuple(sorted((k, round(float(v), 6)) for k, v in geo.items()))
    steps = int(_COG_LIMIT["steps"])
    with lock:
        rec = memo.get(key)
    if rec is None:
        c = _subprocess_eval(geo, 0.0, steps, _COGGING_TEMP_C, n_periods=1.0, gamma_deg=0.0,
                             rotor_eddy=False, demag=False, magnet_temp_c=_COGGING_TEMP_C,
                             rpm=_COGGING_RPM, ripple_pct_gate=False,
                             sampling_purpose="cogging_quality", owner="descent", **eval_kw)
        pp, err, got = None, None, None
        if c.get("ok") and isinstance(c.get("res"), dict):
            r = c["res"]
            got = r.get("n_steps_per_period_solved")
            if got is not None and int(got) < steps:
                err = "cogging solve delivered %d of the %d ordered steps" % (int(got), steps)
            elif r.get("cogging_sampling_final_quality_sufficient") is True:
                pp = _defined_cogging({"cogging_pp_Nm": r.get("T_ripple_pp_Nm")})
                if pp is None:
                    err = "cogging solve gave no finite pk-pk torque"
            else:
                err = "cogging solve below final sampling quality"
        else:
            err = "cogging solve failed: %s" % c.get("error")
        rec = {"pp": pp, "error": err, "steps": steps if got is None else int(got)}
        with lock:
            memo[key] = rec
    o["res"]["cogging_pp_Nm"] = rec["pp"]
    o["res"]["cogging_steps_per_period"] = rec["steps"]
    if rec["error"]:
        o["res"]["cogging_error"] = rec["error"]
    return o


def _rotor_sf_on() -> bool:
    """The run checks each candidate's rotor safety factor (sf_min set)."""
    return float(_MECH_LIMIT["sf_min"]) > 0.0 and float(_MECH_LIMIT["rpm"]) > 0.0


def _rotor_sf_of(dd: Dict[str, float], rpm: float, mesh_mm: float, timeout_s: float = 0.0) -> Dict[str, Any]:
    """The averaged rotor safety factor of geometry ``dd`` at ``rpm`` by the app's own rotor_stress route (one case,
    centrifugal, 20 C, no sleeve fit).  ``{"sf": float | None, "error": str | None}``: a rotor that cannot be meshed, is not
    retained, or any failure gives ``sf`` None (or 0 for not retained) and an error, never a pass.  A factor whose contact did not
    settle with the friction the machine asks for carries ``note``: it is of the same rotor with frictionless joints, so it is shown
    but does not meet the limit (``_limit_breaches``)."""
    import json as _json
    from motor_ai_sim import jobs as _jobs
    try:
        from motor_ai_sim import friction_note as _fn
        from motor_ai_sim.routes import mechanical as _mech
        from motor_ai_sim.simulation.mechanical import rotor_stress as _rsm
        with _jobs.time_limit(timeout_s):                     # 0 = no cap: the same call as before
            out = _mech.run_rotor_stress_at(
                {}, rpm=float(rpm), cases="single", loads="centrifugal", overspeed_factor=1.0, interference_mm=0.0,
                mesh_size_mm=float(mesh_mm), order=2, field=False, geo=_json.dumps({k: float(v) for k, v in dd.items()}))
        case = next(iter((out.get("cases") or {}).values()), None)
        if not isinstance(case, dict):
            return {"sf": None, "error": "rotor stress gave no case"}
        if _rsm.case_failed(case):
            return {"sf": 0.0, "error": "rotor not retained without adhesive"}
        sf = case.get("sf_min")
        sf = float(sf) if sf is not None else None
        if sf is None or not math.isfinite(sf):
            return {"sf": None, "error": "rotor stress gave no finite safety factor"}
        return {"sf": sf, "error": None, **({"note": _fn.SHORT} if _fn.solved_without_friction(case) else {})}
    except _jobs.JobTimedOut:                     # over the opt-in cap: failed like a rotor that is not retained, never feasible
        return {"sf": 0.0, "error": "rotor stress timeout after %d s" % int(timeout_s)}
    except Exception as exc:                      # noqa: BLE001 - an unmeshable rotor is a failed candidate
        return {"sf": None, "error": "rotor stress failed: %s" % (str(exc)[:200] or type(exc).__name__)}


def _attach_rotor_sf(o: Dict[str, Any], dd: Dict[str, float], memo: Dict[tuple, Dict[str, Any]],
                     lock) -> Dict[str, Any]:
    """Add the candidate's rotor safety factor to a successful load eval (opt-in run only; one solve per GEOMETRY,
    memoised, in the caller's own worker)."""
    if not _rotor_sf_on() or not isinstance(o, dict) or not o.get("ok") or not isinstance(o.get("res"), dict):
        return o
    geo = {k: v for k, v in dd.items() if k != "gamma_deg"}
    key = tuple(sorted((k, round(float(v), 6)) for k, v in geo.items()))
    with lock:
        rec = memo.get(key)
    if rec is None:
        _cap = float(_MECH_LIMIT.get("timeout_s", 0.0))
        rec = (_rotor_sf_of(geo, float(_MECH_LIMIT["rpm"]), float(_MECH_LIMIT["mesh_mm"]), _cap) if _cap > 0.0
               else _rotor_sf_of(geo, float(_MECH_LIMIT["rpm"]), float(_MECH_LIMIT["mesh_mm"])))   # no cap: the call exactly as before
        with lock:
            memo[key] = rec
    o["res"]["rotor_sf"] = rec["sf"]
    o["res"]["rotor_sf_rpm"] = float(_MECH_LIMIT["rpm"])
    if rec["error"]:
        o["res"]["rotor_sf_error"] = rec["error"]
    if rec.get("note"):
        o["res"]["rotor_sf_note"] = rec["note"]
    return o


def _limit_breaches(m: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The hard limits of the run that ``m`` breaks: ``{"key", "limit", "below", "value", "over"}`` per limit, ``over`` = the
    relative overshoot.  A limit that is on and whose metric is missing or not finite counts as broken (value None, over 1.0):
    it is never assumed met.  A rotor safety factor with a note (solved without the friction that was asked for) is not proven:
    broken as well, with its value and the ``note``.  Empty = feasible."""
    out: List[Dict[str, Any]] = []
    for key, limit, below in (("efficiency", _RUN_LIMITS["eff_min"], True),
                              ("J_coil_A_per_mm2", _RUN_LIMITS["j_max"], False),
                              ("V_line_peak_V", _RUN_LIMITS["vll_max"], False),
                              ("cogging_pp_Nm", _COG_LIMIT["max"], False),
                              ("rotor_sf", _MECH_LIMIT["sf_min"], True),
                              ("demag_share_pct", _DEMAG_LIMIT["max_pct"], False)):
        if limit <= 0.0:
            continue
        try:
            v = float(m.get(key))
        except (TypeError, ValueError):
            v = float("nan")
        if not math.isfinite(v):
            out.append({"key": key, "limit": float(limit), "below": below, "value": None, "over": 1.0})
            continue
        if key == "rotor_sf" and m.get("rotor_sf_note"):
            out.append({"key": key, "limit": float(limit), "below": below, "value": v, "over": 1.0, "note": str(m["rotor_sf_note"])})
            continue
        over = (limit - v) / limit if below else (v - limit) / limit
        if over > 0.0:
            out.append({"key": key, "limit": float(limit), "below": below, "value": v, "over": over})
    return out


def _limit_violation(m: Dict[str, Any]) -> float:
    """Guide the search only with limits measured by its actual physics."""
    # A magnetostatic search field cannot establish a coupled-eddy efficiency,
    # ripple or transient-demag limit. Keep all its points in contention until
    # the ordinary final solve tests every hard limit. A fallback full solve
    # has search_applied=False and retains the original penalty.
    if (m.get("fast2d_profile") or {}).get("search_applied") is True:
        return 0.0
    return sum(b["over"] for b in _limit_breaches(m))


def _defined_ripple_pct(metrics: Dict[str, Any]) -> Optional[float]:
    """Finite measured ripple, or None; undefined ripple never passes a gate."""
    try:
        value = float(metrics.get("T_ripple_pct"))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _ripple_log(metrics: Dict[str, Any]) -> str:
    value = _defined_ripple_pct(metrics)
    return "undefined" if value is None else "%.3g%%" % value


def _ripple_ramp_step(best_metrics: Dict[str, Any], ripple_max: float,
                      rnd: int) -> Optional[Dict[str, Any]]:
    """Augmented-Lagrangian-style penalty CONTINUATION for ripple.

    If the round's best design still breaches the ripple gate and a penalty is
    active (v0>0) but not yet at the cap, GROW the live weight so the next round
    feels stronger pressure — the optimizer starts soft (free to explore torque/
    efficiency) and is progressively forced under the ripple limit.  Returns an
    event dict (for the range_events info feed) when it ramped, else None.

    The user's ripple LIMIT + one starting λ is all that's needed: the algorithm
    escalates on its own until the constraint holds or the cap is hit."""
    if (best_metrics.get("fast2d_profile") or {}).get("search_applied") is True:
        return None  # only the ordinary final solve can judge this gate
    v0 = float(_RIPPLE_PEN_LAM.get("v0", 0.0) or 0.0)
    if v0 <= 0.0:
        return None
    rip = _defined_ripple_pct(best_metrics)
    if rip is not None and rip <= float(ripple_max) + _RIPPLE_OVER_TOL:
        return None                                   # already under the gate
    cur = float(_RIPPLE_PEN_LAM.get("v", v0) or v0)
    cap = v0 * _RIPPLE_RAMP_CAP
    if cur >= cap - 1e-9:
        return None                                   # escalation exhausted
    new = min(cur * _RIPPLE_RAMP, cap)
    _RIPPLE_PEN_LAM["v"] = new
    log.info("descent ripple RAMP: ripple %s > gate %.2f%% -> lambda %.3g -> %.3g",
             "undefined" if rip is None else "%.2f%%" % rip,
             float(ripple_max), cur, new)
    return {"iter": int(rnd), "name": "ripple_penalty", "side": "ramp",
            "from": round(cur, 4), "to": round(new, 4),
            "ripple": (None if rip is None else round(rip, 2)),
            "gate": round(float(ripple_max), 2)}


def _descent_cost(m: Dict[str, Any], base: Dict[str, Any],
                  ripple_max: float, w_eff: float, w_td: float, lam: float,
                  v_peak_limit: float = 1e9):
    """Scalar cost (lower = better) + the raw figure-of-merit F.

    Two objective modes.  By DEFAULT ripple is not penalised (trimmed post-hoc on
    the chart) — but when the request sets ripple_penalty_lambda > 0 the cost adds
        λ_r · max(0, T_ripple_pct − ripple_max) / 100
    so the optimizer actively holds ripple under the gate (per Vadim: "ripple < 4 %
    at maximum efficiency and torque density" — the chart-trim alone let CMA drift
    to 7.6 % because the objective never felt the constraint).  The other
    feasibility penalty is over-voltage: V_peak above the inverter's usable
    phase-voltage limit, so a design the bus can't drive is repelled.

    • baseline-line (when base carries '_bline'): F = signed perpendicular distance
      of (T/mass, efficiency) ABOVE the current-only baseline line.  Weights come
      from the line itself (see _make_bline), so eff vs T/mass is balanced
      automatically.  F > 0 ⇒ the geometry beats just cranking current.
    • product (legacy fallback): F = (efficiency/eff0)^w_eff · (T/mass/td0)^w_td."""
    search_estimate = (m.get("fast2d_profile") or {}).get("search_applied") is True
    vpk  = float(m.get("V_peak", 0.0) or 0.0)
    pen  = 0.0 if search_estimate else lam * max(0.0, vpk - v_peak_limit)
    _rp = float(_RIPPLE_PEN_LAM.get("v", 0.0) or 0.0)
    _rip = _defined_ripple_pct(m)
    if _rip is None and not search_estimate:
        # A percentage without a nonzero mean is not a good zero-ripple design.
        # Keep the internal objective finite; eligibility remains false.
        pen += 1e6
    elif _rp > 0.0 and not search_estimate:
        # /100: 1 % overshoot → 0.01·λ_r, same order as typical F gains (~0.01)
        pen += _rp * max(0.0, _rip - float(ripple_max)) / 100.0
    _tl = float(_THD_PEN.get("lam", 0.0) or 0.0)
    if _tl > 0.0 and not search_estimate:
        _thd = float(m.get("THD_LL_pct", 0.0) or 0.0)
        pen += _tl * max(0.0, _thd - float(_THD_PEN.get("max", 5.0))) / 100.0
    _viol = _limit_violation(m)
    if _viol > 0.0:
        pen += _HARD_LIMIT_COST * (1.0 + _viol)
    if _RUN_LIMITS["mode"] == "min_ripple":
        # Opt-in objective: the lowest torque ripple at the operating point (limits above are hard).
        # An undefined ripple already carries its 1e6 penalty; it contributes no ripple term here.
        r = 0.0 if _rip is None else float(_rip)
        return (r / 100.0 + pen), -r / 100.0
    if _RUN_LIMITS["mode"] == "min_cogging":
        # Opt-in objective: the lowest no-load cogging torque, relative to the start design's
        # (absolute N*m when the start has none).  A missing value is never a good design.
        cog = _defined_cogging(m)
        if cog is None:
            pen += 1e6
            cog = 0.0
        ref = _defined_cogging(base) if isinstance(base, dict) else None
        # A start design with almost no cogging must not blow the normalised term past the penalties (a design that
        # breaks a hard limit then beat a feasible one): the scale never drops below _COG_SCALE_FLOOR_NM.
        scale = max(ref, _COG_SCALE_FLOOR_NM) if ref is not None and ref > 0.0 else 1.0
        # Cogging is an EXTRA objective BESIDE the torque / efficiency ranking, never instead of
        # it (owner 2026-11-22): the legacy product ranking (efficiency and torque per mass
        # relative to the start design, the same F as the default fallback) stays in the cost.
        eff = max(float(m.get("efficiency", 0.0) or 0.0), 1e-6)
        td = max(float(m.get("torque_per_mass_Nm_kg", 0.0) or 0.0), 1e-6)
        eff0 = max(float(base.get("efficiency", 1.0) or 1.0), 1e-6) if isinstance(base, dict) else 1.0
        td0 = max(float(base.get("torque_per_mass_Nm_kg", 1.0) or 1.0), 1e-6) if isinstance(base, dict) else 1.0
        F = ((eff / eff0) ** w_eff) * ((td / td0) ** w_td)
        return (-F + cog / scale + pen), F - cog / scale
    bl = base.get("_bline") if isinstance(base, dict) else None
    if bl:
        td  = float(m.get("torque_per_mass_Nm_kg", 0.0) or 0.0)
        eff = float(m.get("efficiency", 0.0) or 0.0)
        score = bl["w_td"] * (td - bl["td_a"]) + bl["w_eff"] * (eff - bl["eff_a"])
        F = score / (bl.get("norm", 1.0) or 1.0)     # true perpendicular distance
        return (-F + pen), F
    eff  = max(float(m.get("efficiency", 0.0) or 0.0), 1e-6)
    td   = max(float(m.get("torque_per_mass_Nm_kg", 0.0) or 0.0), 1e-6)
    eff0 = max(float(base.get("efficiency", 1.0) or 1.0), 1e-6)
    td0  = max(float(base.get("torque_per_mass_Nm_kg", 1.0) or 1.0), 1e-6)
    F    = ((eff / eff0) ** w_eff) * ((td / td0) ** w_td)
    return (-F + pen), F


def _standard_quality(out: Dict[str, Any]) -> tuple[bool, str]:
    """A successful coarse FEM eval is never a final-quality result."""
    if not isinstance(out, dict) or not out.get("ok") or not _eval_healthy(out):
        return False, str(out.get("error") if isinstance(out, dict)
                          else "FEM evaluation failed")
    r = out.get("res") or {}
    if r.get("nonlinear_converged") is not True:
        return False, "nonlinear convergence is unconfirmed"
    sampled, why = _final_sampling(r)
    if not sampled:
        return False, why
    # A coupled-eddy result must be SETTLED to certify — the same rule the
    # Sweep Apply check and the on-demand re-check apply (owner 2026-09-24:
    # the winner validation used to certify a capped cold baseline A).
    # refine_proc reports True for a run with no coupled-eddy march.
    if r.get("eddy_settled") is not True:
        return False, ("coupled-eddy result is not settled (residual %s of "
                       "the settled solid loss, tol %s)"
                       % (r.get("eddy_settle_residual"),
                          r.get("eddy_settle_tol")))
    # Not a steady state (Br still moving in the reported period) or the
    # experimental demag shortcut: never a certified final result (second
    # Codex review 2026-10-03).
    if r.get("steady_state") is False:
        return False, ("the reported period is not a steady state (%s)"
                       % (r.get("steady_state_note") or "demag transient"))
    if r.get("qualified") is False or r.get("tdm_experimental"):
        return False, "experimental (not qualified) eddy result"
    return True, ""


def _final_feasibility(res: Dict[str, Any]) -> tuple[bool, str]:
    """Acceptance gate of a FINAL design: a penalty guides the search, it never certifies.  The torque ripple must be
    defined, a run that measures cogging needs a finite valid measurement, and no hard limit of the run may be broken."""
    if (res.get("fast2d_profile") or {}).get("search_applied") is True:
        return False, "a search estimate cannot establish final hard limits"
    if _defined_ripple_pct(res) is None:
        return False, "undefined torque ripple"
    if _cogging_on() and _defined_cogging(res) is None:
        return False, ("no valid no-load cogging measurement (%s)"
                       % (res.get("cogging_error") or "missing"))
    broken = _limit_breaches(res)
    if broken:
        return False, "hard limit violated: " + "; ".join(
            "%s %s (%s %.6g%s)" % (b["key"], "missing" if b["value"] is None else "%.6g" % b["value"],
                                   "min" if b["below"] else "max", b["limit"],
                                   "; not proven, " + b["note"] if b.get("note") else "") for b in broken)
    return True, ""


def _point_as_metrics(pt: Dict[str, Any]) -> Dict[str, Any]:
    """The objective and hard-limit fields retained on each preliminary chart point."""
    return {"torque_per_mass_Nm_kg": pt.get("td"),
            **({"fast2d_profile": pt["fast2d_profile"]} if "fast2d_profile" in pt else {}),
            "efficiency": pt.get("eff"), "T_ripple_pct": pt.get("ripple"),
            "V_peak": pt.get("v_peak"), "THD_LL_pct": pt.get("thd"),
            # Without these two a limit on current density or line voltage read "missing" on EVERY cloud point, so the
            # shortlist could not tell a feasible design from a broken one.
            "J_coil_A_per_mm2": pt.get("j_coil"), "V_line_peak_V": pt.get("v_line_peak"),
            **({"cogging_pp_Nm": pt.get("cogging_pp")} if "cogging_pp" in pt else {}),
            **({k: pt[k] for k in ("rotor_sf", "rotor_sf_note") if k in pt} if "rotor_sf" in pt else {}),
            **({"demag_share_pct": pt.get("demag_share_pct")} if "demag_share_pct" in pt else {})}


def _static_agreement(row: Dict[str, Any]) -> Dict[str, Any]:
    """Read native search state and screen without coercing absent fields."""
    value = row.get("res", row) if isinstance(row, dict) else {}
    if not isinstance(value, dict):
        value = {}
    profile = value.get("fast2d_profile") or {}
    if (value.get("fast2d_requested") is True
            and isinstance(profile, dict)
            and profile.get("profile") == _fast2d.PROFILE
            and profile.get("search_profile") == _fast2d.SEARCH_PROFILE
            and profile.get("search_applied") is False
            and profile.get("field_refusal")
            and value.get("fast2d_refusal") == profile.get("field_refusal")
            and value.get("field_method") == profile.get("field_method")
            and value.get("field_method") not in (None, "unknown", _fast2d.METHOD)):
        return {"all_required_true": True,
                "qualification": "ordinary_full_fallback",
                "field_method": value["field_method"]}
    state = value.get("static_demag_state") or {}
    screen = value.get("demag_static_screen") or {}
    settled = state.get("settled") is True
    agrees = state.get("screen_agrees") is True
    screened = screen.get("settled_static") is True
    # The coordinator's native demag solver owns this rule.  A legacy
    # element-wise tolerance (or missing provenance) must never certify a
    # candidate as settled.
    native_rule = state.get("rule") == "per_magnet_mean"
    try:
        from motor_ai_sim.simulation.time_periodic import DEMAG_SETTLE_TOL, demag_settled
        if (isinstance(state.get("per_magnet_mean_max"), bool) or
                isinstance(state.get("tolerance_br"), bool)):
            raise TypeError("native Br metric and tolerance must be numeric")
        mean_change = float(state["per_magnet_mean_max"])
        tolerance = float(state["tolerance_br"])
        native_tolerance = math.isfinite(tolerance) and tolerance == float(DEMAG_SETTLE_TOL)
        native_metric = math.isfinite(mean_change) and mean_change >= 0.0 and demag_settled(
            {"per_magnet_mean_max": mean_change}, tol=DEMAG_SETTLE_TOL)
    except (KeyError, TypeError, ValueError, OverflowError):
        mean_change, tolerance = None, state.get("tolerance_br")
        native_tolerance, native_metric = False, False
    return {"settled": settled, "screen_agrees": agrees,
            "screen_settled_static": screened,
            "native_rule": native_rule,
            "native_tolerance": native_tolerance,
            "per_magnet_mean_max": mean_change,
            "all_required_true": settled and agrees and screened and
                                 native_rule and native_tolerance and native_metric,
            "passes": state.get("passes"),
            "max_delta_br": state.get("max_delta_br"),
            "tolerance_br": tolerance,
            "rule": state.get("rule")}


def _finalize_standard_shortlist(
        *, points: list[Dict[str, Any]], best_x: Dict[str, float],
        best_metrics: Dict[str, Any], coarse_base: Dict[str, Any],
        base_x: Dict[str, float], base_current: float, bump_pct: float,
        evaluate, score, limit: int = 3,
        bump_current: Optional[float] = None,
        publish: Optional[Callable[[Dict[str, Any]], None]] = None
        ) -> Dict[str, Any]:
    """Re-solve baseline A/B and top-N preliminary designs at 6x quality.

    The shortlist is explicitly a *shortlist*, not a proof of a global 6x
    optimum.  Fail closed if either reference fails or if NO finalist passes;
    a finalist that fails its standard solve, or whose final numbers break a
    hard limit of the run (``_final_feasibility``), DROPS OUT (it is listed in
    ``failed`` with its reason) and the winner is chosen among the others
    (review 2026-09-24, item 5a: one failing finalist used to kill the run).

    ORDER (fix D): baseline A is solved ALONE first — it is the one solve that
    may have to start from the optimization run's state (or cold) and it then
    publishes a standard-resolution warm state; baseline B and every finalist
    are then solved IN PARALLEL, each continuing that state (measured m12
    wave of 4: 98 s against 4 × 62-67 s sequential).  Same solves, same
    inputs; only the order changed.  ``timings`` records the wall seconds.
    """
    import time as _t_fin
    from motor_ai_sim.workspace import (WorkspaceThreadPoolExecutor
                                        as _FinPool)

    def key(x, current):
        return (tuple(sorted((str(k), round(float(v), 9)) for k, v in x.items())),
                round(float(current), 9))

    def checked(x, current):
        try:
            out = evaluate(dict(x), float(current))
            good, why = _standard_quality(out)
        except Exception as exc:  # a failed final solve must never certify
            return None, str(exc)
        if not good:
            return None, why
        out = dict(out)
        out["overrides"] = dict(x)
        out["res"] = dict(out["res"], current_a=float(current))
        return out, ""

    timings: Dict[str, Any] = {}
    # Static agreement is a prerequisite for a bounded shortlist. It does
    # not establish coupled Optimization accuracy; final solves still decide.
    fast_search = _campaign_search_profile()
    effective_limit = max(1, int(limit))
    if fast_search:
        # A missing or disagreeing native ratchet/screen requires full cloud
        # validation; a labeled ordinary full fallback has its own full field.
        point_states = [_static_agreement(p) for p in points]
        best_state = _static_agreement({"res": best_metrics})
        timings["shortlist_static_agreement"] = {
            "all_points": point_states, "best": best_state,
            "all_required_true": (best_state["all_required_true"] and
                all(row["all_required_true"] for row in point_states)),
            "qualification": "native_static_agreement_required_for_bounded_shortlist",
        }
        # An upper bound including the best point. Duplicates are removed by
        # key(x, current) below; different currents of one geometry stay in.
        # Reduced-physics search ranks the whole cloud, but the full
        # Optimization preset starts with a bounded, deterministic window.
        # Ranked batches replenish the requested feasible full finalist count
        # when full ripple or another hard constraint rejects a candidate.
        timings["shortlist_rule"] = "max(8,ceil(N/4)), capped at N; extend for full constraints"
        timings["shortlist_bound"] = "full_optimization_ripple_constraints"
    initial = {"status": "failed", "reason": "", "sampling_purpose": _FINAL_PURPOSE,
               "shortlist_limit": int(effective_limit), "validated": [], "failed": [],
               "timings": timings}
    def _stopped() -> Optional[Dict[str, Any]]:
        # Stop means stop (2026-11-25: a cancelled run sat 5+ min in final_validation, six paid 6x solves for a result nobody
        # will read, holding the worker): no further final-quality solve is started once the run is cancelled.  The run ends
        # at once; its best stays as the preliminary one (``_publish_standard_final``).
        with _descent_lock:
            gone = bool(_descent_state.get("cancel"))
        return dict(initial, reason="run was cancelled", cancelled=True) if gone else None

    _early = _stopped()
    if _early is not None:
        return _early
    if fast_search and len(points) >= _POINTS_CAP:
        return dict(initial, reason="search point history reached its cap; ranked final validation is unproven")
    _t0 = _t_fin.monotonic()
    base_a, why = checked(base_x, base_current)
    timings["baseline_a_s"] = round(_t_fin.monotonic() - _t0, 1)
    if base_a is None:
        return dict(initial, reason="standard baseline A: " + why)
    bump_current = (float(bump_current) if bump_current is not None else
                    float(base_current) * (1.0 + float(bump_pct) / 100.0))

    candidates = []
    best_current = best_metrics.get("current_a") or base_current
    if fast_search:
        try:
            best_cost = float(score(best_metrics, coarse_base)[0])
            if not math.isfinite(best_cost):
                best_cost = float("inf")
        except (TypeError, ValueError, OverflowError):
            best_cost = float("inf")
    else:
        best_cost = float("-inf")
    candidates.append((best_cost, dict(best_x), float(best_current)))
    for pt in points:
        if pt.get("kind") == "baseline_bump" or (not fast_search and not pt.get("overrides")):
            continue
        current = pt.get("current_a")
        if current is None:
            if fast_search:
                return dict(initial, reason="search candidate has no solved current; full final validation cannot reproduce it")
            continue
        if fast_search:
            try:
                if not math.isfinite(float(current)):
                    raise ValueError("non-finite current")
            except (TypeError, ValueError, OverflowError):
                return dict(initial, reason="search candidate has an invalid solved current; full final validation cannot reproduce it")
        try:
            coarse_cost, _ = score(_point_as_metrics(pt), coarse_base)
            if math.isfinite(float(coarse_cost)):
                candidates.append((float(coarse_cost), dict(pt.get("overrides") or {}),
                                   float(current)))
        except (TypeError, ValueError, OverflowError):
            if not fast_search:
                continue
        if fast_search and (not candidates or candidates[-1][1] != (pt.get("overrides") or {})
                            or candidates[-1][2] != float(current)):
            # A missing approximate loss or metric cannot eliminate a
            # candidate whose coupled full-preset result might be best.
            candidates.append((float("inf"), dict(pt.get("overrides") or {}), float(current)))
    candidates.sort(key=lambda row: row[0])
    ranked = []
    seen = set()
    for _, x, current in candidates:
        k = key(x, current)
        if k not in seen:
            ranked.append((x, current))
            seen.add(k)
        if not fast_search and len(ranked) >= effective_limit:
            break
    if fast_search:
        effective_limit = (_fast2d.initial_shortlist_size(len(ranked))
                           if timings["shortlist_static_agreement"]["all_required_true"]
                           else len(ranked))
        timings["shortlist_bound"] = ("full_optimization_ripple_constraints"
                                     if effective_limit < len(ranked) else "all_ranked_candidates")
        initial["shortlist_limit"] = effective_limit
    shortlisted = ranked[:effective_limit]
    # Baseline A is a paid final-quality solve: plot it, but only AFTER the
    # shortlist is drawn from the coarse cloud, so it never competes as a
    # coarse candidate.
    if publish is not None:
        publish(base_a)

    # ── B and every finalist, in parallel, after A (fix D) ────────────────
    # Job 0 is baseline B; jobs 1.. are the finalists in shortlist order.  The
    # results are gathered by index, so the winner choice below does not
    # depend on which solve finished first.
    _early = _stopped()
    if _early is not None:
        return dict(_early, shortlist_count=len(shortlisted))
    jobs = [(dict(base_x), float(bump_current))] + [(dict(x), float(c))
                                                     for x, c in shortlisted]
    # AS MANY AT A TIME AS THE MEMORY HOLDS.  A final solve keeps one matrix factor per frame and takes two to three times the memory
    # of an evaluation of the search, on which the memory of a job is reserved.  Baseline A has just been solved alone at this very
    # resolution: its measured need decides.
    _need = base_a["res"].get("peak_rss_mb")
    n_want = max(1, min(len(jobs), _job_workers()))
    n_par = _fit_in_memory(n_want, _need)
    if n_par < n_want:
        log.info("final validation: %d solve(s) at a time instead of %d: one needs %.1f GB, %.1f GB are free",
                 n_par, n_want, float(_need) / 1024.0, float(_free_memory_mb() or 0.0) / 1024.0)
    timings["one_solve_mb"] = _need
    _t1 = _t_fin.monotonic()
    if n_par == 1:
        outs = [checked(x, c) for x, c in jobs]
    else:
        with _evals_together(n_par), _FinPool(max_workers=n_par) as _pool:
            outs = list(_pool.map(lambda xc: checked(xc[0], xc[1]), jobs))
    timings["parallel_wave_s"] = round(_t_fin.monotonic() - _t1, 1)
    timings["parallel_jobs"] = len(jobs)
    timings["parallel_workers"] = n_par
    base_b, why = outs[0]
    if base_b is None:
        return dict(initial, reason="standard baseline B: " + why,
                    shortlist_count=len(shortlisted))
    if publish is not None:
        publish(base_b)
    standard_base = dict(base_a["res"])
    # Preserve the run's objective mode: product-mode legacy runs still solve B
    # for provenance, but must not silently change their objective to a line.
    if coarse_base.get("_bline"):
        standard_base["_bline"] = _make_bline(standard_base, base_b["res"], bump_pct)

    validated = []
    failed = []
    for (x, current), (out, why) in zip(shortlisted, outs[1:]):
        if out is None:
            failed.append({"overrides": x, "current_a": current, "reason": why})
            continue
        feasible, why = _final_feasibility(out["res"])
        if not feasible:
            failed.append({"overrides": x, "current_a": current, "reason": why})
            continue
        cost, F = score(out["res"], standard_base)
        if not math.isfinite(float(cost)) or not math.isfinite(float(F)):
            failed.append({"overrides": x, "current_a": current,
                           "reason": "non-finite final objective"})
            continue
        validated.append({"x": x, "current_a": current, "res": out["res"],
                          "cost": float(cost), "F": float(F), "out": out})
    if failed:
        # A finalist that failed its standard solve drops out; it never
        # certifies anything and it is reported by name with its reason.
        log.warning("final validation: %d of %d finalist(s) DROPPED (%s)",
                    len(failed), len(shortlisted),
                    "; ".join("%s @ %.4g A: %s" % (f["overrides"], f["current_a"],
                                                    f["reason"]) for f in failed))
    # Reduced search cannot judge ripple or any hard constraint. Visit further
    # ranked batches until the initial count of feasible full candidates exists
    # or the cloud is exhausted. Ordinary campaigns keep their fixed shortlist.
    if fast_search and len(validated) < effective_limit:
        for bound in _fast2d.shortlist_batches(len(ranked), effective_limit):
            if bound <= len(shortlisted):
                continue
            _early = _stopped()
            if _early is not None:
                return dict(_early, failed=failed, shortlist_count=len(shortlisted))
            batch = ranked[len(shortlisted):bound]
            n_want = max(1, min(len(batch), _job_workers()))
            n_par = _fit_in_memory(n_want, _need)
            if n_par == 1:
                more = [checked(x, c) for x, c in batch]
            else:
                with _evals_together(n_par), _FinPool(max_workers=n_par) as _pool:
                    more = list(_pool.map(lambda xc: checked(xc[0], xc[1]), batch))
            shortlisted.extend(batch)
            timings["parallel_jobs"] += len(batch)
            for (x, current), (out, why) in zip(batch, more):
                if out is None:
                    failed.append({"overrides": x, "current_a": current, "reason": why})
                    continue
                feasible, why = _final_feasibility(out["res"])
                if not feasible:
                    failed.append({"overrides": x, "current_a": current, "reason": why})
                    continue
                cost, F = score(out["res"], standard_base)
                if not math.isfinite(float(cost)) or not math.isfinite(float(F)):
                    failed.append({"overrides": x, "current_a": current,
                                   "reason": "non-finite final objective"})
                    continue
                validated.append({"x": x, "current_a": current, "res": out["res"],
                                  "cost": float(cost), "F": float(F), "out": out})
            if len(validated) >= effective_limit:
                break
        timings["shortlist_extended_to"] = len(shortlisted)
    if not validated:
        return dict(initial, reason="no shortlisted design passed standard FEM and the final acceptance gate",
                    failed=failed, shortlist_count=len(shortlisted))
    validated.sort(key=lambda row: row["cost"])
    winner = validated[0]
    # THE START DESIGN TAKES PART.  It is solved at the same quality (baseline A) and it is what the run was asked to improve; a
    # shortlisted design the final numbers put below it used to be certified as "best".  On a tie the start stays: nothing is won.
    start_is_best = False
    if _final_feasibility(base_a["res"])[0]:
        cost0, F0 = score(base_a["res"], standard_base)
        if math.isfinite(float(cost0)) and math.isfinite(float(F0)) and float(cost0) <= winner["cost"]:
            start_is_best = True
            winner = {"x": dict(base_x), "current_a": float(base_current), "res": base_a["res"],
                      "cost": float(cost0), "F": float(F0), "out": base_a}
            log.info("final validation: no shortlisted design is better than the start design (cost %.6g against %.6g)",
                     float(cost0), validated[0]["cost"])
    return {"status": "certified", "reason": "", "sampling_purpose": _FINAL_PURPOSE, "start_is_best": start_is_best,
            "shortlist_limit": int(effective_limit), "shortlist_count": len(shortlisted),
            "validated": validated, "failed": failed, "winner": winner,
            "baseline": standard_base, "baseline_bump": base_b["res"],
            "shortlist_only": True, "timings": timings,
            "dropped_count": len(failed)}


def _publish_standard_final(result: Dict[str, Any], validation: Dict[str, Any],
                            points: list[Dict[str, Any]]) -> bool:
    """Publish a winner only after all standard-reference checks succeeded."""
    with _descent_lock:
        if _descent_state.get("cancel"):
            validation = {"status": "failed", "reason": "run was cancelled", "cancelled": True}
    public = {k: validation.get(k) for k in (
        "status", "reason", "sampling_purpose", "shortlist_limit",
        "shortlist_count", "shortlist_only", "timings")}
    if _campaign_search_profile() and isinstance(public.get("timings"), dict):
        public["timings"] = {k: v for k, v in public["timings"].items()
                             if k != "shortlist_static_agreement"}
    public["start_is_best"] = bool(validation.get("start_is_best"))     # no shortlisted design beat the start design
    public["validated_count"] = len(validation.get("validated") or [])
    # Finalists that failed their standard solve and DROPPED OUT (the run still
    # certifies from the others) — by name, with the reason, never silently.
    public["failed"] = validation.get("failed") or []
    public["dropped_count"] = len(public["failed"])
    result["screening_best"] = result.get("best")
    with _descent_lock:
        _stamp_src = dict(_descent_state)
    _stamped = _descent_solved_stamp(_stamp_src, points)
    if isinstance(_stamped, dict):
        result["mesh_preset"] = _stamped
    result["final_validation"] = public
    certified = validation.get("status") == "certified"
    if certified:
        winner = validation["winner"]
        best_state = {"x": dict(winner["x"]),
                      "overrides": {k: round(float(v), 4)
                                    for k, v in winner["x"].items()},
                      "metrics": _msum(winner["res"]),
                      "cost": round(winner["cost"], 6),
                      "F": round(winner["F"], 6)}
        result["best"] = best_state
        result["baseline"] = _msum(validation["baseline"])
        result["baseline_line"] = validation["baseline"].get("_bline")
        for candidate in validation["validated"]:
            _pub_pt(points, candidate["out"], "final_validation", F=candidate["F"])
        with _descent_lock:
            _descent_state.update(result=result, best=best_state,
                                  baseline=result["baseline"],
                                  baseline_line=result["baseline_line"],
                                  points=list(points), final_validation=public,
                                  final_validation_status="certified",
                                  apply_eligible=True)
    elif validation.get("cancelled"):
        # cancelled by the user: nothing was validated and nothing is wrong; the screening best stays as the PRELIMINARY one
        # (not apply-eligible, no error), exactly what a run that was cut before its final validation shows
        if _campaign_search_profile():
            result["best"] = None  # reduced search metrics are diagnostics only
        with _descent_lock:
            _descent_state.update(result=result, final_validation=public,
                                  **({"best": None} if _campaign_search_profile() else {}),
                                  final_validation_status="preliminary",
                                  apply_eligible=False, error=None)
    else:
        result["best"] = None
        with _descent_lock:
            _descent_state.update(result=result, best=None,
                                  final_validation=public,
                                  final_validation_status="failed",
                                  apply_eligible=False,
                                  error="final 6x FEM validation failed: " +
                                  str(validation.get("reason") or "unknown error"))
    return certified


def _search_grid(unit: Any) -> float:
    """The grid of a searched value (owner 2026-11-16): 0.1 for a distance in mm, 0.01 for a number without a unit; none otherwise.
    Only the distances had one, so a search ended on a magnet fill of 0.7796511309269115."""
    return {"mm": 0.1, "": 0.01}.get(str(unit or "").strip().lower(), 0.0)


def _grid_value(v: Dict[str, Any], x: float) -> float:
    """``x`` as a search may use it for the variable ``v``: inside its window AND on its grid (whole numbers for a count,
    ``quant`` otherwise: ``_search_grid``).

    Clamping first and rounding afterwards left the window: 0.15 mm, the smallest corner radius that can be made, became
    0.1, and a bound off the grid was passed by up to half a step.  A window without a grid value keeps the clamped one."""
    lo = float(v["lo"])
    hi = float(v["hi"]) if v.get("hi") is not None else math.inf
    x = min(hi, max(lo, float(x)))
    is_int = bool(v.get("is_int"))
    q = 1.0 if is_int else float(v.get("quant") or 0.0)
    if q <= 0.0:
        return x
    n, eps = round(x / q), 1e-9
    if n * q > hi + eps:
        n = math.floor(hi / q + eps)
    elif n * q < lo - eps:
        n = math.ceil(lo / q - eps)
    y = round(n * q, 9)
    return y if is_int or lo - eps <= y <= hi + eps else x


def _start_design(specs, geo: Dict[str, Any]) -> Dict[str, float]:
    """The start design of a search = the LOADED machine: its own values, not their neighbours on the 0.1 mm grid.

    The baseline point and the line A-B stand for the design the run is asked to improve.  Rounded, 0.35 mm of wire height
    became 0.3 mm (a seventh of the copper), and every candidate was judged against a machine nobody has.  Only a value
    outside its window is moved to the nearest one the search may use, and that is published (``range_events``)."""
    x: Dict[str, float] = {}
    moved = []
    for v in specs:
        nm, own = v["name"], geo.get(v["name"])
        val = float(own) if isinstance(own, (int, float)) and not isinstance(own, bool) else None
        hi = float(v["hi"]) if v.get("hi") is not None else math.inf
        if val is not None and float(v["lo"]) - 1e-9 <= val <= hi + 1e-9:
            x[nm] = val
            continue
        x[nm] = _grid_value(v, float(v["lo"]) if val is None else val)
        moved.append({"iter": 0, "name": nm, "side": "start", "from": val, "to": round(x[nm], 6)})
    if moved:
        log.warning("search start differs from the loaded machine: %s",
                    ", ".join("%s %s -> %g" % (m["name"], m["from"], m["to"]) for m in moved))
        with _descent_lock:
            _descent_state.setdefault("range_events", []).extend(moved)
    return x


def _boundary_flags(specs, best_x, margin=0.05):
    """Variables whose optimum landed within `margin` of a window edge → the true
    optimum is probably OUTSIDE the ±deviation window.  at_hard_limit = the window
    is already at the schema's physical min/max (a real limit, not a too-narrow
    window).  Drives the box-walking stop condition (server-side)."""
    out = []
    for v in specs:
        nm = v["name"]; lo = float(v["lo"]); hi = float(v["hi"])
        x = best_x.get(nm)
        if x is None:
            continue
        x = float(x); w = hi - lo
        if w <= 0:
            continue
        m = margin * w
        pinned = "high" if x >= hi - m else ("low" if x <= lo + m else None)
        if not pinned:
            continue
        hlo = v.get("hard_lo"); hhi = v.get("hard_hi")
        at_hard = ((pinned == "high" and hhi is not None and hi >= float(hhi) - 1e-9) or
                   (pinned == "low"  and hlo is not None and lo <= float(hlo) + 1e-9))
        out.append({"name": nm, "value": x, "min": lo, "max": hi,
                    "pinned": pinned, "at_hard_limit": bool(at_hard)})
    return out


def _recenter_specs(specs, best_x):
    """Slide each variable's window to be centred on the optimum, keeping its width
    (±deviation) constant, clamped to the schema's physical min/max.  This is the
    box-walking step: the window walks toward the optimum without growing."""
    out = []
    for v in specs:
        nm = v["name"]; lo = float(v["lo"]); hi = float(v["hi"])
        nv = dict(v); x = best_x.get(nm); d = (hi - lo) / 2.0
        if x is not None and d > 0:
            x = float(x); nlo, nhi = x - d, x + d
            hlo = v.get("hard_lo"); hhi = v.get("hard_hi")
            if hlo is not None:
                nlo = max(float(hlo), nlo)
            if hhi is not None:
                nhi = min(float(hhi), nhi)
            if nhi > nlo:
                nv["lo"] = nlo; nv["hi"] = nhi
        out.append(nv)
    return out


def _mtpa_settings(on, *, pole_copy, torque_filter, end_winding, rotor_eddy,
                   gap_layers, structured_gap, airgap_macro, iron_template,
                   geo_mesh, op) -> Optional[Dict[str, Any]]:
    """The run's eval switches for the MTPA pre-sweep, or None (= the eval
    defaults, the behaviour before ``mtpa_run_settings`` existed)."""
    if not on:
        return None
    return {"pole_copy": pole_copy, "torque_filter": torque_filter,
            "end_winding_factor": end_winding, "rotor_eddy": rotor_eddy,
            "gap_layers": gap_layers, "structured_gap": structured_gap,
            "airgap_macro": airgap_macro, "iron_template": iron_template,
            "geo_mesh": geo_mesh,
            "rpm": (float(op.get("rpm")) if op.get("rpm") else None)}


def _mtpa_gamma_sweep(geom, ref_I, steps, coil_temp, mesh_size, min_size, n_sectors,
                      lo=-50.0, hi=50.0, step=10.0, element_order=2,
                      run_settings: Optional[Dict[str, Any]] = None):
    """Find the load angle γ that MAXIMISES torque (MTPA) for ONE geometry at a
    reference current — a coarse PARALLEL sweep + parabolic refine.  Run once
    before the geometry search so the whole optimization uses the best phase.

    SYMMETRIC by default.  The sweep used to stop at γ = 0 ([-50, 0], step 5):
    right for the 40 mm machine whose MTPA sat negative, but on the Ø200
    12s/10p (user's hand-found γ ≈ +16°) the peak landed ON the edge and the
    whole run was pinned to γ = 0.0 (perp_free_200_20260904, 2026-09-04).
    Same 11 evals, one parallel wave: [-50, 50] at 10° plus the parabolic
    refine resolves the peak to ~1° on a cosine-shaped T(γ).

    ``run_settings`` (opt-in, ``DescentRequest.mtpa_run_settings``): the run's
    own eval switches (rotor eddy, structured / harmonic gap, gap layers, k_end,
    speed ...) passed to every angle, so γ is chosen on the same solve the
    search then uses.  ``None`` = the eval defaults, exactly as before."""
    from motor_ai_sim.workspace import (WorkspaceThreadPoolExecutor
                                        as ThreadPoolExecutor)
    cand = [round(lo + i * step, 1) for i in range(int(round((hi - lo) / step)) + 1)]

    def _one(gc):
        o = _subprocess_eval(geom, ref_I, steps, coil_temp, n_periods=1.0,
                             gamma_deg=float(gc), mesh_size_mm=mesh_size,
                             min_size_mm=min_size, n_sectors=n_sectors,
                             element_order=element_order, owner="descent",
                             sampling_purpose="optimization", **(run_settings or {}))
        return (float(gc), float(o["res"].get("T_em_Nm", 0.0) or 0.0)) if o.get("ok") else None

    with _evals_together(min(len(cand), _job_workers())), ThreadPoolExecutor(max_workers=_job_workers()) as ex:
        pts = [p for p in ex.map(_one, cand) if p]
    if not pts:
        return None
    pts.sort(key=lambda p: p[0])
    bi = max(range(len(pts)), key=lambda i: pts[i][1])
    gb = pts[bi][0]
    if bi == 0 or bi == len(pts) - 1:
        # An edge peak is a sweep that was too narrow, not an answer — say so,
        # because every candidate of the run inherits this γ.
        log.warning("MTPA sweep: torque peak sits at the sweep EDGE γ = %.1f° "
                    "(range %.0f..%.0f) — widen the sweep; the run will use it as is",
                    gb, lo, hi)
    if 0 < bi < len(pts) - 1:                       # parabolic refine around the peak
        (_, y0), (_, y1), (_, y2) = pts[bi - 1], pts[bi], pts[bi + 1]
        denom = (y0 - 2.0 * y1 + y2)
        if abs(denom) > 1e-9:
            h = pts[bi][0] - pts[bi - 1][0]
            gb = pts[bi][0] + 0.5 * h * (y0 - y2) / denom
    return round(min(hi, max(lo, float(gb))), 1)


@_optimizer_job("descent")
@_run_coil_worker(_descent_rec)
def _descent_worker(var_specs, op, ripple_max, w_eff, w_td, lam,
                    steps, coil_temp, mesh_size, min_size, max_iters, run_id,
                    n_sectors=-1, v_peak_limit=1e9, target_torque=0.0,
                    optimize_gamma=True, auto_expand=False, max_rounds=1,
                    boundary_margin=0.05, surrogate_seed=False, pole_copy=None,
                  torque_filter=False, end_winding=0.0, rotor_eddy=True,
                  gap_layers=None, objective="baseline_line",
                  current_bump_pct=10.0, structured_gap=False, airgap_macro=False,
                  iron_template=True, geo_mesh=True, element_order=2,
                  mtpa_run_settings=False) -> None:
    # NOTE: server-side box-walking (auto_expand) is implemented for CMA-ES only;
    # the gradient path runs a single round, then the UI flags boundary variables
    # for a manual one-click continue.
    from concurrent.futures import as_completed
    from motor_ai_sim.workspace import (WorkspaceThreadPoolExecutor
                                        as ThreadPoolExecutor)
    _eval_log.set_objective(str(objective))
    _eval_log.set_limits(ripple_max_pct=ripple_max, v_peak_limit_v=v_peak_limit)
    try:
        cfg = get_config()
        geo0 = dict(cfg.get("geometry", {}))
        I   = float(op.get("current_a", 85.0))
        g   = float(op.get("gamma_deg", 0.0))
        _spec_by = {v["name"]: v for v in var_specs}
        for v in var_specs:                      # remember the ORIGINAL window —
            v["lo0"] = float(v["lo"])            # auto-expand growth caps + events
            v["hi0"] = float(v["hi"])
            v["span0"] = max(float(v["hi"]) - float(v["lo"]), 1e-12)

        def _fit(name, val):
            """Inside the window, on the grid (whole numbers; 0.1 mm)."""
            return _grid_value(_spec_by[name], val)

        x = _start_design(var_specs, geo0)

        _torque_tol = 0.02       # probe within ±2 % of target → accept, no 2nd solve
        warm = [I]               # warm-start probe current (last geometry's rated current)

        _cog_memo: Dict[tuple, Dict[str, Any]] = {}     # opt-in cogging: one no-load solve per geometry
        _cog_lock = threading.Lock()
        _sf_memo: Dict[tuple, Dict[str, Any]] = {}      # opt-in rotor mechanics: one rotor_stress solve per geometry
        _cog_kw = dict(mesh_size_mm=mesh_size, min_size_mm=min_size, n_sectors=n_sectors,
                       pole_copy=pole_copy, torque_filter=torque_filter,
                       end_winding_factor=end_winding, gap_layers=gap_layers,
                       structured_gap=structured_gap, airgap_macro=airgap_macro,
                       iron_template=iron_template, geo_mesh=geo_mesh, element_order=element_order)

        def _eval_at(d, cur, purpose="optimization"):
            n_steps, rows = _eval_resolution(purpose, steps, gap_layers, d)
            o = _subprocess_eval(d, cur, n_steps, coil_temp, n_periods=1.0,
                                 gamma_deg=g, mesh_size_mm=mesh_size,
                                 min_size_mm=min_size, n_sectors=n_sectors,
                                 pole_copy=pole_copy, torque_filter=torque_filter,
                                 end_winding_factor=end_winding, rotor_eddy=rotor_eddy,
                                 gap_layers=rows, structured_gap=structured_gap,
                                 airgap_macro=airgap_macro,
                                 iron_template=iron_template, geo_mesh=geo_mesh,
                                 element_order=element_order,
                                 # The run's own operating point, pinned for the
                                 # whole search: without it every eval solved at
                                 # the LIVE config's speed, so the result was
                                 # labeled with the request's rpm but solved at
                                 # whatever the Simulation tab said at eval time.
                                 rpm=(float(op.get("rpm")) if op.get("rpm") else None),
                                 owner="descent",
                                  sampling_purpose=purpose)
            if o.get("ok") and isinstance(o.get("res"), dict):
                o["res"]["current_a"] = float(cur)   # record solved current in best
            if isinstance(o, dict):
                o["overrides"] = dict(d)             # stamp design → chart click-to-apply
            return _attach_rotor_sf(_attach_cogging(o, d, _cog_memo, _cog_lock, dict(_cog_kw, gap_layers=rows)), d, _sf_memo, _cog_lock)

        def evalx(xx):
            # Target-torque: probe at the WARM-START current (the last geometry's
            # rated current).  Since CMA-ES candidates are similar, that probe almost
            # always lands inside the ±2 % torque band → ONE solve.  Only on a miss
            # do we rescale (T≈linear in I) and solve again, then warm-start the next.
            if target_torque and target_torque > 0:
                probe = warm[0]                      # snapshot ONCE: parallel evals share warm[],
                o1 = _eval_at(xx, probe)             # so T1 and I2 MUST use the same current, else
                if not o1.get("ok"):                 # the rescale lands at the wrong torque (race).
                    return o1
                T1 = float(o1["res"].get("T_em_Nm", 0.0) or 0.0)
                if T1 <= 1e-6:
                    return o1
                if abs(T1 - target_torque) <= _torque_tol * target_torque:
                    warm[0] = probe                  # this current works → next warm-start
                    return o1                        # already in band → skip 2nd solve
                # Cap RELATIVE to the probe, not at a fixed 400 A: the Ø200
                # machine runs its 500 kW point at 445 A, and a fixed cap
                # silently clamped every rescale below the operating point
                # (2026-09-05).  3× the probe is still a sane hang guard.
                I2 = min(3.0 * probe, max(2.0, probe * target_torque / T1))
                warm[0] = I2                          # warm-start the next probe
                return _eval_at(xx, I2)
            return _eval_at(xx, I)

        # MTPA: find the best load angle γ for the starting geometry FIRST, then
        # run the whole geometry search at that phase.
        if optimize_gamma:
            with _descent_lock:
                _descent_state["phase"] = "mtpa"
            _save_descent_state()
            _gm = _mtpa_gamma_sweep(x, I, steps, coil_temp, mesh_size, min_size, n_sectors,
                                    element_order=element_order,
                                    run_settings=_mtpa_settings(
                                        mtpa_run_settings, pole_copy=pole_copy,
                                        torque_filter=torque_filter, end_winding=end_winding,
                                        rotor_eddy=rotor_eddy, gap_layers=gap_layers,
                                        structured_gap=structured_gap, airgap_macro=airgap_macro,
                                        iron_template=iron_template, geo_mesh=geo_mesh, op=op))
            if _gm is not None:
                g = _gm
                with _descent_lock:
                    _descent_state["mtpa_gamma_deg"] = g

        with _descent_lock:
            _descent_state["phase"] = "baseline"
        _save_descent_state()
        n_evals = 0
        b = evalx(x); n_evals += 1
        if not b.get("ok"):
            _end_without_reference(f"baseline eval failed: {b.get('error')}")
            return
        base = b["res"]
        all_pts: List[Dict[str, Any]] = []   # every eval with metrics → a cloud point
        _pub_pt(all_pts, b, "baseline")
        # ── Baseline (current-only) line: a 2nd FEM sim of THIS geometry at
        #    I·(1+bump) gives point B; A–B sets the perpendicular-distance weights. ──
        if str(objective) == "baseline_line":
            # If point B cannot be measured there is NO baseline line, and
            # _descent_cost silently falls back to the legacy product objective
            # — the whole run then optimizes a different criterion than the one
            # requested (the standing rule is baseline_line only).  The auto and
            # screen workers abort loudly on exactly this; the descent workers
            # predate that fix and used to swallow it.
            bb = _eval_at(x, _bumped_current(base, I, current_bump_pct))
            n_evals += 1
            if not bb.get("ok"):
                _end_without_reference("baseline bump eval (point B) failed: %s — cannot build the baseline line, refusing "
                                       "to fall back to a different objective" % bb.get("error"))
                return
            base["_bline"] = _make_bline(base, bb["res"], current_bump_pct)
            # Point B is a fully paid-for eval with metrics; it belongs in
            # the cloud like any other (it used to be the ONE design every
            # run measured and never showed).
            _pub_pt(all_pts, bb, "baseline_bump")
            with _descent_lock:
                _descent_state["baseline_line"] = dict(base["_bline"])
                _eval_log.set_baseline_line(base["_bline"])
        cost0, F0 = _descent_cost(base, base, ripple_max, w_eff, w_td, lam, v_peak_limit)
        best = {"x": dict(x), "metrics": base, "cost": cost0, "F": F0}   # descent iterate
        # best_seen = the GLOBALLY lowest-cost design over ALL evaluations (not just
        # accepted iterates) — this is what the ⭐/Apply report, so a great gradient
        # probe is never thrown away.
        best_seen = {"x": dict(x), "metrics": base, "cost": cost0, "F": F0}

        def _consider(xx, out):
            if out and out.get("ok"):
                c, Fv = _descent_cost(out["res"], base, ripple_max, w_eff, w_td, lam, v_peak_limit)
                if c < best_seen["cost"] - 1e-9:
                    best_seen.update(x=dict(xx), metrics=out["res"], cost=c, F=Fv)

        def _best_state():
            return {"metrics": _msum(best_seen["metrics"]), "cost": round(best_seen["cost"], 5),
                    "F": round(best_seen["F"], 5), "x": dict(best_seen["x"])}

        def _expand_pinned(it_no: int) -> bool:
            """AUTO-EXPAND (per Vadim 2026-07-02): when the accepted iterate sits
            pinned at a window edge, GROW the window in that direction and keep
            optimizing — the user's range is a starting guess, not a wall.
            Growth per event = max(half the ORIGINAL span, 3 steps); the schema's
            physical min/max is never crossed; each side may grow at most 4× the
            original span per run (runaway guard).  Every extension is logged and
            published to the progress feed (range_events) + refreshes the live
            variables list, so the UI shows exactly what moved and where."""
            if not auto_expand:
                return False
            grew = False
            for v in var_specs:
                nm = v["name"]; lo = float(v["lo"]); hi = float(v["hi"])
                xv = best["x"].get(nm)
                if xv is None or hi <= lo:
                    continue
                xv = float(xv)
                m = max(boundary_margin * (hi - lo), float(v["step"]) * 1.001)
                inc = max(0.5 * v["span0"], 3.0 * float(v["step"]))
                ev = None
                if xv >= hi - m:                          # pinned at the TOP edge
                    new_hi = min(hi + inc, v["hi0"] + 4.0 * v["span0"])
                    if v.get("hard_hi") is not None:
                        new_hi = min(new_hi, float(v["hard_hi"]))
                    if new_hi > hi + 1e-12:
                        v["hi"] = new_hi
                        ev = {"side": "high", "from": round(hi, 6), "to": round(new_hi, 6)}
                elif xv <= lo + m:                        # pinned at the BOTTOM edge
                    new_lo = max(lo - inc, v["lo0"] - 4.0 * v["span0"])
                    if v.get("hard_lo") is not None:
                        new_lo = max(new_lo, float(v["hard_lo"]))
                    if new_lo < lo - 1e-12:
                        v["lo"] = new_lo
                        ev = {"side": "low", "from": round(lo, 6), "to": round(new_lo, 6)}
                if ev:
                    grew = True
                    ev.update(name=nm, value=round(xv, 6), iter=int(it_no))
                    log.info("descent AUTO-EXPAND: %s pinned %s at %.6g -> window %s "
                             "edge %.6g -> %.6g", nm, ev["side"], xv, ev["side"],
                             ev["from"], ev["to"])
                    with _descent_lock:
                        _descent_state.setdefault("range_events", []).append(dict(ev))
                        _descent_state["variables"] = [
                            {"name": s["name"], "lo": s["lo"], "hi": s["hi"],
                             "step": s["step"]} for s in var_specs]
            if grew:
                with _descent_lock:
                    _descent_state["boundary"] = _boundary_flags(
                        var_specs, best["x"], boundary_margin)
            return grew

        def _ramp_ripple(it_no: int) -> bool:
            """Gradient-path twin of the CMA continuation: when the search would
            otherwise converge but the incumbent still breaches the ripple gate,
            escalate λ and keep going (re-score the incumbent under the new λ)."""
            ev = _ripple_ramp_step(best["metrics"], ripple_max, it_no)
            if ev is None:
                return False
            best["cost"], best["F"] = _descent_cost(
                best["metrics"], base, ripple_max, w_eff, w_td, lam, v_peak_limit)
            # best_seen must be re-scored under the escalated λ too — it is what
            # the final result and ⭐/Apply report, and _consider compares fresh
            # candidates (scored at the NEW λ) against its cost.  Left at the
            # old-λ cost, a gate-breaching incumbent found cheap under λ=0.5
            # could never be displaced by a feasible design that beats it under
            # the ramped λ.  The CMA and screen workers already do this; the
            # gradient path was the one left out.
            best_seen["cost"], best_seen["F"] = _descent_cost(
                best_seen["metrics"], base, ripple_max, w_eff, w_td, lam,
                v_peak_limit)
            with _descent_lock:
                _descent_state.setdefault("range_events", []).append(dict(ev))
                _descent_state["best"] = _best_state()
            return True

        history = [{"iter": 0, **_msum(base), "cost": round(cost0, 5), "F": round(F0, 5),
                    "x": {k: round(float(v), 4) for k, v in x.items()}}]
        with _descent_lock:
            _descent_external[0] = False   # this process owns the flag now
            _descent_state.update(running=True, iter=0, max_iters=max_iters, phase="optimizing",
                                  n_evals=n_evals, baseline=_msum(base),
                                  best=_best_state(),
                                  current=_msum(base), history=list(history), error=None,
                                  grad={}, points=list(all_pts),
                                  variables=[{"name": v["name"], "lo": v["lo"],
                                              "hi": v["hi"], "step": v["step"]}
                                             for v in var_specs])

        lr = 3.0                       # step multiplier (in units of each var's step)
        for it in range(1, int(max_iters) + 1):
            with _descent_lock:
                if _descent_state["cancel"]:
                    break

            # ── central finite-difference gradient (parallel) ───────────────
            grad: Dict[str, float] = {}
            futs = {}
            with _evals_together(min(2 * len(var_specs), _job_workers())), \
                    ThreadPoolExecutor(max_workers=_job_workers()) as ex:
                for v in var_specs:
                    for sign in (+1, -1):
                        xx = dict(best["x"])
                        xx[v["name"]] = _fit(v["name"], xx[v["name"]] + sign * v["step"])
                        futs[ex.submit(evalx, xx)] = (v["name"], sign, xx)
                outs: Dict[Any, Any] = {}
                for fut in as_completed(futs):
                    nm, sg, pxx = futs[fut]
                    out = fut.result()
                    outs[(nm, sg)] = out
                    n_evals += 1
                    _consider(pxx, out)                   # track global best
                    _pub_pt(all_pts, out, "grad")         # publish per-eval (real-time chart)
                    with _descent_lock:
                        _descent_state["n_evals"] = n_evals
                        _descent_state["points"] = list(all_pts)
                        _descent_state["best"] = _best_state()
            with _descent_lock:
                if _descent_state["cancel"]:
                    break

            for v in var_specs:
                op_p = outs.get((v["name"], +1)); op_m = outs.get((v["name"], -1))
                if op_p and op_p.get("ok") and op_m and op_m.get("ok"):
                    c_p, _ = _descent_cost(op_p["res"], base, ripple_max, w_eff, w_td, lam, v_peak_limit)
                    c_m, _ = _descent_cost(op_m["res"], base, ripple_max, w_eff, w_td, lam, v_peak_limit)
                    grad[v["name"]] = (c_p - c_m) / 2.0
                else:
                    grad[v["name"]] = 0.0

            with _descent_lock:
                _descent_state["grad"] = {k: round(float(gv), 6) for k, gv in grad.items()}

            gmax = max((abs(gv) for gv in grad.values()), default=0.0)
            if gmax < 1e-9:
                # Flat gradient: pinned variables produce a zero component (both
                # probes clamp onto the same edge point) — if that's the cause,
                # auto-expand the window and keep going; else truly converged.
                if _expand_pinned(it) or _ramp_ripple(it):
                    lr = max(lr, 3.0)
                    continue
                break                  # flat → converged

            # ── backtracking line search downhill along the unit gradient ───
            improved = False
            for trial in range(6):
                step_mult = lr * (0.5 ** trial)
                xx = dict(best["x"])
                for v in var_specs:
                    d = -grad[v["name"]] / gmax           # normalised component
                    xx[v["name"]] = _fit(v["name"],
                                         best["x"][v["name"]] + d * step_mult * v["step"])
                out = evalx(xx); n_evals += 1
                _consider(xx, out)                        # track global best
                _pub_pt(all_pts, out, "line")
                with _descent_lock:
                    _descent_state["n_evals"] = n_evals
                    _descent_state["points"] = list(all_pts)
                    _descent_state["best"] = _best_state()
                if out.get("ok"):
                    c_new, F_new = _descent_cost(out["res"], base, ripple_max, w_eff, w_td, lam, v_peak_limit)
                    if c_new < best["cost"] - 1e-6:
                        best = {"x": xx, "metrics": out["res"], "cost": c_new, "F": F_new}
                        history.append({"iter": it, **_msum(out["res"]),
                                        "cost": round(c_new, 5), "F": round(F_new, 5),
                                        "x": {k: round(float(v), 4) for k, v in xx.items()}})
                        improved = True
                        with _descent_lock:
                            _descent_state.update(
                                iter=it, n_evals=n_evals, history=list(history),
                                current=_msum(out["res"]), best=_best_state())
                        break
            if not improved:
                lr *= 0.5
                with _descent_lock:
                    _descent_state["iter"] = it
            # AUTO-EXPAND check EVERY iteration (improved or not): the iterate
            # may sit pinned at a window edge — the common case is pinned from
            # the very BASELINE (config value clamped into a too-narrow window),
            # where nothing ever "improves" because every move clamps back onto
            # the same edge point.  Widen right away so the NEXT gradient can
            # cross; only declare convergence when the step has collapsed AND
            # nothing was pinned/extendable.
            if _expand_pinned(it):
                lr = max(lr, 3.0)      # fresh territory → restore the step size
            elif (not improved) and lr < 0.05:
                if _ramp_ripple(it):   # converged geometry-wise but ripple over gate
                    lr = max(lr, 3.0)  #   → tighten the penalty and keep going
                else:
                    break              # step too small, nothing pinned → converged

        with _descent_lock:
            _descent_state["phase"] = "final_validation"
        _save_descent_state()
        validation = _finalize_standard_shortlist(
            points=all_pts, best_x=best_seen["x"], best_metrics=best_seen["metrics"],
            coarse_base=base, base_x=x,
            base_current=float(base.get("current_a") or I),
            bump_pct=current_bump_pct,
            bump_current=_bumped_current(base, I, current_bump_pct),
            evaluate=lambda d, cur: _eval_at(d, cur, _FINAL_PURPOSE),
            score=lambda m, b: _descent_cost(
                m, b, ripple_max, w_eff, w_td, lam, v_peak_limit),
            publish=lambda out: _pub_pt(all_pts, out, "final_baseline"))
        result = {"best": {"metrics": _msum(best_seen["metrics"]),
                           "cost": round(best_seen["cost"], 5),
                           "F": round(best_seen["F"], 5),
                           "overrides": {k: round(float(val), 4)
                                         for k, val in best_seen["x"].items()}},
                  "baseline": _msum(base), "history": list(history),
                  "n_evals": n_evals, "operating_point": op,
                  "ripple_max_pct": ripple_max,
                  "weights": {"w_eff": w_eff, "w_td": w_td, "lambda": lam},
                  "baseline_line": base.get("_bline")}
        with _descent_lock:
            _descent_state["boundary"] = _boundary_flags(var_specs, best_seen["x"],
                                                         boundary_margin)
        _publish_standard_final(result, validation, all_pts)
    except Exception as e:  # noqa: BLE001
        log.exception("descent failed")
        with _descent_lock:
            _descent_state["error"] = str(e)
    finally:
        with _descent_lock:
            _descent_state["running"] = False
            _descent_state["phase"] = "done"
            _final = dict(_descent_state)
        _save_descent_state()   # persist so the optimization survives a reload/restart
        _archive_descent_run(_final)     # …and survives the NEXT run (see the archive)


def _surrogate_seed_overrides(var_specs, ripple_max, min_n=20, cfg_fp: Optional[str] = None):
    """Bayesian warm-start: the geometry the RandomForest surrogate predicts best
    over current-convention accumulated evals (config/.opt_dataset.jsonl).  Returns {var: value}
    clamped to each variable's current window, or None if there isn't enough data.

    ``cfg_fp``: the machine of the run; only its own evaluations are learned from (the same rule as ``_auto_warm_start``).
    The history holds every machine optimised in this workspace: the torque cut below, 60 % of the largest torque in it, left
    only the biggest of them, and the start of a small machine was then its tooth and magnet width."""
    if _campaign_search_profile():
        # The shared surrogate gates its suggestions on fitted ripple. A
        # magnetostatic search estimate cannot establish that constraint.
        log.info("skipping ripple-constrained surrogate seed for fast2d search")
        return None
    try:
        from motor_ai_sim.optimization import surrogate as _surr
        recs = [r for r in _surr.load_dataset(_dataset_path()) if _fast2d.same_method(
            r, _campaign_fast2d(), search_profile=_campaign_search_profile())]
        if cfg_fp is not None:
            recs = [r for r in recs if str(r.get("cfg_fp") or "") == str(cfg_fp)]
        # New runs use the marked basis. Keep the historical all-unmarked warm
        # start until any current-convention evaluation exists in the history.
        convention = 1 if any(r.get("shaft_conv") == 1 for r in recs) else None
        recs, dropped = _surr.select_convention(recs, shaft_conv=convention)
        log.info("surrogate seed dropped_other_convention: %d", dropped)
        recs = _surr.filter_operating(recs)
        if len(recs) < int(min_n):
            return None
        bounds = {v["name"]: (float(v["lo"]), float(v["hi"])) for v in var_specs}
        sg = _surr.suggest(recs, bounds=bounds, n=1, ripple_max=float(ripple_max))
        if not sg.get("ok") or not sg.get("suggestions"):
            return None
        return sg["suggestions"][0].get("overrides") or None
    except Exception as _e:   # noqa: BLE001
        log.warning("surrogate seed unavailable: %s", _e)
        return None


@_optimizer_job("descent")
@_run_coil_worker(_descent_rec)
def _cmaes_worker(var_specs, op, ripple_max, w_eff, w_td, lam,
                  steps, coil_temp, mesh_size, min_size, max_iters, run_id,
                  n_sectors=-1, v_peak_limit=1e9, target_torque=0.0,
                  optimize_gamma=True, auto_expand=False, max_rounds=1,
                  boundary_margin=0.05, surrogate_seed=False, pole_copy=None,
                  torque_filter=False, end_winding=0.0, rotor_eddy=True,
                  gap_layers=None, objective="baseline_line",
                  current_bump_pct=10.0, structured_gap=False, airgap_macro=False,
                  iron_template=True, geo_mesh=True, element_order=2,
                  mtpa_run_settings=False) -> None:
    """Covariance-Matrix-Adaptation Evolution Strategy — derivative-free,
    noise-robust geometry search.  Same penalised cost as the gradient descent
    (−(eff/eff0)^w_eff·(td/td0)^w_td + λ·max(0, ripple−ripple_max)), evaluated on
    a POPULATION per generation (parallel FEM).  Variables are normalised to
    [0,1] so their very different physical scales don't bias the search.  Writes
    the SAME _descent_state the UI already renders (baseline/best/history/points)
    so the existing charts work unchanged."""
    from concurrent.futures import as_completed
    from motor_ai_sim.workspace import (WorkspaceThreadPoolExecutor
                                        as ThreadPoolExecutor)
    import numpy as np
    _eval_log.set_objective(str(objective))
    _eval_log.set_limits(ripple_max_pct=ripple_max, v_peak_limit_v=v_peak_limit)
    if surrogate_seed:
        _eval_log.set_stage(_eval_log.STAGE_SEEDED)
    try:
        import cma
    except Exception as e:  # noqa: BLE001
        with _descent_lock:
            _descent_state.update(error=f"cma package not installed: {e}", running=False)
        return
    try:
        cfg = get_config()
        geo0 = dict(cfg.get("geometry", {}))   # round-0 start; re-centred to best each round
        I = float(op.get("current_a", 85.0)); g = float(op.get("gamma_deg", 0.0))
        _torque_tol = 0.02       # probe within ±2 % of target → accept, no 2nd solve
        warm = [I]               # warm-start probe current (shared starting guess)

        _cog_memo: Dict[tuple, Dict[str, Any]] = {}     # opt-in cogging: one no-load solve per geometry
        _cog_lock = threading.Lock()
        _sf_memo: Dict[tuple, Dict[str, Any]] = {}      # opt-in rotor mechanics: one rotor_stress solve per geometry
        _cog_kw = dict(mesh_size_mm=mesh_size, min_size_mm=min_size, n_sectors=n_sectors,
                       pole_copy=pole_copy, torque_filter=torque_filter,
                       end_winding_factor=end_winding, gap_layers=gap_layers,
                       structured_gap=structured_gap, airgap_macro=airgap_macro,
                       iron_template=iron_template, geo_mesh=geo_mesh, element_order=element_order)

        def _eval_at(dd, cur, purpose="optimization"):
            n_steps, rows = _eval_resolution(purpose, steps, gap_layers, dd)
            o = _subprocess_eval(dd, cur, n_steps, coil_temp, n_periods=1.0,
                                 gamma_deg=g, mesh_size_mm=mesh_size,
                                 min_size_mm=min_size, n_sectors=n_sectors,
                                 pole_copy=pole_copy, torque_filter=torque_filter,
                                 end_winding_factor=end_winding, rotor_eddy=rotor_eddy,
                                 gap_layers=rows, structured_gap=structured_gap,
                                 airgap_macro=airgap_macro,
                                 iron_template=iron_template, geo_mesh=geo_mesh,
                                 element_order=element_order,
                                 # Pin the run's own speed — same reason as the
                                 # gradient worker above.
                                 rpm=(float(op.get("rpm")) if op.get("rpm") else None),
                                 owner="descent",
                                  sampling_purpose=purpose)
            # Stamp the SOLVED current onto the result so the best records the
            # operating point it was found at (target-torque solves for it) →
            # saving the design can persist current+γ for a reproducible sim.
            if o.get("ok") and isinstance(o.get("res"), dict):
                o["res"]["current_a"] = float(cur)
            if isinstance(o, dict):
                o["overrides"] = dict(dd)            # stamp design → chart click-to-apply
            return _attach_rotor_sf(_attach_cogging(o, dd, _cog_memo, _cog_lock, dict(_cog_kw, gap_layers=rows)), dd, _sf_memo, _cog_lock)

        def evalx(d):
            # Target-torque with warm-start + ±2 % band: probe at the warm-start
            # current (snapshot once — parallel evals share warm[]); a miss triggers a
            # rescale (T≈linear in I) + 2nd solve.
            if target_torque and target_torque > 0:
                probe = warm[0]
                o1 = _eval_at(d, probe)
                if not o1.get("ok"):
                    return o1
                T1 = float(o1["res"].get("T_em_Nm", 0.0) or 0.0)
                if T1 <= 1e-6:
                    return o1
                if abs(T1 - target_torque) <= _torque_tol * target_torque:
                    warm[0] = probe
                    return o1
                # Cap RELATIVE to the probe, not at a fixed 400 A: the Ø200
                # machine runs its 500 kW point at 445 A, and a fixed cap
                # silently clamped every rescale below the operating point
                # (2026-09-05).  3× the probe is still a sane hang guard.
                I2 = min(3.0 * probe, max(2.0, probe * target_torque / T1))
                warm[0] = I2
                return _eval_at(d, I2)
            return _eval_at(d, I)

        # ── Cross-round state (box-walking: re-centre the window + re-run) ───────
        best = None              # global best across all rounds
        base = None              # round-0 baseline = fixed F reference
        all_pts = []; history = []
        n_evals = 0; it_global = 0
        cur_specs = [dict(v) for v in var_specs]
        # Remember each variable's ORIGINAL window so the box-walk can GROW a
        # pinned side (bounded to 4× the original span), like the gradient path.
        for v in cur_specs:
            v["lo0"] = float(v["lo"]); v["hi0"] = float(v["hi"])
            v["span0"] = max(float(v["hi"]) - float(v["lo"]), 1e-9)
        rounds = max(1, int(max_rounds)) if auto_expand else 1
        boundary = []

        def _bstate():
            return {"metrics": _msum(best["metrics"]), "cost": round(best["cost"], 5),
                    "F": round(best["F"], 5), "x": dict(best["x"])}
        def _hrow(itg, m, c, F, xd):
            return {"iter": itg, **_msum(m), "cost": round(c, 5), "F": round(F, 5),
                    "x": {k: round(float(v), 4) for k, v in xd.items()}}

        for rnd in range(rounds):
            names = [v["name"] for v in cur_specs]
            lo = np.array([float(v["lo"]) for v in cur_specs])
            hi = np.array([float(v["hi"]) for v in cur_specs])
            span = np.maximum(hi - lo, 1e-9)

            def to_geom(xn, specs=cur_specs, lo=lo, span=span):
                phys = lo + np.clip(np.asarray(xn, float), 0.0, 1.0) * span
                return {v["name"]: _grid_value(v, float(phys[i])) for i, v in enumerate(specs)}

            if rnd == 0:
                x_start = _start_design(cur_specs, geo0)
                geo0 = {**geo0, **x_start}
            x0n = np.clip((np.array([float(geo0.get(nm, lo[i])) for i, nm in enumerate(names)]) - lo) / span, 0.0, 1.0)

            # Bayesian warm-start (surrogate seed): start round 0 from the geometry the
            # surrogate predicts best over all accumulated evals — a learned-good region
            # instead of the current design.  Silent fall-back to current geom if <20 evals.
            if surrogate_seed and rnd == 0:
                _seed_ov = _surrogate_seed_overrides(cur_specs, ripple_max, cfg_fp=_config_fingerprint())
                if _seed_ov:
                    x0n = np.clip((np.array([float(_seed_ov.get(nm, geo0.get(nm, lo[i])))
                                             for i, nm in enumerate(names)]) - lo) / span, 0.0, 1.0)
                    with _descent_lock:
                        _descent_state["seeded_from_surrogate"] = True

            if rnd == 0:
                # MTPA: optimize the load angle γ for the starting geometry FIRST.
                if optimize_gamma:
                    with _descent_lock:
                        _descent_state["phase"] = "mtpa"
                    _save_descent_state()
                    _gm = _mtpa_gamma_sweep(x_start, I, steps, coil_temp, mesh_size, min_size, n_sectors,
                                            element_order=element_order,
                                            run_settings=_mtpa_settings(
                                                mtpa_run_settings, pole_copy=pole_copy,
                                                torque_filter=torque_filter, end_winding=end_winding,
                                                rotor_eddy=rotor_eddy, gap_layers=gap_layers,
                                                structured_gap=structured_gap, airgap_macro=airgap_macro,
                                                iron_template=iron_template, geo_mesh=geo_mesh, op=op))
                    if _gm is not None:
                        g = _gm
                        with _descent_lock:
                            _descent_state["mtpa_gamma_deg"] = g
                with _descent_lock:
                    _descent_state["phase"] = "baseline"
                _save_descent_state()
                b = evalx(x_start); n_evals += 1
                if not b.get("ok"):
                    _end_without_reference(f"baseline eval failed: {b.get('error')}")
                    return
                base = b["res"]
                baseline_x = dict(x_start)
                _bb_pub: Optional[Dict[str, Any]] = None
                # ── Baseline (current-only) line: 2nd FEM sim of the START geometry
                #    at I·(1+bump) → point B; A–B fixes the perpendicular-distance
                #    weights for the whole search (kept across box-walking rounds). ──
                if str(objective) == "baseline_line":
                    # Same contract as the gradient worker above: no point B →
                    # no baseline line → _descent_cost would silently run the
                    # legacy product objective for the whole run.  Abort loudly
                    # instead (mirrors the auto/screen workers).
                    bb = _eval_at(x_start, _bumped_current(base, I, current_bump_pct))
                    n_evals += 1
                    if not bb.get("ok"):
                        _end_without_reference("baseline bump eval (point B) failed: %s — cannot build the baseline line, "
                                               "refusing to fall back to a different objective" % bb.get("error"))
                        return
                    base["_bline"] = _make_bline(base, bb["res"], current_bump_pct)
                    _bb_pub = bb          # published below, next to point A
                    with _descent_lock:
                        _descent_state["baseline_line"] = dict(base["_bline"])
                        _eval_log.set_baseline_line(base["_bline"])
                cost0, F0 = _descent_cost(base, base, ripple_max, w_eff, w_td, lam, v_peak_limit)
                best = {"x": dict(x_start), "metrics": base, "cost": cost0, "F": F0}
                history.append(_hrow(0, base, cost0, F0, best["x"]))
                _pub_pt(all_pts, b, "baseline")
                if _bb_pub is not None:
                    _pub_pt(all_pts, _bb_pub, "baseline_bump")

            with _descent_lock:
                _descent_external[0] = False   # this process owns the flag now
                _descent_state.update(running=True, iter=0, max_iters=max_iters, phase="optimizing",
                                      walk_round=rnd + 1, walk_rounds=rounds, n_evals=n_evals,
                                      baseline=_msum(base), best=_bstate(), current=_msum(best["metrics"]),
                                      history=list(history), error=None, grad={}, points=list(all_pts), boundary=[],
                                      variables=[{"name": v["name"], "lo": v["lo"], "hi": v["hi"],
                                                  "step": v["step"]} for v in cur_specs])

            # ONE variable: the library caps the step at a third of the range and cannot apply that cap in one dimension ("not yet
            # initialized (dimension needed)"): the search ended with that error, its solved points paid.  The walls hold without it.
            es = cma.CMAEvolutionStrategy(list(x0n), 0.25,
                                          {"bounds": [0.0, 1.0], "maxiter": int(max_iters),
                                           "verbose": -9, "seed": 12345,
                                           **({"maxstd": math.inf} if len(x0n) == 1 else {})})
            it_round = 0
            cancelled = False
            # Early stopping: end the round once the best cost stops improving for
            # _PATIENCE generations.  CMA-ES (especially surrogate-seeded) often
            # converges in 1-2 iters, so running the full max_iters just burns FEM
            # solves on no improvement.  max_iters stays the hard cap.
            #
            # 3 is right for an unconstrained search but impatient for a
            # CONSTRAINED one: with a ripple gate the penalty landscape is rugged
            # and CMA-ES can spend several generations finding a direction that
            # improves the objective WITHOUT breaching the gate.  A ripple<=5%
            # run stopped at generation 3 having sampled 36 points in 15
            # dimensions and reported "no improvement" — far too thin to believe.
            # Raise it with SB_DESCENT_PATIENCE for constrained runs.
            _PATIENCE = max(1, int(os.environ.get("SB_DESCENT_PATIENCE", "3") or 3))
            _stale = 0
            _prev_best = best["cost"]
            while not es.stop():
                with _descent_lock:
                    if _descent_state["cancel"]:
                        cancelled = True
                        break
                sols = es.ask()
                cost_by_i = {}
                with _evals_together(min(len(sols), _job_workers())), \
                        ThreadPoolExecutor(max_workers=_job_workers()) as ex:
                    futs = {ex.submit(evalx, to_geom(s)): i for i, s in enumerate(sols)}
                    for fut in as_completed(futs):
                        i = futs[fut]
                        out = fut.result()
                        n_evals += 1
                        if out and out.get("ok"):
                            c, Fv = _descent_cost(out["res"], base, ripple_max, w_eff, w_td, lam, v_peak_limit)
                            cost_by_i[i] = c
                            _pub_pt(all_pts, out, "cmaes")
                            if c < best["cost"] - 1e-9:
                                best = {"x": to_geom(sols[i]), "metrics": out["res"], "cost": c, "F": Fv}
                        else:
                            # GRADED fence, not a constant: a flat 1e6 makes an
                            # all-failed generation perfectly flat and CMA-ES
                            # reads flat fitness as convergence (tolfun) — the
                            # run dies "successfully" with the baseline as its
                            # answer.  Same fix the auto worker got; the slope
                            # is the normalized distance from the start point
                            # (the one design proven buildable), so a fenced
                            # generation still points back toward feasibility.
                            _dn = float(np.linalg.norm(np.asarray(sols[i], float)
                                                       - np.asarray(x0n, float)))
                            cost_by_i[i] = 1e6 * (1.0 + _dn)
                        # Publish per-EVAL so the objective-space chart fills in real time.
                        with _descent_lock:
                            _descent_state["n_evals"] = n_evals
                            _descent_state["points"] = list(all_pts)
                            _descent_state["best"] = _bstate()
                            _descent_state["current"] = _msum(best["metrics"])
                costs = [cost_by_i.get(i, 1e6) for i in range(len(sols))]
                es.tell(sols, costs)
                it_round += 1; it_global += 1
                history.append(_hrow(it_global, best["metrics"], best["cost"], best["F"], best["x"]))
                with _descent_lock:
                    _descent_state.update(iter=it_round, history=list(history))
                _save_descent_state()   # checkpoint each generation
                # Early stop: no meaningful improvement for _PATIENCE generations.
                _tol = max(1e-4, 1e-3 * abs(_prev_best))
                if best["cost"] < _prev_best - _tol:
                    _prev_best = best["cost"]; _stale = 0
                else:
                    _stale += 1
                    if _stale >= _PATIENCE:
                        log.info("descent: early stop at iter %d/%d (no improvement for %d gens)",
                                 it_round, max_iters, _PATIENCE)
                        with _descent_lock:
                            _descent_state["converged"] = True
                        break

            # Box-walking: did any variable end pinned at its window edge?
            boundary = _boundary_flags(cur_specs, best["x"], boundary_margin)
            with _descent_lock:
                _descent_state["boundary"] = boundary
            soft = [f for f in boundary if not f["at_hard_limit"]]

            # Ripple-penalty CONTINUATION: if the round's best still breaches the
            # ripple gate, escalate λ so the NEXT round feels stronger pressure —
            # and keep walking even if every variable already settled (the
            # constraint, not the window, decides when the search is done).
            ramp_ev = _ripple_ramp_step(best["metrics"], ripple_max, rnd + 1)
            if ramp_ev is not None:
                # Re-score the incumbent under the new λ so cross-round "< best"
                # comparisons stay consistent with the escalated cost.
                best["cost"], best["F"] = _descent_cost(
                    best["metrics"], base, ripple_max, w_eff, w_td, lam, v_peak_limit)
                with _descent_lock:
                    _descent_state.setdefault("range_events", []).append(dict(ramp_ev))
                    _descent_state["best"] = _bstate()

            # Stop only when nothing is pinned AND ripple is under the gate
            # (or the user disabled auto-continue / cancelled).
            if cancelled or not auto_expand or (not soft and ramp_ev is None):
                break

            # Re-centre the window on the optimum, then GROW any soft-pinned side
            # so the next round explores fresh territory instead of only sliding
            # (bounded to 4× the ORIGINAL span + the schema's physical limit).
            geo0 = dict(best["x"])
            _pin = {f["name"]: f["pinned"] for f in soft}
            _old_win = {v["name"]: (float(v["lo"]), float(v["hi"])) for v in cur_specs}
            cur_specs = _recenter_specs(cur_specs, best["x"])
            for v in cur_specs:
                side = _pin.get(v["name"])
                if not side:
                    continue
                inc = max(0.5 * v["span0"], 3.0 * float(v["step"]))
                if side == "high":
                    nhi = min(float(v["hi"]) + inc, v["hi0"] + 4.0 * v["span0"])
                    if v.get("hard_hi") is not None:
                        nhi = min(nhi, float(v["hard_hi"]))
                    v["hi"] = max(float(v["hi"]), nhi)
                else:                                  # pinned "low"
                    nlo = max(float(v["lo"]) - inc, v["lo0"] - 4.0 * v["span0"])
                    if v.get("hard_lo") is not None:
                        nlo = max(nlo, float(v["hard_lo"]))
                    v["lo"] = min(float(v["lo"]), nlo)
            # Publish moved/grown windows to the info feed (range_events) + refresh
            # the live variables list, so the UI shows exactly what moved.
            with _descent_lock:
                _descent_state["variables"] = [
                    {"name": v["name"], "lo": v["lo"], "hi": v["hi"], "step": v["step"]}
                    for v in cur_specs]
                for v in cur_specs:
                    o = _old_win.get(v["name"])
                    if o and (abs(o[0] - float(v["lo"])) > 1e-12
                              or abs(o[1] - float(v["hi"])) > 1e-12):
                        _grew = v["name"] in _pin
                        _descent_state.setdefault("range_events", []).append({
                            "iter": int(rnd + 1), "name": v["name"],
                            "side": "grow" if _grew else "walk",
                            "from": round(o[0], 6), "to": round(float(v["lo"]), 6),
                            "from_hi": round(o[1], 6), "to_hi": round(float(v["hi"]), 6),
                            "value": round(float(best["x"].get(v["name"], 0.0)), 6)})
                        log.info("CMA box-%s: %s window [%.6g, %.6g] -> [%.6g, %.6g]",
                                 "grow" if _grew else "walk", v["name"],
                                 o[0], o[1], float(v["lo"]), float(v["hi"]))

        with _descent_lock:
            _descent_state["phase"] = "final_validation"
        _save_descent_state()
        validation = _finalize_standard_shortlist(
            points=all_pts, best_x=best["x"], best_metrics=best["metrics"],
            coarse_base=base, base_x=baseline_x,
            base_current=float(base.get("current_a") or I),
            bump_pct=current_bump_pct,
            bump_current=_bumped_current(base, I, current_bump_pct),
            evaluate=lambda d, cur: _eval_at(d, cur, _FINAL_PURPOSE),
            score=lambda m, b: _descent_cost(
                m, b, ripple_max, w_eff, w_td, lam, v_peak_limit),
            publish=lambda out: _pub_pt(all_pts, out, "final_baseline"))
        result = {
                "best": {"x": best["x"],
                         "overrides": {k: round(float(v), 4) for k, v in best["x"].items()},
                         "metrics": _msum(best["metrics"]), "cost": round(best["cost"], 5),
                         "F": round(best["F"], 5)},
                "baseline": _msum(base), "history": list(history), "n_evals": n_evals,
                "operating_point": op, "ripple_max_pct": ripple_max,
                "weights": {"w_eff": w_eff, "w_td": w_td, "lambda": lam},
                "baseline_line": base.get("_bline"),
                "boundary": boundary, "walk_rounds": rounds,
                "algorithm": "cmaes"}
        _publish_standard_final(result, validation, all_pts)
    except Exception as e:  # noqa: BLE001
        log.exception("CMA-ES failed")
        with _descent_lock:
            _descent_state["error"] = str(e)
    finally:
        with _descent_lock:
            _descent_state["running"] = False
            _descent_state["phase"] = "done"
            _final = dict(_descent_state)
        _save_descent_state()   # persist so the optimization survives a reload/restart
        _archive_descent_run(_final)     # …and survives the NEXT run (see the archive)


def prepare_descent(req: DescentRequest) -> Dict[str, Any]:
    """Turn a DescentRequest into everything a descent run needs, with no web
    process and no side effect: the variable windows (schema bounds, whitelist,
    manufacturing floor, 0.1 mm grid, int steps), the clamped eval settings, the
    initial run state, the worker and its arguments, and the route's answer.

    Shared by ``descent_start`` and the headless runner
    (``motor_ai_sim.optimize_headless``), so both run the SAME assembly.
    ``dropped`` lists the requested variables that did not make it into
    ``var_specs`` and why (the route ignores it, as it always did; the runner
    refuses).  An empty ``var_specs`` is the caller's to refuse."""
    if req.run_settings is not None:
        _resolved = _resolve_run_settings(req.run_settings, "descent", req.magnet_temp_c)
        req = _apply_run_settings(req, _resolved)
        _preset_rec = _run_settings_stamp(req.run_settings, _resolved)
        req = req.model_copy(update={"magnet_temp_c": _effective_magnet_temp(req.magnet_temp_c, _resolved)})
    else:
        req, _preset_rec = _with_preset(req)
        if req.magnet_temp_c is not None:
            req = req.model_copy(update={"magnet_temp_c": _effective_magnet_temp(req.magnet_temp_c, None)})
    cfg = get_config()
    schema = cfg.get("geometry_schema", {})
    wl = cfg.get("sweep_whitelist", None)
    allowed = set(wl or [])

    # Build per-variable bounds + perturbation step.  Use the request bounds when
    # a real range is given, else fall back to the schema min/max; step from the
    # request, else schema step, else 5 % of the range.
    var_specs: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    for v in req.variables:
        _why_unused = _unused_key_reason(v.name)
        if _why_unused:
            dropped.append({"name": v.name, "reason": _why_unused})
            continue
        if allowed and v.name not in allowed:
            dropped.append({"name": v.name, "reason": "not in sweep_whitelist"})
            continue
        meta = schema.get(v.name, {})
        s_lo = float(meta.get("min", v.min))
        s_hi = float(meta.get("max", v.max))
        lo, hi = (float(v.min), float(v.max)) if float(v.max) > float(v.min) else (s_lo, s_hi)
        # Never let the soft search window exceed the schema's physical min/max:
        # the hard limit is the wall a re-centered (box-walking) ±deviation window
        # stops at, so a boundary-active variable can't walk into non-physical
        # geometry.  A variable that ends pinned AND its window == schema bound is a
        # genuine physical limit (the UI marks it red, no further continue).
        lo, hi = max(lo, s_lo), min(hi, s_hi)
        # manufacturing floor of the search (0.15 mm minimum fillet); a
        # variable whose current value is below it is left out, never moved
        from motor_ai_sim.optimization.manufacturing import apply_floor, optimizer_floor
        _x_cur = get_config().get("geometry", {}).get(v.name)
        lo, hi, _excl = apply_floor(
            v.name, lo, hi, float(_x_cur) if isinstance(_x_cur, (int, float))
            and not isinstance(_x_cur, bool) else None)
        if _excl:
            log.warning("descent: %s", _excl)
            dropped.append({"name": v.name, "reason": str(_excl)})
            continue
        if hi <= lo:
            dropped.append({"name": v.name, "reason": f"empty range [{lo}, {hi}]"})
            continue
        step = float(v.step) if float(v.step) > 0 else float(meta.get("step", 0) or 0)
        if step <= 0:
            step = max(1e-4, 0.05 * (hi - lo))
        is_int = str(meta.get("type", "float")) == "int"
        if is_int:
            step = max(1.0, round(step))
        # Manufacturable grid: the optimizer only ever evaluates (and returns) round values.
        quant = 0.0 if is_int else _search_grid(meta.get("unit"))
        var_specs.append({"name": v.name, "lo": lo, "hi": hi,
                          "step": step, "is_int": is_int,
                          # the wall a walking window stops at: the schema's minimum AND the manufacturing floor
                          # (a window that starts at 0.15 mm must not walk to a sharp corner)
                          "hard_lo": max(s_lo, optimizer_floor(v.name) or s_lo), "hard_hi": s_hi, "quant": quant})

    op = {"gamma_deg": float(req.operating_point.gamma_deg),
          "current_a": float(req.operating_point.current_a),
          "rpm": float(req.operating_point.rpm)}
    steps     = max(8, min(int(req.steps_per_period), 180))
    mesh_size, min_size, _mesh_clamped = _mesh_sizes(req, _preset_rec)
    max_iters = max(1, min(int(req.max_iters), 40))
    n_sectors = int(req.n_sectors)
    algo      = (req.algorithm or "cmaes").strip().lower()
    worker    = _cmaes_worker if algo == "cmaes" else _descent_worker
    # Rated-duty constraints (off when 0 / huge): target torque + peak-voltage cap.
    v_peak_limit  = float(req.v_peak_limit) if float(req.v_peak_limit) > 0 else 1e9
    target_torque = max(0.0, float(req.target_torque_nm))
    # Ripple / THD penalty weights: installed by begin_descent_state.
    _rp0 = max(0.0, float(req.ripple_penalty_lambda or 0.0))
    # THD penalty (CIANO FOC spec: clean line-to-line back-EMF; same pattern).
    _thd_lam = max(0.0, float(req.thd_penalty_lambda or 0.0))
    _thd_max = max(0.0, float(req.thd_max_pct or 5.0))
    # Box-walking (server-side auto-expand): re-centre the window + re-run until settled.
    auto_expand     = bool(req.auto_expand)
    max_rounds      = max(1, min(int(req.max_rounds), 20))
    boundary_margin = min(0.3, max(0.01, float(req.boundary_margin)))

    init_state = {"running": True, "iter": 0, "max_iters": max_iters,
                  **({"mesh_preset": _preset_rec} if _preset_rec else {}),
                               "n_evals": 0, "best": None, "current": None,
                               "history": [], "baseline": None, "baseline_line": None,
                                "result": None, "phase": "starting",
                                "final_validation_status": "preliminary",
                                "apply_eligible": False, "final_validation": None,
                               "points": [], "grad": {}, "mtpa_gamma_deg": None, "variables": [],
                               "boundary": [], "walk_round": 1, "converged": False,
                               "range_events": [],   # auto-expansions of pinned variables (info feed)
                               "seeded_from_surrogate": False,
                               # A fresh, user-started run was not interrupted by
                               # anything — clear whatever a previous crashed run
                               # left stamped here.
                               "interrupted_by_restart": None,
                               "walk_rounds": (max_rounds if auto_expand else 1),
                               # WHICH MACHINE (item 5c): the fingerprint with
                               # the run's own variables excluded, so a picked
                               # point can be re-checked on demand later and a
                               # foreign machine is refused.
                               "machine_fp_excl": sorted(s["name"] for s in var_specs),
                               "machine_fp": _config_fingerprint(
                                   tuple(sorted(s["name"] for s in var_specs))),
                               "operating_point": dict(op),
                               "rechecks": [],
                               # Eval parameters this run used — pinned to the result so applying
                               # a point can RESTORE them into the Simulation tab (else re-running
                               # the Sim at toggled settings won't reproduce the picked design).
                               "eval_params": {
                                   "steps_per_period": steps, "n_sectors": n_sectors,
                                   "gap_layers": _resolve_gap_layers(req.gap_layers)[0], "coil_temp_c": _sim_coil_temp_c(req.coil_temp_c),
                                   "pole_copy": req.pole_copy, "torque_filter": bool(req.torque_filter),
                                   "rotor_eddy": bool(req.rotor_eddy),
                                   "end_winding_factor": float(req.end_winding_factor),
                                   "structured_gap": bool(req.structured_gap),
                                   "airgap_macro": bool(req.airgap_macro),
                                   "iron_template": bool(getattr(req, "iron_template", True)),
                                   "geo_mesh": bool(getattr(req, "geo_mesh", True)),
                                   "element_order": int(getattr(req, "element_order", 2) or 2),
                                   # descent evals leave demag to the config;
                                   # record what that resolved to at launch
                                   "demag": _effective_demag(None),
                                   "mesh_size_mm": mesh_size, "min_size_mm": min_size},
                               "run_id": req.run_id, "error": None, "cancel": False}
    args = (var_specs, op, float(req.ripple_max_pct), float(req.w_eff),
              float(req.w_td), float(req.penalty_lambda), steps,
              _sim_coil_temp_c(req.coil_temp_c), mesh_size, min_size, max_iters, req.run_id,
              n_sectors, v_peak_limit, target_torque, bool(req.optimize_gamma),
              auto_expand, max_rounds, boundary_margin, bool(req.surrogate_seed),
              req.pole_copy, bool(req.torque_filter),
              float(req.end_winding_factor), bool(req.rotor_eddy),
              max(1.0, min(_resolve_gap_layers(req.gap_layers)[0], 8.0)),
              str(req.objective or "baseline_line"),
              max(0.0, min(float(req.current_bump_pct), 100.0)),
              bool(req.structured_gap), bool(req.airgap_macro))
    _obj = str(req.objective or "")
    if _campaign_fast2d(_request_fast2d(req)) and _obj in ("min_ripple", "min_cogging"):
        raise HTTPException(status_code=422, detail=(
            "fast2d search cannot rank a ripple or cogging objective; use full Optimization"))
    _lim = {"mode": (_obj if _obj in ("min_ripple", "min_cogging") else ""),
            "eff_min": float(req.efficiency_min_pct) / 100.0,
            "j_max": float(req.j_max_a_mm2), "vll_max": float(req.v_ll_peak_max_v)}
    _cog = ({"max": float(req.cogging_max_nm), "steps": int(req.cogging_steps_per_period)}
            if _obj == "min_cogging" or float(req.cogging_max_nm) > 0.0 else None)
    _mech = ({"sf_min": float(req.sf_min), "rpm": float(req.mech_rpm), "mesh_mm": float(req.mech_mesh_mm),
              **({"timeout_s": float(req.mech_timeout_s)} if float(req.mech_timeout_s) > 0.0 else {})}
             if float(req.sf_min) > 0.0 else None)
    _dmg = {"max_pct": float(req.demag_max_pct)} if float(req.demag_max_pct) > 0.0 else None
    if _dmg and not _effective_demag(None):
        raise HTTPException(status_code=422, detail="demag_max_pct needs the run's demagnetisation ON (the Simulation preset or simulation.demag): "
                                                    "without it no eval reports a demag share and every design would count as broken")
    kwargs = {"iron_template": bool(getattr(req, "iron_template", True)),
                "geo_mesh": bool(getattr(req, "geo_mesh", True)),
                "element_order": int(getattr(req, "element_order", 2) or 2)}
    # MAGNET TEMPERATURE of the run: the typed one rides to every eval of the campaign (context variable, see _OptimizerJob);
    # blank adds nothing.  The run record says requested / used / source either way.
    _mag_rec = _magnet_record(req.magnet_temp_c)
    init_state["magnet"] = _mag_rec
    init_state["eval_params"]["magnet"] = _mag_rec
    if req.magnet_temp_c is not None:
        kwargs["run_magnet_temp_c"] = float(req.magnet_temp_c)
    if req.mtpa_run_settings:          # absent unless asked: the default call is unchanged
        kwargs["mtpa_run_settings"] = True
    response = {"started": True, **({"mesh_preset": _preset_rec} if _preset_rec else {}), "algorithm": algo, "n_sectors": n_sectors,
            "target_torque_nm": target_torque, "v_peak_limit": v_peak_limit,
            "n_variables": len(var_specs), "max_iters": max_iters, "auto_expand": auto_expand,
            "max_rounds": (max_rounds if auto_expand else 1),
            "variables": [s["name"] for s in var_specs], "steps_per_period": steps,
            **({"mesh_clamped": _mesh_clamped} if _mesh_clamped else {}),
            **({"dropped": dropped} if dropped else {})}
    if _lim["mode"] or _lim["eff_min"] or _lim["j_max"] or _lim["vll_max"]:   # absent unless asked
        init_state["objective_limits"] = dict(_lim)
        response["objective_limits"] = dict(_lim)
    if _cog:                                                                     # absent unless asked
        init_state["cogging_limit"] = dict(_cog)
        response["cogging_limit"] = dict(_cog)
    if _mech:                                                                    # absent unless asked
        init_state["mech_limit"] = dict(_mech)
        response["mech_limit"] = dict(_mech)
    if _dmg:                                                                     # absent unless asked
        init_state["demag_limit"] = dict(_dmg)
        response["demag_limit"] = dict(_dmg)
    return {"var_specs": var_specs, "dropped": dropped, "worker": worker,
            "args": args, "kwargs": kwargs, "init_state": init_state,
            "ripple_pen0": _rp0, "thd_pen": (_thd_lam, _thd_max),
            "run_limits": _lim,
            **({"cogging_limit": _cog} if _cog else {}),
            **({"mech_limit": _mech} if _mech else {}),
            **({"demag_limit": _dmg} if _dmg else {}),
            "response": response}


def begin_descent_state(plan: Dict[str, Any]) -> None:
    """Install a prepared run (``prepare_descent``): its objective settings
    and the fresh ``_descent_state`` - exactly what ``descent_start``
    did inline before its worker thread starts."""
    # v0 is the INITIAL ripple weight; the box-walk ramp escalates "v" from it.
    _RIPPLE_PEN_LAM["v"] = plan["ripple_pen0"]
    _RIPPLE_PEN_LAM["v0"] = plan["ripple_pen0"]
    _THD_PEN["lam"], _THD_PEN["max"] = plan["thd_pen"]
    _RUN_LIMITS.update(plan.get("run_limits") or {"mode": "", "eff_min": 0.0, "j_max": 0.0, "vll_max": 0.0})
    _COG_LIMIT.update(plan.get("cogging_limit") or {"max": 0.0, "steps": 0})   # an older run's never stays
    _MECH_LIMIT.update({"timeout_s": 0.0, **(plan.get("mech_limit") or {"sf_min": 0.0, "rpm": 0.0, "mesh_mm": 1.0})})
    _DEMAG_LIMIT.update(plan.get("demag_limit") or {"max_pct": 0.0})
    with _descent_lock:
        _descent_external[0] = False   # this process owns the flag now
        for key in ("fast2d_intent", "fast2d_refusal", "fast2d_note"):
            _descent_state.pop(key, None)
        _descent_state.update(plan["init_state"])


@router.post("/descent/start")
def descent_start(req: DescentRequest):
    """Start a background geometry optimization (fixed current+rpm+γ).
    algorithm='cmaes' (default) → CMA-ES; 'gradient' → finite-diff descent."""
    _refuse_die_defining(req)          # before any state is touched (422)
    with _descent_lock:
        if _descent_state["running"]:
            raise HTTPException(status_code=409, detail="a descent is already running")
    _intent = _campaign_fast2d(_request_fast2d(req))
    _mode, _refusal = _campaign_choice(req)
    req = req.model_copy(update={"fast2d": _mode})
    plan = prepare_descent(req)
    plan["init_state"]["fast2d_requested"] = _mode
    if _intent:
        plan["init_state"]["fast2d_intent"] = True
    if _refusal:
        plan["init_state"].update(fast2d_refusal=_refusal, fast2d_note=_campaign_note(_refusal))
    elif _mode:
        plan["init_state"]["fast2d_note"] = _campaign_note(None)
    if not plan["var_specs"]:
        raise HTTPException(status_code=400,
                            detail="no whitelisted variables with a usable range to descend")
    begin_descent_state(plan)
    threading.Thread(
        target=_WSP.bind(_JOBS.as_job(           # Stage 3 + Stage 4: workspace + slot
            "optimizer.descent", priority=_JOBS.Priority.CAMPAIGN,
            run_id=req.run_id)(_bind_fast2d(_bind_run_settings(plan["worker"]), _mode))),
        args=plan["args"], kwargs=plan["kwargs"],
        daemon=True).start()
    return plan["response"]


@router.post("/descent/baseline")
def descent_baseline(req: BaselineRequest):
    """Two FEM sims of the CURRENT geometry — at I and I·(1+bump) — defining the
    'current-only' trade-off line A–B, so the objective-space chart can draw it
    BEFORE a full optimization.  Runs synchronously (2 evals); returns the line +
    auto-weights via _make_bline (same as a descent computes internally)."""
    _refuse_unfinalized_search(req, "Descent baseline")
    _rs_rec = None
    if req.run_settings is not None:        # the SAME resolve a Descent run does: the baseline is drawn with the run's settings
        _resolved = _resolve_run_settings(req.run_settings, "descent", req.magnet_temp_c)
        req = _apply_run_settings(req, _resolved)
        _rs_rec = _run_settings_stamp(req.run_settings, _resolved)
        req = req.model_copy(update={"magnet_temp_c": _effective_magnet_temp(req.magnet_temp_c, _resolved)})
    elif req.magnet_temp_c is not None:     # without run settings: the same grade limit the scan and descent entry points apply
        req = req.model_copy(update={"magnet_temp_c": _effective_magnet_temp(req.magnet_temp_c, None)})
    I    = float(req.operating_point.current_a)
    g    = float(req.operating_point.gamma_deg)
    bump = max(0.0, min(float(req.current_bump_pct), 100.0))
    steps     = max(8, min(int(req.steps_per_period), 180))
    mesh_size, min_size, _ = _mesh_sizes(req, _rs_rec)
    gap       = max(1.0, min(_resolve_gap_layers(req.gap_layers)[0], 8.0))
    n_sectors = int(req.n_sectors)

    def _ev(cur: float):
        return _subprocess_eval({}, cur, steps, _sim_coil_temp_c(req.coil_temp_c), n_periods=1.0,
                                gamma_deg=g, mesh_size_mm=mesh_size, min_size_mm=min_size,
                                n_sectors=n_sectors, pole_copy=req.pole_copy,
                                torque_filter=bool(req.torque_filter),
                                end_winding_factor=float(req.end_winding_factor),
                                rotor_eddy=bool(req.rotor_eddy), gap_layers=gap,
                                structured_gap=bool(req.structured_gap),
                                airgap_macro=bool(req.airgap_macro),
                                iron_template=bool(getattr(req, "iron_template", True)),
                                geo_mesh=bool(getattr(req, "geo_mesh", True)),
                                element_order=int(getattr(req, "element_order", 2) or 2),
                                magnet_temp_c=req.magnet_temp_c,
                                rpm=(float(req.operating_point.rpm) or None),     # the run's speed, not the configuration's
                                sampling_purpose="optimization")

    _ev = _with_run_coil(_ev, _rs_rec)       # the run's own wire cell (coil_rel) too, so the baseline is the run's baseline
    a = _ev(I)
    if not a.get("ok"):
        raise HTTPException(status_code=500, detail=f"baseline A eval failed: {a.get('error')}")
    b = _ev(I * (1.0 + bump / 100.0))
    if not b.get("ok"):
        raise HTTPException(status_code=500, detail=f"baseline B eval failed: {b.get('error')}")
    a["res"]["current_a"] = I
    b["res"]["current_a"] = I * (1.0 + bump / 100.0)
    return {"baseline_line": _make_bline(a["res"], b["res"], bump)}


def _descent_solved_stamp(st: Dict[str, Any], points: Optional[list] = None):
    """The run's settings stamp of a Descent / Auto run with the steps and gap rows the solver REPORTED for its evaluated
    candidates (the final validations, which keep their own purpose, are not counted); the launch stamp when the run has no
    stamp or no eval parameters (a legacy request)."""
    rec = st.get("mesh_preset")
    ep = st.get("eval_params") or {}
    if not isinstance(rec, dict) or "steps_per_period" not in ep:
        return rec
    base = _sweep_settings_record(rec, int(ep["steps_per_period"]), float(ep.get("gap_layers") or 1.0))
    pts = [p for p in (points if points is not None else (st.get("points") or []))
           if isinstance(p, dict) and not str(p.get("kind") or "").startswith("final")]
    return _stamp_solved(base, pts)


def _with_pareto(st: Dict[str, Any]) -> Dict[str, Any]:
    """Annotate a state SNAPSHOT with Pareto-dominance flags + a summary.

    Computed at READ time, from the run's OWN points array, so it also answers
    for runs that finished before this code existed (and cannot drift out of
    sync with the cloud the same payload carries).  See
    motor_ai_sim.optimization.pareto for the predicate, the tolerance and the
    operating-point rule that keeps a candidate from another current/γ out of
    both sets."""
    try:
        pts = st.get("points")
        if not isinstance(pts, list) or not pts:
            return st
        rep = _pareto.report(pts, st.get("baseline") or {}, _pareto.resolve_op(st))
        st["points"] = rep["points"]
        st["pareto"] = rep["summary"]
    except Exception as _e:      # noqa: BLE001 — reporting must never break progress
        log.warning("pareto report failed: %s", _e)
    return st


def run_matches_loaded_machine(st: Dict[str, Any]) -> Optional[bool]:
    """Was this run made on the machine that is loaded now?  The same test as the re-check before Apply, the run's own variables
    left out.  None = the run carries no fingerprint, it cannot be told."""
    if not st.get("machine_fp"):
        return None
    return st["machine_fp"] == _config_fingerprint(tuple(st.get("machine_fp_excl") or ()))


@router.get("/descent/progress")
def descent_progress():
    with _descent_lock:
        # Nothing in flight HERE does not mean nothing is in flight: a run may be
        # hosted in its own process.  Pick up its checkpoint so the UI tracks it.
        # An externally ADOPTED running flag must keep being re-checked too —
        # that is how it expires when the hosting process dies.
        if not _descent_state.get("running") or _descent_external[0]:
            _refresh_descent_state_from_disk()
        out = _with_pareto(_public_campaign_state(_descent_state))
        if isinstance(out.get("mesh_preset"), dict):
            out["mesh_preset"] = _descent_solved_stamp(out)
        if not out.get("running"):                             # the page applies nothing of a run of another machine
            out["matches_loaded_machine"] = run_matches_loaded_machine(out)
        return _json_sane(out)


@router.post("/descent/cancel")
def descent_cancel(run_id: str = ""):
    with _descent_lock:
        _descent_state["cancel"] = True
    # Stop means stop — same rule as the sweep: the evals already running
    # (MTPA sweep, a generation in flight) are killed, not left to finish an
    # hour of work nobody will read beside the next run's workers.
    killed = _kill_live_evals("descent")
    return {"cancelled": True, "killed_workers": killed,
            "run_id": _cancel_campaign("descent", run_id, _descent_state)}


# ── ON-DEMAND STANDARD RE-CHECK of a stored optimizer point (item 5c) ───────
# Since 110352a a descent / CMA / auto / screen run certifies only its
# standard-validated shortlist, and Apply is refused for everything else.
# That left two dead ends: a run stored BEFORE the final validation existed
# (its whole cloud and its best are preliminary forever), and any picked
# point of a certified run that was not in the shortlist.  This endpoint
# re-solves ONE stored point of the run in the optimizer state at standard
# (6×) resolution with the run's own pinned eval settings and returns the
# standard numbers; only that answer is apply-eligible.
#
# Nothing the client sends is solved as such: the request names a point, and
# the server looks it up in the STORED run (best, or a cloud point matched by
# its override map and current).  Identity: a run started since this change
# carries `machine_fp` (the config fingerprint with its own variables
# excluded — applying a point moves exactly those keys) and a mismatch is
# 409; an older run has none, and is re-checked on the machine as it is now
# (`provenance: "legacy_unpinned"`), which is exactly the machine Apply would
# write the point into.
class DescentValidateRequest(BaseModel):
    run_id: str = ""
    target: Literal["best", "point"] = "best"
    overrides: Dict[str, float] = Field(default_factory=dict)
    current_a: Optional[float] = None


_descent_recheck_lock = threading.Lock()
_descent_recheck_running: Dict[str, Any] = {}


def _descent_recheck_inputs(st: Dict[str, Any], req: DescentValidateRequest
                            ) -> tuple[Dict[str, Any], Dict[str, Any], str]:
    """(stored point, _subprocess_eval kwargs, provenance) — or HTTPException."""
    if st.get("running"):
        raise HTTPException(status_code=409, detail="Wait for the optimization to finish")
    if str(req.run_id or "") != str(st.get("run_id") or ""):
        raise HTTPException(status_code=409,
                            detail="Optimizer run changed; pick the point again")
    ep = st.get("eval_params")
    if not isinstance(ep, dict) or not ep.get("steps_per_period"):
        raise HTTPException(status_code=422,
                            detail="This run did not store its eval settings; run it again")
    auto = st.get("auto") if isinstance(st.get("auto"), dict) else {}
    result = st.get("result") if isinstance(st.get("result"), dict) else {}
    op = (st.get("operating_point") or auto.get("operating_point")
          or result.get("operating_point") or {})
    if not isinstance(op, dict):
        op = {}
    if req.target == "best":
        # The run's best; for a run whose final validation FAILED, the
        # screening best it published before (best is None there).
        best = None
        for cand in (st.get("best"), result.get("best"), result.get("screening_best")):
            if isinstance(cand, dict) and (cand.get("x") or cand.get("overrides")):
                best = cand
                break
        if not best:
            raise HTTPException(status_code=422, detail="This run has no best design")
        x = best.get("x") or best.get("overrides")
        cur = (best.get("metrics") or {}).get("current_a") or op.get("current_a")
        point = {"overrides": dict(x or {}), "current_a": cur, "kind": "best"}
    else:
        want = _ov_sig(req.overrides or {})
        try:
            want_i = float(req.current_a)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="Picked point lacks its current")
        hits = [p for p in (st.get("points") or []) if isinstance(p, dict)
                and p.get("overrides") and _ov_sig(p["overrides"]) == want
                and _pareto._f(p.get("current_a")) is not None
                and math.isclose(float(p["current_a"]), want_i, rel_tol=1e-9, abs_tol=1e-9)]
        if not hits:
            raise HTTPException(status_code=422,
                                detail="Picked point is not a stored point of this run")
        point = {"overrides": dict(hits[0]["overrides"]),
                 "current_a": hits[0]["current_a"], "kind": hits[0].get("kind")}
    ov = {k: float(v) for k, v in (point["overrides"] or {}).items() if k != "gamma_deg"}
    if not ov:
        raise HTTPException(status_code=422, detail="The point has no geometry to apply")
    try:
        cur = float(point["current_a"])
        if not math.isfinite(cur) or cur <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="The point lacks a usable current")
    g = st.get("mtpa_gamma_deg")
    g = float(g) if isinstance(g, (int, float)) else float(op.get("gamma_deg") or 0.0)
    rpm = op.get("rpm")
    rpm = float(rpm) if isinstance(rpm, (int, float)) and rpm > 0 else None
    # IDENTITY — see the block comment above.
    if st.get("machine_fp"):
        if st["machine_fp"] != _config_fingerprint(tuple(st.get("machine_fp_excl") or ())):
            raise HTTPException(status_code=409,
                                detail="Machine/configuration changed since this run; rerun it")
        provenance = "pinned"
    else:
        provenance = "legacy_unpinned"
    steps, rows = _final_resolution(int(ep["steps_per_period"]), ep.get("gap_layers"), ov)      # Apply writes a final point
    args = {"overrides": ov, "current_a": cur,
            "steps": steps,
            "coil_temp_c": float(ep.get("coil_temp_c", 120.0)), "n_periods": 1.0,
            "gamma_deg": g, "rpm": rpm,
            "mesh_size_mm": float(ep.get("mesh_size_mm", 4.0)),
            "min_size_mm": float(ep.get("min_size_mm", 0.3)),
            "n_sectors": int(ep.get("n_sectors", -1)),
            "pole_copy": ep.get("pole_copy"),
            "torque_filter": bool(ep.get("torque_filter", False)),
            "gap_layers": rows,
            "end_winding_factor": float(ep.get("end_winding_factor", 0.0)),
            "rotor_eddy": bool(ep.get("rotor_eddy", True)),
            "structured_gap": bool(ep.get("structured_gap", False)),
            "airgap_macro": bool(ep.get("airgap_macro", False)),
            "iron_template": bool(ep.get("iron_template", True)),
            "geo_mesh": bool(ep.get("geo_mesh", True)),
            "element_order": int(ep.get("element_order", 2) or 2),
            "connection": (op.get("connection") or None),
            "demag": (None if ep.get("demag") is None else bool(ep["demag"])),
            "owner": "descent-validation"}
    _mag_req = (ep.get("magnet") or {}).get("requested") if isinstance(ep.get("magnet"), dict) else None
    if _mag_req is not None:                  # the run was typed at this magnet temperature: the re-check solves at it too
        args["magnet_temp_c"] = float(_mag_req)
    return point, args, provenance


def _settings_of_run(st: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The hard limits a STORED run was judged by (kept with it by ``begin_descent_state``); everything else off."""
    held = _capture_run_settings(judged=False)
    for group, kept in (("limits", "objective_limits"), ("cogging_limit", "cogging_limit"),
                        ("mech_limit", "mech_limit"), ("demag_limit", "demag_limit")):
        rec = st.get(kept)
        if isinstance(rec, dict):
            held[group].update({k: rec[k] for k in held[group] if rec.get(k) is not None})
    return held


#: What the no-load cogging solve of a design takes over from the load solve of the same design.
_COGGING_EVAL_KEYS = ("mesh_size_mm", "min_size_mm", "n_sectors", "pole_copy", "torque_filter", "end_winding_factor", "gap_layers",
                      "structured_gap", "airgap_macro", "iron_template", "geo_mesh", "element_order")


def _recheck_solve(**args) -> Dict[str, Any]:
    """The final solve of one stored point, with the cogging and the rotor check when the run has these limits."""
    out = _subprocess_eval(sampling_purpose="cogging_quality", **args)
    if not _standard_quality(out)[0]:
        return out
    dd, lock = args["overrides"], threading.Lock()
    return _attach_rotor_sf(_attach_cogging(out, dd, {}, lock, {k: args[k] for k in _COGGING_EVAL_KEYS}), dd, {}, lock)


@router.post("/descent/validate_point")
def descent_validate_point(req: DescentValidateRequest):
    """Re-solve one stored optimizer point (the best, or a picked cloud point)
    at standard 6× resolution; the answer is what Apply may write.  The point is
    judged by the hard limits of ITS run, like a finalist: a design the final
    check of the run refused must not come back certified through this door."""
    with _descent_lock:
        st = dict(_descent_state)
    point, args, provenance = _descent_recheck_inputs(st, req)
    key = str(_ov_sig(args["overrides"])) + "@%.6g" % args["current_a"]
    ws = _eval_owner("recheck")
    with _descent_recheck_lock:
        if _descent_recheck_running.get(ws):
            raise HTTPException(status_code=409,
                                detail="A point of this run is already being re-checked")
        _descent_recheck_running[ws] = key
    _held = _RUN_SETTINGS.set(_settings_of_run(st))
    try:
        # the re-check solves at the wire cell the run used (its stored stamp), not at whatever the machine's block says now
        out = _with_run_coil(_recheck_solve, st.get("mesh_preset"))(**args)
        good, reason = _standard_quality(out)
        if good:
            good, reason = _final_feasibility(out["res"])
        if not good:
            raise HTTPException(status_code=422,
                                detail=f"Standard 6× re-check failed: {reason}")
        r = dict(out["res"])
        if args["rotor_eddy"] and r.get("eddy_settled") is not True:
            raise HTTPException(status_code=422,
                                detail="Standard coupled-eddy result is not settled")
        for k in ("T_em_Nm", "T_ripple_pct", "efficiency", "mass_total_kg",
                  "torque_per_mass_Nm_kg", "P_loss_total_W"):
            if not isinstance(r.get(k), (int, float)) or not math.isfinite(float(r[k])):
                raise HTTPException(status_code=422,
                                    detail=f"Standard result lacks finite {k}")
        with _descent_lock:
            # The run must still be the one that was asked about.
            if _descent_state.get("running") or \
                    str(_descent_state.get("run_id") or "") != str(req.run_id or ""):
                raise HTTPException(status_code=409,
                                    detail="Optimizer run changed during the re-check")
            if provenance == "pinned" and _descent_state.get("machine_fp") != \
                    _config_fingerprint(tuple(_descent_state.get("machine_fp_excl") or ())):
                raise HTTPException(status_code=409,
                                    detail="Machine/configuration changed during the re-check")
            r["current_a"] = args["current_a"]
            pub = _pt({"ok": True, "res": r, "overrides": dict(args["overrides"],
                                                               gamma_deg=args["gamma_deg"])},
                      "standard_recheck")
            rec = dict(pub or {}, provenance=provenance, target=req.target,
                       at=datetime.utcnow().isoformat() + "Z",
                       metrics=_msum(r))
            lst = list(_descent_state.get("rechecks") or [])
            lst.append(rec)
            _descent_state["rechecks"] = lst[-50:]
        _save_descent_state()
        return _json_sane({
            "point": dict(pub or {}, metrics=_msum(r),
                          overrides=dict(args["overrides"]),
                          current_a=args["current_a"], gamma_deg=args["gamma_deg"],
                          sampling_quality="standard",
                          final_validation_status="certified",
                          apply_eligible=True, recheck_target=req.target),
            "res": r, "run_id": req.run_id, "sampling_purpose": "cogging_quality",
            "provenance": provenance})
    finally:
        _RUN_SETTINGS.reset(_held)
        with _descent_recheck_lock:
            if _descent_recheck_running.get(ws) == key:
                _descent_recheck_running.pop(ws, None)


@router.get("/surrogate")
def surrogate_report(suggest: int = 5, ripple_max: float = 5.0):
    """Surrogate variable-importance (which geometry vars drive ripple vs torque vs
    efficiency) + a few Bayesian-style next-design suggestions, learned from the
    accumulated eval dataset (config/.opt_dataset.jsonl)."""
    try:
        from motor_ai_sim.optimization import surrogate as _surr
        recs = _surr.load_dataset(_dataset_path())
        _, dropped = _surr.select_convention(recs)
        return {"n_total": len(recs), "dropped_other_convention": dropped,
                "importance": _surr.variable_importance(recs),
                "suggest": _surr.suggest(recs, n=int(suggest), ripple_max=float(ripple_max))}
    except Exception as e:   # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"surrogate report failed: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# SAVED RESULTS - a scan result kept on disk so it survives restarts AND deploys;
# list, save, reopen, import, delete.  Stored per WORKSPACE under
# ``<workspace root>/optimization_saves/`` (``sweep_saves``): the old
# ``<repo>/optimization_saves`` sat inside the server image and was lost on every
# deploy (2026-10-29).  Every save carries the machine it belongs to.
# ─────────────────────────────────────────────────────────────────────────────
class SaveRequest(BaseModel):
    name: str = ""
    result: Dict[str, Any] = Field(default_factory=dict)
    config: Dict[str, Any] = Field(default_factory=dict)   # variables/operating/steps


class SaveLastRequest(BaseModel):
    name: str = ""


class ImportRequest(BaseModel):
    """A scan result produced elsewhere (a sandbox, another server).

    ``result`` is the scan result object itself (the content of a
    ``.last_scan.json``) or a saved-sweep document ``{"result": {...}}``.
    ``machine`` names the machine for a file that carries no stamp of its own."""
    result: Dict[str, Any]
    name: str = ""
    source: str = ""
    machine: Dict[str, Any] = Field(default_factory=dict)
    make_current: bool = False


def _saved_http(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400 if str(exc) == "bad id" else 422, detail=str(exc))


def _saved_row_with_match(row: Dict[str, Any], cache: Dict[tuple, str]) -> Dict[str, Any]:
    """Add ``matches_loaded_machine``: does this save belong to the machine on
    screen?  The same test the Sweep tab applies to a restored chart - the
    save's fingerprint against the loaded machine's, swept keys blanked."""
    m = row.get("machine") or {}
    fp = str(m.get("fingerprint") or "")
    swept = tuple(sorted(str(k) for k in (m.get("swept") or ())))
    if not fp:
        row["matches_loaded_machine"] = False
        return row
    if swept not in cache:
        cache[swept] = str(_machine_stamp(swept).get("fingerprint") or "")
    row["matches_loaded_machine"] = bool(cache[swept]) and cache[swept] == fp
    return row


@router.post("/saved")
def save_result(req: SaveRequest):
    """Persist a scan result to disk; returns its id."""
    if not req.result:
        raise HTTPException(status_code=400, detail="no result to save")
    try:
        entry = _sweep_saves.build_entry(req.result, name=req.name, config=req.config)
        _sweep_saves.write_entry(entry)
    except ValueError as e:
        raise _saved_http(e)
    return {"id": entry["id"], "name": entry["name"], "created_at": entry["created_at"],
            "machine": entry["machine"]}


@router.post("/saved/last")
def save_last_scan_as_saved(req: SaveLastRequest):
    """Save the finished last scan WITH ITS MACHINE STAMP, so it can be reopened.

    Takes the scan the server holds (never a client copy), refuses while a scan
    is running, and files a run once: saving the same run again answers with the
    existing save."""
    with _scan_lock:
        if _scan_state.get("running"):
            raise HTTPException(status_code=409, detail="Wait for the Sweep to finish before saving it")
        result = _scan_state.get("result")
        result = dict(result) if isinstance(result, dict) else None
    if not result or not result.get("points"):
        raise HTTPException(status_code=404, detail="there is no finished sweep to save")
    existing = _sweep_saves.find_by_run_id(str(result.get("run_id") or ""))
    if existing is not None:
        return {"id": existing["id"], "name": existing["name"], "created_at": existing["created_at"],
                "machine": existing["machine"], "already_saved": True}
    try:
        entry = _sweep_saves.build_entry(result, name=req.name)
        _sweep_saves.write_entry(entry)
    except ValueError as e:
        raise _saved_http(e)
    return {"id": entry["id"], "name": entry["name"], "created_at": entry["created_at"],
            "machine": entry["machine"], "already_saved": False}


@router.post("/saved/import")
def import_scan_result(req: ImportRequest):
    """Admin: file a scan result produced elsewhere as a saved sweep.

    The orchestrator finishes a sweep in a sandbox; this puts it back into the
    app.  The file's own machine stamp is kept; a file without one is filed as
    ``unattributed`` unless ``machine`` names it (marked ``declared``).  With
    ``make_current`` it also becomes the scan the Sweep tab shows (see
    ``/saved/{id}/open``)."""
    body = req.result
    if isinstance(body.get("result"), dict) and "points" not in body:
        body = body["result"]                      # a saved-sweep document
    try:
        entry = _sweep_saves.build_entry(body, name=req.name, declared_machine=req.machine,
                                         imported=True, source=req.source)
        _sweep_saves.write_entry(entry)
    except ValueError as e:
        raise _saved_http(e)
    out = {"id": entry["id"], "name": entry["name"], "created_at": entry["created_at"],
           "machine": entry["machine"], "n_points": len(entry["result"].get("points") or []),
           "n_points_without_id": entry["n_points_without_id"],
           "run_id": entry["result"].get("run_id")}
    if req.make_current:
        out["opened"] = _open_saved_entry(entry)
    return out


@router.get("/saved")
def list_saved():
    """List saved results (metadata only, machine included), newest first."""
    cache: Dict[tuple, str] = {}
    return {"saved": [_saved_row_with_match(r, cache) for r in _sweep_saves.list_entries()]}


@router.get("/saved/{sid}")
def get_saved(sid: str):
    """Load a saved result (full data)."""
    try:
        d = _sweep_saves.read_entry(sid)
    except ValueError as e:
        raise _saved_http(e)
    if d is None:
        raise HTTPException(status_code=404, detail="not found")
    return d


def _open_saved_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Make a saved sweep the scan the Sweep tab shows (and Apply reads).

    Refused while a scan runs.  The scan being replaced is saved first when it is
    a finished, unsaved one, so reopening an old sweep can never lose the last."""
    with _scan_lock:
        if _scan_state.get("running"):
            raise HTTPException(status_code=409, detail="Wait for the running Sweep to finish before opening a saved one")
        prev = _scan_state.get("result")
        prev = dict(prev) if isinstance(prev, dict) else None
    archived = None
    if prev and prev.get("points") and str(prev.get("run_id") or "") != str(
            (entry.get("result") or {}).get("run_id") or ""):
        try:
            if _sweep_saves.find_by_run_id(str(prev.get("run_id") or "")) is None:
                _sweep_saves.validate_result(prev)
                keep = _sweep_saves.build_entry(
                    prev, name="auto-saved before opening " + str(entry.get("name") or entry["id"]))
                _sweep_saves.write_entry(keep)
                archived = keep["id"]
        except ValueError:
            pass                                    # nothing usable to keep
    result = dict(entry["result"])
    result["restored_from_disk"] = True
    result["reopened_from_saved"] = entry["id"]
    result["machine"] = (_sweep_saves.clean_machine(entry.get("machine"))
                         if entry.get("machine") else _sweep_saves.unattributed())
    with _scan_lock:
        if _scan_state.get("running"):
            raise HTTPException(status_code=409, detail="A Sweep started meanwhile; try again when it finishes")
        n = len(result.get("points") or [])
        _scan_state.update({"result": result, "run_id": str(result.get("run_id") or ""),
                            "points": [], "error": None, "cancel": False,
                            "done": n, "total": n, "source_changed": None,
                            "resumed_from_restart": None})
    _save_last_scan(result)
    return {"id": entry["id"], "run_id": result.get("run_id"), "machine": result["machine"],
            "archived_previous": archived}


@router.post("/saved/{sid}/open")
def open_saved(sid: str):
    """Reopen a saved sweep as the scan on screen.  Its machine stamp comes with
    it, so the tab shows which machine it belongs to and Apply is refused unless
    that machine is the one loaded."""
    try:
        d = _sweep_saves.read_entry(sid)
    except ValueError as e:
        raise _saved_http(e)
    if d is None:
        raise HTTPException(status_code=404, detail="not found")
    return _open_saved_entry(d)


@router.delete("/saved/{sid}")
def delete_saved(sid: str):
    try:
        _sweep_saves.delete_entry(sid)
    except ValueError as e:
        raise _saved_http(e)
    return {"deleted": sid}


class RebuildRequest(BaseModel):
    """``machine`` names (die / config / duty) are used only for a campaign whose
    machine cannot be proven to be the loaded one; they are marked ``declared``."""
    dry_run: bool = False
    force: bool = False
    machine: Dict[str, Any] = Field(default_factory=dict)


@router.post("/saved/rebuild")
def rebuild_saved(req: RebuildRequest):
    """Admin, one time per workspace: file the past sweeps that were never saved.

    Reads this workspace's ``.opt_dataset.jsonl`` (+ ``.scan_cache.jsonl`` for the
    full results) and rebuilds one saved sweep per sweep campaign: its points,
    overrides, operating points and machine.  Skips a campaign that is already
    saved (by campaign id, or because a saved sweep already holds all its designs)
    and rows that are ``rejected`` or were refused before a FEM started.  Safe to
    repeat with ``force``: a rebuilt save has a fixed id per campaign.  ``dry_run``
    reports what it would file and writes nothing."""
    from motor_ai_sim import sweep_rebuild as _rb
    d = _sweep_saves.saves_dir()
    if (d / _sweep_saves.REBUILD_MARKER).exists() and not (req.force or req.dry_run):
        raise HTTPException(status_code=409, detail=(
            "this workspace's past sweeps were already rebuilt; pass force=true to run it again"))
    groups = _rb.group_campaigns(_eval_log.iter_rows(_dataset_path()))
    cache = _rb._index_cache(_eval_log.iter_rows(_eval_cache_path()), set(groups))
    saved_rows = _sweep_saves.list_entries()
    have_cid = {r.get("campaign_id") for r in saved_rows if r.get("campaign_id")}
    held: Optional[List[frozenset]] = None
    loaded_fp = _config_fingerprint()
    report: List[Dict[str, Any]] = []
    created = 0
    for cid, rows in sorted(groups.items(), key=lambda kv: str(kv[1][0].get("ts") or "")):
        res = _rb.build_result(cid, rows, cache.get(cid))
        item: Dict[str, Any] = {"campaign_id": cid, "n_rows": len(rows),
                                "started": str(rows[0].get("ts") or ""), "saved_id": None,
                                "skipped": None}
        report.append(item)
        if res is None:
            item["skipped"] = "no computed point"
            continue
        info = res["rebuilt"]
        item.update(n_points=res["n_total_points"], n_built=res["n_built"],
                    with_full_result=info["points_with_full_result"],
                    variables=[v["name"] for v in res["variables"]])
        if cid in have_cid:
            item["skipped"] = "already saved (campaign id)"
            continue
        if held is None:
            held = []
            for row in saved_rows:
                try:
                    full = _sweep_saves.read_entry(row["id"]) or {}
                    held.append(_rb.points_key_set((full.get("result") or {}).get("points")))
                except Exception:                      # noqa: BLE001
                    continue
        mine = _rb.points_key_set(res["points"])
        if any(mine <= h for h in held):
            item["skipped"] = "already saved (a saved sweep holds all its designs)"
            continue
        swept = [v["name"] for v in res["variables"]]
        if info["cfg_fp"] and info["cfg_fp"] == loaded_fp:
            # Same full fingerprint as the loaded machine -> the same machine, so
            # it gets the loaded machine's real stamp (swept keys blanked).
            res["machine"] = {**_machine_stamp(swept), "rebuilt": True}
        else:
            res["machine"] = {"unattributed": True, "rebuilt": True,
                              "source_fp": info["cfg_fp"]}
        started = _rb.parse_ts(info["started"]) or datetime.now(timezone.utc)
        item["name"] = _sweep_saves.auto_name(res, started, _sweep_saves.clean_machine(res["machine"]))
        item["machine_verified"] = bool(res["machine"].get("fingerprint"))
        if req.dry_run:
            item["skipped"] = "dry run"
            continue
        try:
            entry = _sweep_saves.build_entry(
                res, declared_machine=req.machine, sid="rebuilt_" + _sweep_saves.auto_id(cid)[5:],
                created_at=started,
                name="",
                extra={"rebuilt": True, "state": "rebuilt", "n_done": res["n_built"],
                       "n_planned": None, "campaign_id": cid})
            entry["name"] = _sweep_saves.auto_name(entry["result"], started, entry["machine"])
            _sweep_saves.write_entry(entry)
        except ValueError as e:
            item["skipped"] = str(e)
            continue
        item["saved_id"] = entry["id"]
        item["name"] = entry["name"]
        created += 1
    if not req.dry_run:
        d.mkdir(parents=True, exist_ok=True)
        (d / _sweep_saves.REBUILD_MARKER).write_text(json.dumps(
            {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "created": created}), encoding="utf-8")
    return {"dry_run": req.dry_run, "created": created,
            "skipped": sum(1 for r in report if r["skipped"]), "campaigns": report}


# ═════════════════════════════════════════════════════════════════════════════
# ONE-CLICK AUTO OPTIMIZATION — the user types ONE number (max torque ripple %)
# and presses Run.  Everything else is assembled HERE, from this project's
# standing conventions, so there is no way to launch a run that quietly
# disagrees with them:
#
#   OPERATING POINT  the Simulation tab's current settings (current / rpm / γ /
#                    coil temp), read from the persisted simulation config —
#                    never a raw default.  The user checks the point in
#                    Simulation first; the optimizer must optimise THAT machine
#                    at THAT point.
#   OBJECTIVE        objective="baseline_line" — the signed perpendicular
#                    distance above the current-only baseline line.  Standing
#                    rule: no other single-metric objective is offered here.
#   CONSTRAINT       ripple ≤ the user's number, through the existing penalty
#                    machinery (λ starts at 2 and the continuation ramp
#                    escalates it while the incumbent still breaches the gate).
#   VARIABLES        config sweep_whitelist — the curated set (incl. rotor_hole).
#   EVALS            refine_proc: P2, geometry validation, unconverged rejects,
#                    d-axis per cross-section.  The one honest eval path.
#
# SEARCH RANGE.  The whitelist says WHICH knobs move, not how far.  The window
# is NOT clamped to the schema min/max and not to any UI range: a candidate that
# the geometry validator accepts is a legitimate candidate no matter how far it
# wandered.  The only fence below is physical positivity; everything else is
# decided by validate_geometry (cheap, pre-mesh, inside refine_proc) and by the
# objective itself.  Because there is no box, the step size cannot come from a
# range — it comes from the MACHINE's scale (see _auto_sigma), so a parameter
# sitting at 0.0 (a fillet, a small hole) is still genuinely explorable instead
# of being frozen by a percentage of zero.
# ═════════════════════════════════════════════════════════════════════════════

# Ripple-penalty weight this route starts at.  Deliberately soft: the
# continuation ramp in _ripple_ramp_step doubles it (up to 16×) whenever the
# round's best still breaches the gate, so the search begins free to explore and
# is progressively forced under the limit.
_AUTO_RIPPLE_LAMBDA = 2.0
_AUTO_DEFAULT_BUDGET = 120        # FEM evals, hard cap (the quote is a promise)
_AUTO_BUDGET_PER_VAR = 24         # …and at least this many per search dimension
_AUTO_BUDGET_MAX = 2000
_AUTO_CURRENT_BUMP_PCT = 10.0     # 2nd baseline sim at I·1.10 → the baseline line

# The two search algorithms this route can drive.  'cmaes' is the original
# one-click behaviour; 'screen' is the engineer's method (see _screen_worker).
_AUTO_MODES = ("cmaes", "screen")
_AUTO_DEFAULT_MODE = "cmaes"

# Sigma (initial CMA-ES step) per variable.  Two floors, because one is not
# enough:
#   • a fraction of the variable's OWN value — the right scale for a knob that
#     is already large;
#   • a fraction of the MOTOR's size (or an absolute, for dimensionless knobs) —
#     because 25 % of a fillet sitting at 0.0 mm is 0.0, and a variable whose
#     step is zero never moves again.  The machine's own diameter is the honest
#     yardstick for "how far may a millimetre-scale knob jump".
_AUTO_SIGMA_SELF_FRAC = 0.25
_AUTO_SIGMA_SIZE_FRAC = 0.015     # of stator_diameter, for unit=mm variables
# Absolute floors, set by the user (2026-08-01): a step below 0.1 mm on a
# length, or below 0.01 on a dimensionless knob, is manufacturing noise — the
# search should never open that small.
_AUTO_SIGMA_MM_FLOOR = 0.1        # absolute [mm], for unit=mm variables
_AUTO_SIGMA_DIMLESS_FLOOR = 0.01  # absolute, for dimensionless variables
# Reject-pressure adaptation of the RUNNING spread (es.sigma, the scalar
# multiplier on the per-variable steps above — not those steps themselves).
_AUTO_SIGMA_SHRINK = 0.7          # ×per generation that draws >50 % unbuildable
_AUTO_SIGMA_SHRINK_FLOOR = 0.2    # never below this fraction of the initial


def _auto_sigma(x: float, unit: str, is_int: bool, stator_diameter: float) -> float:
    """Initial CMA-ES step for ONE variable — see the block comment above."""
    self_term = _AUTO_SIGMA_SELF_FRAC * abs(float(x))
    if is_int:
        # An integer knob (turns/slot) whose step rounds below 1 cannot change.
        return max(self_term, 1.0)
    if str(unit).strip().lower() == "mm":
        return max(self_term,
                   _AUTO_SIGMA_SIZE_FRAC * max(1.0, float(stator_diameter)),
                   _AUTO_SIGMA_MM_FLOOR)
    return max(self_term, _AUTO_SIGMA_DIMLESS_FLOOR)


def _auto_classify_error(err: Any) -> str:
    """Which fence stopped this candidate.  Counted per run and reported: a run
    that fences 90 % of what it samples is not converging, it is thrashing, and
    that has to be VISIBLE rather than hidden behind a flat 'eval failed'."""
    e = str(err or "").lower()
    if "geometry violation" in e or "not buildable" in e or "infeasible winding" in e:
        return "geometry"
    # the refusals of the polygon builder and of the block-magnet limits name the magnet, not the class
    if any(k in e for k in ("magnet: its bottom r", "magnet_heel:", "magnet_flat needs", "block magnet:")):
        return "geometry"
    if "unconverged" in e:
        return "unconverged"
    # Before the generic "timeout": a mesh-budget reject IS the pre-empted
    # timeout (geo_mesh.MeshBudgetExceeded, message "mesh budget: ...") — a
    # candidate whose cross-section is buildable but meshes pathologically,
    # rejected in seconds instead of burning the full subprocess cap.
    if "mesh budget" in e:
        return "mesh"
    if "timeout" in e:
        return "timeout"
    return "other"


_AUTO_FEM_FENCES = ("ok", "geometry", "unconverged", "mesh", "timeout", "other")


def _auto_reject_block(counts: Dict[str, int]) -> Dict[str, Any]:
    """The per-fence reject accounting the status endpoint and the UI chips
    render.  Module-level so the accounting contract is testable without
    running a CMA generation.

    ``evaluated`` / ``rejected`` count FEM EVALS ONLY — the budget the user was
    quoted.  The two in-process pre-fence counters are reported alongside and
    deliberately NOT folded into that total: a candidate rejected before the
    subprocess cost nothing, and adding it to "evaluated" would make the run
    look like it burned a budget it never spent."""
    tried = sum(int(counts.get(k, 0) or 0) for k in _AUTO_FEM_FENCES)
    ok = int(counts.get("ok", 0) or 0)
    rejected = tried - ok
    return {"evaluated": tried, "ok": ok, "rejected": rejected,
            "rejected_geometry": int(counts.get("geometry", 0) or 0),
            "rejected_unconverged": int(counts.get("unconverged", 0) or 0),
            "rejected_mesh": int(counts.get("mesh", 0) or 0),
            "rejected_timeout": int(counts.get("timeout", 0) or 0),
            "rejected_other": int(counts.get("other", 0) or 0),
            # Pre-fence (no FEM eval spent): candidates whose cross-section was
            # rejected in-process and REPLACED by a fresh draw from the same CMA
            # distribution, and those that stayed invalid after the retry cap and
            # took the graded fence instead.
            "resampled_geometry": int(counts.get("resampled", 0) or 0),
            "prefenced_geometry": int(counts.get("prefenced", 0) or 0),
            "reject_pct": (round(100.0 * rejected / tried, 1) if tried else 0.0)}


# ── In-process geometry pre-fence ────────────────────────────────────────────
# Measured on a real 18-variable run: ~45 % of the FEM budget was spent on
# candidates that died in the eval subprocess on GEOMETRY validation — 4 minutes
# of process startup, CAD build, mesh and solve to learn something a millisecond
# of polygon arithmetic already knew.  With a 120-eval budget that left ~56
# informative points for an 18-dimensional covariance, which CMA-ES cannot
# learn from.
#
# So run the SAME gates here, before the subprocess is spawned.  "The same" is
# literal: this imports the identical functions refine_proc.run_one calls, in
# the identical order, on the identical dict (active config geometry + the
# candidate's overrides) — geometry_constraints.clamp, refine_proc._coil_fit,
# geometry_validation.validate_geometry.  Nothing is re-derived, so the verdicts
# cannot drift apart when one of them changes.
#
# HONESTY: a false "valid" costs one FEM eval and is fine.  A false "invalid"
# silently deletes a reachable design from the search and is NOT.  So anything
# this screen cannot decide — a mesh that cascades, a nonlinear solve that will
# not converge, an exception raised while building the polygons — is deferred to
# the subprocess by returning None (valid).  A ValueError of the polygon builder
# is not such a case: it is the builder's refusal, and run_one raises the same.
_AUTO_RESAMPLE_TRIES = 100        # replacement draws per invalid slot, then fence


def _auto_prefence(overrides: Dict[str, float]) -> Optional[str]:
    """None if this candidate passes every geometry gate the eval subprocess
    applies before the FEM; otherwise the message the subprocess would raise."""
    try:
        cfg = get_config()
        geo = {**dict(cfg.get("geometry", {})), **dict(overrides)}
        # 1:1 with refine_proc.run_one — a candidate outside a closed-form bound
        # is REJECTED, not pulled back to the bound.  Clamping made the search
        # score a DIFFERENT machine from the one the vector names: every draw
        # above the limit collapsed onto the same bound geometry, so CMA-ES saw
        # a flat plateau it cannot learn from and the winner's reported knob was
        # a value the design never had.  A reject costs nothing — the caller
        # resamples, and a neighbourhood that stays unbuildable gets the graded
        # fence without spending an eval.
        from motor_ai_sim.geometry_constraints import violation_message as _vmsg
        _why = _vmsg(geo)
        if _why:
            return _why
        from motor_ai_sim.optimization.refine_proc import _coil_fit
        n_fit, n_req = _coil_fit(geo)
        if n_fit < n_req:
            return ("infeasible winding: {} turns cannot fit the slot even "
                    "clamped".format(n_req))
        from motor_ai_sim.geometry_validation import rect_magnet_errors as _rect_errs
        _rerr = _rect_errs(geo)
        if _rerr:
            return "block magnet: " + "; ".join(m for _f, m, _x in _rerr)
        from motor_ai_sim.geometry_validation import validate_geometry as _vgeo
        try:
            res = _vgeo(geo)
        except ValueError as _refused:
            # The polygon builder REFUSES this cross-section (a magnet whose bottom is not below its top, ...).  run_one makes
            # the same call on the same dict without a try, so the subprocess dies of this very sentence: it is a verdict.
            return str(_refused)
        if not res.ok:
            return res.summary()
        return None
    except Exception as _e:   # noqa: BLE001
        # Cannot decide → not a reject.  Let the subprocess spend the eval and
        # give the real verdict (see the HONESTY note above).
        log.debug("auto pre-fence could not screen a candidate (%s) — deferring "
                  "to the eval subprocess", _e)
        return None


# ── Warm start from the accumulated eval cache ───────────────────────────────
_AUTO_WARM_MIN_POINTS = 3         # fewer than this is not evidence, it is noise
_AUTO_WARM_I_RTOL = 0.01          # operating current must match within 1 %
_AUTO_WARM_GAMMA_TOL = 0.5        # load angle within half a degree


def _auto_warm_start(recs, specs, cfg_fp: str, current_a: float, gamma_deg: float,
                     ripple_max: float, base: Dict[str, Any],
                     accept=None, min_n: int = _AUTO_WARM_MIN_POINTS):
    """Pick the CMA start mean from evals this project has ALREADY paid for.

    ``recs`` are ``_log_eval`` rows (config/.opt_dataset.jsonl).  A row is
    eligible only if it carries THIS machine's config fingerprint and was solved
    at THIS operating point — a row from another cross-section, or the same
    cross-section at another current, is a different problem and seeding from it
    would start the search at a point that was never good HERE.  Rows written
    before the fingerprint stamp existed carry none and are skipped rather than
    assumed (same rule the eval cache applies to its pre-convergence lines).

    Eligible rows are ranked by the run's OWN objective — the signed
    perpendicular distance above the freshly measured baseline line — so the seed
    is the best point by the metric the run will be judged on, not by a proxy.

    Returns ``{"x": [...], "n": n_eligible, "F": F_best, "overrides": {...}}``
    or None (too few points / none acceptable), in which case the caller starts
    from the current design exactly as before."""
    names = [v["name"] for v in specs]
    x_cur = [float(v["x0"]) for v in specs]
    lows = [float(v.get("lo", 0.0) or 0.0) for v in specs]
    scored = []
    search_estimate = _campaign_search_profile()
    mine = [r for r in recs or [] if isinstance(r, dict) and _fast2d.same_method(
        r, _campaign_fast2d(), search_profile=_campaign_search_profile())
            and str(r.get("cfg_fp") or "") == str(cfg_fp or "")]
    # ONE shaft convention is ranked (eff / td differ between them): the current (marked) rows once the baseline or
    # any row of this machine is marked; an entirely earlier-convention history keeps its earlier warm start
    bl = base.get("_bline") if isinstance(base, dict) and isinstance(base.get("_bline"), dict) else {}
    baseline_marked = isinstance(base, dict) and (base.get("shaft_convention") == "fe_on_shaft_k3d_v1"
                       or base.get("shaft_conv") == 1 or bl.get("shaft_conv") == 1)
    marked = baseline_marked or any(r.get("shaft_conv") == 1 for r in mine)
    if marked and not baseline_marked:
        log.warning("auto warm start: selected rows and baseline use different shaft conventions")
        return None
    for r in mine:
        if (r.get("shaft_conv") == 1) != marked:
            continue                              # the other shaft convention: another efficiency / torque density
        ov = r.get("overrides")
        if not isinstance(ov, dict):
            continue
        try:
            ia = float(r.get("current_a"))
            ga = float(r.get("gamma_deg", 0.0) or 0.0)
            rip = (r.get("ripple") if search_estimate else float(r.get("ripple")))
            td = float(r.get("td"))
            eff = float(r.get("eff"))
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in ((ia, ga, td, eff) if search_estimate
                                             else (ia, ga, rip, td, eff))):
            continue
        if abs(ia - float(current_a)) > _AUTO_WARM_I_RTOL * max(1e-9, abs(float(current_a))):
            continue
        if abs(ga - float(gamma_deg)) > _AUTO_WARM_GAMMA_TOL:
            continue
        if not search_estimate and rip > float(ripple_max):
            continue                              # infeasible: over the gate
        cost, F = _descent_cost(
            {"torque_per_mass_Nm_kg": td, "efficiency": eff, "T_ripple_pct": rip,
             "V_peak": r.get("v_peak") or 0.0,
             **({"fast2d_profile": r.get("fast2d_profile")}
                if search_estimate else {})},
            base, float(ripple_max), 1.0, 1.0, 1.0, 1e9)
        scored.append((cost, F, ov))
    if len(scored) < int(min_n):
        return None
    scored.sort(key=lambda t: t[0])
    for cost, F, ov in scored:
        x = [max(lows[i], float(ov.get(nm, x_cur[i])))
             for i, nm in enumerate(names)]
        if accept is not None and not accept({nm: x[i] for i, nm in enumerate(names)}):
            # The best cached point's variables, merged onto TODAY's design for
            # the variables it does not carry, need not be a buildable machine.
            # Fall through to the next-best rather than seeding an invalid mean.
            continue
        return {"x": x, "n": len(scored), "F": float(F),
                "overrides": {nm: x[i] for i, nm in enumerate(names)}}
    return None


def _js_number(v: float) -> str:
    """Format a float the way JavaScript's template literal does, so a signature
    computed here compares `===` against the frontend's geoSignature()."""
    f = float(v)
    if f == int(f) and abs(f) < 1e21:
        return str(int(f))
    return repr(f)


def _geo_signature(geo: Dict[str, Any]) -> str:
    """The frontend's geoSignature(), server-side: numeric fields only, sorted by
    key, ``name:value`` joined by '|'.  This is the machine stamp the stale-result
    guards compare — a stored point whose stamp does not match the loaded machine
    is a row pairing one motor's geometry with another motor's numbers."""
    parts = []
    for k in sorted(geo.keys()):
        v = geo[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        parts.append("{}:{}".format(k, _js_number(v)))
    return "|".join(parts)


def _auto_population(n_vars: int) -> int:
    """CMA-ES default population λ = 4 + ⌊3·ln N⌋ — the same rule the library
    uses, restated here so the cost quote can be computed before the run."""
    return int(4 + math.floor(3.0 * math.log(max(2, int(n_vars)))))


# ═════════════════════════════════════════════════════════════════════════════
# SCREENING DESCENT — the engineer's method, mechanised
#
# WHY THIS EXISTS (measured, not hypothetical).  On the CIANO20 150_35 the
# one-click CMA-ES run spent 434 evals (359 informative) and its best candidate
# inside the ripple gate scored F = −0.0173 on the run's own perpendicular
# baseline metric — i.e. it never beat the design it started from.  The USER then
# beat it BY HAND at the same fixed operating point, reaching F = +0.00221 while
# touching at most four parameters at a time.  A human beat 359 machine evals, so
# the defect is in the SEARCH, not the physics.
#
# The user's method, in their words:
#   "first I'd make initial perturbations of about 0.2 mm on every variable,
#    or 0.02 for dimensionless ones, and see which way each one deflects the
#    system, then use the most influential ones and fine-tune with the rest"
#
#   1. SCREEN  — perturb EVERY variable by ±δ (δ = 0.2 mm for lengths, 0.02 for
#      dimensionless, 1 for integers) and measure which way each one moves the
#      objective.  2N evals, all independent, all parallel.
#   2. DESCEND — move along the steepest-descent direction restricted to the few
#      most influential variables, with a line search over step multipliers.
#   3. POLISH  — once those stop paying, cycle the remaining variables in small
#      groups (the user works in groups of ≤4) with the same fine δ.
#
# WHY IT BEATS CMA-ES HERE.  CMA-ES must estimate an N×N covariance — 171 free
# parameters at N=18 — before its distribution carries any shape, and the eval
# budget that costs is not available at ~10 min per FEM eval.  Finite differences
# buy the gradient outright for 2N evals and spend everything after that moving.
# The trade is real and stated in docs/SCREENING_DESCENT.md: this method finds the
# nearest local optimum and cannot jump basins, so CMA-ES remains the right tool
# for a genuinely unexplored design.
# ═════════════════════════════════════════════════════════════════════════════

# The screening deviations the user named.  Not tuned — quoted.
_SCREEN_DELTA_MM = 0.2          # length variables [mm]
_SCREEN_DELTA_DIMLESS = 0.02    # dimensionless variables (fill fractions, …)
_SCREEN_DELTA_INT = 1.0         # integer knobs (turns/slot) — 1 is their quantum
# Step multipliers evaluated IN PARALLEL along the descent direction.  They are
# independent points, so a line search costs one wave, not four.
_SCREEN_ALPHAS = (0.5, 1.0, 2.0, 4.0)
# One variable IS a legitimate direction: when the screening says a single knob
# dominates the next one by two orders of magnitude, moving anything else with it
# only adds noise.  The cap at six is what keeps this a screening rather than
# gradient descent on all N.
_SCREEN_TOPK_MIN = 1
_SCREEN_TOPK_MAX = 6
_SCREEN_GAP_MIN = 1.5           # below this ratio there is no cliff to cut at
_SCREEN_GROUP = 4               # polish group size — the user's own working set
_SCREEN_SHRINK = 0.5            # δ ×= this when the whole line search fails
# …and never below half, i.e. 0.1 mm on a length and 0.01 on a dimensionless
# knob — the user's own floors (2026-08-01: a step below those is manufacturing
# noise).  It is also the mm quantisation grid: a 0.05 mm perturbation rounds
# straight back onto the design it started from, so it measures nothing at all.
_SCREEN_MIN_SHRINK = 0.5
_SCREEN_TOL = 1e-9              # cost improvement below this is not an improvement


def _screen_delta(unit: str, is_int: bool, scale: float = 1.0) -> float:
    """The screening deviation for ONE variable, at the user's own scale.

    ``scale`` < 1 is the shrink applied after a failed line search.  Integers do
    not shrink: their quantum is 1, and a step that rounds to zero is not a
    perturbation, it is a wasted eval."""
    if is_int:
        return _SCREEN_DELTA_INT
    base = (_SCREEN_DELTA_MM if str(unit).strip().lower() == "mm"
            else _SCREEN_DELTA_DIMLESS)
    return base * float(scale)


def _screen_rows(names, deltas, c0, c_plus, c_minus,
                 F_plus=None, F_minus=None) -> List[Dict[str, Any]]:
    """Turn one screening pass into the ranked sensitivity table.

    ``c_plus`` / ``c_minus`` map variable name → COST at x+δ / x−δ, with a
    missing key meaning that side was not measurable (unbuildable cross-section,
    failed solve, or a variable whose −δ would go negative).  Cost, not F: the
    ripple penalty is part of what the search descends, so it must be part of
    what the screening measures.

    Per variable this reports
      slope      dcost/dx        — central when both sides exist, one-sided else
      slope_F    dF/dx           — the same derivative on the RAW objective,
                 without the ripple penalty, so the two can be compared
      influence  |Δcost| over ONE δ, the ranking key.  Scaled by δ, so a
                 millimetre knob and a dimensionless one are comparable: it is
                 the gradient in units of "one screening deviation".
      direction  −1 / +1 — which way to MOVE this variable to lower the cost
      jitter     |c₊ + c₋ − 2c₀| / 2 — how much the two one-sided slopes
                 disagree.  Second-order curvature plus mesh discretisation
                 noise; the median over all variables is the noise floor below
                 which an "influence" is not evidence of anything.
    Sorted by influence, descending.  Pure arithmetic — no FEM, so the ranking
    math is testable on a function whose gradient is known."""
    rows = []
    for i, nm in enumerate(names):
        d = float(deltas[i])
        cp = c_plus.get(nm)
        cm = c_minus.get(nm)
        row = {"name": nm, "delta": d, "c_plus": cp, "c_minus": cm,
               "one_sided": False, "measured": True}
        fp = (F_plus or {}).get(nm)
        fm = (F_minus or {}).get(nm)
        if fp is not None:
            row["F_plus"] = fp
        if fm is not None:
            row["F_minus"] = fm
        # dF/dx alongside dcost/dx.  They differ by the ripple penalty, and the
        # difference is the whole story on a constrained design: a variable that
        # buys F while breaking the gate has slope_F and slope pointing OPPOSITE
        # ways, and reporting only one of them hides that.
        if fp is not None and fm is not None:
            row["slope_F"] = (fp - fm) / (2.0 * d)
        elif fp is not None or fm is not None:
            row["slope_F"] = None      # one-sided: needs F at the centre, unowned here
        if cp is not None and cm is not None:
            row["slope"] = (cp - cm) / (2.0 * d)
            row["influence"] = abs(cp - cm) / 2.0
            row["jitter"] = abs(cp + cm - 2.0 * c0) / 2.0
            row["direction"] = -1.0 if (cp - cm) > 0 else 1.0
        elif cp is not None:
            row["slope"] = (cp - c0) / d
            row["influence"] = abs(cp - c0)
            row["jitter"] = None
            row["direction"] = -1.0 if (cp - c0) > 0 else 1.0
            row["one_sided"] = True
        elif cm is not None:
            row["slope"] = (c0 - cm) / d
            row["influence"] = abs(c0 - cm)
            row["jitter"] = None
            row["direction"] = -1.0 if (c0 - cm) > 0 else 1.0
            row["one_sided"] = True
        else:
            # Neither side evaluated.  NOT "inert" — unmeasured.  Saying those
            # two are the same thing is how a variable silently leaves a search.
            row.update(slope=0.0, influence=0.0, jitter=None, direction=0.0,
                       measured=False)
        rows.append(row)
    rows.sort(key=lambda r: (-float(r["influence"]), r["name"]))
    return rows


def _screen_noise_floor(rows) -> float:
    """Below this |Δcost| a screening result is not evidence.

    Evals here are deterministic (same inputs → same mesh → same numbers), so
    there is no statistical noise to average away and replicating the unperturbed
    point measures nothing.  What DOES limit the gradient is that the mesh is
    rebuilt per candidate: the objective is piecewise-smooth with small jumps at
    the remeshing seams.  The two one-sided slopes disagreeing by ``jitter`` is
    exactly that effect (plus real curvature), so the MEDIAN jitter over all
    two-sided variables is an honest floor — an influence smaller than the
    typical disagreement between the two ways of measuring it is not a signal."""
    j = sorted(float(r["jitter"]) for r in rows
               if r.get("jitter") is not None and math.isfinite(float(r["jitter"])))
    if not j:
        return 0.0
    mid = len(j) // 2
    return j[mid] if len(j) % 2 else 0.5 * (j[mid - 1] + j[mid])


def _screen_pick_k(rows, noise: float, k_min: int = _SCREEN_TOPK_MIN,
                   k_max: int = _SCREEN_TOPK_MAX) -> Dict[str, Any]:
    """Choose how many variables the descent moves — BY THE GAP, not by a
    constant.  Among the variables whose influence clears the noise floor, cut at
    the largest ratio drop between consecutive influences: that is where the
    "influential" set visibly ends.  Returns the chosen names, k, and the gap
    that justified it, so the choice is reportable rather than assumed."""
    live = [r for r in rows if r.get("measured")
            and float(r["influence"]) > float(noise)]
    if not live:
        return {"names": [], "k": 0, "gap": 0.0, "n_above_noise": 0,
                "why": "no variable's influence clears the noise floor"}
    hi = min(int(k_max), len(live))
    lo = min(int(k_min), hi)
    if hi <= lo or len(live) <= lo:
        return {"names": [r["name"] for r in live[:hi]], "k": hi, "gap": 0.0,
                "n_above_noise": len(live),
                "why": "only {} variable(s) clear the noise floor".format(hi)}
    # Only INTERIOR cuts are gaps.  "k = everything above the noise floor" has no
    # variable after it to fall off to, and scoring that as an infinite drop is
    # how a screening quietly turns back into gradient descent on all N.
    best_k, best_gap = lo, 0.0
    for k in range(lo, min(hi, len(live) - 1) + 1):
        gap = float(live[k - 1]["influence"]) / max(float(live[k]["influence"]), 1e-30)
        if gap > best_gap:
            best_gap, best_k = gap, k
    if best_gap < _SCREEN_GAP_MIN and len(live) <= hi:
        # No cliff anywhere: the influences form a smooth ramp, so there is no
        # honest place to cut and every variable above the floor is influential.
        return {"names": [r["name"] for r in live], "k": len(live),
                "gap": round(float(best_gap), 3), "n_above_noise": len(live),
                "why": ("no gap above {:g}x anywhere — all {} variables above the "
                        "noise floor are comparably influential"
                        .format(_SCREEN_GAP_MIN, len(live)))}
    return {"names": [r["name"] for r in live[:best_k]], "k": best_k,
            "gap": round(float(best_gap), 3), "n_above_noise": len(live),
            "why": ("influence drops {:.2f}x after #{} — the influential set ends "
                    "there".format(best_gap, best_k))}


def _screen_step(rows, active) -> Dict[str, float]:
    """Steepest descent restricted to ``active``, in units of the screening δ.

    In δ-scaled coordinates u_i = x_i/δ_i the gradient component is
    slope_i·δ_i = ±influence_i, so steepest descent is du_i ∝ −sign(slope_i)·
    influence_i.  Normalised so the MOST influential variable moves exactly one
    δ (the user's own step), which makes the line-search multiplier read directly
    as "how many screening deviations".  Returns Δx per variable in PHYSICAL
    units."""
    sel = [r for r in rows if r["name"] in set(active) and r.get("measured")]
    if not sel:
        return {}
    top = max(float(r["influence"]) for r in sel) or 1.0
    return {r["name"]: float(r["direction"]) * float(r["delta"])
            * (float(r["influence"]) / top) for r in sel}


def _screen_groups(names, size: int = _SCREEN_GROUP) -> List[List[str]]:
    """Split the polish variables into the user's working groups of ≤ size,
    keeping the screening order so the most promising leftovers go first."""
    n = max(1, int(size))
    return [list(names[i:i + n]) for i in range(0, len(names), n)]


def _auto_assemble(max_ripple_pct: float, budget_evals: int = 0,
                   mode: str = _AUTO_DEFAULT_MODE, run_settings=None, magnet_temp_c=None) -> Dict[str, Any]:
    """Build the FULL optimization request from the standing conventions.

    Raises HTTPException(422) with an engineer-readable message when the input
    or the project state cannot produce a runnable optimization — external
    clients are coming, so an impossible machine is refused loudly rather than
    solved quietly."""
    try:
        r = float(max_ripple_pct)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=(
            "max_ripple_pct must be a number in percent (e.g. 5 for 5 %); "
            "got {!r}".format(max_ripple_pct)))
    if not math.isfinite(r):
        raise HTTPException(status_code=422, detail=(
            "max_ripple_pct must be a finite number in percent; "
            "got {!r}".format(max_ripple_pct)))
    if r <= 0.0:
        raise HTTPException(status_code=422, detail=(
            "max_ripple_pct must be > 0 %; got {:g} %. A zero or negative ripple "
            "limit has no feasible design — every real machine has some torque "
            "ripple.".format(r)))
    if r > 100.0:
        raise HTTPException(status_code=422, detail=(
            "max_ripple_pct must be <= 100 %; got {:g} %. Ripple is peak-to-peak "
            "torque as a percentage of the mean, so a limit above 100 % is not a "
            "constraint at all.".format(r)))
    md = str(mode or _AUTO_DEFAULT_MODE).strip().lower()
    if md not in _AUTO_MODES:
        raise HTTPException(status_code=422, detail=(
            "mode must be one of {}; got {!r}. 'cmaes' is the global population "
            "search; 'screen' is the finite-difference screening descent "
            "(perturb every variable, descend the influential ones, polish with "
            "the rest).".format(", ".join(repr(m) for m in _AUTO_MODES), mode)))

    cfg = get_config()
    geo = dict(cfg.get("geometry", {}))
    sim = dict(cfg.get("simulation", {}))
    mesh = dict(cfg.get("mesh", {}))
    schema = dict(cfg.get("geometry_schema", {}))
    wl = cfg.get("sweep_whitelist") or []
    if not wl:
        raise HTTPException(status_code=422, detail=(
            "config sweep_whitelist is empty — there is nothing to optimize. "
            "Add the geometry parameters the optimizer may vary."))

    # ── OPERATING POINT: the Simulation tab's settings, not raw defaults ──────
    # max_current / phase_offset_deg are what the Simulation panel PATCHes; the
    # mirrored current_a / gamma_deg are accepted as a fallback for older configs.
    def _sim_num(*keys):
        for k in keys:
            v = sim.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) \
                    and math.isfinite(float(v)):
                return float(v)
        return None

    I = _sim_num("max_current", "current_a")
    rpm = _sim_num("rpm")
    gamma = _sim_num("phase_offset_deg", "gamma_deg")
    # THE WINDING IS PART OF THE OPERATING POINT.  The coil sees I_phase divided
    # by the parallel paths, so 4S and 4P are two different machines at the same
    # "353 A" — different saturation, different optimum.  It was the one piece of
    # the point the plan did not carry: every candidate re-read the live config
    # instead, so a connection changed while a 12-hour run was in flight silently
    # changed the physics mid-search, and the finished run could not say which
    # winding it had optimised.  Read it HERE, from the Simulation tab (the
    # panel writes it through /api/winding/config), pin it into the plan, and
    # hand it to every eval.
    # THE WINDING BLOCK IS THE SOURCE, not simulation.connection: the solver
    # reads cfg["winding"], the connection buttons PATCH cfg["winding"], and the
    # simulation mirror is written by a different path — read the mirror first
    # and a 4S selected in the panel plans a 2S-2P run (measured, first try).
    _conn = str((cfg.get("winding") or {}).get("connection")
                or sim.get("connection") or "").strip()
    _npar = None
    if _conn:
        from motor_ai_sim.winding import parse_connection as _pc_plan
        try:
            _npar = int(_pc_plan(_conn)[0])
        except ValueError as _ce:
            raise HTTPException(status_code=422, detail=(
                "the Simulation tab's winding connection %r is unreadable (%s) — "
                "fix it there; the optimizer never guesses a winding."
                % (_conn, _ce)))
    coil_temp = _sim_num("coil_temp_c")
    steps = _sim_num("steps_per_period")
    if I is None or I <= 0.0:
        raise HTTPException(status_code=422, detail=(
            "the Simulation tab has no usable phase current (simulation."
            "max_current) — set the operating point in Simulation first; the "
            "optimizer never invents one."))
    if rpm is None or rpm <= 0.0:
        raise HTTPException(status_code=422, detail=(
            "the Simulation tab has no usable speed (simulation.rpm) — set the "
            "operating point in Simulation first."))
    if gamma is None:
        gamma = 0.0
    if coil_temp is None or coil_temp <= -273.0:
        coil_temp = 120.0
    # SCREENING KEEPS ITS OWN COUNT (owner 2026-09-26).  The Simulation tab's
    # step count defaults to 72 for its eddy runs; a tab that holds that number
    # only AS the default (steps_per_period_source "eddy_default", written by the
    # panel) did not ask the optimizer for 72, so candidates screen at the count
    # they always screened at.  A count the user picked on the tab is obeyed.
    steps_src = str(sim.get("steps_per_period_source") or "").strip().lower()
    steps_tab = steps
    # A tab that holds the eddy-run default only AS the default screens at the Optimization preset's own count (read from the
    # stored preset, no constant); a count the user set (or a preset button set) is obeyed, never a hidden default.
    if steps_src == "eddy_default":
        steps = float(_optimization_preset_steps(cfg.get("geometry") if isinstance(cfg, dict) else None))
    steps_pp = int(steps) if (steps and steps >= 8) else 36
    steps_pp = max(8, min(180, steps_pp))
    # Candidate evals carry sampling_purpose="optimization". Their
    # topology-dependent minimum (3 raw samples/cogging cycle) is selected by
    # FEM after whole-node slip snapping. A fixed 48-frame floor would hide it.
    # Final/manual Simulation runs retain the standard 6-sample minimum, so
    # candidate ripple is a coarse ranking measure requiring final re-solve.
    steps_requested = steps_pp

    # ── EVAL PARAMS: the Mesh tab's persisted settings + the P2 honest path ───
    n_sectors = int(mesh.get("n_sectors", 1) or 1)
    n_sectors = -1 if n_sectors <= 1 else n_sectors
    ev = {
        "steps_per_period": steps_pp,
        # What the Simulation tab asked for, when the ripple floor raised it —
        # so the card can explain the difference instead of silently disagreeing.
        "steps_per_period_requested": steps_requested,
        # Where the screening count came from: "optimizer" = its own screening
        # count because the tab held only the eddy-run default; "simulation_tab"
        # = the count the user set there.  `steps_per_period_tab` is that tab's value.
        "steps_per_period_source": ("optimizer" if steps_src == "eddy_default"
                                    else "simulation_tab"),
        "steps_per_period_tab": (None if steps_tab is None else int(steps_tab)),
        "coil_temp_c": float(coil_temp),
        # The machine's saved Mesh settings (mesh_settings: labelled fallback
        # only when the machine has none).
        "mesh_size_mm": max(1.0, min(_machine_mesh(cfg)["mesh_size_mm"], 12.0)),
        "min_size_mm": max(0.1, min(_machine_mesh(cfg)["min_size_mm"], 3.0)),
        "gap_layers": max(1.0, min(_machine_mesh(cfg)["gap_layers"], 8.0)),
        "n_sectors": n_sectors,
        # P2 is the only basis; refine_proc coerces the belt gap + natural
        # symmetry sector per eval, exactly as the Simulation route does.
        "element_order": 2,
        "structured_gap": True,
        "airgap_macro": False,
        "iron_template": True,
        "geo_mesh": True,
        # ── LOSS MODEL: WHATEVER THE SIMULATION TAB IS SET TO ────────────────
        # Standing rule (user, 2026-08-14): every physics value of a run comes
        # from the Simulation tab.  These three used to be constants here, and
        # the comment above them claimed they were "the same one the Simulation
        # tab runs" — k_end was hardcoded to 0.0 (per-candidate auto) while the
        # panel held 1.11, so the optimizer's baseline efficiency could not be
        # reproduced by pressing Run, which is exactly how "why is the
        # efficiency different?" starts.  A pinned k_end IS a constant across
        # candidates whose end-turn length changes with the geometry — that is
        # the engineer's call, made in the panel, not ours to make here.
        "rotor_eddy": bool(sim.get("rotor_eddy", True)),
        # …but only a TYPED k_end is that call (owner 2026-10-30).  Since #507
        # the field holds the built coil's k_end for the CURRENT geometry, and
        # pinning that number on a candidate with another stack length or
        # tooth billed its end turns at the wrong length: a length sweep gave
        # 90 mm and 95 mm the same efficiency.  Untyped → 0 = each candidate's
        # own coil (refine_proc / masses.end_winding_factor).
        "end_winding_factor": end_winding_pin(sim),
        "torque_filter": bool(sim.get("torque_filter", False)),
        # The coupled sigma*dA/dt solve and the demag de-rate are read by the
        # candidate subprocess from this same block (refine_proc.run_one), so
        # they are carried here for the RECORD — the run states which physics it
        # bought, instead of the reader having to guess.
        "eddy": bool(sim.get("eddy", False)),
        "demag": bool(sim.get("demag", False)),
        "drive": str(sim.get("drive") or "current"),
        "pole_copy": None,
    }
    # THE PANEL'S RUN SETTINGS (owner 2026-11-24): when the request carries them they are the ONLY source of the count, the gap
    # rows, the mesh sizes, the sectors, rotor eddy and demag - the same resolver the panel's display used.
    _rs_resolved = None
    if run_settings is not None:
        _rs_resolved = _resolve_run_settings(run_settings, "auto", magnet_temp_c)
        _st = _rs_resolved["settings"]
        ev.update({"steps_per_period": int(_st["steps_per_period"]),
                   "steps_per_period_requested": int(_st["steps_per_period"]),
                   "steps_per_period_source": "run_settings",
                   "mesh_size_mm": float(_st["mesh_size_mm"]), "min_size_mm": float(_st["min_size_mm"]),
                   "gap_layers": float(_st["gap_layers"]),
                   "n_sectors": (-1 if int(_st["n_sectors"]) <= 1 else int(_st["n_sectors"])),
                   "rotor_eddy": bool(_st["rotor_eddy"]), "demag": bool(_st["demag"])})
    # MAGNET TEMPERATURE: the typed one (body and run settings agree) or None = the card as written; recorded either way
    _mag_t = _effective_magnet_temp(magnet_temp_c, _rs_resolved)
    ev["magnet_temp_c"] = _mag_t
    ev["magnet"] = _magnet_record(_mag_t)

    # ── VARIABLES: the whitelist, at the machine's own scale, UNBOXED ─────────
    stator_d = float(geo.get("stator_diameter", 0.0) or 0.0)
    if stator_d <= 0.0:
        stator_d = 2.0 * float(geo.get("stator_outer_radius", 20.0) or 20.0)
    variables = []
    excluded_vars = []          # searched-out by a manufacturing floor, with reason
    for name in wl:
        cur = geo.get(name)
        if isinstance(cur, bool) or not isinstance(cur, (int, float)):
            continue
        meta = schema.get(name, {}) or {}
        unit = str(meta.get("unit", "") or "")
        is_int = str(meta.get("type", "float")) == "int"
        x0 = float(cur)
        sigma = _auto_sigma(x0, unit, is_int, stator_d)
        delta = _screen_delta(unit, is_int)
        # BOUNDS = THE GEOMETRY SCHEMA, when it declares them.
        #
        # This used to be positivity and nothing else ("UNBOXED"), on the
        # reasoning that the CAD builder is the real fence.  Measured on the
        # 434-eval free run of 2026-08-14: 266 of its 383 designs — 69 % — were
        # outside the schema, so PUT /api/geometry refuses them with 422 and
        # THEY CANNOT BE APPLIED.  Two thirds of a nine-hour run produced
        # results the user is not allowed to keep, including the best one
        # (magnet_down_height 0.4 mm against a 0.5 mm minimum).  A design you
        # cannot apply is not a result, so the search stays inside the same
        # fence the editor enforces — one source of truth for what a legal
        # machine is.  Widen a limit that is only a slider range in the schema
        # (that is a decision, taken in the open) and the search follows.
        #
        # Positivity still applies where the schema is silent: a dimension may
        # go to zero (no fillet, no hole) but not negative, and an integer
        # floors at 1 — zero turns is not a winding.
        _s_lo, _s_hi = meta.get("min"), meta.get("max")
        lo = 1.0 if is_int else 0.0
        if isinstance(_s_lo, (int, float)) and not isinstance(_s_lo, bool):
            lo = max(lo, float(_s_lo))
        hi = (float(_s_hi) if isinstance(_s_hi, (int, float))
              and not isinstance(_s_hi, bool) else None)
        # A start value already outside its own schema range would otherwise be
        # clamped silently on the first evaluation, i.e. the run would optimise a
        # different machine than the one on screen.  Say so instead.
        # manufacturing floor of the search (0.15 mm minimum fillet): applied
        # AFTER the schema check, so a machine outside its own schema is still
        # refused, while one with a sharp (0) fillet keeps it, unsearched
        from motor_ai_sim.optimization.manufacturing import apply_floor
        if not (x0 < lo - 1e-9 or (hi is not None and x0 > hi + 1e-9)):
            lo, hi, _excl = apply_floor(name, lo, hi, x0)
            if _excl:
                log.warning("auto optimization plan: %s", _excl)
                excluded_vars.append({"name": name, "reason": _excl})
                continue
        if x0 < lo - 1e-9 or (hi is not None and x0 > hi + 1e-9):
            raise HTTPException(status_code=422, detail=(
                "%s = %g in the loaded geometry is outside its own schema range "
                "[%s, %s] — fix the geometry (or the schema) before optimising; "
                "the optimizer will not silently move it."
                % (name, x0, lo, "inf" if hi is None else hi)))
        variables.append({
            "name": name, "x0": x0, "sigma": round(float(sigma), 4),
            # The SCREENING deviation (mode='screen'): the user's own numbers —
            # 0.2 mm on a length, 0.02 on a dimensionless knob, 1 on an integer.
            "delta": round(float(delta), 4),
            # hi = None only where the schema declares no maximum.
            "lo": lo, "hi": hi,
            "unit": unit, "is_int": is_int,
            # Manufacturable grid, not a bound.
            "quant": 0.0 if is_int else _search_grid(unit),
        })
    if not variables:
        raise HTTPException(status_code=422, detail=(
            "none of the sweep_whitelist parameters exist as numbers in the "
            "current geometry — the whitelist and the loaded motor disagree."))

    n_vars = len(variables)
    # Same rule as the sweep's: with the coupled eddy solve on, only the first
    # eval of a descent pays the warm-up + demag pre-pass, so the budget is
    # quoted at the SEEDED price (user 2026-09-06).  Falls back to the combined
    # window until this machine has timed one; `rate["source"]` says which.
    rate = measured_eval_seconds(steps_pp,
                                 seeded=bool(ev.get("rotor_eddy", False)))
    _asked = int(budget_evals or 0)

    if md == "screen":
        # ── SCREENING DESCENT ────────────────────────────────────────────────
        # The budget default is the SAME rule CMA-ES gets, so the two modes are
        # compared over the same money.  The difference is where it goes:
        #   2      baseline pair (A at I, B at I·1.1) — the reference line
        #   2N     the opening screen, every variable ±δ
        #   then   descent steps (one line-search wave + a re-screen of the
        #          active set) until the influential set stops paying, then
        #          polish rounds over the rest in groups of ≤4.
        # The run STOPS EARLY when a full round measures no improvement; the
        # budget is a cap, not a target, and the log says which of the two ended
        # the run.
        n_screen = 2 * n_vars
        budget = (max(_AUTO_DEFAULT_BUDGET, _AUTO_BUDGET_PER_VAR * n_vars)
                  if _asked <= 0 else _asked)
        budget = max(2 + n_screen + len(_SCREEN_ALPHAS),
                     min(int(budget), _AUTO_BUDGET_MAX))
        workers = max(1, min(_optimizer_share(_optimizer_active_jobs() + 1), n_screen))
        # Wall-clock: the opening screen is fully parallel; after it, a "round"
        # is one line-search wave (≤ workers, so one wave) plus a re-screen of
        # the active set (k≈4 → 8 evals → one wave).  So ≈ 2 waves per
        # (len(alphas)+2k) evals — worked with k = the max, i.e. pessimistic.
        _k = _SCREEN_TOPK_MAX
        _per_round = len(_SCREEN_ALPHAS) + 2 * _k
        _rounds = max(1.0, (budget - 2 - n_screen) / float(_per_round))
        est_wall = rate["s_per_eval"] * (
            2.0                                              # baseline pair
            + math.ceil(n_screen / float(workers))           # opening screen
            + 2.0 * _rounds)                                 # descent + polish
        final_solves = _final_solves_quote(rate["s_per_eval"], steps_pp, ev["gap_layers"], workers)
        return {
            "objective": "baseline_line",      # STANDING RULE — not configurable
            "mode": "screen",
            "ripple_max_pct": r,
            "ripple_penalty_lambda": _AUTO_RIPPLE_LAMBDA,
            "current_bump_pct": _AUTO_CURRENT_BUMP_PCT,
            "operating_point": {"current_a": I, "rpm": rpm, "gamma_deg": gamma,
                                "connection": _conn, "n_parallel": _npar},
            "eval": ev,
            **({"run_settings": _run_settings_stamp(run_settings, _rs_resolved)} if _rs_resolved else {}),
            "variables": variables,
            # searched-out by a manufacturing floor (optimization/manufacturing.py)
            "excluded_variables": excluded_vars,
            "stator_diameter": stator_d,
            "budget_evals": budget,
            # Kept so every existing consumer of the plan (UI chips, progress,
            # /auto/status) reads a number instead of undefined.  For a screening
            # run "population" is the opening screen's wave and "generations" the
            # cap on descent+polish rounds it could still afford.
            "population": n_screen,
            "generations": max(1, int(round(_rounds))),
            "screen": {
                "delta": {v["name"]: v["delta"] for v in variables},
                "n_screen_evals": n_screen,
                "alphas": list(_SCREEN_ALPHAS),
                "top_k_min": _SCREEN_TOPK_MIN, "top_k_max": _SCREEN_TOPK_MAX,
                "group_size": _SCREEN_GROUP,
                "shrink": _SCREEN_SHRINK, "min_shrink": _SCREEN_MIN_SHRINK,
            },
            "cost": {
                "s_per_eval": rate["s_per_eval"],
                "s_per_eval_source": rate["source"],
                "n_samples": rate["n_samples"],
                "n_evals_max": budget,
                "parallel_workers": workers,
                "final_solves": final_solves,
                "est_wall_seconds": int(round(est_wall)) + final_solves["wall_seconds"],
                "est_cpu_seconds": int(round(budget * rate["s_per_eval"])) + final_solves["cpu_seconds"],
            },
        }

    pop = _auto_population(n_vars)
    if _asked > 0:
        # An explicit budget is a HARD cap the user typed — floor to whole
        # generations, never round past the number they were quoted.
        budget = max(pop + 2, min(_asked, _AUTO_BUDGET_MAX))
        # 2 evals go to the baseline pair (A at I, B at I·1.1) that defines the line.
        generations = max(1, int((budget - 2) // pop))
    else:
        # The DEFAULT scales with the dimension.  A flat 120 evals is a fine
        # budget for 5 variables and a fiction for 18: CMA-ES has to estimate an
        # N×N covariance, and the literature's rule of thumb is O(N²)/O(10·N)
        # evaluations before the distribution carries any shape at all.  At 18
        # variables the flat budget delivered ~56 informative points after the
        # geometry fence — fewer than the 171 free parameters of the covariance —
        # so the run could not beat its own baseline no matter how it was tuned.
        budget = max(_AUTO_DEFAULT_BUDGET, _AUTO_BUDGET_PER_VAR * n_vars)
        budget = max(pop + 2, min(budget, _AUTO_BUDGET_MAX))
        # Round UP to a whole number of generations: a half-finished generation
        # tells CMA-ES nothing (the distribution updates once per generation), so
        # the quote pays for the last one instead of abandoning it.
        generations = max(1, int(math.ceil((budget - 2) / float(pop))))
        budget = 2 + generations * pop

    workers = max(1, min(_optimizer_share(_optimizer_active_jobs() + 1), pop))
    waves = int(math.ceil(pop / float(workers)))
    est_wall = 2.0 * rate["s_per_eval"] + generations * waves * rate["s_per_eval"]
    final_solves = _final_solves_quote(rate["s_per_eval"], steps_pp, ev["gap_layers"], workers)

    return {
        "objective": "baseline_line",          # STANDING RULE — not configurable
        "mode": "cmaes",
        "ripple_max_pct": r,
        "ripple_penalty_lambda": _AUTO_RIPPLE_LAMBDA,
        "current_bump_pct": _AUTO_CURRENT_BUMP_PCT,
        "operating_point": {"current_a": I, "rpm": rpm, "gamma_deg": gamma,
                                "connection": _conn, "n_parallel": _npar},
        "eval": ev,
        **({"run_settings": _run_settings_stamp(run_settings, _rs_resolved)} if _rs_resolved else {}),
        "variables": variables,
        # searched-out by a manufacturing floor (optimization/manufacturing.py)
        "excluded_variables": excluded_vars,
        "stator_diameter": stator_d,
        "budget_evals": budget,
        "population": pop,
        "generations": generations,
        "cost": {
            "s_per_eval": rate["s_per_eval"],
            "s_per_eval_source": rate["source"],
            "n_samples": rate["n_samples"],
            "n_evals_max": budget,
            "parallel_workers": workers,
            "final_solves": final_solves,
            "est_wall_seconds": int(round(est_wall)) + final_solves["wall_seconds"],
            "est_cpu_seconds": int(round(budget * rate["s_per_eval"])) + final_solves["cpu_seconds"],
        },
    }


@_optimizer_job("auto")
@_run_coil_worker(lambda a, k: (a[0] if a else k.get("plan") or {}).get("run_settings"))
def _auto_worker(plan: Dict[str, Any], run_id: str, bucket: str,
                 point_name: str) -> None:
    """CMA-ES over the whitelist in PHYSICAL units with a per-variable sigma.

    Differs from _cmaes_worker in exactly one way that matters: the search is
    NOT normalised into a [0,1] box.  x lives in millimetres and fractions, the
    initial step comes from the machine's scale (_auto_sigma) and CMA's own
    covariance adapts it outward as it learns — so an optimum outside whatever
    range a human would have typed is reachable.  The fence is the geometry
    validator — run IN-PROCESS first (_auto_prefence, milliseconds) so an
    unbuildable candidate is replaced by a fresh draw from the same distribution
    instead of spending four minutes of FEM to be told it is unbuildable, and
    again inside refine_proc for everything the cheap screen cannot decide.
    Every candidate either fence rejects is counted."""
    from concurrent.futures import as_completed
    from motor_ai_sim.workspace import (WorkspaceThreadPoolExecutor
                                        as ThreadPoolExecutor)
    try:
        import cma
    except Exception as e:  # noqa: BLE001
        with _descent_lock:
            _descent_state.update(error="cma package not installed: {}".format(e),
                                  running=False, phase="done")
        return

    specs = plan["variables"]
    names = [v["name"] for v in specs]
    x0 = [float(v["x0"]) for v in specs]
    sigmas = [float(v["sigma"]) for v in specs]
    lows = [float(v["lo"]) for v in specs]
    ev = plan["eval"]
    op = plan["operating_point"]
    I = float(op["current_a"]); rpm = float(op["rpm"]); g = float(op["gamma_deg"])
    # The winding the PLAN pinned (from the Simulation tab), passed to every
    # eval so the search cannot drift onto another one mid-run.
    conn = (op.get("connection") or None)
    ripple_max = float(plan["ripple_max_pct"])
    budget = int(plan["budget_evals"])
    pop = int(plan["population"])
    _eval_log.set_objective("baseline_line")      # STANDING RULE (see plan)
    _eval_log.set_limits(ripple_max_pct=ripple_max)

    counts = {"ok": 0, "geometry": 0, "unconverged": 0, "mesh": 0,
              "timeout": 0, "other": 0,
              # in-process pre-fence (no FEM eval spent) — see _auto_reject_block
              "resampled": 0, "prefenced": 0}

    def to_geom(xv):
        # The upper bound binds too — it is the geometry schema's own maximum, and a candidate above it is one
        # PUT /api/geometry would refuse.
        return {names[i]: _grid_value(specs[i], float(xv[i])) for i in range(len(names))}

    def _eval_at(d, cur, purpose="optimization"):
        n_steps, rows = _eval_resolution(purpose, int(ev["steps_per_period"]), float(ev["gap_layers"]), d)
        o = _subprocess_eval(
            d, cur, n_steps, float(ev["coil_temp_c"]),
            n_periods=1.0, gamma_deg=g,
            mesh_size_mm=float(ev["mesh_size_mm"]), min_size_mm=float(ev["min_size_mm"]),
            n_sectors=int(ev["n_sectors"]), pole_copy=ev["pole_copy"],
            torque_filter=bool(ev["torque_filter"]), gap_layers=rows,
            end_winding_factor=float(ev["end_winding_factor"]),
            rotor_eddy=bool(ev["rotor_eddy"]), structured_gap=bool(ev["structured_gap"]),
            airgap_macro=bool(ev["airgap_macro"]), iron_template=bool(ev["iron_template"]),
            geo_mesh=bool(ev["geo_mesh"]), element_order=int(ev["element_order"]),
            rpm=rpm, connection=conn,
            # Pinned from the plan (= the Simulation tab at launch), not re-read
            # per candidate: a switch toggled mid-run must not change the physics
            # under a search that is already half-converged.
            demag=bool(ev.get("demag", False)),
            owner="descent",                     # Stop ends these solves too, not only the ones of /descent/start
            sampling_purpose=purpose)
        if o.get("ok") and isinstance(o.get("res"), dict):
            o["res"]["current_a"] = float(cur)
        if isinstance(o, dict):
            o["overrides"] = dict(d)
        if purpose == "optimization":
            if o.get("ok"):
                counts["ok"] += 1
            else:
                counts[_auto_classify_error(o.get("error"))] += 1
        return o

    def _reject_block():
        return _auto_reject_block(counts)

    try:
        # The sigma vector is the run's most consequential hidden choice — print
        # it so a run can be audited from the log alone.
        log.info("AUTO optimization | ripple <= %.2f%% | %d vars | pop %d | budget %d evals\n"
                 "  operating point: %.4g A - %.4g rpm - gamma %.4g deg - coil %.4g C - %d steps/T\n"
                 "  sigma (initial CMA step, physical units): %s",
                 ripple_max, len(names), pop, budget, I, rpm, g,
                 float(ev["coil_temp_c"]), int(ev["steps_per_period"]),
                 ", ".join("{}={:g}".format(n, s) for n, s in zip(names, sigmas)))

        _RIPPLE_PEN_LAM["v"] = _AUTO_RIPPLE_LAMBDA
        _RIPPLE_PEN_LAM["v0"] = _AUTO_RIPPLE_LAMBDA
        _THD_PEN["lam"] = 0.0
        _reset_run_limits()

        n_evals = 0
        all_pts = []
        history = []

        with _descent_lock:
            _descent_state["phase"] = "baseline"
        _save_descent_state()

        x_base = dict(zip(names, x0))        # the loaded machine itself, no value rounded (see _start_design)
        b = _eval_at(x_base, I); n_evals += 1
        if not b.get("ok"):
            _end_without_reference("baseline eval failed — the CURRENT design does not "
                                   "evaluate at this operating point: {}".format(b.get("error")))
            return
        base = b["res"]
        _pub_pt(all_pts, b, "baseline")
        bump = float(plan["current_bump_pct"])
        bb = _eval_at(x_base, I * (1.0 + bump / 100.0))
        n_evals += 1
        if bb.get("ok"):
            base["_bline"] = _make_bline(base, bb["res"], bump)
            _pub_pt(all_pts, bb, "baseline_bump")   # point B is a measured design too
            with _descent_lock:
                _descent_state["baseline_line"] = dict(base["_bline"])
                _eval_log.set_baseline_line(base["_bline"])
        else:
            # Without point B there is no line, hence no perpendicular metric —
            # and the standing rule forbids silently falling back to another
            # objective.  Stop and say why.
            _end_without_reference("baseline LINE failed — the second reference sim at "
                                   "I x {:.2f} did not evaluate ({}), so the perpendicular-"
                                   "distance objective has no reference to measure against."
                                   .format(1.0 + bump / 100.0, bb.get("error")))
            return

        cost0, F0 = _descent_cost(base, base, ripple_max, 1.0, 1.0, 1.0, 1e9)
        best = {"x": dict(x_base), "metrics": base, "cost": cost0, "F": F0}
        history.append({"iter": 0, **_msum(base), "cost": round(cost0, 5),
                        "F": round(F0, 5),
                        "x": {k: round(float(v), 4) for k, v in best["x"].items()}})

        def _bstate():
            return {"metrics": _msum(best["metrics"]), "cost": round(best["cost"], 5),
                    "F": round(best["F"], 5), "x": dict(best["x"])}

        with _descent_lock:
            _descent_state.update(
                running=True, iter=0, phase="optimizing", n_evals=n_evals,
                baseline=_msum(base), best=_bstate(), current=_msum(base),
                history=list(history), points=list(all_pts), grad={}, error=None,
                variables=[{"name": v["name"], "lo": v["lo"], "hi": v["hi"],
                            "step": v["sigma"]} for v in specs])
            _descent_state["auto"] = dict(_descent_state.get("auto") or {},
                                          rejects=_reject_block())

        # ── WARM START ───────────────────────────────────────────────────────
        # Every FEM eval this project ever ran is on disk.  If some of them were
        # run on THIS machine at THIS operating point, starting the search at the
        # best of them instead of at the current design hands CMA-ES a head start
        # that costs nothing.  The seed only moves the START MEAN — every number
        # this run reports is still measured fresh, so a stale or lucky cached
        # point cannot leak into the result.
        x_start = list(x0)
        try:
            from motor_ai_sim.optimization import surrogate as _surr
            _recs = _surr.load_dataset(_dataset_path())
        except Exception as _e:   # noqa: BLE001
            log.warning("auto: eval cache unreadable (%s) — no warm start", _e)
            _recs = []
        _seed = _auto_warm_start(_recs, specs, _config_fingerprint(), I, g,
                                 ripple_max, base,
                                 accept=lambda d: _auto_prefence(d) is None)
        if _seed:
            _eval_log.set_stage(_eval_log.STAGE_SEEDED)
            x_start = list(_seed["x"])
            log.info("AUTO: seeded from %d cached evals (this machine, this "
                     "operating point) | seed F=%+.5g vs baseline 0 | %s",
                     _seed["n"], _seed["F"],
                     ", ".join("{}={:g}".format(k, v)
                               for k, v in _seed["overrides"].items()))
            with _descent_lock:
                _descent_state["seeded_from_surrogate"] = True
                _descent_state["auto"] = dict(
                    _descent_state.get("auto") or {},
                    seeded_from_cache={"n_points": _seed["n"],
                                       "F": round(float(_seed["F"]), 6)})
        else:
            log.info("AUTO: no compatible cached evals (need >=%d for this "
                     "machine fingerprint at %.4g A / gamma %.4g deg) — starting "
                     "from the current design", _AUTO_WARM_MIN_POINTS, I, g)

        es = cma.CMAEvolutionStrategy(
            list(x_start), 1.0,
            {"CMA_stds": list(sigmas), "bounds": [list(lows), None],
             "popsize": pop, "maxiter": int(plan["generations"]),
             "verbose": -9, "seed": 12345})
        _sigma_init = float(es.sigma)          # 1.0 — the per-variable scale
        _sigma_floor = _AUTO_SIGMA_SHRINK_FLOOR * _sigma_init   # lives in CMA_stds

        # Graded fence.  A constant 1e6 made an ALL-fenced generation perfectly
        # flat, and CMA-ES read the flat fitness as convergence (tolfun) — a 10 %
        # run died after generation 1 "successfully".  The penalty grows with the
        # sigma-normalised distance from the known-good baseline (the CURRENT
        # design — the one point proven buildable), so a fenced generation still
        # slopes back toward feasibility.
        def _fence_cost(sol):
            _d = math.sqrt(sum(
                ((float(sol[k]) - float(x0[k])) / max(float(sigmas[k]), 1e-9)) ** 2
                for k in range(len(x0))))
            return 1e6 * (1.0 + _d)

        it = 0
        while not es.stop():
            with _descent_lock:
                if _descent_state["cancel"]:
                    break
            if n_evals >= budget:
                log.info("AUTO: eval budget reached (%d/%d) — stopping as quoted",
                         n_evals, budget)
                break
            sols = es.ask()

            # ── PRE-FENCE + RESAMPLING ───────────────────────────────────────
            # Screen every candidate in-process (milliseconds) with the exact
            # gates the eval subprocess applies, and replace each unbuildable one
            # with a fresh draw from the SAME CMA distribution.  es.ask(1) is
            # pycma's documented way to top up a population mid-generation (see
            # ask_geno's docstring: "X = es.ask(); X.append(es.ask(1)[0]); ...;
            # es.tell(X, ...)"), and because the replacement came from ask() it
            # lands in es.sent_solutions, so tell() takes its genotype from there
            # and does NOT treat it as a foreign point to be repaired.
            cost_by_i = {}
            gen_invalid = 0            # candidates whose FIRST draw was invalid
            gen_resampled = 0          # …of those, how many found a replacement
            for i in range(len(sols)):
                why = _auto_prefence(to_geom(sols[i]))
                if why is None:
                    continue
                gen_invalid += 1
                _log_prefence_reject(to_geom(sols[i]), I, g, why)
                for _try in range(_AUTO_RESAMPLE_TRIES):
                    cand = es.ask(1)[0]
                    if _auto_prefence(to_geom(cand)) is None:
                        sols[i] = cand
                        gen_resampled += 1
                        break
                else:
                    # The distribution's whole neighbourhood is unbuildable here.
                    # Keep the original point and give it the graded fence — the
                    # same treatment a subprocess-rejected candidate gets, minus
                    # the four minutes.  It is NOT dropped: CMA still needs a
                    # ranked value for every slot it asked for.
                    cost_by_i[i] = _fence_cost(sols[i])
                    log.info("AUTO: slot %d stayed unbuildable after %d "
                             "resamples — graded fence, no FEM eval spent (%s)",
                             i, _AUTO_RESAMPLE_TRIES, str(why)[:120])
            counts["resampled"] += gen_resampled
            counts["prefenced"] += (gen_invalid - gen_resampled)

            # ── ONCE PER RUN, THEN FAN OUT (user 2026-09-06) ──────────────
            # Same rule as the sweep's: with coupled eddy + demag and NO usable
            # seed, the first generation's first candidate solves alone and
            # pays the warm-up march + the demag pre-pass for everybody, then
            # the rest of the generation (and every later one) continues its
            # state.  Only ever on the FIRST generation — after that a seed
            # exists by construction, and `serial_first_decision` says so.
            _todo = [i for i in range(len(sols)) if i not in cost_by_i]
            _seed_ok, _seed_why = _seed_usable_for(
                int(ev["steps_per_period"]), float(ev["coil_temp_c"]), rpm,
                1.0, need_br=bool(ev.get("demag", False)))
            _serial_first, _sf_why = serial_first_decision(
                len(_todo), _job_workers(), bool(ev.get("demag", False)),
                bool(ev["rotor_eddy"]), _seed_ok)
            log.info("AUTO gen %d seeding: %s — %s%s", it + 1,
                     "FIRST CANDIDATE SOLO, then fan out" if _serial_first
                     else "fan out immediately", _sf_why,
                     "" if _seed_ok else " (%s)" % _seed_why)
            if _serial_first and _todo:
                _i0 = _todo[0]
                _out0 = _eval_at(to_geom(sols[_i0]), I)
                n_evals += 1
                if _out0 and _out0.get("ok"):
                    _c0, _F0 = _descent_cost(_out0["res"], base, ripple_max,
                                             1.0, 1.0, 1.0, 1e9)
                    cost_by_i[_i0] = _c0
                    _pub_pt(all_pts, _out0, "cmaes", F=_F0)
                    if _c0 < best["cost"] - 1e-9:
                        best = {"x": to_geom(sols[_i0]),
                                "metrics": _out0["res"], "cost": _c0, "F": _F0}
                else:
                    cost_by_i[_i0] = _fence_cost(sols[_i0])
                with _descent_lock:
                    _descent_state["n_evals"] = n_evals
                    _descent_state["points"] = list(all_pts)
                    _descent_state["best"] = _bstate()
                    _descent_state["current"] = _msum(best["metrics"])

            with _evals_together(min(len(sols), _job_workers())), \
                    ThreadPoolExecutor(max_workers=_job_workers()) as pool:
                futs = {pool.submit(_eval_at, to_geom(s), I): i
                        for i, s in enumerate(sols) if i not in cost_by_i}
                for fut in as_completed(futs):
                    i = futs[fut]
                    out = fut.result()
                    n_evals += 1
                    if out and out.get("ok"):
                        c, Fv = _descent_cost(out["res"], base, ripple_max,
                                              1.0, 1.0, 1.0, 1e9)
                        cost_by_i[i] = c
                        _pub_pt(all_pts, out, "cmaes", F=Fv)
                        if c < best["cost"] - 1e-9:
                            best = {"x": to_geom(sols[i]), "metrics": out["res"],
                                    "cost": c, "F": Fv}
                    else:
                        # Geometry-valid in-process, still died in the FEM
                        # (cascading mesh, unconverged field, crash) — the
                        # graded fence, exactly as before.
                        cost_by_i[i] = _fence_cost(sols[i])
                    with _descent_lock:
                        _descent_state["n_evals"] = n_evals
                        _descent_state["points"] = list(all_pts)
                        _descent_state["best"] = _bstate()
                        _descent_state["current"] = _msum(best["metrics"])
                        _descent_state["auto"] = dict(_descent_state.get("auto") or {},
                                                      rejects=_reject_block())
            es.tell(sols, [cost_by_i.get(i, 1e6) for i in range(len(sols))])
            it += 1
            history.append({"iter": it, **_msum(best["metrics"]),
                            "cost": round(best["cost"], 5), "F": round(best["F"], 5),
                            "x": {k: round(float(v), 4) for k, v in best["x"].items()}})
            with _descent_lock:
                _descent_state.update(iter=it, history=list(history))
            _save_descent_state()
            rj = _reject_block()
            log.info("AUTO gen %d/%d | evals %d/%d | best F=%.5g ripple=%s "
                     "T=%.4g Nm | fenced %d/%d (%.0f%%: geom %d, unconv %d, "
                     "mesh %d, timeout %d) | pre-fenced %d/%d this gen "
                     "(%d resampled, %d graded)",
                     it, plan["generations"], n_evals, budget, best["F"],
                     _ripple_log(best["metrics"]),
                     float(best["metrics"].get("T_em_Nm") or 0.0),
                     rj["rejected"], rj["evaluated"], rj["reject_pct"],
                     rj["rejected_geometry"], rj["rejected_unconverged"],
                     rj["rejected_mesh"], rj["rejected_timeout"],
                     gen_invalid, len(sols), gen_resampled,
                     gen_invalid - gen_resampled)

            # ── SIGMA SELF-ADAPTATION ON REJECT PRESSURE ─────────────────────
            # More than half the generation drawn unbuildable means the sampling
            # cloud straddles the feasible region's wall: most of its volume is
            # outside the machine.  CMA's own step-size control cannot see this
            # (the fenced points look merely bad, not impossible), so pull the
            # spread in explicitly.  Floored at a fifth of the initial step so a
            # run can never collapse to a point — and note this is the RUNNING
            # spread, not the per-variable initial steps in CMA_stds, which are
            # the user's standing sigma floors and stay untouched.
            if gen_invalid > 0.5 * max(1, len(sols)):
                _before = float(es.sigma)
                es.sigma = max(_before * _AUTO_SIGMA_SHRINK, _sigma_floor)
                if es.sigma < _before - 1e-12:
                    log.info("AUTO: %d/%d candidates unbuildable this generation "
                             "— shrinking the sampling spread %.4g -> %.4g "
                             "(floor %.4g)", gen_invalid, len(sols), _before,
                             float(es.sigma), _sigma_floor)
                    with _descent_lock:
                        _descent_state.setdefault("range_events", []).append({
                            "iter": it, "event": "sigma_shrink",
                            "why": ("{}/{} candidates were geometry-rejected "
                                    "before the FEM".format(gen_invalid, len(sols))),
                            "sigma_before": round(_before, 6),
                            "sigma_after": round(float(es.sigma), 6)})
            # Penalty continuation: still over the gate → make the next
            # generation feel it harder (λ ×2, capped at 16× the start).
            ramp = _ripple_ramp_step(best["metrics"], ripple_max, it)
            if ramp is not None:
                best["cost"], best["F"] = _descent_cost(
                    best["metrics"], base, ripple_max, 1.0, 1.0, 1.0, 1e9)
                with _descent_lock:
                    _descent_state.setdefault("range_events", []).append(dict(ramp))
                    _descent_state["best"] = _bstate()

        with _descent_lock:
            _descent_state["phase"] = "final_validation"
        _save_descent_state()
        validation = _finalize_standard_shortlist(
            points=all_pts, best_x=best["x"], best_metrics=best["metrics"],
            coarse_base=base, base_x=x_base, base_current=I,
            bump_pct=bump, evaluate=lambda d, cur: _eval_at(d, cur, _FINAL_PURPOSE),
            score=lambda m, b: _descent_cost(m, b, ripple_max, 1.0, 1.0, 1.0, 1e9),
            publish=lambda out: _pub_pt(all_pts, out, "final_baseline"))
        rj = _reject_block()
        result = {
            "best": {"x": best["x"],
                     "overrides": {k: round(float(v), 4) for k, v in best["x"].items()},
                     "metrics": _msum(best["metrics"]), "cost": round(best["cost"], 5),
                     "F": round(best["F"], 5)},
            "baseline": _msum(base), "history": list(history), "n_evals": n_evals,
            "operating_point": op, "ripple_max_pct": ripple_max,
            "baseline_line": base.get("_bline"),
            "algorithm": "cmaes_auto", "auto": True, "rejects": rj,
            "sigma": dict(zip(names, sigmas)),
        }
        certified = _publish_standard_final(result, validation, all_pts)
        with _descent_lock:
            _descent_state["auto"] = dict(_descent_state.get("auto") or {},
                                          rejects=rj, n_evals=n_evals)
        if not certified:
            return
        log.info("AUTO done | %d evals, %d fenced (%.0f%%) | best ripple %s "
                 "(gate %.3g%%) T=%.4g Nm eff=%.4g",
                 n_evals, rj["rejected"], rj["reject_pct"],
                 _ripple_log(best["metrics"]), ripple_max,
                 float(best["metrics"].get("T_em_Nm") or 0.0),
                 float(best["metrics"].get("efficiency") or 0.0))

        # ── Persist the result as a Compare point (with provenance) ───────────
        try:
            pt = _auto_compare_point(bucket, point_name, plan, result)
            with _descent_lock:
                _descent_state["auto"] = dict(
                    _descent_state.get("auto") or {},
                    compare_point={"id": pt.get("id"), "name": pt.get("name")})
        except Exception as _e:   # noqa: BLE001 — a failed save must not lose the run
            log.warning("auto: could not save the compare point: %s", _e)
            with _descent_lock:
                _descent_state["auto"] = dict(_descent_state.get("auto") or {},
                                              compare_point_error=str(_e))
    except Exception as e:  # noqa: BLE001
        log.exception("auto optimization failed")
        with _descent_lock:
            _descent_state["error"] = str(e)
    finally:
        with _descent_lock:
            _descent_state["running"] = False
            _descent_state["phase"] = "done"
            _final = dict(_descent_state)
        _save_descent_state()
        # …and keep this run under its own name.  The live store holds ONE run:
        # without this, launching the next search destroys the finished cloud,
        # which is the deliverable of a stage-1 free search (measured: 383
        # designs gone the moment stage 2 started).
        _archive_descent_run(_final)
        _save_eval_rate()


@_optimizer_job("auto")
@_run_coil_worker(lambda a, k: (a[0] if a else k.get("plan") or {}).get("run_settings"))
def _screen_worker(plan: Dict[str, Any], run_id: str, bucket: str,
                   point_name: str) -> None:
    """Screening descent — the user's method, mechanised.  See the block comment
    above _screen_delta for why it exists and what it trades away.

    Phases, in order, all on the SAME fixed operating point and the SAME honest
    eval path the CMA route uses:

      baseline   A at I and B at I·1.1 → the perpendicular reference line.
      screening  every variable ±δ (2N evals, one parallel wave).  Produces the
                 ranked sensitivity table: slope, influence, sign, and the noise
                 floor below which an influence is not evidence.
      descent    steepest descent restricted to the top-k influential variables
                 (k chosen by the gap in the table), line-searched over
                 α ∈ {0.5, 1, 2, 4} × δ — four independent points, one wave.
                 After each accepted step the ACTIVE set is re-screened (the
                 gradient rotates as the design moves); when the active set
                 stalls, everything is re-screened once before giving up on it.
      polish     the remaining variables in groups of ≤ 4, same δ, same line
                 search.  A polish round that improves something sends the run
                 back to descent; a round that improves nothing ends it.

    Costs are recomputed from stored METRICS on every comparison rather than
    cached as numbers, so the ripple-penalty continuation ramp re-scores the
    whole run consistently instead of leaving old costs measured at an old λ."""
    from motor_ai_sim.workspace import (WorkspaceThreadPoolExecutor
                                        as ThreadPoolExecutor)

    specs = plan["variables"]
    names = [v["name"] for v in specs]
    spec_by = {v["name"]: v for v in specs}
    x0 = {v["name"]: float(v["x0"]) for v in specs}
    base_delta = {v["name"]: float(v["delta"]) for v in specs}
    ev = plan["eval"]
    op = plan["operating_point"]
    I = float(op["current_a"]); rpm = float(op["rpm"]); g = float(op["gamma_deg"])
    # The winding the PLAN pinned (from the Simulation tab), passed to every
    # eval so the search cannot drift onto another one mid-run.
    conn = (op.get("connection") or None)
    ripple_max = float(plan["ripple_max_pct"])
    budget = int(plan["budget_evals"])
    _eval_log.set_objective("baseline_line")      # STANDING RULE (see plan)
    _eval_log.set_limits(ripple_max_pct=ripple_max)

    counts = {"ok": 0, "geometry": 0, "unconverged": 0, "mesh": 0,
              "timeout": 0, "other": 0, "resampled": 0, "prefenced": 0}
    state = {"n_evals": 0, "n_cache_pre": 0, "n_cache_self": 0}
    memo: Dict[Any, Optional[Dict[str, Any]]] = {}   # point → metrics (None = rejected)
    own_keys = set()          # persistent-cache keys THIS run wrote
    all_pts: List[Dict[str, Any]] = []
    history: List[Dict[str, Any]] = []
    trajectory: List[Dict[str, Any]] = []

    def moved(d: Dict[str, float], steps: Dict[str, float]) -> Dict[str, float]:
        """``d`` with the variables of ``steps`` moved by them, each onto its grid and inside its window (the schema's
        maximum binds, so a step cannot walk to a geometry the editor would refuse).  The others keep their value: a
        start value off the grid is the loaded machine's own and moves only when the search moves it."""
        return {**d, **{nm: _grid_value(spec_by[nm], d[nm] + s) for nm, s in steps.items()}}

    def _pkey(d: Dict[str, float]):
        return tuple(round(float(d[nm]), 6) for nm in names)

    def _cache_key(d: Dict[str, float], cur: float,
                   purpose: str = "optimization") -> str:
        return _eval_cache_key(
            d, cur, int(ev["steps_per_period"]), float(ev["coil_temp_c"]), 1.0, g,
            float(ev["mesh_size_mm"]), float(ev["min_size_mm"]),
            int(ev["n_sectors"]), ev["pole_copy"], bool(ev["torque_filter"]),
            _config_fingerprint(), float(ev["gap_layers"]),
            float(ev["end_winding_factor"]), bool(ev["rotor_eddy"]), False,
            bool(ev["structured_gap"]), bool(ev["airgap_macro"]),
            bool(ev["iron_template"]), bool(ev["geo_mesh"]),
            int(ev["element_order"]),
            # The eval below PINS these from the plan while the fingerprint
            # tracks the LIVE config — without them in the key, a mid-run
            # Simulation-tab edit stored pinned-physics results under the
            # new-config fingerprint (and a later run at the new settings
            # cache-hit old-rpm physics).
            demag=bool(ev.get("demag", False)),
            pins=_run_cache_pins(rpm, conn, ev.get("magnet_temp_c")),
            sampling_purpose=purpose)

    def _eval_at(d: Dict[str, float], cur: float,
                 purpose: str = "optimization") -> Dict[str, Any]:
        """One FEM eval, through the persistent cache.  A cache HIT is not
        counted as an eval — it cost nothing, and folding it into the budget
        would make the run look like it spent money it did not."""
        ck = _cache_key(d, cur, purpose)
        hit = _EVAL_CACHE.get(ck) if purpose == "optimization" else None
        if hit is not None and _eval_healthy(hit):
            out = dict(hit)
            out["overrides"] = dict(d)
            counts["ok"] += 1
            if ck in own_keys:
                state["n_cache_self"] += 1
            else:
                state["n_cache_pre"] += 1
            return out
        n_steps, rows = _eval_resolution(purpose, int(ev["steps_per_period"]), float(ev["gap_layers"]), d)
        o = _subprocess_eval(
            d, cur, n_steps, float(ev["coil_temp_c"]),
            n_periods=1.0, gamma_deg=g,
            mesh_size_mm=float(ev["mesh_size_mm"]), min_size_mm=float(ev["min_size_mm"]),
            n_sectors=int(ev["n_sectors"]), pole_copy=ev["pole_copy"],
            torque_filter=bool(ev["torque_filter"]), gap_layers=rows,
            end_winding_factor=float(ev["end_winding_factor"]),
            rotor_eddy=bool(ev["rotor_eddy"]), structured_gap=bool(ev["structured_gap"]),
            airgap_macro=bool(ev["airgap_macro"]), iron_template=bool(ev["iron_template"]),
            geo_mesh=bool(ev["geo_mesh"]), element_order=int(ev["element_order"]),
            rpm=rpm, connection=conn,
            # Pinned from the plan (= the Simulation tab at launch), not re-read
            # per candidate: a switch toggled mid-run must not change the physics
            # under a search that is already half-converged.
            demag=bool(ev.get("demag", False)),
            owner="descent",                     # Stop ends these solves too, not only the ones of /descent/start
            sampling_purpose=purpose)
        if purpose == "optimization":
            state["n_evals"] += 1
        if o.get("ok") and isinstance(o.get("res"), dict):
            o["res"]["current_a"] = float(cur)
            if purpose == "optimization":
                _store_eval(ck, {"ok": True, "res": o["res"]})
                own_keys.add(ck)
                counts["ok"] += 1
        elif purpose == "optimization":
            counts[_auto_classify_error(o.get("error"))] += 1
        if isinstance(o, dict):
            o["overrides"] = dict(d)
        return o

    def _reject_block():
        blk = _auto_reject_block(counts)
        blk["cache_hits"] = state["n_cache_pre"] + state["n_cache_self"]
        blk["cache_hits_pre_run"] = state["n_cache_pre"]
        blk["fem_evals"] = state["n_evals"]
        return blk

    # ── batch evaluation: memo → geometry pre-fence → parallel FEM ────────────
    def _eval_batch(designs: List[Dict[str, float]]) -> None:
        """Evaluate a wave of design points into ``memo``.  Points already in
        memo cost nothing; points the in-process geometry screen rejects cost
        nothing either and are memoised as None (rejected), so the same
        unbuildable cross-section is never screened twice."""
        todo: Dict[Any, Dict[str, float]] = {}
        for d in designs:
            k = _pkey(d)
            if k in memo or k in todo:
                continue
            why = _auto_prefence(d)
            if why is not None:
                counts["prefenced"] += 1
                _log_prefence_reject(d, I, g, why)
                memo[k] = None
                log.info("SCREEN: candidate rejected before the FEM (%s)",
                         str(why)[:140])
                continue
            todo[k] = d
        if not todo:
            return
        # The budget is a PROMISE, not a target — enforce it inside the wave, not
        # only between waves, or a 36-eval screening pass overruns a quote the
        # user was given.  A trimmed screening pass simply leaves those variables
        # one-sided or unmeasured, and the table SAYS so.
        room = int(budget) - state["n_evals"]
        if room < len(todo):
            dropped = list(todo)[max(0, room):]
            for k in dropped:
                todo.pop(k, None)
            log.info("SCREEN: eval budget nearly spent (%d/%d) — %d candidate(s) "
                     "in this wave dropped, unmeasured rather than assumed",
                     state["n_evals"], budget, len(dropped))
        if not todo:
            return
        from concurrent.futures import as_completed
        with _evals_together(min(len(todo), _job_workers())), \
                ThreadPoolExecutor(max_workers=max(1, _job_workers())) as pool:
            futs = {pool.submit(_eval_at, dict(d), I): k for k, d in todo.items()}
            for fut in as_completed(futs):
                k = futs[fut]
                out = fut.result()
                if out and out.get("ok"):
                    memo[k] = out["res"]
                    # Same call the screening run's own _score uses, so the
                    # column and the search agree on what a row is worth.
                    _pub_pt(all_pts, out, "screen",
                            F=_descent_cost(out["res"], base, ripple_max,
                                            1.0, 1.0, 1.0, 1e9)[1])
                    # A screening perturbation is a real, fully-paid-for design.
                    # If one of them is the best thing this run has seen, it IS
                    # the best thing this run has seen — the incumbent is not
                    # allowed to be worse than a point already on the table just
                    # because no line search happened to land on it.
                    _keep_if_best(todo[k], out["res"])
                else:
                    memo[k] = None
                with _descent_lock:
                    _descent_state["n_evals"] = state["n_evals"]
                    _descent_state["points"] = list(all_pts)
                    _descent_state["auto"] = dict(_descent_state.get("auto") or {},
                                                  rejects=_reject_block())

    def _spent() -> int:
        return state["n_evals"]

    try:
        log.info("SCREENING DESCENT | ripple <= %.2f%% | %d vars | budget %d evals\n"
                 "  operating point: %.4g A - %.4g rpm - gamma %.4g deg - coil %.4g C - %d steps/T\n"
                 "  screening deviations: %s",
                 ripple_max, len(names), budget, I, rpm, g,
                 float(ev["coil_temp_c"]), int(ev["steps_per_period"]),
                 ", ".join("{}=±{:g}".format(n, base_delta[n]) for n in names))

        _RIPPLE_PEN_LAM["v"] = _AUTO_RIPPLE_LAMBDA
        _RIPPLE_PEN_LAM["v0"] = _AUTO_RIPPLE_LAMBDA
        _THD_PEN["lam"] = 0.0
        _reset_run_limits()

        with _descent_lock:
            _descent_state["phase"] = "baseline"
        _save_descent_state()

        x_cur = dict(x0)                     # the loaded machine itself, no value rounded (see _start_design)
        b = _eval_at(x_cur, I)
        if not b.get("ok"):
            _end_without_reference("baseline eval failed — the CURRENT design does not "
                                   "evaluate at this operating point: {}".format(b.get("error")))
            return
        base = b["res"]
        memo[_pkey(x_cur)] = base
        baseline_x = dict(x_cur)
        _pub_pt(all_pts, b, "baseline")
        bump = float(plan["current_bump_pct"])
        bb = _eval_at(x_cur, I * (1.0 + bump / 100.0))
        if not bb.get("ok"):
            _end_without_reference("baseline LINE failed — the second reference sim at "
                                   "I x {:.2f} did not evaluate ({}), so the perpendicular-"
                                   "distance objective has no reference to measure against."
                                   .format(1.0 + bump / 100.0, bb.get("error")))
            return
        base["_bline"] = _make_bline(base, bb["res"], bump)
        _pub_pt(all_pts, bb, "baseline_bump")   # point B is a measured design too
        with _descent_lock:
            _descent_state["baseline_line"] = dict(base["_bline"])
            _eval_log.set_baseline_line(base["_bline"])

        def _score(m: Optional[Dict[str, Any]]):
            """(cost, F) for one evaluated point — computed NOW, at the current
            ripple λ, so a penalty ramp re-scores every comparison at once."""
            if m is None:
                return None, None
            return _descent_cost(m, base, ripple_max, 1.0, 1.0, 1.0, 1e9)

        def _cost_of(d: Dict[str, float]):
            c, _F = _score(memo.get(_pkey(d)))
            return c

        cost0, F0 = _score(base)
        best = {"x": dict(x_cur), "metrics": base, "cost": cost0, "F": F0}
        cur = {"x": dict(x_cur), "metrics": base, "cost": cost0, "F": F0}

        def _bstate():
            return {"metrics": _msum(best["metrics"]), "cost": round(best["cost"], 6),
                    "F": round(best["F"], 6), "x": dict(best["x"])}

        def _keep_if_best(d: Dict[str, float], m: Dict[str, Any]) -> None:
            """Record any evaluated design that beats the incumbent.  Called for
            every point the run pays for, screening perturbations included — a
            run must never report a worse design than one it already measured."""
            c, F = _score(m)
            if c is not None and c < best["cost"] - _SCREEN_TOL:
                best.update(x=dict(d), metrics=m, cost=c, F=F)
                with _descent_lock:
                    _descent_state["best"] = _bstate()

        def _log_step(phase: str, note: str) -> None:
            history.append({"iter": len(history), "phase": phase,
                            **_msum(cur["metrics"]),
                            "cost": round(cur["cost"], 6), "F": round(cur["F"], 6),
                            "x": {k: round(float(v), 4) for k, v in cur["x"].items()}})
            trajectory.append({"step": len(trajectory), "phase": phase, "note": note,
                               "F": round(float(cur["F"]), 6),
                               "cost": round(float(cur["cost"]), 6),
                               "fem_evals": state["n_evals"],
                               "cache_hits": state["n_cache_pre"] + state["n_cache_self"],
                               "td": cur["metrics"].get("torque_per_mass_Nm_kg"),
                               "eff": cur["metrics"].get("efficiency"),
                               "ripple": cur["metrics"].get("T_ripple_pct"),
                               "x": {k: round(float(v), 4) for k, v in cur["x"].items()}})
            with _descent_lock:
                _descent_state.update(iter=len(history), history=list(history),
                                      best=_bstate(), current=_msum(cur["metrics"]),
                                      n_evals=state["n_evals"])
                _descent_state["auto"] = dict(
                    _descent_state.get("auto") or {},
                    rejects=_reject_block(), trajectory=list(trajectory))
            _save_descent_state()
            log.info("SCREEN %s | F=%+.6g cost=%.6g | td=%.4g eff=%.5g ripple=%s "
                     "| %d FEM evals (%d cache hits) | %s",
                     phase, cur["F"], cur["cost"],
                     float(cur["metrics"].get("torque_per_mass_Nm_kg") or 0.0),
                     float(cur["metrics"].get("efficiency") or 0.0),
                     _ripple_log(cur["metrics"]),
                     state["n_evals"],
                     state["n_cache_pre"] + state["n_cache_self"], note)

        with _descent_lock:
            _descent_state.update(
                running=True, iter=0, phase="screening", n_evals=state["n_evals"],
                baseline=_msum(base), best=_bstate(), current=_msum(base),
                points=list(all_pts), grad={}, error=None,
                variables=[{"name": v["name"], "lo": v["lo"], "hi": v["hi"],
                            "step": v["delta"]} for v in specs])
        _log_step("baseline", "start design, {:.4g} A".format(I))

        def _cancelled() -> bool:
            with _descent_lock:
                return bool(_descent_state["cancel"])

        # ── SCREEN ───────────────────────────────────────────────────────────
        def screen(subset: List[str], scale: float) -> Dict[str, Any]:
            """Perturb each variable in ``subset`` by ±δ·scale around the CURRENT
            design and return the ranked sensitivity table."""
            deltas = {nm: _screen_delta(spec_by[nm]["unit"], spec_by[nm]["is_int"],
                                        scale) for nm in subset}
            wave, side = [], {}
            for nm in subset:
                for sgn, tag in ((+1.0, "plus"), (-1.0, "minus")):
                    if cur["x"][nm] + sgn * deltas[nm] < float(spec_by[nm]["lo"]) - 1e-12:
                        continue          # −δ would leave the physical half-line
                    d = moved(cur["x"], {nm: sgn * deltas[nm]})
                    if _pkey(d) == _pkey(cur["x"]):
                        continue          # quantised back onto the current point
                    side[(nm, tag)] = d
                    wave.append(d)
            with _descent_lock:
                _descent_state["phase"] = "screening"
            _eval_batch(wave)
            c_plus, c_minus, F_plus, F_minus = {}, {}, {}, {}
            for (nm, tag), d in side.items():
                c, F = _score(memo.get(_pkey(d)))
                if c is None:
                    continue
                (c_plus if tag == "plus" else c_minus)[nm] = c
                (F_plus if tag == "plus" else F_minus)[nm] = F
            # the step really taken: from a value off the grid, or against a bound, it is not the ordered one
            for nm in subset:
                took = [abs(side[(nm, t)][nm] - cur["x"][nm]) for t, m in (("plus", c_plus), ("minus", c_minus)) if nm in m]
                if took:
                    deltas[nm] = sum(took) / len(took)
            rows = _screen_rows(subset, [deltas[nm] for nm in subset], cur["cost"],
                                c_plus, c_minus, F_plus, F_minus)
            noise = _screen_noise_floor(rows)
            tab = {"rows": rows, "noise_floor": noise, "scale": scale,
                   "n_vars": len(subset), "at_F": cur["F"]}
            log.info("SCREEN table (delta x%.3g, noise floor %.3g):\n%s", scale, noise,
                     "\n".join(
                         "  {:<22} influence {:>10.3g}  slope {:>11.4g}  move {:+.0f}"
                         "  jitter {:>9}  {}".format(
                             r["name"], r["influence"], r["slope"], r["direction"],
                             ("{:.3g}".format(r["jitter"]) if r["jitter"] is not None
                              else "—"),
                             ("UNMEASURED" if not r["measured"] else
                              "one-sided" if r["one_sided"] else
                              "inert" if r["influence"] <= noise else ""))
                         for r in rows))
            with _descent_lock:
                _descent_state["auto"] = dict(
                    _descent_state.get("auto") or {},
                    sensitivity={"noise_floor": noise, "scale": scale,
                                 "rows": [{k: r.get(k) for k in
                                           ("name", "influence", "slope", "slope_F",
                                            "direction", "jitter", "one_sided",
                                            "measured")}
                                          for r in rows]})
            return tab

        # ── LINE SEARCH ──────────────────────────────────────────────────────
        def line_search(step: Dict[str, float], phase: str, label: str) -> bool:
            """Try α·step for every α in _SCREEN_ALPHAS — independent points, one
            parallel wave — and ACCEPT the best if it lowers the cost.  Returns
            whether the design moved."""
            if not step:
                return False
            cand = {}
            for a in _SCREEN_ALPHAS:
                d = moved(cur["x"], {nm: a * s for nm, s in step.items()})
                if _pkey(d) != _pkey(cur["x"]):
                    cand[a] = d
            if not cand:
                log.info("SCREEN: %s — every step quantised back onto the current "
                         "design (grid 0.1 mm, 0.01 without a unit); nothing to try", label)
                return False
            with _descent_lock:
                _descent_state["phase"] = phase
            _eval_batch(list(cand.values()))
            scored = []
            for a, d in cand.items():
                c, F = _score(memo.get(_pkey(d)))
                if c is not None:
                    scored.append((c, a, d, F))
            if not scored:
                log.info("SCREEN: %s — no candidate on the line evaluated", label)
                return False
            scored.sort(key=lambda t: t[0])
            c, a, d, F = scored[0]
            if c >= cur["cost"] - _SCREEN_TOL:
                log.info("SCREEN: %s — best on the line (alpha %.2g) costs %.6g, "
                         "not better than %.6g; rejected", label, a, c, cur["cost"])
                return False
            moves = ", ".join("{} {:+.3g}".format(nm, d[nm] - cur["x"][nm])
                              for nm in sorted(step)
                              if abs(d[nm] - cur["x"][nm]) > 1e-9)
            cur.update(x=dict(d), metrics=memo[_pkey(d)], cost=c, F=F)
            if c < best["cost"] - _SCREEN_TOL:
                best.update(x=dict(d), metrics=memo[_pkey(d)], cost=c, F=F)
            _log_step(phase, "{} | alpha {:g} | {}".format(label, a, moves or "—"))
            # Penalty continuation — the same machinery the CMA route uses.
            ramp = _ripple_ramp_step(cur["metrics"], ripple_max, len(history))
            if ramp is not None:
                cur["cost"], cur["F"] = _score(cur["metrics"])
                best["cost"], best["F"] = _score(best["metrics"])
                with _descent_lock:
                    _descent_state.setdefault("range_events", []).append(dict(ramp))
                    _descent_state["best"] = _bstate()
            return True

        # ── the run ──────────────────────────────────────────────────────────
        scale = 1.0
        active: List[str] = []
        table = screen(list(names), scale)
        _log_step("screening", "opening screen over all {} variables, {} FEM evals"
                  .format(len(names), state["n_evals"]))
        stop_reason = "budget"

        while True:
            if _cancelled():
                stop_reason = "cancelled"
                break
            if _spent() >= budget:
                stop_reason = "budget"
                break

            # DESCENT on the influential set ─────────────────────────────────
            pick = _screen_pick_k(table["rows"], table["noise_floor"])
            active = list(pick["names"])
            log.info("SCREEN: descending on %d of %d variables — %s (%s)",
                     pick["k"], len(names), ", ".join(active) or "none", pick["why"])
            with _descent_lock:
                _descent_state["auto"] = dict(_descent_state.get("auto") or {},
                                              active_set=list(active),
                                              active_why=pick["why"])
            while active and _spent() < budget and not _cancelled():
                if not line_search(_screen_step(table["rows"], active), "descent",
                                   "descent on " + "+".join(active)):
                    break
                # The gradient ROTATES as the design moves — re-screen the active
                # set (2k evals) before taking another step along a stale one.
                if _spent() >= budget:
                    break
                table = screen(active, scale)

            # The active set stalled.  Before abandoning it, re-screen EVERYTHING
            # once: the influential set at the new point may not be the old one.
            if _spent() < budget and not _cancelled():
                table = screen(list(names), scale)
                pick2 = _screen_pick_k(table["rows"], table["noise_floor"])
                if set(pick2["names"]) != set(active) and pick2["names"]:
                    log.info("SCREEN: full re-screen moved the influential set to "
                             "%s — descending again", ", ".join(pick2["names"]))
                    if line_search(_screen_step(table["rows"], pick2["names"]),
                                   "descent", "descent on " + "+".join(pick2["names"])):
                        active = list(pick2["names"])
                        continue

            # POLISH the rest, in the user's groups of ≤4 ─────────────────────
            rest = [r["name"] for r in table["rows"]
                    if r["name"] not in set(active) and r.get("measured")]
            polished = False
            with _descent_lock:
                _descent_state["phase"] = "polish"
            for grp in _screen_groups(rest, _SCREEN_GROUP):
                if _spent() >= budget or _cancelled():
                    break
                gt = screen(grp, scale)
                if line_search(_screen_step(gt["rows"], grp), "polish",
                               "polish " + "+".join(grp)):
                    polished = True
            if polished:
                # Polish paid — the influential set may have shifted, so go back
                # and descend from the new point rather than declaring victory.
                if _spent() < budget and not _cancelled():
                    table = screen(list(names), scale)
                continue

            # Neither the influential set nor the polish groups paid at this δ.
            # (There is no point lapping again at the same deviation: the descent
            # inner loop already ran to exhaustion, the full re-screen already
            # retried, and every point is memoised — a repeat lap would measure
            # the identical numbers.)  So halve δ once, down to the floor, and
            # try the whole cycle again — the user's "fine-tuning", finer.
            if scale * _SCREEN_SHRINK >= _SCREEN_MIN_SHRINK - 1e-12 \
                    and _spent() < budget and not _cancelled():
                scale *= _SCREEN_SHRINK
                log.info("SCREEN: no improvement at this deviation — shrinking "
                         "delta to x%.3g of the screening value", scale)
                with _descent_lock:
                    _descent_state.setdefault("range_events", []).append({
                        "iter": len(history), "name": "screen_delta", "side": "shrink",
                        "to": round(scale, 4),
                        "why": "a full descent+polish round measured no improvement"})
                table = screen(list(names), scale)
                continue
            stop_reason = "converged"
            break

        if _cancelled():
            stop_reason = "cancelled"
        log.info("SCREEN: stopping — %s", stop_reason)

        with _descent_lock:
            _descent_state["phase"] = "final_validation"
        _save_descent_state()
        validation = ({"status": "failed", "reason": "run was cancelled"}
                      if stop_reason == "cancelled" else
                      _finalize_standard_shortlist(
                          points=all_pts, best_x=best["x"],
                          best_metrics=best["metrics"], coarse_base=base,
                          base_x=baseline_x, base_current=I, bump_pct=bump,
                          evaluate=lambda d, cur: _eval_at(d, cur, _FINAL_PURPOSE),
                          score=lambda m, b: _descent_cost(
                              m, b, ripple_max, 1.0, 1.0, 1.0, 1e9),
                          publish=lambda out: _pub_pt(all_pts, out, "final_baseline")))
        rj = _reject_block()
        result = {
            "best": {"x": best["x"],
                     "overrides": {k: round(float(v), 4) for k, v in best["x"].items()},
                     "metrics": _msum(best["metrics"]), "cost": round(best["cost"], 6),
                     "F": round(best["F"], 6)},
            "baseline": _msum(base), "history": list(history),
            "n_evals": state["n_evals"], "cache_hits": rj["cache_hits"],
            "operating_point": op, "ripple_max_pct": ripple_max,
            "baseline_line": base.get("_bline"),
            "algorithm": "screening_descent", "auto": True, "mode": "screen",
            "rejects": rj, "stop_reason": stop_reason,
            "trajectory": list(trajectory),
            "sensitivity": {"noise_floor": table["noise_floor"],
                            "scale": table["scale"], "rows": table["rows"]},
            "active_set": list(active),
            "delta": dict(base_delta),
        }
        certified = _publish_standard_final(result, validation, all_pts)
        with _descent_lock:
            _descent_state["auto"] = dict(_descent_state.get("auto") or {},
                                          rejects=rj, n_evals=state["n_evals"],
                                          stop_reason=stop_reason)
        if not certified:
            return
        log.info("SCREEN done | %d FEM evals + %d cache hits | %d fenced | best "
                 "F=%+.6g ripple %s (gate %.3g%%) td=%.4g eff=%.5g",
                 state["n_evals"], rj["cache_hits"], rj["rejected"], best["F"],
                 _ripple_log(best["metrics"]), ripple_max,
                 float(best["metrics"].get("torque_per_mass_Nm_kg") or 0.0),
                 float(best["metrics"].get("efficiency") or 0.0))

        try:
            pt = _auto_compare_point(bucket, point_name, plan, result)
            with _descent_lock:
                _descent_state["auto"] = dict(
                    _descent_state.get("auto") or {},
                    compare_point={"id": pt.get("id"), "name": pt.get("name")})
        except Exception as _e:   # noqa: BLE001 — a failed save must not lose the run
            log.warning("screen: could not save the compare point: %s", _e)
            with _descent_lock:
                _descent_state["auto"] = dict(_descent_state.get("auto") or {},
                                              compare_point_error=str(_e))
    except Exception as e:  # noqa: BLE001
        log.exception("screening descent failed")
        with _descent_lock:
            _descent_state["error"] = str(e)
    finally:
        with _descent_lock:
            _descent_state["running"] = False
            _descent_state["phase"] = "done"
            _final = dict(_descent_state)
        _save_descent_state()
        # …and keep this run under its own name.  The live store holds ONE run:
        # without this, launching the next search destroys the finished cloud,
        # which is the deliverable of a stage-1 free search (measured: 383
        # designs gone the moment stage 2 started).
        _archive_descent_run(_final)
        _save_eval_rate()


def _auto_result_metrics(m: Dict[str, Any], rpm: float, geo_sig: str) -> Dict[str, Any]:
    """Optimizer metrics re-keyed into the Compare tab's result vocabulary (the
    one PhysicsDashboard writes), so an auto point renders in the same columns
    as a hand-saved simulation instead of showing blanks."""
    out = {
        "T_em_avg_Nm": m.get("T_em_Nm"),
        "efficiency": m.get("efficiency"),
        "torque_per_mass_Nm_kg": m.get("torque_per_mass"),
        "T_ripple_pct": m.get("T_ripple_pct"),
        "mass_total_kg": m.get("mass_total_kg"),
        "P_loss_total_W": m.get("P_loss_total_W"),
        "P_core_W": m.get("P_core_W"),
        "P_stranded_W": m.get("P_stranded_W"),
        "P_solid_W": m.get("P_solid_W"),
        "P_mech_W": m.get("P_mech_W"),
        "J_coil_A_per_mm2": m.get("J_coil_A_per_mm2"),
        "KV_rpm_per_V_line": m.get("KV_rpm_per_V_line"),
        "power_per_mass_W_kg": m.get("power_per_mass_W_kg"),
        "loss_density_W_kg": m.get("loss_density_W_kg"),
        "V_phase_peak_V": m.get("V_peak"),
        "V_line_peak_V": m.get("V_line_peak_V"),
        "I_phase_rms_A": m.get("I_phase_rms_A") or m.get("current_a"),
        "THD_LL_pct": m.get("THD_LL_pct"),
        "Kt_Nm_per_Arms": m.get("Kt_Nm_per_Arms"),
        "shaft_convention": m.get("shaft_convention"),
        "T_shaft_Nm": m.get("T_shaft_Nm"),
        "op_mode": m.get("op_mode"),
        "shaft_conv": 1 if m.get("shaft_convention") == _SHAFT_CONVENTION else None,
        "rpm": rpm,
        # The machine stamp travels WITH the numbers (stale-machine doctrine):
        # these results were solved on THIS cross-section and no other.
        "_geoSig": geo_sig,
    }
    return {k: v for k, v in out.items() if v is not None}


def _auto_compare_point(bucket: str, name: str, plan: Dict[str, Any],
                        result: Dict[str, Any]) -> Dict[str, Any]:
    """File the optimized design in the Compare library: full geometry, the
    metrics it was scored on, and the provenance that says where it came from.

    Stamped with the geometry signature of the OPTIMIZED cross-section — both
    `geo_sig` and `geo_sig_solved`, because for this row they are by construction
    the same machine (the numbers came from evaluating exactly this geometry)."""
    if (result.get("final_validation") or {}).get("status") != "certified" \
            or not result.get("best"):
        raise ValueError("standard 6x validation is required before saving a winner")
    from motor_ai_sim.routes.saved_sims import append_sim

    cfg = get_config()
    geo = {k: v for k, v in (cfg.get("geometry") or {}).items()
           if isinstance(v, (int, float)) and not isinstance(v, bool)}
    geo.update({k: float(v) for k, v in (result["best"]["overrides"] or {}).items()})
    sig = _geo_signature(geo)
    op = plan["operating_point"]
    ev = plan["eval"]
    m = result["best"]["metrics"]
    b = result.get("baseline") or {}

    params = {}
    for part, mat in {**(cfg.get("materials") or {}), **((get_request_materials() or {}).get("assignment") or {})}.items():
        if isinstance(mat, str) and mat:
            params["mat_{}".format(part)] = mat
    params.update({
        "geo_sig": sig, "geo_sig_solved": sig,
        "I_phase_rms": m.get("current_a", op["current_a"]),
        "gamma_deg": op["gamma_deg"], "rpm": op["rpm"],
        "coil_temp_c": ev["coil_temp_c"],
        "end_winding_factor": ev["end_winding_factor"],
        # The winding the RUN was planned with, not whatever the config says by
        # the time the result is written — a 12-hour run outlives the panel.
        "connection": (op.get("connection")
                       or (cfg.get("simulation") or {}).get("connection")),
        "steps_per_period": int(round(float(m["cogging_cycles_per_electrical_period"])
                                      * float(m["cogging_raw_samples_per_cycle"]))),
        "steps_per_period_requested": ev["steps_per_period"],
        "src_sampling_purpose": m["cogging_sampling_purpose"],
        "src_final_quality_sufficient": m["cogging_sampling_final_quality_sufficient"],
        "src_final_shortlist_only": bool((result.get("final_validation") or {}).get("shortlist_only")),
        "n_sectors": ev["n_sectors"], "mesh_size_mm": ev["mesh_size_mm"],
        "min_size_mm": ev["min_size_mm"],
        # ── provenance: what produced this row ──────────────────────────────
        "src": "auto_optimizer",
        "src_mode": plan.get("mode", _AUTO_DEFAULT_MODE),
        "src_algorithm": result.get("algorithm"),
        "src_objective": plan["objective"],
        "src_ripple_max_pct": plan["ripple_max_pct"],
        "src_ripple_lambda": plan["ripple_penalty_lambda"],
        "src_n_evals": result.get("n_evals"),
        "src_rejected": (result.get("rejects") or {}).get("rejected"),
        # The objective's own verdict on this row, stored WITH it: F is the
        # signed perpendicular distance above the current-only baseline line, so
        # F < 0 means this design does not beat simply raising the current.  A
        # stored point that outlives the session must carry that judgement, or
        # it will later be read as "the optimizer's answer" with no sign attached.
        "src_F_above_baseline": result.get("best", {}).get("F"),
        "src_beats_current_only": bool((result.get("best", {}).get("F") or 0) > 0),
        "src_variables": ",".join(v["name"] for v in plan["variables"]),
        "src_baseline_T_em_Nm": b.get("T_em_Nm"),
        "src_baseline_ripple_pct": b.get("T_ripple_pct"),
        "src_element_order": ev["element_order"],
        "src_created": datetime.now().isoformat(timespec="seconds"),
    })
    params.update(geo)
    from motor_ai_sim.simulation.geometry_2d import coils_tag, slots_of
    placed = coils_tag(slots_of(geo))
    return append_sim(bucket, name, params,
                      {**_auto_result_metrics(m, float(op["rpm"]), sig),
                       **({"coil_placement": placed} if placed else {})})


class AutoOptRequest(BaseModel):
    """The whole user-facing surface of a one-click optimization: ONE number —
    plus WHICH SEARCH runs it, because the two available searches answer
    different questions and only the engineer knows which one is being asked."""
    run_settings: Optional[RunSettingsIn] = None   # the panel's resolved run settings (run_settings.py)
    magnet_temp_c: Optional[float] = Field(None, ge=_MAGNET_T_MIN, le=_MAGNET_T_MAX)   # opt-in: the Simulation tab's typed magnet temperature (None = the card as written)
    max_ripple_pct: float
    # 'cmaes'  — global population search; explores, can change basin, needs
    #            O(N²) evals before its covariance means anything.
    # 'screen' — the engineer's method: screen every variable by ±δ, descend the
    #            influential ones, polish with the rest.  Local, but it starts
    #            paying after 2N evals.  See docs/SCREENING_DESCENT.md.
    mode: str = _AUTO_DEFAULT_MODE
    # Everything below is an escape hatch, not a knob the simple card shows.
    budget_evals: int = 0        # 0 = the standing default
    point_name: str = ""         # override the auto_ripple<NN>_<date> name
    run_id: str = ""
    fast2d: Optional[bool] = None


def _auto_point_name(req: "AutoOptRequest") -> str:
    if (req.point_name or "").strip():
        return req.point_name.strip()[:80]
    # The mode is part of the NAME, not just the provenance: two rows in Compare
    # that differ only in which search produced them must be tellable apart at a
    # glance, or a comparison of the two algorithms cannot be read off the table.
    md = str(getattr(req, "mode", _AUTO_DEFAULT_MODE) or _AUTO_DEFAULT_MODE).lower()
    return "auto{}_ripple{:02d}_{}".format(
        "" if md == "cmaes" else "_" + md,
        int(round(float(req.max_ripple_pct))), datetime.now().strftime("%Y%m%d"))


@router.post("/auto/plan")
def auto_plan(req: AutoOptRequest):
    """Assemble the run WITHOUT launching it and quote what it will cost.

    Project rule: a run says what it costs before it starts.  This is the
    pre-flight the Run button shows — the assembled operating point, objective,
    variables with their initial steps, and n_evals x measured s/eval."""
    plan = _auto_assemble(req.max_ripple_pct, req.budget_evals, req.mode, req.run_settings, req.magnet_temp_c)
    return {"plan": plan, "point_name": _auto_point_name(req)}


@router.post("/auto")
def auto_start(req: AutoOptRequest, request: Request):
    """One-click optimization: the user gives the max torque ripple and the
    search mode, this route assembles the rest from the project's standing
    conventions and launches it.  Progress on the existing optimizer channel
    (GET /api/optimization/descent/progress) for BOTH modes, so every chart, the
    Apply path and the eval-param restore keep working unchanged."""
    with _descent_lock:
        if _descent_state["running"]:
            raise HTTPException(status_code=409,
                                detail="an optimization is already running")

    _intent = _campaign_fast2d(_request_fast2d(req))
    plan = _auto_assemble(req.max_ripple_pct, req.budget_evals, req.mode, req.run_settings, req.magnet_temp_c)
    _mode, _refusal = _campaign_choice(
        req, {**plan["eval"], "rpm": plan["operating_point"]["rpm"]})
    plan["fast2d_requested"] = _mode
    name = _auto_point_name(req)
    try:
        from motor_ai_sim.routes.saved_sims import bucket_for
        bucket = bucket_for(request)
    except Exception:   # noqa: BLE001
        bucket = "local"

    with _descent_lock:
        _descent_external[0] = False   # this process owns the flag now
        for key in ("fast2d_intent", "fast2d_refusal", "fast2d_note"):
            _descent_state.pop(key, None)
        _descent_state.update({
            "running": True, "iter": 0, "max_iters": int(plan["generations"]),
            "n_evals": 0, "best": None, "current": None, "history": [],
            "baseline": None, "baseline_line": None, "result": None,
            "final_validation_status": "preliminary",
            "apply_eligible": False, "final_validation": None,
            "phase": "starting", "points": [], "grad": {}, "mtpa_gamma_deg": None,
            "variables": [], "boundary": [], "walk_round": 1, "walk_rounds": 1,
            "converged": False, "range_events": [], "seeded_from_surrogate": False,
            # A fresh, user-started run was not interrupted by anything —
            # clear whatever a previous crashed run left stamped here.
            "interrupted_by_restart": None,
            # WHICH MACHINE (item 5c) — see descent_start.
            "machine_fp_excl": sorted(v["name"] for v in plan["variables"]),
            "machine_fp": _config_fingerprint(
                tuple(sorted(v["name"] for v in plan["variables"]))),
            "operating_point": dict(plan["operating_point"]),
            "rechecks": [],
            # Pinned so applying the result RESTORES the eval settings into the
            # Simulation tab — else re-running the Sim would not reproduce it.
            "eval_params": {
                "element_order": plan["eval"]["element_order"],
                "demag": bool(plan["eval"].get("demag", False)),
                "steps_per_period": plan["eval"]["steps_per_period"],
                "n_sectors": plan["eval"]["n_sectors"],
                "gap_layers": plan["eval"]["gap_layers"],
                "coil_temp_c": plan["eval"]["coil_temp_c"],
                "magnet": plan["eval"].get("magnet"),
                "pole_copy": plan["eval"]["pole_copy"],
                "torque_filter": plan["eval"]["torque_filter"],
                "rotor_eddy": plan["eval"]["rotor_eddy"],
                "end_winding_factor": plan["eval"]["end_winding_factor"],
                "structured_gap": plan["eval"]["structured_gap"],
                "airgap_macro": plan["eval"]["airgap_macro"],
                "iron_template": plan["eval"]["iron_template"],
                "geo_mesh": plan["eval"]["geo_mesh"],
                "mesh_size_mm": plan["eval"]["mesh_size_mm"],
                "min_size_mm": plan["eval"]["min_size_mm"]},
            **({"mesh_preset": plan["run_settings"]} if plan.get("run_settings") else {}),
            "auto": {"max_ripple_pct": plan["ripple_max_pct"],
                     "objective": plan["objective"],
                     "mode": plan["mode"],
                     "budget_evals": plan["budget_evals"],
                     "population": plan["population"],
                     "generations": plan["generations"],
                     "operating_point": plan["operating_point"],
                     "cost": plan["cost"],
                     "point_name": name,
                     "sigma": {v["name"]: v["sigma"] for v in plan["variables"]},
                     "delta": {v["name"]: v["delta"] for v in plan["variables"]},
                     "rejects": None},
            "run_id": req.run_id, "error": None, "cancel": False,
            "fast2d_requested": plan["fast2d_requested"],
            **({"fast2d_intent": True} if _intent else {}),
            **({"fast2d_refusal": _refusal,
                "fast2d_note": _campaign_note(_refusal)} if _refusal else
               ({"fast2d_note": _campaign_note(None)} if _mode else {}))})

    worker = _screen_worker if plan["mode"] == "screen" else _auto_worker
    threading.Thread(target=_WSP.bind(_bind_fast2d(_bind_run_settings(worker), _mode)),    # Stage 3: carry the workspace
                     args=(plan, req.run_id, bucket, name),
                     **({"kwargs": {"run_magnet_temp_c": float(plan["eval"]["magnet_temp_c"])}}
                        if plan["eval"].get("magnet_temp_c") is not None else {}),
                     daemon=True).start()
    return {"started": True, "run_id": req.run_id, "plan": plan, "point_name": name}


@router.get("/auto/status")
def auto_status():
    """The auto run's state.

    An auto run reports on the SHARED optimizer channel (/descent/progress) so
    that every existing chart, the Apply path and the eval-param restore keep
    working unchanged — but /auto/plan and /auto exist, so /auto/status is the
    name anyone probing this API will reach for first, and a bare 404 there
    reads as "the run vanished".  Same state, plus the one judgement a caller
    should not have to derive: `above_baseline_line`.

    F is the signed perpendicular distance above the current-only baseline line.
    F < 0 means the winner does NOT beat simply raising the current — the
    constraint cost more than the objective bought.  That is a legitimate answer
    to "hold ripple under X", and it must be stated, not left as a number the
    reader is expected to interpret."""
    with _descent_lock:
        if not _descent_state.get("running") or _descent_external[0]:
            _refresh_descent_state_from_disk()
        st = _json_sane(_with_pareto(_public_campaign_state(_descent_state)))
    auto = st.get("auto") or {}
    if not auto.get("objective"):
        raise HTTPException(status_code=404, detail=(
            "no auto-optimization has been run on this server yet — POST "
            "/api/optimization/auto to start one, or GET "
            "/api/optimization/descent/progress for a manual optimizer run"))
    F = ((st.get("best") or {}).get("F")
         if st.get("best") else ((st.get("result") or {}).get("best") or {}).get("F"))
    pareto = st.get("pareto") or None
    verdict = None
    if isinstance(F, (int, float)):
        verdict = (
            "beats the current-only trade-off (above the baseline line)" if F > 0 else
            "does NOT beat simply raising the current: the design sits BELOW the "
            "current-only baseline line, so the ripple gate cost more than the "
            "objective bought")
    # F answers ONE question — "did we beat raising the current". It is, on this
    # machine, ~pure efficiency (1 pp of η = 4.97 Nm/kg), so an F ≤ 0 run can
    # still hold designs that are better on torque AND ripple AND efficiency.
    # That second answer travels next to the first instead of being derived by
    # whoever reads it.
    if pareto and pareto.get("n_dominating"):
        n = int(pareto["n_dominating"])
        verdict = ((verdict + " — but ") if verdict else "") + (
            f"{n} of this run's own candidates beat the starting design on all "
            f"three axes (torque, ripple, efficiency) at the same operating point")
    return {
        "running": st.get("running"), "phase": st.get("phase"),
        "iter": st.get("iter"), "generations": auto.get("generations"),
        "n_evals": st.get("n_evals"), "budget_evals": auto.get("budget_evals"),
        "max_ripple_pct": auto.get("max_ripple_pct"),
        "objective": auto.get("objective"),
        "mode": auto.get("mode") or _AUTO_DEFAULT_MODE,
        # Screening-mode extras — absent for a CMA run, and absent is the honest
        # answer there (a CMA run never measured a sensitivity table).
        "sensitivity": auto.get("sensitivity"),
        "active_set": auto.get("active_set"),
        "trajectory": auto.get("trajectory"),
        "stop_reason": auto.get("stop_reason"),
        "operating_point": auto.get("operating_point"),
        "cost": auto.get("cost"), "rejects": auto.get("rejects"),
        "point_name": auto.get("point_name"),
        "compare_point": auto.get("compare_point"),
        "baseline": st.get("baseline"),
        "best": st.get("best"), "F": F,
        "final_validation_status": st.get("final_validation_status", "preliminary"),
        "apply_eligible": bool(st.get("apply_eligible")),
        "final_validation": st.get("final_validation"),
        "above_baseline_line": (None if F is None else bool(F > 0)),
        # Pareto-dominance over the run's own cloud, at the run's own operating
        # point (counts only — the flagged points themselves ride on
        # /descent/progress, where the cloud already lives).
        "pareto": pareto,
        "verdict": verdict,
        "error": st.get("error"),
        # Set only when the state shown was adopted from a checkpoint written
        # WHILE a worker thought it was still going, with nothing to finish it
        # since (see _load_descent_state) — a restart cut the run off, and
        # `phase`/`best`/`n_evals` above are its last completed generation,
        # not a finished result.  2026-09-19: never let this read as "done".
        "interrupted_by_restart": st.get("interrupted_by_restart"),
        "progress_channel": "/api/optimization/descent/progress",
    }


class AutoPointRequest(BaseModel):
    name: str = ""


@router.post("/auto/compare_point")
def auto_save_compare_point(req: AutoPointRequest, request: Request):
    """Re-file the last auto result as a Compare point (the panel's explicit
    'Save as Compare point' button).  Same builder the run uses on completion,
    so a manual save and an automatic one are the same row.

    The row holds the geometry and the materials of the LOADED machine with the winner's values laid over it, so the loaded machine
    must still be the run's; its mesh, steps and temperatures are the run's own, not what the tabs say now."""
    with _descent_lock:
        st = dict(_descent_state)
    result = dict(st.get("result") or {})
    auto = dict(st.get("auto") or {})
    if not result or not result.get("auto"):
        raise HTTPException(status_code=404,
                            detail="no finished auto-optimization to save")
    if (result.get("final_validation") or {}).get("status") != "certified":
        raise HTTPException(status_code=409,
                            detail="final standard 6x validation did not pass")
    if st.get("machine_fp") and st["machine_fp"] != _config_fingerprint(tuple(st.get("machine_fp_excl") or ())):
        raise HTTPException(status_code=409, detail="the loaded machine is not the one this optimization ran on; "
                                                    "load that machine to save the result")
    plan = _auto_assemble(float(auto.get("max_ripple_pct", 5.0)),
                          int(auto.get("budget_evals", 0) or 0),
                          str(auto.get("mode") or _AUTO_DEFAULT_MODE))
    plan["operating_point"] = auto.get("operating_point") or plan["operating_point"]
    plan["eval"].update({k: v for k, v in (st.get("eval_params") or {}).items() if k in plan["eval"] and v is not None})
    try:
        from motor_ai_sim.routes.saved_sims import bucket_for
        bucket = bucket_for(request)
    except Exception:   # noqa: BLE001
        bucket = "local"
    pt = _auto_compare_point(bucket, (req.name or auto.get("point_name") or "auto"),
                             plan, result)
    return {"saved": True, "id": pt.get("id"), "name": pt.get("name")}
