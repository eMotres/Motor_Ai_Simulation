# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""What the sheets of a machine at work turn into heat, from its fields at the rotor positions of one sixth of an electrical period.

**Along the sheets** the law is the application's own, the same code as in the 2-D solver (:func:`losses.iron_loss_series`: the measured table harmonic by
harmonic or the three coefficients, whichever is more), with the flux density of every slab of the stack instead of one plane for all of them.

**Across the sheets.**  Field that enters a stack through its end faces drives currents round and round in the plane of the sheet; the insulation between
sheets does not stop them, and no 2-D model knows them.  Slab by slab ``J = curl(t e_z)`` and ``-div(grad(t) / (kf sigma)) = -dB_z/dt``, the harmonics of the
solved ``B_z`` one by one, ``t = 0`` on the outline.  That is the loss when the currents do not weaken the field that drives them, an upper bound: a fifth too
much in teeth of 4 mm at 1.6 kHz, ten times too much in teeth of 24 mm at 1.2 kHz, where the currents only reach some millimetres into the sheet.  So the
largest harmonics are done again with the field the currents make themselves, in the machine linearised at a solved state (:func:`own_field`).

**One sixth is enough.**  60 electrical degrees later the stator holds the field it holds now, turned by a whole number of coils and with a sign; the rotor
holds the one of a pole some poles further on (:func:`sixth_turn`).  So every point of the steel finds its whole history in the positions solved, at the places
where it would have been: a stator point after a full period, a rotor point after as many sixths as it takes to meet its own pole again.

Not here: the solid shaft and housing.  Units: SI, for the whole machine."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl

from .omega import OmegaModel, OmegaSolution
from .phases import sixth_shift
from .prism import GW, TRI_L, TRI_W, _tri_p2
from .sheet_eddies import SheetEddies, linearised, sheet_currents
from .strip_coil import coil_angles_deg

__all__ = ["SheetLoss", "own_field", "sixth_turn", "steel_records", "sheet_resistivity"]

#: that of a steel with three per cent of silicon [Ohm m], for a card without a conductivity
TYPICAL_RESISTIVITY = 5.5e-7

#: three points of a triangle, exact for the square of a straight line
_AT = np.array([[4.0, 1.0, 1.0], [1.0, 4.0, 1.0], [1.0, 1.0, 4.0]]) / 6.0
#: straight-line fit through the six points of a triangle, read at its corners
_FIT = np.linalg.solve(TRI_L.T @ (TRI_W[:, None] * TRI_L), TRI_L.T * TRI_W)


def sixth_turn(section) -> Tuple[float, int, int]:
    """``(angle, poles, sign)``: when the rotor has gone on by 60 electrical degrees, the stator holds its field of before, turned counter-clockwise by
    ``angle`` [deg]; every pole of the rotor holds what the one ``poles`` further on (counter-clockwise) held; both times ``sign``."""
    p, n = section.pole_pairs, len(coil_angles_deg(section.geo))
    turn = sixth_shift(n, p)
    if turn is None:
        raise ValueError("%d coils and %d poles: this winding does not repeat itself every 60 electrical degrees" % (n, 2 * p))
    return 360.0 * turn[0] / n, turn[1], 1 if turn[1] % 2 == 0 else -1


def steel_records(section) -> Dict[str, Any]:
    """The library record of the sheets of every region, found the way the 2-D solver finds it: the assignment of the configuration under the one of this
    request, and a steel that came with the request before the library's."""
    from motor_ai_sim import materials
    from motor_ai_sim.config import get_material_assignments
    from motor_ai_sim.material_context import get_request_materials
    mine = get_request_materials() or {}
    a, own = {**(get_material_assignments() or {}), **{k: v for k, v in (mine.get("assignment") or {}).items() if v}}, mine.get("materials") or {}
    out = {}
    for r in section.regions:
        if r.kind == "iron":
            name = a.get("stator_core" if r.name == "stator" else "rotor_core", "20SW1200")
            card = own.get(name)
            out[r.name] = materials.material_from_dict(card.get("category") or "steel", name, card) if card else materials.get_material("steel", name)
    return out


