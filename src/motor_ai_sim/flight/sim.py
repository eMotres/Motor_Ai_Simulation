"""The flight run: rigid body + rotors + pack + controller, fixed step.

State: position x, velocity v (world), attitude R (matrix), body rate W, per rotor speed omega and motor torque Q (first-order
current-loop lag).  Total angular momentum H = J W + sum J_r s_i omega_i a_i; with  J_r omega_i' = Q_i - Qp_i  the body equation is
    J W' = sum r_i x (T_i a_i) - sum s_i Q_i a_i - W x H
(the propeller drag torque cancels: it goes to the air, not to the airframe).  RK4 on the vector part, the attitude is advanced by the
exponential map of the mean stage rate (R stays a rotation to machine precision).  The controller and the pack voltage are held over
one step (zero-order hold, like a real flight controller).  Reproducible: no randomness; the run file carries the step and a hash of
the inputs."""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, List, Mapping, Optional

import numpy as np

from motor_ai_sim.flight import control as ctl
from motor_ai_sim.flight import mission as ms
from motor_ai_sim.flight.models import (RPM2RAD, AxialPropeller, CatalogPropeller, FlightError, LinearMotor, Pack, PowerLawPropeller, S1Motor)
from motor_ai_sim.flight.rotation import expm_so3, hat, orthonormal_error, reorthonormalise

MODEL_VERSION = "flight-2"
MAX_STEPS = 400_000                 # a batch job (minutes of CPU)
#: the API worker's share: measured on us1 2026-12-01, 0.4-0.5 ms per step (1 cpu, container) -> 40 000 steps ~ 20 s
API_MAX_STEPS = 40_000
NOTE = ("Estimate: rigid body + propeller curves (static, or axial inflow for a propeller with a blade geometry) + the stored motor map; no edgewise "
        "blade-element solution, no flight test.")
FRAME_KEYS = ("mass_kg", "inertia_kgm2", "arm_m", "drag_area_m2", "rotor_inertia_kgm2")


# ------------------------------------------------------------------ inputs
def _num(d: Mapping[str, Any], key: str, where: str, lo=None, hi=None, default=None) -> float:
    v = d.get(key, default)
    if v is None:
        raise FlightError("%s.%s is required" % (where, key))
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise FlightError("%s.%s must be a number" % (where, key))
    if not math.isfinite(f) or (lo is not None and f < lo) or (hi is not None and f > hi):
        raise FlightError("%s.%s out of range" % (where, key))
    return f


def layout(name: str, arm_m: float, n: Optional[int] = None) -> List[Dict[str, Any]]:
    """Rotor list: pos (body, m), axis (body), spin (+1 / -1: sense of the motor torque on the propeller)."""
    if name in ("quad_x", "quad"):
        n = 4
    elif name == "hex":
        n = 6
    elif name == "octo":
        n = 8
    else:
        raise FlightError("frame.layout %r unknown (quad_x | hex | octo, or give frame.rotors)" % name)
    out = []
    for i in range(n):
        ang = math.pi / n + 2.0 * math.pi * i / n if name == "quad_x" else 2.0 * math.pi * i / n
        out.append({"pos": [arm_m * math.cos(ang), arm_m * math.sin(ang), 0.0], "axis": [0.0, 0.0, 1.0], "spin": 1.0 if i % 2 == 0 else -1.0})
    return out


def normalise_vehicle(veh: Any) -> Dict[str, Any]:
    if not isinstance(veh, dict):
        raise FlightError("vehicle must be an object")
    fr = veh.get("frame")
    if not isinstance(fr, dict):
        raise FlightError("vehicle.frame is required")
    src = dict(veh.get("frame_source") or {})
    for k in FRAME_KEYS:
        src.setdefault(k, "placeholder")
        if src[k] not in ("placeholder", "measured", "cad"):
            raise FlightError("frame_source.%s must be placeholder | measured | cad" % k)
    return {**veh, "frame_source": src}


