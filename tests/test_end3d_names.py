"""Every reader names the 3-D factor it applied, also where the linked-flux rule is not installed (results review, 2026-12-24)."""
from __future__ import annotations

import io

import pytest

from motor_ai_sim import end3d_factors as EF
from motor_ai_sim import end3d_names as N

GAP = {"k_flux": 0.954, "stack_mm": 50.0, "k_flux_status": "verified"}
LINK = {"k_flux": 0.986, "k_flux_applied": "k_link", "k_flux_gap": 0.954, "link_end_length_mm": 0.7, "torque_basis": N.BASIS_LINK}


@pytest.fixture
def no_rule(monkeypatch):
    """The live version before the linked-flux release: ``end3d_factors`` has none of its names."""
    for name in ("linked_passport", "linkage_end_length", "k_link"):
        monkeypatch.delattr(EF, name, raising=False)


def test_the_two_factors_have_two_names():
    assert N.factor_name(LINK) == "flux linked by the coils" and N.is_linked(LINK)
    assert N.factor_name(GAP).startswith("mean gap field") and not N.is_linked(GAP)
    assert N.factor_name({"k_flux": 7.0}) == N.factor_name(None) == "none (2-D)"          # a refused factor is not applied


def test_a_page_works_without_the_rule(no_rule):
    outer = {"slots": 24, "poles": 20, "geo": {"statorOR_mm": 100.0}, "passport": {"L0_mm": 50.0, "end3d": dict(GAP)}}
    assert N.linked_passport(outer) is outer
    assert N.linked_factor({"num_slots": 24}, {"link_end_length_mm": 0.7}, 50.0) is None


def test_report_datasheet_and_bench_comparison_say_which_factor():
    from motor_ai_sim import datasheet, report
    from motor_ai_sim.motor_tests import comparison, model_source
    assert "flux linked by the coils" in report.em_k3d_note(LINK["k_flux"], LINK) and "gap field" in report.em_k3d_note(0.954, GAP)
    assert "k_link" in report.em_constants_note(LINK["k_flux"], "sine", LINK["k_flux"], LINK)
    assert "k_flux" in report.em_constants_note(0.954, "sine", 0.954, GAP)
    assert datasheet._k3_row_name(LINK) != datasheet._k3_row_name(GAP)
    f = model_source.factors_from_end3d(LINK, "Stage A")
    assert f["factor"] == "flux linked by the coils" and f["k_flux_applied"] == "k_link"
    assert "flux linked by the coils" in str(comparison._k3({"end3d": f}))
    assert "flux linked by the coils" not in str(comparison._k3({"end3d": model_source.factors_from_end3d(GAP, "Stage A")}))


def test_the_card_names_the_factor_beside_its_number(monkeypatch):
    from openpyxl import load_workbook

    from motor_ai_sim import duty_headline as DH, voltage_3d as V
    from motor_ai_sim.datasheet import build_datasheet
    monkeypatch.setattr(V, "config_k_flux", lambda die_doc, cfg_doc: LINK["k_flux"])
    monkeypatch.setattr(DH, "config_end3d", lambda die_doc, cfg_doc: dict(LINK))
    cfg = {"winding": {"star_delta": "star"}, "duties": [
        {"name": "rated", "mode": "motor", "rpm": 3000, "current_arms": 10.0, "torque_nm": 9.5, "result": {"v_ll_peak_v": 100.0, "loss_w": 9.0}}]}
    die = {"geometry": {"stator_diameter": 40, "motor_length": 40, "num_slots": 12, "num_poles": 14}}
    ws = load_workbook(io.BytesIO(build_datasheet(die="D", cfg="C", die_doc=die, cfg_doc=cfg)))["Motor card"]
    row = next([str(c.value) for c in r] for r in ws.iter_rows() if r[0].value == "3-D end-effect factor")
    assert float(row[1]) == pytest.approx(0.986) and any("flux linked by the coils" in c for c in row)
