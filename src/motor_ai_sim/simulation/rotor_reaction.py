"""Reduce native P2 differential reluctivity to a P1 rotor operator."""
from __future__ import annotations

import numpy as np
from scipy import sparse

from .eddy_solver_2d import _tri_geom


def mean_rotor_differential_stiffness(p2, field, p, t, nu_elem, rotor_offset,
                                      *, return_tensors=False):
    """Assemble Kd from the full P2 field and native, unclamped quadrature law."""
    p = np.asarray(p, float); t = np.asarray(t, int)
    ne = t.shape[1]
    nu = np.asarray(nu_elem, float)
    if nu.shape != (ne,) or not np.all(np.isfinite(nu)) or np.any(nu <= 0):
        raise ValueError("invalid rotor secant reluctivity")
    tensors = np.zeros((ne, 2, 2), float)
    tensors[:, 0, 0] = nu; tensors[:, 1, 1] = nu
    _, info = p2.Kpw(np.asarray(field, float))
    for k, ids, curve, grad, B, nuq in info:
        ids = np.asarray(ids, int) - int(rotor_offset)
        if np.all(ids < 0):
            continue
        if np.any((ids < 0) | (ids >= ne)):
            raise ValueError("saturable block straddles the rotor offset")
        nup = np.asarray(p2._nup(curve, B, nuq), float)
        dhdb = np.asarray(nuq) + 2.0 * nup * np.asarray(B) ** 2
        if not np.all(np.isfinite(dhdb)) or np.any(dhdb <= 0):
            raise ValueError("nonpositive rotor differential reluctivity")
        weight = np.asarray(p2.sat_sub[k][0].dx, float)
        if weight.shape != np.asarray(nuq).shape:
            raise ValueError("native quadrature shape mismatch")
        weight = weight / weight.sum(axis=1)[:, None]
        gg = np.asarray(grad, float)
        d = np.einsum('eq,eq->e', weight, nuq)[:, None, None] * np.eye(2)
        d += 2.0 * np.einsum('eq,eq,ieq,jeq->eij', weight, nup, gg, gg)
        tensors[ids] = d
    eig = np.linalg.eigvalsh(tensors)
    if not np.all(np.isfinite(eig)) or np.any(eig <= 0):
        raise ValueError("nonpositive assembled rotor differential tensor")
    if return_tensors:
        return tensors
    return assemble_rotor_tensor_stiffness(p, t, tensors)


def commensurate_tensor_mean(tensors, sat_ids, maps):
    """Rotate native tangent tensors through the exact pole-pair images."""
    out = np.asarray(tensors, float).copy()
    sat = np.asarray(sat_ids, int)
    if not len(maps) or not sat.size:
        return out
    base = out[sat].copy()
    total = base.copy()
    for j, angle, sign in maps:
        j = np.asarray(j, int); angle = np.asarray(angle, float)
        if j.shape != sat.shape or angle.shape != sat.shape:
            raise ValueError("differential tensor image shape mismatch")
        # Native maps return the image-to-target angle, matching the vector
        # history assembly.  The potential sign squares away for a tensor.
        c, s = np.cos(angle), np.sin(angle)
        R = np.stack((np.stack((c, -s), -1), np.stack((s, c), -1)), -2)
        D = base[j]
        total += R @ D @ np.swapaxes(R, 1, 2)
    out[sat] = total / (len(maps) + 1)
    return out


def assemble_rotor_tensor_stiffness(p, t, tensors):
    p = np.asarray(p, float); t = np.asarray(t, int)
    tensors = np.asarray(tensors, float)
    eig = np.linalg.eigvalsh(tensors)
    if not np.all(np.isfinite(eig)) or np.any(eig <= 0):
        raise ValueError("nonpositive rotor differential tensor")
    ne = t.shape[1]
    area, gx, gy = _tri_geom(p, t)
    G = np.stack((gx, gy), axis=-1).transpose(1, 0, 2)
    ke = area[:, None, None] * (G @ tensors @ np.swapaxes(G, 1, 2))
    rows = np.broadcast_to(t.T[:, :, None], (ne, 3, 3)).ravel()
    cols = np.broadcast_to(t.T[:, None, :], (ne, 3, 3)).ravel()
    return sparse.csr_matrix((ke.ravel(), (rows, cols)), shape=(p.shape[1],) * 2)
