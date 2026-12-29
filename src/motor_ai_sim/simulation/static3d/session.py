# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""A machine solved again and again while its temperatures settle: the field side of a run coupled with the heat.

    q = prepare_coupled(spec, progress=..., cancelled=...)                                    # :func:`engine.prepare_coupled`
    em = q.solve_pass(body=point, coil_temp_c=90.0, magnet_temp_c=70.0, n_angles=48)          # in the loop
    em = q.solve_pass(body=point, coil_temp_c=93.1, magnet_temp_c=71.8, n_angles=96)          # where the temperatures stand still
    q.write_final(out, em)
    q.close()

What stays from pass to pass is the machine: one mesh for both numbers of angles, the coils, the processes, and in each of them the last field at its positions as the start
of the next one.  Matrices and factors are not kept: they are made anew at every position in every run, and are the smaller part of its time.

What a temperature changes.  The magnets: their remanence and their curve, so every pass solves all its fields again.  The winding: with a given current only the
resistivity, no field.  The shaft is as warm as the magnets.

A pass in the loop takes the magnets as new, leaves out the period without current, the inductances and the pictures; the last one, at all angles, is a whole Final run."""
from __future__ import annotations

import math
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import numpy as np

from . import engine as E
from .section_heat import along_the_stack, onto

__all__ = ["ANGLES", "Later", "Session"]

#: rotor positions of a period the mesh is made for: those of the last pass
ANGLES = 96
#: bytes: more no run coupled with the heat may hold (``field3d.settings.limits``)
MOST = 20_000_000_000


class Later:
    """Takes what goes into the files of a run before there are any, and tells it when there are."""

    def __init__(self) -> None:
        self._said: List[Tuple[str, Tuple[Any, ...], Dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        return lambda *a, **k: self._said.append((name, a, k))

    def tell(self, out: Any) -> None:
        for name, a, k in self._said:
            getattr(out, name)(*a, **k)


def _bytes(what: Any, deep: int = 3) -> int:
    """Memory of the arrays in an object."""
    if isinstance(what, np.ndarray):
        return int(what.nbytes) if what.base is None else 0
    if deep and isinstance(what, Mapping):
        return sum(_bytes(v, deep - 1) for v in what.values())
    if deep and isinstance(what, (list, tuple)):
        return sum(_bytes(v, deep - 1) for v in what)
    return sum(_bytes(v, deep - 1) for v in vars(what).values()) if deep and hasattr(what, "__dict__") else 0


class Session:
    """See the module.  ``spec``: the request of the run, as :func:`engine.solve_run` gets it."""

    def __init__(self, spec: Mapping[str, Any], progress: Callable[..., None], cancelled: Callable[[], bool]):
        from motor_ai_sim.field3d.engine import sleeve_conductivity
        self.spec, self._cancelled = spec, cancelled
        self._hold: List[Any] = []
        self._out, self._last, self._passes, self._section, self._peak = Later(), None, 0, None, 0
        if float(spec["geometry"].get("sleeve_thickness") or 0.0) > 0.0:
            band = sleeve_conductivity(spec["inputs"].get("magnet_temp_c"))
            if band is None or band > E.SLEEVE_CONDUCTS:
                raise ValueError("the currents in the sleeve round the magnets are not calculated in 3-D yet: without their heat the temperatures would be too low")
        try:
            progress("mesh", 0.02, "")
            self.machine = E.Turning(spec, self._out, self._hold, ANGLES, self._go_on)
        except BaseException:
            self.close()
            raise

    def _go_on(self, *_at: Any) -> None:
        if self._cancelled():
            raise E._Cancelled("stopped")

    # ── one pass ──
    def solve_pass(self, *, body: Mapping[str, Any], coil_temp_c: float, magnet_temp_c: Optional[float], n_angles: int) -> Dict[str, Any]:
        """The machine at the point ``body`` (current [A rms] in ``I_phase_rms``) with these temperatures, at ``n_angles`` positions of a period: all of :data:`ANGLES` = the last pass."""
        every, rest = divmod(ANGLES, int(n_angles))
        if rest:
            raise ValueError("%d angles are no even part of the %d this mesh is made for" % (n_angles, ANGLES))
        given = dict(self.spec["inputs"], **{k: body[k] for k in self.spec["inputs"] if k in body})
        given.update(current_A_rms=float(body["I_phase_rms"]), coil_temp_c=float(coil_temp_c), magnet_temp_c=None if magnet_temp_c is None else float(magnet_temp_c))
        spec, q, last = {**self.spec, "inputs": given}, self.machine, every == 1
        if str(given.get("star_delta") or "").lower().startswith("d"):
            every = 1                                                                         # the current round a closed delta is found from all of them
        self._go_on()
        q.warm(spec)
        got = E._solved(q, spec, self._go_on, every, last)
        self._passes, self._last = self._passes + 1, None
        watts = self._watts(got)
        em = {"pass": self._passes, "summary": self._summary(got, watts, ANGLES // every), "losses_W": watts, "thermal_projection": self._projection(got, watts)}
        self._last = got if last else None
        self._peak = max(self._peak, q.w.memory())
        return em

    def _watts(self, got: Mapping[str, Any]) -> Dict[str, float]:
        """The losses of the whole machine by where they are made [W]; bolts and covers are not in this model, bearings and air not in the field."""
        r, m = got["period"], got["m"]
        outside = 1.0 - 2.0 * m.section.stack_mm * m.coil.turns * m.coil.strip_w * m.coil.strip_h / m.coil.copper_volume()
        even = got["copper"] + (r["loop"]["loss"] if "loop" in r else 0.0)                   # what flows round a closed delta is even in its strips
        steel = (r.get("sheets") or {"parts": {}})["parts"].values()
        iron = {side: sum(e["along"] + e["across"] for e in steel if e["rotor"] == side) for side in (False, True)}
        loss = lambda k: float((r.get(k) or {"loss": 0.0})["loss"])                           # noqa: E731
        return {"copper_dc_slot": float(even * (1.0 - outside)), "copper_ac_slot": loss("slots"), "copper_dc_end": float(even * outside), "copper_ac_end": loss("strips"),
                "stator_iron": float(iron[False]), "rotor_iron": float(iron[True]), "magnets": loss("magnets"), "shaft": loss("shaft"), "sleeve": 0.0, "bolts": 0.0, "covers": 0.0}

    def _summary(self, got: Mapping[str, Any], watts: Mapping[str, float], n_angles: int) -> Dict[str, Any]:
        """The numbers of the pass under the names of a 2-D run."""
        r, given = got["period"], got["spec"]["inputs"]
        rpm, _gamma, _coil = self.machine.point(given)
        sign, total = E._sign(given), sum(watts.values())
        torque = sign * r["torque"]
        P = torque * 2.0 * math.pi * rpm / 60.0
        power = (P - total, P) if sign < 0.0 else (P, P + total)                              # given out, taken in
        out = {"nonlinear_converged": not got["bad"], "T_em_avg_Nm": torque, "T_ripple_pct": r["ripple_pct"], "P_loss_total_W": total,
               "P_cu_W": sum(v for k, v in watts.items() if k.startswith("copper")), "P_cu_ac_W": watts["copper_ac_slot"] + watts["copper_ac_end"], "P_fe_W": watts["stator_iron"] + watts["rotor_iron"],
               "P_mag_W": watts["magnets"], "P_shaft_W": watts["shaft"], "op_mode": "generator" if sign < 0.0 else "motor", "rpm": rpm, "gamma_deg": float(given["gamma_deg"]),
               "I_phase_rms_A": float(given["current_A_rms"]), "coil_temp_c": given["coil_temp_c"], "magnet_temp_c": given["magnet_temp_c"], "n_steps_per_period": n_angles,
               "worst_misfit": got["misfit"], "newton_steps": got["newton"], "solve_time_s": got["ended"] - got["began"]}
        if power[1] > 0.0 and power[0] > 0.0:
            out["efficiency"] = power[0] / power[1]
        if "voltage_line_peak" in r:
            out.update(V_line_peak_V=r["voltage_line_peak"], V_line_rms_V=r["voltage_line_rms"])
        if "lost" in r:
            out["demag"] = {"loss_pct": r["lost"]["flux_lost_pct"], "settled": bool(r["lost"]["settled"])}
        return out

    def _projection(self, got: Mapping[str, Any], watts: Mapping[str, float]) -> Dict[str, Any]:
        """The losses on the section of the thermal model (:mod:`section_heat`), in the form its route takes from a 2-D run."""
        from motor_ai_sim.field3d.engine import plane_mesh
        q, m = self.machine, got["m"]
        if self._section is None:
            self._section = plane_mesh(self.spec, m.section.n_sectors)
        copper = E._carried(q, got)["p"] if got["rho"] and "slots" in got["period"] else np.zeros((len(q.winding.coils), q.winding.cells.size))
        parts = {"stator": watts["stator_iron"], "rotor": watts["rotor_iron"], "magnets": watts["magnets"], "shaft": watts["shaft"], "sleeve": watts["sleeve"],
                 "winding": sum(v for k, v in watts.items() if k.startswith("copper"))}
        made = onto(self._section, along_the_stack(m, q.winding, got["steel"], got["period"], copper), parts, m.section)
        n, total = made["n_sectors"], sum(parts.values())
        ac = watts["copper_ac_slot"] + watts["copper_ac_end"]
        return {**self._section, "ok": True, "n_triangles": len(self._section["triangles"]), "loss_density_per_tri": made["loss_density_per_tri"].tolist(), "scaled_by": made["scaled_by"],
                "n_sectors": n, "symmetry_mult": n, "poles_per_sector": m.section.num_poles // n, "loss_density_label": "3-D losses of a period, mean along the stack",
                "P_cu_W": parts["winding"], "P_cu_exact_W": parts["winding"], "P_cu_ac_exact_W": ac, "P_cu_ac_solve_W": ac, "P_fe_W": watts["stator_iron"] + watts["rotor_iron"],
                "P_mag_eddy_W": watts["magnets"], "P_loss_total_W": total, "P_loss_total_exact_W": total,
                "represented_loss_nodes_W": {**{k: 0.0 for k in ("bolts", "covers")}, **{k: v for k, v in watts.items() if k not in ("bolts", "covers")}},
                "end_turns_in_slot": True, "added_heat_rows": []}

    # ── the end ──
    def write_final(self, out: Any, last_em: Mapping[str, Any]) -> None:
        """The run at the settled temperatures into its files, as a Final run writes them.  ``last_em``: what the last pass gave, which had all the angles."""
        if self._last is None or last_em.get("pass") != self._passes:
            raise ValueError("only the last pass can be written, and it has to be one at all %d angles" % ANGLES)
        self._out.tell(out)
        given = self._last["spec"]["inputs"]
        E._written(self.machine, self._last, out, self._go_on, settled={"passes": self._passes, **{k: given[k] for k in ("coil_temp_c", "magnet_temp_c", "current_A_rms")}})
        out.warning("leads_and_star_not_in_field")

    @property
    def retained_state(self) -> Dict[str, Any]:
        """What the machine holds between two passes [bytes], and the most its processes held together: measured after the first pass, before that the limit they run under."""
        m, w = self.machine.m, self.machine.w
        held = {"space": _bytes(m.space), "section_mesh": _bytes(m.sect), "coils_and_magnets_on_the_mesh": _bytes(m.model) + _bytes(w.flat0), "cells_of_the_winding": _bytes(self.machine.winding.cells),
                "last_fields": w.held()}
        share = float(os.environ.get("MOTRES_FIELD3D_PROCESS_GB") or 0.0) * 1e9 * (w.workers + 1)
        return {"buffers": held, "peak_bytes": int(self._peak or min(share or MOST, MOST)), "peak_kind": "measured" if self._peak else "bounded"}

    def close(self) -> None:
        for q in self._hold[::-1]:
            q.release()
        self._hold.clear()
        self._last = None
