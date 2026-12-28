# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""A machine with its real strip coils in three dimensions: from the card to a solved field.

    m = WoundMachine.build(geo, stack_mm=4.0)
    s = m.solve({"A": 70.0, "B": -35.0, "C": -35.0})        # current of one coil of the phase, A
    s.linkage                                               # flux linked by all coils of each phase, Wb
    m.release()

The mesh is the sector of the cross-section (:mod:`motor_mesh`) times levels along the shaft, half the machine: the plane in the middle of the
stack is a mirror (every turn is a flat ring with the same bends at both ends; crossings and leads are not in the field, see
:mod:`coil_source`).  Above the end face everything but the copper is air.

The builder refuses a machine whose coils intersect anything (:func:`strip_coil.require_no_intersections`) and a mesh in which an element holds
copper and iron, copper is lost or the current does not close (:func:`coil_source.require_clean_mesh`)."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from . import coil_source as cs
from .motor_geometry import MM, MotorSection, load_motor_section
from .motor_mesh import Section2D, build_repeated_mesh_2d, build_section_mesh_2d, one_piece
from .omega import MU0, Linear, OmegaModel, OmegaSolution, SheetIron, section_model
from .prism import PrismSpace
from .rotation import SlipRing, ring_cells, ring_steps, tear, torque, turning_field
from .strip_coil import StripCoil, coil_angles_deg, require_no_intersections, strip_coil_from_geo

__all__ = ["Sizes", "WoundMachine", "shaft_levels"]


@dataclass(frozen=True)
class Sizes:
    """Mesh sizes [mm].  Quadratic elements: one element here is worth two linear ones."""

    gap: float                    #: triangles on the surfaces of the air gap
    solid: float                  #: triangles in iron and magnets
    end: float                    #: slabs next to the end face of the stack
    stack: float                  #: thickest slab inside the stack
    winding: float                #: thickest slab over the height of the end turns
    growth: float = 1.5           #: from one slab to the next
    air_growth: float = 1.7       #: the same beyond the winding
    box: float = 4.0              #: radius and height of the air around, in stator radii
    thin: float = 0.0             #: triangles across thin iron (:func:`motor_mesh.thin_places`), 0 = no care taken
    above: float = 0.0            #: air above the end turns, in stator radii, 0 = as high as the box is wide

    @classmethod
    def of(cls, section: MotorSection, coil: StripCoil, scale: float = 1.0, **over: float) -> "Sizes":
        """From the lengths of the machine: gap, tooth, pole pitch, strip."""
        gap = section.r_stator_in_mm - section.r_rotor_out_mm
        pitch = 2.0 * math.pi * section.mid_r_mm / max(section.num_poles, 1)
        tooth = 2.0 * coil.x_in
        base = dict(gap=min(gap, 0.12 * pitch), solid=min(0.35 * tooth, 0.25 * pitch), end=min(2.0 * gap, 0.12 * pitch),
                    stack=0.6 * pitch, winding=0.5 * coil.strip_w * max(coil.columns, 1) ** 0.5)
        base = {k: v * scale for k, v in base.items()}
        base.update(over)
        return cls(**base)

    def scaled(self, f: float) -> "Sizes":
        return Sizes(self.gap * f, self.solid * f, self.end * f, self.stack * f, self.winding * f, 1.0 + (self.growth - 1.0) * f,
                     1.0 + (self.air_growth - 1.0) * f, self.box, self.thin / f, self.above)


def _grow(length: float, h0: float, hmax: float, growth: float) -> np.ndarray:
    """Steps that fill ``length``: the first about ``h0``, then growing to at most ``hmax``; all scaled a little so that the sum is exact."""
    steps, h, tot = [], h0, 0.0
    while tot < length * (1.0 - 1e-9):
        steps.append(h)
        tot += h
        h = min(h * growth, hmax)
    if len(steps) > 1 and length - (tot - steps[-1]) < 0.35 * steps[-1]:
        tot -= steps.pop()
    return np.array(steps) * (length / tot)


def shaft_levels(stack_half: float, z_leg: float, end_height: float, top: float, s: Sizes) -> np.ndarray:
    """``z`` [mm] from the middle of the stack to ``top``: fine on both sides of the end face, which is a level; so are the height ``z_leg`` where the
    bends begin and the top of the end turns, unless they lie almost on the face."""
    marks = [0.0, stack_half] + ([z_leg] if z_leg - stack_half > 0.3 * s.end else []) + [stack_half + end_height]
    z = list(np.cumsum(np.r_[0.0, _grow(stack_half, s.end, s.stack, s.growth)[::-1]]))
    z[-1] = stack_half
    h = s.end
    for a, b in zip(marks[1:-1], marks[2:]):
        step = _grow(b - a, min(h, b - a), s.winding, s.growth)
        z += list(a + np.cumsum(step))
        z[-1] = b
        h = min(step[-1] * s.growth, s.winding)
    z += list(z[-1] + np.cumsum(_grow(top - z[-1], h * s.air_growth, 1e9, s.air_growth)))
    z[-1] = top
    return np.array(z)


