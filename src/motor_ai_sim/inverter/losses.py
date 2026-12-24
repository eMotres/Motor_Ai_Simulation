"""Controller losses, junction temperatures and the two efficiencies.

WHAT IS COMPUTED, and on what
=============================
Everything is integrated over ONE electrical period on the modulator's own
time grid (``waveforms.ModulatorSetup.grid``) rather than quoted from a
closed-form duty-cycle integral.  The reason is the owner's topology
requirement: the same code has to answer for one three-phase bridge, for two
shifted bridges and for six independent H-bridges, and a numerical integral
over the switching functions does that without a new formula per case.

Per LEG, per fundamental period, with ``N`` devices in parallel per switch:

``conduction``       ``(1 - f_dt) * <i^2> * R_DS(on)(T_j) / N``.  With
                     synchronous rectification the leg current is ALWAYS in a
                     channel — high side or low side — so the conduction loss
                     of a leg does not depend on the duty at all; the duty only
                     decides which of the two switches carries it, and over a
                     full period the two share equally.
``third quadrant``   ``f_dt * <|i| * V_SD(|i|/N)>`` — the dead-time windows,
                     where both channels are off and the current is in a BODY
                     DIODE at ~4 V.  ``f_dt = 2 * t_d * f_sw`` (two windows per
                     carrier period).  The same fraction is taken OUT of the
                     conduction term, which is what ``(1 - f_dt)`` above is.
``switching``        ``f_sw * N * <E_on + E_off + E_fr>`` at ``|i|/N``, scaled
                     to the working bus by the card's rule.  One hard turn-on,
                     one hard turn-off and one body-diode recovery per carrier
                     period per leg (AN2025-10 section 6.1: "the reverse
                     recovery loss of the SiC MOSFET's body diode is added to
                     the turn-on energy, E_on, of the opposite switch").
``E_oss``            reported, and by default NOT added: the datasheet E_on is
                     measured in a hard-switching half-bridge, so the channel
                     discharge of C_oss is already inside it (AN2025-10
                     section 4.3.8.3 describes that very mechanism).  Adding it
                     again would double-count.  ``e_oss_policy: "added"``
                     adds it for anyone who wants the pessimistic bound.

THE JUNCTION TEMPERATURE closes the loop, because R_DS(on) nearly triples
between 25 and 175 degC and the switching energies grow ~30 %:

    T_j = T_coolant_mean + P_total * R_coldplate + P_device * (R_jc + R_TIM + R_spread)

iterated to ``TOL_K``.  ``R_coldplate`` comes from the liquid-channel
correlation in ``simulation/cooling_models.py`` — the SAME ladder the motor's
water jacket uses (laminar 3.66 / Gnielinski / Dittus-Boelter), so a coldplate
and a jacket in one report are not two different opinions about pipe flow.

ONE EFFICIENCY AT THE SHAFT stays one efficiency at the shaft.  The inverter
adds a SECOND, separately named number and the product is named in full:

    inverter efficiency      = P_ac_out / (P_ac_out + P_inverter)
    wall-to-shaft efficiency = inverter efficiency * shaft efficiency

and ``shaft efficiency`` is read from the duty's own coupled record, never
recomputed here.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, replace
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from motor_ai_sim.inverter import waveforms as wf
from motor_ai_sim.inverter.link_voltage import link_voltage_block
from motor_ai_sim.inverter.devices import (DeviceCard, CardError, get_device,
                                           SWITCHING_SOURCES)
from motor_ai_sim.inverter.topology import (Bridge, Coil, Topology,
                                            TopologyError, build_topology,
                                            coils_from_winding)

log = logging.getLogger(__name__)

__all__ = ["ControllerRefusal", "ColdPlate", "AirForcedCooling",
           "AirStillCooling", "COOLING_MODES", "solve_controller", "limit_rows",
           "DEFAULT_TIM_K_W", "tim_default", "DEFAULT_DEAD_TIME_US", "TOL_K", "E_OSS_POLICIES", "SET_SPLITS",
           "V_DSS_WARN_FRACTION", "POWER_DIRECTIONS"]

#: Bus utilisation above this fraction of V_DSS is a DESIGN WARNING, not a
#: refusal: the device blocks it, but there is nothing left for the switching
#: overshoot a real commutation loop produces, and every application note in
#: the trade says so.  It is a convention of this module and it is printed as
#: one — the datasheet's own limit is V_DSS itself, which is the FAIL line.
V_DSS_WARN_FRACTION = 0.80


class ControllerRefusal(ValueError):
    """An input this module will not pretend to answer.

    Carries ``fields`` and ``code`` so the route can turn it into the project's
    usual 422 with the field named — a controller that quietly solved a
    machine nobody can wire is exactly the silent wrong answer the client-facing
    validation rule exists to prevent.
    """

    def __init__(self, message: str, fields: Optional[Sequence[str]] = None,
                 code: str = "bad_controller") -> None:
        super().__init__(message)
        self.fields = list(fields or [])
        self.code = code


#: Junction-temperature convergence band [K].  0.1 K is far inside the
#: uncertainty of the R_th and the digitised curves; it exists so the answer
#: does not depend on the starting guess.
TOL_K = 0.1
_MAX_ITER = 80

#: Thermal interface a request does not state: an INSULATING pad between the
#: device's tab and the plate (the tab of a top-side cooled MOSFET carries the
#: drain).  A DEFAULT, not a measurement — 100 um at 5 W/(m.K) is the good end
#: of what is fitted; gap fillers are often 200 to 300 um.
TIM_PAD_M = 100e-6
TIM_PAD_W_MK = 5.0

#: The same pad on a Q-DPAK tab, per device [K/W]: 100 um / (5 W/(m.K) x
#: 12.00 mm x 9.83 mm) = 0.17.  2026-12-24: this was 0.03, "a 9 x 7 mm tab
#: through a 100 um, 5 W/m.K pad" — that pad on that area is 0.32, not 0.03.
#: It is an INPUT and it is reported, because it is larger than R_th(j-c)
#: itself (0.1 K/W) and therefore changes the answer.
DEFAULT_TIM_K_W = 0.17

#: Below this [mm^2 K/W] an interface is a soldered or sintered metal joint:
#: 20 um of 3 W/(m.K) grease is 7, the pad above is 20.
TIM_METAL_JOINT_MM2K_W = 5.0

#: A circuit board under a small bottom-cooled part is not better than this
#: [K/W per device]: a row of filled vias, or 100 um of 3 W/(m.K) dielectric.
BOARD_PATH_MIN_K_W = 1.0

#: Dead time of a MOSFET leg when the request states none [us].
DEFAULT_DEAD_TIME_US = 0.5

E_OSS_POLICIES = ("included_in_eon", "added")

#: What a SECOND three-phase inverter on the same motor actually does depends on
#: how the coils are reconnected, and the two answers differ by a factor of two
#: in device current.  Both are offered and the response says which was taken.
SET_SPLITS = ("series_split", "power_split", "independent")

#: The modulator's zero-sequence choice.  It does NOT change the loss integrals
#: of this module (with synchronous rectification a leg's conduction is
#: <i^2>*R whatever the duty, and one hard commutation per carrier period
#: costs E(|i|) whatever the duty) — it changes the LINEAR RANGE: sine-
#: triangle is linear to m = 1, SVPWM / min-max injection to m = 2/sqrt(3).
MODULATION_SCHEMES = ("spwm", "svpwm")

#: A controller solved WITHOUT a motor (owner 2026-09-28: a customer's
#: inverter quoted as "V_dc, I per phase, f_sw, m, cos phi"): the coils are
#: synthetic — one 3-phase set per inverter — and the point is typed.
STANDALONE_INVERTERS = (1, 2)

#: Which way the power flows through the bridge (owner 2026-09-28): a motor
#: duty, or a generator on an ACTIVE rectifier (the same bridge, switched).
POWER_DIRECTIONS = ("motor", "generator")

#: The loss model is a synchronous-rectifying MOSFET's: the reverse current is
#: in the channel, so conduction is <i^2>*R whatever the direction.  An IGBT
#: with its antiparallel diode splits by the current's direction instead, and
#: that model is not here — such a card is refused, never costed as a MOSFET.
MOSFET_TECHNOLOGIES = ("sic_mosfet", "si_mosfet", "gan_hemt", "gan_fet")

#: IGBT + anti-parallel diode modules (2026-11-03): their own conduction split
#: by the current's direction, switching and two junction temperatures live
#: in :mod:`motor_ai_sim.inverter.igbt`; the common set-up here is shared.
IGBT_TECHNOLOGIES = ("igbt_module",)


def standalone_coils(n_inverters: int, shift_deg: float = 30.0) -> List[Coil]:
    """Three synthetic coils per inverter (A, B, C at 0/-120/-240 deg).  With
    two inverters the sets alternate (A1, A2, B1, B2, C1, C2), so ``two_3ph``
    (odd indices -> inverter 1, even -> inverter 2) splits them exactly."""
    out: List[Coil] = []
    idx = 1
    for k, ph in enumerate("ABC"):
        for s_ in range(int(n_inverters)):
            ang = (-120.0 * k + (shift_deg if s_ else 0.0)) % 360.0
            out.append(Coil(index=idx, phase=ph, polarity=1, slot_go=idx,
                            slot_return=idx, tooth=None, angle_elec_deg=ang))
            idx += 1
    return out

#: The three-phase modulations (``simulation.pwm.PWM_MODULATIONS``) and the
#: LINEAR limit of each: past it the [0, 1] duty clamps and the switching
#: functions integrated here are no longer what the bridge does.
PWM_LINEAR_LIMIT = {"sine": 1.0,
                    "svpwm": 2.0 / math.sqrt(3.0),
                    "third_harmonic": 2.0 / math.sqrt(3.0)}


# ---------------------------------------------------------------------------
# The coldplate
# ---------------------------------------------------------------------------

def tim_default(card: DeviceCard) -> Tuple[float, str]:
    """``(R_TIM per device [K/W], what it assumes)`` for a request that states
    no interface: the stated pad on this device's own cooled tab."""
    if card.direct_liquid_cooled:
        return 0.0, "none: the module's pin fins stand in the coolant"
    pad = (f"assumed: an insulating pad of {TIM_PAD_M * 1e6:.0f} um and "
           f"{TIM_PAD_W_MK:g} W/(m.K)")
    a = card.cooled_tab_mm2
    if a is None:
        return DEFAULT_TIM_K_W, (pad + " on a Q-DPAK tab — the card gives no "
                                 "cooled area of its own")
    return (round(TIM_PAD_M / (TIM_PAD_W_MK * a * 1e-6), 3),
            pad + f" on the {a:.0f} mm2 tab")


def _interface_warnings(card: DeviceCard, r_if: float) -> List[str]:
    """What an interface (R_TIM + R_spread, K/W per device) cannot be on this
    part — said where the user reads the junction temperature."""
    out: List[str] = []
    a = card.cooled_tab_mm2
    if a is not None and r_if * a < TIM_METAL_JOINT_MM2K_W:
        r_pad, pad = tim_default(card)
        out.append(
            f"R_th TIM {r_if:g} K/W is {r_if * a:.1f} mm2 K/W on the {a:.0f} mm2 "
            f"tab of {card.part}: only a soldered or sintered joint without "
            f"insulation reaches that, so the junction is hotter than shown with "
            f"a pad ({pad.split(': ', 1)[-1]}: {r_pad:g} K/W)")
    if card.cooled_through_board and r_if < BOARD_PATH_MIN_K_W:
        out.append(
            f"{card.part} is cooled through the circuit board and the board is "
            f"not in this result: R_th TIM is {r_if:g} K/W per device, vias or an "
            f"insulated metal board are above {BOARD_PATH_MIN_K_W:g} — add the "
            "board's resistance to R_th TIM")
    return out


