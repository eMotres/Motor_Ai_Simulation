"""Motor 'garage' — a library of ready-made motor designs.

Each preset bundles a full geometry parameter set plus the operating point
(current / rpm / load-angle gamma).  Applying a preset writes those values into
config/motor_config.yaml and flushes the geometry + simulation caches, so the
whole app (Geometry, Mesh, Simulation) switches to that motor.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os as _os
from pathlib import Path
from typing import Optional

import yaml
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from motor_ai_sim.auth import (
    ADMIN_OWNER as _ADMIN_OWNER,
    caller_identity as _caller_identity,
    require_admin as _require_admin,
)
from motor_ai_sim.json_store import (
    mutate_json as _mutate_json,
    read_json as _read_json,
)
from motor_ai_sim.routes._validation import reject as _reject

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/presets", tags=["presets"])

_ROOT = Path(__file__).parent.parent.parent.parent
# MOTOR_AI_SIM_PRESETS / MOTOR_AI_SIM_CONFIG redirect the two stores that decide
# WHICH machine is loaded, so a test run cannot overwrite the user's motors —
# see motor_ai_sim/config.py for what happened when it could.
#
# Migration Stage 1: all three are resolved PER CALL against the caller's
# workspace.  ``MOTOR_AI_SIM_PRESETS`` still wins outright where it is set (the
# suite sets it), and with nothing set ``workspace.root()`` is the very folder
# these constants named — so this machine reads and writes the same three files
# it always did.  The NAMES survive: five test modules monkeypatch them, and a
# value in the module dict wins over the resolver.
_PRESETS_ENV = (Path(_env).expanduser().resolve()
                if (_env := _os.environ.get("MOTOR_AI_SIM_PRESETS", "").strip())
                else None)


def _presets_path() -> Path:
    _ov = globals().get("_PRESETS_PATH")
    if _ov is not None:
        return Path(str(_ov))
    if _PRESETS_ENV is not None:
        return _PRESETS_ENV
    from motor_ai_sim.workspace import root as _ws_root
    return _ws_root() / "motor_presets.json"


def _config_path() -> Path:
    _ov = globals().get("_CONFIG_PATH")
    if _ov is not None:
        return Path(str(_ov))
    from motor_ai_sim.config import config_path as _resolve_cfg_path
    return Path(str(_resolve_cfg_path()))


# The catalog goes WHERE THE CONFIG GOES (2026-09-15).  It was pinned to the
# repo's own config/ while `_config_path()` right above it followed the redirect,
# so a redirected process saved its preset into the sandbox and upserted the
# card into the user's real catalog — half the save on each machine.  family.py
# already derives it this way.  With no env var set: unchanged.
def _catalog_path() -> Path:
    _ov = globals().get("_CATALOG_PATH")
    if _ov is not None:
        return Path(str(_ov))
    from motor_ai_sim.workspace import root as _ws_root
    return _ws_root() / "motor_catalog.json"


def __getattr__(name):
    _r = {"_PRESETS_PATH": _presets_path, "_CONFIG_PATH": _config_path,
          "_CATALOG_PATH": _catalog_path}.get(name)
    if _r is None:
        raise AttributeError(name)
    return _r()


def _now_utc_iso() -> str:
    """The moment of a save, as a tz-aware ISO-8601 UTC string.

    `updated_at` next to it is a NAIVE local timestamp (kept for the readers that
    already parse it), which a browser cannot place on a timeline: "2026-08-04T07:36:33"
    is a different instant on every machine that reads it.  `saved_at` carries the
    offset, so "saved 2 h ago" on a card is a fact rather than a guess about the
    server's timezone.
    """
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _thumb_path_d(geom, c: float, s: float) -> str:
    """Shapely Polygon/MultiPolygon -> SVG path 'd' (mm->view units, y flipped)."""
    if geom is None or getattr(geom, "is_empty", True):
        return ""
    geoms = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    parts = []
    for g in geoms:
        if g.is_empty:
            continue
        # WIND THE RINGS so a hole is a hole in BOTH renderers.  The SVG carries
        # `fill-rule="evenodd"` and does not care, but the report draws this
        # same path with matplotlib, which fills by the NONZERO rule — and with
        # both rings wound the same way the retaining band came out as a solid
        # disc over the magnets (2026-09-10).  `orient` makes the exterior
        # counter-clockwise and every interior clockwise, which both rules read
        # as a hole.
        try:
            from shapely.geometry.polygon import orient as _orient
            g = _orient(g, 1.0)
        except Exception:                                   # noqa: BLE001
            pass
        for ring in [g.exterior, *g.interiors]:
            pts = list(ring.coords)
            if len(pts) < 3:
                continue
            d = " L ".join(f"{c + x * s:.2f} {c - y * s:.2f}" for x, y in pts)
            parts.append("M " + d + " Z")
    return " ".join(parts)


#: WHAT THIS DRAWING LOOKS LIKE, as a number.
#:
#: The die stores its `thumb_svg` and only regenerates it when the geometry is
#: synced from a live save — so a change to THIS function reached no existing
#: machine, and the report went on printing a cross-section with no band and the
#: old palette long after both were fixed (user 2026-09-10, twice: "why didn't
#: you draw the sleeve in the first picture", then "Machine has no band again
#: and the colours are wrong").  Bumping this makes every reader able to tell a stale drawing from a
#: current one and redraw it; see `report.thumb_svg_for`.
#:
#: 1 = the original palette, no band.  2 = app colours + the retaining band.
THUMB_SVG_VERSION = 3


def _gen_thumb_svg(geo: dict):
    """Real-geometry cross-section SVG (stator + slots, rotor, coils, magnets by
    polarity, shaft) from the ACTUAL CadQuery geometry — the same themed snapshot
    the prebuilt catalog cards use (design_runs/gen_thumbnails.py). Returns the SVG
    string, or None if the geometry can't be built (card falls back to a schematic)."""
    try:
        from motor_ai_sim.cadquery_geometry import CadQueryMotor
        C, VIEW, MARGIN = 60.0, 120.0, 4.0
        # THE APP'S OWN PART COLOURS (user 2026-09-10: "take all the colours
        # from our geometry").  Copied from `web/src/lib/partColors.ts`, which every
        # surface that shows a part already reads — the 3-D and 2-D viewers, the
        # component tree swatches, the material chips.  A thumbnail in its own
        # palette made the same magnet a different colour in the document and on
        # the screen.
        COL = dict(stator="#42526b", rotor="#394860", shaft="#2b3648",
                   sleeve="#1f2937", coil="#e0821a",
                   magN="#e02718", magS="#2e86ff", edge="#46597a")
        m = CadQueryMotor()
        m.set_parameters(geo)
        P = m.get_2d_polygons()
        R = float(m.parameters["stator_outer_radius"])
        s = (VIEW / 2 - MARGIN) / R
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" '
               f'data-thumb-v="{THUMB_SVG_VERSION}" '
               f'viewBox="0 0 {VIEW:.0f} {VIEW:.0f}">']
        out.append(f'<path d="{_thumb_path_d(P["stator"], C, s)}" fill="{COL["stator"]}" '
                   f'fill-rule="evenodd" stroke="{COL["edge"]}" stroke-width="0.7"/>')
        out.append(f'<path d="{_thumb_path_d(P["rotor"], C, s)}" fill="{COL["rotor"]}" fill-rule="evenodd"/>')
        for c in P.get("coils", []):
            out.append(f'<path d="{_thumb_path_d(c, C, s)}" fill="{COL["coil"]}"/>')
        for poly, pol in P.get("magnets", []):
            out.append(f'<path d="{_thumb_path_d(poly, C, s)}" fill="{COL["magN"] if pol > 0 else COL["magS"]}"/>')
        # …AND THE BAND.  It was simply missing: the drawing showed a rotor with
        # nothing holding the magnets on, which is not the machine (user
        # 2026-09-10, "why didn't you draw the sleeve in the first picture").  Drawn
        # AFTER the magnets because it sits on top of them, and only when the
        # section has one — a sleeveless rotor grows no ring.
        _sl = P.get("sleeve")
        if _sl is not None:
            out.append(f'<path d="{_thumb_path_d(_sl, C, s)}" '
                       f'fill="{COL["sleeve"]}" fill-rule="evenodd"/>')
        # No shaft (owner 2026-10-15): every catalog picture shows the same white rotor bore, whatever the shaft
        # (solid, tube, reference or none) - the pictures must look alike across the catalog.  Some rotors are
        # built solid down to the shaft, so the bore is painted white explicitly at the rotor's inner radius.
        try:
            r_in = float(m.parameters.get("rotor_inner_radius") or 0.0)
        except (TypeError, ValueError):
            r_in = 0.0
        if r_in > 0:
            out.append(f'<circle cx="{C:.2f}" cy="{C:.2f}" r="{r_in * s:.3f}" fill="#ffffff"/>')
        out.append("</svg>")
        return "".join(out)
    except Exception:
        return None


def _mat_name(mid) -> str:
    """Short display name for a material id (N52UH_150C -> N52UH 150C; a maker
    prefix such as the retired Arnold_ is dropped too)."""
    s = str(mid or "").strip()
    for pref in ("Arnold_", "JFE_", "Hitachi_", "Vacuumschmelze_", "VAC_"):
        if s.startswith(pref):
            s = s[len(pref):]
            break
    return s.replace("_", " ")


