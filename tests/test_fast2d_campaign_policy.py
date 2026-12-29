"""Pure policy checks for the optional fast2d campaign."""

from contextlib import contextmanager
import sys
from types import ModuleType

from motor_ai_sim.optimization import fast2d_policy
from motor_ai_sim.optimization.fast2d_policy import (
    enabled, initial_shortlist_size, same_method, shortlist_batches,
)
from motor_ai_sim.routes import optimization as O


def test_initial_shortlist_is_quarter_with_eight_floor():
    assert initial_shortlist_size(3) == 3
    assert initial_shortlist_size(24) == 8
    assert initial_shortlist_size(40) == 10


def test_shortlist_batches_are_capped_and_monotonic():
    assert list(shortlist_batches(3)) == [3]
    got = list(shortlist_batches(40))
    assert got[0] == 10 and got[-1] == 40
    assert got == sorted(set(got))


def test_request_override_and_method_separation(monkeypatch):
    monkeypatch.setenv("OPT_FAST2D", "1")
    assert enabled(requested=None)
    assert not enabled(requested=False)
    assert not enabled(purpose="cogging_quality", requested=True)
    full_fallback = {"method": "ordinary", "fast2d_requested": True}
    assert not same_method(full_fallback, requested=True, search_profile=True)
    assert not same_method(full_fallback, requested=False)


def test_search_refusal_restores_ordinary_axis_and_search_scopes(monkeypatch):
    axis = []
    search = []

    @contextmanager
    def axis_scope(value):
        axis.append(value)
        try:
            yield
        finally:
            axis.pop()

    @contextmanager
    def search_scope(value):
        search.append(value)
        try:
            yield
        finally:
            search.pop()

    class Refused(Exception):
        pass

    def module(name, **attrs):
        mod = ModuleType(name)
        mod.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, mod)

    module("motor_ai_sim.simulation.daxis_optimizer",
           geometric_optimizer_scope=axis_scope)
    module("motor_ai_sim.simulation.search_profile", search_scope=search_scope)
    module("motor_ai_sim.simulation.sixth_static_2d", SixthStaticRefused=Refused,
           run_one=lambda *a, **k: (_ for _ in ()).throw(Refused("ineligible")))
    module("motor_ai_sim.run_recording", no_record=lambda: axis_scope("record_off"))

    def full(*args, **kwargs):
        assert axis[-1] is False and search[-1] is False
        return {"method": "ordinary", "daxis_source": "calibrated"}

    out = fast2d_policy.evaluate(full, fast2d=True, search_profile=True)
    assert out["fast2d_profile"]["search_applied"] is False
    assert out["field_method"] == "ordinary"
    assert axis == [] and search == []


def _final_campaign(monkeypatch, feasible, *, agreement=True):
    monkeypatch.setattr(O, "_campaign_search_profile", lambda: True)
    monkeypatch.setattr(O, "_static_agreement", lambda _: {"all_required_true": agreement})
    monkeypatch.setattr(O, "_standard_quality", lambda _: (True, ""))
    monkeypatch.setattr(O, "_final_feasibility", lambda r: (feasible(r["id"]), "constraint"))
    monkeypatch.setattr(O, "_fit_in_memory", lambda want, need: 1)
    monkeypatch.setattr(O, "_job_workers", lambda: 1)
    monkeypatch.setitem(O._descent_state, "cancel", False)
    seen = []

    def evaluate(x, current):
        idx = x["id"]
        seen.append(idx)
        return {"ok": True, "res": {"id": idx, "peak_rss_mb": 1}}

    points = [{"overrides": {"id": i}, "current_a": 1.0, "td": i,
               "eff": 0.8, "ripple": 100.0} for i in range(1, 13)]
    result = O._finalize_standard_shortlist(
        points=points, best_x={"id": 0}, best_metrics={"id": 0},
        coarse_base={}, base_x={"id": -1}, base_current=1.0, bump_pct=10.0,
        evaluate=evaluate,
        score=lambda m, _: (float(m.get("id", m.get("torque_per_mass_Nm_kg", 0))), 1.0))
    return result, seen


def test_full_constraint_failure_extends_ranked_window(monkeypatch):
    result, seen = _final_campaign(monkeypatch, lambda idx: idx >= 8)
    assert result["status"] == "certified"
    assert result["shortlist_limit"] == 8
    assert result["winner"]["x"] == {"id": 8}
    assert set(range(13)).issubset(seen)


def test_partial_constraint_failure_replenishes_feasible_window(monkeypatch):
    result, seen = _final_campaign(monkeypatch, lambda idx: idx != 3)
    assert result["status"] == "certified"
    assert result["shortlist_count"] > result["shortlist_limit"]
    assert len(result["validated"]) >= result["shortlist_limit"]
    assert 8 in seen


