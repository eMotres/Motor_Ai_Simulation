"""Administrator-owned 3-D results beside, never inside, the 2-D duty ledger."""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Mapping

from motor_ai_sim import json_store
from motor_ai_sim.field3d import card2d, compare, coupled_result, inputs, library_print, run_format
from motor_ai_sim.json_store import StoreUnreadable
from motor_ai_sim.shaft_convention import has_marker

FILE = "field3d_points.json"
KNOWN_MISSING = frozenset({"leads_and_star", "bolts_and_holders", "bearing_card", "cooling", "current_harmonics", "inside_air"})
KNOWN_ASSUMED = {"sheet_resistivity": "Ohm m", "inside_air_film": "W/(m2 K)",
                 "inside_air_faces": None, "holder_geometry": None, "seat_resistance": "m2 K/W"}
LIMIT_KEYS = frozenset({"winding_C", "magnet_C", "bearing_C", "voltage_line_peak_V"})
_RUN_NAME = re.compile(r"\s*\bRun [A-Za-z0-9_.]+(?:-[A-Za-z0-9_.]+)+\s*$")
DISPLAY = (
    ("torque_shaft_Nm", "N·m", "T_shaft_Nm", "pct"),
    ("torque_mean_Nm", "N·m", "T_em_avg_Nm", "pct"),
    ("efficiency_pct", "%", "efficiency_pct", "plain"),
    ("torque_ripple_pct", "%", "ripple_pct", "plain"),
    ("voltage_line_peak_V", "V", "v_ll_peak_v", "pct"),
    ("loss_total_W", "W", "loss_w", "pct"),
    ("winding_C", "°C", "coil_temp_C", "plain"),
    ("magnet_C", "°C", "magnet_temp_used_c", "plain"),
    ("magnet_lost_pct", "%", "demag.loss_pct", "plain"),
)


class MotorDiffers(ValueError):
    def __init__(self, differs: list[dict[str, Any]]):
        self.differs = differs
        super().__init__("3-D motor differs: " + "; ".join(_difference_words(d) for d in differs))