def _last_transient_summary():
    """The most recent FEM transient result (config/.last_transient.json) so a
    just-saved motor's card carries real torque / power / efficiency / voltage
    (the user simulates a motor, then saves it).

    ONLY if that run was solved on the machine that is loaded now.  This file is
    the last run of ANY motor: simulate the 40 mm, load the 30 mm, save it, and
    the new card was stamped with the 40 mm's torque — a wrong number, on a card,
    presented as measured.  The run carries a fingerprint of its machine since
    the stale-machine sweep; a mismatch (or an unstamped older run, which cannot
    prove anything) means the caller falls back to the deterministic recompute
    instead."""
    try:
        # Beside the config this process is pointed at — the WRITER of this file
        # (routes/simulation._last_transient_path) already resolves it that way,
        # so pinned to the repo's own config/ the two disagreed under a redirect
        # and a sandboxed save stamped its card with the torque of the machine
        # the USER has open.  With no env var set: the same file as before.
        p = Path(str(_config_path())).parent / ".last_transient.json"
        if not p.exists():
            return None
        blob = json.loads(p.read_text(encoding="utf-8"))
        r = blob.get("result")
        if not isinstance(r, dict):
            return None
        try:
            from motor_ai_sim.routes.simulation import _geometry_fingerprint
            live = _geometry_fingerprint()
            saved = r.get("geo_fingerprint")
            from motor_ai_sim.geo_fingerprint import same as _gfp_same
            if not _gfp_same(saved, live):
                log.info("card metrics: ignoring the last transient — it was "
                         "solved on %s, the loaded machine is %s",
                         saved or "an unstamped machine", live)
                return None
        except Exception:
            return None      # cannot prove it is this machine -> do not use it
        return r
    except Exception:
        return None


def _enrich_card_entry(entry: dict, geo: dict, sim: dict, met: dict) -> None:
    """Fill the card with the SAME headline + detail fields the prebuilt motors
    show (power, efficiency, voltage, magnet, steel, length, wire), so user-saved
    cards look identical. Geometry/material fields are deterministic; torque /
    power / eff / voltage come from the saved metrics or the last FEM run."""
    import math

    def _num(v):
        try:
            return float(v)
        except Exception:
            return None

    ml = _num(geo.get("motor_length"))
    if ml:
        entry["length_mm"] = round(ml, 1)
    ww, wh, nw = _num(geo.get("wire_width")), _num(geo.get("wire_height")), _num(geo.get("num_wires_per_slot"))
    if ww and wh and nw:
        entry["wire"] = f"{ww:g}x{wh:g} mm, {int(round(nw))}t"   # ASCII only (no mojibake)

    try:
        from motor_ai_sim.config import get_config
        mats = get_config().get("materials") or {}
        if mats.get("magnet"):
            entry["magnet"] = _mat_name(mats["magnet"])
        if mats.get("stator_core"):
            entry["steel"] = _mat_name(mats["stator_core"])
    except Exception:
        pass

    # Prefer the metrics saved with the motor; else fall back to the last FEM run.
    mm = dict(met or {})
    if not any(mm.get(k) is not None for k in ("efficiency", "T_avg_Nm", "T_em_Nm")):
        mm = _last_transient_summary() or mm

    def _pick(*keys):
        for k in keys:
            v = _num(mm.get(k))
            if v is not None:
                return v
        return None

    tavg = _pick("T_avg_Nm", "T_em_Nm", "torque")
    # Card voltage = LINE-TO-LINE peak of the actual waveforms (what the DC bus
    # must cover).  The PHASE peak is inflated by triplen harmonics that cancel
    # line-to-line, and √3×phase overstates the true LL peak by up to ~25 % on
    # concentrated windings — so no fallback conversion: without an honest LL
    # value the field is dropped (it reappears on the next save/run).
    vpk = _pick("V_line_peak_V", "v_line_peak_v")
    rip = _pick("T_ripple_pct", "ripple_pct", "ripple")
    rpm = _num(sim.get("rpm")) or 0.0
    # the card's power: the run's own P_mech_W (shaft side on the shaft-side
    # convention), never the solver's diagnostic balance P_mech_avg_W (it
    # subtracted the in-field rotor drag a second time and is signed);
    # generators are quoted positive
    pmech = _pick("P_mech_W", "power_w")
    # quoted positive for a generator; a marked motor at no load keeps its negative shaft power
    if pmech is not None and not (mm.get("shaft_convention") == "fe_on_shaft_k3d_v1"
                                  and mm.get("op_mode") != "generator"):
        pmech = abs(pmech)
    pelec = _pick("P_elec_in_W")
    eff = _pick("efficiency", "efficiency_pct")
    if eff is None and pmech and pelec and pelec > 0:
        eff = pmech / pelec     # the FEM result stores the power split, not η directly

    if tavg is not None:
        entry["T_avg_Nm"] = round(tavg, 3)
    if pmech:
        entry["power_w"] = round(pmech, 1)
    elif tavg is not None and rpm > 0:
        entry["power_w"] = round(tavg * 2 * math.pi * rpm / 60.0, 1)
    if eff is not None:
        entry["efficiency_pct"] = round(eff * 100.0 if eff <= 1.0 else eff, 1)
    if vpk is not None:
        entry["voltage_pk_v"] = round(vpk, 1)
    else:
        entry.pop("voltage_pk_v", None)   # never keep a stale PHASE-peak value

    # Active mass: prefer the saved run's summary value; else compute it
    # DETERMINISTICALLY from the preset geometry (same compute_masses as the
    # Simulation summary card — no FEM needed).
    mass = _pick("mass_total_kg", "mass_kg")
    if mass is None:
        try:
            from motor_ai_sim.simulation.geometry_2d import params_from_config as _pfc
            from motor_ai_sim.masses import compute_masses as _cm
            _p = _pfc(geo_override=geo)
            from motor_ai_sim.config import get_config as _gc
            from motor_ai_sim.simulation.geometry_2d import merge_geo_override as _mgo
            # merge_geo_override, not a dict-update: the preset supplies
            # primaries, the config supplies the DERIVED fields, and a plain
            # merge would mass a preset against the active design's counts.
            # the machine ``apply_preset`` would write: a whole preset (six stator fields) drops the live machine's optional keys it does not name
            from motor_ai_sim.geometry.motor_geometry import describes_whole_lamination as _dwl
            _live_geo = dict(_gc().get("geometry", {}))
            _gcfg = _mgo(_live_geo, geo, whole=True, reset="preset") if _dwl(geo) else _mgo(_live_geo, geo)
            mass = float(_cm(_p, _gcfg, k_end=0.0)["total"])
        except Exception:
            mass = None
    if mass is not None:
        entry["mass_kg"] = round(mass, 2)
    if rip is not None:
        entry["ripple_pct"] = round(rip, 1)


#: The card fields this module writes from the preset.  A rewrite owns them completely: one it leaves out (no honest line-to-line voltage, no
#: save time) is deliberately absent and must not come back from the row it replaces.
_CARD_PROJECTED = frozenset((
    "id", "diameter_mm", "name", "topology", "slots", "poles", "rpm", "current_a", "T_avg_Nm", "ripple_pct", "gamma_deg", "description",
    "preset", "owner", "locked", "thumb_svg", "length_mm", "wire", "magnet", "steel", "power_w", "efficiency_pct", "voltage_pk_v", "mass_kg",
    "geo_sig", "updated_at", "saved_at"))
#: Fields that are decisions about the MOTOR, taken elsewhere (the share switch, Configure's typed limits, the tier): true of the motor
#: whatever its geometry is now.
_CARD_DECISIONS = ("visibility", "configure_limits", "tier")


def _carried_card_fields(old: Optional[dict], entry: dict, same_machine: bool) -> dict:
    """What a rewritten card keeps of the row it replaces.

    The card is not only this module's: ``routes/catalog`` stores the characterised passport, the share switch and the typed Configure limits
    on it, a re-baseline its reference numbers.  The decisions stay always; everything else (a passport, reference numbers: results of the
    machine the row described) stays only while the row still describes the same machine - results beside another geometry would be stale."""
    out: dict = {}
    for k, v in (old or {}).items():
        if k in entry or k in _CARD_PROJECTED:
            continue
        if same_machine or k in _CARD_DECISIONS:
            out[k] = v
    return out


