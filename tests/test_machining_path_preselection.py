"""The planner must reject uncertified path times before scoring a cover."""
import pytest
from motor_ai_sim.machining.planner import path_preselection as module
from motor_ai_sim.machining.planner import machine_routes as routes


def plan(minutes=2., accepted=True):
    return {"strategy": "Circular", "certified": True, "strategy_candidates": [
        {"strategy": "Circular", "minutes": minutes, "accepted": accepted},
        {"strategy": "Linear clearing", "minutes": 3., "accepted": False}],
        "timing": {"cutting_minutes": minutes-0.3, "plunge_minutes": .1,
                   "rapid_minutes": .2, "total_minutes": minutes, "path_length_mm": 100.,
                   "cutting_length_mm": 75., "plunge_length_mm": 5., "rapid_length_mm": 20.}}


def test_certified_path_fields_are_scoring_inputs():
    fields = module.certified_fields(plan())
    assert fields["cutting_min"] == pytest.approx(1.7)
    assert fields["plunge_min"] == pytest.approx(.1)
    assert fields["rapid_min"] == pytest.approx(.2)
    assert fields["path_time_certified"] is True
    assert fields["strategy_candidates"][1]["accepted"] is False


def test_missing_or_inconsistent_certification_fails_closed():
    for bad in (plan(accepted=False),
                {**plan(), "certified": False},
                {**plan(), "timing": {**plan()["timing"], "rapid_minutes": 9.}},
                {**plan(), "strategy_candidates": [{"strategy": "Circular", "minutes": 9., "accepted": True}]},
                {**plan(), "timing": {**plan()["timing"], "rapid_length_mm": 19.}},
                {**plan(), "timing": {**plan()["timing"], "path_length_mm": float("nan")}},
                {**plan(), "strategy_candidates": []}):
        with pytest.raises(module.UncertifiedPath):
            module.certified_fields(bad)


def test_rejected_unmeasured_candidate_keeps_null_without_weakening_chosen_check():
    value=plan()
    value['strategy_candidates'][1]['minutes']=None
    assert module.certified_fields(value)['strategy_candidates'][1]['minutes'] is None
    value['strategy_candidates'][0]['minutes']=None
    with pytest.raises(module.UncertifiedPath):
        module.certified_fields(value)


def test_cache_requires_full_fingerprint_and_does_not_share_mutable_fields():
    cache = module.PathPlanCache()
    calls = []
    key = "a"*64
    def build():
        calls.append(1)
        return plan()
    first = cache.fields(key, build)
    first["strategy_candidates"][0]["minutes"] = 999
    assert cache.fields(key, build)["strategy_candidates"][0]["minutes"] == 2.
    assert len(calls) == 1
    with pytest.raises(module.UncertifiedPath):
        cache.fields("tool-only", build)


def test_machine_totals_uses_measured_motion_without_fraction():
    rows = [{"setup": "S1", "type": "roughing", "machine": "mill", "tool": "D6",
             "catalogue_id": "D6", "cutting_min": 1.7, "plunge_min": .1,
             "rapid_min": .2, "path_time_certified": True}]
    totals = routes.machine_totals(rows, {"rapid_fraction": 9., "tool_change_min": .4}, 2.)
    assert rows[0]["other_min"] == pytest.approx(.1+.2+.4+2.)
    assert totals["total_min"] == pytest.approx(1.7+.1+.2+.4+2.)


def test_motion_feeds_use_labelled_assumptions_and_allow_explicit_override():
    rates={"path_motion":{"rapid_mm_min":3000.,"plunge_feed_fraction":.25,
                          "source":"assumed planning rates"}}
    assert module.motion_feeds(rates,400.) == {
        "feed_mm_min":400.,"plunge_feed_mm_min":100.,"rapid_mm_min":3000.,
        "motion_rate_source":"assumed planning rates"}
    rates["path_motion"]["plunge_mm_min"]=80.
    assert module.motion_feeds(rates,400.)["plunge_feed_mm_min"] == 80.
    for bad in (0.,float("nan")):
        with pytest.raises(module.UncertifiedPath):
            module.motion_feeds(rates,bad)
