"""Parametric geometry for electric motor cross-section.

This module provides:
- MotorGeometryParams: Parameters defining motor geometry

Units:
- All linear dimensions are in millimeters [mm]
- All angles are in degrees [deg]

Dependencies:
- NumPy
- OmegaConf (optional, for YAML config loading)
"""

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

import numpy as np

# Try to import omegaconf for YAML config loading
try:
    from omegaconf import OmegaConf
    HAS_OMEGACONF = True
except ImportError:
    HAS_OMEGACONF = False

# Default config path — the SAME one motor_ai_sim.config resolves (it honours
# MOTOR_AI_SIM_CONFIG).  A second, independently derived copy of this path meant
# a redirected config was read here from the real file: the API wrote one file
# and reloaded another.
from motor_ai_sim.config import DEFAULT_CONFIG_PATH  # noqa: E402  (path, not logic)

# mtime-keyed cache for from_yaml(): { resolved_path: (mtime_ns, geo_dict, derived_dict) }
# Auto-invalidates when the YAML is rewritten (geometry edit bumps mtime).
_FROM_YAML_CACHE: Dict[str, Any] = {}

HAS_MODULUS = False  # NVIDIA Modulus path removed


#: The geometry names this module DERIVES from primaries, in the form they are
#: stored in a geometry dict (motor_config.yaml `geometry:` carries all nine).
#: Mirrored by ``routes._validation.DERIVED_GEOMETRY_NAMES`` and
#: ``services.geometry_service._DERIVED_PARAMS``, which additionally list
#: num_slots / num_poles and the read-only radius PROPERTIES; those are not here
#: on purpose — see ``derived_geometry``.
DERIVED_GEOMETRY_FIELDS = (
    "stator_outer_radius", "stator_inner_radius",
    "rotor_outer_radius", "rotor_inner_radius",
    "angle_slot", "angle_pole", "slot_pitch", "pole_pitch",
    # STORED `slot_width` = the wire pitch the slot has to accept (column + 2 x wire_spacing_x + 2 x insulation).
    # It is NOT the pocket the builders cut into the iron: that is one wire_spacing_x narrower and is the COMPUTED
    # `pocket_width()` below (never stored).  Mesh, thermal and hashes read this stored one: do not change it.
    "slot_width",
)


#: Primary-by-type geometry keys the builder NEVER reads.  ``slot_hs`` is in
#: the schema and in every stored file, but ``cadquery_geometry`` does not use
#: it (owner 2026-09-14, again 2026-09-30: "not used at all"; the Fusion export
#: already leaves it out, ``routes.fusion.FUSION_EXCLUDED_NAMES``).  A
#: difference in it is therefore never a different machine: the duty-load
#: guard, the lock check and the report's same-machine test skip it.  It is
#: deliberately still hashed by ``routes.simulation._geometry_fingerprint``
#: (the passport / bench keys) — changing that print would orphan them.
UNUSED_GEOMETRY_KEYS = frozenset({"slot_hs"})

#: THE canonical classification of the non-primary geometry names (review of
#: PR #75, 2026-09-30: one source, tested for equality with what the
#: derivation returns — tests/test_die_derived_geometry.py).
#:
#: * ``DERIVED_GEOMETRY_FIELDS`` (above) — what ``derived_geometry`` returns.
#: * ``DERIVED_COUNT_FIELDS`` — the slot/pole totals.  Derived from the segment
#:   form (``num_seg`` x ``*_per_segment``) WHEN that form is present; a
#:   document without it uses the totals as its primary topology, so they are
#:   only skipped by a comparison when BOTH sides carry a valid segment form
#:   (``count_is_derived``).
#: * ``DERIVED_PROPERTY_NAMES`` — read-only ``MotorGeometryParams`` properties
#:   that can leak into a serialised dict; never stored on purpose.
#:
#: ``routes._validation.DERIVED_GEOMETRY_NAMES`` and
#: ``services.geometry_service._DERIVED_PARAMS`` must equal
#: ``ALL_DERIVED_GEOMETRY_NAMES`` (pinned by a test).
DERIVED_COUNT_FIELDS = ("num_slots", "num_poles")
DERIVED_PROPERTY_NAMES = ("stator_slot_radius", "rotor_core_radius",
                          "shaft_radius")
ALL_DERIVED_GEOMETRY_NAMES = frozenset(DERIVED_GEOMETRY_FIELDS) | frozenset(
    DERIVED_COUNT_FIELDS) | frozenset(DERIVED_PROPERTY_NAMES)

#: count key -> the per-segment primary it is the product of (with num_seg)
_COUNT_SEGMENT_KEY = {"num_slots": "num_slots_per_segment",
                      "num_poles": "num_poles_per_segment"}


#: The flag "stator outer notches" (2026-11-03) — a CONFIGURATION option on a
#: common die (owner 2026-11-03, routes.family.FREE_GEO_KEYS).  True (the default,
#: and what every die stamped before the flag means) = the wedge notches between
#: the slot units are cut from the stator OD down to the neck (``cut_width``
#: above the bore).  False = a smooth, full-circle OD (e.g. a submerged motor,
#: where the OD notches only add drag); ``cut_width`` and the notch fill radius
#: are then stored but unused.
#:
#: ABSENT MEANS TRUE, and the canonical stored form of TRUE is ABSENT: the key
#: is written only when it is False (``canonical_outer_notches``).  That keeps
#: every existing die, configuration, ``motor_config.yaml`` block and every hash
#: taken over them (``_geometry_fingerprint``, ``_build_sig``, the polygon and
#: CAD caches) byte-identical to what they were before the flag existed.
STATOR_OUTER_NOTCHES = "stator_outer_notches"

_FALSE_WORDS = frozenset({"false", "0", "no", "off", "none", ""})


def stator_outer_notches(g: Optional[Dict[str, Any]]) -> bool:
    """The ``stator_outer_notches`` flag of a geometry dict: absent / None = True.

    Accepts a bool, a number (0 = off) or a word ("false"/"off"/"0"/"no"), so a
    value that crossed JSON, YAML or a query string reads the same."""
    v = (g or {}).get(STATOR_OUTER_NOTCHES)
    if v is None:
        return True
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v) != 0.0
    if isinstance(v, str):
        return v.strip().lower() not in _FALSE_WORDS
    return bool(v)


#: A geometry dict carrying ALL of these describes a whole lamination (a die,
#: a configuration, the machine on screen), not a partial edit or a sweep
#: candidate's few knobs.
_WHOLE_LAMINATION_KEYS = ("stator_diameter", "core_thickness", "slot_height",
                          "tooth_width", "tooth2_width", "cut_width")