def _difference_words(d: Mapping[str, Any]) -> str:
    name = " ".join(str(x) for x in (d.get("key"), d.get("part")) if x)
    return f"{name} {d.get('from')} -> {d.get('to')}".strip()


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _map(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return value


def _numbers(run: Mapping[str, Any]) -> dict[str, float]:
    source = run.get("numbers") or {}
    if not isinstance(source, Mapping):
        raise ValueError("3-D numbers are absent")
    result = {}
    for key, raw in source.items():
        if isinstance(raw, Mapping):
            raw = raw.get("value")
        result[str(key)] = _finite(raw, str(key))
    if "torque_mean_Nm" not in result:
        raise ValueError("3-D gap torque is absent")
    return result


def _run_point(run: Mapping[str, Any], thermal: Mapping[str, Any] | None) -> dict[str, Any]:
    source = _map(run.get("inputs"), "3-D point inputs")
    final = _map((run.get("solver") or {}).get("settled") or {}, "settled point") if thermal else {}
    em = _map((thermal or {}).get("em_summary") or {}, "final field summary")
    current = final.get("current_A_rms", em.get("I_phase_rms_A", source.get("current_A_rms")))
    return {
        "current_A_rms": _finite(current, "3-D current"),
        "gamma_deg": _finite(em.get("gamma_deg", source.get("gamma_deg")), "3-D angle"),
        "rpm": _finite(em.get("rpm", source.get("rpm")), "3-D speed"),
        "mode": str(em.get("op_mode") or source.get("mode") or "motor").lower(),
        "connection": source.get("connection"), "star_delta": source.get("star_delta"),
    }


def _stored_point(duty: Mapping[str, Any]) -> dict[str, Any]:
    summary = duty.get("summary") or {}
    def value(key: str, *other: str) -> Any:
        for name in (key, *other):
            if duty.get(name) is not None:
                return duty[name]
        for name in (key, *other):
            if summary.get(name) is not None:
                return summary[name]
        return None
    return {"current_A_rms": value("current_arms", "I_phase_rms_A"),
            "gamma_deg": value("gamma_deg"), "rpm": value("rpm"),
            "mode": str(value("mode", "op_mode") or "motor").lower()}


def _point_diff(point: Mapping[str, Any], duty: Mapping[str, Any], equivalent: str | None) -> list[dict[str, Any]]:
    stored = _stored_point(duty)
    different = []
    for key, rel, absolute in (("current_A_rms", 5e-3, 5e-3), ("rpm", 1e-3, .5)):
        if key == "current_A_rms" and equivalent == "fundamental":
            try:
                ok = float(point[key]) <= float(stored[key]) * 1.005
            except (TypeError, ValueError):
                ok = False
        else:
            ok = compare._near(point.get(key), stored.get(key), rel, absolute)
        if not ok:
            different.append({"key": key, "from": stored.get(key), "to": point.get(key)})
    if equivalent != "fundamental" and not compare._same_angle(stored, point.get("gamma_deg")):
        different.append({"key": "gamma_deg", "from": stored.get("gamma_deg"), "to": point.get("gamma_deg")})
    if point.get("mode") != stored.get("mode"):
        different.append({"key": "mode", "from": stored.get("mode"), "to": point.get("mode")})
    return different


def _bearing_names(block: Any) -> list[str | None]:
    if isinstance(block, Mapping):
        if "assignment" in block:
            return _bearing_names(block.get("assignment"))
        return [(block.get(key) or block.get(key.lower()) or {}).get("card")
                if isinstance(block.get(key) or block.get(key.lower()), Mapping)
                else block.get(key) or block.get(key.lower()) for key in ("A", "B")]
    if isinstance(block, (list, tuple)):
        return [(block[i] if len(block) > i else None) for i in (0, 1)]
    return [None, None]


def _temperatures(run: Mapping[str, Any], thermal: Mapping[str, Any] | None) -> dict[str, float]:
    source = (thermal or {}).get("temperatures_C") or {}
    if thermal:
        if not isinstance(source, Mapping):
            raise ValueError("coupled temperatures are absent")
        names = {"winding_C": ("coil", "winding", "coil_temp_c"),
                 "magnet_C": ("magnets", "magnet", "magnet_temp_c"),
                 "bearing_C": ("bearing", "bearing_temp_c")}
    else:
        source = run.get("inputs") or {}
        names = {"winding_C": ("coil_temp_c",), "magnet_C": ("magnet_temp_c",)}
    out = {}
    for target, options in names.items():
        for name in options:
            if source.get(name) is not None:
                out[target] = _finite(source[name], target)
                break
    return out


def _losses(numbers: Mapping[str, float], thermal: Mapping[str, Any] | None) -> tuple[dict[str, float], float]:
    fields = {k: v for k, v in numbers.items() if k.startswith("loss_") and k.endswith("_W")
              and k not in ("loss_total_W", "loss_bearing_W", "loss_air_W", "loss_added_W")}
    if not fields:
        raise ValueError("3-D losses are absent")
    if any(v < 0 for v in fields.values()):
        raise ValueError("3-D losses must not be negative")
    mechanical = {"loss_bearing_W": 0.0, "loss_air_W": 0.0, "loss_added_W": 0.0}
    if thermal:
        ledger = _map(thermal.get("losses_W") or {}, "thermal loss ledger")
        outside = _map(((thermal.get("heat_balance") or {}).get("heat_not_in_the_thermal_model_W") or {}), "outside heat")
        if set(outside) - {"bearing", "air"}:
            raise ValueError("outside heat must name bearing or air")
        for name, key in (("bearing", "loss_bearing_W"), ("air", "loss_air_W")):
            deposited = _finite(ledger.get(name, 0), name)
            apart = _finite(outside.get(name, 0), f"outside {name}")
            if apart < 0:
                raise ValueError(f"outside {name} loss must not be negative")
            mechanical[key] = deposited + apart
        mechanical["loss_added_W"] = _finite(ledger.get("external_added_heat", 0), "external added heat")
        whole = sum(_finite(value, f"thermal loss {key}") for key, value in ledger.items())
        whole += sum(_finite(value, f"outside {key}") for key, value in outside.items())
        return mechanical, whole
    return mechanical, sum(fields.values())


def _assumption_rows(run, thermal, given=()):
    if given is None: given = ()
    if not isinstance(given, (list, tuple)): raise ValueError("assumed must be a list")
    supplied = {}
    for row in given:
        if not isinstance(row, Mapping) or not isinstance(row.get("what"), str) or row["what"] not in KNOWN_ASSUMED:
            raise ValueError("unknown assumed item: " + str(row.get("what") if isinstance(row, Mapping) else row))
        what = row["what"]
        if what in supplied: raise ValueError("assumed item repeated: " + what)
        value = row.get("value")
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("assumed " + what + " must be a finite number")
            value = _finite(value, "assumed " + what)
        source = row.get("source", "")
        if not isinstance(source, str) or len(source.splitlines()) > 1 or any(c in source for c in "\r\n\x85\u2028\u2029") or len(source) > 200:
            raise ValueError("assumed source must be one line of at most 200 characters")
        supplied[what] = {"what": what, "value": value, "source": source}
    formed = {}
    solver = run.get("solver") or {}
    if not isinstance(solver, Mapping):
        solver = {}
    parts = solver.get("sheet_resistivity_assumed")
    if isinstance(parts, list) and parts:
        if any(not isinstance(p, str) for p in parts):
            raise ValueError("sheet_resistivity_assumed parts must be names")
        raw = solver.get("sheet_resistivity_Ohm_m")
        if isinstance(raw, Mapping):
            vals = [raw.get(p) for p in parts]
        elif isinstance(raw, list):
            vals = raw
        else:
            vals = [raw]
        if len(vals) != len(parts) or any(v is None for v in vals):
            raise ValueError("sheet_resistivity_Ohm_m missing for assumed parts")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in vals):
            raise ValueError("sheet_resistivity_Ohm_m must be a finite number")
        vals = [_finite(v, "sheet_resistivity_Ohm_m") for v in vals]
        formed["sheet_resistivity"] = {"value": max(vals), "parts": sorted(str(p) for p in parts)}
    field = thermal.get("field") if isinstance(thermal, Mapping) else None
    cooling = field.get("cooling") if isinstance(field, Mapping) else None
    air = cooling.get("inside_air") if isinstance(cooling, Mapping) else None
    if isinstance(air, Mapping) and air.get("mode") in ("stated", "default"):
        ends = air.get("ends") or []
        vals = []
        for end in ends if isinstance(ends, list) else []:
            if isinstance(end, Mapping) and isinstance(end.get("h_W_per_m2K"), (int, float)) and not isinstance(end.get("h_W_per_m2K"), bool):
                try: vals.append(_finite(end["h_W_per_m2K"], "inside_air h_W_per_m2K"))
                except ValueError: pass
        formed["inside_air_film"] = {"value": math.fsum(v / len(vals) for v in vals) if vals else None}
        if air.get("mode") == "default": formed["inside_air_faces"] = {"value": None}
    bearing = cooling.get("bearing_node") if isinstance(cooling, Mapping) else None
    if isinstance(bearing, Mapping) and bearing.get("mode") == "solved" and bearing.get("cad") is not True:
        formed["holder_geometry"] = {"value": None}
    out = {}
    for what, row in formed.items():
        given_row = supplied.pop(what, None)
        if given_row:
            if given_row["value"] is not None:
                a, b = given_row["value"], row["value"]
                if b is None or abs(a-b) > 0.01 * abs(b) + 1e-15 * abs(b):
                    raise ValueError(f"assumed {what} differs: {a} vs {b}")
            row["source"] = given_row["source"]
        out[what] = {"what": what, "value": row.get("value"), "unit": KNOWN_ASSUMED[what],
                     "source": row.get("source", ""), **({"parts": row["parts"]} if "parts" in row else {})}
    for what, row in supplied.items():
        out[what] = {"what": what, "value": row["value"], "unit": KNOWN_ASSUMED[what], "source": row["source"]}
    return [out[k] for k in sorted(out)]


