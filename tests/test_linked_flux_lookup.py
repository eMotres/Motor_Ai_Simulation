"""The lookup of the 3-D factor with the flux LINKED BY THE COILS (physics review 2026-12-23, finding A5).

The flux that leaves the magnets beyond the stack end is linked by the coils too, so the factor of the mean gap field reads
1 to 4 % low on a short motor.  The rule itself (one end length d per sheet, k = 1 - d / L) lives in ``end3d_factors``; here
it is replaced by its shortest form, so that this file pins what the LOOKUP does: whose end length is taken, what a machine
without a gap-field passport gets, and that nothing changes where no end length is known."""
from __future__ import annotations

import pytest

from motor_ai_sim import end3d_factors as F
from motor_ai_sim import end3d_store
from motor_ai_sim.routes import simulation as S

DESC = "24s/20p OD 200"
GEO = {"motor_length": 50.0}
GAP = {"k_flux": 0.954, "machine": DESC, "stack_mm": 50.0, "generated_utc": "2026-12-01"}


@pytest.fixture
def store(monkeypatch):
    box = {}
    monkeypatch.setattr(end3d_store, "load", lambda: dict(box))
    monkeypatch.setattr(S, "_machine_desc", lambda geo=None: DESC)
    monkeypatch.setattr(S, "_geo_stack_mm", lambda geo=None: float((geo or {}).get("motor_length") or 0.0))
    return box


@pytest.fixture
def record(monkeypatch):
    """``record["d"]``: the end length [mm] stored for this sheet, None = there is none."""
    rec = {"d": None}

    def length(geo=None, end3d=None):
        d = (end3d or {}).get("link_end_length_mm")
        d = rec["d"] if d is None else d
        return None if d is None else {"end_length_mm": d}

    def linked(block, geo):
        d = length(geo, block)
        if d is None:
            return block
        return {**block, "k_flux": 1.0 - d["end_length_mm"] / geo["motor_length"], "k_flux_applied": "k_link"}

    monkeypatch.setattr(F, "linkage_end_length", length, raising=False)
    monkeypatch.setattr(F, "linkage_block", lambda geo: linked({"machine": DESC}, geo) if rec["d"] else None, raising=False)
    monkeypatch.setattr(F, "enrich", lambda e, fp, geo=None: None if e is None else linked(e, geo))
    return rec


def test_a_passport_of_the_class_lends_its_end_length(store, record):
    store["mine"] = dict(GAP)
    store["long"] = {**GAP, "stack_mm": 100.0, "k_flux": 0.977, "link_end_length_mm": 0.72, "generated_utc": "2026-12-24"}
    e = S._end3d_lookup("mine", GEO)
    assert e["link_end_length_mm"] == 0.72 and e["link_inherited"] is True and DESC in e["link_note"]
    assert e["k_flux"] == pytest.approx(1.0 - 0.72 / 50.0)              # the length is the sheet's, the factor this stack's
    lent = S._end3d_lookup("another geometry", {"motor_length": 80.0})
    assert lent["inherited"] is True and lent["k_flux"] == pytest.approx(1.0 - 0.72 / 80.0)


def test_the_machines_own_end_length_is_not_replaced(store, record):
    store["mine"] = {**GAP, "link_end_length_mm": 0.60}
    store["long"] = {**GAP, "stack_mm": 100.0, "link_end_length_mm": 0.72, "generated_utc": "2026-12-24"}
    e = S._end3d_lookup("mine", GEO)
    assert e["link_end_length_mm"] == 0.60 and "link_inherited" not in e


def test_a_record_of_the_sheet_answers_without_a_usable_gap_passport(store, record):
    record["d"] = 0.70
    assert S._end3d_lookup("other", GEO)["k_flux"] == pytest.approx(1.0 - 0.70 / 50.0)          # no passport at all
    assert S._end3d_lookup("other", GEO, exact=True) is None                                   # never for a measurement
    store["mine"] = dict(GAP)                                                                 # one, but 2.5 times longer
    assert S._end3d_lookup("other", {"motor_length": 20.0})["k_flux"] == pytest.approx(1.0 - 0.70 / 20.0)
    record["d"] = None
    diag = {}
    assert S._end3d_lookup("other", {"motor_length": 20.0}, diag=diag) is None and "no 3-D factor" in diag["note"]
    store.clear()
    assert S._end3d_lookup("other", GEO) is None


def test_without_an_end_length_the_gap_field_factor_stays(store, record):
    store["mine"] = dict(GAP)
    e = S._end3d_lookup("mine", GEO)
    assert e["k_flux"] == 0.954 and "k_flux_applied" not in e


def test_a_build_without_the_linkage_rule_still_finds_the_factor(store, monkeypatch):
    """The lookup answers None on any error: a name that does not exist there would take every 3-D factor away unsaid."""
    monkeypatch.delattr(F, "linkage_end_length", raising=False)
    monkeypatch.delattr(F, "linkage_block", raising=False)
    monkeypatch.setattr(F, "enrich", lambda e, fp, geo=None: e)
    store["mine"] = dict(GAP)
    assert S._end3d_lookup("mine", GEO)["k_flux"] == 0.954
    assert S._end3d_lookup("another geometry", GEO)["k_flux"] == pytest.approx(0.954)
    assert S._end3d_lookup("another geometry", {"motor_length": 20.0}) is None
