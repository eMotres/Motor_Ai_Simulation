"""One-slab strip reaction loss on the native P2 section mesh."""
from __future__ import annotations

import math
from typing import Mapping, Sequence

import numpy as np
import scipy.sparse as sp

from .static3d.slot_loss import Bars


def _strip_samples(basis, cells: Mapping[int, np.ndarray], tags: Sequence[int]):
    """Quadrature samples and physical strip ids on the existing P2 mesh."""
    elements, ids = [], []
    for bar, tag in enumerate(tags):
        on = np.asarray(cells[int(tag)], int)
        if not on.size:
            raise ValueError(f"strip tag {tag} has no mesh elements")
        elements.append(on)
        ids.append(np.full(on.size, bar, int))
    selected = np.concatenate(elements)
    bar_element = np.concatenate(ids)
    n_q = basis.dx.shape[1]
    n_point = selected.size * n_q
    row, col, data = [], [], []
    for local in range(basis.element_dofs.shape[0]):
        row.append(np.arange(n_point))
        col.append(np.repeat(basis.element_dofs[local, selected], n_q))
        data.append(np.asarray(basis.basis[local][0])[selected].ravel())
    Q = sp.coo_matrix((np.concatenate(data), (np.concatenate(row),
                              np.concatenate(col))), shape=(n_point, basis.N)).tocsr()
    area = np.asarray(basis.dx[selected], float).ravel()
    bar = np.repeat(bar_element, n_q)
    if not np.allclose(np.asarray(Q.sum(1)).ravel(), 1.0, atol=1e-10):
        raise ValueError("P2 strip quadrature does not partition unity")
    return Q, area, bar


def strip_loss(basis, cells: Mapping[int, np.ndarray], tags: Sequence[int],
               stiffness: sp.spmatrix, projection: sp.spmatrix, free: np.ndarray,
               history: Sequence[np.ndarray], sigma: float, frequency_hz: float,
               stack_length_m: float, sector_count: int) -> dict:
    """Solve each harmonic's extra strip currents with the existing Bars law.

    Section P2 quadrature weights are strip areas; each conductor tag names
    one physical strip. The stiffness is the differential field matrix at a
    solved position, with that position's moving-band projection.
    """
    if sigma <= 0 or frequency_hz <= 0 or stack_length_m <= 0:
        raise ValueError("strip loss needs positive conductivity, frequency and length")
    if len(history) != 48:
        raise ValueError("strip loss needs the reconstructed 48-position history")
    Q, area, bar = _strip_samples(basis, cells, tags)
    free_projection = projection[:, np.asarray(free, int)]
    P = Q @ free_projection
    K = (free_projection.T @ stiffness @ free_projection).tocsc()
    bars = Bars.from_operators(K, P, area, bar, 1.0 / float(sigma))
    samples = bars.uneven(Q @ np.stack(history, axis=1))
    harmonics = np.fft.rfft(samples, axis=1) / 48.0
    by_frequency = []
    total = 0.0
    # Match SlotLoss.potentials: use its 1e-6 amplitude floor and omit the
    # Nyquist bin, whose alternating samples cannot resolve a wave shape.
    big = float(np.abs(harmonics).max(initial=0.0))
    discarded = 0
    for h in range(1, 24):
        amplitude = 2.0 * harmonics[:, h:h + 1]
        if np.abs(amplitude).max() <= 1e-6 * big:
            discarded += 1
            continue
        hz = h * frequency_hz
        watts = float(bars.loss(amplitude, 2.0 * math.pi * hz)[0])
        watts *= float(stack_length_m) * int(sector_count)
        by_frequency.append((hz, watts))
        total += watts
    return {"loss_W": total, "by_frequency_Hz_W": by_frequency,
            "strips": len(tags), "mesh_points": len(area),
            "up_to_harmonic": by_frequency[-1][0] / frequency_hz if by_frequency else 0,
            "discarded_below_relative_floor": discarded,
            "nyquist_excluded": True,
            "model": "P2 differential-field strip reaction on one slab"}