def _inside_air_missing(cooling: Any, settings: Any) -> bool:
    """Whether a housed thermal result omits its internal-air heat path."""
    cooling = cooling if isinstance(cooling, Mapping) else {}
    settings = settings if isinstance(settings, Mapping) else {}
    frame = cooling.get("frame") or settings.get("frame")
    if str(frame).lower() != "housed":
        return False
    air = cooling.get("inside_air")
    if isinstance(air, Mapping):
        if air.get("mode") in ("stated", "default"):
            return False
        if air.get("mode") == "off" and air.get("why") == "open":
            return False
    faces = cooling.get("end_faces")
    outer = cooling.get("outer")
    faces_mode = (faces.get("mode") if isinstance(faces, Mapping) else None) or cooling.get("end_faces_mode") or settings.get("endFaces") or settings.get("end_faces_mode")
    outer_mode = (outer.get("mode") if isinstance(outer, Mapping) else None) or cooling.get("mode") or settings.get("coolMode") or settings.get("mode")
    return not (str(faces_mode).lower() == "still" and str(outer_mode).lower() == "robotics")

def form_entry(run, thermal, *, kind, missing, limits, note, equivalent, die_doc, cfg_doc, duty, stored_cooling=None, assumed=()) -> dict[str, Any]:
    """Form an adopted result without reading or writing a file."""
    if not isinstance(run, Mapping) or run.get("format") != run_format.FORMAT or run.get("format_version") != run_format.VERSION or run.get("status") != "done":
        raise ValueError("3-D run is not a finished run of the known format and version")
    solver = _map(run.get("solver"), "3-D solver")
    run_inputs = _map(run.get("inputs"), "3-D point inputs")
    settings = _map(run.get("settings") or {}, "3-D settings")
    coupled_settings = _map(settings.get("coupled") or {}, "3-D coupled settings")
    _map(run_inputs.get("materials") or {}, "3-D materials")
    if run.get("solve_type") not in ("period", "coupled") or not isinstance(run.get("states"), list) or len(run["states"]) < 96 or (run.get("solver") or {}).get("converged") is not True:
        raise ValueError("3-D run needs at least 96 states and a converged solver")
    if kind not in ("field", "coupled", "body"):
        raise ValueError("kind must be field, coupled or body")
    if kind == "field" and (run["solve_type"] != "period" or thermal is not None):
        raise ValueError("a field result needs a period run without heating")
    if kind in ("coupled", "body"):
        if run["solve_type"] != "coupled" or not isinstance(thermal, Mapping):
            raise ValueError("a heated result needs a coupled run and thermal record")
        coupled_result.validate_record(run, thermal)
    geometry = run.get("geometry") or run_inputs.get("geometry") or {}
    if not isinstance(geometry, Mapping):
        raise ValueError("3-D geometry is absent")
    different = card2d.differences(run_inputs, geometry, die_doc, cfg_doc, duty)
    if different:
        raise MotorDiffers(different)
    if equivalent not in (None, "fundamental"):
        raise ValueError("equivalent must be fundamental or empty")
    from motor_ai_sim.routes.family import _primary_drive
    curved = not card2d.a_sine(_primary_drive(duty))
    if curved and equivalent != "fundamental":
        raise ValueError("a curve-driven point needs equivalent=fundamental")
    if not curved and equivalent is not None:
        raise ValueError("a sine-driven point cannot use fundamental equivalence")
    point = _run_point(run, thermal)
    if point["rpm"] <= 0 or point["current_A_rms"] < 0 or point["mode"] not in ("motor", "generator"):
        raise ValueError("3-D point needs a nonnegative current, positive speed and motor or generator mode")
    point_diff = _point_diff(point, duty, equivalent)
    if point_diff:
        raise ValueError("3-D point differs from stored duty: " + "; ".join(_difference_words(d) for d in point_diff))
    temperatures = _temperatures(run, thermal)
    bearing_rings = []
    if kind in ("coupled", "body") and isinstance(thermal, Mapping):
        from .coupled import bearing_rings as _bearing_rings, normalise_bearing_rings
        bearing_rings = normalise_bearing_rings(thermal.get("bearing_rings"))
        if not bearing_rings:
            bearing_rings = _bearing_rings(thermal.get("field") or {})
    if bearing_rings:
        temperatures["bearing_C"] = max(x for r in bearing_rings for x in (r["inner_ring_C"], r["outer_ring_C"]))
    if kind == "field":
        summary = duty.get("summary") or {}
        for stored_key, key in (("coil_temp_C", "winding_C"), ("magnet_temp_used_c", "magnet_C")):
            if summary.get(stored_key) is not None and not compare._near(temperatures.get(key), summary[stored_key], 0, .6):
                raise ValueError(f"3-D {key} {temperatures.get(key)} differs from stored {stored_key} {summary[stored_key]}")
    if not isinstance(missing, (list, tuple, set)):
        raise ValueError("missing must be a list of known items")
    if any(not isinstance(item, str) for item in missing):
        raise ValueError("missing names must be words")
    missing_set = set(missing)
    unknown = missing_set - KNOWN_MISSING
    if unknown:
        raise ValueError("unknown missing item: " + ", ".join(sorted(str(x) for x in unknown)))
    warning_codes = {code for w in run.get("warnings") or []
                     if isinstance(code := (w.get("code") if isinstance(w, Mapping) else w), str)}
    if "leads_and_star_not_in_field" in warning_codes:
        missing_set.add("leads_and_star")
    bearings = _bearing_names(coupled_settings.get("bearings"))
    if kind in ("coupled", "body") and not any(bearings):
        missing_set.add("bearing_card")
    if equivalent:
        missing_set.add("current_harmonics")
    thermal_field = thermal.get("field") if isinstance(thermal, Mapping) else None
    cooling_payload = thermal_field.get("cooling") if isinstance(thermal_field, Mapping) else None
    settings_cooling = coupled_settings.get("thermal_settings")
    if kind in ("coupled", "body") and _inside_air_missing(cooling_payload, settings_cooling):
        missing_set.add("inside_air")
    numbers = _numbers(run)
    absent = [key for key, _ in compare.LOSSES if key not in numbers]
    if "magnet_lost_pct" not in numbers:
        absent.append("magnet_lost_pct")
    if absent:
        raise ValueError("required 3-D numbers are absent: " + ", ".join(absent))
    mechanical, total = _losses(numbers, thermal)
    numbers.update(mechanical)
    if thermal:
        for key in ("bolts", "covers"):
            numbers[f"loss_{key}_W"] = _finite((thermal.get("losses_W") or {}).get(key, 0), f"{key} loss")
    numbers["gap_torque_Nm"] = numbers["torque_mean_Nm"]
    if "torque_ripple_pct" in numbers:
        numbers["ripple_pct"] = numbers["torque_ripple_pct"]
    numbers["loss_total_W"] = _finite(total, "total loss")
    # compare._shaft_side delegates to shaft_convention.balance and applies the same rotor-load rule.
    shaft_numbers = dict(numbers)
    shaft_numbers["torque_mean_Nm"] = abs(shaft_numbers["torque_mean_Nm"])
    taken = dict(_map(solver.get("taken_from_the_rotor_W") or {}, "rotor loss shares"))
    taken = {key: _finite(value, f"rotor share {key}") for key, value in taken.items()}
    taken["loss_shaft_W"] = taken.get("loss_shaft_W", numbers["loss_shaft_W"]) + mechanical["loss_bearing_W"] + mechanical["loss_air_W"]
    shaft_rows = compare._shaft_side(shaft_numbers, total, point, {}, False, taken)
    if len(shaft_rows) != 2:
        raise ValueError("shaft balance needs gap torque, speed and losses")
    for row in shaft_rows:
        numbers[row["key"]] = _finite(row["value"], row["key"])
    omega = _finite(2 * math.pi * point["rpm"] / 60, "angular speed")
    if omega == 0:
        raise ValueError("3-D speed is too small for shaft torque")
    numbers["torque_shaft_Nm"] = _finite(numbers["power_shaft_W"] / omega, "shaft torque")
    if not isinstance(limits, Mapping):
        raise ValueError("limits must name known quantities")
    unknown_limits = set(limits) - LIMIT_KEYS
    if unknown_limits:
        raise ValueError("unknown limit: " + ", ".join(sorted(str(x) for x in unknown_limits)))
    saved_limits = {k: _finite(v, k) for k, v in limits.items()}
    saved_limits["magnet_lost_pct"] = 2.0
    judged = {**numbers, **temperatures}
    marks = [{"key": k, "value": judged[k], "limit": limit} for k, limit in saved_limits.items()
             if judged.get(k) is not None and judged[k] > limit]
    clean_note = " ".join(str(note or "").split())[:300]
    raw_material = _map(run_inputs.get("materials") or {}, "3-D materials")
    material = {key: raw_material[key] for key in inputs.MAGNETIC_PARTS if key in raw_material}
    identity = {"geometry": {k: inputs._plain(v) for k, v in geometry.items()}, "materials": material,
                "connection": run_inputs.get("connection"), "star_delta": run_inputs.get("star_delta")}
    source_solver = run.get("solver") or {}
    solver = {key: source_solver[key] for key in ("name", "version") if key in source_solver}
    solver["positions"] = int(_finite(source_solver.get("positions", len(run["states"])), "solver positions"))
    if source_solver.get("inductance_positions") is not None:
        solver["inductance_positions"] = int(_finite(source_solver["inductance_positions"], "inductance positions"))
    solver.update({"preset": run.get("preset"), "finished_utc": run.get("finished_utc")})
    return {"kind": kind, "missing": sorted(missing_set), "assumed": _assumption_rows(run, thermal, assumed), "equivalent": equivalent,
            "numbers": numbers, "temperatures_C": temperatures,
            "temperatures": "settled" if thermal else "stored",
            "cooling": copy.deepcopy(coupled_settings.get("thermal_settings") or {}),
            "stored_cooling": cooling_snapshot(stored_cooling) if thermal else None,
            "bearings": bearings, "bearing_rings": bearing_rings, "point": point, "geometry": copy.deepcopy(geometry),
            "materials": material, "inputs": copy.deepcopy({**{k: run_inputs[k] for k in
                ("own_cards", "parts", "connection", "star_delta") if k in run_inputs}, "materials": material}),
            "machine": inputs.fingerprint(identity), "solver": solver, "library": library_print.clean(run.get("library")),
            "limits": saved_limits, "marks": marks, "note": clean_note,
            "adopted_utc": None, "adopted_by": None}


