"""The shaft is solved with its conductivity AT TEMPERATURE (2026-12-24).

Every card quotes its conductivity at 20 C.  The winding copper was always taken
to its temperature, the shaft never: an aluminium hub at 100 C or 150 C was
solved as a cold one.  The hub shields itself, so less conductivity is a deeper
field and MORE loss (a 200 mm 20-pole machine: sigma x 0.8 -> loss x 1.19), and
the loss of a hot shaft was read about 18 % low.
"""
from __future__ import annotations

import dataclasses
import json
import math

import pytest

from motor_ai_sim import materials as M

#: d rho / dT of aluminium and its alloys [ohm m / K]: NBS Handbook 109, Table 1
#: (EC-H19 0.028264 ohm mm2/m x 0.00403, 6201-T81 0.032840 x 0.00347)
SLOPE_AL = 1.139e-10
#: fast enough for the 30 mm machine's shaft loss to have digits (20 mW at its rated speed)
RPM_HI = 60000.0


def test_a_card_with_a_coefficient_is_taken_to_the_temperature():
    al = M.get_material("conductor", "Aluminium_6061")
    s20, _ = M.conductivity_at(al, 20.0)
    s100, basis = M.conductivity_at(al, 100.0)
    assert s20 == pytest.approx(al.sigma, rel=1e-12)
    # rho(100) = rho(20) + 80 K x slope
    assert 1.0 / s100 == pytest.approx(1.0 / al.sigma + 80.0 * SLOPE_AL, rel=0.003)
    assert "100" in basis


def test_nothing_is_guessed_without_a_temperature_or_a_coefficient():
    al = M.get_material("conductor", "Aluminium_6061")
    steel = M.get_material("steel", "Steel_42CrMo4_QT")
    assert M.conductivity_at(al, None) == (al.sigma, "card value at 20 C (no temperature given)")
    s, basis = M.conductivity_at(steel, 150.0)
    assert s == steel.sigma and "no temperature coefficient" in basis
    assert M.conductivity_at(None, 150.0)[0] == 0.0
    with pytest.raises(ValueError):
        M.conductivity_at(al, -5000.0)


@pytest.mark.parametrize("name", ["Aluminium_1060", "Aluminium_6061", "Aluminium_7075"])
def test_the_aluminium_cards_follow_the_constant_slope(name):
    """The change of resistivity per degree is the same in pure aluminium and in
    its alloys, so a less conductive alloy has the smaller coefficient.  The
    alloy cards carried pure aluminium's 0.0039."""
    c = M.get_material("conductor", name)
    assert c.thermal_alpha == pytest.approx(SLOPE_AL * c.sigma, rel=0.05)


def _solve(shaft_card=None, **kw):
    from tests import test_physics_regression as T
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.simulation import fem_solver_2d as F
    o = json.loads(json.dumps(T.OVERRIDE))
    if shaft_card is not None:
        o["assignment"]["shaft"] = shaft_card["name"]
        o["materials"] = {shaft_card["name"]: shaft_card}
    F._SB_WARM_CACHE.clear()
    set_request_materials(o)
    tok = F._NO_WARM_CACHE_CTX.set(True)
    try:
        return F.fem_transient_sliding_band(
            geo_override=dict(T.GEO_30MM), rpm=RPM_HI, connection=T.CONNECTION,
            end_winding_factor=T.K_END, **dict(T.CASES["p2_eddy"], **kw))
    finally:
        F._NO_WARM_CACHE_CTX.reset(tok)
        set_request_materials(None)
        F._SB_WARM_CACHE.clear()


@pytest.mark.slow
def test_the_solver_uses_the_shaft_at_the_magnets_temperature_unless_told():
    """Three solves of the public 30 mm machine: the shaft follows the magnets'
    temperature, an own temperature wins, and the loss is the one of a card
    written with the hot conductivity."""
    al = M.get_material("conductor", "Aluminium_6061")
    hot = _solve(magnet_temp_c=120.0)
    rep = hot["shaft_conductivity"]
    want = al.sigma / (1.0 + al.thermal_alpha * 100.0)
    assert rep["sigma_S_per_m"] == pytest.approx(want, rel=1e-4)
    assert rep["sigma_20c_S_per_m"] == pytest.approx(al.sigma, rel=1e-4)
    assert rep["temp_c"] == 120.0 and "magnet" in rep["temp_source"]
    cold = _solve(magnet_temp_c=120.0, shaft_temp_c=20.0)
    assert cold["shaft_conductivity"]["sigma_S_per_m"] == pytest.approx(al.sigma, rel=1e-4)
    assert "own" in cold["shaft_conductivity"]["temp_source"]
    card = {k: v for k, v in dataclasses.asdict(al).items() if v is not None}
    card.update(name="HOT_SHAFT_TEST", category="conductor", sigma=want)
    card.pop("thermal_alpha")
    same = _solve(shaft_card=card, magnet_temp_c=120.0)
    assert "no temperature coefficient" in same["shaft_conductivity"]["basis"]
    assert float(same["P_shaft_solve_W"]) == pytest.approx(float(hot["P_shaft_solve_W"]), rel=2e-3)
    # the loss moves, and it is the shaft's: the magnets feel nothing
    p_hot, p_cold = float(hot["P_shaft_solve_W"]), float(cold["P_shaft_solve_W"])
    assert math.isfinite(p_hot) and abs(p_hot / p_cold - 1.0) > 0.02
    assert float(hot["P_mag_solve_W"]) == pytest.approx(float(cold["P_mag_solve_W"]), rel=0.01)
