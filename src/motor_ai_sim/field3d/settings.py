"""What belongs to 3-D only: the settings of a run, the two presets, the limits, the expected time and memory."""
from __future__ import annotations

import math
import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

SOLVE_TYPES = ("no_load", "static", "period", "coupled")
#: the solve types that stand on the d axis measured on the 2-D side; a run over a period finds its own
AXIS_OF_2D = ("static",)
COIL_MODELS = ("strip", "simplified")
SYMMETRIES = ("sector_half", "sector")
#: name -> (kind, smallest, largest)
RULES: Dict[str, Tuple[str, float, float]] = {
    "theta_deg": ("float", -360.0, 360.0), "n_angles": ("int", 2, 192),
    "h_gap_mm": ("float", 0.02, 50.0), "h_solid_mm": ("float", 0.05, 100.0), "h_end_mm": ("float", 0.05, 100.0),
    "h_stack_mm": ("float", 0.05, 200.0), "h_winding_mm": ("float", 0.05, 100.0), "n_thin": ("int", 0, 8),
    "layers_stack": ("int", 1, 80), "layers_end": ("int", 1, 80), "layers_air": ("int", 1, 80),
    "air_radial": ("float", 0.3, 8.0), "air_axial": ("float", 0.3, 8.0),
    "tol": ("float", 1e-5, 0.05), "max_iter": ("int", 3, 300),
}
#: values for settings a page or a script from before them does not send
LATER = {"n_thin": 1}
CHOICES: Dict[str, Sequence[Any]] = {"solve_type": SOLVE_TYPES, "coil_model": COIL_MODELS, "symmetry": SYMMETRIES, "element_order": (1, 2)}
_COMMON = {"solve_type": "period", "theta_deg": 0.0, "coil_model": "strip", "symmetry": "sector_half", "element_order": 2, "tol": 1e-3, "max_iter": 60, "nonlinear": True}
#: One mesh for both presets: two layers of triangles over the height of the air gap, their edges on its faces as long as it is high, and from there large elements.  The
#: finer meshes that Quick and Final had until December 2026 gave the same torque, linkages and losses within 0.3 %, 0.3 % and 2 %
#: and a ripple 4 to 6 % lower, which is what any other set of triangles moves it by (runs s3x-829 and 853 against s3x-895)
_MESH = {"h_gap_mm": 0.6, "h_solid_mm": 1.3, "h_end_mm": 0.5, "h_stack_mm": 3.0, "h_winding_mm": 1.5, "n_thin": 1, "layers_stack": 5, "layers_end": 6, "layers_air": 5, "air_radial": 1.0,
         "air_axial": 1.0}
#: Final differs by its 96 rotor angles over the electrical period, for a ripple from fewer is not a final value (owner's rule of 17 Nov 2026), and by nothing else
PRESETS: Dict[str, Dict[str, Any]] = {
    "quick": {**_COMMON, **_MESH, "n_angles": 48},
    "final": {**_COMMON, **_MESH, "n_angles": 96},
}
#: a run over a period solves one sixth of it, the rest follows from the symmetry: the rotor angles come in whole sixths
SIXTH = 6
#: the mesh sizes of the presets are written for a motor of this outer diameter
PRESET_OD_MM = 40.0
MAX_CELLS = 3_000_000          # what the browser is measured to draw fluently


def problem(field: str, code: str, text: str, **args: Any) -> Dict[str, Any]:
    """Why a run cannot start: ``text`` in plain English for a caller, ``code`` and ``args`` for the page, which says it in its own language."""
    return {"field": field, "code": code, "text": text, "args": args}


class SettingsError(ValueError):
    """``problems``: one per wrong value, see :func:`problem`."""

    def __init__(self, problems: List[Dict[str, Any]]):
        super().__init__("; ".join(p["text"] for p in problems))
        self.problems = problems


def _env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def threads() -> int:
    """How many processors a run may use."""
    return max(1, int(_env("MOTRES_FIELD3D_THREADS", 2)))


def side_by_side(solve_type: str) -> int:
    """How many processes of a run compute at the same time.  Over a period the rotor positions are shared out among them, one thread each; that needs a fork, which
    Windows has not.  Any other run is one process with all the threads."""
    return threads() if solve_type in ("period", "coupled") and hasattr(os, "fork") else 1


