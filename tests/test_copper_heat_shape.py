"""The copper heat sits where the loss map says it is made.

The loss map carries σE² per element: the eddy loss crowds into the conductors
next to the slot opening.  The conduction solve used to spread the copper total
evenly over the winding, so the hottest conductor read too cold (7 K on a 200 mm
motor with 23 % of eddy loss) and the winding mean a little too hot.  The total is
not touched; the solve itself is pinned in ``tests/test_thermal_loss_reuse.py``
(``test_the_copper_heat_is_put_where_the_map_has_it``).
"""
from __future__ import annotations

import numpy as np
import pytest

from motor_ai_sim.routes.thermal import _copper_heat_shape

COIL = np.array([False, True, True, True, False])
AREA = np.array([9.0, 1.0, 2.0, 1.0, 9.0])


def test_the_shape_is_the_map_over_its_own_mean():
    dens = np.array([7.0, 10.0, 20.0, 50.0, 3.0])
    shape = _copper_heat_shape(dens, AREA, COIL)
    assert shape == pytest.approx(np.array([10.0, 20.0, 50.0]) / 25.0)
    # the total cannot move: the area mean over the copper is exactly 1
    a = AREA[COIL]
    assert float((shape * a).sum()) == pytest.approx(float(a.sum()), rel=1e-12)


def test_an_even_map_changes_nothing():
    assert _copper_heat_shape(np.full(5, 4.0), AREA, COIL) == pytest.approx(
        np.ones(3))


@pytest.mark.parametrize("dens", [
    np.zeros(5),                                   # totals only, no field
    np.array([0.0, 1.0, -0.5, 1.0, 0.0]),          # not a loss
    np.array([0.0, 1.0, np.nan, 1.0, 0.0]),
    np.ones(4),                                    # another mesh's array
])
def test_a_map_without_a_usable_pattern_keeps_the_even_spread(dens):
    assert _copper_heat_shape(dens, AREA, COIL) is None


def test_a_machine_without_copper_elements_is_not_asked():
    assert _copper_heat_shape(np.ones(5), AREA, np.zeros(5, bool)) is None
