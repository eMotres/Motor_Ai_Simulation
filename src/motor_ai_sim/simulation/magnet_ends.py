"""Eddy loss of a magnet piece of FINITE length, from the solved 2-D field.

A 2-D solve describes a magnet that is infinitely long: the eddy current runs
along the axis and closes at infinity.  A real piece, one slice or a solid
magnet as long as the stack, has two ends, and the current has to turn there.
That takes loss away, and how much depends on the PATTERN of the field, not only
on the size of the magnet.

For a current limited by the resistance of the piece the answer is exact.  With
E = -dA/dt e_z - grad(phi), div J = 0 inside and no current through the surface,
the field is split into the Neumann modes of the cross-section,

    -lap psi_m = kappa_m^2 psi_m,   d psi_m/dn = 0 on the outline,
    integral psi_m psi_n dS = delta_mn,   c_m = integral psi_m dA/dt dS,

and a piece of length l dissipates

    P = sigma l * sum_m c_m^2 F(kappa_m l),     F(x) = 1 - tanh(x/2)/(x/2).

The 2-D loss of the same field is the same sum with F = 1.  The constant mode
carries no loss in either: the net current of a piece is zero.

Russell and Norsworthy's factor (Proc. IEE 105A, 1958, 163) is F for one mode,
the half wave across the whole magnet, kappa = pi/w.  It is right for a field
that is uniform over the magnet.  The loss of a permanent-magnet rotor comes from
slot and winding harmonics whose half wave is a fraction of the magnet: they sit
in higher modes, where the ends count for less.  Slices therefore help LESS than
the uniform-field factor says, and the error is on the unsafe side: 5 mm slices of
a 17 mm magnet keep 8 % of a uniform field's loss and 31 % of the loss of a
harmonic with a half wave of 6.5 mm.

NOT INCLUDED: the reaction field of the current that turns at the ends (it lowers
the loss, by a few per cent while the piece is smaller than its skin depth) and
current that crosses the glue between two slices (it raises the loss).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

#: Below this argument ``1 - tanh(x)/x`` loses its leading digits; the series is used.
_SERIES_X = 1e-3


def end_factor(kappa_l) -> np.ndarray:
    """F(x) = 1 - tanh(x/2)/(x/2): the share of the 2-D loss one mode keeps in a
    piece of length l, x = kappa*l.  0 for a thin slice, 1 for a long one."""
    y = 0.5 * np.abs(np.asarray(kappa_l, float))
    small = y < _SERIES_X
    safe = np.where(small, 1.0, y)
    return np.where(small, y ** 2 / 3.0 - 2.0 * y ** 4 / 15.0, 1.0 - np.tanh(safe) / safe)


def p1_matrices(points: np.ndarray, tri: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(nodes, K, M) of linear triangles: the nodes used, the integrals of
    grad u . grad v and of u v over them, dense, in the order of ``nodes``."""
    nodes, loc = np.unique(np.asarray(tri, int), return_inverse=True)
    loc = np.asarray(loc).reshape(np.asarray(tri).shape)
    x, y = np.asarray(points, float)[0][tri], np.asarray(points, float)[1][tri]
    b = np.array([y[1] - y[2], y[2] - y[0], y[0] - y[1]])
    c = np.array([x[2] - x[1], x[0] - x[2], x[1] - x[0]])
    area = 0.5 * np.abs(b[0] * c[1] - b[1] * c[0])
    n = nodes.size
    K, M = np.zeros((n, n)), np.zeros((n, n))
    for i in range(3):
        for j in range(3):
            np.add.at(K, (loc[i], loc[j]), (b[i] * b[j] + c[i] * c[j]) / (4.0 * area))
            np.add.at(M, (loc[i], loc[j]), area / (6.0 if i == j else 12.0))
    return nodes, K, M


class MagnetPieces:
    """The magnets of a section, cut into pieces of one axial length.

    ``add_body`` takes one WHOLE magnet (its degrees of freedom and the matrices of
    grad.grad and of the mass, conductivity 1).  ``frame`` returns, for one field
    dA/dt, the pair (2-D loss, loss of the finite pieces), both for unit
    conductivity and unit length, summed over the magnets given.
    """

    def __init__(self, piece_m: float):
        self.piece_m = float(piece_m)
        if not (np.isfinite(self.piece_m) and self.piece_m > 0.0):
            raise ValueError("the axial length of a magnet piece must be a positive number, got %r" % (piece_m,))
        self._bodies: List[Tuple[np.ndarray, np.ndarray, np.ndarray]] = []

    def __len__(self) -> int:
        return len(self._bodies)

    def add_body(self, dofs: Sequence[int], stiffness: np.ndarray, mass: np.ndarray) -> None:
        from scipy.linalg import eigh
        K, M = np.asarray(stiffness, float), np.asarray(mass, float)
        lam, psi = eigh(0.5 * (K + K.T), 0.5 * (M + M.T))
        keep = end_factor(np.sqrt(np.clip(lam, 0.0, None)) * self.piece_m)
        proj = psi.T @ M
        proj[0] = 0.0                  # the constant mode: no net current, no loss
        self._bodies.append((np.asarray(dofs, int), proj, keep))

    def frame(self, dadt: np.ndarray) -> Tuple[float, float]:
        p2 = p3 = 0.0
        for dofs, proj, keep in self._bodies:
            c2 = np.abs(proj @ np.asarray(dadt)[dofs]) ** 2
            p2 += float(c2.sum())
            p3 += float(keep @ c2)
        return p2, p3


def loss_share(two_d: Sequence[float], finite: Sequence[float]) -> Optional[float]:
    """Loss of the finite pieces against the 2-D loss of the SAME field, over a
    whole window; None when the window holds no loss."""
    a, b = float(np.sum(np.asarray(two_d, float))), float(np.sum(np.asarray(finite, float)))
    if not (np.isfinite(a) and np.isfinite(b)) or a <= 0.0:
        return None
    return min(max(b / a, 0.0), 1.0)


def apply_to_report(rep: Dict[str, Any], *, share: Optional[float], sigma_ratio: float, piece_mm: float,
                    n_magnets: int, why_not: str = "") -> Tuple[float, Dict[str, Any]]:
    """(what the magnet watts of the field solve are multiplied by, the report).

    ``rep`` is the block of ``losses.magnet_segmentation``; its ``factor`` was the
    number the conductivity was scaled with in the field.  ``sigma_ratio`` =
    conductivity of the card / conductivity in the field.  From here on ``factor``
    is what its readers take it for: the loss of these pieces against the loss of
    an infinitely long magnet in the same field; ``field_sigma_factor`` = 1 / ``sigma_ratio``."""
    from motor_ai_sim.simulation.losses import russell_norsworthy_factor
    out = dict(rep or {})
    out["piece_mm"] = float("%.6g" % piece_mm)
    out["field_sigma_factor"] = float("%.6g" % (1.0 / float(sigma_ratio)))
    if share is None:
        out["end_effect"] = "not computed: " + (why_not or "no eddy field in the magnets")
        return 1.0, out
    uniform = russell_norsworthy_factor(piece_mm, float(out.get("width_mm") or 0.0))
    k = float(share) * float(sigma_ratio)
    out.update({
        "factor": float("%.6g" % share), "field_to_loss": float("%.6g" % k),
        "uniform_field_factor": float("%.6g" % uniform), "n_magnets_solved": int(n_magnets),
        "end_effect": "per mode",
        "model": ("end effect of a %.4g mm long piece, for every mode of the solved field over the section of the "
                  "magnet (resistance-limited; a field uniform over the magnet would leave x %.3g)"
                  % (piece_mm, uniform))})
    return k, out