def _path():
    from motor_ai_sim.workspace import shared_root
    return shared_root() / FILE


def _store() -> dict[str, Any]:
    document = json_store.read_json(_path(), {})
    return document if isinstance(document, dict) else {}


def rows(die: str, config: str) -> dict[str, Any]:
    motor = _store().get(str(die))
    branch = motor.get(str(config)) if isinstance(motor, dict) else None
    return copy.deepcopy(branch) if isinstance(branch, dict) else {}


def _branch(document: Any, die: str, config: str) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise StoreUnreadable("field3d_points.json is not a store; nothing was changed")
    motors = document.setdefault(str(die), {})
    if not isinstance(motors, dict):
        raise StoreUnreadable("field3d_points.json motor is broken; nothing was changed")
    branch = motors.setdefault(str(config), {})
    if not isinstance(branch, dict):
        raise StoreUnreadable("field3d_points.json configuration is broken; nothing was changed")
    return branch


def put(die: str, config: str, duty: str, entry: dict[str, Any]) -> bool:
    seen = {}
    def change(document):
        branch = _branch(document, die, config)
        old = branch.get(str(duty))
        seen["replaced"] = old is not None
        if old is not None and not isinstance(old, dict):
            raise StoreUnreadable("field3d_points.json point is broken; nothing was changed")
        fresh = copy.deepcopy(entry)
        history = [] if old is None else [old, *(old.get("history") or [])]
        fresh["history"] = [{k: copy.deepcopy(v) for k, v in past.items() if k != "history"}
                            for past in history[:3] if isinstance(past, dict)]
        branch[str(duty)] = fresh
    json_store.mutate_json(_path(), change, default={}, indent=1)
    return bool(seen.get("replaced"))


