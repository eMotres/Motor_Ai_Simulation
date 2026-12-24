"""The loss of a tube on the stator and of metal beside the rotor's ends, from the solver into the card.

Without the dimensions the card says "not computed" and no number moves; with them
the loss is in the total, on the stationary side of the heat split and off the shaft.
"""
import copy

import pytest

from motor_ai_sim import shaft_convention as SC
from tests.test_loss_heat_split import _summary, solved  # noqa: F401 - the module's solved run


def test_the_drag_takes_the_loss_outside_the_mesh():
    kw = dict(p_fe=100.0, p_mag=20.0, p_shaft=30.0, p_sleeve=0.0)
    res = {"torque_method": "coulomb", "eddy_coupled": True, "rotor_eddy_solved": True}
    plain = SC.drag_of_result(res, **kw)
    more = SC.drag_of_result(dict(res, losses_outside_mesh={"stator_tube": {"W": 15.0}, "end_metal": {"W": None}}), **kw)
    assert plain["D_W"] == 150.0 and more["D_W"] == 165.0
    assert more["rotor_embedded_W"] == plain["rotor_embedded_W"]        # it is not in the field torque
    s = {"torque_side": "rotor", "shaft_rotor_in_field": True, "P_core_W": 100.0, "P_mag_W": 20.0, "P_shaft_W": 30.0}
    assert SC.drag_of_summary(dict(s, P_outside_W=15.0))["D_W"] == SC.drag_of_summary(s)["D_W"] + 15.0


@pytest.mark.slow
def test_the_card_carries_both_lines(solved):  # noqa: F811
    from motor_ai_sim.routes.simulation import _build_transient_summary  # noqa: F401 - the builder under test
    base = _summary(solved)
    assert {b["status"] for b in base["losses_outside_mesh"].values()} == {"not computed"}
    assert "P_outside_W" not in base
    run = copy.deepcopy(solved)
    run["losses_outside_mesh"]["stator_tube"].update(status="estimate", W=15.0)
    run["P_mech_avg_W"] -= 15.0
    got = _summary(run)
    assert got["P_outside_W"] == 15.0
    assert got["P_loss_total_W"] - base["P_loss_total_W"] == pytest.approx(15.0, abs=0.11)
    assert got["P_loss_stator_W"] - base["P_loss_stator_W"] == pytest.approx(15.0, abs=0.11)
    assert got["P_loss_rotor_W"] == pytest.approx(base["P_loss_rotor_W"], abs=0.11)
    assert base["P_mech_W"] - got["P_mech_W"] == pytest.approx(15.0, abs=0.11)
    assert got["efficiency"] < base["efficiency"]