def _inertia(fr: Mapping[str, Any]) -> np.ndarray:
    v = fr.get("inertia_kgm2")
    try:
        a = np.array(v, dtype=float)
    except (TypeError, ValueError):
        raise FlightError("frame.inertia_kgm2 must be 3 numbers or a 3x3 matrix")
    j = np.diag(a) if a.shape == (3,) else a
    if j.shape != (3, 3) or not np.all(np.isfinite(j)) or np.linalg.eigvalsh((j + j.T) / 2).min() <= 0:
        raise FlightError("frame.inertia_kgm2 must be 3 positive numbers or a positive-definite 3x3 matrix")
    return (j + j.T) / 2


def _spec_hash(veh, mis) -> str:
    return hashlib.sha256(json.dumps([veh, mis], sort_keys=True, default=str).encode()).hexdigest()[:16]


def build_vehicle(veh_in: Any) -> Dict[str, Any]:
    veh = normalise_vehicle(veh_in)
    fr, env = veh["frame"], veh.get("environment") or {}
    from motor_ai_sim import propeller as pp
    try:
        rho = pp.air_density(temp_c=float(env.get("temp_c", 15.0)), altitude_m=float(env.get("altitude_m", 0.0)))
    except ValueError as exc:
        raise FlightError(str(exc))
    rotors = fr.get("rotors") or layout(str(fr.get("layout") or "quad_x"), _num(fr, "arm_m", "frame", lo=1e-3))
    for ro in rotors:
        if not all(k in ro for k in ("pos", "axis", "spin")):
            raise FlightError("frame.rotors[*] need pos, axis, spin")
        ax = np.asarray(ro["axis"], dtype=float)
        ro["axis"] = list(ax / np.linalg.norm(ax))
    pack = Pack(veh.get("battery") or {})
    mass = _num(fr, "mass_kg", "frame", lo=1e-3) + pack.n["mass_kg"]
    J = _inertia(fr)
    # propeller
    pr = veh.get("propeller") or {}
    if pr.get("kind") == "power_law":
        prop = PowerLawPropeller(_num(pr, "diameter_m", "propeller", lo=1e-3), _num(pr, "ct", "propeller", lo=1e-9), _num(pr, "cp", "propeller", lo=1e-9),
                                 rho, _num(pr, "rpm_max", "propeller", lo=1.0))
    else:
        if not (pr.get("id") or isinstance(pr.get("vector"), dict)):
            raise FlightError("vehicle.propeller needs an id of the propeller module, an own-family vector, or kind power_law")
        env_t = float(env.get("temp_c", 15.0))
        prop = None
        if pr.get("axial", True):                            # a propeller with a blade geometry flies in axial inflow (propeller_axial); the others stay static
            from motor_ai_sim import propeller_axial as pa
            try:
                like = pr["vector"] if isinstance(pr.get("vector"), dict) else str(pr["id"])
                if pa.validity(like)["model"] == pa.MODEL_BEMT:
                    prop = AxialPropeller(like, rho, env_t, pr.get("rpm_max"))
            except pa.AxialError as exc:
                raise FlightError("propeller: %s" % exc)
        if prop is None:
            if not pr.get("id"):
                raise FlightError("vehicle.propeller: an own-family vector needs axial inflow (a blade geometry)")
            prop = CatalogPropeller(str(pr["id"]), rho, pr.get("rpm_max"))
    # motor
    mo = veh.get("motor") or {}
    kind = str(mo.get("kind") or "s1")
    if kind == "linear":
        motor = LinearMotor(_num(mo, "kt_Nm_A", "motor", lo=1e-6), _num(mo, "r_ohm", "motor", lo=1e-6), _num(mo, "i_max_A", "motor", lo=0.1),
                            _num(mo, "rpm_max", "motor", lo=1.0))
    elif kind in ("s1", "s1_raw"):
        from motor_ai_sim import propeller_s1 as s1
        if kind == "s1_raw":
            raw = mo.get("model")
        else:
            try:
                raw = s1.load_model(str(mo.get("die") or ""), str(mo.get("config") or ""))
            except s1.S1ModelNotFound as exc:
                raise FlightError(str(exc))
        motor = S1Motor(raw, ambient_c=float(env.get("temp_c", 15.0)), v_ref=mo.get("v_ref"))
    else:
        raise FlightError("motor.kind %r unknown (s1 | linear)" % kind)
    n_rot = len(rotors)
    j_r = _num(fr, "rotor_inertia_kgm2", "frame", lo=1e-9)
    gains = {**ctl.default_gains(mass, np.diag(J)), **{k: float(v) for k, v in (veh.get("controller") or {}).get("gains", {}).items()}}
    c = veh.get("controller") or {}
    drive = {"i_bw_hz": _num(c, "i_bw_hz", "controller", lo=1.0, default=1000.0),
             "speed_gain_Nm_per_rad_s": _num(c, "speed_gain_Nm_per_rad_s", "controller", lo=1e-9, default=None) if "speed_gain_Nm_per_rad_s" in c else None,
             "brake_fraction": _num(c, "brake_fraction", "controller", lo=0.0, hi=1.0, default=1.0),
             "avionics_W": _num(c, "avionics_W", "controller", lo=0.0, default=5.0),
             "min_collective_frac": _num(c, "min_collective_frac", "controller", lo=0.0, hi=1.0, default=0.3),
             "pos_force_cap_frac": _num(c, "pos_force_cap_frac", "controller", lo=0.0, hi=5.0, default=0.5)}
    if drive["speed_gain_Nm_per_rad_s"] is None:                # a bandwidth of ~ 50 Hz for the rotor speed loop
        drive["speed_gain_Nm_per_rad_s"] = j_r * 2.0 * math.pi * 50.0
    return {"veh": veh, "rho": rho, "rotors": rotors, "pack": pack, "mass": mass, "J": J, "prop": prop, "motor": motor, "j_r": j_r,
            "gains": gains, "drive": drive, "n": n_rot}