def limits(solve_type: str = "period") -> Dict[str, float]:
    """``memory_gb``: what a run may hold.  ``process_gb``: what each of its processes may ask for; the kernel refuses more there and then.

    How the sum comes about.  A control group for a whole run is not to be had inside a container, so every process is limited by itself and the limits are made to
    add up: ``process_gb`` = ``memory_gb`` / (processes side by side + 1), the one more being the process that started the others and waits with the mesh in its memory:
    3 x 8 GB of 24 with two processes.  The mesher is a process too, but there is none any more when the others begin (``Operation._ask``); before that there are the
    two of them, and in a run that needs no others for all its time: 2 x 12 GB.  So the processes of a run never hold more than ``memory_gb`` together, whatever happens in
    them.  And there is one run at a time on the server (``jobs.ONE_AT_A_TIME``), so this is what all 3-D runs take.

    ``MOTRES_FIELD3D_MAX_PROCESS_GB`` can lower the share of a process and never raise it."""
    asked = _env("MOTRES_FIELD3D_MAX_GB", 24.0)
    gb = min(20.0, asked) if solve_type == "coupled" and math.isfinite(asked) and asked > 0 else (20.0 if solve_type == "coupled" else asked)
    share = math.floor(100.0 * gb / (side_by_side(solve_type) + 1)) / 100.0
    process = _env("MOTRES_FIELD3D_MAX_PROCESS_GB", share)
    if solve_type == "coupled" and (not math.isfinite(process) or process <= 0):
        process = share
    return {"cells": MAX_CELLS, "memory_gb": gb, "process_gb": min(share, process), "hours": _env("MOTRES_FIELD3D_MAX_HOURS", 24.0)}


def _round(v: float) -> float:
    step = 0.05 if v < 2 else 0.5
    return round(max(step, round(v / step) * step), 3)


#: from one slab to the next along the shaft, inside the stack, over the end turns and in the air above them
GROWTH = 2.0


