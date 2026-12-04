"""The magnet membership of a tiled rotor is pole-periodic (owner 2026-12-05, the open-top ferrite rotor): the mesh is a copy of ONE pole cell, the CAD magnet outlines are not exact
copies of each other, and a triangle within a few um of an outline used to be a magnet triangle in one pole and iron in its image (4986 = 4 x 997 + 998), so the demag
period relabel found an element without an image.  Synthetic cells only (no die data)."""
from __future__ import annotations

import math

import numpy as np

from motor_ai_sim.simulation import geo_mesh as G


def _cell(span):
    """One pole cell: a small fan of triangles between r = 10 and r = 12 mm over ``span`` rad."""
    ang = np.linspace(0.0, span, 5)
    V = [(r * math.cos(a), r * math.sin(a)) for r in (10.0, 12.0) for a in ang]
    T = []
    for i in range(4):
        a, b, c, d = i, i + 1, 5 + i, 5 + i + 1
        T += [(a, b, d), (a, d, c)]
    return np.array(V), np.array(T)


def _tiled(n):
    span = 2.0 * math.pi / 10
    Vc, Tc = _cell(span)
    V, T = G._tile_cells(Vc, Tc, span, n)
    return V, T, span, len(Tc)


def test_a_triangle_flipped_in_one_pole_takes_the_membership_of_its_image_in_the_first_cell():
    V, T, span, per = _tiled(5)
    in_mag = np.zeros(len(T), bool)
    for k in range(5):
        in_mag[k * per + 2] = True                      # the same triangle of every cell is magnet ...
    flipped = in_mag.copy()
    flipped[4 * per + 2] = False                         # ... except in the last pole (CAD outline noise)
    flipped[4 * per + 5] = True                          # and a neighbour that is not magnet anywhere
    fixed = G._periodic_in_magnet(V, T, flipped, span, 5)
    assert np.array_equal(fixed, in_mag)


def test_a_membership_that_is_periodic_already_is_returned_unchanged_bit_for_bit():
    V, T, span, per = _tiled(5)
    in_mag = np.zeros(len(T), bool)
    for k in range(5):
        in_mag[k * per + 1] = in_mag[k * per + 6] = True
    out = G._periodic_in_magnet(V, T, in_mag, span, 5)
    assert out is in_mag


def test_a_mesh_that_is_not_an_exact_copy_or_has_one_cell_is_left_alone():
    V, T, span, per = _tiled(5)
    in_mag = np.zeros(len(T), bool)
    in_mag[0] = True
    shifted = V.copy()
    shifted[len(V) // 2 + 3] += 2e-3                     # one node 2 um off: the image search must not pair triangles that are not images
    assert G._periodic_in_magnet(shifted, T, in_mag, span, 5) is in_mag
    assert G._periodic_in_magnet(V, T, in_mag, span, 1) is in_mag
    assert G._periodic_in_magnet(V, T, in_mag, 0.0, 5) is in_mag
    assert G._periodic_in_magnet(V[:, :], T[: len(T) - 1], in_mag[: len(T) - 1], span, 5).shape == (len(T) - 1,)       # a count that is not cells x per-cell: unchanged
