"""The 2-D result a catalogue motor carries for a duty point (``summary`` of the duty), as the 2-D side of the comparison.

It is taken only when it belongs to the motor and the point of the 3-D run: stored for the present build of the configuration, the same lengths, the same
materials in the magnetic parts, the same winding.  Nothing is computed or written here."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional

from .inputs import MAGNETIC_PARTS, NOT_FIELD


def _equal(a: Any, b: Any) -> bool:
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-6)
    except (TypeError, ValueError):
        return a == b


def unequal_sets(result: Mapping[str, Any]) -> bool:
    """A 2-D result in which one of the two sets of a six-phase winding is switched off or carries less than the other: a 3-D run feeds both alike, so the two
    are not of one point although current, angle and speed are the same.  Such a result has a block about it and a factor on the heat of its copper."""
    six = result.get("six_phase")
    return bool(isinstance(six, Mapping) and six.get("degraded")) or result.get("copper_heat_uniform_factor") is not None


def a_sine(drive: Any) -> bool:
    """A 2-D result says what drove it.  A recorded curve, an inverter or a rectifier of the same rms value has another fundamental, another torque and other
    losses than the sine of a 3-D run, so the two are not of one point.  A result without the word is from before there was a choice: a sine."""
    return str(drive or "current") == "current"


def geometry_of(die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The lengths of the stored configuration, as the load of the catalogue states them."""
    from motor_ai_sim.geo_fingerprint import ABSENT_MEANS
    from motor_ai_sim.geometry.motor_geometry import refresh_derived_geometry
    geo = {**dict(die_doc.get("geometry") or {}), **{k: v for k, v in (cfg_doc.get("geometry_overrides") or {}).items() if v is not None}}
    return refresh_derived_geometry({**geo, **{k: v for k, v in ABSENT_MEANS.items() if geo.get(k) is None}})


def differences(inputs: Mapping[str, Any], geometry: Mapping[str, Any], die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any], duty: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """What the motor of the run has otherwise than the stored one: the rows of ``inputs.changes`` (``from`` = stored, ``to`` = of the run), empty = the
    same motor.  A length that only follows from others is named when none of those differs."""
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES, UNUSED_GEOMETRY_KEYS
    out = [{"key": "geometry", "part": k, "from": v, "to": geometry[k], "unit": ""} for k, v in geometry_of(die_doc, cfg_doc).items()
           if v is not None and k in geometry and k not in NOT_FIELD and k not in UNUSED_GEOMETRY_KEYS and not _equal(geometry[k], v)]
    out = [d for d in out if d["part"] not in ALL_DERIVED_GEOMETRY_NAMES] or out
    theirs = {**dict(duty.get("materials") or {}), **{k: v for k, v in (cfg_doc.get("materials") or {}).items() if v}}
    mine = inputs.get("materials") or {}
    out += [{"key": "material", "part": p, "from": theirs[p], "to": mine[p], "unit": ""} for p in MAGNETIC_PARTS if mine.get(p) and theirs.get(p) and mine[p] != theirs[p]]
    out += [{"key": k, "from": None, "to": None, "unit": ""} for k in ("own_cards", "parts") if inputs.get(k)]     # a card or a part of the page's own
    summary = duty.get("summary") or {}
    out += [{"key": k, "from": v, "to": inputs[k], "unit": ""} for k, v in (("connection", summary.get("connection")), ("star_delta", duty.get("star_delta")))
            if inputs.get(k) and v and str(inputs[k]) != str(v)]
    return out


def differs(inputs: Mapping[str, Any], geometry: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """:func:`differences` to the catalogue motor the page names; empty when there is none or nothing differs."""
    from motor_ai_sim.routes import family
    if geometry is None:
        return []
    die = str(inputs.get("die"))
    doc = family.config_doc(die, str(inputs.get("config"))) or {}
    duty = next((d for d in doc.get("duties") or [] if isinstance(d, dict) and str(d.get("name") or "") == str(inputs.get("duty"))), {})
    return differences(inputs, geometry, family._die_doc_for_sig(die) or {}, doc, duty) if doc else []


def stored(inputs: Mapping[str, Any], geometry: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """``{"numbers", "computed_at", "checked"}`` or ``{"missing": reason}``; the point itself is compared by the caller."""
    from motor_ai_sim.routes import family
    die, cfg, name = str(inputs.get("die")), str(inputs.get("config")), str(inputs.get("duty"))
    doc = family.config_doc(die, cfg) or {}
    duty = next((d for d in doc.get("duties") or [] if isinstance(d, dict) and str(d.get("name") or "") == name), {})
    if not (a_sine(family._primary_drive(duty)) and a_sine((duty.get("summary") or {}).get("drive"))):   # the main result has another curve of the current: the run with a sine, if one is kept beside it
        beside = (duty.get("runs") or {}).get("current") or {}
        if not beside.get("summary"):
            return {"missing": "other_drive"}
        duty = {**duty, "summary": beside["summary"], "result": beside.get("result") or {}}
    numbers = {k: v for k, v in (duty.get("summary") or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    if not numbers:
        return {"missing": "no_run"}
    if unequal_sets(duty["summary"]):
        return {"missing": "unequal_sets"}
    lost = ((duty.get("summary") or {}).get("demag") or {}).get("loss_pct")                  # remanence, mean over the volume of the magnets
    if isinstance(lost, (int, float)) and not isinstance(lost, bool):
        numbers["magnet_lost_pct"] = float(lost)
    die_doc = family._die_doc_for_sig(die)
    from motor_ai_sim.simulation.geometry_2d import older_coils
    if older_coils(family._slots_of(die_doc, doc), (duty.get("summary") or {}).get("coil_placement")):
        return {"missing": "older_coils"}
    moved = family.stored_build_stale(die_doc, doc, name)
    if moved or (geometry is not None and differences(inputs, geometry, die_doc, doc, duty)):
        return {"missing": "other_motor"}
    return {"numbers": numbers, "computed_at": (duty.get("result") or {}).get("recorded_at") or duty.get("saved_at"), "checked": moved is False and geometry is not None}
