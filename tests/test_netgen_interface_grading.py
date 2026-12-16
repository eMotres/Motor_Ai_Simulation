"""A long iron/air interface that passes a winding patch closely is graded by its LOCAL feature size (owner 2026-12-07: dense band of slivers down both walls
of the empty part of a slot).  Synthetic PSLG, no die data."""
from __future__ import annotations

import numpy as np
import pytest

netgen = pytest.importorskip("netgen.occ")

from motor_ai_sim.simulation import geo_mesh_netgen as GN                                    # noqa: E402


def _pslg(pitch=0.3):
    """Iron square 0..60 with a slot x 20..30, y 5..45 (air, interface with the iron); a winding patch 20.15..29.85 x 33..44.85 sits near the top of the slot
    (hole), its outline cut every ``pitch`` mm like the wire patches of the real mesh."""
    pts = [(0, 0), (60, 0), (60, 50), (0, 50),                       # 0-3 iron outer
           (20, 5), (30, 5), (30, 45), (20, 45)]                      # 4-7 slot (interface)
    S = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4)]
    x0, x1, y0, y1 = 20.15, 29.85, 33.0, 44.85
    ring = []
    for (ax, ay), (bx, by) in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        n = max(1, int(round(np.hypot(bx - ax, by - ay) / pitch)))
        ring += [(ax + (bx - ax) * i / n, ay + (by - ay) * i / n) for i in range(n)]
    base = len(pts)
    pts += ring
    S += [(base + i, base + (i + 1) % len(ring)) for i in range(len(ring))]
    return np.array(pts, float), np.array(S, int)


def _wall_nodes(graded, monkeypatch):
    monkeypatch.setattr(GN, "_GRADE_INTERFACES", graded)
    V, S = _pslg()
    regions = np.array([[5.0, 5.0, 1, 6.0], [25.0, 20.0, 3, 6.0]])     # iron and slot air, both coarse
    Vo, To = GN.triangulate_netgen(V, S, 6.0, hole_pts=np.array([[25.0, 40.0]]), regions=regions)
    wall = np.isclose(Vo[:, 0], 20.0, atol=1e-9) & (Vo[:, 1] > 5.0) & (Vo[:, 1] < 45.0)
    return Vo[wall][:, 1], len(To)


def test_the_wall_below_the_patch_is_not_cut_at_the_size_of_the_narrow_spot(monkeypatch):
    y_old, n_old = _wall_nodes(False, monkeypatch)
    y_new, n_new = _wall_nodes(True, monkeypatch)
    assert len(y_old) > 40                                      # the defect: ~0.4 mm pitch over the whole 40 mm wall
    low_old, low_new = int((y_old < 25).sum()), int((y_new < 25).sum())
    assert low_new <= max(8, low_old // 3), (low_old, low_new)  # the empty part is coarse now
    assert n_new < n_old
    near = y_new[y_new > 33.0]
    assert len(near) >= 8 and np.diff(np.sort(near)).max() < 2.0   # beside the patch the nodes are still fine


def test_a_short_or_evenly_spaced_interface_keeps_its_uniform_partition(monkeypatch):
    # no patch: the distance is the same all along the wall -> the graded partition equals the uniform one
    monkeypatch.setattr(GN, "_GRADE_INTERFACES", False)
    V, S = _pslg()
    V, S = V[:8], S[:8]
    regions = np.array([[5.0, 5.0, 1, 6.0], [25.0, 20.0, 3, 6.0]])
    a = GN.triangulate_netgen(V, S, 6.0, regions=regions)
    monkeypatch.setattr(GN, "_GRADE_INTERFACES", True)
    b = GN.triangulate_netgen(V, S, 6.0, regions=regions)
    assert a[0].shape == b[0].shape and np.allclose(a[0], b[0]) and np.array_equal(a[1], b[1])
