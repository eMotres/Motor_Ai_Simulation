# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The losses of a solved period as heat in a plane cross-section, for the thermal model, which knows no other.

Along the shaft every loss density is averaged over the length of the stack.  Across it goes to the triangles of the section the thermal model works on, which are not
those of the field: every triangle takes the density of the nearest place of its own part, one of the copper the mean of its strip, and then every part is scaled to the
watts of the machine, which stay exactly what the solver says.  The heat of the end turns goes into the slots: that model has no place for it outside them."""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Tuple

import numpy as np

from .coil_cells import IN_SLOT
from .motor_geometry import MM

__all__ = ["PLACES", "along_the_stack", "onto"]

#: parts of the machine and the numbers their triangles have in the section of the 2-D side
PLACES: Dict[str, Tuple[int, ...]] = {"stator": (1,), "rotor": (5,), "magnets": (4, 44), "shaft": (6,), "winding": (2,), "sleeve": (11,)}


def along_the_stack(m: Any, winding: Any, steel: Any, period: Mapping[str, Any], copper: np.ndarray) -> Dict[str, Tuple[np.ndarray, np.ndarray]]:
    """Per part ``(places (2, n) [m] in the solved sector, loss density (n) [W/m3])``, the mean over the length of the stack.  ``winding``: the cells of the copper
    (``engine._Winding``) with their loss densities ``copper`` (coils, cells); ``steel``: the :class:`sheet_loss.SheetLoss` of the ``period``."""
    h = np.diff(m.space.z)
    middle = m.sect.p[:, m.sect.t].mean(1) * MM
    half = 0.5 * MM * m.section.stack_mm
    out: Dict[str, Tuple[np.ndarray, np.ndarray]] = {}

    def add(part: str, slabs: np.ndarray, tri: np.ndarray, p: np.ndarray) -> None:
        mean = np.einsum("s,st->t", h[slabs], np.nan_to_num(p)) / half
        if part in out:
            out[part] = np.concatenate([out[part][0], middle[:, tri]], axis=1), np.concatenate([out[part][1], mean])
        else:
            out[part] = middle[:, tri], mean

    if steel is not None:
        for g in steel.parts:
            e = period["sheets"]["parts"][g["name"]]
            add("rotor" if e["rotor"] else "stator", g["slabs"], g["tri"], e["density"])
    if "magnets" in period:
        e = period["magnets"]
        add("magnets", np.flatnonzero(m.space.z[1:] <= half * (1.0 + 1e-9)), e["triangles"], e["density"])
    if "shaft" in period:
        e = period["shaft"]
        add("shaft", e["slabs"], e["triangles"], e["density"])
    c = winding.cells
    here = np.flatnonzero(c.part == IN_SLOT)
    strip = np.unique(np.stack([c.side[here], c.layer[here], c.strip[here]]), axis=1, return_inverse=True)[1].reshape(-1)
    w = c.volume[here]
    mean = np.stack([np.bincount(strip, w * p[here]) for p in copper]) / np.bincount(strip, w)
    out["winding"] = np.stack([winding.spots[k][:, here].ravel() for k in (0, 1)]), mean[:, strip].ravel()
    return out


def onto(mesh: Mapping[str, Any], heat: Mapping[str, Tuple[np.ndarray, np.ndarray]], watts: Mapping[str, float], section: Any) -> Dict[str, Any]:
    """The densities ``heat`` on the triangles of ``mesh`` (``vertices`` [m], ``triangles``, ``domain_per_tri``), every part of :data:`PLACES` with its ``watts`` of the whole
    machine: ``loss_density_per_tri`` [W/m3], ``n_sectors`` = how many times the mesh repeats round the shaft, and in ``scaled_by`` what the nearest places alone would have
    been multiplied with."""
    from scipy.spatial import cKDTree
    p, t, tag = np.asarray(mesh["vertices"], float), np.asarray(mesh["triangles"], int), np.asarray(mesh["domain_per_tri"], int)
    a, b, c = (p[t[:, k]] for k in range(3))
    area = 0.5 * np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))
    far = np.hypot(p[:, 0], p[:, 1]) > 1e-3 * np.hypot(p[:, 0], p[:, 1]).max()
    angle = np.sort(np.mod(np.arctan2(p[far, 1], p[far, 0]), 2.0 * math.pi))
    free = np.diff(np.r_[angle, angle[0] + 2.0 * math.pi]).max()                              # the widest part of the circle without a node
    copies = max(int(round(2.0 * math.pi / (2.0 * math.pi - free))), 1) if free > 0.5 * math.pi else 1
    middle, whole = (a + b + c) / 3.0, 2.0 * math.pi / section.n_sectors
    r, turn = np.hypot(middle[:, 0], middle[:, 1]), np.mod(np.arctan2(middle[:, 1], middle[:, 0]), whole)
    there = np.stack([r * np.cos(turn), r * np.sin(turn)], axis=1)                            # the same place in the solved sector
    density, scaled, length = np.zeros(len(t)), {}, copies * MM * section.stack_mm
    for part, tags in PLACES.items():
        W, on = float(watts.get(part, 0.0)), np.flatnonzero(np.isin(tag, tags))
        if W <= 0.0:
            continue
        if not on.size:
            raise ValueError("%.3g W are made in the %s, and the cross-section of the thermal model has none" % (W, part))
        q = np.ones(on.size)
        if part in heat and np.any(heat[part][1] > 0.0):
            xy, v = heat[part]
            q = np.maximum(v[cKDTree(xy.T).query(there[on])[1]], 0.0)
        now = float((q * area[on]).sum()) * length
        density[on], scaled[part] = q * (W / now), W / now if part in heat else None
    return {"loss_density_per_tri": density, "n_sectors": copies, "scaled_by": scaled}
