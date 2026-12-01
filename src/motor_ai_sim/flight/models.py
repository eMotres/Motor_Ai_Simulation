"""Rotor-side models: propeller curves, motor maps and the battery pack.

Propeller: static T(rpm), Q(rpm) of the propeller module (``propeller.thrust_N`` / ``torque_Nm``); no axial-inflow data exists
there, so ``inflow_modelled`` is False and the flight summary carries the "static propeller data" warning.
Motor: a torque source with the limits of the motor + controller at the bus voltage.  ``S1Motor`` reads the stored S1 model
(``propeller_s1``); ``LinearMotor`` is the textbook DC machine used by the tests.  Battery: the pack of ``propeller_mission``
(``battery_numbers`` / ``pack_state``, imported, not copied).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Tuple

RPM2RAD = 2.0 * math.pi / 60.0


class FlightError(ValueError):
    pass


# ------------------------------------------------------------------ propeller
class PowerLawPropeller:
    """T = kt rho n^2 D^4 style closed form: T = ct * rho * n^2 * D^4, P = cp * rho * n^3 * D^5 (n in rev/s)."""
    inflow_modelled = False

    def __init__(self, diameter_m: float, ct: float, cp: float, rho: float, rpm_max: float, label: str = "power-law"):
        self.D, self.ct, self.cp, self.rho, self.rpm_max, self.label = float(diameter_m), float(ct), float(cp), float(rho), float(rpm_max), label

    def thrust(self, omega: float) -> float:
        n = abs(omega) / (2.0 * math.pi)
        return self.ct * self.rho * n * n * self.D ** 4

    def torque(self, omega: float) -> float:
        n = abs(omega) / (2.0 * math.pi)
        return self.cp * self.rho * n ** 3 * self.D ** 5 / (2.0 * math.pi * n) if n > 0 else 0.0

    def omega_for_thrust(self, t_N: float) -> float:
        n = math.sqrt(max(t_N, 0.0) / (self.ct * self.rho * self.D ** 4))
        return 2.0 * math.pi * n

    def summary(self) -> Dict[str, Any]:
        return {"kind": self.label, "diameter_m": self.D, "inflow_modelled": False, "rpm_max": self.rpm_max}


class CatalogPropeller(PowerLawPropeller):
    """A propeller of the module, static curves at the air density of the flight."""

    def __init__(self, prop_id: str, rho: float, rpm_max: Optional[float] = None):
        from motor_ai_sim import propeller as pp
        try:
            self.prop = pp.get_propeller(prop_id)
            pp.coefficients(self.prop, 1000.0)                  # raises when the entry has no usable data
        except (pp.PropellerNotFound, pp.PropellerDataError) as exc:
            raise FlightError("propeller: %s" % exc)
        self._pp = pp
        self.id = prop_id
        self.D, self.rho = float(self.prop.diameter_m), float(rho)
        top = float(getattr(self.prop.ct, "rpm_max", 0.0) or 0.0)
        self.rpm_max = float(rpm_max) if rpm_max else top
        self.label = "catalogue:" + prop_id

    def thrust(self, omega: float) -> float:
        return self._pp.thrust_N(self.prop, abs(omega) / RPM2RAD, self.rho)

    def torque(self, omega: float) -> float:
        return self._pp.torque_Nm(self.prop, abs(omega) / RPM2RAD, self.rho)

    def omega_for_thrust(self, t_N: float) -> float:
        lo, hi = 0.0, max(self.rpm_max, 1.0) * RPM2RAD * 1.5
        if t_N <= 0:
            return 0.0
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if self.thrust(mid) < t_N:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)


# ------------------------------------------------------------------ motors
class LinearMotor:
    """Ideal-ish DC machine: Q = kt I, back-EMF ke omega, resistance R.  Max torque at omega and bus V: kt * min(I_max, (V - ke w)/R)."""
    source = "linear test motor"

    def __init__(self, kt: float, r_ohm: float, i_max_A: float, rpm_max: float):
        self.kt, self.R, self.i_max, self.rpm_max = float(kt), float(r_ohm), float(i_max_A), float(rpm_max)

    def max_torque(self, omega: float, v_bus: float) -> float:
        i = min(self.i_max, max((v_bus - self.kt * abs(omega)) / self.R, 0.0))
        return self.kt * i

    def electrical(self, omega: float, q_Nm: float, v_bus: float) -> Dict[str, float]:
        i = abs(q_Nm) / self.kt
        p = q_Nm * omega + self.R * i * i
        return {"I_phase_A": i, "P_elec_W": p if p > 0 else 0.0, "P_loss_W": self.R * i * i}

    def summary(self) -> Dict[str, Any]:
        return {"kind": "linear", "source": self.source, "I_max_A": self.i_max, "rpm_max": self.rpm_max, "voltage_limit_modelled": True}


class S1Motor:
    """The stored S1 model of a motor, tabulated once (torque x speed -> current, electrical power) so that the flight step is
    interpolation only.  The S1 map is a steady-state map: the torque dynamics are the current-loop lag of the vehicle model.

    ``v_ref`` is the bus voltage the map stands for; the bus voltage of the flight scales the speed axis (back-EMF ~ speed), the
    standard flux-weakening scaling.  Without a ``v_ref`` the voltage limit is NOT modelled and the summary says so."""

    def __init__(self, raw: Mapping[str, Any], ambient_c: float = 25.0, v_ref: Optional[float] = None, n_rpm: int = 17, n_q: int = 17):
        from motor_ai_sim import propeller_s1 as s1
        from motor_ai_sim import propeller_mission as pm
        try:
            m = s1.validate_model(raw)
        except s1.S1Error as exc:
            raise FlightError("motor model: %s" % exc)
        self.m, self.s1 = m, s1
        self.ambient_c = float(ambient_c)
        self.rpm_max = s1.speed_cap(m)
        self.i_max = s1.current_cap(m)
        w = m.get("winding") or {}
        ctx = pm.MotorCtx(raw, turns=int(w.get("turns") or 1), strip_mm=float(w.get("strip_thickness_mm") or 0.0), k=1.0, f=1.0,
                          drive_id=s1.SINE, board_cap_A=None, kv_shown=None)
        self.v_ref = float(v_ref) if v_ref else None
        self.source = "S1 model of %s %s (%s)" % (m.get("die"), m.get("config"), m.get("source") or m.get("schema"))
        self.labels = list(m.get("labels") or [])
        self._rpm = [self.rpm_max * k / (n_rpm - 1) for k in range(n_rpm)]
        self._tmax = [self._max_torque_rpm(r) for r in self._rpm]
        qtop = max(self._tmax)
        self._q = [qtop * k / (n_q - 1) for k in range(n_q)]
        self._p: List[List[Optional[Tuple[float, float]]]] = []
        for r in self._rpm:
            row: List[Optional[Tuple[float, float]]] = []
            for q in self._q:
                if r <= 0 or q > self._tmax[self._rpm.index(r)] * 0.9999:
                    row.append(None)
                    continue
                p = ctx.point(r, q, 1.0, self.ambient_c, None)
                row.append((float(p["current_A"]), float(p["P_elec_W"])) if p.get("ok") else None)
            self._p.append(row)

    def _max_torque_rpm(self, rpm: float) -> float:
        s1, m = self.s1, self.m
        if rpm <= 0:
            return max((s1.em_torque(m, float(m["grid"]["rpm"][0]), i, self.ambient_c) or 0.0) for i in m["grid"]["I_A"])
        best = 0.0
        for i in [float(x) for x in m["grid"]["I_A"]] + [self.i_max]:
            if i <= self.i_max:
                t = s1.em_torque(m, rpm, i, self.ambient_c)
                if t is not None and t > best:
                    best = t
        return best

    @staticmethod
    def _interp(xs, x):
        if x <= xs[0]:
            return 0, 0.0
        for k in range(len(xs) - 1):
            if xs[k] <= x <= xs[k + 1]:
                return k, (x - xs[k]) / (xs[k + 1] - xs[k])
        return len(xs) - 2, 1.0

    def _scaled_rpm(self, omega: float, v_bus: float) -> float:
        r = abs(omega) / RPM2RAD
        if self.v_ref:
            r *= self.v_ref / max(v_bus, 1e-6)
        return min(r, self.rpm_max)

    def max_torque(self, omega: float, v_bus: float) -> float:
        r = self._scaled_rpm(omega, v_bus)
        k, x = self._interp(self._rpm, r)
        return self._tmax[k] + x * (self._tmax[k + 1] - self._tmax[k])

    def electrical(self, omega: float, q_Nm: float, v_bus: float) -> Dict[str, float]:
        r = self._scaled_rpm(omega, v_bus)
        q = min(abs(q_Nm), self._q[-1])
        k, x = self._interp(self._rpm, r)
        j, y = self._interp(self._q, q)
        pts = [(k, j, (1 - x) * (1 - y)), (k + 1, j, x * (1 - y)), (k, j + 1, (1 - x) * y), (k + 1, j + 1, x * y)]
        i = p = wsum = 0.0
        for a, b, wt in pts:
            c = self._p[a][b]
            if c is None or wt <= 0:
                continue
            i += wt * c[0]
            p += wt * c[1]
            wsum += wt
        if wsum <= 0:                                           # outside the tabulated feasible cells: refuse nothing, bound by the cap
            return {"I_phase_A": self.i_max, "P_elec_W": abs(q_Nm * omega) * 1.3, "P_loss_W": 0.0}
        i, p = i / wsum, p / wsum
        return {"I_phase_A": i, "P_elec_W": p if q_Nm >= 0 else 0.0, "P_loss_W": max(p - abs(q_Nm * omega), 0.0)}

    def summary(self) -> Dict[str, Any]:
        return {"kind": "s1", "source": self.source, "labels": self.labels, "I_max_A": self.i_max, "rpm_max": self.rpm_max,
                "voltage_limit_modelled": self.v_ref is not None, "map_ambient_c": self.ambient_c}


# ------------------------------------------------------------------ battery
class Pack:
    """Series pack with internal resistance; V = V_open(soc) - I R.  Open voltage linear in soc between the cell's min and max
    voltage (the same rule as ``propeller_mission.battery_numbers``)."""

    def __init__(self, bat: Mapping[str, Any]):
        from motor_ai_sim import propeller_mission as pm
        self.pm = pm
        chem = dict(pm.CHEMISTRIES.get(str(bat.get("chemistry") or "lipo")) or {})
        if not chem:
            raise FlightError("battery.chemistry: unknown %r" % bat.get("chemistry"))
        b = {**chem, "usable": 0.85, **{k: v for k, v in bat.items() if k != "chemistry" and v is not None}}
        for k in ("cells_s", "capacity_ah"):
            if k not in b:
                raise FlightError("battery.%s is required" % k)
        self.b = b
        self.n = pm.battery_numbers(b)
        self.s = int(b["cells_s"])
        self.v_full = self.s * float(b["v_max"])
        self.v_empty = self.s * float(b["v_min"])
        self.e_nom_J = self.n["E_nominal_Wh"] * 3600.0
        self.r = float(self.n["R_pack_ohm"])
        self.energy_J = 0.0
        self.soc0 = float(b.get("soc0", 1.0))

    def v_open(self, soc: float) -> float:
        return self.v_empty + (self.v_full - self.v_empty) * min(max(soc, 0.0), 1.0)

    def soc(self) -> float:
        return self.soc0 - self.energy_J / self.e_nom_J

    def state(self, p_terminal_W: float) -> Dict[str, Any]:
        v0 = self.v_open(self.soc())
        st = self.pm.pack_state({"V_mean_open": v0, "V_end_open": v0, "R_pack_ohm": self.r}, p_terminal_W, "mean")
        return st
