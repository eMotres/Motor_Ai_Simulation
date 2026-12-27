"""Everything a 3-D run takes from the 2-D side, in one block with a checksum.

The page has no field of its own for any of these values: it sends the ones the 2-D run button would send (geometry and materials in work, duty point).
The block is stored with the run; when the 2-D side is changed afterwards the checksums differ, the run is outdated, and :func:`changes` says by what.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, List, Mapping, Optional

from .run_format import finite
from .settings import AXIS_OF_2D, problem

#: request name -> (unit, needed for a run with current)
POINT = {"current_A_rms": ("A", True), "gamma_deg": ("deg", True), "rpm": ("rpm", True), "coil_temp_c": ("°C", False), "magnet_temp_c": ("°C", False),
         "daxis_deg": ("deg", False)}
TEXTS = ("die", "config", "duty", "connection", "star_delta", "mode", "drive")
#: what a point says about the two sets of a six-phase winding: the one that is switched off, the share of the current each of them carries
SETS = ("six_phase_open_set", "set_current_scale")
#: everything a point may bring; another value is refused, not passed over
KNOWN = frozenset((*POINT, *TEXTS, *SETS))
#: what drives a point of the 2-D side with a voltage; any other drive but "current" is a current that is no sine
VOLTAGE_DRIVES = ("voltage", "pwm_voltage")
#: parts whose material changes the magnetic field
MAGNETIC_PARTS = ("stator_core", "rotor_core", "magnet", "shaft", "sleeve")
#: geometry keys that no solve reads: they describe the drawing or the bookkeeping
NOT_FIELD = ("airgap_mesh",)


class InputError(ValueError):
    """``field`` is the name of the value that is wrong, ``problem`` the same in the form every problem of a run has."""

    def __init__(self, field: str, code: str, text: str, **args: Any):
        super().__init__(text)
        self.field, self.problem = field, problem(field, code, text, **args)


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool) or (isinstance(v, str) and not v.strip()):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _plain(v: Any) -> Any:
    """A value that hashes the same after a round trip through JSON and through a form field: 12, 12.0 and 12.0000000001 are one length."""
    f = _num(v)
    if f is None:
        return v
    r = round(f, 9)
    return int(r) if r == int(r) and abs(r) < 1e15 else r


def motor_file() -> str:
    """The motor file in work, as text and as it is now.  The parsed copy is dropped: what is read from the configuration after this call is not older than the
    text, and when the text is still the same afterwards it was read from this very text."""
    from pathlib import Path

    from motor_ai_sim.config import clear_config_cache, config_path
    clear_config_cache()
    return Path(str(config_path())).read_text(encoding="utf-8")


def _winding_block() -> Dict[str, Any]:
    from motor_ai_sim.config import get_config
    return dict((get_config() or {}).get("winding") or {})


#: what a hand types about the winding beside its connection; the names are those of the block
WINDING = ("layout", "layers")


def winding_in_work() -> Dict[str, Any]:
    """Which phase lies in which slot, as far as the motor file says it: the typed layout and a number of layers other than one.  Empty = the automatic winding."""
    wind = _winding_block()
    text, layers = str(wind.get("layout") or "").strip(), int(float(wind.get("layers") or 1))
    return {**({"layout": text} if text else {}), **({"layers": layers} if layers != 1 else {})}


def geometry(override: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """The geometry in work: the caller's configuration with the values of the page on top, derived radii and slot counts recomputed as for every 2-D run."""
    from motor_ai_sim.config import get_geometry_params
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    geo = merge_geo_override(dict(get_geometry_params().to_dict()), dict(override)) if override else dict(get_geometry_params().to_dict())
    return {k: _plain(v) for k, v in geo.items() if v is not None}


