"""Policy and provenance checks for the fast optimization path."""
from pathlib import Path

ROOT = Path(__file__).parents[1]
POLICY = (ROOT / "src/motor_ai_sim/optimization/fast2d_policy.py").read_text()
REFINE = (ROOT / "src/motor_ai_sim/optimization/refine_proc.py").read_text()
ROUTE = (ROOT / "src/motor_ai_sim/routes/optimization.py").read_text()


def test_old_cache_profile_is_excluded_and_off_path_is_unchanged():
    assert 'SEARCH_PROFILE = "magnetostatic_settled_demag_power_search_v6"' in POLICY
    assert 'SEARCH_PROFILE if search_profile else None' in POLICY
    assert 'record.get("method") != METHOD' in POLICY


def test_native_static_demag_projection_is_forwarded_only_in_fast_method_block():
    assert '"static_demag_state": d.get("static_demag_state")' in REFINE
    assert '"static_demag_state": m["static_demag_state"]' in ROUTE


def test_native_agreement_reads_both_state_and_screen_without_coercing_pass_count():
    from motor_ai_sim.routes.optimization import _static_agreement
    good = {"static_demag_state": {"settled": True, "screen_agrees": True,
                                    "passes": 3, "max_delta_br": 0.001,
                                    "tolerance_br": 1e-3,
                                    "per_magnet_mean_max": 0.0008,
                                    "rule": "per_magnet_mean"},
            "demag_static_screen": {"settled_static": True}}
    observed = _static_agreement({"res": good})
    assert observed["all_required_true"] is True
    assert observed["passes"] == 3
    assert observed["max_delta_br"] == 0.001
    for changed in ({}, {"static_demag_state": good["static_demag_state"]},
                    {"demag_static_screen": good["demag_static_screen"]},
                    {**good, "static_demag_state": {**good["static_demag_state"],
                                                    "screen_agrees": False}}):
        assert _static_agreement(changed)["all_required_true"] is False


def test_cache_requires_new_search_profile_but_off_family_is_unchanged():
    from motor_ai_sim.optimization import fast2d_policy as policy
    base = {"method": policy.METHOD, "fast2d_requested": True,
            "fast2d": {"discretisation": policy.DISCRETISATION},
            "fast2d_profile": {"profile": policy.PROFILE,
                               "search_profile": "magnetostatic_settled_demag_power_search_v3"}}
    assert not policy.same_method(base, requested=True, search_profile=True)
    current = {**base, "fast2d_profile": {
        **base["fast2d_profile"], "search_profile": policy.SEARCH_PROFILE}}
    assert policy.same_method(current, requested=True, search_profile=True)
    previous_grid = {**current, "fast2d_profile": {
        **current["fast2d_profile"], "profile": "exact_repeated_cell_v1_geometric_axis_v1"}}
    assert not policy.same_method(previous_grid, requested=True, search_profile=True)
    previous_grid["fast2d_profile"]["search_profile"] = None
    assert not policy.same_method(previous_grid, requested=True, search_profile=False)
    ordinary = {"method": "sliding_band_p2", "fast2d_requested": False,
                "axis_method": "calibrated"}
    assert policy.same_method(ordinary, requested=False)
    assert not policy.same_method(current, requested=False)


def test_off_and_final_evaluation_forward_exact_original_objects():
    from motor_ai_sim.optimization import fast2d_policy as policy
    marker = object()
    args = (marker,)
    kwargs = {"sampling_purpose": "optimization", "extra": marker}
    calls = []
    def full(*a, **k):
        calls.append((a, k))
        return marker
    assert policy.evaluate(full, *args, fast2d=False, **kwargs) is marker
    assert calls[-1][0][0] is marker and calls[-1][1]["extra"] is marker
    final = {**kwargs, "sampling_purpose": "cogging_quality"}
    assert policy.evaluate(full, *args, fast2d=True, search_profile=True,
                           **final) is marker
    assert calls[-1][1] == final


def test_native_full_projection_has_no_unconditional_experimental_labels():
    import ast
    tree = ast.parse(REFINE)
    for node in ast.walk(tree):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
            literal_keys = {key.value for key in node.value.keys
                            if isinstance(key, ast.Constant)}
            if "T_em_Nm" in literal_keys and "efficiency" in literal_keys:
                assert "field_method" not in literal_keys
                assert "axis_method" not in literal_keys
                break
    else:
        raise AssertionError("native result projection not found")
