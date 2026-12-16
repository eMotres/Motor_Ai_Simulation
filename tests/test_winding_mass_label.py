"""The winding row of the mass table is named after the conductor material (2026-12-09: "Copper windings (Cu)" on an aluminium winding, density 2700 / 2800).

The part is identified by the row's NAME PREFIX downstream (``thermal_capacities._NAME_PREFIX``, the BOM comparison), so both spellings must keep working there."""
import pytest

from motor_ai_sim import material_context as MC
from motor_ai_sim.routes import simulation as S


@pytest.mark.parametrize("card,label", [("copper", "Copper windings (Cu)"), ("Copper_hard", "Copper windings (Cu)"), (None, "Copper windings (Cu)"), ("", "Copper windings (Cu)"),
                                        ("Aluminium", "Aluminium windings (Al)"), ("aluminium_1060", "Aluminium windings (Al)"), ("Aluminum 6061", "Aluminium windings (Al)")])
def test_the_label_follows_the_conductor_card(card, label):
    assert S._winding_row_name(card) == label


def _components(slot_card):
    from motor_ai_sim.config import get_config
    from motor_ai_sim.simulation.geometry_2d import params_from_config
    cfg = get_config() or {}
    MC.set_request_materials({"assignment": {"slot": slot_card}} if slot_card else None)
    try:
        out = S._compute_masses(params_from_config(), dict(cfg.get("geometry") or {}))
    finally:
        MC.set_request_materials(None)
    return {c["name"].split(" (")[0].split(" — ")[0]: c for c in out["components"]}


def test_an_aluminium_winding_row_says_aluminium_and_a_copper_one_still_says_copper():
    al, cu = _components("Aluminium"), _components("copper")
    assert "Aluminium windings" in al and "Copper windings" not in al
    assert al["Aluminium windings"]["name"] == "Aluminium windings (Al)" and al["Aluminium windings"]["material"] == "Aluminium"
    assert al["Aluminium windings"]["density_kg_m3"] < 3000                       # the row's density IS the aluminium one
    assert "Copper windings" in cu and cu["Copper windings"]["name"] == "Copper windings (Cu)" and cu["Copper windings"]["density_kg_m3"] > 8000


def test_both_labels_are_the_slot_part_for_the_thermal_capacities_and_the_bom_comparison():
    from motor_ai_sim import thermal_capacities as TC
    from motor_ai_sim.cad import bom
    for name in ("Copper windings (Cu)", "Aluminium windings (Al)", "Aluminum windings (Al)", "Aluminium windings (Al) — customer-supplied"):
        assert TC._part_of_row({"name": name}) == "slot", name
    comp = lambda n: {"sim_components": [{"name": n, "mass_kg": 0.5}]}
    assert bom.sim_by_name(comp("Copper windings (Cu)"))["Copper windings"]["mass_kg"] == 0.5
    assert bom.sim_by_name(comp("Aluminium windings (Al)"))["Copper windings"]["mass_kg"] == 0.5      # the BOM line "Copper windings" finds the aluminium winding row
