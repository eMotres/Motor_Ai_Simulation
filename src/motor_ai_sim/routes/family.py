"""Die -> Configuration -> Duty catalog.

One stamped lamination (the die) is a fixed 2-D cross-section; what a real
product varies on top of it is the stack length, the wire and the winding —
that is a CONFIGURATION — and each configuration is operated at a handful of
named points (current / rpm / mode / gamma) — those are DUTIES.

Storage is one folder per die under config/dies/:

    config/dies/<die>/
        die.yaml            # the stamped geometry (all 44 keys) + lock
        <config>.yaml       # configuration: free geometry keys + winding + duties
        <config2>.yaml

This router only reads/writes THESE files.  Applying a duty to the live
motor is the frontend's job through the existing endpoints (geometry PUT,
winding PATCH, simulation-config PATCH) — no new write-path into the live
config exists here, so nothing already working can be broken by this layer.
"""
from __future__ import annotations

import math
import os
import sys
import threading
import contextvars
import hashlib
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel

from motor_ai_sim import auth as _auth
from motor_ai_sim.applications import APPLICATIONS, config_applications, default_application
from motor_ai_sim.auth import caller_identity, require_admin
from motor_ai_sim.config import get_config
from motor_ai_sim.duty_kind import TEST_KIND as TEST_DUTY_KIND, is_test_duty
from motor_ai_sim.catalog_lock import CatalogBusy, hold as catalog_save, one_save_at_a_time
from motor_ai_sim import workspace as _WS
from motor_ai_sim.workspace import layering as _ws_layering
from motor_ai_sim.workspace import resolve_die_dir as _ws_resolve_die_dir
from motor_ai_sim.workspace import root as _ws_root_f
from motor_ai_sim.motor_access import (MODE_ANONYMOUS, MODE_GRANTED,
                                       catalog_access, config_allowed, may_see_config,
                                       may_see_config_file, may_see_die)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/family", tags=["family"])


# Migration Stage 1: the die catalog lives in the caller's WORKSPACE, resolved
# per call.  With no workspace set that is ``Path(DEFAULT_CONFIG_PATH).parent /
# "dies"`` — the old expression exactly.  (Stage 2 splits this into a shared
# read-only template layer plus a per-user results overlay.)  The NAME survives:
# eight test modules monkeypatch it, and a value in the module dict wins.
def _dies_dir() -> Path:
    _ov = globals().get("_DIES_DIR")
    if _ov is not None:
        return Path(str(_ov))
    from motor_ai_sim.workspace import root as _ws_root
    return _ws_root() / "dies"

# The keys a CONFIGURATION snapshots on top of a die — everything the stamp
# does not fix: stack length, the whole wire stack, and (owner 2026-11-03,
# after #563) the stator OD notches: one die, notched or smooth per
# configuration (a submerged motor drops them).  ``stator_outer_notches`` is
# stored in ``geometry_overrides`` only when it is OFF (absent = on).
FREE_GEO_KEYS = (
    "motor_length",
    "wire_width", "wire_height",
    "wire_spacing_x", "wire_spacing_y",
    "num_wires_per_slot", "wire_split", "wire_parallel", "wire_omit", "k_end_by_turns",
    "insulation_thickness",
    "stator_outer_notches",
)

# MOTOR keys (owner 2026-11-18, one die per size and pole count): the magnet fill of the rotor pocket and the magnet
# segmentation belong to the MOTOR, not to the stamped lamination, so a configuration may override them on top of its
# die (``geometry_overrides``, written only by ``PATCH /config/{die}/{cfg}/motor_keys``).  The die check of a duty save
# compares these keys with die + override; every other die key is still compared with the die alone.  A configuration
# without such an override behaves exactly as before.
MOTOR_GEO_KEYS = (
    "magnet_fill_up", "magnet_fill_down", "magnet_fill_radius", "magnet_lamination",
)


def _motor_key_overrides(cfg_doc: Optional[dict]) -> Dict[str, float]:
    """The configuration's own MOTOR_GEO_KEYS overrides (numbers only; a null or absent key = the die's value)."""
    ov = (cfg_doc or {}).get("geometry_overrides") or {}
    return {k: ov[k] for k in MOTOR_GEO_KEYS
            if isinstance(ov.get(k), (int, float)) and not isinstance(ov.get(k), bool)}

# What stays EDITABLE while the die is locked — the user's definition, and
# deliberately narrower than FREE_GEO_KEYS: stack length, wire height, turn
# count.  Everything else (wire width, spacings, split, insulation) is part
# of the qualified build and changes only on an unlocked machine.
#: What a DIE lock still lets the engineer change.  These are the winding's
#: electrical knobs: none of them moves a polygon the mesher receives, so a
#: machine edited here is the same DIE — the same laminations, the same slot,
#: the same tools.
#:
#: `wire_parallel` joined them on 2026-09-11 (user: "we also need the ability
#: to change wire parallel (strands) per duty, it doesn't touch the geometry
#: at all").  It is right: the slot holds `num_wires_per_slot` conductors
#: whatever the strands in hand are, and `wire_parallel` only says how they are
#: grouped — it appears nowhere in `cadquery_geometry`, only in `winding`
#: (turns = conductors / strands), in the validator that makes the two divide,
#: and in the cache fingerprints.  Changing it moves the back-EMF, Kt, KV and
#: the phase resistance, and leaves the drawing alone.
#:
#: `wire_split` stays LOCKED on purpose: a split wire is N narrower strips with
#: spacing between them, the slot grows around them, and that is geometry.
#:
#: `stator_outer_notches` (owner 2026-11-03): a CONFIGURATION option on a
#: common die — the lamination is cut from the same stamp with or without the
#: OD notches, so a locked die never refuses it (the configuration lock does).
EDITABLE_UNDER_DIE_LOCK = ("motor_length", "wire_height", "num_wires_per_slot",
                           "wire_parallel", "stator_outer_notches")

#: What makes a die THIS die: the stamped lamination's diameter and its
#: slot/pole topology.  Every other geometry key is a shape the engineer may
#: rework on an unlocked die; these four never change by editing — a machine
#: whose value moved is a DIFFERENT lamination, i.e. a new die.  ONE list, read
#: by the identity guard in `sync_active_die_geometry`, by `/context` (so the
#: Geometry table and the sweep pickers can flag the keys BEFORE the change,
#: 2026-09-20: "the same problem again — I optimized everything and can't
#: save it"), and by the optimizer routes that refuse to vary them while a die
#: is active unless the caller says "allow new lamination".
DIE_IDENTITY_KEYS = ("stator_diameter", "num_seg", "num_slots_per_segment",
                     "num_poles_per_segment")

#: How the identity keys read on screen (the strip, the refusal texts).
_DIE_KEY_LABELS: Dict[str, str] = {
    "stator_diameter": "stator Ø",
    "num_seg": "segments",
    "num_slots_per_segment": "slots/segment",
    "num_poles_per_segment": "poles/segment",
}


def die_identity_diffs(die_geo: dict, live_geo: dict) -> list:
    """``[{key, label, die, live}]`` for every identity key on which the live
    machine is not the die.  Pure; the same comparison the identity guard
    makes, so the strip's "poles/segment 7 → 8" is the guard's own verdict."""
    out = []
    for k in DIE_IDENTITY_KEYS:
        dv, sv = (die_geo or {}).get(k), (live_geo or {}).get(k)
        if (isinstance(dv, (int, float)) and isinstance(sv, (int, float))
                and not isinstance(dv, bool) and not isinstance(sv, bool)
                and abs(float(dv) - float(sv)) > 1e-6):
            out.append({"key": k, "label": _DIE_KEY_LABELS.get(k, k),
                        "die": dv, "live": sv})
    return out


#: OPTIONAL die keys: lamination / rotor keys that many stored dies legitimately do NOT carry (they were added after most
#: dies were stored, and an absent key is the machine every older die was built as).  The "same machine as the die?"
#: comparators below used to loop over the keys the die carries (or the keys both sides carry), so adding or removing
#: one of these on the live machine was invisible to them: the shared-die guard did not fire and a duty save filed the
#: live machine under a die it is not.  Each key is compared through the ONE reader its builder uses, so a missing key,
#: an explicit default and an unusable spelling compare equal exactly when they build the same machine:
#:   * ``magnet_flat``             cadquery_geometry._magnet_flat: absent / None / '' / 0 / unusable = off; any other
#:                                 number (or ``True``) = on.  Read as 0 / 1.
#:   * ``magnet_pocket_clearance`` cadquery_geometry._pocket_clearance: absent / None / '' / <= 0 / unusable = 0.
#:   * ``sleeve_thickness``        cadquery_geometry._sleeve_thickness: absent / None / '' / <= 0 / unusable = 0.
#:   * ``wire_bore_margin``        winding.wire_bore_margin_mm: absent / None / '' / bool / negative / unusable = UNSET
#:                                 (None, the pre-key rule); an explicit 0 is a LEGAL different value (the stack touches
#:                                 the bore), so ``0`` against an absent key IS a difference.
#: Numeric strings read as their number in all four (the builders' ``float()``).  ``wire_omit`` / ``k_end_by_turns``
#: are configuration keys (FREE_GEO_KEYS) and ``stator_outer_notches`` is one too: none of them is a die key.
from motor_ai_sim.geometry.motor_geometry import registry_keys as _registry_keys

#: = the registry's die keys (``geometry.motor_geometry.OPTIONAL_KEYS``, scope 'die'), in this order.
OPTIONAL_DIE_KEYS = _registry_keys("die")


def optional_die_value(key: str, geo: Optional[dict]) -> Optional[float]:
    """The value the builder reads for the optional die key ``key`` in ``geo`` (see ``OPTIONAL_DIE_KEYS``); None only
    for an unset ``wire_bore_margin``.  A thin call into the registry's ONE reader per key
    (``geometry.motor_geometry.optional_value``); ``magnet_flat`` is read as 0 / 1."""
    if key not in OPTIONAL_DIE_KEYS:
        raise KeyError(key)
    from motor_ai_sim.geometry.motor_geometry import optional_value
    v = optional_value(key, dict(geo or {}))
    if key == "magnet_flat":
        return 1.0 if v else 0.0
    return None if v is None else float(v)


def _optional_word(key: str, v: Optional[float]) -> Any:
    """How a read optional value is shown in a difference line ("magnet_flat 0 → 1", "wire_bore_margin unset → 0.05")."""
    if v is None:
        return "unset"
    if key == "magnet_flat":
        return int(v)
    return round(float(v), 6)


def optional_die_diffs(die_geo: Optional[dict], live_geo: Optional[dict]) -> list:
    """``[{key, label, die, live}]`` for every OPTIONAL die key (``OPTIONAL_DIE_KEYS``) on which ``live_geo`` builds
    another machine than ``die_geo``.  The union of the keys on either side is compared, a missing key read as what an
    absent key means; a key neither side names is not compared.  Pure."""
    d, lv_geo = dict(die_geo or {}), dict(live_geo or {})
    out = []
    for k in OPTIONAL_DIE_KEYS:
        if k not in d and k not in lv_geo:
            continue
        dv, lv = optional_die_value(k, d), optional_die_value(k, lv_geo)
        if dv is None and lv is None:
            continue
        if dv is None or lv is None or (float(dv) != float(lv) and not (math.isfinite(float(dv)) and math.isfinite(float(lv)))) \
                or (math.isfinite(float(dv)) and math.isfinite(float(lv)) and abs(float(dv) - float(lv)) > 1e-6 * max(1.0, abs(float(dv)))):
            out.append({"key": k, "label": _DIE_KEY_LABELS.get(k, k.replace("_", " ")),
                        "die": _optional_word(k, dv), "live": _optional_word(k, lv)})
    return out


def die_defining_variables(names) -> list:
    """The subset of ``names`` that are die identity keys, in list order."""
    return [str(n) for n in (names or []) if str(n) in DIE_IDENTITY_KEYS]


def refuse_die_defining_variables(names, allow_new_lamination: bool) -> None:
    """Formerly the optimizer / sweep gate — refused a campaign that varies a
    die-defining key while a die is active, because the apply used to dead-end
    the identity guard (release with nowhere to save, 2026-09-20 12:47).

    Superseded the same day by the owner's rule: an apply that turns the live
    machine into a foreign lamination now AUTO-TRANSITIONS the active
    configuration/duty into the die that lamination is (new or reused,
    `_auto_transition_die`) instead of dead-ending — so there is nothing left
    to refuse up front.  A no-op kept for every call site (`allow_new_lamination`
    is still accepted, just no longer required) and so `die_defining_variables`
    / `/variables`' `die_defining` flag keep marking these keys amber in the
    picker, now purely as INFORMATION rather than a gate."""
    return

#: What a geometry key MEANS when a die/configuration does not carry it (older
#: files predate the knob).  Served by ``/payload`` so a load describes the
#: whole machine and nothing of the previously loaded one survives the PUT.
#: What a MATERIAL part means when a configuration does not name it.  The
#: catalog stores the three parts a build is defined by (magnet, the two core
#: steels); the liner and the enamel are the project's standard on every
#: machine — and a load that says nothing about them leaves the previously
#: loaded machine's picks in the shared config (2026-09-09: the large-format machine's Al2O3
#: ceramic liner, tried on 2026-09-07/08, sat on every motor loaded after it —
#: user: "why did the insulation material change on all motors, it was always Nomex").
#:
#: The conductor joined the table on 2026-10-30: a configuration saved before the
#: create path kept the full assignment names no ``slot``, and the load left the
#: previous machine's conductor in the shared assignment.  Copper is the project's
#: only production conductor.  The parts with NO project standard — the magnet
#: grade, the two lamination steels, the shaft and the sleeve — are never
#: invented: a load that cannot name one says so (``payload``'s
#: ``material_note``) rather than quietly running the previous machine's.
_ABSENT_MATERIALS: Dict[str, str] = {
    "slot_insulation": "Nomex",
    "wire_insulation": "polyimide",
    "slot": "copper",
}

#: Short part names for the one-line load note.
_MATERIAL_NOTE_LABEL: Dict[str, str] = {
    "slot_insulation": "liner", "wire_insulation": "enamel", "slot": "conductor",
    "magnet": "magnet", "stator_core": "stator steel", "rotor_core": "rotor steel",
    "shaft": "shaft", "sleeve": "sleeve",
}

#: The parts a configuration SAVES its material choice for.  Everything solid
#: the machine is made of — not the three the save used to keep (2026-09-09).
#:
#: User: *"why is the insulation on this machine Nomex again, I changed it to Al2O3"*.
#: The save kept magnet / stator_core / rotor_core only, so a slot liner, a wire
#: enamel, a conductor or a shaft grade chosen in Materials had nowhere to live:
#: on the next activation the absent keys were filled from ``_ABSENT_MATERIALS``
#: (Nomex, polyimide) and the choice was gone.  The two rules are complements —
#: what a configuration names, it keeps; what it does not name falls back to a
#: NAMED default rather than to whatever the previously loaded machine had
#: (which is the leak the absent-materials table was added for that morning).
#:
#: The air placeholders (``air_gap``, ``in_band``, ``out_band``) are not saved:
#: they are always air, and writing them would put three meaningless lines in
#: every configuration file.
_SAVED_MATERIAL_KEYS: tuple = (
    "magnet", "stator_core", "rotor_core", "shaft", "sleeve",
    "slot", "slot_insulation", "wire_insulation",
)

def _live_saved_materials(live: dict) -> Dict[str, str]:
    """The live assignment restricted to ``_SAVED_MATERIAL_KEYS`` — what every
    configuration writer (create, save-as-new-die, duty save) stores."""
    mat = _plain(live.get("materials")) or {}
    return {k: mat.get(k) for k in _SAVED_MATERIAL_KEYS if mat.get(k)}


# ONE table (also the canonical machine fingerprint's defaults): motor_ai_sim.geo_fingerprint.ABSENT_MEANS
from motor_ai_sim.geo_fingerprint import ABSENT_MEANS as _ABSENT_MEANS  # noqa: E402

# Display names double as file/dir names, so the charset is "safe on every
# filesystem": letters, digits, space and light punctuation.  Real product
# names have spaces ("Example Die 1", "CIANO14 30_10").  "Ø" joined the set
# 2026-09-20: the auto-transition's own names carry it (a diameter change
# reads "CIANO14 edited Ø60 12s14p") and it is safe on every filesystem too.
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.,()#+°·Ø\- ]{0,63}$")

# Duty names are NOT file names — a duty lives inside its configuration's yaml
# — so they admit Unicode letters.  The user types them off a Russian keyboard,
# where the Cyrillic С is pixel-identical to the Latin C ('rated 30С' was
# refused with a message no one could act on, 2026-09-01), and duties saved
# before the validator already carry Cyrillic letters.
_DUTY_NAME_RE = re.compile(r"^[^\W_][\w.,()#+°·\- ]{0,63}$", re.UNICODE)

# Cyrillic letters that are pixel-identical to a Latin one on every font this
# app ships with — the handful a Russian keyboard layout actually produces
# when typing what looks like an English word.  Deliberately NOT the whole
# Cyrillic alphabet: only the shapes that read as their Latin twin.
_CYRILLIC_LATIN_LOOKALIKES: Dict[str, str] = {
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
    "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
}


def _delookalike_duty_name(n: str) -> str:
    """NFC-normalise ``n``, then silently swap a STRAY Cyrillic look-alike for
    its Latin twin inside an otherwise-Latin name.

    ``_DUTY_NAME_RE`` above admits any alphabet on purpose — rejecting one
    broke the 2026-09-01 case, and this function does not reopen that: a name
    that is mostly Cyrillic (a real word in another alphabet, e.g. 'пик 30С')
    is returned untouched, look-alikes and all.  What it closes is the
    opposite case, found on the server workspace 2026-09-19
    (die 'CIANO28 85 20SW1200' / config 'L13'): a name typed as plain English
    picks up ONE Cyrillic letter the keyboard layout made indistinguishable
    from its Latin neighbour ('rated 120С wire 80C NdFeB' — one Cyrillic С
    next to an otherwise-Latin 'C').  Every store downstream
    (``duty_results``, ``duty_fields``) keys off the exact string, so the
    stray letter silently started a SECOND, empty duty next to the one the
    user meant, and the configuration's plain 'rated' printed "no thermal map
    stored" over a solve that was sitting on disk under the look-alike name.
    A name that is already overwhelmingly Latin is never an intentional
    non-Latin word, so swapping look-alikes there is lossless.
    """
    import unicodedata
    n = unicodedata.normalize("NFC", n)
    if not any(ch in _CYRILLIC_LATIN_LOOKALIKES for ch in n):
        return n
    letters = [ch for ch in n if ch.isalpha()]
    if not letters or sum(ch.isascii() for ch in letters) < 0.6 * len(letters):
        return n          # mostly another alphabet — a real word, leave it
    return "".join(_CYRILLIC_LATIN_LOOKALIKES.get(ch, ch) for ch in n)


def _lookalike_hint(n: str) -> str:
    """Name the offending characters — 'invalid name' with an invisible
    Cyrillic С in it is a message the user cannot act on."""
    bad = sorted({ch for ch in n if not _NAME_RE.match(f"a{ch}")})
    parts = []
    for ch in bad[:5]:
        try:
            import unicodedata
            parts.append(f"'{ch}' ({unicodedata.name(ch).title()})")
        except Exception:                       # noqa: BLE001 — unnamed codepoint
            parts.append(f"'{ch}' (U+{ord(ch):04X})")
    return ("; offending character(s): " + ", ".join(parts)
            + ". A Cyrillic С looks identical to the Latin C — check the "
              "keyboard layout") if parts else ""


def _check_name(name: str, what: str) -> str:
    n = (name or "").strip()
    if what == "duty":
        n = _delookalike_duty_name(n)
        if not _DUTY_NAME_RE.match(n):
            raise HTTPException(422, detail=(
                f"duty name '{name}' is invalid — use letters (any alphabet), "
                "digits, spaces or '-_.,()#+', up to 64 characters, starting "
                "with a letter or digit"))
        return n
    if not _NAME_RE.match(n) or n != n.strip():
        raise HTTPException(422, detail=(
            f"{what} name '{name}' is not usable as a file name — use Latin "
            "letters, digits, spaces or '-_.,()#+', up to 64 characters, "
            "starting with a letter or digit" + _lookalike_hint(n)))
    return n


# ── the three layers (migration Stage 2) ─────────────────────────────────────
# READS fall through workspace -> published -> shared, first hit wins.  WRITES
# never fall through: they land in the caller's own workspace, and a die that
# lives only in published/ or shared/ has its YAML DOCUMENTS (never its results)
# copied across on the first write — copy-on-write, the same bargain a union
# filesystem makes.  An admin may aim a write at the curated layer explicitly
# with ``?layer=shared``.
#
# With ``WORKSPACES_ROOT`` unset there is exactly one layer and every function
# below is the expression it replaced, character for character.

def _segment_or_422(name: str, what: str) -> str:
    """Defence in depth under ``_check_name``: whatever reached a path builder
    must be ONE safe segment (no separators, no '..', no drive letter) —
    audit 2026-09-29 #7.  Raised as 422 like every other bad name."""
    from motor_ai_sim.safe_paths import PathRejected, check_segment
    try:
        return check_segment(str(name), what)
    except PathRejected as exc:
        raise HTTPException(422, detail=str(exc))


def _die_dir(die: str) -> Path:
    """Where the named die is READ from.

    Falls back to the workspace path when no layer has it, so a 404 still names
    the folder the user would have created — the pre-Stage-2 answer exactly.
    The fallback is contained: a symlinked die folder that resolves outside the
    workspace's ``dies/`` is refused (422), never followed.
    """
    _segment_or_422(die, "die")
    if _ws_layering():
        d = _ws_resolve_die_dir(str(die))
        if d is not None:
            return d
    elif _flat_sources():
        own = _dies_dir() / die
        if not (own / "die.yaml").is_file():
            from motor_ai_sim import data_sources as _ds
            src = _ds.locate(str(die))
            if src is not None:
                return src
    base = _dies_dir()
    cand = base / die
    from motor_ai_sim.safe_paths import is_within
    if cand.exists() and not is_within(cand, base):
        raise HTTPException(422, detail=f"die {die!r} resolves outside its folder")
    return cand


def _flat_sources() -> bool:
    """With multi-user layering OFF, do the open/private data sets join the
    catalog?  Yes when forced (``MOTOR_AI_SIM_DATA_SOURCES=1``) or when the
    process catalog holds no die at all — a fresh public clone runs on the open
    demo set out of the box.  Never when a test redirected ``_DIES_DIR``: a
    sandboxed suite must see its own fixture tree only."""
    if globals().get("_DIES_DIR") is not None:
        return False
    from motor_ai_sim import data_sources as _ds
    if _ds.forced_on():
        return True
    d = _dies_dir()
    try:
        return not any((p / "die.yaml").is_file() for p in d.iterdir() if p.is_dir())
    except OSError:
        return True


def _die_file(die: str) -> Path:
    return _die_dir(die) / "die.yaml"


def _cfg_file(die: str, cfg: str) -> Path:
    d = _die_dir(die)
    p = d / f"{_segment_or_422(cfg, 'configuration')}.yaml"
    from motor_ai_sim.safe_paths import is_within
    if p.exists() and not is_within(p, d):
        raise HTTPException(422, detail=f"configuration {cfg!r} resolves outside its die")
    return p


def _die_layer(die: str) -> str:
    """``"workspace"`` | ``"published"`` | ``"shared"`` — where the die is read
    from right now.  A die that exists nowhere reads as ``"workspace"``: that is
    where creating it would put it."""
    if not _ws_layering():
        return _WS.LAYER_WORKSPACE
    d = _ws_resolve_die_dir(str(die))
    return _classify_die_dir(d)[0] if d is not None else _WS.LAYER_WORKSPACE


def _classify_die_dir(d: Optional[Path]) -> tuple:
    """``(layer, addressed-name)`` for a die FOLDER.

    The addressed name is what the API calls this die — the folder name, except
    for another account's published work, which is addressed by its community
    label (``"CIANO28 85 · by Alice"``).  Recomputed from the path rather than
    remembered, so a write started from a read can never disagree with it.
    """
    if d is None:
        return (_WS.LAYER_WORKSPACE, "")
    d = Path(str(d))
    name = d.name
    if not _ws_layering():
        return (_WS.LAYER_WORKSPACE, name)
    try:
        if d.parent == _dies_dir():
            return (_WS.LAYER_WORKSPACE, name)
        if d.parent == Path(str(_WS.shared_root())) / "dies":
            return (_WS.LAYER_SHARED, name)
        from motor_ai_sim import data_sources as _ds
        if _ds.source_of_dir(d) is not None:
            # The open / private data sets are read-only catalog layers too.
            return (_WS.LAYER_SHARED, name)
        pub = Path(str(_WS.published_root()))
        if d.parent.parent == pub:
            ns = d.parent
            if ns.name == _WS.workspace().id:
                return (_WS.LAYER_PUBLISHED, name)
            return (_WS.LAYER_PUBLISHED,
                    _WS.published_label(name, _WS._owner_email(ns)))
    except (OSError, ValueError):            # noqa: BLE001 — a path we cannot compare
        pass
    return (_WS.LAYER_WORKSPACE, name)


def _copy_on_write(src_dir: Path, addressed: str) -> Path:
    """Bring a published/shared die into the workspace so it can be written.

    The YAML DOCUMENTS only — ``die.yaml`` and every configuration.  Not
    ``runs/``: those are the OTHER user's (or the vendor's) solved answers, and
    copying a gigabyte of somebody else's fields because you renamed a duty is
    not a write, it is a fork.  They stay readable through the read-through;
    anything this workspace solves from here lands beside its own copy.

    Idempotent, and it never overwrites a file that is already here: a second
    save of the same die must not undo the first.
    """
    # the layer the configurations are copied FROM, settled before the copy: once
    # die.yaml lands here the name resolves to the workspace (the caller's own)
    _src_layer = _classify_die_dir(src_dir)[0]
    dst = _dies_dir() / addressed
    dst.mkdir(parents=True, exist_ok=True)
    copied = 0
    _acc = catalog_access(None)
    # THE FULL-CONSTRUCTION BOUNDARY on the copy itself (re-audit #2 R5): a
    # caller without the NDA + verification gate gets every copied document —
    # die.yaml and EVERY sibling configuration — without the CAD basis
    # (``bearings.thermal_path``).  The JSON middleware guards answers; this is
    # a FILE, which the account export and any later read hand out as it is.
    from motor_ai_sim import construction_privacy as _cp
    _keep_cad = _cp.caller_may_keep_construction()
    for p in sorted(src_dir.glob("*.yaml")):
        q = dst / p.name
        if q.exists():
            continue
        # A PRIVATE configuration the caller may not see is never forked into
        # their workspace (it would become "theirs" and readable).
        if p.name != "die.yaml" and not may_see_config_file(
                _acc, addressed, p.stem, p, layer=_src_layer):
            continue
        import shutil as _sh
        _scrubbed = None
        if not _keep_cad:
            try:
                _scrubbed = _cp.scrub_bytes(p.name, p.read_bytes())
            except ValueError:
                log.warning("family: %s carries construction data and could not "
                            "be read for scrubbing - not copied", p)
                continue
        if _scrubbed is not None:
            q.write_bytes(_scrubbed)
        else:
            _sh.copy2(p, q)
        copied += 1
    if copied:
        # Rename the die inside its own document when the label became the name.
        try:
            import yaml as _y
            f = dst / "die.yaml"
            doc = _y.safe_load(f.read_text(encoding="utf-8")) or {}
            if isinstance(doc, dict) and doc.get("name") != addressed:
                doc["name"] = addressed
                f.write_text(_y.safe_dump(doc, sort_keys=False,
                                          allow_unicode=True), encoding="utf-8")
        except Exception:                    # noqa: BLE001 — cosmetic, never fatal
            log.debug("family: could not restamp the copied die name",
                      exc_info=True)
        log.info("family: die '%s' copied into the workspace on first write "
                 "(%d document(s) from %s)", addressed, copied, src_dir)
    return dst


#: the ``dies`` folder a workspace-scope die RENAME is rewriting in place (set by ``die_rename.run``, nothing else): the
#: rename re-saves the moved die and its derived siblings where they are, never redirected to the shared catalog
_IN_PLACE_PARENT: "contextvars.ContextVar[str]" = contextvars.ContextVar("die_rename_in_place_parent", default="")


# ── the TAKE LAYER of the die files (owner 2026-11-30) ──────────────────────────────────────────────────────────────────────────────────────────────────────
# A verified admin's request that names its active take (X-Take-Id) has the take's working copy of the taken die(s) in front of the catalogue (``workspace.layers()``
# puts it first, as a WORKSPACE layer): every reader sees the holder's copy, and a save lands in it in place.  The branches below that send a verified admin's write to
# the SHARED die ask these helpers first.

def _take_dies() -> Optional[Path]:
    return _WS.take_dies_dir()


def _in_take_layer(p: Any) -> bool:
    d = _take_dies()
    if d is None:
        return False
    try:
        return Path(str(p)).resolve().is_relative_to(Path(str(d)).resolve())
    except (OSError, ValueError):
        return False


def _die_in_take(die: str) -> bool:
    """Is this die one the request works on in its take layer?"""
    d = _take_dies()
    return bool(d is not None and (d / str(die) / "die.yaml").is_file())


def _take_key() -> str:
    """The take layer a request reads through, for the keys of the catalogue-tree memos (the same workspace and the same admin flag read two different trees)."""
    d = _take_dies()
    return str(d) if d is not None else ""


def _take_scope_check(p: Path, tmp: Path) -> None:
    """The write of ``p`` (in the take layer) stays inside what the take covers: for a configuration take, its own configuration's file; ``die.yaml`` and the other
    configurations are read-only (409 ``needs_whole_motor_take`` / ``not_covered``).  A write that leaves the file as it is passes."""
    from motor_ai_sim import takes as _tk
    t = _tk.take_of_request()
    if t is None or t.get("scope") == "die":
        return
    if p.is_file() and p.read_bytes() == tmp.read_bytes():
        return
    if p.name == "die.yaml":
        raise HTTPException(409, detail={"code": "needs_whole_motor_take", "message": "This is a die-level change (the sheet, the magnet pocket, the up-gap ...): take the whole motor (scope 'die') for it."})
    if p.stem != str(t.get("config")):
        raise HTTPException(409, detail={"code": "not_covered", "message": "This take covers configuration '%s' only; '%s' is another configuration." % (t.get("config"), p.stem)})


def _refuse_while_taken(die: str, what: str) -> None:
    """Whole-die structure (rename, delete, retire, duplicate, move a configuration, rename a configuration) is not done inside a take: it would fork the motor's identity
    while the take is open.  Finish the take (save or discard) first."""
    if _die_in_take(die):
        raise HTTPException(409, detail={"code": "die_is_taken", "message": "%s: '%s' is taken. Save or discard the take first - a motor's identity is not changed inside a take."
                                         % (what, die) + (" A configuration is renamed as part of the take: POST /api/take/<id>/rename, then the approval and the save." if "configuration" in what else "")})


def _write_target(p: Path) -> Path:
    """The path a catalog document is ACTUALLY written to.

    One choke point, because ``_save_yaml`` is the one writer of every die and
    configuration file in this router — so "a user's save never touches the
    shared catalog" is a property of four lines rather than of forty call sites.
    """
    if not _ws_layering():
        return p
    src_dir = Path(str(p)).parent
    if _IN_PLACE_PARENT.get() and str(src_dir.parent) == _IN_PLACE_PARENT.get():
        return p
    if _in_take_layer(src_dir):                            # the holder's working copy: written in place, never the shared die
        return p
    layer, addressed = _classify_die_dir(src_dir)
    want = _WS.write_layer()
    if _WS.is_verified_admin_request() and want == _WS.LAYER_PUBLISHED:
        raise HTTPException(409, detail=(
            "admin catalog saves go to the shared catalog; publish a copy "
            "through the community publish action"))
    if want == _WS.LAYER_SHARED:
        if not _WS.is_verified_admin_request():
            raise HTTPException(403, detail=(
                "only an admin may write the shared catalog — drop "
                "'?layer=shared' and the save lands in your own workspace"))
    if _WS.is_verified_admin_request():
        plain = _WS.split_published_label(addressed or src_dir.name)[0]
        return _admin_shared_die_dir(plain, source_dir=src_dir) / p.name
    if layer == _WS.LAYER_WORKSPACE:
        return p
    return _copy_on_write(src_dir, addressed) / p.name


def _require_writable_die(die: str) -> None:
    """Structural edits — rename, delete — of a die this caller does not own.

    Copy-on-write answers "may I change this duty?"; it cannot answer "may I
    RENAME this die?", because renaming a shared die inside a workspace would
    fork the catalog's identity and delete would ask to remove somebody else's
    file.  Both are refused, and the message says which layer holds it.
    """
    if not _ws_layering():
        return
    if _die_in_take(die):                                  # the holder's working copy: structure edits of the die in the layer
        return
    if (_WS.write_layer() == _WS.LAYER_SHARED):
        if not _WS.is_verified_admin_request():
            raise HTTPException(403, detail="only a verified signed-in admin may edit the shared catalog")
        _admin_shared_die_dir(die)
        return
    if (_WS.is_verified_admin_request()
            and _WS.write_layer() == _WS.LAYER_PUBLISHED):
        raise HTTPException(409, detail=(
            "admin catalog saves go to the shared catalog; publish a copy "
            "through the community publish action"))
    if _WS.is_verified_admin_request():
        _admin_shared_die_dir(die)
        return
    lay = _die_layer(die)
    if lay == _WS.LAYER_WORKSPACE:
        return
    raise HTTPException(403, detail=(
        f"die '{die}' lives in the {lay} catalog and is read-only here — "
        "duties and configurations you save on it are copied into your own "
        "workspace, but renaming or deleting it is the "
        + ("author's" if lay == _WS.LAYER_PUBLISHED else "vendor's") + " call"))


def _require_deletable_die(die: str, who: dict) -> str:
    """May THIS caller structurally DELETE the named die — and which layer is
    it in right now?

    Unlike :func:`_require_writable_die` (rename, and the general "may I aim a
    write at the curated layer" gate behind ``?layer=shared``), a DELETE by an
    admin needs no query-string opt-in: the owner's own words were "I'm the
    admin, aren't I" — the confirmation dialog already asks twice for a die with
    configurations, and ``who["is_admin"]`` is a stronger promise than a query
    parameter a UI call forgot to add (that gap is exactly what left a 403 with
    no way through it, 2026-09-24).  A non-admin gets the same refusal
    :func:`_require_writable_die` always gave, reworded to say plainly why.
    """
    lay = _die_layer(die)
    if lay == _WS.LAYER_WORKSPACE:
        return lay
    if lay == _WS.LAYER_SHARED:
        if _WS.is_verified_admin_request():
            # Owner 2026-10-10: a DELETE never hides a shared die for other
            # users.  Retiring it is its own explicit, confirmed, audited
            # action (POST /die/{die}/retire), reversible with /restore.
            from motor_ai_sim.api_errors import ApiError
            raise ApiError(409, "die.retire_required", (
                f"'{die}' is a shared catalog die — deleting it here would hide "
                "it for every user; use 'Retire for all users' instead"),
                params={"die": str(die)})
        raise HTTPException(403, detail=(
            f"'{die}' is in the shared catalog — only a verified signed-in "
            "admin may delete it"))
    if who.get("is_admin"):
        return lay
    raise HTTPException(403, detail=(
        f"'{die}' is a shared catalog die — only a catalog admin can delete it"
        if lay == _WS.LAYER_SHARED else
        f"'{die}' is a published catalog die — only a catalog admin can "
        "delete it"))


def _ensure_writable_die(die: str) -> Path:
    """The folder a STRUCTURAL edit of this die must happen in.

    ``_save_yaml`` copies a die across on its own, but deleting or renaming a
    CONFIGURATION unlinks and moves files directly, and those calls must never
    be aimed at another layer's file.  So the copy happens first and the caller
    gets the workspace folder back.
    """
    d = _die_dir(die)
    if not _ws_layering():
        return d
    if _die_in_take(die):                                  # the holder's working copy
        return d
    if _WS.write_layer() == _WS.LAYER_SHARED:
        if not _WS.is_verified_admin_request():
            raise HTTPException(403, detail="only a verified signed-in admin may edit the shared catalog")
        return _admin_shared_die_dir(die)
    if (_WS.is_verified_admin_request()
            and _WS.write_layer() == _WS.LAYER_PUBLISHED):
        raise HTTPException(409, detail=(
            "admin catalog saves go to the shared catalog; publish a copy "
            "through the community publish action"))
    if _WS.is_verified_admin_request():
        return _admin_shared_die_dir(die)
    layer, addressed = _classify_die_dir(d)
    if layer == _WS.LAYER_WORKSPACE:
        return d
    return _copy_on_write(d, str(die))


def _iter_die_entries() -> list:
    """Every visible die as ``{"name", "die", "dir", "layer", "owner"}``.

    With layering off this is ``_dies_dir()``'s own listing, so ``catalog_dies``
    / ``die_names`` / ``tree`` keep answering exactly what they answered.
    """
    if _ws_layering():
        return _WS.iter_dies()
    out = []
    d = _dies_dir()
    if d.is_dir():
        for dd in sorted(d.iterdir()):
            if dd.is_dir() and (dd / "die.yaml").is_file():
                out.append({"name": dd.name, "die": dd.name, "dir": dd,
                            "layer": _WS.LAYER_WORKSPACE, "owner": "",
                            "owner_id": ""})
    if _flat_sources():
        from motor_ai_sim import data_sources as _ds
        have = {e["name"] for e in out}
        for name, e in sorted(_ds.scan().items()):
            # A clash resolves to no source (catalog precedence rule).
            if name not in have and e["dir"] is not None:
                out.append({"name": name, "die": name, "dir": e["dir"],
                            "layer": _WS.LAYER_WORKSPACE, "owner": "",
                            "owner_id": ""})
        out.sort(key=lambda e: e["name"])
    return out


def _config_missing_detail(die: str, cfg: str, style: str = "file") -> str:
    """The text a NON-EXISTENT configuration gets, so a hidden one gets the same.

    ``file``  — what ``_load_yaml`` says ("configuration not found: L9.yaml");
    ``pair``  — what the structural routes (rename / duplicate / delete /
                publish) say ("configuration 'die/L9' not found")."""
    if style == "pair":
        return f"configuration '{die}/{cfg}' not found"
    return f"configuration not found: {cfg}.yaml"


def _require_config_visible(acc: dict, die: str, cfg: Optional[str],
                            style: str = "file") -> None:
    """404 unless the caller may see configuration ``cfg`` of ``die``
    (``motor_access.may_see_config``) — indistinguishable from a missing one."""
    if cfg and not config_allowed(acc, str(die), str(cfg)):
        raise HTTPException(404, detail=_config_missing_detail(die, cfg, style))


def _require_die_access(die: str, authorization, cfg: Optional[str] = None,
                        style: str = "file") -> dict:
    """404 unless the caller may read this die (motor_access.may_see_die) — and,
    when ``cfg`` is given, that configuration (``may_see_config``: a PRIVATE
    configuration of a visible die is invisible without a config grant).

    404 and not 403 on purpose: a motor an account was never granted must not
    be distinguishable from one that does not exist.  Hiding a die from the
    tree without this guard would be cosmetic — the payload endpoint would
    still hand over the whole machine to anyone who guessed the name.

    Stage 2: grants gate the SHARED catalog and nothing else.  A die in the
    caller's own workspace is theirs by construction, and a PUBLISHED die is
    visible to every registered account — that is what publishing means.  An
    anonymous visitor still sees only the public exhibit.
    """
    acc = catalog_access(authorization)
    if _ws_layering():
        lay = _die_layer(die)
        if lay == _WS.LAYER_WORKSPACE:
            _require_config_visible(acc, die, cfg, style)
            return acc
        if lay == _WS.LAYER_PUBLISHED:
            if acc["mode"] == MODE_ANONYMOUS:
                raise HTTPException(404, detail=f"die '{die}' not found")
            _require_config_visible(acc, die, cfg, style)
            return acc
    if not may_see_die(acc, die):
        raise HTTPException(404, detail=f"die '{die}' not found")
    _require_config_visible(acc, die, cfg, style)
    return acc


# ── who may WRITE the catalog (migration Stage 5) ────────────────────────────
# The user's rule, 2026-09-15: *"for now only the admin edits the shared
# catalog; users only save everything in their own workspace, but can also share with everyone"*.
#
# Stage 2 built the machinery for the second half of that sentence — every write
# in this router funnels through ``_write_target``/``_ensure_writable_die``,
# which copy a published or shared die into the CALLER'S OWN workspace and
# cannot aim a non-admin's save at the curated catalog — but all 21 write routes
# still hung on ``require_admin``, so a registered account was refused before it
# ever reached that seam and the copy-on-write path was unreachable in
# production (found in the Stage 5 rehearsal).
#
# The gate is therefore two rules, not one:
#
#   layering ON  (WORKSPACES_ROOT set) — any REGISTERED account may write, and
#                the write lands in its own workspace.  ``?layer=shared`` and
#                the structural edits of somebody else's die stay the admin's.
#   layering OFF (this workstation, and every test that does not set the env
#                var) — ``require_admin``, character for character, because
#                there is exactly one layer and the only place a write could
#                land IS the shared catalog.

#: The lowest role that may write its own workspace.  ``user`` is the role
#: ``auth._GATED`` already spells for the one other route gated on merely being
#: signed in (``POST /api/support/chat``): a registered account, anonymous not.
WRITE_MIN_ROLE = "user"


def require_catalog_write(authorization: str = Header(default=None),
                          x_take_id: str = Header(default=None, alias="X-Take-Id")) -> dict:
    """FastAPI dependency for every family WRITE route: :func:`_require_catalog_write_core` plus the take id the request carries (``X-Take-Id``;
    ``who["take_id"]``, '' when absent) - the write guard matches it against the take that covers the motor."""
    who = dict(_require_catalog_write_core(authorization))
    who["take_id"] = x_take_id.strip() if isinstance(x_take_id, str) else ""
    return who


def _require_catalog_write_core(authorization: str = Header(default=None)) -> dict:
    """FastAPI dependency for every family WRITE route.

    Answers ``{"user", "is_admin", "authorization"}`` — the authorization header
    rides along so a route can ask the SECOND question
    (:func:`_require_die_write`: may this caller write THIS die?) without a
    parameter of its own.

    401 for an anonymous caller, 403 for a signed-in one who may not write here:
    the same two codes ``require_admin`` answers, so nothing downstream of an
    HTTP client has to learn a new shape.
    """
    if not _ws_layering():
        # Byte-identical to the pre-Stage-5 gate, exceptions included.  Called
        # through the auth module and not through this module's own name, so
        # that it stays the very function ``Depends(require_admin)`` used to
        # capture at import — a test that rebinds ``family.require_admin`` never
        # reached that dependency either.
        return {"user": _auth.require_admin(authorization), "is_admin": True,
                "authorization": authorization}
    is_admin, user = _auth._is_admin_caller(authorization)
    if is_admin:
        if _WS.write_layer() == _WS.LAYER_PUBLISHED:
            raise HTTPException(409, detail=(
                "admin catalog saves go to the shared catalog; publish a copy "
                "through the community publish action"))
        return {"user": user or {"uid": "local-dev", "email": None,
                                 "role": "admin"},
                "is_admin": True, "authorization": authorization}
    # ``?layer=shared`` (and its ``published`` sibling) is the admin's explicit
    # aim at a curated layer.  ``_write_target`` refuses it too — this is the
    # early, cheap refusal, so a non-admin never gets as far as loading the
    # document it would not have been allowed to save.
    if _WS.write_layer() is not None:
        raise HTTPException(403, detail=(
            "only an admin may write the shared catalog — drop "
            "'?layer=shared' and the save lands in your own workspace"))
    if user is None:
        raise HTTPException(401, detail="Sign in required.")
    role = str(user.get("role") or "anon")
    if _auth._ROLE_RANK.get(role, -1) < _auth._ROLE_RANK[WRITE_MIN_ROLE]:
        raise HTTPException(403, detail=(
            "a registered account is required to save into your workspace."))
    return {"user": user, "is_admin": False, "authorization": authorization}


def _who_ident(who: dict) -> str:
    """The account a write is made by, in the form the take registry stores it (e-mail, else uid; '' = nobody known)."""
    u = (who or {}).get("user") or {}
    return str(u.get("email") or u.get("uid") or "").strip().lower()


def catalog_fingerprint(die: str, cfg: str, scope: str = "config") -> str:
    """What the CATALOGUE holds of a motor: a hash of its die.yaml and its configuration yaml (every configuration of the die for a die-level
    take), read from the shared layer even after a workspace copy of the die exists.  Duty results live in the ledger and are not in it."""
    import hashlib
    # the SHARED catalogue's folder, not "what this request resolves": the holder's own request resolves the die into his take layer first
    d = (Path(str(_WS.shared_root())) / "dies" / str(die) if _ws_layering() else None)
    if d is None or not (d / "die.yaml").is_file():
        d = (_ws_resolve_die_dir(str(die), prefer_shared=True) if _ws_layering() else None) or _die_dir(die)
    names = ["die.yaml"]
    if scope == "die":
        names += sorted(p.name for p in d.glob("*.yaml") if p.name != "die.yaml")
    else:
        names.append(f"{_segment_or_422(cfg, 'configuration')}.yaml")
    h = hashlib.sha256()
    for n in names:
        f = d / n
        h.update(n.encode("utf-8"))
        h.update(f.read_bytes() if f.is_file() else b"-")
    return h.hexdigest()


def catalog_design_sig(die: str, cfg: str) -> str:
    """The DESIGN of a stored motor (the die sheet, the configuration's overrides, materials, winding, part states), as a short hash: it changes when somebody changes the
    motor, not when a duty or a result is saved (``catalog_fingerprint`` hashes the whole file).  The context file carries the value of the moment the motor was
    activated, so a later take can tell that the workspace still holds an OLDER version of the motor than the catalogue's (2026-12-09)."""
    import hashlib
    import json as _json
    d = (Path(str(_WS.shared_root())) / "dies" / str(die) if _ws_layering() else None)
    if d is None or not (d / "die.yaml").is_file():
        d = (_ws_resolve_die_dir(str(die), prefer_shared=True) if _ws_layering() else None) or _die_dir(die)
    die_doc = yaml.safe_load((d / "die.yaml").read_text(encoding="utf-8")) or {}
    cfg_doc = yaml.safe_load((d / f"{_segment_or_422(cfg, 'configuration')}.yaml").read_text(encoding="utf-8")) or {}
    design = {"die": die_doc.get("geometry") or {}, "overrides": cfg_doc.get("geometry_overrides") or {}, "materials": cfg_doc.get("materials") or {},
              "winding": cfg_doc.get("winding") or {}, "parts": cfg_doc.get("parts") or {}}
    return hashlib.sha1(_json.dumps(design, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:20]


def _who_of_header(authorization: Optional[str]) -> dict:
    """The ``who`` mapping of a route that has no ``require_catalog_write`` dependency (an old signature): account and admin-ness from the header."""
    ident = _auth.caller_identity(authorization)
    is_admin, user = _auth._is_admin_caller(authorization)
    return {"user": user or {"email": ident.get("id")}, "is_admin": bool(is_admin), "authorization": authorization}


def _write_lands_in_shared_layer(who: dict) -> bool:
    """THE one decision of the take guard: does this caller's write land in the SHARED catalogue?  Flat installs (no layering): always.  Layered:
    a verified admin's save always goes to the shared die (``_write_target`` -> ``_admin_shared_die_dir``), whatever the die's layer for reading
    and even when a same-named copy sits in the admin's workspace; every other account's save is in place in its own workspace when the die lives
    there, and a copy-on-write into it for a shared or published die - never the shared catalogue.  Those writes are theirs and are not blocked by,
    and do not need, a take of the catalogue motor."""
    return (not _ws_layering()) or bool(who.get("is_admin"))


def _take_enforced_for(ident: str) -> bool:
    """Whose writes into an existing catalogue motor need a take.  ``MOTRES_TAKE_ENFORCE=all`` in the process environment wins (the sandbox launcher sets
    it: a sandbox runs as an admin copy of the owner's account, so the account cannot tell it from the owner), then ``settings.enforce`` of the registry
    (``all`` | ``agents``, default ``agents``)."""
    import os
    from motor_ai_sim import takes as _tk
    if os.environ.get("MOTRES_TAKE_ENFORCE", "").strip().lower() == "all":
        return True
    return _tk.setting("enforce", "agents") == "all" or _auth.solve_exempt_account(ident)


def _is_free_new_motor(die: str, ident: str) -> bool:
    """The owner's one exception (2026-11-30): a NEW motor nothing is attached to is saved and re-saved freely.  Exact and conservative - ALL must hold, any
    doubt (an unreadable file, a store that cannot be read) means 'existing': the die carries ``created_by`` = this account (stamped by ``create_die`` /
    ``save_as_new_die``; no older die has it), it holds at most ONE configuration, and nothing names it (grants, projects, production, revisions, tests,
    CAD - the same stores a rename plans)."""
    try:
        d = _die_dir(die)
        doc = _load_yaml(d / "die.yaml", "die")
        if not ident or str(doc.get("created_by") or "").strip().lower() != ident:
            return False
        if len([p for p in d.glob("*.yaml") if p.name != "die.yaml"]) > 1:
            return False
        from motor_ai_sim import die_rename as _dr
        return not _dr.linked_stores(sys.modules[__name__], die, d)
    except Exception:                                      # noqa: BLE001 - doubt = existing
        log.debug("take: new-motor test could not decide for %s", die, exc_info=True)
        return False


def _take_guard(die: str, who: dict, cfg: Optional[str]) -> None:
    """The take rule of every write that lands in the shared catalogue (owner 2026-11-30: one motor = one holder).  A motor that is taken is written by
    its holder only - the account AND the take id the request carries (``X-Take-Id``; the label of the take tells two sessions of one account apart) -
    and only while the catalogue still looks as it did when it was taken; an administrator is not let through silently either - the answer names the
    holder and offers the release.  A caller that must take (``_take_enforced_for``) writes a catalogue motor only after taking it.  Runs AFTER the
    access check (see ``_require_die_write``)."""
    from motor_ai_sim import takes as _tk
    waits = next((t for t in _tk.parked() if t.get("id") == (who or {}).get("take_id") and _tk.covers(t, die, cfg)), None)
    if waits is not None:                                      # not "take it first": the session has its take, it only sleeps
        raise HTTPException(409, detail={
            "code": "parked", "take": _tk.view(waits),
            "message": "The take of %s / %s is parked: resume it first (POST /api/take/%s/resume)." % (die, cfg or "-", waits["id"])})
    if not _write_lands_in_shared_layer(who):
        return
    ident = _who_ident(who)
    held = _tk.covering_all(die, cfg)
    if not held:
        if ident and _take_enforced_for(ident) and not _is_free_new_motor(die, ident):
            raise HTTPException(403, detail={
                "code": "take_required",
                "message": "%s / %s is a catalogue motor: take it first (POST /api/take), compute it, and save into the same motor (send X-Take-Id)."
                           % (die, cfg or "-")})
        return
    tid = str((who or {}).get("take_id") or "")
    other = next((t for t in held if t.get("holder") != ident or t.get("id") != tid), None)
    if other is not None:
        t = other
        mine = t.get("holder") == ident
        raise HTTPException(409, detail={
            "code": "held_by", "take": _tk.view(t),
            "message": "%s / %s is held by %s%s since %s (%s)." % (t["die"], t.get("config") or "-", t["holder"], (" [%s]" % t["label"]) if t.get("label") else "",
                                                                    t["taken_at"], t.get("purpose") or "no purpose given")
                       + (" Send the take id of this session in X-Take-Id." if mine else ""),
            "release": ("An administrator releases it: DELETE /api/take/%s." % t["id"]) if who.get("is_admin") else
                       "Ask the holder or an administrator to release it."})
    for t in held:
        if catalog_fingerprint(t["die"], t["config"], t.get("scope") or "config") != t.get("fingerprint"):
            raise HTTPException(409, detail={
                "code": "catalog_changed", "take": _tk.view(t),
                "message": "The catalogue copy of %s / %s changed since it was taken (somebody else wrote it). Discard this take and take it again."
                           % (t["die"], t.get("config") or "-")})


def _take_refresh(p: Path) -> None:
    """After a write of a catalogue yaml: when a take covers that die, its fingerprint follows the holder's own write."""
    try:
        from motor_ai_sim import takes as _tk
        die = p.parent.name
        # a die.yaml write is the writer's own (the guard let nobody else through), so it moves the fingerprint of every take of the die
        for t in _tk.covering_all(die, None if p.name == "die.yaml" else p.stem):
            _tk.update(t["id"], fingerprint=catalog_fingerprint(t["die"], t["config"], t.get("scope") or "config"))
    except Exception:   # noqa: BLE001 - a registry hiccup must never fail the save
        log.exception("take fingerprint refresh failed")


def _require_die_write(die: str, who: dict, cfg: Optional[str] = None,
                       style: str = "file") -> None:
    """May this caller write the named die?  The READ question, deliberately.

    A die in the caller's own workspace is theirs by construction; a PUBLISHED
    die is readable by every registered account and a save on it is a
    copy-on-write into the caller's workspace; a SHARED die needs the grant that
    lets the caller see it at all.  Which is exactly
    :func:`_require_die_access`'s answer — so write access is read access plus
    the copy, and there is no second table of rules to drift out of step.

    404 and not 403, for the reason stated there: a motor an account was never
    granted must not be distinguishable from one that does not exist, and a save
    is a perfectly good oracle if it answers differently.
    """
    # ACCESS first: an account that was never granted this die gets the old 404 whether or not somebody holds it (a held_by answer would name the
    # holder and the purpose of a motor it must not be able to tell from a missing one).
    if _ws_layering() and not who.get("is_admin"):
        _require_die_access(str(die), who.get("authorization"), cfg, style)
    _take_guard(str(die), who, cfg)


def _can_write_catalog(who: dict) -> bool:
    """What the tree / context routes report as ``can_write``.

    The same rule :func:`require_catalog_write` enforces, so the UI never offers
    a button the API refuses (nor hides one it would accept).  ``who`` is either
    a ``caller_identity`` mapping or a ``catalog_access`` one.
    """
    if who.get("is_admin"):
        return True
    if not _ws_layering():
        return False
    if who.get("mode") is not None:                      # catalog_access
        return who.get("mode") != MODE_ANONYMOUS
    ident = str(who.get("id") or "")
    return bool(ident) and ident != _auth.ANON_OWNER


def catalog_dies() -> list[dict]:
    """Every die on disk with its configuration and duty counts — the admin
    motor picker's source (unfiltered; the route behind it is admin-only)."""
    out: list[dict] = []
    from motor_ai_sim import die_archive as _da
    _archived = _da.archived_keys()           # an archived die leaves the picker too (motor_ai_sim.die_archive)
    for _e in _iter_die_entries():
        if _archived and _da.is_archived(_e, _archived):
            continue
        dd = Path(str(_e["dir"]))
        try:
            die = _load_yaml(dd / "die.yaml", "die")
        except HTTPException:      # a broken file must not blank the picker
            continue
        geo = die.get("geometry") or {}
        cfgs: list[dict] = []
        for cf in sorted(dd.glob("*.yaml")):
            if cf.name == "die.yaml":
                continue
            try:
                c = _load_yaml(cf, "configuration")
            except HTTPException:
                continue
            cfgs.append({"name": cf.stem, "duties": len(c.get("duties") or [])})
        out.append({
            "name": _e["name"],
            **({"layer": _e["layer"], "owner": _e["owner"] or None}
               if _ws_layering() else {}),
            "stator_diameter": geo.get("stator_diameter"),
            "slots": geo.get("num_slots"), "poles": geo.get("num_poles"),
            "configs": len(cfgs),
            "config_names": [c["name"] for c in cfgs],
            "duties": sum(c["duties"] for c in cfgs),
        })
    return out


def die_names() -> set[str]:
    """The die names a grant may legally reference."""
    return {str(e["name"]) for e in _iter_die_entries()}


def die_config_names(die: str) -> list[str]:
    """The configuration names of one die ("L12", "L20" ...), from the directory
    listing only — what a per-user default motor may legally name."""
    for e in _iter_die_entries():
        if str(e["name"]) == str(die):
            return sorted(f.stem for f in Path(str(e["dir"])).glob("*.yaml")
                          if f.name != "die.yaml")
    return []


def _load_yaml(p: Path, what: str) -> dict:
    try:
        from motor_ai_sim import fscache as _fsc     # parsed once per version of the file, a fresh copy each
        d = _fsc.read_yaml(p) or {}
        if not isinstance(d, dict):
            raise ValueError("not a mapping")
        return d
    except FileNotFoundError:
        raise HTTPException(404, detail=f"{what} not found: {p.name}")
    except Exception as e:  # noqa: BLE001 — a broken file must be SAID, not 500'd blind
        raise HTTPException(500, detail=f"{what} file {p.name} is unreadable: {e}")


#: libyaml writes the same text as the pure-Python writer in a third of the time.  The biggest configuration of the catalogue
#: (2.4 MB, 85 duties) takes 1 s instead of 3, and it is written while every other save waits (``catalog_lock``).
_YAML_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


def _dump_yaml(d: dict, f) -> None:
    yaml.dump(d, f, Dumper=_YAML_DUMPER, sort_keys=False, allow_unicode=True)


def _save_yaml(p: Path, d: dict, history_note: Optional[str] = None) -> None:
    # A configuration that is a FROZEN product revision (Rev A once Rev B exists) is read-only for good - one check here covers
    # every route that would rewrite it (owner 2026-10-27, motor_revisions).
    if p.name != "die.yaml":
        from motor_ai_sim import motor_revisions as _mr
        _mr.guard_config_write(p.parent.name, p.stem)
    # Stage 2: THE write seam.  A document resolved out of published/ or shared/
    # is redirected into the caller's own workspace (copying the die's yaml
    # documents across on the way), and an admin's ``?layer=shared`` write is
    # redirected the other way.  With layering off this is a no-op.
    p = _write_target(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    # A save into a WORKSPACE by a caller without the full-construction gate
    # never writes the CAD basis there (re-audit #2 R5): the document was read
    # whole (often from the shared original, ``thermal_path`` included) and a
    # controller / battery / duty save writes all of it back.  Shared writes
    # (the admin's ``?layer=shared``) and flat installs are untouched.
    _scrub_old = False
    if isinstance(d, dict) and _ws_layering():
        try:
            _in_ws = _classify_die_dir(p.parent)[0] == _WS.LAYER_WORKSPACE
        except Exception:                         # noqa: BLE001 — fail closed
            _in_ws = True
        if _in_ws and not _in_take_layer(p):                # a take layer is the holder's working copy of the shared documents: scrubbing it would be promoted over the catalogue
            from motor_ai_sim import construction_privacy as _cp
            if not _cp.caller_may_keep_construction():
                d = _cp.redact(d)
                _scrub_old = True
    # An unknown `applications` value is refused loudly, never written (owner 2026-10-13).
    if isinstance(d, dict) and "applications" in d:
        from motor_ai_sim.applications import ApplicationsError, validate_applications
        try:
            validate_applications(d.get("applications"))
        except ApplicationsError as exc:
            raise HTTPException(422, detail=f"{p.name}: {exc}")
    # An unknown `cad_variant` (full | frameless, the CAD assembly variant) is refused loudly, never written (owner 2026-10-15).
    if isinstance(d, dict) and "cad_variant" in d:
        from motor_ai_sim.cad.store import check_variant
        try:
            check_variant(d.get("cad_variant"), "cad_variant")
        except ValueError as exc:
            raise HTTPException(422, detail=f"{p.name}: {exc}")
    # Derived geometry is never written stale (2026-09-30): a die document's
    # `geometry` and a configuration's `geometry_overrides` get every derived
    # field they carry recomputed from their own inputs.  Behind the same
    # switch as the payload — motor_geometry.fresh_derived_on_write.
    try:
        from motor_ai_sim.geometry.motor_geometry import (
            fresh_derived_on_write, refresh_derived_geometry)
        if fresh_derived_on_write() and isinstance(d, dict):
            for _gk in ("geometry", "geometry_overrides"):
                if isinstance(d.get(_gk), dict):
                    d[_gk] = refresh_derived_geometry(d[_gk])
    except Exception:   # noqa: BLE001 — a refresh hiccup must never lose a save
        log.exception("derived-geometry refresh before save failed (save proceeds)")
    # the writer's OWN temp file: with one name per document a second writer truncated the first one's half-written file, and
    # the rename published it
    tmp = p.with_name(f"{p.stem}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            _dump_yaml(d, f)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if _in_take_layer(p):                                  # a CONFIGURATION take changes its configuration only (a die-level key needs the whole motor)
        try:
            _take_scope_check(p, tmp)
        except HTTPException:
            tmp.unlink(missing_ok=True)
            raise
    _behind_snapshot = None
    if _in_take_layer(p):
        try:
            from motor_ai_sim.routes import takes as _take_routes
            _behind_snapshot = _take_routes._sheet_snapshot(p)
        except Exception:  # noqa: BLE001 - bookkeeping must not stop a sheet save
            log.exception("take live-behind snapshot failed (save proceeds)")
    # ── Catalog history ──────────────────────────────────────────────────────
    # config/dies is NOT under git, and the ripple-optimized 150 was only
    # recoverable through an optimizer side-effect (incident 2026-08-24).
    # Every overwrite that CHANGES a file first snapshots the old version into
    # .history/<die>/<file>.<stamp>.yaml (30 newest kept).  Best-effort: a
    # history hiccup must never fail the save itself.
    try:
        if p.exists():
            old = p.read_bytes()
            if _scrub_old:
                # nor in the history snapshot of the version it replaces
                from motor_ai_sim import construction_privacy as _cp
                try:
                    old = _cp.scrub_bytes(p.name, old) or old
                except ValueError:
                    old = b""
            if old and old != tmp.read_bytes():
                hdir = p.parent.parent / ".history" / p.parent.name
                hdir.mkdir(parents=True, exist_ok=True)
                snaps = sorted((f for f in hdir.iterdir() if _hist_parse_stamp(f.name, p.stem)),
                               key=lambda f: (_hist_parse_stamp(f.name, p.stem), f.name))
                # One stamp = one version.  A save of the editor writes the document three times within a second; the second
                # snapshot used to replace the first, so the version from BEFORE the save was the one that got lost.
                taken = {_hist_parse_stamp(f.name, p.stem) for f in snaps}
                when = datetime.now()
                while when.strftime("%Y%m%d-%H%M%S") in taken:
                    when += timedelta(seconds=1)
                _hn = f".{history_note}" if history_note else ""     # "<stem>.<stamp>[.note].yaml"
                (hdir / f"{p.stem}.{when.strftime('%Y%m%d-%H%M%S')}{_hn}.yaml").write_bytes(old)
                for s in snaps[:-29]:
                    s.unlink()
    except Exception:   # noqa: BLE001
        log.exception("catalog history snapshot failed (save proceeds)")
    _replace_with_retry(tmp, p)
    _take_refresh(p)
    if _behind_snapshot is not None:
        try:
            _take_routes._sheet_saved(_behind_snapshot)
        except Exception:  # noqa: BLE001 - bookkeeping must not stop a sheet save
            log.exception("take live-behind update failed (save proceeds)")


def _replace_with_retry(tmp: Path, p: Path) -> None:
    """``tmp -> p``, retried — the catalog's twin of ``json_store``'s replace.

    ON WINDOWS a rename fails with ``PermissionError`` while ANY other handle is
    open on the DESTINATION, and these files are read on request paths: the
    catalog tree the browser polls every few seconds opens every configuration
    yaml.  ``json_store`` learned this on 2026-09-03 and retries; ``_save_yaml``
    did not, so a duty save that landed while the catalog was being read died
    with a bare 500 and left an orphan ``.tmp`` beside the file (lived
    2026-09-14: a coupled run's 7-minute answer refused to save three times in a
    row while the Thermal tab was open).

    Same budget as ``json_store``, and the same last resort: rather than lose a
    save the document is written IN PLACE, under that module's per-path lock, and
    the fallback is logged as a WARNING naming the file.  A reader that catches
    the in-place write mid-parse sees an unreadable yaml and says so on the next
    read; a silently dropped save is the outcome that cannot be recovered from.
    """
    import os as _os
    import time as _time
    from motor_ai_sim.json_store import (_REPLACE_BACKOFF_MAX_S,
                                         _REPLACE_BACKOFF_S, _REPLACE_TRIES,
                                         lock_for)
    last: Optional[BaseException] = None
    delay = _REPLACE_BACKOFF_S
    for attempt in range(1, _REPLACE_TRIES + 1):
        try:
            _os.replace(tmp, p)
            if attempt > 1:
                log.info("%s: os.replace succeeded on attempt %d (the file was "
                         "locked by another reader)", p.name, attempt)
            return
        except PermissionError as e:      # Windows: destination handle open
            last = e
            if attempt < _REPLACE_TRIES:
                _time.sleep(delay)
                delay = min(_REPLACE_BACKOFF_MAX_S, delay * 2)
    with lock_for(p):
        p.write_bytes(tmp.read_bytes())
    log.warning("%s: os.replace stayed locked after %d tries (%s) — wrote the "
                "configuration IN PLACE under the store lock instead of losing "
                "the save", p, _REPLACE_TRIES, last)
    try:
        tmp.unlink()
    except OSError:
        pass


def _plain(v):
    """OmegaConf/DictConfig → plain python (yaml-safe)."""
    try:
        from omegaconf import OmegaConf
        if OmegaConf.is_config(v):
            return OmegaConf.to_container(v, resolve=True)
    except Exception:
        pass
    return v


def _live_cfg() -> dict:
    c = _plain(get_config(reload=True))
    return c if isinstance(c, dict) else dict(c)


def _sim_of(c: dict) -> dict:
    return dict(c.get("simulation") or {})


def _live_parts() -> dict:
    """The live machine's per-part accounting states, or {} when every part is
    included.  Same shape the configuration file stores under ``parts:`` and
    the ``?mat=`` payload carries under ``parts``.

    ``ALWAYS_INCLUDED_PARTS`` (the shaft — owner rule 2026-09-29: "the shaft
    must take part in every motor") never lands here even if the live state
    says otherwise: ``included`` is not stored, so silently dropping it is
    exactly what storing ``included`` would do.  ``_live_shaft_note`` is the
    loud half of the same rule, for callers that must tell the user.
    """
    try:
        from motor_ai_sim.part_states import config_part_states, ALWAYS_INCLUDED_PARTS
        out = dict(config_part_states())
        for _part in ALWAYS_INCLUDED_PARTS:
            out.pop(_part, None)
        return out
    except Exception:      # noqa: BLE001
        return {}


def _live_shaft_note() -> str:
    """One-line warning when the live machine's shaft state is not
    ``included`` — surfaced in config-creation / duty-save responses so the
    override is never silent."""
    try:
        from motor_ai_sim.part_states import forced_override_note
        return forced_override_note()
    except Exception:      # noqa: BLE001
        return ""


def _config_role(c: dict) -> tuple:
    """WHAT THIS CONFIGURATION IS, read off its duties.

    User 2026-09-10: *"why does it say motor here, when it's a generator"* — the chip said
    `motor` on a configuration named "reference generator" whose every duty is a generator
    duty.  `role` was captured ONCE, at creation, from whatever the Simulation
    panel's mode toggle happened to be, written into the yaml and never looked
    at again; nothing kept it in step with the duties that were then saved
    under it.

    The duties ARE the answer: a configuration whose duties all generate is a
    generator whatever the toggle said the day it was made.  Mixed duties are
    said as "mixed" rather than resolved by majority — a machine that both
    drives and generates is a real thing and picking one would hide it.  The
    stored value survives only as the fallback for a configuration that has no
    duties yet, which is the one case where the creation-time toggle is all
    there is.

    Returns (role, source) — `source` says which of the two answered, so the
    catalog can explain itself in a tooltip instead of just asserting.
    """
    stored = str(c.get("role") or "motor").strip().lower()
    modes = set()
    for d in (c.get("duties") or []):
        if not isinstance(d, dict) or is_test_duty(d):      # a bench-test point says nothing of the role
            continue
        m = str(d.get("mode") or "").strip().lower()
        if m in ("motor", "generator"):
            modes.add(m)
    if not modes:
        return (stored if stored in ("motor", "generator") else "motor",
                "stored")
    if len(modes) == 1:
        return (next(iter(modes)), "duties")
    return ("mixed", "duties")


def config_classes(c: dict, dr_cfg: Optional[dict] = None
                   ) -> Dict[str, Optional[Dict[str, Any]]]:
    """``{duty name: duty_class.classify(...)}`` for one configuration —
    its yaml entries and its stored coupled records (``dr_cfg`` is
    ``duty_results.index(die)[cfg]``; read here when not given)."""
    from motor_ai_sim import duty_class as _dcl
    if dr_cfg is None:
        try:
            from motor_ai_sim import duty_results as _dr
            dr_cfg = _dr.get(str(c.get("die") or ""), str(c.get("name") or ""))
        except Exception:                                   # noqa: BLE001
            dr_cfg = {}
    out: Dict[str, Optional[Dict[str, Any]]] = {}
    for d in (c.get("duties") or []):
        if not isinstance(d, dict) or not d.get("name"):
            continue
        n = str(d["name"])
        out[n] = _dcl.classify(d, ((dr_cfg or {}).get(n) or {}).get("coupled"))
    return out


def config_rated_duty(c: dict, classes: Optional[Dict[str, Any]] = None
                      ) -> Optional[str]:
    """The duty a catalog card and a datasheet's rated column show (owner
    2026-10-19): :func:`config_default_duty`, unless that one is SHORT-TIME
    and the configuration has a CONTINUOUS duty — a short-time duty is never
    shown as the rating."""
    from motor_ai_sim import duty_class as _dcl
    names = [str(d.get("name")) for d in (c.get("duties") or [])
             if isinstance(d, dict) and d.get("name") and not is_test_duty(d)]
    return _dcl.prefer_continuous(config_default_duty(c), classes or {}, names)


def config_default_duty(c: dict) -> Optional[str]:
    """The mode the catalog shows (and loads) for a configuration — owner
    2026-10-13: one row per motor outside, only the DEFAULT mode in it.

    The per-config flag ``default_duty`` (default ``rated``) names it.  A flag
    that points at no existing duty (deleted, renamed, never saved) is not an
    error: the rule falls back, in order, to a duty named exactly ``rated``,
    the first duty whose name starts with ``rated`` (``rated 0.5x9 mm``), then
    the first duty.  ``None`` only when the configuration has no duties."""
    # a test / validation point is never the default mode (owner 2026-10-28)
    names = [str(d.get("name")) for d in (c.get("duties") or [])
             if isinstance(d, dict) and d.get("name") and not is_test_duty(d)]
    if not names:
        return None
    want = str(c.get("default_duty") or "rated").strip()
    if want in names:
        return want
    if "rated" in names:
        return "rated"
    low = [n for n in names if n.lower().startswith("rated")]
    return low[0] if low else names[0]


def _cogging_view(die_doc: dict, cfg_doc: dict, stored_by_duty: Optional[dict]) -> Optional[dict]:
    """The saved cogging torque of a configuration as a screen shows it (None = nothing saved; never raises)."""
    try:
        from motor_ai_sim import cogging as _cg
        blk = _cg.block_of(cfg_doc)
        if blk is None:
            return None
        return _cg.view(blk, current_sig=_cg.block_build_sigs(die_doc, cfg_doc), cfg_doc=cfg_doc, stored_by_duty=stored_by_duty)
    except Exception:                                        # noqa: BLE001 - a display number must never fail the tree
        return None


def _build_sig(die_doc: dict, cfg_doc: dict) -> str:
    """Fingerprint of the BUILD a result was computed on: the die's stamped
    geometry + the configuration's free-key overrides + winding + materials.
    Duty RESULTS carry the sig they were recorded under; a mismatch against
    the configuration's current sig marks them 'computed on an older build'.

    This is the STAMP a new result is written with.  To JUDGE a stored stamp,
    use :func:`_build_sigs` / :func:`build_sig_moved`: one build has more than
    one spelling (see there)."""
    return _build_sig_of(die_doc, cfg_doc, cfg_doc.get("materials") or {})


def _materials_without_defaults(mats: dict) -> dict:
    """``mats`` minus the parts that only name the project default
    (``_ABSENT_MATERIALS``) — the spelling of a configuration that never named
    them, because a load fills exactly those values in."""
    return {k: v for k, v in (mats or {}).items()
            if not (k in _ABSENT_MATERIALS and v == _ABSENT_MATERIALS[k])}


def _materials_with_defaults(mats: dict) -> dict:
    """``mats`` with every unnamed default part filled in (the reverse spelling)."""
    out = dict(mats or {})
    for k, v in _ABSENT_MATERIALS.items():
        if not out.get(k):
            out[k] = v
    return out


def _slots_of(die_doc: dict, cfg_doc: dict) -> int:
    """The slot count of the configuration as the CAD resolves it; 0 when its documents name none."""
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override, slots_of
    try:
        return slots_of(merge_geo_override(dict((die_doc or {}).get("geometry") or {}),
                                           dict((cfg_doc or {}).get("geometry_overrides") or {})))
    except Exception:                                        # noqa: BLE001 - unknown, never a false alarm
        return 0


def _build_sigs(die_doc: dict, cfg_doc: dict, *, coils: bool = True) -> tuple:
    """Every signature that names the configuration's CURRENT build — the
    stamp :func:`_build_sig` writes first, then the same build spelled with
    the default liner / enamel / conductor left unnamed, then spelled with
    them named.

    ABSENT IS NOT CHANGED (owner 2026-11-11, phone: a catalog motor opened on
    "⚠ rated / ⚠ peak" and "Run Simulation").  On 2026-10-30/31 the catalog
    files that never named the slot liner, the enamel or the conductor got
    them written in — the very values a load had always filled for them
    (``_ABSENT_MATERIALS``: Nomex, polyimide, copper).  The machine every
    stored duty was solved on did not change; only its description did, and
    hashing the description flagged every one of those results "computed on an
    older build".  The duty-save path already carried such stamps forward
    (``_restamp_results``); the files edited elsewhere were not, so the
    judgement accepts both spellings instead.  A material that CONTRADICTS
    the default (Al2O3 where the default is Nomex) is a different build and
    still moves the signature.

    ``coils=False``: the stamps the same build had before its coils came onto
    their own teeth (``geometry_2d.coils_tag``) — for a result no current flows
    in (``cogging.block_build_sigs``)."""
    mats = cfg_doc.get("materials") or {}
    out = [_build_sig(die_doc, cfg_doc) if coils else _build_sig_of(die_doc, cfg_doc, mats, coils=False)]          # the stamp itself, first
    for alt in (_materials_without_defaults(mats), _materials_with_defaults(mats)):
        s = _build_sig_of(die_doc, cfg_doc, alt, coils=coils)
        if s not in out:
            out.append(s)
    # Stamps written while the stored coil count was stale: a save that healed the count recorded the signatures of
    # that build (count-only difference) in ``build_sig_count_aliases`` (:func:`_alias_count_only`), so nothing the heal
    # touched reads "computed on an older build".
    _al = cfg_doc.get("build_sig_count_aliases")
    if isinstance(_al, dict):                      # {current signature: [stamps of the same build before the heal]}
        for alias in (_al.get(out[0]) or []):      # valid only while the build is still the one that was healed
            if isinstance(alias, str) and alias and alias not in out:
                out.append(alias)
    return tuple(out)


def _stamp_for(die_doc: dict, cfg_doc: dict, summary: Any) -> str:
    """The build stamp of numbers being SAVED: today's build - or, when their summary says they were solved with the coils
    where they stood before 2026-12-26, that build's: an older run stays one however late it is saved."""
    from motor_ai_sim.simulation.geometry_2d import older_coils
    s = summary if isinstance(summary, dict) else {}
    older = bool(s) and older_coils(_slots_of(die_doc, cfg_doc), s.get("coil_placement"))
    return _build_sig_of(die_doc, cfg_doc, cfg_doc.get("materials") or {}, coils=not older)


def build_sig_moved(stamp: Any, sigs: Any) -> bool:
    """True when a stored ``build_sig`` stamp names a build other than the
    current one.  ``sigs`` is :func:`_build_sigs`' tuple (a bare string is
    accepted too).  Unknown on either side is NOT moved — the rule every
    caller already had (``stamp and sig and stamp != sig``)."""
    if isinstance(sigs, str):
        sigs = (sigs,)
    sigs = tuple(s for s in (sigs or ()) if s)
    return bool(stamp and sigs and str(stamp) not in sigs)


def stored_build_stale(die_doc: dict, cfg_doc: dict, duty: str) -> Optional[bool]:
    """Was duty ``duty``'s STORED result solved on another build than the
    configuration's current one?  ``None`` = unknown (no such duty, or its
    result carries no stamp).

    The stamp is the duty result's ``build_sig`` (what the tree's amber chip
    reads), else its primary run's.  Judged with :func:`build_sig_moved`
    against every spelling of the build (:func:`_build_sigs`), so the
    Thermal and Mechanical tabs call a stored map current exactly when the
    Motors row calls the point current (owner 2026-11-11: a catalog motor is
    already computed; loading it shows its stored results)."""
    if not isinstance(cfg_doc, dict) or not duty:
        return None
    d = next((x for x in (cfg_doc.get("duties") or [])
              if isinstance(x, dict) and str(x.get("name") or "") == str(duty)), None)
    if d is None:
        return None
    res = d.get("result") if isinstance(d.get("result"), dict) else {}
    stamp = res.get("build_sig")
    if not stamp:
        run = (d.get("runs") or {}).get(_primary_drive(d)) if isinstance(d.get("runs"), dict) else None
        stamp = run.get("build_sig") if isinstance(run, dict) else None
    if not stamp:
        return None
    try:
        sigs = _build_sigs(die_doc or {}, cfg_doc)
    except Exception:                                        # noqa: BLE001 - unknown, never a false alarm
        return None
    return build_sig_moved(stamp, sigs)


def _build_sig_of(die_doc: dict, cfg_doc: dict, materials: dict, *, coils: bool = True) -> str:
    """The hash behind :func:`_build_sig`, over an explicit materials map."""
    import hashlib
    import json as _json
    from motor_ai_sim.simulation.geometry_2d import coils_tag
    _placed = coils_tag(_slots_of(die_doc, cfg_doc)) if coils else None
    src = {
        "geo": die_doc.get("geometry") or {},
        "ov": cfg_doc.get("geometry_overrides") or {},
        "winding": cfg_doc.get("winding") or {},
        "materials": materials or {},
        # Per-part accounting states (included / reference / excluded).  A
        # frameless build that stops billing its shaft — or solves it as air —
        # is not the build its earlier duties were computed on: `excluded`
        # changes the FIELD and `reference` changes every N·m/kg, so a flip
        # must flag stored results as computed on an older build, exactly as
        # re-assigning the core steel does.  Absent (every part included) the
        # key is a missing dict, so pre-existing signatures are unchanged only
        # when the configuration carries no `parts:` block — which is every
        # configuration written before this feature.
        **({"parts": cfg_doc["parts"]} if cfg_doc.get("parts") else {}),
        # The configuration's own coil (bend radius / straight overhang, owner
        # 2026-11-02): it moves k_end, so R, copper loss and copper mass — a
        # result computed before the edit is on an older build.  Absent block =
        # the signature every configuration had before.
        **({"coil": cfg_doc["coil_overrides"]} if cfg_doc.get("coil_overrides") else {}),
        # WHERE THE COILS STAND (2026-12-26): on the slot counts whose coils
        # came onto their own teeth a result of before was solved with other
        # teeth wound — an older build.  Every other count: the key is absent.
        **({"coil_placement": _placed} if _placed else {}),
    }
    return hashlib.sha1(
        _json.dumps(src, sort_keys=True, default=str).encode()).hexdigest()[:12]


# ── stored RUNS: one per excitation source, beside the duty ──────────────────
# A duty's PRIMARY result is the sinusoidal-CURRENT run: that is the number the
# catalog row shows and what every comparison is made against.  The same duty
# run on the PWM inverter (or a 120° block) answers a different question about
# the same operating point, and it costs twelve minutes — but saving it used to
# OVERWRITE the sine snapshot, and re-loading the duty then restored the PWM
# settings, so every later Run became a PWM solve (user 2026-09-02).
#
# So every excitation keeps its own entry under `runs:`, keyed by drive, and
# the heavy waveform payload goes into a gzip sidecar under
# ``config/dies/<die>/runs/<config>/<duty>.<drive>.json.gz`` — out of the yaml,
# which stays a file an engineer can read.  The top-level mesh/summary/result
# remain the sine story; a duty with no `runs:` block behaves exactly as it did
# before this existed, and its file is not rewritten until the user saves it.
_RUN_DRIVES = ("current", "voltage", "pwm_voltage", "bldc_current",
               "custom_current")

# The per-element arrays no chart reads: one full mesh + A_z per animation
# frame, the last frame's field, and the per-triangle demagnetisation map.
# They turn a 0.7 MB run into hundreds of megabytes (the .last_transient
# incident, 2026-09-01) and are dropped on the way in — re-run to get them.
_RUN_HEAVY_KEYS = ("frames", "field", "demag_field", "demag_coef_per_tri")

# What a single stored run may weigh before the request is refused outright.
_RUN_MAX_BYTES = 8 * 1024 * 1024


def _run_drive(name) -> str:
    """Validate an excitation NAMED BY THE CALLER (endpoint parameter)."""
    d = str(name or "").strip()
    if d not in _RUN_DRIVES:
        raise HTTPException(422, detail=(
            f"unknown excitation '{name}' — expected one of: "
            + ", ".join(_RUN_DRIVES)))
    return d


def _drive_of(explicit=None, settings=None, summary=None) -> str:
    """Which excitation a saved run was solved with, from whichever of the
    three witnesses can answer: the caller's own field, the run summary's
    `drive`, or the panel settings' `sim.drive`.  Anything unrecognised (a
    duty saved before this existed) reads as `current` — the behaviour every
    stored duty has always had."""
    for cand in (
            explicit,
            (summary or {}).get("drive") if isinstance(summary, dict) else None,
            (settings or {}).get("sim.drive") if isinstance(settings, dict) else None):
        d = str(cand or "").strip()
        if d in _RUN_DRIVES:
            return d
    return "current"


def _with_mech_loss(d: Dict[str, Any]) -> Any:
    """The duty's ``result``, with ``loss_mech_w`` DERIVED when it is absent.

    Bearings and windage began to be saved with a duty on 2026-09-11, so every
    duty written before that has an efficiency that carries them (it is the
    shaft efficiency) and no watts to show for it — the catalog would print the
    electromagnetic loss beside a shaft efficiency, and mark it as unknown.
    Nobody should have to press save on a machine they did not change to get a
    field the code learned to store afterwards (user: "I didn't change
    anything, why do I need to resave everything again?"), so it is read back here from the
    run's own summary, which has carried ``P_bearings_W`` / ``P_windage_W`` all
    along.  Derived at SERVE time: nothing is rewritten, and a duty re-saved
    later simply stops needing this.
    """
    r = d.get("result")
    if not isinstance(r, dict) or r.get("loss_mech_w") is not None:
        return r
    from motor_ai_sim.duty_headline import friction_w
    runs = d.get("runs") or {}
    first = _primary_drive(d)
    # the duty's own summary, then the run it came from, then the others - a run at another speed has another friction
    for su in (d.get("summary"), *((runs.get(k) or {}).get("summary") for k in sorted(runs, key=lambda k: k != first))):
        x = friction_w(su)
        if x is None or not _same_speed(d.get("rpm"), su.get("rpm")):
            continue
        return {**r, "loss_mech_w": round(x, 1), "loss_mech_derived": True}
    return r


def _same_speed(duty_rpm: Any, run_rpm: Any) -> bool:
    """Is the run at the duty's speed (0.5 rpm)?  A record that does not name one of them is not refused."""
    try:
        return abs(float(duty_rpm) - float(run_rpm)) <= 0.5
    except (TypeError, ValueError):
        return True


def _terminal_loss_view(d: Dict[str, Any], c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """``terminals.duty_terminal_budget`` of the duty's stored summary and the configuration's ``terminals:`` block, or
    None (no block, no summary, no phase current).  Never raises: a malformed block must not sink the tree.

    ``d`` = the duty with its headline (``duty_headline.view``): the efficiency at the terminals starts from the power and the
    efficiency printed beside it, not from the 2-D ones of the solve (1 point too high on a short motor)."""
    blk = (c or {}).get("terminals")
    if not blk:
        return None
    try:
        from motor_ai_sim.terminals import duty_terminal_budget
        s, h, eta = d.get("summary"), d.get("headline") or {}, (d.get("result") or {}).get("efficiency_pct")
        if h.get("basis") in ("em_3d", "em_2d") and eta is not None and d.get("power_kw"):
            from motor_ai_sim.duty_headline import friction_w
            keys = ("efficiency", "P_mech_W") if friction_w(s) is None else ("efficiency_shaft", "P_shaft_net_W")
            s = {**{k: v for k, v in s.items() if k not in ("efficiency_shaft", "P_shaft_net_W")},
                 keys[0]: float(eta) / 100.0, keys[1]: float(d["power_kw"]) * 1000.0}
        return duty_terminal_budget(s, blk)
    except Exception:                                        # noqa: BLE001
        return None


def _die_doc_for_sig(die: str) -> dict:
    """The die document, for `_build_sig`.  Best-effort: a signature that cannot
    be computed must never fail a duty save."""
    try:
        return _load_yaml(_die_file(die), "die")
    except Exception:                                        # noqa: BLE001
        return {}


def _restamp_results(c: dict, old_sig: str, new_sig: str) -> int:
    """Move every duty result carrying ``old_sig`` onto ``new_sig``.

    Used for ONE case only — see the caller: the configuration adopted
    materials it had simply never named, so the build did not change, only its
    description did.  Returns how many results were moved.
    """
    if not old_sig or not new_sig or old_sig == new_sig:
        return 0
    n = 0
    for d in (c.get("duties") or []):
        if not isinstance(d, dict):
            continue
        for holder in [d.get("result")] + [
                (r or {}).get("result") for r in (d.get("runs") or {}).values()]:
            if isinstance(holder, dict) and holder.get("build_sig") == old_sig:
                holder["build_sig"] = new_sig
                n += 1
    # the configuration's no-load cogging torque is judged by the same build
    _cog = c.get("cogging")
    if isinstance(_cog, dict) and _cog.get("build_sig") == old_sig:
        _cog["build_sig"] = new_sig
        n += 1
    return n


def _primary_drive(entry: dict) -> str:
    """The excitation the duty's PRIMARY (top-level) snapshot was solved with.

    The saved summary / mesh settings answer first.  A duty whose primary is a RESULT only (no summary, no mesh) has no
    such witness: it keeps the excitation its result was recorded under in ``primary_drive`` (written by
    ``record_duty_result`` when a non-sine result became primary), so a second result of that same excitation can refresh
    it.  Rows without the key read exactly as before."""
    s, m = entry.get("summary"), entry.get("mesh")
    d = _drive_of(None, m, s)
    stored = str(entry.get("primary_drive") or "").strip()
    stated = any(x in _RUN_DRIVES for x in (
        str(s.get("drive") or "").strip() if isinstance(s, dict) else "",
        str(m.get("sim.drive") or "").strip() if isinstance(m, dict) else ""))
    if not stated and stored in _RUN_DRIVES:
        return stored
    return d


def _run_stem(duty: str) -> str:
    """A file name for a duty that may be written in any alphabet.

    The Latin/digit run of the name for readability plus 8 hex of its sha1, so
    two duties whose names differ only in a Cyrillic look-alike ('30C' vs
    '30С' — the trap from 2026-09-01) can never land on the same file, and a
    fully Cyrillic name still gets a name at all.  STABLE: the same duty name
    always maps to the same stem, which is what makes rename / duplicate /
    delete bookkeeping possible without a lookup table."""
    import hashlib
    raw = str(duty)
    ascii_part = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_")[:40]
    h = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{ascii_part}-{h}" if ascii_part else f"duty-{h}"


def _admin_shared_die_dir(die: str, *, source_dir: Optional[Path] = None) -> Path:
    """Target a verified admin's catalog writes at the shared die folder.

    Existing workspace-only legacy motors must be migrated as a complete,
    reviewed snapshot first; a single YAML write would create a half-shadowed
    shared die and strand its saved results. A genuinely new die has no
    workspace ``die.yaml`` yet and may be created directly in shared.
    """
    _segment_or_422(str(die), "die")
    shared = Path(str(_WS.shared_root())) / "dies" / str(die)
    if (shared / "die.yaml").is_file():
        return shared
    own = Path(source_dir) if source_dir is not None else (_dies_dir() / str(die))
    if (own / "die.yaml").is_file():
        raise HTTPException(
            409,
            detail=(f"'{die}' is still a workspace-only motor; migrate its "
                    "complete catalog copy before saving it to the shared catalog"))
    return shared


def _w_die_dir(die: str) -> Path:
    """The saved-result folder for this die, whether or not it is there yet.

    ``die`` is the name the API was addressed with, which for another account's
    published work is its community label — the same name ``_copy_on_write``
    gives the copy, so a save and its sidecars land together. Verified admin
    requests write to the curated shared catalog; other callers stay local.
    """
    if _die_in_take(die):                                  # the holder's working copy: his runs / sidecars land beside it
        return _take_dies() / str(die)
    if (_WS.is_verified_admin_request()
            and _WS.write_layer() == _WS.LAYER_PUBLISHED):
        raise HTTPException(409, detail=(
            "admin catalog saves go to the shared catalog; publish a copy "
            "through the community publish action"))
    if _WS.is_verified_admin_request():
        return _admin_shared_die_dir(die)
    return _dies_dir() / str(die)


def _live_die_dir(die: str) -> Path:
    """Where ``die`` lives in the LIVE catalogue for the caller, never in a take layer: the folder an additive record outside the motor (a saved
    optimisation run) is written to, so a promote or discard of a take cannot lose it.  Same target as ``_w_die_dir`` for a request without a take."""
    if (_WS.is_verified_admin_request()
            and _WS.write_layer() == _WS.LAYER_PUBLISHED):
        raise HTTPException(409, detail=(
            "admin catalog saves go to the shared catalog; publish a copy "
            "through the community publish action"))
    if _WS.is_verified_admin_request():
        return _admin_shared_die_dir(die)
    return _dies_dir() / str(die)


def _src_die_dir(die: str) -> Optional[Path]:
    """The published/shared folder this die also lives in, or ``None``.

    Where a read falls THROUGH to.  Kept separate from ``_die_dir`` because
    after a copy-on-write the resolver answers "workspace" and the results the
    other layer still holds would otherwise become unreachable.
    """
    return _WS.source_die_dir(str(die))


def _src_runs_dir(die: str, cfg: str) -> Optional[Path]:
    """The stored runs of ``cfg`` in that other layer, when this caller may read them, else ``None``."""
    from motor_ai_sim.motor_access import read_through_allowed
    src = _src_die_dir(die)
    if src is None or not read_through_allowed(str(die), str(cfg)):
        return None
    runs = Path(str(src)) / "runs" / str(cfg)
    return runs if runs.is_dir() else None


def _under_workspace(p: Path) -> bool:
    if not _ws_layering():
        return True
    try:
        Path(str(p)).relative_to(_dies_dir())
        return True
    except ValueError:
        return False


def _runs_dir(die: str, cfg: str) -> Path:
    """Where this die's run sidecars are written for this request identity."""
    return _w_die_dir(die) / "runs" / cfg


def _run_rel(cfg: str, duty: str, drive: str) -> str:
    """The sidecar's path RELATIVE to the die folder — what `payload_file`
    stores, so renaming or duplicating a WHOLE die carries its runs unchanged."""
    return f"runs/{cfg}/{_run_stem(duty)}.{drive}.json.gz"


def _run_path(die: str, rel: str) -> Path:
    """READ path for a stored run: the workspace's own copy, else the layer the
    die was published or curated in.  Writers call :func:`_run_path_w`."""
    if _die_in_take(die) and (_take_dies() / str(die) / str(rel)).is_file():      # the holder's own stored run first
        return _take_dies() / str(die) / str(rel)
    if _WS.is_verified_admin_request():
        shared = Path(str(_WS.shared_root())) / "dies" / str(die) / str(rel)
        if shared.is_file():
            return shared
        # Workspace-only motors remain readable until the reviewed migration;
        # they are never the destination of a new admin result write.
        own = _dies_dir() / str(die) / str(rel)
        if own.is_file():
            return own
        return shared
    w = _w_die_dir(die) / str(rel)
    if w.is_file() or not _ws_layering():
        return w
    src = _src_die_dir(die)
    if src is not None and (src / str(rel)).is_file():
        # ``runs/<configuration>/<file>``: another layer's file opens only for its own configuration's reader
        parts = Path(str(rel)).parts
        if len(parts) >= 3 and parts[0] == "runs" and _src_runs_dir(die, parts[1]) is not None:
            return src / str(rel)
    return w


def _run_path_w(die: str, rel: str) -> Path:
    return _w_die_dir(die) / str(rel)


def _strip_run_payload(payload: dict) -> dict:
    return {k: v for k, v in dict(payload or {}).items()
            if k not in _RUN_HEAVY_KEYS}


def _write_run_payload(die: str, rel: str, duty: str, drive: str,
                       payload: dict) -> int:
    """Gzip the run's waveforms next to the die.  The duty NAME rides inside
    the file: the stem is hashed, and a folder of hashes nobody can read is
    not a catalog anyone can repair by hand."""
    import gzip
    import json as _json
    p = _run_path_w(die, rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = _json.dumps({"name": duty, "drive": drive,
                        "recorded_at": datetime.now().isoformat(timespec="seconds"),
                        "payload": _strip_run_payload(payload)},
                       default=str).encode("utf-8")
    tmp = p.with_suffix(".tmp")
    with gzip.open(tmp, "wb") as f:
        f.write(body)
    tmp.replace(p)
    return p.stat().st_size


def _read_run_payload(die: str, rel: str) -> Optional[dict]:
    import gzip
    import json as _json
    p = _run_path(die, rel)
    if not p.is_file():
        return None                     # the entry outlived its file — say so
    try:
        with gzip.open(p, "rb") as f:
            d = _json.loads(f.read().decode("utf-8"))
    except Exception as e:              # noqa: BLE001 — a corrupt sidecar must be SAID
        raise HTTPException(500, detail=(
            f"stored run payload '{rel}' is unreadable: {e} — load the duty "
            "and re-run the point to record it again"))
    return d.get("payload") if isinstance(d, dict) else None


def _star_delta_of(c: dict, duty: Optional[str]) -> str:
    """'star' | 'delta' for a duty load: the DUTY's own stored connection
    first (the one its results were solved with — two duties of one
    configuration may run in Y and in Δ), then its saved panel setting
    (`mesh['sim.starDelta']`), then the configuration's winding block, then
    star."""
    v = None
    if duty is not None:
        d = next((x for x in (c.get("duties") or [])
                  if isinstance(x, dict) and x.get("name") == duty), None)
        v = (d or {}).get("star_delta") or ((d or {}).get("summary") or {}).get("star_delta")
        if not v:
            m = (d or {}).get("mesh") if isinstance((d or {}).get("mesh"), dict) else {}
            v = (m or {}).get("sim.starDelta")
    if not v:
        v = (c.get("winding") or {}).get("star_delta")
    return "delta" if str(v or "star").lower().startswith("d") else "star"


def _store_run(die: str, cfg: str, cfg_doc: dict, entry: dict, drive: str, *,
               settings=None, summary=None, result=None,
               assignment_sig=None, payload=None) -> dict:
    """Record (or update) this duty's run for ONE excitation.  Fields not sent
    inherit from the previous record of the same drive — the save arrives in
    three calls (point, result, waveforms) and none of them may erase what the
    other two put there."""
    runs = entry.get("runs")
    if not isinstance(runs, dict):
        runs = {}
    prev = runs.get(drive) if isinstance(runs.get(drive), dict) else {}
    if summary is None and result is None and payload is None and any(prev.get(k) for k in ("summary", "result", "payload_file")):
        # Settings alone are the definition of the NEXT run.  The stored numbers keep the settings, the build stamp and the time
        # they were solved with: a new stamp here called an older build's run current.
        entry["runs"] = runs
        return prev
    rec: dict = {"recorded_at": datetime.now().isoformat(timespec="seconds")}
    try:
        rec["build_sig"] = _stamp_for(_load_yaml(_die_file(die), "die"), cfg_doc,
                                      summary if summary is not None else prev.get("summary"))
    except HTTPException:
        pass                            # a die that cannot be read is not fatal here
    # WHEN and with WHICH SOLVER it was solved, not only when it was saved (run_currency).  Never inherited: a call that
    # brings new numbers without a solve time must not pass for the older run.
    from motor_ai_sim import run_currency as _rc
    rec.update(_rc.stamp(die, cfg, str(entry.get("name") or ""), payload, summary))
    sig = assignment_sig if assignment_sig is not None else prev.get("assignment_sig")
    if sig:
        rec["assignment_sig"] = str(sig)
    for k, v in (("settings", settings), ("summary", summary), ("result", result)):
        vv = v if v is not None else prev.get(k)
        if vv:
            rec[k] = dict(vv)
    from motor_ai_sim.duty_headline import set_convention
    set_convention(rec.get("result"), rec.get("summary") or (entry.get("summary") if drive == _primary_drive(entry) else None))
    if payload is not None:
        rel = _run_rel(cfg, str(entry.get("name") or ""), drive)
        _write_run_payload(die, rel, str(entry.get("name") or ""), drive, payload)
        rec["payload_file"] = rel
    elif prev.get("payload_file"):
        # Inherit the previous sidecar ONLY while it is the same run.  A save
        # that brings a new summary and no waveforms used to keep the old
        # file under the new `recorded_at`: on 2026-09-13 both duties of the
        # a large-format machine carried today's numbers over waveforms of 2026-09-11 (a STAR
        # run at 672 A) and 2026-09-12 — the report drew "line voltages —
        # peak 674 V" beside a 702 V table.  Same run = same operating point
        # and the same phase-voltage peak; anything else and the pointer is
        # dropped, so the report says "not stored" instead of lying.
        _keep = True
        # Against the SIDECAR's own summary, not the previous record's: the
        # record may already have inherited a foreign file once (that is how
        # the 2026-09-11 waveforms survived two re-saves with today's numbers).
        _side = None
        try:
            _pl = _read_run_payload(die, str(prev["payload_file"]))
            _side = (_pl or {}).get("summary") if isinstance(_pl, dict) else None
        except Exception:      # noqa: BLE001 — unreadable sidecar = not this run
            _side = None
        if summary is not None and not isinstance(_side, dict):
            _keep = False
        if summary is not None and isinstance(_side, dict):
            _ps, _ns = _side, summary
            for _k, _tol in (("rpm", 0.5), ("gamma_deg", 0.05),
                             ("V_phase_peak_V", None), ("I_phase_rms_A", None)):
                _a, _b = _ps.get(_k), _ns.get(_k)
                if _a is None or _b is None:
                    continue
                try:
                    _a, _b = float(_a), float(_b)
                except (TypeError, ValueError):
                    continue
                if _tol is None:
                    _keep &= abs(_a - _b) <= 1e-3 * max(abs(_a), abs(_b), 1.0)
                else:
                    _keep &= abs(_a - _b) <= _tol
        if _keep:
            rec["payload_file"] = prev["payload_file"]
        else:
            log.warning("family: %s run of '%s/%s/%s' re-saved WITHOUT waveforms "
                        "and the stored sidecar %s belongs to a different run — "
                        "pointer dropped; re-run the point to record them",
                        drive, die, cfg, entry.get("name"), prev.get("payload_file"))
    runs[drive] = rec
    entry["runs"] = runs
    return rec


def _first_num(*vals: Any) -> Any:
    """The first stated number of ``vals``; without one, the last value as it stands."""
    for v in vals:
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            return v
    return vals[-1] if vals else None


def _older_air(row: Dict[str, Any], coupled: Any, closed: bool) -> Dict[str, Any]:
    """``row``, the served half of a stored coupled answer, marked when that answer is of a closed motor from before the heat path
    through its inside air.  Only the mark: no number changes."""
    from motor_ai_sim import run_currency as _rc
    if not _rc.before_inside_air(coupled, closed):
        return row
    return {**row, "superseded": {"reason": "before_inside_air"},
            "note": "; ".join(x for x in (str(row.get("note") or "").rstrip(" .;"), _rc.INSIDE_AIR_NOTE) if x)}


def _run_rows(build_sig: Any, entry: dict, stored: Any = None, slots: int = 0, winding_card: Any = None,
              closed: bool = False) -> list[dict]:
    """What the TREE says about a duty's stored runs — never a payload.
    ``stored`` is the duty's ledger node: a coupled result newer than the run marks it (``run_currency``); ``slots`` the
    configuration's slot count, which says whether a run from before 2026-12-26 had its coils on other teeth."""
    from motor_ai_sim import run_currency as _rc
    prim = _primary_drive(entry)
    rows: list[dict] = []
    for drive in _RUN_DRIVES:
        r = (entry.get("runs") or {}).get(drive)
        if not isinstance(r, dict):
            continue
        st = r.get("settings") if isinstance(r.get("settings"), dict) else {}
        summ = r.get("summary") if isinstance(r.get("summary"), dict) else {}
        res = r.get("result") if isinstance(r.get("result"), dict) else {}
        cur = _rc.view(entry, drive, stored, slots, winding_card, closed)
        rows.append({
            "drive": drive,
            "primary": drive == prim,
            "recorded_at": r.get("recorded_at"),
            "build_sig": r.get("build_sig"),
            "assignment_sig": r.get("assignment_sig"),
            # Solved on a build the configuration has since moved off — the
            # chip goes amber, same rule as the duty row's own result.
            "stale": build_sig_moved(r.get("build_sig"), build_sig) or "superseded" in cur,
            **cur,
            "ripple_pct": res.get("ripple_pct", summ.get("T_ripple_pct")),
            "f_switch_hz": st.get("sim.fSwitch"),
            # What the solve DELIVERED (the ring raises a count that does not divide it; a preset may have replaced the panel's), else
            # what was asked.  The catalog row mutes a ripple solved below the Simulation preset by these two.
            "steps": _first_num(summ.get("n_steps_per_period"), st.get("sim.stepsPP")),
            "gap_layers": _first_num(summ.get("gap_layers_effective"), st.get("mesh.gapLayers")),
            "has_payload": bool(r.get("payload_file")),
            **({"verification": r["verification"]} if isinstance(r.get("verification"), dict) else {}),
        })
    return rows


def _ttl_num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _time_to_limit_row(coupled: Any) -> Optional[Dict[str, Any]]:
    """The catalog row's half of a stored ``time_to_limit`` block — or ``None``.

    HOW LONG MAY IT RUN (owner, 2026-09-17).  The coupled loop answers about the
    STEADY state; when that state is past a limit it also integrates the step
    response and says how long the machine has.  The Thermal tab prints it; the
    catalog row is where the reader is ALREADY looking when they ask "can I pull
    this point?", so the answer gets a chip there too.

    ``None`` on three things, and each of them is an answer rather than a gap:
    a duty with no coupled record (never solved), a record written before this
    feature existed, and — the important one — a point that is INSIDE every
    limit it has.  A machine that is not over anything has no time to a limit,
    and a chip quoting one would invite planning around a number that is not a
    constraint.

    FLATTENED ON PURPOSE.  The block carries ``limits_c`` / ``at_point_c`` as a
    dict PER PART; the row carries the limiting part's two scalars under
    deliberately different names, so a reader of either shape cannot mistake one
    for the other.  Everything else stays behind — the tree is fetched on every
    catalog render, and the per-part list, the two start states and the network
    fit are a payload (same rule as ``_run_rows``: descriptions only).
    """
    t = (coupled or {}).get("time_to_limit") if isinstance(coupled, dict) else None
    if not isinstance(t, dict) or t.get("within_limits", True):
        return None
    part = str(t.get("limiting_part") or "")
    starts = t.get("starts") if isinstance(t.get("starts"), dict) else {}

    def _start(name: str) -> Optional[float]:
        blk = starts.get(name)
        return _ttl_num((blk or {}).get("time_to_limit_s")) \
            if isinstance(blk, dict) else None

    row: Dict[str, Any] = {
        "part": part or None,
        "at_point_c": _ttl_num((t.get("at_point_c") or {}).get(part)),
        "limit_c": _ttl_num((t.get("limits_c") or {}).get(part)),
        "over_by_K": _ttl_num((t.get("over_by_K") or {}).get(part)),
        "cold_s": _start("cold"),
        "rated_s": _start("rated"),
        # The block's OWN sentence, which is what the tooltip prints: it already
        # names the part, the limit and both starts, and a second sentence
        # written here could disagree with the one the panel and the report show.
        "note": str(t.get("note") or "") or None,
    }
    # ── WHICH STATE THIS DUTY'S RECORD IS (owner 2026-09-18) ────────────────
    # A `limits` run reports the machine AT the crossing, so the chip's job
    # changes from "warning: past a limit" to "this is how long it runs" — and
    # the tooltip becomes the limited block's own line, which also names the
    # cooling the answer is conditional on.  Absent on every steady record,
    # which is what "nothing changed there" looks like in the tree.
    _lim = (coupled or {}).get("limited") if isinstance(coupled, dict) else None
    if str((coupled or {}).get("mode") or "") == "limited" and isinstance(
            _lim, dict) and _lim:
        row["mode"] = "limited"
        row["at_point_c"] = _ttl_num((_lim.get("at_limit_c") or {}).get(part))
        row["note"] = str(_lim.get("line") or row.get("note") or "") or None
        row["cooling_words"] = str(_lim.get("cooling_words") or "") or None
    return row


def _time_to_limit_kv(coupled: Any, closed: bool = False) -> Dict[str, Any]:
    """``{"time_to_limit": row}`` or ``{}`` — the duty literal splices this.

    An ABSENT key, never a null one: "this duty has no time-to-limit answer" and
    "this duty's answer is nothing" are the same thing to a reader and both mean
    "draw no chip", so the tree says it once, the way ``duty_cycle`` and the
    layer keys beside it are said.
    """
    row = _time_to_limit_row(coupled)
    return {"time_to_limit": _older_air(row, coupled, closed)} if row else {}


def _continuous_rating_row(coupled: Any) -> Optional[Dict[str, Any]]:
    """The catalog row's half of a stored ``continuous_rating`` block — or
    ``None``.

    THE THIRD ANSWER, BESIDE STEADY AND LIMITS (owner 2026-09-21): a
    ``solve_to: continuous`` run finds the largest current this machine may
    hold FOR EVER at THIS duty's own saved cooling — the S1 rating.  Same
    presence rule as :func:`_time_to_limit_row`, and the same data path: the
    block is read off the DUTY's stored record, never computed here, and
    ``None`` on every duty that never asked ``solve_to: continuous`` — which is
    every duty before this feature and every duty solved to ``steady`` or
    ``limits`` instead.

    FLATTENED, and named differently from the block, same reason as
    ``_time_to_limit_row``: the block carries ``temperatures_c`` / ``limits_c``
    as a dict PER PART; the row carries the limiting part's two scalars under
    different names so a reader of either shape cannot mistake one for the
    other.
    """
    blk = ((coupled or {}).get("continuous_rating")
           if isinstance(coupled, dict) else None)
    if not isinstance(blk, dict) or not blk:
        return None
    feasible = bool(blk.get("ok", True) and blk.get("feasible", True)
                    and blk.get("trustworthy", True)
                    and blk.get("verified") is not False)
    part = str(blk.get("limiting_part") or "") or None
    trial = (blk.get("verification_trial")
             if isinstance(blk.get("verification_trial"), dict) else {})
    power = blk.get("power") if isinstance(blk.get("power"), dict) else {}
    at_point = (_ttl_num(trial.get("actual_c"))
                if blk.get("verified") is False else
                (_ttl_num((blk.get("temperatures_c") or {}).get(part))
                 if part else None))
    limit = _ttl_num((blk.get("limits_c") or {}).get(part)) if part else None
    torque = (_ttl_num(power.get("T_em_Nm")) if feasible else None)
    cooling_label = str(blk.get("cooling_label") or "") or None
    row: Dict[str, Any] = {
        "i_cont_A": _ttl_num(blk.get("I_cont_A_rms")) if feasible else None,
        "part": part,
        "at_point_c": at_point,
        "limit_c": limit,
        "torque_Nm": torque,
        "cooling_label": cooling_label,
        "feasible": feasible,
        # CONFIRMED WITH A REAL EM PASS (owner 2026-09-21, second addendum) —
        # `True` only once a verification pass landed within 3 K of the card;
        # `False` when one was tried and missed; absent (never `False`) when
        # none was tried at all (no card limit to verify against), so a reader
        # cannot mistake "not tried" for "tried and failed".
        **({"verified": bool(blk["verified"])}
           if blk.get("verified") is not None else {}),
    }
    # A refused or untrustworthy search has a sentence to print, never a
    # number — same rule as `report.continuous_rating_words`.
    if not feasible:
        if blk.get("verified") is False:
            estimate = (_ttl_num(blk.get("I_estimated_A_rms"))
                        or _ttl_num(blk.get("I_cont_A_rms")))
            prefix = ("estimated %.1f A rms — " % estimate
                      if estimate is not None else "")
            trial_note = ("verification trial: %.1f °C of %.0f °C; "
                          % (at_point, limit)
                          if at_point is not None and limit is not None else "")
            note = str(blk.get("note") or
                       "the verification pass did not meet its temperature "
                       "limit")
            row["note"] = (prefix + trial_note + "NOT VERIFIED — " + note)
        else:
            row["note"] = str((blk.get("refusal") or {}).get("error")
                              or blk.get("headline")
                              or "no continuous rating under this cooling")
        return row
    head = "continuous current at the saved cooling"
    if cooling_label:
        head += " — %s" % cooling_label
    clauses = [head]
    if part and at_point is not None and limit is not None:
        clauses.append("limited by %s %.1f °C of %.0f °C"
                       % (part, at_point, limit))
    elif part:
        clauses.append("limited by %s" % part)
    if torque is not None:
        clauses.append("torque est. %.1f N·m" % abs(torque))
    row["note"] = "; ".join(clauses)
    return row


def _continuous_rating_kv(coupled: Any, closed: bool = False) -> Dict[str, Any]:
    """``{"continuous_rating": row}`` or ``{}`` — the duty literal splices this,
    beside ``_time_to_limit_kv``.  Same absent-not-null rule: "draw no chip" is
    said once by leaving the key out."""
    row = _continuous_rating_row(coupled)
    return {"continuous_rating": _older_air(row, coupled, closed)} if row else {}


def _duty_class_kv(name: str, cls: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"duty_class": …, "duty_label": …, "short_time": {...}}`` or ``{}``."""
    if not cls:
        return {}
    from motor_ai_sim import duty_class as _dcl
    out: Dict[str, Any] = {"duty_class": cls.get("duty_class"),
                           "duty_label": _dcl.label(name, cls)}
    if cls.get("duty_class") == _dcl.SHORT_TIME:
        out["short_time"] = {
            "time_to_limit_s": cls.get("time_to_limit_s"),
            "time_from_rated_s": cls.get("time_from_rated_s"),
            "part": cls.get("part"), "limit_c": cls.get("limit_c"),
            "words": _dcl.short_time_words(cls)}
    return out


def _duty_run_files(entry: dict) -> list[str]:
    return [str(r["payload_file"])
            for r in (entry.get("runs") or {}).values()
            if isinstance(r, dict) and r.get("payload_file")]


def _move_duty_runs(die: str, entry: dict, cfg: str, new_duty: str,
                    *, copy: bool) -> None:
    """Re-file a duty entry's sidecars under `new_duty` and repoint its
    `payload_file`s.  A missing source is not an error — the rename still
    happens and the loader reports the payload as gone, which beats refusing
    to rename a duty because one of its runs was deleted by hand."""
    import shutil
    for drive, r in list((entry.get("runs") or {}).items()):
        if not isinstance(r, dict) or not r.get("payload_file"):
            continue
        src_rel = str(r["payload_file"])
        dst_rel = _run_rel(cfg, new_duty, drive)
        if dst_rel == src_rel:
            continue
        src, dst = _run_path(die, src_rel), _run_path_w(die, dst_rel)
        r["payload_file"] = dst_rel
        if not src.is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        # A sidecar that still lives in published/ or shared/ is COPIED even on
        # a rename: this workspace may re-file its own view of somebody else's
        # duty, it may not move their file out from under them.
        if copy or not _under_workspace(src):
            shutil.copy2(src, dst)
        else:
            src.replace(dst)


def _refile_config_runs(die: str, cfg_doc: dict, old_cfg: str, new_cfg: str,
                        *, copy: bool) -> None:
    """A configuration was renamed or duplicated: its whole runs folder moves
    (or is copied) with it, and every duty's `payload_file` follows."""
    import shutil
    src, dst = _runs_dir(die, old_cfg), _runs_dir(die, new_cfg)
    if not src.is_dir():
        # Renaming a configuration of a die read out of published/ or shared/:
        # the sidecars are still over there, so the workspace takes a COPY under
        # the new name rather than leaving the renamed duties pointing at
        # nothing.  Never a move — the file is not this workspace's to take.
        _s = _src_runs_dir(die, old_cfg)
        if _s is not None:
            src, copy = _s, True
    if src.is_dir():
        dst.parent.mkdir(parents=True, exist_ok=True)
        if copy:
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            src.replace(dst)
    for d in (cfg_doc.get("duties") or []):
        for drive, r in list(((d.get("runs") or {}) if isinstance(d, dict) else {}).items()):
            if isinstance(r, dict) and r.get("payload_file"):
                r["payload_file"] = _run_rel(new_cfg, str(d.get("name") or ""), drive)


def _delete_duty_runs(die: str, entry: dict) -> int:
    n = 0
    for rel in _duty_run_files(entry):
        p = _run_path_w(die, rel)          # never another layer's file
        try:
            if p.is_file():
                p.unlink()
                n += 1
        except OSError:                 # noqa: PERF203 — a locked file is not fatal
            log.warning("family: could not delete stored run %s", p)
    return n


def _delete_config_runs(die: str, cfg: str) -> None:
    import shutil
    shutil.rmtree(_runs_dir(die, cfg), ignore_errors=True)


# ── models ───────────────────────────────────────────────────────────────────

class DutySpec(BaseModel):
    name: str
    mode: str = "motor"                  # "motor" | "generator"
    current_arms: Optional[float] = None  # None + from_current → read Simulation
    rpm: Optional[float] = None
    gamma_deg: Optional[float] = None
    torque_nm: Optional[float] = None    # target/rated torque — shown on the card
    power_kw: Optional[float] = None     # target/rated power — shown on the card
    note: Optional[str] = None           # None = keep the previous note on upsert
    # "test" marks a bench-test / validation point (owner 2026-10-28: the free-run reproductions
    # of a built test motor): kept in the configuration for motor_tests, but never a Configure
    # preset, a default duty or a public card row (``duty_kind``).  None = keep the previous
    # value on upsert; "operating" = an ordinary duty again (outranks the legacy ``noload_`` name rule),
    # "" drops the field.
    kind: Optional[str] = None
    from_current: bool = False           # fill the Nones from the live Simulation
    # The COMPLETE computed state of the run being saved (user 2026-08-25:
    # "all of this needs to be saved"): the mesh settings the numbers were solved
    # on, and the full summary block — so loading the duty restores the exact
    # card (all constants, live 3D/R/KV buttons) and the exact mesh, not
    # whatever happened to linger in the browser.
    mesh: Optional[dict] = None
    summary: Optional[dict] = None
    # THIS DUTY's materials — a PARTIAL assignment {part: material} laid over
    # the configuration's own `materials:` when the duty is loaded (user
    # 2026-09-01: "all materials, per duty").  A duty here is a full
    # thermal scenario ("peak 200C wire 120C NdFeB"), so the magnet temperature
    # record and the steel it was characterised with belong to it, not to the
    # machine.  A `null` value is the duty SAYING "the configuration's own" —
    # kept, not dropped, because it has to outrank an older stored pick.
    # Absent → the previous save's dict survives, same rule as `mesh`/`result`.
    materials: Optional[dict] = None
    # Duty-level external thermal sources, independent of excitation-specific
    # mesh/result snapshots. Missing on old duties leaves legacy heatPath alone.
    thermal_settings: Optional[dict] = None
    # THIS DUTY's DUTY CYCLE — what the machine actually does with the point:
    # S1 (continuous), S2 (one pull of t_on_s), S3 (ED % of cycle_s, resting at
    # `rest_duty` or unpowered), or an explicit `segments` list.  A robot joint
    # spends seconds at its peak and minutes at nothing, and a steady map of the
    # peak answers a question nobody asked, so the cycle is part of the duty's
    # DEFINITION and lives in the yaml with it.  Shape (all of it optional
    # beyond `kind`):
    #     duty_cycle: {kind, t_on_s, ed_pct, cycle_s, rest_duty, duty,
    #                  segments: [{duty, t_s}], t_start_c, n_cycles_max,
    #                  calibration_duty, saved_at}
    # Absent → the previous save's block survives; sent → it is written on EVERY
    # save, the same rule `materials` follows (it is not excitation-specific: a
    # PWM run of the same point is the same cycle).
    duty_cycle: Optional[dict] = None
    # WHICH EXCITATION the attached run used (`current` = sinusoidal current,
    # `pwm_voltage` = the inverter, …).  It decides whether this save owns the
    # duty's PRIMARY snapshot or only its own `runs[<drive>]` entry.  Absent →
    # read off the summary / the settings block, and `current` when neither
    # says — which is every duty saved before this field existed.
    drive: Optional[str] = None
    # The MATERIAL ASSIGNMENT the run was solved with
    # (lib/dutyMaterials.assignmentSignature), recorded so a stored run can be
    # flagged when the machine is re-assigned under it.
    assignment_sig: Optional[str] = None


def _validate_duty_cycle(block, duties, *, duty_name: Optional[str] = None) -> None:
    """Refuse a `duty_cycle:` block that cannot mean what it says — by name.

    The validator IS ``thermal_duty_cycle.normalise_spec``, the same function
    the thermal solve goes through, asked for its structure pass: one rule in
    one place, so a block the catalog accepts is a block the solver reads the
    same way.  It checks the shape (a known kind, a run time for S2,
    0 < ED ≤ 100 % and a cycle time for S3, a positive duration on every
    segment) and that every duty the cycle NAMES — the running one and the rest
    one — exists in this configuration.  It deliberately does NOT ask whether
    those duties have been solved: a cycle may be written before the points are
    run, and the solve refuses that later, by name.

    A `null` rest duty is not an unknown duty — it is the machine standing
    unpowered, which is a real segment of a real cycle.
    """
    if not isinstance(block, dict) or not block:
        return
    from motor_ai_sim.thermal_duty_cycle import DutyCycleError, normalise_spec
    try:
        normalise_spec(block, duties, default_duty=duty_name,
                       structure_only=True)
    except DutyCycleError as exc:
        raise HTTPException(422, detail="duty_cycle (%s): %s" % (exc.code, exc))
    except (TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(422, detail=(
            "duty_cycle is malformed (%s) — it is a block like "
            "{kind: S3, ed_pct: 25, cycle_s: 60, rest_duty: null}, or "
            "{kind: segments, segments: [{duty: peak, t_s: 2}, "
            "{duty: null, t_s: 8}]}." % exc))


#: The keys of a `duty_cycle:` block that hold a DUTY NAME.  `segments` is
#: handled separately — it is a list of {duty, t_s}.
_DUTY_CYCLE_NAME_KEYS = ("duty", "rest_duty", "calibration_duty")


def _repoint_duty_cycles(duties, old: str, new: str) -> int:
    """Follow a duty RENAME through every stored `duty_cycle:` block.

    Returns how many references moved.  Mutates the entries in place, the way
    `_move_duty_runs` moves the sidecars beside them.
    """
    if old == new:
        return 0
    n = 0
    for d in (duties or []):
        blk = d.get("duty_cycle") if isinstance(d, dict) else None
        if not isinstance(blk, dict):
            continue
        for k in _DUTY_CYCLE_NAME_KEYS:
            if blk.get(k) is not None and str(blk[k]) == old:
                blk[k] = new
                n += 1
        for seg in (blk.get("segments") or []):
            if (isinstance(seg, dict) and seg.get("duty") is not None
                    and str(seg["duty"]) == old):
                seg["duty"] = new
                n += 1
    return n


def config_doc(die: str, cfg: str) -> Optional[dict]:
    """One configuration's whole stored document — no HTTP, no access check.

    The reader ``duty_entry`` is built on, exported because a solve route that
    needs MORE than one duty (the duty-cycle model reads every duty a cycle
    names, plus the configuration's ``materials:`` and ``parts:`` blocks) would
    otherwise reimplement the yaml path, and two paths to one file is how one
    machine's numbers end up under another's name.  ``None`` for anything it
    cannot read: a solver must never fail because the catalog was mid-rename.
    """
    try:
        # Not an access gate for a die - but a PRIVATE configuration (owner
        # 2026-10-15) is invisible to a request whose caller holds no grant:
        # every solve / report / controller route that reaches a configuration
        # by name through this reader reads it as a missing file.  Outside a
        # request (a CLI, a background pass) there is no caller to refuse.
        from motor_ai_sim.motor_access import hidden_for_request
        if hidden_for_request(str(die), str(cfg)):
            return None
        return _load_yaml(_cfg_file(_check_name(die, "die"),
                                    _check_name(cfg, "configuration")),
                          "configuration")
    except Exception:                      # noqa: BLE001 — a reader, not a gate
        return None


def config_duties(die: str, cfg: str) -> list[dict]:
    """Every duty of one configuration, in the order the yaml holds them."""
    c = config_doc(die, cfg) or {}
    return [d for d in (c.get("duties") or []) if isinstance(d, dict)]


def duty_entry(die: str, cfg: str, duty: str) -> Optional[dict]:
    """One duty's stored entry, straight off the yaml — no HTTP, no access check.

    For the SOLVE routes, which need to know what the catalog says about the
    point they are about to run (``routes.coupled``'s pre-flight reads the duty
    cycle through here).  Returns ``None`` for anything it cannot read: a solver
    must never fail because the catalog was mid-rename.

    Its torque, power and efficiency are the ones the catalog shows
    (``duty_headline``): a loop that HOLDS the duty's torque aims at the torque
    its own passes are measured by, not at a 2-D number saved beside it (a
    generator was driven 3.4 % too hard, a motor saved with the 3-D view off
    4.9 %).
    """
    c = config_doc(die, cfg) or {}
    for d in (c.get("duties") or []):
        if isinstance(d, dict) and str(d.get("name") or "") == str(duty):
            from motor_ai_sim import duty_headline as _DH
            return _DH.view(d, _DH.config_end3d(_die_doc_for_sig(die), c))
    return None


class DieCreate(BaseModel):
    name: Optional[str] = None      # absent = "<family base> <your suffix> <n>" (die_names.py)


# Computed numbers a RUN produced at this duty's operating point — never
# invented, only recorded off a finished Simulation run.
_RESULT_KEYS = ("efficiency_pct", "ripple_pct", "v_ll_peak_v", "loss_w", "mass_kg",
                "p_core_w", "p_stranded_w", "p_solid_w",
                "v_phase_peak_v", "j_coil_a_mm2",
                # Bearings + windage, the watts `efficiency_pct` already carries
                # since 2026-09-11 (it is the SHAFT efficiency, like the card).
                # `loss_w` stays the electromagnetic total its three components
                # sum to, so the row can be read either way round.
                "loss_mech_w",
                # When the user saves with the 3D toggle ON, the recorded
                # torque/power/voltages carry the Stage-A end-effect
                # correction and this stamps WHICH k_flux was applied — a
                # catalog row must never hide that its numbers are corrected.
                "end3d_k",
                # KV exactly as DISPLAYED at save time (user 2026-08-25):
                # the value follows the card's KV button; kv_is_noload = 1
                # marks the no-load (bench) convention, 0 the loaded one.
                "kv_rpm_per_v", "kv_is_noload")


def _clean_result(raw: Any) -> dict:
    """The numbers of a posted result that are stored: the known keys, finite, three decimals.  One rule for both routes that
    take a result; a key the server does not know (a client's own ``shaft_conv`` too) is not stored."""
    res = {}
    for k in _RESULT_KEYS:
        v = (raw or {}).get(k)
        if v is None:
            continue
        try:
            res[k] = round(float(v), 3)
        except (TypeError, ValueError):
            raise HTTPException(422, detail=f"result field '{k}' is not a number: {v!r}")
        if not math.isfinite(res[k]):                  # stored, it would make every answer that carries this duty unreadable (JSON)
            raise HTTPException(422, detail=f"result field '{k}' is not a finite number: {v!r}")
    if not res:
        raise HTTPException(422, detail=(
            "empty result — expected at least one of: " + ", ".join(_RESULT_KEYS)))
    return res


class DutyResult(BaseModel):
    die: str
    config: str
    duty: str
    result: dict
    # The machine the numbers were solved on, as the run's own `_geoSig` stamp (the summary's): checked against the destination's die (``_check_result_destination``).
    geo_sig: Optional[str] = None
    # Same rule as DutySpec.drive: a `current` run (or the first run this duty
    # ever got) owns the headline numbers the catalog shows; every other
    # excitation is recorded under `runs[<drive>]` and leaves them alone.
    drive: Optional[str] = None
    assignment_sig: Optional[str] = None


class DutyRunSave(BaseModel):
    """A finished run's WAVEFORMS, filed under one excitation of one duty."""
    die: str
    config: str
    duty: str
    drive: str
    settings: Optional[dict] = None      # the panel block (= the duty's `mesh`)
    summary: Optional[dict] = None
    result: Optional[dict] = None
    assignment_sig: Optional[str] = None
    payload: Optional[dict] = None       # the transient, heavy arrays stripped
    # A run whose own ring checks fail grossly is refused (409) unless the caller asks for it explicitly.
    allow_unverified: bool = False


class ConfigCreate(BaseModel):
    die: str
    name: str
    role: str = "motor"                  # informative: "motor" | "generator"


class DutyCreate(BaseModel):
    die: str
    config: str
    duty: DutySpec
    #: the person asked for the MOVE path (owner 2026-11-30): a save whose live machine is another lamination than the named die is
    #: re-filed under the die the live machine IS.  Only the UI's own "Save" strips send it; an explicit target is never re-routed
    #: without it (the duty save refuses with 409 and names the differences).
    allow_move: bool = False


# ── tree ─────────────────────────────────────────────────────────────────────

#: The tree is built row by row from cached rows (``_TREE_CACHE`` below ``_build_config_row``); the whole-tree memo it replaces
#: was keyed by access and dropped by any changed file.  ``_tree_signature`` stays: it is the stat-only picture of every file
#: the tree reads, used by the freshness tests.


def _tree_signature(with_catalog: bool) -> tuple:
    """Every file `tree()` reads, with its mtime and size — what the memo is
    valid for.  ~30 stats, well under a millisecond.

    THE DUTY-RESULTS STORE IS ONE OF THEM (2026-09-17).  Since the duty row
    carries the coupled loop's "how long may it run" answer, the tree is no
    longer built from the YAML files alone: a coupled run writes
    ``.duty_results.json`` and touches no yaml, so a signature over the catalog
    only would keep serving a row saying the machine is fine hours after the
    loop said it is not.  One stat per store — one file unless layering is on —
    and `duty_results.store_signature` returns `()` on anything unreadable,
    which lands in the same "never serve from the memo" branch as an
    unreadable die.
    """
    sig = []
    try:
        _dies = []
        for _e in _iter_die_entries():
            dd = Path(str(_e["dir"]))
            _dies.append(str(_e["name"]))
            for f in sorted(dd.glob("*.yaml")):
                st = f.stat()
                sig.append((_e["name"], f.name, st.st_mtime_ns, st.st_size))
        from motor_ai_sim import duty_results as _dr
        _dsig = _dr.store_signature(_dies)
        if _dies and not _dsig:
            return ()                # unreadable store → never served from memo
        sig.extend(("\0duty_results", *row) for row in _dsig)
        if with_catalog:
            p = _ws_root_f() / "motor_catalog.json"
            if p.is_file():
                st = p.stat()
                sig.append(("motor_catalog.json", "", st.st_mtime_ns, st.st_size))
        # Die-level access (public / selected-clients) changes visibility for a
        # GRANTED account exactly like a grant does — same "never a stale memo"
        # requirement, so it is part of the signature too.
        from motor_ai_sim import motor_access as _ma
        p = _ma.die_access_file()
        if p.is_file():
            st = p.stat()
            sig.append(("\0die_access", "", st.st_mtime_ns, st.st_size))
    except OSError:
        return ()                    # unreadable right now → never served from memo
    return tuple(sig)


def _overlay_mass(die: str, cfg: dict) -> dict:
    """THE motor mass of a configuration is the FULL assembled mass (owner 2026-10-14): the app's active parts + the CAD
    bill of materials' shaft/carrier, holders, rings, bearings, screws, board, pins and enamel
    (``modules.motor_mass.full_mass``).  Stamped on a COPY of the configuration, after the tree memo: ``mass`` =
    ``{full_kg, active_kg, rotating_kg, partial, source}`` and every duty's ``result.mass_kg`` becomes the full mass, the
    saved run's own (active) mass moving to ``result.mass_active_kg``.  A motor with no built CAD BOM, or a die the
    catalog cannot weigh here, keeps the active mass it had and says ``partial`` - the two are never mixed."""
    name = str(cfg.get("name"))
    try:
        from motor_ai_sim.modules import motor_mass as _mm
        summ = _mm.mass_summary(die, name, dies_dir=_die_dir(die).parent)
    except Exception:                                      # noqa: BLE001 - a mass hiccup never breaks the catalog
        summ = None
    if summ is None:
        why = "the catalog cannot weigh this die here"
        mass = {"full_kg": None, "active_kg": None, "rotating_kg": None, "partial": True, "source": "stored",
                "partial_reason": why}
        duties = [{**d, "result": {**(d.get("result") or {}), "mass_partial": True, "mass_partial_reason": why}}
                  for d in (cfg.get("duties") or [])]
        return {**cfg, "mass": mass, "duties": duties}
    duties = []
    for d in cfg.get("duties") or []:
        r = dict(d.get("result") or {})
        if r.get("mass_kg") is not None:
            r["mass_active_kg"] = r["mass_kg"]
        if not summ["partial"]:
            r["mass_kg"] = round(summ["full_kg"], 4)
        elif r.get("mass_kg") is None:
            r["mass_kg"] = round(summ["active_kg"], 4)
        r["mass_partial"] = bool(summ["partial"])
        if summ["partial"]:
            r["mass_partial_reason"] = summ.get("partial_reason") or ""
        duties.append({**d, "result": r})
    return {**cfg, "mass": summ, "duties": duties}


def _stamp_cards(dies: list, with_mass: bool = True,
                 full_construction: bool = False) -> list:
    """Copy of the tree's dies with the FULL-passport-card flag on every
    configuration (``card_date``: the card's date or None) and the die-level
    summary (``cards`` / ``config_count``).  Stamped AFTER the tree cache, on
    copies, so the cache never holds a stale flag and adding or removing a
    passport-store file shows on the next request.

    ``with_mass=False`` skips the full-mass overlay: that one builds the machine's 2-D geometry
    for every configuration on EVERY call (the tree memo sits before it), which a caller that only
    needs the catalog rows (the support assistant) must not pay.

    ``full_construction`` (re-audit R1, 2026-10-20): the memo holds every
    configuration's bearings block whole, CAD ``thermal_path`` included; each
    answer gets it only when THIS caller passes the full-construction gate
    (``construction_privacy``), so no cache order can hand one caller's view to
    another."""
    from motor_ai_sim.construction_privacy import bearings_for as _bearings_for
    try:
        from motor_ai_sim import passport_store as _ps
        idx = _ps.card_index()
    except Exception:                                       # noqa: BLE001
        idx = {}
    out = []
    for d in dies:
        have = idx.get(str(d.get("name")), {})
        cfgs = [(_overlay_mass if with_mass else (lambda _n, cc: cc))(
                    str(d.get("name")), {**c, "card_date": have.get(str(c.get("name"))),
                                         **({"bearings": _bearings_for(c.get("bearings"),
                                                                       full_construction)}
                                            if "bearings" in c else {})})
                for c in (d.get("configs") or [])]
        out.append({**d, "configs": cfgs,
                    "cards": sum(1 for c in cfgs if c["card_date"]),
                    "config_count": len(cfgs)})
    return out


def _die_source_of(die_dir) -> str:
    """``"open"`` when the die folder sits in the public repository's data set
    (``data/open/dies``), ``"private"`` for everything else.  Never raises: a
    folder we cannot place is private (fail closed)."""
    try:
        from motor_ai_sim import data_sources as _ds
        return _ds.SOURCE_OPEN if _ds.source_of_dir(Path(str(die_dir))) == _ds.SOURCE_OPEN else _ds.SOURCE_PRIVATE
    except Exception:                                      # noqa: BLE001 - a marker never breaks the catalog
        return "private"


def _shown_line_peak(d: dict, k_now) -> Optional[dict]:
    """The served line peak of one duty (``voltage_3d``, 2026-12-15): ``{v, basis, k}``, the 3-D corrected value corrected once,
    ``basis`` "2d" when no factor is known; None when nothing is stored.  The duty's own ``result`` is never changed."""
    from motor_ai_sim import voltage_3d
    p = voltage_3d.peak(d, k_now)
    if p["v"] is None:
        return None
    return {"v": round(float(p["v"]), 3), "basis": p["basis"], "k": p["k"]}


def _build_config_row(die: dict, c: dict, name: str, _dr_cfg: dict) -> dict:
    """One configuration's catalog row, from the die document, the configuration document and the stored solver answers of
    THIS configuration.  Pure: no caller, no access - what ``tree`` caches per configuration (see ``_config_row``)."""
    ov = c.get("geometry_overrides") or {}
    w = c.get("winding") or {}
    _bsigs, _slots = _build_sigs(die, c), _slots_of(die, c)
    from motor_ai_sim import run_currency as _rc
    _closed = _rc.closed_motor(_dr_cfg, str(c.get("die") or ""), str(c.get("name") or ""))
    _bsig = _bsigs[0]
    from motor_ai_sim import duty_headline as _DH, voltage_3d as _V3
    # the configuration's current 3-D record, read once per row: its flux factor for the voltages, its torque factor for the rest
    _k3_now, _e3_now = _V3.config_k_flux(die, c), _DH.config_end3d(die, c)
    _role, _role_src = _config_role(c)
    _apps, _apps_err = config_applications(c)
    return {
        "name": name,
        # What the machine is for (owner 2026-10-13): the first entry is the
        # default.  `application_set` False = the yaml has no usable list (Admin
        # flags it); `applications_error` names a malformed value.
        "applications": _apps,
        "application": default_application(_apps),
        "application_set": bool(_apps),
        "applications_error": _apps_err,
        # Derived from the duties, not from the creation-time toggle —
        # see `_config_role`.  `role_stored` is kept beside it so a
        # stale yaml value is visible rather than silently replaced.
        "role": _role,
        "role_source": _role_src,
        "role_stored": str(c.get("role") or "motor"),
        "locked": bool(c.get("locked", False)),
        "stack_mm": ov.get("motor_length"),
        # Legacy data guard: an L-named configuration whose stored
        # stack contradicts the name (an L15 holding 13 mm).  New
        # writes can no longer mint these; existing ones get flagged
        # so the catalog shows the lie instead of repeating it.
        "name_stack_mismatch": bool(_lname_fix(name,
                                               ov.get("motor_length"))),
        "wire_height_mm": ov.get("wire_height"),
        "wire_width_mm": ov.get("wire_width"),
        "turns": ov.get("num_wires_per_slot"),
        "connection": w.get("connection"),
        # 6 = two in-phase 3-phase sets: the duty table quotes the
        # current PER SET (owner 2026-10-29); stored values stay both sets
        "phases": 6 if str(w.get("phases") or "3").strip() == "6" else 3,
        "star_delta": w.get("star_delta") or "star",
        "magnet": (c.get("materials") or {}).get("magnet"),
        "steel": (c.get("materials") or {}).get("stator_core"),
        # {} on an ordinary build; a frameless one names the parts the
        # customer supplies, so the catalog row can say so.
        "parts": c.get("parts") or {},
        "build_sig": _bsig,
        # Every stamp that names this same build (`_build_sigs`): a
        # stored result is "older build" only when its stamp is none
        # of these (web lib/simPoints.isStale, catalogCardStaleness).
        "build_sig_aliases": list(_bsigs),
        # The mode the Motors row shows and loads (owner 2026-10-13);
        # `default_duty_stored` is what the yaml says, kept visible
        # when it names a duty that no longer exists.
        "default_duty": config_rated_duty(
            c, _cls := config_classes(c, _dr_cfg)),
        "default_duty_stored": c.get("default_duty"),
        # The duty the yaml names, when the row shows a CONTINUOUS one
        # in its place because it is short-time (owner 2026-10-19).
        "default_duty_configured": config_default_duty(c),
        "battery": c.get("battery"),
        # The bearings, exactly the way the battery rides here: a
        # property of the MACHINE, so the catalog row, the Mechanical
        # tab and the datasheet all read one yaml.
        "bearings": c.get("bearings"),
        # The Controller tab's own settings (owner 2026-09-22): one
        # physical inverter box per configuration, same footing as the
        # battery above.  `None` when no controller has ever been
        # saved — the catalog chip (when built) and the Controller
        # tab both read that as "nothing saved yet", never an error.
        "controller": c.get("controller"),
        # The no-load cogging torque of the configuration (owner 2026-10-26): pk-pk, half-amplitude, share of
        # the continuous torque, `stale` when the build moved.  Absent when none is saved.
        **({"cogging": _cg} if (_cg := _cogging_view(die, c, _dr_cfg)) else {}),
        "duties": [
            {"name": d.get("name"), "mode": d.get("mode", "motor"),
             # "test" = a bench-test / validation point: the public Motors row, its mode list and the
             # public datasheet leave it out (``duty_kind``); absent on an ordinary duty
             **({"kind": TEST_DUTY_KIND} if is_test_duty(d) else {}),
             "saved_at": d.get("saved_at"),
             "current_arms": d.get("current_arms"), "rpm": d.get("rpm"),
             "gamma_deg": d.get("gamma_deg"),
             # per duty since 2026-09-13; older duties: the run's summary
             "star_delta": (d.get("star_delta")
                            or (d.get("summary") or {}).get("star_delta")),
             # torque, power and efficiency of the duty's own run, one definition for every reader (duty_headline);
             # `headline` names the basis and the 3-D factor, and the saved number where it was another one
             "torque_nm": d.get("torque_nm"), "power_kw": d.get("power_kw"),
             "note": d.get("note", ""), "result": _with_mech_loss(d),
             **({"headline": _hl} if (_hl := d.get("headline")) else {}),
             # the line peak a reader is shown: 3-D corrected exactly once (voltage_3d); absent when nothing is stored
             **({"v_ll_peak": _vp} if (_vp := _shown_line_peak(d, _k3_now)) else {}),
             # The lead / phase-board loss as its own term and the efficiency AT THE TERMINALS, derived at serve time from
             # the configuration's `terminals:` block (owner 2026-11-18); absent when none is stated.  The duty's own
             # `result` / `summary` above are never changed.
             **({"terminal_loss": _tl} if (_tl := _terminal_loss_view(d, c)) else {}),
             # What the machine DOES with this point (S1 / S2 / S3 /
             # segments) — a handful of numbers, so the catalog row can
             # say "S3 ED 25 % · 60 s" without a second request.  None
             # on every duty saved before the cycle existed, which reads
             # as the continuous duty they were always assumed to be.
             "duty_cycle": d.get("duty_cycle"),
             # Every excitation this duty has been run and SAVED at —
             # descriptions only, never a payload (the tree is fetched
             # on every catalog render).  Empty list = a duty that has
             # only ever been saved the way duties always were.
             "primary_drive": _primary_drive(d),
             "runs": _run_rows(_bsigs, d, _dr_cfg.get(str(d.get("name") or "")), _slots,
                               (d.get("materials") or {}).get("slot") or (c.get("materials") or {}).get("slot")
                               or (die.get("materials") or {}).get("slot"), _closed),
             # HOW LONG MAY IT RUN (2026-09-17).  Absent — never null —
             # on a duty with no coupled record, on a record older than
             # the feature, and on a point inside every limit it has.
             # `_time_to_limit_row` says why each of those is an answer.
             **_time_to_limit_kv(
                 (_dr_cfg.get(str(d.get("name") or "")) or {})
                 .get("coupled"), _closed),
             # THE CONTINUOUS (S1) RATING (2026-09-21) — the other chip
             # beside it, same presence rule and same data path:
             # `_continuous_rating_row` says why "no key" is an answer.
             **_continuous_rating_kv(
                 (_dr_cfg.get(str(d.get("name") or "")) or {})
                 .get("coupled"), _closed),
             # SHORT-TIME OR CONTINUOUS (owner 2026-10-19), with the
             # label every page prints.  Absent when nothing says.
             **_duty_class_kv(str(d.get("name") or ""),
                              _cls.get(str(d.get("name") or "")))}
            for d in (_DH.view(_d, _e3_now, number=_card_number) for _d in (c.get("duties") or []))
        ],
    }


#: What the tree keeps per DIE and per CONFIGURATION (owner 2026-11-12: ``GET /api/family/tree`` took 10-24 s and sent 3.4 MB).
#:
#: The whole-tree memo of before was dropped by ANY changed file - and the duty-results store (13 MB) is rewritten each time the
#: worker finishes a job - and then every die was parsed and built again, the store once per die.  Now a configuration's ROW is
#: kept against the files it is built from (its own yaml, the die's yaml, and the digest of THIS configuration's rows in the
#: duty-results store), so one changed file rebuilds one row and a finished job rebuilds the rows of the machine it solved.
#:
#: THE ROWS CARRY NO ACCESS.  What the caller may see (the die gate, the exhibit filter, the per-configuration gate) is applied
#: on every request, over rows that are the same for everybody - so one account can never be served rows built for another's
#: access.  The only caller-dependent input of a row is the stored solver answers when layers sit behind the caller's workspace
#: (``duty_results.index`` asks ``read_through_allowed``); then the caller's access is part of the key (``_row_caller_key``).
_TREE_CACHE_MAX = 2048
_TREE_CACHE = _WS.ws_map("family.tree_cache", _TREE_CACHE_MAX, lru_on_read=True)


def _file_stamp(p: Path) -> Optional[tuple]:
    try:
        st = p.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _end3d_stamps() -> tuple:
    """Which version of the 3-D records a row was built with: its torque, power, efficiency and voltage carry their factor."""
    from motor_ai_sim import end3d_store as _e3s
    try:
        return tuple(_file_stamp(p) for p in (_e3s.shared_path(), _e3s.workspace_path()))
    except Exception:                                        # noqa: BLE001 - no store: a normal state
        return ()


def _row_caller_key(_acc: dict) -> Any:
    """The part of the caller a BUILT row can depend on: nothing, unless layering is on (then the stored answers of a die the
    caller reads out of their own workspace are filtered by what they may see behind it)."""
    if not _ws_layering():
        return None
    return (str(_acc.get("mode")), tuple(sorted(str(x) for x in (_acc.get("dies") or ()))),
            tuple(sorted(str(x) for x in (_acc.get("configs") or ()))), _acc.get("email"), bool(_acc.get("is_admin")))


def _die_head(dd: Path, die_name: str) -> Optional[dict]:
    """The die-level fields of the tree row, kept against ``die.yaml``'s stamp: ``{"stamp", "geo", "fields", "thumb_svg",
    "thumb_tag"}``.  ``None`` only when the file cannot be stat-ed (the caller then loads it and lets it fail loudly)."""
    stamp = _file_stamp(dd / "die.yaml")
    key = ("die", str(dd), die_name, _WS.workspace().id, _WS.is_verified_admin_request(), _take_key())
    hit = _TREE_CACHE.get(key)
    if stamp is not None and hit is not None and hit["stamp"] == stamp:
        return hit
    die = _load_yaml(dd / "die.yaml", "die")
    geo = die.get("geometry") or {}
    svg = die.get("thumb_svg")
    head = {
        "stamp": stamp, "geo": geo, "svg": svg if isinstance(svg, str) and svg else None,
        "thumb_tag": hashlib.sha1(svg.encode("utf-8")).hexdigest()[:16] if isinstance(svg, str) and svg else "",
        "fields": {
            "locked": bool(die.get("locked", True)),
            # OPEN (the die sits in the public repository's data set) or PRIVATE (every other
            # place: private data set, shared catalog, a workspace copy) - the one quiet
            # marker the Motors list shows on every row (owner 2026-10-27).  Same rule as the
            # admin Motors-access table: ``open`` only for a die that lives in the open set.
            "source": _die_source_of(dd),
            "created": die.get("created"),
            "slots": geo.get("num_slots"), "poles": geo.get("num_poles"),
            "stator_diameter": geo.get("stator_diameter"),
        },
    }
    if stamp is not None:
        _TREE_CACHE[key] = head
    return head


def _config_row(dd: Path, die_name: str, cf: Path, caller_key: Any, dr_die) -> dict:
    """The catalog row of one configuration: from the cache when the files it is built from are unchanged, else built.

    ``dr_die`` is a zero-argument callable giving the die's stored solver answers (``duty_results.index``): it is only called
    on a rebuild, so a request that rebuilds nothing never touches the 13 MB store."""
    from motor_ai_sim import duty_results as _dr
    sig = (_file_stamp(dd / "die.yaml"), _file_stamp(cf), _dr.config_digest(die_name, cf.stem), _end3d_stamps())
    key = ("cfg", str(dd), die_name, cf.stem, _WS.workspace().id, _WS.is_verified_admin_request(), caller_key, _take_key())
    hit = _TREE_CACHE.get(key)
    cacheable = sig[0] is not None and sig[1] is not None and sig[2] is not None
    if cacheable and hit is not None and hit[0] == sig:
        return hit[1]
    die = _load_yaml(dd / "die.yaml", "die")
    c = _load_yaml(cf, "configuration")
    row = _build_config_row(die, c, cf.stem, dr_die().get(cf.stem) or {})
    from motor_ai_sim import motor_designation as _md
    row.update(_md.catalog_fields(die_name, die, c))   # the designation + the parameters beside it (by-die view); {} on failure
    if cacheable:
        _TREE_CACHE[key] = (sig, row)
    return row


_PASSPORTED_MEMO: dict = {}


def _passported_geos(path: Path) -> list:
    """``exhibit.load_passported_geos`` parsed once per version of ``motor_catalog.json`` (the anonymous tree parsed it per
    request).  RAISES like the original when the file is missing or unreadable."""
    st = _file_stamp(path)
    hit = _PASSPORTED_MEMO.get(str(path))
    if st is not None and hit is not None and hit[0] == st:
        return hit[1]
    from motor_ai_sim import exhibit as _exh
    geos = _exh.load_passported_geos(path)
    if st is not None:
        _PASSPORTED_MEMO[str(path)] = (st, geos)
        if len(_PASSPORTED_MEMO) > 16:
            _PASSPORTED_MEMO.pop(next(iter(_PASSPORTED_MEMO)))
    return geos


def _tree_dies(_acc: dict, *, heads_only: bool = False) -> tuple:
    """The dies of the tree for an already resolved access answer.

    ``heads_only`` builds no configuration rows: ``[{"name", "svg", "thumb_tag"}]`` of the dies the caller sees, in tree order
    (the pictures route - the pictures are not part of the tree itself).  Returns ``(dies, had_entries)``."""
    out: list = []
    _entries = _iter_die_entries()
    if not _entries:
        return out, False
    # ── Public exhibit: WORKING configurations only (user 2026-08-25) ────────
    # A motor an ANONYMOUS visitor cannot open in Configure (no FEM passport
    # yet) is a half-baked exhibit — hide it.  A die is exhibit-visible when a
    # characterised catalog card describes the same machine (slots, poles, OD,
    # magnet height).  Signed-in accounts are judged by their grants instead.
    _client_filter = _acc["mode"] == MODE_ANONYMOUS
    _passported: list = []
    if _client_filter:
        try:
            _passported = _passported_geos(_ws_root_f() / "motor_catalog.json")
        except Exception:
            _passported = []      # no catalog → hide nothing rather than all
            _client_filter = False

    def _die_is_client_ready(g: dict) -> bool:
        from motor_ai_sim import exhibit as _exh
        return _exh.die_is_client_ready(g, _passported)

    _caller_key = _row_caller_key(_acc)
    from motor_ai_sim import duty_results as _dr
    from motor_ai_sim import die_archive as _da
    _archived = _da.archived_keys()           # an archived workspace / published die leaves the listing, nothing else
    for _e in _entries:
        if _archived and _da.is_archived(_e, _archived):
            continue
        dd = Path(str(_e["dir"]))
        _die_name, _layer = str(_e["name"]), str(_e["layer"])
        # A signed-in non-admin sees its granted dies and nothing else — with
        # ALL their configurations and duties, exactly as an admin would.
        # Grants gate the SHARED catalog only: a die in this workspace is the
        # caller's own, and a PUBLISHED one is open to every registered account.
        # A die the OWNER marked "public" or "selected clients" (motor_access
        # die-level access, distinct from a per-user grant) is visible the same
        # way — may_see_die is the single gate every other route already uses.
        if (_acc["mode"] == MODE_GRANTED and _die_name not in _acc["dies"]
                and (not _ws_layering() or _layer == _WS.LAYER_SHARED)
                and not may_see_die(_acc, _die_name)):
            continue
        # The community layer is for people who signed in.  The anonymous
        # exhibit stays exactly the passport-filtered shared set it always was.
        if _layer == _WS.LAYER_PUBLISHED and _acc["mode"] == MODE_ANONYMOUS:
            continue
        # The configuration files this caller may see (the same gate as the rows below).  A die with NONE is an empty
        # header (coordinator / owner 2026-11-19: the dies emptied by a move showed as headers with nothing under
        # them): it is not listed - unless it is the caller's own workspace die, which they may be filling right now.
        _visible = [cf for cf in sorted(dd.glob("*.yaml")) if cf.name != "die.yaml"
                    and may_see_config_file(_acc, _die_name, cf.stem, cf, layer=_layer)]
        if not _visible and not (_ws_layering() and _layer == _WS.LAYER_WORKSPACE):
            continue
        head = _die_head(dd, _die_name)
        if _client_filter and not _die_is_client_ready(head["geo"]):
            continue
        if heads_only:
            out.append({"name": _die_name, "svg": head["svg"], "thumb_tag": head["thumb_tag"]})
            continue
        # Every stored solver answer this die has, read ONCE and only when a row has to be built - never
        # `duty_results.get()` per configuration, which re-reads the whole JSON of every layer each time.
        _dr_box: list = []

        def _dr_die(_d=_die_name, _box=_dr_box):
            if not _box:
                _box.append(_dr.index(_d, shared=True))      # read-only: rows only look at it
            return _box[0]

        cfgs = []
        # A configuration the caller may not see (motor_access.config_visible:
        # a PRIVATE one without its grant, or an "inherit" one of a die that is
        # visible only through ANOTHER configuration) is not a row at all: not
        # listed, not counted (config_count / cards below are computed from
        # what is left).  The caller's own workspace copy is theirs (layering
        # on), whatever the file says.
        for cf in _visible:
            cfgs.append(_config_row(dd, _die_name, cf, _caller_key, _dr_die))
        out.append({
            "name": _die_name,
            # Which layer answered, and whose work it is — the web tab that
            # draws a "Community" section is a later stage, but the tree must
            # already say so or the frontend has to guess from the name.  Only
            # with multi-user ON: a single-user tree is byte-identical to
            # Stage 1's, keys included.
            **({"layer": _layer, "owner": _e["owner"] or None,
                "read_only": _layer != _WS.LAYER_WORKSPACE}
               if _ws_layering() else {}),
            **head["fields"],
            # The cross-section drawing is NOT in the tree (owner 2026-11-12: it was 2 of its 3.4 MB): `GET /api/family/thumbs`
            # carries it, the page draws the picture when that answers.  `has_thumb` says whether there is one.
            "has_thumb": head["svg"] is not None,
            "configs": cfgs,
        })
    return out, True


@router.get("/tree")
def tree(response: Response, authorization: str = Header(default=None)):
    from motor_ai_sim.construction_privacy import may_see_full_construction
    return tree_for_access(response, catalog_access(authorization),
                           full_construction=may_see_full_construction(authorization))


@router.get("/config_successor")
def config_successor(die: str, config: str, authorization: str = Header(default=None)):
    """Where a configuration went after a finished rename / move (``{"to": {"die", "config"}}``, ``{"to": null}`` when nothing names it).

    A browser that remembers a configuration (the last motor, the applied context, the operating context) asks this when the tree no longer
    lists it, so it follows the rename instead of showing a motor that is gone.  Names only; the caller's own tree decides what it may open."""
    access = catalog_access(authorization)
    _segment_or_422(die, "die")
    _segment_or_422(config, "configuration")
    from motor_ai_sim import config_move as _cm
    from motor_ai_sim import motor_access as _ma
    from motor_ai_sim.workspace import root as _ws_root, shared_root as _shared_root
    # a move writes its manifest at <die folder>/../.. : the SHARED root for a shared die (not the process dies dir's parent, which on the server is the identity
    # folder), the caller's workspace root for a workspace die
    roots = [Path(str(_shared_root())), Path(str(_ws_root())), _dies_dir().parent]
    to = _cm.successor(roots, die, config)
    # a successor the caller may not see is not named (config-visibility sweep): the same answer as "nothing names it"
    if isinstance(to, dict) and not _ma.may_see_config(access, str(to.get("die") or ""), str(to.get("config") or "") or None):
        to = None
    return {"to": to}


@router.get("/thumbs")
def tree_thumbs(authorization: str = Header(default=None), if_none_match: str = Header(default=None)):
    """The cross-section drawings of the dies the tree lists for THIS caller: ``{"thumbs": {die: svg}}``.

    They left ``GET /api/family/tree`` (owner 2026-11-12: two thirds of its 3.4 MB) so the catalog can draw its rows first.
    The dies are chosen by the very code the tree uses (``_tree_dies``), so this never names a die the tree does not.
    Revalidated with an ETag, so a page that already has them pays one 304."""
    from fastapi.responses import JSONResponse
    heads, _had = _tree_dies(catalog_access(authorization), heads_only=True)
    etag = '"' + hashlib.sha1("|".join(f"{h['name']}:{h['thumb_tag']}" for h in heads).encode("utf-8")).hexdigest()[:20] + '"'
    headers = {"Cache-Control": "private, no-cache", "Vary": "Authorization", "ETag": etag}
    if if_none_match and etag in {x.strip()[2:] if x.strip().startswith("W/") else x.strip()
                                  for x in if_none_match.split(",")}:
        return Response(status_code=304, headers=headers)
    return JSONResponse({"thumbs": {h["name"]: h["svg"] for h in heads if h["svg"]}}, headers=headers)


def tree_for_access(response: Response, _acc: dict, *, with_mass: bool = True,
                    full_construction: bool = False):
    """The catalog tree for an ALREADY RESOLVED ``motor_access`` answer.

    ``tree`` is this with the caller's own access; the support assistant calls it
    directly to list "the motors a fresh sign-up may open" for a visitor, which no
    header can express.  Same rules, same memo.  ``with_mass=False`` leaves the per-configuration
    ``mass`` block and the full-mass overlay of the duties out (see :func:`_stamp_cards`).
    ``full_construction`` — the caller passes the NDA + verification gate, so the
    bearings keep their CAD ``thermal_path``; the default (every in-process
    caller: the support assistant) withholds it (re-audit R1).
    """
    # Who may CHANGE the catalog: the vendor alone on a single-layer install,
    # and — since Stage 5 — any registered account once layering is on, because
    # then its saves land in its own workspace (`require_catalog_write`).
    # can_write tells the frontend whether to draw the editing controls; the
    # mutating endpoints enforce the same rule server-side regardless.
    #
    # WHICH motors are listed is per-account (motor_access): admins and
    # `all`-granted accounts see everything, a signed-in account sees its
    # granted dies, an anonymous visitor sees the passported public exhibit.
    # The answer depends on the Authorization header and changes the moment a
    # grant does — it must never be cached (a stale tree is a user reporting
    # "I still don't see my motors" after the vendor granted them).
    _can_write = _can_write_catalog(_acc)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Authorization"
    dies, _had = _tree_dies(_acc)
    if not _had:
        return {"dies": [], "can_write": _can_write}
    from motor_ai_sim import motor_designation as _md
    # the product revision per request (never cached in a row); an incomplete designation only for admins (#720 rule)
    res = {"dies": _md.catalog_view(_stamp_cards(dies, with_mass, full_construction), staff=bool(_acc.get("is_admin"))),
           "can_write": _can_write}
    if not dies and _acc["mode"] == MODE_GRANTED:
        # An empty page tells a new account nothing.  ONE line, no wall of
        # text — the catalog renders it where "no dies yet" would go.
        res["note"] = "no motors granted yet — ask the vendor"
        res["note_code"] = "no_motors_granted"          # the page shows its own "start a project" line (owner 2026-11-06)
    return res


# ── die ──────────────────────────────────────────────────────────────────────

@router.post("/die")
@one_save_at_a_time
def create_die(req: DieCreate, _w: dict = Depends(require_catalog_write)):
    name = _caller_die_name(_check_name(req.name or _default_die_name(_active_die_name(), _w.get("authorization")),
                                        "die"), _w.get("authorization"))
    if _die_file(name).exists():
        raise HTTPException(409, detail=f"die '{name}' already exists — delete it "
                                        "first or pick another name")
    live = _live_cfg()
    geo = _plain(live.get("geometry"))
    if not geo:
        raise HTTPException(500, detail="live config has no geometry block")
    sim = _sim_of(live)
    # The card's picture is the REAL stamped cross-section — same generator the
    # motor catalog uses; None (unbuildable) just means the card falls back to
    # a schematic, never a failed die creation.
    try:
        from motor_ai_sim.routes.presets import _gen_thumb_svg
        thumb = _gen_thumb_svg(dict(geo))
    except Exception:
        thumb = None
    _save_yaml(_die_file(name), {
        "name": name,
        "locked": True,
        "created": datetime.now().isoformat(timespec="seconds"),
        "created_by": _who_ident(_w),           # the take rule's 'new motor' exception names its creator
        # d-axis is a property of the stamped topology — snapshot the pin.
        "daxis_deg": sim.get("daxis_deg"),
        "thumb_svg": thumb,
        "geometry": dict(geo),
    })
    log.info("family: die '%s' created from the live geometry (%d keys)",
             name, len(geo))
    return {"ok": True, "die": name}


class DieRename(BaseModel):
    name: str


@router.patch("/die/{die}")
@one_save_at_a_time
def rename_die(die: str, req: DieRename, dry_run: bool = False,
               _w: dict = Depends(require_catalog_write)):
    """Rename a die - and everything that is keyed by its name.

    One transaction (``motor_ai_sim.die_rename``): the folder moves, die.yaml and
    every configuration's back-reference follow, and so do the stored duty results
    and their history, the stored field files, the active context, the remembered
    panel fields, the catalog cards; for a shared-catalog die also the account
    grants, the per-die access list, the development projects that link the motor
    (and their motor index and snapshots), the production records, the CAD models.
    When one step fails the ones already done are undone.

    ``?dry_run=1`` changes nothing and lists every place the rename would touch
    (``changes``); ``manual`` lists deploy-managed files that still name the old
    die and that the application cannot rewrite.
    """
    die = _check_name(die, "die")
    new = _check_name(req.name, "die")
    _require_die_write(die, _w)
    _refuse_while_taken(die, 'Renaming a die')
    # A RETIRED shared die is hidden from every read, so only a verified admin finds it, in the shared folder.
    retired = None
    if _ws_layering() and _WS.is_verified_admin_request() and _WS.is_tombstoned(die):
        cand = _shared_die_dir(die)
        if (cand / "die.yaml").is_file():
            retired = cand
    src = retired or _die_dir(die)
    if not (src / "die.yaml").is_file():
        raise HTTPException(404, detail=f"die '{die}' not found")
    new = _caller_die_name(new, _w.get("authorization"))
    if new == die:
        return {"ok": True, "die": die, "dry_run": dry_run, "changes": [], "manual": []}
    # A die that exists only in the caller's own workspace is theirs to rename, an admin included: the admin check below
    # aims at the shared catalog and refuses it ("still a workspace-only motor") although nothing shared is touched.
    own_only = (_ws_layering() and retired is None and _classify_die_dir(src)[0] == _WS.LAYER_WORKSPACE
                and not (_shared_die_dir(die) / "die.yaml").is_file())
    if not own_only:
        _require_writable_die(die)
    # The rename stays in the layer that holds the die: a workspace die moves
    # inside the workspace, an admin's ``?layer=shared`` rename inside shared.
    dst = src.parent / new
    if dst.exists() or (_ws_layering() and (_ws_resolve_die_dir(new) is not None
                                            or (_shared_die_dir(new) / "die.yaml").is_file())):   # a retired die keeps its name
        raise HTTPException(409, detail=f"die '{new}' already exists")
    # The shared catalog's NAME changes only when the shared die is renamed; a
    # private copy in a workspace does not retarget what everybody else's grants,
    # projects and production records mean by that name.
    glob_scope = True
    if _ws_layering():
        glob_scope = _classify_die_dir(src)[0] == _WS.LAYER_SHARED
    import sys as _sys
    from motor_ai_sim import die_rename as _dr
    from motor_ai_sim.admin_audit import actor_of
    try:
        out = _dr.run(_sys.modules[__name__], die, new, src_dir=src, dst_dir=dst,
                      dry_run=bool(dry_run), glob_scope=glob_scope,
                      actor=actor_of(_w.get("user")), refuse_links=bool(own_only))
    except _dr.RenameBlocked as exc:
        raise HTTPException(409, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:                                # noqa: BLE001
        log.exception("family: die '%s' -> '%s' rename failed; rolled back", die, new)
        bad = getattr(exc, "rollback_failures", None)
        if bad:
            raise HTTPException(500, detail=(
                f"renaming die '{die}' failed ({type(exc).__name__}: {exc}) and the rollback "
                f"was INCOMPLETE ({'; '.join(bad)}) - check the stores listed by "
                f"PATCH /api/family/die/{die}?dry_run=1 before retrying"))
        raise HTTPException(500, detail=(
            f"renaming die '{die}' failed and was rolled back ({type(exc).__name__}: {exc}); "
            "nothing was changed"))
    return out


@router.delete("/die/{die}")
@one_save_at_a_time
def delete_die(die: str, force: bool = False, _w: dict = Depends(require_catalog_write)):
    """Delete a die.  Three shapes, one route — the layer decides which:

    * **workspace** — the ordinary case, unchanged: unlink the yaml, drop the
      ``runs/`` sidecars, remove the folder.
    * **shared** (admin only) — ``/srv/motres/shared`` is mounted READ-ONLY in
      the API container (``deploy/docker-compose.yml``), so the files cannot
      be unlinked at all; a TOMBSTONE hides the die for everyone instead
      (:func:`motor_ai_sim.workspace.add_tombstone`), reversible with
      ``remove_tombstone`` since nothing on disk is touched.
    * **published** (admin only) — writable, but it is someone else's publish,
      so it is moved to ``<published_root>/.trash/<owner>/<die>-<stamp>/``
      rather than unlinked, for the same reversibility.

    A non-admin reaching for a shared or published die gets 403 with a plain
    reason (:func:`_require_deletable_die`); a workspace die is exactly as
    permissive as before.
    """
    die = _check_name(die, "die")
    _require_die_write(die, _w)
    _refuse_while_taken(die, 'Deleting a die')
    from motor_ai_sim import motor_revisions as _mr
    _mr.refuse_delete_die(die)             # a product revision (Rev A, B ...) is never deleted, force or not
    # A verified admin READS shared first (2026-10-06), but deleting must not
    # follow that order: when the admin still holds a workspace copy, the
    # DELETE removes exactly that copy and the shared die stays for everyone
    # (owner 2026-10-10).  Retiring the shared die is POST /die/{die}/retire.
    own = _dies_dir() / str(die)
    if (_ws_layering() and _WS.is_verified_admin_request()
            and (own / "die.yaml").is_file()):
        dd, lay = own, _WS.LAYER_WORKSPACE
    else:
        dd = _die_dir(die)
        if not (dd / "die.yaml").is_file():
            raise HTTPException(404, detail=f"die '{die}' not found")
        lay = _require_deletable_die(die, _w)
    cfgs = [p.stem for p in dd.glob("*.yaml") if p.name != "die.yaml"]
    if cfgs and not force:
        raise HTTPException(409, detail=(
            f"die '{die}' still has {len(cfgs)} configuration(s): "
            f"{', '.join(cfgs)} — delete them first (or pass force=true)"))

    admin_email = str((_w.get("user") or {}).get("email") or "")
    note = None
    if lay == _WS.LAYER_WORKSPACE:
        for p in dd.glob("*.yaml"):
            p.unlink()
        # …and the stored-run sidecars of every duty that went with them.
        import shutil as _sh
        _sh.rmtree(dd / "runs", ignore_errors=True)
        try:
            dd.rmdir()
        except OSError:
            pass                         # non-yaml leftovers — keep the folder
        # A published/shared die of the SAME name may still sit right behind
        # this one — resolution always prefers the workspace copy, so only
        # THAT copy just went away and the admin must be told as much.
        if _ws_layering():
            behind = _WS.source_die_dir(die)
            if behind is not None:
                note = (f"only the workspace copy of '{die}' was deleted — a "
                        f"{_classify_die_dir(behind)[0]} catalog die of the "
                        "same name still exists")
        log.warning("family: die '%s' deleted (%d configuration(s) with it)",
                    die, len(cfgs))
    elif lay == _WS.LAYER_SHARED:                       # pragma: no cover
        # _require_deletable_die refuses a shared die (die.retire_required).
        raise HTTPException(409, detail="use 'Retire for all users'")
    else:  # LAYER_PUBLISHED
        import shutil as _sh
        import time as _time
        stamp = _time.strftime("%Y%m%dT%H%M%SZ", _time.gmtime())
        trash = _WS.published_root() / ".trash" / dd.parent.name / f"{dd.name}-{stamp}"
        trash.parent.mkdir(parents=True, exist_ok=True)
        _sh.move(str(dd), str(trash))
        log.warning("family: published die '%s' moved to trash by admin %s "
                    "(%d configuration(s) with it) -> %s",
                    die, admin_email or "?", len(cfgs), trash)

    _release_project_grants(die, cfgs, "die_deleted", _w)
    out = {"ok": True, "deleted_configs": cfgs, "layer": lay}
    if note:
        out["note"] = note
    return out


# ── retire a SHARED die for every user (owner 2026-10-10) ────────────────────
# Separate from DELETE on purpose: it changes what every account sees.  The
# web asks for confirmation naming the die and how many accounts can see it;
# the request repeats the die name.  Reversible (a tombstone: nothing on disk
# is touched) and written to the admin audit log both ways.

class DieRetire(BaseModel):
    confirm: str = ""


def _require_verified_admin(_w: dict) -> str:
    if not _WS.is_verified_admin_request():
        raise HTTPException(403, detail=(
            "only a verified signed-in admin may retire or restore a shared die"))
    return str((_w.get("user") or {}).get("email") or "").strip().lower()


def _shared_die_dir(die: str) -> Path:
    return Path(str(_WS.shared_root())) / "dies" / str(die)


def die_audience_count(die: str) -> int:
    """How many enabled accounts can see this die right now: admins, accounts
    with an ``all`` grant, the die in their effective grant list, or the die's
    own public / selected-clients visibility."""
    from motor_ai_sim import users as _U
    from motor_ai_sim import motor_access as _MA
    everyone = _MA.grant_all_registered()
    n = 0
    for row in _U.list_users():
        email = str(row.get("email") or "").strip().lower()
        if not email or row.get("disabled"):
            continue
        if (everyone or _auth.allowlist_elevates(email, row)
                or str(row.get("role") or "") == "admin"):
            n += 1
            continue
        g = _U.get_motor_grants(email)
        access = {"mode": (_MA.MODE_ALL if g.get("all") else _MA.MODE_GRANTED),
                  "dies": frozenset(g.get("dies") or []), "email": email,
                  "is_admin": False}
        if _MA.may_see_die(access, str(die)):
            n += 1
    return n


@router.get("/die/{die}/audience")
def die_audience(die: str, _w: dict = Depends(require_catalog_write)):
    """What the Retire dialog names: the die, whether it is shared or
    retired, and how many accounts can see it."""
    die = _check_name(die, "die")
    _require_verified_admin(_w)
    shared = (_shared_die_dir(die) / "die.yaml").is_file()
    return {"die": die, "shared": shared,
            "retired": _WS.is_tombstoned(die),
            "users": die_audience_count(die) if shared else 0}


@router.post("/die/{die}/retire")
def retire_die(die: str, req: DieRetire,
               _w: dict = Depends(require_catalog_write)):
    """Hide a shared die for every user.  Reversible with ``/restore``."""
    from motor_ai_sim import admin_audit as _AA
    die = _check_name(die, "die")
    admin_email = _require_verified_admin(_w)
    _refuse_while_taken(die, 'Retiring a die')
    if not (_shared_die_dir(die) / "die.yaml").is_file():
        raise HTTPException(404, detail=f"'{die}' is not a shared catalog die")
    from motor_ai_sim import motor_revisions as _mr
    _mr.refuse_delete_die(die)             # retiring hides the die for everybody: not while it holds a product revision
    if str(req.confirm or "").strip() != die:
        raise HTTPException(422, detail=(
            f"repeat the die name '{die}' to confirm retiring it for all users"))
    users = die_audience_count(die)
    cfgs = sorted(p.stem for p in _shared_die_dir(die).glob("*.yaml")
                  if p.name != "die.yaml")
    _WS.add_tombstone(die, admin_email)
    _AA.record(admin_email or "local-dev", "die.retire", die,
               details={"users": users, "configurations": cfgs})
    _release_project_grants(die, cfgs, "die_retired", _w)
    log.warning("family: shared die '%s' retired for all users by admin %s "
                "(%d account(s) could see it)", die, admin_email or "?", users)
    return {"ok": True, "die": die, "layer": _WS.LAYER_SHARED,
            "retired": True, "users": users}


@router.post("/die/{die}/restore")
def restore_die(die: str, _w: dict = Depends(require_catalog_write)):
    """Undo :func:`retire_die` — the die reappears for everyone."""
    from motor_ai_sim import admin_audit as _AA
    die = _check_name(die, "die")
    admin_email = _require_verified_admin(_w)
    if not _WS.remove_tombstone(die):
        raise HTTPException(404, detail=f"'{die}' is not retired")
    _AA.record(admin_email or "local-dev", "die.restore", die)
    try:
        from motor_ai_sim.development import grant_cleanup
        cfgs = [p.stem for p in _shared_die_dir(die).glob("*.yaml") if p.name != "die.yaml"]
        grant_cleanup.regrant_for_restored_die(die, cfgs)
    except Exception:                                       # noqa: BLE001
        log.warning("family: project grants of restored die '%s' not re-issued", die, exc_info=True)
    log.warning("family: shared die '%s' restored by admin %s", die,
                admin_email or "?")
    return {"ok": True, "die": die, "retired": False}


@router.get("/retired")
def retired_dies(_w: dict = Depends(require_catalog_write)):
    """The shared dies an admin has retired, for the Restore list."""
    _require_verified_admin(_w)
    data = _WS._load_tombstones()
    return {"dies": [{"die": k, "by": (v or {}).get("by", ""),
                      "at": (v or {}).get("at", "")}
                     for k, v in sorted(data.items())]}


# ── configuration ────────────────────────────────────────────────────────────

def _autolink_new_config(die: str, cfg: str, w: Optional[dict] = None, copied_from: Optional[str] = None,
                         source_config: Optional[str] = None, transition: bool = False) -> None:
    """A new variant of a project's motor joins the project at once (owner 2026-10-27, ``development.autolink``).  Never
    raises: the configuration is already saved, the link is an addition.

    ``source_config`` (with ``copied_from`` when it lives in another die) is the configuration the new one was made
    from: the copy joins THAT motor's project (2026-11-02), not the first project that holds the die."""
    try:
        from motor_ai_sim.development import autolink
        actor = ""
        if isinstance(w, dict) and isinstance(w.get("user"), dict):
            actor = str(w["user"].get("email") or "").strip().lower()
        kw = {"source_config": source_config} if source_config else {}
        if transition:
            kw["transition"] = True
        joined = autolink.autolink_new_config(die, cfg, copied_from=copied_from, actor=actor, **kw)
        if joined:
            log.info("family: new configuration '%s/%s' linked to project(s) %s", die, cfg, ", ".join(joined))
    except Exception:                                       # noqa: BLE001
        log.warning("family: autolink of '%s/%s' failed", die, cfg, exc_info=True)


def _motor_still_exists(die: str, cfg: str) -> bool:
    """Is ``die/cfg`` still readable by ordinary resolution or sitting behind a copy-on-write layer?"""
    try:
        if _cfg_file(die, cfg).is_file():
            return True
        if _ws_layering():
            behind = _WS.source_die_dir(die)
            return behind is not None and (Path(str(behind)) / f"{cfg}.yaml").is_file()
    except Exception:                                       # noqa: BLE001 - not resolvable = not there
        pass
    return False


def _release_project_grants(die: str, cfgs: list, reason: str, w: Optional[dict] = None) -> None:
    """Configurations left the catalog (deleted, die deleted or retired): the grants development projects made for them
    go (owner 2026-10-27, ``development.grant_cleanup``).  The projects keep the links and their history.  Never raises:
    the catalog change is done, the cleanup is retried by the next start / admin read of the projects."""
    gone = [c for c in cfgs if not _motor_still_exists(die, c)]
    if not gone:
        return
    try:
        from motor_ai_sim.development import grant_cleanup
        actor = ""
        if isinstance(w, dict) and isinstance(w.get("user"), dict):
            actor = str(w["user"].get("email") or "").strip().lower()
        removed = grant_cleanup.release_for_catalog_removal(die, gone, reason=reason, actor=actor)
        if removed:
            log.info("family: %d project grant(s) of '%s' removed with it (%s)", len(removed), die, reason)
    except Exception:                                       # noqa: BLE001
        log.warning("family: project grants of '%s' not released", die, exc_info=True)


@router.post("/config")
@one_save_at_a_time
def create_config(req: ConfigCreate, _w: dict = Depends(require_catalog_write)):
    die = _check_name(req.die, "die")
    name = _check_name(req.name, "configuration")
    _require_die_write(die, _w)
    if not _die_file(die).is_file():
        raise HTTPException(404, detail=f"die '{die}' not found")
    if name == "die":
        raise HTTPException(422, detail="'die' is reserved")
    _acc = catalog_access(_w.get("authorization"))
    if _cfg_file(die, name).exists() and config_allowed(_acc, die, name):
        # (a PRIVATE configuration the caller cannot see does not "exist" for
        # them: the save lands in their own workspace, never on the hidden one)
        raise HTTPException(409, detail=f"configuration '{name}' already exists "
                                        f"under die '{die}'")
    if req.role not in ("motor", "generator"):
        raise HTTPException(422, detail="role must be 'motor' or 'generator'")
    live = _live_cfg()
    name, doc = _config_doc_from_live(die, name, req.role, live)
    own = _caller_config_name(die, name, _w.get("authorization"))
    if own != name:
        if _cfg_file(die, own).exists() and config_allowed(_acc, die, own):
            raise HTTPException(409, detail=f"configuration '{own}' already exists under die '{die}'")
        name = doc["name"] = own
    _save_yaml(_cfg_file(die, name), doc)
    log.info("family: configuration '%s/%s' created from the live machine",
             die, name)
    # the live machine came from the configuration the editor has loaded: the new one joins THAT motor's project
    _src = _read_ctx() or {}
    _autolink_new_config(die, name, _w, copied_from=(str(_src.get("die") or "") or None),
                         source_config=(str(_src.get("config") or "") or None))
    out = {"ok": True, "die": die, "config": name}
    _cc_fix = _live_winding_healed(live)[1]
    if _cc_fix:
        out["coil_count_corrected"] = _cc_fix
    _shaft_note = _live_shaft_note()
    if _shaft_note:
        log.warning("family: configuration '%s/%s' — %s", die, name, _shaft_note)
        out["note"] = _shaft_note
    return out


def _live_winding_healed(live: dict) -> tuple:
    """``(winding, fix)``: the live winding block for a configuration being SAVED (only explicit saves call this),
    with a stale ``n_coils_per_phase`` replaced by the derived value (slots of the live geometry).  ``fix`` is
    ``{"from": old, "to": new}`` when the count was corrected, else None; the caller reports it in the save
    response and names it in the history snapshot.  A block without the key stays without it."""
    from motor_ai_sim.winding import slot_pole_counts, with_derived_coil_count
    w = _plain(live.get("winding")) or {}
    fixed, old = with_derived_coil_count(w, slot_pole_counts(_plain(live.get("geometry")) or {})[0])
    if old is None:
        return w, None
    log.warning("family: saved winding: stored n_coils_per_phase %s corrected to the derived %s",
                old, fixed["n_coils_per_phase"])
    return fixed, {"from": old, "to": fixed["n_coils_per_phase"]}


def _heal_stored_coil_count(die: str, c: dict) -> tuple:
    """``(fix, old, stale)`` for the STORED configuration ``c`` of a duty save: a stale ``n_coils_per_phase`` is corrected in place
    (``fix`` = ``{"from", "to"}``, ``old`` = the stored value, for the alias).  A LOCKED configuration is healed too (owner 2026-11-24:
    "yes, correct it automatically"): this ONE key only, the count reaches no solved number (the FEM reads ``n_parallel`` /
    ``n_series``) and the alias keeps every stamp current; nothing else of a locked configuration changes.  The slots come ONLY from the
    die geometry with the configuration's geometry overrides (what the build signature hashes); nothing is done when they cannot be read
    (no die, no slot keys: ``slot_pole_counts`` would invent 24), for a block without the key or a non-3-phase block.  A double-layer
    winding is NOT rewritten (the rule ignores layers: the owner's open decision): it is reported as ``stale`` =
    ``{"stored", "derived"}`` when the count differs."""
    from motor_ai_sim.winding import slot_pole_counts, with_derived_coil_count
    w = c.get("winding")
    if not isinstance(w, dict) or w.get("n_coils_per_phase") is None:
        return None, None, None
    try:
        die_geo = dict(_load_yaml(_die_file(die), "die").get("geometry") or {})
    except Exception:                                                    # noqa: BLE001 - no die document: nothing to derive from
        return None, None, None
    geo = {**die_geo, **dict(c.get("geometry_overrides") or {})}
    try:
        has_slots = float(geo.get("num_slots") or 0) > 0 or (float(geo.get("num_seg") or 0) > 0 and float(geo.get("num_slots_per_segment") or 0) > 0)
    except (TypeError, ValueError):
        has_slots = False
    if not has_slots:
        return None, None, None
    fixed, old = with_derived_coil_count(w, slot_pole_counts(geo)[0])
    if old is None:
        return None, None, None
    raw, want = w["n_coils_per_phase"], fixed["n_coils_per_phase"]
    try:
        double_layer = int(float(w.get("layers") or 1)) >= 2
    except (TypeError, ValueError):
        double_layer = True
    if double_layer:
        log.warning("family: configuration '%s/%s': double-layer winding, stored n_coils_per_phase %s (derived %s) left as stored",
                    die, c.get("name"), raw, want)
        return None, None, {"stored": raw, "derived": want}
    c["winding"] = {**w, "n_coils_per_phase": want}
    log.warning("family: configuration '%s/%s'%s: stored n_coils_per_phase %s corrected to the derived %s on a duty save",
                die, c.get("name"), " (locked)" if c.get("locked") is True else "", raw, want)
    return {"from": raw, "to": want}, raw, None


def _alias_count_only(die_doc: dict, c: dict, old_count) -> None:
    """After a save healed ``c['winding']['n_coils_per_phase']`` (stale ``old_count`` -> derived): record in
    ``c['build_sig_count_aliases']`` (keyed by the current signature) the build signatures the configuration had with the OLD count and everything else as
    it is now.  The count reaches no solved number (the FEM reads ``n_parallel`` / ``n_series``; the legacy dry run
    passes it to a function that ignores it), so results stamped before the heal stay current; a stamp that also
    differs in anything else does not match an alias and still reads as an older build."""
    w = c.get("winding")
    if old_count is None or not isinstance(w, dict) or w.get("n_coils_per_phase") in (None, old_count):
        return
    c_old = {**c, "winding": {**w, "n_coils_per_phase": old_count}}
    now = _build_sigs(die_doc or {}, c)
    extra = [x for x in _build_sigs(die_doc or {}, c_old) if x not in now]
    if extra:
        # keyed by the signature the healed build has NOW: a later real change moves that signature and the
        # aliases stop applying (they never keep results of another build current)
        book = c.get("build_sig_count_aliases") if isinstance(c.get("build_sig_count_aliases"), dict) else {}
        book[now[0]] = sorted(set(book.get(now[0]) or []) | set(extra))
        c["build_sig_count_aliases"] = book


def _coil_note(fix: Optional[dict]) -> Optional[str]:
    """The history-snapshot note of a healed save (file-name safe)."""
    return f"coil_count_corrected_{fix['from']}_to_{fix['to']}" if fix else None


def _config_doc_from_live(die: str, name: str, role: str, live: dict) -> tuple:
    """``(name, doc)`` — a fresh configuration document snapshotted from the
    live machine, the name corrected to the live stack.  Shared by
    ``POST /config`` and ``POST /save_as_new_die`` so the two can never write a
    different shape."""
    geo = _plain(live.get("geometry")) or {}
    sim = _sim_of(live)
    # The name must tell the truth about the build it is being given RIGHT NOW:
    # creating "L15" while the live stack is 13 mm mints a lie the catalog then
    # repeats forever.  The L-number follows the actual stack; the response
    # carries the correction so the UI can show what happened.
    _fixed = _lname_fix(name, geo.get("motor_length"))
    if _fixed:
        if _cfg_file(die, _fixed).exists() and config_allowed(
                catalog_access(None), die, _fixed):
            raise HTTPException(409, detail=(
                f"the live stack is {geo.get('motor_length'):g} mm, so this "
                f"configuration would be named '{_fixed}' — which already "
                f"exists under die '{die}'.  Load that configuration instead, "
                "or change the stack first."))
        log.info("family: configuration name '%s' corrected to '%s' — the "
                 "L-number follows the live stack (%s mm)",
                 name, _fixed, geo.get("motor_length"))
        name = _fixed
    doc = {
        "name": name,
        "die": die,
        "role": role,
        "created": datetime.now().isoformat(timespec="seconds"),
        "geometry_overrides": {k: geo.get(k) for k in FREE_GEO_KEYS
                               if geo.get(k) is not None},
        "winding": _live_winding_healed(live)[0],
        # The build's materials — a configuration is a physical product, and
        # what it is made of is part of what was built.  EVERY saved part, the
        # same set the duty save keeps (2026-10-30: this writer still kept the
        # magnet and the two steels only, so "CIANO56 400_90 vadim 11 /
        # L90-2x3ph-Al2O3-15t", created from a machine lined with Al2O3, stored
        # no liner and every L90 thermal result ran on Nomex).
        "materials": _live_saved_materials(live),
        # Per-part ACCOUNTING (included / reference / excluded) is a property
        # of the product too: a frameless configuration ships without a shaft,
        # and that is not an operating condition the Simulation tab owns.
        # Absent when every part is included, so an ordinary build's file is
        # byte-identical to before.
        **({"parts": _live_parts()} if _live_parts() else {}),
        # Coil temperature deliberately NOT snapshotted: it is an operating
        # condition the Simulation tab owns, not a property of the build.
        "end_winding_factor": sim.get("end_winding_factor"),
        "duties": [],
    }
    _repick_config_winding(doc, geo, f"new configuration '{die}/{name}'", _die_doc_for_sig(die))
    return name, doc


# ── L-name ↔ stack consistency ───────────────────────────────────────────────
# A configuration named "L15" / "reference configuration" declares its stack in the name, and
# the name must TRACK the build (user's rule 2026-08-24: "this needs to be
# tracked and renamed") — an L15 holding a 13 mm build misled for a
# whole session before it was caught by hand.
_LNUM_RE = re.compile(r"(^|[-_ ])L(\d+(?:\.\d+)?)$")


def _lname_fix(name: str, stack) -> Optional[str]:
    """The corrected name when ``name`` ends in L<number> contradicting the
    stack; None when the name is free-form or already truthful."""
    try:
        if stack is None:
            return None
        m = _LNUM_RE.search(str(name))
        if m is None or abs(float(m.group(2)) - float(stack)) < 0.05:
            return None
        return str(name)[:m.start(2)] + ("%g" % float(stack))
    except (TypeError, ValueError):
        return None


def take_config_rename_check(die: str, cfg: str, new: str) -> str:
    """The name a take may ask for, or an ``HTTPException``: a valid, different name that no other configuration of the catalogue die has (letter case ignored)."""
    new = _check_name(new, "configuration")
    if new == "die":
        raise HTTPException(422, detail="'die' is reserved")
    if new == cfg:
        raise HTTPException(422, detail="the configuration already has this name")
    if new.casefold() == cfg.casefold():
        raise HTTPException(422, detail=f"'{new}' differs from '{cfg}' only in letter case; rename it to another name first, then to '{new}'")
    sd = Path(str(_WS.shared_root())) / "dies" / str(die)
    for p in sorted(sd.glob("*.yaml")):
        if p.name != "die.yaml" and p.stem.casefold() == new.casefold():
            raise HTTPException(409, detail=f"configuration '{p.stem}' already exists under die '{die}'")
    return new


def take_config_rename(die: str, cfg: str, new: str, actor: str, *, dry: bool) -> Dict[str, Any]:
    """The rename a take asked for, executed by ``take_promote`` AFTER the take's files and results are in the catalogue (or, ``dry``, the plan of it).  The ONE executor
    is ``config_move.run`` (every store keyed by the pair follows; transaction with rollback); this runs it against the SHARED catalogue die, outside the take layer.
    Raises ``config_move.MoveBlocked`` (409 material) or whatever the transaction raised after its own rollback."""
    import sys as _sys
    from motor_ai_sim import config_move as _cm
    from motor_ai_sim import takes as _tk
    src_dir = Path(str(_WS.shared_root())) / "dies" / str(die)
    tok = _tk.set_request_take_id("")                   # the rename reads and writes the catalogue, not the holder's working copy
    # ... and writes it IN PLACE: the holder is usually an agent account, whose plain save of a shared die is redirected into its own workspace (copy-on-write) - the
    # renamed file landed there, the source went to the backup folder and the catalogue die lost the configuration (2026-12-08).  The approved take save is the permission.
    ptok = _IN_PLACE_PARENT.set(str(src_dir.parent))
    try:
        return _cm.run(_sys.modules[__name__], die, cfg, die, src_dir=src_dir, dst_dir=src_dir, dry_run=dry, copy=False, glob_scope=True,
                       actor=actor, new_cfg=new)
    finally:
        _IN_PLACE_PARENT.reset(ptok)
        _tk.reset_request_take_id(tok)


class ConfigRename(BaseModel):
    name: str
    dry_run: bool = False           # list every change, write nothing (also ``?dry_run=1``; the POST route)


def _config_rename(die: str, cfg: str, name: str, *, dry: bool, _w: dict) -> Dict[str, Any]:
    """RENAME a configuration as one transaction (``config_move.run`` with ``new_cfg``): every store keyed by
    ``"<die>/<cfg>"`` follows to ``"<die>/<name>"`` - the file and its ``runs/`` (``payload_file`` repointed),
    the result ledgers, the active contexts, the workspace memories, the catalog cards and, for a shared-catalog
    configuration, the account grants, the development projects (links, history, grant ledger, snapshots,
    ``index.json``, the cost estimate's target motor), production, tests, CAD and the product revision records.

    Scope: a verified admin (or the single-user install) renames in the layer the die lives in - the shared
    catalog's die takes its accounts / projects / production along.  Any other writer renames in their OWN
    workspace (a shared or published die is copied there first, its runs copied - never moved - from the other
    layer): only that workspace's stores follow, the shared catalog's name stays what it is for everybody else."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    new = _check_name(name, "configuration")
    _require_die_write(die, _w, cfg, "pair")
    _refuse_while_taken(die, 'Renaming a configuration')
    if new == "die":
        raise HTTPException(422, detail="'die' is reserved")
    if not _cfg_file(die, cfg).is_file():
        raise HTTPException(404, detail=f"configuration '{die}/{cfg}' not found")
    if new == cfg:
        return {"ok": True, "config": cfg, "mode": "rename", "dry_run": dry, "changes": [], "manual": [],
                "from": {"die": die, "config": cfg}, "to": {"die": die, "config": cfg}, "backup": None}
    if new.casefold() == cfg.casefold():
        # the stores match names case-insensitively and a case-insensitive disk sees ONE file: a rename that
        # only changes letter case would collide with itself
        raise HTTPException(422, detail=(
            f"'{new}' differs from '{cfg}' only in letter case; rename it to another name first, then to '{new}'"))
    runs_fallback: Optional[Path] = None
    if not _ws_layering() or _w.get("is_admin"):
        if _ws_layering() and not _WS.is_verified_admin_request():
            raise HTTPException(403, detail="only a verified signed-in admin may rename a shared configuration")
        src_dir = _die_dir(die)
        glob_scope = True
        if _ws_layering():
            layer = _classify_die_dir(src_dir)[0]
            if layer == _WS.LAYER_PUBLISHED:
                raise HTTPException(409, detail=(
                    f"'{die}' is a published community die; its publisher renames it in their own workspace"))
            glob_scope = layer == _WS.LAYER_SHARED
    else:
        if dry:
            raise HTTPException(403, detail="the rename plan (dry run) is an admin action")
        # a workspace copy never renames what a product revision record names (before the copy is made)
        from motor_ai_sim import motor_revisions as _mr
        _mr.refuse_rename_config(die, cfg)
        src_dir = _ensure_writable_die(die)        # copy-on-write: the rename happens in the caller's workspace
        glob_scope = False
        _s = _src_die_dir(die)
        if _s is not None and Path(str(_s)) != src_dir:
            runs_fallback = _src_runs_dir(die, cfg)
    if not (src_dir / f"{cfg}.yaml").is_file():
        raise HTTPException(404, detail=f"configuration '{die}/{cfg}' not found")
    new = _caller_config_name(die, new, _w.get("authorization"))
    if new == cfg:
        return {"ok": True, "config": cfg, "mode": "rename", "dry_run": dry, "changes": [], "manual": [],
                "from": {"die": die, "config": cfg}, "to": {"die": die, "config": cfg}, "backup": None}
    for p in sorted(src_dir.glob("*.yaml")):
        if p.name != "die.yaml" and p.stem != cfg and p.stem.casefold() == new.casefold():
            raise HTTPException(409, detail=f"configuration '{p.stem}' already exists under die '{die}'")
    import sys as _sys
    from motor_ai_sim import config_move as _cm
    from motor_ai_sim.admin_audit import actor_of
    try:
        out = _cm.run(_sys.modules[__name__], die, cfg, die, src_dir=src_dir, dst_dir=src_dir, dry_run=dry,
                      copy=False, glob_scope=glob_scope, actor=actor_of(_w.get("user")), new_cfg=new,
                      runs_fallback=runs_fallback)
    except _cm.MoveBlocked as exc:
        raise HTTPException(409, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:                                # noqa: BLE001
        log.exception("family: rename of '%s/%s' -> '%s' failed; rolled back", die, cfg, new)
        bad = getattr(exc, "rollback_failures", None)
        raise HTTPException(500, detail=(
            f"the rename of '{die}/{cfg}' to '{new}' failed ({type(exc).__name__}: {exc}) and "
            + (f"the rollback was INCOMPLETE ({'; '.join(bad)}) - see the backup folder under .config_moves"
               if bad else "was rolled back; nothing was changed")))
    out["config"] = new                            # what the PATCH always answered
    return out


@router.post("/config/{die}/{cfg}/rename")
@one_save_at_a_time
def rename_config_safe(die: str, cfg: str, req: ConfigRename, dry_run: bool = False,
                       _w: dict = Depends(require_catalog_write)):
    """RENAME a configuration - and everything keyed by ``"<die>/<cfg>"`` (``config_move.py``, rename mode).

    Admin only, one transaction: every rewritten file is backed up under ``.config_moves/`` first, a failure
    undoes the steps already done, a finished rename writes a ``config.rename`` admin-audit entry.  ``dry_run``
    (body or ``?dry_run=1``) writes nothing and answers the same document: ``changes`` (every store and place)
    and ``manual`` (deploy-managed folders to move by hand).  409 when the die already has a configuration of
    that name (letter case ignored), a frozen product revision would be renamed, or a job is running on it."""
    if not _w.get("is_admin"):
        raise HTTPException(403, detail="renaming a catalog configuration is an admin action")
    return _config_rename(die, cfg, req.name, dry=bool(dry_run or req.dry_run), _w=_w)


@router.patch("/config/{die}/{cfg}")
@one_save_at_a_time
def rename_config(die: str, cfg: str, req: ConfigRename, _w: dict = Depends(require_catalog_write)):
    """Rename a configuration.  The SAME transaction as ``POST .../rename`` (2026-11-02: this route used to move
    only the file, ``runs/``, the duties and the active context, orphaning the grants, projects, results,
    production ... keyed by the old pair); an admin renames in the catalog, any other writer in their own
    workspace.  No dry run here: the plan is the POST route's (admin)."""
    return _config_rename(die, cfg, req.name, dry=False, _w=_w)


class DieDuplicate(BaseModel):
    name: Optional[str] = None      # the copy's name; absent = "<family base> <your suffix> <n>"


@router.post("/die/{die}/duplicate")
@one_save_at_a_time
def duplicate_die(die: str, req: DieDuplicate,
                  _w: dict = Depends(require_catalog_write)):
    """Copy a WHOLE die: the stamped geometry plus every configuration with
    its duties and recorded results.  The copy starts UNLOCKED (it is a new
    stamp-to-be, free to edit), everything else rides along verbatim."""
    die = _check_name(die, "die")
    new = _check_name(req.name or _default_die_name(die, _w.get("authorization")), "die")
    _require_die_write(die, _w)
    _refuse_while_taken(die, 'Duplicating a die')
    src_dir = _die_dir(die)
    if not (src_dir / "die.yaml").is_file():
        raise HTTPException(404, detail=f"die '{die}' not found")
    new = _caller_die_name(new, _w.get("authorization"))
    dst_dir = _die_dir(new)
    if _WS.is_verified_admin_request():
        # A new die has no resolved layer yet, so _die_dir(new) names the
        # workspace fallback.  Admin definitions and their recorded runs must
        # be created together in the shared catalog.
        dst_dir = _admin_shared_die_dir(new, source_dir=dst_dir)
    if (dst_dir / "die.yaml").exists():
        raise HTTPException(409, detail=f"die '{new}' already exists")
    dst_dir.mkdir(parents=True, exist_ok=True)
    d = _load_yaml(src_dir / "die.yaml", "die")
    d["name"] = new
    d["locked"] = False
    d["created"] = datetime.now().isoformat(timespec="seconds")
    # where the copy came from: a configuration later created in it joins the project(s) of the original (development.autolink)
    d["derived_from"] = {"die": die, "at": d["created"], "origin": "duplicate"}
    _save_yaml(dst_dir / "die.yaml", d)
    cfgs = []
    _acc = catalog_access(_w.get("authorization"))
    for p in sorted(src_dir.glob("*.yaml")):
        if p.name == "die.yaml":
            continue
        if not may_see_config_file(_acc, die, p.stem, p):
            continue          # a private configuration is not copied to a caller who cannot see it
        c = _load_yaml(p, "configuration")
        c["die"] = new
        _save_yaml(dst_dir / p.name, c)
        cfgs.append(p.stem)
    # The stored runs ride along too: `payload_file` is die-RELATIVE, so the
    # whole tree copies across untouched and every duty of the copy opens its
    # PWM/BLDC results exactly as the original's do.
    if (src_dir / "runs").is_dir():
        import shutil as _sh
        _skip = {p.stem for p in src_dir.glob("*.yaml")
                 if p.name != "die.yaml"
                 and not may_see_config_file(_acc, die, p.stem, p)}
        _runs = src_dir / "runs"
        _sh.copytree(_runs, dst_dir / "runs", dirs_exist_ok=True,
                     ignore=lambda d, names: [n for n in names
                                              if Path(d) == _runs and n in _skip])
    _repick_die_windings(new)
    log.info("family: die '%s' duplicated as '%s' (%d configuration(s))",
             die, new, len(cfgs))
    return {"ok": True, "die": new, "configs": cfgs}


class TemplateRef(BaseModel):
    die: str
    config: str


class GeometryConfigSpec(BaseModel):
    name: str
    template: TemplateRef                       # winding, controller and role come from here; NOT its overrides or duties
    overrides: Dict[str, Any] = {}              # the configuration's ONLY geometry_overrides (FREE / MOTOR keys)
    materials: Optional[Dict[str, str]] = None  # replaces the template's materials block when sent
    winding: Dict[str, Any] = {}                # merged over the template's winding block


class DieFromGeometry(BaseModel):
    name: str
    geometry: Dict[str, Any]                    # the sheet's INPUT keys; derived keys are computed, never sent
    config: GeometryConfigSpec
    dry_run: bool = False


def _die_from_geometry_refusals(geo: Dict[str, Any], known: set) -> list:
    """``[{key, reason}]`` for every sent sheet key a new die does not take: derived, unknown, or not a number."""
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES
    out = []
    for k, v in (geo or {}).items():
        if k in ALL_DERIVED_GEOMETRY_NAMES:
            why = "a derived key (it follows its inputs)"
        elif k not in known:
            why = "not a geometry key"
        elif k in _SHEET_FLAG_KEYS:
            if v is False:
                continue
            why = "a flag: send false, or leave it out for on"
        elif not (isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(float(v)) != float("inf")):
            why = f"not a number ({v!r})"
        else:
            continue
        out.append({"key": k, "reason": why})
    for k in DIE_IDENTITY_KEYS:
        if k not in (geo or {}):
            out.append({"key": k, "reason": "an identity key is required"})
    return out


def _override_refusals(ov: Dict[str, Any]) -> list:
    out = []
    for k, v in (ov or {}).items():
        if k not in FREE_GEO_KEYS and k not in MOTOR_GEO_KEYS:
            out.append({"key": k, "reason": "not a configuration key (FREE or MOTOR keys only)"})
        elif k in _SHEET_FLAG_KEYS:
            if v is not False:
                out.append({"key": k, "reason": "a flag: send false, or leave it out for on"})
        elif not (isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(float(v)) != float("inf")):
            out.append({"key": k, "reason": f"not a number ({v!r})"})
    return out


@router.post("/die_from_geometry")
@one_save_at_a_time
def create_die_from_geometry(req: DieFromGeometry, dry_run: bool = False,
                             _w: dict = Depends(require_catalog_write)):
    """Admin: create a die and ONE configuration from an explicit sheet (coordinator 2026-12-14, the rect-magnet die).

    The live machine and the editor context are neither read nor written.  The die stores the sent input keys plus the
    derived keys they define, starts UNLOCKED, and goes to the shared catalog for a verified admin.  The configuration
    takes ``winding`` (merged with the sent one), ``controller`` and ``role`` from the template configuration, the sent
    ``materials`` (else the template's) and ONLY the sent ``overrides``: the template's overrides, duties, results and
    runs are not copied, and no project is linked.  Everything is validated before anything is written (422);
    ``dry_run`` (body or ``?dry_run=1``) answers the same document and writes nothing.  The write records
    ``die.create_from_geometry`` in the admin audit."""
    from motor_ai_sim import admin_audit as _AA
    from motor_ai_sim.geometry.motor_geometry import fresh_derived_values, registry_keys
    from motor_ai_sim.routes._validation import geometry_schema_meta
    from motor_ai_sim.winding import slot_pole_counts, with_derived_coil_count
    if not _w.get("is_admin") or (_ws_layering() and not _WS.is_verified_admin_request()):
        raise HTTPException(403, detail="only a verified admin may create a die from a sheet")
    name = _check_name(req.name, "die")
    cfg_name = _check_name(req.config.name, "configuration")
    if cfg_name == "die":
        raise HTTPException(422, detail="'die' is reserved")
    t_die = _check_name(req.config.template.die, "die")
    t_cfg = _check_name(req.config.template.config, "configuration")
    t_file = _cfg_file(t_die, t_cfg)
    if not _die_file(t_die).is_file() or not t_file.is_file() \
            or not may_see_config_file(catalog_access(_w.get("authorization")), t_die, t_cfg, t_file):
        raise HTTPException(404, detail=f"template configuration '{t_die}/{t_cfg}' not found")
    t_die_doc = _load_yaml(_die_file(t_die), "die")
    t_doc = _load_yaml(t_file, "configuration")
    if _die_file(name).exists():
        raise HTTPException(409, detail=f"die '{name}' already exists")
    dst_dir = _admin_shared_die_dir(name, source_dir=_die_dir(name)) if _WS.is_verified_admin_request() else _die_dir(name)
    if (dst_dir / "die.yaml").exists():
        raise HTTPException(409, detail=f"die '{name}' already exists")

    known = set(geometry_schema_meta()) | set(registry_keys()) | set((t_die_doc.get("geometry") or {}).keys())
    sheet = dict(req.geometry or {})
    ov = dict(req.config.overrides or {})
    bad = _die_from_geometry_refusals(sheet, known)
    bad_ov = _override_refusals(ov)
    if bad or bad_ov:
        raise HTTPException(422, detail={"message": "keys a new die does not take: "
                                         + ", ".join(b["key"] for b in bad + bad_ov),
                                         "geometry": bad, "overrides": bad_ov})
    geo = dict(sheet, **fresh_derived_values(sheet))
    fixed_name = _lname_fix(cfg_name, {**geo, **ov}.get("motor_length"))
    if fixed_name:
        raise HTTPException(422, detail=f"configuration '{cfg_name}' names a stack the overrides do not give "
                                        f"(motor_length {({**geo, **ov}).get('motor_length')}): call it '{fixed_name}'")
    errors = _sheet_errors({**geo, **ov})

    winding = dict(t_doc.get("winding") or {}, **dict(req.config.winding or {}))
    winding, coil_fix = with_derived_coil_count(winding, slot_pole_counts({**geo, **ov})[0])
    now = datetime.now().isoformat(timespec="seconds")
    origin = {"template_die": t_die, "template_config": t_cfg, "origin": "geometry_payload", "at": now}
    die_doc = {"name": name, "locked": False, "created": now, "created_by": _who_ident(_w),
               "daxis_deg": t_die_doc.get("daxis_deg"), "created_from": origin, "geometry": geo}
    cfg_doc = {"name": cfg_name, "die": name, "role": t_doc.get("role") or "motor", "created": now,
               "geometry_overrides": ov, "winding": winding,
               "materials": dict(req.config.materials) if req.config.materials is not None
               else dict(t_doc.get("materials") or {}),
               **({"controller": t_doc["controller"]} if t_doc.get("controller") is not None else {}),
               "created_from": origin, "duties": []}
    repick = _repick_config_winding(cfg_doc, {**geo, **ov}, f"new configuration '{name}/{cfg_name}'", die_doc)
    out = {"ok": not errors, "dry_run": bool(dry_run or req.dry_run), "die": name, "config": cfg_name,
           "folder": str(dst_dir), "validation": errors, "die_doc": die_doc, "config_doc": cfg_doc,
           **({"coil_count_corrected": {"from": coil_fix, "to": winding.get("n_coils_per_phase")}} if coil_fix is not None else {}),
           **({"winding_repicked": repick} if repick else {})}
    if errors and not out["dry_run"]:
        raise HTTPException(422, detail={"message": "the sheet does not validate", "validation": errors})
    if out["dry_run"]:
        return out
    try:
        from motor_ai_sim.routes.presets import _gen_thumb_svg
        die_doc["thumb_svg"] = _gen_thumb_svg({**geo, **ov})
    except Exception:                                       # noqa: BLE001 - cosmetic: the card falls back to a schematic
        die_doc["thumb_svg"] = None
    dst_dir.mkdir(parents=True, exist_ok=True)
    _save_yaml(dst_dir / "die.yaml", die_doc)
    _save_yaml(dst_dir / f"{cfg_name}.yaml", cfg_doc)
    actor = str((_w.get("user") or {}).get("email") or "local-dev").strip().lower()
    _AA.record(actor, "die.create_from_geometry", name,
               details={"config": cfg_name, "template": f"{t_die}/{t_cfg}", "keys": sorted(sheet), "overrides": ov})
    log.info("family: die '%s' with configuration '%s' created from a sheet (%d keys; template %s/%s)",
             name, cfg_name, len(sheet), t_die, t_cfg)
    out["thumb"] = bool(die_doc.get("thumb_svg"))
    return out


class ConfigDuplicate(BaseModel):
    name: str                       # the copy's name


@router.post("/config/{die}/{cfg}/duplicate")
@one_save_at_a_time
def duplicate_config(die: str, cfg: str, req: ConfigDuplicate,
                     _w: dict = Depends(require_catalog_write)):
    """Copy a configuration under the SAME die — build, winding, materials,
    battery and every duty (with its recorded results) ride along.  The copy
    is a starting point for a variant: edit its stack/wire/turns and re-save
    its duties; build_sig staleness flags the duties until they are re-run
    on the copy's own build (they carry the ORIGINAL's signature)."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    new = _check_name(req.name, "configuration")
    _require_die_write(die, _w, cfg, "pair")
    if new == "die":
        raise HTTPException(422, detail="'die' is reserved")
    src = _cfg_file(die, cfg)
    if not src.is_file():
        raise HTTPException(404, detail=f"configuration '{die}/{cfg}' not found")
    new = _caller_config_name(die, new, _w.get("authorization"))
    dst = _cfg_file(die, new)
    if dst.exists() and config_allowed(catalog_access(_w.get("authorization")), die, new):
        raise HTTPException(409, detail=f"configuration '{new}' already exists "
                                        f"under die '{die}'")
    c = _load_yaml(src, "configuration")
    c["name"] = new
    c["created"] = datetime.now().isoformat(timespec="seconds")
    # A duplicate is a FULL copy, no empty cells (the house rule) — the stored
    # PWM/BLDC runs and their sidecars are copied like the duties they belong to.
    _refile_config_runs(die, c, cfg, new, copy=True)
    try:
        _die_d = _load_yaml(_die_file(die), "die")
        _repick_config_winding(c, dict(_die_d.get("geometry") or {}), f"'{die}/{new}'", _die_d)
    except Exception:   # noqa: BLE001
        pass
    _save_yaml(dst, c)
    log.info("family: configuration '%s/%s' duplicated as '%s' (%d duty(ies))",
             die, cfg, new, len(c.get("duties") or []))
    _autolink_new_config(die, new, _w, source_config=cfg)
    return {"ok": True, "config": new,
            "duties": [d.get("name") for d in (c.get("duties") or [])]}


class ConfigMove(BaseModel):
    target_die: str                 # the die the configuration goes to (it must exist)
    mode: str = "move"              # "move" | "copy"
    dry_run: bool = False           # list every change, write nothing (also ``?dry_run=1``)


def _config_build_check(src_dir: Path, dst_dir: Path, cfg_doc: dict) -> Dict[str, Any]:
    """What the configuration's build looks like on the target die - read-only, for the dry run.

    ``target_vs_source``: die-level differences between the two laminations (the configuration's own
    wire keys on both sides).  ``config_vs_target``: where the configuration is not the target die
    (non-empty = a duty save there answers 409 "build differs", e.g. its slot width).  ``stale_duties``:
    duties whose saved build differs from what loading them on the target would build."""
    sd = _load_yaml(src_dir / "die.yaml", "die")
    td = _load_yaml(dst_dir / "die.yaml", "die")
    ov = {k: v for k, v in (cfg_doc.get("geometry_overrides") or {}).items() if v is not None}
    src_eff = dict(sd.get("geometry") or {}, **ov)
    dst_eff = dict(td.get("geometry") or {}, **ov)
    stale = {}
    for d in (cfg_doc.get("duties") or []):
        if isinstance(d, dict) and d.get("name"):
            diffs = _blocking(duty_geometry_diff(td, cfg_doc, d))
            if diffs:
                stale[str(d["name"])] = [f"{x['key']} {x['duty']} → {x['live']}" for x in diffs]
    return {"target_vs_source": die_shape_diffs(src_eff, dst_eff),
            "config_vs_target": die_shape_diffs(td.get("geometry") or {}, dst_eff),
            "stale_duties": stale}


@router.post("/config/{die}/{cfg}/move")
@one_save_at_a_time
def move_config(die: str, cfg: str, req: ConfigMove, dry_run: bool = False,
                _w: dict = Depends(require_catalog_write)):
    """MOVE (or COPY) a configuration to another die - and everything keyed by ``"<die>/<cfg>"``.

    Admin only.  One transaction (``motor_ai_sim.config_move``): the file and its ``runs/``,
    the result ledgers (shared, every workspace, the legacy per-die one: ``results`` and
    ``history``), the active contexts, the workspace memories, the catalog cards, and for a
    shared-catalog die the account grants (access through the old die is kept as a
    configuration grant), the development projects (links, history, grant ledger, snapshots,
    ``index.json``), production, tests and CAD folders.  Every rewritten file is backed up
    under ``.config_moves/`` first; a failure undoes the steps already done.

    ``dry_run`` (body or ``?dry_run=1``) writes nothing and answers the same document:
    ``changes`` (every store and place), ``manual`` (deploy-managed files to move by hand),
    ``build_check`` (how the build reads on the target die).  Refused with 409 when the target
    already has a configuration of that name, the dies are in different catalog layers, the
    configuration holds a product revision (move), or a job is running on it."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    dst = _check_name(req.target_die, "die")
    if not _w.get("is_admin"):
        raise HTTPException(403, detail="moving a configuration to another die is an admin action")
    _require_die_write(die, _w, cfg)                 # a taken motor is moved by its holder only, in or out
    _refuse_while_taken(die, 'Moving a configuration')
    _refuse_while_taken(dst, 'Moving a configuration')
    _require_die_write(dst, _w, None)
    mode = str(req.mode or "move").strip().lower()
    if mode not in ("move", "copy"):
        raise HTTPException(422, detail="mode must be 'move' or 'copy'")
    if dst == die:
        raise HTTPException(422, detail="the target die is the configuration's own die")
    dry = bool(dry_run or req.dry_run)
    src_dir, dst_dir = _die_dir(die), _die_dir(dst)
    if not (src_dir / "die.yaml").is_file():
        raise HTTPException(404, detail=f"die '{die}' not found")
    if not (dst_dir / "die.yaml").is_file():
        raise HTTPException(404, detail=f"target die '{dst}' not found - create it first")
    if not (src_dir / f"{cfg}.yaml").is_file():
        raise HTTPException(404, detail=f"configuration '{die}/{cfg}' not found")
    if (dst_dir / f"{cfg}.yaml").exists():
        raise HTTPException(409, detail=f"die '{dst}' already has a configuration '{cfg}'")
    glob_scope = True
    if _ws_layering():
        if not _WS.is_verified_admin_request():
            raise HTTPException(403, detail="only a verified signed-in admin may move a configuration")
        lay_s, lay_d = _classify_die_dir(src_dir)[0], _classify_die_dir(dst_dir)[0]
        if lay_s != lay_d or _WS.LAYER_PUBLISHED in (lay_s, lay_d):
            raise HTTPException(409, detail=(
                f"'{die}' is in the {lay_s} catalog and '{dst}' in the {lay_d} catalog - a configuration "
                "moves between dies of the same catalog layer (shared or one workspace) only"))
        glob_scope = lay_s == _WS.LAYER_SHARED
    cfg_doc = _load_yaml(src_dir / f"{cfg}.yaml", "configuration")
    import sys as _sys
    from motor_ai_sim import config_move as _cm
    from motor_ai_sim.admin_audit import actor_of
    try:
        out = _cm.run(_sys.modules[__name__], die, cfg, dst, src_dir=src_dir, dst_dir=dst_dir,
                      dry_run=dry, copy=(mode == "copy"), glob_scope=glob_scope,
                      actor=actor_of(_w.get("user")))
    except _cm.MoveBlocked as exc:
        raise HTTPException(409, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:                                # noqa: BLE001
        log.exception("family: %s of '%s/%s' -> '%s' failed; rolled back", mode, die, cfg, dst)
        bad = getattr(exc, "rollback_failures", None)
        raise HTTPException(500, detail=(
            f"the {mode} of '{die}/{cfg}' to '{dst}' failed ({type(exc).__name__}: {exc}) and "
            + (f"the rollback was INCOMPLETE ({'; '.join(bad)}) - see the backup folder under .config_moves"
               if bad else "was rolled back; nothing was changed")))
    try:
        out["build_check"] = _config_build_check(src_dir, dst_dir, cfg_doc)
    except Exception:                                       # noqa: BLE001 - information only
        log.debug("family: build check of the move failed", exc_info=True)
    return out


@router.delete("/config/{die}/{cfg}")
@one_save_at_a_time
def delete_config(die: str, cfg: str, _w: dict = Depends(require_catalog_write)):
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg, "pair")
    p = _cfg_file(die, cfg)
    if not p.is_file():
        raise HTTPException(404, detail=f"configuration '{die}/{cfg}' not found")
    from motor_ai_sim import motor_revisions as _mr
    _mr.refuse_delete_config(die, cfg)     # a product revision (Rev A, B ...) is never deleted
    n = len((_load_yaml(p, "configuration").get("duties")) or [])
    # Copy-on-write first: deleting a configuration of a published or shared die
    # removes it from THIS workspace's view, never from the layer that holds it.
    p = _ensure_writable_die(die) / p.name
    if not p.is_file():
        raise HTTPException(404, detail=f"configuration '{die}/{cfg}' not found")
    p.unlink()
    _delete_config_runs(die, cfg)          # its duties' stored runs go with it
    log.warning("family: configuration '%s/%s' deleted (%d duty(ies) with it)",
                die, cfg, n)
    _release_project_grants(die, [cfg], "config_deleted", _w)
    return {"ok": True}


# ── duty ─────────────────────────────────────────────────────────────────────

@router.post("/duty")
@one_save_at_a_time
def upsert_duty(req: DutyCreate, _w: dict = Depends(require_catalog_write)):
    """Save a duty.  An explicit target whose live machine is another one is REFUSED (409 ``target_not_live`` / the die-level differences):
    nothing is re-routed.  The move path (the live machine is another lamination: the duty is filed under the die it IS) needs ``allow_move: true``,
    which only the editor's own Save strips send."""
    return _upsert_duty(req, _w, may_move=bool(req.allow_move), check_target=not req.allow_move)


def _with_slot_warning(out: dict, cfg_doc: dict) -> dict:
    """A duty save's answer, with ``warnings: [...]`` when the configuration's slot is not its die's
    (:func:`config_slot_mismatch`).  The save itself is never refused for it."""
    w = _config_slot_warning(str(out.get("die") or ""), str(out.get("config") or ""), cfg_doc)
    if w:
        out["warnings"] = [w]
        log.warning("family: %s", w["message"])
    return out


def _die_level_diffs(die: str, motor_ov: dict, geo: dict) -> tuple:
    """``(diffs, die_geo)``: the DIE-level geometry keys (the stamped lamination) in which the machine ``geo`` differs from ``die`` (the
    configuration's own motor-key overrides applied to the die first).  Empty when the machine is the die; unreadable die = no diffs."""
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES
    diffs: list = []
    die_geo: dict = {}
    try:
        die_geo = (_load_yaml(_die_file(die), "die").get("geometry") or {})
        for k, dv in die_geo.items():
            if k in FREE_GEO_KEYS or k in OPTIONAL_DIE_KEYS or not isinstance(dv, (int, float)):
                continue
            dv = motor_ov.get(k, dv)               # a motor key: die + the configuration's override
            lv = geo.get(k)
            if isinstance(lv, (int, float)) and abs(float(dv) - float(lv)) > 1e-6:
                # a derived key (slot_width ...) is never a change the die would be written with: it follows the wire stack, and the line says so
                diffs.append("die %s%s: %s → %s" % (k, " (derived from the wire stack)" if k in ALL_DERIVED_GEOMETRY_NAMES else "", dv, lv))
        # the optional die keys: present on EITHER side, a missing one read as what an absent key means
        for x in optional_die_diffs(die_geo, geo):
            diffs.append("die %s: %s → %s" % (x["key"], x["die"], x["live"]))
    except HTTPException:
        pass
    return diffs, die_geo


def _derived_slot_only(sh: Optional[list], die_geo: dict) -> bool:
    """True when the die-level differences are only the slot the configuration's own wire stack derives: the shape differences ``sh`` are the pocket alone,
    or NONE at all (the same pocket from another wire stack, so only the derived ``slot_width`` copy differs).  The empty answer counts only when the die's
    stored ``slot_width`` agrees with the die's own stack - a stale derived copy in die.yaml is still refused.  ``sh`` None = could not tell = False."""
    if sh is None or not all(x["key"] in POCKET_WIDTH_KEYS for x in sh):
        return False
    if sh:
        return True
    try:
        from motor_ai_sim.geometry.motor_geometry import derived_geometry
        want = derived_geometry(dict(die_geo)).get("slot_width")
        have = die_geo.get("slot_width")
        return want is not None and isinstance(have, (int, float)) and abs(float(want) - float(have)) <= 1e-4
    except Exception:                                      # noqa: BLE001 - cannot tell = keep the verdict
        return False


def live_target_problems(die: str, cfg: str) -> dict:
    """Is the machine LOADED in this workspace the catalogue's ``die`` / ``cfg``?  ``{"ok": bool, "context": {die, config} | None, "diffs": [...]}``.
    NOT ok when the active context names another configuration, or when the live geometry differs from the die in a die-level key (the lamination
    - after ``/activate`` alone the context says the target but the live machine may still be another one, incident 2026-11-30)."""
    ctx = _read_ctx() or {}
    cd, cc = str(ctx.get("die") or ""), str(ctx.get("config") or "")
    problems: list = []
    if cd and (cd != die or cc != cfg):
        problems.append("the active context is %s / %s" % (cd, cc))
    try:
        live = _live_cfg()
        geo = _plain(live.get("geometry")) or {}
        c = _load_yaml(_cfg_file(die, cfg), "configuration")
        diffs, die_geo = _die_level_diffs(die, _motor_key_overrides(c), geo)
        if diffs:
            try:
                sh = die_shape_diffs({**die_geo, **_motor_key_overrides(c)}, geo)
            except Exception:                              # noqa: BLE001 - cannot tell = keep the verdict
                sh = None
            # an EMPTY list is an answer too: no input and no built pocket differs, so what is left is the derived `slot_width` copy
            # (the same pocket from another wire stack: 3.34 -> 3.304292 for a 3.240 pocket)
            if _derived_slot_only(sh, die_geo):
                diffs = []                                 # the slot the configuration's own wire stack derives is not another die
        problems.extend(diffs)
    except HTTPException:
        raise
    except Exception:                                      # noqa: BLE001 - a live machine that cannot be read is not proof it differs
        log.debug("family: live target check could not read the live machine", exc_info=True)
    return {"ok": not problems, "context": ({"die": cd, "config": cc} if cd else None), "diffs": problems}


#: The machine inputs a result stamp must STATE (finite) before it may certify "solved on this machine": the stator and the airgap / magnet height.  A stamp without them
#: ("x:1", a stamp with a nan) proves nothing and falls to the no-stamp rule.
_STAMP_NEEDS = ("stator_diameter", "core_thickness", "slot_height", "tooth_width", "tooth2_width", "cut_width", "air_gap", "magnet_height")


def _usable_stamp(sig: Optional[dict]) -> bool:
    return bool(sig) and all(math.isfinite(v) for v in sig.values()) and all(k in sig for k in _STAMP_NEEDS)


def _result_stamp_diffs(effective: dict, sig: dict) -> list:
    """How the machine a result STAMP names differs from the destination's EFFECTIVE build (die + the configuration's overrides, motor keys and free keys), as lines.
    A field the stamp does not state is not stated (an older stamp that predates a key): it is not proof of another machine."""
    from motor_ai_sim.geometry.motor_geometry import optional_value
    out = []
    for x in die_shape_diffs(effective, sig):              # the lamination, the optional die keys, the built pocket from the effective wire stack
        if x["key"] in OPTIONAL_DIE_KEYS and x["key"] not in sig:
            continue
        out.append("%s %s → %s" % (x["key"], x["die"], x["live"]))
    for k in FREE_GEO_KEYS:                                # stack length, turns, the wire stack: the configuration's own build
        if k == "stator_outer_notches" or k not in sig:
            continue
        try:
            if k in ("wire_omit", "k_end_by_turns"):
                a, b = optional_value(k, effective), optional_value(k, sig)
                same = a == b
            else:
                a, b = effective.get(k), sig[k]
                if not isinstance(a, (int, float)) or isinstance(a, bool):
                    continue
                same = abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(a)))
        except (TypeError, ValueError):
            continue
        if not same:
            out.append("%s %s → %s" % (k, a, b))
    return out


def _check_result_destination(die: str, cfg: str, geo_sig: Optional[str], what: str) -> None:
    """A finished run's numbers are filed under ``die`` / ``cfg``: they must have been solved on THAT machine (2026-12-09, review of #1137: a result recorded
    while the live machine differed in an optional die key was filed under the locked die).

    * The run states the machine it was solved on (its ``_geoSig`` stamp; usable = finite and stating the stator, ``air_gap`` and ``magnet_height``): it is compared
      with the destination's EFFECTIVE build (die + the configuration's overrides: lamination, optional die keys, the pocket the wire stack builds, stack length, turns,
      wire).  A difference is 409 ``result_machine_mismatch`` naming the keys.  The LIVE machine does not matter.  A destination or stamp that cannot be compared is
      409 ``result_provenance_unreadable`` (an exception is not evidence that the machine matches).  Runs inside takes as well.
    * No usable stamp (an API caller, a stamp that states too little): a result cannot be verified; for a LOCKED die outside a take the live machine must be the
      destination (``require_live_target``), as for a duty save from the live machine.  An unlocked die and every take keep what they did."""
    from motor_ai_sim.report import _parse_geo_sig
    sig = _parse_geo_sig(geo_sig)
    if _usable_stamp(sig):
        try:
            c = _load_yaml(_cfg_file(die, cfg), "configuration")
            die_geo = _load_yaml(_die_file(die), "die").get("geometry")
            ov = c.get("geometry_overrides") or {}
            if not isinstance(die_geo, dict) or not isinstance(ov, dict):
                raise TypeError("the destination's geometry is not a mapping")
            effective = {**die_geo, **{k: v for k, v in ov.items() if v is not None}}
            diffs = _result_stamp_diffs(effective, sig)
        except HTTPException:
            raise
        except Exception as exc:                           # noqa: BLE001 - an uncomparable destination is a refusal, not a pass
            log.warning("family: result provenance of %s/%s could not be compared: %s", die, cfg, type(exc).__name__)
            raise HTTPException(409, detail={
                "code": "result_provenance_unreadable",
                "message": "%s names %s / %s, but the destination's machine could not be compared with the run's stamp (%s). It is not filed."
                           % (what, die, cfg, type(exc).__name__),
                "target": {"die": die, "config": cfg}})
        if diffs:
            raise HTTPException(409, detail={
                "code": "result_machine_mismatch",
                "message": "%s names %s / %s, but the run was solved on another machine (%s). It is not filed; save it into the configuration it was solved on."
                           % (what, die, cfg, "; ".join(diffs[:6])),
                "target": {"die": die, "config": cfg}, "diffs": diffs})
        return
    from motor_ai_sim import takes as _tk
    try:
        locked = _load_yaml(_die_file(die), "die").get("locked") is True
    except HTTPException:
        raise
    if locked and _tk.take_of_request() is None:
        require_live_target(die, cfg, what)


def require_live_target(die: str, cfg: str, what: str) -> None:
    """409 ``target_not_live`` when the request NAMES a configuration that is not the live machine (see :func:`live_target_problems`).  An explicit
    target is never silently re-routed or solved on another machine; the answer names the differences."""
    r = live_target_problems(die, cfg)
    if not r["ok"]:
        raise HTTPException(409, detail={
            "code": "target_not_live",
            "message": "%s names %s / %s, but that is not the machine loaded here (%s). Load it first (activate with load, or open it in the editor), "
                       "or send allow_move from the editor's own Save." % (what, die, cfg, "; ".join(r["diffs"][:6])),
            "target": {"die": die, "config": cfg}, "context": r["context"], "diffs": r["diffs"]})


def _card_number(v: Any) -> float:
    """A duty's torque / power as it is stored: 0.01, and never fewer than four significant digits (a 6.3 W point was 0.01 kW)."""
    x = float(v)
    if not math.isfinite(x):
        raise HTTPException(422, detail=f"not a number: {v!r}")
    from motor_ai_sim.duty_headline import decimals
    return round(x, decimals(x))


def _normalize_duty_thermal_settings(value: Any) -> Dict[str, Any]:
    """Validate the four duty-owned external heat inputs for catalog storage."""
    if not isinstance(value, dict):
        raise HTTPException(422, detail="duty thermal_settings must be an object")
    allowed = {"addedHeat", "armGWPerK", "armTempC", "heatPath"}
    extra = sorted(str(k) for k in value if k not in allowed)
    if extra:
        raise HTTPException(422, detail="unknown duty thermal_settings field(s): "
                            + ", ".join(extra))
    out: Dict[str, Any] = {}
    rows: List[Dict[str, Any]] = []
    if "addedHeat" in value:
        from motor_ai_sim.thermal_added_heat import normalize_added_heat
        raw = value["addedHeat"]
        if isinstance(raw, str):
            try:
                import json
                raw = json.loads(raw) if raw.strip() else []
            except (TypeError, ValueError) as exc:
                raise HTTPException(422, detail="duty addedHeat is not valid JSON: %s" % exc)
        try:
            rows = normalize_added_heat(raw)
            import json
            out["addedHeat"] = json.dumps(rows, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, detail="invalid duty addedHeat: %s" % exc)
    if "armGWPerK" in value:
        raw = value["armGWPerK"]
        try:
            arm_g = 0.0 if raw is None or str(raw).strip() == "" else float(raw)
        except (TypeError, ValueError):
            raise HTTPException(422, detail="duty armGWPerK must be finite and >= 0")
        if not math.isfinite(arm_g) or arm_g < 0.0:
            raise HTTPException(422, detail="duty armGWPerK must be finite and >= 0")
        out["armGWPerK"] = str(arm_g)
    if "armTempC" in value:
        raw = value["armTempC"]
        if raw is None or str(raw).strip() == "":
            out["armTempC"] = ""
        else:
            try:
                temp = float(raw)
            except (TypeError, ValueError):
                raise HTTPException(422, detail="duty armTempC must be finite")
            if not math.isfinite(temp):
                raise HTTPException(422, detail="duty armTempC must be finite")
            out["armTempC"] = str(temp)
    if "heatPath" in value:
        from motor_ai_sim.thermal_settings import HEAT_PATHS
        path = str(value["heatPath"] or "").strip().lower()
        if path not in HEAT_PATHS:
            raise HTTPException(422, detail="duty heatPath must be one of: "
                                + ", ".join(HEAT_PATHS))
        out["heatPath"] = path
    # Nothing added = nothing stored: the duty record stays what it was, and its
    # heat path goes on following the motor's cooling.
    if (not any(float(r["W"]) > 0.0 for r in rows)
            and not float(out.get("armGWPerK") or 0.0) > 0.0):
        return {}
    return out


#: What ``_upsert_duty`` writes, keeps or drops by its own rules; every other key of a stored duty survives a re-save untouched.
_DUTY_SAVE_KEYS = frozenset((
    "name", "mode", "saved_at", "current_arms", "rpm", "gamma_deg", "note", "kind", "torque_nm", "power_kw", "star_delta",
    "result", "primary_drive", "mesh", "summary", "materials", "thermal_settings", "duty_cycle", "solved_on", "runs"))


def _follow_stack_name(die: str, cfg: str, doc: dict, _w: dict) -> Optional[str]:
    """The new name of a just saved configuration whose L-number no longer says its stack ("L12" holding 20 mm), or None (it does,
    the name is free-form, the right name is taken, or the rename is refused: the catalog then shows its "name is not the stack" chip).

    The rename is THE rename (:func:`_config_rename`): the results, the project links, the grants and the production of the motor
    follow it.  The save used to move the file and its runs only, and everything else stayed under a name that no longer existed."""
    new = _lname_fix(cfg, (doc.get("geometry_overrides") or {}).get("motor_length"))
    if new:
        new = _caller_config_name(die, new, _w.get("authorization"))
    if not new or _cfg_file(die, new).exists():
        return None
    try:
        _config_rename(die, cfg, new, dry=False, _w=_w)
    except HTTPException as exc:
        log.warning("family: configuration '%s/%s' keeps its name, '%s' would follow its stack: %s", die, cfg, new, exc.detail)
        return None
    log.info("family: configuration '%s/%s' renamed to '%s' — the L-number follows the defined stack", die, cfg, new)
    return new


@one_save_at_a_time
def _upsert_duty(req: DutyCreate, _w: dict, *, may_move: bool = True, check_target: bool = False) -> dict:
    """``POST /duty``.  ``may_move``: a save whose live machine is another
    LAMINATION than the configuration's die (only die-level differences) moves
    the configuration to the die it is and saves there (``_move_duty_save``);
    the second pass on that die never moves again."""
    die = _check_name(req.die, "die")
    cfg = _check_name(req.config, "configuration")
    dname = _check_name(req.duty.name, "duty")
    _require_die_write(die, _w, cfg)
    if check_target and req.duty.from_current:
        require_live_target(die, cfg, "a duty save from the live machine")
    elif getattr(req.duty, "result", None) or req.duty.summary:
        # a result / summary is a claim about the machine; checked against THIS destination whatever allow_move says (a move only happens for a save from the live machine,
        # above; this branch never moves)
        _check_result_destination(die, cfg, (req.duty.summary or {}).get("_geoSig"), "a duty save that carries a result")
    p = _cfg_file(die, cfg)
    _cc_fix = None          # set when this save writes a healed n_coils_per_phase into the configuration
    _cc_old = None          # the count the configuration held before (its stamps were made with it)
    _cc_stale = None        # {"stored", "derived"} when a LOCKED configuration holds a stale count (reported, not written)
    c = _load_yaml(p, "configuration")
    d = req.duty
    if d.thermal_settings is not None:
        d.thermal_settings = _normalize_duty_thermal_settings(d.thermal_settings)
    if d.mode not in ("motor", "generator"):
        raise HTTPException(422, detail="duty mode must be 'motor' or 'generator'")
    _defined_build = False     # set only when this save DEFINES a legacy build
    _build_adopted = False     # set when an UNLOCKED config adopts a re-tune
    if d.from_current:
        live = _live_cfg()
        sim = _sim_of(live)
        if d.current_arms is None:
            d.current_arms = sim.get("current_a", sim.get("max_current"))
        if d.rpm is None:
            d.rpm = sim.get("rpm")
        if d.gamma_deg is None:
            d.gamma_deg = sim.get("gamma_deg", sim.get("phase_offset_deg"))
        # A DUTY has no geometry of its own — the build (stack, wire, turns,
        # winding, materials) belongs to the CONFIGURATION, and every duty of
        # a configuration shares it (user's rule, 2026-08-24: "how could duties
        # have different geometry — that's impossible, only configurations can").
        # This block used to RE-SNAPSHOT the live build into the configuration
        # on every save — which silently turned an L15 config into a 13 mm one
        # the moment a duty was saved from a 13 mm live machine (live incident
        # 2026-08-23).  Now:
        #   • first save into a FRESH configuration defines its build;
        #   • after that, saving from a live machine whose build DIFFERS is
        #     refused loudly, with the differences named — load the
        #     configuration first, or duplicate it for the new build.
        geo = _plain(live.get("geometry")) or {}
        _live_build = {k: geo.get(k) for k in FREE_GEO_KEYS
                       if geo.get(k) is not None}
        _live_wind, _cc_live_fix = _live_winding_healed(live)
        _live_mats = _live_saved_materials(live)
        _live_pstates = _live_parts()
        _stored = c.get("geometry_overrides") or None
        # the configuration's MOTOR-key overrides survive a free-key adoption, and the die check reads them
        _motor_ov = _motor_key_overrides(c)
        if not _stored:
            c["geometry_overrides"] = _live_build
            _cc_old = (c.get("winding") or {}).get("n_coils_per_phase")
            c["winding"] = _live_wind
            _cc_fix = _cc_live_fix
            c["materials"] = _live_mats
            if _live_pstates:
                c["parts"] = _live_pstates
            else:
                c.pop("parts", None)
            _defined_build = True
        else:
            _diffs = []
            _free_diffs = []
            for k in FREE_GEO_KEYS:
                sv, lv = _stored.get(k), _live_build.get(k)
                try:
                    if sv is not None and lv is not None:
                        if abs(float(sv) - float(lv)) > 1e-9:
                            _free_diffs.append("%s: %s → %s" % (k, sv, lv))
                    elif sv != lv:
                        _free_diffs.append("%s: %s → %s" % (k, sv, lv))
                except (TypeError, ValueError):
                    if sv != lv:
                        _free_diffs.append("%s: %s → %s" % (k, sv, lv))
            # FREE keys (stack, wire, turns, insulation) are the
            # CONFIGURATION'S OWN parameters — it stores them, so an UNLOCKED
            # configuration must accept them being re-tuned: copy a config,
            # change the stack and the coil, save (user 2026-08-25, after the
            # third refusal: "the rest of the geometry didn't change").  The
            # refusal exists for the DIE-level cross-section below — that one
            # is the stamped lamination, shared by every configuration.
            # Adopting changes build_sig, so older results correctly flag as
            # "computed on an older build".
            if _free_diffs:
                if c.get("locked") is True:
                    _diffs.extend(_free_diffs)
                else:
                    c["geometry_overrides"] = {**_live_build, **_motor_ov}
                    _build_adopted = True
                    # A stored end-winding factor belongs to the build it was
                    # measured on: after a stack/wire change it is a different
                    # winding, and keeping the old number silently mis-scales
                    # R, copper loss and copper mass (found live 2026-08-31:
                    # the large-format machine parent's 1.144 rode a 40 mm child whose real
                    # factor is 1.72).  Drop it — absent means "derive from
                    # the geometry", which every consumer already handles.
                    if c.pop("end_winding_factor", None) is not None:
                        log.info("family: '%s/%s' stored end_winding_factor "
                                 "dropped — it was measured on the previous "
                                 "build", die, cfg)
                    log.info("family: configuration '%s/%s' adopted the live "
                             "free-key build on duty save (%s)",
                             die, cfg, "; ".join(_free_diffs))
            # Materials / connection are BUILD properties too, but unlike
            # geometry they have a legitimate edit path right here: an
            # UNLOCKED configuration is a work in progress, and the engineer
            # deliberately re-assigning its steel/magnet then saving IS the
            # update (user 2026-08-25: the refusal left no way to save a
            # material change at all).  The configuration adopts the live
            # materials/connection; its build_sig changes, so every earlier
            # result is automatically flagged "computed on an older build".
            # A LOCKED configuration stays canon — refusal as before.
            _mc_diffs = []
            _sig_before = _build_sig(_die_doc_for_sig(die), c)
            _sw = c.get("winding") or {}
            if str(_sw.get("connection") or "") != str(_live_wind.get("connection") or ""):
                _mc_diffs.append("connection: %s → %s"
                                 % (_sw.get("connection"), _live_wind.get("connection")))
            # EVERY saved material, not the three this loop used to watch
            # (fixed 2026-09-11).  `_SAVED_MATERIAL_KEYS` was widened on
            # 2026-09-09 so a liner, an enamel, a conductor or a shaft grade
            # would live in the configuration — but THIS detector was left on
            # magnet/stator/rotor, and it is the detector that decides whether
            # the configuration adopts the live map at all.  So changing the
            # slot liner produced no diff, nothing was adopted, the
            # configuration kept its three-key map, and the next activation
            # filled the unnamed liner from `_ABSENT_MATERIALS` — Nomex.  The
            # user changed it to Al2O3 four times over four days and watched it
            # come back every time ("I've saved the insulation as Al2O3
            # several times already, but it always resets back to Nomex anyway").
            _sm = c.get("materials") or {}
            _mc_contradicted = False       # a NAMED material actually changed
            for k in _SAVED_MATERIAL_KEYS:
                _sv, _lv = (_sm.get(k) or None), (_live_mats.get(k) or None)
                if _sv != _lv:
                    _mc_diffs.append("%s: %s → %s" % (k, _sv, _lv))
                    if _sv is not None:
                        _mc_contradicted = True
            # Per-part accounting is a build property on the same footing: a
            # configuration whose shaft became `reference` (frameless — the
            # customer brings the shaft) is a different product, and every
            # earlier duty's N·m/kg was billed against a mass that included it.
            # ALWAYS_INCLUDED_PARTS (the shaft) are excluded from this diff: an
            # old stored file that still says ``shaft: reference`` is not a
            # build change to flag or refuse on — it always reads as
            # ``included`` now (owner rule 2026-09-29), silently.
            from motor_ai_sim.part_states import ALWAYS_INCLUDED_PARTS as _ALWAYS_INC
            _sp = {k: v for k, v in (c.get("parts") or {}).items()
                   if k not in _ALWAYS_INC}
            for k in sorted(set(_sp) | set(_live_pstates)):
                if (_sp.get(k) or "included") != (_live_pstates.get(k) or "included"):
                    _mc_diffs.append("part %s: %s → %s"
                                     % (k, _sp.get(k) or "included",
                                        _live_pstates.get(k) or "included"))
            if _mc_diffs:
                if c.get("locked") is True:
                    _diffs.extend(_mc_diffs)
                else:
                    _cc_old = (c.get("winding") or {}).get("n_coils_per_phase")
                    c["winding"] = _live_wind
                    _cc_fix = _cc_live_fix
                    c["materials"] = _live_mats
                    if _live_pstates:
                        c["parts"] = _live_pstates
                    else:
                        c.pop("parts", None)
                    log.info("family: configuration '%s/%s' adopted the live "
                             "build properties on duty save (%s)",
                             die, cfg, "; ".join(_mc_diffs))
                    # ABSENT IS NOT CHANGED (2026-09-11).  When the only thing
                    # that moved is that the configuration started NAMING parts
                    # it never named — the case the widened detector above
                    # created on its first run — the machine is the one every
                    # earlier duty was solved on, and flagging those results
                    # "computed on an older build" is a false alarm the user has
                    # no way to clear except by re-saving work they did not
                    # change ("I didn't change anything, why do I need to
                    # resave everything again?").  So their stamps are carried forward.
                    # A material that CONTRADICTED the stored one is a real
                    # change and the flag stands, which is the whole point of it.
                    if not _mc_contradicted:
                        _n = _restamp_results(c, _sig_before,
                                              _build_sig(_die_doc_for_sig(die), c))
                        if _n:
                            log.info("family: %d stored result(s) of '%s/%s' "
                                     "re-stamped — the adopted materials only "
                                     "FILLED keys the configuration had never "
                                     "named, so the build they were computed on "
                                     "is the build it now describes", _n, die, cfg)
            # DIE-level geometry too, not only the free keys.  The hole this
            # closes (lived 2026-08-22→24): a ripple-optimized live machine
            # differed from the die in tooth/magnet SHAPE only — free keys
            # matched, the save passed, the results were recorded, and the
            # catalog quietly kept the wrong machine under an honest-looking
            # duty row.  The die snapshot is the build's identity; a duty may
            # never be saved from a machine the catalog does not describe.
            _die_diffs, _die_geo = _die_level_diffs(die, _motor_ov, geo)
            # NO IMPLICIT DIE (owner 2026-11-12).  When the ONLY die-level difference is the slot width the
            # configuration's own wire stack derives (wire width / spacing / split / liner - all stored in the
            # configuration's geometry_overrides, which it just adopted), no input of the lamination differs:
            # the result belongs to THIS configuration of THIS die.  It used to fork a derived die here.
            if _die_diffs:
                try:
                    _sh = die_shape_diffs({**_die_geo, **_motor_ov}, geo)
                except Exception:                          # noqa: BLE001 - cannot tell = keep the old verdict
                    _sh = None
                if _derived_slot_only(_sh, _die_geo):
                    log.info("family: duty save '%s/%s/%s': the live machine differs from the die only by the "
                             "pocket width its own wire stack derives (%s) - saved into this configuration, "
                             "no die is created", die, cfg, dname,
                             "; ".join(f"{x['die']} → {x['live']}" for x in _sh) or "same pocket, other stored slot_width")
                    _die_diffs = []
            _diffs.extend(_die_diffs)
            # ANOTHER LAMINATION IS ANOTHER DIE (owner 2026-10-30, after three
            # refused "Save to peak" on 'CIANO56 400_80 vadim 5': wire 7 -> 7.5
            # made the derived slot 7.74 -> 8.24, the die keeps its own wire
            # keys so its slot never follows, and the strip's only offer - a
            # new configuration of the SAME die - hit the same 409).  When the
            # die-level cross-section is all that stands between this build and
            # the save, the configuration moves to the die the machine IS
            # (reused when one exists, else minted) and the duty is saved there.
            if may_move and _diffs and len(_diffs) == len(_die_diffs):
                try:
                    moved = _move_duty_save(die, cfg, dname, geo, _live_build,
                                            _live_wind, _live_mats)
                except ImplicitDieRefused as _nd:
                    log.warning("family: duty save '%s/%s/%s' refused - it would need a new die: %s",
                                die, cfg, dname, _nd)
                    raise _new_die_refusal(_nd)
                if moved:
                    out = _upsert_duty(req.model_copy(update={
                        "die": moved["die"], "config": moved["config"]}), _w,
                        may_move=False, check_target=False)
                    out.setdefault("die", moved["die"])
                    out["transitioned"] = moved
                    return out
            if _diffs:
                raise HTTPException(409, detail=(
                    "the live machine's build differs from configuration "
                    f"'{cfg}' ({'; '.join(_diffs)}) — a duty cannot carry its "
                    "own geometry.  Load this configuration's build first, or "
                    "duplicate the configuration (or create a new one) for the "
                    "build on screen."))
    missing = [k for k in ("current_arms", "rpm", "gamma_deg")
               if getattr(d, k) is None]
    if missing:
        raise HTTPException(422, detail=(
            f"duty '{dname}' is missing {', '.join(missing)} — give the values "
            "or pass from_current=true with the Simulation tab set up"))
    if not (float(d.current_arms) > 0 and float(d.rpm) > 0):
        raise HTTPException(422, detail="current_arms and rpm must be positive")
    duties = list(c.get("duties") or [])
    _at = next((i for i, x in enumerate(duties) if x.get("name") == dname), None)
    prev = duties[_at] if _at is not None else None
    entry = {"name": dname, "mode": d.mode,
             "saved_at": datetime.now().isoformat(timespec="seconds"),
             "current_arms": round(float(d.current_arms), 3),
             "rpm": round(float(d.rpm), 1),
             "gamma_deg": round(float(d.gamma_deg), 3),
             # Fields NOT sent inherit from the previous entry: re-saving the
             # operating point must not silently erase targets or the note.
             "note": (d.note if d.note is not None
                      else (prev or {}).get("note", "") or "")}
    # the duty kind: sent -> written ("test" / "operating"; "" drops it); absent -> the previous value survives
    if d.kind is not None:
        _kind = str(d.kind).strip().lower()
        if _kind not in ("", "operating", TEST_DUTY_KIND):
            raise HTTPException(422, detail="duty kind must be 'test' (a bench-test / validation point) "
                                            "or 'operating' (an ordinary duty)")
        if _kind:
            # "operating" is written too: an explicit kind outranks the legacy ``noload_`` name rule
            entry["kind"] = _kind
    elif (prev or {}).get("kind") is not None:
        entry["kind"] = prev["kind"]
    tq = d.torque_nm if d.torque_nm is not None else (prev or {}).get("torque_nm")
    pw = d.power_kw if d.power_kw is not None else (prev or {}).get("power_kw")
    if tq is not None:
        entry["torque_nm"] = _card_number(tq)
    if pw is not None:
        entry["power_kw"] = _card_number(pw)
    # The terminal connection this duty was solved with, ON THE DUTY (user
    # 2026-09-13: "don't forget to save star or delta"): the run's
    # own summary says it; a save without a run keeps the previous value,
    # then the configuration's winding.  Read back by ▶ before anything else.
    _sd_src = getattr(d, "summary", None)
    _sd = (_sd_src.get("star_delta") if isinstance(_sd_src, dict) else None) \
        or (prev or {}).get("star_delta") or (c.get("winding") or {}).get("star_delta")
    if _sd:
        entry["star_delta"] = "delta" if str(_sd).lower().startswith("d") else "star"
    # An upsert of the operating point KEEPS a previously recorded result —
    # results die only with the duty (or when overwritten by a new record).
    if prev and prev.get("result"):
        entry["result"] = prev["result"]
        if prev.get("primary_drive"):
            entry["primary_drive"] = prev["primary_drive"]    # ... with the excitation it was recorded under
    # ── which EXCITATION this save is about ──────────────────────────────────
    # The SINE-current run is the duty's primary result and what the catalog
    # shows.  A PWM (or BLDC, or imposed-voltage) run of the SAME point is
    # remembered under `runs[<drive>]` and must NOT touch the top-level
    # snapshot — overwriting it is what made every later Run a 12-minute PWM
    # solve, because loading the duty restored the PWM settings (2026-09-02).
    # The one exception: a duty that has no primary yet takes whatever it is
    # first given, so nothing is lost on a duty that only ever ran on PWM.
    _drive = _drive_of(d.drive, d.mesh, d.summary)
    _has_primary = bool(prev and (prev.get("summary") or prev.get("mesh")))
    # a save of the SAME excitation as the duty's own primary (a rectifier duty whose only run is custom_current)
    # replaces that primary, so its headline can be refreshed; a sine primary stays the sine
    _is_primary = ((_drive == "current") or not _has_primary
                   or (_drive != "current" and _drive == _primary_drive(prev or {})))
    # THE DUTY CYCLE, before anything is written: a block naming a duty this
    # configuration does not have (a rename away, a typo) would be accepted
    # here and refused only much later, by the thermal run, with nothing on
    # screen to say why.  Validated against the duty list AS IT WILL BE — this
    # entry included, because an S3 cycle normally names its own duty.
    if d.duty_cycle is not None:
        _names = {str(x.get("name") or ""): x for x in (c.get("duties") or [])
                  if isinstance(x, dict)}
        _names[dname] = entry
        _validate_duty_cycle(d.duty_cycle, _names, duty_name=dname)
    # Complete computed state (mesh + full summary), the duty's own material
    # picks and its duty cycle ride the duty; absent in the request → the
    # previous save's copy survives, same rule as `result`.  MATERIALS and the
    # DUTY CYCLE are not excitation-specific — they are what this duty is made
    # of, and what the machine does with it — so they are written either way.
    for k in ("mesh", "summary", "materials", "thermal_settings", "duty_cycle"):
        v = getattr(d, k, None)
        if k == "thermal_settings" and v is not None and not v:
            continue                    # stated and empty: the added heat was taken off
        if v is not None and (_is_primary or k in ("materials", "thermal_settings", "duty_cycle")):
            entry[k] = dict(v)
        elif prev and prev.get(k):
            entry[k] = prev[k]
    # The build the duty was last solved on (note_duty_solved_build) survives
    # a save, unless this save brings a new primary summary — that summary's
    # own `_geoSig` is then the newest statement.
    if (prev and isinstance(prev.get("solved_on"), dict)
            and not (d.summary is not None and _is_primary)):
        entry["solved_on"] = prev["solved_on"]
    if d.duty_cycle is not None:
        if d.duty_cycle:
            # WHEN the machine's job was last redefined — the entry's own stamp,
            # so one save is one time, and the server's clock, because the
            # caller's is not the record.
            entry["duty_cycle"]["saved_at"] = entry["saved_at"]
        else:
            # An EMPTY block is the only way to say "no cycle any more": the
            # duty goes back to being the continuous point it was before.
            entry.pop("duty_cycle", None)
    # The per-excitation runs go LAST in the entry — the primary snapshot is
    # what an engineer opening this file is looking for, and it must not be
    # buried under three summaries.
    _prev_runs = dict((prev or {}).get("runs") or {})
    if _prev_runs:
        entry["runs"] = _prev_runs
    if not _cc_fix:
        # A configuration whose ONLY deviation is a stale stored n_coils_per_phase never reaches the heals above (they fire for a fresh
        # configuration or one that adopts the live winding).  Correct that ONE key here, BEFORE the run is stamped (the new run is then
        # stamped with the healed build; older stamps stay current through the alias below).  The count reaches no solved number (the
        # FEM reads n_parallel / n_series), also in a locked configuration (owner 2026-11-24): this one key only.
        _cc_fix, _cc_old, _cc_stale = _heal_stored_coil_count(die, c)
    if d.mesh is not None or d.summary is not None:
        _store_run(die, cfg, c, entry, _drive,
                   settings=d.mesh, summary=d.summary,
                   assignment_sig=d.assignment_sig)
    if d.summary is not None and _is_primary:
        from motor_ai_sim.duty_headline import set_convention
        set_convention(entry.get("result"), entry.get("summary"))
    # A key this save does not know (``duty_class`` / ``continuous_source`` of a saved continuous point, whatever a later writer
    # adds) belongs to somebody else and stays.  "This is the continuous point" is said of ONE operating point: it goes when the
    # point moves.
    _moved = prev is not None and any(entry.get(k) != prev.get(k) for k in ("mode", "current_arms", "rpm", "gamma_deg"))
    for k, v in (prev or {}).items():
        if k not in entry and k not in _DUTY_SAVE_KEYS and not (_moved and k in ("duty_class", "continuous_source")):
            entry[k] = v
    if _at is None:
        duties.append(entry)
    else:
        duties[_at] = entry      # in its place: "the first duty" is what a configuration without a named default shows
    c["duties"] = duties
    # A configuration written before `star_delta` existed names no terminal
    # connection; the live winding this duty was just solved with does.  Fill
    # it ONCE (never overwrite a stated one) so the next ▶ restores the same
    # connection the results were computed with (2026-09-13: the large-format machine peak
    # point ran in star twice because this key was missing).
    try:
        _lw_sd = (_plain(_live_cfg().get("winding")) or {}).get("star_delta")
        if _lw_sd and not (c.get("winding") or {}).get("star_delta"):
            c.setdefault("winding", {})["star_delta"] = str(_lw_sd)
            log.info("family: '%s/%s' winding.star_delta filled from the live "
                     "machine: %s", die, cfg, _lw_sd)
    except Exception:      # noqa: BLE001 — a fill-in must never fail a save
        log.debug("star_delta fill skipped", exc_info=True)
    if _cc_fix:
        _alias_count_only(_die_doc_for_sig(die), c, _cc_old)
    _save_yaml(p, c, history_note=_coil_note(_cc_fix))
    renamed = _follow_stack_name(die, cfg, c, _w) if (_defined_build or _build_adopted) else None
    if renamed:
        cfg = renamed
        c = _load_yaml(_cfg_file(die, cfg), "configuration")
    log.info("family: duty '%s/%s/%s' saved (%s, %.1f Arms @ %.0f rpm, γ=%.2f°, "
             "%s run, %s)", die, cfg, dname, d.mode, d.current_arms, d.rpm,
             d.gamma_deg, _drive,
             "primary" if _is_primary else "stored beside the primary")
    # `drive` / `primary` let the caller say WHERE the save went instead of a
    # bare tick: a PWM save that quietly left the sine numbers standing is
    # correct but indistinguishable from one that did nothing.
    return _with_slot_warning({"ok": True, "die": die, "config": cfg, "drive": _drive,
                               "primary": _is_primary, **({"renamed_to": cfg} if renamed else {}),
                               **({"coil_count_corrected": _cc_fix} if _cc_fix else {}),
                                       **({"coil_count_stale": _cc_stale} if _cc_stale else {})}, c)


@router.post("/duty_result")
@one_save_at_a_time
def record_duty_result(req: DutyResult, _w: dict = Depends(require_catalog_write)):
    """Attach a finished run's numbers to a duty.  The frontend verifies the
    run WAS at this duty's operating point before calling; this endpoint only
    validates shape and stores."""
    die = _check_name(req.die, "die")
    cfg = _check_name(req.config, "configuration")
    _require_die_write(die, _w, cfg)
    p = _cfg_file(die, cfg)
    c = _load_yaml(p, "configuration")
    found = next((x for x in (c.get("duties") or [])
                  if x.get("name") == req.duty), None)
    if found is None:
        raise HTTPException(404, detail=f"duty '{req.duty}' not found in {die}/{cfg}")
    _check_result_destination(die, cfg, req.geo_sig, "a duty result")
    # This route writes the configuration YAML directly, outside the compact
    # duty-results ledger. Apply the same status guard before either store moves.
    from motor_ai_sim import duty_results as _dr
    _bearing_refusal = _dr._bearing_loss_refuses(req.result)
    if _bearing_refusal:
        _code, _message = _bearing_refusal.split(": ", 1)
        return {"ok": False, "recorded": False,
                "not_recorded": {"code": _code, "message": _message,
                                 "bearing_node_off": _dr._bearing_node_off(req.result)}}
    res = _clean_result(req.result)
    res["recorded_at"] = datetime.now().isoformat(timespec="seconds")
    _drive = _drive_of(req.drive)
    _saved = ((found.get("runs") or {}).get(_drive) if isinstance(found.get("runs"), dict) else None) or {}
    try:
        res["build_sig"] = _stamp_for(_load_yaml(_die_file(die), "die"), c, _saved.get("summary")
                                      or (found.get("summary") if _drive == _primary_drive(found) else None))
    except HTTPException:
        pass
    # Same split as the duty save: the headline numbers the catalog row shows
    # belong to the SINE run, and a PWM/BLDC result is recorded under its own
    # excitation without disturbing them.  A duty with no result yet takes the
    # first one it is given, whatever ran it.
    if _drive == "current" or not found.get("result") or _drive == _primary_drive(found):
        found["result"] = res
        if _drive != "current":
            found["primary_drive"] = _drive           # the witness a result-only primary lacks
        else:
            found.pop("primary_drive", None)
        _primary = True
    else:
        _primary = False
    from motor_ai_sim.duty_headline import set_convention
    _own_run = (found.get("runs") or {}).get(_drive) if isinstance(found.get("runs"), dict) else None
    set_convention(res, (_own_run or {}).get("summary") or (found.get("summary") if _primary else None))
    _store_run(die, cfg, c, found, _drive, result=res,
               assignment_sig=req.assignment_sig)
    _save_yaml(p, c)
    # The per-duty store keeps a POINTER at the electromagnetic column, never a
    # copy of it (2026-09-09): the numbers above live in the configuration yaml,
    # which is the one place a catalogue answer may live, and a second copy able
    # to drift from it is worth less than nothing.  What is recorded here is
    # that the column exists, when it was saved and on which build — enough for
    # the report's Sources page to date it beside the thermal and mechanical
    # ones.
    if _primary:
        try:
            from motor_ai_sim import duty_results as _dr
            _dr.note_em_pointer(die, cfg, req.duty, res.get("recorded_at"),
                                res.get("build_sig"))
        except Exception:  # noqa: BLE001 — bookkeeping never fails a save
            log.debug("family: EM pointer not recorded for %s/%s/%s",
                      die, cfg, req.duty, exc_info=True)
    log.info("family: %s result recorded on '%s/%s/%s' (%s): %s",
             _drive, die, cfg, req.duty,
             "primary" if _primary else "beside the primary", res)
    return {"ok": True, "drive": _drive, "primary": _primary}


@router.post("/duty_run")
@one_save_at_a_time
def record_duty_run(req: DutyRunSave, _w: dict = Depends(require_catalog_write)):
    """File a finished run's WAVEFORMS under one excitation of one duty.

    The yaml keeps a description (when, on which build, with which materials,
    its settings and summary); the transient itself — ~0.7 MB of per-step
    series — goes into a gzip sidecar beside the die, because a catalog file
    an engineer cannot open in an editor stops being a catalog."""
    die = _check_name(req.die, "die")
    cfg = _check_name(req.config, "configuration")
    _require_die_write(die, _w, cfg)
    drive = _run_drive(req.drive)
    p = _cfg_file(die, cfg)
    c = _load_yaml(p, "configuration")
    entry = next((x for x in (c.get("duties") or [])
                  if x.get("name") == req.duty), None)
    if entry is None:
        raise HTTPException(404, detail=f"duty '{req.duty}' not found in {die}/{cfg}")
    _check_result_destination(die, cfg, (req.summary or {}).get("_geoSig"), "a duty run")
    if req.payload is not None:
        import json as _json
        n = len(_json.dumps(req.payload, default=str).encode("utf-8"))
        if n > _RUN_MAX_BYTES:
            raise HTTPException(413, detail=(
                f"the run payload is {n / 1e6:.1f} MB — the limit is "
                f"{_RUN_MAX_BYTES / 1e6:.0f} MB.  Drop the per-element field "
                f"arrays ({', '.join(_RUN_HEAVY_KEYS)}) before sending: no "
                "chart reads them and they are what makes a run enormous."))
    from motor_ai_sim.result_verification import assess as _assess_run
    verdict = _assess_run(req.summary, req.payload)
    if verdict["status"] == "reject" and not req.allow_unverified:
        raise HTTPException(409, detail={
            "error": "result_not_verified",
            "message": ("this run is not verified and is not saved into the duty: "
                        + "; ".join(verdict["reasons"])
                        + ".  Re-run with more gap layers, or save it deliberately with allow_unverified."),
            "verification": verdict})
    rec = _store_run(die, cfg, c, entry, drive,
                     settings=req.settings, summary=req.summary,
                     result=_clean_result(req.result) if req.result else None, assignment_sig=req.assignment_sig,
                     payload=req.payload)
    if drive == _primary_drive(entry):
        # the result was recorded before its run (the page sends it first): now the run says which convention it is on
        from motor_ai_sim.duty_headline import set_convention
        set_convention(entry.get("result"), rec.get("summary"))
    if verdict["status"] != "ok" and verdict["verified"] is False:
        rec["verification"] = verdict          # additive: shown as "not verified", never rewrites a number
    _save_yaml(p, c)
    log.info("family: %s run stored on '%s/%s/%s' -> %s",
             drive, die, cfg, req.duty, rec.get("payload_file") or "(no payload)")
    primary = drive == _primary_drive(entry)
    # The run's EM map, whatever saved it (2026-12-21): the UI filed it at solve
    # time under the loaded duty; a save by explicit routes had no loaded duty
    # and its map was lost.  Filed from this workspace's own field of THIS run
    # (matched by computed_at), only for the primary excitation, never rewriting
    # a map of the same run.  The answer says what happened.
    fields = None
    if primary:
        from motor_ai_sim import duty_fields as _df
        pl = req.payload if isinstance(req.payload, dict) else {}
        sm = req.summary if isinstance(req.summary, dict) else {}
        fields = {"em": _df.file_for_run(
            die, cfg, req.duty,
            computed_at=pl.get("computed_at") or sm.get("computed_at"),
            rpm=sm.get("rpm") if sm.get("rpm") is not None else pl.get("rpm"),
            geometry_fingerprint=pl.get("geo_fingerprint") or sm.get("geo_fingerprint"))}
    return {"ok": True, "drive": drive,
            "payload_file": rec.get("payload_file"),
            "primary": primary,
            **({"fields": fields} if fields else {})}


def _summary_with_full_mass(summary: Any, die: str, cfg: str) -> Any:
    """A STORED run summary as the Simulation tab shows it, with the FULL motor mass of its own configuration stamped on a
    COPY (owner 2026-10-20: "the full mass everywhere"): the run weighed only the EM parts + shaft tube; the holders, rings,
    bearings, screws and board of ``die`` / ``cfg`` come from ``modules.motor_mass.mass_summary``.  Nothing is written to the
    yaml; a mass hiccup returns the summary as it was."""
    if not isinstance(summary, dict):
        return summary
    from motor_ai_sim.materials import with_magnet_knee
    summary = with_magnet_knee(summary)                    # the knee a reader is shown, for a run recorded before that field
    try:
        from motor_ai_sim.modules import motor_mass as _mm
        return _mm.stamp_run_summary(dict(summary), die, cfg, dies_dir=_die_dir(die).parent)
    except Exception:                                      # noqa: BLE001 - a mass hiccup never breaks a load
        return summary


@router.get("/duty_runs/{die}/{cfg}/{duty}")
def get_duty_runs(die: str, cfg: str, duty: str,
                  authorization: str = Header(default=None)):
    """EVERY stored run of one duty, payloads and all — the single call ▶
    makes.

    One request instead of one per excitation: the Simulation panel's run
    selector then switches between sine / PWM / BLDC with no network and no
    solve at all, which is the whole point of remembering them.  Three runs of
    a 48-step transient are ~2 MB gunzipped — the same order as the duty
    payload this sits beside."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_access(die, authorization, cfg)
    d = _load_yaml(_die_file(die), "die")
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    entry = next((x for x in (c.get("duties") or [])
                  if x.get("name") == duty), None)
    if entry is None:
        raise HTTPException(404, detail=f"duty '{duty}' not found in {die}/{cfg}")
    bsigs = _build_sigs(d, c)
    bsig = bsigs[0]
    prim = _primary_drive(entry)
    from motor_ai_sim import duty_results as _dr, run_currency as _rc
    node = _dr.get(die, cfg)
    stored, closed = node.get(duty), _rc.closed_motor(node, die, cfg)
    out = []
    for drive in _RUN_DRIVES:
        r = (entry.get("runs") or {}).get(drive)
        if not isinstance(r, dict):
            continue
        rel = r.get("payload_file")
        try:
            payload = _read_run_payload(die, str(rel)) if rel else None
        except HTTPException:
            # One corrupt sidecar must not cost the user the other runs.
            log.exception("family: stored run %s/%s/%s/%s is unreadable",
                          die, cfg, duty, drive)
            payload = None
        cur = _rc.view(entry, drive, stored, _slots_of(d, c),
                       (entry.get("materials") or {}).get("slot") or (c.get("materials") or {}).get("slot")
                       or (d.get("materials") or {}).get("slot"), closed)
        out.append({
            "drive": drive, "primary": drive == prim,
            "recorded_at": r.get("recorded_at"),
            "build_sig": r.get("build_sig"),
            "assignment_sig": r.get("assignment_sig"),
            "stale": build_sig_moved(r.get("build_sig"), bsigs) or "superseded" in cur,
            **cur,
            "settings": r.get("settings") or {},
            "summary": _summary_with_full_mass(r.get("summary"), die, cfg), "result": r.get("result"),
            "payload": payload,
            **({"verification": r["verification"]} if isinstance(r.get("verification"), dict) else {}),
        })
    return {"die": die, "config": cfg, "duty": duty,
            "primary_drive": prim, "build_sig": bsig, "runs": out}


@router.get("/duty_run/{die}/{cfg}/{duty}/{drive}")
def get_duty_run(die: str, cfg: str, duty: str, drive: str,
                 authorization: str = Header(default=None)):
    """A stored run, whole: its panel settings, its summary, its recorded
    numbers and the gunzipped waveforms.  Loading this is what makes a
    twelve-minute PWM solve a click instead of a wait."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_access(die, authorization, cfg)
    drive = _run_drive(drive)
    d = _load_yaml(_die_file(die), "die")
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    entry = next((x for x in (c.get("duties") or [])
                  if x.get("name") == duty), None)
    if entry is None:
        raise HTTPException(404, detail=f"duty '{duty}' not found in {die}/{cfg}")
    r = (entry.get("runs") or {}).get(drive)
    if not isinstance(r, dict):
        raise HTTPException(404, detail=(
            f"duty '{duty}' has no stored '{drive}' run in {die}/{cfg} — load "
            "it, run the point on that source and save"))
    rel = r.get("payload_file")
    payload = _read_run_payload(die, str(rel)) if rel else None
    from motor_ai_sim import duty_results as _dr, run_currency as _rc
    node = _dr.get(die, cfg)
    cur = _rc.view(entry, drive, node.get(duty), _slots_of(d, c),
                   (entry.get("materials") or {}).get("slot") or (c.get("materials") or {}).get("slot")
                   or (d.get("materials") or {}).get("slot"), _rc.closed_motor(node, die, cfg))
    return {
        "die": die, "config": cfg, "duty": duty, "drive": drive,
        "recorded_at": r.get("recorded_at"),
        "build_sig": r.get("build_sig"), "assignment_sig": r.get("assignment_sig"),
        "stale": build_sig_moved(r.get("build_sig"), _build_sigs(d, c)) or "superseded" in cur,
        **cur,
        "settings": r.get("settings") or {},
        "summary": _summary_with_full_mass(r.get("summary"), die, cfg), "result": r.get("result"),
        # None = the description outlived its sidecar (deleted by hand): the
        # settings still restore, the charts stay empty and say why.
        "payload": payload,
    }


class DutyDuplicate(BaseModel):
    name: str


@router.post("/duty/{die}/{cfg}/{duty}/duplicate")
@one_save_at_a_time
def duplicate_duty(die: str, cfg: str, duty: str, req: DutyDuplicate,
                   _w: dict = Depends(require_catalog_write)):
    """Copy a duty VERBATIM under a new name — operating point, targets, note
    AND the recorded result all ride along (the house rule: a duplicate is a
    full copy, no empty cells).  A duty carries no geometry, so within one
    configuration the copy is exactly as valid as the original; only the
    saved_at stamp is fresh, marking when the copy was made."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    new = _delookalike_duty_name(str(req.name or "").strip())
    if not new:
        raise HTTPException(422, detail="give the copy a name")
    p = _cfg_file(die, cfg)
    c = _load_yaml(p, "configuration")
    duties = c.get("duties") or []
    src = next((x for x in duties if x.get("name") == duty), None)
    if src is None:
        raise HTTPException(404, detail=f"duty '{duty}' not found in {die}/{cfg}")
    if any(x.get("name") == new for x in duties):
        raise HTTPException(409, detail=f"duty '{new}' already exists in "
                                        f"{die}/{cfg} — pick another name")
    import copy as _copy
    entry = _copy.deepcopy(src)
    entry["name"] = new
    entry["saved_at"] = datetime.now().isoformat(timespec="seconds")
    # A full copy means the STORED RUNS too — their sidecars are copied under
    # the new duty's own file names, so deleting either duty later cannot take
    # the other one's PWM result with it.
    _move_duty_runs(die, entry, cfg, new, copy=True)
    duties.append(entry)
    c["duties"] = duties
    _save_yaml(p, c)
    log.info("family: duty '%s/%s/%s' duplicated as '%s' (result %s, %d stored run(s))",
             die, cfg, duty, new, "copied" if entry.get("result") else "empty",
             len(entry.get("runs") or {}))
    return {"ok": True, "duty": new,
            "result_copied": bool(entry.get("result")),
            "runs_copied": sorted((entry.get("runs") or {}).keys())}


class ContinuousPointSave(BaseModel):
    #: the new duty's name; default ``rated`` when the source is short-time
    name: Optional[str] = None
    #: what the SOURCE duty is renamed to when the new one takes its name;
    #: default ``<source>_short_time``
    rename_source_to: Optional[str] = None


@router.post("/duty/{die}/{cfg}/{duty}/save_continuous_point")
@one_save_at_a_time
def save_continuous_point(die: str, cfg: str, duty: str,
                          req: Optional[ContinuousPointSave] = None,
                          _w: dict = Depends(require_catalog_write)):
    """Save the CONTINUOUS POINT a coupled run found for ``duty`` (owner
    2026-10-19) as a duty of its own: the point's speed and current, the
    source duty's load angle, mode, connection, materials and mesh — the
    machine and the cooling it was found under are the source's.

    The web asks the user first (a dialog names both the new duty and, when
    the new one takes the source's name, what the source becomes) — nothing
    here changes silently: the source is renamed, never overwritten, and its
    stored results move with it.  Refused when the source has no continuous
    point, when that point was a network estimate the real pass did NOT
    confirm, or when a name is taken.
    """
    from motor_ai_sim import duty_class as _dcl
    from motor_ai_sim import duty_results as _dr
    die = _check_name(die, "die")
    cfg = _check_name(cfg, "configuration")
    duty = _check_name(duty, "duty")
    _require_die_write(die, _w, cfg)
    req = req or ContinuousPointSave()
    p = _cfg_file(die, cfg)
    c = _load_yaml(p, "configuration")
    src = next((x for x in (c.get("duties") or [])
                if isinstance(x, dict) and x.get("name") == duty), None)
    if src is None:
        raise HTTPException(404, detail=f"duty '{duty}' not found")
    rec = (_dr.get(die, cfg).get(duty) or {}).get("coupled") or {}
    cr = rec.get("continuous_rating") if isinstance(rec, dict) else None
    cp = (cr or {}).get("continuous_point") if isinstance(cr, dict) else None
    if not isinstance(cp, dict) or not cp.get("feasible") \
            or not _ttl_num(cp.get("rpm")) or not _ttl_num(cp.get("I_cont_A_rms")):
        raise HTTPException(409, detail=(
            f"duty '{duty}' has no continuous point — run it coupled with "
            "'continuous' first"))
    if cp.get("verified") is False:
        raise HTTPException(409, detail=(
            "the continuous point was NOT confirmed by its real pass ("
            + str(cp.get("note") or "see the S1 line") + ") — it is not saved "
            "as a duty"))
    cls = _dcl.classify(src, rec)
    src_short = bool(cls and cls.get("duty_class") == _dcl.SHORT_TIME)
    new_name = _check_name((req.name or "").strip()
                           or (duty if src_short else duty + "_continuous"),
                           "duty")
    names = {str(x.get("name")) for x in (c.get("duties") or [])
             if isinstance(x, dict)}
    renamed_to = None
    if new_name == duty:
        renamed_to = _check_name((req.rename_source_to or "").strip()
                                 or duty + _dcl.SHORT_TIME_SUFFIX, "duty")
        if renamed_to in names:
            raise HTTPException(409, detail=(
                f"'{renamed_to}' already exists — pick another name for the "
                f"short-time duty"))
        rename_duty(die, cfg, duty, DutyDuplicate(name=renamed_to), _w)
        c = _load_yaml(p, "configuration")
        names = {str(x.get("name")) for x in (c.get("duties") or [])
                 if isinstance(x, dict)}
        src = next(x for x in c["duties"] if x.get("name") == renamed_to)
    elif new_name in names:
        raise HTTPException(409, detail=f"duty '{new_name}' already exists")
    power = cp.get("power") if isinstance(cp.get("power"), dict) else {}
    p_shaft = next((v for v in (_ttl_num(power.get(k)) for k in ("P_shaft_W", "P_rotor_W", "P_mech_W")) if v), None)
    from motor_ai_sim.duty_headline import rating_torque
    t_em = rating_torque(cp, src, rec)
    entry = {
        "name": new_name, "mode": src.get("mode", "motor"),
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "current_arms": round(float(cp["I_cont_A_rms"]), 3),
        "rpm": round(float(cp["rpm"]), 1),
        "gamma_deg": round(float(src.get("gamma_deg") or 0.0), 3),
        "duty_class": _dcl.CONTINUOUS,
        "note": ("continuous point of '%s' (%s): %s"
                 % (duty, "FEM-verified" if cp.get("verified") is True
                    else "network estimate",
                    str(cr.get("cooling_label") or "its saved cooling"))),
        "continuous_source": {
            "duty": renamed_to or duty, "verified": cp.get("verified"),
            "limiting_part": cp.get("limiting_part"),
            "basis": cp.get("basis"), "cooling": cr.get("cooling"),
            "computed_at": rec.get("computed_at")},
    }
    if t_em is not None:
        entry["torque_nm"] = _card_number(abs(t_em))
    if p_shaft is not None:
        entry["power_kw"] = _card_number(abs(p_shaft) / 1000.0)
    for k in ("star_delta", "materials", "mesh"):
        if src.get(k):
            entry[k] = src[k]
    c["duties"] = list(c.get("duties") or []) + [entry]
    _save_yaml(p, c)
    log.info("family: continuous point of '%s/%s/%s' saved as duty '%s' "
             "(%.1f A rms @ %.0f rpm)%s", die, cfg, duty, new_name,
             entry["current_arms"], entry["rpm"],
             (" — the source is now '%s'" % renamed_to) if renamed_to else "")
    return {"ok": True, "duty": new_name, "renamed_source_to": renamed_to,
            "entry": {k: entry[k] for k in ("name", "current_arms", "rpm",
                                            "gamma_deg", "duty_class")}}


@router.patch("/duty/{die}/{cfg}/{duty}")
@one_save_at_a_time
def rename_duty(die: str, cfg: str, duty: str, req: DutyDuplicate,
                _w: dict = Depends(require_catalog_write)):
    """Rename a duty in place — everything else (operating point, targets,
    note, recorded result) stays untouched.  Born of a live typo ('peal' for
    'peak'): a name slip must be a two-click fix, not delete-and-redo that
    would throw the recorded result away."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    new = _delookalike_duty_name(str(req.name or "").strip())
    if not new:
        raise HTTPException(422, detail="give the duty a name")
    p = _cfg_file(die, cfg)
    c = _load_yaml(p, "configuration")
    duties = c.get("duties") or []
    src = next((x for x in duties if x.get("name") == duty), None)
    if src is None:
        raise HTTPException(404, detail=f"duty '{duty}' not found in {die}/{cfg}")
    if new != duty and any(x.get("name") == new for x in duties):
        raise HTTPException(409, detail=f"duty '{new}' already exists in "
                                        f"{die}/{cfg} — pick another name")
    # The sidecar file names are derived from the duty name — move them with it
    # (a rename that orphaned the PWM payload would be a silent data loss).
    _move_duty_runs(die, src, cfg, new, copy=False)
    src["name"] = new
    if c.get("default_duty") == duty:
        c["default_duty"] = new
    # Every duty cycle that NAMED this duty follows the rename — its own, and
    # any other duty resting at it.  A cycle left pointing at a name that no
    # longer exists would be refused on the next save with a message about a
    # duty the user never touched, which is the silent-data-loss shape a rename
    # is supposed to be free of (the same reason the run sidecars move above).
    _n = _repoint_duty_cycles(duties, duty, new)
    if _n:
        log.info("family: %d duty-cycle reference(s) re-pointed from '%s' to "
                 "'%s' in %s/%s", _n, duty, new, die, cfg)
    _save_yaml(p, c)
    # the active context may point at this duty by its old name
    ctx = _read_ctx() or {}
    if (ctx.get("die") == die and ctx.get("config") == cfg
            and ctx.get("duty") == duty):
        import json as _json
        ctx["duty"] = new
        _write_ctx(_json.dumps(ctx), encoding="utf-8")
    # …AND SO DO THE DUTY'S ANSWERS (2026-09-16).  Both stores address a duty
    # by its NAME — `duty_results` by the key itself, `duty_fields` by the
    # folder the name hashes to — and this route moved neither, so a rename
    # silently orphaned every thermal, mechanical, coupled and duty-cycle row
    # and all four stored maps.  Found on large reference die, where
    # 'rated 0.5x9 mm' → 'rated 1x9 mm' carried the two run payloads and left
    # the results keyed under the old name and the em / thermal / rotor_stress
    # / modes npz in the old duty's folder: the next report would have printed
    # "not solved for this duty" over solves that were still on disk.
    n_res = n_fields = 0
    if new != duty:
        try:
            from motor_ai_sim import duty_results as _dr
            n_res = int(bool(_dr.rename(die, cfg, duty, new)))
        except Exception:  # noqa: BLE001 — bookkeeping never fails a rename
            log.debug("family: per-duty results not carried for %s/%s/%s",
                      die, cfg, duty, exc_info=True)
        try:
            from motor_ai_sim import duty_fields as _df
            n_fields = _df.rename(die, cfg, duty, new)
        except Exception:  # noqa: BLE001 — bookkeeping never fails a rename
            log.debug("family: per-duty fields not carried for %s/%s/%s",
                      die, cfg, duty, exc_info=True)
    log.info("family: duty '%s/%s/%s' renamed to '%s' (%d result row(s), "
             "%d stored field file(s) carried)", die, cfg, duty, new,
             n_res, n_fields)
    return {"ok": True, "duty": new, "results_carried": bool(n_res),
            "fields_carried": n_fields}


@router.delete("/duty/{die}/{cfg}/{duty}")
@one_save_at_a_time
def delete_duty(die: str, cfg: str, duty: str, _w: dict = Depends(require_catalog_write)):
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    p = _cfg_file(die, cfg)
    c = _load_yaml(p, "configuration")
    before = c.get("duties") or []
    after = [x for x in before if x.get("name") != duty]
    if len(after) == len(before):
        raise HTTPException(404, detail=f"duty '{duty}' not found in {die}/{cfg}")
    # Its stored runs go with it — an orphan sidecar nothing references is
    # dead weight in a folder the user has to be able to reason about.
    n_runs = sum(_delete_duty_runs(die, x) for x in before
                 if x.get("name") == duty)
    c["duties"] = after
    _save_yaml(p, c)
    # …and so do its stored thermal / mechanical / coupled summaries: a duty
    # that no longer exists must not keep a column in the next report, and a
    # duty later re-created under the same name is a NEW operating point, not
    # the old one's results (2026-09-09).
    try:
        from motor_ai_sim import duty_results as _dr
        _dr.forget(die, cfg, duty)
    except Exception:  # noqa: BLE001 — bookkeeping never fails a delete
        log.debug("family: per-duty results not cleared for %s/%s/%s",
                  die, cfg, duty, exc_info=True)
    # …and its stored FIELDS (2026-09-09): a duty's maps are ~1 MB of npz under
    # `runs/<cfg>/<duty>/fields/`, and a folder of maps nothing references any
    # more is exactly the graveyard the size discipline in `duty_fields` exists
    # to prevent.
    n_fields = 0
    try:
        from motor_ai_sim import duty_fields as _df
        n_fields = _df.drop(die, cfg, duty)
    except Exception:  # noqa: BLE001 — bookkeeping never fails a delete
        log.debug("family: per-duty fields not cleared for %s/%s/%s",
                  die, cfg, duty, exc_info=True)
    log.warning("family: duty '%s/%s/%s' deleted (%d stored run file(s), "
                "%d stored field file(s) removed)", die, cfg, duty,
                n_runs, n_fields)
    return {"ok": True, "runs_deleted": n_runs, "fields_deleted": n_fields}


# ── locks & the active family context ────────────────────────────────────────
# WHICH die/configuration the live machine currently is — written when a duty
# is loaded, read by the geometry route to enforce the locks.  A sidecar file,
# not motor_config.yaml, so this layer still never rewrites the live config.
# Per WORKSPACE since Stage 1 (with none set: the folder it always was).  The
# name stays readable for the completeness test and for the two modules that
# monkeypatch it.
def _ctx_file() -> Path:
    _ov = globals().get("_CTX_FILE")
    if _ov is not None:
        return Path(str(_ov))
    from motor_ai_sim.workspace import root as _ws_root
    return _ws_root() / ".family_context.json"


def _write_ctx(text: str, encoding: str = "utf-8") -> None:
    """The loaded motor, written whole: a page that read during a plain write found half a file, that is "no motor loaded"."""
    p = _ctx_file()
    tmp = p.with_name(f"{p.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding=encoding)
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def __getattr__(name):
    _r = {"_DIES_DIR": _dies_dir, "_CTX_FILE": _ctx_file}.get(name)
    if _r is None:
        raise AttributeError(name)
    return _r()


def _read_ctx() -> Optional[dict]:
    try:
        import json
        d = json.loads(_ctx_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("die") else None
    except Exception:
        return None


def take_material_target(part: str) -> Optional[Path]:
    """The configuration file of the take layer that a material assignment of THIS request belongs to, or ``None`` (no take, or nothing loaded inside its cover).

    ``PATCH /api/materials`` changes the caller's live machine only.  A holder working in a take loaded that machine from one configuration of the taken die, and the
    assignment is a property of THAT configuration (a duty save from the live machine would adopt it, one that is not "from current" does not): so the same request
    writes it into the layer's file, the promote carries it, and the report shows it as a ``configuration`` key line.  A locked configuration is canon: 409, nothing written."""
    from motor_ai_sim import takes as _tk
    take = _tk.take_of_request()
    if not take or part not in _SAVED_MATERIAL_KEYS:
        return None
    ctx = _read_ctx() or {}
    die, cfg = str(take.get("die") or ""), str(ctx.get("config") or "")
    if not die or str(ctx.get("die") or "") != die or not cfg or not _tk.covers(take, die, cfg):
        return None
    p = _cfg_file(die, cfg)
    if not p.is_file():
        return None
    if _load_yaml(p, "configuration").get("locked") is True:
        raise HTTPException(409, detail={"code": "config_locked", "message": f"configuration '{die}/{cfg}' is locked: the material is not changed (unlock it inside the take first)"})
    return p


@one_save_at_a_time
def take_write_material(p: Path, part: str, material: str) -> dict:
    """Write one material assignment into the configuration file ``take_material_target`` found; ``{die, config, part, before, after}``."""
    c = _load_yaml(p, "configuration")
    mats = dict(c.get("materials") or {})
    before = mats.get(part)
    mats[part] = material
    c["materials"] = mats
    _save_yaml(p, c)
    log.info("family: take layer '%s' material %s: %s -> %s", p.stem, part, before, material)
    return {"die": p.parent.name, "config": p.stem, "part": part, "before": before, "after": material}


def release_context(reason: str, by: Optional[str] = None) -> Optional[str]:
    """No die is active any more.  ONE writer for the released state — used by
    /deactivate (Compare, My motors), the die identity guard (a foreign machine
    reached the geometry save) and the preset/classic-catalog load — so the
    header strip and every context reader see the same story: which die was
    released and why.  Returns the die that was active, or None."""
    ctx = _read_ctx() or {}
    import json as _json
    _write_ctx(_json.dumps({
        "die": None, "config": None, "duty": None,
        "released_from": ctx.get("die"),
        # WHICH configuration and duty were loaded, so the released strip can
        # offer "discard and reload ▶ die / config / duty" and "save as new
        # configuration of <die>" instead of a bare "press ▶ in Motors".
        "released_config": ctx.get("config"),
        "released_duty": ctx.get("duty"),
        "reason": reason,
        # WHO released it (the caller's account), so the strip can say that
        # another session did it and not the person looking at the screen.
        "by": by or None,
        "at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    log.info("family: context released (%s) — was '%s/%s'",
             reason, ctx.get("die"), ctx.get("config"))
    return ctx.get("die")


def _read_released() -> Optional[dict]:
    """The raw released record, or None when the file is absent, unreadable,
    names no released die, or a die is active."""
    try:
        import json as _json
        raw = _json.loads(_ctx_file().read_text(encoding="utf-8"))
    except Exception:            # noqa: BLE001 — no file, no story
        return None
    if not isinstance(raw, dict) or raw.get("die") or not raw.get("released_from"):
        return None
    return raw


def _same_value(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool) or not (
            isinstance(a, (int, float)) and isinstance(b, (int, float))):
        return a == b
    return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)), abs(float(b)))


def _live_matches_config(die_geo: dict, cfg: Optional[str], die: str, live_geo: dict) -> Optional[bool]:
    """True when every scalar geometry key of the stored configuration (the
    die's geometry with the configuration's overrides on top) has the same
    value on the live machine; None when the configuration cannot be read.
    Keys the live machine does not carry are not a difference."""
    if not cfg:
        return None
    try:
        c = _load_yaml(_cfg_file(die, str(cfg)), "configuration")
    except HTTPException:
        return None
    stored = dict(die_geo)
    stored.update(c.get("geometry_overrides") or {})
    for k, v in stored.items():
        if isinstance(v, (dict, list)) or k not in live_geo or k in OPTIONAL_DIE_KEYS:
            continue
        if not _same_value(v, live_geo[k]):
            return False
    # the optional die keys are compared on the union: a key only the live machine carries (a flat magnet) IS a difference
    if optional_die_diffs(stored, live_geo):
        return False
    return True


def released_state() -> Optional[dict]:
    """What the strip needs to turn a released context into OFFERS instead of
    a dead end: which die/configuration/duty was released, why, and how the
    LIVE machine differs from that die on the identity keys.

    ``live_is_die`` True means the live machine is that lamination again (the
    user reverted the edit, or a shape-only change released nothing) — the
    offers are then "re-attach" / "save as new configuration"; False means
    the lamination changed and the way to keep the work is "save as NEW die".
    A configuration / duty the record does not name is filled in when the die
    has exactly one, so the record written before this existed (the owner's
    2026-09-20 12:47 file) still yields a reload offer."""
    raw = _read_released()
    if not raw:
        return None
    die = str(raw.get("released_from") or "")
    out: Dict[str, Any] = {
        "released_from": die,
        "released_config": raw.get("released_config"),
        "released_duty": raw.get("released_duty"),
        "reason": raw.get("reason"), "at": raw.get("at"), "by": raw.get("by"),
        "live_matches_config": None,
        "die_keys": list(DIE_IDENTITY_KEYS),
        "die_exists": False, "die_diffs": [], "live_is_die": None,
        "live_topology": None,
    }
    try:
        d = _load_yaml(_die_file(die), "die")
    except HTTPException:
        return out                          # the die is gone — nothing to diff
    out["die_exists"] = True
    # Fill config/duty from a die with a single configuration / single duty.
    try:
        if not out["released_config"]:
            _cfgs = [p.stem for p in _die_dir(die).glob("*.yaml")
                     if p.name != "die.yaml"]
            if len(_cfgs) == 1:
                out["released_config"] = _cfgs[0]
        if out["released_config"] and not out["released_duty"]:
            _c = _load_yaml(_cfg_file(die, str(out["released_config"])),
                            "configuration")
            _duties = [x.get("name") for x in (_c.get("duties") or [])
                       if isinstance(x, dict) and x.get("name")]
            if len(_duties) == 1:
                out["released_duty"] = _duties[0]
    except Exception:            # noqa: BLE001 — a fill-in never fails the strip
        log.debug("released_state: config/duty fill skipped", exc_info=True)
    try:
        geo = _plain(_live_cfg().get("geometry")) or {}
    except Exception:            # noqa: BLE001 — no live config, no diff
        return out
    diffs = die_identity_diffs(d.get("geometry") or {}, geo)
    out["die_diffs"] = diffs
    out["live_is_die"] = not diffs
    out["live_matches_config"] = _live_matches_config(
        d.get("geometry") or {}, out.get("released_config"), die, geo) if not diffs else False
    try:
        _ns = float(geo.get("num_seg") or 0)
        _sl = geo.get("num_slots") or (_ns * float(geo.get("num_slots_per_segment") or 0))
        _po = geo.get("num_poles") or (_ns * float(geo.get("num_poles_per_segment") or 0))
        out["live_topology"] = {
            "stator_diameter": geo.get("stator_diameter"),
            "slots": int(round(float(_sl))) if _sl else None,
            "poles": int(round(float(_po))) if _po else None,
            "motor_length": geo.get("motor_length"),
        }
    except (TypeError, ValueError):
        pass
    return out


# ── automatic die transition (owner's rule, 2026-09-20) ──────────────────────
# "if we change the geometry — whichever one — of the loaded die, we move
# the whole configuration to the new diameter or new pole count without any
# breaks, and save it" — a die-defining edit on the ACTIVE die must
# never dead-end the context (the 12:47 incident this whole module chases).
# Replaces the identity guard's `release_context` call: the live machine
# becomes a foreign lamination → find (or mint) the die THIS lamination is and
# move the active configuration/duty into it, in the same request.  The
# source die is never written by any of this.


def _unique_name(exists, base: str) -> str:
    """``base``, or ``"<base> 2"``, ``"<base> 3"``, … — the first one
    ``exists`` says is free.  One collision rule for die names and, within a
    die, configuration names."""
    if not exists(base):
        return base
    i = 2
    while exists(f"{base} {i}"):
        i += 1
    return f"{base} {i}"


def _die_name_taken(name: str) -> bool:
    return (_die_file(name).exists()
            or (_ws_layering() and _ws_resolve_die_dir(name) is not None))


def _unique_die_name(base: str) -> str:
    return _unique_name(_die_name_taken, base)


def _acting_account(authorization: Optional[str] = None) -> tuple:
    """``(profile name, account id)`` of whoever is creating something right now -
    the pair the naming rule (``die_names.user_suffix``) turns into a short suffix.

    The caller bound for this request, else the one the header names; an
    unconfigured local install is the ``admin`` account."""
    ident = ""
    try:
        who = _WS.caller()
        if not isinstance(who, dict):
            from motor_ai_sim import motor_access as _ma
            if authorization is None and _ma._REQ_AUTH.get() is not _ma._UNBOUND:
                authorization = _ma._REQ_AUTH.get()
            who = _auth.caller_identity(authorization)
        ident = str(who.get("id") or "")
    except Exception:                                       # noqa: BLE001
        ident = ""
    name = ""
    if "@" in ident:
        try:
            from motor_ai_sim import users as _users
            name = str((_users.get_user(ident) or {}).get("name") or "")
        except Exception:                                   # noqa: BLE001
            name = ""
    return name, ident


def _default_die_name(source: Optional[str], authorization: Optional[str] = None) -> str:
    """The proposed name of a new variant of ``source``: ``<family base> <user suffix> <n>``
    (owner decision 2026-10-26, ``motor_ai_sim.die_names``)."""
    from motor_ai_sim import die_names as _dn
    name, ident = _acting_account(authorization)
    return _dn.suggest(str(source or ""), name, ident, _die_name_taken)


def _account_variant(requested: str, suffix: str, hidden) -> str:
    """``requested`` under the die-naming rule of 2026-10-26: ``"fast"`` -> ``"fast vadim"``, ``"fast vadim"`` stays, and the
    next free number when ``hidden`` claims the name."""
    from motor_ai_sim import die_names as _dn
    tagged = re.fullmatch(rf"(.*\S) {re.escape(suffix)}(?: \d+)?", requested, re.IGNORECASE)
    if tagged and not hidden(requested):
        return requested
    return _dn.variant_name(tagged.group(1) if tagged else requested, suffix, hidden)


def _die_hidden_from(acc: dict, name: str) -> bool:
    """Does the caller's catalog resolve ``name`` to a die the caller may not see?"""
    d = _ws_resolve_die_dir(name)
    return d is not None and _classify_die_dir(Path(str(d)))[0] == _WS.LAYER_SHARED and not may_see_die(acc, name)


def _caller_die_name(requested: str, authorization: Optional[str] = None) -> str:
    """The name a new die is saved under for this caller.

    A die is identified by its name across the catalog (grants, projects, stored results), so an account's own die must never
    take the name of a catalog die the account cannot see, and refusing that name would say the die exists.  So a non-admin's
    new die always carries the account's suffix, the rule ``_caller_config_name`` follows: ``"fast"`` -> ``"fast vadim"``.
    ALWAYS, not only on a clash: an answer that changed only for a taken name would tell the caller the name is taken.

    A name the caller CAN see stays as asked, and the route answers "already exists" as it always did: that is the duplicate
    check of the dialogs.  An admin, who sees every name, names a die exactly."""
    acc = catalog_access(authorization)
    if not _ws_layering() or acc.get("is_admin"):
        return requested
    if _ws_resolve_die_dir(requested) is not None and not _die_hidden_from(acc, requested):
        return requested
    from motor_ai_sim import die_names as _dn
    profile, ident = _acting_account(authorization)
    return _account_variant(requested, _dn.user_suffix(profile, ident), lambda n: _die_hidden_from(acc, n))


def _active_die_name() -> str:
    """The die the editor works on (the released one when the context is released), else ''."""
    try:
        c = _read_ctx() or _read_released() or {}
        return str(c.get("die") or c.get("released_from") or "")
    except Exception:                                       # noqa: BLE001
        return ""


@router.get("/die_name")
def suggest_die_name(source: Optional[str] = None, authorization: str = Header(default=None)):
    """The name the New / Duplicate / Save-as-new dialogs open with (editable there):
    ``<family base of source> <your suffix> <n>``.  ``source`` defaults to the active die."""
    from motor_ai_sim import die_names as _dn
    src = (source or "").strip() or _active_die_name()
    name, ident = _acting_account(authorization)
    return {"name": _default_die_name(src, authorization), "base": _dn.family_base(src),
            "suffix": _dn.user_suffix(name, ident)}


def _unique_config_name(die: str, base: str) -> str:
    return _unique_name(lambda n: _cfg_file(die, n).exists(), base)


def _caller_config_name(die: str, requested: str, authorization: Optional[str] = None) -> str:
    """The name a new configuration of ``die`` is saved under for this caller.

    A die that is also in a catalog layer can hold configurations the caller may not see, and its stores are keyed by name.
    So a non-admin's own variant of such a die always carries the account's suffix, the die-naming rule of 2026-10-26:
    ``"fast"`` -> ``"fast vadim"``, ``"fast vadim"`` stays.  ALWAYS, not only on a clash: an answer that changed only for a
    taken name would tell the caller the name is taken.  A die wholly the caller's own has nothing behind it and keeps the
    requested name, and so does an admin, whose writes land in the catalog and who sees every name in it."""
    # INSIDE A TAKE of this die the holder names the configuration as it will be in the catalogue: the take layer holds a copy of the WHOLE die (every name the
    # catalogue has is there, so a clash is refused), and the promotion writes into the shared die, where a suffix that guards against configurations the caller
    # cannot see has no job (2026-12-11, US · ferrite: "L65" became "L65 agent" and the take could not rename it).
    from motor_ai_sim import takes as _tk
    _t = _tk.take_of_request()
    if _t is not None and str(_t.get("die")) == str(die) and _die_in_take(die):
        return requested
    acc = catalog_access(authorization)
    src = _src_die_dir(die) if _ws_layering() and not acc.get("is_admin") else None
    if src is None:
        return requested
    src = Path(str(src))
    layer = _classify_die_dir(src)[0]
    if layer == _WS.LAYER_PUBLISHED and src.parent.name == _WS.workspace().id:
        return requested                                    # the caller's own publication
    from motor_ai_sim import die_names as _dn
    profile, ident = _acting_account(authorization)
    suffix = _dn.user_suffix(profile, ident)
    hidden = {f.stem.casefold() for f in src.glob("*.yaml")
              if f.name != "die.yaml" and not may_see_config_file(acc, die, f.stem, f, layer=layer)}
    return _account_variant(requested, suffix, lambda n: n.casefold() in hidden)


def _die_transition_name(source_die: str, die_geo: dict, live_geo: dict,
                         diffs: list) -> str:
    """The auto-transition's target name, before the collision number.

    Owner decision 2026-10-26: "normal names, just add the user's suffix" - the new
    die is ``<family base of the source> <your suffix>`` ("CIANO14 50 edited" ->
    "CIANO14 50 vadim"); the diameter, the slots/poles and free words are NOT in
    the name (they are visible in the parameters).  The collision number
    (``_unique_die_name``: "... vadim 2") is added by the caller.  The geometry
    arguments are kept for the signature the callers and tests know.  Pure given
    the acting account - pinned by tests."""
    from motor_ai_sim import die_names as _dn
    name, ident = _acting_account()
    return f"{_dn.family_base(str(source_die)) or 'Motor'} {_dn.user_suffix(name, ident)}"


def _matching_die(live_geo: dict, exclude: str) -> Optional[str]:
    """The name of an existing die IN THE CALLER'S OWN WORKSPACE whose
    identity (``DIE_IDENTITY_KEYS``) already matches ``live_geo``, other than
    ``exclude`` (the die that was just left) — the transition REUSES it
    instead of minting a copy.  Published/shared dies are never a reuse
    target: "an existing die of the user", not of the catalog."""
    for e in _iter_die_entries():
        name = str(e["name"])
        if name == exclude:
            continue
        if _ws_layering() and e.get("layer") != _WS.LAYER_WORKSPACE:
            continue
        try:
            dd = _load_yaml(Path(str(e["dir"])) / "die.yaml", "die")
        except HTTPException:
            continue
        if not die_identity_diffs(dd.get("geometry") or {}, live_geo):
            return name
    return None


def _repick_config_winding(c: dict, geo: Optional[dict], where: str,
                           die_doc: Optional[dict] = None) -> Optional[str]:
    """Make configuration ``c``'s winding connection valid for ``geo``'s slot
    count, IN PLACE.  Returns the one-line note when it was re-picked (logged),
    None when it was already valid or there is no winding block.

    A die grown from 24 slots to 48 or 60 (or copied, or derived) used to carry
    the source machine's ``2S`` along: a connection that factors neither 8 nor
    10 coils per phase.  ``winding.repick_connection`` keeps the parallel-path
    count when it still divides the new coils per phase (the ampere-turns the
    duties were run with), else takes the all-series option."""
    w = c.get("winding")
    if not isinstance(w, dict) or not w:
        return None
    from motor_ai_sim.winding import repick_connection, slot_pole_counts
    fixed, note = repick_connection(w, slot_pole_counts(geo or {})[0])
    if note:
        c["winding"] = fixed
        _alias_count_only(die_doc or {"geometry": dict(geo or {})}, c, w.get("n_coils_per_phase"))
        log.warning("family: %s: %s", where, note)
    elif fixed != w:
        # same machine, label normalised (a two-set winding's per-set "4S" is
        # 4S-2P): no re-pick to announce, but the payload must carry a label
        # PATCH /api/winding/config accepts
        c["winding"] = fixed
        _alias_count_only(die_doc or {"geometry": dict(geo or {})}, c, w.get("n_coils_per_phase"))
        log.info("family: %s: winding block normalised (connection label %r -> %r, n_coils_per_phase %r -> %r)",
                 where, w.get("connection"), fixed.get("connection"),
                 w.get("n_coils_per_phase"), fixed.get("n_coils_per_phase"))
    return note


def _repick_die_windings(die: str, *, skip_locked: bool = False) -> list:
    """``_repick_config_winding`` over every configuration of ``die`` against
    the die's own geometry; the notes it wrote."""
    notes = []
    try:
        d = _load_yaml(_die_file(die), "die")
    except Exception:   # noqa: BLE001
        return notes
    geo = dict(d.get("geometry") or {})
    for pth in sorted(_die_dir(die).glob("*.yaml")):
        if pth.name == "die.yaml":
            continue
        try:
            c = _load_yaml(pth, "configuration")
        except Exception:   # noqa: BLE001
            continue
        if skip_locked and c.get("locked") is True:
            continue
        n = _repick_config_winding(c, geo, f"'{die}/{pth.stem}'", d)
        if n:
            _save_yaml(pth, c)
            notes.append(f"{pth.stem}: {n}")
    return notes


def _copy_die_documents(src_die: str, dst_die: str) -> list:
    """Copy a WHOLE die's documents — die.yaml plus every configuration with
    its duties, materials, parts and notes — into a brand-new WORKSPACE
    folder, run sidecars included.  ``duplicate_die``'s own body (kept
    separate so that route's HTTP concerns — auth, 404/409 — never leak into
    this internal helper).  The copy starts UNLOCKED: it is not the stamp
    ``src_die`` names any more.  Returns the copied configuration names."""
    src_dir = _die_dir(src_die)
    dst_dir = _dies_dir() / dst_die
    dst_dir.mkdir(parents=True, exist_ok=True)
    d = _load_yaml(src_dir / "die.yaml", "die")
    d["name"] = dst_die
    d["locked"] = False
    d["created"] = datetime.now().isoformat(timespec="seconds")
    _save_yaml(dst_dir / "die.yaml", d)
    cfgs = []
    for p in sorted(src_dir.glob("*.yaml")):
        if p.name == "die.yaml":
            continue
        c = _load_yaml(p, "configuration")
        c["die"] = dst_die
        _save_yaml(dst_dir / p.name, c)
        cfgs.append(p.stem)
    if (src_dir / "runs").is_dir():
        import shutil as _sh
        _sh.copytree(src_dir / "runs", dst_dir / "runs", dirs_exist_ok=True)
    return cfgs


class ImplicitDieRefused(Exception):
    """A transition would have MINTED a die nobody asked for (owner 2026-11-12: "do not create a new die
    without explicitly saving it").  Raised before anything is written; the callers turn it into a
    refusal (duty save: 409 ``new_die_requires_explicit_save``) or release the context (geometry save)."""

    def __init__(self, source_die: str, diffs: list):
        self.source_die, self.diffs = source_die, list(diffs or [])
        super().__init__("this change makes another lamination than die '%s' (%s)"
                         % (source_die, "; ".join(_diff_words(self.diffs)) or "no diff"))


#: The one refusal code of every implicit die creation (duty save and geometry save).
NEW_DIE_REQUIRES_EXPLICIT_SAVE = "new_die_requires_explicit_save"


def _new_die_refusal(exc: "ImplicitDieRefused") -> HTTPException:
    return HTTPException(409, detail={
        "code": NEW_DIE_REQUIRES_EXPLICIT_SAVE,
        "message": ("the live machine is another lamination than die '%s' (%s).  The application never creates a "
                    "die by itself: use 'Save as new die' (POST /api/family/save_as_new_die) or duplicate the "
                    "die, or load this configuration's own build.  Nothing was written or created."
                    % (exc.source_die, "; ".join(_diff_words(exc.diffs)))),
        "from_die": exc.source_die, "diffs": _diff_words(exc.diffs)})


def _copy_config_into(src_die: str, dst_die: str, cfg: str) -> str:
    """Bring configuration ``cfg`` (materials, parts, notes, duties, stored
    runs) from ``src_die`` into ``dst_die`` — the merge the transition needs
    when it REUSES an existing die that does not yet carry this configuration
    (or carries a same-named but unrelated one, in which case the copy lands
    under a numeric-suffixed name rather than overwriting it).  Returns the
    name it landed under in ``dst_die``."""
    c = _load_yaml(_cfg_file(src_die, cfg), "configuration")
    dst_name = _unique_config_name(dst_die, _caller_config_name(dst_die, cfg))
    c["die"] = dst_die
    try:
        _dst_d = _load_yaml(_die_file(dst_die), "die")
        _repick_config_winding(c, dict(_dst_d.get("geometry") or {}),
                               f"'{dst_die}/{dst_name}' (copied from '{src_die}')", _dst_d)
    except Exception:   # noqa: BLE001 — the solve still refuses an invalid one
        pass
    if dst_name != cfg:
        c["name"] = dst_name
    _save_yaml(_cfg_file(dst_die, dst_name), c)
    src_runs = _runs_dir(src_die, cfg)
    if not src_runs.is_dir():
        src_runs = _src_runs_dir(src_die, cfg) or src_runs
    if src_runs.is_dir():
        import shutil as _sh
        dst_runs = _runs_dir(dst_die, dst_name)
        dst_runs.parent.mkdir(parents=True, exist_ok=True)
        _sh.copytree(src_runs, dst_runs, dirs_exist_ok=True)
        if dst_name != cfg:
            for dty in (c.get("duties") or []):
                for drive, r in list(((dty.get("runs") or {})
                                      if isinstance(dty, dict) else {}).items()):
                    if isinstance(r, dict) and r.get("payload_file"):
                        r["payload_file"] = _run_rel(
                            dst_name, str(dty.get("name") or ""), drive)
            _save_yaml(_cfg_file(dst_die, dst_name), c)
    return dst_name


@one_save_at_a_time
def _auto_transition_die(die: str, cfg: Optional[str], duty: Optional[str],
                         die_doc: dict, live_geo: dict, diffs: list,
                         allow_create: bool = False) -> Optional[dict]:
    """The transition itself.  Finds (``_matching_die``) or mints
    (``_copy_die_documents``) the die this lamination now IS, moves the
    active configuration/duty into it — same names, same operating point —
    and activates the new triple with ``transitioned_from`` recorded.  The
    SOURCE die (``die``) is never written here, locked or not, shared or not.
    """
    _refuse_while_taken(die, 'A change of the lamination (it would make another die)')
    target = _matching_die(live_geo, exclude=die)
    created = False
    if target is None:
        if not allow_create:
            raise ImplicitDieRefused(die, diffs)
        name = _unique_die_name(_check_name(
            _die_transition_name(die, die_doc.get("geometry") or {}, live_geo, diffs),
            "die"))
        _copy_die_documents(die, name)
        nd = _load_yaml(_die_file(name), "die")
        nd["geometry"] = dict(live_geo)
        nd["derived_from"] = {
            "die": die, "config": cfg, "duty": duty, "origin": "transition",
            "at": datetime.now().isoformat(timespec="seconds"),
            "changed": [f"{x['key']} {x['die']} → {x['live']}" for x in diffs]}
        try:
            from motor_ai_sim.routes.presets import _gen_thumb_svg
            thumb = _gen_thumb_svg(dict(live_geo))
            if thumb:
                nd["thumb_svg"] = thumb
        except Exception:                      # noqa: BLE001 — thumbnail is cosmetic
            pass
        _save_yaml(_die_file(name), nd)
        target = name
        created = True
    target_cfg = cfg
    new_variant = created
    if cfg and not _cfg_file(target, cfg).is_file():
        target_cfg = _copy_config_into(die, target, cfg)
        new_variant = True
    elif cfg and duty:
        c = _load_yaml(_cfg_file(target, cfg), "configuration")
        if not any(isinstance(x, dict) and x.get("name") == duty
                  for x in (c.get("duties") or [])):
            # the reused die has this configuration's NAME but not this duty —
            # bring the duty across rather than silently dropping the point.
            target_cfg = _copy_config_into(die, target, cfg)
            new_variant = True
    if new_variant and target_cfg:
        _autolink_new_config(target, target_cfg, None, copied_from=die, source_config=cfg, transition=True)
    # The configurations now sit on the NEW lamination: a connection that
    # factored the old slot count may not factor this one (2S on 48 slots).
    _repick_die_windings(target, skip_locked=not created)
    import json as _json
    at = datetime.now().isoformat(timespec="seconds")
    _write_ctx(_json.dumps({
        "die": target, "config": target_cfg, "duty": duty, "at": at,
        "transitioned_from": {"die": die, "at": at, "diffs": diffs},
    }), encoding="utf-8")
    # An UNLOCKED target adopts the live shape into its snapshot exactly as
    # /reattach does — a second, ordinary pass through this same function,
    # now with no identity diff (the target matches by construction), so the
    # lock check / thumbnail / stranger-guard code is not duplicated here.
    try:
        sync_active_die_geometry(dict(live_geo))
    except Exception:                          # noqa: BLE001 — cosmetic snapshot polish
        log.debug("family: auto-transition follow-up snapshot sync skipped",
                  exc_info=True)
    log.info("family: die '%s' auto-transitioned to '%s' (%s; '%s'/'%s' now "
             "active) — the source die is untouched", die, target,
             "new copy" if created else "existing die reused", target_cfg, duty)
    return {"die": target, "config": target_cfg, "duty": duty, "created": created}


# ── a SHARED die never adopts one configuration's edit (owner 2026-10-30) ────
# 2026-10-29 07:03-10:09 UTC: the owner edited his live L100 on the unlocked die
# 'CIANO56 400_80 vadim 3' (magnet_height 18.8 -> 23, slot_height 19.3 -> 22,
# magnet_down 2 -> 2.5, stator_inner_radius 174.2 -> 171.5).  Every save went
# into die.yaml, so the die's five OTHER configurations started building the new
# lamination while their stored results were computed on the old one - a silent
# state mutation.  Rules: "die change = automatic transition" and "no silent state
# mutation".  So a die-level change on a die that carries configurations other
# than the active one moves the ACTIVE configuration to its own die (reused when
# one already is this lamination, else minted as "<family base> <user> <n>"); the
# source die and its other configurations are not written.  A die that holds only
# the active configuration keeps adopting the edit as before.

#: Labels of the die-level shape keys a transition names (the identity keys have theirs above).
#: The BUILT coil pocket (not the stored `slot_width`, which is one wire_spacing_x wider).  Until 2026-11-24 this entry
#: was keyed `slot_width`; :data:`POCKET_WIDTH_KEYS` keeps the old name readable for stored diffs and old clients.
_SHAPE_KEY_LABELS: Dict[str, str] = {"pocket_width": "pocket width (wire + insulation)"}
POCKET_WIDTH_KEY = "pocket_width"
POCKET_WIDTH_KEYS = (POCKET_WIDTH_KEY, "slot_width")


#: Two pockets closer than this are the same pocket: the round-wire proxy stack is rounded to the
#: micron (6 x 0.421 + 10 x 0.05218 + 0.14 + 0.05218 = 3.23998 for a 3.24 pocket), far below any stamping tolerance.
SLOT_MISMATCH_WARN_MM = 0.005
SLOT_DIFFERS_FROM_DIE = "slot_width_differs_from_die"


def _built_slot_width(geo: dict) -> Optional[float]:
    """Alias of :func:`motor_ai_sim.geometry.motor_geometry.pocket_width` (the ONE implementation): the coil
    pocket the builders cut into the lamination, NOT the stored ``slot_width``."""
    from motor_ai_sim.geometry.motor_geometry import pocket_width
    return pocket_width(geo)


def config_slot_mismatch(die: str, cfg: str, die_geo: dict, overrides: dict) -> Optional[dict]:
    """A WARNING (never a refusal) when configuration ``cfg`` cuts another coil pocket than its die.

    The pocket is cut into the lamination, but its width follows configuration keys (wire width / split /
    spacing, liner thickness), so a configuration can carry a wire stack that asks for a pocket the die
    does not have.  Since the no-implicit-die rule (owner 2026-11-12) such a result is saved into the
    configuration instead of forking a die - silently, which is the trap of 2026-11-12: a round-wire
    proxy with a 3.667 mm pocket lived on the 3.24 mm die 'CIANO28 80_11 vadim 3' and every cogging number
    was computed on a pocket the lamination does not have (owner 2026-11-13: "add a warning").
    ``{code, message, die, config, die_slot_mm, config_slot_mm}`` or None.  Pure."""
    die_geo = dict(die_geo or {})
    dsw = _built_slot_width(die_geo)
    csw = _built_slot_width({**die_geo, **{k: v for k, v in dict(overrides or {}).items() if v is not None}})
    if dsw is None or csw is None or abs(dsw - csw) <= SLOT_MISMATCH_WARN_MM:
        return None
    dsw, csw = round(dsw, 3), round(csw, 3)
    return {"code": SLOT_DIFFERS_FROM_DIE, "die": die, "config": cfg,
            "die_slot_mm": dsw, "config_slot_mm": csw,
            "message": (f"coil pocket {csw} mm of configuration '{cfg}' (from its wire, spacing and liner) is "
                        f"not the {dsw} mm pocket of die '{die}': the results are computed on a slot this "
                        "lamination does not have.  Fit the wire stack to the die's pocket, or save the "
                        "machine as a new die.")}


def _config_slot_warning(die: str, cfg: str, cfg_doc: dict) -> Optional[dict]:
    """:func:`config_slot_mismatch` for a stored configuration; None when the die cannot be read."""
    try:
        die_geo = _load_yaml(_die_file(die), "die").get("geometry") or {}
        return config_slot_mismatch(die, cfg, die_geo, (cfg_doc or {}).get("geometry_overrides") or {})
    except Exception:                                       # noqa: BLE001 - a warning never breaks a save or a read
        return None


def die_shape_diffs(die_geo: dict, live_geo: dict) -> list:
    """``[{key, label, die, live}]`` - where ``live_geo`` is another LAMINATION than ``die_geo``.

    Every die-level INPUT key (not a configuration key, not a derived copy, not an
    unused knob: ``is_compared_geometry_input``), plus the BUILT coil pocket
    (:func:`_built_slot_width`, what the builders really cut - NOT
    ``derived_geometry()["slot_width"]``, which carries one more ``wire_spacing_x``): it is a
    function of configuration keys (wire width / split / spacing, liner thickness),
    but the slot is cut into the lamination, so a configuration whose slot is wider
    than its die's is not on that die (the duty save refuses it: "build differs",
    die slot_width 7.6 -> 7.74).  The identity keys are inputs too, so this list is
    a superset of :func:`die_identity_diffs`.  Pure."""
    from motor_ai_sim.geometry.motor_geometry import is_compared_geometry_input
    die_geo, live_geo = dict(die_geo or {}), dict(live_geo or {})
    out = []
    for k in sorted(die_geo):
        dv, lv = die_geo.get(k), live_geo.get(k)
        if (k in FREE_GEO_KEYS or k in OPTIONAL_DIE_KEYS or not is_compared_geometry_input(k, die_geo, live_geo)
                or not isinstance(dv, (int, float)) or isinstance(dv, bool)
                or not isinstance(lv, (int, float)) or isinstance(lv, bool)):
            continue
        if abs(float(dv) - float(lv)) > 1e-6 * max(1.0, abs(float(dv))):
            out.append({"key": k, "label": _DIE_KEY_LABELS.get(k, k.replace("_", " ")),
                        "die": dv, "live": lv})
    # the optional die keys (flat magnet, pocket clearance, sleeve, bore margin): present on EITHER side, so adding one to
    # (or removing one from) a die that does not carry it is another lamination too
    out.extend(optional_die_diffs(die_geo, live_geo))
    dsw, lsw = _built_slot_width(die_geo), _built_slot_width(live_geo)
    # the same tolerance as the slot warning: stacks that differ by a rounding micron are one pocket
    if dsw is not None and lsw is not None and abs(dsw - lsw) > SLOT_MISMATCH_WARN_MM:
        out.append({"key": POCKET_WIDTH_KEY, "label": _SHAPE_KEY_LABELS[POCKET_WIDTH_KEY],
                    "die": round(dsw, 6), "live": round(lsw, 6)})
    # `stator_outer_notches` is NOT here: it is a configuration key
    # (FREE_GEO_KEYS, owner 2026-11-03), so switching it never makes another
    # lamination and never moves a configuration to another die.
    return out


def _other_configs(die: str, active_cfg: Optional[str]) -> List[str]:
    """The configurations of ``die`` other than ``active_cfg`` (file stems, sorted)."""
    try:
        files = sorted(_die_dir(die).glob("*.yaml"))
    except OSError:
        return []
    return [p.stem for p in files if p.name != "die.yaml" and p.stem != str(active_cfg or "")]


def _new_die_dir(name: str) -> Path:
    """Where a die minted for this caller is created: a verified admin's in the shared
    catalog (as ``duplicate_die`` does), anybody else's in their own workspace."""
    if _ws_layering() and _WS.is_verified_admin_request():
        return _admin_shared_die_dir(name)
    return _dies_dir() / name


def _matching_lamination(live_geo: dict, exclude: str) -> Optional[str]:
    """An existing die, in the layer a transition would mint into, that already IS the
    live lamination on every die-level key (:func:`die_shape_diffs` empty) - so loading
    the same configuration twice lands on one die, never on "vadim 6", "vadim 7"..."""
    want = None
    if _ws_layering():
        want = _WS.LAYER_SHARED if _WS.is_verified_admin_request() else _WS.LAYER_WORKSPACE
    for e in _iter_die_entries():
        name = str(e["name"])
        if name == exclude or (want is not None and e.get("layer") != want):
            continue
        try:
            dd = _load_yaml(Path(str(e["dir"])) / "die.yaml", "die")
        except HTTPException:
            continue
        g = dd.get("geometry") or {}
        if g and not die_identity_diffs(g, live_geo) and not die_shape_diffs(g, live_geo):
            return name
    return None


@one_save_at_a_time
def _transition_config_to_own_die(die: str, cfg: Optional[str], duty: Optional[str],
                                  die_doc: dict, live_geo: dict, diffs: list,
                                  others: List[str], reason: str = "shared_die",
                                  allow_create: bool = False) -> dict:
    """Move the ACTIVE configuration/duty off a die it shares with ``others`` onto a
    die that is the live lamination.  The source die and every configuration in it are
    left exactly as they are (the active one too: its stored results belong to the old
    lamination).  The new die carries ONLY this configuration, so its next edits are
    adopted the ordinary way."""
    target = _matching_lamination(live_geo, exclude=die)
    created = False
    if target is None:
        if not allow_create:
            raise ImplicitDieRefused(die, diffs)
        name = _unique_die_name(_check_name(
            _die_transition_name(die, die_doc.get("geometry") or {}, live_geo, diffs), "die"))
        at = datetime.now().isoformat(timespec="seconds")
        nd = {k: v for k, v in dict(die_doc).items()
              if k not in ("thumb_svg", "derived_from", "locked", "created", "name")}
        nd.update({"name": name, "locked": False, "created": at,
                   "geometry": dict(live_geo),
                   "derived_from": {
                       "die": die, "config": cfg, "duty": duty, "at": at, "origin": "transition",
                       "reason": ("edit of one configuration on a die shared with others"
                                  if reason == "shared_die" else
                                  "duty save from a build that is another lamination"),
                       "changed": [f"{x['key']} {x['die']} → {x['live']}" for x in diffs]}})
        try:
            from motor_ai_sim.routes.presets import _gen_thumb_svg
            thumb = _gen_thumb_svg(dict(live_geo))
            if thumb:
                nd["thumb_svg"] = thumb
        except Exception:                                   # noqa: BLE001 - thumbnail is cosmetic
            pass
        dst = _new_die_dir(name)
        dst.mkdir(parents=True, exist_ok=True)
        _save_yaml(dst / "die.yaml", nd)
        target, created = name, True
    target_cfg = cfg
    copied = False
    if cfg:
        have = _cfg_file(target, cfg).is_file()
        if have and duty:
            c = _load_yaml(_cfg_file(target, cfg), "configuration")
            have = any(isinstance(x, dict) and x.get("name") == duty for x in (c.get("duties") or []))
        if not have:
            target_cfg = _copy_config_into(die, target, cfg)
            copied = True
    if copied and target_cfg:
        _autolink_new_config(target, target_cfg, None, copied_from=die, source_config=cfg, transition=True)
    import json as _json
    at = datetime.now().isoformat(timespec="seconds")
    _write_ctx(_json.dumps({
        "die": target, "config": target_cfg, "duty": duty, "at": at,
        "transitioned_from": {"die": die, "at": at, "diffs": diffs,
                              "reason": reason, "others": list(others)},
    }), encoding="utf-8")
    log.warning("family: '%s/%s' (%s) moved off die '%s'%s to %s die '%s' (%s); '%s' is untouched",
                die, cfg, reason, die, (", which also carries " + ", ".join(others)) if others else "",
                "new" if created else "existing", target,
                "; ".join(f"{x['key']} {x['die']} → {x['live']}" for x in diffs), die)
    return {"die": target, "config": target_cfg, "duty": duty, "created": created}


def _config_with_build(die: str, live_build: dict, live_wind: dict,
                       live_mats: dict) -> Optional[str]:
    """A configuration of ``die`` that already IS the live build: the same free keys
    (stack, wire, turns, insulation), the same connection, no named material that
    contradicts the live one.  The duty-save move lands there instead of copying a
    second configuration of the same machine next to it (the orchestrator built
    'CIANO56 400_80 vadim 6 / L90-2x3ph-Al2O3-15t' by hand for the machine the
    owner could not save, 2026-10-30)."""
    try:
        files = sorted(_die_dir(die).glob("*.yaml"))
    except OSError:
        return None
    for f in files:
        if f.name == "die.yaml":
            continue
        try:
            c = _load_yaml(f, "configuration")
        except HTTPException:
            continue
        ov = c.get("geometry_overrides") or {}
        if not ov:
            continue
        same = True
        for k in FREE_GEO_KEYS:
            sv, lv = ov.get(k), live_build.get(k)
            if sv is None and lv is None:
                continue
            try:
                same = sv is not None and lv is not None and abs(float(sv) - float(lv)) <= 1e-9
            except (TypeError, ValueError):
                same = sv == lv
            if not same:
                break
        if not same:
            continue
        if str((c.get("winding") or {}).get("connection") or "") != str((live_wind or {}).get("connection") or ""):
            continue
        sm = c.get("materials") or {}
        if any(sm.get(k) and (live_mats or {}).get(k) and sm.get(k) != live_mats.get(k)
               for k in _SAVED_MATERIAL_KEYS):
            continue
        return f.stem
    return None


def _move_duty_save(die: str, cfg: str, duty: str, live_geo: dict, live_build: dict,
                    live_wind: dict, live_mats: dict) -> Optional[dict]:
    """The duty save's lamination move (owner 2026-10-30).  ``live_geo`` is another
    lamination than ``die`` (:func:`die_shape_diffs` - a die-level input, or the
    slot width the wire stack derives): move configuration ``cfg`` (duty ``duty``) to
    the die that IS the live lamination - one of the caller's layer that already
    matches on every die key, else a minted ``<family base> <user> <n>`` - and make
    it active.  When that die already holds a configuration with this very build,
    the duty goes into it.  The source die is never written.  None = nothing to move
    (the die differs only in a stale derived copy: the save refuses as before)."""
    try:
        d = _load_yaml(_die_file(die), "die")
    except HTTPException:
        return None
    diffs = die_shape_diffs(d.get("geometry") or {}, live_geo)
    if not diffs:
        return None
    target = _matching_lamination(live_geo, exclude=die)
    same = _config_with_build(target, live_build, live_wind, live_mats) if target else None
    if target and same:
        import json as _json
        at = datetime.now().isoformat(timespec="seconds")
        _write_ctx(_json.dumps({
            "die": target, "config": same, "duty": duty, "at": at,
            "transitioned_from": {"die": die, "config": cfg, "at": at, "diffs": diffs,
                                  "reason": "build_differs", "others": []},
        }), encoding="utf-8")
        log.warning("family: duty save '%s/%s/%s' is another lamination (%s) - saved into the "
                    "existing '%s/%s', which is this build; '%s' is untouched", die, cfg, duty,
                    "; ".join(f"{x['key']} {x['die']} → {x['live']}" for x in diffs),
                    target, same, die)
        out = {"die": target, "config": same, "duty": duty, "created": False}
    else:
        # Never mints a die (owner 2026-11-12); ImplicitDieRefused -> 409 from the caller.
        out = _transition_config_to_own_die(die, cfg, duty, d, live_geo, diffs,
                                            _other_configs(die, cfg), reason="build_differs",
                                            allow_create=False)
    out.update({"from_die": die, "from_config": cfg, "diffs": diffs})
    return out


def _is_foreign_save(die_doc: dict, prev_geo: Optional[dict], overrides: Optional[dict] = None) -> List[str]:
    """Die-level keys on which the PRE-save live machine differs from ``die_doc``'s snapshot
    (the "stranger guard", 2026-08-24); empty = the save follows an edit of this die's own machine.

    ``overrides``: the active configuration's own motor-key overrides (``_motor_key_overrides``).  The machine of a configuration IS the die
    with those keys replaced (the duty save reads it so), so the pre-save live machine is compared with that, not with the bare sheet
    (2026-12-09: L150 overrides magnet_fill_down, so every save of it read as a stranger and the die could never follow)."""
    foreign: List[str] = []
    if not prev_geo:
        return foreign
    _die_g = die_doc.get("geometry") or {}
    # inputs only: a stale derived copy on either side is not a stranger
    # (2026-09-30, motor_geometry.is_compared_geometry_input)
    from motor_ai_sim.geometry.motor_geometry import is_compared_geometry_input
    for k, dv in _die_g.items():
        if (k in FREE_GEO_KEYS or k in OPTIONAL_DIE_KEYS or not isinstance(dv, (int, float))
                or not is_compared_geometry_input(k, _die_g, prev_geo)):
            continue
        pv = prev_geo.get(k)
        dv = (overrides or {}).get(k, dv)
        if isinstance(pv, (int, float)) and abs(float(dv) - float(pv)) > 1e-6:
            foreign.append(k)
    # the optional die keys on the union of both sides (a pre-save machine with a flat magnet the die does not have is a stranger)
    foreign.extend(x["key"] for x in optional_die_diffs(_die_g, prev_geo))
    return foreign


def _machine_sig(die_geo: dict, geo: Optional[dict]) -> str:
    """A signature of the DIE-level inputs of the machine ``geo`` (the keys the die sheet carries, minus the winding / free keys and the derived
    copies), rounded like the guard compares.  Empty = nothing to sign."""
    if not geo:
        return ""
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES
    import hashlib
    import json as _json
    items = []
    for k in sorted(die_geo or {}):
        v = geo.get(k)
        if k in OPTIONAL_DIE_KEYS:
            # the value the BUILDER reads, whatever the spelling (1, True, "1", 1.0 sign alike; 1e-12 is a flat magnet): the key keeps its sorted place, so a numeric
            # spelling signs exactly as the earlier function did
            if v is None or (isinstance(v, str) and not v.strip()):
                continue                                  # the live machine does not state it: not signed, as before
            ov = optional_die_value(k, geo)
            if ov is not None and math.isfinite(float(ov)):
                items.append([k, round(float(ov), 5)])
            continue
        if k in FREE_GEO_KEYS or k in ALL_DERIVED_GEOMETRY_NAMES or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        items.append([k, round(float(v), 5)])
    # an optional die key the loop above did not sign (the die does not carry it, or the machine spells it otherwise) joins the
    # signature only when it is ON / set, so a machine with every optional key off signs exactly as before
    signed = {it[0] for it in items}
    for k in OPTIONAL_DIE_KEYS:
        if k in signed:
            continue
        ov = optional_die_value(k, geo)
        if ov is not None and math.isfinite(float(ov)) and (k == "wire_bore_margin" or ov != 0.0):
            items.append([k, round(float(ov), 5)])
    return hashlib.sha1(_json.dumps(items).encode()).hexdigest()[:20] if items else ""


def _machine_sig_legacy_v0(die_geo: dict, geo: Optional[dict]) -> str:
    """LEGACY signature, VERBATIM: ``_machine_sig`` as it was before the optional die keys were compared (the base of 2026-12-09, deployed).  A context file written by that
    build carries this form.  Kept ONLY to recognise such a context at the continuation guard (``_sig_matches``); the canonical ``_machine_sig`` is what is recorded now.
    May be deleted 30 days after the deploy of the build that introduced ``_machine_sig_legacy_v1`` / the canonical form: by then every active context has been re-recorded
    (a context file is rewritten by the owner's next save)."""
    if not geo:
        return ""
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES
    import hashlib
    import json as _json
    items = []
    for k in sorted(die_geo or {}):
        v = geo.get(k)
        if k in FREE_GEO_KEYS or k in ALL_DERIVED_GEOMETRY_NAMES or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        items.append([k, round(float(v), 5)])
    return hashlib.sha1(_json.dumps(items).encode()).hexdigest()[:20] if items else ""


def _machine_sig_legacy_v1(die_geo: dict, geo: Optional[dict]) -> str:
    """LEGACY signature, VERBATIM: the first head of the optional-die-key comparison (numeric spellings only, optional keys appended when ON / set).  Never deployed to
    production as far as is known; kept so that a context written by that head is recognised too.  Same deletion note as ``_machine_sig_legacy_v0``."""
    if not geo:
        return ""
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES
    import hashlib
    import json as _json
    items = []
    for k in sorted(die_geo or {}):
        v = geo.get(k)
        if k in FREE_GEO_KEYS or k in ALL_DERIVED_GEOMETRY_NAMES or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        items.append([k, round(float(v), 5)])
    signed = {it[0] for it in items}
    for k in OPTIONAL_DIE_KEYS:
        if k in signed:
            continue
        ov = optional_die_value(k, geo)
        if ov is not None and (k == "wire_bore_margin" or ov != 0.0):
            items.append([k, round(float(ov), 5)])
    return hashlib.sha1(_json.dumps(items).encode()).hexdigest()[:20] if items else ""


def _sig_matches(recorded: Any, die_geo: dict, geo: Optional[dict]) -> bool:
    """Is the context's ``recorded`` signature the machine ``geo``?  The canonical form first; a context recorded by an EARLIER build (v0 = the base, v1 = the first head)
    is recognised through the legacy functions for the same machine, so the owner's first save after a deploy is not skipped as foreign."""
    if not recorded:
        return False
    return recorded == _machine_sig(die_geo, geo) or recorded in (_machine_sig_legacy_v1(die_geo, geo), _machine_sig_legacy_v0(die_geo, geo))


def _record_machine_sig(die: str, cfg: str, sig: str) -> None:
    """Remember, in the context file, the live machine this die's own saves left (see ``sync_active_die_geometry``): the next save whose pre-save
    machine is exactly that is an edit of it, even when the sheet never followed.  Only for the context that is still the active one."""
    if not sig:
        return
    ctx = _read_ctx()
    if not ctx or ctx.get("die") != die or ctx.get("config") != cfg or ctx.get("machine_sig") == sig:
        return
    import json as _json
    ctx["machine_sig"] = sig
    try:
        _write_ctx(_json.dumps(ctx), encoding="utf-8")
    except OSError as ex:
        log.warning("family: could not record the machine signature of '%s/%s': %s", die, cfg, ex)


def _diff_words(diffs: list) -> List[str]:
    return [f"{x['key']} {x['die']} \u2192 {x['live']}" for x in diffs]


def preview_die_transition(saved_geo: dict, prev_geo: Optional[dict] = None) -> Optional[dict]:
    """Would saving ``saved_geo`` as the live machine move the active configuration onto ANOTHER die
    (a new or an existing one)?  Side-effect free: nothing is written, nothing is created.

    Mirrors the decisions of :func:`sync_active_die_geometry` (a die-defining edit of an unlocked die,
    or a lamination-shaping edit of a die shared with other configurations).  Returns ``None`` when the
    save stays inside the active die, else ``{"reason", "from_die", "from_config", "to_die",
    "creates_die", "diffs"}`` (``to_die`` is the name a new die would get, or the existing die that
    already is this lamination).  Used by ``PUT /api/geometry`` to refuse a transition the caller did
    not allow (``allow_die_transition: false``) BEFORE anything is written."""
    ctx = _read_ctx()
    if not ctx:
        return None
    die = str(ctx.get("die") or "")
    try:
        d = _load_yaml(_die_file(die), "die")
    except HTTPException:
        return None
    if bool(d.get("locked", True)):
        return None
    geo = {k: v for k, v in dict(saved_geo or {}).items() if v is not None}
    if not geo:
        return None
    _die_prev = dict(d.get("geometry") or {})
    diffs = die_identity_diffs(_die_prev, geo)
    reason, others, find = "die_identity", [], _matching_die
    if not diffs:
        try:
            _ov = _motor_key_overrides(_load_yaml(_cfg_file(die, str(ctx.get("config") or "")), "configuration"))
        except HTTPException:
            _ov = {}
        if _is_foreign_save(d, prev_geo, _ov):
            return None
        diffs = die_shape_diffs(_die_prev, geo)
        if not diffs:
            return None
        others = _other_configs(die, ctx.get("config"))
        if not others:
            return None
        reason, find = "shared_die", _matching_lamination
    target = find(geo, exclude=die)
    creates = target is None
    if creates:
        try:
            target = _unique_die_name(_check_name(_die_transition_name(die, _die_prev, geo, diffs), "die"))
        except HTTPException:
            target = None
    return {"reason": reason, "from_die": die, "from_config": ctx.get("config"),
            "to_die": target, "creates_die": creates, "diffs": _diff_words(diffs)}


def _release_instead_of_new_die(die: str, ctx: dict, diffs: list, reason: str,
                                report: Optional[dict]) -> None:
    """A geometry save made another lamination and no existing die is it: NO die is minted (owner
    2026-11-12).  The live machine stays as saved, the context is released (the strip then offers
    'Save as new die'), the source die is not written."""
    log.warning("family: '%s/%s' edit makes another lamination (%s) - no die is created; context released, "
                "the user saves it as a new die explicitly", die, ctx.get("config"), "; ".join(_diff_words(diffs)))
    try:
        release_context("the live machine is another lamination than die '%s' (%s) - save it as a new die"
                        % (die, "; ".join(_diff_words(diffs))))
    except Exception as _ce:                                # noqa: BLE001 - never fail the save
        log.warning("family: could not release the context: %s", _ce)
    if report is not None:
        report.update({"blocked": True, "released": True, "reason": reason, "from_die": die,
                       "from_config": ctx.get("config"), "code": NEW_DIE_REQUIRES_EXPLICIT_SAVE,
                       "diffs": _diff_words(diffs)})
    return None


def _sync_skipped(report: Optional[dict], reason: str, text: str) -> None:
    """Why the die sheet did NOT follow a geometry save: logged and given back in ``report['skipped']`` (the geometry PUT returns it as
    ``die_sync_skipped``).  Every silent early return of the sync used to leave no trace (2026-12-09: an unlocked die did not follow a sweep point
    and nothing said why)."""
    log.info("family: die sheet not updated (%s): %s", reason, text)
    if isinstance(report, dict):
        report.setdefault("skipped", {"reason": reason, "message": text})


def sync_active_die_geometry(saved_geo: dict,
                             prev_geo: Optional[dict] = None, *,
                             allow_transition: bool = True,
                             report: Optional[dict] = None,
                             allow_new_die: bool = False) -> Optional[str]:
    """:func:`_sync_active_die_geometry` as one save of the catalogue.  The geometry itself is saved already when this runs, so a
    catalogue that is busy for too long does not raise here: the sheet did not follow, the answer says so, and the machine on
    screen stays known as an edit of this die (the next edit writes the sheet)."""
    try:
        with catalog_save("the sheet of the loaded die"):
            return _sync_active_die_geometry(saved_geo, prev_geo, allow_transition=allow_transition, report=report,
                                             allow_new_die=allow_new_die)
    except CatalogBusy:
        ctx = _read_ctx() or {}
        die = str(ctx.get("die") or "")
        _sync_skipped(report, "busy", "another save of the catalogue was still running: the sheet of die '%s' does not have this edit yet; "
                      "change the geometry once more to write it" % die)
        try:
            known = _load_yaml(_die_file(die), "die").get("geometry") or {}
            if prev_geo and (_sig_matches(ctx.get("machine_sig"), known, prev_geo) or not _is_foreign_save({"geometry": known}, prev_geo)):
                _record_machine_sig(die, str(ctx.get("config") or ""), _machine_sig(known, {k: v for k, v in dict(saved_geo or {}).items() if v is not None}))
        except Exception:                                   # noqa: BLE001 - the note above is the answer; the signature only helps the next edit
            log.debug("family: machine signature not recorded for a busy catalogue", exc_info=True)
        return None


def _sync_active_die_geometry(saved_geo: dict,
                              prev_geo: Optional[dict] = None, *,
                              allow_transition: bool = True,
                              report: Optional[dict] = None,
                              allow_new_die: bool = False) -> Optional[str]:
    """Refresh the ACTIVE die's geometry snapshot after a geometry save.

    ``allow_transition=False`` (2026-11-09): a save that WOULD move the active configuration to another
    die does not move it (no die is created, no context changes) and says so in ``report``
    (``{"blocked": True, ...}``); ``report`` (an out-dict) also receives the transition that DID happen
    (``{"reason", "from_die", "to_die", "created", "config", "diffs"}``).

    die.yaml's geometry was written ONCE — at creation (or copied verbatim by
    duplicate_die) — and nothing ever updated it, while an UNLOCKED die is by
    definition a work in progress whose geometry the user is editing live.  The
    snapshot then went stale, and everything derived from it lied at once: the
    catalog grouped the die under the wrong Ø (a reworked 85 mm die stayed
    filed under "Ø 100 mm" — live 2026-08-22), `_build_sig` judged duty
    staleness against the wrong machine, and applying a duty could resurrect
    the pre-rework cross-section.

    Called by the geometry PUT after a SUCCESSFUL save.  Rules:
      • no active context, or the die is LOCKED → do nothing (a locked die's
        geometry is canon by decree; the lock check already refused non-
        canonical edits, so there is nothing to sync).
      • unlocked, and the die holds only the active configuration → overwrite
        the full geometry snapshot with the saved config's and refresh the card
        thumbnail (the card must show the machine the die IS, not the one it was
        duplicated from).
      • unlocked, but the die also holds OTHER configurations and the save is
        another lamination (``die_shape_diffs``: a die-level input, or the
        derived slot width) → the snapshot is NOT written; the active
        configuration moves to its own die (``_transition_config_to_own_die``,
        owner 2026-10-30).
    Returns the die name when a sync happened (for the caller's log), else None.
    """
    ctx = _read_ctx()
    if not ctx:
        _sync_skipped(report, "no_context", "no motor is loaded in this workspace")
        return None
    die = str(ctx.get("die") or "")
    try:
        d = _load_yaml(_die_file(die), "die")
    except HTTPException:
        _sync_skipped(report, "die_missing", "the loaded die '%s' is not in the catalog" % die)
        return None                        # stale context — die is gone
    if bool(d.get("locked", True)):
        _sync_skipped(report, "locked", "die '%s' is locked: its sheet is canon" % die)
        return None
    # The take rule (owner 2026-11-30): this sync writes the ACTIVE die's die.yaml without passing ``_require_die_write``.  Where it would land in the shared
    # catalogue and another account holds the die (or a take is required and nobody holds it) the live machine stays as edited and the die is NOT written.
    if _WS.is_verified_admin_request() or not _ws_layering():
        from motor_ai_sim import takes as _tk
        _info = _tk.system_write_refusal_info(die, None)
        if _info:
            log.warning("family: die sync of '%s' skipped: %s", die, _info["message"])
            if isinstance(report, dict):
                report.setdefault("take_refused", ("%s %s" % (_info["code"], _info.get("holder") or "")).strip())
            from motor_ai_sim import run_recording as _rr
            _rr.note_not_recorded({**_info, "message": _info["message"].replace("Result not stored", "Die not updated")})
            _sync_skipped(report, "take", _info["message"].replace("Result not stored", "Die not updated"))
            # the holder's own later save is the intended path: the machine left on screen is still this die's, so the next edit is no stranger
            _record_machine_sig(die, str(ctx.get("config") or ""), _machine_sig(d.get("geometry") or {}, {k: v for k, v in dict(saved_geo or {}).items() if v is not None}))
            return None
    if _die_in_take(die):
        allow_transition = False        # a take never mints another die: a lamination change inside a take needs a whole-motor take (owner 2026-11-30: no pile of copies)
    geo = {k: v for k, v in dict(saved_geo or {}).items() if v is not None}
    if not geo:
        _sync_skipped(report, "no_geometry", "the saved machine carries no geometry")
        return None
    # ── The identity guard (unconditional) ───────────────────────────────────
    # A die's DIAMETER and slot/pole topology never change by editing — they
    # are what makes it this die.  A save that moves them is a foreign machine
    # by definition (a catalog/preset load landing while this die's context
    # was still active), whatever `prev_geo` says or does not say.  Measured
    # 2026-09-01 22:33:59: the stranger guard below did not fire and the 85 mm
    # die '20SW1200' was overwritten with a large-format machine motor — the catalog then
    # filed it under a large diameter and its three duties "vanished" for the user.
    _die_g0 = d.get("geometry") or {}
    _diffs = die_identity_diffs(_die_g0, geo)
    if _diffs:
        _ident = [f"{x['key']} {x['die']} → {x['live']}" for x in _diffs]
        log.warning(
            "family: die '%s' identity changed (%s) — auto-transitioning the "
            "active configuration/duty (owner's rule, 2026-09-20: a "
            "die-defining edit never dead-ends the context); '%s' itself is "
            "untouched.", die, "; ".join(_ident), die)
        # A die-defining edit while this die is active — through the Geometry
        # table, Recalculate, a sweep/optimizer apply or Configure apply, every
        # path lands here the same way.  It used to RELEASE the context
        # (2026-09-20 12:47: the strip then offered only "press ▶ in Motors",
        # which would have overwritten the optimised geometry — the dead end
        # bf246ff/f46913c papered over with offers).  Now the whole
        # configuration/duty moves WITH the machine: find or mint the die this
        # lamination is and activate it there, in the same request.
        if not allow_transition:
            if report is not None:
                report.update({"blocked": True, "reason": "die_identity", "from_die": die,
                               "from_config": ctx.get("config"), "diffs": _diff_words(_diffs)})
            log.warning("family: die '%s' identity changed (%s) - die transition NOT allowed by the caller, "
                        "the active configuration stays on the die", die, "; ".join(_ident))
            return None
        try:
            out = _auto_transition_die(die, ctx.get("config"), ctx.get("duty"),
                                       d, geo, _diffs, allow_create=allow_new_die)
        except ImplicitDieRefused:
            return _release_instead_of_new_die(die, ctx, _diffs, "die_identity", report)
        except Exception:                      # noqa: BLE001 — the save already happened
            log.exception("family: auto-transition failed for die '%s' — "
                          "releasing the context rather than leaving it "
                          "pointing at a die that is no longer the live "
                          "machine", die)
            try:
                release_context("live machine is not this die: " + "; ".join(_ident))
            except Exception as _ce:   # noqa: BLE001 — never fail the save
                log.warning("family: could not release the context either: %s", _ce)
            return None
        if report is not None and out:
            report.update({"reason": "die_identity", "from_die": die, "to_die": out.get("die"),
                           "created": bool(out.get("created")), "config": out.get("config"),
                           "diffs": _diff_words(_diffs)})
        return (out or {}).get("die")
    # ── The stranger guard ───────────────────────────────────────────────────
    # Sync follows EDITS of this die's own machine — it never adopts a foreign
    # one.  A save whose PRE-save live machine does not match the die's
    # snapshot (die-level keys; free keys legitimately differ per config) is a
    # context race — a stale debounced PUT landing right after a die switch —
    # and adopting it is exactly how the ripple-optimized 150 was destroyed
    # (incident 2026-08-24).  Refuse loudly instead.
    try:
        _cfg_ov = _motor_key_overrides(_load_yaml(_cfg_file(die, str(ctx.get("config") or "")), "configuration"))
    except HTTPException:
        _cfg_ov = {}
    _via_sig = False
    if prev_geo:
        _foreign = _is_foreign_save(d, prev_geo, _cfg_ov)
        # The machine on screen is exactly the one this context's own last save left (recorded below), so this save is an edit of it, not a stranger:
        # an edit the sheet did not follow (a take, an earlier skip) must not make every later save "foreign" for good (2026-12-09).  A context that was
        # switched since carries no signature, and a refused stranger never records one.
        if _foreign and _sig_matches(ctx.get("machine_sig"), d.get("geometry") or {}, prev_geo):
            _via_sig, _foreign = True, []
            if ctx.get("machine_sig") != _machine_sig(d.get("geometry") or {}, prev_geo):             # recorded by an earlier build: re-record in the canonical form
                _record_machine_sig(die, str(ctx.get("config") or ""), _machine_sig(d.get("geometry") or {}, prev_geo))
        if _foreign:
            log.warning(
                "family: REFUSED to sync die '%s' — the machine being saved "
                "did not originate from this die (pre-save live differs in: "
                "%s). The die snapshot is untouched.",
                die, ", ".join(sorted(_foreign)[:8]))
            _sync_skipped(report, "foreign_machine", "the machine before this edit was not die '%s' (differs in %s)"
                          % (die, ", ".join(sorted(_foreign)[:8])))
            return None
    # ── Config-level keys never reach die.yaml ───────────────────────────────
    # Stack length and the whole wire stack (FREE_GEO_KEYS) belong to the
    # CONFIGURATION (geometry_overrides); the live save may carry any value for
    # them — a duty load's overrides, or a value the constraint clamp DERIVED
    # (incident 2026-09-27 20:20: wire_height 0.190333 = the slot-fit bound for
    # 6 wires, computed by geometry_constraints.clamp in the PUT and then synced
    # here with wire_width 2 / 6 wires / motor_length 10).  The die keeps its
    # own values for them; only die-level keys follow the live edit.
    _die_prev = dict(d.get("geometry") or {})
    saved_live = dict(geo)                     # the machine as saved, before the configuration's own keys are put back
    new_geo = dict(geo)
    for k in FREE_GEO_KEYS:
        if k in _die_prev:
            new_geo[k] = _die_prev[k]
        else:
            new_geo.pop(k, None)
    # a motor key the configuration overrides and the save left at that override is not an edit of the sheet: the die keeps its own value
    for k, ov in _cfg_ov.items():
        if k in _die_prev and isinstance(new_geo.get(k), (int, float)) and abs(float(new_geo[k]) - float(ov)) < 1e-9:
            new_geo[k] = _die_prev[k]
    # ── A die shared with other configurations is not this edit's to rewrite ──
    # (owner 2026-10-30, see `_transition_config_to_own_die`).  Compared on the
    # live machine itself (`geo`, wire keys included) so a configuration whose
    # derived slot width is not its die's moves too.  A refresh of stale derived
    # copies is not a change of lamination and is still written below.
    _shape = die_shape_diffs(_die_prev, geo)
    if _shape:
        _others = _other_configs(die, ctx.get("config"))
        if _others:
            if not allow_transition:
                if report is not None:
                    report.update({"blocked": True, "reason": "shared_die", "from_die": die,
                                   "from_config": ctx.get("config"), "diffs": _diff_words(_shape)})
                log.warning("family: '%s/%s' edit reshapes a die shared with others - die transition NOT "
                            "allowed by the caller, nothing created", die, ctx.get("config"))
                return None
            try:
                out = _transition_config_to_own_die(die, ctx.get("config"), ctx.get("duty"),
                                                    d, geo, _shape, _others, allow_create=allow_new_die)
            except ImplicitDieRefused:
                return _release_instead_of_new_die(die, ctx, _shape, "shared_die", report)
            except Exception:                  # noqa: BLE001 - the save already happened
                log.exception("family: moving '%s/%s' off the shared die failed - the die "
                              "snapshot is left as it was", die, ctx.get("config"))
                return None
            if report is not None and out:
                report.update({"reason": "shared_die", "from_die": die, "to_die": out.get("die"),
                               "created": bool(out.get("created")), "config": out.get("config"),
                               "diffs": _diff_words(_shape)})
            return (out or {}).get("die")
    if new_geo == _die_prev:
        _sync_skipped(report, "unchanged", "nothing die-level differs from the sheet of die '%s'" % die)
        _record_machine_sig(die, str(ctx.get("config") or ""), _machine_sig(_die_prev, saved_live))
        return None                        # nothing die-level changed
    geo = new_geo
    d["geometry"] = geo
    try:
        from motor_ai_sim.routes.presets import _gen_thumb_svg
        thumb = _gen_thumb_svg(dict(geo))
        if thumb:
            d["thumb_svg"] = thumb
    except Exception:                      # thumbnail is cosmetic — never fatal
        pass
    _save_yaml(_die_file(die), d)
    log.info("family: die '%s' geometry snapshot synced from the live save "
             "(%d keys, Ø %s mm)", die, len(geo), geo.get("stator_diameter"))
    if _via_sig:
        log.info("family: die '%s' sheet changed by an edit of the machine its context left (not the sheet): keys written: %s",
                 die, ", ".join(sorted(k for k in geo if _die_prev.get(k) != geo.get(k))) or "-")
    _record_machine_sig(die, str(ctx.get("config") or ""), _machine_sig(geo, saved_live))
    return die


#: The winding keys of a configuration — FREE_GEO_KEYS minus the stack length.
#: A duty whose saved machine differs from the die in one of these (or in any
#: die key) was solved on a different winding: its saved results are stale.
WINDING_GEO_KEYS = tuple(k for k in FREE_GEO_KEYS if k != "motor_length")


def _find_geo_sig(node: Any, depth: int = 0) -> Optional[str]:
    """The first ``_geoSig`` string in a duty record (its ``summary`` first,
    then anything nested — runs, results).  None when the duty carries none."""
    if depth > 6:
        return None
    if isinstance(node, dict):
        s = node.get("_geoSig")
        if isinstance(s, str) and s.strip():
            return s
        keys = sorted(node.keys(), key=lambda k: 0 if k == "summary" else 1)
        for k in keys:
            r = _find_geo_sig(node[k], depth + 1)
            if r:
                return r
    elif isinstance(node, list):
        for x in node:
            r = _find_geo_sig(x, depth + 1)
            if r:
                return r
    return None


def duty_saved_geometry(duty: Optional[dict]) -> Dict[str, float]:
    """The machine a duty says it was LAST solved on: the ``solved_on`` stamp
    of its latest run (``note_duty_solved_build``), else its own ``geometry``
    dict, else the parsed ``_geoSig`` stamp of its records.  ``{}`` when it
    says nothing."""
    if not isinstance(duty, dict):
        return {}
    so = duty.get("solved_on")
    sig = so.get("_geoSig") if isinstance(so, dict) else None
    if not (isinstance(sig, str) and sig.strip()):
        sig = None
        g = duty.get("geometry")
        if isinstance(g, dict) and g:
            out = {k: v for k, v in g.items()
                   if isinstance(v, (int, float)) and not isinstance(v, bool)}
            # the OD-notch flag, in the stamp's own spelling (0 = off)
            from motor_ai_sim.geometry.motor_geometry import stator_outer_notches
            if "stator_outer_notches" in g and not stator_outer_notches(g):
                out["stator_outer_notches"] = 0.0
            return out
        sig = _find_geo_sig({k: v for k, v in duty.items()
                             if k not in ("geometry", "solved_on")})
    if not sig:
        return {}
    try:
        from motor_ai_sim.report import _parse_geo_sig
        return dict(_parse_geo_sig(sig) or {})
    except Exception:   # noqa: BLE001 — an unreadable stamp says nothing
        return {}


def duty_geometry_diff(die_doc: dict, cfg_doc: dict,
                       duty: Optional[dict]) -> List[Dict[str, Any]]:
    """``[{key, scope, live, duty}]`` — where the duty's saved machine differs
    from what loading it would put live (die geometry + config overrides).

    ``scope`` is ``"identity"`` (lamination Ø / topology), ``"die"`` (any other
    die key), ``"winding"`` (a configuration's wire keys) or ``"free"`` (the
    stack length — informational, never blocking).  Only keys BOTH sides carry
    as numbers are compared: a stamp that is silent on a key says nothing.

    INPUTS ONLY (2026-09-30).  Derived keys (the radii, slot_width, counts,
    angles, pitches) are not compared: they are functions of the inputs, so
    any real difference already shows up in an input key — and the die's
    STORED copies were stale on most dies (CIANO14 40 new: bore 12.1 stored
    for inputs that give 12.0), which made every duty of an unchanged machine
    read as "saved on a different geometry".  ``slot_hs`` is skipped too: the
    builder never reads it (``motor_geometry.UNUSED_GEOMETRY_KEYS``)."""
    from motor_ai_sim.geometry.motor_geometry import is_compared_geometry_input
    saved = duty_saved_geometry(duty)
    if not saved:
        return []
    live = dict((die_doc or {}).get("geometry") or {})
    live.update({k: v for k, v in ((cfg_doc or {}).get("geometry_overrides") or {}).items()
                 if v is not None})
    die_keys = set((die_doc or {}).get("geometry") or {}) - set(FREE_GEO_KEYS)
    out: List[Dict[str, Any]] = []
    for k in sorted(set(saved) & set(live)):
        # slot/pole totals count as derived only when BOTH sides carry the
        # segment form (motor_geometry.count_is_derived)
        if not is_compared_geometry_input(k, saved, live):
            continue
        lv, sv = live.get(k), saved.get(k)
        if (not isinstance(lv, (int, float)) or isinstance(lv, bool)
                or not isinstance(sv, (int, float)) or isinstance(sv, bool)):
            continue
        if abs(float(lv) - float(sv)) <= 1e-6 * max(1.0, abs(float(lv))):
            continue
        if k in DIE_IDENTITY_KEYS:
            scope = "identity"
        elif k in WINDING_GEO_KEYS:
            scope = "winding"
        elif k == "motor_length":
            scope = "free"
        elif k in die_keys:
            scope = "die"
        else:
            continue
        out.append({"key": k, "scope": scope, "live": lv, "duty": sv})
    # The OD-notch FLAG (a bool, so the numeric loop above skips it).  Only a
    # stamp that SAYS something is compared: stamps carry it only when the
    # notches were off, and an older stamp's silence says nothing.
    from motor_ai_sim.geometry.motor_geometry import (STATOR_OUTER_NOTCHES,
                                                      stator_outer_notches)
    # A configuration key (FREE_GEO_KEYS): the configuration's own build, the
    # scope its other free keys but the stack length are reported under.
    if STATOR_OUTER_NOTCHES in saved:
        _sv, _lv = stator_outer_notches(saved), stator_outer_notches(live)
        if _sv != _lv:
            out.append({"key": STATOR_OUTER_NOTCHES, "scope": "winding",
                        "live": _lv, "duty": _sv})
    return out


def _blocking(diffs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [x for x in diffs if x["scope"] != "free"]


class Activate(BaseModel):
    die: str
    config: str
    duty: Optional[str] = None
    #: Accepted for older clients only: absent or ``"keep_die"``.  A duty
    #: always opens on the configuration's CURRENT build, writes nothing, and
    #: answers ``geometry_stale: true`` with the diff (owner 2026-10-29: "and no
    #: questions asked").  Reverting the configuration or the die to a duty's
    #: older build is not part of loading at all any more — ``"apply_duty"`` is
    #: refused (422).
    geometry_choice: Optional[str] = None
    #: The caller's answer to the "a job is running" 409 (owner 2026-10-29: loading
    #: another motor while a sweep ran lost the sweep).  ``True`` = stop what is
    #: running in this workspace, then load; absent/``False`` = refuse with 409
    #: ``job_running`` and let the person decide.
    cancel_running: bool = False


#: The job states that mean "this workspace is busy".
_BUSY_STATES = ("running", "queued")


def _jobs_running_here() -> List[Dict[str, Any]]:
    """The running / queued jobs of the CALLER's workspace, as small plain dicts.

    Every kind counts - transient, coupled, thermal, mechanical, static3d and the
    optimizer's sweep / descent / refine / auto campaigns: all of them read the
    loaded machine while they run.  Never raises: a queue that cannot list is
    read as "nothing running" (the scan's own machine binding is the second net).
    """
    try:
        from motor_ai_sim import jobs as _JOBS
        live = getattr(_JOBS.queue(), "live_records", None)
        if live is None:
            return []
        import time as _time
        ws = _WS.workspace().id
        out = []
        for r in live():
            if r.ws_id != ws or r.state not in _BUSY_STATES:
                continue
            out.append({"run_id": r.run_id, "kind": r.kind, "state": r.state,
                        "target": dict(r.target or {}),
                        "elapsed_s": round(max(0.0, _time.time()
                                           - (r.started_at or r.queued_at or 0.0)), 1)})
        return out
    except Exception:                                   # noqa: BLE001
        log.debug("family: running jobs could not be listed", exc_info=True)
        return []


def _cancel_jobs_here(jobs: List[Dict[str, Any]], wait_s: float = 10.0) -> List[Dict[str, Any]]:
    """Stop ``jobs`` (the dialog's "Load without saving") and give them a moment to leave.

    The optimizer campaigns watch their own state flag, not the queue's cancel set,
    so they are stopped through their own Stop routes; everything else through
    ``jobs.cancel_run``.  Returns the jobs that were still running after
    ``wait_s`` - the load goes ahead anyway (each campaign also refuses to
    continue on another machine, see ``machine_binding``)."""
    import time as _time
    from motor_ai_sim import jobs as _JOBS
    for j in jobs:
        try:
            kind, rid = str(j.get("kind") or ""), str(j.get("run_id") or "")
            if kind.startswith("optimizer."):
                from motor_ai_sim.routes import optimization as _opt
                fn = {"optimizer.scan": _opt.scan_cancel,
                      "optimizer.descent": _opt.descent_cancel,
                      "optimizer.refine": _opt.refine_cancel}.get(kind)
                if fn is not None:
                    fn(rid)
            _JOBS.cancel_run(rid)
        except Exception as exc:                        # noqa: BLE001
            log.warning("family: could not cancel %s %s before the load: %s",
                        j.get("kind"), j.get("run_id"), exc)
    deadline = _time.time() + max(0.0, wait_s)
    while _time.time() < deadline:
        left = [j for j in _jobs_running_here() if j["run_id"] in {x["run_id"] for x in jobs}]
        if not left:
            return []
        _time.sleep(0.25)
    return [j for j in _jobs_running_here() if j["run_id"] in {x["run_id"] for x in jobs}]


def _solved_free_diffs(c: dict, geometry: Dict[str, Any]) -> list:
    """The free keys (stack, wire, turns ...) on which the SOLVED geometry differs from the configuration's own overrides, ``["key: stored -> solved"]``."""
    stored = c.get("geometry_overrides") or {}
    out = []
    for k in FREE_GEO_KEYS:
        sv, lv = stored.get(k), (geometry or {}).get(k)
        if lv is None:
            continue
        try:
            same = sv is not None and abs(float(sv) - float(lv)) <= 1e-9
        except (TypeError, ValueError):
            same = sv == lv
        if sv is None and k not in stored:
            continue                                             # the configuration states nothing for this key: the die's value stands
        if not same:
            out.append("%s: %s -> %s" % (k, sv, lv))
    return out


def _solved_build_sig(die_doc: dict, c: dict, geometry: Dict[str, Any]) -> str:
    """The build signature of the machine a run was SOLVED on: the configuration with its free keys read from the solved geometry.  Equal to ``_build_sig`` of the configuration
    when the solved machine is the configuration's own (the stamp then reads valid); a run solved on other free keys stamps another sig and reads "computed on an older build"
    (2026-12-08: the stamp was the configuration file's sig whatever machine had been solved)."""
    ov = dict(c.get("geometry_overrides") or {})
    for item in _solved_free_diffs(c, geometry):
        k = item.split(":", 1)[0]
        ov[k] = geometry[k]                                      # only a key that really differs: 150 and 150.0 are one machine
    return _build_sig(die_doc, dict(c, geometry_overrides=ov))


def take_solved_geometry_problem(die: str, cfg: str) -> Optional[str]:
    """Why a result solved on the LIVE machine must not be filed into this take's configuration: the live machine's free keys differ from the configuration's stored ones
    (the take does not carry them).  ``None`` when they agree or cannot be read - a check that cannot tell never refuses."""
    try:
        live = _plain(_live_cfg().get("geometry")) or {}
        c = _load_yaml(_cfg_file(die, cfg), "configuration")
        diffs = _solved_free_diffs(c, live)
        return ("the machine solved differs from configuration '%s/%s' in %s: set these keys in the take first (PATCH /api/family/config/%s/%s/free_keys) "
                "or load the configuration's own build" % (die, cfg, "; ".join(diffs[:6]), die, cfg)) if diffs else None
    except Exception:                                            # noqa: BLE001
        log.debug("family: solved-geometry check could not read the machines", exc_info=True)
        return None


@one_save_at_a_time
def note_duty_solved_build(geometry: Dict[str, Any], source: str) -> bool:
    """Stamp the loaded duty with the build a recorded run was JUST solved on.

    The duty's ``_geoSig`` used to come only from its saved EM summary, which
    only a duty Save rewrites.  A coupled run solved on the current build filed
    its own record but left that older stamp in place, so the duty kept
    reading "saved on a different geometry" (2026-10-29).  The stamp goes into
    ``solved_on`` on the duty entry; ``duty_saved_geometry`` reads it first.
    The EM summary itself is NOT replaced — if it is older, the panel still
    shows it as stale against the live machine, which is true.

    Written only when the stamp changes (each write snapshots the file into
    .history).  Never raises: bookkeeping must not fail a solve.
    """
    try:
        from motor_ai_sim.routes.presets import _geo_sig
        ctx = _read_ctx() or {}
        die, cfg, duty = ctx.get("die"), ctx.get("config"), ctx.get("duty")
        sig = _geo_sig(geometry or {})
        if not (die and cfg and duty and sig):
            return False
        p = _cfg_file(die, cfg)
        c = _load_yaml(p, "configuration")
        entry = next((x for x in (c.get("duties") or [])
                      if isinstance(x, dict) and x.get("name") == duty), None)
        if entry is None:
            return False
        if (entry.get("solved_on") or {}).get("_geoSig") == sig:
            return False
        entry["solved_on"] = {
            "_geoSig": sig,
            "build_sig": _solved_build_sig(_die_doc_for_sig(die), c, geometry),
            "at": datetime.now().isoformat(timespec="seconds"),
            "source": str(source),
        }
        _save_yaml(p, c)
        log.info("family: duty '%s/%s/%s' stamped as solved on the current "
                 "build (%s run)", die, cfg, duty, source)
        return True
    except Exception:   # noqa: BLE001 — never fails the run that called it
        log.debug("family: solved-build stamp not written", exc_info=True)
        return False


@router.post("/activate")
def activate(req: Activate, _w: dict = Depends(require_catalog_write)):
    """Mark die/config/duty as the machine now loaded in the editor.  Admin
    only since multi-user deploy: this stamps the SHARED .family_context.json
    (the owner's live editor state).  An ordinary user's ▶ loads the duty as
    a CLIENT-SIDE copy and never calls this.

    No silent die write (incident 2026-09-27 20:20: loading
    "CIANO14 12_40 Ø12 12s10p / L10 / rated" rewrote the die's winding and
    stack): when the duty's saved machine differs from the die + config in a
    die or winding key, the duty still loads on the configuration's CURRENT
    build, nothing is written, and the answer says ``geometry_stale: true``
    with the diff, so the saved results are shown as stale.  This used to be
    a 409 and a blocking dialog whose default button reverted the
    configuration to the duty's older build (owner 2026-10-29: "a duty must
    always open on the current geometry", "and no questions asked").
    Nothing in this load ever writes the duty's geometry back."""
    die = _check_name(req.die, "die")
    cfg = _check_name(req.config, "configuration")
    _require_die_write(die, _w, cfg)
    d = _load_yaml(_die_file(die), "die")
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    choice = (req.geometry_choice or "").strip() or None
    if choice not in (None, "keep_die"):
        raise HTTPException(422, detail={
            "code": "geometry_choice_removed",
            "message": "a duty always opens on the configuration's current "
                       "build; reverting to the duty's build is not supported"})
    # A RUNNING JOB IS NOT SILENTLY LOST (owner 2026-10-29: a 16-point sweep of one
    # machine was running when another was loaded; the rest of the sweep was solved
    # on the new machine).  Loading the SAME die / configuration / duty again moves
    # nothing and is always fine; anything else, with work running in this
    # workspace, is refused with a code the UI turns into its one short dialog -
    # unless the request already carries the person's answer.
    _cur = _read_ctx() or {}
    _same = (str(_cur.get("die") or "") == die and str(_cur.get("config") or "") == cfg
             and (_cur.get("duty") or None) == (req.duty or None))
    _cancelled: List[Dict[str, Any]] = []
    if not _same:
        _busy = _jobs_running_here()
        if _busy and not req.cancel_running:
            raise HTTPException(409, detail={
                "code": "job_running",
                "message": "a job is running in this workspace; loading another "
                           "machine would lose it",
                "jobs": _busy})
        if _busy:
            _cancelled = _busy
            _still = _cancel_jobs_here(_busy)
            if _still:
                log.warning("family: %d job(s) were still running when %s/%s was "
                            "loaded", len(_still), die, cfg)
    diffs: List[Dict[str, Any]] = []
    if req.duty:
        _duty = next((x for x in (c.get("duties") or [])
                      if isinstance(x, dict) and x.get("name") == req.duty), None)
        diffs = duty_geometry_diff(d, c, _duty)
    # The duty's saved results were computed on another build than the one
    # this load puts live — the caller shows them as stale, never as valid.
    geometry_stale = bool(_blocking(diffs))
    if geometry_stale:
        log.info("family: duty '%s/%s/%s' opened on the configuration's current "
                 "build; its saved results are stale (%s)", die, cfg, req.duty,
                 ", ".join(f"{x['key']} {x['duty']}→{x['live']}"
                           for x in _blocking(diffs)[:6]))
    import json
    try:
        _design_sig = catalog_design_sig(die, cfg)           # which version of the motor this workspace is loading (a later take compares it)
    except Exception:                                        # noqa: BLE001 - the sig is bookkeeping, never a reason to refuse a load
        _design_sig = None
    _write_ctx(
        json.dumps({"die": die, "config": cfg, "duty": req.duty,
                    "at": datetime.now().isoformat(timespec="seconds"),
                    **({"design_sig": _design_sig} if _design_sig else {})}),
        encoding="utf-8")
    # The duty's MESH fidelity block goes to the server's `mesh:` config too
    # (2026-09-09).  A browser adopts that block ONCE at boot
    # (web/src/lib/meshConfigSync.ts) — so a duty loaded through the API or
    # picked up by the follower left the server saying "4 sectors, 2.97 mm"
    # from the large-format machine while the 40 mm was live, and the user's next boot solved
    # a 12/14 machine with n_sectors = 4 ("n_sectors=4 is not a symmetry of
    # this machine").  The duty's block is the machine's own statement of how
    # it is run; the Mesh tab's later saves still overwrite it as before.
    mesh_synced = _sync_mesh_config_from_duty(c, req.duty)
    return {"ok": True, "die_locked": bool(d.get("locked", True)),
            "config_locked": bool(c.get("locked", False)),
            "mesh_synced": mesh_synced,
            "geometry_diffs": diffs, "geometry_choice": choice,
            "geometry_stale": geometry_stale,
            "cancelled_jobs": [{"run_id": j["run_id"], "kind": j["kind"]}
                               for j in _cancelled]}


@router.post("/cancel_running")
def cancel_running(_w: dict = Depends(require_catalog_write)):
    """Stop every job running in THIS workspace - the dialog's "Load without saving".

    The web asks before it loads another machine; when the person says to go on
    without keeping the running work, it stops that work FIRST (so the save steps
    that may come before the load, which also touch the context, are not refused
    by the ``job_running`` guard).  Same code path as ``activate``'s
    ``cancel_running``; owner / admin only, like activate."""
    jobs = _jobs_running_here()
    still = _cancel_jobs_here(jobs) if jobs else []
    return {"ok": True,
            "cancelled": [{"run_id": j["run_id"], "kind": j["kind"]} for j in jobs],
            "still_running": [{"run_id": j["run_id"], "kind": j["kind"]} for j in still]}


#: The duty block's panel keys → the server mesh config's keys, and their types.
_DUTY_MESH_TO_CONFIG = (("mesh.meshSize", "mesh_size_mm", float),
                        ("mesh.minSize", "min_size_mm", float),
                        ("mesh.outerAir", "outer_air_factor", float),
                        ("mesh.gapLayers", "gap_layers", float),
                        ("mesh.nSectors", "n_sectors", int))


def duty_mesh_patch(duty: Optional[dict]) -> Dict[str, Any]:
    """The server mesh-config patch a duty's `mesh` block amounts to — only the
    five fidelity keys the browser's boot sync reads, only when the block
    carries a finite number for them.  Pure, so it is pinned by a test."""
    m = (duty or {}).get("mesh") if isinstance(duty, dict) else None
    if not isinstance(m, dict):
        return {}
    out: Dict[str, Any] = {}
    for src, dst, typ in _DUTY_MESH_TO_CONFIG:
        v = m.get(src)
        if v is None or v == "" or isinstance(v, bool):
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f != f or f in (float("inf"), float("-inf")):
            continue
        out[dst] = typ(round(f)) if typ is int else float(f)
    return out


def _sync_mesh_config_from_duty(c: dict, duty_name: Optional[str]) -> bool:
    """Write the named duty's mesh fidelity keys into the server mesh config.

    Never fails the activation: a mesh block that cannot be written (a config
    mid-write, a read-only file) is logged and reported as ``False`` — the
    context is stamped either way, exactly as it was before this existed.
    """
    if not duty_name:
        return False
    duty = next((x for x in (c.get("duties") or [])
                 if isinstance(x, dict) and x.get("name") == duty_name), None)
    patch = duty_mesh_patch(duty)
    if not patch:
        return False
    try:
        from motor_ai_sim.api import MeshConfigPatch, update_mesh_config
        update_mesh_config(MeshConfigPatch(**patch))
        return True
    except Exception as exc:  # noqa: BLE001 — the context stamp must not depend on it
        log.warning("family: activate could not sync the duty's mesh block "
                    "into the mesh config: %s", exc)
        return False


class Deactivate(BaseModel):
    reason: Optional[str] = None


@router.post("/deactivate")
def deactivate(req: Deactivate, _w: dict = Depends(require_catalog_write),
               authorization: str = Header(default=None)):
    """No die is active any more — the editor is about to hold a machine that
    is not a catalog duty (a Compare row, a private "my motor" copy, a preset).

    The ONE rule that ends the clobber family for good: only ▶ (activate +
    apply) may make a die active; every other whole-machine load releases the
    context FIRST.  With no active die there is nothing for the geometry save
    to sync into, so a foreign machine can never be written over a die — not
    even one that happens to share its diameter and topology (a modified
    private copy of the same 85 mm, which the identity guard cannot tell
    apart).  The header strip then says "no die active" instead of lying.
    """
    try:
        _by = str(caller_identity(authorization).get("id") or "") or None
    except Exception:            # noqa: BLE001 — the name is a courtesy, never a blocker
        _by = None
    was = release_context(req.reason or "whole-machine load outside the catalog", by=_by)
    return {"ok": True, "released_from": was}


class Reattach(BaseModel):
    die: str
    config: str
    duty: Optional[str] = None


@router.post("/reattach")
def reattach(req: Reattach, _w: dict = Depends(require_catalog_write)):
    """Make die/config/duty ACTIVE again WITHOUT loading anything.

    The way back from a released context when the live machine IS that die's
    lamination (the identity keys match — e.g. the pole count was put back):
    the optimised geometry on screen stays exactly as it is, the context is
    stamped, and the strip's ordinary "Save to <duty>" works on it.  Unlike
    ▶/activate: no geometry PUT, no winding / materials / simulation PATCH,
    no mesh-block sync — the machine is not replaced by the catalog copy.

    404 when the die / configuration / duty does not exist; 409 with the
    identity diffs when the live machine is NOT this lamination (that case is
    "Save as new die", never a re-attach).  An UNLOCKED die adopts the live
    shape into its snapshot (the same sync every geometry save performs), so
    the catalog card and build_sig describe the machine that is now active.
    """
    die = _check_name(req.die, "die")
    cfg = _check_name(req.config, "configuration")
    _require_die_write(die, _w, cfg)
    d = _load_yaml(_die_file(die), "die")
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    duty = None
    if req.duty:
        duty = _check_name(req.duty, "duty")
        if not any(isinstance(x, dict) and x.get("name") == duty
                   for x in (c.get("duties") or [])):
            raise HTTPException(404, detail=f"duty '{duty}' not found in {die}/{cfg}")
    geo = _plain(_live_cfg().get("geometry")) or {}
    diffs = die_identity_diffs(d.get("geometry") or {}, geo)
    if diffs:
        raise HTTPException(409, detail=(
            "the live machine is not die '%s': %s — it is a different "
            "lamination; save it as a NEW die instead of re-attaching."
            % (die, "; ".join(f"{x['label']} {x['die']} → {x['live']}" for x in diffs))))
    import json as _json
    _write_ctx(
        _json.dumps({"die": die, "config": cfg, "duty": duty,
                     "at": datetime.now().isoformat(timespec="seconds")}),
        encoding="utf-8")
    synced = None
    try:
        synced = sync_active_die_geometry(dict(geo))
    except Exception as _se:          # noqa: BLE001 — the re-attach already happened
        log.warning("family: reattach could not sync the die snapshot: %s", _se)
    log.info("family: context RE-ATTACHED to '%s/%s/%s' without a load (live "
             "machine kept; die snapshot %s)", die, cfg, duty,
             "synced" if synced else "left as is")
    return {"ok": True, "die": die, "config": cfg, "duty": duty,
            "die_locked": bool(d.get("locked", True)),
            "config_locked": bool(c.get("locked", False)),
            "die_synced": bool(synced)}


class SaveAsNewDie(BaseModel):
    name: Optional[str] = None           # the new die's name: REQUIRED (a die is never made under a name the server picked)
    config: Optional[str] = None         # default: the released configuration's name
    duty: Optional[str] = None           # default: the released duty's name, else "rated"
    mode: Optional[str] = None           # "motor" | "generator"; default: the live Simulation mode
    note: Optional[str] = None


@router.post("/save_as_new_die")
@one_save_at_a_time
def save_as_new_die(req: SaveAsNewDie, _w: dict = Depends(require_catalog_write)):
    """Keep the machine on screen when it is no longer the active die's
    lamination: a NEW die from the live geometry (unlocked, provenance
    recorded), ONE configuration from the live build (stack, wire, winding,
    materials, parts — `POST /config`'s own snapshot) and ONE duty at the live
    operating point (`POST /duty` with from_current) — then the new triple is
    made ACTIVE, so the strip's ordinary "Save to duty" can record the last
    run's results into it.

    This is the way out of the dead end of 2026-09-20 12:47: the identity
    guard released 'CIANO14 50 edited' when poles/segment went 7 → 8, the strip
    offered only "press ▶ in Motors", and ▶ would have overwritten the
    optimised geometry.  Nothing here touches the released die or the live
    config; it only writes the new die's folder and the context file.
    """
    rel = released_state() or {}
    # A die is made only on an explicit request that NAMES it (owner 2026-11-12, again 2026-12-08: an archived "<die> vadim" copy was
    # re-created by an Apply that sent no name).  The dialogs propose a name (GET /die_name) and send what the user confirmed.
    if not str(req.name or "").strip():
        raise HTTPException(422, detail={"code": "new_die_requires_name",
                                         "message": "a die is saved only under a name given with the request: name it, then save"})
    name = _caller_die_name(_check_name(str(req.name).strip(), "die"), _w.get("authorization"))
    if req.mode is not None and req.mode not in ("motor", "generator"):
        raise HTTPException(422, detail="mode must be 'motor' or 'generator'")
    if _die_file(name).exists() or (_ws_layering() and _ws_resolve_die_dir(name) is not None):
        raise HTTPException(409, detail=f"die '{name}' already exists — pick another name")
    live = _live_cfg()
    geo = _plain(live.get("geometry"))
    if not geo:
        raise HTTPException(500, detail="live config has no geometry block")
    sim = _sim_of(live)
    _cfg_src = req.config or rel.get("released_config")
    if not _cfg_src:
        try:
            _cfg_src = "L%g" % float(geo.get("motor_length"))
        except (TypeError, ValueError):
            _cfg_src = "L-new"
    cfg_name = _check_name(str(_cfg_src), "configuration")
    if cfg_name == "die":
        raise HTTPException(422, detail="'die' is reserved")
    duty_name = _check_name(str(req.duty or rel.get("released_duty") or "rated"), "duty")
    mode = req.mode or (str(sim.get("mode") or "").lower()
                        if str(sim.get("mode") or "").lower() in ("motor", "generator")
                        else "motor")
    try:
        from motor_ai_sim.routes.presets import _gen_thumb_svg
        thumb = _gen_thumb_svg(dict(geo))
    except Exception:                      # noqa: BLE001 — thumbnail is cosmetic
        thumb = None
    die_doc: Dict[str, Any] = {
        "name": name,
        "locked": False,                   # a new lamination is a work in progress
        "created": datetime.now().isoformat(timespec="seconds"),
        "created_by": _who_ident(_w),      # the take rule's 'new motor' exception names its creator
        "daxis_deg": sim.get("daxis_deg"),
        "thumb_svg": thumb,
        "geometry": dict(geo),
    }
    if rel.get("released_from"):
        die_doc["derived_from"] = {
            "die": rel.get("released_from"), "config": rel.get("released_config"),
            "duty": rel.get("released_duty"), "reason": rel.get("reason"),
            "changed": [f"{x['key']} {x['die']} → {x['live']}"
                        for x in (rel.get("die_diffs") or [])],
        }
    if req.note:
        die_doc["note"] = str(req.note)
    _save_yaml(_die_file(name), die_doc)
    role = "generator" if mode == "generator" else "motor"
    cfg_name, cfg_doc = _config_doc_from_live(name, cfg_name, role, live)
    _save_yaml(_cfg_file(name, cfg_name), cfg_doc)
    # The duty: the SAME route the strip's save uses, so the operating point,
    # the terminal connection and the L-name rule are read exactly once.
    out = _upsert_duty(DutyCreate(die=name, config=cfg_name,
                                  duty=DutySpec(name=duty_name, mode=mode,
                                                from_current=True,
                                                note=req.note or "")), _w)      # this IS the live machine: no target check
    cfg_name = str(out.get("config") or cfg_name)
    _autolink_new_config(name, cfg_name, _w, copied_from=(rel.get("released_from") or None),
                         source_config=(rel.get("released_config") or None))
    import json as _json
    _write_ctx(
        _json.dumps({"die": name, "config": cfg_name, "duty": duty_name,
                     "at": datetime.now().isoformat(timespec="seconds")}),
        encoding="utf-8")
    log.info("family: NEW die '%s' saved from the live machine (Ø %s, %s keys; "
             "%s) — configuration '%s', duty '%s'; context now active on it",
             name, geo.get("stator_diameter"), len(geo),
             ("derived from '%s': %s" % (rel.get("released_from"),
                                         "; ".join(die_doc.get("derived_from", {})
                                                   .get("changed") or ["no identity diff"]))
              if rel.get("released_from") else "no released context"),
             cfg_name, duty_name)
    _cc_new = _live_winding_healed(live)[1]
    return {"ok": True, "die": name, "config": cfg_name, "duty": duty_name,
            **({"coil_count_corrected": _cc_new} if _cc_new else {}),
            "derived_from": die_doc.get("derived_from"),
            "topology": {"stator_diameter": geo.get("stator_diameter"),
                         "num_slots": geo.get("num_slots"),
                         "num_poles": geo.get("num_poles")}}


@router.get("/context")
def context(response: Response, authorization: str = Header(default=None)):
    """WHAT is loaded in the editor right now — die / configuration / duty —
    plus the duty's stored operating point so the header strip can flag when
    the panel has drifted off it."""
    who = caller_identity(authorization)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Authorization"
    ctx = _read_ctx()
    if not ctx:
        # A RELEASED context says why (identity guard or an explicit
        # deactivate) so the strip can show "no die active" honestly instead
        # of vanishing without a word — and, since 2026-09-20, HOW the live
        # machine differs from the released die, so the strip can offer the
        # ways to keep the work (save as new die / new configuration / reload)
        # instead of the "press ▶" dead end.
        _rel: Dict[str, Any] = {}
        try:
            _rel = released_state() or {}
        except Exception:   # noqa: BLE001 — no file, no story
            _rel = {}
        if _rel and not may_see_die(catalog_access(authorization),
                                    str(_rel.get("released_from") or "")):
            _rel = {}
        return {"active": False, "can_write": _can_write_catalog(who), **_rel}
    die, cfg = str(ctx.get("die") or ""), str(ctx.get("config") or "")
    duty = ctx.get("duty")
    # A die the caller was not granted does not exist for them — including in
    # the "what is loaded" strip, which would otherwise name it and hand out
    # its build and operating point.
    if not may_see_die(catalog_access(authorization), die):
        return {"active": False, "can_write": _can_write_catalog(who)}
    if not may_see_config(catalog_access(authorization), die, cfg):
        # a private configuration is, for this caller, a deleted one - the
        # same answer the next lines give for a missing file
        return {"active": False, "can_write": _can_write_catalog(who),
                "note": "context points at a deleted die/configuration"}
    try:
        d = _load_yaml(_die_file(die), "die")
        c = _load_yaml(_cfg_file(die, cfg), "configuration")
    except HTTPException:
        return {"active": False, "can_write": _can_write_catalog(who),
                "note": "context points at a deleted die/configuration"}
    point = None
    if duty:
        point = next((x for x in (c.get("duties") or [])
                      if x.get("name") == duty), None)
    return {
        "active": True, "die": die, "config": cfg, "duty": duty,
        "die_locked": bool(d.get("locked", True)),
        "config_locked": bool(c.get("locked", False)),
        "can_write": _can_write_catalog(who),
        # The keys a die-lock leaves editable — ONE source of truth for the
        # Geometry tab's read-only greying (must match the PUT guard).
        "free_keys": list(EDITABLE_UNDER_DIE_LOCK),
        # The keys that make this die THIS die: the Geometry table flags them
        # ("die-defining — changing it makes a new die") and the sweep/optimizer
        # pickers refuse to vary them without "allow new lamination".
        "die_keys": list(DIE_IDENTITY_KEYS),
        # Set once, by the auto-transition that just landed this die/config —
        # the strip's one-line "moved to X (poles/segment 7 → 8); the original
        # die is untouched" and nothing else: it is NOT cleared on later reads,
        # so refreshing the tab still explains why the strip's name changed
        # (cleared only by the next /activate, which stamps a fresh context).
        "transitioned_from": ctx.get("transitioned_from"),
        # This configuration's wire stack cuts another coil pocket than its die has (owner 2026-11-13):
        # the strip's one-line warning.  None = the slot is the die's.
        "slot_mismatch": config_slot_mismatch(die, cfg, d.get("geometry") or {},
                                              c.get("geometry_overrides") or {}),
        # The supply this machine is designed around.  The Simulation tab's PWM
        # source prefills V_bus from it: a DC-link voltage typed by hand is a
        # number nobody checks against the pack that is actually there, and the
        # ripple a PWM run reports scales directly with it.
        "battery": c.get("battery"),
        # The bearings this machine is built with — the input to the SKF
        # frictional-moment model behind the "Bearings" and "Windage" cells on
        # the Electromagnetic summary and the mechanical rows in the datasheet.
        # Absent = not decided yet, which is NOT the same as zero loss.  The
        # CAD thermal_path only behind the full-construction gate (R1).
        "bearings": _bearings_for_caller(c.get("bearings"), authorization),
        "duty_point": (None if point is None else {
            "current_arms": point.get("current_arms"), "rpm": point.get("rpm"),
            "gamma_deg": point.get("gamma_deg"), "mode": point.get("mode", "motor"),
        }),
        # SHORT-TIME OR CONTINUOUS, per duty of this configuration (owner
        # 2026-10-19) — the strip labels the loaded duty and its dropdown.
        "duty_classes": _active_duty_classes(die, cfg, c),
        # The SAVED build — the strip compares the live geometry against it
        # and shows the effective name (M1-L220, amber) while unsaved.
        "build": {
            "stack_mm": (c.get("geometry_overrides") or {}).get("motor_length"),
            "wire_height_mm": (c.get("geometry_overrides") or {}).get("wire_height"),
            "turns": (c.get("geometry_overrides") or {}).get("num_wires_per_slot"),
        },
    }


def _active_duty_classes(die: str, cfg: str, c: dict) -> Dict[str, Any]:
    """``{name: {duty_class, duty_label, short_time?}}`` — never fails the
    context read."""
    try:
        from motor_ai_sim import duty_results as _dr
        classes = config_classes(c, _dr.get(die, cfg))
        return {n: _duty_class_kv(n, k) for n, k in classes.items() if k}
    except Exception:                                       # noqa: BLE001
        log.debug("duty classes could not be read", exc_info=True)
        return {}


class LockPatch(BaseModel):
    locked: bool


@router.patch("/die/{die}/lock")
@one_save_at_a_time
def lock_die(die: str, req: LockPatch, _w: dict = Depends(require_catalog_write)):
    die = _check_name(die, "die")
    _require_die_write(die, _w)
    if not req.locked:
        from motor_ai_sim import motor_revisions as _mr
        _mr.refuse_unlock_die(die)         # the lamination of a replaced product revision stays locked
    d = _load_yaml(_die_file(die), "die")
    d["locked"] = bool(req.locked)
    _save_yaml(_die_file(die), d)
    log.info("family: die '%s' %s", die, "locked" if req.locked else "UNLOCKED")
    return {"ok": True, "locked": bool(req.locked)}


@router.patch("/config/{die}/{cfg}/lock")
@one_save_at_a_time
def lock_config(die: str, cfg: str, req: LockPatch,
                _w: dict = Depends(require_catalog_write)):
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    c["locked"] = bool(req.locked)
    _save_yaml(_cfg_file(die, cfg), c)
    log.info("family: configuration '%s/%s' %s", die, cfg,
             "locked" if req.locked else "UNLOCKED")
    return {"ok": True, "locked": bool(req.locked)}


class PartMaterialPut(BaseModel):
    part: str
    material: Optional[str] = None       # None / "" = back to the documented default


@router.get("/die/{die}/part_materials")
def get_part_materials(die: str, config: Optional[str] = None, authorization: str = Header(default=None)):
    """Materials tab "Full" (owner 2026-10-14): the WHOLE motor part by part.  The ACTIVE parts (the electromagnetic
    assignment of the configuration, shown read-only here) plus every non-active part the motor's CAD bill of materials
    lists (holders, rings, carrier, bearings, screws, phase board), each with its material, mass and role.  A motor with
    no built BOM lists only what its configuration names; no part is invented.  ``choices`` = the materials a part may
    be given.  Nothing is written.

    The per-part breakdown (materials + masses of every part) is the full construction, like the part tree and the BOM:
    the same NDA + verification gate (``routes.construction.require_full_construction``, security review 2026-10-20),
    after the die / configuration 404s - a hidden and a missing configuration still answer alike.  The motor's MASS
    figure (``mass_summary`` of the catalog / Configure) stays public; only this breakdown is gated."""
    from motor_ai_sim import part_materials as _pm
    from motor_ai_sim.modules import motor_mass as _mm
    from motor_ai_sim.routes.construction import require_full_construction
    die = _check_name(die, "die")
    who = _require_die_access(die, authorization)
    ddir = _die_dir(die)
    cfg = _check_name(config, "configuration") if config else None
    if cfg is None:
        names = sorted(p.stem for p in ddir.glob("*.yaml")
                       if p.name != "die.yaml" and may_see_config_file(who, die, p.stem, p))
        if not names:
            raise HTTPException(404, detail=f"die '{die}' has no configuration")
        cfg = names[0]
    require_full_construction(authorization, "The full parts list needs the signed NDA and a verified account.")
    out: dict = {"die": die, "config": cfg, "can_write": _can_write_catalog(who)}
    try:
        if config and not config_allowed(who, die, cfg):
            # a PRIVATE configuration reads exactly like a missing one
            raise _mm.MotorMassError(f"configuration {cfg!r} of die {die!r} not found")
        fl = _mm.full_part_list(die, cfg, dies_dir=ddir.parent)
        # THE part tree (motor_ai_sim.part_tree): the same ids / names / groups / order in every surface
        from motor_ai_sim import part_tree as _pt
        tree = _pt.build(fl["parts"], kit=bool(fl.get("kit")))
        by_id = {p["id"]: p for p in tree["parts"]}
        out.update(fl)
        out["parts"] = [{**r, **{k: by_id[r["key"]][k] for k in ("id", "name", "group", "names", "glb", "order")}}
                        for r in sorted((r for r in fl["parts"] if r["key"] in by_id), key=lambda r: by_id[r["key"]]["order"])]
        out["groups"] = tree["groups"]
    except _mm.MotorMassError as exc:
        out.update({"available": False, "reason": str(exc), "parts": []})
        return out
    out["available"] = True
    out["choices"] = _pm.choices()
    out["non_active_keys"] = sorted(_pm.mechanical_parts())
    return out


@router.put("/die/{die}/part_materials")
@one_save_at_a_time
def put_part_material(die: str, req: PartMaterialPut, _w: dict = Depends(require_catalog_write)):
    """Choose the material of ONE non-active part, saved with the DIE (``die.yaml`` ``part_materials``) - the same
    permission rule as every catalog write.  The electromagnetic simulation never reads this block: it keeps the
    configuration's active assignment, the geometry and its signature untouched."""
    from motor_ai_sim import part_materials as _pm
    from motor_ai_sim.routes.construction import require_full_construction
    die = _check_name(die, "die")
    _require_die_write(die, _w)
    _load_yaml(_die_file(die), "die")                                   # 404 for a missing die first
    require_full_construction(_w.get("authorization"), "The full parts list needs the signed NDA and a verified account.")
    part = str(req.part or "").strip()
    if part not in _pm.mechanical_parts():
        raise HTTPException(400, detail=f"'{part}' is not a non-active part (valid: {sorted(_pm.mechanical_parts())}); "
                                        "the active parts are assigned through the material assignment")
    mat = (req.material or "").strip()
    if mat:
        try:
            card = _pm.resolve(mat)
        except _pm.UnknownPartMaterial:
            raise HTTPException(422, detail=f"unknown material '{mat}'")
        if card.category == "coolant" or card.get("density_kg_m3") is None:
            raise HTTPException(422, detail=f"'{mat}' cannot be the material of a solid part")
    d = _load_yaml(_die_file(die), "die")
    pmats = dict(d.get("part_materials") or {})
    if mat:
        pmats[part] = mat
    else:
        pmats.pop(part, None)
    if pmats:
        d["part_materials"] = pmats
    else:
        d.pop("part_materials", None)
    _save_yaml(_die_file(die), d)
    log.info("family: die '%s' part '%s' material -> %s", die, part, mat or "(default)")
    return {"ok": True, "die": die, "part": part, "material": mat or None, "part_materials": pmats}


class DefaultDutyPatch(BaseModel):
    duty: str


@router.patch("/config/{die}/{cfg}/default_duty")
@one_save_at_a_time
def set_default_duty(die: str, cfg: str, req: DefaultDutyPatch,
                     _w: dict = Depends(require_catalog_write)):
    """Choose which mode the Motors row shows and loads for this configuration
    (owner 2026-10-13).  Must name an existing duty."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    name = str(req.duty or "").strip()
    if not any(isinstance(d, dict) and d.get("name") == name
               for d in (c.get("duties") or [])):
        raise HTTPException(404, detail=f"duty '{name}' not found in {die}/{cfg}")
    c["default_duty"] = name
    _save_yaml(_cfg_file(die, cfg), c)
    log.info("family: default duty of '%s/%s' is now '%s'", die, cfg, name)
    return {"ok": True, "default_duty": name}


class ApplicationsPut(BaseModel):
    applications: List[str]              # the first entry is the default application


@router.put("/config/{die}/{cfg}/applications")
@one_save_at_a_time
def set_config_applications(die: str, cfg: str, req: ApplicationsPut,
                            _w: dict = Depends(require_catalog_write)):
    """Admin: set what a configuration is for (owner 2026-10-13).  Edits ONLY the
    ``applications`` line of the file the configuration actually lives in (the same resolution
    as every family read), atomically and keeping the file's mode, after a backup, and records
    it in the admin audit.  The first entry of the list is the default application."""
    from motor_ai_sim import admin_audit as _AA
    from motor_ai_sim.applications import (ApplicationsError, validate_applications,
                                           write_applications_file)
    if not _w.get("is_admin"):
        raise HTTPException(403, detail="only an admin may change a configuration's applications")
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    # The take rule of every catalogue write (``_take_guard`` through ``_require_die_write``): a motor somebody holds is written by its holder only, with the take id
    # (the first version asked ``_die_in_take``, which only knows the take layer of the CALLER's own request, so a second account passed - found 2026-12-01).
    _require_die_write(die, _w, cfg)
    try:
        apps = validate_applications(req.applications)
        if not apps:
            raise ApplicationsError("applications must list at least one of "
                                    + ", ".join(APPLICATIONS))
    except ApplicationsError as exc:
        raise HTTPException(422, detail=str(exc))
    p = _cfg_file(die, cfg)
    if not p.is_file():
        raise HTTPException(404, detail=f"configuration '{cfg}' not found under die '{die}'")
    try:
        old, backup = write_applications_file(p, apps)
    except ApplicationsError as exc:
        raise HTTPException(422, detail=str(exc))
    if backup:
        _take_refresh(p)                           # the holder's own write moves the fingerprint of the take that covers this configuration
        actor = str((_w.get("user") or {}).get("email") or "local-dev").strip().lower()
        _AA.record(actor, "config.applications", f"{die}/{cfg}",
                   details={"from": old, "to": apps, "file": str(p)})
        log.info("family: applications of '%s/%s' %s -> %s", die, cfg, old, apps)
    return {"ok": True, "die": die, "config": cfg, "applications": apps,
            "application": apps[0], "changed": bool(backup)}


class BatteryPatch(BaseModel):
    chemistry: Optional[str] = None  # "NMC" | "LiFePO4" | free text
    cells: int                       # series cell count
    v_cell_min: float                # per-cell, discharged [V]
    v_cell_nom: Optional[float] = None
    v_cell_max: float                # per-cell, fully charged [V]
    # ── CHARGE SIDE (2026-09-01) ─────────────────────────────────────────
    # A pack that only knows its voltages answers "does the inverter have
    # headroom?" and nothing else.  Charging THROUGH the bridge asks how many
    # amps go in, at what C-rate, and how far the bus rises while they do —
    # every one of which is a resistance or a capacity.  All optional: a PATCH
    # that omits them keeps whatever the yaml holds, and a pack that has never
    # been told them gets the chemistry placeholder (simulation/battery.py),
    # flagged as a placeholder wherever it is shown.
    n_parallel: Optional[int] = None       # parallel strings (NP), default 1
    r_int_mohm: Optional[float] = None     # PER CELL [mΩ]
    capacity_ah: Optional[float] = None    # per string [Ah]
    i_charge_max_a: Optional[float] = None  # pack charge limit [A]; default 1 C


@router.patch("/config/{die}/{cfg}/battery")
@one_save_at_a_time
def set_battery(die: str, cfg: str, req: BatteryPatch,
                _w: dict = Depends(require_catalog_write)):
    """The supply the configuration is built to run from — given per CELL
    (chemistry, series count, min/nom/max cell voltage); pack totals are
    derived and stored alongside.  Duties are judged against the pack: the
    inverter needs V_DC >= the duty's line peak.

    The charge-side fields (internal resistance, capacity, charge-current
    limit) are what a GENERATOR duty needs: with the machine feeding this pack
    through the bridge, V_bus = V_oc + I_charge·R_pack, and the C-rate is the
    number that says whether the pack will accept what the machine can make."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    if not (req.cells >= 1):
        raise HTTPException(422, detail=f"cell count must be >= 1, got {req.cells}")
    if not (req.v_cell_max >= req.v_cell_min > 0):
        raise HTTPException(422, detail=(
            f"cell voltage range is nonsense: min={req.v_cell_min}, "
            f"max={req.v_cell_max} — need 0 < min <= max"))
    nom = req.v_cell_nom if req.v_cell_nom is not None else None
    if nom is not None and not (req.v_cell_min <= nom <= req.v_cell_max):
        raise HTTPException(422, detail=(
            f"nominal cell voltage {nom} is outside [{req.v_cell_min}, "
            f"{req.v_cell_max}]"))
    for _f, _v in (("n_parallel", req.n_parallel), ("r_int_mohm", req.r_int_mohm),
                   ("capacity_ah", req.capacity_ah),
                   ("i_charge_max_a", req.i_charge_max_a)):
        if _v is not None and not (float(_v) >= (1 if _f == "n_parallel" else 0)):
            raise HTTPException(422, detail=(
                f"battery.{_f} must be "
                + ("at least 1" if _f == "n_parallel" else "non-negative")
                + f"; got {_v}"))
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    _prev = dict(c.get("battery") or {})
    n = int(req.cells)

    def _keep(field, val):
        """A PATCH that omits a charge-side field keeps what the yaml holds.
        Sending it as null is the only way to clear it back to the placeholder
        — silently resetting a measured r_int because the dialog did not carry
        the field would be the worst kind of substitution."""
        return _prev.get(field) if val is None else val

    c["battery"] = {
        "chemistry": (req.chemistry or "").strip() or None,
        "cells": n,
        "v_cell_min": round(float(req.v_cell_min), 3),
        "v_cell_nom": (round(float(nom), 3) if nom is not None else None),
        "v_cell_max": round(float(req.v_cell_max), 3),
        # pack totals — what the duty voltage check reads
        "v_min": round(n * float(req.v_cell_min), 1),
        "v_nom": (round(n * float(nom), 1) if nom is not None else None),
        "v_max": round(n * float(req.v_cell_max), 1),
    }
    # Charge side: written ONLY when there is something to write, so a pack
    # nobody has given these to keeps a yaml block byte-identical to the one it
    # has always had — and reads back through the placeholder path.
    for _f, _v in (("n_parallel", _keep("n_parallel", req.n_parallel)),
                   ("r_int_mohm", _keep("r_int_mohm", req.r_int_mohm)),
                   ("capacity_ah", _keep("capacity_ah", req.capacity_ah)),
                   ("i_charge_max_a", _keep("i_charge_max_a", req.i_charge_max_a))):
        if _v is None:
            continue
        c["battery"][_f] = (int(_v) if _f == "n_parallel"
                            else round(float(_v), 4))
    _save_yaml(_cfg_file(die, cfg), c)
    log.info("family: battery on '%s/%s': %s", die, cfg, c["battery"])
    return {"ok": True, "battery": c["battery"]}


class LimitsPatch(BaseModel):
    winding_c: Optional[float] = None    # the project's winding limit [°C]; null clears it (owner 2026-10-26)
    winding_peak_c: Optional[float] = None   # the winding limit for a short PEAK (S2) [°C]; null clears it (owner 2026-10-27)


@router.patch("/config/{die}/{cfg}/limits")
@one_save_at_a_time
def set_limits(die: str, cfg: str, req: LimitsPatch,
               _w: dict = Depends(require_catalog_write)):
    """The configuration's own WINDING LIMIT (owner 2026-10-26, 180 °C for every verdict of a project).  Read by every
    limit check, the S1 search, the S2 time-to-limit, the duty cycle and the report (``winding_limit``); a
    configuration without it keeps the project defaults.  ``winding_c: null`` clears it.

    ``winding_peak_c`` (owner 2026-10-27) is the SEPARATE limit of a short peak - the S2 time-to-limit and the "peak
    duration" requirement; every continuous verdict keeps ``winding_c``.  A configuration that states none has its peak
    limit equal to ``winding_c``.  A field that is NOT SENT is left unchanged, an explicit ``null`` clears it; the
    full ``limits`` block is returned."""
    from motor_ai_sim import winding_limit as _wl
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    sent = set(getattr(req, "model_fields_set", None) or getattr(req, "__fields_set__", None) or ())
    v, why = _wl.validate(req.winding_c) if "winding_c" in sent else (None, None)
    if why:
        raise HTTPException(422, detail=why)
    vp, why = (_wl.validate(req.winding_peak_c, "peak winding limit")
               if "winding_peak_c" in sent else (None, None))
    if why:
        raise HTTPException(422, detail=why)
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    lim = dict(c.get(_wl.LIMITS_KEY) or {})
    for key, name, val in ((_wl.WINDING_KEY, "winding_c", v), (_wl.WINDING_PEAK_KEY, "winding_peak_c", vp)):
        if name not in sent:
            continue
        if val is None:
            lim.pop(key, None)
        else:
            lim[key] = round(float(val), 1)
    cont, pk = _wl._num(lim.get(_wl.WINDING_KEY)), _wl._num(lim.get(_wl.WINDING_PEAK_KEY))
    if cont is not None and pk is not None and pk < cont:
        raise HTTPException(422, detail="the peak winding limit (%g °C) must not be below the winding limit (%g °C)"
                                        % (pk, cont))
    if lim:
        c[_wl.LIMITS_KEY] = lim
    else:
        c.pop(_wl.LIMITS_KEY, None)
    _save_yaml(_cfg_file(die, cfg), c)
    log.info("family: limits on '%s/%s': %s", die, cfg, lim)
    return {"ok": True, "limits": lim}


# ── the configuration's own coil (owner 2026-11-02: «все бери из Fusion») ────
# Machines on one die with one wire can still have different coils in their
# Fusion models (a motor and two generators on one shared die).  The inner bend
# radius ``wire_beng_r`` and the straight overhang ``coil_straight_extra`` used
# to come only from the die's geometry (or the coil rule), so one die-level
# edit moved all of them.  A configuration now keeps its own in the
# ``coil_overrides`` block: it wins over the die, an absent key keeps the die's
# value (coil_build.coil_parameters).  The block is NOT a geometry override: it
# never reaches the live geometry (PUT /api/geometry), so loading a sibling
# configuration never carries this one's coil along — the coil is read from the
# configuration document of the machine a computation is for.


def _config_coil_view(die: str, cfg: str, die_doc: dict, c: dict) -> Dict[str, Any]:
    """What ``GET .../coil`` answers: the stored block, the die's values, the
    coil k_end is billed at for this configuration, and k_end itself."""
    from motor_ai_sim import coil_build as _cb
    die_geo = dict((die_doc or {}).get("geometry") or {})
    view: Dict[str, Any] = {
        "die": die, "config": cfg, "locked": bool(c.get("locked", False)),
        "block": _cb.CONFIG_COIL_BLOCK, "keys": list(_cb.CONFIG_COIL_KEYS), "unit": "mm",
        "limits_mm": {k: {"above": lo, "max": hi} for k, (lo, hi) in _cb.CONFIG_COIL_LIMITS_MM.items()},
        "overrides": _cb.clean_coil_overrides(c.get(_cb.CONFIG_COIL_BLOCK)),
        "die_values": {k: die_geo.get(k) for k in _cb.CONFIG_COIL_KEYS},
        "coil": None, "k_end": None,
    }
    try:
        from motor_ai_sim.masses import cad_coil_dimensions
        from motor_ai_sim.modules.motor_mass import _default_config_doc
        from motor_ai_sim.simulation.geometry_2d import merge_geo_override, params_from_config
        geo = dict(die_geo)
        geo.update({k: v for k, v in (c.get("geometry_overrides") or {}).items() if v is not None})
        p = params_from_config(geo_override=geo)
        g = merge_geo_override(dict(_default_config_doc().get("geometry") or {}), geo, whole=True)   # a stored machine (die + overrides)
        # the same scope the catalog mass uses (modules.motor_mass): THIS configuration's file
        with _cb.machine_scope(die, cfg, c):
            dims = cad_coil_dimensions(p, g)
        view["coil"] = {
            "wire_beng_r": round(float(dims["wire_beng_r_mm"]), 4),
            "coil_straight_extra": round(float(dims["coil_straight_extra_mm"]), 4),
            "coil_lead_total": round(float(dims["coil_lead_total_mm"]), 4),
            "mean_turn_length_mm": round(float(dims["mean_turn_length_mm"]), 3),
            "source": dims.get("coil_source"),
            "config_keys": dims.get("coil_config_keys") or [],
            "typed_keys": dims.get("coil_typed") or [],
        }
        view["k_end"] = round(float(dims["k_end_cad"]), 4)
    except Exception as exc:                  # noqa: BLE001 - the stored block still answers
        log.warning("family: coil view of '%s/%s' - k_end not computed: %s", die, cfg, exc)
    return view


@router.get("/config/{die}/{cfg}/coil")
def get_config_coil(die: str, cfg: str, authorization: str = Header(default=None)):
    """The configuration's own coil keys (``coil_overrides``), the die's values
    beside them, and the coil + k_end this configuration is billed at."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_access(die, authorization, cfg, "pair")
    d = _load_yaml(_die_file(die), "die")
    cfile = _cfg_file(die, cfg)
    if not cfile.is_file():
        # the words the app-wide gate (motor_access._config_path_check) gives a hidden configuration on this path
        raise HTTPException(404, detail=_config_missing_detail(die, cfg, "pair"))
    return _config_coil_view(die, cfg, d, _load_yaml(cfile, "configuration"))


@one_save_at_a_time
def set_config_coil(die: str, cfg: str, values: Dict[str, Any], *, source: str = "form") -> Dict[str, Any]:
    """Write the SENT keys of a configuration's ``coil_overrides`` (a value in
    mm sets it, ``None`` clears it - the die's value then stands again).  The
    one writer, shared by ``PATCH .../coil`` and the Fusion import.  No access
    check here: the callers make it.  422 for an unknown key or a value out of
    range (nothing is written), 423 for a locked configuration."""
    from motor_ai_sim import coil_build as _cb
    # the files first: a bad value must not answer differently for a missing configuration than the gate does for a hidden one
    d = _load_yaml(_die_file(die), "die")
    cfile = _cfg_file(die, cfg)
    c = _load_yaml(cfile, "configuration")
    bad, clean = [], {}
    for k, v in (values or {}).items():
        if k not in _cb.CONFIG_COIL_KEYS:
            bad.append({"field": k, "reason": "not a configuration coil key (allowed: %s)"
                        % ", ".join(_cb.CONFIG_COIL_KEYS)})
            continue
        if v is None:
            clean[k] = None
            continue
        val, why = _cb.validate_coil_override(k, v)
        if why:
            bad.append({"field": k, "value": v, "reason": why})
        else:
            clean[k] = val
    if bad:
        raise HTTPException(422, detail={"error": "invalid coil values", "invalid_parameters": bad})
    if c.get("locked") is True and clean:
        raise HTTPException(423, detail={
            "error": "configuration is locked", "die": die, "config": cfg,
            "hint": "the coil is part of the configuration's build; unlock it in the Motors catalog (admin) first"})
    before = _cb.clean_coil_overrides(c.get(_cb.CONFIG_COIL_BLOCK))
    after = dict(before)
    for k, v in clean.items():
        if v is None:
            after.pop(k, None)
        else:
            after[k] = round(float(v), 6)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    k_before = _config_coil_view(die, cfg, d, c).get("k_end") if changed else None
    if changed:
        if after:
            c[_cb.CONFIG_COIL_BLOCK] = {k: after[k] for k in _cb.CONFIG_COIL_KEYS if k in after}
        else:
            c.pop(_cb.CONFIG_COIL_BLOCK, None)
        # a stored end-winding factor belongs to the coil it was measured on
        # (the same rule as a build adopted by the duty save): absent = derive
        if c.pop("end_winding_factor", None) is not None:
            log.info("family: '%s/%s' stored end_winding_factor dropped - the coil changed", die, cfg)
        _save_yaml(cfile, c)
        _cb.clear_cache()
        log.info("family: coil of '%s/%s' (%s): %s", die, cfg, source,
                 ", ".join("%s %s -> %s" % (k, before.get(k), after.get(k)) for k in changed))
    view = _config_coil_view(die, cfg, d, c)
    has_results = any(isinstance(x, dict) and (x.get("result") or x.get("summary") or x.get("runs"))
                      for x in (c.get("duties") or []))
    return {"ok": True, "changed": changed,
            "before": {k: before.get(k) for k in changed}, "after": {k: after.get(k) for k in changed},
            "k_end_before": k_before, "k_end_after": view.get("k_end") if changed else None,
            # the coil is part of the build signature: stored results are now "computed on an older build"
            "results_stale": bool(changed) and has_results,
            **view}


class CoilPatch(BaseModel):
    # Any, not float: the validator says what is wrong in words (and a bool is not a length)
    wire_beng_r: Optional[Any] = None             # inner bend radius of the wire [mm]; null clears
    coil_straight_extra: Optional[Any] = None     # straight overhang beyond the stack, both ends [mm]; null clears


@router.patch("/config/{die}/{cfg}/coil")
@one_save_at_a_time
def patch_config_coil(die: str, cfg: str, req: CoilPatch, _w: dict = Depends(require_catalog_write)):
    """Set or clear the configuration's own coil keys.  A field that is NOT SENT
    is left unchanged, an explicit ``null`` clears it (the die's value, or the
    coil rule, stands again).  k_end, the phase resistance, the copper loss and
    the copper mass of THIS configuration follow; its siblings on the same die
    keep theirs."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    sent = set(getattr(req, "model_fields_set", None) or getattr(req, "__fields_set__", None) or ())
    return set_config_coil(die, cfg, {k: getattr(req, k) for k in sent}, source="form")


class BuiltConductorPatch(BaseModel):
    # shape "round" + the bare diameter in mm; shape null clears the marker.  Any: the checker says what is wrong in words.
    shape: Optional[Any] = None
    diameter_mm: Optional[Any] = None
    reason: Optional[str] = None


@router.patch("/config/{die}/{cfg}/built_conductor")
@one_save_at_a_time
def patch_config_built_conductor(die: str, cfg: str, req: BuiltConductorPatch, _w: dict = Depends(require_catalog_write)):
    """Mark the configuration as BUILT with round wire of the modelled copper area (owner 2026-12-15, ``built_conductor``): a label for
    the designation, the production specification, the test sheet and the catalog; the model, every result and every signature stay as
    they are.  Refused (422, in words) unless the modelled conductor is rectangular and the round wire's area matches it within 1 %.
    ``shape: null`` clears it.  Every change is a history row in the block (who, when, old -> new, reason) and a log line."""
    from motor_ai_sim import built_conductor as _bc
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    user = _w.get("user") if isinstance(_w.get("user"), dict) else {}
    if not (_w.get("is_admin") or str(user.get("role") or "").lower() in ("admin", "engineer")):
        raise HTTPException(403, detail="The built conductor is set by an admin or an engineer.")
    _require_die_write(die, _w, cfg)
    d = _load_yaml(_die_file(die), "die")
    cfile = _cfg_file(die, cfg)
    c = _load_yaml(cfile, "configuration")
    geo = dict(d.get("geometry") or {})
    geo.update({k: v for k, v in (c.get("geometry_overrides") or {}).items() if v is not None})
    old = c.get(_bc.KEY) if isinstance(c.get(_bc.KEY), dict) else None
    if req.shape is None:
        new = None
    else:
        try:
            new = _bc.check(req.shape, req.diameter_mm, geo)
        except ValueError as exc:
            raise HTTPException(422, detail={"error": "built conductor refused", "reason": str(exc)})
    old_v = {k: old.get(k) for k in ("shape", "diameter_mm")} if old else None
    if old_v == new:
        return {"ok": True, "changed": False, _bc.KEY: old_v}
    who = str(user.get("email") or user.get("uid") or "")
    row = {"at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "by": who, "old": old_v, "new": new,
           "reason": (req.reason or "").strip()[:300] or None}
    history = list((old or {}).get("history") or []) + [row]
    if new is None:
        # cleared: the history stays with the configuration so the change is still visible
        c[_bc.KEY] = {"shape": None, "history": history}
    else:
        c[_bc.KEY] = {**new, "set_by": who, "set_at": row["at"], "history": history}
    _save_yaml(cfile, c)
    # where it landed (coordinator 2026-12-17: a marker written into one account's workspace copy showed to that account only; the
    # production pages and the factory read the shared catalog, workspace.shared_first) - said in the answer, never silently
    layer = _die_layer(die)
    log.info("family: built conductor of '%s/%s' by %s: %s -> %s (layer %s)", die, cfg, who, old_v, new, layer)
    out = {"ok": True, "changed": True, _bc.KEY: new, "history": history, "layer": layer, "factory_visible": layer == _WS.LAYER_SHARED}
    if layer != _WS.LAYER_SHARED:
        out["warning"] = ("Saved in your own %s copy of this motor, not in the shared catalog: the production pages, the factory and other "
                          "accounts do not see it until the shared catalog has it." % layer)
    return out


class MotorKeysPatch(BaseModel):
    # {key: value | null} over MOTOR_GEO_KEYS; null (or the die's own value) clears the override
    keys: Dict[str, Optional[Any]]
    dry_run: bool = False


def _motor_key_value(key: str, raw: Any) -> Optional[float]:
    """A validated MOTOR_GEO_KEYS value, or None for "clear".  Raises 422 in words."""
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise HTTPException(422, detail=f"{key}: a number is needed, not {raw!r}")
    v = float(raw)
    if key in ("magnet_fill_up", "magnet_fill_down") and not 0.0 < v <= 1.0:
        raise HTTPException(422, detail=f"{key}: a fill ratio in (0, 1], not {v:g}")
    if key == "magnet_fill_radius" and not 0.0 <= v <= 50.0:
        raise HTTPException(422, detail=f"{key}: a radius 0..50 mm, not {v:g}")
    if key == "magnet_lamination":
        if v != int(v) or not 0 <= v <= 100:
            raise HTTPException(422, detail=f"{key}: a whole number of segments 0..100, not {v:g}")
        v = int(v)
    return v


@router.patch("/config/{die}/{cfg}/motor_keys")
@one_save_at_a_time
def patch_config_motor_keys(die: str, cfg: str, req: MotorKeysPatch, dry_run: bool = False,
                            _w: dict = Depends(require_catalog_write)):
    """Admin: set or clear the configuration's own MOTOR keys (``MOTOR_GEO_KEYS``: the magnet fill and segmentation)
    on top of its die (owner 2026-11-18: one die per size and pole count, the magnet fill belongs to the motor).

    A key that is NOT SENT is left unchanged; ``null``, or the die's own value, clears the override.  Any other key is
    refused (422): the lamination stays the die's.  ``dry_run`` (body or ``?dry_run=1``) writes nothing and answers the
    same document.  The overrides are part of the build signature, so the configuration's stored results then read as
    "computed on an older build" (``results_stale``).  A LOCKED configuration is refused (409).  The previous values
    are kept in the admin audit entry (``config.motor_keys``)."""
    from motor_ai_sim import admin_audit as _AA
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    if not (_w.get("is_admin") or _agent_holds_take_covering(die, cfg, _w)):
        raise HTTPException(403, detail="only an admin may set a configuration's motor keys")
    _require_die_write(die, _w, cfg)
    bad = sorted(k for k in (req.keys or {}) if k not in MOTOR_GEO_KEYS)
    if bad:
        raise HTTPException(422, detail=("not a motor key: %s (allowed: %s)"
                                         % (", ".join(bad), ", ".join(MOTOR_GEO_KEYS))))
    vals = {k: _motor_key_value(k, v) for k, v in (req.keys or {}).items()}
    dry = bool(dry_run or req.dry_run)
    d = _load_yaml(_die_file(die), "die")
    cfile = _cfg_file(die, cfg)
    c = _load_yaml(cfile, "configuration")
    die_geo = d.get("geometry") or {}
    before = _motor_key_overrides(c)
    ov = dict(c.get("geometry_overrides") or {})
    for k, v in vals.items():
        dv = die_geo.get(k)
        same_as_die = (v is not None and isinstance(dv, (int, float)) and not isinstance(dv, bool)
                       and abs(float(dv) - float(v)) <= 1e-9)
        if v is None or same_as_die:
            ov.pop(k, None)
        else:
            ov[k] = v
    c2 = dict(c, geometry_overrides=ov)
    after = _motor_key_overrides(c2)
    changed = sorted(k for k in MOTOR_GEO_KEYS if before.get(k) != after.get(k))
    if changed and c.get("locked") is True and not _inside_own_take(die, cfg):
        raise HTTPException(409, detail=f"configuration '{die}/{cfg}' is locked: unlock it to change its motor keys")
    has_results = any(isinstance(x, dict) and (x.get("result") or x.get("summary") or x.get("runs"))
                      for x in (c.get("duties") or []))
    out = {"ok": True, "dry_run": dry, "die": die, "config": cfg, "changed": changed,
           "before": {k: before.get(k) for k in changed}, "after": {k: after.get(k) for k in changed},
           "die_values": {k: die_geo.get(k) for k in MOTOR_GEO_KEYS},
           "build_sig_before": _build_sig(d, c), "build_sig_after": _build_sig(d, c2),
           "results_stale": bool(changed) and has_results}
    if dry or not changed:
        return out
    _save_yaml(cfile, c2)
    actor = str((_w.get("user") or {}).get("email") or "local-dev").strip().lower()
    _AA.record(actor, "config.motor_keys", f"{die}/{cfg}", details={"from": before, "to": after})
    log.info("family: motor keys of '%s/%s': %s", die, cfg,
             ", ".join("%s %s -> %s" % (k, before.get(k), after.get(k)) for k in changed))
    return out


class DieGeometryPatch(BaseModel):
    keys: Dict[str, Any]                  # {die input key: number}; nothing else is accepted
    dry_run: bool = False
    allow_config_misfit: bool = False     # a configuration whose own free keys do not fit the new sheet is warned, not refused


#: The wire-stack keys that cut the coil POCKET (``pocket_width``): the die's stamp carries them, a configuration overrides them, and a die-sheet edit may move them
#: (the stored ``slot_width`` is derived from them and follows).  The other free keys (wire_height, turns, parallel, omit, stack length ...) stay configuration keys.
_SHEET_WIRE_KEYS = ("wire_width", "wire_split", "wire_spacing_x", "insulation_thickness")

#: The geometry FLAGS a die's sheet edit takes, as booleans (``stator_outer_notches``; stored only when OFF, absent = on).
_SHEET_FLAG_KEYS = ("stator_outer_notches",)


def _die_sheet_keys_refusals(keys: Dict[str, Any], die_geo: dict, allow_poles: bool = False) -> list:
    """``[{key, reason}]`` for every sent key a die's sheet edit does not take: a configuration (FREE), motor, derived or
    identity key, a key the die does not store (unless it is a registered opt-in die key, ``OPTIONAL_DIE_KEYS``, sent as a number >= 0), or a value that is
    not a number like the stored one.  ``allow_poles``: the caller holds the die's whole-motor
    take, so ``num_poles_per_segment`` (the one identity key a die is changed in place by) is taken when it is a whole number that keeps the pole count even."""
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES, UNUSED_GEOMETRY_KEYS
    out = []
    for k, v in (keys or {}).items():
        if k in _SHEET_FLAG_KEYS:
            if isinstance(v, bool):
                continue
            why = "a flag: send true or false"
        elif k in FREE_GEO_KEYS and k not in _SHEET_WIRE_KEYS:
            why = "a configuration key (set it on the configuration)"
        elif k in MOTOR_GEO_KEYS:
            why = "a motor key (PATCH /config/{die}/{cfg}/motor_keys)"
        elif k == "num_poles_per_segment" and allow_poles:
            seg = die_geo.get("num_seg")
            ok = (isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and float(v) == int(v) and int(v) >= 1
                  and isinstance(seg, (int, float)) and not isinstance(seg, bool) and (int(v) * int(seg)) % 2 == 0 and int(v) * int(seg) >= 2)
            if ok and k in die_geo:
                continue
            why = "the poles per segment must be a whole number >= 1 that keeps the pole count even" if k in die_geo else "not stored in this die's sheet"
        elif k in DIE_IDENTITY_KEYS:
            why = "an identity key: a different value is a different lamination, i.e. a new die"
        elif k in ALL_DERIVED_GEOMETRY_NAMES or k in ("num_slots", "num_poles"):
            why = "a derived key (it follows its inputs)"
        elif k in UNUSED_GEOMETRY_KEYS:
            why = "an unused key"
        elif k not in die_geo and k in OPTIONAL_DIE_KEYS:
            # a registered opt-in die key the die predates (absent = its off value): taken as a number >= 0, like a stored key (2026-12-21)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(float(v)) != float("inf") and float(v) >= 0.0:
                continue
            why = f"an opt-in key the die does not store yet: send a number >= 0 ({v!r})"
        elif k not in die_geo:
            why = "not stored in this die's sheet"
        else:
            old = die_geo.get(k)
            num = isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(float(v)) != float("inf")
            if not num or not (isinstance(old, (int, float)) and not isinstance(old, bool)):
                why = f"not a number of the stored kind ({old!r} -> {v!r})"
            else:
                continue
        out.append({"key": k, "reason": why})
    return out


def _sheet_errors(geo: dict) -> list:
    """The geometry refusals of one machine (field values and the slot-mouth fit), as ``[{field, message}]``."""
    from motor_ai_sim import geometry_validation as _gv
    errs = [{"field": str(e.get("field") or ""), "message": str(e.get("message") or "")}
            for e in _gv.validate_parameter_values(geo)]
    sm = _gv.slot_mouth_infeasibility(geo)
    if sm:
        errs.append({"field": str(sm.get("field") or "slot"), "message": str(sm.get("message") or "")})
    return errs


def _holds_die_take_here(die: str) -> bool:
    """Does THIS request work inside an active whole-motor (scope ``die``) take of ``die`` held by the caller (``X-Take-Id``), with the die resolved into the take's
    layer?  The one case a die's pole count is changed in place: the write lands in the layer and never in the catalogue before the owner's approve and the promote."""
    from motor_ai_sim import takes as _tk
    t = _tk.take_of_request()
    return bool(t is not None and t.get("scope") == "die" and t.get("die") == die and _die_in_take(die))


def _agent_holds_die_take(die: str, who: dict) -> bool:
    """Does this caller - an agent account (registry ``kind: agent``) - hold, and name in ``X-Take-Id``, an ACTIVE take of scope ``die`` on THIS die?  The one
    non-admin way to change a die's sheet (the take layer is the holder's working copy; approve and promote stay the owner's).  Anything else: False."""
    from motor_ai_sim import takes as _tk
    ident = _who_ident(who)
    if not ident or not _auth.solve_exempt_account(ident):
        return False
    tid = str((who or {}).get("take_id") or "")
    return bool(tid) and any(t.get("holder") == ident and t.get("id") == tid and t.get("die") == die and t.get("scope") == "die" for t in _tk.active())


def _agent_holds_take_covering(die: str, cfg: str, who: dict) -> bool:
    """Like :func:`_agent_holds_die_take`, but a take of scope ``config`` on THIS configuration counts too (a configuration take covers its own configuration)."""
    from motor_ai_sim import takes as _tk
    ident = _who_ident(who)
    if not ident or not _auth.solve_exempt_account(ident):
        return False
    tid = str((who or {}).get("take_id") or "")
    return bool(tid) and any(t.get("holder") == ident and t.get("id") == tid and _tk.covers(t, die, cfg) for t in _tk.active())


def _inside_own_take(die: str, cfg: Optional[str] = None) -> bool:
    """Does THIS request work inside an active take of the caller that covers ``die`` / ``cfg`` (``cfg`` None = the die's sheet: a whole-motor take only), with the die
    resolved into the take's layer?  A lock guards what the catalogue holds: inside such a take the write goes to the layer only, and the owner's approve guards the
    promote, so the lock does not stop the holder's own edit."""
    from motor_ai_sim import takes as _tk
    t = _tk.take_of_request()
    if t is None or t.get("die") != die or not _die_in_take(die):
        return False
    return t.get("scope") == "die" if cfg is None else _tk.covers(t, die, cfg)


@router.patch("/die/{die}/geometry")
@one_save_at_a_time
def patch_die_geometry(die: str, req: DieGeometryPatch, dry_run: bool = False,
                       _w: dict = Depends(require_catalog_write)):
    """Admin: change a die's sheet IN PLACE, keeping its name (owner 2026-11-27; the old path was a new die, a moved
    configuration and a retire).

    Only die INPUT keys are taken (422 names the others: configuration, motor, derived, identity, unknown, not a number).
    A LOCKED die is refused (409).  Every configuration of the die is validated on the new sheet; errors refuse the write
    (422, per configuration) - except a misfit of the configuration's OWN keys when ``allow_config_misfit`` is sent (a
    warning; its next duty save adopts keys that fit).  ``dry_run`` (body or ``?dry_run=1``) writes nothing and answers the
    same document.  Stored results are kept: their build signature changes, so they read "computed on an older build"
    (duties and cogging alike).  The write regenerates the thumbnail (the old one stays if that fails) and records
    ``die.geometry`` in the admin audit."""
    from motor_ai_sim import admin_audit as _AA
    from motor_ai_sim.geometry.motor_geometry import refresh_derived_geometry
    die = _check_name(die, "die")
    if not (_w.get("is_admin") or _agent_holds_die_take(die, _w)):
        raise HTTPException(403, detail="only an admin may change a die's sheet")
    _require_die_write(die, _w)
    _require_writable_die(die)
    dfile = _die_file(die)
    d = _load_yaml(dfile, "die")
    if not req.keys:
        raise HTTPException(422, detail="send the keys to change")
    die_geo = dict(d.get("geometry") or {})
    bad = _die_sheet_keys_refusals(req.keys, die_geo, allow_poles=_holds_die_take_here(die))
    if bad:
        raise HTTPException(422, detail={"message": "keys a die's sheet edit does not take: "
                                         + ", ".join(b["key"] for b in bad), "keys": bad})
    from motor_ai_sim.geometry.motor_geometry import stator_outer_notches as _notches_on
    flags = {k: bool(req.keys[k]) for k in _SHEET_FLAG_KEYS if k in req.keys}
    flag_changed = [k for k, v in flags.items() if v != _notches_on(die_geo)]
    # an opt-in key the die does not store yet is stored as what the builder reads for it, and only when that differs from absent (off)
    from motor_ai_sim.geometry.motor_geometry import optional_value as _opt_read
    new_opt = {k: _opt_read(k, {k: v}) for k, v in req.keys.items() if k not in die_geo and k in OPTIONAL_DIE_KEYS}
    changed = sorted([k for k, v in req.keys.items() if k not in flags and k not in new_opt and abs(float(die_geo[k]) - float(v)) > 1e-9]
                     + [k for k, v in new_opt.items() if v != _opt_read(k, {})]
                     + flag_changed)
    dry = bool(dry_run or req.dry_run)
    new_geo = dict(die_geo, **{k: (new_opt[k] if k in new_opt else req.keys[k]) for k in changed if k not in flags})
    for k in flag_changed:                      # on = the key is absent (how the reader treats it); off is stored
        if flags[k]:
            new_geo.pop(k, None)
        else:
            new_geo[k] = False
    new_geo = refresh_derived_geometry(new_geo)
    if changed and bool(d.get("locked", True)) and not _inside_own_take(die):
        raise HTTPException(409, detail=f"die '{die}' is locked: unlock it first to change its sheet")
    before = {k: (_notches_on(die_geo) if k in flags else die_geo.get(k)) for k in changed}
    after = {k: (_notches_on(new_geo) if k in flags else new_geo.get(k)) for k in changed}
    derived = sorted(k for k in new_geo if k not in changed and new_geo.get(k) != die_geo.get(k))
    derived_values = {k: {"before": die_geo.get(k), "after": new_geo.get(k)} for k in derived}      # what the edit moved besides the sent keys, as DERIVED values
    pocket = {"before": _built_slot_width(die_geo), "after": _built_slot_width(new_geo)}
    d2 = dict(d, geometry=new_geo)
    # the die's own sheet, then every configuration on it (die sheet + its overrides)
    # The die's own stamp carries the wire stack of the moment it was cut; a configuration overrides it, so a die WITH
    # configurations is judged through them, and the stamp alone only when it has none.
    cfg_files = [f for f in sorted(_die_dir(die).glob("*.yaml")) if f.name != "die.yaml"]
    die_new = ([e for e in _sheet_errors(new_geo) if e not in _sheet_errors(die_geo)]
               if changed and not cfg_files else [])
    per_cfg: Dict[str, Any] = {}
    refused = {}
    for f in cfg_files:
        try:
            c = _load_yaml(f, "configuration")
        except HTTPException:
            continue
        name = str(c.get("name") or f.stem)
        ov = c.get("geometry_overrides") or {}
        ov_new = {k: v for k, v in ov.items() if k not in flags}    # the sheet's flag wins in the judgement
        errs_old = _sheet_errors(refresh_derived_geometry({**die_geo, **ov}))
        errs_new = [e for e in _sheet_errors(refresh_derived_geometry({**new_geo, **ov_new})) if e not in errs_old] if (changed or flags) else []
        stale = []
        for du in c.get("duties") or []:
            if isinstance(du, dict) and du.get("name") and (du.get("result") or du.get("summary") or du.get("runs")):
                stale.append(str(du["name"]))
        try:
            from motor_ai_sim import cogging as _cg
            has_cog = _cg.block_of(c) is not None
        except Exception:                                   # noqa: BLE001
            has_cog = False
        per_cfg[name] = {"build_sig_before": _build_sig(d, c), "build_sig_after": _build_sig(d2, c),
                         "stale_duties": stale if changed else [], "cogging_stale": bool(has_cog and changed),
                         "validation": errs_new,
                         "outcome": "refused" if errs_new and not req.allow_config_misfit else ("warning" if errs_new else "ok")}
        if errs_new and not req.allow_config_misfit:
            refused[name] = errs_new
    identity = {}
    if "num_poles_per_segment" in changed:                  # the pole count is the die's identity: said in its own field, old -> new
        seg = int(float(die_geo.get("num_seg") or 1))
        identity = {"poles": {"before": seg * int(float(before["num_poles_per_segment"])), "after": seg * int(float(after["num_poles_per_segment"]))},
                    "num_poles_per_segment": {"before": before["num_poles_per_segment"], "after": after["num_poles_per_segment"]}}
    out = {"ok": True, "dry_run": dry, "die": die, "changed": changed, "before": before, "after": after, **({"identity_changed": identity} if identity else {}),
           "derived_changed": derived, "derived_values": derived_values, "pocket_width": pocket, "validation": {"die": die_new, "configurations": per_cfg},
           "configurations": per_cfg, "thumb_regenerated": False}
    if (die_new or refused) and not dry:
        raise HTTPException(422, detail={"message": "the new sheet does not fit", "die": die_new, "configurations": refused})
    if die_new or refused:
        out["ok"] = False
    if dry or not changed:
        return out
    try:
        from motor_ai_sim.routes.presets import _gen_thumb_svg
        thumb = _gen_thumb_svg(dict(new_geo))
        if thumb:
            d2["thumb_svg"] = thumb
            out["thumb_regenerated"] = True
    except Exception:                                       # noqa: BLE001 - cosmetic, the old thumbnail stays
        log.warning("family: thumbnail of die '%s' not regenerated", die)
    _save_yaml(dfile, d2)
    actor = str((_w.get("user") or {}).get("email") or "local-dev").strip().lower()
    _AA.record(actor, "die.geometry", die, details={"from": before, "to": after})
    log.info("family: die '%s' sheet changed in place: %s", die,
             ", ".join("%s %s -> %s" % (k, before[k], after[k]) for k in changed))
    return out


#: The configuration keys the free-keys route takes: numbers (null clears the override) and the OD-notch flag.
_CONFIG_FREE_NUMBER_KEYS = ("motor_length", "wire_width", "wire_height", "wire_spacing_x", "wire_spacing_y",
                            "num_wires_per_slot", "wire_split", "wire_parallel", "insulation_thickness")


class ConfigFreeKeysPatch(BaseModel):
    keys: Dict[str, Optional[Any]]      # {free key: number | null}; stator_outer_notches: true drops the override
    dry_run: bool = False


@router.patch("/config/{die}/{cfg}/free_keys")
@one_save_at_a_time
def patch_config_free_keys(die: str, cfg: str, req: ConfigFreeKeysPatch, dry_run: bool = False,
                           _w: dict = Depends(require_catalog_write)):
    """Admin: set or clear the configuration's own FREE geometry keys (wire stack, stack length, the OD-notch flag) in place,
    without a duty save (owner 2026-11-27: the sheet change of a die must show on its configuration at once).

    A key that is NOT SENT is left unchanged; ``null``, or the die's own value, clears the override.
    ``stator_outer_notches``: ``true`` drops the override (absent = on) when the die is notched, ``false`` stores it.  Other
    keys (die, motor, derived, ``wire_omit`` / ``k_end_by_turns`` lists) are refused (422).  The machine (die sheet + the new
    overrides) is validated; an error the current one did not have refuses the write (422).  A LOCKED configuration is
    refused (409).  The overrides are part of the build signature, so stored results read "computed on an older build".
    The previous values go to the admin audit (``config.free_keys``).  ``dry_run`` (body or ``?dry_run=1``) writes nothing."""
    from motor_ai_sim import admin_audit as _AA
    from motor_ai_sim.geometry.motor_geometry import refresh_derived_geometry, stator_outer_notches as _notches_on
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    # an admin writes the catalogue; the HOLDER of a take writes his own working copy of the die (the take layer: ``_save_yaml`` writes there, never the shared die) -
    # the change is a key of the take, read in its report as before -> after and approved with it before a promote carries it into the configuration
    if not _w.get("is_admin") and not _die_in_take(die):
        raise HTTPException(403, detail="only an admin, or the holder of a take on this motor, may set a configuration's free keys")
    _require_die_write(die, _w, cfg)
    sent = dict(req.keys or {})
    if not sent:
        raise HTTPException(422, detail="send the keys to change")
    ok_keys = _CONFIG_FREE_NUMBER_KEYS + _SHEET_FLAG_KEYS
    bad = sorted(k for k in sent if k not in ok_keys)
    badv = []
    for k, v in sent.items():
        if k in _SHEET_FLAG_KEYS:
            if not isinstance(v, bool):
                badv.append(k)
        elif v is not None and not (isinstance(v, (int, float)) and not isinstance(v, bool)
                                    and v == v and abs(float(v)) != float("inf")):
            badv.append(k)
    if bad or badv:
        raise HTTPException(422, detail={"message": "keys the free-keys route does not take: " + ", ".join(bad + badv),
                                         "not_free_keys": bad, "not_a_number_or_flag": badv, "allowed": list(ok_keys)})
    d = _load_yaml(_die_file(die), "die")
    cfile = _cfg_file(die, cfg)
    c = _load_yaml(cfile, "configuration")
    die_geo = d.get("geometry") or {}
    ov0 = dict(c.get("geometry_overrides") or {})
    ov = dict(ov0)
    for k, v in sent.items():
        if k in _SHEET_FLAG_KEYS:
            if v == _notches_on(die_geo):
                ov.pop(k, None)                      # the die's own value: no override
            else:
                ov[k] = v
            continue
        dv = die_geo.get(k)
        if v is None or (isinstance(dv, (int, float)) and not isinstance(dv, bool) and abs(float(dv) - float(v)) <= 1e-9
                        ):
            ov.pop(k, None)
        else:
            ov[k] = v
    def _eff(o, k):
        return _notches_on({**die_geo, **o}) if k in _SHEET_FLAG_KEYS else o.get(k, die_geo.get(k))
    changed = sorted(k for k in sent if _eff(ov0, k) != _eff(ov, k))
    c2 = dict(c, geometry_overrides=ov)
    errs_old = _sheet_errors(refresh_derived_geometry({**die_geo, **ov0}))
    errs_new = [e for e in _sheet_errors(refresh_derived_geometry({**die_geo, **ov})) if e not in errs_old] if changed else []
    if changed and c.get("locked") is True:
        raise HTTPException(409, detail=f"configuration '{die}/{cfg}' is locked: unlock it to change its free keys")
    dry = bool(dry_run or req.dry_run)
    stale = [str(x["name"]) for x in (c.get("duties") or [])
             if isinstance(x, dict) and x.get("name") and (x.get("result") or x.get("summary") or x.get("runs"))]
    out = {"ok": not errs_new, "dry_run": dry, "die": die, "config": cfg, "changed": changed,
           "before": {k: _eff(ov0, k) for k in changed}, "after": {k: _eff(ov, k) for k in changed},
           "build_sig_before": _build_sig(d, c), "build_sig_after": _build_sig(d, c2),
           "stale_duties": stale if changed else [], "validation": errs_new}
    if errs_new and not dry:
        raise HTTPException(422, detail={"message": "the machine does not fit", "validation": errs_new})
    if dry or not changed:
        return out
    _save_yaml(cfile, c2)
    actor = str((_w.get("user") or {}).get("email") or "local-dev").strip().lower()
    _AA.record(actor, "config.free_keys", f"{die}/{cfg}", details={"from": out["before"], "to": out["after"]})
    log.info("family: free keys of '%s/%s': %s", die, cfg,
             ", ".join("%s %s -> %s" % (k, out["before"][k], out["after"][k]) for k in changed))
    return out


class CadMassPut(BaseModel):
    grams: Optional[float] = None        # the CAD whole-motor mass [g]; null clears it
    source: Optional[str] = None         # the CAD model it was read from ("Fusion CIANO20 200_50 assembly v12")
    date: Optional[str] = None           # when it was read (free text, ISO date preferred)


@router.put("/config/{die}/{cfg}/cad-mass")
@one_save_at_a_time
def set_cad_mass(die: str, cfg: str, req: CadMassPut,
                 _w: dict = Depends(require_catalog_write)):
    """Admin: the configuration's STATED CAD whole-motor mass (owner 2026-10-27).  A motor with no server CAD bill of
    materials has only its active mass; with this block ``motor_mass.full_mass`` takes the CAD mass as the full mass
    (``source = "cad_stated"``) - the Tests weight row then compares the bench against it.  ``grams: null`` clears it.
    Validated 1 g .. 1e8 g, a named source required; recorded in the admin audit."""
    from motor_ai_sim import admin_audit as _AA
    from motor_ai_sim.modules import motor_mass as _mm
    if not _w.get("is_admin"):
        raise HTTPException(403, detail="only an admin may state a configuration's CAD mass")
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    if req.grams is None:
        val = None
    else:
        try:
            val = _mm.validate_cad_mass({"grams": req.grams, "source": req.source, "date": req.date})
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc))
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    old = c.get(_mm.CAD_MASS_KEY)
    if val is None:
        c.pop(_mm.CAD_MASS_KEY, None)
    else:
        c[_mm.CAD_MASS_KEY] = val
    _save_yaml(_cfg_file(die, cfg), c)
    actor = str((_w.get("user") or {}).get("email") or "local-dev").strip().lower()
    _AA.record(actor, "config.cad_mass", f"{die}/{cfg}", details={"from": old, "to": val})
    log.info("family: cad_mass on '%s/%s': %s -> %s", die, cfg, old, val)
    return {"ok": True, "die": die, "config": cfg, "cad_mass": val}


class ControllerCoolingSpec(BaseModel):
    """The Controller tab's MOSFET cooling row.

    ``mode`` (owner 2026-09-22: *"need to add air cooling and wind speed,
    like in the thermal simulation"*) picks which of the three
    ``inverter.losses.COOLING_MODES`` the fields below feed —
    ``None``/``"liquid"`` (the original, only-ever-existed-before coldplate:
    ``coolant``/``flow_lpm``/``t_in_c``), ``"air_forced"`` (a fan/slipstream:
    ``air_speed_mps``/``t_ambient_c``/heatsink or plate area/
    ``fin_efficiency``) or ``"air_still"`` (no fan: the same area fields plus
    ``emissivity``, no ``air_speed_mps``).  Every field is Optional and the
    unused ones for a given mode are simply ignored — the SAME "send
    everything, only the relevant part is read" contract ``ControllerPatch``
    already uses for the rest of the form, so the web selector's own PATCH
    (a separate follow-up) never has to omit fields by mode.
    """
    mode: Optional[str] = None
    coolant: Optional[str] = None
    flow_lpm: Optional[float] = None
    t_in_c: Optional[float] = None
    r_tim_k_w: Optional[float] = None
    air_speed_mps: Optional[float] = None
    t_ambient_c: Optional[float] = None
    heatsink_area_cm2_per_device: Optional[float] = None
    plate_area_cm2: Optional[float] = None
    fin_efficiency: Optional[float] = None
    emissivity: Optional[float] = None


class ControllerMappingRow(BaseModel):
    """One coil -> bridge/leg row of the Controller tab's custom mapping."""
    coil: int
    bridge: str
    leg: str


class ControllerPatch(BaseModel):
    """The Controller tab's own SETTINGS — never a solve result (that is
    ``duty_results``'s own ``controller`` kind, the losses/thermal/limits
    table a Solve produces).  This is the FORM the tab was left in: which
    device, how the bridges map onto the winding, how many devices in
    parallel, the gate/dead-time numbers, the carrier and the bus, the
    coldplate, and whether this controller is meant to feed its losses back
    into the coupled EM/thermal loop.

    Since 2026-09-24 ``f_carrier_hz`` is THE machine's PWM carrier — the
    Simulation tab no longer holds one — and every consumer reads it through
    ``inverter.drive_source``.  ``None`` (a block saved before that) means
    "not set": the retired Simulation-tab carrier is then read as a migration
    tier until the tab is saved with a number.  ``v_dc_V`` ``None`` means "the
    configuration's battery, nominal".

    Owner 2026-09-22: *"when the motor is saved the current controller should
    also be saved with all its settings"* — saved WHOLE, the same footing as
    ``battery`` (:func:`set_battery` above): every field is sent every time
    (the tab has exactly one form, not several dialogs edited piecemeal), so
    this PATCH REPLACES the stored block rather than merging into it field by
    field.
    """
    device: Optional[str] = None
    topology: str = "one_3ph"
    set_split: str = "series_split"
    h_bridge_modulation: str = "unipolar"
    # The three-phase bridges' modulation: "sine" (default) | "svpwm" |
    # "third_harmonic" — read by the loss model AND the coupled drive.
    pwm_modulation: str = "sine"
    devices_parallel: int = 1
    devices_parallel_by_bridge: dict[str, int] = {}
    r_g_ext_ohm: Optional[float] = None
    v_gs_off_V: Optional[float] = None
    # 2026-09-27 (cloud task 10): the switching basis and the driver/layout
    # inputs the SPICE table is looked up with (R_G,off, V_GS(on), L_sigma)
    switching_source: Optional[str] = None
    r_g_off_ext_ohm: Optional[float] = None
    v_gs_on_V: Optional[float] = None
    l_sigma_nH: Optional[float] = None
    dead_time_us: Optional[float] = None
    f_carrier_hz: Optional[float] = None
    v_dc_V: Optional[float] = None
    # A deliberate manual override, same footing as ``v_dc_V`` above — the
    # bridge's duty cycle the tab is told to assume rather than the one
    # ``routes.controller._build_request`` would otherwise derive from the
    # duty's own PWM record or its EM record's fundamental (owner 2026-09-22,
    # production: "send modulation_index ... or power_factor" on a duty
    # solved with sine current — the same audit that added ``v_dc_V`` here).
    modulation_index: Optional[float] = None
    power_factor: Optional[float] = None
    cooling: ControllerCoolingSpec = ControllerCoolingSpec()
    mapping: list[ControllerMappingRow] = []
    couple_with_em: bool = False
    # 2026-09-28: the PWM-ripple inputs (saved with the controller; the
    # direction of a machine run is the DUTY's, so it is not stored here).
    ripple_l_d_uH: Optional[float] = None
    ripple_l_q_uH: Optional[float] = None
    ripple_l_sub_uH: Optional[float] = None
    ripple_l_xy_pct: Optional[float] = None
    ripple_l_xy_uH: Optional[float] = None
    ripple_l_zero_uH: Optional[float] = None
    ripple_neutral: Optional[str] = None
    carrier_interleave_deg: Optional[float] = None
    thd_limit_pct: Optional[float] = None


@router.patch("/config/{die}/{cfg}/controller")
@one_save_at_a_time
def set_controller(die: str, cfg: str, req: ControllerPatch,
                   _w: dict = Depends(require_catalog_write)):
    """Save the Controller tab's current settings WITH the configuration —
    the same footing as :func:`set_battery`: every duty of this
    configuration shares one physical controller box, so the block sits
    beside ``winding``/``battery``, not inside one duty's own entry.

    A WHOLE replace, not a merge (see :class:`ControllerPatch`) — the tab
    sends its complete state on every save, so there is nothing to keep from
    a previous PATCH.  Migration-safe by construction: an old configuration
    simply has no ``controller`` key, and every reader treats that as "the
    tab's own defaults" (never an error — see ``routes.controller``'s
    ``GET /settings``).
    """
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)
    if not (int(req.devices_parallel) >= 1):
        raise HTTPException(422, detail=(
            f"controller.devices_parallel must be at least 1, got "
            f"{req.devices_parallel}"))
    for _f, _v in (("r_g_ext_ohm", req.r_g_ext_ohm),
                   ("r_g_off_ext_ohm", req.r_g_off_ext_ohm),
                   ("l_sigma_nH", req.l_sigma_nH),
                   ("dead_time_us", req.dead_time_us),
                   ("f_carrier_hz", req.f_carrier_hz),
                   ("v_dc_V", req.v_dc_V),
                   ("modulation_index", req.modulation_index),
                   ("power_factor", req.power_factor)):
        if _v is not None and not (float(_v) >= 0):
            raise HTTPException(422, detail=(
                f"controller.{_f} must be non-negative; got {_v}"))
    for _f, _v in (("ripple_l_d_uH", req.ripple_l_d_uH),
                   ("ripple_l_q_uH", req.ripple_l_q_uH),
                   ("ripple_l_sub_uH", req.ripple_l_sub_uH),
                   ("ripple_l_xy_pct", req.ripple_l_xy_pct),
                   ("ripple_l_xy_uH", req.ripple_l_xy_uH),
                   ("ripple_l_zero_uH", req.ripple_l_zero_uH),
                   ("thd_limit_pct", req.thd_limit_pct)):
        if _v is not None and not (float(_v) > 0):
            raise HTTPException(422, detail=(
                f"controller.{_f} must be positive; got {_v}"))
    if req.carrier_interleave_deg is not None and not (
            0.0 <= float(req.carrier_interleave_deg) <= 180.0):
        raise HTTPException(422, detail=(
            "controller.carrier_interleave_deg must be 0-180; got "
            f"{req.carrier_interleave_deg}"))
    if req.ripple_neutral is not None and req.ripple_neutral not in ("isolated", "common"):
        raise HTTPException(422, detail=(
            f"controller.ripple_neutral must be isolated or common; got {req.ripple_neutral!r}"))
    if req.power_factor is not None and float(req.power_factor) > 1.0:
        raise HTTPException(422, detail=(
            f"controller.power_factor cannot exceed 1; got {req.power_factor}"))
    if req.switching_source and req.switching_source.strip().lower() not in ("spice", "datasheet"):
        raise HTTPException(422, detail=(
            f"controller.switching_source must be spice or datasheet; got {req.switching_source!r}"))
    from motor_ai_sim.inverter.losses import PWM_LINEAR_LIMIT
    if str(req.pwm_modulation).strip().lower() not in PWM_LINEAR_LIMIT:
        raise HTTPException(422, detail=(
            "controller.pwm_modulation must be " + " or ".join(PWM_LINEAR_LIMIT)
            + f"; got {req.pwm_modulation!r}"))
    if req.cooling.mode is not None:
        from motor_ai_sim.inverter.losses import COOLING_MODES
        if str(req.cooling.mode).strip().lower() not in COOLING_MODES:
            raise HTTPException(422, detail=(
                "controller.cooling.mode must be " + " or ".join(COOLING_MODES)
                + f"; got {req.cooling.mode!r}"))
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    c["controller"] = {
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "device": (req.device or "").strip() or None,
        "topology": req.topology,
        "set_split": req.set_split,
        "h_bridge_modulation": req.h_bridge_modulation,
        "pwm_modulation": str(req.pwm_modulation).strip().lower(),
        "devices_parallel": int(req.devices_parallel),
        "devices_parallel_by_bridge": {str(k): int(v) for k, v in
                                       (req.devices_parallel_by_bridge or {}).items()},
        "r_g_ext_ohm": req.r_g_ext_ohm,
        "v_gs_off_V": req.v_gs_off_V,
        "switching_source": ((req.switching_source or "").strip().lower() or None),
        "r_g_off_ext_ohm": req.r_g_off_ext_ohm,
        "v_gs_on_V": req.v_gs_on_V,
        "l_sigma_nH": req.l_sigma_nH,
        "dead_time_us": req.dead_time_us,
        "f_carrier_hz": req.f_carrier_hz,
        "modulation_index": req.modulation_index,
        "power_factor": req.power_factor,
        "v_dc_V": req.v_dc_V,
        "cooling": req.cooling.model_dump(exclude_none=True),
        "mapping": [m.model_dump() for m in req.mapping],
        "couple_with_em": bool(req.couple_with_em),
        **{k: getattr(req, k) for k in (
            "ripple_l_d_uH", "ripple_l_q_uH", "ripple_l_sub_uH",
            "ripple_l_xy_pct", "ripple_l_xy_uH", "ripple_l_zero_uH",
            "ripple_neutral", "carrier_interleave_deg", "thd_limit_pct")
           if getattr(req, k) is not None},
    }
    _save_yaml(_cfg_file(die, cfg), c)
    log.info("family: controller settings on '%s/%s': %s x%s, topology %s",
             die, cfg, c["controller"]["device"],
             c["controller"]["devices_parallel"], c["controller"]["topology"])
    return {"ok": True, "controller": c["controller"]}


def _bearings_for_caller(block: Any, authorization: Optional[str]) -> Any:
    """A configuration's bearings block as THIS caller may see it: the CAD
    ``thermal_path`` (and any other non-public key) only behind the
    full-construction gate (re-audit R1, ``construction_privacy``)."""
    from motor_ai_sim.construction_privacy import (bearings_for,
                                                   may_see_full_construction)
    if not isinstance(block, dict):
        return block
    return bearings_for(block, may_see_full_construction(authorization))


def _effective_cards(block: Any) -> Dict[str, str]:
    """``{"A": card, "B": card}`` the way the loss model reads a block (a
    missing end takes the other's card) — what the CAD thermal_path was
    measured against."""
    from motor_ai_sim import bearings as _brg
    r = _brg.resolve_assignment(block if isinstance(block, dict) else None)
    return {e: str((r.get(e) or {}).get("card") or "") for e in ("A", "B")}


def _same_bearing_seats(before: Dict[str, str], after: Dict[str, str]) -> bool:
    """Both ends keep their bore, outer diameter and width: another card (a
    different seal, say) then sits on the seats that were measured.  A card the
    library does not know, or one without a dimension, is NOT the same seat."""
    from motor_ai_sim import bearings as _brg
    for e in ("A", "B"):
        if before[e] == after[e]:
            continue
        try:
            dims = [(float(k.d), float(k.D), float(k.B)) for k in
                    (_brg.get_bearing(before[e]), _brg.get_bearing(after[e]))]
        except (_brg.UnknownBearingError, FileNotFoundError, TypeError, ValueError):
            return False
        if min(dims[0]) <= 0 or not all(_num_eq(x, y) for x, y in zip(*dims)):
            return False
    return True


class BearingEnd(BaseModel):
    """One end of the shaft line."""
    card: Optional[str] = None       # a name in config/bearings_library.yaml
    seals: Optional[str] = None      # override the card's seal type, if this build differs
    grease: Optional[str] = None     # override the card's default lubricant


class BearingsPatch(BaseModel):
    A: Optional[BearingEnd] = None
    B: Optional[BearingEnd] = None
    lubrication: Optional[str] = None      # 'grease' | 'oil_air'
    preload_n: Optional[float] = None      # axial preload per bearing [N]
    temp_source: Optional[str] = None      # 'manual' | 'thermal'
    temp_c: Optional[float] = None         # bearing temperature when manual


@router.patch("/config/{die}/{cfg}/bearings")
@one_save_at_a_time
def set_bearings(die: str, cfg: str, req: BearingsPatch,
                 _w: dict = Depends(require_catalog_write)):
    """The BEARINGS this configuration is built with — the mechanical half of
    its loss picture.

    Modelled on ``set_battery`` above and stored the same way, because a bearing
    is the same kind of fact as a battery: a property of the MACHINE, not of a
    panel.  Until this existed the bearing span, the overhangs and the bearing
    stiffness lived in the Mechanical tab as ASSUMED panel values, and the
    datasheet said outright that "bearing and windage losses are not included" —
    which on the real 150 mm free run meant leaving out the single largest loss
    below 3000 rpm.

    The block is the input to the SKF frictional-moment model
    (``motor_ai_sim.bearings``): two cards, how they are lubricated, the axial
    preload, and where the bearing temperature comes from.  Nothing here solves
    anything; ``GET /api/bearings/losses`` reads it back and does the arithmetic.

    A PATCH replaces the whole block — a bearing pair is one decision, and a
    half-updated pair (a new A against a stale B) is a shaft line nobody drew.

    ONE key survives it (re-audit R3, 2026-10-20): the CAD ``thermal_path`` —
    the shaft segments, holder sections and areas measured on the assembly,
    which this request has no field for.  It is KEPT while both ends keep
    their cards, or get cards of the same bore, outer diameter and width (the
    measured shaft line is still the one built), and INVALIDATED — removed,
    and the answer says so — when a size changes or the pair is cleared,
    because then the measured basis describes a bearing seat that no longer
    exists.
    """
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_write(die, _w, cfg)

    lub = (req.lubrication or "grease").strip()
    if lub not in ("grease", "oil_air"):
        raise HTTPException(422, detail=(
            f"lubrication must be 'grease' or 'oil_air'; got '{req.lubrication}'"))
    tsrc = (req.temp_source or "manual").strip()
    if tsrc not in ("manual", "thermal"):
        raise HTTPException(422, detail=(
            f"temp_source must be 'manual' or 'thermal'; got '{req.temp_source}'"))
    if req.preload_n is not None and float(req.preload_n) < 0:
        raise HTTPException(422, detail=(
            f"bearings.preload_n must be non-negative; got {req.preload_n}"))
    if req.temp_c is not None and not (-60.0 <= float(req.temp_c) <= 400.0):
        raise HTTPException(422, detail=(
            f"bearings.temp_c is outside anything a bearing survives: "
            f"{req.temp_c} degC"))

    # A card that is not in the library is refused HERE, at the save, rather
    # than at the first loss request: a die file naming a bearing nobody has is
    # a machine whose losses can never be computed, and it would be discovered
    # weeks later.
    from motor_ai_sim import bearings as _brg
    ends: Dict[str, Any] = {}
    for _end, _spec in (("A", req.A), ("B", req.B)):
        if _spec is None or not (_spec.card or "").strip():
            continue
        name = _spec.card.strip()
        try:
            _brg.get_bearing(name)
        except _brg.UnknownBearingError as exc:
            raise HTTPException(422, detail=str(exc))
        except FileNotFoundError as exc:
            raise HTTPException(500, detail=str(exc))
        e: Dict[str, Any] = {"card": name}
        if (_spec.seals or "").strip():
            e["seals"] = _spec.seals.strip()
        if (_spec.grease or "").strip():
            g = _spec.grease.strip()
            try:
                _brg.get_lubricant(g)
            except _brg.UnknownBearingError as exc:
                raise HTTPException(422, detail=str(exc))
            e["grease"] = g
        ends[_end] = e

    if not ends:
        # Clearing is a real intention (a machine whose bearings are not decided
        # yet), and it must leave NO block rather than an empty one that reads
        # as "assigned, zero loss".
        c = _load_yaml(_cfg_file(die, cfg), "configuration")
        _old = c.pop("bearings", None)
        _save_yaml(_cfg_file(die, cfg), c)
        log.info("family: bearings CLEARED on '%s/%s'", die, cfg)
        out: Dict[str, Any] = {"ok": True, "bearings": None}
        if isinstance(_old, dict) and _old.get("thermal_path"):
            out["thermal_path_status"] = {
                "status": "invalidated",
                "reason": ("the bearings were cleared: the CAD thermal_path "
                           "measured for the old pair was removed with them")}
        return out

    block: Dict[str, Any] = dict(ends)
    block["lubrication"] = lub
    block["preload_n"] = round(float(req.preload_n or 0.0), 3)
    block["temp_source"] = tsrc
    if req.temp_c is not None:
        block["temp_c"] = round(float(req.temp_c), 1)

    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    _old = c.get("bearings") if isinstance(c.get("bearings"), dict) else {}
    _tp_status: Optional[Dict[str, Any]] = None
    if _old.get("thermal_path"):
        _before, _after = _effective_cards(_old), _effective_cards(block)
        _chg = ", ".join("%s %s -> %s" % (e, _before[e] or "none",
                                          _after[e] or "none")
                         for e in ("A", "B") if _before[e] != _after[e])
        _same_seats = _same_bearing_seats(_before, _after)
        from motor_ai_sim.construction_privacy import may_see_full_construction
        if _same_seats and not may_see_full_construction(_w.get("authorization")):
            # A caller without the full-construction gate saving its OWN
            # copy (layering: copy-on-write into its workspace; the shared
            # original keeps its basis): the measured basis is not copied to
            # it.  (Flat installs only let the admin write at all.)
            _tp_status = {"status": "withheld",
                          "reason": "the CAD thermal_path is full-construction "
                                    "data and was not copied into this save"}
        elif _same_seats:
            # the same seats: the measured basis still holds
            block["thermal_path"] = _old["thermal_path"]
            _tp_status = {"status": "kept",
                          "reason": ("the bearing changed (%s) with the same "
                                     "bore, outer diameter and width: the "
                                     "measured seats still hold" % _chg
                                     if _chg else
                                     "the bearing cards are unchanged (%s / %s)"
                                     % (_after["A"], _after["B"]))}
        else:
            _tp_status = {
                "status": "invalidated",
                "reason": ("the bearing changed (%s): the CAD thermal_path was "
                           "measured on the old bearing seats, so it was "
                           "removed; the thermal model uses its stated "
                           "defaults until the assembly is measured again"
                           % _chg)}
            log.warning("family: bearings on '%s/%s' changed (%s) - CAD "
                        "thermal_path INVALIDATED", die, cfg, _chg)
    c["bearings"] = block
    _save_yaml(_cfg_file(die, cfg), c)
    log.info("family: bearings on '%s/%s': cards %s, thermal_path %s", die, cfg,
             _effective_cards(block),
             (_tp_status or {}).get("status", "none"))
    out = {"ok": True,
           "bearings": _bearings_for_caller(block, _w.get("authorization"))}
    if _tp_status is not None:
        out["thermal_path_status"] = _tp_status
    return out


def _num_eq(a, b) -> bool:
    try:
        fa, fb = float(a), float(b)
        return abs(fa - fb) <= 1e-9 * max(1.0, abs(fa), abs(fb))
    except (TypeError, ValueError):
        return a == b


def geometry_lock_check(update: dict) -> Optional[dict]:
    """Called by the geometry PUT route.  Returns a refusal detail when the
    ACTIVE die/configuration locks forbid this update, else None.

    Lock levels (user-defined):
      die+config locked -> geometry untouchable (only Simulation params move);
      die locked only   -> only the FREE keys (stack length, wire, turns) move;
      nothing locked    -> everything moves.
    A locked key still ACCEPTS its canonical value — that is how loading the
    configuration itself passes."""
    ctx = _read_ctx()
    if not ctx:
        return None
    die, cfg = str(ctx.get("die") or ""), str(ctx.get("config") or "")
    try:
        d = _load_yaml(_die_file(die), "die")
    except HTTPException:
        return None                       # stale context — die is gone
    try:
        c = _load_yaml(_cfg_file(die, cfg), "configuration")
    except HTTPException:
        c = {}
    die_locked = bool(d.get("locked", True))
    cfg_locked = bool(c.get("locked", False))
    if not die_locked and not cfg_locked:
        return None
    die_geo = d.get("geometry") or {}
    ov = c.get("geometry_overrides") or {}
    from motor_ai_sim.geometry.motor_geometry import is_compared_geometry_input
    _canon_geo = {**die_geo, **{k: v for k, v in ov.items() if v is not None}}
    _after = {**_canon_geo, **update}
    bad = []
    for k, v in update.items():
        # A derived key is not an edit: the live object recomputes it from the
        # inputs whatever value arrives, so it is judged through its inputs —
        # and the die's stored copy of it may be stale (2026-09-30).  An
        # unused key (slot_hs) moves nothing.
        if not is_compared_geometry_input(k, _after, _canon_geo):
            continue
        free = k in EDITABLE_UNDER_DIE_LOCK
        if free:
            if not cfg_locked:
                continue                  # die-lock alone leaves free keys open
            canon = ov.get(k, die_geo.get(k))
            lock_name = f"configuration '{cfg}'"
        else:
            if not die_locked:
                continue
            # THE CONFIGURATION'S OVERRIDE IS CANONICAL TOO (fixed 2026-09-11).
            # A die lock stops the DIE's geometry being edited; it was reading
            # the die's value as the only value a locked key may hold, which
            # made a configuration unloadable the moment it overrode anything
            # outside the three free keys.  On the large-format machine the die still carries
            # the old 4.5 x 1 mm strip winding and every reference generator configuration
            # overrides it with 9 x 0.5 mm: loading one was refused key by key
            # (423), the live machine kept the DIE's wire, and the user got a
            # panel showing "wire split 2 / parallel 3" for a machine wound
            # 1 x 4 ("where did wire split 2 come from here?").  An override is a
            # stored property of the configuration, not an edit — loading it is
            # exactly what the lock is meant to keep working.  A THIRD value,
            # typed by hand, is still refused.
            canon = ov.get(k, die_geo.get(k))
            lock_name = f"die '{die}'"
        if k == "stator_outer_notches":
            # a lamination FLAG: absent = on, so the canonical value is the
            # flag's meaning on the die/configuration, never "missing"
            from motor_ai_sim.geometry.motor_geometry import stator_outer_notches
            canon = stator_outer_notches(
                {k: ov[k]} if k in ov else {k: die_geo.get(k)})
        if canon is None:
            # A key the stamped file never carried has a canonical value all
            # the same — what its absence MEANS (no sleeve, one wire in hand):
            # the value `/payload` serves for it, so loading the configuration
            # itself keeps passing (2026-09-08: a sleeveless locked die refused
            # its own load with "sleeve_thickness locked by die", value null).
            canon = _ABSENT_MEANS.get(k)
        if canon is not None and _num_eq(v, canon):
            continue                      # writing the canonical value is a no-op
        bad.append({"field": k, "reason": f"locked by {lock_name}",
                    "locked_value": canon})
    if not bad:
        return None
    lvl = ("die and configuration are locked — geometry is read-only, only "
           "Simulation parameters may change"
           if (die_locked and cfg_locked) else
           "die is locked — only stack length, wire size and turn count may change")
    return {
        "error": "geometry is locked",
        "die": die, "config": cfg,
        "die_locked": die_locked, "config_locked": cfg_locked,
        "invalid_parameters": bad,
        "hint": lvl + ". Unlock in the Motors catalog (admin) or load another configuration.",
    }


# ── per-duty solver results ──────────────────────────────────────────────────

def _sees_server_paths(authorization: Optional[str]) -> bool:
    """Where a store sits on the server is for the staff, to find a file; a customer's listing does not carry it."""
    from motor_ai_sim import platform_agreement as _PA
    who = _auth.caller_identity(authorization)
    return bool(who.get("is_admin")) or _PA.is_staff(who.get("role"))


@router.get("/duty_results/{die}/{cfg}")
def duty_results(die: str, cfg: str, response: Response,
                 authorization: str = Header(default=None)):
    """WHICH simulations each duty of this configuration has an answer for.

    Added 2026-09-09 with the full report.  The electromagnetic side has always
    been per duty — it is saved into the configuration yaml from the Simulation
    tab — but the thermal map, the rotor stress, the critical speeds and the
    coupled loop are stored ONCE PER MACHINE, for whichever duty was solved
    last.  ``motor_ai_sim.duty_results`` now files a compact copy of each of
    those under the duty the catalog context named at the time, and this is the
    read-only view of that store: a duty with no entry for a kind has not been
    solved for it, which is a different statement from "zero".

    READ ONLY, and cheap: a few dozen scalars per duty, no meshes, no fields.
    Nothing is solved and nothing is written by this endpoint.
    """
    from motor_ai_sim import duty_results as dr

    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_access(die, authorization, cfg)
    response.headers["Cache-Control"] = "no-store"
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    stored = dr.get(die, cfg)
    ctx = dr.active_context()
    from motor_ai_sim import duty_headline as _DH
    e3_now = _DH.config_end3d(_die_doc_for_sig(die), c)
    duties = []
    for d in (c.get("duties") or []):
        if not isinstance(d, dict):
            continue
        d = _DH.view(d, e3_now, number=_card_number)      # the torque and power the catalog row prints
        name = str(d.get("name") or "")
        e = stored.get(name) or {}
        duties.append({
            "duty": name,
            "mode": d.get("mode"),
            "rpm": d.get("rpm"),
            "torque_nm": d.get("torque_nm"),
            "power_kw": d.get("power_kw"),
            "current_arms": d.get("current_arms"),
            "gamma_deg": d.get("gamma_deg"),
            # The electromagnetic column is the duty's OWN saved block; it is
            # named here, never copied, so the catalogue stays the one answer.
            "em_saved_at": (d.get("result") or {}).get("recorded_at")
                           or d.get("saved_at"),
            "kinds": dr.kinds_present({**e, "em": {"source": "yaml"}
                                       if d.get("summary") or d.get("result")
                                       else None}),
            "results": e,
        })
    return {"die": die, "config": cfg, "duties": duties,
            **({"store": str(dr.store_path())} if _sees_server_paths(authorization) else {}),
            "active_duty": (ctx[2] if (ctx and ctx[0] == die and ctx[1] == cfg)
                            else None)}


@router.get("/duty_fields/{die}/{cfg}")
def duty_fields(die: str, cfg: str, response: Response,
                authorization: str = Header(default=None)):
    """WHICH duties of this configuration have a stored FIELD, and how big it is.

    The array half of ``/duty_results`` (2026-09-09, user: *"let's save all
    the simulation fields — electromagnetic, thermal, and mechanical
    alike"*).  ``motor_ai_sim.duty_fields`` keeps each duty's own mesh and
    map arrays under ``<die>/runs/<configuration>/<duty>/fields/<kind>.npz``, so
    a report can draw four duties' temperature maps side by side instead of the
    last-solved one four times.

    A LISTING, never the arrays: kinds, byte sizes, the stamp each field was
    solved at and the geometry fingerprint it was solved on.  The arrays are tens
    of thousands of elements each and belong in the document builder, which reads
    them off the disk itself; shipping them through JSON to answer "what is
    stored?" is the mistake ``/api/thermal/last?field=false`` exists to avoid.
    Nothing is solved and nothing is written here.
    """
    from motor_ai_sim import duty_fields as dfl

    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_access(die, authorization, cfg)
    response.headers["Cache-Control"] = "no-store"
    # The configuration must EXIST — same gate as /duty_results.  A listing that
    # answered "nothing stored" for a mistyped name would read as "solve it
    # again", which is the wrong instruction and an expensive one.
    _load_yaml(_cfg_file(die, cfg), "configuration")
    stored = dfl.have(die, cfg)
    ctx = dfl.active_context()
    paths = _sees_server_paths(authorization)
    if not paths:
        stored = {duty: [{k: v for k, v in r.items() if k != "path"} for r in rows] for duty, rows in stored.items()}
    return {
        "die": die, "config": cfg,
        "duties": [{"duty": duty,
                    "kinds": [r["kind"] for r in rows],
                    "bytes": sum(int(r.get("bytes") or 0) for r in rows),
                    "fields": rows}
                   for duty, rows in sorted(stored.items())],
        "kinds": list(dfl.KINDS),
        **({"root": str(dfl._dies_dir() / die / "runs" / cfg)} if paths else {}),
        "active_duty": (ctx[2] if (ctx and ctx[0] == die and ctx[1] == cfg)
                        else None),
    }


# ── datasheet export ─────────────────────────────────────────────────────────

@router.get("/datasheet/{die}/{cfg}")
def datasheet(die: str, cfg: str, authorization: str = Header(default=None)):
    """The configuration as a spreadsheet anyone can read: one column per duty,
    then the design and battery blocks, a detail sheet and a page explaining
    what every number means.

    .xlsx — Google Sheets opens it natively (upload → Open with Sheets), as do
    Excel and LibreOffice.  Built from what is already stored, so it costs no
    solve time and writes nothing."""
    from fastapi.responses import Response

    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_access(die, authorization, cfg)
    d = _load_yaml(_die_file(die), "die")
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    if not (c.get("duties") or []):
        raise HTTPException(400, detail=(
            f"{die} / {cfg} has no saved duty yet — run the point in Simulation "
            "and save it to a duty first, otherwise the datasheet would be empty"))
    # the measured curves live on the catalog card of the same machine, if it
    # has one — the card is named "<die> <configuration>"
    passport = None
    try:
        import json
        cat_path = _ws_root_f() / "motor_catalog.json"
        cards = json.loads(cat_path.read_text(encoding="utf-8")).get("motors", [])
        want = f"{die} {cfg}".casefold()
        hit = next((m for m in cards
                    if str(m.get("name") or "").casefold() == want), None)
        if hit is None:
            same = [m for m in cards
                    if str(m.get("name") or "").casefold().startswith(die.casefold())
                    and (m.get("passport") or {}).get("passport")]
            hit = same[0] if len(same) == 1 else None
        if hit and (hit.get("passport") or {}).get("passport"):
            # a card of the same die is only THIS configuration's card if the
            # build matches — otherwise its curves belong to another machine
            p = hit["passport"]["passport"]
            g = dict((d.get("geometry") or {}))
            g.update(c.get("geometry_overrides") or {})
            same = (abs(float(p.get("L0_mm") or 0) - float(g.get("motor_length") or 0)) < 1e-6
                    and abs(float(p.get("N0") or 0)
                            - float(g.get("num_wires_per_slot") or 0)) < 1e-6)
            if same:
                from motor_ai_sim.end3d_names import linked_passport
                passport = dict(linked_passport(hit["passport"]))
                # the angle the passport was measured at — the datasheet's
                # calculator has to say that it cannot vary it
                gam = hit.get("gamma_deg")
                if gam is None:                    # family cards carry it on the preset
                    try:
                        from motor_ai_sim.routes.presets import _load_presets
                        _p = (_load_presets().get(hit.get("preset") or "") or {})
                        gam = (_p.get("simulation") or {}).get("phase_offset_deg")
                    except Exception:              # noqa: BLE001
                        gam = None
                passport["gamma_deg"] = gam
    except Exception:                                         # noqa: BLE001
        passport = None                      # curves are a bonus, never a blocker

    try:
        from motor_ai_sim.datasheet import build_datasheet
        # wire coating is pure geometry — measured here (cached), no FEM
        try:
            from motor_ai_sim.masses import slot_fill_from_cad
            _geo = dict(d.get("geometry") or {})
            _geo.update(c.get("geometry_overrides") or {})
            _slot = slot_fill_from_cad(_geo)
        except Exception:                                     # noqa: BLE001
            _slot = None
        # THE STORED COUPLED RECORDS, for the 20 °C catalogue constants only
        # (owner 2026-09-18).  They live in `.duty_results.json` and not in the
        # yaml, so this is the one thing the card needs that its two documents
        # do not carry; a store that cannot be read simply leaves those four
        # lines out.
        try:
            from motor_ai_sim import duty_results as _dr
            _cpl = {k: (v or {}).get("coupled")
                    for k, v in (_dr.get(die, cfg) or {}).items()
                    if isinstance(v, dict) and isinstance(v.get("coupled"), dict)}
        except Exception:                                     # noqa: BLE001
            _cpl = None
        # THE motor mass on the card is the FULL assembled mass (owner 2026-10-14); a motor with no built CAD
        # bill of materials keeps the active mass and the card says so.
        _mass = None
        try:
            from motor_ai_sim.modules import motor_mass as _mm
            _fm = _mm.full_mass(die, cfg, dies_dir=_die_dir(die).parent)
            _mass = {"full_kg": _fm.total_kg, "active_kg": _fm.active_kg, "partial": _fm.partial,
                     "rotating_kg": _fm.rotating_kg, "kit": _fm.kit, "scope": _fm.scope,
                     "parts": [(p.name, p.material_id, p.mass_kg) for p in _fm.parts if p.counted and p.mass_kg]}
        except Exception:                                     # noqa: BLE001 - the card never fails for a mass
            _mass = None
        blob = build_datasheet(die=die, cfg=cfg, die_doc=d, cfg_doc=c,
                               passport=passport, slot=_slot, coupled=_cpl, mass_info=_mass)
    except Exception as e:                                    # noqa: BLE001
        log.exception("datasheet build failed for %s/%s", die, cfg)
        raise HTTPException(500, detail=f"datasheet build failed: {e}")
    fname = f"{die} {cfg} datasheet.xlsx".replace('"', "")
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"',
                 "Content-Length": str(len(blob))})


# ── apply payload ────────────────────────────────────────────────────────────

@router.get("/payload/{die}/{cfg}")
def payload(die: str, cfg: str, duty: Optional[str] = None,
            authorization: str = Header(default=None)):
    """Everything the frontend needs to APPLY a configuration (and optionally a
    duty) through the EXISTING endpoints: merged geometry, winding, sim values.
    Nothing is written here."""
    die, cfg = _check_name(die, "die"), _check_name(cfg, "configuration")
    _require_die_access(die, authorization, cfg)
    d = _load_yaml(_die_file(die), "die")
    c = _load_yaml(_cfg_file(die, cfg), "configuration")
    geo = dict(d.get("geometry") or {})
    # A null override is an override that says nothing — the die's value stands
    # (older saves wrote `wire_parallel: null` for "not set").
    geo.update({k: v for k, v in (c.get("geometry_overrides") or {}).items()
                if v is not None})
    # A key the die never carried is a key the frontend's PUT leaves at the
    # PREVIOUS machine's value — PUT /api/geometry merges over what is loaded.
    # Eleven of thirteen dies predate `sleeve_thickness`, so loading any of
    # them from a sleeved large-format machine kept its 2.5 mm band and the PUT was refused
    # ("not thinner than air_gap (0.65 mm)" — user 2026-09-08: "I want to load
    # reference configuration, and it won't load"); a stray `wire_parallel: 3` would likewise have
    # turned a 21-turn machine into a 7-turn one without a word.  Say what
    # absence MEANS, explicitly, so the payload describes the whole machine.
    for _k, _v in _ABSENT_MEANS.items():
        if geo.get(_k) is None:
            geo[_k] = _v
    # The derived fields the die STORES are copies, stale on most dies until
    # scripts/migrate_derived_geometry.py has run.  They are recomputed from
    # the merged inputs while the switch is on (the default): the PUT this payload feeds
    # writes them into motor_config.yaml, whose raw block the passport /
    # bench-Ld/Lq key (`_geometry_fingerprint`) hashes — see
    # motor_geometry.fresh_derived_on_write for the order of operations.
    from motor_ai_sim.geometry.motor_geometry import (fresh_derived_on_write,
                                                      refresh_derived_geometry)
    if fresh_derived_on_write():
        geo = refresh_derived_geometry(geo)
    # The same rule for the materials: a part the configuration does not name
    # is the project's standard for it, said explicitly, so the load replaces
    # whatever the previous machine left in the shared assignment.
    mats = {k: v for k, v in (c.get("materials") or {}).items() if v}
    # A part the configuration does not name, but the DUTY being loaded does,
    # is the duty's (2026-09-11).  Every duty saved since 2026-09-09 carries the
    # full material map it was solved with, so this reads the choice back on
    # machines whose configuration block was written before the detector above
    # was fixed — without rewriting a single catalog file.  Only then does the
    # project's standard fill what is still unnamed.
    if duty:
        _d = next((x for x in (c.get("duties") or [])
                   if isinstance(x, dict) and str(x.get("name") or "") == duty),
                  None)
        for _k, _v in ((_d or {}).get("materials") or {}).items():
            if _v and not mats.get(_k):
                mats[_k] = _v
                log.info("family: '%s/%s' does not name %s — taken from duty "
                         "'%s' (%s)", die, cfg, _k, duty, _v)
    # What is STILL unnamed takes the project standard where there is one, and
    # the load says so in one line (2026-10-30: the L90's liner was absent from
    # its file, the load filled Nomex without a word, and every winding
    # temperature of that machine was solved with k 0.14 instead of Al2O3's 24).
    # A part with no project standard is not invented — it is named in the same
    # line, because the load then leaves the previous machine's choice in place.
    # Refusing the load instead was rejected: most catalog files written before
    # 2026-10-30 lack a liner, and a load is how the engineer gets to the
    # Materials tab to fix one.  scripts/list_configs_missing_materials.py
    # lists the files that need it.
    _defaulted: Dict[str, str] = {}
    for _k, _v in _ABSENT_MATERIALS.items():
        if not mats.get(_k):
            mats[_k] = _v
            _defaulted[_k] = _v
    try:
        _sleeved = float(geo.get("sleeve_thickness") or 0.0) > 0.0
    except (TypeError, ValueError):
        _sleeved = False
    _unnamed = [k for k in _SAVED_MATERIAL_KEYS
                if not mats.get(k) and (k != "sleeve" or _sleeved)]
    _note_parts = []
    if _defaulted:
        _note_parts.append("not saved in this configuration: " + ", ".join(
            "%s %s" % (_MATERIAL_NOTE_LABEL.get(k, k), v)
            for k, v in _defaulted.items()) + " (project default)")
    if _unnamed:
        _note_parts.append(", ".join(_MATERIAL_NOTE_LABEL.get(k, k)
                                     for k in _unnamed) + " not named, kept as loaded")
    _material_note = "; ".join(_note_parts)
    if _material_note:
        log.info("family: apply '%s/%s' — %s", die, cfg, _material_note)
    poles = int(geo.get("num_poles") or 0)
    # The winding the frontend PATCHes must be one THIS lamination has: a
    # configuration copied from a 24-slot die still saying `2S` on 48 slots was
    # refused by PATCH /api/winding/config ("Connection '2S' invalid") and the
    # previous machine's connection stayed live.  Re-pick it for the apply
    # (the file itself is fixed by the copy / transition paths).  The re-pick
    # is logged by _repick_config_winding and never sent to the panel: a load
    # announces nothing (owner 2026-10-30).
    _wc = {"winding": dict(c.get("winding") or {})}
    _repick_config_winding(_wc, geo, f"apply '{die}/{cfg}'")
    _cc_apply = None
    _o_n, _n_n = (c.get("winding") or {}).get("n_coils_per_phase"), _wc["winding"].get("n_coils_per_phase")
    if _o_n is not None and _n_n is not None and _o_n != _n_n:
        _cc_apply = {"from": _o_n, "to": _n_n}      # shown, not written: the file keeps its value until a save
    out = {
        "die": die, "config": cfg,
        "geometry": geo,
        "winding": _wc["winding"],
        **({"coil_count_corrected": _cc_apply} if _cc_apply else {}),
        "materials": mats,
        # {part: default} for the parts filled from _ABSENT_MATERIALS, and the
        # one-line statement of it (plus any part left as loaded) — the load
        # appends it to its "applied" line.  Absent when the file names all.
        **({"material_defaults": _defaulted} if _defaulted else {}),
        **({"material_note": _material_note} if _material_note else {}),
        # Per-part accounting the configuration was built and characterised
        # under — applied the same way its materials are, so a frameless
        # configuration loads frameless instead of silently regrowing a shaft.
        "parts": c.get("parts") or {},
        "sim": {
            "end_winding_factor": c.get("end_winding_factor"),
            "daxis_deg": d.get("daxis_deg"),
            "connection": _wc["winding"].get("connection"),
            # The terminal connection: the configuration's winding block, else
            # the DUTY's own saved panel setting, and "star" only when neither
            # says.  A configuration written before `star_delta` existed
            # carried no key, so every ▶ reset the panel to star — the large-format machine's
            # peak point ran twice in star on 2026-09-13 (586.9 A in the
            # winding instead of 338.85, copper ×3, 272 °C, loop refused).
            "star_delta": _star_delta_of(c, duty),
        },
    }
    if duty is not None:
        found = next((x for x in (c.get("duties") or [])
                      if x.get("name") == duty), None)
        if found is None:
            raise HTTPException(404, detail=f"duty '{duty}' not found in {die}/{cfg}")
        rpm = float(found.get("rpm") or 0)
        # A copy of the stored entry, which is how the duty's own
        # `materials:` dict (its per-duty material picks — DutySpec above)
        # reaches the frontend: `out["duty"]["materials"]` is the DUTY's partial
        # override, `out["materials"]` above is the CONFIGURATION's assignment.
        # Two different things at two different levels — do not merge them here.
        # `duty_cycle` rides along the same way, unchanged: ▶ restores the cycle
        # the duty was defined with, not whatever the last panel held.
        # Only its torque, power and efficiency are the catalog row's
        # (duty_headline); a duty without a saved run keeps its own.
        from motor_ai_sim import duty_headline as _DH
        out["duty"] = _DH.view(found, _DH.config_end3d({"geometry": geo}, None))
        # The stored per-excitation runs are NOT part of the apply payload:
        # they have their own endpoint (/duty_runs) which gunzips the
        # waveforms with them, and duplicating their settings + summaries here
        # would put tens of kilobytes nobody reads on every ▶.
        out["duty"].pop("runs", None)
        # A Stage-A 3D passport measured AFTER this duty was recorded: the
        # stored summary froze end3d=null at solve time.  The last-transient
        # restore already heals that case (_refresh_summary_shape's
        # passport-arrived clause) — stored duties must not lag behind it, so
        # the CURRENT configuration geometry's passport is attached at serve
        # time, same shape as the live summary builder.  Nothing is written;
        # the yaml keeps its honest null.
        try:
            _summ = found.get("summary")
            # v12-era snapshots carry a PM-only saturation reference whose
            # droop can be negative (koef > 100 %); the koef is a saturation
            # measure and is clamped to <= 100 on every serve path.
            if isinstance(_summ, dict):
                _sat = _summ.get("saturation")
                if (isinstance(_sat, dict)
                        and float(_sat.get("droop_pct") or 0) < 0):
                    _summ = dict(_summ)
                    _summ["saturation"] = {**_sat, "droop_pct": 0.0}
                    out["duty"]["summary"] = _summ
            if isinstance(_summ, dict) and _summ.get("end3d") is None \
                    and _summ.get("shaft_convention") == "fe_on_shaft_k3d_v1":
                # a run on the shaft-side convention keeps ITS factor: its shaft numbers were built with it, so
                # a passport measured later is not attached to it (re-solve to use it; shaft_convention)
                from motor_ai_sim.routes.simulation import (_end3d_lookup,
                                                            _geometry_fingerprint)
                if _end3d_lookup(_geometry_fingerprint(geo), geo, diag={}):
                    _s2 = dict(_summ)
                    _s2["end3d_note"] = ("a 3-D passport measured after this run is not applied to its numbers; "
                                         "re-solve the point to use it")
                    out["duty"]["summary"] = _s2
            elif isinstance(_summ, dict) and _summ.get("end3d") is None:
                from motor_ai_sim.routes.simulation import (_end3d_lookup,
                                                            _geometry_fingerprint)
                _e3diag: dict = {}
                _e3 = _end3d_lookup(_geometry_fingerprint(geo), geo, diag=_e3diag)
                if not _e3 and _e3diag.get("note"):
                    # a passport of another geometry was NOT lent (stack length outside the measured span): say so
                    _s2 = dict(_summ)
                    _s2["end3d_note"] = _e3diag["note"]
                    out["duty"]["summary"] = _s2
                if _e3:
                    _s2 = dict(_summ)
                    _T = _s2.get("T_em_avg_Nm")
                    _V = _s2.get("V_line_peak_V")
                    from motor_ai_sim.voltage_3d import load_factor as _load_k
                    _s2["end3d"] = {
                        **_e3,
                        # torque factor: measured k_T, else k_flux
                        "T_corrected_Nm": (round(float(_T) * float(
                            _e3.get("k_torque") or _e3["k_flux"]), 3)
                                           if _T is not None else None),
                        # the ends take the magnets' part of a loaded voltage only
                        "V_line_peak_corrected_V": (round(float(_V) * float(_load_k(_s2, _e3["k_flux"]) or _e3["k_flux"]), 2)
                                                    if _V else None),
                    }
                    out["duty"]["summary"] = _s2
        except Exception:   # noqa: BLE001 — no passport is the normal state
            pass
        if isinstance(out["duty"].get("summary"), dict):
            out["duty"]["summary"] = _summary_with_full_mass(out["duty"]["summary"], die, cfg)
        out["sim"].update({
            "mode": found.get("mode", "motor"),
            "current_a": found.get("current_arms"),
            "rpm": rpm,
            "gamma_deg": found.get("gamma_deg"),
            "frequency": round(rpm * (poles / 2) / 60.0, 2) if poles else None,
        })
    return out


# ═══════════════════════════════════════════════════════════════════════════
#  CONFIGURATION HISTORY — see it, roll back to it
# ═══════════════════════════════════════════════════════════════════════════
# `_save_yaml` has snapshotted every changed save into
# config/dies/.history/<die>/<file>.<stamp>.yaml since 2026-08-24 (30 newest
# per file); what was missing was a way to LOOK at those snapshots and put one
# back without a file manager (user 2026-09-12: "a history of saved parameters
# per configuration, so we can roll back at any moment — geometry and duties
# for simulation").  A snapshot IS exactly that: the
# configuration file holds geometry_overrides, winding, materials and the
# duties with their operating points and solver settings; the die file holds
# the base geometry.
#
# Restoring goes through `_save_yaml`, so the version being replaced is
# snapshotted first — a rollback is itself undoable.  Results (`runs/`, the
# per-duty store) are NOT touched: a restored configuration whose duties carry
# a result stamped on a different build shows the mismatch like any stale row.

def _hist_dir(die: str) -> Path:
    return _die_dir(die).parent / ".history" / die


def _hist_stem(die: str, cfg: Optional[str]) -> str:
    return "die" if not cfg else str(cfg)


def _hist_parse_stamp(name: str, stem: str) -> Optional[str]:
    """'<stem>.<YYYYMMDD-HHMMSS>[.note].yaml' -> the stamp, or None."""
    if not name.startswith(stem + ".") or not name.endswith(".yaml"):
        return None
    st = name[len(stem) + 1:-5].split(".", 1)[0]
    ok = (len(st) == 15 and st[8] == "-" and st.replace("-", "").isdigit())
    return st if ok else None


def _hist_essentials(d: dict, is_die: bool) -> dict:
    """The part of a snapshot a person compares by eye."""
    if is_die:
        g = dict(d.get("geometry") or {})
        keep = ("stator_diameter", "motor_length", "num_slots", "num_poles",
                "air_gap", "magnet_height", "sleeve_thickness", "core_thickness",
                "tooth_width", "slot_height", "slot_width", "wire_width",
                "wire_height", "num_wires_per_slot", "wire_parallel", "wire_split")
        return {"geometry": {k: g.get(k) for k in keep if g.get(k) is not None},
                "materials": dict(d.get("materials") or {})}
    duties = []
    for du in (d.get("duties") or []):
        if isinstance(du, dict):
            duties.append({"name": du.get("name"),
                           "current_arms": du.get("current_arms"),
                           "rpm": du.get("rpm"), "gamma_deg": du.get("gamma_deg"),
                           "mode": du.get("mode")})
    return {"geometry_overrides": dict(d.get("geometry_overrides") or {}),
            "winding": dict(d.get("winding") or {}),
            "materials": dict(d.get("materials") or {}),
            "duties": duties}


def _hist_diff(a: dict, b: dict) -> List[str]:
    """Flat 'key: now -> snapshot' lines between two essentials dicts."""
    out: List[str] = []

    def walk(x, y, pfx):
        if isinstance(x, dict) or isinstance(y, dict):
            x = x if isinstance(x, dict) else {}
            y = y if isinstance(y, dict) else {}
            for k in sorted(set(x) | set(y)):
                walk(x.get(k), y.get(k), pfx + str(k) + ".")
        elif isinstance(x, list) or isinstance(y, list):
            # duties: pair by NAME so a row reads "duties.peak.current_arms:
            # 634 -> 687", not two whole lists side by side
            x = x if isinstance(x, list) else []
            y = y if isinstance(y, list) else []
            key = lambda e, i: (str(e.get("name")) if isinstance(e, dict)
                                and e.get("name") is not None else "#%d" % i)
            dx = {key(e, i): e for i, e in enumerate(x)}
            dy = {key(e, i): e for i, e in enumerate(y)}
            for k in list(dx) + [k for k in dy if k not in dx]:
                if k not in dy:
                    out.append("%s%s: present -> removed" % (pfx, k))
                elif k not in dx:
                    out.append("%s%s: absent -> added" % (pfx, k))
                else:
                    walk(dx[k], dy[k], pfx + k + ".")
        elif x != y:
            out.append("%s: %s -> %s" % (pfx[:-1], x, y))
    walk(a, b, "")
    return out


@router.get("/history/{die}")
def configuration_history(die: str, config: Optional[str] = None,
                          authorization: Optional[str] = Header(None)):
    """Snapshots of one configuration (or of the die's base geometry when
    `config` is omitted), newest first, each with the lines that differ from
    what is on disk NOW — a row reads "wire_height: 0.5 -> 1.0", not just a
    timestamp."""
    acc = _require_die_access(die, authorization)
    is_die = config is None
    if config and not config_allowed(acc, die, config):
        # a PRIVATE configuration has no history the caller can see: the answer
        # a configuration that never existed gets
        return {"die": die, "config": config, "file": f"{config}.yaml", "snapshots": []}
    stem = _hist_stem(die, config)
    cur_p = _die_file(die) if is_die else _cfg_file(die, config)
    cur = (_hist_essentials(_load_yaml(cur_p, "die" if is_die else "configuration"),
                            is_die) if cur_p.exists() else {})
    rows = []
    hdir = _hist_dir(die)
    if hdir.is_dir():
        for f in sorted(hdir.iterdir(), reverse=True):
            st = _hist_parse_stamp(f.name, stem)
            if not st:
                continue
            try:
                d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            except Exception:      # noqa: BLE001
                continue
            ess = _hist_essentials(d, is_die)
            rows.append({
                "stamp": st,
                "taken": "%s-%s-%s %s:%s:%s" % (st[:4], st[4:6], st[6:8],
                                                st[9:11], st[11:13], st[13:15]),
                "note": f.name[len(stem) + 1 + 15:-5].lstrip("."),
                "size": f.stat().st_size,
                "diff_vs_now": _hist_diff(cur, ess)[:40],   # what a restore CHANGES
                "essentials": ess,
            })
    return {"die": die, "config": config, "file": cur_p.name, "snapshots": rows}


class HistoryRestore(BaseModel):
    die: str
    config: Optional[str] = None     # None = the die's base geometry (die.yaml)
    stamp: str                       # YYYYMMDD-HHMMSS of the snapshot


@router.post("/history/restore")
@one_save_at_a_time
def configuration_history_restore(req: HistoryRestore,
                                  authorization: Optional[str] = Header(None),
                                  take_id: Optional[str] = Header(None, alias="X-Take-Id")):
    """Put a snapshot back as the configuration (or die) file.  The version
    being replaced is snapshotted first by `_save_yaml`, so this is undoable
    by restoring the newest entry."""
    acc = _require_die_access(req.die, authorization)
    _take_guard(req.die, {**_who_of_header(authorization), "take_id": take_id or ""}, req.config)
    stem = _hist_stem(req.die, req.config)
    hdir = _hist_dir(req.die)
    cand = (sorted(hdir.glob("%s.%s*.yaml" % (stem, req.stamp)))
            if hdir.is_dir() else [])
    if req.config and not config_allowed(acc, req.die, req.config):
        cand = []          # a PRIVATE configuration has no snapshot the caller can restore
    if len(cand) != 1:
        raise HTTPException(404, detail="no such snapshot: %s at %s (%d match)"
                            % (stem, req.stamp, len(cand)))
    d = _load_yaml(cand[0], "snapshot")
    dst = _die_file(req.die) if req.config is None else _cfg_file(req.die, req.config)
    _save_yaml(dst, d)
    try:
        from motor_ai_sim.config import clear_config_cache
        clear_config_cache()
    except Exception:      # noqa: BLE001
        pass
    return {"ok": True, "restored": cand[0].name, "into": dst.name}


# ── the community layer: publishing (migration Stage 2) ──────────────────────
#
# WHY A THIRD LAYER.  ``shared/`` is the vendor's catalog and ``workspaces/`` is
# private; between them sits the thing the user actually asked for — *"a user
# PUBLISHES a die/configuration/duty from their workspace; everyone registered
# sees it read-only with the author's name"*.  It is not the shared catalog
# (nobody vetted it) and it is not private (that is the point), so it is its
# own layer.
#
# NAMESPACED PER OWNER — ``published/<ws_id>/<die>/`` — because two accounts may
# both have a "CIANO28 85" and neither of them is wrong.  Everywhere a published
# die of ANOTHER account is named, it is named ``"<die> · by <name>"``; ``·`` is
# already a legal die-name character, so that label is itself a legal die name
# and every existing route addresses it without a second scheme.
#
# WHAT TRAVELS: the yaml documents AND the results — the run sidecars, the field
# ``.npz`` files and the per-duty result rows.  A published duty with no numbers
# in it would be a drawing, not an answer, and the report is the reason anyone
# would publish at all.

class PublishNote(BaseModel):
    note: Optional[str] = None


def _pub_ns(ws_id: Optional[str] = None) -> Path:
    return Path(str(_WS.published_root())) / str(ws_id or _WS.workspace().id)


def _pub_identity(authorization) -> dict:
    """The caller, refused unless they are a NAMED account.

    Publishing stamps an author onto a document every other account will read;
    ``anonymous`` is not an author, it is the absence of one.
    """
    if not _ws_layering():
        raise HTTPException(409, detail=(
            "publishing needs the multi-user layout (WORKSPACES_ROOT) — this "
            "installation has one workspace and nothing to publish to"))
    from motor_ai_sim.auth import ADMIN_OWNER, ANON_OWNER
    who = caller_identity(authorization)
    ident = str(who.get("id") or "")
    if not ident or ident in (ANON_OWNER, ADMIN_OWNER):
        raise HTTPException(401, detail="sign in to publish")
    return who


def _pub_stamp(doc: dict, email: str, note: Optional[str] = None) -> dict:
    doc = dict(doc)
    doc["published_by"] = email
    doc["published_at"] = datetime.now().isoformat(timespec="seconds")
    if note:
        doc["published_note"] = str(note)[:400]
    return doc


def _pub_copy_results(die: str, cfg: str, duties: list, dst_die: Path) -> dict:
    """The run sidecars and field files of the named duties, copied across.

    Best-effort per file and deliberately so: a publish that half-copied is
    repaired by publishing again, while a publish that 500s on one locked
    ``.npz`` teaches the user not to publish at all.
    """
    import shutil as _sh
    n_runs = n_fields = 0
    for entry in duties:
        if not isinstance(entry, dict):
            continue
        for rel in _duty_run_files(entry):
            src = _run_path(die, rel)
            if not src.is_file():
                continue
            dst = dst_die / str(rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                _sh.copy2(src, dst)
                n_runs += 1
            except OSError:
                log.warning("publish: could not copy the run sidecar %s", src)
        stem = _run_stem(str(entry.get("name") or ""))
        fsrc = _w_die_dir(die) / "runs" / str(cfg) / stem / "fields"
        if fsrc.is_dir():
            fdst = dst_die / "runs" / str(cfg) / stem / "fields"
            fdst.mkdir(parents=True, exist_ok=True)
            for f in sorted(fsrc.glob("*.npz")):
                try:
                    _sh.copy2(f, fdst / f.name)
                    n_fields += 1
                except OSError:
                    log.warning("publish: could not copy the field file %s", f)
    return {"runs": n_runs, "fields": n_fields}


def _pub_results_store(dst_die: Path, die: str, cfg: Optional[str],
                       duties: Optional[list]) -> int:
    """Mirror this die's rows of ``.duty_results.json`` into the published die.

    A per-die file rather than a slice of the workspace store, in the SAME
    schema, so the read-through in ``duty_results`` is one extra path and not a
    second format.
    """
    try:
        import json as _json
        from motor_ai_sim import duty_results as _dr
        from motor_ai_sim import json_store as _js
        src = (_dr.read_all().get("results") or {}).get(str(die)) or {}
        keep: Dict[str, Any] = {}
        for c, node in src.items():
            if cfg is not None and c != str(cfg):
                continue
            if duties is None:
                keep[c] = node
            else:
                names = {str(d.get("name")) for d in duties
                         if isinstance(d, dict)}
                sel = {k: v for k, v in (node or {}).items() if k in names}
                if sel:
                    keep[c] = sel
        p = dst_die / ".duty_results.json"
        prev: Dict[str, Any] = {}
        if p.is_file():
            # strict: a file that exists and cannot be read raises, and the results published earlier stay
            prev = ((_js.read_json_strict(p, {}) or {}).get("results") or {}).get(str(die)) or {}
        for c, node in keep.items():
            prev.setdefault(c, {}).update(node)
        if not prev:
            return 0
        _js.atomic_write_text(p, _json.dumps(
            {"version": _dr.VERSION,
             "updated_at": datetime.now().isoformat(timespec="seconds"),
             "results": {str(die): prev}}, ensure_ascii=False, default=str))
        return sum(len(v) for v in prev.values())
    except Exception as exc:                     # noqa: BLE001
        log.warning("publish: duty results not mirrored for %s (%s)", die, exc)
        return 0


def _pub_put(p: Path, doc: dict) -> None:
    """Write a document INTO the published layer.

    Not through ``_save_yaml``: that function's whole job is to keep writes out
    of the other layers, and this is the one call that is allowed in.
    """
    import yaml as _y
    from motor_ai_sim import construction_privacy as _cp
    if not _cp.caller_may_keep_construction():
        # a publisher without the gate never publishes the CAD basis (R5)
        doc = _cp.redact(doc)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(_y.safe_dump(doc, sort_keys=False, allow_unicode=True),
                   encoding="utf-8")
    tmp.replace(p)


def _publish(die: str, cfg: Optional[str], duty: Optional[str],
             authorization, note: Optional[str] = None) -> dict:
    who = _pub_identity(authorization)
    email = str(who["id"])
    die = _check_name(die, "die")
    src_die = _w_die_dir(die)
    if not (src_die / "die.yaml").is_file():
        raise HTTPException(404, detail=(
            f"die '{die}' is not in your workspace — you publish your own "
            "work, not somebody else's"))
    ns = _pub_ns()
    ns.mkdir(parents=True, exist_ok=True)
    import json as _json
    (ns / _WS.OWNER_FILE).write_text(
        _json.dumps({"email": email, "name": _WS.owner_display_name(email)}),
        encoding="utf-8")
    dst_die = ns / die
    dst_die.mkdir(parents=True, exist_ok=True)
    _pub_put(dst_die / "die.yaml",
             _pub_stamp(_load_yaml(src_die / "die.yaml", "die"), email, note))

    cfg_names = ([_check_name(cfg, "configuration")] if cfg else
                 [p.stem for p in sorted(src_die.glob("*.yaml"))
                  if p.name != "die.yaml"])
    published: Dict[str, Any] = {}
    for cname in cfg_names:
        p = src_die / f"{cname}.yaml"
        if not p.is_file():
            raise HTTPException(404,
                                detail=f"configuration '{die}/{cname}' not found")
        c = _load_yaml(p, "configuration")
        duties = [d for d in (c.get("duties") or []) if isinstance(d, dict)]
        if duty is not None:
            duties = [d for d in duties if str(d.get("name")) == str(duty)]
            if not duties:
                raise HTTPException(
                    404, detail=f"duty '{die}/{cname}/{duty}' not found")
            # Publishing ONE duty must not retract the others already out
            # there: the previously published document's duties are kept and
            # only the named one is replaced.
            old = dst_die / f"{cname}.yaml"
            if old.is_file():
                prev = _load_yaml(old, "configuration")
                keep = [d for d in (prev.get("duties") or [])
                        if isinstance(d, dict)
                        and str(d.get("name")) != str(duty)]
                duties = keep + duties
        c["duties"] = duties
        _pub_put(dst_die / f"{cname}.yaml", _pub_stamp(c, email, note))
        published[cname] = _pub_copy_results(die, cname, duties, dst_die)
        published[cname]["duties"] = [str(d.get("name")) for d in duties]
        _pub_results_store(dst_die, die, cname, duties)

    log.info("family: '%s' published by %s (%d configuration(s))",
             die, email, len(published))
    return {"ok": True, "die": die, "owner": email,
            "label": _WS.published_label(die, email),
            "configs": published, "root": str(dst_die)}


@router.post("/publish/{die}")
def publish_die(die: str, req: Optional[PublishNote] = None,
                authorization: str = Header(default=None)):
    """Publish a whole die — every configuration, duty and stored answer."""
    return _publish(die, None, None, authorization, (req.note if req else None))


@router.post("/publish/{die}/{cfg}")
def publish_config(die: str, cfg: str, req: Optional[PublishNote] = None,
                   authorization: str = Header(default=None)):
    """Publish one configuration of a die."""
    return _publish(die, cfg, None, authorization, (req.note if req else None))


@router.post("/publish/{die}/{cfg}/{duty}")
def publish_duty(die: str, cfg: str, duty: str,
                 req: Optional[PublishNote] = None,
                 authorization: str = Header(default=None)):
    """Publish ONE duty — the others of the configuration stay as they were."""
    return _publish(die, cfg, duty, authorization, (req.note if req else None))


def _pub_find_ns(die: str, who: dict) -> tuple:
    """``(namespace dir, die name on disk)`` for something already published."""
    base, by = _WS.split_published_label(str(die))
    if not by:
        return (_pub_ns(), str(die))
    for lay in _WS.layers():
        if (lay.name == _WS.LAYER_PUBLISHED
                and _WS.owner_display_name(lay.owner) == by
                and (lay.dies_dir / base / "die.yaml").is_file()):
            return (lay.dies_dir, base)
    raise HTTPException(404, detail=f"'{die}' is not published")


def _unpublish(die: str, cfg: Optional[str], duty: Optional[str],
               authorization) -> dict:
    """Take it down.  The AUTHOR or an admin, and nobody else."""
    who = _pub_identity(authorization)
    email, is_admin = str(who["id"]), bool(who.get("is_admin"))
    ns, die = _pub_find_ns(die, who)
    owner = _WS._owner_email(ns)
    if not is_admin and ns.name != _WS.workspace().id:
        raise HTTPException(403, detail=(
            f"'{die}' was published by {owner or 'another account'} — only its "
            "author or an admin can change or withdraw it"))
    dd = ns / str(die)
    if not (dd / "die.yaml").is_file():
        raise HTTPException(404, detail=f"'{die}' is not published")
    import shutil as _sh
    if cfg is None:
        _sh.rmtree(dd, ignore_errors=True)
        log.warning("family: published die '%s' of %s withdrawn by %s",
                    die, owner or ns.name, email)
        return {"ok": True, "withdrawn": "die", "die": die}
    p = dd / f"{_check_name(cfg, 'configuration')}.yaml"
    if not p.is_file():
        raise HTTPException(404, detail=f"'{die}/{cfg}' is not published")
    if duty is None:
        p.unlink()
        _sh.rmtree(dd / "runs" / str(cfg), ignore_errors=True)
        log.warning("family: published '%s/%s' withdrawn by %s", die, cfg, email)
        return {"ok": True, "withdrawn": "config", "die": die, "config": cfg}
    c = _load_yaml(p, "configuration")
    was = len(c.get("duties") or [])
    rest = [d for d in (c.get("duties") or [])
            if isinstance(d, dict) and str(d.get("name")) != str(duty)]
    if len(rest) == was:
        raise HTTPException(404, detail=f"'{die}/{cfg}/{duty}' is not published")
    c["duties"] = rest
    _pub_put(p, c)
    _sh.rmtree(dd / "runs" / str(cfg) / _run_stem(str(duty)), ignore_errors=True)
    log.warning("family: published duty '%s/%s/%s' withdrawn by %s",
                die, cfg, duty, email)
    return {"ok": True, "withdrawn": "duty", "die": die, "config": cfg,
            "duty": str(duty)}


@router.delete("/publish/{die}")
def unpublish_die(die: str, authorization: str = Header(default=None)):
    return _unpublish(die, None, None, authorization)


@router.delete("/publish/{die}/{cfg}")
def unpublish_config(die: str, cfg: str,
                     authorization: str = Header(default=None)):
    return _unpublish(die, cfg, None, authorization)


@router.delete("/publish/{die}/{cfg}/{duty}")
def unpublish_duty(die: str, cfg: str, duty: str,
                   authorization: str = Header(default=None)):
    return _unpublish(die, cfg, duty, authorization)


@router.get("/community")
def community(response: Response, authorization: str = Header(default=None)):
    """What other accounts have published — the Community listing.

    Every REGISTERED account sees every published item; an anonymous visitor
    sees none.  Read-only by construction: nothing here is addressable for
    writing except through its own author's publish routes.
    """
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Authorization"
    acc = catalog_access(authorization)
    if acc["mode"] == MODE_ANONYMOUS or not _ws_layering():
        return {"items": [], "can_publish": False}
    me = _WS.workspace().id
    items = []
    for lay in _WS.layers():
        if lay.name != _WS.LAYER_PUBLISHED:
            continue
        who = _WS.owner_display_name(lay.owner)
        try:
            entries = sorted(lay.dies_dir.iterdir())
        except OSError:
            continue
        for dd in entries:
            if not dd.is_dir() or not (dd / "die.yaml").is_file():
                continue
            try:
                doc = _load_yaml(dd / "die.yaml", "die")
            except HTTPException:
                continue
            cfgs = []
            for cf in sorted(dd.glob("*.yaml")):
                if cf.name == "die.yaml":
                    continue
                if lay.owner_id != me and not may_see_config_file(
                        acc, dd.name, cf.stem, cf, layer=_WS.LAYER_PUBLISHED):
                    continue     # a private configuration is not in the community listing
                try:
                    c = _load_yaml(cf, "configuration")
                except HTTPException:
                    continue
                cfgs.append({"name": cf.stem,
                             "duties": [str(d.get("name")) for d in
                                        (c.get("duties") or [])
                                        if isinstance(d, dict)],
                             "published_at": c.get("published_at")})
            geo = doc.get("geometry") or {}
            items.append({
                "die": dd.name,
                # What every other route must be called with.
                "name": (dd.name if lay.owner_id == me
                         else _WS.published_label(dd.name, lay.owner)),
                "label": f"{dd.name} · by {who}",
                "owner": lay.owner, "owner_name": who,
                "mine": lay.owner_id == me,
                "published_by": doc.get("published_by"),
                "published_at": doc.get("published_at"),
                "note": doc.get("published_note"),
                "slots": geo.get("num_slots"), "poles": geo.get("num_poles"),
                "stator_diameter": geo.get("stator_diameter"),
                "configs": cfgs,
                "duties": sum(len(c["duties"]) for c in cfgs),
            })
    items.sort(key=lambda r: (not r["mine"], r["owner_name"], r["die"]))
    return {"items": items, "can_publish": True}
