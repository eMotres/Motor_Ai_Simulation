"""THE LOWEST DC LINK AN OPERATING POINT NEEDS, the bridge's own loss included.

The modulation index of a record is the machine's OWN terminal voltage over
half the link.  The modulator has to make more than that.  Every leg loses the
on-state voltage of the device that conducts, and the dead time takes
``t_d * f_sw * V_dc`` out of every carrier period; both have the sign of the
leg current, so their fundamentals are in phase with it (Mohan, Undeland,
Robbins, Power Electronics, 3rd ed., section 8-5: blanking time)::

    V_ref = V_machine + V_lost           (phasors, V_lost along the current)
    V_lost = (4/pi) t_d f_sw V_dc + V_on (V_on: fundamental of the drops)

The point is inside the linear range while ``|V_ref| <= m_limit * V_dc / 2``.
Solved for ``V_dc`` this is the lowest link the point needs at its present
current and current angle.  Held against the EMPTY pack it answers the question
the bus is chosen by: does the motor still reach this point at the end of the
discharge.  Fewer turns, another connection, a strip, or a stronger battery may still reach it;
that is another operating point and is not judged here.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional

import numpy as np

#: Points over the half period of positive current.
_N = 180
#: Below this excess (relative) a link counts as enough: rounding of the
#: record's modulation index, not a missing volt.
TOL = 2e-3


def leg_need(*, v1_V: float, v_dc_V: float, lag_deg: float, i_peak_A: float,
             dead_share: float, m_limit: float,
             device_drop: Callable[[float, float], float]) -> Dict[str, Optional[float]]:
    """One leg.  ``v1_V`` is the fundamental (peak) of the leg voltage the
    machine takes, the current lags it by ``lag_deg``.  ``device_drop(i, d)``
    is the mean voltage lost on the devices over one carrier period at the leg
    current ``i > 0`` and the duty ``d`` of the switch that feeds it.
    """
    lag = math.radians(float(lag_deg))
    i_pk = abs(float(i_peak_A))
    m = float(v1_V) / (0.5 * float(v_dc_V))
    th = (np.arange(_N) + 0.5) * math.pi / _N
    duty = np.clip(0.5 * (1.0 + m * np.sin(th + lag)), 0.0, 1.0)
    drop = np.array([device_drop(float(i_pk * s), float(d))
                     for s, d in zip(np.sin(th), duty)])
    v_on = 2.0 / _N * float(np.sum(drop * np.sin(th)))
    a = 4.0 / math.pi * max(float(dead_share), 0.0)
    c, s = float(v1_V) * math.cos(lag) + v_on, float(v1_V) * math.sin(lag)
    g = 0.5 * float(m_limit)
    k = g * g - a * a
    need = ((a * c + math.sqrt(a * a * c * c + k * (c * c + s * s))) / k
            if k > 0.0 else None)
    return {"v_dc_needed_V": need, "v_lost_V": a * float(v_dc_V) + v_on,
            "m_needed": math.hypot(c + a * float(v_dc_V), s) / (0.5 * float(v_dc_V))}


def link_voltage_block(*, topo: Any, legs_spec: Dict[Any, Dict[str, float]],
                       m_by_bridge: Dict[str, float], v_dc: float, f_sw: float,
                       dead_s: float, m_lin: float, pmod: str,
                       drop_of: Callable[[int], Callable[[float, float], float]],
                       pack_v_min: Optional[float],
                       warnings: List[str]) -> Dict[str, Any]:
    """The answer of the solve, and its two visible warnings (appended)."""
    worst: Dict[str, Any] = {}
    for b in topo.bridges:
        spec = legs_spec[(b.id, b.legs[0].name)]
        three = b.kind == "three_phase_2l"
        common = dict(v1_V=m_by_bridge[b.id] * v_dc / 2.0, v_dc_V=v_dc,
                      lag_deg=spec["v_phase_deg"] - spec["i_phase_deg"],
                      i_peak_A=spec["i_peak_A"], dead_share=dead_s * f_sw,
                      device_drop=drop_of(max(int(b.devices_parallel), 1)))
        lim = m_lin if three else 1.0
        r = leg_need(m_limit=lim, **common)
        r.update({"bridge": b.id, "m_limit": lim, "m_machine": m_by_bridge[b.id],
                  "svpwm": (leg_need(m_limit=2.0 / math.sqrt(3.0), **common)["v_dc_needed_V"]
                            if three and pmod == "sine" else None)})
        if not worst or (r["v_dc_needed_V"] or math.inf) > (worst["v_dc_needed_V"] or math.inf):
            worst = r
    need = worst["v_dc_needed_V"]
    out = {
        "v_dc_needed_V": None if need is None else round(need, 1),
        "v_dc_needed_svpwm_V": None if worst["svpwm"] is None else round(worst["svpwm"], 1),
        "modulation_index_needed": round(worst["m_needed"], 4),
        "modulation_limit": round(worst["m_limit"], 4),
        "v_lost_per_leg_V": round(worst["v_lost_V"], 2),
        "bridge": worst["bridge"],
        "pack_v_min_V": None if pack_v_min is None else round(float(pack_v_min), 2),
        "reached_on_empty_pack": None,
    }
    need_f = math.inf if need is None else need
    with_sv = (f" ({worst['svpwm']:.0f} V with space-vector modulation)"
               if worst["svpwm"] is not None else "")
    lost = f"{worst['v_lost_V']:.3g} V per leg lost to dead time and on-state drop"
    if need_f > v_dc * (1.0 + TOL) and worst["m_machine"] <= worst["m_limit"]:
        warnings.append(
            f"the {v_dc:.0f} V link is too low once the bridge's own voltage "
            f"loss is counted ({lost}): this point needs {need_f:.0f} V" + with_sv)
    if pack_v_min is not None:
        ok = need_f <= float(pack_v_min) * (1.0 + TOL)
        out["reached_on_empty_pack"] = ok
        if not ok:
            warnings.append(
                f"EMPTY BATTERY: at {float(pack_v_min):.0f} V the motor does not reach "
                f"this point with its present current and angle; it needs a DC link "
                f"of {need_f:.0f} V" + with_sv + f", {lost}")
    return out
