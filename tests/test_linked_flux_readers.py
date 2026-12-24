"""The readers of the 3-D factor name the one that was used, and a machine whose sheet has a linkage record gets its factor at
any stack (physics review 2026-12-23, finding A5, second half).  The rule itself: tests/test_linked_flux_factor.py."""
from __future__ import annotations

import pytest

from motor_ai_sim import end3d_factors as F

_rule = pytest.importorskip("test_linked_flux_factor", reason="the linked-flux rule itself is not on this branch")
GAP, GEO, _rec, records, store = (getattr(_rule, n) for n in ("GAP", "GEO", "_rec", "records", "store"))


def test_lookup_without_a_usable_gap_passport_uses_the_record(store, records):
    from motor_ai_sim.routes import simulation as S
    store["mine"] = dict(GAP)
    records.append(_rec())
    # far outside the span of the gap passports the record still answers; without it there is none
    g20 = {**GEO, "motor_length": 20.0}
    assert S._end3d_lookup("other", g20)["k_flux"] == pytest.approx(1 - 0.7 / 20.0)
    store.clear()
    assert S._end3d_lookup("other", GEO)["torque_basis"] == F.BASIS_LINK                # no passport at all
    assert S._end3d_lookup("other", GEO, exact=True) is None                            # never stands in for a measurement
    records.clear()
    assert S._end3d_lookup("other", GEO) is None


def test_a_passport_of_the_class_lends_its_end_length(store, records):
    from motor_ai_sim.routes import simulation as S
    store["mine"] = dict(GAP)
    store["long"] = {**GAP, "stack_mm": 100.0, "k_flux": 0.977, "link_end_length_mm": 0.72, "generated_utc": "2026-12-24"}
    e = S._end3d_lookup("mine", GEO)
    assert e["k_flux"] == pytest.approx(1 - 0.72 / 50.0) and e["link_inherited"] is True


# -- the names a reader sees ------------------------------------------------

def test_the_report_and_the_datasheet_name_the_factor(records):
    from motor_ai_sim import datasheet, report
    records.append(_rec())
    e = F.enrich(GAP, "fp", GEO)
    assert "flux linked by the coils" in report.em_k3d_note(e["k_flux"], e)
    assert "k_link = 0.9860" in report.kt_basis_note_of({"end3d": e})
    assert "flux linked by the coils" in report.em_constants_note(e["k_flux"], "sine", e["k_torque"], e)
    assert "gap field" in report.em_k3d_note(0.954, GAP)
    assert datasheet._k3_row_name(e) != datasheet._k3_row_name(GAP)


def test_a_stored_motor_passport_is_read_by_the_same_rule(records):
    from motor_ai_sim.charge_analytic import k_end_info
    records.append(_rec())
    outer = {"slots": 24, "poles": 20, "geo": {"statorOR_mm": 100.0}, "passport": {"L0_mm": 50.0, "end3d": dict(GAP)}}
    new = F.linked_passport(outer)
    assert outer["passport"]["end3d"]["k_flux"] == 0.954 and new["passport"]["end3d"]["k_flux"] == pytest.approx(0.986)
    assert k_end_info(new["passport"]) == (pytest.approx(0.986), None)
    assert k_end_info({**new["passport"], "L0_mm": 200.0})[0] == pytest.approx(1 - 0.7 / 200.0)      # any stack, no clamp
    assert F.linked_passport({"passport": {"L0_mm": 50.0}}) == {"passport": {"L0_mm": 50.0}}               # 2-D stays 2-D


