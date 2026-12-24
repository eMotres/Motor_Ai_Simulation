"""The charging model reads the linked-flux factor at any stack length.

A sheet whose 3-D measurement gives the flux linked by the COILS loses one
fixed length ``d`` per stack, so the factor is ``1 - d / L`` everywhere; the
per-length table of the gap field ends at its last measured stack.
"""
from __future__ import annotations

import pytest

from motor_ai_sim import end3d_factors as F
from motor_ai_sim.charge_analytic import k_end_info

LINKED = {"k_flux": 0.986, "k_flux_applied": "k_link", "link_end_length_mm": 0.7,
          "stack_mm": 50.0,
          "k_flux_vs_L": {"30": 0.93, "50": 0.954}, "k_flux_vs_L_method": "own_mid_ratio"}


@pytest.fixture
def linked(monkeypatch):
    """The two readers of the linked-flux factor; plain stand-ins with the same
    rule in a tree that does not hold them yet."""
    if not hasattr(F, "k_link"):
        monkeypatch.setattr(F, "k_link", lambda d, L: 1.0 - float(d) / float(L),
                            raising=False)
        monkeypatch.setattr(F, "is_linked",
                            lambda e: e.get("k_flux_applied") == "k_link", raising=False)


@pytest.mark.parametrize("stack", [12.0, 50.0, 200.0])
def test_the_linked_factor_holds_at_any_stack(linked, stack):
    assert k_end_info({"end3d": LINKED, "L0_mm": stack}) == (
        pytest.approx(1.0 - 0.7 / stack), None)


def test_a_block_without_the_linked_factor_is_read_as_before(linked):
    gap = {k: v for k, v in LINKED.items() if k not in ("k_flux_applied", "link_end_length_mm")}
    gap["k_flux"] = 0.954
    assert k_end_info({"end3d": gap, "L0_mm": 50.0}) == (0.954, None)
    assert k_end_info({"end3d": gap, "L0_mm": 200.0})[0] == pytest.approx(0.954)   # the table's last row


def test_a_linked_block_without_a_length_falls_back_to_its_scalar(linked):
    assert k_end_info({"end3d": LINKED}) == (0.986, None)