def _magnet(region: Any) -> Linear:
    return Linear(float(region.mu_r), tuple(MU0 * float(v) for v in region.M))


def coil_outline(section: MotorSection, coil: StripCoil, clear: float) -> List[List[Tuple[float, float]]]:
    """Lines [mm] for the mesh of the cross-section: the outline of every coil side in this sector, where it is farther than ``clear`` from the metal, from
    the cuts and from the outline of the coil before.  With triangle edges on it no current is smeared out of the coil side, which is most of the error of
    a coarse mesh (free air: inductance -2.8 % instead of -8.4 % at half a strip width)."""
    from shapely.affinity import rotate
    from shapely.geometry import LineString, Polygon
    from shapely.ops import unary_union
    r = 2.0 * section.r_stator_out_mm
    keep_off = [q.polygon.boundary for q in section.regions]
    if section.n_sectors > 1:
        a = math.radians(section.sector_deg)
        n = max(int(math.ceil(section.sector_deg / 30.0)), 1)
        wedge = Polygon([(0.0, 0.0)] + [(r * math.cos(a * i / n), r * math.sin(a * i / n)) for i in range(n + 1)])
        keep_off += [LineString([(0.0, 0.0), (r, 0.0)]), LineString([(0.0, 0.0), (r * math.cos(a), r * math.sin(a))])]
    else:
        wedge = Polygon([(-r, -r), (r, -r), (r, r), (-r, r)])
    off = unary_union(keep_off).buffer(clear)
    y0, y1 = coil.y_range
    b, c = coil.x_in, coil.x_in + coil.columns_width
    out: List[List[Tuple[float, float]]] = []
    for ang in coil_angles_deg(section.geo):
        mine = []
        for side in (-1.0, 1.0):
            q = LineString([(side * b, y0), (side * c, y0), (side * c, y1), (side * b, y1)])
            q = rotate(q, float(ang), origin=(0.0, 0.0)).intersection(wedge).difference(off)
            for part in getattr(q, "geoms", [q]):
                if part.geom_type == "LineString" and part.length > 2.0 * clear:
                    mine.append(part)
                    out.append([(float(u), float(v)) for u, v in part.coords])
        if mine:
            off = off.union(unary_union(mine).buffer(clear))
    return out