def remove(die: str, config: str, duty: str) -> bool:
    seen = {}
    def change(document):
        branch = _branch(document, die, config)
        seen["removed"] = str(duty) in branch
        branch.pop(str(duty), None)
    json_store.mutate_json(_path(), change, default={}, indent=1)
    return bool(seen.get("removed"))


def _stored_bearings(cfg_doc: Mapping[str, Any]) -> list[str | None]:
    return _bearing_names(cfg_doc.get("bearings"))


def _identity_inputs(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    # Regional extracts omit inputs but retain the same magnetic identity.
    return entry.get("inputs") or {"materials": entry.get("materials") or {},
                                  "connection": (entry.get("point") or {}).get("connection"),
                                  "star_delta": (entry.get("point") or {}).get("star_delta")}


def _motor_diff(entry: Mapping[str, Any], die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any], duty: Mapping[str, Any]) -> list[dict[str, Any]]:
    return card2d.differences(_identity_inputs(entry), entry.get("geometry") or {}, die_doc, cfg_doc, duty)


def cooling_snapshot(raw: Any) -> dict[str, Any] | None:
    """Keep only the stored cooling boundary conditions used for comparison."""
    if not isinstance(raw, Mapping):
        return None
    outer = raw.get("outer") if isinstance(raw.get("outer"), Mapping) else {}
    inner = raw.get("inner") if isinstance(raw.get("inner"), Mapping) else {}
    if not isinstance(outer, Mapping):
        return None
    result: dict[str, Any] = {"outer": {}}
    out = result["outer"]
    if isinstance(outer.get("mode"), str):
        out["mode"] = outer["mode"]
    for key in ("air_speed_mps", "t_sink_c"):
        if outer.get(key) is not None:
            out[key] = _finite(outer[key], f"cooling {key}")
    if str(out.get("mode") or "").lower() == "manual" and outer.get("h_conv") is not None:
        out["h_conv"] = _finite(outer["h_conv"], "cooling h_conv")
    if isinstance(inner.get("mode"), str):
        result["inner"] = {"mode": inner["mode"]}
    return result if out or "inner" in result else None


