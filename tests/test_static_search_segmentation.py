"""Server checks for native segmentation factors and insulated conductors."""
import ast
from pathlib import Path


ROOT = Path(__file__).parents[1]
SOURCE = ROOT / "src" / "motor_ai_sim" / "simulation" / "static_search_power.py"
FEM = ROOT / "src" / "motor_ai_sim" / "simulation" / "fem_solver_2d.py"


def _tree():
    return ast.parse(SOURCE.read_text(encoding="utf-8"))


def test_segmentation_api_is_source_stable_and_has_no_solver_side_effects():
    tree = _tree()
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name == "native_magnet_segmentation"]
    assert len(funcs) == 1
    fn = funcs[0]
    assert [a.arg for a in fn.args.args] == [
        "geometry", "points_by_body", "stack_length_m", "polygons_by_body"]
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    assert "solve" not in names and "mesh" not in names


def test_segmentation_api_uses_native_factor_and_preserves_insulation_flag():
    text = SOURCE.read_text(encoding="utf-8")
    assert "magnet_segmentation(" in text
    assert '"tangential_insulated"' in text
    assert '"axial_factor"' in text
    fem = FEM.read_text(encoding="utf-8")
    assert "native_magnet_segmentation(" in fem
    assert "if _exact_active:\n                from .static_search_power import native_magnet_segmentation" in fem
    assert "_k, _rep = _magnet_segmentation(" in fem
    assert '_exact_refuse("magnet segmentation unavailable: "' in fem
    assert '"segmented magnets require the full run"' not in fem


def test_native_segmentation_factor_and_report_match_public_rectangle():
    import numpy as np
    from motor_ai_sim.simulation.losses import magnet_segmentation
    from motor_ai_sim.simulation.static_search_power import native_magnet_segmentation

    outline = np.array([[0.010, 0.026, 0.026, 0.010, 0.010],
                        [-0.003, -0.003, 0.003, 0.003, -0.003]])
    for slice_mm in (0.0, 5.0, 10.0, 35.0):
        geo = {"magnet_lamination": slice_mm,
               "magnet_lamination_tan": 2.0}
        native_factor, native_report = magnet_segmentation(
            geo, [outline], 0.035, polygons_by_body=[outline])
        search = native_magnet_segmentation(
            geo, [outline], 0.035, polygons_by_body=[outline])
        assert search["axial_factor"] == native_factor
        assert search["report"] == native_report
        assert search["tangential_insulated"] is True
        if slice_mm == 0.0 or slice_mm == 35.0:
            assert search["axial_factor"] == 1.0
        else:
            assert 0.0 < search["axial_factor"] < 1.0


def test_native_phasor_keeps_adjacent_magnet_tags_as_two_conductors():
    import numpy as np
    from motor_ai_sim.simulation.eddy_solver_2d import MU0, rotor_eddy_solver_bc

    axis = np.linspace(-0.01, 0.01, 9)
    x, y = np.meshgrid(axis, axis, indexing="ij")
    points = np.array([x.ravel(), y.ravel()])
    triangles = []
    for i in range(8):
        for j in range(8):
            a = i * 9 + j
            triangles.extend(((a, a + 9, a + 10), (a, a + 10, a + 1)))
    triangles = np.asarray(triangles).T
    centre_x = points[:, triangles].mean(1)[0]
    tags = np.where(centre_x < 0.0, 7, 8)
    nu = np.full(triangles.shape[1], 1.0 / MU0)
    times = np.arange(48) * 2.0 * np.pi / 48.0
    history = np.cos(times)[:, None] * (points[0] * points[1])[None, :]
    heat, _, _, info = rotor_eddy_solver_bc(
        points, triangles, tags, nu, lambda tag: 1e6,
        [7, 8], 9, history, 0.01, 0.02, 1.0, 1, 1)
    assert info["bodies_constrained"] == 2
    assert heat > 0.0