def sheet_resistivity(card: Any) -> Tuple[float, bool]:
    """Resistivity of a sheet steel [Ohm m], and whether its card says it (a card without one gives 0 S/m: then it is that of a common silicon steel)."""
    sigma = float(getattr(card, "sigma", 0.0) or 0.0)
    return (1.0 / sigma, True) if sigma > 0.0 else (TYPICAL_RESISTIVITY, False)


def own_field(sol: OmegaSolution, tasks: Sequence[Tuple[int, float, float, Mapping[int, np.ndarray]]], made: Optional[Dict[Any, Any]] = None) -> List[Tuple[np.ndarray, np.ndarray]]:
    """Currents in the plane of the sheets with the field they make themselves, around a solved state of the whole machine.  ``tasks``: number of the material,
    its conductivity [S/m], the frequency [Hz] and for every slab what drives them (:meth:`_Plane.drive`); for each the watts of the mesh and the current
    functions, slab by slab.  ``made``: see :func:`sheet_eddies.linearised`."""
    slope, h = linearised(sol, made), sol.model.space.h
    of = {number: SheetEddies(sol, {number: sigma}, slope) for number, sigma, _f, _b in tasks}
    out = [of[number].driven(f, {(number, int(k)): v * float(h[k]) for k, v in b.items()}, tol=3e-3, currents=True) for number, _s, f, b in tasks]      # 5e-4 of the loss
    return [(P, np.array(t)) for P, t in out]


def _spin(v: np.ndarray, angle: np.ndarray) -> np.ndarray:
    c, s = np.cos(angle), np.sin(angle)
    return np.stack([c * v[0] - s * v[1], s * v[0] + c * v[1]])


