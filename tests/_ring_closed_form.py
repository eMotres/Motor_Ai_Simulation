"""Two concentric rings on a common joint, spinning: the closed solution.

Plane stress, each ring isotropic.  In a ring
``u = P r + Q / r - (1 - nu^2) rho w^2 r^3 / 8E`` and
``s_r = E/(1-nu) P - E/((1+nu) r^2) Q - (3+nu)/8 rho w^2 r^2``; the four
constants follow from two free surfaces, one common radial stress and the
displacement jump ``fit`` at the joint.  Used as the reference of the rotor's
joints: a shrunk band, a glued hub, a band whose fit has opened.
"""
from __future__ import annotations

import math

import numpy as np


def ring_of(pm, a: float, b: float) -> tuple:
    """The ring a..b (mm) of a part card, per metre of stack: a laminated core
    has the stacking factor's share of the sheet's stiffness and weight."""
    k = pm.stacking_factor
    return a, b, pm.E * k, pm.nu, pm.density * k


def joint_pressure(inner, outer, rpm: float, fit_mm: float = 0.0) -> float:
    """Contact pressure of the joint, Pa; negative = the joint pulls.

    ``inner`` / ``outer`` = (inner radius mm, outer radius mm, E Pa, nu, density
    kg/m3).  ``fit_mm`` is the radial interference at rest, negative = a gap (the
    formula then answers for a joint that is held shut)."""
    w2 = (rpm * math.pi / 30.0) ** 2
    rings = [(a * 1e-3, b * 1e-3, E, nu, rho) for a, b, E, nu, rho in (inner, outer)]

    def s_r(ring, r):
        _a, _b, E, nu, rho = ring
        return (np.array([E / (1.0 - nu), -E / ((1.0 + nu) * r * r)]),
                -(3.0 + nu) / 8.0 * rho * w2 * r * r)

    def disp(ring, r):
        _a, _b, E, nu, rho = ring
        return (np.array([r, 1.0 / r]),
                -(1.0 - nu * nu) * rho * w2 * r ** 3 / (8.0 * E))

    i, o = rings
    rj = i[1]
    M, R = np.zeros((4, 4)), np.zeros(4)
    c, p = s_r(i, i[0])
    M[0, :2], R[0] = c, -p
    c, p = s_r(o, o[1])
    M[1, 2:], R[1] = c, -p
    c1, p1 = s_r(i, rj)
    c2, p2 = s_r(o, rj)
    M[2, :2], M[2, 2:], R[2] = c1, -c2, p2 - p1
    c1, p1 = disp(i, rj)
    c2, p2 = disp(o, rj)
    M[3, :2], M[3, 2:], R[3] = -c1, c2, fit_mm * 1e-3 - (p2 - p1)
    scale = np.abs(M).max(axis=0)
    x = np.linalg.solve(M / scale, R) / scale
    c, p = s_r(i, rj)
    return -(float(c @ x[:2]) + p)
