"""One read-only identity for thermal maps and their stored consumers.

Names on added heat are report labels. Their destination and watts are the
physical identity. Missing provenance is deliberately not inferred from old
request parameters: old maps cannot prove which materials or machine settings
they used.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from collections.abc import Mapping
from typing import Any, Dict, Optional, Tuple


# Union of the cooling/request keys used by continuous-rating conditions and
# the duty-cycle map matcher. Keep additions here so both consumers share one
# maintained whitelist. Paths that alter the solved network are included too.
COOLING_KEYS = (
    "cooling_mode", "ambient_temp", "h_conv", "air_speed_mps",
    "air_speed_source", "propeller_id", "propeller_position", "fluid",
    "fluid_temp_in_c", "fluid_temp_out_c", "flow_lpm", "bore_mode",
    "bore_air_speed_mps", "bore_fluid", "bore_fluid_temp_in_c",
    "bore_flow_lpm", "shaft_ext_length_mm", "shaft_ext_diameter_mm",
    "shaft_ext_sides", "frame", "open_air_speed_mps", "emissivity",
    "mount_g_w_per_k", "mount_temp_c", "heat_path", "end_faces",
    "end_face_sides", "stator_od_cooling", "od_sleeve_wall_mm",
    "od_sleeve_k", "added_heat", "arm_g_w_per_k", "arm_temp_c",
    "bearing_node", "rotor_channels", "inside_air", "air_zones", "slot_k",
)

SCHEMA = 1
_POINT_KEYS = ("rpm", "I_phase_rms", "gamma_deg", "coil_temp_c",
               "magnet_temp_c")
_DEFAULTS = {
    "cooling_mode": "manual", "ambient_temp": 25.0, "h_conv": 50.0,
    "air_speed_mps": 0.0, "air_speed_source": "manual",
    "propeller_id": "", "propeller_position": "", "fluid": "water",
    "fluid_temp_in_c": 25.0, "fluid_temp_out_c": 0.0, "flow_lpm": 0.0,
    "bore_mode": "none", "bore_air_speed_mps": 0.0,
    "bore_fluid": "water", "bore_fluid_temp_in_c": 25.0,
    "bore_flow_lpm": 0.0, "shaft_ext_length_mm": 0.0,
    "shaft_ext_diameter_mm": 0.0, "shaft_ext_sides": 2,
    "frame": "housed", "open_air_speed_mps": 0.0, "emissivity": 0.9,
    "mount_g_w_per_k": 0.0, "mount_temp_c": None, "heat_path": "none",
    "end_faces": "still", "end_face_sides": 2,
    "stator_od_cooling": "direct", "od_sleeve_wall_mm": 1.5,
    "od_sleeve_k": 160.0, "added_heat": None, "arm_g_w_per_k": 0.0,
    "arm_temp_c": None, "bearing_node": "auto", "rotor_channels": "auto",
    "inside_air": "auto",
    "air_zones": None, "slot_k": 0.0,
}


def _finite_number(v: Any, label: str) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        raise ValueError("%s must be finite" % label)
    return x


def _canonical(value: Any) -> Any:
    """JSON-like stable value, preserving exact card/settings content."""
    if isinstance(value, Mapping):
        return {str(k): _canonical(v) for k, v in sorted(value.items(), key=lambda p: str(p[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("thermal identity contains a non-finite value")
        return value
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _digest(value: Any) -> str:
    """A short fingerprint of a card or block.  The snapshot rides in every
    thermal answer and duty record, so it must neither carry the cards' values
    to a reader who may not open them nor grow by their curves."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    return hashlib.sha256(json.dumps(
        _canonical(value), sort_keys=True, separators=(",", ":"),
        ensure_ascii=True).encode("ascii")).hexdigest()[:16]


def _heat_identity(value: Any) -> Tuple[Tuple[str, float], ...]:
    from motor_ai_sim.thermal_added_heat import active_heat_key
    # A captured snapshot stores a name-free tuple. Reconstitute only the
    # validator's accepted row shape so round-trip schema checks still use the
    # shared destination/watt validation and canonical ordering.
    if isinstance(value, (tuple, list)) and all(
            isinstance(row, (tuple, list)) and len(row) == 2 for row in value):
        value = [{"name": "identity", "into": row[0], "W": row[1]}
                 for row in value]
    key = active_heat_key(value)
    return tuple(key[1]) if key else ()


def _closed(cooling: Mapping[str, Any]) -> bool:
    """Whether the air at the ends of the machine is its own.  One whose ends stand in the
    room has none, so its older maps stay valid; the map of a closed one that does not
    name that path was solved before it existed."""
    return not (cooling.get("frame") == "open" or (
        cooling.get("cooling_mode") == "robotics"
        and str(cooling.get("end_faces") or "").strip().lower() == "still"))