class SheetLoss:
    """``m = SheetLoss(machine); m.see(solution) ...  (the positions of one sixth of a period, in order); m.loss(electrical frequency)``.

    ``model``: the machine without ends (``machine.plane()``) instead of the whole one.  ``resistivity`` [Ohm m]: of all sheets, instead of what the card of
    every steel says (:func:`sheet_resistivity`)."""

    def __init__(self, machine, model: Optional[OmegaModel] = None, *, steels: Optional[Mapping[str, Any]] = None, resistivity: Optional[float] = None):
        self.model = machine.model if model is None else model
        self.section = machine.section
        sec, s = self.section, self.model.space
        steels = steel_records(sec) if steels is None else steels
        name_of = {v: k for k, v in machine.names.items()}
        self.angle, self.poles, self.sign = sixth_turn(sec)
        self.samples: List[List[np.ndarray]] = []
        self.parts: List[Dict[str, Any]] = []
        for i, g in enumerate(self.model._iron):
            name = name_of[g["number"]]
            if g["law"].kf >= 1.0 or steels.get(name) is None:
                continue
            if g["on"] is not None:
                raise ValueError("a sheet material must fill the same triangles in every slab")
            tri = g["tri"]
            xy = np.einsum("dcT,pc->dpT", s.p[:, s.t[:, tri]], _AT).reshape(2, -1)
            rotor = bool(np.hypot(*xy).max() < 1e-3 * sec.mid_r_mm)
            if rotor:                                                        # after how many sixths a pole meets its own field again
                sixths, back = 2 * sec.pole_pairs // math.gcd(abs(self.poles), 2 * sec.pole_pairs), math.radians(self.poles * 360.0 / sec.num_poles)
            else:
                sixths, back = 6, -math.radians(self.angle)
            rho, said = (float(resistivity), True) if resistivity else sheet_resistivity(steels[name])
            q = {"index": i, "name": name, "steel": steels[name], "law": g["law"], "tri": tri, "slabs": g["slabs"], "rotor": rotor, "sixths": sixths,
                 "area": np.tile(s.area[tri] / 3.0, 3), "resistivity": rho, "said": said}
            q["images"] = [self._image(tri, xy, k * back, self.sign ** k) for k in range(sixths)]
            self.parts.append(q)
        if not self.parts:
            raise ValueError("no sheets in this machine")

    def _image(self, tri: np.ndarray, xy: np.ndarray, turn: float, sign: int):
        """The points ``xy`` turned by ``turn`` and folded back into the sector: ``(triangle, barycentric weights (3, P), angle to turn the vector by, sign)``."""
        s, sec = self.model.space, self.section
        whole = 2.0 * math.pi / sec.n_sectors
        a = np.arctan2(xy[1], xy[0]) + turn
        n = np.floor(a / whole + 1e-12) if sec.n_sectors > 1 else np.zeros(a.size)
        r = np.hypot(xy[0], xy[1])
        b = a - n * whole
        t, lam = s.finder()(r * np.cos(b), r * np.sin(b))
        at = np.minimum(np.searchsorted(tri, t), tri.size - 1)
        off = np.flatnonzero((t < 0) | (tri[at] != t))
        if off.size:                                                        # a hair outside, where the facets of an arc do not fall on themselves
            from scipy.spatial import cKDTree
            c = s.p[:, s.t[:, tri]].mean(1)
            q = np.stack([r[off] * np.cos(b[off]), r[off] * np.sin(b[off])])
            d, at[off] = cKDTree(c.T).query(q.T)
            if d.max() > 3.0 * float(np.sqrt(s.area[tri].max())):
                raise RuntimeError("the steel is not the same after a turn: a point has no image")
            lam[:, off] = 1.0 / 3.0
        flip = np.where(n.astype(int) % 2 == 0, 1.0, -1.0 if sec.antiperiodic else 1.0)
        return at, lam, n * whole - turn, sign * flip

    # ── fields ──
    @staticmethod
    def sample(sol: OmegaSolution, index: Sequence[int]) -> List[np.ndarray]:
        """Flux density of the stack in the parts ``index``: ``(3, slabs, 3 corners, triangles)``, the mean along the shaft of every prism."""
        out = []
        for i in index:
            B = sol.model._iron[i]["law"].linearise(sol.state[i], tangent=False)[1]
            out.append(np.einsum("g,cq,dkgqT->dkcT", GW, _FIT, B, optimize=True).astype(np.float32))
        return out

    @property
    def index(self) -> List[int]:
        return [q["index"] for q in self.parts]

    def see(self, sol: OmegaSolution) -> None:
        self.samples.append(self.sample(sol, self.index))

    def history(self, part: int, k: int) -> np.ndarray:
        """``B`` (3, times, points) of slab number ``k`` of a part over its whole period; points: three per triangle."""
        q = self.parts[part]
        out = []
        for at, lam, turn, sign in q["images"]:
            for B in self.samples:
                v = np.einsum("cP,dcP->dP", lam, B[part][:, k][:, :, at])
                out.append(np.concatenate([_spin(v[:2], turn), v[2:]]) * sign)
        return np.stack(out, 1)

    def apart(self, before: List[np.ndarray], after: List[np.ndarray]) -> float:
        """By how much a field (what :meth:`sample` brings) differs from what the symmetry makes of the one 60 electrical degrees earlier: root mean square of
        the difference over that of the field, in the worst slab of the worst part."""
        mine, worst = self.samples, 0.0
        try:
            for i, q in enumerate(self.parts):
                for k in range(len(q["slabs"])):
                    self.samples = [before]
                    want = self.history(i, k)[:, 1 % q["sixths"]]
                    self.samples = [after]
                    off = self.history(i, k)[:, 0] - want
                    worst = max(worst, math.sqrt(float((off ** 2).sum(0) @ q["area"]) / float((want ** 2).sum(0) @ q["area"])))
        finally:
            self.samples = mine
        return worst

    # ── losses ──
    def loss(self, frequency: float, *, density: bool = False, own: Any = None, harmonics: int = 4) -> Dict[str, Any]:
        """Watts of the whole machine at the electrical ``frequency`` [Hz].  Per part: ``along``, the flux along the sheets by the law of the application
        (``table`` and ``formula`` are its two sums), with ``along_by_slab``; ``across``, the currents in the plane of the sheets, with its slabs and harmonics.
        ``density``: both together as W/m3 of stack per slab and triangle.

        ``own``: a solved state of the whole machine, or whoever does the ``tasks`` of :func:`own_field`: the currents then hold off the field that drives them.
        The first ``harmonics`` of every part are done so, the others get weaker as the nearest of these; ``across_unhindered`` = without that."""
        from motor_ai_sim.materials import effective_bertotti, effective_loss_surface
        from motor_ai_sim.simulation.losses import iron_loss_series, periodic_derivative, surface_loss_density
        s, n = self.model.space, len(self.samples)
        if n < 2:
            raise ValueError("no fields seen yet")
        c = self.model.copies
        out: Dict[str, Any] = {"parts": {}, "frequency": float(frequency), "steps": 6 * n}
        seen, tasks = [], []
        for i, q in enumerate(self.parts):
            frames, periods = len(q["images"]) * n, q["sixths"] / 6.0
            dt = periods / (frequency * frames)
            steel, kf = q["steel"], q["law"].kf
            rows, dens, b = [], np.zeros((len(q["slabs"]), q["tri"].size)), []
            plane = _Plane(s, q["tri"], kf / q["resistivity"])
            surface = effective_loss_surface(steel) if density else None
            for k, slab in enumerate(q["slabs"]):
                B, h, terms = self.history(i, k), float(s.h[slab]), {}
                series, rest = iron_loss_series(B[0], B[1], np.arange(q["area"].size), q["area"], steel, h, frequency, frames, periodic_derivative(dt),
                                                effective_bertotti, terms=terms, n_periods=periods, closed_window=True)
                whole = float(np.mean(series)) + rest
                rows.append((terms.get("surface_W", 0.0), terms.get("bertotti_W", whole), whole))
                if density:
                    kw = getattr(steel, "stacking_factor", kf)
                    if surface is not None:
                        d = kw * surface_loss_density(B[0], B[1], surface, 1.0 / kw, frequency, periods, legacy_comparator=False)
                    else:
                        d = ((B - B.mean(1, keepdims=True))[:2] ** 2).sum((0, 1))                      # its shape only
                    d = d.reshape(3, -1).mean(0)
                    dens[k] = d * (whole / max(float((d * s.area[q["tri"]]).sum()) * h, 1e-300))
                b.append(plane.drive(B[2]))
            freq = frequency * np.arange(1, frames // 2) / periods
            w = 2.0 * math.pi * freq
            free = np.array([plane.loss(v[1:frames // 2], w) * float(s.h[k]) for v, k in zip(b, q["slabs"])]) * c              # (slabs, harmonics)
            order = np.zeros(0, int)
            if own is not None:
                order = np.argsort(-free.sum(0) / freq)[:harmonics]                            # the slow ones keep most
                order = np.sort(order[free[:, order].sum(0) > 0.0])
                tasks += [(self.model._iron[q["index"]]["number"], 1.0 / q["resistivity"], float(freq[j]), {int(k): v[j + 1] for v, k in zip(b, q["slabs"])}) for j in order]
            seen.append((rows, dens, b, plane, freq, w, free, order))
        answers = iter((own if callable(own) else lambda what: own_field(own, what))(tasks) if tasks else ())
        for q, (rows, dens, b, plane, freq, w, free, order) in zip(self.parts, seen):
            table, formula, _w = np.array(rows).sum(0) * c
            by = np.array([r[2] for r in rows]) * c
            each, part = free.copy(), np.ones(len(freq))                                       # with their own field, and what that leaves of a harmonic
            if order.size:
                got = [next(answers) for _j in order]
                part = np.array([got[a][0].sum() * c / free[:, order[a]].sum() for a in np.abs(np.log(freq[:, None] / freq[order])).argmin(1)])
                each = free * part
                each[:, order] = np.stack([P for P, _t in got], 1) * c
                if density:
                    dens += np.array([plane.heat(np.array([t[k] for _P, t in got])) for k in range(len(b))])
                    part[order] = 0.0
            if density:
                dens += np.array([plane.density(v[1:len(freq) + 1] * np.sqrt(part)[:, None], w) for v in b])
            top = np.argsort(-each.sum(0))[:8]
            e: Dict[str, Any] = {"along": max(table, formula) if table else formula, "table": table, "formula": formula, "along_by_slab": by.tolist(),
                                 "across": float(each.sum()), "across_by_slab": each.sum(1).tolist(), "across_unhindered": float(free.sum()),
                                 "across_by_frequency": [(float(freq[j]), float(each[:, j].sum()), float(free[:, j].sum())) for j in sorted(top)],
                                 "levels_mm": (1e3 * s.z[np.r_[q["slabs"], q["slabs"][-1] + 1]]).tolist(), "rotor": q["rotor"],
                                 "resistivity": q["resistivity"], "resistivity_of_the_card": q["said"]}
            if density:
                e["density"] = dens.astype(np.float32)
            out["parts"][q["name"]] = e
        for k in ("along", "across", "across_unhindered"):
            out[k] = sum(e[k] for e in out["parts"].values())
        return out


class _Plane:
    """Currents in the plane of one part's sheets for a given ``dB_z/dt``, the same matrix for every slab."""

    def __init__(self, s, tri: np.ndarray, sigma: float):
        loc, sign, self.n = sheet_currents(s, tri)
        ia, ib = np.repeat(loc, 6, 0), np.tile(loc, (6, 1))
        ok = (ia >= 0) & (ib >= 0)
        v = (s._S2[:, :, tri] / sigma).reshape(36, -1) * np.repeat(sign, 6, 0) * np.tile(sign, (6, 1))
        self.R = sp.csc_matrix((v[ok], (ia[ok], ib[ok])), (self.n, self.n))
        self.lu = spl.splu(self.R)
        self._of_triangle, self._numbers, self._signs = s._S2[:, :, tri] / (sigma * s.area[tri]), loc, sign
        phi = _tri_p2(_AT)[0]                                                 # (3 points, 6)
        self.w = np.einsum("pa,aT,T->paT", phi, sign, s.area[tri] / 3.0)
        self.loc = np.broadcast_to(loc[None], self.w.shape)

    def drive(self, Bz: np.ndarray) -> np.ndarray:
        """Harmonics (peak values, complex) of ``integral(phi_a B_z)`` per metre of stack: ``(frequencies, unknowns)`` from ``(times, points)``."""
        n = len(Bz)
        F = np.fft.rfft(Bz, axis=0) * (2.0 / n)
        on = self.loc >= 0
        out = np.empty((len(F), self.n), complex)
        for f, v in zip(out, F.reshape(len(F), 3, 1, -1)):
            q = (self.w * v)[on]
            f[:] = np.bincount(self.loc[on], q.real, self.n) + 1j * np.bincount(self.loc[on], q.imag, self.n)
        return out

    def loss(self, b: np.ndarray, w: np.ndarray) -> np.ndarray:
        """Mean watts per metre of stack for every harmonic."""
        if not self.n:
            return np.zeros(len(b))
        x = self.lu.solve(np.vstack([b.real, b.imag]).T.copy()).T
        return 0.5 * w * w * ((x[:len(b)] * b.real).sum(1) + (x[len(b):] * b.imag).sum(1))

    def density(self, b: np.ndarray, w: np.ndarray) -> np.ndarray:
        """The same, all harmonics together, as W/m3 of stack in every triangle."""
        on = np.abs(b).any(1) if self.n else np.zeros(len(b), bool)
        x = [f * (self.lu.solve(np.ascontiguousarray(v.real)) + 1j * self.lu.solve(np.ascontiguousarray(v.imag))) for f, v in zip(w[on], b[on])]
        return self.heat(np.array(x).reshape(len(x), self.n))

    def heat(self, t: np.ndarray) -> np.ndarray:
        """W/m3 of stack in every triangle from current functions, one row per harmonic, peak values."""
        out = np.zeros(self._numbers.shape[1])
        for v in np.concatenate([t.real, t.imag]):
            q = np.r_[v, 0.0][self._numbers] * self._signs                                    # -1, the outline, reads the nought at the end
            out += 0.5 * np.einsum("iT,ijT,jT->T", q, self._of_triangle, q, optimize=True)
        return out
