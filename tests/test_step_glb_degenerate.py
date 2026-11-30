"""A triangle with two corners at one place has no area and is not written: gltfpack welds the corners and drops the triangle, and the viewer
copy of an imported model was refused on its own triangle-count check (owner 2026-11-30)."""
from __future__ import annotations

import pytest

np = pytest.importorskip("numpy")

from motor_ai_sim.production import step_glb  # noqa: E402


def test_degenerate_triangles_are_dropped_and_the_rest_is_unchanged():
    pos = np.array([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (1, 1, 0)], dtype="float32")
    ok = [(0, 1, 2), (1, 3, 2)]
    bad = [(3, 4, 2), (0, 0, 1), (1, 2, 2)]                      # the first has two corners at one place, the others repeat an index
    p, n, idx = step_glb.merge_faces([(pos, np.array(ok + bad))])
    assert len(idx) // 3 == 2 and sorted(idx.reshape(-1, 3).tolist()) == sorted(map(list, ok))
    same = step_glb.merge_faces([(pos, np.array(ok))])
    assert (same[2] == idx).all() and (same[0] == p).all()


def test_a_patch_of_only_degenerate_triangles_adds_nothing():
    pos = np.array([(0, 0, 0), (0, 0, 0), (1, 0, 0)], dtype="float32")
    good = np.array([(0, 0, 0), (1, 0, 0), (0, 1, 0)], dtype="float32")
    p, n, idx = step_glb.merge_faces([(pos, np.array([(0, 1, 2)])), (good, np.array([(0, 1, 2)]))])
    assert len(p) == 3 and idx.tolist() == [0, 1, 2]
    with pytest.raises(step_glb.StepConversionError):
        step_glb.merge_faces([(pos, np.array([(0, 1, 2)]))])
