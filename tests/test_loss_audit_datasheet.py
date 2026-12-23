from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).parent / "datasheet.py"
if MODULE_PATH.exists():
    spec = importlib.util.spec_from_file_location("staged_datasheet", MODULE_PATH)
    datasheet = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(datasheet)
else:
    from motor_ai_sim import datasheet
    MODULE_PATH = Path(datasheet.__file__)


def _duty(mode, *, marked=True, complete=True, windage=None):
    summary = {"mechanical_loss_complete": complete}
    if marked:
        summary["shaft_convention"] = "fe_on_shaft_k3d_v1"
    if windage is not None:
        summary["P_windage_W"] = windage
    return {"mode": mode, "summary": summary}


def test_efficiency_wording_uses_motor_and_generator_shaft_directions():
    motor = datasheet.efficiency_basis_wording([_duty("motor")], "motor", True)
    generator = datasheet.efficiency_basis_wording([_duty("generator")], "generator", True)
    assert "pre-bearing shaft output / winding electrical input" in motor
    assert "winding electrical output / pre-bearing shaft input" in generator
    assert "shaft-side conversion" not in motor
    assert "shaft-side conversion" not in generator


def test_legacy_and_mixed_duties_are_labeled_without_one_universal_formula():
    legacy = datasheet.efficiency_basis_wording([_duty("motor", marked=False)], "motor", True)
    assert "legacy duties" in legacy
    assert "all-losses-on-electrical-side" in legacy
    mixed = datasheet.efficiency_basis_wording(
        [_duty("motor"), _duty("generator"), _duty("motor", marked=False)], "motor", True)
    assert "marked motor duties:" in mixed
    assert "marked generator duties:" in mixed
    assert "legacy duties:" in mixed


def test_incomplete_mechanics_preserves_known_windage_but_withholds_coupling_claim():
    note = datasheet.efficiency_basis_wording(
        [_duty("motor", complete=False, windage=5.0)], "motor", False)
    assert "stored windage is shown" in note
    assert "bearing loss is unknown" in note
    assert "shaft/coupling efficiency is unavailable" in note
    assert "includes bearing and windage losses" not in note


def test_mixed_mechanical_completeness_scopes_availability_to_each_group():
    note = datasheet.efficiency_basis_wording(
        [_duty("motor", complete=True), _duty("motor", complete=False, windage=5.0)],
        "motor", True)
    assert "For duties with incomplete mechanical data" in note
    assert "Separate shaft efficiency includes" in note


def test_characteristics_and_notes_sheet_share_same_basis_note():
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    build = next(node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name == "build_datasheet")
    assignment = next(node for node in ast.walk(build)
                      if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "_eff_basis_note"
                              for target in node.targets))
    assert isinstance(assignment.value, ast.Call)
    assert isinstance(assignment.value.func, ast.Name)
    assert assignment.value.func.id == "efficiency_basis_wording"
    assert sum(isinstance(node, ast.Name) and node.id == "_eff_basis_note"
               for node in ast.walk(build)) >= 3
    notes_efficiency = [node for node in ast.walk(build)
                        if isinstance(node, ast.Tuple) and len(node.elts) == 2
                        and isinstance(node.elts[0], ast.Constant)
                        and node.elts[0].value == "Efficiency"]
    assert len(notes_efficiency) == 1
    assert isinstance(notes_efficiency[0].elts[1], ast.Name)
    assert notes_efficiency[0].elts[1].id == "_eff_basis_note"

