"""The DMEGC rare-earth-free ferrite cards (owner 2026-12-09, the ferrite traction project): four La-Co-free grades from the supplier's road map,
opt-in, derived at -40 / 20 / 100 C like every card, cold is the critical point, and the existing cards are untouched."""
from __future__ import annotations

import math
from pathlib import Path

import pytest
import yaml

from motor_ai_sim import materials as M

MU0 = 4e-7 * math.pi
GRADES = {"Ferrite_DM4433": (0.44, 3300), "Ferrite_DM4240": (0.42, 4000), "Ferrite_DM4045": (0.40, 4500), "Ferrite_DM3850": (0.38, 5000)}
LIB = Path(__file__).resolve().parent.parent / "config" / "materials_library.yaml"


@pytest.mark.parametrize("name", sorted(GRADES))
def test_each_card_carries_the_road_map_point_and_names_its_sources(name):
    br, oe = GRADES[name]
    c = M.get_material("magnet", name)
    assert (c.Br, c.mu_rec, c.alpha_br_pct_per_k, c.beta_hcj_pct_per_k, c.max_working_temp_c, c.temperature_c) == (br, 1.1, -0.18, 0.20, 225.0, 20.0)
    assert c.demag_model["hcj_a_m"] == pytest.approx(oe * 1000 / (4 * math.pi), abs=60)       # Oe read off the chart -> A/m, rounded to 100
    raw = yaml.safe_load(LIB.read_text(encoding="utf-8"))["magnet"][name]
    ids = {s["id"] for s in raw["sources"]}
    assert {"dmegc_roadmap_2026", "dmegc_dm4654_sheet", "goudsmit_f45"} <= ids
    assert raw["prov"]["Br"]["verify"] is True and "WITHOUT La and WITHOUT Co" in raw["source_note"]


@pytest.mark.parametrize("name", sorted(GRADES))
def test_the_curve_follows_the_coefficients_and_the_knee_is_hcj(name):
    c = M.get_material("magnet", name)
    br = GRADES[name][0]
    hcj20 = c.demag_model["hcj_a_m"]
    for t in (-40.0, 20.0, 100.0):
        d = c.at_temperature(t)
        dT = t - 20.0
        assert d.Br == pytest.approx(br * (1 - 0.0018 * dT), abs=2e-4)
        assert abs(d.h_knee) == pytest.approx(hcj20 * (1 + 0.0020 * dT), abs=2)
        assert d.bh_curve[0][1] <= 0 and d.bh_curve[-1][0] == 0 and d.bh_curve[-1][1] == pytest.approx(d.Br, abs=2e-4)
    assert abs(c.at_temperature(-40.0).h_knee) < abs(c.at_temperature(100.0).h_knee)


def test_the_grades_trade_br_for_hcj_in_the_road_map_order():
    cs = [M.get_material("magnet", n) for n in ("Ferrite_DM4433", "Ferrite_DM4240", "Ferrite_DM4045", "Ferrite_DM3850")]
    assert [c.Br for c in cs] == sorted([c.Br for c in cs], reverse=True)
    assert [c.demag_model["hcj_a_m"] for c in cs] == sorted(c.demag_model["hcj_a_m"] for c in cs)


def test_the_existing_cards_are_untouched():
    f = M.get_material("magnet", "Ferrite_F45")
    assert (f.Br, f.demag_model["hcj_a_m"], f.mu_rec) == (0.44, 347000, 1.1)
    n = M.get_material("magnet", "N52UH")
    assert (n.Br, n.mu_rec, n.alpha_br_pct_per_k, n.max_working_temp_c) == (1.43, 1.05, -0.12, 180.0)
