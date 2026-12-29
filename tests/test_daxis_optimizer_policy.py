import ast
import inspect
from types import SimpleNamespace
from unittest.mock import Mock

from motor_ai_sim.simulation.daxis_optimizer import (
    geometric_optimizer_daxis, geometric_optimizer_requested,
    geometric_optimizer_scope,
)
from motor_ai_sim.simulation.geometry_2d import build_winding_layout


def _layout():
    return [("A", 1), ("A", -1), ("B", 1), ("B", -1), ("C", 1), ("C", -1)]


def test_policy_is_default_off():
    assert geometric_optimizer_requested() is False
    with geometric_optimizer_scope():
        assert geometric_optimizer_requested() is True
    assert geometric_optimizer_requested() is False


def test_unknown_geometry_falls_back():
    angle, info = geometric_optimizer_daxis(
        {"num_slots": 6, "unknown_asymmetry": 1}, _layout(),
        num_slots=6, num_poles=4)
    assert angle is None
    assert info["eligible"] is False


def test_malformed_winding_falls_back():
    angle, info = geometric_optimizer_daxis(
        {"num_slots": 6}, [("A", 1), ("A", "bad")],
        num_slots=6, num_poles=4)
    assert angle is None
    assert info["eligible"] is False


def test_fractional_sign_is_not_coerced():
    layout = _layout()
    layout[1] = ("A", 1.5)
    angle, info = geometric_optimizer_daxis(
        {"num_slots": 6}, layout, num_slots=6, num_poles=4)
    assert angle is None
    assert info["eligible"] is False


def test_valid_layout_uses_existing_geometry_formula():
    layout = build_winding_layout(12, 7)
    angle, info = geometric_optimizer_daxis(
        {"num_slots": 12}, layout, num_slots=12, num_poles=14)
    assert angle is not None
    assert info["method"] == "geometry_2d.daxis_of_layout"


def test_asymmetric_explicit_layout_falls_back_even_with_balanced_counts():
    layout = build_winding_layout(12, 7)
    layout[0], layout[2] = layout[2], layout[0]
    angle, info = geometric_optimizer_daxis(
        {"num_slots": 12, "num_poles": 14}, layout,
        num_slots=12, num_poles=14)
    assert angle is None
    assert "canonical" in info["reason"]


def test_unknown_rotor_shape_and_inconsistent_topology_fall_back():
    layout = build_winding_layout(24, 14)
    for geo in ({"num_slots": 24, "future_rotor_asymmetry": 1},
                {"num_slots": 12, "num_poles": 28}):
        angle, info = geometric_optimizer_daxis(
            geo, layout, num_slots=24, num_poles=28)
        assert angle is None
        assert info["eligible"] is False


def test_tangential_segmentation_keeps_canonical_axis():
    layout = build_winding_layout(24, 14)
    angle, info = geometric_optimizer_daxis(
        {"num_slots": 24, "num_poles": 28, "magnet_lamination_tan": 1,
         "stator_outer_notches": False}, layout, num_slots=24, num_poles=28)
    assert angle is not None
    assert info["eligible"] is True


def test_nonfinite_geometry_and_phase_permutation_fall_back():
    layout = build_winding_layout(12, 7)
    for geo in ({"num_slots": 12, "magnet_width": float("nan")},
                {"num_slots": 12, "air_gap": float("inf")}):
        angle, info = geometric_optimizer_daxis(
            geo, layout, num_slots=12, num_poles=14)
        assert angle is None
        assert info["eligible"] is False
    remap = {"A": "B", "B": "C", "C": "A"}
    permuted = [(remap[phase], sign) for phase, sign in layout]
    angle, info = geometric_optimizer_daxis(
        {"num_slots": 12}, permuted, num_slots=12, num_poles=14)
    assert angle is None
    assert "canonical" in info["reason"]


def test_actual_solver_selection_keeps_scope_and_fallbacks(monkeypatch):
    """Execute the solver's selection branch with only the expensive calls mocked."""
    from motor_ai_sim.simulation import daxis_optimizer as D
    from motor_ai_sim.simulation import fem_solver_2d as F

    tree = ast.parse(inspect.getsource(F._fem_transient_sliding_band_once))
    branch = next(node for node in tree.body[0].body
                  if isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                  and isinstance(node.test.left, ast.Name)
                  and node.test.left.id == "daxis_deg")
    code = compile(ast.fix_missing_locations(ast.Module(body=branch.orelse,
                                                        type_ignores=[])),
                   F.__file__, "exec")
    geometric = Mock(return_value=(60.0, {"eligible": True}))
    baseline = Mock(return_value=(61.0, {"source": "baseline"}))
    calibrated = Mock(return_value=62.0)
    monkeypatch.setattr(D, "geometric_optimizer_daxis", geometric)

    def select(*, requested, candidate=True, purpose="optimization",
               nested=False, rotor_angle=0.0, six_phase=None):
        geometric.reset_mock()
        baseline.reset_mock()
        calibrated.reset_mock()
        env = dict(
            optimizer_candidate_active=lambda: candidate,
            sampling_purpose=purpose,
            _DAXIS_TLS=SimpleNamespace(calibrating=nested),
            _DIAG_MAGNET_BR_SCALE=[], six_phase=six_phase,
            rotor_angle0_deg=rotor_angle,
            geo={"num_slots": 12}, wind={"layers": 1},
            dom=SimpleNamespace(winding_layout=build_winding_layout(12, 7)),
            p=SimpleNamespace(num_slots=12, num_poles=14),
            _baseline_daxis_for_candidate=baseline,
            _resolve_daxis_shift=calibrated,
            pole_pairs=7, geo_override=None, n_sectors=2, progress_cb=None,
        )
        with geometric_optimizer_scope(requested):
            exec(code, env)
        return env

    eligible = select(requested=True)
    assert eligible["daxis_eff"] == 60.0
    assert eligible["_daxis_src"] == "geometric_unvalidated"
    geometric.assert_called_once()
    baseline.assert_not_called()
    calibrated.assert_not_called()

    ordinary_candidate = select(requested=False)
    assert ordinary_candidate["daxis_eff"] == 61.0
    geometric.assert_not_called()
    baseline.assert_called_once()
    calibrated.assert_not_called()

    for opts in ({"candidate": False}, {"purpose": "final"},
                 {"nested": True}):
        chosen = select(requested=True, **opts)
        geometric.assert_not_called()
        assert chosen["daxis_eff"] != 60.0

    geometric.return_value = (None, {"eligible": False, "reason": "asymmetric winding"})
    refused = select(requested=True)
    assert refused["daxis_eff"] == 62.0
    assert refused["_daxis_policy"]["reason"] == "asymmetric winding"
    baseline.assert_not_called()
    calibrated.assert_called_once()

    rotated = select(requested=True, rotor_angle=1.0)
    geometric.assert_not_called()
    baseline.assert_not_called()
    assert rotated["daxis_eff"] == 62.0