def catalogue_cooling(record: Any) -> dict[str, Any] | None:
    """Prefer the coupled record, falling back to the stored thermal record."""
    if not isinstance(record, Mapping):
        return None
    source = record.get("coupled") or record.get("thermal")
    return cooling_snapshot(source.get("cooling")) if isinstance(source, Mapping) else None


def _cooling_diff(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if old is None and new is None:
        return None
    if old is None or new is None:
        return {"key": "cooling", "from": old, "to": new}
    def near(a: Any, b: Any, key: str) -> bool:
        if a is None or b is None:
            return a == b
        if key == "t_sink_c":
            return abs(float(a) - float(b)) <= .5
        scale = max(abs(float(a)), abs(float(b)), 1e-12)
        return abs(float(a) - float(b)) <= .01 * scale
    for side in ("outer", "inner"):
        ao, bo = old.get(side) or {}, new.get(side) or {}
        keys = set(ao) | set(bo)
        for key in keys:
            if key == "mode":
                same = str(ao.get(key) or "").lower() == str(bo.get(key) or "").lower()
            else:
                try: same = near(ao.get(key), bo.get(key), key)
                except (TypeError, ValueError): same = ao.get(key) == bo.get(key)
            if not same:
                return {"key": "cooling", "from": old, "to": new}
    return None


def _machine_for(entry: Mapping[str, Any], die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any], duty: Mapping[str, Any]) -> str | None:
    old_geo = entry.get("geometry") or {}
    if not isinstance(old_geo, Mapping) or not old_geo:
        return None
    current_geo = card2d.geometry_of(die_doc, cfg_doc)
    if any(key not in current_geo for key in old_geo):
        return None
    def numeric(values):
        return {key: inputs._plain(value) for key, value in values.items()}
    old_inputs = _identity_inputs(entry)
    materials = {**(duty.get("materials") or {}),
                 **{key: value for key, value in (cfg_doc.get("materials") or {}).items() if value}}
    old_materials = old_inputs.get("materials") or {}
    current_materials = {key: materials.get(key) for key in old_materials}
    connection = (duty.get("summary") or {}).get("connection") or old_inputs.get("connection")
    star_delta = duty.get("star_delta") or old_inputs.get("star_delta")
    old = {"geometry": numeric(old_geo), "materials": old_materials,
           "connection": old_inputs.get("connection"), "star_delta": old_inputs.get("star_delta")}
    current = {"geometry": numeric({key: current_geo[key] for key in old_geo}), "materials": current_materials,
               "connection": connection, "star_delta": star_delta}
    old_fingerprint = inputs.fingerprint(old)
    return old_fingerprint if entry.get("machine") == old_fingerprint and old_fingerprint == inputs.fingerprint(current) else None


