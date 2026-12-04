"""The Ferrite_F45 magnet card (owner 2026-12-04, the rare-earth-free ferrite traction project): every number is printed in the named manufacturer sheet, the card is derived at
-40 / 20 / 100 C like every card, HcJ has a POSITIVE coefficient so the COLD point is the demagnetisation-critical one, and the existing cards are untouched."""
from __future__ import annotations

import math

import pytest

from motor_ai_sim import materials as M

MU0 = 4e-7 * math.pi


def card():
    return M.get_material("magnet", "Ferrite_F45")


def test_the_card_carries_the_printed_numbers_and_names_its_source():
    c = card()
    assert (c.Br, c.mu_rec, c.alpha_br_pct_per_k, c.beta_hcj_pct_per_k, c.max_working_temp_c, c.temperature_c) == (0.44, 1.1, -0.18, 0.20, 225.0, 20.0)
    assert c.demag_model["hcj_a_m"] == 347000
    assert abs(c.Hc - 318_000) < 500                                      # Br/(mu0 mu_rec) = the sheet's HcB min 318 kA/m
    prov_src = (M._load_library()["magnet"]["Ferrite_F45"]["sources"] if hasattr(M, "_load_library") else None)
    if prov_src is not None:
        assert "Goudsmit" in prov_src[0]["doc"] and "22-8-2025" in prov_src[0]["doc"] and prov_src[0]["url"].startswith("https://www.goudsmitmagnetics.com/")


def test_the_curve_at_each_temperature_follows_the_two_printed_coefficients_and_the_knee_is_hcj():
    c = card()
    for t in (-40.0, 20.0, 100.0):
        d = c.at_temperature(t)
        dT = t - 20.0
        assert d.Br == pytest.approx(0.44 * (1 - 0.0018 * dT), abs=2e-4)
        hcj = 347000 * (1 + 0.0020 * dT)
        assert abs(d.h_knee) == pytest.approx(hcj, abs=2)                  # the solver's knee IS HcJ(T)
        assert d.bh_curve[0][1] <= 0 and d.bh_curve[-1][0] == 0 and d.bh_curve[-1][1] == pytest.approx(d.Br, abs=2e-4)
    assert abs(c.at_temperature(-40.0).h_knee) < abs(c.at_temperature(20.0).h_knee) < abs(c.at_temperature(100.0).h_knee)


def test_cold_is_the_critical_point_the_recoil_line_is_still_above_zero_at_the_knee():
    """At -40 C the knee (HcJ) is reached while B on the recoil line is still POSITIVE: the cold magnet demagnetises before the field reverses its flux; hot it does not."""
    c = card()
    def b_at_knee(t):
        d = c.at_temperature(t)
        return d.Br + MU0 * d.mu_rec * (-abs(d.h_knee) * 0.97)            # the knee_frac the card states
    assert b_at_knee(-40.0) > 0.05 > 0 > b_at_knee(20.0) > b_at_knee(100.0)


def test_the_temperature_window_cold_is_accepted_and_above_the_sheet_limit_is_refused():
    c = card()
    assert c.at_temperature(-60.0).Br > c.Br                               # the Simulation input accepts -60 C and up
    with pytest.raises(M.MagnetTemperatureError):
        c.at_temperature(1000.0)                                           # the linear model leaves Hcj / Br above any real point
    assert c.max_working_temp_c == 225.0


def test_the_existing_magnet_cards_are_untouched():
    names = set(M.list_materials("magnet")["magnet"])
    assert {"N52UH", "N45EH", "F45SH", "F52SH"} <= names
    n = M.get_material("magnet", "N52UH")
    assert (n.Br, n.mu_rec, n.alpha_br_pct_per_k, n.max_working_temp_c) == (1.43, 1.05, -0.12, 180.0)


def test_the_card_has_a_poisson_ratio_with_its_named_source_so_the_rotor_stress_runs():
    c = card()
    assert c.poisson_ratio == 0.28 and c.youngs_modulus_gpa == 150
    import yaml
    from pathlib import Path
    lib = yaml.safe_load((Path(__file__).resolve().parent.parent / "config" / "materials_library.yaml").read_text(encoding="utf-8"))["magnet"]["Ferrite_F45"]
    src = {s["id"]: s for s in lib["sources"]}
    assert lib["prov"]["poisson_ratio"]["src"] == "sdm_ferrite" and "SDM Magnetics" in src["sdm_ferrite"]["doc"] and src["sdm_ferrite"]["url"].startswith("https://sdmmagnets.com/")
    assert lib["prov"]["poisson_ratio"].get("verify") is True and "GENERIC" in src["sdm_ferrite"]["doc"]              # said plainly: not a grade value