@dataclass
class ColdPlate:
    """A liquid coldplate: n parallel channels of w x h under the devices.

    The defaults are a plain machined plate and every one of them is reported,
    because the film coefficient is the difference between a 20 K rise and a
    2 K rise and nobody should have to guess which one a number came from.
    """
    coolant: str = "water_glycol_50"
    flow_lpm: float = 8.0
    t_in_c: float = 65.0
    # A MICRO-CHANNEL / skived-fin plate, which is what a few-kW stack needs and
    # what a traction inverter actually uses.  The geometry is a default, not a
    # drawing, and every number of it is reported: with 50/50 glycol the flow
    # stays laminar whatever you do at 8 L/min, so the film coefficient is
    # Nu = 3.66 * k / D_h and the ONLY lever left is the hydraulic diameter —
    # which is why the default channels are 1 mm wide.  A plain 6 x 4 mm-channel
    # plate gives ~0.11 K/W and cooks this stack; this one gives ~0.008 K/W.
    n_channels: int = 40
    channel_w_mm: float = 1.0
    channel_h_mm: float = 5.0
    length_mm: float = 300.0
    #: Wetted-area multiplier for a finned/pin-fin plate (1.0 = plain channels).
    fin_area_factor: float = 1.0
    r_override_k_w: Optional[float] = None   # bypasses the correlation
    # ── 2026-09-28 (standalone controller case): modules on SEPARATE
    # plates and a stated plate resistance measured with ANOTHER fluid.
    #: ``shared`` (default, unchanged): ONE plate under every device, the whole
    #: flow through it.  ``parallel``: ``n_plates`` plates, each fed at the
    #: inlet with flow/n_plates.  ``series``: the whole flow through
    #: ``n_plates`` plates one after another — the LAST plate (hottest inlet)
    #: is the one reported.  With n_plates > 1 the geometry (or
    #: ``r_override_k_w``) describes ONE plate.
    plumbing: str = "shared"
    n_plates: int = 1
    #: The fluid and per-plate flow ``r_override_k_w`` was stated for.  When
    #: the working coolant or flow differ, the override is corrected by the
    #: film-coefficient ratio of Dittus-Boelter at the same channel geometry,
    #: h ~ k^0.6 * (rho*cp)^0.4 * nu^-0.4 * Q^0.8 (the laminar-bound ratio,
    #: h ~ k, is reported beside it as the uncertainty).
    r_override_coolant: Optional[str] = None
    r_override_flow_lpm: Optional[float] = None

    def _per_plate_flow_lpm(self) -> float:
        q = max(float(self.flow_lpm), 0.0)
        if self.plumbing == "parallel":
            return q / max(int(self.n_plates), 1)
        return q

    def case_temperature(self, p_total_W: float, cp_info: Dict[str, Any]
                         ) -> Dict[str, float]:
        """``{t_case_c, t_coolant_mean_c, t_plate_in_c, rise_total_K}`` of
        the HOTTEST plate for ``plumbing`` parallel/series (every plate
        carries the same power — equal modules, equal current).

        parallel: plate inlet = t_in; its coolant mean = t_in + rise_plate/2.
        series:   plate k inlet = t_in + (k-1)*rise_plate; the last plate's
                  mean = t_in + (n - 1/2)*rise_plate.
        rise_plate = P_plate / (m_dot_plate * cp).  Case (plate surface under
        the module) = coolant mean + P_plate * R_plate.
        """
        n = max(int(self.n_plates), 1)
        p_plate = float(p_total_W) / n
        m_dot = float(cp_info.get("m_dot_kg_s") or 0.0)
        cp = float(cp_info.get("cp_j_kgk") or 0.0)
        rise_plate = p_plate / (m_dot * cp) if m_dot * cp > 0 else 0.0
        if self.plumbing == "series":
            t_in_plate = self.t_in_c + (n - 1) * rise_plate
            rise_total = n * rise_plate
        else:
            t_in_plate = self.t_in_c
            rise_total = rise_plate          # every branch rises the same
        t_mean = t_in_plate + 0.5 * rise_plate
        return {"t_case_c": t_mean + p_plate * float(cp_info["r_k_w"]),
                "t_coolant_mean_c": t_mean, "t_plate_in_c": t_in_plate,
                "rise_plate_K": rise_plate, "rise_total_K": rise_total,
                "p_plate_W": p_plate}

    def resistance(self, t_wall_c: Optional[float] = None) -> Dict[str, Any]:
        """``{r_k_w, h_w_m2k, ...}`` — the plate-to-coolant thermal resistance.

        ``t_wall_c`` is accepted and ignored — the pipe-flow film here does
        not depend on the wall temperature, only ``AirStillCooling``'s does
        (natural convection), and :func:`solve_controller` calls every
        cooling object through the same signature so the thermal loop does
        not need to know which mode it is iterating.
        """
        from motor_ai_sim.simulation import cooling_models as cm
        from motor_ai_sim.routes.thermal import _coolant_props
        multi = self.plumbing in ("parallel", "series")
        if self.r_override_k_w is not None:
            if not multi and self.r_override_coolant is None:
                return {"r_k_w": float(self.r_override_k_w),
                        "r_film_per_device_k_w": 0.0,
                        "basis": "given by the request (the correlation was not used)"}
            props = cm.FluidProps(*_coolant_props(str(self.coolant)))
            q_plate = self._per_plate_flow_lpm()
            out = {"r_film_per_device_k_w": 0.0,
                   "m_dot_kg_s": props.rho * q_plate / 60000.0,
                   "cp_j_kgk": props.cp, "flow_per_plate_lpm": q_plate}
            r = float(self.r_override_k_w)
            ref = self.r_override_coolant
            if ref is not None:
                pr_ = cm.FluidProps(*_coolant_props(str(ref)))
                q_ref = float(self.r_override_flow_lpm or q_plate)
                h_turb = ((props.k / pr_.k) ** 0.6
                          * ((props.rho * props.cp) / (pr_.rho * pr_.cp)) ** 0.4
                          * (pr_.nu / props.nu) ** 0.4
                          * (q_plate / q_ref if q_ref > 0 else 1.0) ** 0.8)
                h_lam = props.k / pr_.k
                r_corr = r / h_turb if h_turb > 0 else float("inf")
                out.update({
                    "r_k_w": r_corr, "r_stated_k_w": r,
                    "h_ratio_turbulent": h_turb, "h_ratio_laminar": h_lam,
                    "r_laminar_bound_k_w": r / h_lam if h_lam > 0 else None,
                    "basis": (f"stated {r:g} K/W per plate with {ref} at "
                              f"{q_ref:g} L/min, corrected to {self.coolant} at "
                              f"{q_plate:g} L/min by the Dittus-Boelter film ratio "
                              f"h = {h_turb:.3f} x (same channels; laminar bound "
                              f"h ~ k gives x{h_lam:.3f}, R = "
                              f"{r / h_lam if h_lam > 0 else float('nan'):.4f} K/W)")})
            else:
                out.update({"r_k_w": r, "basis": (
                    f"given by the request per plate ({r:g} K/W, the "
                    "correlation was not used)")})
            return out
        props = cm.FluidProps(*_coolant_props(str(self.coolant)))
        w = max(float(self.channel_w_mm), 0.1) * 1e-3
        h = max(float(self.channel_h_mm), 0.1) * 1e-3
        n = max(int(self.n_channels), 1)
        L = max(float(self.length_mm), 1.0) * 1e-3
        d_h = cm.hydraulic_diameter_slot(w, h)
        a_c = w * h * n
        q = (self._per_plate_flow_lpm() if multi
             else max(float(self.flow_lpm), 0.0)) / 60000.0
        v = q / a_c if a_c > 0 else 0.0
        re = v * d_h / props.nu if v > 0 else 0.0
        nu, regime = cm.pipe_nusselt(re, props.pr)
        h_film = nu * props.k / d_h
        fin = max(float(self.fin_area_factor), 1.0)
        area = n * 2.0 * (w + h) * L * fin    # wetted perimeter x length x fins
        r = 1.0 / (h_film * area) if h_film * area > 0 else float("inf")
        return {"r_k_w": r, "r_film_per_device_k_w": 0.0,
                "h_w_m2k": h_film, "reynolds": re, "nusselt": nu,
                "regime": regime, "velocity_mps": v,
                "hydraulic_diameter_mm": d_h * 1e3, "wetted_area_m2": area,
                "m_dot_kg_s": props.rho * q, "cp_j_kgk": props.cp,
                "basis": (f"{regime} flow in {n} x {self.channel_w_mm:g} x "
                          f"{self.channel_h_mm:g} mm channels, {v:.2f} m/s"
                          + (f", wetted area x{fin:g} for fins" if fin > 1 else "")
                          + " (cooling_models.pipe_nusselt — the same ladder "
                            "the motor jacket uses)")}

    def as_dict(self) -> Dict[str, Any]:
        return {"mode": "liquid",
                "coolant": self.coolant, "flow_lpm": self.flow_lpm,
                "t_in_c": self.t_in_c, "n_channels": self.n_channels,
                "channel_w_mm": self.channel_w_mm,
                "channel_h_mm": self.channel_h_mm, "length_mm": self.length_mm,
                "fin_area_factor": self.fin_area_factor,
                "r_override_k_w": self.r_override_k_w,
                "plumbing": self.plumbing, "n_plates": self.n_plates,
                "r_override_coolant": self.r_override_coolant,
                "r_override_flow_lpm": self.r_override_flow_lpm}


# ---------------------------------------------------------------------------
# Air cooling — a heatsink or a PCB pad in an air stream, or in still air
# ---------------------------------------------------------------------------
# Owner, 2026-09-22 (screenshot of the Controller cooling selector offering
# only water / water_glycol_50 / ethylene_glycol / oil): *"need to add air
# cooling and wind speed, like in the thermal simulation"* — the same
# two air modes the motor's own Thermal tab already offers for the housing
# (``routes.thermal``'s ``cooling_mode`` = "air" / "robotics"), applied to
# the controller's devices instead of the housing.  NOTHING NEW IS INVENTED:
# both modes reuse the exact correlations ``simulation/cooling_models.py``
# already carries and the motor's own thermal solve already cites.
#
#   ``air_forced`` — a fan or a slipstream over a heatsink/plate:
#       ``cooling_models.outer_air`` (Churchill–Bernstein, cylinder in
#       cross-flow) — the SAME function ``routes.thermal._cooling_bc`` calls
#       for the housing's ``cooling_mode="air"``.  A heatsink is not a
#       cylinder, so a characteristic length has to stand in for the
#       diameter Churchill–Bernstein needs; see
#       ``AIR_DEVICE_CHAR_LENGTH_M`` for what it is and why.
#   ``air_still`` — no fan at all, natural convection + radiation:
#       ``cooling_models.end_face_still`` (Churchill–Chu VERTICAL-plate form
#       plus linearised radiation) — the same FLAT-FACE still-air
#       correlation the motor's "robotics" thermal mode uses for its end
#       turns and open core face, which is the better physical match for a
#       flat heatsink/PCB pad than the housing's own cylinder correlation
#       (``outer_still``) would be.
#
# THE THERMAL STACK (owner's own words): T_j = T_ambient + P * (R_th(j-c) +
# R_TIM + R_spread + R_film), R_film = 1/(h * A_eff * eta_fin).  Unlike the
# liquid coldplate (ONE plate under every device, so ONE shared resistance
# node between the total power and a common case temperature), a heatsink is
# normally PER DEVICE — each device has its own fins and its own air, they do
# not share a spreading plate — so by default R_film is folded into the
# PER-DEVICE chain (``r_film_per_device_k_w``) exactly as R_TIM and R_spread
# already are, and the module's usual SHARED node (``r_k_w``, what
# ``ColdPlate`` always returns) is zero.  A caller that states ``plate_area``
# instead of a per-device heatsink IS asking for a shared node — a PCB pad
# spreads the several devices bolted to it through its own copper, the same
# shape as a coldplate — and the two areas are mutually exclusive per mode.
#
# The sink is always ambient and never iterates an outlet: unlike a coolant
# loop, the room's air is an unbounded reservoir (the same reasoning
# ``cooling_models.outer_air``/``outer_still`` state for the housing) — so
# ``t_in_c`` below IS the ambient temperature and the existing rise/outlet
# arithmetic in the loop below collapses to zero automatically (no
# ``m_dot_kg_s``/``cp_j_kgk`` keys in the resistance dict).

COOLING_MODES = ("liquid", "air_forced", "air_still")

#: How liquid-cooled modules are plumbed — see :class:`ColdPlate.plumbing`.
PLUMBINGS = ("shared", "parallel", "series")

#: Characteristic length fed to the forced/still correlations above — NOT a
#: real cylinder or plate height, a stated assumption standing in for one.
#: Churchill–Bernstein and the flat-plate Churchill–Chu form both need ONE
#: length scale, and this is the footprint a small finned/pin-fin heatsink or
#: a PQFN/TO-247-class device's copper pour actually has (25-40 mm class).
#: The SAME value is used for both air modes so a report that quotes a
#: forced-air film and a still-air film for the same device is quoting one
#: assumed geometry, not two.
AIR_DEVICE_CHAR_LENGTH_M = 0.03

#: Wetted (finned) area of the default heatsink, ONE PER DEVICE, used when
#: the request states neither ``heatsink_area_cm2_per_device`` nor
#: ``plate_area_cm2`` — "a small finned heatsink", the assumption the owner's
#: brief names explicitly.  A TO-247/PQFN-class device on a compact
#: pin-fin/extruded heatsink commonly wets 30-50 cm^2; 40 cm^2 is the middle
#: of that band.  Reported on every solve that falls back to it.
DEFAULT_HEATSINK_AREA_CM2_PER_DEVICE = 40.0

#: Fin efficiency of that assumed heatsink — a STATED CONSTANT, not fitted,
#: reported on every air-mode solve.  0.75 is the middle of the band a short
#: aluminium pin/plate fin sits in at the h this module's correlations give
#: (a longer or thinner fin would be lower; a bare flat pad with no fins at
#: all should be sent as 1.0).
FIN_EFFICIENCY_DEFAULT = 0.75

#: Emissivity of the device heatsink/PCB pad in ``air_still`` mode, when the
#: request does not state one — the same default and the same band
#: (0.85-0.95 for anodised aluminium / bare FR4 solder mask; a bare polished
#: heatsink is far lower) ``cooling_models.EMISSIVITY_DEFAULT`` states for
#: the motor's own housing, repeated here rather than imported so this
#: module's constants stay self-contained and greppable.
AIR_STILL_EMISSIVITY_DEFAULT = 0.9


@dataclass
class AirForcedCooling:
    """A heatsink or PCB pad blown by a fan or a slipstream.

    ``air_speed_mps``/``t_ambient_c`` are the panel's own "wind speed, as in
    the thermal simulation" inputs.  Either ``heatsink_area_cm2_per_device``
    (a heatsink bolted to EACH device — the default topology) or
    ``plate_area_cm2`` (one PCB pad shared by every device on it) states the
    wetted area; sending both is not an error, but ``plate_area_cm2`` wins
    (see :meth:`resistance`).
    """
    air_speed_mps: float = 5.0
    t_ambient_c: float = 40.0
    heatsink_area_cm2_per_device: Optional[float] = None
    plate_area_cm2: Optional[float] = None
    fin_efficiency: float = FIN_EFFICIENCY_DEFAULT

    @property
    def t_in_c(self) -> float:
        return self.t_ambient_c

    def resistance(self, t_wall_c: Optional[float] = None) -> Dict[str, Any]:
        """``{r_k_w, r_film_per_device_k_w, h_w_m2k, ...}``.

        ``t_wall_c`` is accepted and ignored: Churchill–Bernstein forced
        convection is evaluated at the ambient film here exactly as
        ``cooling_models.outer_air`` states for the housing, so this film
        does not depend on how hot the device runs.
        """
        from motor_ai_sim.simulation import cooling_models as cm
        eta = min(max(float(self.fin_efficiency), 1e-3), 1.0)
        rep = cm.outer_air(air_speed_mps=float(self.air_speed_mps),
                           t_ambient_c=float(self.t_ambient_c),
                           d_housing_m=AIR_DEVICE_CHAR_LENGTH_M)
        h = float(rep["h_conv"])
        shared = self.plate_area_cm2 is not None
        a_cm2 = float(self.plate_area_cm2 if shared else
                     (self.heatsink_area_cm2_per_device
                      if self.heatsink_area_cm2_per_device is not None
                      else DEFAULT_HEATSINK_AREA_CM2_PER_DEVICE))
        a_m2 = max(a_cm2, 1e-6) * 1e-4
        r = 1.0 / (h * a_m2 * eta) if h * a_m2 * eta > 0 else float("inf")
        basis = (f"Churchill-Bernstein cross-flow at {self.air_speed_mps:g} m/s "
                f"over a {AIR_DEVICE_CHAR_LENGTH_M * 1e3:.0f} mm effective "
                "length (cooling_models.outer_air — the same correlation the "
                "motor's own housing uses in cooling_mode='air') -> h = "
                f"{h:.0f} W/m^2K, x {a_cm2:g} cm^2 "
                + ("shared PCB plate" if shared else "heatsink per device")
                + f" x fin efficiency {eta:.2f} (stated constant)")
        out = {"h_w_m2k": h, "area_m2": a_m2, "area_cm2": a_cm2,
              "fin_efficiency": eta, "regime": rep.get("regime"),
              "re": rep.get("re"), "nu": rep.get("nu"), "basis": basis}
        if shared:
            out.update({"r_k_w": r, "r_film_per_device_k_w": 0.0,
                       "topology": "shared_plate"})
        else:
            out.update({"r_k_w": 0.0, "r_film_per_device_k_w": r,
                       "topology": "per_device_heatsink"})
        return out

    def as_dict(self) -> Dict[str, Any]:
        return {"mode": "air_forced", "air_speed_mps": self.air_speed_mps,
                "t_ambient_c": self.t_ambient_c,
                "heatsink_area_cm2_per_device": self.heatsink_area_cm2_per_device,
                "plate_area_cm2": self.plate_area_cm2,
                "fin_efficiency": self.fin_efficiency}


