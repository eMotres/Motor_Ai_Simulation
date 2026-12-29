"""The optional one-slab sleeve route uses the existing rotor eddy solve."""
from __future__ import annotations

import numpy as np

from motor_ai_sim.simulation.eddy_solver_2d import MU0, rotor_eddy_solver_bc


def test_sleeve_is_a_separate_reacting_conductor():
    axis = np.linspace(-0.01, 0.01, 9)
    x, y = np.meshgrid(axis, axis, indexing="ij")
    p = np.array([x.ravel(), y.ravel()])
    tri = []
    for i in range(8):
        for j in range(8):
            a = i * 9 + j
            tri.extend(((a, a + 9, a + 10), (a, a + 10, a + 1)))
    t = np.asarray(tri).T
    c = p[:, t].mean(1)
    tags = np.where((c[0] > -0.003) & (c[0] < 0.003), 7, 0)
    nu = np.full(t.shape[1], 1.0 / MU0)
    times = np.arange(48) * 2.0 * np.pi / 48.0
    history = np.cos(times)[:, None] * (p[0] * p[1])[None, :]
    args = (p, t, tags, nu, lambda tag: 1e6 if tag == 7 else 0.0,
            [], 8, history, 0.01, 0.02, 1.0, 1, 1)
    baseline = rotor_eddy_solver_bc(*args)
    sleeve = rotor_eddy_solver_bc(*args, sleeve_tag=7)
    assert baseline[0] == baseline[1] == 0.0
    assert "sleeve_W" not in baseline[3]
    assert sleeve[0] == sleeve[1] == 0.0
    assert np.isfinite(sleeve[3]["sleeve_W"]) and sleeve[3]["sleeve_W"] > 0
    assert sleeve[2]
