"""Logic behind ``/api/propellers/design/*`` (stage P2 of docs/PROPELLER_MODULE_PLAN_2026-11-15.md): the routes are thin wrappers.

Everything here works on a plain design vector (``propeller_design``).  Drafts are JSON files in the CALLER'S workspace
(``workspace.root() / propeller_designs``), never in the shared catalog.  Nothing here writes anywhere else.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from motor_ai_sim import propeller as pp
from motor_ai_sim import propeller_airfoil as af
from motor_ai_sim import propeller_bemt as pb
from motor_ai_sim import propeller_design as pd
from motor_ai_sim import workspace

DRAFT_SCHEMA = "propeller-draft-1"
DRAFT_DIR = "propeller_designs"
NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")
MAX_SWEEP_POINTS = 25
MAX_DRAFTS = 200
MAX_VECTOR_KEYS = 64
MAX_KEY_LEN = 64


class ApiProblem(Exception):
    """Carries an HTTP status and a detail the route turns into an HTTPException."""

    def __init__(self, status: int, detail: Any):
        super().__init__(str(detail))
        self.status, self.detail = status, detail


def _design(polar_source: Any = None, compressibility: Any = None) -> pd.Design:
    """The family design; ``polar_source`` (None = the file's, default flat plate) selects the section polar and ``compressibility``
    (None = off, ``"prandtl_glauert"``) the opt-in lift correction, for this request only."""
    d = pd.load_design()
    if polar_source is not None:
        if not isinstance(polar_source, str):
            raise ApiProblem(422, "polar_source must be one of %s" % list(pd.POLAR_CHOICES))
        try:
            d = pd.with_polar_source(d, polar_source)
        except pd.DesignError as exc:
            raise ApiProblem(422, str(exc))
    if compressibility is not None:
        if not isinstance(compressibility, str):
            raise ApiProblem(422, "compressibility must be a model name or null")
        try:
            d = pd.with_compressibility(d, compressibility)
        except pd.DesignError as exc:
            raise ApiProblem(422, str(exc))
    return d


#: figure of merit the motor check gives a propeller that is not designed yet: a poor one, so the air it counts on is the least there is
CHECK_FIGURE_OF_MERIT = 0.5


def _hover_air(shaft_W: float, diameter_in: Any, factor: Optional[float]) -> tuple:
    """(air speed at the motor, factor) in the slipstream of a hovering propeller that takes ``shaft_W``: momentum theory with
    ``CHECK_FIGURE_OF_MERIT``, times the slipstream factor of the S1 rating (the motor's own, else the default position)."""
    from motor_ai_sim import propeller as pp
    f, _ = pp.position_factor(None, factor)
    area = math.pi * (float(diameter_in) * 0.0254) ** 2 / 4.0
    v_i = (CHECK_FIGURE_OF_MERIT * max(shaft_W, 0.0) / (2.0 * pp.RHO_ISA * area)) ** (1.0 / 3.0)       # P FM = 2 rho A v_i^3
    return f * 2.0 * v_i, f


def _operating(d: pd.Design, op: str, rpm: Any, power_W: Any, flight: bool, diameter_in: Any = None, v_inf: Any = 0.0) -> tuple:
    """Opt-in operating point (rpm and / or shaft power, owner 2026-11-22) and its motor check.  Returns (design, motor_check):
    the check is the motor's S1 continuous torque at that rpm.  Air over the housing: the flight speed in flight (no slipstream
    credit); in hover the slipstream of the propeller being designed (``diameter_in``, ``_hover_air``), as in the S1 rating of the
    same motor.  A point the motor cannot hold is refused (422); no S1 model = ``unchecked`` (the run says so)."""
    if rpm is None and power_W is None:
        return d, None
    if op not in d.operating_points:
        raise ApiProblem(422, "unknown operating point %r; known: %s" % (op, sorted(d.operating_points)))
    try:
        d = pd.with_operating_point(d, op, rpm, power_W)
    except pd.DesignError as exc:
        raise ApiProblem(422, str(exc))
    o = d.operating_points[op]
    from motor_ai_sim import propeller_s1 as s1
    air = float(o.flight_speed_ms) if (flight and o.flight_speed_ms) else 0.0
    try:
        m = s1.load_model(o.die, o.config)
    except s1.S1ModelNotFound:
        return d, {"status": "unchecked", "reason": "no S1 model of %s %s on this server" % (o.die, o.config)}
    except s1.S1Error as exc:
        return d, {"status": "unchecked", "reason": str(exc)}
    basis = "flight speed over the housing, no slipstream credit" if air else "still air, no slipstream credit"
    if not flight and isinstance(diameter_in, (int, float)) and not isinstance(diameter_in, bool) and 1.0 <= diameter_in <= 1000.0:
        # review 2026-12-24: still air refused hover points the S1 rating of the same motor allows (40 mm motor, 9,000 rpm: 0 N*m)
        air, f = _hover_air(o.torque_limit_Nm * o.rated_rpm_ref * math.pi / 30.0, diameter_in, s1.model_slipstream(m)[1])
        basis = "own slipstream in hover, figure of merit %g, slipstream factor %g" % (CHECK_FIGURE_OF_MERIT, f)
        if isinstance(v_inf, (int, float)) and not isinstance(v_inf, bool) and math.isfinite(v_inf) and v_inf > air:
            air, basis = float(v_inf), "flight speed over the housing, no slipstream credit"
    env = s1.continuous_torque(m, o.rated_rpm_ref, air)
    mc = {"status": "ok" if o.torque_limit_Nm <= env["torque_Nm"] else "exceeds", "rpm": o.rated_rpm_ref,
          "torque_needed_Nm": o.torque_limit_Nm, "torque_continuous_Nm": env["torque_Nm"], "air_speed_ms": air,
          "air_basis": basis,
          "stops": env["stops"], "model": "S1 %s %s" % (o.die, o.config)}
    if mc["status"] == "exceeds":
        raise ApiProblem(422, {"message": "the motor cannot hold %.3f N*m continuously at %.0f rpm (S1: %.3f N*m)"
                               % (o.torque_limit_Nm, o.rated_rpm_ref, env["torque_Nm"]), "motor_check": mc})
    return d, mc


def _clean_vector(vec: Any) -> Dict[str, Any]:
    if not isinstance(vec, dict):
        raise ApiProblem(422, "vector must be an object of design variables")
    out: Dict[str, Any] = {}
    if len(vec) > MAX_VECTOR_KEYS:                        # review 2026-11-24 (10c): bounded input
        raise ApiProblem(422, "at most %d design variables" % MAX_VECTOR_KEYS)
    for k, v in vec.items():
        if not isinstance(k, str) or len(k) > MAX_KEY_LEN:
            raise ApiProblem(422, "variable names must be strings of at most %d characters" % MAX_KEY_LEN)
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise ApiProblem(422, "variable %r must be a number or a string" % k)
        if isinstance(v, str) and len(v) > MAX_KEY_LEN:
            raise ApiProblem(422, "variable %r: text values have at most %d characters" % (k, MAX_KEY_LEN))
        if k in ("diameter_in", "blades") and isinstance(v, str):   # review 2026-11-24 (10b): a number, not a text
            raise ApiProblem(422, "%s must be a number" % k)
        if isinstance(v, float) and not math.isfinite(v):
            raise ApiProblem(422, "variable %r must be finite" % k)
        out[k] = v
    return out


def family(diameter_in: float = 10, blades: int = 2) -> Dict[str, Any]:
    d = _design()
    if not pd.in_family(d, diameter_in):
        raise ApiProblem(422, "diameter_in must be one of %s" % pd.family_diameters(d))
    if blades not in d.blades_options:
        raise ApiProblem(422, "blades must be one of %s" % d.blades_options)
    seed = pd.seed_vector(d, diameter_in, blades)
    return {
        "id": d.id, "banner": pd.BANNER, "diameters_in": pd.family_diameters(d), "blades_options": d.blades_options,
        "scaling_rule": d.raw["scaling_rule"],
        "operating_points": {n: {"die": o.die, "config": o.config, "torque_limit_Nm": o.torque_limit_Nm, "rated_rpm_ref": o.rated_rpm_ref,
                                 "rpm_search_max": o.rpm_search_max, "motor_radius_mm": o.motor_radius_mm, "source": o.source}
                             for n, o in d.operating_points.items()},
        "tip_mach_limit": {"value": d.tip_mach_limit, "confirmed": bool(d.raw["tip_mach_limit"].get("confirmed_by")),
                           "source": d.raw["tip_mach_limit"]["source"]},
        "manufacturing": {"process": d.manufacturing.process, "unset": d.manufacturing.unset(), "unconfirmed": d.manufacturing.unconfirmed(),
                          "limits": {n: {"value": l.value, "unit": l.unit, "source": l.source, "confirmed": l.confirmed}
                                     for n, l in d.manufacturing.limits.items()}},
        "inputs_unconfirmed": d.inputs_unconfirmed(),
        "polar_source": pd.polar_source(d), "polar_sources": list(pd.POLAR_CHOICES),
        "control_r_over_R": list(d.control), "seed": seed, "variables": pd.variables_table(d, seed),
    }


def check(vec: Any) -> Dict[str, Any]:
    d = _design()
    v = _clean_vector(vec)
    viol = pd.check_candidate(d, v)
    return {"valid": not viol, "violations": viol}


def geometry(vec: Any) -> Dict[str, Any]:
    """The candidate as a propeller-2 dict plus the per-zone manufacturing report (what the page draws)."""
    d = _design()
    v = _clean_vector(vec)
    viol = pd.check_candidate(d, v)
    if viol:
        raise ApiProblem(422, {"message": "invalid candidate", "violations": viol})
    raw = pd.candidate_to_propeller2(d, v)
    zones = []
    R_mm = float(v["diameter_in"]) * 25.4 / 2.0
    for z in ("root", "mid", "tip"):
        a, b = d.raw["zones"][z]
        sts = [s for s in raw["blade"]["stations"] if a <= s["r_mm"] / R_mm < b]
        if not sts:
            continue
        s = sts[len(sts) // 2]
        e = af.generated(v["airfoil_" + z]) if str(v["airfoil_" + z]).startswith("naca4-") else af.get_airfoil(v["airfoil_" + z])
        ms = af.manufactured_section(e.x, e.yu, e.yl, s["chord_mm"], d.manufacturing)
        zones.append({"zone": z, "airfoil": v["airfoil_" + z], "station_r_mm": s["r_mm"], "chord_mm": s["chord_mm"],
                      "t_c_ideal": ms.ideal.t_c, "t_c_manufactured": ms.made.t_c,
                      "te_thickness_mm": ms.made.te_gap_c * s["chord_mm"], "le_radius_mm": ms.made.le_radius_c * s["chord_mm"],
                      "active_limits": list(ms.active), "flags": list(ms.flags)})
    return {"propeller": raw, "zones": zones, "banner": pd.BANNER,
            "outline": [{"r_mm": s["r_mm"], "chord_mm": s["chord_mm"], "twist_deg": s["twist_deg"]} for s in raw["blade"]["stations"]]}


def evaluate(vec: Any, op: str, v_inf: float = 0.0, polar_source: Any = None, flight: Any = False,
             compressibility: Any = None, rpm: Any = None, power_W: Any = None) -> Dict[str, Any]:
    """One candidate: static (``v_inf`` 0), at ``v_inf``, or ``flight=True`` = at the rated rpm (or the opt-in ``rpm`` / ``power_W``)
    and the point's flight speed."""
    d = _design(polar_source, compressibility)
    if not isinstance(flight, bool):
        raise ApiProblem(422, "flight must be true or false")
    v = _clean_vector(vec)
    d, mc = _operating(d, op, rpm, power_W, flight, v.get("diameter_in"), v_inf)
    if op not in d.operating_points:
        raise ApiProblem(422, "unknown operating point %r; known: %s" % (op, sorted(d.operating_points)))
    if not (isinstance(v_inf, (int, float)) and math.isfinite(v_inf) and 0.0 <= v_inf <= 60.0):
        raise ApiProblem(422, "v_inf must be a number between 0 and 60 m/s")
    viol = pd.check_candidate(d, v)
    if viol:
        raise ApiProblem(422, {"message": "invalid candidate", "violations": viol})
    try:
        rec = pd.evaluate_candidate(d, v, op, flight=True) if flight else pd.evaluate_candidate(d, v, op, v_inf=float(v_inf))
    except pd.DesignError as exc:
        raise ApiProblem(422, str(exc))
    return {**rec, "motor_check": mc} if mc is not None else rec


def sweep(vec: Any, op: str, variable: str, values: Optional[List[Any]] = None, lo: Optional[float] = None,
          hi: Optional[float] = None, n: int = 7, polar_source: Any = None) -> Dict[str, Any]:
    """Evaluate the candidate with ONE variable changed: explicit ``values`` or ``n`` points from ``lo`` to ``hi`` (numeric variables)."""
    d = _design(polar_source)
    v = _clean_vector(vec)
    if variable not in pd.variable_names(d):
        raise ApiProblem(422, "unknown variable %r" % variable)
    if values is None:
        if not isinstance(v.get(variable), (int, float)):
            raise ApiProblem(422, "give explicit values for the non-numeric variable %r" % variable)
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)   # review 2026-11-24 (10b)
        if not (num(lo) and num(hi)) or not (isinstance(n, int) and 2 <= n <= MAX_SWEEP_POINTS) or not hi > lo:
            raise ApiProblem(422, "give lo < hi and 2 <= n <= %d" % MAX_SWEEP_POINTS)
        values = [lo + (hi - lo) * i / (n - 1) for i in range(n)]
    if not isinstance(values, list) or not (1 <= len(values) <= MAX_SWEEP_POINTS):
        raise ApiProblem(422, "values must be a list of 1 to %d entries" % MAX_SWEEP_POINTS)
    if op not in d.operating_points:
        raise ApiProblem(422, "unknown operating point %r; known: %s" % (op, sorted(d.operating_points)))
    rows = []
    for val in values:
        w = dict(v)
        w[variable] = val
        w = _clean_vector(w)
        viol = pd.check_candidate(d, w)
        if viol:
            rows.append({"value": val, "valid": False, "violations": viol})
            continue
        try:
            r = pd.evaluate_candidate(d, w, op)
        except pd.DesignError as exc:
            rows.append({"value": val, "valid": False, "violations": [{"rule": "evaluation", "name": variable, "value": str(exc), "limit": None}]})
            continue
        rows.append({"value": val, "valid": True, "objectives": r["objectives"], "constraints": r["constraints"], "constraints_met": r["constraints_met"],
                     "rpm": r["operating"]["rpm"], "thrust_N": r["thrust_N"], "torque_Nm": r["torque_Nm"], "shaft_power_W": r["shaft_power_W"],
                     "tip_mach": r["tip_mach"], "flags": r["flags"], "design_id": r["design_id"]})
    return {"variable": variable, "operating_point": op, "rows": rows, "banner": pd.BANNER}


def curve(vec: Any, op: str, n: int = 11, v_inf: float = 0.0, polar_source: Any = None) -> Dict[str, Any]:
    """Thrust, torque and power against rpm for the candidate (0.4 to 1.3 x the motor's stored rated rpm), with the motor torque limit."""
    from motor_ai_sim import propeller_inflow as pi
    d = _design(polar_source)
    v = _clean_vector(vec)
    if op not in d.operating_points:
        raise ApiProblem(422, "unknown operating point %r; known: %s" % (op, sorted(d.operating_points)))
    if not (isinstance(n, int) and not isinstance(n, bool) and 3 <= n <= 21):
        raise ApiProblem(422, "n must be an integer between 3 and 21")
    if not (isinstance(v_inf, (int, float)) and math.isfinite(v_inf) and 0.0 <= v_inf <= 60.0):
        raise ApiProblem(422, "v_inf must be a number between 0 and 60 m/s")
    viol = pd.check_candidate(d, v)
    if viol:
        raise ApiProblem(422, {"message": "invalid candidate", "violations": viol})
    o = d.operating_points[op]
    prop = pd.build_propeller(d, v)
    air = d.raw["air"]
    rows = []
    for i in range(n):
        rpm = o.rated_rpm_ref * (0.4 + 0.9 * i / (n - 1))
        f = pi.get_model("bemt-1").evaluate(pi.InflowRequest(propeller=prop, rpm=rpm, rho=float(air["rho_kg_m3"]), v_inf_ms=float(v_inf),
                                                              r_min_m=0.0, r_max_m=o.motor_radius_mm / 1000.0, air_temp_c=float(air["temp_c"])))
        tm = pd._tip_mach(prop.blade.tip_radius_m, rpm, float(air["temp_c"]))
        if v_inf:                                        # review 2026-11-24 (3e): helical tip speed with oncoming air
            tm = math.hypot(tm, float(v_inf) / pb.sound_speed(float(air["temp_c"])))
        rows.append({"rpm": rpm, "thrust_N": f.thrust_N, "torque_Nm": f.torque_Nm, "shaft_power_W": f.shaft_power_W,
                     "air_speed_ms": f.air_speed_ms, "tip_mach": tm, "flags": list(f.flags),   # 3e: the model's flags per row
                     # follow-up: elements without a momentum solution carry an uninduced estimate that reads HIGH - say it per row
                     "uninduced_elements": sum(int(x.split(":")[1]) for x in f.flags if x.startswith("uninduced_estimate:"))})
    return {"operating_point": op, "torque_limit_Nm": o.torque_limit_Nm, "rated_rpm_ref": o.rated_rpm_ref, "rows": rows,
            "tip_mach_limit": d.tip_mach_limit, "banner": pd.BANNER}


def optimize(vec: Any, op: str, pop: Any = 12, generations: Any = 6, seed: Any = 1, objectives: Any = None, free: Any = None,
             enforce_tip_mach: Any = True, tip_mach_limit: Any = None,
             structure_material: Any = None, min_safety_factor: Any = None, polar_source: Any = None, flight: Any = False,
             chord_max_step: Any = None, compressibility: Any = None, rpm: Any = None, power_W: Any = None) -> Dict[str, Any]:
    """Two-objective optimisation from the given design (diameter and blade count stay).  Synchronous and capped (pop x (generations + 1) <= 200);
    every evaluation is appended to ``<workspace>/propeller_designs/_runs/<run_id>.jsonl``."""
    from motor_ai_sim import propeller_optimize as po
    d = _design(polar_source, compressibility)
    v = _clean_vector(vec)
    if not isinstance(pop, int) or isinstance(pop, bool) or not isinstance(generations, int) or isinstance(generations, bool) \
            or not isinstance(seed, int) or isinstance(seed, bool):
        raise ApiProblem(422, "pop, generations and seed must be integers")
    if not 0 <= seed < 2 ** 32:                           # review 2026-11-24 (10b): the random generator takes no negative seed
        raise ApiProblem(422, "seed must be between 0 and 2^32 - 1")
    if objectives is not None and not (isinstance(objectives, list) and all(isinstance(o, str) for o in objectives)):
        raise ApiProblem(422, "objectives must be a list of names")
    if free is not None and not (isinstance(free, list) and all(isinstance(g, str) for g in free)):
        raise ApiProblem(422, "free must be a list of group names")
    if not isinstance(enforce_tip_mach, bool):
        raise ApiProblem(422, "enforce_tip_mach must be true or false")
    if tip_mach_limit is not None and (isinstance(tip_mach_limit, bool) or not isinstance(tip_mach_limit, (int, float))):
        raise ApiProblem(422, "tip_mach_limit must be a number")
    if structure_material is not None and not isinstance(structure_material, str):
        raise ApiProblem(422, "structure_material must be a material name")
    if min_safety_factor is not None and (isinstance(min_safety_factor, bool) or not isinstance(min_safety_factor, (int, float))):
        raise ApiProblem(422, "min_safety_factor must be a number")
    if not isinstance(flight, bool):
        raise ApiProblem(422, "flight must be true or false")
    d, mc = _operating(d, op, rpm, power_W, flight, v.get("diameter_in"))
    kw: Dict[str, Any] = {"pop": pop, "generations": generations, "seed": seed, "enforce_tip_mach": enforce_tip_mach,
                          "tip_mach_limit": tip_mach_limit, "store_dir": _draft_dir() / "_runs"}
    if objectives is not None:
        kw["objectives"] = objectives
    if free is not None:
        kw["free"] = free
    if structure_material is not None or min_safety_factor is not None:
        kw.update(structure_material=structure_material, min_safety_factor=min_safety_factor)
    if flight:
        kw["flight"] = True
    if chord_max_step is not None:
        if isinstance(chord_max_step, bool) or not isinstance(chord_max_step, (int, float)):
            raise ApiProblem(422, "chord_max_step must be a number or null")
        kw["chord_max_step"] = chord_max_step
    if mc is not None:
        kw["motor_check"] = mc
    try:
        return po.optimize(d, v, op, **kw)
    except po.OptimizeError as exc:
        raise ApiProblem(422, str(exc))
    except pd.DesignError as exc:
        raise ApiProblem(422, str(exc))


# ---------------------------------------------------------------------------
# Drafts: the caller's own workspace
# ---------------------------------------------------------------------------

def _draft_dir() -> Path:
    return Path(workspace.root()) / DRAFT_DIR


def _draft_path(name: str) -> Path:
    if not isinstance(name, str) or not NAME_RX.match(name) or name.endswith("."):
        raise ApiProblem(422, "draft name: 1-60 letters, digits, '.', '_' or '-', starting with a letter or digit")
    return _draft_dir() / (name + ".json")


def list_drafts() -> Dict[str, Any]:
    out = []
    dd = _draft_dir()
    if dd.is_dir():
        for p in sorted(dd.glob("*.json")):
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
                out.append({"name": p.stem, "saved_at": j.get("saved_at"), "operating_point": j.get("operating_point"),
                            "diameter_in": (j.get("vector") or {}).get("diameter_in"), "blades": (j.get("vector") or {}).get("blades")})
            except (OSError, ValueError):
                continue
    return {"drafts": out}


def get_draft(name: str) -> Dict[str, Any]:
    p = _draft_path(name)
    if not p.is_file():
        raise ApiProblem(404, "no draft named %r" % name)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ApiProblem(500, "draft %r is unreadable" % name)


def put_draft(name: str, vec: Any, op: str = "L12") -> Dict[str, Any]:
    """Store a draft.  Incomplete or out-of-bounds vectors ARE stored (a draft is work in progress); the answer lists the violations."""
    d = _design()
    v = _clean_vector(vec)
    if op not in d.operating_points:
        raise ApiProblem(422, "unknown operating point %r; known: %s" % (op, sorted(d.operating_points)))
    p = _draft_path(name)
    existing = list(_draft_dir().glob("*.json")) if _draft_dir().is_dir() else []
    if not p.exists() and len(existing) >= MAX_DRAFTS:
        raise ApiProblem(409, "at most %d drafts; delete one first" % MAX_DRAFTS)
    rec = {"schema": DRAFT_SCHEMA, "design_family": d.id, "name": name, "operating_point": op, "vector": v,
           "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())}
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(p)
    viol = pd.check_candidate(d, v)
    return {"saved": True, "name": name, "valid": not viol, "violations": viol}


def delete_draft(name: str) -> Dict[str, Any]:
    p = _draft_path(name)
    if not p.is_file():
        raise ApiProblem(404, "no draft named %r" % name)
    p.unlink()
    return {"deleted": True, "name": name}


# ---------------------------------------------------------------------------
# Stored optimisation runs: <workspace>/propeller_designs/_runs/<run_id>.jsonl + <run_id>.run.json
# ---------------------------------------------------------------------------

RUN_ID_RX = re.compile(r"^opt-[0-9a-f]{10}$")
MAX_RUN_RECORDS = 2000


def list_runs() -> Dict[str, Any]:
    """Every stored run that has its settings file, newest first: operating point (with the opt-in rpm / power), diameter, blades,
    counts and the best feasible value of each objective.  Read-only."""
    root = _draft_dir() / "_runs"
    runs = []
    for f in sorted(root.glob("opt-*.run.json")) if root.is_dir() else []:
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        st = j.get("settings") or {}
        runs.append({"run_id": j.get("run_id"), "created_utc": j.get("created_utc"), "operating_point": j.get("operating_point"),
                     "objectives": j.get("objectives"), "diameter_in": st.get("diameter_in"), "blades": st.get("blades"),
                     "operating": st.get("operating"), "requirements": st.get("requirements"), "not_checked": st.get("not_checked"),
                     "n_evaluations": j.get("n_evaluations"), "n_feasible": j.get("n_feasible"), "best": j.get("best"),
                     "label": j.get("label"), "source": j.get("source")})
    runs.sort(key=lambda r: str(r.get("created_utc") or ""), reverse=True)
    return {"runs": runs, "banner": pd.BANNER}


def get_run(run_id: str) -> Dict[str, Any]:
    """One stored run: its settings and every evaluation in compact form (generation, objectives, violation, feasibility, rpm,
    thrust, power, efficiency, tip Mach, vector)."""
    if not isinstance(run_id, str) or not RUN_ID_RX.match(run_id):
        raise ApiProblem(422, "run_id must look like opt-<10 hex digits>")
    root = _draft_dir() / "_runs"
    side, rec_file = root / (run_id + ".run.json"), root / (run_id + ".jsonl")
    if not side.is_file() or not rec_file.is_file():
        raise ApiProblem(404, "no stored run %s" % run_id)
    meta = json.loads(side.read_text(encoding="utf-8"))
    rows = []
    with rec_file.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh):
            if n >= MAX_RUN_RECORDS:
                break
            try:
                e = json.loads(line)
            except ValueError:
                continue
            r = e.get("record") or {}
            objs = e.get("objectives") or {}
            fl = r.get("flight") or {}
            rows.append({"index": e.get("index"), "generation": e.get("generation"), "objectives": objs, "violation": e.get("violation"),
                         "feasible": bool(r) and e.get("violation") == 0 and bool(objs) and all(v is not None for v in objs.values()),
                         "note": e.get("note"), "rpm": (r.get("operating") or {}).get("rpm"), "thrust_N": r.get("thrust_N"),
                         "shaft_power_W": r.get("shaft_power_W"), "eta": fl.get("propulsive_efficiency"), "tip_mach": r.get("tip_mach"),
                         "vector": e.get("vector")})
    return {**meta, "evaluations": rows, "banner": pd.BANNER}
