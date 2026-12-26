"""A shaded picture of a triangle surface with a banded field on it, without a graphics card: numpy only (for the one-page PDF).

The colours are the ones of the field maps in the browser (the jet ramp in 11 bands, ``web/src/modules/viewer3d/internal/fieldColour.ts``).
"""
from __future__ import annotations

import numpy as np

N_BANDS = 11
VIEWS = {"iso": ((1.0, -1.0, 0.8), (0, 0, 1)), "iso_back": ((-1.0, 1.0, -0.8), (0, 0, 1)), "front": ((0, -1, 0), (0, 0, 1)),
         "side": ((1, 0, 0), (0, 0, 1)), "top": ((0, 0, 1), (0, 1, 0))}
_PLAIN = np.array([0.70, 0.74, 0.79])


def band_rgb(t: np.ndarray, bands: int = N_BANDS) -> np.ndarray:
    x = np.clip(np.nan_to_num(t), 0, 1)
    x = (np.minimum(np.floor(x * bands), bands - 1) + 0.5) / bands
    return np.stack([np.clip(1.5 - np.abs(4 * x - c), 0, 1) for c in (3, 2, 1)], axis=-1)


def _axes(view):
    d, up = VIEWS[view] if isinstance(view, str) else view
    d = np.asarray(d, float); d /= np.linalg.norm(d)
    right = np.cross(np.asarray(up, float), d); right /= np.linalg.norm(right)
    return right, np.cross(d, right), d


def render(nodes, tris, value=None, *, vmin=0.0, vmax=1.0, view="iso", size=(900, 700), highlight=None, ghost=None, frame=None,
           supersample=2) -> np.ndarray:
    """uint8 (h, w, 3).  ``tris`` (k,3) or (k,6); ``value`` per node; ``highlight`` = {triangle index array: rgb} painted over the plain
    colour; ``ghost`` = nodes of the undeformed shape, drawn as a grey outline; ``frame`` = nodes the picture is fitted to."""
    nodes = np.asarray(nodes, float)
    tris = np.asarray(tris)
    if tris.shape[1] == 6:                                  # four flat triangles per curved one
        order = np.arange(len(tris))
        tris, src = np.concatenate([tris[:, [0, 3, 5]], tris[:, [3, 1, 4]], tris[:, [5, 4, 2]], tris[:, [3, 4, 5]]]), np.tile(order, 4)
    else:
        src = np.arange(len(tris))
    w, h = size[0] * supersample, size[1] * supersample
    right, up, d = _axes(view)
    basis = np.stack([right, up, d], axis=1)
    fit = (np.asarray(frame, float) if frame is not None else nodes[np.unique(tris)]) @ basis
    lo, hi = fit[:, :2].min(axis=0), fit[:, :2].max(axis=0)
    scale = 0.92 * min(w / max(hi[0] - lo[0], 1e-9), h / max(hi[1] - lo[1], 1e-9))
    mid = (lo + hi) / 2

    def screen(p):
        q = p @ basis
        return np.stack([(q[:, 0] - mid[0]) * scale + w / 2, h / 2 - (q[:, 1] - mid[1]) * scale, q[:, 2]], axis=1)

    s = screen(nodes)
    depth, idx, bary = _raster(s, tris, w, h)
    hit = idx >= 0
    p = nodes[tris]
    nrm = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1), 1e-30)[:, None]
    nv = nrm @ basis
    light = np.array([0.35, 0.45, 0.82]); light /= np.linalg.norm(light)
    lam = np.abs(nv @ light)
    img = np.ones((h * w, 3))
    ii = idx[hit]
    if value is not None:
        v = np.asarray(value, float)[tris[ii]]
        t = ((v * bary[hit]).sum(axis=1) - vmin) / max(vmax - vmin, 1e-30)
        col = band_rgb(t) * (0.62 + 0.38 * lam[ii])[:, None]
    else:
        base = np.tile(_PLAIN, (len(tris), 1))
        for sel, rgb in (highlight or []):
            m = np.isin(src, sel)
            base[m] = rgb
        col = base[ii] * (0.45 + 0.55 * lam[ii])[:, None]
    img[hit] = col
    # outlines: where the depth or the normal jumps from one pixel to the next
    dep = np.where(hit, depth, -1e9).reshape(h, w)
    nmap = np.zeros((h * w, 3)); nmap[hit] = nv[ii]; nmap = nmap.reshape(h, w, 3)
    jump = np.zeros((h, w), bool)
    tol = 0.012 * float(np.linalg.norm(hi - lo))
    for ax in (0, 1):
        dd = np.abs(np.diff(dep, axis=ax)) > tol
        dn = (np.take(nmap, range(1, nmap.shape[ax]), ax) * np.take(nmap, range(nmap.shape[ax] - 1), ax)).sum(-1) < 0.55
        dn &= (np.take(dep, range(1, h if ax == 0 else w), ax) > -1e8) & (np.take(dep, range((h if ax == 0 else w) - 1), ax) > -1e8)
        e = dd | dn
        if ax == 0:
            jump[1:] |= e
        else:
            jump[:, 1:] |= e
    img = img.reshape(h, w, 3)
    img[jump] *= 0.35
    if ghost is not None:
        g = screen(np.asarray(ghost, float))
        _, gi, _ = _raster(g, tris, w, h)
        inside = (gi >= 0).reshape(h, w)
        e = np.zeros((h, w), bool)
        e[1:] |= inside[1:] != inside[:-1]
        e[:, 1:] |= inside[:, 1:] != inside[:, :-1]
        for k in (1, 2):
            e[k:] |= e[:-k]
        img[e] = 0.55 * img[e] + 0.45 * np.array([0.35, 0.38, 0.42])
    img = img.reshape(h // supersample, supersample, w // supersample, supersample, 3).mean(axis=(1, 3))
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)


