# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""What a 3-D run asks of the winding before it starts, in whole numbers."""
from __future__ import annotations

import math

import pytest

from motor_ai_sim.simulation.geometry_2d import build_winding_layout
from motor_ai_sim.simulation.static3d.phases import coils_of, equal_paths, every_sixth, sixth_shift


def coils(slots, poles, text=None):
    return coils_of(build_winding_layout(slots, poles // 2, single_layer=True, layout_str=text))


def test_a_winding_repeats_itself_after_a_sixth_when_its_repeat_has_a_multiple_of_three_coils():
    """Every number of slots and poles there is: the coils laid one by one say the same as the rule ``coils / gcd(coils, poles)`` divisible by three."""
    seen = 0
    for slots in range(6, 73, 6):
        for poles in range(2, 2 * slots, 2):
            n, rule = slots // 2, (slots // 2 // math.gcd(slots // 2, poles)) % 3 == 0
            assert (sixth_shift(n, poles // 2) is not None) == rule, (slots, poles)
            try:
                c = coils(slots, poles)
            except ValueError:                                                       # no balanced winding of single coils exists for these numbers
                assert not rule, (slots, poles)
                continue
            assert every_sixth(c, poles // 2) == rule, (slots, poles)
            seen += rule
    assert seen > 200


def test_a_coil_of_the_wrong_phase_breaks_the_sixth():
    """The numbers of slots and poles alone would let it pass: two coils of the same 24-slot winding changed over, and one wound the other way."""
    c = coils(24, 28)
    assert every_sixth(c, 14)
    a, b = next((i, j) for i in range(12) for j in range(12) if c[i][0] == "A" and c[j][0] == "B")
    changed = list(c)
    changed[a], changed[b] = c[b], c[a]
    assert not every_sixth(changed, 14)
    turned = list(c)
    turned[a] = (c[a][0], -c[a][1])
    assert not every_sixth(turned, 14)


@pytest.mark.parametrize("slots, poles, good, bad", [(12, 14, (1, 2), ()), (12, 10, (1, 2), ()), (24, 28, (1, 2, 4), ()), (24, 20, (1, 2, 4), ()), (24, 22, (1, 2), (4,)),
                                                     (36, 42, (1, 2, 3, 6), ()), (48, 56, (1, 2, 4, 8), ()), (18, 16, (1,), (3,)), (60, 70, (1, 2, 5, 10), ())])
def test_paths_in_parallel_need_the_same_voltages(slots, poles, good, bad):
    c = coils(slots, poles)
    assert [equal_paths(c, poles // 2, k) for k in good] == [True] * len(good) and [equal_paths(c, poles // 2, k) for k in bad] == [False] * len(bad)


def test_a_layout_that_is_no_winding_of_this_stator():
    with pytest.raises(ValueError, match="two sides"):
        coils_of([("A", 1), ("B", -1), ("B", 1), ("C", -1), ("C", 1), ("A", -1)])
    with pytest.raises(ValueError, match="A 2, B 1, C 0"):
        coils_of([("A", 1), ("A", -1), ("A", -1), ("A", 1), ("B", 1), ("B", -1)])
    assert coils(12, 14, "A|a|c|C|B|b|a|A|C|c|b|B") == [("A", 1), ("C", -1), ("B", 1), ("A", -1), ("C", 1), ("B", -1)]
