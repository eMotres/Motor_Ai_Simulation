# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The winding as a row of coils with a phase and a direction, and what a 3-D run asks of it.  Whole numbers only: nothing is meshed or solved, so the answers
are there before a run starts.

A coil stands on every second tooth; coil ``j`` lies between the slots ``2 j`` and ``2 j + 1`` of the layout.  With ``p`` pole pairs the voltage of coil ``j``
stands ``j p / n`` of a turn ahead of that of coil 0, half a turn more when it is wound the other way."""
from __future__ import annotations

from collections import Counter
from typing import List, Optional, Sequence, Tuple

__all__ = ["coils_of", "equal_paths", "sixth_shift", "every_sixth"]

PHASES = ("A", "B", "C")
Coil = Tuple[str, int]


def coils_of(layout: Sequence[Coil]) -> List[Coil]:
    """``(phase, direction)`` of every coil of a layout given slot by slot.  ``ValueError`` when it is not a winding of coils on every second tooth with as many
    coils in every phase."""
    if len(layout) % 2 or any(a[0] != b[0] or a[1] != -b[1] for a, b in zip(layout[::2], layout[1::2])):
        raise ValueError("the two sides of a coil, around every second tooth, must belong to one phase and run against each other")
    count = Counter(p for p, _s in layout[::2])
    if set(count) != set(PHASES) or len(set(count.values())) != 1:
        raise ValueError("the phases A, B and C must have as many coils each; the layout gives them %s" % ", ".join("%s %d" % (p, count.get(p, 0)) for p in PHASES))
    return list(layout[::2])


def equal_paths(coils: Sequence[Coil], pole_pairs: int, paths: int) -> bool:
    """Whether the coils of every phase can be shared out over its parallel ``paths`` so that each path gets coils with the same voltages.  Only then do the
    paths share the current evenly, as the run takes it."""
    n, seen = len(coils), Counter()
    for j, (p, s) in enumerate(coils):
        seen[p, (2 * j * pole_pairs + (0 if s > 0 else n)) % (2 * n)] += 1               # the angle in parts of a turn, 2 n of them
    return all(v % int(paths) == 0 for v in seen.values())


def sixth_shift(n: int, pole_pairs: int) -> Optional[Tuple[int, int]]:
    """``(coils, poles)``: after 60 electrical degrees of the rotor the field of ``n`` equal coils has gone on by so many coils, the rotor holds what the pole so
    many further on held; the smallest turn that fits.  ``None`` when there is none: ``n / gcd(n, poles)`` is then no multiple of three."""
    for i in sorted(range(-(n // 2), n // 2 + 1), key=lambda k: (abs(k), k < 0)):
        if (n - 6 * pole_pairs * i) % (3 * n) == 0:
            return i, (n - 6 * pole_pairs * i) // (3 * n)
    return None


def every_sixth(coils: Sequence[Coil], pole_pairs: int) -> bool:
    """Whether the wound machine is in the same state again after 60 electrical degrees of balanced sine currents, which is what a run over a period stands on.

    Then every phase has minus the current the next one had before, so the coil that takes the place of another must be of the phase that follows and be wound
    the right way round."""
    n, turn = len(coils), sixth_shift(len(coils), pole_pairs)
    if turn is None:
        return False
    i, poles = turn
    sign = 1 if poles % 2 == 0 else -1
    return any(all(coils[(j + i) % n] == (PHASES[(PHASES.index(p) - follows) % 3], -sign * s) for j, (p, s) in enumerate(coils)) for follows in (1, -1))
