"""Rows of elements over the air gap, counted on a finished mesh: what the page says beside the picture is what is there, not what was asked for."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import numpy as np


def rows_over_the_gap(p2: np.ndarray, t2: np.ndarray, air: np.ndarray, radius: float, gap: float) -> Optional[int]:
    """Rows of elements one crosses at least on the way from the rotor to the stator: the shortest way along the edges of the elements in the gap.  ``air``: which
    triangles are air; lengths in one unit.  ``None`` when there is no way, so that nothing is told."""
    # a rotor that turns has points of its own on the ring in the middle of the gap, on top of those of the stator: they count as one
    _, one, same = np.unique(np.round(p2, 5), axis=1, return_index=True, return_inverse=True)
    p2, t2 = p2[:, one], same.reshape(-1)[t2]
    r = np.hypot(p2[0], p2[1])
    lo, hi, tol = radius - 0.5 * gap, radius + 0.5 * gap, 0.05 * gap
    t = t2[:, air & np.all((r[t2] > lo - tol) & (r[t2] < hi + tol), axis=0)]
    if not t.size:
        return None
    at, far = r <= lo + tol, r >= hi - tol
    here = np.zeros(r.size, bool)
    here[t.ravel()] = True
    reached = at & here
    for n in range(1, 60):
        grown = reached.copy()
        grown[t[:, reached[t].any(axis=0)].ravel()] = True
        if (grown & far & here).any():
            return n
        if (grown == reached).all():
            return None
        reached = grown
    return None


def count(file: Path, regions: Sequence[Mapping[str, Any]], machine: Mapping[str, Any]) -> Optional[int]:
    """Counted on the file the page draws, in the layer in the middle of the stack."""
    with np.load(file) as m:
        p, t, z, material = m["p2"] * 1e3, m["t2"], m["z"], m["material"]
    layer = int(np.argmin(np.abs(0.5 * (z[1:] + z[:-1]))))
    air = np.isin(material[layer], [r["id"] for r in regions if r["kind"] == "air"])
    return rows_over_the_gap(p, t, air, float(machine["gap_radius_mm"]), float(machine["gap_mm"]))
