"""The conductivity on a magnet card is the one ACROSS the magnetisation (2026-12-24).

The eddy current of a magnet in this model flows along the machine axis; a
sintered NdFeB magnet conducts better that way than along its magnetisation:
Vacuumschmelze PD 002 (2015) Table 3 gives 1.2-1.4 uOhm m across and 1.4-1.6
along, Arnold's grain-boundary-diffused sheets 130 and 150 uOhm cm.  The cards
held 1.5, 1.6 and 1.8 uOhm m, so the solved magnet loss read 13-28 % low.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from motor_ai_sim import materials as M

CARDS = ("N52UH", "N45EH", "F45SH", "F52SH", "N52SH")


@pytest.mark.parametrize("name", CARDS)
def test_the_card_holds_the_resistivity_across_the_magnetisation(name):
    rho = 1e6 / M.get_magnet(name).sigma                  # uOhm m
    assert 1.2 <= rho <= 1.4, (name, rho)


def _raw(name):
    p = Path(__file__).resolve().parents[1] / "config" / "materials_library.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8"))["magnet"][name]


def test_no_other_card_of_this_class_is_in_the_library():
    lib = M.list_materials("magnet")["magnet"]
    assert sorted(CARDS) == sorted(n for n in lib if not n.startswith(("Ferrite", "Fe16N2")))


@pytest.mark.parametrize("name", CARDS)
def test_the_card_names_the_direction_and_the_source(name):
    raw = _raw(name)
    note = raw["prov"]["sigma"]
    assert "perpendicular" in note["note"]
    assert note["src"] in {s["id"] for s in raw["sources"]}


def test_the_solver_fallback_is_the_same_number():
    from motor_ai_sim.simulation import fem_solver_2d as F
    assert F.SIGMA_NDFEB == pytest.approx(M.get_magnet("N52UH").sigma, rel=2e-3)


def test_a_temperature_keeps_the_card_value():
    """The change up to 150 C is smaller than the difference between the two
    directions; no coefficient is invented for it."""
    c = M.get_magnet("N52UH")
    assert c.at_temperature(120.0).sigma == c.sigma