def describes_whole_lamination(g: Optional[Dict[str, Any]]) -> bool:
    """Does ``g`` state a whole lamination?  Then a missing
    ``stator_outer_notches`` MEANS on (an ON die never stores the key), and a
    merge over another machine must not inherit that machine's flag; a partial
    override (a sweep candidate's few knobs) inherits it like any other key."""
    g = g or {}
    return all(g.get(k) is not None for k in _WHOLE_LAMINATION_KEYS)


def merge_outer_notches(merged: Dict[str, Any],
                        override: Optional[Dict[str, Any]], force: bool = False) -> Dict[str, Any]:
    """After ``merged = {**base, **override}``: a whole-lamination override that
    is silent on the flag is a notched stator, whatever ``base`` said.  In place;
    returns ``merged``.  ``force``: the caller KNOWS it is a whole machine (the
    explicit load), so the six-field completeness guess is not asked."""
    if (override and STATOR_OUTER_NOTCHES not in override
            and (force or describes_whole_lamination(override))):
        merged.pop(STATOR_OUTER_NOTCHES, None)
    return merged


# ``WHOLE_LOAD_ABSENT_KEYS`` / ``WHOLE_PRESET_ABSENT_KEYS`` (the keys a whole machine LOAD / a whole stored PRESET silent on them drops) are defined below
# the registry, derived from its ``reset_on_whole_load`` / ``reset_on_whole_preset`` flags.


def merge_whole_load_absent(merged: Dict[str, Any], override: Optional[Dict[str, Any]], keys: Optional[tuple] = None,
                            force: bool = False) -> Dict[str, Any]:
    """After ``merged = {**base, **override}``: a whole-lamination override silent on one of ``keys`` (None = ``WHOLE_LOAD_ABSENT_KEYS``) drops the base's
    value.  In place; returns ``merged``.  ``force``: the caller KNOWS it is a whole machine (a sparse die that omits ``tooth2_width`` / ``cut_width`` is still a whole load;
    the six-field completeness guess is not asked).  No caller in ``src`` uses it since identity step 2 (``merge_machine`` decides); kept for scripts and tests."""
    keys = WHOLE_LOAD_ABSENT_KEYS if keys is None else keys
    if override is not None and (force or (override and describes_whole_lamination(override))):
        for k in keys:
            if k not in override:
                merged.pop(k, None)
    return merged


def canonical_outer_notches(g: Dict[str, Any]) -> Dict[str, Any]:
    """Put the flag in its canonical stored form IN PLACE and return ``g``:
    absent when the notches are on, ``False`` when they are off."""
    if STATOR_OUTER_NOTCHES in g:
        if stator_outer_notches(g):
            g.pop(STATOR_OUTER_NOTCHES, None)
        else:
            g[STATOR_OUTER_NOTCHES] = False
    return g


# ---------------------------------------------------------------------------
# The registry of OPTIONAL geometry keys (identity refactor, step 1: a library;
# no caller uses it yet).  An optional key is one a stored machine may not carry
# at all; what its absence means, how the builder reads it and how a merge of a
# whole machine treats it are stated ONCE here.  A new key is ONE entry.
# ---------------------------------------------------------------------------

#: The builder inputs a dict must ALL carry (non-None) to describe a whole
#: machine rather than a partial edit (a sweep candidate's few knobs, a six-field
#: stator delta).  Stronger than ``describes_whole_lamination`` (six stator
#: fields), which stays as it is for its existing callers.
WHOLE_MACHINE_KEYS = (
    "stator_diameter", "core_thickness", "slot_height", "tooth_width", "tooth2_width", "cut_width",
    "air_gap", "magnet_height", "rotor_house_height", "shaft_height",
    "num_seg", "num_slots_per_segment", "num_poles_per_segment",
    "motor_length", "num_wires_per_slot", "wire_width", "wire_height", "insulation_thickness",
)


def describes_whole_machine(g: Optional[Dict[str, Any]]) -> bool:
    """Does ``g`` carry every builder input of ``WHOLE_MACHINE_KEYS`` (a None value counts as missing)?  Extra keys are ignored."""
    g = g or {}
    return all(g.get(k) is not None for k in WHOLE_MACHINE_KEYS)


@dataclass(frozen=True)
class OptionalKey:
    """One optional geometry key.

    * ``scope``: ``'die'`` (lamination / sheet), ``'config'`` (configuration option) or ``'flag'`` (a boolean option stored only when off).
    * ``absent``: what an ABSENT key means, in the reader's terms (``read({}) == absent``).
    * ``read``: the pure reader, exactly what the builder reads (``read(geo) -> value``).
    * ``reset_on_whole_load``: a whole-machine patch silent on the key drops the base's value (``merge_machine``).
    * ``reset_on_whole_preset``: the same for a whole stored PRESET (``WHOLE_PRESET_ABSENT_KEYS``; ``merge_machine(reset='preset')``).
    * ``reset_on_whole_builder``: the same for the CAD builder's input (``CadQueryMotor._map_api_to_cadquery``; ``merge_machine(reset='builder')``).
    * ``canonicalise_off``: the canonical stored form of "off" is ABSENT (an explicit off is dropped, a numeric string becomes its
      number).  MUST stay False for every key that existed before the registry: stored dies carry explicit defaults
      (``magnet_flat: 0.0``) and the legacy fingerprint and sheet ids include them.  Only a NEW key may set it."""
    name: str
    scope: str
    absent: Any
    read: Callable[[Optional[Dict[str, Any]]], Any]
    reset_on_whole_load: bool = False
    reset_on_whole_preset: bool = False
    reset_on_whole_builder: bool = False
    canonicalise_off: bool = False

    def is_off(self, geo: Optional[Dict[str, Any]]) -> bool:
        """Does ``geo`` read as the key's ABSENT meaning?"""
        return self.read(geo) == self.absent


def _read_magnet_flat(g: Optional[Dict[str, Any]]) -> bool:
    # = cadquery_geometry._magnet_flat: absent / None / '' / 0 / unusable = False; any other number (inf included) or True = on
    raw = g.get("magnet_flat") if g else None
    if raw is None or raw == "" or isinstance(raw, bool):
        return bool(raw)
    try:
        f = float(raw)
    except (TypeError, ValueError):
        return False
    return f == f and f != 0.0


def _read_pocket_clearance(g: Optional[Dict[str, Any]]) -> float:
    # = cadquery_geometry._pocket_clearance: absent / None / '' / <= 0 / NaN / unusable = 0.0 (True reads 1.0, inf reads inf, as the builder does)
    try:
        v = float(g.get("magnet_pocket_clearance", 0.0) or 0.0) if g else 0.0
    except (TypeError, ValueError):
        return 0.0
    return v if (v == v and v > 0.0) else 0.0