# ------------------------------------------------------------------ dynamics
def _deriv(y, R, v_bus, V, dt_unused, q_motor):
    """y = [x(3) v(3) W(3) omega(n)]; ``q_motor`` = the motor torque per rotor held over the step (the current-loop lag is advanced
    exactly outside the RK stages: tau is far below the step).  Returns dy/dt and the per-rotor details."""
    n = V["n"]
    x, v, W = y[0:3], y[3:6], y[6:9]
    om = y[9:9 + n]
    prop, motor, rot, j_r, tau = V["prop"], V["motor"], V["rotors"], V["j_r"], V["tau"]
    va = V["inflow"](v, R) if prop.inflow_modelled else [0.0] * n
    thrust = np.array([prop.thrust(o, a) for o, a in zip(om, va)])
    qp = np.array([prop.torque(o, a) for o, a in zip(om, va)])
    qmax_values = [motor.max_torque(o, v_bus) for o in om]
    if any(q is None for q in qmax_values):
        raise FlightError("motor speed is not reached at this bus voltage")
    qmax = np.array(qmax_values)
    qlo = -V["drive"]["brake_fraction"] * qmax
    q_eff = np.minimum(np.maximum(q_motor, qlo), qmax)
    f_body = sum(thrust[i] * V["axes"][i] for i in range(n))
    drag = -0.5 * V["rho"] * V["cda"] * np.linalg.norm(v) * v
    a = np.array([0.0, 0.0, -ctl.G0]) + (R @ f_body + drag) / V["mass"]
    h = V["J"] @ W + sum(j_r * V["spins"][i] * om[i] * V["axes"][i] for i in range(n))
    m = sum(np.cross(V["pos"][i], thrust[i] * V["axes"][i]) - V["spins"][i] * q_eff[i] * V["axes"][i] for i in range(n))
    wd = V["Jinv"] @ (m - np.cross(W, h))
    omd = (q_eff - qp) / j_r
    return np.concatenate([v, a, wd, omd]), {"thrust": thrust, "qp": qp, "qmax": qmax, "q_eff": q_eff}