def _upsert_catalog_entry(preset_id: str, preset: dict, gen_thumb: bool = True) -> None:
    """Add/update a Motors-catalog card for this preset so saved motors show
    up in the Motors tab and can be re-loaded.

    The card is built here but MERGED into the catalog at write time (see the
    `_mutate_json` at the bottom): generating a thumbnail runs CadQuery and can
    take seconds, and a whole-file write from a document read before that is a
    window in which another motor saved concurrently disappears.  Only this
    card's row is replaced; every other row comes from the file as it stands at
    the moment of writing.  Of its own row it keeps what other writers put there
    (`_carried_card_fields`).  ``gen_thumb=False`` = the geometry was not touched.
    """
    if _catalog_path().exists():
        try:
            cat = json.loads(_catalog_path().read_text(encoding="utf-8"))
        except Exception:
            # A catalog that does not parse must not be REPLACED by a fresh one
            # holding this single card — that turns an unreadable file into a
            # confidently wrong one.  Leave it alone and say so.
            log.error("motor_catalog.json does not parse — card for '%s' not "
                      "written; fix the file rather than let a save rebuild it",
                      preset_id)
            return
    else:
        cat = {}
    geo = preset.get("geometry", {}) or {}
    sim = preset.get("simulation", {}) or {}
    met = preset.get("metrics", {}) or {}

    def _i(v):
        try: return int(round(float(v)))
        except Exception: return 0
    dia = _i(geo.get("stator_diameter"))
    ns = _i(geo.get("num_seg"))
    slots = ns * _i(geo.get("num_slots_per_segment"))
    poles = ns * _i(geo.get("num_poles_per_segment"))
    cid = f"cat_{preset_id}"
    # Real-geometry thumbnail from the ACTUAL geometry, stored inline on the card.
    # Generate on a geometry save; on a mesh/sim-only save reuse the card's
    # existing SVG so it isn't dropped (and we don't rebuild CadQuery needlessly).
    thumb = _gen_thumb_svg(geo) if gen_thumb else None
    if not thumb:
        for _m in cat.get("motors", []):
            if _m.get("id") == cid and _m.get("thumb_svg"):
                thumb = _m["thumb_svg"]
                break
    entry = {
        "id": cid, "diameter_mm": dia or 0, "name": preset.get("name", preset_id),
        "topology": "Spoke-PM SPMSM", "slots": slots, "poles": poles,
        "rpm": sim.get("rpm", 0), "current_a": sim.get("max_current", 0),
        "T_avg_Nm": met.get("T_avg_Nm", 0), "ripple_pct": met.get("ripple_pct", 0),
        "gamma_deg": sim.get("phase_offset_deg", 0),
        "description": preset.get("description") or f"Your saved motor — {preset.get('name', preset_id)}.",
        "preset": preset_id,
        # The card MIRRORS the motor's ownership — a card that named a different
        # owner than the motor it describes would put a padlock on the wrong
        # thing (or leave one off).
        "owner": _owner_of(preset), "locked": _is_locked(preset),
    }
    if thumb:
        entry["thumb_svg"] = thumb
    _enrich_card_entry(entry, geo, sim, met)   # power/eff/voltage/magnet/steel/length/wire
    # The card carries the machine it was built from, so a card and a preset can
    # be checked against each other instead of trusted to have stayed in step.
    entry["geo_sig"] = _geo_sig(geo)
    entry["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    # The card MIRRORS the preset's save time rather than stamping its own: the
    # card is a projection of the preset, and a second clock reading here would
    # let "saved 2 h ago" on the card disagree with the motor it describes.  A
    # preset written before saved_at existed leaves the field absent — the card
    # then shows "—" instead of a manufactured time (the file's mtime is the
    # whole store's, not this motor's).
    _sa = preset.get("saved_at")
    if _sa:
        entry["saved_at"] = _sa
    else:
        entry.pop("saved_at", None)

    def _m(d: dict) -> None:
        d.setdefault("tiers", []); d.setdefault("diameters_mm", []); d.setdefault("motors", [])
        if dia and dia not in d["diameters_mm"]:
            d["diameters_mm"] = sorted(set([*d["diameters_mm"], dia]))
        old = next((m for m in d["motors"] if m.get("id") == cid), None)
        same = not gen_thumb or bool(entry["geo_sig"] and (old or {}).get("geo_sig") == entry["geo_sig"])
        row = {**entry, **_carried_card_fields(old, entry, same)}
        d["motors"] = [m for m in d["motors"] if m.get("id") != cid] + [row]
    try:
        _mutate_json(_catalog_path(), _m, default={})
    except Exception:
        log.warning("catalog card for '%s' was not written", preset_id, exc_info=True)


def _load_presets() -> dict:
    return _read_json(_presets_path(), {}) or {}


# ── the shared template layer (migration Stage 2) ────────────────────────────
# ``shared/motor_presets.json`` is the vendor's seed set: read-only templates
# every workspace can open, merged into the LISTING only.  Never into
# ``_load_presets``, which is what every writer reads first — a save that had
# templates in hand would copy the whole library into the user's own store the
# first time they renamed one motor.

def _shared_presets() -> dict:
    """The admin-curated templates, or ``{}``.  Only with multi-user on, and
    only when the shared file is a different file from the workspace's own."""
    try:
        from motor_ai_sim import workspace as _ws
        if not _ws.layering():
            return {}
        p = Path(str(_ws.shared_root())) / "motor_presets.json"
        if not p.is_file() or p == _presets_path():
            return {}
        return _read_json(p, {}) or {}
    except Exception:                       # noqa: BLE001 — a listing, never a 500
        return {}


def _with_shared(presets: dict) -> dict:
    """``presets`` on top of the shared templates, tagged with their layer."""
    shared = _shared_presets()
    if not shared:
        return presets
    out = {}
    for pid, p in shared.items():
        if isinstance(p, dict) and pid not in presets:
            out[pid] = {**p, "layer": "shared", "template": True,
                        "locked": True}
    out.update(presets)
    return out


# ── Ownership: who may WRITE a motor ────────────────────────────────────────
#
# Every entry carries an `owner` (the identity dialect of `auth.caller_identity`)
# and an optional `locked` flag.  A mutating request must belong to the owner or
# be an admin; a locked entry is read-only for everyone but an admin.
#
# `owner` used to mean something else entirely: the literal string "user" marked
# "a copy the user opened for themselves" (as opposed to a curated template),
# and its ABSENCE marked a template.  That is a different question — "does
# opening this fork it?" — and it now lives in its own field, `template`, so the
# owner field can answer only "whose is it?".  `_backfill_owners` performs that
# split once, in place, preserving the fork behaviour every existing entry has
# today.  A legacy entry must never end up unowned: unowned means unprotected.

_LEGACY_USER_OWNER = "user"


def _owner_of(entry: dict) -> str:
    """The identity that owns this entry.  Legacy/blank/'user' -> the admin, who
    is the account that created everything written before ownership existed."""
    o = str((entry or {}).get("owner") or "").strip()
    return _ADMIN_OWNER if (not o or o == _LEGACY_USER_OWNER) else o


def _is_template(entry: dict) -> bool:
    """True when opening this motor should FORK it (a curated template) rather
    than edit it in place.  Falls back to the legacy dialect for an entry the
    back-fill has not reached yet, so the answer never changes mid-migration."""
    t = (entry or {}).get("template")
    if isinstance(t, bool):
        return t
    return str((entry or {}).get("owner") or "").strip() != _LEGACY_USER_OWNER


def _is_locked(entry: dict) -> bool:
    return (entry or {}).get("locked") is True


def _can_write(entry: Optional[dict], ident: dict) -> bool:
    """May this caller overwrite / rename / delete this entry?"""
    if not entry:
        return True                       # nothing there to protect
    if _is_locked(entry):
        return bool(ident.get("is_admin"))
    return bool(ident.get("is_admin")) or _owner_of(entry) == ident.get("id")


def _label(entry: dict, fallback: str) -> str:
    return str((entry or {}).get("name") or fallback)


def _require_write_access(entry: Optional[dict], fallback_id: str, ident: dict) -> None:
    """Refuse — loudly, naming the owner — a write the caller is not entitled to.

    The message says WHO to ask, because "403 Forbidden" on someone else's motor
    is a dead end for the engineer reading it: the only useful next step is the
    owner's name (or an admin, for a locked motor)."""
    if not entry or _can_write(entry, ident):
        return
    name = _label(entry, fallback_id)
    if _is_locked(entry):
        raise HTTPException(
            status_code=403,
            detail=(f"motor '{name}' is locked (owner {_owner_of(entry)}); "
                    f"only an admin can unlock it."),
        )
    raise HTTPException(
        status_code=403,
        detail=(f"motor '{name}' belongs to {_owner_of(entry)}; "
                f"ask them or an admin."),
    )


def _needs_backfill(entry: dict) -> bool:
    o = str((entry or {}).get("owner") or "").strip()
    return (not o) or o == _LEGACY_USER_OWNER or not isinstance(
        (entry or {}).get("template"), bool)


def _backfill_owners() -> None:
    """Stamp `owner` + `template` on entries written before ownership existed.

    Runs ONCE per store (it re-reads first and writes nothing when every entry
    is already stamped), and is idempotent: a second call over a back-filled
    store is two small reads.  Presets and their catalog cards are migrated
    together so a card can never claim a different owner than its motor.
    """
    try:
        presets = _read_json(_presets_path(), {}) or {}
        if any(_needs_backfill(p) for p in presets.values() if isinstance(p, dict)):
            def _mp(d: dict) -> None:
                for pid, p in list(d.items()):
                    if not isinstance(p, dict) or not _needs_backfill(p):
                        continue
                    # Read the fork behaviour BEFORE overwriting owner — that is
                    # the fact the legacy field was really carrying.
                    tpl = _is_template(p)
                    p["owner"] = _owner_of(p)
                    p["template"] = tpl
                    d[pid] = p
            _mutate_json(_presets_path(), _mp, default={})
    except Exception:  # noqa: BLE001
        log.warning("preset ownership back-fill failed", exc_info=True)
    try:
        cat = _read_json(_catalog_path(), {}) or {}
        cards = cat.get("motors") or []
        if any(isinstance(m, dict)
               and str(m.get("owner") or "").strip() in ("", _LEGACY_USER_OWNER)
               for m in cards):
            def _mc(d: dict) -> None:
                for m in d.get("motors", []):
                    if isinstance(m, dict):
                        m["owner"] = _owner_of(m)
            _mutate_json(_catalog_path(), _mc, default={})
    except Exception:  # noqa: BLE001
        log.warning("catalog ownership back-fill failed", exc_info=True)


# There is deliberately no `_save_presets(whole_dict)` any more.  Every write
# goes through `_put_preset` / `_drop_preset`, which re-read the store at write
# time and touch ONE entry: a whole-document write built from a copy read
# earlier does not merge with a concurrent writer, it erases them.


def _put_preset(pid: str, preset: dict) -> dict:
    """Write ONE motor into the store, merging with whatever is on disk NOW.

    The preset is stamped with the hash of its own geometry and the time it was
    written, so any consumer (the Motors card, an autosave, a later reader) can
    ask "is this still the machine I think it is?" instead of assuming.
    """
    preset = dict(preset)
    preset["geo_sig"] = _geo_sig(preset.get("geometry") or {})
    preset["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    preset["saved_at"] = _now_utc_iso()

    # A save that lands on the WRONG entry is how a day of optimization
    # disappears: the store keeps no history, so the previous cross-section is
    # simply gone.  Copy the file aside first and log what this write changed —
    # both fail-open, neither can block the save.  See motor_ai_sim/audit.py.
    try:
        from motor_ai_sim import audit as _audit_mod
        _audit_mod.snapshot_presets(_presets_path(), note=pid)
    except Exception:  # noqa: BLE001
        _audit_mod = None

    def _m(d: dict) -> None:
        if _audit_mod is not None:
            _audit_mod.record_write(
                f"preset:{pid}",
                (d.get(pid) or {}).get("geometry") if isinstance(d.get(pid), dict) else None,
                preset.get("geometry"),
                note="new entry" if pid not in d else "overwrite")
        d[pid] = preset
    _mutate_json(_presets_path(), _m, default={})
    return preset


def _drop_preset(pid: str) -> None:
    """Remove ONE motor, preserving every other entry as it stands on disk now."""
    try:
        from motor_ai_sim import audit as _audit_mod
        _audit_mod.snapshot_presets(_presets_path(), note=f"del_{pid}")
    except Exception:  # noqa: BLE001
        _audit_mod = None

    def _m(d: dict) -> None:
        if _audit_mod is not None:
            _audit_mod.record_write(
                f"preset:{pid}",
                (d.get(pid) or {}).get("geometry") if isinstance(d.get(pid), dict) else None,
                None, note="delete")
        d.pop(pid, None)
    _mutate_json(_presets_path(), _m, default={})


def _fmt_num(v) -> str:
    """JS-style number text, so 3.0 and 3 spell the same on both sides."""
    f = float(v)
    return str(int(f)) if f == int(f) else repr(f)


def _geo_sig(geometry: dict) -> str:
    """Stamp identifying a machine: `key:value|…` over the numeric geometry
    fields, sorted by key.

    Deliberately the SAME construction as the frontend's `geoSignature`
    (web/src/components/common/geoSig.ts), spelled out rather than hashed — one
    dialect for "which motor is this?" on both sides of the wire, so a stamp
    written here can be compared against one made in the browser with `==` and
    no translation step to get subtly wrong.  It is also readable in the file,
    which matters when the question is "why does this card show that torque?".
    """
    try:
        g = dict(geometry or {})
        items = {k: v for k, v in g.items()
                 if isinstance(v, (int, float)) and not isinstance(v, bool)}
        # The OD-notch FLAG is the one bool that is a different machine: it is
        # stamped as `stator_outer_notches:0` when OFF and not at all when on,
        # so every stamp of a notched machine is the string it always was.
        # Same rule in the browser (geoSig.ts).
        if g.get("stator_outer_notches") is False:
            items["stator_outer_notches"] = 0
        # an optional key stored in a spelling the numeric filter drops ("0", true, "0.04": accepted by the geometry route) is stamped as the number the BUILDER reads
        # (the registry reader), so a stamp never omits a value the machine has
        from motor_ai_sim.geometry.motor_geometry import OPTIONAL_KEYS
        import math as _m
        for e in OPTIONAL_KEYS:
            if e.scope == "flag" or e.name not in g or e.name in items:
                continue
            try:
                rv = e.read(g)
            except Exception:                              # noqa: BLE001 - an unreadable value is left out, as before
                continue
            if rv is not None and _m.isfinite(float(rv)):
                items[e.name] = float(rv)
        return "|".join(f"{k}:{_fmt_num(v)}" for k, v in sorted(items.items()))
    except Exception:
        return ""


def active_geo_sig() -> str:
    """`_geo_sig` of the geometry the editor is on RIGHT NOW (config.yaml).

    Same construction as the stamp stored on every preset, so "is this saved
    motor the one I am working with?" is one string comparison.  Empty string
    when the config cannot be read — an unknown live machine must make every
    card "not active", never accidentally match one.
    """
    try:
        from motor_ai_sim.config import get_config
        return _geo_sig((get_config() or {}).get("geometry") or {})
    except Exception:
        return ""


def _summary(p: dict) -> dict:
    return {
        "id": p.get("id"),
        "name": p.get("name", p.get("id")),
        "description": p.get("description", ""),
        "metrics": p.get("metrics", {}),
        "order": p.get("order", 999),
        # Absent on motors written before timestamps existed — reported as None
        # rather than back-filled from a file mtime that belongs to the store.
        "saved_at": p.get("saved_at"),
        "owner": _owner_of(p),
        "locked": _is_locked(p),
    }


class SavePresetRequest(BaseModel):
    id: Optional[str] = None
    name: str
    description: str = ""
    metrics: Optional[dict] = None
    # Full mesh + simulation settings as the web UI holds them (incl. the
    # localStorage-only ones: per-part sizes, steps, coil temp, demag…).  A
    # "motor" preset bundles geometry + mesh + simulation so loading it
    # restores the ENTIRE working setup, not just the geometry.
    mesh: Optional[dict] = None
    simulation: Optional[dict] = None
    # Explicit geometry for the new preset.  When present it is saved AS SENT;
    # only when absent does the endpoint snapshot the current config.  It used
    # to be ignored entirely — a client saying "save THIS machine" got whatever
    # happened to be in the editor, with a 200 (the silent-substitution class;
    # it mislabelled two 40 mm presets with 30 mm geometry).
    geometry: Optional[dict] = None


class SettingsPatch(BaseModel):
    """Update an existing motor's saved geometry / mesh / simulation settings.
    This is the auto-save: the loaded motor is "my copy" and every edit lands
    in it (geometry untouched unless explicitly sent)."""
    mesh: Optional[dict] = None
    simulation: Optional[dict] = None
    geometry: Optional[dict] = None
    # The client's own signature of the geometry it believes it is sending.
    # Accepted so the request is self-describing (and so a client can be told it
    # disagrees), but NEVER stored as the stamp: the stored stamp is recomputed
    # from the geometry that actually landed on disk.
    geo_sig: Optional[str] = None


def _is_hidden_preset(p: dict, view: tuple) -> bool:
    """A preset that describes a PRIVATE configuration the caller has no grant for
    (see ``catalog.hidden_preset_view``) does not exist for them."""
    ids, names = view
    return bool(p) and (str(p.get("id")) in ids
                        or str(p.get("name") or "").strip().casefold() in names)


def _hidden_view(authorization):
    try:
        from motor_ai_sim.routes.catalog import hidden_preset_view
        return hidden_preset_view(authorization)
    except Exception:                                           # noqa: BLE001 - never break the list
        return set(), set()


@router.get("")
def list_presets(authorization: Optional[str] = Header(default=None)):
    """List all saved motor presets (sorted by order)."""
    _backfill_owners()
    presets = _with_shared(_load_presets())
    _hv = _hidden_view(authorization)
    items = [_summary(p) for p in presets.values() if not _is_hidden_preset(p, _hv)]
    items.sort(key=lambda x: (x["order"], x["name"]))
    return {"presets": items}


@router.get("/{preset_id}")
def get_preset(preset_id: str, authorization: Optional[str] = Header(default=None)):
    p = _with_shared(_load_presets()).get(preset_id)
    if not p or _is_hidden_preset(p, _hidden_view(authorization)):
        raise HTTPException(status_code=404, detail=f"preset '{preset_id}' not found")
    return p


@router.post("/{preset_id}/apply")
def apply_preset(preset_id: str,
                 authorization: Optional[str] = Header(default=None)):
    """Apply a preset: write its geometry + operating point into config.yaml and
    flush all caches so the app switches to that motor.

    LOADING is open to everyone — you may study any motor.  The response says
    whether you may WRITE to it (`writable`), so the editor can open someone
    else's motor as a read-only working copy instead of auto-saving into it and
    collecting a 403 every 0.9 s."""
    p = _with_shared(_load_presets()).get(preset_id)
    if not p or _is_hidden_preset(p, _hidden_view(authorization)):
        raise HTTPException(status_code=404, detail=f"preset '{preset_id}' not found")

    geometry = p.get("geometry", {}) or {}
    simulation = p.get("simulation", {}) or {}
    mesh = p.get("mesh", {}) or {}

    # ── Loud validation before ANYTHING is written ───────────────────────────
    # Every other path that changes geometry (PUT /api/geometry, the Fusion
    # and FreeCAD imports) refuses through
    # routes.geometry.check_geometry_submission before writing a byte; this
    # one used to write geo_sec[k] = v for every key straight into
    # motor_config.yaml with no check at all — a preset saved (or hand-
    # edited, or dropped in by a script) with an impossible combination
    # applied cleanly and built garbage, exactly the bug class the Fusion
    # import had.  LOADING a preset (GET /api/presets, GET /api/presets/{id},
    # the Motors list) is untouched and must never crash on a bad one — only
    # APPLY, which is the one call that actually changes the live machine,
    # is gated here.
    # The machine that WILL be written: the live block with the preset over it.  A whole preset (it states a whole lamination) does not inherit the optional keys
    # of the machine that was on screen (flat magnet, pocket clearance, notches off, bore margin, ...) - it is validated and written as the machine it describes.
    # ``merge_machine`` decides (reset mode 'preset'); a preset is whole when it states a whole LAMINATION (the six stator fields) - the rule this
    # path has always used - and a partial preset inherits every key.  A None value replaces, as the plain update always did.
    def _resolved(geo_sec: dict) -> dict:
        from motor_ai_sim.geometry.motor_geometry import canonical_outer_notches, describes_whole_lamination, merge_machine
        out = merge_machine(geo_sec, geometry, whole=describes_whole_lamination(geometry), keep_none=True, reset="preset")
        return canonical_outer_notches(out)
    if geometry:
        from motor_ai_sim.routes.geometry import check_geometry_submission
        try:
            from motor_ai_sim.services.geometry_service import get_current_geometry
            _base = _resolved(dict(get_current_geometry().to_dict() or {}))
        except Exception:                                          # noqa: BLE001 - the check then judges the preset against the live object, as before
            _base = None
        _checks = check_geometry_submission(dict(geometry), base=_base)
        _invalid: list = []
        for _records in _checks.values():
            _invalid.extend(_records)
        if _invalid:
            raise _reject(
                "preset '%s' is not a buildable machine — %s"
                % (_label(p, preset_id), next(iter(_checks))), _invalid)

    def _with_preset(content: str) -> str:
        config = yaml.safe_load(content)
        geo_sec = config.setdefault("geometry", {})
        _written = _resolved(geo_sec)
        geo_sec.clear()
        geo_sec.update(_written)
        sim_sec = config.setdefault("simulation", {})
        for k, v in simulation.items():
            sim_sec[k] = v
        # Mesh: write the config-backed slider values so the Mesh tab (which
        # lets config win on mount) switches to this motor's mesh too.  The
        # per-part component_mesh lives only in the browser → seeded there.
        mesh_sec = config.setdefault("mesh", {})
        for _mk in ("mesh_size_mm", "min_size_mm", "outer_air_factor",
                    "gap_layers", "normal_deviation", "n_sectors"):
            if mesh.get(_mk) is not None:
                mesh_sec[_mk] = mesh[_mk]
        # Synchronous machine: keep frequency LOCKED to rpm (f = rpm·pp/60).
        # Presets store rpm but not frequency; leaving a stale frequency from
        # the previous motor scaled the solver's loss derivatives wrong.
        try:
            _pp = int(round(float(geo_sec.get("num_seg", 0)))) \
                * int(round(float(geo_sec.get("num_poles_per_segment", 0)))) // 2
            if _pp > 0 and sim_sec.get("rpm"):
                sim_sec["frequency"] = round(float(sim_sec["rpm"]) * _pp / 60.0, 2)
        except Exception:
            pass
        return yaml.dump(config, allow_unicode=True, default_flow_style=False, sort_keys=False)

    try:
        # Read, change and write as one step under the file's lock, and replaced as a
        # whole: a concurrent reader never catches it half written.
        from motor_ai_sim.config import edit_config_text
        edit_config_text(_with_preset, _config_path())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"failed to write config: {e}")

    # A preset (or a classic-catalog motor, which loads through here) is a
    # whole machine from OUTSIDE the family catalog: the active die/config/duty
    # no longer describes what is on screen.  Release the context so the header
    # strip stops naming the previous die and the die sync has nothing to
    # write into (the 2026-09-01 22:33 clobber class).  ▶ in Motors makes a
    # die active again.  Best-effort: a context hiccup must not fail the load.
    try:
        from motor_ai_sim.routes.family import release_context as _release_ctx
        _release_ctx(f"preset load: {preset_id}")
    except Exception as _re:   # noqa: BLE001
        log.warning("preset apply: could not release the family context: %s", _re)

    # Flush caches + reset in-memory geometry so every tab re-solves on the new motor.
    try:
        from motor_ai_sim.config import clear_config_cache
        clear_config_cache()
    except Exception:
        pass
    try:
        import motor_ai_sim.services.geometry_service as gs
        # Stage 3: the geometry singleton is per workspace.  Assigning the
        # module NAME would create a real attribute and pin every workspace to
        # one geometry for the rest of the process; this drops the caller's.
        gs._geom_set(None)
        gs.invalidate_mesh_cache()
    except Exception:
        pass
    try:
        from motor_ai_sim.routes.geometry import _mesh_cache, _mesh_extruded_cache
        _mesh_cache["hash"] = None
        _mesh_extruded_cache["hash"] = None
    except Exception:
        pass
    try:
        from motor_ai_sim.routes.simulation import clear_simulation_caches
        clear_simulation_caches(reason="preset applied")
    except Exception:
        pass
    try:
        from motor_ai_sim.cadquery_geometry import CadQueryCache
        CadQueryCache().clear_all()
    except Exception:
        pass

    # Return the FULL preset (geometry + mesh + simulation) so the loader can
    # seed the browser-only settings (per-part sizes, steps, demag…) that
    # config.yaml does not hold.
    _ident = _caller_identity(authorization)
    return {"status": "ok", "applied": preset_id,
            "geometry": geometry, "simulation": simulation, "mesh": mesh,
            "preset": p,
            "writable": _can_write(p, _ident),
            "owner": _owner_of(p), "locked": _is_locked(p)}


def _refuse_emptied(geometry: Optional[dict]) -> None:
    """422 for a geometry that is no machine: named but empty, or with a size or a count of zero.

    A page can lose its geometry (nothing open, a reset) and still offer Save.  An empty one was then filled from the server's own
    configuration, which is another motor, and zeros were stored as they came.  The geometry route refuses such sizes already."""
    if geometry is None:
        return
    from motor_ai_sim.geometry_validation import _POSITIVE_INT, _POSITIVE_MM
    zero = [k for k in (*_POSITIVE_MM, *_POSITIVE_INT) if (v := _num_or_none(geometry.get(k))) is not None and v <= 0]
    if not geometry or zero:
        raise HTTPException(status_code=422, detail="nothing was saved: the geometry is empty"
                            + (f" ({', '.join(zero)} = 0)" if zero else ""))


@router.post("")
def save_current_as_preset(req: SavePresetRequest,
                           authorization: Optional[str] = Header(default=None)):
    """Snapshot the CURRENT config geometry + the UI's mesh/sim as a new motor.

    With an id that already exists this is an OVERWRITE — the same write a
    rename or a delete is, and gated the same way: only the owner or an admin.
    """
    from motor_ai_sim.config import get_config
    _refuse_emptied(req.geometry)
    cfg = get_config()
    sim = cfg.get("simulation", {})
    # Explicit geometry wins; the config snapshot is only the no-geometry
    # fallback (see SavePresetRequest.geometry).
    geo = dict(req.geometry) if req.geometry else dict(cfg.get("geometry", {}))
    # keep only plain numeric geometry keys (drop nested schema/groups)
    geometry = {k: v for k, v in geo.items() if isinstance(v, (int, float))}
    # Prefer the FULL simulation/mesh the UI sent (it has the browser-only
    # fields); fall back to the config operating point.
    simulation = dict(req.simulation) if req.simulation else {
        k: sim.get(k) for k in ("max_current", "rpm", "phase_offset_deg")
        if sim.get(k) is not None}
    mesh = dict(req.mesh) if req.mesh else dict(cfg.get("mesh", {}))

    _backfill_owners()
    presets = _load_presets()
    pid = req.id or req.name.lower().replace(" ", "_").replace("/", "_")
    ident = _caller_identity(authorization)
    existing = presets.get(pid)
    # An id that is already taken means "republish that motor", not "make a new
    # one" — so it is the existing motor's owner who decides, and ownership does
    # NOT transfer to whoever saved last (an admin fixing a client's motor must
    # not quietly become its owner).
    _require_write_access(existing, pid, ident)
    order = 1 + max([p.get("order", 0) for p in presets.values()] or [0])
    saved = _put_preset(pid, {
        "id": pid, "name": req.name, "description": req.description,
        "order": order, "metrics": req.metrics or {},
        "owner": _owner_of(existing) if existing else ident["id"],
        "locked": _is_locked(existing or {}),
        "template": _is_template(existing) if existing else False,
        "geometry": geometry, "simulation": simulation, "mesh": mesh,
    })
    _upsert_catalog_entry(pid, saved)   # show it in the Motors tab
    return {**_summary(saved), "id": pid}


class ArchiveAppliedRequest(BaseModel):
    """"I just applied an optimizer result to the editor — file it as a motor."

    Every apply out of the Optimization tab calls this.  A design that exists
    only in the editor is one backend restart away from gone: that happened, a
    day of optimization went with it, and "the user will press Save" is not a
    mechanism.  So the apply itself archives — into a NEW motor, never into the
    source motor and never into whatever preset the editor has open.
    """
    #: Which apply produced it: auto | cmaes | screen | descent | sweep | picked.
    mode: str = ""
    #: The motor the design was applied ON TOP of (name shown, id traced).
    source_name: str = ""
    source_id: str = ""
    run_id: str = ""
    objective: str = ""
    #: {current_a, rpm, gamma_deg} — the point the design was SOLVED at, which
    #: is not necessarily the one the Simulation tab happened to hold.
    operating_point: Optional[dict] = None
    ripple_max_pct: Optional[float] = None
    #: The objective's own verdict on this design (signed distance above the
    #: current-only baseline line), stored with it — see optimization.py.
    f_above_baseline: Optional[float] = None
    metrics: Optional[dict] = None
    #: The knobs the apply wrote.  Not the geometry that is saved — that is
    #: snapshotted from the config the apply landed in — but checked against it,
    #: so a value the geometry validator clamped is REPORTED rather than filed
    #: silently as if it were what the optimizer asked for.
    overrides: Optional[dict] = None
    #: Only for a caller that knows the full cross-section itself (tests, and a
    #: client applying a design it holds in hand).  Absent → config snapshot.
    geometry: Optional[dict] = None
    mesh: Optional[dict] = None
    simulation: Optional[dict] = None


#: What produced a design, in the one word that goes in its NAME.  A card is
#: read at a glance; "opt"/"refine"/"sweep"/"pick" is the difference between
#: four motors called the same thing and four you can tell apart.
_APPLY_LABELS = {"auto": "opt", "cmaes": "opt", "descent": "opt",
                 "screen": "refine", "sweep": "sweep", "picked": "pick"}


def _num_or_none(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _applied_name(source_name: str, mode: str, when: _dt.datetime) -> str:
    """"CIANO28 150_35 · opt 12:47" — the source, what produced it, when."""
    label = _APPLY_LABELS.get(str(mode or "").strip().lower(), "opt")
    base = str(source_name or "").strip() or "design"
    if len(base) > 40:
        base = base[:39].rstrip() + "…"
    return f"{base} · {label} {when:%H:%M}"


def _applied_id(taken, mode: str, when: _dt.datetime) -> str:
    """A NEW id, always.  The whole point of this path is that it cannot land on
    an existing motor, so the id is minted here (from the clock, then a counter)
    and checked against the store rather than derived from a name two applies a
    minute apart would spell the same."""
    label = _APPLY_LABELS.get(str(mode or "").strip().lower(), "opt")
    stem = f"applied_{label}_{when:%Y%m%d_%H%M%S}"
    pid, n = stem, 1
    while pid in taken:
        pid = f"{stem}_{n}"
        n += 1
    return pid


def _applied_description(req: "ArchiveAppliedRequest", when: _dt.datetime,
                         deviations: list) -> str:
    """One line naming WHAT produced this motor, so it can be traced back to its
    run months later: mode, run id, operating point, ripple gate, F, the metrics
    of the applied point, and the motor it was applied on top of."""
    m = dict(req.metrics or {})

    def _pick(*keys):
        for k in keys:
            v = _num_or_none(m.get(k))
            if v is not None:
                return v
        return None

    op = dict(req.operating_point or {})
    bits = ["auto-saved on apply from the Optimization tab"]
    mode = str(req.mode or "").strip().lower()
    if mode:
        bits.append(f"mode={mode}")
    if (req.run_id or "").strip():
        bits.append(f"run={req.run_id.strip()}")
    if (req.objective or "").strip():
        bits.append(f"objective={req.objective.strip()}")
    cur, rpm, gam = (_num_or_none(op.get("current_a")), _num_or_none(op.get("rpm")),
                     _num_or_none(op.get("gamma_deg")))
    if cur is not None or rpm is not None or gam is not None:
        bits.append("op {} A / {} rpm / gamma {}deg".format(
            "?" if cur is None else f"{cur:.1f}",
            "?" if rpm is None else f"{rpm:.0f}",
            "?" if gam is None else f"{gam:.1f}"))
    gate = _num_or_none(req.ripple_max_pct)
    if gate is not None:
        bits.append(f"ripple gate <= {gate:.2f}%")
    fval = _num_or_none(req.f_above_baseline)
    if fval is not None:
        bits.append("F={:+.4f} ({} the current-only baseline line)".format(
            fval, "above" if fval > 0 else "below"))
    t = _pick("T_avg_Nm", "T_em_Nm", "torque")
    if t is not None:
        bits.append(f"T {t:.3f} N*m")
    rip = _pick("T_ripple_pct", "ripple_pct", "ripple")
    if rip is not None:
        bits.append(f"ripple {rip:.2f}%")
    eff = _pick("efficiency", "efficiency_pct")
    if eff is not None:
        bits.append("eff {:.2f}%".format(eff * 100.0 if eff <= 1.0 else eff))
    td = _pick("torque_per_mass", "torque_per_mass_Nm_kg", "td")
    if td is not None:
        bits.append(f"{td:.3f} N*m/kg")
    if (req.source_name or req.source_id):
        bits.append('from "{}"{}'.format(
            req.source_name or req.source_id,
            f" ({req.source_id})" if req.source_id else ""))
    if deviations:
        # A clamp is not a footnote: the saved machine is then NOT the one the
        # optimizer scored, and whoever reads this card must be told on the card.
        bits.append("clamped by the geometry validator: " + ", ".join(
            f"{d['field']} {d['applied']:g}->" + ("absent" if d["saved"] is None else f"{d['saved']:g}")
            for d in deviations))
    bits.append(f"applied {when:%Y-%m-%d %H:%M}")
    return " · ".join(bits)


def _applied_metrics(raw: Optional[dict]) -> dict:
    """The applied point's numbers in the dialect the Motors card reads, so the
    new card shows the design's OWN metrics instead of falling back to whatever
    the last FEM run happened to be."""
    m = dict(raw or {})

    def _pick(*keys):
        for k in keys:
            v = _num_or_none(m.get(k))
            if v is not None:
                return v
        return None

    out: dict = {}
    for key, names in (
        ("T_avg_Nm", ("T_avg_Nm", "T_em_Nm", "torque")),
        ("T_ripple_pct", ("T_ripple_pct", "ripple_pct", "ripple")),
        ("efficiency", ("efficiency",)),
        ("mass_total_kg", ("mass_total_kg", "mass_kg", "mass")),
        ("torque_per_mass", ("torque_per_mass", "torque_per_mass_Nm_kg", "td")),
        ("V_line_peak_V", ("V_line_peak_V", "v_line_peak_v")),
        ("P_mech_W", ("P_mech_W",)),
        # the shaft-power convention of the numbers above (1 = core loss on the
        # shaft; absent = earlier); Compare refuses to rank a mix
        ("shaft_conv", ("shaft_conv",)),
        # opt-in Sweep "Cogging pp" and the settings it was measured with (Compare ranks only equal ones)
        ("cogging_pp_Nm", ("cogging_pp_Nm",)), ("cogging_final", ("cogging_final",)),
        ("cogging_steps", ("cogging_steps",)), ("cogging_temp_c", ("cogging_temp_c",)),
        ("cogging_mesh_mm", ("cogging_mesh_mm",)), ("cogging_gap_layers", ("cogging_gap_layers",)),
        ("cogging_sectors", ("cogging_sectors",)), ("cogging_basis_code", ("cogging_basis_code",)),
        ("cogging_demag_at_load", ("cogging_demag_at_load",)), ("cogging_sig", ("cogging_sig",)),
        # the settings the sweep point was SOLVED with (Compare refuses to rank sweeps computed at different ones)
        ("sweep_origin", ("sweep_origin",)), ("sweep_sig", ("sweep_sig",)),
        ("sweep_sig_scope", ("sweep_sig_scope",)),
        ("sweep_steps", ("sweep_steps",)), ("sweep_gap_layers", ("sweep_gap_layers",)),
    ):
        v = _pick(*names)
        if v is not None:
            out[key] = v
    # an applied point that carries the convention's marker string says so in the
    # numbers-only form Compare reads
    from motor_ai_sim.shaft_convention import SHAFT_CONVENTION, SHAFT_CONVENTION_CODE
    if m.get("shaft_convention") == SHAFT_CONVENTION:
        out["shaft_conv"] = SHAFT_CONVENTION_CODE
    # The card's own key for ripple (it reads `ripple_pct`), kept in step with
    # the solver dialect above rather than left for a reader to translate.
    if "T_ripple_pct" in out:
        out["ripple_pct"] = out["T_ripple_pct"]
    # Efficiency is stored as a FRACTION, always.  The clients that call this
    # read it from two different charts — one holds 0.942, the other 94.2 — and a
    # stored field whose unit depends on which button was pressed is a number
    # nobody downstream can use.  Nothing sits between 1.5 % and 1.5×.
    e = out.get("efficiency")
    if e is not None and e > 1.5:
        out["efficiency"] = e / 100.0
    return out


@router.post("/from_applied")
def archive_applied_design(req: ArchiveAppliedRequest,
                           authorization: Optional[str] = Header(default=None)):
    """Archive the design that was JUST applied from the optimizer as a NEW motor.

    Three things this is careful about:

    * it writes a new id, minted here — it can never overwrite the source motor,
      the editor's active preset, or anything else in the store;
    * the geometry it files is the one that ACTUALLY LANDED (the config the apply
      wrote), not the overrides the client asked for.  Those are compared field
      by field and any difference — a value the geometry validator clamped — is
      returned and written into the description, because a saved machine that is
      not the one that was scored must say so;
    * it either saves or fails loudly.  There is no path through here that
      returns 200 without a motor in the store.
    """
    from motor_ai_sim.config import get_config
    _refuse_emptied(req.geometry)
    cfg = get_config() or {}
    src_geo = dict(req.geometry) if req.geometry else dict(cfg.get("geometry", {}) or {})
    geometry = {k: v for k, v in src_geo.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)}
    if not geometry:
        # Nothing to save is not a save.  Silence here is exactly the failure
        # this endpoint exists to prevent.
        raise HTTPException(
            status_code=422,
            detail=("the applied design carries no geometry to save — "
                    "config/motor_config.yaml holds no numeric geometry section"))
    # A switch of the registry is not a number, and it is another machine: without it a stator applied with the outer notches OFF was filed
    # as a notched one.  Stored as the builder reads it (the notch flag in its canonical form: absent = on, False = off).
    from motor_ai_sim.geometry.motor_geometry import canonical_outer_notches, optional_value, registry_keys
    for k in registry_keys():
        if k in src_geo and k not in geometry and src_geo[k] is not None:
            geometry[k] = src_geo[k]
    canonical_outer_notches(geometry)

    # Did what we are about to file match what the apply asked for?
    deviations = []
    for k, v in (req.overrides or {}).items():
        want = _num_or_none(v)
        got = _num_or_none(geometry.get(k))
        if want is None:
            continue
        if got is None and k in registry_keys():
            # an optional key that is off is stored as ABSENT: compare what the builder reads, not the spelling
            try:
                if optional_value(k, {**geometry, k: v}) == optional_value(k, geometry):
                    continue
            except Exception:                                  # noqa: BLE001 - an unreadable value is reported below
                pass
        if got is None or abs(got - want) > max(1e-6, 1e-6 * abs(want)):
            # None, not NaN, for a field the filed machine does not have: NaN is not JSON, and the answer to a save that worked was a 500
            deviations.append({"field": k, "applied": want, "saved": got})

    sim_cfg = cfg.get("simulation", {}) or {}
    simulation = dict(req.simulation) if req.simulation else {
        k: sim_cfg.get(k) for k in ("max_current", "rpm", "phase_offset_deg")
        if sim_cfg.get(k) is not None}
    # The OPERATING POINT the design was solved at wins over both: a motor saved
    # with the Simulation tab's idle current re-solves at the wrong point and
    # reads as a far worse machine than the one the optimizer measured.
    op = dict(req.operating_point or {})
    for key, field in (("current_a", "max_current"), ("rpm", "rpm"),
                       ("gamma_deg", "phase_offset_deg")):
        v = _num_or_none(op.get(key))
        if v is not None:
            simulation[field] = v
    mesh = dict(req.mesh) if req.mesh else dict(cfg.get("mesh", {}) or {})

    _backfill_owners()
    presets = _load_presets()
    when = _dt.datetime.now()
    ident = _caller_identity(authorization)

    # ── SAVE INTO THE MOTOR, NOT BESIDE IT ──────────────────────────────────
    # This used to mint a NEW motor on every apply, and the reasoning ("never
    # overwrite the source") was the wrong half of the trade: 31 auto-saved
    # copies of one 150 mm machine buried the catalog in a week, and the user's
    # own motors were harder to find than the litter.  An apply is an EDIT of the
    # design being worked on, so it belongs in that motor — as long as it is safe
    # to write it:
    #   * the target must be the motor the apply came FROM (source_id), and
    #   * it must not be locked, and the caller must be allowed to write it, and
    #   * the geometry must actually have CHANGED (an identical apply is not an
    #     edit and must not touch saved_at).
    # Anything that fails those falls back to a new entry, which is the old
    # behaviour and still the only safe answer for a locked or foreign motor.
    _target = str(req.source_id or "").strip()
    _tgt = presets.get(_target) if _target else None
    _reuse = False
    if isinstance(_tgt, dict) and not _is_locked(_tgt) and _can_write(_tgt, ident):
        _old_geo = {k: _num_or_none(v) for k, v in (_tgt.get("geometry") or {}).items()
                    if _num_or_none(v) is not None}
        _new_geo = {k: _num_or_none(v) for k, v in geometry.items()
                    if _num_or_none(v) is not None}
        _changed = any(abs(_new_geo[k] - _old_geo.get(k, float("inf"))) >
                       max(1e-9, 1e-9 * abs(_new_geo[k])) for k in _new_geo)

        def _optional(g: dict) -> list:
            """What the builder reads for every optional key: absent has a meaning there, so a key that is gone is a change too."""
            out = []
            for k in registry_keys():
                try:
                    out.append(optional_value(k, g))
                except Exception:                              # noqa: BLE001 - an unreadable value is compared as it is spelled
                    out.append(g.get(k))
            return out
        _reuse = bool(_changed or _optional(geometry) != _optional(_tgt.get("geometry") or {}))
    if _reuse:
        pid = _target
        name = _tgt.get("name") or _applied_name(req.source_name, req.mode, when)
        order = _tgt.get("order", 0)
    else:
        pid = _applied_id(set(presets), req.mode, when)
        name = _applied_name(req.source_name, req.mode, when)
        order = 1 + max([p.get("order", 0) for p in presets.values()] or [0])
    entry = {
        "id": pid, "name": name,
        "description": _applied_description(req, when, deviations),
        "order": order, "metrics": _applied_metrics(req.metrics),
        "owner": (_tgt.get("owner") if _reuse else ident["id"]),
        "locked": bool(_tgt.get("locked")) if _reuse else False,
        "template": bool(_tgt.get("template")) if _reuse else False,
        "geometry": geometry, "simulation": simulation, "mesh": mesh,
        # The same provenance, machine-readable, so a later reader can filter or
        # re-run instead of parsing the sentence a human reads.
        "provenance": {
            "src": "optimizer_apply", "mode": req.mode or None,
            "run_id": req.run_id or None, "objective": req.objective or None,
            "operating_point": {k: _num_or_none(op.get(k))
                                for k in ("current_a", "rpm", "gamma_deg")},
            "ripple_max_pct": _num_or_none(req.ripple_max_pct),
            "F_above_baseline": _num_or_none(req.f_above_baseline),
            "metrics": _applied_metrics(req.metrics),
            "overrides": {k: _num_or_none(v) for k, v in (req.overrides or {}).items()},
            "deviations": deviations,
            "source_id": req.source_id or None,
            "source_name": req.source_name or None,
            "applied_at": when.isoformat(timespec="seconds"),
        },
    }
    try:
        saved = _put_preset(pid, entry)
    except Exception as e:  # noqa: BLE001
        # The apply STANDS — the editor already holds the design.  What failed is
        # the archiving, and the caller is told exactly that, with the reason, so
        # the engineer knows the design is currently unsaved.
        log.error("applied design was NOT archived (%s)", e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=(f"the applied design was not saved: {e}. The design IS "
                    f"applied in the editor — save it by hand before restarting "
                    f"the backend."))
    try:
        _upsert_catalog_entry(pid, saved)   # its card in the Motors tab
    except Exception:  # noqa: BLE001
        # The motor itself is safe on disk; only its card is missing.  Never turn
        # a successful archive into a reported failure.
        log.warning("motor '%s' saved but its Motors card was not written",
                    pid, exc_info=True)
    return {**_summary(saved), "id": pid, "deviations": deviations,
            "geometry_fields": len(geometry),
            # Which of the two happened, so the UI can say "saved into X" rather
            # than leaving the user to find out from the motors list.
            "updated_in_place": bool(_reuse),
            "target": ("the motor the design came from" if _reuse
                       else "a new motor (source locked, foreign, unchanged or "
                            "not identified)")}


def _settings_geometry(old: dict, patch: dict) -> dict:
    """The geometry a settings save stores: ``patch`` over ``old`` by the one merge rule of a machine (``merge_machine``).

    The editor's auto-save sends the numbers of its WHOLE machine.  An optional key it is silent on is switched off; laid over the old record
    with a plain dict update the old value stayed, and the stored motor kept, say, the block magnet the user had just removed.  A partial
    patch changes what it names and nothing else.

    The editor sends numbers only, so it cannot name a switch (``stator_outer_notches``).  When its numbers are exactly those of the live
    configuration, that configuration is the machine being saved and says what the switches are; otherwise the stored switch stands."""
    from motor_ai_sim.geometry.motor_geometry import STATOR_OUTER_NOTCHES, merge_machine, registry_keys

    def _numbers(g: dict) -> dict:
        return {k: v for k, v in g.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    named = dict(patch or {})
    try:
        from motor_ai_sim.config import get_config
        live = dict((get_config() or {}).get("geometry") or {})
    except Exception:                                          # noqa: BLE001 - an unreadable live machine proves nothing
        live = {}
    is_live = bool(live) and _numbers(live) == _numbers(named)
    if is_live:
        named.update({k: live[k] for k in registry_keys() if k not in named and live.get(k) is not None})
    merged = merge_machine(old, named)
    if not is_live and STATOR_OUTER_NOTCHES not in named and STATOR_OUTER_NOTCHES in old:
        merged[STATOR_OUTER_NOTCHES] = old[STATOR_OUTER_NOTCHES]
    return merged


@router.post("/{preset_id}/settings")
def save_motor_settings(preset_id: str, patch: SettingsPatch,
                        authorization: Optional[str] = Header(default=None)):
    """Update an EXISTING motor's saved mesh and/or simulation settings.

    This is the "Save mesh/simulation to motor" button — and the editor's 0.9 s
    auto-save.  It is a write like any other, so it is gated like any other: the
    auto-save of a motor you do not own is refused, not applied.  The editor is
    told at LOAD time (`apply`/`open` -> `writable: false`) so it opens a
    read-only working copy rather than driving into this 403 every 0.9 s.
    """
    _backfill_owners()
    _existing = _load_presets().get(preset_id)
    if not _existing:
        raise HTTPException(status_code=404, detail=f"motor '{preset_id}' not found")
    _require_write_access(_existing, preset_id, _caller_identity(authorization))
    _refuse_emptied(patch.geometry)
    # Read-latest → patch → write, all inside the store lock: the patch is
    # applied to the entry AS IT IS ON DISK, not to a copy read before the
    # request did its other work.  This is the autosave path — it fires on every
    # edit — so it is the one most likely to race another writer.
    saved: dict = {}

    def _m(d: dict) -> None:
        nonlocal saved
        p = dict(d.get(preset_id) or {})
        if not p:
            return
        if patch.geometry is not None:
            p["geometry"] = _settings_geometry(p.get("geometry") or {}, patch.geometry)
        if patch.mesh is not None:
            p["mesh"] = {**(p.get("mesh") or {}), **patch.mesh}
        if patch.simulation is not None:
            p["simulation"] = {**(p.get("simulation") or {}), **patch.simulation}
        # Stamp from the geometry that ended up stored — not from what the
        # client claimed it was sending.  A stamp a consumer cannot trust is
        # worse than none, because it is believed.
        p["geo_sig"] = _geo_sig(p.get("geometry") or {})
        p["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
        p["saved_at"] = _now_utc_iso()
        d[preset_id] = p
        saved = p
    _mutate_json(_presets_path(), _m, default={})
    if not saved:
        raise HTTPException(status_code=404, detail=f"motor '{preset_id}' not found")
    # keep the Motors-tab card in sync for user motors; only rebuild the
    # geometry thumbnail when the geometry actually changed (else reuse it).
    if not _is_template(saved):
        _upsert_catalog_entry(preset_id, saved, gen_thumb=(patch.geometry is not None))
    return {"status": "ok", "id": preset_id,
            "geo_sig": saved.get("geo_sig"), "updated_at": saved.get("updated_at"),
            "saved": [k for k in ("geometry", "mesh", "simulation")
                      if getattr(patch, k) is not None]}


@router.post("/{preset_id}/open")
def open_motor(preset_id: str,
               authorization: Optional[str] = Header(default=None)):
    """Open a motor as the user's EDITABLE copy — or, when it isn't theirs to
    edit, as a read-only working copy.

    A template (a curated catalog motor) is forked into "my_<id>" first so the
    shared template stays pristine and the user's edits auto-save into their own
    copy.  Their own motor opens in place.

    Someone ELSE'S motor (or a locked one) opens as a WORKING COPY: it is
    applied to the editor exactly as before — you can load it, study it, run it,
    tune it — but the response says `writable: false`, and the editor then
    suspends its auto-save for that preset instead of pushing an edit the
    backend would refuse every 0.9 s.  The first explicit Save is "save as new",
    under the caller's own ownership.  The same happens when the fork target
    "my_<id>" exists but belongs to someone else — forking into another
    account's motor would be the very overwrite this feature exists to prevent.
    """
    import copy as _copy
    _backfill_owners()
    presets = _load_presets()
    src = presets.get(preset_id)
    if not src or _is_hidden_preset(src, _hidden_view(authorization)):
        raise HTTPException(status_code=404, detail=f"motor '{preset_id}' not found")
    ident = _caller_identity(authorization)
    if not _is_template(src) and _can_write(src, ident):
        target = preset_id
    else:
        target = f"my_{preset_id}"
        fork = presets.get(target)
        if fork is None:
            c = _copy.deepcopy(src)
            c["id"] = target
            c["owner"] = ident["id"]      # the fork is the CALLER's motor
            c["template"] = False
            c.pop("locked", None)         # a fork of a locked motor is not locked
            c["order"] = 1 + max([p.get("order", 0) for p in presets.values()] or [0])
            _put_preset(target, c)
        elif not _can_write(fork, ident):
            target = preset_id            # nowhere writable — open read-only
    return apply_preset(target, authorization)


class RenamePresetRequest(BaseModel):
    name: str
    description: Optional[str] = None


@router.patch("/{preset_id}")
def rename_preset(preset_id: str, req: RenamePresetRequest,
                  authorization: Optional[str] = Header(default=None)):
    """Rename a saved motor (display name only — the id stays stable, so the
    catalog card, apply/open flows and any geometry links keep working)."""
    _backfill_owners()
    _existing = _load_presets().get(preset_id)
    if not _existing:
        raise HTTPException(status_code=404, detail=f"preset '{preset_id}' not found")
    _require_write_access(_existing, preset_id, _caller_identity(authorization))
    new_name = (req.name or "").strip()
    if not new_name:
        raise HTTPException(status_code=422, detail="name must not be empty")
    renamed: dict = {}

    def _m(d: dict) -> None:
        nonlocal renamed
        p = d.get(preset_id)
        if not p:
            return
        p["name"] = new_name
        if req.description is not None:
            p["description"] = req.description
        p["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
        p["saved_at"] = _now_utc_iso()      # a rename IS a write to this motor
        renamed = p
    _mutate_json(_presets_path(), _m, default={})
    if not renamed:
        raise HTTPException(status_code=404, detail=f"preset '{preset_id}' not found")
    # Refresh the Motors-tab card in place; keep its thumbnail (no CadQuery run).
    _upsert_catalog_entry(preset_id, renamed, gen_thumb=False)
    return {"status": "ok", "id": preset_id, "name": new_name}


class LockRequest(BaseModel):
    locked: bool = True


@router.post("/{preset_id}/lock")
def set_preset_lock(preset_id: str, req: LockRequest,
                    _admin: dict = Depends(_require_admin)):
    """Lock / unlock a motor — ADMIN ONLY.

    A lock sits ON TOP of ownership: a locked motor is read-only for EVERYONE
    but an admin, its owner included.  That is the point — the owner asks for
    the lock precisely so that no later edit of theirs (or of anyone borrowing
    their session) can overwrite the design.  Only an admin can lift it.
    """
    _backfill_owners()
    if preset_id not in _load_presets():
        raise HTTPException(status_code=404, detail=f"motor '{preset_id}' not found")
    locked = bool(req.locked)

    def _m(d: dict) -> None:
        p = d.get(preset_id)
        if p:
            p["locked"] = locked
    _mutate_json(_presets_path(), _m, default={})

    # Mirror the flag onto the card so the padlock shows in the Motors tab.
    try:
        def _mc(d: dict) -> None:
            for m in d.get("motors", []):
                if m.get("preset") == preset_id or m.get("id") == f"cat_{preset_id}":
                    m["locked"] = locked
        _mutate_json(_catalog_path(), _mc, default={})
    except Exception:  # noqa: BLE001
        log.warning("lock flag for '%s' was not mirrored onto its card",
                    preset_id, exc_info=True)
    return {"status": "ok", "id": preset_id, "locked": locked}


@router.delete("/{preset_id}")
def delete_preset(preset_id: str,
                  authorization: Optional[str] = Header(default=None)):
    _backfill_owners()
    _existing = _load_presets().get(preset_id)
    if not _existing:
        raise HTTPException(status_code=404, detail=f"preset '{preset_id}' not found")
    _require_write_access(_existing, preset_id, _caller_identity(authorization))
    _drop_preset(preset_id)
    # The Motors-tab card lives in the CATALOG under cat_<preset_id> —
    # _upsert_catalog_entry creates/updates it on every save and rename, but
    # delete used to leave it behind, so the user deleted a preset and kept
    # seeing its card ("I can't delete this motor"). Remove the card too.
    _removed_card = False
    try:
        _cid = f"cat_{preset_id}"

        def _m(d: dict) -> None:
            nonlocal _removed_card
            _before = len(d.get("motors", []))
            d["motors"] = [m for m in d.get("motors", []) if m.get("id") != _cid]
            _removed_card = len(d["motors"]) != _before
        _mutate_json(_catalog_path(), _m, default={})
    except Exception as _e:
        log.warning("preset '%s' deleted but its catalog card was not (%s)",
                    preset_id, _e)
    return {"status": "ok", "deleted": preset_id,
            "catalog_card_removed": _removed_card}
