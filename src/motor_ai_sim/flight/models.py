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

    def thrust(self, omega: float, va: float = 0.0) -> float:
        n = abs(omega) / (2.0 * math.pi)
        return self.ct * self.rho * n * n * self.D ** 4

    def torque(self, omega: float, va: float = 0.0) -> float:
        n = abs(omega) / (2.0 * math.pi)
        return self.cp * self.rho * n ** 3 * self.D ** 5 / (2.0 * math.pi * n) if n > 0 else 0.0

    def omega_for_thrust(self, t_N: float, va: float = 0.0) -> float:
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

    def thrust(self, omega: float, va: float = 0.0) -> float:
        return self._pp.thrust_N(self.prop, abs(omega) / RPM2RAD, self.rho)

    def torque(self, omega: float, va: float = 0.0) -> float:
        return self._pp.torque_Nm(self.prop, abs(omega) / RPM2RAD, self.rho)

    def omega_for_thrust(self, t_N: float, va: float = 0.0) -> float:
        lo, hi = 0.0, max(self.rpm_max, 1.0) * RPM2RAD * 1.5
        if t_N <= 0:
            return 0.0
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if self.thrust(mid, va) < t_N:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)


class AxialPropeller(CatalogPropeller):
    """A propeller WITH a blade geometry (own family or a propeller-2 entry): thrust and torque in axial inflow from ``propeller_axial`` (blade-element
    momentum, ``bemt-1``), tabulated once over (rpm, advance ratio J) so that the flight step is interpolation only.  CT(J), CQ(J) are read at the
    rotor's own rpm and J = Va / (n D); outside the table J is held at its edge (counted in ``edge_calls``).  Axial inflow ONLY (a climb): no edgewise
    flow, no descent into the wake (negative inflow is clamped to zero by the caller and counted).  Validity: see ``propeller_axial.validity``."""
    inflow_modelled = True
    J_NODES = (0.0, 0.05, 0.10, 0.15, 0.20, 0.30, 0.40, 0.55)
    RPM_FRACS = (0.2, 0.35, 0.5, 0.65, 0.8, 0.95, 1.1)

    def __init__(self, prop_like: Any, rho: float, temp_c: float = 15.0, rpm_max: Optional[float] = None):
        from motor_ai_sim import propeller_axial as pa
        self._pa = pa
        try:
            self.prop = pa.resolve(prop_like)
            val = pa.validity(prop_like if isinstance(prop_like, str) else self.prop)
        except pa.AxialError as exc:
            raise FlightError("propeller: %s" % exc)
        if val["model"] != pa.MODEL_BEMT:
            raise FlightError("propeller: %s has no blade geometry (axial inflow not modelled)" % self.prop.id)
        self.id = str(self.prop.id)
        self.D, self.rho = float(self.prop.diameter_m), float(rho)
        self.validity = val
        self.temp_c = float(temp_c)
        a = pa._sound_speed(self.temp_c)
        cap = val["tip_mach_limit"] * a / (math.pi * self.D) * 60.0 / 1.0           # rpm at which the static tip Mach number reaches the limit
        self.rpm_max = float(rpm_max) if rpm_max else cap * 0.98
        self.label = "axial:" + self.id
        self.edge_calls = 0
        self._rpms = [self.rpm_max * f for f in self.RPM_FRACS]
        self._ct: List[List[float]] = []
        self._cq: List[List[float]] = []
        self.invalid_nodes = 0
        for r in self._rpms:
            n = r / 60.0
            rct, rcq = [], []
            for j in self.J_NODES:
                try:
                    pt = pa.axial_point(self.prop, r, j * n * self.D, rho=self.rho, temp_c=self.temp_c, tip_mach_limit=10.0)
                except pa.AxialError as exc:
                    raise FlightError("propeller: %s" % exc)
                if not pt["valid"]:
                    self.invalid_nodes += 1
                rct.append(pt["thrust_N"] / (self.rho * n * n * self.D ** 4))
                rcq.append(pt["torque_Nm"] / (self.rho * n * n * self.D ** 5))
            self._ct.append(rct)
            self._cq.append(rcq)
        self.j_max_validated = float(val["J_max_validated"])
        self.beyond_validated_calls = 0

    @staticmethod
    def _br(xs, x):
        if x <= xs[0]:
            return 0, 0.0
        for k in range(len(xs) - 1):
            if xs[k] <= x <= xs[k + 1]:
                return k, (x - xs[k]) / (xs[k + 1] - xs[k])
        return len(xs) - 2, 1.0

    def _coeffs(self, omega: float, va: float):
        rpm = abs(omega) / RPM2RAD
        n = rpm / 60.0
        J = max(va, 0.0) / (n * self.D) if n > 0 else self.J_NODES[-1]
        if J > self.J_NODES[-1]:
            self.edge_calls += 1
            J = self.J_NODES[-1]
        if J > self.j_max_validated:
            self.beyond_validated_calls += 1
        k, x = self._br(self._rpms, rpm)
        j, y = self._br(self.J_NODES, J)
        def bi(t):
            return ((1 - x) * (1 - y) * t[k][j] + x * (1 - y) * t[k + 1][j] + (1 - x) * y * t[k][j + 1] + x * y * t[k + 1][j + 1])
        return bi(self._ct), bi(self._cq), n

    def thrust(self, omega: float, va: float = 0.0) -> float:
        ct, _cq, n = self._coeffs(omega, va)
        return ct * self.rho * n * n * self.D ** 4

    def torque(self, omega: float, va: float = 0.0) -> float:
        _ct, cq, n = self._coeffs(omega, va)
        return cq * self.rho * n * n * self.D ** 5

    def summary(self) -> Dict[str, Any]:
        return {"kind": self.label, "diameter_m": self.D, "inflow_modelled": True, "rpm_max": self.rpm_max, "model": self.validity["model"],
                "J_max_validated": self.j_max_validated, "table_nodes_invalid": self.invalid_nodes, "axial_only": True}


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
        return {"I_phase_A": i, "P_elec_W": p if p > 0 else 0.0, "P_loss_W": self.R * i * i, "extrapolated": False}

    def summary(self) -> Dict[str, Any]:
        return {"kind": "linear", "source": self.source, "I_max_A": self.i_max, "rpm_max": self.rpm_max, "voltage_limit_modelled": True}


