"""Geometric tracking controller on SE(3) (Lee, Leok, McClamroch 2010): the attitude error is on the rotation matrices,
Psi = 1/2 tr(I - Rd^T R), e_R = 1/2 vee(Rd^T R - R^T Rd); no Euler angles.  The desired angular velocity / acceleration are
taken as zero (the paper's tracking terms of d/dt Rd are left out: stated in the run file as ``controller.feedforward``).
World frame z up, gravity -z, body z the thrust axis."""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional, Tuple

import numpy as np

from motor_ai_sim.flight.rotation import hat, vee

G0 = 9.80665
E3 = np.array([0.0, 0.0, 1.0])


def default_gains(mass: float, inertia_diag, pos_wn: float = 4.0, att_wn: float = 14.0, zeta: float = 0.9) -> Dict[str, float]:
    jm = float(np.mean(inertia_diag))
    return {"kx": mass * pos_wn ** 2, "kv": 2.0 * zeta * pos_wn * mass, "kR": jm * att_wn ** 2, "kW": 2.0 * zeta * att_wn * jm}


def desired_attitude(f_vec: np.ndarray, b1d: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(f_vec)
    b3 = f_vec / n if n > 1e-9 else E3.copy()
    b2 = np.cross(b3, b1d)
    nb2 = np.linalg.norm(b2)
    if nb2 < 1e-9:                                              # heading parallel to thrust: pick any perpendicular
        b2 = np.cross(b3, np.array([0.0, 1.0, 0.0]) if abs(b3[1]) < 0.9 else np.array([1.0, 0.0, 0.0]))
        nb2 = np.linalg.norm(b2)
    b2 = b2 / nb2
    b1 = np.cross(b2, b3)
    return np.column_stack([b1, b2, b3])


def attitude_error(R: np.ndarray, Rd: np.ndarray) -> Tuple[float, np.ndarray]:
    psi = 0.5 * float(np.trace(np.eye(3) - Rd.T @ R))
    e_r = 0.5 * vee(Rd.T @ R - R.T @ Rd)
    return psi, e_r


def control(t: float, x, v, R, W, ref: Mapping[str, np.ndarray], mass: float, J: np.ndarray, gains: Mapping[str, float],
            f_min: float = 0.0, pos_force_cap_frac: float = 0.5) -> Dict[str, Any]:
    """Returns the collective thrust f [N] along the body z axis and the body moment M [N m].  Rotors push one way only: f is floored at
    ``f_min`` (the paper's f can be negative when the vehicle is more than 90 degrees off; a floor keeps the moments realisable)."""
    ex, ev = x - ref["x"], v - ref["v"]
    fb = -gains["kx"] * ex - gains["kv"] * ev
    cap = pos_force_cap_frac * mass * G0
    nfb = float(np.linalg.norm(fb))
    if cap > 0 and nfb > cap:                                   # the position loop may not use all the thrust the attitude loop needs
        fb = fb * (cap / nfb)
    f_des = fb + mass * (G0 * E3 + ref["a"])
    f = max(float(f_des @ (R @ E3)), f_min)
    Rd = desired_attitude(f_des, ref["b1"])
    psi, e_r = attitude_error(R, Rd)
    e_w = W                                                     # Wd = 0
    m = -gains["kR"] * e_r - gains["kW"] * e_w + np.cross(W, J @ W)
    return {"f": f, "M": m, "psi": psi, "e_R": e_r, "e_x": ex, "e_v": ev, "Rd": Rd}


def allocation_matrix(rotors, c_q: float) -> np.ndarray:
    """4 x n: column i maps the thrust T_i of rotor i to [f (along body z), Mx, My, Mz]; the yaw part is r x a_i T_i - s_i c_q T_i a_i
    with c_q = Q/T of the propeller in the hover region (the reaction torque of the motor on the airframe)."""
    cols = []
    for ro in rotors:
        a = np.asarray(ro["axis"], dtype=float)
        r = np.asarray(ro["pos"], dtype=float)
        m = np.cross(r, a) - float(ro["spin"]) * c_q * a
        cols.append(np.concatenate([[a @ E3], m]))
    return np.array(cols).T


def allocate(wrench: np.ndarray, A: np.ndarray, t_max: float) -> Tuple[np.ndarray, bool]:
    """Thrusts for the wrench within [0, t_max]; ``saturated`` when the wrench had to be cut.  Order of give-up: the yaw moment
    first, then roll / pitch together (the scale of the moment is bisected; the collective stays)."""
    pinv = np.linalg.pinv(A)
    t = pinv @ wrench
    if np.all(t >= 0.0) and np.all(t <= t_max):
        return t, False
    w = wrench.copy()
    w[3] = 0.0
    t = pinv @ w
    if np.all(t >= 0.0) and np.all(t <= t_max):
        return t, True
    lo, hi = 0.0, 1.0
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        tt = pinv @ np.concatenate([[w[0]], mid * w[1:3], [0.0]])
        if np.all(tt >= 0.0) and np.all(tt <= t_max):
            lo = mid
        else:
            hi = mid
    t = pinv @ np.concatenate([[w[0]], lo * w[1:3], [0.0]])
    return np.clip(t, 0.0, t_max), True