def _raster(s, tris, w, h):
    """Per pixel: depth, triangle, barycentric weights.  Triangles are filled by their pixel boxes, grouped by box size."""
    p = s[tris]
    lo = np.clip(np.floor(p[:, :, :2].min(axis=1)).astype(int), 0, [w - 1, h - 1])
    hi = np.clip(np.ceil(p[:, :, :2].max(axis=1)).astype(int), 0, [w - 1, h - 1])
    a, b, c = p[:, 0], p[:, 1], p[:, 2]
    den = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    ok = np.abs(den) > 1e-12
    depth = np.full(w * h, -np.inf); idx = np.full(w * h, -1); bary = np.zeros((w * h, 3))
    count = (hi[:, 0] - lo[:, 0] + 1) * (hi[:, 1] - lo[:, 1] + 1)
    order = np.where(ok)[0]
    order = order[np.argsort(count[order])]
    start = 0
    while start < len(order):
        end = start + max(1, int(np.searchsorted(np.cumsum(count[order[start:]]), 3_000_000, side="right")))
        sel = order[start:end]; start = end
        nx = hi[sel, 0] - lo[sel, 0] + 1
        rep = np.repeat(np.arange(len(sel)), count[sel])
        off = np.arange(len(rep)) - np.repeat(np.cumsum(count[sel]) - count[sel], count[sel])
        t = sel[rep]
        x = lo[t, 0] + off % nx[rep]; y = lo[t, 1] + off // nx[rep]
        px, py = x + 0.5 - a[t, 0], y + 0.5 - a[t, 1]
        l1 = (px * (c[t, 1] - a[t, 1]) - (c[t, 0] - a[t, 0]) * py) / den[t]
        l2 = ((b[t, 0] - a[t, 0]) * py - px * (b[t, 1] - a[t, 1])) / den[t]
        l0 = 1 - l1 - l2
        m = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6)
        t, l0, l1, l2, pix = t[m], l0[m], l1[m], l2[m], (y * w + x)[m]
        z = l0 * a[t, 2] + l1 * b[t, 2] + l2 * c[t, 2]
        o = np.lexsort((z, pix))
        last = np.r_[pix[o][1:] != pix[o][:-1], True] if len(o) else np.zeros(0, bool)
        o = o[last]
        better = z[o] > depth[pix[o]]
        o = o[better]
        q = pix[o]
        depth[q], idx[q], bary[q] = z[o], t[o], np.stack([l0[o], l1[o], l2[o]], axis=1)
    return depth, idx, bary