def _read_positive_mm(key: str, g: Optional[Dict[str, Any]]) -> float:
    # absent / None / '' / bool / <= 0 / non-finite / unusable = 0.0
    raw = g.get(key) if g else None
    if raw is None or raw == "" or isinstance(raw, bool):
        return 0.0
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return v if (math.isfinite(v) and v > 0.0) else 0.0


def _read_magnet_width(g: Optional[Dict[str, Any]]) -> float:
    # = cadquery_geometry._magnet_rect: > 0 = the rectangular block magnet of this tangential width [mm] (owner 2026-12-14); 0 = off
    return _read_positive_mm("magnet_width", g)


def _read_magnet_chamfer(g: Optional[Dict[str, Any]]) -> float:
    # the 45° chamfer [mm] on the four long edges of the rectangular magnet; 0 = sharp.  Read only when magnet_width is on.
    return _read_positive_mm("magnet_chamfer", g)


def _read_pocket_corner_r(g: Optional[Dict[str, Any]]) -> Optional[float]:
    # the inside corner radius [mm] of the rectangular magnet's pocket; absent / None / '' / bool / NaN / negative = None (the
    # builder's default, cadquery_geometry.POCKET_CORNER_R_DEFAULT); an explicit 0 is a legal value (sharp).  Read only when
    # magnet_width is on.
    raw = g.get("pocket_corner_r") if g else None
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if (math.isfinite(v) and v >= 0.0) else None


def _read_pocket_follows_chamfer(g: Optional[Dict[str, Any]]) -> float:
    # = cadquery_geometry._rect_pocket_follows: 1.0 = the block magnet's pocket follows its chamfered outline (owner 2026-12-14:
    # "the rotor must repeat the magnet's shape"), 0.0 = off; read like magnet_flat (absent / None / '' / 0 / unusable = off, True
    # or any other number = on), stored as the number 1.0.  Read only when magnet_width is on.
    raw = g.get("pocket_follows_chamfer") if g else None
    if raw is None or raw == "" or isinstance(raw, bool):
        return 1.0 if raw else 0.0
    try:
        f = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return 1.0 if (f == f and f != 0.0) else 0.0


def _read_magnet_heel(g: Optional[Dict[str, Any]]) -> float:
    # = cadquery_geometry._magnet_heel: 1.0 = the block magnet has a magnet-A heel (the bottom tapers along the fill_down rays up
    # to magnet_width, owner 2026-12-15), 0.0 = off; read like pocket_follows_chamfer, stored as the number 1.0.  Read only when
    # magnet_width is on.
    raw = g.get("magnet_heel") if g else None
    if raw is None or raw == "" or isinstance(raw, bool):
        return 1.0 if raw else 0.0
    try:
        f = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return 1.0 if (f == f and f != 0.0) else 0.0


def _read_magnet_chamfer_bottom(g: Optional[Dict[str, Any]]) -> Optional[float]:
    # the 45° chamfer [mm] on the two bottom corners of the heel magnet; absent / None / '' / bool / NaN / negative = None (the
    # builder's default, cadquery_geometry.MAGNET_CHAMFER_BOTTOM_DEFAULT); an explicit 0 is legal (sharp).  Read only with the heel.
    raw = g.get("magnet_chamfer_bottom") if g else None
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if (math.isfinite(v) and v >= 0.0) else None


def _read_sleeve_thickness(g: Optional[Dict[str, Any]]) -> float:
    # = cadquery_geometry._sleeve_thickness: absent / None / '' / <= 0 / non-finite / unusable = 0.0
    try:
        t = float(g.get("sleeve_thickness", 0.0) or 0.0) if g else 0.0
    except (TypeError, ValueError):
        return 0.0
    return t if (math.isfinite(t) and t > 0.0) else 0.0


def _read_wire_bore_margin(g: Optional[Dict[str, Any]]) -> Optional[float]:
    # = winding.wire_bore_margin_mm: absent / None / '' / bool / NaN / negative / unusable = None; an explicit 0 is a legal value
    raw = dict(g or {}).get("wire_bore_margin")
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    if v != v or v < 0.0:
        return None
    return v


def _read_wire_omit(g: Optional[Dict[str, Any]]) -> int:
    # = winding._wire_omit_int (what wire_omit_positions / the builder read): absent / None / '' / bool = 0; RAISES ValueError on an invalid mask
    from motor_ai_sim.winding import WIRE_OMIT_COLS, WIRE_OMIT_MAX_ROWS
    raw = dict(g or {}).get("wire_omit")
    if raw is None or raw == "" or isinstance(raw, bool):
        return 0
    try:
        f = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"wire_omit must be a non-negative integer; got {raw!r}")
    if f != f or math.isinf(f):
        raise ValueError(f"wire_omit must be a non-negative integer; got {raw!r}")
    n = int(round(f))
    if n < 0 or abs(f - n) > 1e-9 or n >= (1 << (WIRE_OMIT_COLS * WIRE_OMIT_MAX_ROWS)):
        raise ValueError(f"wire_omit must be a non-negative integer below 2**{WIRE_OMIT_COLS * WIRE_OMIT_MAX_ROWS}; got {raw!r}")
    return n


def _read_k_end_by_turns(g: Optional[Dict[str, Any]]) -> bool:
    # = winding.k_end_by_turns: absent / None / '' / 0 / NaN / unusable = False; True or any other number = on
    raw = dict(g or {}).get("k_end_by_turns")
    if raw is None or raw == "" or isinstance(raw, bool):
        return bool(raw)
    try:
        return float(raw) != 0.0 and float(raw) == float(raw)
    except (TypeError, ValueError):
        return False


#: ``rotor_rib_root_fillet_r`` [mm] (2026-12-09), the opt-in rounding of the rotor's rib roots (the corners at the inner end of
#: the magnet pockets, where the rib between two pockets meets the hub).  A die (sheet) key.  ONE definition of "off": absent,
#: None, "", 0, "0", a word, a bool, a negative or non-finite number, anything up to ``RIB_ROOT_FILLET_OFF_MM`` and anything
#: unreadable read 0.0 (= the sharp corners of every stored machine).  A numeric string is its number.  Its registry entry has
#: ``canonicalise_off``: off is stored, hashed and compared as the key ABSENT, so every stored machine keeps its identities.
RIB_ROOT_FILLET = "rotor_rib_root_fillet_r"
RIB_ROOT_FILLET_OFF_MM = 1e-4