def lowest_order(slots: float, poles: float) -> int:
    """The longest wave round the machine that its winding can have, in waves per turn: the slowest to fade in the air around."""
    return max(math.gcd(int(slots), int(poles) // 2), 1)


def presets(od_mm: float, gap_mm: float, slots: float = 0, poles: float = 0) -> Dict[str, Dict[str, Any]]:
    """The two presets for this motor: sizes follow the outer diameter, and no edge on the faces of the air gap is longer than the gap is high.  The air above the end
    turns reaches as far as the longest wave of the winding needs: a wave of order t fades as exp(-t z / r)."""
    f = max(float(od_mm), 1.0) / PRESET_OD_MM
    out = {}
    for name, p in PRESETS.items():
        q = dict(p)
        for k in ("h_gap_mm", "h_solid_mm", "h_end_mm", "h_stack_mm", "h_winding_mm"):
            q[k] = _round(p[k] * f)
        if gap_mm > 0:
            q["h_gap_mm"] = min(q["h_gap_mm"], round(max(0.02, gap_mm), 3))
        if slots and poles:
            q["air_axial"] = max(RULES["air_axial"][1], round(p["air_axial"] / lowest_order(slots, poles), 2))
        out[name] = q
    return out


def validate(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """Settings with the right types, or :class:`SettingsError` naming every wrong one.  Nothing is corrected in silence."""
    out: Dict[str, Any] = {}
    bad: List[Dict[str, Any]] = []
    for k, allowed in CHOICES.items():
        v = raw.get(k)
        v = int(v) if k == "element_order" and isinstance(v, (int, float, str)) and str(v).strip() in ("1", "2") else v
        if v not in allowed:
            bad.append(problem(k, "choice", "%s: %r is not one of %s" % (k, v, ", ".join(map(str, allowed)))))
        out[k] = v
    for k, (kind, lo, hi) in RULES.items():
        v = raw.get(k, LATER.get(k))
        try:
            f = float(v) if not isinstance(v, bool) and v not in (None, "") else float("nan")
        except (TypeError, ValueError):
            f = float("nan")
        if not math.isfinite(f):
            bad.append(problem(k, "number", "%s: a number is missing" % k))
        elif f < lo or f > hi:
            bad.append(problem(k, "outside", "%s = %g is outside what the solver takes (%g to %g)" % (k, f, lo, hi), value=f, low=lo, high=hi))
        elif kind == "int" and f != int(f):
            bad.append(problem(k, "whole", "%s must be a whole number" % k))
        out[k] = int(f) if kind == "int" and math.isfinite(f) else f
    out["nonlinear"] = raw.get("nonlinear") is not False
    if out.get("solve_type") == "coupled":
        if out.get("n_angles") != 48:
            bad.append(problem("n_angles", "coupled_angles", "coupled passes use 48 angles before the 96-angle final pass"))
        nested = raw.get("coupled", {})
        if not isinstance(nested, Mapping):
            bad.append(problem("coupled", "object", "coupled settings must be an object"))
            nested = {}
        for key in nested.keys() - {"solve_to", "max_passes", "tol_k", "damping", "thermal_settings", "limits", "bearings"}:
            bad.append(problem("coupled." + str(key), "unknown", "unknown coupled setting %s" % key))
        solve_to = nested.get("solve_to", "steady")
        if solve_to not in ("steady", "continuous"):
            bad.append(problem("coupled.solve_to", "choice", "solve_to must be steady or continuous"))
        values = {}
        for key, default, low, high in (("max_passes", 8, 1, 30), ("tol_k", 2.0, 0.01, 20.0), ("damping", 0.5, 0.01, 1.0)):
            try:
                supplied = nested.get(key, default)
                value = float(supplied) if not isinstance(supplied, bool) else float("nan")
            except (TypeError, ValueError):
                value = float("nan")
            if not math.isfinite(value) or not low <= value <= high or (key == "max_passes" and value != int(value)):
                bad.append(problem("coupled." + key, "outside", "%s must be between %s and %s" % (key, low, high)))
            values[key] = int(value) if key == "max_passes" and math.isfinite(value) else value
        thermal = nested.get("thermal_settings")
        if "thermal_settings" in nested and not isinstance(thermal, Mapping):
            bad.append(problem("coupled.thermal_settings", "object", "thermal_settings must be an object"))
        out["coupled"] = {"solve_to": solve_to, **values}
        if isinstance(thermal, Mapping):
            out["coupled"]["thermal_settings"] = dict(thermal)
        bearings = nested.get("bearings")
        if "bearings" in nested and not isinstance(bearings, Mapping):
            bad.append(problem("coupled.bearings", "object", "bearings must be an object"))
        if isinstance(bearings, Mapping):
            out["coupled"]["bearings"] = dict(bearings)
        if "limits" in nested:
            limits = nested["limits"]
            if not isinstance(limits, Mapping):
                bad.append(problem("coupled.limits", "object", "limits must be an object"))
            else:
                for key in limits.keys() - {"winding_continuous_c", "winding_peak_c", "magnet_c", "application", "origin"}:
                    bad.append(problem("coupled.limits." + str(key), "unknown", "unknown limit %s" % key))
                out["coupled"]["limits"] = dict(limits)
    if not bad and out["solve_type"] == "period" and out["n_angles"] % SIXTH:
        bad.append(problem("n_angles", "multiple", "%d rotor angles: a multiple of %d is needed" % (out["n_angles"], SIXTH), value=out["n_angles"], of=SIXTH))
    if not bad and out["h_gap_mm"] > out["h_solid_mm"]:
        bad.append(problem("h_gap_mm", "gap_coarser", "the mesh in the gap is coarser than in the iron"))
    if bad:
        raise SettingsError(bad)
    return out


#: rotor angles a period without current needs at least: with 24 the 13th harmonic of the voltage looks like the 11th
IDLE_ANGLES = 48


def passes(n_angles: int) -> Tuple[int, int]:
    """Rotor positions really solved for ``n_angles`` in a period, without current and with it: those of one sixth.  Without current only the voltage is asked
    for, and every second one is enough as long as ``IDLE_ANGLES`` of a period stay."""
    n = int(n_angles) // SIXTH
    return n // 2 if n % 2 == 0 and int(n_angles) >= 2 * IDLE_ANGLES else n, n


def preset_of(s: Mapping[str, Any], of: Mapping[str, Mapping[str, Any]]) -> str:
    """"quick", "final" or "custom"; which question is asked (solve type, angle) does not make a preset a custom one."""
    for name, p in of.items():
        if all(k in ("solve_type", "theta_deg", "nonlinear", "max_iter", "coil_model") or s.get(k) == v for k, v in p.items()):
            return name
    return "custom"


# ── how large, how long ──

#: Finished runs measured on 28 Dec 2026 or before, of 40 mm motors unless said.  Every figure stands in the record named in ``from``; ``None`` = nobody measured it.
#: Prisms: seconds of the point with current, from the start of the process to the files, without measuring the d axis; without current about two thirds of it.
#: Turning: a run over a period with two processes, 48 rotor positions in Quick and 96 in Final; all rounds of the magnets' loss of remanence are inside.  The runs of
#: 27 Dec stand on the finer meshes that the presets had until then.
#: engine, cells, unknowns, seconds for the first angle, seconds for a further one (it starts from the one before), GB, threads
MEASURED: List[Dict[str, Any]] = [
    {"engine": "prisms", "cells": 97426, "unknowns": 389172, "first_s": 13.0, "next_s": None, "gb": 1.5, "threads": 2, "from": "job s3x-494, 27 Dec 2026, 40 mm, Quick"},
    {"engine": "prisms", "cells": 208539, "unknowns": 833510, "first_s": 25.9, "next_s": None, "gb": 2.7, "threads": 2, "from": "job s3x-494, 27 Dec 2026, 40 mm, Final"},
    {"engine": "prisms", "cells": 91420, "unknowns": 365232, "first_s": 16.7, "next_s": None, "gb": 1.4, "threads": 2, "from": "job s3x-494, 27 Dec 2026, 200 mm, Quick"},
    {"engine": "prisms", "cells": 140930, "unknowns": 563176, "first_s": 28.9, "next_s": None, "gb": 1.9, "threads": 2, "from": "job s3x-494, 27 Dec 2026, 200 mm, Final"},
    {"engine": "turning", "cells": 98182, "unknowns": 392140, "first_s": 44.3, "next_s": 1.4, "gb": 3.9, "threads": 2, "from": "job s3x-490, 27 Dec 2026, 40 mm, Quick"},
    {"engine": "turning", "cells": 98182, "unknowns": 392140, "first_s": 95.4, "next_s": 2.9, "gb": 3.6, "threads": 2, "from": "job s3x-421, 27 Dec 2026, 40 mm, Quick, busy server"},
    {"engine": "turning", "cells": 213571, "unknowns": 853570, "first_s": 206.2, "next_s": 4.1, "gb": 8.5, "threads": 2, "from": "job s3x-491, 27 Dec 2026, 40 mm, Final"},
    {"engine": "turning", "cells": 213571, "unknowns": 853570, "first_s": 269.8, "next_s": 5.9, "gb": 7.9, "threads": 2, "from": "job s3x-422, 27 Dec 2026, 40 mm, Final, busy server"},
    {"engine": "turning", "cells": 92148, "unknowns": 368088, "first_s": 57.5, "next_s": 1.6, "gb": 3.8, "threads": 2, "from": "job s3x-492, 27 Dec 2026, 200 mm, Quick"},
    {"engine": "turning", "cells": 144092, "unknowns": 575756, "first_s": 172.4, "next_s": 3.3, "gb": 6.3, "threads": 2, "from": "job s3x-493, 27 Dec 2026, 200 mm, Final"},
    {"engine": "turning", "cells": 79717, "unknowns": 318406, "first_s": 116.7, "next_s": 2.6, "gb": 3.6, "threads": 2, "from": "job s3x-861, 28 Dec 2026, 40 mm, Final, busy server"},
    {"engine": "turning", "cells": 48204, "unknowns": 192492, "first_s": 80.1, "next_s": 2.6, "gb": 2.4, "threads": 2, "from": "job s3x-866, 28 Dec 2026, 200 mm, Quick, busy server"},
    {"engine": "turning", "cells": 48204, "unknowns": 192492, "first_s": 101.0, "next_s": 2.0, "gb": 2.7, "threads": 2, "from": "job s3x-864, 28 Dec 2026, 200 mm, Final, busy server"},
    {"engine": "potential", "cells": 77166, "unknowns": 15232, "first_s": 218.1, "next_s": None, "gb": None, "threads": None, "from": "stored solve of 20 Aug 2026"},
    {"engine": "potential", "cells": 107000, "unknowns": 152000, "first_s": 660.0, "next_s": None, "gb": None, "threads": None, "from": "static3d/viewer.py, COST_BASIS medium"},
    {"engine": "potential", "cells": 309750, "unknowns": 430418, "first_s": 3650.0, "next_s": None, "gb": 7.55, "threads": 2, "from": "job s3x-4, 26 Dec 2026"},
    {"engine": "potential", "cells": 302160, "unknowns": 54145, "first_s": 202.1, "next_s": None, "gb": 3.66, "threads": 2, "from": "job s3ui-api1, 26 Dec 2026"},
    {"engine": "edges", "cells": 164475, "unknowns": 198834, "first_s": 781.9, "next_s": 315.6, "gb": None, "threads": 1, "from": "config/end_effect_3d.json, stage_b"},
    {"engine": "edges", "cells": 132930, "unknowns": 162718, "first_s": 831.4, "next_s": None, "gb": 1.87, "threads": 2, "from": "job s3ui-api4, 26 Dec 2026"},
]
#: the solvers on extruded prisms: one rotor position, and the machine over a period
PRISMS = ("prisms", "turning")
#: time grows with this power of the unknowns: from the 660 s and the 3 650 s above (two machines, so a guide and not a law)
TIME_POWER = 1.64
#: assumed, not measured: slightly more than proportional, as the factors of a sparse matrix grow
MEMORY_POWER = 1.1
#: what the largest process of a run asks for, against the mean of what its processes hold.  Measured with four side by side (80 mm, Final, 27 Dec 2026): the largest
#: held 1.2 times the mean, and had asked for 1.2 times what it held; the limit of a process counts what was asked for
LARGEST = 1.5


#: weights fitted to 16 meshes of 40, 80 and 200 mm motors (26 Dec 2026): corners of the drawing, iron, band of the air gap, air around; within 10 % on all of them.  With
#: the presets of 28 Dec four of five estimates lie between 0.92 and 1.11 of what was made, all but two of 325 between 0.83 and 1.5 (job s3x-859)
TRI_FIT = (60.2, 2.12, 2.68, 51.5)
#: what the care for thin iron adds per slot and pole, times ``n_thin`` and the root of (size in the iron / size in the gap): 186 meshes of 95 sheets (job s3x-534, 27 Dec
#: 2026); four of five estimates lie between 0.74 and 1.35 of what was made, for how many thin places a sheet has is not known before it is meshed
THIN_FIT = 45.0


def _scaled(rows: Sequence[Mapping[str, Any]], key: str, unknowns: int, power: float) -> float:
    """A measured figure carried over to this many unknowns: the mean (of the logarithms) over the runs of up to twice or half the size, else the nearest run.
    One run alone would make a finer mesh look cheaper as soon as another run, made on a busier server, comes nearest."""
    far = [abs(math.log(max(unknowns, 1) / float(r["unknowns"]))) for r in rows]
    near = [r for r, d in zip(rows, far) if d <= math.log(2.0)] or [rows[far.index(min(far))]]
    return math.exp(sum(math.log(float(r[key])) + power * math.log(max(unknowns, 1) / float(r["unknowns"])) for r in near) / len(near))


def triangles(machine: Mapping[str, float], s: Mapping[str, Any]) -> int:
    """Triangles of the solved sector, from the wished sizes: area over size squared, with the sizes as ``motor_mesh.build_section_mesh_2d`` grades them
    (the gap size within 0.3 mm of the gap, from there growing evenly to the size of the far air)."""
    f = float(machine["sector_deg"]) / 360.0
    ro, rm = float(machine["od_mm"]) / 2.0, float(machine["gap_radius_mm"])
    a, b, c, d = TRI_FIT
    hg, hs, box = float(s["h_gap_mm"]), float(s["h_solid_mm"]), 1.0 + float(s["air_radial"])
    far, around = max(box * ro / 6.0, hs), 2.0 * math.pi * rm * f
    growth = max((far - hg) / (max(2.5, 6.0 * hs) - 0.3), 1e-3)
    band = around * float(machine.get("gap_mm") or 0.0) / hg ** 2 + 2.0 * around * (0.3 / hg ** 2 + max(0.0, 1.0 / hg - 1.0 / max(hs, hg)) / growth)
    iron, air = math.pi * ro * ro * f / hs ** 2, math.pi * (box ** 2 - 1.0) * ro * ro * f / far ** 2
    spots = (machine["slots"] + machine["poles"]) * f
    return int(a * spots + b * iron + c * band + d * air + THIN_FIT * float(s.get("n_thin") or 0) * spots * math.sqrt(hs / hg))


def machine_of(geo: Mapping[str, Any]) -> Dict[str, float]:
    """The few lengths the estimate and the presets need, straight from the geometry in work."""
    slots, poles = int(float(geo.get("num_slots") or 0)), int(float(geo.get("num_poles") or 0))
    if slots < 1 or poles < 2:
        raise ValueError("the geometry has no slots or no poles")
    gap = float(geo.get("air_gap") or 0.0)
    ro = float(geo.get("stator_outer_radius") or float(geo.get("stator_diameter") or 0.0) / 2.0)
    ri = float(geo.get("stator_inner_radius") or 0.0)
    n = math.gcd(slots, poles)
    return {"od_mm": 2.0 * ro, "gap_mm": gap, "gap_radius_mm": ri - gap / 2.0 if ri > gap else 0.6 * ro, "slots": slots, "poles": poles, "sectors": n,
            "sector_deg": 360.0 / n, "stack_mm": float(geo.get("motor_length") or 0.0), **_end_turns(geo)}


def _end_turns(geo: Mapping[str, Any]) -> Dict[str, float]:
    """How far the straight legs and the whole end turn stand above the iron, by the rule the coil is drawn with (``strip_coil.strip_coil_from_geo``);
    empty when the geometry does not say it."""
    from motor_ai_sim.coil_build import coil_parameters
    from motor_ai_sim.winding import strip_gap_mm, wire_split_from_geo
    try:
        g = dict(geo)
        coil, wide, side_by_side = coil_parameters(g), float(g["wire_width"]), int(wire_split_from_geo(g))
        inner = float(g["tooth_width"]) / 2.0 + float(g.get("insulation_thickness") or 0.0) + float(g.get("wire_spacing_x") or 0.0) / 2.0
        leg = float(coil["coil_straight_extra"]) / 2.0
        high = leg + min(float(coil["wire_beng_r"]), inner) + side_by_side * wide + (side_by_side - 1) * float(strip_gap_mm(g))
    except (KeyError, TypeError, ValueError):
        return {}
    return {"leg_mm": leg, "end_mm": high} if 0.0 <= leg < high < math.inf else {}


def _slabs(length: float, first: float, largest: float, growth: float) -> Tuple[int, float]:
    """How many slabs fill ``length`` and how thick the last one is: counted as ``wound_machine._grow`` makes them."""
    steps, h, got = [], first, 0.0
    while got < length * (1.0 - 1e-9) and len(steps) < 400:
        steps.append(h)
        got, h = got + h, min(h * growth, largest)
    if len(steps) > 1 and length - (got - steps[-1]) < 0.35 * steps[-1]:
        got -= steps.pop()
    return (len(steps), steps[-1] * length / got) if steps else (1, first)


def layers(s: Mapping[str, Any], machine: Mapping[str, float], engine: str) -> int:
    """Levels along the shaft.  The prism solver grades them itself from the sizes, and they are counted here as ``wound_machine.shaft_levels`` does it."""
    if engine in PRISMS:
        he, hw, ro, half = float(s["h_end_mm"]), float(s["h_winding_mm"]), float(machine["od_mm"]) / 2.0, float(machine["stack_mm"]) / 2.0
        high = float(machine.get("end_mm") or 0.2 * ro)                                       # not known: a fifth of the radius, between the small and the large motors
        leg, h = min(float(machine.get("leg_mm") or 0.0), high), he
        n = _slabs(half, he, float(s["h_stack_mm"]), GROWTH)[0]
        for part in ([leg, high - leg] if leg > 0.3 * he else [high]):
            k, last = _slabs(part, min(h, part), hw, GROWTH)
            n, h = n + k, min(GROWTH * last, hw)
        n += _slabs(float(s["air_axial"]) * ro, GROWTH * h, math.inf, GROWTH)[0]
    else:
        n = int(s["layers_stack"]) + int(s["layers_end"]) + int(s["layers_air"])
    return n * (2 if s["symmetry"] == "sector" else 1)


def estimate(machine: Mapping[str, float], s: Mapping[str, Any], engine: str, own: Iterable[Mapping[str, Any]] = ()) -> Dict[str, Any]:
    """Cells, unknowns, seconds and GB of a run that has not started, scaled from the measured ones of the same solver."""
    tri = triangles(machine, s)
    prisms = tri * layers(s, machine, engine)
    tet = engine not in PRISMS
    cells = prisms * (3 if tet else 1)
    per_cell = {"prisms": (0.55, 4.0), "turning": (0.55, 4.0), "edges": (1.21, 1.21), "potential": (0.20, 1.40)}[engine][int(s["element_order"]) - 1]
    unknowns = int(cells * per_cell)
    rows = [r for r in own if r.get("engine") == engine and r.get("unknowns") and r.get("first_s")] or [r for r in MEASURED if r["engine"] == engine]
    states = sum(passes(s["n_angles"])) if s["solve_type"] == "period" else 1
    if s["solve_type"] == "coupled":
        states = (sum(passes(48)) * int((s.get("coupled") or {}).get("max_passes", 8))
                  + sum(passes(96)))
    out: Dict[str, Any] = {"cells": cells, "unknowns": unknowns, "states": states, "seconds": None, "memory_gb": None, "basis": None, "memory_basis": None}
    if rows:
        near = min(rows, key=lambda r: abs(math.log(max(unknowns, 1) / float(r["unknowns"]))))
        first = _scaled(rows, "first_s", unknowns, TIME_POWER)
        # a run at one angle says nothing about the next one: the ratio of the nearest run over several angles, else as long as the first
        pair = [r for r in rows + MEASURED if r["engine"] == engine and r.get("next_s")]
        ratio = float(pair[0]["next_s"]) / float(pair[0]["first_s"]) if pair else 1.0
        ratio = float(near["next_s"]) / float(near["first_s"]) if near.get("next_s") else ratio
        out["seconds"] = round(first * (1.0 + ratio * (states - 1)))
        out["basis"] = {"from": near.get("from"), "cells": near.get("cells"), "seconds": near.get("first_s"), "gb": near.get("gb"), "threads": near.get("threads")}
        # the nearest run may have no measured memory while another one of the same solver has
        heavy = [r for r in rows if r.get("gb")] or [r for r in MEASURED if r["engine"] == engine and r.get("gb")]
        if heavy:
            # each process side by side holds factors of its own, and the one that started them the mesh: a run with more of them needs as much more
            many = lambda n: int(n or 1) + 1 if engine == "turning" and int(n or 1) > 1 else 1                                                                  # noqa: E731
            one, n = _scaled([{**r, "one": float(r["gb"]) / many(r.get("threads"))} for r in heavy], "one", unknowns, MEMORY_POWER), many(side_by_side(s["solve_type"]))
            out["memory_gb"], out["process_gb"] = round(max(0.7, n * one), 1), round(max(0.7 / n, LARGEST * one), 1)
            out["memory_basis"] = min(heavy, key=lambda r: abs(math.log(max(unknowns, 1) / float(r["unknowns"])))).get("from")
    return out


def too_large(est: Mapping[str, Any], lim: Optional[Mapping[str, float]] = None) -> List[Dict[str, Any]]:
    lim = lim or limits()
    bad = []
    if est.get("cells") and est["cells"] > lim["cells"]:
        bad.append(problem("cells", "cells", "about %.1f million cells; the limit is %.1f million" % (est["cells"] / 1e6, lim["cells"] / 1e6),
                           value=round(est["cells"] / 1e6, 1), limit=round(lim["cells"] / 1e6, 1)))
    if est.get("memory_gb") and est["memory_gb"] > lim["memory_gb"]:
        bad.append(problem("memory", "memory", "about %.0f GB of memory; the limit is %.0f GB" % (est["memory_gb"], lim["memory_gb"]),
                           value=round(est["memory_gb"]), limit=round(lim["memory_gb"])))
    elif est.get("process_gb") and est["process_gb"] > lim.get("process_gb", math.inf):
        bad.append(problem("memory", "process", "about %.1f GB for the largest process of the run; each of them may have %.1f GB, its share of %.0f GB for all"
                           % (est["process_gb"], lim["process_gb"], lim["memory_gb"]), value=est["process_gb"], limit=round(lim["process_gb"], 1), memory=round(lim["memory_gb"])))
    if est.get("seconds") and est["seconds"] > lim["hours"] * 3600:
        bad.append(problem("time", "time", "about %.0f hours; the limit is %.0f hours" % (est["seconds"] / 3600, lim["hours"]), value=round(est["seconds"] / 3600), limit=round(lim["hours"])))
    return bad