def _cooling(value: Any) -> Dict[str, Any]:
    src = dict(value) if isinstance(value, Mapping) else {}
    out = {k: src.get(k, _DEFAULTS[k]) for k in COOLING_KEYS}
    for k in ("cooling_mode", "bore_mode", "air_speed_source", "frame",
              "heat_path", "stator_od_cooling", "bearing_node", "rotor_channels",
              "inside_air"):
        out[k] = str(out[k] or _DEFAULTS[k]).strip().lower()

    mode, bore = out["cooling_mode"], out["bore_mode"]
    inactive = set()
    outer = {
        "manual": ("h_conv",),
        "air": ("air_speed_mps", "air_speed_source", "propeller_id", "propeller_position"),
        "liquid": ("fluid", "fluid_temp_in_c", "fluid_temp_out_c", "flow_lpm"),
        # End faces and the heat path are solver inputs in their own right;
        # callers can use them outside the UI's robotics cooling mode.
        "robotics": (),
        "none": (),
    }
    bore_keys = {"air": ("bore_air_speed_mps",),
                 "liquid": ("bore_fluid", "bore_fluid_temp_in_c", "bore_flow_lpm"),
                 "none": (), "still": ()}
    for m, keys in outer.items():
        if m != mode:
            inactive.update(keys)
    for m, keys in bore_keys.items():
        if m != bore:
            inactive.update(keys)
    if mode == "air":
        if out["air_speed_source"] == "propeller":
            inactive.add("air_speed_mps")
        else:
            inactive.update(("air_speed_source", "propeller_id", "propeller_position"))
    if out["frame"] != "open":
        inactive.add("open_air_speed_mps")
    if not _closed(out):
        inactive.add("inside_air")
    if not (_finite_number(out["mount_g_w_per_k"], "mount conductance") or 0.0):
        inactive.update(("mount_g_w_per_k", "mount_temp_c"))
    elif out["mount_temp_c"] is None:
        out["mount_temp_c"] = out["ambient_temp"]
    if not (_finite_number(out["shaft_ext_length_mm"], "shaft extension length") or 0.0):
        inactive.update(("shaft_ext_length_mm", "shaft_ext_diameter_mm", "shaft_ext_sides"))
    if out["stator_od_cooling"] != "sleeve_contact":
        inactive.update(("stator_od_cooling", "od_sleeve_wall_mm", "od_sleeve_k"))
    out["added_heat"] = _heat_identity(out["added_heat"])
    arm_g = _finite_number(out["arm_g_w_per_k"], "arm_g_w_per_k") or 0.0
    out["arm_g_w_per_k"] = arm_g
    if arm_g <= 0.0:
        inactive.update(("arm_g_w_per_k", "arm_temp_c"))
    elif out["arm_temp_c"] is None:
        out["arm_temp_c"] = out["ambient_temp"]
    if not out["added_heat"]:
        inactive.add("added_heat")
    numeric = {
        "ambient_temp", "h_conv", "air_speed_mps", "fluid_temp_in_c",
        "fluid_temp_out_c", "flow_lpm", "bore_air_speed_mps",
        "bore_fluid_temp_in_c", "bore_flow_lpm", "shaft_ext_length_mm",
        "shaft_ext_diameter_mm", "open_air_speed_mps", "emissivity",
        "mount_g_w_per_k", "mount_temp_c", "arm_g_w_per_k", "arm_temp_c",
        "od_sleeve_wall_mm", "od_sleeve_k", "slot_k",
        "shaft_ext_sides", "end_face_sides",
    }
    for k in numeric:
        if k not in inactive and out[k] is not None:
            n = _finite_number(out[k], "cooling.%s" % k)
            if n is not None:
                out[k] = n
    if out.get("slot_k") is None:
        out["slot_k"] = 0.0
    zones = out.get("air_zones")
    if isinstance(zones, str):
        if not zones.strip() or zones.strip().lower() == "null":
            zones = None
        else:
            try:
                zones = json.loads(zones)
            except (TypeError, ValueError):
                raise ValueError("air_zones must contain valid JSON")
    if isinstance(zones, Mapping):
        zone_values = zones.get("zones")
        if not isinstance(zone_values, Mapping):
            raise ValueError("air_zones.zones must be an object")
        canonical_zones: Dict[str, float] = {}
        for zone_name, raw_speed in zone_values.items():
            speed = _finite_number(raw_speed, "air_zones.zones.%s" % zone_name)
            if speed is None or speed <= 0.0:
                raise ValueError("air_zones zone speeds must be finite and above zero")
            canonical_zones[str(zone_name)] = speed
        # no zone named = the scalar speeds, the same cooling as none at all
        zones = ({"model_id": zones.get("model_id"),
                  "zones": {k: canonical_zones[k] for k in sorted(canonical_zones)}}
                 if canonical_zones else None)
        # A zone override replaces the scalar boundary used for that surface.
        if "housing_outer" in canonical_zones:
            out["air_speed_mps"] = canonical_zones["housing_outer"]
            inactive.discard("air_speed_mps")
        if "stator_ends" in canonical_zones:
            out["open_air_speed_mps"] = canonical_zones["stator_ends"]
            inactive.discard("open_air_speed_mps")
    out["air_zones"] = zones
    return {k: _canonical(v) for k, v in out.items() if k not in inactive}


