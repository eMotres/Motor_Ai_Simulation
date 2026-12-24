"""The air stream through the gap of an open machine: how much air passes and how much heat it can carry (2026-12-23).

``cooling_models.gap_axial_flow`` is a formula, so it is checked here against integrations it does not share a line with:

  * friction: the flow between two parallel walls, integrated from its velocity profile, is f_D*Re = 96 on D_h = 2*gap.  The round
    pipe's 64 let 1.2 to 1.45 times too much air through.
  * heat: the energy equation of the stream, marched along the stack between two walls, against the heat the 2-D map takes out with
    the returned conductance.  2*m*cp, the linear rise, took 1.7 to 1.9 times what the air can hold in a real gap.
"""
from __future__ import annotations

import numpy as np
import pytest

from motor_ai_sim.simulation import cooling_models as cm

#: name: rotor radius, bore radius, stack [m], rpm, wash [m/s], mean air, ambient [C]
MACHINES = {
    "200 mm, 50 mm stack": (0.07255, 0.0732, 0.050, 4700.0, 15.5, 75.0, 20.0),
    "80 mm, 12 mm stack": (0.0291, 0.0294, 0.012, 2540.0, 12.0, 80.0, 40.0),
    "40 mm, 12 mm stack": (0.01175, 0.0120, 0.012, 13628.0, 15.0, 70.0, 25.0),
}


def _stream(name):
    rr, rb, L, rpm, v, t_air, t_amb = MACHINES[name]
    return cm.gap_axial_flow(air_speed_mps=v, r_rotor_m=rr, r_bore_m=rb, length_m=L, rpm=rpm, t_air_c=t_air, t_ambient_c=t_amb)


@pytest.mark.parametrize("name", sorted(MACHINES))
def test_the_friction_is_that_of_two_parallel_walls(name):
    # u(y) between two walls under a unit pressure gradient over mu: u = y*(d - y)/2; f_D = 2*D_h*(dp/dx)/(rho*U^2), Re = rho*U*D_h/mu
    d, n = 1.0, 20000
    y = (np.arange(n) + 0.5) / n * d
    mean = (0.5 * y * (d - y)).mean()
    f_re = 2.0 * (2.0 * d) ** 2 / mean
    assert f_re == pytest.approx(96.0, rel=1e-6)
    r = _stream(name)
    assert r["regime"] == "laminar duct"
    assert r["friction_factor"] * r["re"] == pytest.approx(f_re, rel=5e-3)
    # and the head is spent exactly once: entrance + exit + friction
    head = r["entrance_k"] + r["exit_k"] + r["friction_factor"] * r["L_over_Dh"]
    assert (r["air_speed_mps"] / r["gap_speed_mps"]) ** 2 == pytest.approx(head, rel=5e-3)


def _marched(k, gap, mcp, wall, t1, t2, t_in, ny=40, nz=400):
    """rho*cp*u dT/dz = k d2T/dy2 between two walls held at t1 and t2, uniform speed; (heat taken out [W], outlet temperature)."""
    a = k / (gap / ny) ** 2
    M = np.zeros((ny, ny)); b = np.zeros(ny)
    for i in range(ny):
        for j, t_wall in ((i - 1, t1), (i + 1, t2)):
            if 0 <= j < ny:
                M[i, j] += a; M[i, i] -= a
            else:
                M[i, i] -= 2.0 * a; b[i] += 2.0 * a * t_wall
    c = mcp / (wall * gap) * nz
    step = np.linalg.inv(c * np.eye(ny) - M)
    T = np.full(ny, float(t_in))
    for _ in range(nz):
        T = step @ (c * T + b)
    return mcp * (T.mean() - t_in), T.mean()


def _map_heat(k, gap, g, wall, t1, t2, t_in, ny=400):
    """What the 2-D map takes out: conduction across the same layer with the conductance ``g`` spread over its air."""
    a = k / (gap / ny) ** 2; s = g / (wall * gap)
    M = np.zeros((ny, ny)); b = np.full(ny, s * t_in)
    for i in range(ny):
        M[i, i] += s
        for j, t_wall in ((i - 1, t1), (i + 1, t2)):
            if 0 <= j < ny:
                M[i, j] -= a; M[i, i] += a
            else:
                M[i, i] += 2.0 * a; b[i] += 2.0 * a * t_wall
    return g * (np.linalg.solve(M, b).mean() - t_in)


@pytest.mark.parametrize("name", sorted(MACHINES))
def test_the_heat_is_what_the_stream_can_hold(name):
    rr, rb, L, rpm, _, t_air, t_amb = MACHINES[name]
    r = _stream(name)
    gap, wall = rb - rr, np.pi * (rr + rb) * L
    k = cm.taylor_couette_gap(rpm=rpm, r_rotor_m=rr, r_bore_m=rb, t_gap_c=t_air)["k_eff"]
    mcp = r["m_dot_kg_s"] * cm.air_properties(t_air).cp
    t_rotor, t_bore = 80.0, 120.0
    exact, t_out = _marched(k, gap, mcp, wall, t_rotor, t_bore, t_amb)
    model = _map_heat(k, gap, r["G_W_per_K"], wall, t_rotor, t_bore, t_amb)
    assert model == pytest.approx(exact, rel=0.02)
    assert t_out < t_bore                                        # and the stream ends between its walls
    assert t_amb + model / mcp < t_bore


def test_the_two_limits_of_the_stream():
    kw = dict(r_rotor_m=0.0726, r_bore_m=0.0732, rpm=0.0, t_air_c=60.0, t_ambient_c=20.0)
    cp = cm.air_properties(60.0).cp
    long = cm.gap_axial_flow(air_speed_mps=5.0, length_m=0.500, **kw)            # the air is at the walls' temperature long before it leaves
    assert long["G_W_per_K"] == pytest.approx(long["m_dot_kg_s"] * cp, rel=0.01)
    short = cm.gap_axial_flow(air_speed_mps=300.0, length_m=1.0e-5, **kw)        # it passes before it warms up: the linear rise
    assert short["G_W_per_K"] == pytest.approx(2.0 * short["m_dot_kg_s"] * cp, rel=0.01)
    still = cm.gap_axial_flow(air_speed_mps=0.0, length_m=0.050, **kw)
    assert still["G_W_per_K"] == 0.0 and still["mode"] == "off"
