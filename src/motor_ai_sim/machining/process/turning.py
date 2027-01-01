"""Exact axial slab profile integration; no change to the checker or grid pitch."""
from __future__ import annotations

import numpy as np


def slab_profile(relative, axial_vertices, axis, pitch):
    """Maximum vertex/edge-intersection radius in every closed axial slab.

    Identical construction to triangle-by-triangle clipping, vectorized only
    over triangles that intersect the slab. No triangle or boundary is skipped.
    """
    first = int(np.floor(axial_vertices.min() / pitch))
    last = int(np.floor(axial_vertices.max() / pitch))
    low, high = axial_vertices.min(axis=1), axial_vertices.max(axis=1)
    centres, maxima = [], []
    for index in range(first, last + 1):
        lo, hi = index * pitch, (index + 1) * pitch
        active = (high >= lo - 1e-10) & (low <= hi + 1e-10)
        triangles, levels = relative[active], axial_vertices[active]
        if not len(triangles):
            continue
        candidates = [triangles[(levels >= lo - 1e-10) & (levels <= hi + 1e-10)]]
        for a, b in ((0, 1), (1, 2), (2, 0)):
            za, zb = levels[:, a], levels[:, b]
            delta = zb - za
            for boundary in (lo, hi):
                hit = (np.abs(delta) > 1e-12) & (np.minimum(za, zb) <= boundary + 1e-10) & (np.maximum(za, zb) >= boundary - 1e-10)
                fraction = np.clip((boundary - za[hit]) / delta[hit], 0., 1.)
                candidates.append(triangles[hit, a] + fraction[:, None] * (triangles[hit, b] - triangles[hit, a]))
        section = np.concatenate(candidates)
        if not len(section):
            continue
        radial = section - (section @ axis)[:, None] * axis
        centres.append((index + .5) * pitch)
        maxima.append(float(np.linalg.norm(radial, axis=1).max(initial=0.)))
    return centres, maxima