def _prepare(V):
    V = dict(V)
    V["tau"] = 1.0 / (2.0 * math.pi * V["drive"]["i_bw_hz"])
    V["axes"] = [np.asarray(r["axis"], dtype=float) for r in V["rotors"]]
    V["pos"] = [np.asarray(r["pos"], dtype=float) for r in V["rotors"]]
    V["spins"] = [float(r["spin"]) for r in V["rotors"]]
    V["Jinv"] = np.linalg.inv(V["J"])
    V["cda"] = float(V["veh"]["frame"].get("drag_area_m2", 0.0))
    axes = V["axes"]
    V["inflow"] = lambda v, R: [max(float(v @ (R @ a)), 0.0) for a in axes]          # climb speed along the thrust axis; a descent is clamped (not modelled)
    return V


def hover_trim(V) -> Dict[str, float]:
    t = V["mass"] * ctl.G0 / V["n"]
    om = V["prop"].omega_for_thrust(t)
    return {"thrust_N": t, "omega_rad_s": om, "rpm": om / RPM2RAD, "torque_Nm": V["prop"].torque(om)}


class FlightStopped(Exception):
    """The run was stopped from outside (a batch run cancelled in the queue)."""


def mission_steps(mis_in: Any) -> int:
    """Number of fixed steps a mission asks for (the same arithmetic as ``simulate``); refuses a bad step or duration."""
    if not isinstance(mis_in, dict):
        raise FlightError("mission must be an object")
    dt = _num(mis_in, "dt_s", "mission", lo=1e-4, hi=0.02, default=0.002)
    dur = _num(mis_in, "duration_s", "mission", lo=dt, hi=3600.0)
    return int(round(dur / dt))


