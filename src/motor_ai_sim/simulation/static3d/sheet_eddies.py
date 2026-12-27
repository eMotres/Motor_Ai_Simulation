# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Eddy currents in the plane of the sheets, for small alternating currents on top of a solved field.

The field that enters a stack through its end faces crosses the sheets and drives currents around every tooth, in the plane of the sheet: insulation
between sheets does not stop them.  The 2-D model cannot see them, a static 3-D model lets that field pass freely.  They heat the end of a stack; what
they hold back is small: 0.07 % of the inductance of a wound 200 mm stator at 1 kHz, 0.3 % at 10 kHz (calculated).

In a stack the current has no component along the shaft, ``J = curl(t e_z)`` with one number ``t`` per point of the sheet, and the field is

    H = T0 + t e_z - grad(omega)     in the sheets,     H = T0 - grad(omega)     elsewhere.

``omega`` is the potential of :mod:`omega`, on the same mesh; ``t`` is quadratic in the plane, one value along each slab (sheets do not share
their currents), zero on the outline of the iron.  With ``exp(i w t)`` and the slope ``D`` of the magnetisation curve in every point:

    div(D H) = 0,        -div(grad(t) / (kf sigma)) + i w (D H)_z = 0.

``t`` lives slab by slab and is eliminated there; what remains for ``omega`` is the static matrix minus a symmetric complex part, solved by conjugate
gradients with the preconditioner of the static problem.

Not here: currents in magnets, shaft, housing and copper, and the classical loss inside the thickness of one sheet.

Units: SI."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl

from .omega import OmegaModel, OmegaSolution
from .prism import GW, PHI, TRI_W, PrismSpace

__all__ = ["SheetEddies", "sheet_currents"]


def sheet_currents(s: PrismSpace, tri: np.ndarray) -> Tuple[np.ndarray, np.ndarray, int]:
    """Numbers ``(6, T)`` of the current function ``t`` on the sheets ``tri``, -1 on their outline, which no current crosses; signs; how many there are."""
    rest = np.setdiff1d(np.arange(s.T), tri)
    red, sign = s.red2[s.conn[:, tri]], s.sgn2[s.conn[:, tri]]
    free = np.zeros(s.n2, bool)
    free[red[red >= 0]] = True
    edge = s.red2[s.conn[:, rest]]
    free[edge[edge >= 0]] = False
    number = np.full(s.n2 + 1, -1)
    number[:-1][free] = np.arange(int(free.sum()))
    return number[red], sign, int(free.sum())                               # red = -1 reads the last entry, also -1