def _read_rib_root_fillet_r(g: Optional[Dict[str, Any]]) -> float:
    # = what cadquery_geometry._rib_root_fillet_r hands the two 2-D builders
    raw = g.get(RIB_ROOT_FILLET) if g else None
    if raw is None or isinstance(raw, bool):
        return 0.0
    try:
        f = float(raw.strip() if isinstance(raw, str) else raw)
    except (TypeError, ValueError):
        return 0.0
    return f if (math.isfinite(f) and f > RIB_ROOT_FILLET_OFF_MM) else 0.0


def rib_root_fillet_r(g: Optional[Dict[str, Any]]) -> float:
    """The radius [mm] of a geometry dict: 0.0 when off (see ``RIB_ROOT_FILLET``)."""
    return _read_rib_root_fillet_r(g)


def canonical_rib_root_fillet(g: Dict[str, Any]) -> Dict[str, Any]:
    """The key in its canonical form IN PLACE (absent when off, the float when on); returns ``g``."""
    if RIB_ROOT_FILLET in g:
        r = _read_rib_root_fillet_r(g)
        if r > 0.0:
            g[RIB_ROOT_FILLET] = r
        else:
            g.pop(RIB_ROOT_FILLET, None)
    return g


#: THE registry.  Order is not significant for a merge; ``registry_keys('die')`` is the order of ``routes.family.OPTIONAL_DIE_KEYS``
#: (difference lines are listed in it), so the four die keys stay in this order.
OPTIONAL_KEYS = (
    OptionalKey("magnet_flat", "die", False, _read_magnet_flat, reset_on_whole_preset=True, reset_on_whole_builder=True),
    OptionalKey("magnet_pocket_clearance", "die", 0.0, _read_pocket_clearance, reset_on_whole_preset=True, reset_on_whole_builder=True),
    OptionalKey("sleeve_thickness", "die", 0.0, _read_sleeve_thickness),
    OptionalKey("wire_bore_margin", "die", None, _read_wire_bore_margin,
                reset_on_whole_load=True, reset_on_whole_preset=True, reset_on_whole_builder=True),
    OptionalKey("wire_omit", "config", 0, _read_wire_omit, reset_on_whole_preset=True, reset_on_whole_builder=True),
    OptionalKey("k_end_by_turns", "config", False, _read_k_end_by_turns, reset_on_whole_preset=True, reset_on_whole_builder=True),
    # absent = ON, stored only as False (canonical_outer_notches); its whole-load rule is the six-field one of merge_outer_notches
    OptionalKey(STATOR_OUTER_NOTCHES, "flag", True, stator_outer_notches),
    # the rectangular block magnet with 45° chamfers (owner 2026-12-14, TASK_rect_magnet_chamfer.md): NEW keys, so their "off"
    # is stored as absent (no stored record carries them)
    OptionalKey("magnet_width", "die", 0.0, _read_magnet_width,
                reset_on_whole_load=True, reset_on_whole_preset=True, reset_on_whole_builder=True, canonicalise_off=True),
    OptionalKey("magnet_chamfer", "die", 0.0, _read_magnet_chamfer,
                reset_on_whole_load=True, reset_on_whole_preset=True, reset_on_whole_builder=True, canonicalise_off=True),
    OptionalKey("pocket_corner_r", "die", None, _read_pocket_corner_r,
                reset_on_whole_load=True, reset_on_whole_preset=True, reset_on_whole_builder=True, canonicalise_off=True),
    # the block pocket that follows the magnet's chamfers (owner 2026-12-14, TASK_rect_pocket_follows_chamfer.md): a NEW key, off = absent
    OptionalKey("pocket_follows_chamfer", "die", 0.0, _read_pocket_follows_chamfer,
                reset_on_whole_load=True, reset_on_whole_preset=True, reset_on_whole_builder=True, canonicalise_off=True),
    # the block magnet with a magnet-A heel (owner 2026-12-15, TASK_rect_heel_magnet.md): NEW keys, off = absent
    OptionalKey("magnet_heel", "die", 0.0, _read_magnet_heel,
                reset_on_whole_load=True, reset_on_whole_preset=True, reset_on_whole_builder=True, canonicalise_off=True),
    OptionalKey("magnet_chamfer_bottom", "die", None, _read_magnet_chamfer_bottom,
                reset_on_whole_load=True, reset_on_whole_preset=True, reset_on_whole_builder=True, canonicalise_off=True),    # the rib-root fillet (2026-12-09): a NEW key, off = absent; a whole machine silent on it has no fillet
    OptionalKey(RIB_ROOT_FILLET, "die", 0.0, _read_rib_root_fillet_r,
                reset_on_whole_load=True, reset_on_whole_preset=True, reset_on_whole_builder=True, canonicalise_off=True),
)

#: The registry flag each ``merge_machine(reset=...)`` mode reads (None = no registry key is reset; the notch rule still applies).
_RESET_FLAGS = {"load": "reset_on_whole_load", "preset": "reset_on_whole_preset", "builder": "reset_on_whole_builder", None: None}

# The two legacy names, now DERIVED from the registry flags (one source; same members and order as before).
#: A whole-machine LOAD silent on one of these drops the previous machine's value: ``wire_bore_margin`` (absent = the liner-thickness rule; `/payload` does
#: not fill it).
WHOLE_LOAD_ABSENT_KEYS = tuple(e.name for e in OPTIONAL_KEYS if e.reset_on_whole_load)
#: A stored PRESET (a seed preset, a preset saved before 2026-11-15, a classic-catalogue motor) is a whole machine silent on every optional key it predates: it
#: also drops the keys `/payload` would have filled with their defaults (absent = the builder's own default, so dropping is the same machine, bit for bit).
WHOLE_PRESET_ABSENT_KEYS = tuple(e.name for e in OPTIONAL_KEYS if e.reset_on_whole_preset)


def reset_keys(reset: Optional[str] = "load") -> tuple:
    """The registry keys a whole patch silent on them drops, for one ``merge_machine`` ``reset`` mode."""
    if reset not in _RESET_FLAGS:
        raise ValueError(f"unknown merge reset mode {reset!r}; one of {sorted(k for k in _RESET_FLAGS if k)} or None")
    flag = _RESET_FLAGS[reset]
    return tuple(e.name for e in OPTIONAL_KEYS if flag and getattr(e, flag))


def _entry(key: str) -> OptionalKey:
    for e in OPTIONAL_KEYS:
        if e.name == key:
            return e
    raise KeyError(f"{key!r} is not a registered optional geometry key")


def registry_keys(scope: Optional[str] = None) -> tuple:
    """The names of the registered optional keys (of one ``scope`` when given)."""
    return tuple(e.name for e in OPTIONAL_KEYS if scope is None or e.scope == scope)


