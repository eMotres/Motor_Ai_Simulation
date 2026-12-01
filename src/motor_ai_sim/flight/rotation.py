"""SO(3) helpers: hat / vee, exponential map, orthonormality check.  The attitude is always a rotation matrix (no Euler angles)."""
from __future__ import annotations

import math

import numpy as np


def hat(v) -> np.ndarray:
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    return np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])


def vee(m) -> np.ndarray:
    return np.array([m[2, 1], m[0, 2], m[1, 0]], dtype=float)


def expm_so3(w) -> np.ndarray:
    """Rodrigues: exp(hat(w))."""
    th = float(np.linalg.norm(w))
    k = hat(w)
    if th < 1e-9:
        return np.eye(3) + k + 0.5 * k @ k
    return np.eye(3) + (math.sin(th) / th) * k + ((1.0 - math.cos(th)) / (th * th)) * (k @ k)


def orthonormal_error(r) -> float:
    """max |R^T R - I|."""
    return float(np.max(np.abs(r.T @ r - np.eye(3))))


def reorthonormalise(r) -> np.ndarray:
    """Nearest rotation (polar factor via SVD); only used to remove the 1e-16 drift of a long run."""
    u, _, vt = np.linalg.svd(r)
    q = u @ vt
    if np.linalg.det(q) < 0:
        u[:, 2] *= -1.0
        q = u @ vt
    return q