def assigned_rows(stored: Mapping[str, Any], die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    """Present entries, including an orphan adopted under an earlier duty name."""
    duties = [d for d in cfg_doc.get("duties") or [] if isinstance(d, dict) and d.get("name")]
    assigned = {str(d["name"]): (str(d["name"]), stored[str(d["name"])]) for d in duties
                if isinstance(stored.get(str(d["name"])), dict)}
    orphans = [(name, entry) for name, entry in stored.items()
               if name not in {str(d["name"]) for d in duties} and isinstance(entry, dict)]
    for duty in duties:
        name = str(duty["name"])
        if name in assigned:
            continue
        for old_name, entry in orphans:
            try:
                same = _machine_for(entry, die_doc, cfg_doc, duty) is not None and not _identity_diff(entry, die_doc, cfg_doc, duty)
            except (TypeError, ValueError, AttributeError, KeyError):
                same = False
            if same:
                assigned[name] = (old_name, entry)
                orphans.remove((old_name, entry))
                break
    return assigned


def resolve_name(die: str, config: str, name: str, die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any]) -> str:
    """Find the stored name backing a displayed duty, for its remove action."""
    saved = rows(die, config)
    if name in saved:
        return name
    return assigned_rows(saved, die_doc, cfg_doc).get(name, (name, {}))[0]


def _two_d(duty: Mapping[str, Any], key: str) -> float | None:
    summary = duty.get("summary") or {}
    result = duty.get("result") or {}
    if key in ("T_shaft_Nm", "efficiency_pct") and not (has_marker(summary) or has_marker(result)):
        return None                                      # an older record counts the losses elsewhere: nothing to compare with
    if key == "demag.loss_pct":
        value = (summary.get("demag") or result.get("demag") or {}).get("loss_pct")
    elif key == "loss_w":
        value = summary.get("loss_w", result.get("loss_w"))
        extra = summary.get("loss_mech_w", result.get("loss_mech_w"))
        value = None if value is None else value + (extra or 0)
    else:
        value = summary.get(key, result.get(key))
        if key == "efficiency_pct" and value is None and summary.get("efficiency") is not None:
            value = 100 * summary["efficiency"]
        if key == "ripple_pct" and value is None:
            value = summary.get("T_ripple_pct")
    try:
        return _finite(value, key) if value is not None else None
    except ValueError:
        return None


def _two_d_with_ends(duty: Mapping[str, Any], key: str, now: Mapping[str, Any] | None = None) -> tuple[float | None, str | None]:
    """The 2-D value as every page of the application shows it, and whether what the ends of the stack take is in it: ``"with"``
    the end correction stored for the motor, ``"without"`` where no factor is known, ``None`` where the question does not arise.

    The solve itself knows no ends.  Its bare torque and voltage beside a 3-D run would show the ends as an error of the
    stored point.  One definition each, the application's own: :mod:`duty_headline` for the torque (a run on the shaft side keeps
    the factor it was solved with, an earlier one takes that of the motor's record ``now``), :mod:`voltage_3d` for the voltage."""
    from motor_ai_sim import duty_headline, voltage_3d
    from motor_ai_sim.end3d_factors import accepted_factor
    if key == "v_ll_peak_v":
        shown = voltage_3d.peak(duty, (now or {}).get("k_flux"))
        value = _two_d(duty, key) if shown["v"] is None else shown["v"]
        return value, None if value is None else "with" if shown["basis"] == voltage_3d.BASIS_3D else "without"
    value, summary = _two_d(duty, key), duty.get("summary") or {}
    if value is None or key not in ("T_em_avg_Nm", "T_shaft_Nm"):
        return value, None
    k = accepted_factor(summary.get("shaft_k3d"), "shaft_k3d") if has_marker(summary) else duty_headline.torque_factor(duty, now)[0]
    return value * (k if k and key == "T_em_avg_Nm" else 1.0), "with" if k else "without"