def optional_value(key: str, geo: Optional[Dict[str, Any]]) -> Any:
    """What the builder reads for the registered optional ``key`` in ``geo`` (KeyError for an unregistered key)."""
    return _entry(key).read(geo)


def canonical_optional(geo: Dict[str, Any]) -> Dict[str, Any]:
    """The canonical stored form of the optional keys, IN PLACE; returns ``geo``.

    Only entries with ``canonicalise_off`` are touched: an explicit off (any spelling) is dropped, an on value is stored as
    what the reader returns (a numeric string becomes its number).  For every key that existed before the registry this is
    the identity (their explicit defaults are part of stored identities)."""
    for e in OPTIONAL_KEYS:
        if e.canonicalise_off and e.name in geo:
            if e.is_off(geo):
                geo.pop(e.name, None)
            else:
                geo[e.name] = e.read(geo)
    return geo


def identity_view(geo: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """A canonical COPY of ``geo`` for hashing and comparison (``canonical_optional`` on a copy)."""
    return canonical_optional(dict(geo or {}))


def merge_machine(base: Optional[Dict[str, Any]], patch: Optional[Dict[str, Any]], *,
                  whole: Optional[bool] = None, keep_none: bool = False, reset: Optional[str] = "load",
                  null_names_notch: Optional[bool] = None) -> Dict[str, Any]:
    """The machine that results when ``patch`` is applied over ``base`` (a NEW dict; the inputs are not mutated).

    * ``keep_none=False``: a None value in ``patch`` says nothing (the base value stands) and counts as absent below.
      ``keep_none=True``: ``g.update(patch)`` as ``simulation.geometry_2d.merge_geo_override`` does (a None value replaces).
    * ``whole``: True = the caller knows ``patch`` is a whole machine; False = never (a partial edit: the base's optional keys survive); None = the
      legacy rule, ``describes_whole_lamination(patch)`` (the six stator fields) or ``describes_whole_machine(patch)``.
      For a whole patch, every registry key of the ``reset`` mode that the patch is silent on is DROPPED (the base's
      value must not survive onto another machine).
    * ``reset``: which keys a whole patch resets - ``'load'`` (default: ``reset_on_whole_load``, a machine load), ``'preset'``
      (``reset_on_whole_preset``, a stored preset), ``'builder'`` (``reset_on_whole_builder``, the CAD builder's input) or None
      (no registry key; the per-request ``geo=`` merge ``merge_geo_override`` uses it unless its caller says ``whole=True``).
    * The notch flag keeps its existing rule (``merge_outer_notches``: six-field inference when ``whole`` is None, forced
      when True, never when False).  ``null_names_notch``: whether an explicit ``stator_outer_notches: None`` in the patch NAMES the flag (the base's
      flag then survives: the CAD mapper, ``merge_geo_override``, the preset writer hand the RAW patch to the rule) or says nothing (the flag is
      dropped by a whole lamination: ``update_current_geometry`` and the PUT writer hand it the None-filtered patch).  Default = ``keep_none``.
    * An entry with ``canonicalise_off``: an explicit off in the patch (None included) turns the key off.
    * ``canonical_optional`` at the end (the identity for every pre-registry key).

    Derived fields (counts, radii, angles) are NOT recomputed here: that stays with ``merge_geo_override``."""
    base = dict(base or {})
    raw = dict(patch or {})
    eff = raw if keep_none else {k: v for k, v in raw.items() if v is not None}
    merged = {**base, **eff}
    if not raw and whole is not True:
        return canonical_optional(merged)
    # (an EMPTY patch the caller calls whole still resets the reset keys, as ``merge_whole_load_absent(force=True)`` did; the notch needs a non-empty one)
    # ``whole=None`` (the caller does not say) keeps the rule every merge had before the registry: a patch that states the whole LAMINATION (the six
    # stator fields) or all of ``WHOLE_MACHINE_KEYS`` is a whole machine.  The stricter 18-key reading ("a six-field stator patch is a partial edit and
    # inherits the previous machine's optional keys", finding F12) is held until the callers that know they edit PARTIALLY say ``whole=False``
    # (review of #1144: a catalogue load of a stored machine with 15 of the 18 inputs goes through the plain PUT and must not inherit the previous motor's keys).
    is_whole = (describes_whole_machine(raw) or describes_whole_lamination(raw)) if whole is None else bool(whole)
    resets = reset_keys(reset)
    for e in OPTIONAL_KEYS:
        if e.name == STATOR_OUTER_NOTCHES:
            continue
        if e.name in resets and is_whole and e.name not in eff:
            merged.pop(e.name, None)
        if e.canonicalise_off and e.name in raw and e.is_off(raw):
            merged.pop(e.name, None)
    if whole is not False:
        merge_outer_notches(merged, raw if (keep_none if null_names_notch is None else null_names_notch) else eff, force=(whole is True))
    return canonical_optional(merged)


def pocket_width(geo: Optional[Dict[str, Any]]) -> Optional[float]:
    """The coil pocket the builders actually CUT into the lamination [mm]; None when an input is missing.

    ``column + 2 x insulation_thickness + wire_spacing_x`` with ``column = N x wire_width +
    (N - 1) x STRIP_GAP_FACTOR x wire_spacing_x`` and ``N = wire_split`` (``cadquery_geometry``:
    ``slot_w = wire_col_w + ins_w*2 + wire_d_x``; ``iron_template``: the same ``coil_w``).  Computed on read,
    never stored.  It is NOT ``derived_geometry()["slot_width"]`` (the stored `slot_width`), which is one
    ``wire_spacing_x`` wider: two wire stacks can agree in one number and differ in the other, and the iron
    follows this one.  The one implementation: ``routes.family._built_slot_width`` is an alias of it.  Pure."""
    try:
        from motor_ai_sim.winding import STRIP_GAP_FACTOR as _gf
        g = dict(geo or {})
        ww, wsx, ins = float(g["wire_width"]), float(g["wire_spacing_x"]), float(g["insulation_thickness"])
        if not all(math.isfinite(v) for v in (ww, wsx, ins)):
            return None                                     # inf / nan = missing (the web twin agrees)
        try:
            n = max(1, int(round(float(g.get("wire_split") or 1))))   # round() is half-to-even
        except (TypeError, ValueError, OverflowError):      # non-finite / unreadable split = one strip
            n = 1
        col = ww if n <= 1 else n * ww + (n - 1) * _gf * wsx
        return col + 2.0 * ins + wsx
    except Exception:                                       # noqa: BLE001 - cannot tell = no verdict
        return None


def derived_geometry(g: Dict[str, Any]) -> Dict[str, float]:
    """Every derived geometry field, computed from the PRIMARIES in ``g``.

    THE one implementation.  A derived field is a function of the primaries and
    must never be *read back* from wherever it happens to be stored, because the
    place it is stored is the SHARED global config: ``motor_config.yaml`` carries
    all nine of these, the app rewrites them whenever the user edits a geometry,
    and a per-request ``geo_override`` supplies primaries only.  Reading one back
    on an override path therefore pairs one motor's derived value with another
    motor's geometry — the config-leak family (rpm, winding connection, and this).

    It bit for real: ``fem_transient_sliding_band`` sized its mesh from
    ``geo["slot_width"]``, so the 30 mm regression machine was meshed at
    slot_width/2 = 1.25 mm while the user's config held the 40 mm design (2.5 mm)
    and at 1.15 mm after it moved to the 30 mm one (2.3 mm) — the same request,
    two different meshes, every pinned physics case red with nothing wrong in the
    code.

    Contract: compute a field only when every primary it needs is present and
    numeric, so a PARTIAL dict (a test fixture, a half-built override) yields a
    partial answer instead of raising.  Callers decide what to do with the
    result: ``_compute_derived`` assigns all of it, ``merge_geo_override`` and
    ``CadQueryMotor._map_api_to_cadquery`` refresh only the keys their dict
    already carries.

    Deliberately NOT computed here:

    * ``num_slots`` / ``num_poles`` — derived in three different tiers (config =
      segment form; override = explicit counts first; CadQuery = the override's
      counts, then the override's segment form, then the config's), and each
      caller owns its tier.  Every caller resolves them BEFORE calling this, so
      the angles and pitches below are computed on the resolved counts.
    * ``shaft_radius`` — the codebase holds two conflicting definitions
      (``MotorGeometryParams.shaft_radius`` = rotor_inner_radius; CadQuery's
      ``shaft_radius`` = rotor_inner_radius − shaft_height).  Unifying them
      moves CAD geometry and is not this fix.
    * ``stator_slot_radius`` / ``rotor_core_radius`` — read-only properties, never
      dict fields, so there is nothing to leak.
    """
    def _num(key: str) -> Optional[float]:
        v = g.get(key)
        if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return float(v)

    out: Dict[str, float] = {}

    sd = _num("stator_diameter")
    if sd is not None:
        r_so = sd / 2.0
        out["stator_outer_radius"] = r_so
        ct, sh = _num("core_thickness"), _num("slot_height")
        if ct is not None and sh is not None:
            r_si = r_so - ct - sh
            out["stator_inner_radius"] = r_si
            ag = _num("air_gap")
            if ag is not None:
                r_ro = r_si - ag
                out["rotor_outer_radius"] = r_ro
                mh, rh = _num("magnet_height"), _num("rotor_house_height")
                if mh is not None and rh is not None:
                    out["rotor_inner_radius"] = r_ro - mh - rh

    # Tangential slot width = the WIRE PITCH the slot has to accept.  With
    # wire_split = N a turn is N strips of wire_width laid side by side with
    # 2·wire_spacing_x between them, so the column the slot has to accept is
    # N·wire_width + (N−1)·2·wire_spacing_x — the same `wire_col_w`
    # cadquery_geometry cuts the pocket with.
    ww, wsx, ins = (_num("wire_width"), _num("wire_spacing_x"),
                    _num("insulation_thickness"))
    if ww is not None and wsx is not None and ins is not None:
        from motor_ai_sim.winding import STRIP_GAP_FACTOR as _GF
        _nsp = _num("wire_split")
        _nsp = max(1, int(round(_nsp))) if _nsp else 1
        _col = ww if _nsp <= 1 else _nsp * ww + (_nsp - 1) * _GF * wsx
        out["slot_width"] = _col + 2.0 * wsx + 2.0 * ins

    # Angles / pitches from the RESOLVED counts (see the contract above).
    n_slots = _num("num_slots")
    if n_slots and n_slots > 0:
        out["angle_slot"] = 360.0 / n_slots
        out["slot_pitch"] = 2 * np.pi / n_slots
    n_poles = _num("num_poles")
    if n_poles and n_poles > 0:
        out["angle_pole"] = 360.0 / n_poles
        out["pole_pitch"] = 2 * np.pi / n_poles

    return out


#: Relative tolerance under which a STORED derived value counts as equal to the
#: freshly derived one.  Stored values were written by the same formulas, so a
#: consistent file matches to the last bit; the tolerance only absorbs the
#: ``20`` vs ``20.0`` spelling and last-ulp float noise, and it is what keeps a
#: consistent document byte-identical after a refresh (see below).
_DERIVED_REL_TOL = 1e-9


def _as_num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _derived_equal(a: float, b: float) -> bool:
    return abs(a - b) <= _DERIVED_REL_TOL * max(1.0, abs(a), abs(b))


def fresh_derived_values(g: Dict[str, Any]) -> Dict[str, Any]:
    """Every derived field ``g``'s primaries define, INCLUDING the slot/pole
    counts in this class's tier (segment form: ``num_seg`` x ``*_per_segment``),
    and the angles/pitches computed on those counts.

    ``derived_geometry`` itself deliberately leaves the counts to its caller;
    a STORED geometry document (die.yaml, a configuration, motor_config.yaml)
    is exactly the caller whose explicit counts can be stale, so they are
    resolved here from the segment form, as ``MotorGeometryParams`` does."""
    calc = dict(g)
    counts: Dict[str, Any] = {}
    ns = _as_num(g.get("num_seg"))
    sps = _as_num(g.get("num_slots_per_segment"))
    pps = _as_num(g.get("num_poles_per_segment"))
    if ns and ns > 0 and sps and sps > 0:
        counts["num_slots"] = int(round(ns * sps))
    if ns and ns > 0 and pps and pps > 0:
        counts["num_poles"] = int(round(ns * pps))
    calc.update(counts)
    out: Dict[str, Any] = dict(counts)
    out.update(derived_geometry(calc))
    return out


def stale_derived_fields(g: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """``{key: {"stored": v, "fresh": v}}`` for every derived field ``g``
    CARRIES whose stored value is not what its own primaries give.  Empty for
    a consistent document.  Keys ``g`` does not carry are not reported."""
    out: Dict[str, Dict[str, Any]] = {}
    for k, fv in fresh_derived_values(g).items():
        if k not in g:
            continue
        sv = _as_num(g.get(k))
        if sv is None or not _derived_equal(sv, float(fv)):
            out[k] = {"stored": g.get(k), "fresh": fv}
    return out


def refresh_derived_geometry(g: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """A COPY of a stored geometry dict with every derived field it carries
    recomputed from its own primaries.

    THE rule for stored geometry (die.yaml, configuration yamls, the
    motor_config.yaml ``geometry:`` block): a derived field is a function of
    the primaries and the stored copy is never trusted — it went stale on most
    dies (2026-09-30: CIANO14 40 new stored bore radius 12.1 for inputs that
    give 12.0, large reference die carried a 30 mm machine's 9.2/9/3.7 on a Ø160 die), and
    the duty-load guard then reported a "different geometry" for a duty whose
    inputs were identical.

    Two properties the callers rely on:

    * a key the dict does NOT carry is NOT added — a refresh never grows a
      document, so a die that never stored ``slot_pitch`` keeps not storing it;
    * a stored value that already equals the fresh one (within
      ``_DERIVED_REL_TOL``) is kept VERBATIM — ``20`` stays ``20``, not
      ``20.0`` — so refreshing a consistent document is byte-identical and
      every hash taken over it (``family._build_sig``,
      ``routes.simulation._geometry_fingerprint``) is unchanged.  Only a
      genuinely stale value moves.
    """
    out = dict(g or {})
    for k, v in stale_derived_fields(out).items():
        out[k] = v["fresh"]
    return out


def has_segment_form(g: Optional[Dict[str, Any]], count_key: str) -> bool:
    """Does ``g`` carry a VALID segment form for ``count_key`` (num_slots /
    num_poles): ``num_seg`` and the matching ``*_per_segment``, both positive
    numbers?"""
    g = g or {}
    ns = _as_num(g.get("num_seg"))
    per = _as_num(g.get(_COUNT_SEGMENT_KEY[count_key]))
    return bool(ns and ns > 0 and per and per > 0)


def count_is_derived(count_key: str, *docs: Optional[Dict[str, Any]]) -> bool:
    """A slot/pole TOTAL is derived — and so skipped by a comparison — only
    when EVERY document compared carries a valid segment form for it.  A
    count-form-only document (legacy, partial, or a stamp that never carried
    the segment keys) states its topology through the total, and a change of
    it must be seen (review of PR #75, 2026-09-30)."""
    return bool(docs) and all(has_segment_form(d, count_key) for d in docs)


def is_compared_geometry_input(key: str, *docs: Optional[Dict[str, Any]]) -> bool:
    """True for a key that says which MACHINE this is: not derived (a function
    of the primaries, compared through them) and not unused (``slot_hs``).
    The one rule every "same machine?" comparison of two stored geometries
    uses, so a stale derived copy or an unread knob can never read as a
    different motor.

    ``docs`` are the documents being compared.  They matter only for the slot/
    pole totals, which are derived only when every one of them carries a valid
    segment form (``count_is_derived``); called without documents a total is
    treated as an INPUT — the safe default."""
    if key in UNUSED_GEOMETRY_KEYS:
        return False
    if key in DERIVED_COUNT_FIELDS:
        return not count_is_derived(key, *docs)
    return key not in ALL_DERIVED_GEOMETRY_NAMES


#: Environment switch for the WRITE side of the fix (see
#: ``fresh_derived_on_write``).  On unless set to 0/false/no/off.
FRESH_DERIVED_ENV = "MOTOR_AI_SIM_FRESH_DERIVED"


def fresh_derived_on_write() -> bool:
    """Whether stored geometry is refreshed where it is WRITTEN or SERVED for a
    write: the geometry PUT's ``motor_config.yaml`` block, the family
    ``/payload`` and every die/configuration save.

    ON by default (owner 2026-09-30: every motor is recomputed and gets a
    new passport anyway — fix the bug, do not merely flag it).
    ``MOTOR_AI_SIM_FRESH_DERIVED=0`` turns it off.

    What turning it on moves: ``routes.simulation._geometry_fingerprint``
    hashes the raw ``motor_config.yaml`` geometry block, and a ▶ load copies
    the die's stored derived values into it, so the Stage A passports
    (end_effect_passports.json) and bench Ld/Lq records of machines whose dies
    still store stale copies are KEYED on the stale numbers (measured
    2026-09-30).  ``scripts/migrate_derived_geometry.py --apply --rekey
    --restamp-results`` rewrites the stored copies and adds those records under
    the new prints — run it right after deploying this switch.  Every
    read-side consumer (comparisons, reports, windage, exports) uses fresh
    values regardless of the switch."""
    import os
    v = os.environ.get(FRESH_DERIVED_ENV, "").strip().lower()
    return v not in ("0", "false", "no", "off")


class MotorGeometryParams:
    """Parameters defining the motor geometry.
    
    This class dynamically loads ALL parameters from motor_config.yaml.
    No hardcoded field names - everything comes from the YAML file.
    
    When you add a new parameter to motor_config.yaml geometry section,
    it automatically becomes available as params.parameter_name.
    
    All linear dimensions are in millimeters [mm].
    All angles are in degrees [deg].

    Example:
        >>> params = MotorGeometryParams.from_yaml("config/motor_config.yaml")
        >>> print(params.stator_diameter)  # Directly from YAML
        200.0
        >>> print(params.new_param)  # Any new param added to YAML
        1.0
    """

    def __init__(self, geometry_config: Dict, derived_config: Optional[Dict] = None):
        """Initialize with geometry parameters from config.
        
        Args:
            geometry_config: Dictionary of geometry parameters from YAML
            derived_config: Dictionary of derived parameter formulas from YAML
        """
        # The notch flag in its canonical form: an ON flag is never carried
        # (absent = on), so the live object's dict — and every hash over it —
        # is what it was before the flag existed.
        geometry_config = canonical_outer_notches(dict(geometry_config))
        geometry_config = canonical_rib_root_fillet(geometry_config)
        # Store all geometry parameters as attributes (dynamic!)
        for key, value in geometry_config.items():
            # Only convert numeric values to float; keep strings as-is
            if isinstance(value, bool):
                setattr(self, key, value)
            elif isinstance(value, (int, float)):
                setattr(self, key, float(value) if value is not None else 0.0)
            elif isinstance(value, str):
                # Keep string values as-is (e.g., winding_type: "PMSM")
                setattr(self, key, value)
            else:
                setattr(self, key, value)
        
        # Store derived parameter formulas
        self._derived_formulas = derived_config or {}
        
        # Compute derived parameters
        self._compute_derived()

    @classmethod
    def from_yaml(cls, config_path: Optional[Union[str, Path]] = None) -> "MotorGeometryParams":
        """Load parameters from YAML configuration file.
        
        Dynamically reads ALL parameters from motor_config.yaml.
        No need to update this code when adding new parameters to YAML.

        Args:
            config_path: Path to the YAML configuration file. Uses default if None.

        Returns:
            MotorGeometryParams instance with values from config
        """
        if config_path is None:
            # Per CALL through the workspace resolver (migration Stage 1), not
            # the import-time constant: with no workspace set this IS
            # ``DEFAULT_CONFIG_PATH``, so the single-user path is unchanged.
            from motor_ai_sim.config import config_path as _resolve_cfg_path
            config_path = _resolve_cfg_path()
        else:
            config_path = Path(config_path)
        
        if not config_path.exists():
            raise FileNotFoundError(f"Config file not found: {config_path}")

        # Parsing the YAML (OmegaConf load + resolve) costs ~0.13 s and was
        # being paid on EVERY call — twice per FEM frame.  Cache the parsed
        # geometry/derived dicts keyed by (path, mtime): a geometry edit
        # rewrites the YAML (PUT /api/geometry), bumping mtime, which
        # invalidates the cache automatically.  Deep-copy on the way out so
        # callers can't mutate the cached dicts.
        import copy as _copy
        key = str(config_path.resolve())
        try:
            mtime = config_path.stat().st_mtime_ns
        except OSError:
            mtime = None
        cached = _FROM_YAML_CACHE.get(key)
        if cached is not None and mtime is not None and cached[0] == mtime:
            geometry_config, derived_config = cached[1], cached[2]
            return cls(_copy.deepcopy(geometry_config),
                       _copy.deepcopy(derived_config))

        if HAS_OMEGACONF:
            # Use OmegaConf for YAML loading (supports expressions)
            config = OmegaConf.load(config_path)
            # Resolve any interpolations
            OmegaConf.resolve(config)
            # Convert to dict for dynamic access.  OmegaConf.to_container
            # REJECTS a plain dict, so the `.get(..., {})` fallback (a real
            # Python {}) cannot be handed to it — a config file with no
            # `derived_params` block used to crash here (regression caught by
            # test_load_from_yaml).  Pull the sub-config with OmegaConf's own
            # accessor and default to an empty DictConfig.
            _geo_cfg = config.get('geometry')
            _der_cfg = config.get('derived_params')
            geometry_config = (OmegaConf.to_container(_geo_cfg, resolve=True)
                               if _geo_cfg is not None else {})
            derived_config = (OmegaConf.to_container(_der_cfg, resolve=True)
                              if _der_cfg is not None else {})
        else:
            # Fallback to standard yaml
            import yaml
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f)
            geometry_config = config.get('geometry', {})
            derived_config = config.get('derived_params', {})

        if mtime is not None:
            _FROM_YAML_CACHE[key] = (mtime, geometry_config, derived_config)

        return cls(_copy.deepcopy(geometry_config),
                   _copy.deepcopy(derived_config))
    
    def _compute_derived(self) -> None:
        """Compute derived parameters from formulas in config."""
        # Slot and pole counts FIRST — this class's tier is the SEGMENT form
        # (num_seg x *_per_segment), which the CAD meshes; explicit counts in the
        # config can be stale leftovers of a half-applied preset.  The angles and
        # pitches below are then computed on these resolved counts.
        self.num_slots = int(self.num_seg * self.num_slots_per_segment)
        self.num_poles = int(self.num_seg * self.num_poles_per_segment)

        # Everything else comes from the ONE derivation (module-level
        # `derived_geometry`), shared with simulation.geometry_2d.
        # merge_geo_override and CadQueryMotor._map_api_to_cadquery so a
        # per-request geometry can never be paired with the config's derived
        # values.  Radii, angles, pitches and slot_width, unchanged formulas.
        for key, value in derived_geometry(self.__dict__).items():
            setattr(self, key, value)

        # Validate
        self._validate()
    
    def to_dict(self) -> Dict:
        """Convert all parameters to dictionary."""
        result = {}
        for key, value in self.__dict__.items():
            if not key.startswith('_'):
                result[key] = value
        return result
    
    def get_param_names(self) -> List[str]:
        """Get list of all parameter names (from YAML + derived)."""
        return [k for k in self.__dict__.keys() if not k.startswith('_')]

    def _validate(self) -> None:
        """Validate geometric parameters."""
        if self.stator_outer_radius <= self.stator_inner_radius:
            raise ValueError(
                f"stator_outer_radius ({self.stator_outer_radius}) must be > "
                f"stator_inner_radius ({self.stator_inner_radius})"
            )

        if self.rotor_outer_radius <= self.rotor_inner_radius:
            raise ValueError(
                f"rotor_outer_radius ({self.rotor_outer_radius}) must be > "
                f"rotor_inner_radius ({self.rotor_inner_radius})"
            )

        if self.num_slots < 3:
            raise ValueError(f"num_slots ({self.num_slots}) must be >= 3")

        if self.num_poles < 2:
            raise ValueError(f"num_poles ({self.num_poles}) must be >= 2")

        if self.air_gap <= 0:
            raise ValueError(f"air_gap ({self.air_gap}) must be > 0")

        if self.magnet_height > self.rotor_outer_radius - self.rotor_inner_radius:
            raise ValueError(
                f"magnet_height ({self.magnet_height}) too large for rotor dimensions"
            )

    @property
    def stator_slot_radius(self) -> float:
        """Radius at bottom of stator slots [mm]."""
        return self.stator_inner_radius + self.slot_height

    @property
    def rotor_core_radius(self) -> float:
        """Outer radius of rotor core (under magnets) [mm]."""
        return self.rotor_outer_radius - self.magnet_height

    @property
    def shaft_radius(self) -> float:
        """Shaft radius [mm]."""
        return self.rotor_inner_radius

    @staticmethod
    def deg_to_rad(degrees: float) -> float:
        """Convert degrees to radians."""
        return degrees * np.pi / 180.0

    @staticmethod
    def rad_to_deg(radians: float) -> float:
        """Convert radians to degrees."""
        return radians * 180.0 / np.pi


# Backward compatibility: Keep GeometryRegion as deprecated alias
@dataclass
class GeometryRegion:
    """DEPRECATED: legacy geometry-region descriptor.

    This class is kept for backward compatibility only.
    It will be removed in a future version.
    """
    name: str
    region_type: str  # 'annulus', 'sector', 'disk'
    r_inner: float = 0.0
    r_outer: float = 0.0
    theta_start: float = 0.0
    theta_end: float = 2 * np.pi
    magnetization_dir: np.ndarray = None
    pole_index: int = None

    def __post_init__(self):
        import warnings
        warnings.warn(
            "GeometryRegion is deprecated and will be removed in a future version.",
            DeprecationWarning,
            stacklevel=2
        )