def capture(*, geometry_fingerprint: Optional[str], point: Mapping[str, Any],
            cooling: Mapping[str, Any], bearings: Any, materials: Any,
            state: str = "steady") -> Dict[str, Any]:
    """Build a new-map provenance snapshot from effective solve inputs."""
    p = dict(point or {})
    p_out = {}
    for k in _POINT_KEYS:
        v = _finite_number(p.get(k), "point.%s" % k)
        if v is not None:
            p_out[k] = v
    return {
        "schema": SCHEMA,
        "machine": str(geometry_fingerprint) if geometry_fingerprint else None,
        "point": p_out,
        "state": str(state or "steady").strip().lower(),
        "cooling": _cooling(cooling),
        "bearings": _canonical(bearings),
        "materials": _canonical(materials),
    }


def effective_material_identity(*, slot_k: Any = 0.0) -> Dict[str, Any]:
    """Current effective material cards and assignments, or explicit unknown.

    Card values matter: changing a named card must invalidate map reuse even
    while its assignment string stays the same. This mirrors solver lookup,
    including request-local cards.
    """
    try:
        from motor_ai_sim import materials as ml
        from motor_ai_sim.config import get_config, get_material_assignments
        from motor_ai_sim.material_context import get_request_materials
        cfg = get_config() or {}
        ov = get_request_materials() or {}
        assignments = {**(get_material_assignments() or {}),
                       **(ov.get("assignment") or {})}
        props = ov.get("materials") or {}
        cards: Dict[str, Any] = {}
        for part in sorted(assignments):
            name = str(assignments[part] or "")
            if not name:
                continue
            own = props.get(name)
            card = ml.material_from_dict(own.get("category"), name, own) if own else None
            if card is None:
                for category in ml.PART_CATEGORIES.get(part, ml._ALL_CATEGORIES):
                    try:
                        card = ml.get_material(category, name)
                        break
                    except KeyError:
                        continue
            if card is None:
                return {"unknown": True, "reason": "material card %s was unreadable" % name}
            cards[str(part)] = _digest(card)
        insulators = _digest({str(k): v for k, v in (cfg.get("materials") or {}).items()})
        n_slot = (0.0 if slot_k is None or slot_k == ""
                  else _finite_number(slot_k, "slot_k"))
        return {"assignment": _digest(assignments), "cards": cards,
                "insulation": insulators, "slot_k": n_slot}
    except Exception as exc:  # noqa: BLE001
        return {"unknown": True, "reason": "effective materials could not be read: %s" % exc}


def effective_bearing_identity(assignment: Any) -> Dict[str, Any]:
    """The active assignment plus effective selected bearing/lubricant cards."""
    try:
        from motor_ai_sim import bearings as brg
        raw = dict(assignment or {})
        resolved = brg.resolve_assignment(raw)
        cards: Dict[str, Any] = {}
        lubricants: Dict[str, Any] = {}
        for end in ("A", "B"):
            spec = resolved.get(end) or {}
            name = str(spec.get("card") or "")
            if not name:
                continue
            card = brg.get_bearing(name)
            cards[name] = _digest(card)
            lubricant = str(spec.get("grease") or spec.get("lubricant")
                            or card.default_lubricant or "")
            if lubricant:
                lube = brg.get_lubricant(lubricant)
                lubricants[lubricant] = _digest(lube)
        return {"raw": _digest(raw), "assignment": _digest(resolved),
                "cards": cards, "lubricants": lubricants}
    except Exception as exc:  # noqa: BLE001
        return {"unknown": True, "reason": "effective bearing card values could not be read: %s" % exc}


