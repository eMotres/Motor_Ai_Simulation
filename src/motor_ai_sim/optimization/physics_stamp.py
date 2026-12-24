"""Whose physics a stored evaluation is: a digest of the solver's sources and of the material cards.

The cache of evaluated points is keyed on the inputs of a solve.  What turns the inputs into numbers - the solver and the
material cards - was represented by one version number raised by hand, and a number raised by hand is forgotten: after it was
last raised the phase and line voltage of a winding with parallel paths, the loop loss of a delta and the end-winding factor
of a candidate changed, and a repeated sweep still drew points of both sides on one chart and ranked them against each other.

* :func:`solver_digest` - the sources that take part in an evaluation, found through their imports, so a new module counts
  from the day it is imported.  Modules that carry, store or show a result without computing it are left out by name
  (``_SERVICE``): a release that changes a page, a report or an account must not throw computed points away.  Of a source only
  the program counts: comments, docstrings, blank lines and line breaks do not (a message text does, it is part of the program).
* :func:`cards_digest` - the content of every material card the evaluation process will read for the loaded machine (the
  configuration names the cards, it does not hold their curves).

Neither raises: a key must never fail on a source file or a card that cannot be read.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple

__all__ = ["identity", "solver_digest", "cards_digest", "solver_modules", "is_service"]

_PKG = "motor_ai_sim"
_ROOT = Path(__file__).resolve().parents[1]

#: Where an evaluation enters the solver: the evaluation process, the kernel module it calls and the route behind it.
_ENTRY = ("optimization.refine_proc", "modules.solvers", "routes.simulation")

#: Sub-packages of which only the named modules compute an evaluation.
_ONLY = {"routes": ("routes.simulation",), "modules": ("modules.base", "modules.kernel", "modules.solvers"),
         "optimization": ("optimization.refine_proc", "optimization.design_eval")}

#: Modules (and everything under them) that carry, store, schedule or show a result, or compute something an evaluation does
#: not return: accounts and storage, stored duty results, the 3-D factor (a candidate has none), bearings, the controller.
_SERVICE = ("bearings", "cad", "contracts", "duty_fields", "duty_results", "end3d_factors", "end3d_store", "field_jobs",
            "fscache", "geo_fingerprint", "inverter", "jobs", "json_finite", "json_store", "machine_binding",
            "materials_store", "mech_losses", "mesh_presets", "motor_access", "progress", "progress_stages", "propeller",
            "run_history", "run_recording", "run_target", "services", "simulation.battery", "simulation.mechanical",
            "solve_pool", "state_epoch", "workspace")

_IMPORT = re.compile(r"^[ \t]*(?:from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n]+)|import[ \t]+([^\n]+))", re.M)


def is_service(name: str) -> bool:
    """True for a module (``motor_ai_sim.x.y``) that is left out of the digest."""
    short = name[len(_PKG) + 1:]
    top = short.partition(".")[0]
    if top in _ONLY and short != top:
        return short not in _ONLY[top]
    return any(short == s or short.startswith(s + ".") for s in _SERVICE)


def _file_of(name: str) -> Optional[Path]:
    p = _ROOT.joinpath(*name.split(".")[1:])
    for f in (p / "__init__.py", p.with_suffix(".py")):
        if f.is_file():
            return f
    return None


def _imports(name: str, path: Path, text: str) -> Iterator[str]:
    """Every ``motor_ai_sim`` name the source imports, also inside functions."""
    package = name if path.name == "__init__.py" else name.rpartition(".")[0]
    for src, names, plain in _IMPORT.findall(text):
        if plain:
            for part in plain.partition("#")[0].split(","):
                if part.split():
                    yield part.split()[0]
            continue
        if src.startswith("."):
            tail = src.lstrip(".")
            up = package.split(".")
            src = ".".join(up[:len(up) - (len(src) - len(tail) - 1)] + ([tail] if tail else []))
        yield src
        for part in re.sub(r"#[^\n]*", "", names).replace("\\", " ").strip("()\r\n ").split(","):
            if part.split():
                yield src + "." + part.split()[0].strip("()")


def solver_modules() -> Dict[str, Path]:
    """``{module: source file}`` of everything an evaluation computes with."""
    found: Dict[str, Path] = {}
    todo = [_PKG + "." + e for e in _ENTRY]
    while todo:
        name = todo.pop()
        if name in found or not name.startswith(_PKG) or is_service(name):
            continue
        path = _file_of(name)
        if path is None:                    # an imported function or class, not a module
            continue
        found[name] = path
        for dep in _imports(name, path, path.read_text(encoding="utf-8-sig")):
            parts = dep.split(".")
            todo.extend(".".join(parts[:i]) for i in range(1, len(parts) + 1))
    return found


def _program(data: bytes) -> bytes:
    """The program in a source, without what does not run: comments, docstrings, layout.  A source that is not read as Python
    counts as it stands."""
    try:
        tree = ast.parse(data)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                first = node.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                    del node.body[0]
        return ast.dump(tree, annotate_fields=False).encode("utf-8", "surrogatepass")
    except (SyntaxError, ValueError, RecursionError):
        return data.replace(b"\r\n", b"\n")


_lock = threading.Lock()
_solver: Optional[str] = None
_cards: Dict[str, Tuple[float, str]] = {}
#: The library itself looks at its file at most once a second; a digest that is as old is not older than the card.
_CARDS_TTL_S = 1.0


def solver_digest() -> str:
    """The digest of the solver's sources (once per process, about 2 s: they do not change while it runs)."""
    global _solver
    with _lock:
        if _solver is None:
            try:
                h = hashlib.sha256()
                for name, path in sorted(solver_modules().items()):
                    h.update(name.encode() + b"\0" + _program(path.read_bytes()) + b"\0")
                _solver = h.hexdigest()[:16]
            except Exception:               # noqa: BLE001 - no readable sources: the build is the next best identity
                from motor_ai_sim.run_history import code_version
                return "build-" + str(code_version())
        return _solver