@dataclass
class WoundMachine:
    section: MotorSection
    sect: Section2D
    coil: StripCoil
    sizes: Sizes
    levels_mm: np.ndarray
    space: PrismSpace
    model: Optional[OmegaModel]
    names: Dict[str, int]                                   #: region -> material number
    drive: Dict[str, np.ndarray]                            #: phase -> current in each strip of every coil at 1 A, + = outward along the tooth
    turned_slots: int = 0                                   #: the winding against the 2-D solver's, see :func:`coil_source.strip_currents`
    clearances: List[Dict[str, Any]] = field(default_factory=list)
    report: Dict[str, Any] = field(default_factory=dict)
    seconds: Dict[str, float] = field(default_factory=dict)
    parts: Optional[Tuple[Any, ...]] = None                 #: materials, their numbers per slab and triangle, the field of the coils
    ring: Optional[SlipRing] = None                         #: the torn ring in the air gap: this machine can be turned
    position: int = 0                                       #: ring edges by which the rotor stands turned, counter-clockwise

    @classmethod
    def build(cls, geo: Mapping[str, Any], *, stack_mm: Optional[float] = None, coil: Optional[Mapping[str, Any]] = None, sizes: Optional[Sizes] = None,
              scale: float = 1.0, outer: str = "open", sect: Optional[Section2D] = None, section: Optional[MotorSection] = None, linear_shaft: bool = False,
              corner: float = 0.0, check_only: bool = False, outline: bool = True, rotor: bool = True, steps: int = 0, magnet_temp_c: Optional[float] = None,
              **size_over: float) -> "WoundMachine":
        """``outer`` = "open": the field leaves the air box at right angles; "closed": it stays inside.  The truth lies between the two.
        ``outline``: triangle edges along the coil sides (:func:`coil_outline`).  ``corner``: see :class:`omega.SheetIron`.  ``check_only``: stop after the
        checks of the coils and of the mesh, nothing but :meth:`plane` to solve.  ``rotor`` = False: the wound stator alone, as it is measured before assembly.
        ``steps`` > 0: the rotor can be turned (:meth:`turned`), in that many steps per electrical period or a multiple of them.  ``magnet_temp_c``: the
        magnets at this temperature (``None``: as their card quotes them)."""
        clock: Dict[str, float] = {}
        t = time.perf_counter()
        g = dict(geo)
        if stack_mm is not None:
            g["motor_length"] = float(stack_mm)
        section = section or load_motor_section(geo_override=g, stack_mm=stack_mm, magnet_temp_c=magnet_temp_c)
        body = strip_coil_from_geo(section.geo, coil, stack_mm=section.stack_mm)
        clear = require_no_intersections(body, section.polys_full, section.geo)
        clock["section and coil"] = time.perf_counter() - t
        t = time.perf_counter()
        s = sizes or Sizes.of(section, body, scale, **size_over)
        if sect is None:
            size = {"box_factor": s.box, "h_gap": s.gap, "h_solid": s.solid, "h_far": s.box * section.r_stator_out_mm / 6.0, "thin": s.thin}
            q = one_piece(section, "stator") if steps else section
            size["lines"] = coil_outline(q, body, 0.3 * min(s.solid, body.strip_w)) if outline else ()
            sect = build_repeated_mesh_2d(section, ring_cells(section, ring_steps(steps), 1.25 * s.gap)[0], **size) if steps else build_section_mesh_2d(section, **size)
        ring = None
        if steps:
            sect, ring = tear(sect, section)
        clock["triangles"] = time.perf_counter() - t
        t = time.perf_counter()
        half = section.stack_mm / 2.0
        r_box = float(sect.r_box_mm)
        top = half + body.end_height + s.above * section.r_stator_out_mm if s.above > 0.0 else max(r_box, half + r_box - section.r_stator_out_mm, 1.5 * (half + body.end_height))
        z = shaft_levels(half, body.z_leg, body.end_height, top, s)
        p = sect.p
        rad = np.hypot(p[0], p[1])
        ties, sg = None, (-1 if section.antiperiodic else 1)
        if sect.slaves.size:
            apex = np.flatnonzero(rad < 1e-6)
            ties = (np.r_[sect.slaves, apex], np.r_[sect.masters, apex], np.full(sect.slaves.size + apex.size, sg))
        zero = rad > r_box * (1.0 - 1e-6) if outer == "open" else np.zeros(p.shape[1], bool)
        if outer not in ("open", "closed"):
            raise ValueError("outer must be 'open' or 'closed'")
        if outer == "closed" and not (sect.slaves.size and sg < 0):
            zero[int(np.argmax(rad))] = True                      # a potential needs one fixed point
        space = PrismSpace(p * MM, sect.t, z * MM, ties=ties, zero=zero, zero_top=outer == "open", slip=ring.ties(0) if ring else None)
        clock["numbering"] = time.perf_counter() - t
        t = time.perf_counter()
        materials: List[Any] = [Linear() for _ in sect.names]
        solid = []
        for r in section.regions:
            i = sect.names[r.name]
            solid.append(i)
            if not rotor and r.name != "stator":
                continue                                                  # air in its place, the same mesh
            if r.kind == "magnet":
                materials[i] = _magnet(r)
            elif r.bh_curve and not (linear_shaft and r.name == "shaft"):
                materials[i] = SheetIron(r.bh_curve, float(r.stack_kf) if r.kind == "iron" else 1.0, corner)
            else:
                materials[i] = Linear(float(r.mu_r))
        mid = 0.5 * (z[1:] + z[:-1])
        material = np.where((mid < half)[:, None], sect.tri_region[None, :], 0)
        drive, turned = cs.strip_currents(section, body)
        source = cs.winding_field(space, section.geo, body, drive, mirror=True)
        copies = 2.0 * section.n_sectors
        report = cs.mesh_report(space, source, section.geo, body, material, solid, copies=copies)
        cs.require_clean_mesh(report)
        clock["coils on the mesh"] = time.perf_counter() - t
        if check_only:
            return cls(section, sect, body, s, z, space, None, dict(sect.names), drive, turned, clear, report, clock, (materials, material, source), ring)
        t = time.perf_counter()
        model = OmegaModel(space, materials, material, source, copies=copies)
        clock["matrices of air and magnets"] = time.perf_counter() - t
        return cls(section, sect, body, s, z, space, model, dict(sect.names), drive, turned, clear, report, clock, (materials, material, source), ring)

    def turned(self, m: int) -> "WoundMachine":
        """The same machine with its rotor turned by ``m`` edges of the ring from the position of the drawing."""
        if self.ring is None:
            raise ValueError("built without steps: this rotor cannot be turned")
        space = self.space.with_slip(self.ring.ties(m))
        return replace(self, space=space, model=None if self.model is None else self.model.turned(space), position=int(m))

    def with_magnets(self, section: MotorSection) -> "WoundMachine":
        """The same machine with the magnets of ``section``, which differs from its own in nothing else: at another temperature, say.  Mesh and coils are taken over."""
        materials = list(self.parts[0])
        for r in section.magnet_regions():
            materials[self.names[r.name]] = _magnet(r)
        parts = (materials, *self.parts[1:])
        model = None if self.model is None else OmegaModel(self.space, *parts, copies=2.0 * section.n_sectors)
        return replace(self, section=section, parts=parts, model=model)

    def torque(self, sol: OmegaSolution) -> float:
        """Torque on the rotor [N m], counter-clockwise: :func:`rotation.torque`."""
        if self.ring is None:
            raise ValueError("built without steps: no torque")
        return torque(sol, turning_field(self.sect, self.section))

    # ── solving ──
    def solve(self, currents: Optional[Mapping[str, float]] = None, **kw: Any) -> OmegaSolution:
        return self.model.solve(dict(currents or {}), **kw)

    def inductances(self, *, linear: bool = True, magnets: bool = False, at: Optional[OmegaSolution] = None) -> Tuple[List[str], np.ndarray]:
        """``(phases, matrix [H])`` of all coils of a phase in series.  ``at`` = a solved state: small-signal values there.  Without it: unsaturated iron,
        magnets off, one solve per phase."""
        names = list(self.drive)
        if at is not None:
            return names, self.model.incremental(at)
        out = np.empty((len(names), len(names)))
        for j, n in enumerate(names):
            q = self.solve({n: 1.0}, magnets=magnets, linear_iron=linear)
            out[:, j] = [q.linkage[k] for k in names]
        return names, out

    def impedances(self, frequencies: Sequence[float], at: OmegaSolution, *, sheet_resistivity: Optional[float] = None) -> Dict[float, Dict[str, Any]]:
        """What a meter with a small alternating current sees around a solved state: per frequency [Hz] the matrices ``"L"`` [H] and ``"R"`` [Ohm] between the
        phases (all coils in series), with the currents in the plane of the sheets (:mod:`sheet_eddies`; ``sheet_resistivity`` [Ohm m] instead of what the cards
        of the steels say).  ``"R"`` is the loss in the sheets alone: the resistance of the copper is not in it."""
        from . import sheet_loss
        from .sheet_eddies import SheetEddies
        cards = sheet_loss.steel_records(self.section)
        e = SheetEddies(at, {self.names[n]: 1.0 / (sheet_resistivity or sheet_loss.sheet_resistivity(card)[0]) for n, card in cards.items()})
        return {float(f): e.at(float(f)) for f in frequencies}

    def plane(self) -> OmegaModel:
        """The same machine without ends, a 2-D problem: linkages, energies and inductances of the whole stack length."""
        return section_model(self.space, *self.parts, length=0.5e-3 * self.section.stack_mm, copies=2.0 * self.section.n_sectors)

    def release(self) -> None:
        if self.model is not None:
            self.model.release()

    @property
    def axis_turned_deg(self) -> float:
        """What has to be added to the d axis the 2-D side gives, for the phases of this winding [electrical deg].  The d axis is counted against the rotor:
        a winding that stands one slot further back (:data:`turned_slots` = -1) meets the magnets one slot earlier, and the angle GROWS by that slot."""
        return -self.turned_slots * 360.0 / self.section.num_slots * self.section.pole_pairs

    def summary(self) -> Dict[str, Any]:
        s = self.space
        return {"triangles": s.T, "slabs": s.n_slab, "slabs_in_stack": int(np.sum(self.levels_mm[1:] <= self.section.stack_mm / 2.0 + 1e-9)), "prisms": s.T * s.n_slab,
                "unknowns": s.n, "coarse_unknowns": s.coarse.n, "nonzeros": s.fine.nnz, "sectors": self.section.n_sectors, "sizes_mm": self.sizes.__dict__,
                "levels_mm": [round(float(v), 4) for v in self.levels_mm], "seconds": dict(self.seconds, **{"setup of the solver": self.model.timing.get("setup", 0.0)}),
                "mesh": self.report}
