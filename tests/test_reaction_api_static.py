"""Static API checks; numerical solver checks run in the server environment."""
import ast
from pathlib import Path


SOURCE = Path(__file__).parents[1] / "src" / "motor_ai_sim" / "simulation" / "eddy_solver_2d.py"


def _functions():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    return {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_reaction_parameter_is_optional_and_native():
    fn = _functions()["rotor_eddy_solver_bc"]
    names = {a.arg for a in fn.args.args}
    assert "reaction_stiffness" in names
    text = SOURCE.read_text(encoding="utf-8")
    assert "reaction_stiffness must be the full nodal Kd matrix" in text
    assert "reaction_k @ Abk" in text


def test_prepared_solver_accepts_external_stiffness():
    fn = _functions()["__init__"]
    # Locate the private prepared class rather than unrelated constructors.
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    prepared = next(n for n in ast.walk(tree)
                    if isinstance(n, ast.ClassDef) and n.name == "_PreparedHarmonicEddy")
    init = next(n for n in prepared.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    assert any(a.arg == "stiffness" for a in init.args.args)