def cards_digest() -> str:
    """The digest of the material cards of the loaded machine, as the evaluation process resolves them."""
    import dataclasses
    try:
        from motor_ai_sim import materials as ml
        from motor_ai_sim.config import get_material_assignments
        from motor_ai_sim.material_context import get_request_materials
        own = (get_request_materials() or {}).get("assignment") or {}       # a run with other materials than the machine's
        names = {**ml.DEFAULT_PART_MATERIAL,
                 **{str(p): str(n) for p, n in {**(get_material_assignments() or {}), **own}.items() if n}}
        memo = json.dumps([str(ml._lib_path()), sorted(names.items())])
        now = time.monotonic()
        with _lock:
            hit = _cards.get(memo)
        if hit is not None and now - hit[0] < _CARDS_TTL_S:
            return hit[1]
        cards: Dict[str, Any] = {}
        for part, name in names.items():
            try:
                card = ml.resolve_assigned(part, name)
                cards[part] = [name, dataclasses.asdict(card) if dataclasses.is_dataclass(card) else dict(vars(card))]
            except Exception:               # noqa: BLE001 - the solve will refuse it; here it is only another identity
                cards[part] = [name, None]
        out = hashlib.sha256(json.dumps(cards, sort_keys=True, default=str).encode()).hexdigest()[:16]
        with _lock:
            if len(_cards) > 256:
                _cards.clear()
            _cards[memo] = (now, out)
        return out
    except Exception:                       # noqa: BLE001
        return "unknown"


def identity() -> Dict[str, str]:
    """What a stored evaluation must share with the running program to be used again."""
    return {"solver": solver_digest(), "cards": cards_digest()}


def forget_for_tests() -> None:
    """Drop the memos (tests edit a card or a source and ask again)."""
    global _solver
    with _lock:
        _solver = None
        _cards.clear()