@dataclass
class AirStillCooling:
    """A heatsink or PCB pad in still air — no fan, no slipstream.

    Same shape as :class:`AirForcedCooling`, minus the air speed and plus
    ``emissivity`` — natural convection + radiation, exactly the pair the
    motor's own "robotics" thermal mode applies to a joint with no fan
    (``cooling_models.end_face_still``, the FLAT-FACE member of that family:
    a heatsink/PCB pad is a plate, not a cylinder, so this is the better
    match of the two still-air correlations that module carries).
    """
    t_ambient_c: float = 40.0
    emissivity: float = AIR_STILL_EMISSIVITY_DEFAULT
    heatsink_area_cm2_per_device: Optional[float] = None
    plate_area_cm2: Optional[float] = None
    fin_efficiency: float = FIN_EFFICIENCY_DEFAULT

    @property
    def t_in_c(self) -> float:
        return self.t_ambient_c

    def resistance(self, t_wall_c: Optional[float] = None) -> Dict[str, Any]:
        """``{r_k_w, r_film_per_device_k_w, h_w_m2k, ...}``.

        Natural convection depends on the WALL temperature (``h`` grows with
        ΔT^~0.25) — the one air mode where that matters, like the motor's own
        ``outer_still``/``end_face_still`` — so :func:`solve_controller`
        passes its current best case-temperature ESTIMATE as ``t_wall_c`` on
        every pass of the junction-temperature loop, the same lagged
        fixed-point iteration the loop already runs for R_DS(on)(T_j).  The
        first pass (no estimate yet) assumes a 20 K rise over ambient.
        """
        from motor_ai_sim.simulation import cooling_models as cm
        eta = min(max(float(self.fin_efficiency), 1e-3), 1.0)
        eps = min(max(float(self.emissivity), 0.0), 1.0)
        wall = float(t_wall_c) if t_wall_c is not None else float(self.t_ambient_c) + 20.0
        shared = self.plate_area_cm2 is not None
        a_cm2 = float(self.plate_area_cm2 if shared else
                     (self.heatsink_area_cm2_per_device
                      if self.heatsink_area_cm2_per_device is not None
                      else DEFAULT_HEATSINK_AREA_CM2_PER_DEVICE))
        a_m2 = max(a_cm2, 1e-6) * 1e-4
        rep = cm.end_face_still(t_wall_c=wall, t_ambient_c=float(self.t_ambient_c),
                                area_m2=a_m2, char_len_m=AIR_DEVICE_CHAR_LENGTH_M,
                                emissivity=eps, orientation="vertical",
                                name=("shared PCB plate" if shared
                                     else "device heatsink"))
        h = float(rep["h_total"])
        r = 1.0 / (h * a_m2 * eta) if h * a_m2 * eta > 0 else float("inf")
        basis = (f"Churchill-Chu vertical-plate natural convection + "
                f"radiation at eps {eps:.2f} on a {AIR_DEVICE_CHAR_LENGTH_M * 1e3:.0f} mm "
                "effective height (cooling_models.end_face_still — the same "
                "still-air family the motor's robotics thermal mode uses) -> "
                f"h_conv {rep.get('h_conv', 0.0):.1f} + h_rad "
                f"{rep.get('h_rad', 0.0):.1f} = {h:.1f} W/m^2K, x {a_cm2:g} cm^2 "
                + ("shared PCB plate" if shared else "heatsink per device")
                + f" x fin efficiency {eta:.2f} (stated constant)")
        out = {"h_w_m2k": h, "h_conv": rep.get("h_conv"), "h_rad": rep.get("h_rad"),
              "area_m2": a_m2, "area_cm2": a_cm2, "fin_efficiency": eta,
              "emissivity": eps, "ra": rep.get("ra"), "nu": rep.get("nu"),
              "regime": rep.get("regime"), "t_wall_c": wall, "basis": basis}
        if shared:
            out.update({"r_k_w": r, "r_film_per_device_k_w": 0.0,
                       "topology": "shared_plate"})
        else:
            out.update({"r_k_w": 0.0, "r_film_per_device_k_w": r,
                       "topology": "per_device_heatsink"})
        return out

    def as_dict(self) -> Dict[str, Any]:
        return {"mode": "air_still", "t_ambient_c": self.t_ambient_c,
                "emissivity": self.emissivity,
                "heatsink_area_cm2_per_device": self.heatsink_area_cm2_per_device,
                "plate_area_cm2": self.plate_area_cm2,
                "fin_efficiency": self.fin_efficiency}


def _build_cooling(cooling_req: Dict[str, Any]
                   ) -> "ColdPlate | AirForcedCooling | AirStillCooling":
    """The cooling object for this solve, dispatched on ``cooling.mode``.

    ``mode`` absent (every configuration saved before 2026-09-22, and every
    request that never mentions it) means ``"liquid"`` — the ONLY mode that
    ever existed before this — so an old request reproduces bit-identical
    results through the unchanged :class:`ColdPlate` path.
    """
    spec = dict(cooling_req)
    mode = str(spec.pop("mode", None) or "liquid").strip().lower()
    if mode == "liquid":
        cls: Any = ColdPlate
    elif mode == "air_forced":
        cls = AirForcedCooling
    elif mode == "air_still":
        cls = AirStillCooling
    else:
        raise ControllerRefusal(
            "cooling.mode must be " + " or ".join(COOLING_MODES) + f"; got {mode!r}",
            ["cooling"], code="bad_cooling_mode")
    if mode == "liquid":
        plumb = str(spec.get("plumbing") or "shared").strip().lower()
        if plumb not in PLUMBINGS:
            raise ControllerRefusal(
                "cooling.plumbing must be " + " or ".join(PLUMBINGS)
                + f"; got {plumb!r}", ["cooling.plumbing"], code="bad_plumbing")
        spec["plumbing"] = plumb
        try:
            n_pl = int(spec.get("n_plates") or 1)
        except (TypeError, ValueError):
            raise ControllerRefusal("cooling.n_plates must be a whole number",
                                    ["cooling.n_plates"], code="bad_plumbing")
        if n_pl < 1:
            raise ControllerRefusal("cooling.n_plates must be at least 1",
                                    ["cooling.n_plates"], code="bad_plumbing")
        if plumb != "shared" and n_pl < 2:
            raise ControllerRefusal(
                f"cooling.plumbing '{plumb}' needs n_plates >= 2 (how many "
                "plates/modules the flow is split over or runs through)",
                ["cooling.n_plates"], code="bad_plumbing")
        spec["n_plates"] = n_pl
        from motor_ai_sim.routes.thermal import _known_coolant
        for key in ("coolant", "r_override_coolant"):
            name = spec.get(key)
            if name is not None and not _known_coolant(str(name)):
                raise ControllerRefusal(
                    f"cooling.{key} {name!r} is not a coolant the catalogue knows",
                    [f"cooling.{key}"], code="bad_coolant")
        if spec.get("r_override_coolant") is not None and spec.get("r_override_k_w") is None:
            raise ControllerRefusal(
                "cooling.r_override_coolant names the fluid a stated plate "
                "resistance was measured with — send cooling.r_override_k_w too",
                ["cooling.r_override_k_w"], code="bad_plumbing")
        for key in ("r_override_k_w", "r_override_flow_lpm"):
            v = spec.get(key)
            if v is not None:
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    fv = float("nan")
                ok = (fv >= 0 if key == "r_override_k_w" else fv > 0) and math.isfinite(fv)
                if not ok:
                    raise ControllerRefusal(
                        f"cooling.{key} must be "
                        + ("zero or positive" if key == "r_override_k_w" else "positive")
                        + f"; got {v!r}",
                                            [f"cooling.{key}"], code="bad_plumbing")
    return cls(**{k: v for k, v in spec.items() if k in cls.__dataclass_fields__})


# ---------------------------------------------------------------------------
# One leg's integrals
# ---------------------------------------------------------------------------

def _leg_losses(*, card: DeviceCard, i_leg: np.ndarray, n_par: int,
                f_sw: float, t_j_c: float, v_dc: float, v_gs_on: float,
                v_gs_off: float, r_g: Optional[float], dead_time_s: float,
                e_oss_policy: str, switching_source: Optional[str] = None,
                r_g_off: Optional[float] = None,
                l_sigma_nH: Optional[float] = None) -> Dict[str, Any]:
    """Conduction / third-quadrant / switching / E_oss of ONE leg, watts.

    ``switching_source`` — ``None``/``"datasheet"`` (the card's curves, as
    before) or ``"spice"`` (the card's SPICE-built table; ``r_g_off`` and
    ``l_sigma_nH`` choose its driver/layout set).
    """
    n = max(int(n_par), 1)
    a = np.abs(i_leg)
    i_dev = a / n
    f_dt = min(max(2.0 * float(dead_time_s) * float(f_sw), 0.0), 1.0)
    # Sampled on a coarse current ladder and interpolated back, so a
    # 2 000-point grid does not mean 2 000 card look-ups per iteration.
    i_max = float(np.max(i_dev)) if i_dev.size else 0.0
    ladder = np.linspace(0.0, max(i_max, 1e-9), 33)
    # 2026-09-27: on the SPICE basis the conduction and the third quadrant
    # come from the vendor model's DC sweeps too (uniform with switching):
    # V_DS(I, T_j) at the POWER source pin, integrated as <i * V(i)>.
    switching_source = (switching_source or card.switching_source_default()).strip().lower()
    spice_static = (switching_source == "spice" and card.static_table() is not None)
    # 2026-11-03: the table is held against the datasheet R_DS(on)(T_j) first;
    # outside the tolerance the conduction (and, on its own check, the dead
    # time) is taken from the datasheet curves and the result says so.
    cond_check = card.static_conduction_check(t_j_c, v_gs_on) if spice_static else None
    q3_check = card.static_third_quadrant_check(v_gs_off) if spice_static else None
    spice_3q = spice_static and (q3_check is None or bool(q3_check["ok"]))
    spice_static = spice_static and (cond_check is None or bool(cond_check["ok"]))
    if spice_static:
        v_fw = np.array([card.v_ds_on_spice_V(float(x), t_j_c, v_gs_on) for x in ladder])
        p_cond = (1.0 - f_dt) * n * float(np.mean(i_dev * np.interp(i_dev, ladder, v_fw)))
        i_ref = max(float(np.sqrt(np.mean(i_dev ** 2))), 1e-9)
        r_tot = float(np.interp(i_ref, ladder, v_fw)) / i_ref
    else:
        r_tot = card.r_ds_on_ohm(t_j_c, v_gs_on)
        p_cond = (1.0 - f_dt) * float(np.mean(i_leg ** 2)) * r_tot / n

    if f_dt > 0.0:
        v_ladder = np.array([(card.v_sd_spice_V(float(x), t_j_c, v_gs_off) if spice_3q
                              else card.v_sd_V(float(x), t_j_c, v_gs_off))
                             for x in ladder])
        v_sd = np.interp(i_dev, ladder, v_ladder)
        p_3q = f_dt * float(np.mean(a * v_sd))
    else:
        p_3q = 0.0

    e_on, e_off, e_fr = [], [], []
    extrapolated = False
    # {code: text}: why a number is not inside the card's data.  The ladder
    # ends at the highest current, so its text is the one that stays.
    outside: Dict[str, str] = {}
    on_state = card.on_state_out_of_data(v_gs_on, spice=spice_static)
    if on_state:
        outside["on_state"] = on_state
    notes: List[str] = []
    energy_kind = None
    for x in ladder:
        e = card.e_switch(i_d_A=float(x), t_j_c=t_j_c, v_dc_V=v_dc,
                          v_gs_off_V=v_gs_off, r_g_ext_ohm=r_g,
                          v_gs_on_V=v_gs_on, source=switching_source,
                          r_g_off_ext_ohm=r_g_off, l_sigma_nH=l_sigma_nH)
        e_on.append(e["e_on_J"]); e_off.append(e["e_off_J"]); e_fr.append(e["e_fr_J"])
        extrapolated = extrapolated or bool(e["extrapolated"])
        outside.update(e.get("out_of_data") or {})
        energy_kind = energy_kind or e.get("switching_energy_source")
        if not notes:
            notes = list(e["notes"])
    for chk in (cond_check, q3_check):
        if chk is not None and not chk["ok"]:
            notes = list(notes) + [f"{card.part}: {chk['line']}"]
    tot = np.array(e_on) + np.array(e_off) + np.array(e_fr)
    e_at = np.interp(i_dev, ladder, tot)
    p_sw = float(f_sw) * n * float(np.mean(e_at))
    p_on = float(f_sw) * n * float(np.mean(np.interp(i_dev, ladder, np.array(e_on))))
    p_off = float(f_sw) * n * float(np.mean(np.interp(i_dev, ladder, np.array(e_off))))
    p_fr = float(f_sw) * n * float(np.mean(np.interp(i_dev, ladder, np.array(e_fr))))

    e_oss = card.e_oss_J(v_dc)
    p_oss_ref = float(f_sw) * n * float(e_oss or 0.0)
    p_oss = p_oss_ref if e_oss_policy == "added" else 0.0
    # The TIMES-AND-CHARGES overlap model is 0.5·V·I·(t_i + t_v): it carries
    # no output-capacitance energy at all, so "included in E_on" is false on
    # that basis.  A card that publishes E_oss (GaN HEMTs do — the loss that
    # dominates their hard turn-on) gets it ADDED there (2026-10-05).  Every
    # card without an E_oss number (all the Si OptiMOS cards) is unchanged,
    # and measured-curve / SPICE bases keep the stated policy.
    if (e_oss_policy != "added" and energy_kind == "times_and_charges"
            and e_oss is not None):
        p_oss = p_oss_ref
        notes = list(notes) + [
            "E_oss added: the times-and-charges overlap model excludes the "
            "output-capacitance energy, and this card publishes E_oss "
            f"({float(e_oss) * 1e6:.3g} uJ at {float(v_dc):g} V)"]

    return {
        "p_conduction_W": p_cond,
        "p_third_quadrant_W": p_3q,
        "p_switching_W": p_sw,
        "p_switching_on_W": p_on,
        "p_switching_off_W": p_off,
        "p_switching_recovery_W": p_fr,
        "p_e_oss_W": p_oss,
        "p_e_oss_reference_W": p_oss_ref,
        "p_total_W": p_cond + p_3q + p_sw + p_oss,
        "r_ds_on_mohm": r_tot * 1e3,
        "dead_time_fraction": f_dt,
        "i_leg_rms_A": float(np.sqrt(np.mean(i_leg ** 2))),
        # A SWITCH carries the leg current for about half the period (the duty
        # decides which half, not how much), so its own full-period rms is
        # I_leg/sqrt(2) — and that, divided by the parallel count, is the
        # number to hold against a continuous DC rating.  The conduction loss
        # above is unaffected: both switches together dissipate I_leg^2*R.
        "i_switch_rms_A": float(np.sqrt(np.mean(i_leg ** 2) / 2.0)),
        "i_device_rms_A": float(np.sqrt(np.mean(i_dev ** 2) / 2.0)),
        "i_device_peak_A": i_max,
        "extrapolated": extrapolated,
        "out_of_data": outside,
        "notes": notes,
        "conduction_source": "spice_static" if spice_static else "datasheet",
        "third_quadrant_source": "spice_static" if spice_3q else "datasheet",
        "conduction_check": cond_check,
        "third_quadrant_check": q3_check,
    }