class SheetEddies:
    """``SheetEddies(solution, {material number: conductivity of the steel [S/m]}).at(1000.0)`` -> inductances and resistances of the coil groups."""

    def __init__(self, sol: OmegaSolution, conductivity: Mapping[int, float]):
        m = sol.model
        if sol.linear_iron or not m._iron:
            raise ValueError("a solution with the magnetisation curve is needed: solve() without linear_iron")
        self.model, self.sol = m, sol
        self.K, self.F, self.A, tens = m.tangent(sol)
        s = m.space
        self._parts: List[Dict[str, Any]] = []
        for g, D in zip(m._iron, tens):
            number = g["number"]
            sigma = float(conductivity.get(number, 0.0)) * g["law"].kf
            if sigma <= 0.0 or g["law"].kf >= 1.0:
                continue
            if g["on"] is not None:
                raise ValueError("a sheet material must fill the same triangles in every slab")
            tri = g["tri"]
            red = s.red2[s.conn[:, tri]]
            loc, sign, nt = sheet_currents(s, tri)
            on = loc >= 0
            ia, ib = np.repeat(loc, 6, 0), np.tile(loc, (6, 1))
            keep = (ia >= 0) & (ib >= 0)
            ss = np.repeat(sign, 6, 0) * np.tile(sign, (6, 1))
            sq = lambda v: sp.csc_matrix(((v.reshape(36, -1) * ss)[keep], (ia[keep], ib[keep])), (nt, nt))
            R = sq(s._S2[:, :, tri] / sigma)
            area = s.area[tri]
            f = s.fine
            glob = np.where(on, loc, 0)
            for i, k in enumerate(g["slabs"]):
                h, d = s.h[k], D[:, :, i]                                   # (3, 3, 3 z-points, 6 points, T)
                w = h * GW[:, None, None] * TRI_W[None, :, None] * area
                M = sq(np.einsum("gqT,gqT,qa,qb->abT", w, d[2, 2], PHI, PHI, optimize=True))
                W = np.stack([d[0, 2] * w, d[1, 2] * w, d[2, 2] * w / h]).reshape(54, -1)      # G is (T, direction and point, function)
                order = np.arange(54).reshape(3, 3, 6).transpose(1, 2, 0).ravel()               # its rows run z-point, point, direction
                WG = g["G"] * W[order].T[:, :, None]
                P = np.repeat(np.tile(PHI, (3, 1)), 3, axis=0)                                  # (54, 6)
                C = np.einsum("Trn,ra->naT", WG, P, optimize=True)                               # (18, 6, T)
                rows, cols, vals = [], [], []
                for c in range(3):
                    l = 2 * int(k) + c
                    if not f.first <= l < f.last:
                        continue
                    r = np.broadcast_to(red[:, None], (6, 6, len(tri)))
                    q = np.broadcast_to(glob[None], (6, 6, len(tri)))
                    ok = (r >= 0) & np.broadcast_to(on[None], r.shape)
                    rows.append(((l - f.first) * f.n2 + r)[ok])
                    cols.append(q[ok])
                    vals.append((C[6 * c:6 * c + 6] * sign[:, None] * sign[None])[ok])
                C = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), (s.n, nt))
                Ft = np.zeros((nt, len(self.F)))
                if g["T0"] is not None:
                    q = np.einsum("dgqT,JdgqT->JgqT", d[2], g["T0"][:, :, i], optimize=True) * w
                    v = np.einsum("JgqT,qa->JaT", q, PHI, optimize=True) * sign
                    for j in range(len(self.F)):
                        Ft[:, j] = np.bincount(glob[on], v[j][on], nt)
                self._parts.append({"R": R * h, "M": M, "C": C, "CT": C.T.tocsr(), "Ft": Ft, "slab": int(k), "material": number})

    def _operator(self, w: float):
        """Factors of the current functions at ``w`` and the matrix of the potential that is left when they are eliminated."""
        lu = [spl.splu((q["R"] + 1j * w * q["M"]).tocsc()) for q in self._parts] if w > 0.0 else []

        def A(v):
            out = self._both(lambda u: self.K @ u, v)
            for q, f in zip(self._parts, lu):
                out -= q["C"] @ (1j * w * f.solve(q["CT"] @ v))
            return out

        return lu, A

    @staticmethod
    def _both(op, v):
        return op(v.real) + 1j * op(v.imag)

    def _solve(self, A, b: np.ndarray, tol: float, maxiter: int) -> Tuple[np.ndarray, int]:
        """Conjugate gradients without conjugation: the matrix is symmetric, not hermitian."""
        prec = self.model._prec
        x, r, it = np.zeros_like(b), b.copy(), 0
        z = self._both(prec, r)
        p, rho = z.copy(), r @ z
        ref = math.sqrt(abs(np.vdot(r, z)))
        while ref > 0.0 and math.sqrt(abs(np.vdot(r, z))) > tol * ref:
            if it >= maxiter:
                raise RuntimeError("the linear solver did not converge in %d steps" % maxiter)
            q = A(p)
            a = rho / (p @ q)
            x += a * p
            r -= a * q
            z = self._both(prec, r)
            new = r @ z
            p = z + (new / rho) * p
            rho = new
            it += 1
        return x, it

    def at(self, frequency: float, tol: float = 1e-5, maxiter: int = 300) -> Dict[str, Any]:
        """``{"L": (J, J) [H], "R": (J, J) [Ohm], "loss": [W] in the sheets of each part at 1 A peak in one group, ...}`` of the whole machine."""
        m, w = self.model, 2.0 * math.pi * float(frequency)
        lu, A = self._operator(w)
        n = len(self.F)
        lam, loss, its = np.array(self.A, complex), np.zeros((n, len(self._parts))), []
        ts: List[List[np.ndarray]] = []
        for j in range(n):
            b = self.F[j].astype(complex)
            for q, f in zip(self._parts, lu):
                b -= q["C"] @ (1j * w * f.solve(q["Ft"][:, j].astype(complex)))
            x, it = self._solve(A, b, tol, maxiter)
            its.append(it)
            t = [1j * w * f.solve(q["CT"] @ x - q["Ft"][:, j]) for q, f in zip(self._parts, lu)]
            lam[:, j] -= self.F @ x
            for i, (q, v) in enumerate(zip(self._parts, t)):
                lam[:, j] += q["Ft"].T @ v
                loss[j, i] = 0.5 * float(np.vdot(v, q["R"] @ v).real)
            ts.append(t)
        k = m.copies
        return {"frequency": float(frequency), "L": lam.real * k, "R": -w * lam.imag * k, "loss": loss * k, "iterations": its, "t": ts}

    def driven(self, frequency: float, flux: Mapping[Tuple[int, int], np.ndarray], tol: float = 1e-4, maxiter: int = 300, currents: bool = False) -> Any:
        """Loss [W] in the sheets of each part of the mesh when a field from outside alternates across them, with the field of the currents themselves:
        ``flux[(material number, slab)] = integral(phi_a B_z)`` over the slab, peak values, one per number of :func:`sheet_currents`.  ``currents``: the functions
        ``t`` of the parts [A/m] beside it."""
        w = 2.0 * math.pi * float(frequency)
        lu, A = self._operator(w)
        g = [np.asarray(flux.get((q["material"], q["slab"]), np.zeros(q["R"].shape[0])), complex) for q in self._parts]
        b = -sum(q["C"] @ (1j * w * f.solve(v)) for q, f, v in zip(self._parts, lu, g))
        x, _it = self._solve(A, b, tol, maxiter)
        t = [1j * w * f.solve(q["CT"] @ x - v) for q, f, v in zip(self._parts, lu, g)]
        loss = np.array([0.5 * float(np.vdot(v, q["R"] @ v).real) for q, v in zip(self._parts, t)])
        return (loss, t) if currents else loss
