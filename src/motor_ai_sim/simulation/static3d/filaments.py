# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Coils in free space, without a mesh: the reference for the coil on the mesh, and the price of what the mesh leaves out.

The strip is divided into bars of equal current whose cross-section is nearly square; each bar is a chain of straight segments with the exact
vector potential and field of a segment.  A bar acts on itself at the geometric mean distance of its own cross-section, on every other bar at
the distance of the centres, which is the standard and for nearly square bars accurate to a few parts in ten thousand of the self inductance.

What the field model leaves out (:mod:`coil_source`) is priced with the WOUND strip: rings against helix, and the loop of the two leads."""
from __future__ import annotations

import math
from typing import Dict, List, Sequence, Tuple

import numpy as np

from .strip_coil import StripCoil

MU0 = 4e-7 * math.pi
MM = 1e-3

__all__ = ["bars", "ring_bars", "wound_bars", "potential", "flux_density", "inductance", "wound_against_rings"]


def bars(edges: np.ndarray, strip_w: float, strip_h: float, across: int = 8) -> Tuple[np.ndarray, float]:
    """``(paths (bars, n, 3), gmd)`` from the strip's four edges ``(4, n, 3)`` = upper inner, upper outer, lower outer, lower inner."""
    nh = max(int(round(across * strip_h / strip_w)), 1)
    u, v = (np.arange(across) + 0.5) / across, (np.arange(nh) + 0.5) / nh
    a, b, c, d = edges
    out = [(1 - s) * ((1 - q) * a + q * b) + s * ((1 - q) * d + q * c) for q in u for s in v]
    return np.stack(out), 0.2235 * (strip_w / across + strip_h / nh)


def ring_bars(coil: StripCoil, across: int = 8, dphi: float = 6.0, *, mirror: bool = False) -> Tuple[List[np.ndarray], float]:
    """Every turn closed in its own plane: one array of bars per turn."""
    out, g = [], 0.0
    for k, c in coil.positions:
        e = coil.ring_edges(k, c, dphi, mirror=mirror)                       # inner, outer edge of the upper side
        low = e - np.array([0.0, coil.strip_h, 0.0])
        q, g = bars(np.stack([e[0], e[1], low[1], low[0]]), coil.strip_w, coil.strip_h, across)
        out.append(q)
    return out, g


def wound_bars(coil: StripCoil, across: int = 8, dphi: float = 6.0, *, leads: bool = True) -> Tuple[np.ndarray, float]:
    """The helix of a one-column coil, closed by a straight line between the ends of its leads (or of its legs)."""
    if coil.columns != 1:
        raise NotImplementedError("the links between the columns are not drawn")
    e = coil.wound_edges(0, dphi)
    if not leads and coil.lead > 0.0:
        e = e[:, 1:-1]
    q, g = bars(e, coil.strip_w, coil.strip_h, across)
    return np.concatenate([q, q[:, :1]], axis=1), g


def _split(path: np.ndarray, longest: float) -> np.ndarray:
    """The same polyline with no segment longer than ``longest``."""
    out = [path[:1]]
    for a, b in zip(path[:-1], path[1:]):
        n = max(int(math.ceil(np.linalg.norm(b - a) / longest)), 1)
        out.append(a + (b - a) * (np.arange(1, n + 1) / n)[:, None])
    return np.vstack(out)


def potential(points: np.ndarray, path: np.ndarray, wire: float = 0.0, chunk: int = 4_000_000) -> np.ndarray:
    """Vector potential [T m] of 1 A in a polyline, ``points`` (m, 3) and ``path`` (n, 3) in mm; ``wire`` = smallest distance used."""
    a, d = path[:-1], np.diff(path, axis=0)
    ln = np.linalg.norm(d, axis=1)
    ok = ln > 0.0
    a, d, ln = a[ok], d[ok], ln[ok]
    t = d / ln[:, None]
    out = np.empty((len(points), 3))
    step = max(chunk // max(len(a), 1), 1)
    for i in range(0, len(points), step):
        r = points[i:i + step, None] - a[None]
        s = np.einsum("mnk,nk->mn", r, t)
        q2 = np.maximum(np.einsum("mnk,mnk->mn", r, r) - s * s, wire * wire)
        # integral of ds / sqrt(q2 + (s - s')^2) from 0 to ln
        out[i:i + step] = (np.arcsinh(s / np.sqrt(q2 + 1e-300)) - np.arcsinh((s - ln) / np.sqrt(q2 + 1e-300))) @ t
    return MU0 / (4.0 * math.pi) * out


def flux_density(points: np.ndarray, path: np.ndarray, chunk: int = 4_000_000) -> np.ndarray:
    """Flux density [T] of 1 A in a polyline (mm)."""
    a, d = path[:-1], np.diff(path, axis=0)
    ln = np.linalg.norm(d, axis=1)
    ok = ln > 0.0
    a, d, ln = a[ok], d[ok], ln[ok]
    t = d / ln[:, None]
    out = np.empty((len(points), 3))
    step = max(chunk // max(len(a), 1), 1)
    for i in range(0, len(points), step):
        r = points[i:i + step, None] - a[None]
        s = np.einsum("mnk,nk->mn", r, t)
        q = r - s[:, :, None] * t[None]
        q2 = np.maximum(np.einsum("mnk,mnk->mn", q, q), 1e-24)
        f = (s / np.sqrt(q2 + s * s) - (s - ln) / np.sqrt(q2 + (s - ln) ** 2)) / q2
        out[i:i + step] = np.einsum("mn,mnk->mk", f, np.cross(t[None], q))
    return MU0 / (4.0 * math.pi) / MM * out


_X2 = 0.5 / math.sqrt(3.0)


def inductance(group_a: np.ndarray, group_b: np.ndarray, gmd: float, longest: float = 1.0, *, same: bool = False) -> float:
    """Mutual inductance [H] of two conductors given as bars of equal current ``(bars, n, 3)`` (closed paths, mm); ``same`` = self inductance."""
    b = [_split(q, longest) for q in group_b]
    mid = np.concatenate([np.concatenate([0.5 * (q[1:] + q[:-1]) - _X2 * np.diff(q, axis=0), 0.5 * (q[1:] + q[:-1]) + _X2 * np.diff(q, axis=0)]) for q in b])
    dl = np.concatenate([np.concatenate([0.5 * np.diff(q, axis=0)] * 2) for q in b])
    total = 0.0
    for p in group_a:
        total += float(np.einsum("mk,mk->", potential(mid, p, gmd), dl))
    return total * MM / (len(group_a) * len(group_b))


def self_inductance(turns: Sequence[np.ndarray], gmd: float, longest: float = 1.0) -> Tuple[float, np.ndarray]:
    """``(L of all turns in series, matrix between the turns)`` [H]."""
    n = len(turns)
    M = np.empty((n, n))
    for i in range(n):
        for j in range(i, n):
            M[i, j] = M[j, i] = inductance(turns[i], turns[j], gmd, longest, same=i == j)
    return float(M.sum()), M


def wound_against_rings(coil: StripCoil, across: int = 5, dphi: float = 9.0) -> Dict[str, float]:
    """Free-space inductance [H] of one coil: closed rings, the helix without leads, the helix with its leads."""
    rings, g = ring_bars(coil, across, dphi)
    L0, _m = self_inductance(rings, g)
    q, g = wound_bars(coil, across, dphi, leads=False)
    L1 = inductance(q, q, g, same=True)
    out = {"rings": L0, "helix": L1}
    if coil.lead > 0.0:
        q, g = wound_bars(coil, across, dphi, leads=True)
        out["helix_with_leads"] = inductance(q, q, g, same=True)
    return out