def out_of_data_warnings(part: str, legs) -> List[str]:
    """The visible lines for numbers that are not inside the card's own data:
    one line for what was extrapolated or replaced by the nearest data, one
    when the switching energies are an estimate altogether.  ``legs`` are the
    per-leg results; the leg with the highest device current has the last word."""
    outside: Dict[str, str] = {}
    for r in sorted(legs, key=lambda x: float(x["i_device_peak_A"])):
        outside.update(r.get("out_of_data") or {})
    estimate = outside.pop("estimate", None)
    lines = []
    if outside:
        lines.append(f"{part}, outside the data of the card: "
                     + "; ".join(outside[k] for k in sorted(outside)))
    if estimate:
        lines.append(f"{part}: {estimate}")
    return lines


# ---------------------------------------------------------------------------
# THE DATASHEET LIMITS — every one of them, with its number, on every solve
# ---------------------------------------------------------------------------
# Owner, 2026-09-22: *"don't forget the MOSFET datasheet limits"*.  The junction
# temperature and the current rating were already refusals; this makes the
# WHOLE list explicit and always present, so a design is not "fine" merely
# because nobody printed the line that would have failed.
#
# Every row carries the measured number, the datasheet limit, where that limit
# comes from, and a verdict:
#   ``pass``        the number is inside the published limit
#   ``fail``        it is not — the solve is ``feasible: false``
#   ``warn``        inside the limit, but against this module's own stated
#                   convention (the only one is bus utilisation)
#   ``not_judged``  the card does not publish the limit, or this model does not
#                   compute the quantity.  NEVER silently a pass.

def limit_rows(*, card: DeviceCard, v_dc_V: float, t_case_c: float,
               t_j_c: float, i_device_rms_A: float, i_device_peak_A: float,
               i_device_reverse_peak_A: float,
               v_gs_on_V: float, v_gs_off_V: float,
               dead_time_us: float) -> List[Dict[str, Any]]:
    """The datasheet limit table for one solved controller."""
    rows: List[Dict[str, Any]] = []

    def row(name: str, value: Optional[float], limit: Optional[float],
            unit: str, source: str, note: str = "",
            higher_is_worse: bool = True) -> None:
        if value is None or limit is None:
            rows.append({"name": name, "value": value, "limit": limit,
                         "unit": unit, "margin": None, "utilisation_pct": None,
                         "verdict": "not_judged", "source": source,
                         "note": note or "the card does not publish this limit"})
            return
        ok = (value <= limit) if higher_is_worse else (value >= limit)
        rows.append({
            "name": name, "value": round(float(value), 2),
            "limit": round(float(limit), 2), "unit": unit,
            "margin": round(float(limit) - float(value), 2),
            "utilisation_pct": (round(100.0 * value / limit, 1)
                                if limit else None),
            "verdict": "pass" if ok else "fail",
            "source": source, "note": note})

    rating = card.i_d_rating(t_case_c)
    row("Continuous current per device", i_device_rms_A, rating.get("i_a"),
        "A rms",
        (rating.get("source") or "the card's ratings block")
        + " — " + str(rating.get("basis")),
        f"rms over the whole period at the solved case temperature "
        f"{t_case_c:.0f} degC")

    row("Peak current per device", i_device_peak_A, card.i_d_pulsed_A, "A",
        "the card's ratings block (I_DM)",
        "the datasheet states I_DM as limited by T_vj(max) rather than by a "
        "fixed pulse width, and here it recurs every fundamental period — the "
        "binding judge is the junction-temperature row below")

    row("Reverse peak current per device", i_device_reverse_peak_A,
        card.i_sm_A, "A", "the card's third_quadrant block (I_SM)",
        f"through the body diode during the {dead_time_us:g} us dead-time "
        f"windows" if dead_time_us > 0 else
        "no dead time in this solve, so the body diode never conducts")

    row("Junction temperature", t_j_c, card.t_j_max_c, "degC",
        "the card's ratings block (T_vj)",
        "the hottest device of the whole controller")

    rows.append(_bus_row(card, v_dc_V))

    lo_v, hi_v = card.v_gs_static_window()
    if lo_v is None or hi_v is None:
        rows.append({"name": "Gate voltage", "value": None, "limit": None,
                     "unit": "V", "margin": None, "utilisation_pct": None,
                     "verdict": "not_judged",
                     "source": "the card's gate block",
                     "note": "the card publishes no static V_GS window"})
    else:
        worst = max(abs(v_gs_on_V - hi_v), abs(lo_v - v_gs_off_V))
        inside = (lo_v <= v_gs_off_V <= hi_v) and (lo_v <= v_gs_on_V <= hi_v)
        rows.append({
            "name": "Gate voltage", "value": None, "limit": None, "unit": "V",
            "margin": round(min(hi_v - v_gs_on_V, v_gs_off_V - lo_v), 2),
            "utilisation_pct": None,
            "verdict": "pass" if inside else "fail",
            "source": "the card's gate block (static V_GS window)",
            "note": (f"driven {v_gs_on_V:g} / {v_gs_off_V:g} V against a "
                     f"{lo_v:g} … {hi_v:g} V window")})

    rat = card.doc.get("ratings") or {}
    has_av = rat.get("e_as_mJ") is not None
    rows.append({
        "name": "Avalanche energy", "value": None,
        "limit": (float(rat["e_as_mJ"]) if has_av else None), "unit": "mJ",
        "margin": None, "utilisation_pct": None, "verdict": "not_judged",
        "source": "the card's ratings block (E_AS/E_AR)" if has_av else "",
        "note": ("this model computes no avalanche event — a clamped "
                 "two-level bridge should have none, and the stray-inductance "
                 "spike that would cause one is not modelled"
                 if has_av else "the card publishes no avalanche rating")})
    rows.append({
        "name": "dv/dt", "value": None, "limit": None, "unit": "kV/us",
        "margin": None, "utilisation_pct": None, "verdict": "not_judged",
        "source": "", "note": "the card publishes no dv/dt rating (the "
                              "datasheet states a characterisation figure, "
                              "not a limit), and this model computes no slope"})
    return rows


def _bus_row(card: DeviceCard, v_dc_V: float) -> Dict[str, Any]:
    """The DC link against V_DSS — a fail above it, a warning near it."""
    v_dss = card.v_dss_V
    use = 100.0 * float(v_dc_V) / v_dss if v_dss else None
    if v_dc_V > v_dss:
        verdict = "fail"
    elif use is not None and use > 100.0 * V_DSS_WARN_FRACTION:
        verdict = "warn"
    else:
        verdict = "pass"
    return {
        "name": "DC link vs V_DSS", "value": round(float(v_dc_V), 1),
        "limit": round(float(v_dss), 1), "unit": "V",
        "margin": round(float(v_dss) - float(v_dc_V), 1),
        "utilisation_pct": None if use is None else round(use, 1),
        "verdict": verdict,
        "source": "the card's ratings block (V_DSS)",
        "note": (f"{use:.0f} % of the blocking voltage; above "
                 f"{100 * V_DSS_WARN_FRACTION:.0f} % there is nothing left for "
                 f"the commutation overshoot — a design warning of this "
                 f"module, not a datasheet limit" if verdict == "warn"
                 else f"{use:.0f} % of the blocking voltage"
                 if use is not None else "")}


# ---------------------------------------------------------------------------
# The solve
# ---------------------------------------------------------------------------

def _f(v: Any, name: str, *, default: Optional[float] = None,
       positive: bool = False) -> float:
    if v is None:
        if default is None:
            raise ControllerRefusal(f"{name} is required", [name],
                                    code="missing_field")
        return float(default)
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ControllerRefusal(f"{name} must be a number; got {v!r}", [name])
    if math.isnan(x) or math.isinf(x):
        raise ControllerRefusal(f"{name} must be a finite number; got {v!r}", [name])
    if positive and x <= 0.0:
        raise ControllerRefusal(f"{name} must be positive; got {x!r}", [name])
    return x


#: Below this output frequency the period-averaged junction temperature is not
#: the peak: the junction-to-case time constants of the module cards run from
#: 57 ms (the IGBT module's slowest) to about 1 s (the pin-fin six-packs, most
#: of whose resistance settles in 30 to 300 ms).  At 10 Hz a 57 ms junction
#: swings by about a quarter of its mean rise, 1 / (2 pi f tau); at standstill
#: it follows the current entirely.
LOW_OUTPUT_HZ = 10.0


def standstill_warning(*, f_el: float, p_dev_W: float, t_hold_c: float,
                       t_avg_c: float, t_lim_c: float) -> str:
    return (f"{f_el:.3g} Hz at the output: one switch carries the current peak for "
            f"{500.0 / f_el:.0f} ms at a time and its junction follows; the "
            f"{t_avg_c:.0f} degC above are the average over the period. Held in "
            f"the worst position, one device gives {p_dev_W:.0f} W and reaches at "
            f"least {t_hold_c:.0f} degC"
            + (f", above its {t_lim_c:.0f} degC limit" if t_hold_c > t_lim_c else ""))


def carrier_shifts(req: Dict[str, Any], topo: Topology) -> Dict[str, float]:
    """Interleaving of two three-phase inverters on one link: the second one's
    carrier runs ahead by ``carrier_interleave_deg``.  The ripple block, the DC
    link and the waveforms all take it from here."""
    v = float(req.get("carrier_interleave_deg") or 0.0)
    three = [b for b in topo.bridges if b.kind == "three_phase_2l"]
    return {three[1].id: v} if v and len(three) == 2 else {}


def _ripple_block(req: Dict[str, Any], *, topo: Topology,
                  legs_spec: Dict[Tuple[str, str], Dict[str, float]],
                  m_by_bridge: Dict[str, float], m: float, i_leg_3ph: float,
                  v_dc: float, f_el: float, f_sw: float, pmod: str,
                  lag_deg: float, sd: str, warnings: List[str]) -> Dict[str, Any]:
    """PWM current ripple + phase-current THD (``inverter.ripple``).

    The inductance the carrier sees, in this priority: a typed commutating /
    subtransient ``ripple_l_sub_uH`` (one L, both axes) > typed
    ``ripple_l_d_uH``/``ripple_l_q_uH`` (per bridge phase) > the duty's
    incremental L_d/L_q (``_ripple_ld_mH``/``_ripple_lq_mH``, star-equivalent,
    put there by the route).  The machine's L is re-referred to ONE bridge's
    phase by that bridge's own V/I ratio (``m_b/m`` over ``i_b/I_leg``) — a
    set of half the coils in series sees half the impedance.  Never a guess:
    without an L the block says so and the loss solve still stands.
    """
    from motor_ai_sim.inverter import ripple as _rp

    three = [b for b in topo.bridges if b.kind == "three_phase_2l"]
    if len(three) != len(topo.bridges) or len(three) not in (1, 2):
        return {"status": "not_computed",
                "reason": "ripple is modelled for one or two three-phase "
                          "bridges; this topology has H-bridges"}
    src: Dict[str, str] = dict(req.get("_ripple_sources") or {})
    typed = False
    l_sub = req.get("ripple_l_sub_uH")
    if l_sub not in (None, ""):
        ld = lq = _f(l_sub, "ripple_l_sub_uH", positive=True) * 1e-6
        src["l"] = "the request: commutating/subtransient L, both axes"
        typed = True
    elif req.get("ripple_l_d_uH") not in (None, ""):
        ld = _f(req.get("ripple_l_d_uH"), "ripple_l_d_uH", positive=True) * 1e-6
        has_q = req.get("ripple_l_q_uH") not in (None, "")
        lq = (_f(req.get("ripple_l_q_uH"), "ripple_l_q_uH", positive=True) * 1e-6
              if has_q else ld)
        src["l"] = "the request (L_d" + (", L_q)" if has_q else " = L_q)")
        typed = True
    elif req.get("_ripple_ld_mH") is not None:
        ld = float(req["_ripple_ld_mH"]) * 1e-3
        lq = float(req.get("_ripple_lq_mH") or req["_ripple_ld_mH"]) * 1e-3
        src.setdefault("l", "the duty's differential L_d/L_q")
    else:
        return {"status": "not_computed",
                "reason": ("no inductance: type L (uH) — "
                           + req["_ripple_l_note"]
                           if req.get("_ripple_l_note") else
                           "no inductance: type L (uH) — or run the duty's "
                           "Simulation for its L_d/L_q")}
    b0 = three[0]
    m_b = m_by_bridge[b0.id]
    i_b = legs_spec[(b0.id, b0.legs[0].name)]["i_peak_A"] / math.sqrt(2.0)
    scale = 1.0
    if not typed and not req.get("standalone") and m > 0 and i_b > 0 and i_leg_3ph > 0:
        scale = (m_b / m) / (i_b / i_leg_3ph)
    ld_b, lq_b = ld * scale, lq * scale
    n_sets = len(three)
    l_xy = None
    shift = 0.0
    if n_sets == 2:
        shift = (three[1].phase_shift_deg - three[0].phase_shift_deg) % 360.0
        if req.get("ripple_l_xy_uH") not in (None, ""):
            l_xy = _f(req["ripple_l_xy_uH"], "ripple_l_xy_uH", positive=True) * 1e-6
            src["l_xy"] = "the request (uH)"
        elif req.get("ripple_l_xy_pct") not in (None, ""):
            l_xy = _f(req["ripple_l_xy_pct"], "ripple_l_xy_pct", positive=True) / 100.0 * ld_b
            src["l_xy"] = f"the request: {float(req['ripple_l_xy_pct']):g} % of L_d"
        elif req.get("_six_lxy_pct") not in (None, ""):
            # the machine's OWN L_xy (six-phase EM run, frozen permeability
            # at the operating point), as a share of the per-set L_d — the
            # same bridge-phase reference ld_b is on.  A typed value wins.
            l_xy = float(req["_six_lxy_pct"]) / 100.0 * ld_b
            src["l_xy"] = (f"the duty's EM record: L_xy = "
                           f"{float(req['_six_lxy_pct']):.4g} % of the per-set "
                           "L_d (FEM, frozen permeability)")
        else:
            msg = ("ripple NOT computed: two three-phase inverters need L_xy "
                   "(the x-y plane links no air-gap flux — only L_xy limits "
                   "that current, and no field solve here measures it)")
            warnings.append(msg)
            return {"status": "missing_input", "reason": msg,
                    "fields": ["ripple_l_xy_pct", "ripple_l_xy_uH"]}
    l0 = req.get("ripple_l_zero_uH")
    l0 = None if l0 in (None, "") else _f(l0, "ripple_l_zero_uH", positive=True) * 1e-6
    # where the voltage vector sits relative to d (matters only if L_d != L_q)
    ang = req.get("ripple_voltage_angle_deg")
    if ang not in (None, ""):
        ang = float(ang)
        src["voltage_angle"] = "the request"
    elif req.get("_gamma_deg") is not None:
        # gamma = atan2(-i_d, i_q): the current sits 90 + gamma from d, and
        # the voltage leads it by the lag
        ang = 90.0 + float(req["_gamma_deg"]) + lag_deg
        src["voltage_angle"] = "the duty's current angle gamma + the load angle"
    else:
        ang = 90.0
        if abs(ld_b - lq_b) > 1e-12:
            src["voltage_angle"] = ("stated: the voltage vector on the q-axis "
                                    "(no current angle known)")
    lim = req.get("thd_limit_pct")
    try:
        r = _rp.pwm_ripple(
            v_dc_V=v_dc, modulation_index=m_b, f1_hz=f_el, f_sw_hz=f_sw,
            modulation=pmod, n_sets=n_sets, set_shift_deg=shift,
            carrier_interleave_deg=float(req.get("carrier_interleave_deg") or 0.0),
            l_d_H=ld_b, l_q_H=lq_b, l_xy_H=l_xy,
            neutral=str(req.get("ripple_neutral") or "isolated"), l_zero_H=l0,
            i1_rms_A=i_b, current_lag_deg=lag_deg,
            voltage_angle_from_d_deg=ang,
            sampling=str(req.get("ripple_sampling") or "natural"),
            samples_per_carrier=int(req.get("ripple_samples_per_carrier") or 256),
            thd_limit_pct=(None if lim in (None, "") else
                           _f(lim, "thd_limit_pct", positive=True)))
    except _rp.RippleRefusal as exc:
        raise ControllerRefusal(str(exc), exc.fields, code="bad_ripple")
    for w in r.get("warnings") or []:
        warnings.append("ripple: " + w)
    if r.get("thd_verdict") == "fail":
        warnings.append(f"phase-current THD {r['thd_pct']:.2f} % exceeds the "
                        f"{r['thd_limit_pct']:g} % limit")
    r["status"] = "computed"
    r["sources"] = src
    r["star_delta"] = sd
    r["l_scale_to_bridge"] = round(scale, 4)
    return r