def materials(override: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """``{assignment, materials, parts}``: the configuration's materials with the page's own on top (the shape of ``?mat=``)."""
    from motor_ai_sim.config import get_material_assignments
    ov = dict(override or {})
    given = {k: v for k, v in (ov.get("assignment") or {}).items() if v}
    base = {k: v for k, v in dict(get_material_assignments() or {}).items() if isinstance(v, str) and v}
    out: Dict[str, Any] = {"assignment": {**base, **given}, "materials": dict(ov.get("materials") or {})}
    if ov.get("parts"):
        out["parts"] = dict(ov["parts"])
    return out


def machine_print(override: Optional[Mapping[str, Any]], mats: Mapping[str, Any]) -> Optional[str]:
    """The same-machine print the stored 2-D results carry (``geometry_fingerprint_v2``), for the motor of this run; ``None`` = cannot be made."""
    from motor_ai_sim.config import get_config
    from motor_ai_sim.simulation.geometry_2d import geometry_fingerprint_v2, merge_geo_override
    try:
        cfg = get_config() or {}
        base = dict(cfg.get("geometry") or {})
        changed = {k: v for k, v in (override or {}).items() if not _same(base.get(k), v) and k in base}
        geo = merge_geo_override(base, changed) if changed else base
        own = dict(cfg.get("materials") or {})
        return geometry_fingerprint_v2(geo, {**own, **{k: v for k, v in mats["assignment"].items() if k in own}}, cfg.get("winding") or {})
    except Exception:                                        # noqa: BLE001 - no print is "not checked", never "the same"
        return None


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(finite(value), sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def block(point: Mapping[str, Any], geo: Mapping[str, Any], mats: Mapping[str, Any]) -> Dict[str, Any]:
    """The block stored as ``inputs``.  Own material cards enter by their properties, so an edited card outdates a run as a changed name does."""
    out: Dict[str, Any] = {k: str(point[k]) for k in TEXTS if point.get(k) not in (None, "")}
    for k in POINT:
        v = _num(point.get(k))
        if v is not None:
            out[k] = _plain(v)
    if out.get("current_A_rms", 0) < 0:
        raise InputError("current_A_rms", "negative", "the current of the 2-D point is negative")
    if point.get("six_phase_open_set") not in (None, "", 0, "0", "none"):
        out["open_set"] = str(point["six_phase_open_set"])   # one of two winding sets without current: kept, so that it is refused and not forgotten
    share = _shares(point.get("set_current_scale"))
    if share:
        out["set_shares"] = share                            # and so are two sets that carry unequal currents
    odd = sorted(str(k) for k, v in point.items() if k not in KNOWN and v not in (None, ""))
    if odd:
        out["unknown"] = odd                                 # what this run cannot read it cannot feed
    if not out.get("connection") and _winding_block().get("connection"):
        out["connection"] = str(_winding_block()["connection"])   # as the 2-D run does when its request names none
    if not out.get("star_delta") and in_delta({"star_delta": _connection_in_work()}):
        out["star_delta"] = "delta"                          # the same for the way the phases are joined; without a word it is a star
    if in_delta(out) and "current_A_rms" in out:
        out[OF_A_WINDING] = round(winding_current(out), 6)   # shown beside the current of the leads; a run without it is from before 27 Dec 2026, see there
    out.update(winding_in_work())
    out["materials"] = {k: mats["assignment"][k] for k in MAGNETIC_PARTS if mats["assignment"].get(k)}
    own = {v: mats["materials"][v] for v in out["materials"].values() if v in mats["materials"]}
    if own:
        out["own_cards"] = fingerprint(own)[:16]
    if mats.get("parts"):
        out["parts"] = dict(sorted(mats["parts"].items()))
    out["geometry_fp"] = fingerprint({k: v for k, v in geo.items() if k not in NOT_FIELD})[:16]
    from motor_ai_sim.simulation.geometry_2d import coils_tag, slots_of
    if coils_tag(slots_of(geo)):
        out["coil_placement"] = coils_tag(slots_of(geo))     # a run with current from before 26 Dec 2026 took its d axis in other numbers of the slots
    from motor_ai_sim.winding import conductors_per_slot
    if conductors_per_slot(geo) != int(round(_num(geo.get("num_wires_per_slot")) or 0)):
        out["strips"] = conductors_per_slot(geo)             # split rows: a run from before 27 Dec 2026 gave each strip only its share of the coil's current
    out["stack_mm"] = geo.get("motor_length")
    return out


#: the current in each winding of a delta, in the block of its runs only
OF_A_WINDING = "winding_A_rms"


def in_delta(inputs: Mapping[str, Any]) -> bool:
    return str(inputs.get("star_delta") or "").strip().lower().startswith("d")


def winding_current(inputs: Mapping[str, Any]) -> float:
    """What flows in the winding of a phase [A rms]: the one place where the current of a duty becomes that of a winding, for every 3-D solver.

    The current of a duty is that of the three leads between motor and inverter, in a star and in a delta, as the 2-D run takes it (``routes/simulation.py``).
    A winding of a star carries the current of its lead, a winding of a delta 1/sqrt(3) of it.  Until 27 Dec 2026 a 3-D run gave it all: such a run of a delta
    machine is outdated."""
    lead = float(inputs["current_A_rms"])
    return lead / math.sqrt(3.0) if in_delta(inputs) else lead


def _connection_in_work() -> str:
    from motor_ai_sim.routes.simulation import _effective_star_delta
    return _effective_star_delta()


def _shares(scale: Any) -> str:
    """The shares of the two winding sets as a text, "" when each carries the current of the point; what cannot be read is kept as it came, so that it is refused."""
    if scale in (None, "", {}):
        return ""
    from motor_ai_sim.winding_sets import SixPhaseError, set_current_scale
    try:
        one, two = set_current_scale({"set_current_scale": json.loads(scale) if isinstance(scale, str) else scale})
    except (SixPhaseError, ValueError):
        return str(scale)[:80]
    return "" if one == two == 1.0 else "%g / %g" % (one, two)


#: labels only: two motors with the same numbers under another name give the same field
_NAMES = ("die", "config", "duty")


def checksum(inputs: Mapping[str, Any], solve_type: str = "static") -> str:
    """A magnets-only run does not depend on the current, so a new current does not outdate it; its flux linkage and inductances are those of a phase, so the
    connection does.  The d axis is no input of its own, it follows from the motor: :func:`axis_moved` looks at it."""
    skip = set(_NAMES) | {"drive", "daxis_deg"} | ({"current_A_rms", "gamma_deg", "rpm", "coil_temp_c", "star_delta", "mode", "open_set", "set_shares", "unknown", "coil_placement", OF_A_WINDING} if solve_type == "no_load" else set())
    return fingerprint({k: v for k, v in inputs.items() if k not in skip})


def _same(a: Any, b: Any) -> bool:
    x, y = _num(a), _num(b)
    return math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-9) if x is not None and y is not None else a == b


def axis_moved(then: Mapping[str, Any], now: Mapping[str, Any]) -> bool:
    """Two measured or typed positions that differ by more than the measurement does; one that is not known says nothing."""
    a, b = _num(then.get("daxis_deg")), _num(now.get("daxis_deg"))
    return a is not None and b is not None and abs((a - b + 180.0) % 360.0 - 180.0) > 0.25


def changes(then: Mapping[str, Any], now: Mapping[str, Any], geo_then: Optional[Mapping[str, Any]] = None, geo_now: Optional[Mapping[str, Any]] = None,
            solve_type: str = "static") -> List[Dict[str, Any]]:
    """What is different now: ``[{"key", "from", "to", "unit"}]``; empty when the run still stands for the motor in work."""
    moved = solve_type in AXIS_OF_2D and axis_moved(then, now)
    if checksum(then, solve_type) == checksum(now, solve_type) and not moved:
        return []
    out: List[Dict[str, Any]] = []
    for k in (*POINT, "connection", "star_delta", "mode"):
        if solve_type == "no_load" and k not in ("magnet_temp_c", "connection"):
            continue
        if moved if k == "daxis_deg" else not _same(then.get(k), now.get(k)):
            out.append({"key": k, "from": then.get(k), "to": now.get(k), "unit": POINT.get(k, ("",))[0]})
    m0, m1 = then.get("materials") or {}, now.get("materials") or {}
    for part in MAGNETIC_PARTS:
        if m0.get(part) != m1.get(part):
            out.append({"key": "material", "part": part, "from": m0.get(part), "to": m1.get(part), "unit": ""})
    if then.get("own_cards") != now.get("own_cards") and not any(c["key"] == "material" for c in out):
        out.append({"key": "own_cards", "from": None, "to": None, "unit": ""})
    if solve_type != "no_load" and then.get("coil_placement") != now.get("coil_placement") and then.get("geometry_fp") == now.get("geometry_fp"):
        out.append({"key": "coils", "from": None, "to": None, "unit": ""})
    out += [{"key": k, "from": then.get(k), "to": now.get(k), "unit": ""} for k in WINDING if then.get(k) != now.get(k)]
    if solve_type != "no_load" and in_delta(then) and in_delta(now) and then.get(OF_A_WINDING) is None and now.get(OF_A_WINDING) is not None:
        out.append({"key": OF_A_WINDING, "from": None, "to": None, "unit": ""})
    if then.get("strips") != now.get("strips") and then.get("geometry_fp") == now.get("geometry_fp"):
        out.append({"key": "strips", "from": None, "to": None, "unit": ""})
    if then.get("parts") != now.get("parts"):
        out.append({"key": "parts", "from": None, "to": None, "unit": ""})
    if then.get("geometry_fp") != now.get("geometry_fp"):
        rows = [{"key": "geometry", "part": k, "from": (geo_then or {}).get(k), "to": (geo_now or {}).get(k), "unit": ""}
                for k in sorted(set(geo_then or {}) | set(geo_now or {})) if k not in NOT_FIELD and not _same((geo_then or {}).get(k), (geo_now or {}).get(k))] if geo_then and geo_now else []
        out += rows or [{"key": "geometry", "part": None, "from": None, "to": None, "unit": ""}]
    return out or [{"key": "other", "from": None, "to": None, "unit": ""}]


def ready(inputs: Mapping[str, Any], solve_type: str, geo: Optional[Mapping[str, Any]] = None) -> List[InputError]:
    """What is missing on the 2-D side before this kind of run can start, and what a 3-D run cannot do: it feeds a balanced sine, the same in every parallel
    path.  Any other point is refused here, never turned into one.  ``geo``: the geometry of the run, for the questions to its winding."""
    bad: List[InputError] = []
    if solve_type != "no_load":
        for k, (_u, needed) in POINT.items():
            if needed and inputs.get(k) is None:
                bad.append(InputError(k, "point_missing", "the 2-D point has no value for %s" % k))
        drive = str(inputs.get("drive") or "current")
        if drive in VOLTAGE_DRIVES:
            bad.append(InputError("drive", "voltage", "the 2-D point is driven by a voltage; a 3-D run needs a point with a given current"))
        elif drive != "current":
            bad.append(InputError("drive", "waveform", "the current of the 2-D point is no sine (%s); a 3-D run feeds a sine" % drive))
        if inputs.get("open_set"):
            bad.append(InputError("open_set", "open_set", "set %s of the winding is switched off in this point; a 3-D run feeds both sets alike" % inputs["open_set"]))
        if inputs.get("set_shares"):
            bad.append(InputError("set_shares", "set_shares", "the two sets of the winding carry unequal currents in this point (%s); a 3-D run feeds both sets alike"
                                  % inputs["set_shares"], value=inputs["set_shares"]))
        bad += [InputError(k, "unknown", "the 2-D point has a value %s, which a 3-D run does not know" % k, value=k) for k in inputs.get("unknown") or []]
    for part in ("stator_core", "rotor_core", "magnet"):
        if not (inputs.get("materials") or {}).get(part):
            bad.append(InputError("materials", "no_material", "no material is chosen for %s" % part, part=part))
    return bad + (_winding(inputs, geo, solve_type) if geo else [])


def _winding(inputs: Mapping[str, Any], geo: Mapping[str, Any], solve_type: str) -> List[InputError]:
    """The first thing about the winding that a 3-D run cannot do.  The winding is the one the block names, not what the configuration says by now."""
    from motor_ai_sim.simulation.geometry_2d import build_winding_layout, parse_winding_layout
    from motor_ai_sim.simulation.static3d.phases import coils_of, equal_paths, every_sixth
    from motor_ai_sim.winding import coils_per_phase, connection_error, parse_connection
    slots, pairs = int(float(geo.get("num_slots") or 0)), int(float(geo.get("num_poles") or 0)) // 2
    text = str(inputs.get("layout") or "")
    typed = len(parse_winding_layout(text)) if text else slots
    if typed != slots:                                       # an empty slot, or the layout of another stator: 2-D goes over to the automatic one in silence
        return [InputError("layout", "layout_gaps", "the typed winding layout has %d entries, the stator %d slots" % (typed, slots), have=typed, slots=slots)]
    try:
        coils = coils_of(build_winding_layout(slots, pairs, single_layer=int(inputs.get("layers") or 1) == 1, layout_str=text or None))
    except ValueError as e:
        return [InputError("layout", "layout_coils", "the winding layout does not fit this stator: %s" % e)]
    conn = inputs.get("connection")
    if conn:
        wrong = connection_error(str(conn), slots)
        if wrong:
            return [InputError("connection", "connection", wrong, value=str(conn), coils=coils_per_phase(slots))]
        paths = int(parse_connection(str(conn))[0])
        if not equal_paths(coils, pairs, paths):
            return [InputError("connection", "paths", "the %d parallel paths of a phase cannot be given coils with the same voltages: their currents are not equal, "
                               "and a 3-D run takes equal ones" % paths, paths=paths)]
    if solve_type == "period" and not every_sixth(coils, pairs):
        return [InputError("solve_type", "sixth", "this winding is not in the same state again after 60 electrical degrees: a run over a period is not possible, one "
                           "at a single angle is")]
    return []
