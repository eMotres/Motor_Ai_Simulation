"""Supports and rigid links as one change of unknowns: ``u = T q``.

Every node keeps the directions no support takes from it; the nodes of a rigid face follow the 6 movements of its reference point.
``K q = Tᵀ K T`` stays symmetric positive definite, so one Cholesky factor serves the static cases and the natural modes, and the
reactions come out of ``K u - f`` without any penalty number.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp


def rigid_rows(x: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """(k,3,6): the movement of the points ``x`` when ``ref`` moves by (ux uy uz rx ry rz)."""
    d = np.asarray(x, float) - np.asarray(ref, float)
    R = np.zeros((len(d), 3, 6))
    R[:, 0, 0] = R[:, 1, 1] = R[:, 2, 2] = 1.0
    R[:, 0, 4], R[:, 0, 5] = d[:, 2], -d[:, 1]
    R[:, 1, 3], R[:, 1, 5] = -d[:, 2], d[:, 0]
    R[:, 2, 3], R[:, 2, 4] = d[:, 1], -d[:, 0]
    return R


@dataclass
class RigidLink:
    nodes: np.ndarray
    ref: np.ndarray


class Reduction:
    """``held`` = list of ``(nodes, directions (k,3) or (k,d,3))``: these directions of these nodes do not move."""

    def __init__(self, x: np.ndarray, held: list, links: list[RigidLink]):
        n = len(x)
        P = np.zeros((n, 3, 3))                             # sum of d dᵀ of the held directions
        for nodes, dirs in held:
            dirs = np.asarray(dirs, float)
            if dirs.ndim == 2:
                dirs = dirs[:, None, :]
            np.add.at(P, np.asarray(nodes, int), np.einsum("kdi,kdj->kij", dirs, dirs))
        touched = np.where(np.abs(P).sum(axis=(1, 2)) > 0)[0]
        basis = np.tile(np.eye(3), (n, 1, 1))               # columns = the free directions
        free = np.ones((n, 3), bool)
        if len(touched):
            val, vec = np.linalg.eigh(P[touched])
            free[touched] = val < 1e-6
            axis = np.abs(vec).max(axis=1).min(axis=1) > 1 - 1e-9        # axis-parallel directions stay on the axes (sparser)
            basis[touched] = vec
            self.axis_parallel = int(axis.sum())
        self.held_nodes = touched
        linked = np.full(n, -1)
        self.dropped = 0                                    # nodes of a rigid face that are also held: the support wins
        for i, l in enumerate(links):
            nodes = np.asarray(l.nodes, int)
            keep = free[nodes].all(axis=1)
            self.dropped += int((~keep).sum())
            if (linked[nodes[keep]] >= 0).any():
                raise ValueError("Two rigid faces share an edge: join them into one or leave a gap")
            linked[nodes[keep]] = i
        free[linked >= 0] = False
        node_i, k = np.nonzero(free)
        nq = len(node_i)
        self.nq_free, self.links, self.n = nq, links, n
        rows = (3 * node_i[:, None] + np.arange(3)).ravel()
        cols = np.repeat(np.arange(nq), 3)
        vals = basis[node_i, :, k].ravel()
        R, C, V = [rows], [cols], [vals]
        for i, l in enumerate(links):
            m = np.where(linked == i)[0]
            B = rigid_rows(x[m], l.ref)
            R.append(np.repeat(3 * m[:, None] + np.arange(3), 6, axis=1).ravel())
            C.append(np.tile(nq + 6 * i + np.arange(6), 3 * len(m)))
            V.append(B.ravel())
        R, C, V = np.concatenate(R), np.concatenate(C), np.concatenate(V)
        nz = np.abs(V) > 1e-14
        self.nq = nq + 6 * len(links)
        self.T = sp.csr_matrix((V[nz], (R[nz], C[nz])), shape=(3 * n, self.nq))

    def link_dofs(self, i: int) -> np.ndarray:
        return self.nq_free + 6 * i + np.arange(6)

    def reduce(self, A: sp.spmatrix) -> sp.csr_matrix:
        A = sp.csr_matrix(A)
        return sp.csr_matrix(self.T.T @ (A @ self.T))


def free_movements(x: np.ndarray, comp: np.ndarray, T_held: list, springs: list, scale: float):
    """Which movements of the whole part no support takes: ``[(component, vector of 6)]``; empty = the part is held.

    ``comp`` = connected component per node, ``T_held`` as in ``Reduction``, ``springs`` = ``[(nodes, directions)]`` the same way."""
    out = []
    for c in np.unique(comp[comp >= 0]):
        A = np.zeros((6, 6))
        inside = comp == c
        ref = x[inside].mean(axis=0)
        for nodes, dirs in list(T_held) + list(springs):
            nodes, dirs = np.asarray(nodes, int), np.asarray(dirs, float)
            if dirs.ndim == 2:
                dirs = dirs[:, None, :]
            m = inside[nodes]
            if not m.any():
                continue
            B = rigid_rows(x[nodes[m]], ref)
            B[:, :, 3:] /= scale
            r = np.einsum("kdi,kij->kdj", dirs[m], B).reshape(-1, 6)
            A += r.T @ r / len(r)
        val, vec = np.linalg.eigh(A)
        for v, w in zip(val, vec.T):
            if v < 1e-7:
                out.append((int(c), w, ref))
    return out