class S1Motor:
    """The stored S1 model of a motor, tabulated once (speed rows x torque nodes -> current, losses) so that the flight step is
    interpolation only.  The S1 map is a steady-state map: the torque dynamics are the current-loop lag of the vehicle model.

    Each speed row has its OWN torque nodes from 0 to 0.9999 of the largest torque the motor makes at that speed, so every node is a real
    S1 point (``propeller_mission.MotorCtx.point``); a node the S1 refuses is left out.  Below the first row the current and the losses
    are held at the first row's (the speed is a few percent of the top).  A speed beyond the last usable row has no electrical point.
    Torque beyond the row's sampled nodes is counted in ``extrapolated_calls`` (the run reports ``map_extrapolated_steps``).

    ``v_ref`` is the bus voltage the map stands for; the bus voltage of the flight scales the speed axis (back-EMF ~ speed).
    Without a ``v_ref`` the voltage limit is not modelled and the summary says so."""

    def __init__(self, raw: Mapping[str, Any], ambient_c: float = 25.0, v_ref: Optional[float] = None, n_rpm: int = 16, n_q: int = 17):
        from motor_ai_sim import propeller_s1 as s1
        from motor_ai_sim import propeller_mission as pm
        try:
            m = s1.validate_model(raw)
        except s1.S1Error as exc:
            raise FlightError("motor model: %s" % exc)
        self.m, self.s1 = m, s1
        self.ambient_c = float(ambient_c)
        self.rpm_max = s1.speed_cap(m)
        if self.rpm_max is None:
            raise FlightError("motor model: the voltage is not enough at any speed with the best current angle")
        self.i_max = s1.current_cap(m)
        w = m.get("winding") or {}
        ctx = pm.MotorCtx(raw, turns=int(w.get("turns") or 1), strip_mm=float(w.get("strip_thickness_mm") or 0.0), k=1.0, f=1.0,
                          drive_id=s1.SINE, board_cap_A=None, kv_shown=None)
        self.v_ref = float(v_ref) if v_ref else None
        src = m.get("source")
        if isinstance(src, dict):                       # the exporter's provenance: kind and variant as text, a short hash for the tooltip, NEVER a file name
            bits = [str(src.get("kind") or "").strip(), ("drive variant " + str(src["store_variant"])) if src.get("store_variant") else ""]
            sha = str(src.get("snapshot_sha256") or "")[:8]
            src_text = ", ".join(b for b in bits if b) + (" · #" + sha if sha else "")
        else:
            src_text = str(src or m.get("schema") or "")
        self.source = "S1 model of %s %s (%s)" % (m.get("die"), m.get("config"), src_text)
        self.labels = list(m.get("labels") or [])
        est = raw.get("estimate")
        self.estimate_label = str(est.get("label")) if isinstance(est, dict) and est.get("label") else None       # a model built from a card or from stored duties
        if self.estimate_label:
            self.source = "%s %s: %s" % (m.get("die") or "", m.get("config") or "", self.estimate_label)
            self.labels = self.labels + [self.estimate_label]
        self.extrapolated_calls = 0
        self.nodes_refused = 0
        self.refusals: Dict[str, int] = {}
        candidate_rpm = [self.rpm_max * (k + 1) / n_rpm for k in range(n_rpm)]
        available = []
        for r in candidate_rpm:
            t = self._max_torque_rpm(r)
            if t is None or t <= 0.0:
                break  # an interior missing row ends the curve; never interpolate across it
            available.append((r, t))
        self._rpm = [r for r, _ in available]
        self._tmax = [t for _, t in available]
        if len(self._rpm) < 2:
            raise FlightError("motor model: fewer than two usable speed rows")
        self._rows: List[List[Tuple[float, float, float]]] = []          # per row: (torque, current, losses)
        for r, tm in zip(self._rpm, self._tmax):
            row: List[Tuple[float, float, float]] = []
            for j in range(n_q):
                q = 0.9999 * tm * j / (n_q - 1)
                p = ctx.point(r, q, 1.0, self.ambient_c, None)
                if not p.get("ok"):
                    self.nodes_refused += 1
                    why = str(p.get("state") or "refused")
                    self.refusals[why] = self.refusals.get(why, 0) + 1
                    continue
                w_r = r * RPM2RAD
                row.append((q, float(p["current_A"]), max(float(p["P_elec_W"]) - q * w_r, 0.0)))
            self._rows.append(row)
        if not any(self._rows):
            raise FlightError("motor model: the S1 model gave no usable point (every node was refused)")

    def _max_torque_rpm(self, rpm: float) -> Optional[float]:
        s1, m = self.s1, self.m
        values = []
        top = s1.voltage_current(m, rpm)
        if top is None:
            return None
        for i in [float(x) for x in m["grid"]["I_A"]] + [min(top, self.i_max)]:
            if i <= self.i_max:
                t = s1.em_torque(m, rpm, i, self.ambient_c)
                if t is not None:
                    values.append(t)
        return max(values) if values else None

    @staticmethod
    def _bracket(xs, x):
        if x <= xs[0]:
            return 0, 0.0
        for k in range(len(xs) - 1):
            if xs[k] <= x <= xs[k + 1]:
                return k, (x - xs[k]) / (xs[k + 1] - xs[k]) if xs[k + 1] > xs[k] else 0.0
        return len(xs) - 2, 1.0

    def _scaled_rpm(self, omega: float, v_bus: float) -> float:
        r = abs(omega) / RPM2RAD
        if self.v_ref:
            r *= self.v_ref / max(v_bus, 1e-6)
        return r

    def speed_limit(self, v_bus: float) -> float:
        """The highest rotor speed [rad/s] with a computed point at this bus voltage."""
        return self._rpm[-1] * RPM2RAD * (max(v_bus, 1e-6) / self.v_ref if self.v_ref else 1.0)

    def max_torque(self, omega: float, v_bus: float) -> Optional[float]:
        r = self._scaled_rpm(omega, v_bus)
        if r > self.rpm_max + 1e-9:
            self.extrapolated_calls += 1
            return None
        if r > self._rpm[-1] + 1e-9:
            self.extrapolated_calls += 1
            return None
        if r <= self._rpm[0]:
            return self._tmax[0]
        k, x = self._bracket(self._rpm, r)
        return self._tmax[k] + x * (self._tmax[k + 1] - self._tmax[k])

    def _row_at(self, k: int, q: float) -> Optional[Tuple[float, float, bool]]:
        """(current, losses, clamped) of row k at torque q; q above the row's top node is clamped to it (``clamped``)."""
        row = self._rows[k]
        if not row:
            return None
        if q >= row[-1][0]:
            q_top, i_top, l_top = row[-1]
            if q <= q_top * 1.001 or len(row) < 2:
                return i_top, l_top, q > q_top * 1.001
            slope = (i_top - row[-2][1]) / max(q_top - row[-2][0], 1e-12)            # beyond the last point S1 accepts at this speed: continue the line
            i = min(i_top + slope * (q - q_top), self.i_max)
            return i, l_top * (i / i_top) ** 2 if i_top > 0 else l_top, True
        qs = [c[0] for c in row]
        j, y = self._bracket(qs, q)
        a, b = row[j], row[min(j + 1, len(row) - 1)]
        return a[1] + y * (b[1] - a[1]), a[2] + y * (b[2] - a[2]), False

    def electrical(self, omega: float, q_Nm: float, v_bus: float) -> Dict[str, Any]:
        r = self._scaled_rpm(omega, v_bus)
        if r > self.rpm_max + 1e-9:
            self.extrapolated_calls += 1
            return {"I_phase_A": None, "P_elec_W": None, "P_loss_W": None,
                    "extrapolated": True, "reason": "voltage"}
        if r > self._rpm[-1] + 1e-9:
            return {"I_phase_A": None, "P_elec_W": None, "P_loss_W": None,
                    "extrapolated": True, "reason": "loss_data"}
        q = abs(q_Nm)
        if r <= self._rpm[0]:
            ks, x = [0], 0.0
        else:
            k, x = self._bracket(self._rpm, r)
            ks = [k, k + 1]
        vals = [v for v in (self._row_at(k, q) for k in ks) if v is not None]
        ext = False
        if not vals:
            self.extrapolated_calls += 1
            return {"I_phase_A": None, "P_elec_W": None, "P_loss_W": None,
                    "extrapolated": True, "reason": "loss_data"}
        if len(vals) == 2:
            i = vals[0][0] + x * (vals[1][0] - vals[0][0])
            loss = vals[0][1] + x * (vals[1][1] - vals[0][1])
            ext = vals[0][2] or vals[1][2]
        else:
            i, loss, ext = vals[0]
        if q > max(self.max_torque(omega, v_bus), 1e-12) * 1.001:
            ext = True
        if ext:
            self.extrapolated_calls += 1
        p = q_Nm * omega + loss
        return {"I_phase_A": i, "P_elec_W": p if p > 0 else 0.0, "P_loss_W": loss, "extrapolated": ext}

    def summary(self) -> Dict[str, Any]:
        return {"kind": "s1", "source": self.source, "labels": self.labels, "I_max_A": self.i_max, "rpm_max": self.rpm_max,
                "voltage_limit_modelled": self.v_ref is not None, "map_ambient_c": self.ambient_c,
                "angle_unverified": bool(self.m.get("angle_unverified")),
                "map_nodes_refused": self.nodes_refused, "map_refusals": dict(self.refusals), "regeneration_modelled": False,
                "estimate": self.estimate_label}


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