def solve_controller(req: Dict[str, Any]) -> Dict[str, Any]:
    """Solve one controller on one operating point.

    ``req`` (every key that is not obvious is spelled out in the response's
    ``inputs`` block, with where its value came from):

      machine   ``num_slots``, ``num_poles``, ``single_layer``, ``winding_layout``
      point     ``i_phase_rms_A`` (the MACHINE phase current), ``star_delta``,
                ``p_ac_W``, ``f_elec_hz``, ``rpm``, ``efficiency_shaft``
      bus       ``v_dc_V``, ``f_carrier_hz``, ``modulation_index`` (or
                ``power_factor``)
      devices   ``device``, ``devices_parallel``, ``r_g_ext_ohm``,
                ``v_gs_on_V``, ``v_gs_off_V``, ``dead_time_us``
      topology  ``topology``, ``mapping``, ``h_bridge_modulation``, ``set_split``,
                ``pwm_modulation`` (three-phase bridges: ``sine`` default,
                ``svpwm``, ``third_harmonic`` — linear to m = 2/sqrt(3))
      cooling   ``cooling.mode`` -> ``"liquid"`` (default, :class:`ColdPlate`
                fields — coolant/flow/inlet/channels), ``"air_forced"``
                (:class:`AirForcedCooling` — air_speed_mps/t_ambient_c/
                heatsink or plate area/fin_efficiency) or ``"air_still"``
                (:class:`AirStillCooling` — same, plus emissivity, no fan);
                also ``r_tim_k_w``, ``r_spread_k_w`` (per-device, every mode)
    """
    # ── the machine and the map ────────────────────────────────────────────
    standalone = bool(req.get("standalone"))
    shift_req: Optional[float] = None
    if standalone:
        # No motor: the point is typed.  Every one of these is REQUIRED —
        # there is no duty to resolve them from.
        missing = [k for k in ("v_dc_V", "i_phase_rms_A", "f_elec_hz",
                               "f_carrier_hz", "modulation_index",
                               "power_factor") if req.get(k) is None]
        if missing:
            raise ControllerRefusal(
                "a standalone controller run needs " + ", ".join(missing)
                + " — there is no motor to take them from", missing,
                code="standalone_missing")
        n_inv = int(_f(req.get("n_inverters"), "n_inverters", default=1,
                       positive=True))
        if n_inv not in STANDALONE_INVERTERS:
            raise ControllerRefusal("n_inverters must be 1 or 2 (one or two "
                                    "3-phase inverters)", ["n_inverters"])
        shift_req = _f(req.get("phase_shift_deg"), "phase_shift_deg",
                       default=30.0)
        coils = standalone_coils(n_inv, shift_req)
        req = dict(req)
        req["topology"] = "two_3ph" if n_inv == 2 else "one_3ph"
        req["set_split"] = "independent"
        req["star_delta"] = "star"
        req.pop("mapping", None)
    else:
        slots = int(_f(req.get("num_slots"), "num_slots", positive=True))
        poles = int(_f(req.get("num_poles"), "num_poles", positive=True))
        try:
            coils = coils_from_winding(
                slots, poles,
                single_layer=bool(req.get("single_layer", True)),
                layout_str=req.get("winding_layout") or None)
        except TopologyError as exc:
            raise ControllerRefusal(str(exc), ["num_slots", "num_poles"],
                                    code="bad_winding")
    scheme = str(req.get("modulation_scheme") or "spwm").strip().lower()
    if scheme not in MODULATION_SCHEMES:
        raise ControllerRefusal("modulation_scheme must be "
                                + " or ".join(MODULATION_SCHEMES),
                                ["modulation_scheme"])
    m_linear = 2.0 / math.sqrt(3.0) if scheme == "svpwm" else 1.0

    sd = str(req.get("star_delta") or "star").strip().lower()
    device = str(req.get("device") or "").strip()
    try:
        card = get_device(device)
    except CardError as exc:
        raise ControllerRefusal(str(exc), ["device"], code="unknown_device")

    tech = str(card.doc.get("technology") or "sic_mosfet").strip().lower()
    if tech not in MOSFET_TECHNOLOGIES and tech not in IGBT_TECHNOLOGIES:
        raise ControllerRefusal(
            f"{card.part} is a {tech} card: the loss models are the synchronous-"
            "rectifying MOSFET (" + ", ".join(MOSFET_TECHNOLOGIES) + ") and the "
            "IGBT module with its anti-parallel diode (" + ", ".join(IGBT_TECHNOLOGIES)
            + "); this technology is not modelled",
            ["device"], code="technology_not_modelled")

    n_par = int(_f(req.get("devices_parallel"), "devices_parallel", default=1,
                   positive=True))
    v_dc = _f(req.get("v_dc_V"), "v_dc_V", positive=True)
    if v_dc > card.v_dss_V:
        raise ControllerRefusal(
            f"the DC link is {v_dc:.0f} V and {card.part} blocks "
            f"{card.v_dss_V:.0f} V — this controller cannot be built",
            ["v_dc_V"], code="bus_over_vdss")

    preset = str(req.get("topology") or "one_3ph").strip().lower()
    # SIX-PHASE WINDING (owner 2026-09-28): the machine has two in-phase
    # 3-phase sets, so the controller is two 3-phase inverters — selected
    # here, whatever a saved 3-phase topology says (only an explicit H-bridge
    # or custom map keeps its own coil->bridge assignment).
    coil_sets = None
    six_slot_set = None if standalone else req.get("_six_slot_set")
    if six_slot_set:
        coil_sets = {c.index: int(six_slot_set[(c.slot_go - 1) % len(six_slot_set)])
                     for c in coils}
        if preset not in ("h_bridge", "custom", "two_3ph_sets"):
            preset = "two_3ph_sets"
    set_split = str(req.get("set_split") or "series_split").strip().lower()
    if set_split not in SET_SPLITS:
        raise ControllerRefusal("set_split must be " + " or ".join(SET_SPLITS),
                                ["set_split"])
    try:
        topo = build_topology(
            preset=preset, coils=coils, star_delta=sd, device=card.part,
            devices_parallel=n_par, v_dc_V=v_dc,
            h_bridge_modulation=str(req.get("h_bridge_modulation") or "unipolar"),
            mapping=req.get("mapping"),
            devices_parallel_by_bridge=req.get("devices_parallel_by_bridge"),
            coil_sets=coil_sets)
    except TopologyError as exc:
        raise ControllerRefusal(str(exc), ["topology", "mapping",
                                           "devices_parallel_by_bridge"],
                                code="bad_topology")

    if standalone and len(topo.bridges) == 2 and shift_req is not None:
        topo.bridges[1].phase_shift_deg = float(shift_req) % 360.0
        topo.notes.append(
            f"standalone run: two independent 3-phase inverters, set 2 at "
            f"{float(shift_req):g} deg electrical from set 1 (typed), each leg "
            "at the typed phase current and modulation index")

    # ── the operating point ────────────────────────────────────────────────
    i_ph = _f(req.get("i_phase_rms_A"), "i_phase_rms_A", positive=True)
    if standalone:
        m_sa = _f(req.get("modulation_index"), "modulation_index", positive=True)
        pf_sa = _f(req.get("power_factor"), "power_factor", positive=True)
        if pf_sa > 1.0:
            raise ControllerRefusal(f"power_factor must be at most 1; got {pf_sa:g}",
                                    ["power_factor"])
        req["p_ac_W"] = (len(topo.bridges) * 3.0
                         * (m_sa * float(req["v_dc_V"]) / (2.0 * math.sqrt(2.0)))
                         * i_ph * pf_sa)
    p_ac = _f(req.get("p_ac_W"), "p_ac_W", positive=True)
    f_el = _f(req.get("f_elec_hz"), "f_elec_hz", positive=True)
    f_sw = _f(req.get("f_carrier_hz"), "f_carrier_hz", positive=True)
    eta_shaft = req.get("efficiency_shaft")
    eta_shaft = None if eta_shaft is None else _f(eta_shaft, "efficiency_shaft",
                                                  positive=True)

    root3 = math.sqrt(3.0)
    i_leg_3ph = i_ph * (root3 if sd == "delta" else 1.0)

    # ── the three-phase modulation (2026-09-26) ────────────────────────────
    # modulation_scheme (standalone form, 2026-09-28) is the same choice as
    # pwm_modulation: spwm -> sine, svpwm -> svpwm; an explicit
    # pwm_modulation wins.
    pmod = str(req.get("pwm_modulation")
               or {"spwm": "sine", "svpwm": "svpwm"}[scheme]).strip().lower()
    if pmod not in PWM_LINEAR_LIMIT:
        raise ControllerRefusal(
            "pwm_modulation must be " + " or ".join(PWM_LINEAR_LIMIT)
            + f"; got {req.get('pwm_modulation')!r}", ["pwm_modulation"],
            code="bad_modulation")
    if pmod != "sine" and not any(b.kind == "three_phase_2l"
                                  for b in topo.bridges):
        raise ControllerRefusal(
            f"pwm_modulation {pmod!r} is a zero sequence shared by the three "
            "legs of a three-phase bridge, and this topology has none (every "
            "coil is on its own H-bridge) — use sine with the H-bridge's own "
            "unipolar/bipolar choice", ["pwm_modulation", "topology"],
            code="modulation_needs_three_phase")
    m_lin = PWM_LINEAR_LIMIT[pmod]

    m_req = req.get("modulation_index")
    pf_req = req.get("power_factor")
    if m_req is not None:
        m = _f(m_req, "modulation_index", positive=True)
        s_total = 3.0 * (m * v_dc / (2.0 * math.sqrt(2.0))) * i_leg_3ph
        if standalone:
            s_total *= len(topo.bridges)
        pf = p_ac / s_total if s_total > 0 else 0.0
    elif pf_req is not None:
        pf = _f(pf_req, "power_factor", positive=True)
        s_total = p_ac / pf
        m = s_total * 2.0 * math.sqrt(2.0) / (3.0 * v_dc * i_leg_3ph)
    else:
        raise ControllerRefusal(
            "send modulation_index (the duty's own inverter block carries it) "
            "or power_factor — the bridge's duty cycle cannot be guessed from "
            "the current alone", ["modulation_index", "power_factor"],
            code="missing_modulation")
    warnings: List[str] = []
    if pf > 1.0 + 1e-6:
        warnings.append(
            f"the stated modulation index {m:.3f} and the leg current "
            f"{i_leg_3ph:.0f} A give less apparent power than the "
            f"{p_ac / 1e3:.0f} kW this duty draws (power factor {pf:.3f} > 1): "
            "one of the three does not belong to this operating point")
        pf = 1.0
    if m > m_lin:
        warnings.append(
            f"modulation index {m:.3f} > {m_lin:.4g} — the bridge is "
            f"OVERMODULATED for {pmod} modulation (linear to {m_lin:.4g}); the "
            "switching functions this model integrates are not what such a "
            "bridge does, and the losses below read low")
    phi_deg = math.degrees(math.acos(min(max(pf, -1.0), 1.0)))
    # ── POWER DIRECTION (owner 2026-09-28) ─────────────────────────────────
    # Consumer (motor) reference arrows throughout.  A motor draws P > 0 with
    # the current lagging the voltage by phi; a generator on an active
    # rectifier delivers P < 0 while its inductance still draws reactive
    # power from the bridge (Q > 0), so the current lags by 180 - phi.
    direction = str(req.get("power_direction") or "motor").strip().lower()
    if direction not in POWER_DIRECTIONS:
        raise ControllerRefusal("power_direction must be motor or generator; got "
                                f"{req.get('power_direction')!r}", ["power_direction"],
                                code="bad_direction")
    lag_deg = phi_deg if direction == "motor" else 180.0 - phi_deg

    coils_per_phase = max(1, len(coils) // 3)
    v_machine_phase_rms = ((p_ac / pf) / (3.0 * i_ph
                                           * (len(topo.bridges) if standalone else 1))
                           if (pf > 0 and i_ph > 0) else 0.0)
    # ── the winding's parallel paths (2026-09-27) ──────────────────────────
    # A phase of C coils is wired as n_series x n_parallel = C.  The FEM puts
    # I_phase / n_parallel through every coil at V_phase / n_series across
    # it.  Until 2026-09-27 this module took every winding as all-series, so
    # on a 2P machine (L155) the H-bridge per coil was costed at TWICE its
    # real coil current (docs/SIX_COIL_STUDY_2026-09-27.md §5).
    a_par = int(_f(req.get("winding_n_parallel"), "winding_n_parallel",
                   default=1, positive=True))
    if coils_per_phase % a_par:
        raise ControllerRefusal(
            f"winding_n_parallel = {a_par} does not divide the "
            f"{coils_per_phase} coil(s) per phase of this winding",
            ["winding_n_parallel"], code="bad_winding")
    n_ser_path = coils_per_phase // a_par
    i_coil_rms = i_ph / a_par
    v_coil_rms = v_machine_phase_rms / n_ser_path

    def _bridge_wiring(k: int) -> Tuple[int, int]:
        """(paths, series coils) of a bridge terminal holding k coils.

        The machine's own series string is kept when the bridge holds whole
        paths (k a multiple of n_series); otherwise the k coils are one
        series string.  Every coil still carries I_phase / n_parallel."""
        k = max(int(k), 1)
        if k % n_ser_path == 0:
            return k // n_ser_path, n_ser_path
        return 1, k

    # ── per-bridge leg currents and modulation ─────────────────────────────
    n_3ph = sum(1 for b in topo.bridges if b.kind == "three_phase_2l")
    legs_spec: Dict[Tuple[str, str], Dict[str, float]] = {}
    wiring_notes: List[str] = []
    for b in topo.bridges:
        if b.kind == "three_phase_2l":
            if set_split == "independent":
                # standalone: every inverter a full 3-phase set
                i_b, m_b = i_leg_3ph, m
            elif a_par == 1:
                # all-series winding: the legacy reading, bit for bit
                if n_3ph >= 2 and set_split == "power_split":
                    i_b, m_b = i_leg_3ph / n_3ph, m
                elif n_3ph >= 2:
                    i_b, m_b = i_leg_3ph, m / n_3ph
                else:
                    i_b, m_b = i_leg_3ph, m
            else:
                k_leg = max(len(lg.coils) for lg in b.legs)
                p_b, s_b = _bridge_wiring(k_leg)
                i_b = p_b * i_coil_rms * (root3 if sd == "delta" else 1.0)
                m_b = m * s_b / n_ser_path
                wiring_notes.append(
                    f"{b.id}: {k_leg} coil(s) per leg as {s_b}S-{p_b}P of the "
                    f"{n_ser_path}S-{a_par}P winding, {i_coil_rms:.1f} A per "
                    "coil")
            b.modulation = {"sine": "sine_triangle", "svpwm": "svpwm",
                            "third_harmonic": "third_harmonic"}[pmod]
            for k, lg in enumerate(b.legs):
                legs_spec[(b.id, lg.name)] = {
                    "i_peak_A": i_b * math.sqrt(2.0),
                    "i_phase_deg": -120.0 * k + b.phase_shift_deg,
                    "v_phase_deg": -120.0 * k + b.phase_shift_deg + lag_deg,
                    "m": m_b,
                }
        else:                                        # H-bridge
            p_b, s_b = _bridge_wiring(len(b.coils))
            i_hb = p_b * i_coil_rms
            m_b = ((s_b * v_coil_rms) * math.sqrt(2.0) / v_dc) if v_dc > 0 else 0.0
            if a_par > 1 or len(b.coils) > 1:
                wiring_notes.append(
                    f"{b.id}: {len(b.coils)} coil(s) as {s_b}S-{p_b}P, "
                    f"{i_hb:.1f} A at {s_b * v_coil_rms:.1f} V rms")
            base = b.phase_shift_deg
            for k, lg in enumerate(b.legs):
                legs_spec[(b.id, lg.name)] = {
                    "i_peak_A": i_hb * math.sqrt(2.0) * (1 if k == 0 else -1),
                    "i_phase_deg": base,
                    "v_phase_deg": base + lag_deg + (0.0 if k == 0 else 180.0),
                    "m": m_b,
                }
    m_by_bridge = {b.id: legs_spec[(b.id, b.legs[0].name)]["m"]
                   for b in topo.bridges}
    def _lin(b: Bridge) -> float:
        return m_lin if b.kind == "three_phase_2l" else 1.0
    over = [b.id for b in topo.bridges if m_by_bridge[b.id] > _lin(b)]
    if over:
        warnings.append(
            "bridge(s) " + ", ".join(over) + " need a modulation index above "
            "their linear limit (" + ", ".join(
                f"{b.id} {_lin(b):.4g}" for b in topo.bridges if b.id in over)
            + f") on a {v_dc:.0f} V link — this topology cannot make the "
            "voltage this operating point needs without overmodulation or a "
            "higher bus")

    if tech in IGBT_TECHNOLOGIES:
        # IGBT/diode modules: the device model, the two-junction thermal loop
        # and the response are inverter.igbt's; everything above is shared.
        from motor_ai_sim.inverter.igbt import solve_igbt_controller
        return solve_igbt_controller({
            "req": req, "card": card, "topo": topo, "legs_spec": legs_spec,
            "m_by_bridge": m_by_bridge, "warnings": warnings, "v_dc": v_dc,
            "f_el": f_el, "f_sw": f_sw, "p_ac": p_ac, "pmod": pmod,
            "direction": direction, "n_par": n_par, "eta_shaft": eta_shaft,
            "m": m, "m_lin": m_lin, "pf": pf, "phi_deg": phi_deg,
            "lag_deg": lag_deg, "i_leg_3ph": i_leg_3ph, "i_ph": i_ph,
            "sd": sd, "standalone": standalone, "scheme": scheme,
            "m_linear": m_linear, "v_machine_phase_rms": v_machine_phase_rms,
            "v_coil_rms": v_coil_rms, "coils_per_phase": coils_per_phase,
            "a_par": a_par, "i_coil_rms": i_coil_rms,
            "wiring_notes": wiring_notes,
            "set_split_out": ((set_split if a_par == 1 else "winding")
                              if n_3ph >= 2 else None)})

    # ── the thermal loop ───────────────────────────────────────────────────
    plate = _build_cooling(req.get("cooling") or {})
    r_tim, tim_basis = tim_default(card)
    if req.get("r_tim_k_w") is not None:
        r_tim, tim_basis = _f(req.get("r_tim_k_w"), "r_tim_k_w"), "the request"
    r_spread = _f(req.get("r_spread_k_w"), "r_spread_k_w", default=0.0)
    r_jc = card.r_th_jc_k_w
    if r_jc is None:
        # The datasheet prints no R_th(j-c) (card's `unpublished` note): the
        # junction temperature cannot be solved without one, so it must come
        # from the request as a STATED assumption — never a default here.
        if req.get("r_th_jc_k_w") is None:
            raise ControllerRefusal(
                f"{card.part}: the datasheet publishes no R_th(j-c) "
                f"({card.r_th_jc_unpublished}) — send r_th_jc_k_w (per switch, "
                "K/W) as a stated assumption to solve the junction temperature",
                ["r_th_jc_k_w"], code="r_th_jc_unpublished")
        r_jc = _f(req.get("r_th_jc_k_w"), "r_th_jc_k_w", positive=True)
        warnings_rth = (f"R_th(j-c) = {r_jc:g} K/W is the REQUEST's assumption: "
                        f"{card.part}'s datasheet does not publish it")
    else:
        warnings_rth = None
    cooling_mode = str(plate.as_dict().get("mode") or "liquid")
    direct = card.direct_liquid_cooled
    if direct:
        if not isinstance(plate, ColdPlate):
            raise ControllerRefusal(
                f"{card.part} is cooled by the liquid itself (pin fins in the "
                "coolant): its datasheet gives only junction to fluid, so an "
                "air-cooled answer does not exist — choose liquid cooling",
                ["cooling.mode"], code="direct_liquid_module")
        r_tim = r_spread = 0.0          # inside R_th(j-f), nothing to add
        tim_basis = tim_default(card)[1]
        _q_ref = card.r_th_jf_test_flow_lpm
        _q = plate._per_plate_flow_lpm()
        if (_q_ref is not None and _q < _q_ref - 1e-9) \
                or not str(plate.coolant).startswith("water_glycol_50"):
            warnings.append(
                f"{card.part}: R_th(j-f) = {r_jc:g} K/W is the datasheet's, "
                "measured with 50/50 water-glycol"
                + (f" at {_q_ref:g} L/min" if _q_ref is not None else "")
                + f"; this run has {plate.coolant} at {_q:g} L/min per module "
                "and the value is NOT corrected — a smaller flow means a "
                "hotter junction")
        if plate.r_override_k_w is not None:
            warnings.append(
                f"{card.part} has no cold plate (its pin fins stand in the "
                "coolant): the stated plate resistance is not used")
            plate = replace(plate, r_override_k_w=None, r_override_coolant=None,
                            r_override_flow_lpm=None)
    else:
        warnings += _interface_warnings(card, r_tim + r_spread)

    dead_us = _f(req.get("dead_time_us"), "dead_time_us",
                 default=DEFAULT_DEAD_TIME_US)
    if dead_us < 0.0:
        raise ControllerRefusal("dead_time_us cannot be negative", ["dead_time_us"])
    dead_s = dead_us * 1e-6
    v_gs_on = _f(req.get("v_gs_on_V"), "v_gs_on_V",
                 default=card.v_gs_on_default_V)
    v_gs_off = _f(req.get("v_gs_off_V"), "v_gs_off_V",
                  default=card.v_gs_off_default_V)
    r_g = req.get("r_g_ext_ohm")
    r_g = card.r_g_ref_ohm if r_g is None else _f(r_g, "r_g_ext_ohm")
    # Owner 2026-09-23: the switching energies may come from the vendor's
    # SPICE model instead of the datasheet curves — an OPTIONAL second
    # source, default "datasheet" (the card's own ``switching_source`` field
    # decides when the request does not).  R_G,off and L_sigma only select
    # the SPICE table's driver/layout set.
    sw_src = str(req.get("switching_source") or card.switching_source_default()
                 ).strip().lower()
    if sw_src not in SWITCHING_SOURCES:
        raise ControllerRefusal("switching_source must be "
                                + " or ".join(SWITCHING_SOURCES),
                                ["switching_source"])
    if sw_src == "spice" and card.switching_table() is None:
        raise ControllerRefusal(
            f"switching_source 'spice': {card.part} has no SPICE switching "
            "table (build it with scripts/spice_build_tables.py)",
            ["switching_source", "device"], code="no_spice_table")
    r_g_off = req.get("r_g_off_ext_ohm")
    r_g_off = None if r_g_off is None else _f(r_g_off, "r_g_off_ext_ohm")
    l_sig = req.get("l_sigma_nH")
    l_sig = None if l_sig is None else _f(l_sig, "l_sigma_nH", positive=True)
    policy = str(req.get("e_oss_policy") or "included_in_eon").strip().lower()
    if policy not in E_OSS_POLICIES:
        raise ControllerRefusal("e_oss_policy must be "
                                + " or ".join(E_OSS_POLICIES), ["e_oss_policy"])

    setups: Dict[str, wf.ModulatorSetup] = {}
    interleave = carrier_shifts(req, topo)
    for b in topo.bridges:
        setups[b.id] = wf.ModulatorSetup(
            f_elec_hz=f_el, f_carrier_hz=f_sw, v_dc_V=v_dc,
            modulation_index=m_by_bridge[b.id],
            samples_per_carrier=int(req.get("samples_per_carrier") or 24),
            dead_time_s=dead_s, carrier_shift_deg=interleave.get(b.id, 0.0),
            modulation=(pmod if b.kind == "three_phase_2l" else "sine"))
    u = setups[topo.bridges[0].id].grid()
    leg_current: Dict[Tuple[str, str], np.ndarray] = {}
    for (bid, lname), spec in legs_spec.items():
        leg_current[(bid, lname)] = spec["i_peak_A"] * np.sin(
            2.0 * math.pi * u + math.radians(spec["i_phase_deg"]))

    t_cap = card.t_j_curve_max_c()
    t_j = float(req.get("t_j_start_c") or (plate.t_in_c + 20.0))
    iters = 0
    clamped = False
    diverged = False
    per_leg: Dict[Tuple[str, str], Dict[str, Any]] = {}
    p_total = 0.0
    # Module leads (terminals - chip): the leg current always runs through one
    # switch position.  Their heat reaches the plate or the coolant and the
    # efficiency, never the junction (the same rule as the IGBT modules).
    r_lead = card.r_lead_ohm if bool(req.get("include_lead_resistance", True)) else 0.0
    t_case = plate.t_in_c
    t_cool_mean = plate.t_in_c
    ct: Optional[Dict[str, float]] = None
    cp: Dict[str, Any] = {}
    r_dev = r_jc + r_tim + r_spread
    while True:
        iters += 1
        t_eval = min(t_j, t_cap)
        clamped = clamped or (t_j > t_cap + 1e-9)
        # ``t_case`` here is the PREVIOUS pass's case-temperature estimate
        # (seeded at the cooling object's own inlet/ambient) — only
        # ``AirStillCooling`` reads it (natural convection depends on the
        # wall), the liquid/forced-air films ignore it, and recomputing
        # ``cp`` on every pass for those two is harmless: they are
        # temperature-independent, so this reproduces the pre-2026-09-22
        # ColdPlate-only result bit-for-bit.
        cp = plate.resistance(t_wall_c=t_case)
        if direct:
            # the fluid itself is the reference of R_th(j-f); the cooling
            # object still gives its mass flow, so its own temperature rise
            cp = {**cp, "r_k_w": 0.0, "r_film_per_device_k_w": 0.0,
                  "basis": (f"{card.part}: direct liquid cooling, R_th(j-f) runs "
                            "from the junction to the fluid — no plate, no "
                            "interface")}
        r_dev = r_jc + r_tim + r_spread + float(cp.get("r_film_per_device_k_w") or 0.0)
        per_leg = {}
        p_total = 0.0
        for b in topo.bridges:
            for lg in b.legs:
                key = (b.id, lg.name)
                res = _leg_losses(card=card, i_leg=leg_current[key],
                                  n_par=b.devices_parallel, f_sw=f_sw,
                                  t_j_c=t_eval, v_dc=v_dc, v_gs_on=v_gs_on,
                                  v_gs_off=v_gs_off, r_g=r_g,
                                  dead_time_s=dead_s, e_oss_policy=policy,
                                  switching_source=sw_src, r_g_off=r_g_off,
                                  l_sigma_nH=l_sig)
                res["p_lead_W"] = (float(np.mean(leg_current[key] ** 2)) * r_lead
                                   / max(int(b.devices_parallel), 1))
                per_leg[key] = res
                p_total += res["p_total_W"] + res["p_lead_W"]
        if getattr(plate, "plumbing", "shared") in ("parallel", "series"):
            ct = plate.case_temperature(p_total, cp)
            t_cool_mean, t_case = ct["t_coolant_mean_c"], ct["t_case_c"]
            rise = ct["rise_total_K"]
        else:
            m_dot = float(cp.get("m_dot_kg_s") or 0.0)
            cpj = float(cp.get("cp_j_kgk") or 1.0)
            rise = p_total / (m_dot * cpj) if m_dot * cpj > 0 else 0.0
            t_cool_mean = plate.t_in_c + 0.5 * rise
            t_case = t_cool_mean + p_total * float(cp["r_k_w"])
            ct = None
        p_dev_max = max((r["p_total_W"] / (2 * max(int(b.devices_parallel), 1))
                         for b in topo.bridges for lg in b.legs
                         for r in [per_leg[(b.id, lg.name)]]), default=0.0)
        t_new = t_case + p_dev_max * r_dev
        if t_new > card.t_j_max_c + 200.0:
            # Thermal runaway of the ITERATION, which is the model's way of
            # saying the design has no steady state: R_DS(on) rises faster with
            # T_j than the coldplate can take the heat away.  Stop, report the
            # last honest state, refuse.
            t_j, diverged = t_new, True
            break
        if abs(t_new - t_j) < TOL_K or iters >= _MAX_ITER:
            t_j = t_new
            break
        t_j = t_j + 0.6 * (t_new - t_j)          # damped, R(T) is convex
    converged = iters < _MAX_ITER and not diverged

    if f_el < LOW_OUTPUT_HZ and not diverged:
        hold = (0.0, 0.0)
        for b in topo.bridges:
            npb = max(int(b.devices_parallel), 1)
            i_top = max(abs(legs_spec[(b.id, lg.name)]["i_peak_A"]) for lg in b.legs)
            h = _leg_losses(card=card, i_leg=np.full(4, i_top), n_par=npb, f_sw=f_sw,
                            t_j_c=min(t_j, t_cap), v_dc=v_dc, v_gs_on=v_gs_on,
                            v_gs_off=v_gs_off, r_g=r_g, dead_time_s=dead_s,
                            e_oss_policy=policy, switching_source=sw_src,
                            r_g_off=r_g_off, l_sigma_nH=l_sig)
            d_on = min(0.5 * (1.0 + m_by_bridge[b.id]), 1.0)
            p_d = (d_on * h["p_conduction_W"] + h["p_switching_on_W"]
                   + h["p_switching_off_W"] + h["p_e_oss_W"]) / npb
            hold = max(hold, (t_case + p_d * r_dev, p_d))
        warnings.append(standstill_warning(
            f_el=f_el, p_dev_W=hold[1], t_hold_c=hold[0], t_avg_c=t_j,
            t_lim_c=card.t_j_max_c))

    # ── per switch / per device / per bridge ───────────────────────────────
    bridges_out: List[Dict[str, Any]] = []
    split: Dict[str, float] = {"conduction_W": 0.0, "third_quadrant_W": 0.0,
                               "switching_W": 0.0, "e_oss_W": 0.0, "lead_W": 0.0}
    t_j_max_seen = -1e9
    i_dev_max = 0.0
    card_notes: List[str] = []
    for b in topo.bridges:
        legs_out = []
        pb = 0.0
        for lg in b.legs:
            r = per_leg[(b.id, lg.name)]
            npb = max(int(b.devices_parallel), 1)
            p_sw_each = r["p_total_W"] / 2.0          # the leg's two switches
            p_dev = p_sw_each / npb
            tj = t_case + p_dev * r_dev
            t_j_max_seen = max(t_j_max_seen, tj)
            i_dev_max = max(i_dev_max, r["i_device_rms_A"])
            if not card_notes:
                card_notes = list(r["notes"])
            pb += r["p_total_W"] + r["p_lead_W"]
            split["lead_W"] += r["p_lead_W"]
            for k in ("conduction", "third_quadrant", "switching"):
                split[k + "_W"] += r["p_" + k + "_W"]
            split["e_oss_W"] += r["p_e_oss_W"]
            legs_out.append({
                "leg": lg.name, "coils": list(lg.coils),
                "i_leg_rms_A": round(r["i_leg_rms_A"], 1),
                "i_switch_rms_A": round(r["i_switch_rms_A"], 1),
                "i_device_rms_A": round(r["i_device_rms_A"], 1),
                "i_device_peak_A": round(r["i_device_peak_A"], 1),
                "p_conduction_W": round(r["p_conduction_W"], 1),
                "p_lead_W": round(r["p_lead_W"], 1),
                "p_third_quadrant_W": round(r["p_third_quadrant_W"], 1),
                "p_switching_W": round(r["p_switching_W"], 1),
                "p_switching_on_W": round(r["p_switching_on_W"], 1),
                "p_switching_off_W": round(r["p_switching_off_W"], 1),
                "p_switching_recovery_W": round(r["p_switching_recovery_W"], 1),
                "p_e_oss_W": round(r["p_e_oss_W"], 1),
                "p_leg_W": round(r["p_total_W"], 1),
                "p_switch_W": round(p_sw_each, 1),
                "p_device_W": round(p_dev, 2),
                "t_j_c": round(tj, 1),
                "r_ds_on_mohm": round(r["r_ds_on_mohm"], 2),
            })
        d = b.as_dict()
        d.update({"legs": legs_out, "p_loss_W": round(pb, 1),
                  "modulation_index": round(m_by_bridge[b.id], 4)})
        bridges_out.append(d)

    # ── DC link ────────────────────────────────────────────────────────────
    states, currents, avg_states = [], [], []
    for b in topo.bridges:
        v_ph = {lg.name: legs_spec[(b.id, lg.name)]["v_phase_deg"] for lg in b.legs}
        on = wf.bridge_states(b, setups[b.id], u, v_ph)
        avg = wf.bridge_states(b, setups[b.id], u, v_ph, average=True)
        for lg in b.legs:
            states.append(on[lg.name])
            avg_states.append(avg[lg.name])
            currents.append(leg_current[(b.id, lg.name)])
    # the bus MEAN takes the cell-exact on-times (the grid-snapped `states`
    # bias it at low modulation) and the bridge's own loss; the ripple stays
    # on the pulses
    dc = wf.dc_link_current(states, currents, mean_states=avg_states,
                            p_loss_W=p_total, v_dc_V=v_dc)
    # Which way the leg current flows through its switch: forward (first
    # quadrant) while the conducting switch carries it drain->source, REVERSE
    # (third quadrant — the channel in synchronous rectification, the diode
    # of an IGBT/diode pair) otherwise.  i > 0 leaves the leg: forward in the
    # high side (s = 1), reverse in the low side (s = 0); i < 0 the opposite.
    _sq = _rv = 0.0
    for s_, i_ in zip(states, currents):
        i2 = i_ ** 2
        _sq += float(np.sum(i2))
        _rv += float(np.sum(i2 * (((s_ > 0.5) & (i_ < 0)) | ((s_ <= 0.5) & (i_ > 0)))))
    reverse_share = (_rv / _sq) if _sq > 0 else 0.0

    # ── the datasheet limits, and the verdicts that follow from them ───────
    i_pk_dev = max((per_leg[(b.id, lg.name)]["i_device_peak_A"]
                    for b in topo.bridges for lg in b.legs), default=0.0)
    limits = limit_rows(
        card=card, v_dc_V=v_dc, t_case_c=min(t_case, t_cap),
        t_j_c=t_j_max_seen, i_device_rms_A=i_dev_max,
        i_device_peak_A=i_pk_dev,
        i_device_reverse_peak_A=(i_pk_dev if dead_us > 0 else 0.0),
        v_gs_on_V=v_gs_on, v_gs_off_V=v_gs_off, dead_time_us=dead_us)

    violations: List[str] = []
    for r in limits:
        if r["verdict"] == "fail":
            violations.append(
                f"{r['name']}: {r['value']} {r['unit']} against the "
                f"{card.part} limit of {r['limit']} {r['unit']}"
                + (f" — {r['note']}" if r["note"] else ""))
        elif r["verdict"] == "warn":
            warnings.append(f"{r['name']}: {r['note']}")
    if diverged:
        violations.append(
            "THERMAL RUNAWAY: the junction temperature has no steady state "
            "here — R_DS(on) rises with T_j faster than this coldplate removes "
            "the heat, so the loop diverges instead of settling")
    elif not converged:
        violations.append(f"the junction temperature did not settle within "
                          f"{_MAX_ITER} iterations")
    if clamped:
        warnings.append(
            f"the junction temperature ran past the hottest point the "
            f"{card.part} card tabulates ({t_cap:.0f} degC), so the device "
            f"characteristics were held at that value; the T_j reported is the "
            f"unclamped one and it is a LOWER bound")
    if warnings_rth:
        warnings.append(warnings_rth)
    warnings += out_of_data_warnings(card.part, per_leg.values())

    if sw_src == "spice" and card.spice_deviation_line():
        warnings.append(f"{card.part}: {card.spice_deviation_line()} — used as is "
                        "(uniform SPICE basis; a vendor model is never tuned)")

    # ── efficiency ─────────────────────────────────────────────────────────
    # motor: P_ac is the bridge's OUTPUT; generator: its INPUT (what the
    # machine delivers), and the link receives P_ac - P_loss.
    if direction == "generator":
        eta_inv = (p_ac - p_total) / p_ac if p_ac > 0 else None
    else:
        eta_inv = p_ac / (p_ac + p_total) if (p_ac + p_total) > 0 else None
    eta_wall = (eta_inv * eta_shaft) if (eta_inv and eta_shaft) else None

    ripple_out = _ripple_block(req, topo=topo, legs_spec=legs_spec,
                               m_by_bridge=m_by_bridge, m=m, i_leg_3ph=i_leg_3ph,
                               v_dc=v_dc, f_el=f_el, f_sw=f_sw, pmod=pmod,
                               lag_deg=lag_deg, sd=sd, warnings=warnings)

    # ── the waveform the motor sees ────────────────────────────────────────
    # The PICTURE gets its own, finer grid.  The loss integral does not need
    # the dead time resolved (it is integrated analytically from t_d), but the
    # chart is read for exactly one thing — the distortion at the current zero
    # crossings — and at the loss grid's resolution a 0.5 us window falls
    # between two samples and is invisible.  Four samples per dead-time window,
    # capped so the exported series stays small.
    base = setups[topo.bridges[0].id]
    spc = base.samples_per_carrier
    if dead_s > 0.0:
        spc = max(spc, min(400, int(math.ceil(4.0 / (dead_s * f_sw)))))
    st0 = wf.ModulatorSetup(
        f_elec_hz=base.f_elec_hz, f_carrier_hz=base.f_carrier_hz,
        v_dc_V=base.v_dc_V, modulation_index=base.modulation_index,
        samples_per_carrier=spc, dead_time_s=dead_s,
        modulation=base.modulation)
    t_draw = min(t_j_max_seen, t_cap)
    spice_static = sw_src == "spice" and card.static_table() is not None
    # the per-leg verdict of the SPICE-vs-datasheet check (2026-11-03): a table
    # outside the tolerance is not used for the chart either
    spice_3q = spice_static and all(r.get("third_quadrant_source") == "spice_static"
                                    for r in per_leg.values())
    spice_static = spice_static and all(r.get("conduction_source") == "spice_static"
                                        for r in per_leg.values())
    r_ds = (float(np.mean([r["r_ds_on_mohm"] for r in per_leg.values()])) * 1e-3
            if spice_static else card.r_ds_on_ohm(t_draw, v_gs_on))

    def _vsd1(i_dev: float) -> float:
        return (card.v_sd_spice_V(i_dev, t_draw, v_gs_off) if spice_3q
                else card.v_sd_V(i_dev, t_draw, v_gs_off))

    def _v_sd(arr: np.ndarray) -> np.ndarray:
        n0 = max(int(topo.bridges[0].devices_parallel), 1)
        return np.array([_vsd1(float(x) / n0) for x in arr])

    dead_n = wf.dead_samples_for(st0)
    if dead_us > 0 and dead_n < 1:
        warnings.append(
            f"the {dead_us:g} us dead time is shorter than one sample of the "
            "waveform grid, so it is not drawn on the chart; the LOSS it causes "
            "is integrated analytically and IS in the numbers")
    waves = wf.coil_waveforms(
        bridges=topo.bridges, setup=st0, legs=legs_spec,
        r_ds_ohm=(r_ds + r_lead) / max(n_par, 1),
        v_sd=_v_sd, dead_samples=dead_n, carrier_shift_deg=interleave)
    # ── is the link high enough, and still on the empty pack ───────────────
    f_dt = min(2.0 * dead_s * f_sw, 1.0)
    r_mean = float(np.mean([r["r_ds_on_mohm"] for r in per_leg.values()])) * 1e-3

    def _drop_of(n: int) -> Callable[[float, float], float]:
        return lambda i, d: (((1.0 - f_dt) * r_mean + r_lead) * i / n
                             + (f_dt * _vsd1(i / n) if f_dt > 0.0 else 0.0))

    link_out = link_voltage_block(
        topo=topo, legs_spec=legs_spec, m_by_bridge=m_by_bridge, v_dc=v_dc,
        f_sw=f_sw, dead_s=dead_s, m_lin=m_lin, pmod=pmod, drop_of=_drop_of,
        pack_v_min=req.get("_pack_v_min_V"), warnings=warnings)
    waves["dead_time_error_V"] = round(
        float(dead_us * 1e-6 * st0.f_carrier_eff_hz
              * (v_dc + 2.0 * _vsd1(i_ph / a_par * math.sqrt(2.0)
                                    / max(n_par, 1)))), 2)

    # ── the R_th(j-a) cross-check, air-cooled modes only (owner's brief: a
    # PQFN/source-down part's path is pad -> PCB copper -> air; state clearly
    # which resistance the solve actually used) ────────────────────────────
    cooling_notes: List[str] = []
    if direct:
        cooling_notes.append(
            f"{card.part} is direct liquid cooled: T_j = mean coolant "
            f"temperature + P x R_th(j-f) {r_jc:g} K/W; no thermal interface "
            "and no cold plate exist in this path")
    if cooling_mode in ("air_forced", "air_still"):
        r_ja = card.r_th_ja_k_w
        if r_ja is not None:
            used = r_jc + r_tim + r_spread + float(cp.get("r_film_per_device_k_w") or 0.0)
            cooling_notes.append(
                f"{card.part} publishes R_th(j-a) = {r_ja:g} K/W as its own "
                "still-air limit"
                + (f" ({card.r_th_ja_note.strip()})" if card.r_th_ja_note else "")
                + f" — this solve does NOT use that number; it derates on "
                  f"R_th(j-c) {r_jc:g} + R_TIM {r_tim:g} + R_spread {r_spread:g} "
                  "(the PCB-copper-spreading path from the pad to THIS board, "
                  "a stated assumption, default 0 K/W unless given) + R_film "
                  f"from the chosen air correlation = {used:g} K/W per device; "
                  "the datasheet's R_th(j-a) is reported here only as a "
                  "cross-check, not an input")
        else:
            cooling_notes.append(
                f"{card.part} publishes no R_th(j-a) — no still-air "
                "cross-check is available for this device; the solve derates "
                "on R_th(j-c) + R_TIM + R_spread + R_film only")

    return {
        "ok": not violations,
        # ``feasible`` is the word the limit table answers: every published
        # limit of the chosen part is inside its number.  It is not the same
        # question as "did the solver converge" — that is `thermal.converged`.
        "feasible": not violations,
        "limits": limits,
        "limits_verdict": ("fail" if violations else
                           "warn" if any(r["verdict"] == "warn" for r in limits)
                           else "pass"),
        "device": card.part,
        "device_row": card.row(i_switch_rms_A=i_dev_max * max(n_par, 1)),
        "provenance": card.provenance(),
        "topology": topo.as_dict(),
        "set_split": ((set_split if a_par == 1 else "winding")
                      if n_3ph >= 2 else None),
        "bridges": bridges_out,
        "losses": {
            "conduction_W": round(split["conduction_W"] + split["lead_W"], 1),
            "lead_W": round(split["lead_W"], 1),        # inside conduction_W
            "third_quadrant_W": round(split["third_quadrant_W"], 1),
            "switching_W": round(split["switching_W"], 1),
            "e_oss_W": round(split["e_oss_W"], 1),
            "e_oss_reference_W": round(
                sum(per_leg[(b.id, lg.name)]["p_e_oss_reference_W"]
                    for b in topo.bridges for lg in b.legs), 1),
            "total_W": round(p_total, 1),
            "e_oss_policy": policy,
            "switching_energy_source": ("spice_table" if sw_src == "spice"
                                        else card.switching_energy_source()),
            "switching_source": sw_src,
            "switching_basis": ((card.switching_table() or {}).get("basis")
                                if sw_src == "spice" else "datasheet"),
            # 2026-09-27 uniform SPICE basis: one label for the whole loss
            # split, the fallback said as such, and the model's deviation
            "conduction_source": ("spice_static" if spice_static else "datasheet"),
            "third_quadrant_source": ("spice_static" if spice_3q else "datasheet"),
            "conduction_check": next((r.get("conduction_check") for r in per_leg.values()
                                      if r.get("conduction_check")), None),
            "basis_label": (
                (f"SPICE ({card.part} vendor model): switching"
                 + (", conduction" if spice_static else "")
                 + (", dead time" if spice_3q else "")
                 + ("; conduction from the datasheet R_DS(on)(T_j) — the SPICE static "
                    "table is outside the datasheet tolerance"
                    if card.static_table() is not None and not spice_static else ""))
                if sw_src == "spice" else
                ("datasheet (explicit choice; a SPICE table exists)"
                 if card.switching_table() is not None else
                 "datasheet FALLBACK — no runnable vendor model"
                 + (f" ({card.spice_availability().get('needs')})"
                    if card.spice_availability().get("needs") else ""))),
            "spice_deviation_line": (card.spice_deviation_line() if sw_src == "spice" else None),
            "spice_validation": (card.spice_validation() if sw_src == "spice" else None),
        },
        "thermal": {
            "t_j_max_c": round(t_j_max_seen, 1),
            "t_j_limit_c": card.t_j_max_c,
            "margin_K": round(card.t_j_max_c - t_j_max_seen, 1),
            "t_case_c": round(t_case, 1),
            "t_coolant_mean_c": round(t_cool_mean, 1),
            "t_coolant_in_c": plate.t_in_c,
            "coolant_rise_K": (round(ct["rise_total_K"], 2) if ct else
                               round(2.0 * (t_cool_mean - plate.t_in_c), 2)),
            "plumbing": ({k: round(v, 3) for k, v in ct.items()}
                         | {"mode": plate.plumbing, "n_plates": plate.n_plates,
                            "hottest_plate": ("the last in series"
                                              if plate.plumbing == "series"
                                              else "every branch alike")}
                         if ct else None),
            "r_th_jc_k_w": r_jc,
            "r_th_jc_basis": ("request_assumption" if warnings_rth
                              else card.r_th_jc_basis),
            "r_tim_k_w": r_tim, "r_tim_basis": tim_basis,
            "r_spread_k_w": r_spread,
            # what the published resistance runs to: the case (grease and a
            # plate follow), or the coolant itself (nothing follows)
            "r_th_reference": "fluid" if direct else "case",
            "r_coldplate_k_w": round(float(cp["r_k_w"]), 5),
            "r_film_per_device_k_w": round(
                float(cp.get("r_film_per_device_k_w") or 0.0), 5),
            "cooling_mode": cooling_mode,
            # "coldplate" is the pre-2026-09-22 key name, kept for every
            # reader that already looks for it (the report, the tab); it now
            # holds whichever cooling object solved this controller — a
            # liquid coldplate, a forced-air heatsink/plate, or a still-air
            # one — and its own ``mode`` field says which.
            "coldplate": {**plate.as_dict(),
                          **{k: (round(v, 4) if isinstance(v, float) else v)
                             for k, v in cp.items()}},
            "iterations": iters, "converged": converged, "tol_K": TOL_K,
        },
        "dc_link": {**{k: round(v, 1) for k, v in dc.items()},
                    "power_flow": ("link -> machine" if direction == "motor"
                                   else "machine -> link")},
        "power_direction": direction,
        "conduction_direction": {
            "reverse_share": round(reverse_share, 4),
            "forward_share": round(1.0 - reverse_share, 4),
            "note": ("share of every switch's I^2 carried in the third quadrant "
                     "(source->drain): with synchronous rectification it is the "
                     "channel either way, so the loss is unchanged; on an "
                     "IGBT/diode pair it would be the diode's share"),
        },
        "ripple": ripple_out,
        "link_voltage": link_out,
        "efficiency": {
            "inverter": None if eta_inv is None else round(eta_inv, 5),
            "inverter_definition": ("(P_ac - P_loss) / P_ac — generator: the "
                                    "machine's AC power in, the link's DC out"
                                    if direction == "generator" else
                                    "P_ac / (P_ac + P_loss) — motor: DC in, AC out"),
            "shaft": None if eta_shaft is None else round(eta_shaft, 5),
            "wall_to_shaft": None if eta_wall is None else round(eta_wall, 5),
            # THE SAME PRODUCT, READ THE OTHER WAY ON A GENERATOR (2026-10-30):
            # the shaft efficiency is P_ac / P_shaft and the inverter's
            # P_dc / P_ac, so their product is shaft -> DC link.  The key keeps
            # its name for every reader; the direction is stated beside it.
            "wall_to_shaft_direction": ("shaft -> DC link" if direction
                                        == "generator" else
                                        "DC link -> shaft"),
            **({"shaft_to_dc": None if eta_wall is None else round(eta_wall, 5)}
               if direction == "generator" else {}),
            # WHY it is absent, when it is: never a silent blank — the route
            # (``routes/controller.py::_duty_defaults``) hands back the one
            # reason it could not form even the electromagnetic shaft
            # efficiency (no bearings AND no rotor power/loss on this
            # record); a caller that skipped the route (a raw API call with
            # no ``efficiency_shaft``) gets the generic sentence instead.
            "note": (("shaft-to-DC (generator) = the ONE shaft efficiency of "
                      "this duty's record (P_ac / P_shaft; report.shaft_view: "
                      "bearings + windage onto the shaft where a bearing model "
                      "is assigned, the electromagnetic shaft efficiency "
                      "otherwise) x inverter efficiency (P_dc / P_ac); "
                      "reported under wall_to_shaft and shaft_to_dc"
                      if direction == "generator" else
                      "wall-to-shaft = inverter efficiency x the ONE shaft "
                      "efficiency of this duty's record (report.shaft_view: "
                      "bearings + windage off the shaft where a bearing model "
                      "is assigned, the electromagnetic shaft efficiency "
                      "otherwise)") if eta_shaft is not None else
                     (req.get("_efficiency_shaft_note")
                      or "no shaft efficiency is known for this point — "
                         "wall-to-shaft could not be computed")),
        },
        "point": {
            "i_phase_rms_A": round(i_ph, 1),
            "i_leg_rms_3ph_A": round(i_leg_3ph, 1),
            # The connection is the MOTOR's, never this module's: it comes from
            # the duty's own record and the route reports where it came from
            # (owner 2026-09-22: "the star/delta connection is determined
            # on the motor, for us").
            "connection_from": ("standalone run: each inverter a star-connected "
                                "3-phase load, typed current per phase"
                                if standalone else
                                "the duty (star/delta is a property of the motor)"),
            "i_switch_rms_max_A": round(
                max((per_leg[(b.id, lg.name)]["i_switch_rms_A"]
                     for b in topo.bridges for lg in b.legs), default=0.0), 1),
            "star_delta": sd,
            "p_ac_W": round(p_ac, 1),
            "f_elec_hz": round(f_el, 3),
            "f_carrier_hz": round(f_sw, 1),
            "f_carrier_eff_hz": round(st0.f_carrier_eff_hz, 1),
            "modulation_index": round(m, 4),
            "pwm_modulation": pmod,
            "modulation_linear_limit": round(m_lin, 4),
            "power_factor": round(pf, 4),
            "load_angle_deg": round(phi_deg, 2),
            "power_direction": direction,
            "current_lag_deg": round(lag_deg, 2),
            "angle_convention": ("consumer (motor) reference arrows: the "
                                 "fundamental current lags the phase voltage "
                                 "by phi (motor) or 180 - phi (generator: "
                                 "P < 0, the machine inductance still draws Q)"),
            "v_dc_V": round(v_dc, 2),
            "v_machine_phase_rms_V": round(v_machine_phase_rms, 1),
            "v_coil_rms_V": round(v_coil_rms, 1),
            "coils_per_phase": coils_per_phase,
            "winding_n_parallel": a_par,
            "i_coil_rms_A": round(i_coil_rms, 2),
            "bridge_wiring": wiring_notes,
            "rpm": req.get("rpm"),
            "standalone": standalone,
            "n_inverters": len(topo.bridges) if standalone else None,
            "modulation_scheme": scheme,
            "m_linear_limit": round(m_linear, 4),
        },
        "settings": {
            "devices_parallel": n_par,
            "dead_time_us": dead_us,
            "v_gs_on_V": v_gs_on, "v_gs_off_V": v_gs_off,
            "r_g_ext_ohm": r_g,
            "r_g_off_ext_ohm": r_g_off,
            "l_sigma_nH": l_sig,
            "switching_source": sw_src,
            "pwm_modulation": pmod,
            "samples_per_carrier": st0.samples_per_carrier,
            "grid_points": int(u.size),
        },
        "waveforms": waves,
        "warnings": warnings,
        "violations": violations,
        "model_notes": card_notes + [
            (f"switching-energy source for {card.part}: SPICE table built from "
             f"the vendor model ({(card.switching_table() or {}).get('basis')}) "
             "in the datasheet's double-pulse circuit — NOT the datasheet curves"
             if sw_src == "spice" else
             f"switching-energy source for {card.part}: "
             f"{card.switching_energy_source().replace('_', ' ')} "
             + ("(the datasheet's own E_on/E_off table)"
                if card.switching_energy_source() == "curves" else
                "(first-order overlap-model estimate from switching times and "
                "gate charges — the card publishes no E_on/E_off table; treat "
                "as a lower bound)")),
            "conduction is integrated over the whole period because with "
            "synchronous rectification the leg current is always in a channel; "
            "the duty only decides WHICH switch carries it",
        ] + ([
            f"module lead resistance {r_lead * 1e3:g} mOhm per switch position "
            "(terminals - chip, datasheet) is inside the conduction loss; it "
            "heats the coolant, not the junctions"] if r_lead > 0.0 else []) + [
            "one hard turn-on, one hard turn-off and one body-diode recovery "
            "per carrier period per leg",
            ("E_oss is reported but NOT added: the datasheet E_on is a "
             "hard-switching half-bridge measurement and already contains it"
             if policy == "included_in_eon" else
             "E_oss is ADDED on top of the datasheet E_on (pessimistic bound; "
             "it is probably already inside the measured E_on)"),
            f"the two switches of a leg are taken to share its loss equally "
            f"(sinusoidal current, symmetric modulation over a full period)",
            f"{n_par} device(s) per switch share the current EQUALLY — a "
            f"layout-dependent assumption, and the usual reason a real stack "
            f"derates",
            "below the card's lowest measured current the switching-energy "
            "curves are extrapolated on the straight line through their two "
            "lowest points — that is where a sinusoidal current's zero "
            "crossings live",
        ] + ([
            f"{pmod}: a CONTINUOUS zero-sequence modulation — every leg still "
            "switches once per carrier, the leg current is the load's and the "
            "zero sequence is half-wave symmetric, so conduction, switching "
            "and the per-switch split are the sine modulator's at the same "
            "point; what it changes is the reachable modulation index (linear "
            "to 2/sqrt(3) instead of 1) and the DC-link ripple"]
            if pmod != "sine" else []) + cooling_notes,
    }