def test_static_disagreement_validates_all_candidates(monkeypatch):
    result, seen = _final_campaign(monkeypatch, lambda idx: True, agreement=False)
    assert result["shortlist_limit"] == 13
    assert set(range(13)).issubset(seen)


def test_verified_full_fallback_does_not_require_static_ratchet():
    profile = {"profile": fast2d_policy.PROFILE,
               "search_profile": fast2d_policy.SEARCH_PROFILE,
               "search_applied": False, "field_refusal": "ineligible",
               "field_method": "sliding_band_p2"}
    full = {"fast2d_requested": True, "fast2d_refusal": "ineligible",
            "field_method": "sliding_band_p2",
            "fast2d_profile": profile}
    assert O._static_agreement(full)["all_required_true"] is True
    assert O._static_agreement({**full, "fast2d_profile": {
        **profile, "field_refusal": None}})["all_required_true"] is False
    assert O._static_agreement({**full, "field_method": "unknown"})["all_required_true"] is False


def test_public_state_has_only_full_quality_figures():
    search = {"sampling_quality": "preliminary", "td": 2.0,
              "fast2d_profile": {"search_applied": True}}
    full = {"sampling_quality": "standard", "td": 1.0}
    state = {"fast2d_requested": True, "points": [search, full],
             "best": {"metrics": {"T_em_Nm": 5.0}},
             "current": {"T_em_Nm": 5.0},
             "baseline": {"T_em_Nm": 4.0}, "history": [{"F": 2.0}],
             "result": {"best": {"metrics": {"T_em_Nm": 5.0}},
                        "history": [{"F": 2.0}]}}
    public = O._public_campaign_state(state)
    assert public["points"] == [full]
    assert public["best"] is None and public["baseline"] is None
    assert public["current"] is None
    assert public["history"] == [] and public["result"]["best"] is None
    assert state["points"] == [search, full]


def test_certified_public_state_removes_nested_search_series():
    full = {"sampling_quality": "standard", "td": 1.0}
    search = {"sampling_quality": "preliminary", "td": 2.0}
    state = {"fast2d_requested": True, "points": [search, full],
             "best": {"metrics": {"T_em_Nm": 1.0}},
             "final_validation": {"status": "certified"},
             "auto": {"trajectory": [{"ripple": 20.0}],
                      "sensitivity": {"rows": [{"influence": 2.0}]},
                      "delta": {"gap": 0.1}},
             "result": {"best": {"metrics": {"T_em_Nm": 1.0}},
                        "final_validation": {"status": "certified"},
                        "points": [search, full],
                        "trajectory": [{"ripple": 20.0}],
                        "sensitivity": {"rows": [{"influence": 2.0}]}}}
    public = O._public_campaign_state(state)
    assert public["best"] == state["best"]
    assert public["points"] == [full]
    assert public["result"]["points"] == [full]
    assert "trajectory" not in public["result"]
    assert "sensitivity" not in public["result"]
    assert "trajectory" not in public["auto"]
    assert "sensitivity" not in public["auto"]
    assert public["auto"]["delta"] == {"gap": 0.1}


def test_auto_warm_start_keeps_high_or_missing_search_ripple(monkeypatch):
    monkeypatch.setattr(O, "_campaign_search_profile", lambda: True)
    monkeypatch.setattr(O, "_campaign_fast2d", lambda requested=None: True)
    profile = {"profile": fast2d_policy.PROFILE,
               "search_profile": fast2d_policy.SEARCH_PROFILE,
               "search_applied": True}
    recs = [{"method": fast2d_policy.METHOD,
             "fast2d": {"discretisation": fast2d_policy.DISCRETISATION},
             "fast2d_profile": profile, "cfg_fp": "machine",
             "overrides": {"gap": i}, "current_a": 10.0, "gamma_deg": 0.0,
             "td": i, "eff": 0.8, "ripple": ripple}
            for i, ripple in ((1, 900.0), (2, None), (3, "unmeasured"))]

    def score(metrics, *_):
        assert metrics["fast2d_profile"]["search_applied"] is True
        return -metrics["torque_per_mass_Nm_kg"], metrics["torque_per_mass_Nm_kg"]

    monkeypatch.setattr(O, "_descent_cost", score)
    seed = O._auto_warm_start(recs, [{"name": "gap", "x0": 0.5, "lo": 0.1}],
                              "machine", 10.0, 0.0, 5.0, {}, min_n=3)
    assert seed["n"] == 3
    assert seed["overrides"] == {"gap": 3.0}


def test_fast_search_skips_ripple_constrained_surrogate_seed(monkeypatch):
    monkeypatch.setattr(O, "_campaign_search_profile", lambda: True)
    assert O._surrogate_seed_overrides([], 5.0) is None