def _display_rows(entry: Mapping[str, Any], duty: Mapping[str, Any], ends: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """``ends``: the motor's current record of its end correction (:func:`duty_headline.config_end3d`)."""
    numbers = entry.get("numbers") or {}
    temperatures = entry.get("temperatures_C") or {}
    out = []
    for key, unit, partner, how in DISPLAY:
        three = temperatures.get(key) if key in ("winding_C", "magnet_C") else numbers.get(key)
        two, at_ends = _two_d_with_ends(duty, partner, ends)
        diff = None
        if three is not None and two is not None and not (entry.get("equivalent") and key in ("torque_ripple_pct", "voltage_line_peak_V")):
            diff = (100 * (three - two) / abs(two) if two else None) if how == "pct" else three - two
        out.append({"key": key, "unit": unit, "three_d": three, "two_d": two, "two_d_ends": at_ends,
                    "diff": diff, "diff_unit": "%" if how == "pct" else unit})
    return out


def _identity_diff(entry: Mapping[str, Any], die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any], duty: Mapping[str, Any]) -> list[dict[str, Any]]:
    result = _motor_diff(entry, die_doc, cfg_doc, duty) + _point_diff(entry.get("point") or {}, duty, entry.get("equivalent"))
    from motor_ai_sim.routes.family import _primary_drive
    curved = not card2d.a_sine(_primary_drive(duty))
    if curved != (entry.get("equivalent") == "fundamental"):
        result.append({"key": "drive", "from": "curve" if entry.get("equivalent") else "sine",
                       "to": "curve" if curved else "sine"})
    return result


def _outdated(entry: Mapping[str, Any], die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any], duty: Mapping[str, Any], stored_cooling: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    result = _identity_diff(entry, die_doc, cfg_doc, duty)
    if entry.get("kind") == "field":
        summary = duty.get("summary") or {}
        for stored_key, key in (("coil_temp_C", "winding_C"), ("magnet_temp_used_c", "magnet_C")):
            old, now = (entry.get("temperatures_C") or {}).get(key), summary.get(stored_key)
            if now is not None and not compare._near(old, now, 0, .6):
                result.append({"key": key, "from": old, "to": now})
    elif entry.get("kind") in ("coupled", "body"):
        change = _cooling_diff(entry.get("stored_cooling"), stored_cooling)
        if change:
            result.append(change)
    return result


def _note_for_people(note: Any) -> str:
    """The remark without the name of the computing job at its end, which stays in the file."""
    return _RUN_NAME.sub("", str(note or "")).strip()


def view(die: str, config: str, die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    from .coupled import BEARING_RINGS_APART_K, normalise_bearing_rings
    saved = assigned_rows(rows(die, config), die_doc, cfg_doc)
    from motor_ai_sim import duty_headline, duty_results
    ends = duty_headline.config_end3d(die_doc, cfg_doc) if saved else None
    ledger = duty_results.get(die, config) if any(entry.get("kind") in ("coupled", "body") for _, entry in saved.values()) else {}
    out = []
    for duty in cfg_doc.get("duties") or []:
        if not isinstance(duty, dict) or str(duty.get("name")) not in saved:
            continue
        name = str(duty["name"])
        entry = saved[name][1]
        try:
            current_cooling = catalogue_cooling((ledger or {}).get(name))
            old_bearings, now_bearings = _bearing_names(entry.get("bearings")), _stored_bearings(cfg_doc)
            rings = normalise_bearing_rings(entry.get("bearing_rings"))
            out.append({"duty": name, "kind": entry.get("kind"), "missing": entry.get("missing") or [],
                        "equivalent": entry.get("equivalent"), "rows": _display_rows(entry, duty, ends),
                        "marks": entry.get("marks") or [],
                        "outdated": _outdated(entry, die_doc, cfg_doc, duty, current_cooling),
                        "other_bearings": {"run": old_bearings, "stored": now_bearings} if old_bearings != now_bearings else None,
                        "other_cards": library_print.changed(entry.get("library")),
                        "temperatures": entry.get("temperatures"), "bearing_rings": rings,
                        "rings_apart": [ring["end"] for ring in rings
                                        if ring["difference_K"] > BEARING_RINGS_APART_K], "cooling_words": None,
                        "solver": entry.get("solver") or {}, "note": _note_for_people(entry.get("note")),
                        "assumed": copy.deepcopy(entry.get("assumed") or []),
                        "adopted_utc": entry.get("adopted_utc")})
        except (TypeError, ValueError, AttributeError, KeyError):
            continue
    return out
