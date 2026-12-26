"""The copper as a body for the picture: the strips of a tooth coil as six-sided pieces.

Geometry from ``static3d.strip_coil`` (the wound coil: straight sides, bends, crossings, leads).  A machine or a version without it has no winding body,
and the page says so instead of drawing an invented one."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np

MM = 1e-3


def pieces(edges: np.ndarray, z_leg: float) -> Tuple[np.ndarray, np.ndarray]:
    """``(x (3, 8, n-1) mm, part (n-1))`` from the four long edges of one strip, ``(4, n, 3)``; part 0 straight side, 1 bend or crossing, 3 lead."""
    a, b = edges[:, :-1, :], edges[:, 1:, :]
    x = np.concatenate([a, b], axis=0).transpose(2, 0, 1)
    z = x[2].mean(axis=0)
    straight = np.abs(x[2, :4].mean(axis=0) - x[2, 4:].mean(axis=0)) > 0.6 * z_leg
    part = np.where(z < -z_leg, np.where(np.arange(z.size) % (z.size - 1 or 1) == 0, 3, 1), np.where(straight & (np.abs(z) <= z_leg), 0, 1))
    return x, part.astype(np.int8)


def coil_body(section: Any) -> Optional[Dict[str, Any]]:
    """Arguments for ``RunWriter.coil`` or ``None``."""
    try:
        from motor_ai_sim.simulation.static3d.strip_coil import coil_angles_deg, strip_coil_from_geo
    except ImportError:
        return None
    coil = strip_coil_from_geo(section.geo, stack_mm=section.stack_mm)
    xs: List[np.ndarray] = []
    ps: List[np.ndarray] = []
    strips: List[np.ndarray] = []
    for c in range(coil.columns):
        if not coil.column_layers(c):
            continue
        x, part = pieces(np.asarray(coil.wound_edges(c, 10.0)), coil.z_leg)
        xs.append(x)
        ps.append(part)
        strips.append(np.full(part.size, c, np.int16))
    x = np.concatenate(xs, axis=2) * MM
    angles = [float(a) for a in coil_angles_deg(section.geo)]
    phase = phases(section, angles)
    # the coil frame has the tooth along +Y; the solved sector lies between 0 and sector_deg from +X
    inside = [i for i, a in enumerate(angles) if (a + 90.0) % 360.0 < section.sector_deg - 1e-6] if section.n_sectors > 1 else list(range(len(angles)))
    return {"x": x, "part": np.concatenate(ps), "strip": np.concatenate(strips),
            "coils": [{"rot_deg": angles[i], "phase": phase[i][0], "sense": phase[i][1], "path": 1} for i in inside]}


def phases(section: Any, angles: List[float]) -> List[Tuple[str, int]]:
    """Phase and direction of the coil around every tooth, read back from the 2-D winding (current density of the strips beside the tooth)."""
    from motor_ai_sim.simulation.static3d.winding3d import slot_current_densities
    out: Dict[int, Tuple[str, int]] = {}
    for ph in ("A", "B", "C"):
        polys, jz, _ = slot_current_densities(section, {"A": 0.0, "B": 0.0, "C": 0.0, ph: 1.0})
        at = np.array([math.degrees(math.atan2(q.centroid.y, q.centroid.x)) for q in polys])
        for i, a in enumerate(angles):
            d = (at - (a + 90.0) + 180.0) % 360.0 - 180.0
            near = np.abs(d) < 90.0 / max(len(angles), 1)
            j = float(np.sum(np.asarray(jz)[near] * np.sign(d[near]))) if np.any(near) else 0.0
            if abs(j) > 1e-9:
                out[i] = (ph, 1 if j > 0 else -1)
    return [out.get(i, ("", 1)) for i in range(len(angles))]
