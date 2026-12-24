"""A sector mesh that does not say its angle is refused with a sentence, not with a NameError."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d import motor_mesh as M


@pytest.mark.parametrize("meta", [{}, {"sector_deg": 0.0}, {"sector_deg": None}])
def test_a_sector_without_its_angle_is_refused(meta):
    sect = NS(masters=np.array([0]), slaves=np.array([1]), meta=meta, p=np.zeros((2, 3)), t=np.zeros((3, 1), int))
    with pytest.raises(ValueError, match="does not say its angle"):
        M.mirror_to_full_ring(sect, NS(n_sectors=1))