#: Why a map of a closed motor from before the heat path through its inside air does not count.
OLDER_AIR = ("thermal map is older than the heat path through the air inside a closed "
             "motor; solve the thermal map again")


def with_inside_air(saved: Any, requested: Any) -> Any:
    """``saved``, a map from before the heat path through the inside air of a closed motor, as if it named the path the way
    ``requested`` does; any other map as it is.  Everything else that a map must match is still compared."""
    was, now = (x.get("cooling") if isinstance(x, Mapping) else None for x in (saved, requested))
    if (isinstance(was, Mapping) and isinstance(now, Mapping) and _closed(was)
            and "inside_air" in now and "inside_air" not in was):
        return {**saved, "cooling": {**was, "inside_air": now["inside_air"]}}
    return saved


def compare(saved: Any, requested: Any, *, point_matches: bool,
            state_matches: bool) -> Tuple[bool, str]:
    """Compare ownership after the caller applies release38 point/state rules.

    Keeping point and transient-state interpretation at the existing callers
    avoids tightening their established tolerances as ownership grows.
    """
    if not isinstance(saved, Mapping) or not isinstance(requested, Mapping):
        return False, "thermal map ownership provenance does not say which machine, point, state, cooling, bearings, or materials it used"
    if saved.get("schema") != SCHEMA:
        return False, "thermal map ownership provenance does not say which machine, point, state, cooling, bearings, or materials it used"
    _named = with_inside_air(saved, requested)
    if _named is not saved:
        _p = saved.get("point")
        if not (isinstance(_p, Mapping) and _p.get("rpm") == 0.0):
            return False, OLDER_AIR
        saved = _named                                  # at standstill the path is off: the map is what a new one would be
    required = ("machine", "point", "state", "cooling", "bearings", "materials")
    for snap in (saved, requested):
        if (any(k not in snap for k in required)
                or not isinstance(snap.get("point"), Mapping)
                or not isinstance(snap.get("cooling"), Mapping)
                or snap.get("state") is None
                or not isinstance(snap.get("bearings"), Mapping)
                or not isinstance(snap.get("materials"), Mapping)):
            return False, "thermal map ownership provenance does not say which machine, point, state, cooling, bearings, or materials it used"
        try:
            if _cooling(snap["cooling"]) != dict(snap["cooling"]):
                return False, "thermal map ownership provenance does not say which cooling fields it used"
        except (TypeError, ValueError):
            return False, "thermal map ownership provenance does not say which cooling fields it used"
        b, m = snap["bearings"], snap["materials"]
        if (not b.get("unknown") and not all(
                k in b for k in ("raw", "assignment", "cards", "lubricants"))):
            return False, "thermal map ownership provenance does not say which bearings, lubrication, or preload it used"
        if (not m.get("unknown") and not all(
                k in m for k in ("assignment", "cards", "insulation", "slot_k"))):
            return False, "thermal map ownership provenance does not say which effective materials it used"
    if not point_matches:
        return False, "thermal map does not match the current operating point"
    if not state_matches:
        return False, "thermal map does not match the current state"
    if saved.get("machine") is None or requested.get("machine") is None:
        return False, "thermal map ownership does not say which machine it belongs to"
    for key, label in (("machine", "machine"), ("cooling", "cooling"),
                       ("bearings", "bearings, lubrication, or preload"),
                       ("materials", "effective materials")):
        if saved.get(key) is None or requested.get(key) is None:
            return False, "thermal map ownership does not say which %s it used" % label
        if key == "materials" and (
                (isinstance(saved.get(key), Mapping) and saved[key].get("unknown"))
                or (isinstance(requested.get(key), Mapping) and requested[key].get("unknown"))):
            return False, "current effective material card values do not say what this request uses"
        if key == "bearings" and (
                (isinstance(saved.get(key), Mapping) and saved[key].get("unknown"))
                or (isinstance(requested.get(key), Mapping) and requested[key].get("unknown"))):
            return False, "current effective bearing card values do not say what this request uses"
        if key == "cooling" and isinstance(saved.get(key), Mapping) and isinstance(requested.get(key), Mapping):
            a, b = saved[key], requested[key]
            for field in sorted(set(a) | set(b)):
                if field not in a or field not in b or a[field] != b[field]:
                    label = ("added heat" if field == "added_heat" else
                             "arm boundary" if field in ("arm_g_w_per_k", "arm_temp_c") else
                             "ambient temperature" if field == "ambient_temp" else
                             "cooling field %s" % field)
                    return False, "thermal map does not match the current %s" % label
            continue
        if key not in saved or key not in requested or saved[key] != requested[key]:
            return False, "thermal map does not match the current %s" % label
    return True, ""
