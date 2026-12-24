"""Thrust and torque of a propeller in AXIAL inflow (climb, descent-free axial flight, a wind-tunnel J sweep) — one call for consumers.

WHY
===
``propeller.thrust_N`` / ``torque_Nm`` are static (hover) only.  A consumer that flies the propeller (the Flight simulation, 2026-12-01)
needs T and Q at (rpm, axial airspeed) for any propeller id and for an own blade, and must be told which model gave the numbers and
where they are valid.  This module only CALLS existing functions; it changes none and stores nothing.

MODELS
======
* ``bemt-1`` — any propeller with a blade geometry (own-family vectors, propeller-2 catalogue entries):
  ``propeller_bemt.solve(..., v_inf=v_axial)`` with the polar the entry asks for (own vectors: mfoil tables + Prandtl-Glauert, the
  Mission choice).  Measured bias against UIUC APC 11x5.5 at about 6,000 rpm, J 0.22-0.35 (``tests/test_propeller_validation_uiuc.py``):
  CT -2 %, CP -6 %, efficiency +0.03 with the mfoil tables; static CT -1 % at blade Reynolds numbers of 50,000 to 80,000, -22 % at 23,000.
  Above J 0.35 the model is not validated (``valid`` stays true, flag ``j_above_validated``).
* ``static-coeff`` — catalogue entries with published static tests only: the static C_T, C_P at this rpm.  At an axial speed above zero
  there is NO measured basis, the thrust is overestimated, and the result says ``valid: false`` with flag
  ``static_coefficients_in_axial_flow``.

NOT MODELLED: edgewise / oblique inflow (forward flight of a multirotor), wake contraction, windmilling (v_axial < 0 is refused),
compressibility beyond the Prandtl-Glauert lift factor; the result is invalid above the tip Mach limit the caller passes.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional, Union

from motor_ai_sim import propeller as _pp

MODEL_BEMT = "bemt-1"
MODEL_STATIC = "static-coeff"
#: upper end of the J range the blade-element model was checked against a measurement (UIUC APC 11x5.5, 2026-11-24)
J_MAX_VALIDATED = 0.35
TIP_MACH_LIMIT = 0.7                  # the Mission default

PropLike = Union[str, Mapping[str, Any], _pp.Propeller]


class AxialError(ValueError):
    """Invalid input (unknown id, invalid own vector, bad rpm / speed / density)."""


def _sound_speed(temp_c: float) -> float:
    from motor_ai_sim import propeller_bemt as pb
    return pb.sound_speed(temp_c)


def resolve(prop: PropLike) -> _pp.Propeller:
    """A catalogue id, an own-family vector (dict, as the Designer and Mission use) or a ``Propeller`` -> ``Propeller``."""
    if isinstance(prop, _pp.Propeller):
        return prop
    if isinstance(prop, str):
        try:
            return _pp.get_propeller(prop)
        except _pp.PropellerNotFound as exc:
            raise AxialError("unknown propeller id %r" % prop) from exc
    if isinstance(prop, Mapping):
        from motor_ai_sim import propeller_mission as pm
        from motor_ai_sim import propeller_design as pd
        design = pm.mission_design()
        vec = dict(prop)
        bad = pd.check_candidate(design, vec)
        if bad:
            raise AxialError("invalid own propeller: " + "; ".join("%s %s" % (b["rule"], b["name"]) for b in bad))
        return pd.build_propeller(design, vec)
    raise AxialError("propeller must be an id, an own-family vector or a Propeller")


def validity(prop: PropLike) -> Dict[str, Any]:
    """Which model ``axial_point`` will use for this propeller and where its numbers hold."""
    p = resolve(prop)
    if p.bemt_ready:
        return {"id": p.id, "model": MODEL_BEMT, "axial_flow": True, "J_max_validated": J_MAX_VALIDATED, "rpm_range": None,
                "tip_mach_limit": TIP_MACH_LIMIT, "diameter_m": p.diameter_m,
                "notes": ["blade-element momentum, axial inflow only (no edgewise flow)",
                          "UIUC APC 11x5.5, J 0.22-0.35: CT -2 %, CP -6 % (mfoil tables); static CT -1 % at blade Re 50,000-80,000, -22 % at 23,000"]}
    if not p.selectable:
        raise AxialError("%s has neither a blade geometry nor usable test data" % p.id)
    return {"id": p.id, "model": MODEL_STATIC, "axial_flow": False, "J_max_validated": 0.0, "rpm_range": p.rpm_range,
            "tip_mach_limit": TIP_MACH_LIMIT, "diameter_m": p.diameter_m,
            "notes": ["published static tests only: valid at zero axial speed inside the tested rpm range",
                      "at an axial speed above zero the static coefficients overestimate thrust (valid: false)"]}


def axial_point(prop: PropLike, rpm: float, v_axial_ms: float, *, rho: float = _pp.RHO_ISA, temp_c: float = 15.0,
                tip_mach_limit: float = TIP_MACH_LIMIT) -> Dict[str, Any]:
    """Thrust [N], torque [N*m] and shaft power [W] of one propeller at ``rpm`` in an axial free stream ``v_axial_ms`` [m/s].

    Returns ``{id, model, rpm, v_axial_ms, J, thrust_N, torque_Nm, shaft_power_W, efficiency, tip_mach, valid, flags}``.
    ``valid`` is false outside the model's basis (static data in axial flow, tip Mach above the limit, extrapolated static data,
    non-positive thrust); the numbers are still returned so a caller can show them with the flag."""
    rpm = float(rpm); V = float(v_axial_ms); rho = float(rho)
    if not (rpm > 0 and math.isfinite(rpm)):
        raise AxialError("rpm must be positive")
    if not (V >= 0 and math.isfinite(V)):
        raise AxialError("v_axial_ms must be >= 0 (windmilling is out of scope)")
    if not (rho > 0 and math.isfinite(rho)):
        raise AxialError("rho must be positive")
    p = resolve(prop)
    D = p.diameter_m
    n = rpm / 60.0
    J = V / (n * D)
    tip_mach = math.hypot(math.pi * D * n, V) / _sound_speed(temp_c)
    flags = set()
    valid = True
    if p.bemt_ready:
        from motor_ai_sim import propeller_bemt as pb
        try:
            r = pb.solve(p.blade, int(p.blades), rpm, rho, V, polar=pb.polar_for(p), temp_c=temp_c)
        except pb.BemtError as exc:
            raise AxialError(str(exc)) from exc
        model = MODEL_BEMT
        T, Q, P = r.thrust_N, r.torque_Nm, r.power_W
        flags |= set(r.flags)
        if r.polar_estimated:
            flags.add("polar_estimated")
        if J > J_MAX_VALIDATED:
            flags.add("j_above_validated")
        if r.unconverged:
            valid = False
    else:
        if not p.selectable:
            raise AxialError("%s has neither a blade geometry nor usable test data" % p.id)
        model = MODEL_STATIC
        c = _pp.coefficients(p, rpm)
        T = c["ct"] * rho * n * n * D ** 4
        P = c["cp"] * rho * n ** 3 * D ** 5
        Q = P / (2.0 * math.pi * n)
        if c["extrapolated"]:
            flags.add("extrapolated_rpm"); valid = False
        if c["power_estimated"]:
            flags.add("power_estimated")
        if V > 0:
            flags.add("static_coefficients_in_axial_flow"); valid = False
    if tip_mach > tip_mach_limit:
        flags.add("tip_mach_above_limit"); valid = False
    if T <= 0:
        flags.add("no_thrust"); valid = False
    eta = (T * V / P) if (V > 0 and P > 0) else None
    return {"id": p.id, "model": model, "rpm": rpm, "v_axial_ms": V, "J": J, "thrust_N": T, "torque_Nm": Q, "shaft_power_W": P,
            "efficiency": eta, "tip_mach": tip_mach, "valid": valid, "flags": sorted(flags)}