def simulate(veh_in: Any, mis_in: Any, *, log_points: int = 400, max_steps: int = MAX_STEPS,
             progress: Optional[Any] = None, should_stop: Optional[Any] = None) -> Dict[str, Any]:
    V = _prepare(build_vehicle(veh_in))
    if not isinstance(mis_in, dict):
        raise FlightError("mission must be an object")
    dt = _num(mis_in, "dt_s", "mission", lo=1e-4, hi=0.02, default=0.002)
    dur = _num(mis_in, "duration_s", "mission", lo=dt, hi=3600.0)
    n_steps = int(round(dur / dt))
    if n_steps > max_steps:
        raise FlightError("mission: %d steps exceed the limit %d (raise dt_s or shorten the flight)" % (n_steps, max_steps))
    ref_fn = ms.build(mis_in.get("trajectory") or {})
    ini = mis_in.get("initial") or {}
    n, pack, prop, motor = V["n"], V["pack"], V["prop"], V["motor"]
    trim = hover_trim(V)
    x = np.array(ini.get("position", ref_fn(0.0)["x"]), dtype=float)
    v = np.array(ini.get("velocity", [0.0, 0.0, 0.0]), dtype=float)
    W = np.array(ini.get("body_rate_rad_s", [0.0, 0.0, 0.0]), dtype=float)
    ax = np.array(ini.get("tilt_axis", [1.0, 0.0, 0.0]), dtype=float)
    R = expm_so3(math.radians(float(ini.get("tilt_deg", 0.0))) * ax / np.linalg.norm(ax))
    om = np.full(n, trim["omega_rad_s"])
    Qm = np.array([prop.torque(o) for o in om])
    y = np.concatenate([x, v, W, om])
    pack.soc0 = float(V["veh"]["battery"].get("soc0", 1.0))
    p_prev = 0.0
    A = ctl.allocation_matrix(V["rotors"], trim["torque_Nm"] / trim["thrust_N"])
    t_max = prop.thrust(prop.rpm_max * RPM2RAD) if prop.rpm_max else float("inf")
    kw = V["drive"]["speed_gain_Nm_per_rad_s"]
    series: Dict[str, List[Any]] = {k: [] for k in ("t", "psi", "pos_err_m", "x", "rpm", "I_phase_A", "P_elec_W", "Q_Nm", "torque_margin", "V_bus", "I_bus_A", "soc", "tilt_deg")}
    every = max(1, n_steps // max(1, log_points))
    stat = {"sat_alloc_steps": 0, "sat_torque_steps": 0, "max_psi": 0.0, "pos_sq": 0.0, "pos_max": 0.0, "v_min": 1e9, "i_phase_max": 0.0,
            "i_bus_max": 0.0, "ext_steps": 0, "speed_unreached_steps": 0, "descent_steps": 0, "edgewise_steps": 0, "i_phase_ext_max": 0.0, "e_draw_J": 0.0, "pack_fail_t": None, "orth_max": 0.0, "rotor_sat_steps": [0] * n}
    st_pack = pack.state(0.0)
    for k in range(n_steps + 1):
        t = k * dt
        ref = ref_fn(t)
        x, v, W = y[0:3], y[3:6], y[6:9]
        om = y[9:9 + n]
        u = ctl.control(t, x, v, R, W, ref, V["mass"], V["J"], V["gains"], f_min=V["drive"]["min_collective_frac"] * V["mass"] * ctl.G0,
                      pos_force_cap_frac=V["drive"]["pos_force_cap_frac"])
        thr, sat_a = ctl.allocate(np.concatenate([[u["f"]], u["M"]]), A, t_max)
        va_raw = [float(v @ (R @ a)) for a in V["axes"]]
        va = V["inflow"](v, R) if prop.inflow_modelled else [0.0] * n
        if prop.inflow_modelled:
            stat["descent_steps"] += 1 if min(va_raw) < -0.5 else 0
            om_ref = max(float(np.max(om)), 1e-6)
            v_perp = max(float(np.linalg.norm(v - (v @ (R @ a)) * (R @ a))) for a in V["axes"])
            stat["edgewise_steps"] += 1 if v_perp / (om_ref * prop.D / 2.0) > 0.1 else 0
        om_cmd = np.array([min(prop.omega_for_thrust(tt, a), prop.rpm_max * RPM2RAD if prop.rpm_max else 1e9) for tt, a in zip(thr, va)])
        v_bus = st_pack["V_V"] if st_pack["ok"] else pack.v_open(pack.soc())
        speed_unreached = [bool(isinstance(motor, S1Motor) and
                                motor._scaled_rpm(float(command), v_bus) > motor.rpm_max + 1e-9)
                           for command in om_cmd]
        qp = np.array([prop.torque(o, a) for o, a in zip(om, va)])
        cmd_q = qp + kw * (om_cmd - om)
        # electrical side of this step (held over the step)
        qmax_values = [motor.max_torque(o, v_bus) for o in om]
        if any(q is None for q in qmax_values):
            raise FlightError("motor speed is not reached at this bus voltage")
        qmax = np.array(qmax_values)
        el = [motor.electrical(om[i], float(np.clip(Qm[i], -qmax[i], qmax[i])), v_bus) for i in range(n)]
        if any(e["P_elec_W"] is None for e in el):
            raise FlightError("motor operating point unavailable: %s" %
                              next(e.get("reason") or "loss_data" for e in el if e["P_elec_W"] is None))
        p_el = sum(e["P_elec_W"] for e in el) + V["drive"]["avionics_W"]
        st_pack = pack.state(p_el)
        if not st_pack["ok"] and stat["pack_fail_t"] is None:
            stat["pack_fail_t"] = t
        i_bus = st_pack["I_bus_A"] or 0.0
        # statistics
        pos_err = float(np.linalg.norm(x - ref["x"]))
        stat["max_psi"] = max(stat["max_psi"], u["psi"])
        stat["pos_sq"] += pos_err ** 2
        stat["pos_max"] = max(stat["pos_max"], pos_err)
        stat["v_min"] = min(stat["v_min"], v_bus)
        stat["speed_unreached_steps"] += 1 if any(speed_unreached) else 0
        stat["ext_steps"] += 1 if any(speed_unreached) or any(e.get("extrapolated") for e in el) else 0
        stat["i_phase_max"] = max([stat["i_phase_max"]] + [e["I_phase_A"] for e in el if not e.get("extrapolated") and e["I_phase_A"] is not None])
        stat["i_phase_ext_max"] = max([stat["i_phase_ext_max"]] + [e["I_phase_A"] for e in el if e.get("extrapolated") and e["I_phase_A"] is not None])
        stat["i_bus_max"] = max(stat["i_bus_max"], i_bus)
        stat["e_draw_J"] += (st_pack["P_draw_W"] if st_pack["ok"] else p_el) * dt
        stat["sat_alloc_steps"] += 1 if sat_a else 0
        lim = [cmd_q[i] > qmax[i] * 0.999 for i in range(n)]
        stat["sat_torque_steps"] += 1 if any(lim) else 0
        for i in range(n):
            stat["rotor_sat_steps"][i] += 1 if lim[i] else 0
        if k % every == 0 or k == n_steps:
            series["t"].append(t)
            series["psi"].append(u["psi"])
            series["pos_err_m"].append(pos_err)
            series["x"].append(x.tolist())
            series["rpm"].append((om / RPM2RAD).tolist())
            series["I_phase_A"].append([None if speed_unreached[i] else e["I_phase_A"] for i, e in enumerate(el)])
            series["P_elec_W"].append([None if speed_unreached[i] else e["P_elec_W"] for i, e in enumerate(el)])
            series["Q_Nm"].append(Qm.tolist())
            series["torque_margin"].append([1.0 - float(Qm[i]) / qmax[i] if qmax[i] > 0 else 0.0 for i in range(n)])
            series["V_bus"].append(v_bus)
            series["I_bus_A"].append(i_bus)
            series["soc"].append(pack.soc())
            series["tilt_deg"].append(math.degrees(math.acos(max(-1.0, min(1.0, float((R @ ctl.E3)[2]))))))
        if k == n_steps:
            break
        if k % 500 == 0:
            if should_stop is not None and should_stop():
                raise FlightStopped()
            if progress is not None:
                progress(k, n_steps)
        # RK4
        pack.energy_J += (st_pack["P_draw_W"] if st_pack["ok"] else p_el) * dt
        qlo_s = -V["drive"]["brake_fraction"] * qmax
        q_cmd = np.minimum(np.maximum(cmd_q, qlo_s), qmax)
        q0 = np.minimum(np.maximum(Qm, qlo_s), qmax)
        e_dt = math.exp(-dt / V["tau"])
        q_bar = q_cmd + (q0 - q_cmd) * (V["tau"] / dt) * (1.0 - e_dt)
        Qm = q_cmd + (q0 - q_cmd) * e_dt
        k1, _ = _deriv(y, R, v_bus, V, dt, q_bar)
        R2 = R @ expm_so3(0.5 * dt * y[6:9])
        y2 = y + 0.5 * dt * k1
        k2, _ = _deriv(y2, R2, v_bus, V, dt, q_bar)
        R3 = R @ expm_so3(0.5 * dt * y2[6:9])
        y3 = y + 0.5 * dt * k2
        k3, _ = _deriv(y3, R3, v_bus, V, dt, q_bar)
        R4 = R @ expm_so3(dt * y3[6:9])
        y4 = y + dt * k3
        k4, _ = _deriv(y4, R4, v_bus, V, dt, q_bar)
        wm = (y[6:9] + 2 * y2[6:9] + 2 * y3[6:9] + y4[6:9]) / 6.0
        R = R @ expm_so3(dt * wm)
        y = y + dt / 6.0 * (k1 + 2 * k2 + 2 * k3 + k4)
        y[9:9 + n] = np.maximum(y[9:9 + n], 0.0)
        stat["orth_max"] = max(stat["orth_max"], orthonormal_error(R))
        if k % 2000 == 1999:
            R = reorthonormalise(R)
    steps = n_steps + 1
    p_mean = stat["e_draw_J"] / (steps * dt)
    usable_J = V["pack"].n["E_usable_Wh"] * 3600.0
    warnings = ["static propeller data: thrust and torque are static curves, no axial-inflow term (a climb and forward flight are estimates)"] \
        if not prop.inflow_modelled else []
    if prop.inflow_modelled:
        warnings.append("propeller in AXIAL inflow only (blade-element model): no edgewise flow, no descent into the wake")
        if stat["edgewise_steps"]:
            warnings.append("the vehicle moved sideways fast enough for edgewise flow (advance ratio above 0.1) in %d step(s): not modelled" % stat["edgewise_steps"])
        if stat["descent_steps"]:
            warnings.append("descent through the rotor in %d step(s): the inflow was taken as zero (not modelled)" % stat["descent_steps"])
        if getattr(prop, "beyond_validated_calls", 0):
            warnings.append("advance ratio above the validated range (%.2f) in %d call(s)" % (prop.j_max_validated, prop.beyond_validated_calls))
        if getattr(prop, "invalid_nodes", 0):
            warnings.append("%d node(s) of the propeller table are outside the blade-element model's basis" % prop.invalid_nodes)
    ph = [k for k in FRAME_KEYS if V["veh"]["frame_source"][k] == "placeholder"]
    if ph:
        warnings.append("placeholder frame inputs (not data): " + ", ".join(ph))
    if not motor.summary().get("voltage_limit_modelled", True):
        warnings.append("motor voltage limit not modelled (no v_ref for the S1 map)")
    if motor.summary().get("angle_unverified"):
        warnings.append("it is not known whether these motor points use the best current angle")
    if motor.summary().get("estimate"):
        warnings.append("motor model is an estimate (%s), not a stored S1 model" % motor.summary()["estimate"])
    if stat["ext_steps"]:
        warnings.append("the motor map was outside its computed region in %d step(s)" % stat["ext_steps"])
    if stat["speed_unreached_steps"]:
        checked_angle = (isinstance(motor, S1Motor) and motor.m.get("psi_map")
                         and not motor.m.get("angle_unverified")
                         and (motor.m.get("voltage") or {}).get("m")
                         and (motor.m.get("voltage") or {}).get("v_dc_grid")
                         and motor.v_ref)
        wording = ("above the best-angle voltage limit" if checked_angle
                   else "beyond the available motor map speed")
        warnings.append("the requested motor speed was %s in %d step(s)" % (wording, stat["speed_unreached_steps"]))
    if stat["pack_fail_t"] is not None:
        warnings.append("the pack could not deliver the requested power from t = %.3f s" % stat["pack_fail_t"])
    summary = {
        "max_attitude_error_psi": stat["max_psi"], "pos_err_rms_m": math.sqrt(stat["pos_sq"] / steps), "pos_err_max_m": stat["pos_max"],
        "final_attitude_error_psi": series["psi"][-1], "final_pos_err_m": series["pos_err_m"][-1],
        "min_bus_voltage_V": stat["v_min"], "peak_phase_current_A": stat["i_phase_max"], "peak_phase_current_extrapolated_A": stat["i_phase_ext_max"] or None, "peak_bus_current_A": stat["i_bus_max"],
        "allocation_saturated_steps": stat["sat_alloc_steps"], "torque_limited_steps": stat["sat_torque_steps"],
        "torque_limited_steps_per_rotor": stat["rotor_sat_steps"], "axial_descent_steps": stat["descent_steps"], "edgewise_steps": stat["edgewise_steps"], "map_extrapolated_steps": stat["ext_steps"], "speed_unreached_steps": stat["speed_unreached_steps"], "energy_Wh": stat["e_draw_J"] / 3600.0, "mean_power_W": p_mean,
        "flight_time_at_mean_power_min": usable_J / p_mean / 60.0 if p_mean > 0 else None,
        "soc_end": pack.soc(), "orthonormality_max": stat["orth_max"], "hover_trim": trim}
    return {"schema": "flight-run-1", "model": MODEL_VERSION, "note": NOTE, "dt_s": dt, "steps": n_steps, "integrator": "RK4, fixed step, attitude by exponential map",
            "input_hash": _spec_hash(V["veh"], mis_in), "controller": {"kind": "geometric SE(3) (Lee-Leok-McClamroch 2010)", "gains": V["gains"],
            "feedforward": "desired angular velocity and acceleration taken as zero"}, "motor": motor.summary(), "propeller": prop.summary(),
            "pack": {k: V["pack"].n[k] for k in ("S", "Ah", "E_nominal_Wh", "mass_kg", "R_pack_ohm")}, "mass_kg": V["mass"],
            "frame_source": V["veh"]["frame_source"], "inputs_placeholder": ph, "warnings": warnings, "summary": summary, "series": series}
