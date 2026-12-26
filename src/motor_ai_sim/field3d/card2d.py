"""The 2-D result a catalogue motor carries for a duty point (``summary`` of the duty), as the 2-D side of the comparison.

It is taken only when it belongs to the motor and the point of the 3-D run: stored for the present build of the configuration, the same lengths, the same
materials in the magnetic parts, the same winding.  Nothing is computed or written here."""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional

from .inputs import MAGNETIC_PARTS, NOT_FIELD


def _equal(a: Any, b: Any) -> bool:
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-6)
    except (TypeError, ValueError):
        return a == b


def geometry_of(die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The lengths of the stored configuration, as the load of the catalogue states them."""
    from motor_ai_sim.geo_fingerprint import ABSENT_MEANS
    from motor_ai_sim.geometry.motor_geometry import refresh_derived_geometry
    geo = {**dict(die_doc.get("geometry") or {}), **{k: v for k, v in (cfg_doc.get("geometry_overrides") or {}).items() if v is not None}}
    return refresh_derived_geometry({**geo, **{k: v for k, v in ABSENT_MEANS.items() if geo.get(k) is None}})


def same_motor(inputs: Mapping[str, Any], geometry: Mapping[str, Any], die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any], duty: Mapping[str, Any]) -> bool:
    if inputs.get("own_cards") or inputs.get("parts"):
        return False                                         # a material or a part of the page's own: the stored result does not know it
    if any(k in geometry and not _equal(geometry[k], v) for k, v in geometry_of(die_doc, cfg_doc).items() if v is not None and k not in NOT_FIELD):
        return False
    theirs = {**dict(duty.get("materials") or {}), **{k: v for k, v in (cfg_doc.get("materials") or {}).items() if v}}
    mine = inputs.get("materials") or {}
    if any(mine.get(p) and theirs.get(p) and mine[p] != theirs[p] for p in MAGNETIC_PARTS):
        return False
    summary = duty.get("summary") or {}
    return all(not inputs.get(k) or not v or str(inputs[k]) == str(v) for k, v in (("connection", summary.get("connection")), ("star_delta", duty.get("star_delta"))))


def stored(inputs: Mapping[str, Any], geometry: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """``{"numbers", "computed_at", "checked"}`` or ``{"missing": reason}``; the point itself is compared by the caller."""
    from motor_ai_sim.routes import family
    die, cfg, name = str(inputs.get("die")), str(inputs.get("config")), str(inputs.get("duty"))
    doc = family.config_doc(die, cfg) or {}
    duty = next((d for d in doc.get("duties") or [] if isinstance(d, dict) and str(d.get("name") or "") == name), {})
    numbers = {k: v for k, v in (duty.get("summary") or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    if not numbers:
        return {"missing": "no_run"}
    die_doc = family._die_doc_for_sig(die)
    from motor_ai_sim.simulation.geometry_2d import older_coils
    if older_coils(family._slots_of(die_doc, doc), (duty.get("summary") or {}).get("coil_placement")):
        return {"missing": "older_coils"}
    moved = family.stored_build_stale(die_doc, doc, name)
    if moved or (geometry is not None and not same_motor(inputs, geometry, die_doc, doc, duty)):
        return {"missing": "other_motor"}
    return {"numbers": numbers, "computed_at": (duty.get("result") or {}).get("recorded_at") or duty.get("saved_at"), "checked": moved is False and geometry is not None}
