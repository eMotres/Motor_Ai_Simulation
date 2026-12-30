"""The "Schemas" graph - how the simulations are chained (VIEW ONLY, stage 1).

Two views, one schema (``docs/SYSTEM_GRAPH.md``):

* ``modules``      - every registered portal module (``modules/registry``) as a node, the
                     data links its manifests declare as edges, the feedback groups the
                     code defines as loops;
* ``propeller_s1`` - the chain ``propeller_s1.solve_point`` / ``s1_rating`` actually runs
                     (propeller load -> current -> losses -> slipstream film -> lumped
                     thermal network -> limits -> speed search).

Nothing here computes a motor.  The structure is read from the manifests and written next
to the code it describes; every node carries ``source`` = {function, file, line}, resolved
with ``ast`` at request time so the line numbers follow the code (a function that is
renamed or removed is a loud test failure, not a stale hover).  Constants of the loops
(max iterations, tolerances) are read from the modules' source the same way, never typed in
twice.  The optional status layer (``die`` / ``config`` / ``duty``) only READS records that
already exist (the caller's job queue, the run history); it never starts a computation.
"""
from __future__ import annotations

import ast
import functools
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

VERSION = "system-graph-1"
VIEWS = ("modules", "propeller_s1")
STATES = ("done", "running", "error", "cached", "unknown")

_PKG = Path(__file__).resolve().parent                    # .../src/motor_ai_sim
_REPO = _PKG.parents[1]


# ---------------------------------------------------------------------------
# Functional module ownership
# ---------------------------------------------------------------------------

MODULE_CATALOG = {
    "M01": {
        "name": "Geometry, materials and mesh construction",
        "api": ["CadQueryMotor", "build_mesh_from_polygons", "validate_geometry"],
    },
    "M02": {
        "name": "Electromagnetics, eddy, demagnetisation and PWM field solve",
        "api": ["fem_field2d", "em_transient_eval", "solve_magnetostatics_p2"],
    },
    "M03": {
        "name": "Thermal and cooling",
        "api": ["solve_thermal_field", "cooling_fields", "integrate_profile"],
    },
    "M04": {
        "name": "Mechanical, mass and bearings",
        "api": ["solve_rotor_stress", "solve_contact", "compute_masses"],
    },
    "M05": {
        "name": "Controller, inverter and electrical supply",
        "api": ["solve_controller", "build_inverter_source"],
    },
    "M06": {
        "name": "Catalog, passports, Configure and reports",
        "api": ["config_doc", "propeller_s1.solve_point", "build_motor_report"],
    },
    "M07": {
        "name": "CAD generator and model artifacts",
        "api": ["cad.store.load_effective", "cad.manifest.build_manifest", "freecad_io.build_solids"],
    },
    "M08": {
        "name": "Access, identity, roles, NDA, verification and grants",
        "api": ["resolve_user", "require_admin", "may_see_config"],
    },
    "M09": {
        "name": "Accounts, analytics, communication and support",
        "api": ["comm_prefs.erase", "comm_prefs.export_for"],
    },
    "M10": {
        "name": "Optimisation and campaigns",
        "api": ["optimization.design_eval.build_params", "optimization.refine_proc.run_one"],
    },
    "M11": {
        "name": "System graph, contracts and component SDK",
        "api": [
            "ModuleManifest", "ComponentCard", "ResultIR", "BasicCost.manifest",
            "BasicCost.run", "build_modules_graph",
        ],
    },
    "M12": {
        "name": "Coupled workflows and run records",
        "api": ["routes.coupled.run", "duty_results.record", "run_history.history_for"],
    },
    "M13": {
        "name": "Workspace, persistence, compute and transport",
        "api": ["workspace.BoundedStore", "solve_pool.call", "jobs"],
    },
    "M14": {
        "name": "Web shell and common presentation",
        "api": ["App", "UnifiedViewer"],
    },
}
_REGISTRY_OWNERS = {
    "geometry-2d-aerostator": "M01",
    "geometry-3d-aerostator": "M01",
    "geometry-2d-ring-spm": "M01",
    "mesh-skfem": "M01",
    "materials-library": "M01",
    "cost-basic": "M11",  # BasicCost is implemented inside the SDK module registry.
    "component-library": "M11",
    "solver-em-static": "M02",
    "solver-em-transient": "M02",
    "solver-thermal": "M03",
    "solver-em-thermal": "M12",
    "solver-mechanical": "M04",
    "controller-foc": "M05",
    "surrogate-rf": "M10",
    "optimization-descent": "M10",
    "users": "M08",
    "transmission-gearbox-single-stage": "M11",  # Registered component SDK plugin.
}
# S1 nodes describe the Configure passport's surrogate point-evaluation workflow.
# They use M06 APIs/adapters; they do not represent the underlying FEM solvers.
_WORKFLOW_OWNERS = {
    "rpm_search": "M06",
    "conditions": "M06",
    "model": "M06",
    "limits": "M06",
    "drive": "M06",
    "slipstream": "M06",
    "propeller": "M06",
    "torque_demand": "M06",
    "housing_film": "M06",
    "current": "M06",
    "voltage": "M06",
    "losses": "M06",
    "thermal": "M06",
    "powers": "M06",
    "board_limit": "M06",
    "demag_limit": "M06",
    "chk_winding": "M06",
    "chk_magnet": "M06",
    "chk_demag": "M06",
    "chk_controller": "M06",
    "chk_battery": "M06",
    "verdict": "M06",
    "result": "M06",
}


def _registry_owner(node_id: str) -> str:
    owner = _REGISTRY_OWNERS.get(node_id)
    if owner is None and node_id.startswith("geometry-"):
        owner = "M01"
    if owner is None and node_id.startswith("transmission-"):
        owner = "M11"
    if owner is None:
        raise LookupError("registry node has no MODULE_MAP owner: " + node_id)
    return owner


def _attach_module(node: Dict[str, Any], module_id: str) -> None:
    if module_id not in MODULE_CATALOG:
        raise LookupError(f"unknown functional module id: {module_id}")
    module = MODULE_CATALOG[module_id]
    node.update(
        module_id=module_id,
        module_name=module["name"],
        public_api=list(module["api"]),
        documentation="docs/MODULE_MAP.md",
    )


# ---------------------------------------------------------------------------
# Source anchors: file:line resolved from the code itself
# ---------------------------------------------------------------------------

def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(_REPO).as_posix()
    except ValueError:
        return path.name


@functools.lru_cache(maxsize=None)
def _parse(rel_in_pkg: str) -> Tuple[ast.Module, Tuple[str, ...]]:
    text = (_PKG / rel_in_pkg).read_text(encoding="utf-8")
    return ast.parse(text), tuple(text.splitlines())


def _find_def(tree: ast.AST, name: str):
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == name:
            return n
    return None


def src(rel_in_pkg: str, function: str, anchor: Optional[str] = None) -> Dict[str, Any]:
    """``{function, file, line}`` of a def in ``src/motor_ai_sim/<rel_in_pkg>``.

    ``anchor``: a text searched for from the def's first line to its end; the node then
    points at the line of the step INSIDE the function (e.g. where ``q_em`` is formed).
    A def that does not exist raises: the graph must not describe code that is gone."""
    tree, lines = _parse(rel_in_pkg)
    d = _find_def(tree, function)
    if d is None:
        raise LookupError(f"{rel_in_pkg}: no function/class {function!r}")
    line = int(d.lineno)
    if anchor:
        end = int(getattr(d, "end_lineno", line))
        for i in range(line - 1, min(end, len(lines))):
            if anchor in lines[i]:
                line = i + 1
                break
        else:
            raise LookupError(f"{rel_in_pkg}:{function}: anchor {anchor!r} not found")
    return {"function": function, "file": _rel(_PKG / rel_in_pkg), "line": line}


def const(rel_in_pkg: str, name: str) -> Tuple[Any, int]:
    """``(value, line)`` of a module-level literal constant, read from the source."""
    tree, _ = _parse(rel_in_pkg)
    for n in tree.body:
        if isinstance(n, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == name for t in n.targets):
                return ast.literal_eval(n.value), int(n.lineno)
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == name and n.value:
            return ast.literal_eval(n.value), int(n.lineno)
    raise LookupError(f"{rel_in_pkg}: no constant {name!r}")


def default_arg(rel_in_pkg: str, function: str, arg: str) -> Any:
    """The literal default of a keyword argument (e.g. ``solve_coupled(max_iter=12)``)."""
    tree, _ = _parse(rel_in_pkg)
    d = _find_def(tree, function)
    if d is None:
        raise LookupError(f"{rel_in_pkg}: no function {function!r}")
    a = d.args
    pos = a.posonlyargs + a.args
    for p, dv in zip(pos[len(pos) - len(a.defaults):], a.defaults):
        if p.arg == arg:
            return ast.literal_eval(dv)
    for p, dv in zip(a.kwonlyargs, a.kw_defaults):
        if p.arg == arg and dv is not None:
            return ast.literal_eval(dv)
    raise LookupError(f"{rel_in_pkg}:{function}: no literal default for {arg!r}")


def _eval(node: ast.AST, rel: str) -> Any:
    """A literal, a module constant or a product / sum of them (``3 * FIXED_POINT_MAX_IT``)."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return const(rel, node.id)[0]
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Add)):
        a, b = _eval(node.left, rel), _eval(node.right, rel)
        return a * b if isinstance(node.op, ast.Mult) else a + b
    raise LookupError(f"{rel}: expression not readable: {ast.dump(node)[:60]}")


def _function(rel: str, function: str):
    tree, _ = _parse(rel)
    d = _find_def(tree, function)
    if d is None:
        raise LookupError(f"{rel}: no function {function!r}")
    return d


def call_args(rel: str, function: str, callee: str, last: int = 2) -> List[List[Any]]:
    """The last ``last`` positional arguments (evaluated) of every call to ``callee`` inside ``function``, in source order."""
    calls = sorted((n for n in ast.walk(_function(rel, function))
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == callee),
                   key=lambda n: (n.lineno, n.col_offset))
    return [[_eval(a, rel) for a in n.args[-last:]] for n in calls]


def for_ranges(rel: str, function: str) -> List[int]:
    """``N`` of every ``for ... in range(N)`` with a literal N inside ``function``, in source order."""
    fs = sorted((n for n in ast.walk(_function(rel, function)) if isinstance(n, ast.For) and isinstance(n.iter, ast.Call)
                 and isinstance(n.iter.func, ast.Name) and n.iter.func.id == "range" and len(n.iter.args) == 1
                 and isinstance(n.iter.args[0], ast.Constant)), key=lambda n: n.lineno)
    return [int(f.iter.args[0].value) for f in fs]


def damping_rule(rel: str, function: str, name: str = "damping") -> Dict[str, float]:
    """The halving rule ``<name> = max(MIN, <name> * FACTOR)`` of a damped iteration inside ``function``."""
    for n in ast.walk(_function(rel, function)):
        if (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)
                and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) and n.value.func.id == "max"
                and len(n.value.args) == 2 and isinstance(n.value.args[0], ast.Constant)
                and isinstance(n.value.args[1], ast.BinOp) and isinstance(n.value.args[1].right, ast.Constant)):
            return {"min": float(n.value.args[0].value), "factor": float(n.value.args[1].right.value)}
    raise LookupError(f"{rel}:{function}: no damping halving rule for {name!r}")


def state_values(rel: str, function: str, key: str = "state") -> List[str]:
    """The string values of ``{"state": "..."}`` dict literals in ``function``, in source order, unique."""
    found: List[Tuple[int, str]] = []
    for n in ast.walk(_function(rel, function)):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value == key and isinstance(v, ast.Constant) and isinstance(v.value, str):
                    found.append((n.lineno, v.value))
    out: List[str] = []
    for _, v in sorted(found):
        if v not in out:
            out.append(v)
    return out


# ---------------------------------------------------------------------------
# Small constructors (the schema in one place)
# ---------------------------------------------------------------------------

def _port(name: str, typ: str) -> Dict[str, str]:
    return {"port": name, "type": typ}


def _node(id_: str, kind: str, title: str, summary: str, *, ins=(), outs=(), source=None,
          group: Optional[str] = None, context: bool = False, at: Optional[Tuple[float, float]] = None,
          **extra: Any) -> Dict[str, Any]:
    """``context``: a parameter source feeding many blocks - the view draws it in an Inputs column and puts chips on
    its consumers instead of wires.  ``at`` = (col, row): the layout hint (the main chain on row 0)."""
    n: Dict[str, Any] = {"id": id_, "kind": kind, "title": title, "summary": summary,
                         "group": group or kind, "context": bool(context),
                         "layout": ({"col": at[0], "row": at[1]} if at else None),
                         "inputs": [_port(*p) for p in ins], "outputs": [_port(*p) for p in outs],
                         "source": source, "status": {"state": "unknown"}}
    n.update(extra)
    return n


def _edge(src_node: str, src_port: Optional[str], dst_node: str, dst_port: Optional[str], typ: str,
          *, label: Optional[str] = None, feedback: bool = False, via: str = "data", minor: bool = False,
          lane: bool = False) -> Dict[str, Any]:
    """``minor``: a parameter-like link (drawn as a chip on the target unless all wires are shown); ``lane``: routed
    under the loop group like a feedback wire instead of across the blocks."""
    e: Dict[str, Any] = {
        "id": f"{src_node}.{src_port or '*'}->{dst_node}.{dst_port or '*'}",
        "from": {"node": src_node, "port": src_port}, "to": {"node": dst_node, "port": dst_port},
        "type": typ, "feedback": bool(feedback), "via": via, "minor": bool(minor),
        "route": "lane" if lane else "direct"}
    if label:
        e["label"] = label
    return e


def _doc(view: str, title: str, nodes, edges, loops, notes=()) -> Dict[str, Any]:
    ids = [n["id"] for n in nodes]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate node ids in the system graph")
    eids = [e["id"] for e in edges]
    if len(eids) != len(set(eids)):
        raise ValueError("duplicate edge ids in the system graph")
    return {"version": VERSION, "view": view, "title": title, "nodes": list(nodes),
            "edges": list(edges), "loops": list(loops), "notes": list(notes),
            "status_context": None}


# ---------------------------------------------------------------------------
# View 1: all modules
# ---------------------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def _registry():
    from motor_ai_sim.modules.bootstrap import default_registry
    return default_registry()                      # cheap: registers providers, runs no geometry


def _module_source(module: Any) -> Optional[Dict[str, Any]]:
    import inspect
    try:
        cls = type(module)
        file = Path(inspect.getsourcefile(cls) or "")
        line = inspect.getsourcelines(cls)[1]
        return {"function": cls.__name__, "file": _rel(file), "line": int(line)}
    except Exception:                               # noqa: BLE001 - a plugin without source
        return None


def build_modules_graph() -> Dict[str, Any]:
    reg = _registry()
    mans = [(m, reg.get(m.name)) for m in reg.manifests()]
    by_name = {m.name: m for m, _ in mans}
    nodes = []
    for m, mod in mans:
        title = (m.ui.title if m.ui else None) or m.name
        nodes.append(_node(
            m.name, m.kind, title, m.summary, group=m.capability.split(".")[0],
            ins=[(t, t) for t in m.inputs], outs=[(t, t) for t in m.outputs],
            source=_module_source(mod), capability=m.capability, version=m.version,
            trust=m.status, roadmap=type(mod).__name__ == "StubModule"))

    def providers_of(cap: str):
        # an extension (geometry.2d.ring_spm) is an alternative provider of its base (geometry.2d)
        return [m for m, _ in mans if m.capability == cap or m.capability.startswith(cap + ".")]

    edges: List[Dict[str, Any]] = []
    seen = set()

    def add(a, b, typ, via, label=None, a_port=None, b_port=None):
        e = _edge(a, a_port, b, b_port, typ, via=via, label=label)
        if e["id"] not in seen:
            seen.add(e["id"])
            edges.append(e)

    satisfied: Dict[str, set] = {m.name: set() for m, _ in mans}
    for m, _ in mans:                                          # rule 1: declared depends_on
        for cap in m.depends_on:
            for p in providers_of(cap):
                shared = [t for t in p.outputs if t in m.inputs]
                if shared:
                    for t in shared:
                        add(p.name, m.name, t, "depends_on", a_port=t, b_port=t,
                            label="alternative" if p.capability != cap else None)
                        satisfied[m.name].add(t)
                else:                                          # control dependency (no data type shared)
                    add(p.name, m.name, "dependency", "depends_on",
                        label=f"needs {cap}")
    for m, _ in mans:                                          # rule 2: an input nobody was wired to
        for t in m.inputs:
            if t in satisfied[m.name] or t == "ResultIR":
                continue
            for p, _mod in mans:
                if p.name != m.name and t in p.outputs:
                    if any(e["from"]["node"] == m.name and e["to"]["node"] == p.name for e in edges):
                        continue                               # the reverse link already exists (no 2-cycles)
                    add(p.name, m.name, t, "port_type", a_port=t, b_port=t)

    loops = []
    try:
        tol_c, tol_l = const("routes/thermal.py", "COUPLED_TOL_C")
        mx = default_arg("routes/thermal.py", "solve_coupled", "max_iter")
        relax = default_arg("routes/thermal.py", "solve_coupled", "relax")
        loops.append({
            "id": "em_thermal_module", "kind": "fixed_point",
            "title": "EM <-> thermal (module)", "nodes": ["solver-thermal", "solver-em-thermal"],
            "edges": [], "max_iterations": mx, "tolerance": tol_c, "tolerance_unit": "K",
            "detail": {"relaxation": relax, "what": "winding temperature fed back into the loss map"},
            "rule": {"iterates": "em_thermal_module",
                     "stop": {"kind": "max_delta", "quantity": "T", "value": tol_c, "unit": "K"},
                     "limit": {"max": mx}, "damping": {"start": relax}, "fallback": None,
                     "exits": [{"id": "converged", "kind": "continue"}, {"id": "nonconverged", "kind": "warn"}]},
            "source": src("routes/thermal.py", "solve_coupled"), "convergence": None})
        t2, _ = const("routes/coupled.py", "DEFAULT_TOL_K")
        bt, _ = const("routes/coupled.py", "BEARING_TOL_K")
        mi, _ = const("routes/coupled.py", "DEFAULT_MAX_ITER")
        ed, _ = const("coupled_duty_cycle.py", "ED_TOL_PCT")
        loops.append({
            "id": "em_thermal_orchestrator", "kind": "fixed_point",
            "title": "EM <-> thermal (/api/coupled)", "nodes": ["solver-em-transient", "solver-thermal"],
            "edges": [], "max_iterations": mi, "tolerance": t2, "tolerance_unit": "K",
            "detail": {"bearing_tolerance_K": bt, "duty_ratio_tolerance_pct": ed,
                       "what": "coil / magnet / bearing temperatures (and the impulse-duty ratio) to the fixed point"},
            "rule": {"iterates": "em_thermal_orchestrator",
                     "stop": {"kind": "max_delta", "quantity": "T", "value": t2, "unit": "K",
                              "bearing_K": bt, "duty_ratio_pct": ed},
                     "limit": {"max": mi}, "damping": None, "fallback": None,
                     "exits": [{"id": "converged", "kind": "continue"}, {"id": "nonconverged", "kind": "warn"},
                               {"id": "runaway", "kind": "fail"}]},
            "source": src("routes/coupled.py", "_run"), "convergence": None})
    except LookupError as exc:                                 # a moved constant must not take the page down
        log.warning("system graph: coupling loop not described: %s", exc)
    names = {"optimization-descent", "geometry-2d-aerostator", "mesh-skfem", "solver-em-transient"}
    if names <= set(by_name):
        loops.append({
            "id": "design_search", "kind": "search",
            "title": "Design search", "nodes": sorted(names), "edges": [],
            "max_iterations": None, "tolerance": None, "tolerance_unit": None,
            "detail": {"what": "the optimizer proposes a ParameterSet, the FEM confirms it (budget set per run)"},
            "rule": {"iterates": "design_search", "stop": {"kind": "budget"}, "limit": None, "damping": None,
                     "fallback": None, "exits": []},
            "source": src("modules/optimization.py", "Optimizer"), "convergence": None})
    for lp in loops:                                           # a loop owns the edges that stay inside it
        members = set(lp["nodes"])
        lp["edges"] = [e["id"] for e in edges if e["from"]["node"] in members and e["to"]["node"] in members]
    for n in nodes:                                            # cross-cutting services nobody is wired to
        n["context"] = n["id"] in ("users", "materials-library")
    # layout hints (col, row): the geometry -> mesh -> EM -> thermal chain on row 0; a module that is not listed
    # (a plugin) makes the view fall back to the automatic layout
    at = {"geometry-2d-ring-spm": (1, -1.9), "geometry-2d-aerostator": (1, 0), "surrogate-rf": (2, 2.8),
          "cost-basic": (2, -3.1), "geometry-3d-aerostator": (2, -1.7), "mesh-skfem": (2, 0),
          "solver-mechanical": (3, -3.1), "solver-em-static": (3, -1.7),
          "solver-em-transient": (3, 0), "optimization-descent": (3, 1.5),
          "controller-foc": (4, -1.7), "solver-thermal": (4, 0), "solver-em-thermal": (5, 0),
          "transmission-gearbox-single-stage": (5, 1.5), "component-library": (5, 3.0)}
    for n in nodes:
        if n["id"] in at:
            n["layout"] = {"col": at[n["id"]][0], "row": at[n["id"]][1]}
    for e in edges:                                            # the mesh handed to a solver that also needs another upstream
        if e["via"] == "port_type" and e["type"] == "MeshIR":
            e["minor"], e["label"] = True, "mesh"
        if e["via"] == "port_type" and e["to"]["node"] == "geometry-2d-ring-spm":   # the alternative geometry provider
            e["minor"], e["label"] = True, e["type"]
    notes = ["Edges come from the modules' manifests: `depends_on` capabilities (an extension such as "
             "geometry.2d.ring_spm is an alternative provider of its base capability) and, for an input no "
             "dependency covers, the module that outputs that contract type.",
             "A node with `roadmap: true` is a registered stub: it describes a capability that is not "
             "implemented yet."]
    for n in nodes:
        _attach_module(n, _registry_owner(n["id"]))
    return _doc("modules", "Schemas", nodes, edges, loops, notes)


# ---------------------------------------------------------------------------
# View 2: propeller S1 (what propeller_s1.py actually runs)
# ---------------------------------------------------------------------------

_S1 = "propeller_s1.py"


def build_propeller_s1_graph() -> Dict[str, Any]:
    S = lambda fn, anchor=None, rel=_S1: src(rel, fn, anchor)       # noqa: E731
    N: List[Dict[str, Any]] = [
        _node("rpm_search", "search", "Speed search",
              "Scan 41 speeds, bisect every pass/fail edge to 1 rpm; S1 = top of the highest passing band",
              ins=[("verdict", "verdict"), ("rpm_max", "limits")], outs=[("rpm", "rpm"), ("rating", "s1_rating")],
              source=S("s1_rating"), group="search"),
        _node("conditions", "input", "Ambient and air",
              "Ambient temperature and altitude give the air density",
              outs=[("rho", "air_density"), ("ambient", "temperature")],
              source=src("propeller.py", "air_density"), group="input"),
        _node("model", "data", "Motor model",
              "Compact model of the machine from its passport: torque and loss grids, thermal geometry, limits",
              outs=[("grid", "passport_grid"), ("mech", "passport_grid"), ("geometry", "thermal_geometry"),
                    ("calibration", "thermal_calibration"), ("limits", "limits")],
              source=S("load_model"), group="input"),
        _node("limits", "data", "Limits",
              "Winding and magnet temperature limits, current and speed caps",
              ins=[("limits", "limits")], outs=[("winding", "limits"), ("magnet", "limits"), ("rpm_max", "limits")],
              source=S("limits_of"), group="input"),
        _node("drive", "data", "Drive and pack",
              "Sine or PWM board / external ESC, board cooling class, pack voltage and current",
              outs=[("drive", "drive"), ("pack", "pack")], source=S("resolve_drive"), group="input"),
        _node("slipstream", "compute", "Slipstream factor",
              "Air speed at the motor over the developed wake speed: model-calibrated, else 0.4",
              ins=[("calibration", "thermal_calibration")], outs=[("factor", "slipstream_factor")],
              source=S("model_slipstream"), group="air"),
        _node("propeller", "compute", "Propeller load",
              "Thrust, torque Q(n), shaft power and air speed at the motor from the propeller's coefficients",
              ins=[("rpm", "rpm"), ("rho", "air_density"), ("factor", "slipstream_factor")],
              outs=[("torque", "torque"), ("shaft_power", "power"), ("air_speed", "air_speed")],
              source=src("propeller.py", "operating_point"), group="air"),
        _node("torque_demand", "compute", "Shaft torque",
              "Q_em = Q_prop(n) + bearing and windage power / omega",
              ins=[("rpm", "rpm"), ("q_prop", "torque"), ("mech", "passport_grid")], outs=[("torque_em", "torque")],
              source=S("solve_point", "q_em = op"), group="motor"),
        _node("housing_film", "compute", "Housing film",
              "Heat-transfer coefficient of the housing in the slipstream",
              ins=[("air_speed", "air_speed"), ("ambient", "temperature")], outs=[("h", "heat_transfer")],
              source=S("housing_film"), group="air"),
        _node("current", "compute", "Current",
              "Smallest current that makes Q_em on the passport torque map, flux scaled by magnet temperature",
              ins=[("rpm", "rpm"), ("torque", "torque"), ("grid", "passport_grid"), ("T_magnet", "temperature")],
              outs=[("I", "current")], source=S("current_for_torque"), group="motor", in_loop=True),
        _node("voltage", "compute", "Voltage re-check",
              "Phase voltage at the minimum pack voltage; use fewer turns, another connection, a strip, or a stronger battery if it is too high",
              ins=[("rpm", "rpm"), ("I", "current"), ("T_magnet", "temperature"), ("T_winding", "temperature"),
                   ("drive", "drive"), ("pack", "pack")], outs=[("I", "current")],
              source=S("voltage_check"), group="motor", in_loop=True),
        _node("losses", "compute", "Losses",
              "Copper (R at winding temperature), stator and rotor iron, rotor eddy, PWM extra, bearings",
              ins=[("rpm", "rpm"), ("I", "current"), ("T_winding", "temperature"), ("grid", "passport_grid"),
                   ("drive", "drive")], outs=[("losses", "loss_W")],
              source=S("losses"), group="motor", in_loop=True),
        _node("thermal", "compute", "Thermal network",
              "Lumped 3-node network (housing, winding, rotor), calibrated to FEM / bench anchors",
              ins=[("losses", "loss_W"), ("h", "heat_transfer"), ("ambient", "temperature"),
                   ("geometry", "thermal_geometry"), ("calibration", "thermal_calibration")],
              outs=[("T_winding", "temperature"), ("T_magnet", "temperature"), ("T_housing", "temperature")],
              source=S("temperatures"), group="thermal", in_loop=True),
        _node("powers", "compute", "Electrical and battery power",
              "Shaft power + motor losses, plus controller loss on the battery side only",
              ins=[("losses", "loss_W"), ("shaft_power", "power"), ("drive", "drive"), ("pack", "pack")],
              outs=[("I_batt", "current"), ("P_batt", "power")],
              source=S("solve_point", "p_in = "), group="motor"),
        _node("board_limit", "compute", "Controller board limit",
              "Continuous board current from the board's thermal model at this ambient and wash speed",
              ins=[("drive", "drive"), ("air_speed", "air_speed"), ("ambient", "temperature")],
              outs=[("I_board", "limit")], source=S("board_limit_A"), group="limit"),
        _node("demag_limit", "compute", "Demagnetisation limit",
              "Demagnetising current at the operating magnet temperature",
              ins=[("T_magnet", "temperature")], outs=[("I_demag", "limit")],
              source=S("demag_limit_at"), group="limit"),
        _node("chk_winding", "limit", "Winding temperature",
              "T_winding <= limit (model limit, else the project's insulation class)",
              ins=[("T", "temperature"), ("limit", "limits")], outs=[("ok", "verdict")],
              source=S("solve_point", 'viol.append(("winding"'), group="limit"),
        _node("chk_magnet", "limit", "Magnet temperature",
              "T_magnet <= limit of the magnet card",
              ins=[("T", "temperature"), ("limit", "limits")], outs=[("ok", "verdict")],
              source=S("solve_point", 'viol.append(("magnet"'), group="limit"),
        _node("chk_demag", "limit", "Demagnetisation",
              "I <= demagnetising current at the magnet temperature",
              ins=[("I", "current"), ("limit", "limit")], outs=[("ok", "verdict")],
              source=S("solve_point", 'viol.append(("demag"'), group="limit"),
        _node("chk_controller", "limit", "Controller current",
              "I <= board continuous current; external ESC: battery current <= its bus rating",
              ins=[("I", "current"), ("I_batt", "current"), ("limit", "limit")], outs=[("ok", "verdict")],
              source=S("solve_point", 'viol.append(("controller"'), group="limit"),
        _node("chk_battery", "limit", "Battery current",
              "Battery current at the minimum pack voltage <= the pack's continuous current",
              ins=[("I_batt", "current"), ("pack", "pack")], outs=[("ok", "verdict")],
              source=S("solve_point", 'viol.append(("battery_current"'), group="limit"),
        _node("verdict", "compute", "Point verdict",
              "Every broken limit, worst first; voltage, current cap, loss data and runaway end the point earlier",
              ins=[("winding", "verdict"), ("magnet", "verdict"), ("demag", "verdict"),
                   ("controller", "verdict"), ("battery", "verdict")], outs=[("verdict", "verdict")],
              source=S("solve_point", "viol.sort("), group="limit"),
        _node("result", "output", "S1 rating",
              "Highest passing speed with its thrust, current, temperatures and the limiting cause",
              ins=[("rating", "s1_rating")], source=S("s1_rating", '"limit": limit'), group="output"),
    ]
    E = [
        _edge("model", "limits", "limits", "limits", "limits"),
        _edge("limits", "rpm_max", "rpm_search", "rpm_max", "limits", label="scan top"),
        _edge("model", "calibration", "slipstream", "calibration", "thermal_calibration"),
        _edge("slipstream", "factor", "propeller", "factor", "slipstream_factor"),
        _edge("conditions", "rho", "propeller", "rho", "air_density"),
        _edge("rpm_search", "rpm", "propeller", "rpm", "rpm"),
        _edge("rpm_search", "rpm", "torque_demand", "rpm", "rpm"),
        _edge("rpm_search", "rpm", "current", "rpm", "rpm"),
        _edge("rpm_search", "rpm", "voltage", "rpm", "rpm"),
        _edge("rpm_search", "rpm", "losses", "rpm", "rpm"),
        _edge("propeller", "torque", "torque_demand", "q_prop", "torque"),
        _edge("model", "mech", "torque_demand", "mech", "passport_grid"),
        _edge("propeller", "air_speed", "housing_film", "air_speed", "air_speed"),
        _edge("conditions", "ambient", "housing_film", "ambient", "temperature"),
        _edge("torque_demand", "torque_em", "current", "torque", "torque"),
        _edge("model", "grid", "current", "grid", "passport_grid"),
        _edge("model", "grid", "losses", "grid", "passport_grid"),
        _edge("drive", "drive", "voltage", "drive", "drive"),
        _edge("drive", "pack", "voltage", "pack", "pack"),
        _edge("drive", "drive", "losses", "drive", "drive"),
        _edge("current", "I", "voltage", "I", "current"),
        _edge("voltage", "I", "losses", "I", "current"),
        _edge("losses", "losses", "thermal", "losses", "loss_W"),
        _edge("housing_film", "h", "thermal", "h", "heat_transfer"),
        _edge("conditions", "ambient", "thermal", "ambient", "temperature"),
        _edge("model", "geometry", "thermal", "geometry", "thermal_geometry"),
        _edge("model", "calibration", "thermal", "calibration", "thermal_calibration"),
        # the feedback of the fixed point: the temperatures change the flux, the voltage margin and R
        _edge("thermal", "T_magnet", "current", "T_magnet", "temperature", feedback=True, label="flux k_psi(T_m)"),
        _edge("thermal", "T_magnet", "voltage", "T_magnet", "temperature", feedback=True, label="PM flux"),
        _edge("thermal", "T_winding", "voltage", "T_winding", "temperature", feedback=True, label="R(T_w)"),
        _edge("thermal", "T_winding", "losses", "T_winding", "temperature", feedback=True, label="R(T_w)"),
        # after convergence
        _edge("losses", "losses", "powers", "losses", "loss_W"),
        _edge("propeller", "shaft_power", "powers", "shaft_power", "power"),
        _edge("drive", "drive", "powers", "drive", "drive"),
        _edge("drive", "pack", "powers", "pack", "pack"),
        _edge("drive", "drive", "board_limit", "drive", "drive"),
        _edge("propeller", "air_speed", "board_limit", "air_speed", "air_speed"),
        _edge("conditions", "ambient", "board_limit", "ambient", "temperature"),
        _edge("thermal", "T_magnet", "demag_limit", "T_magnet", "temperature"),
        _edge("thermal", "T_winding", "chk_winding", "T", "temperature"),
        _edge("limits", "winding", "chk_winding", "limit", "limits"),
        _edge("thermal", "T_magnet", "chk_magnet", "T", "temperature"),
        _edge("limits", "magnet", "chk_magnet", "limit", "limits"),
        _edge("voltage", "I", "chk_demag", "I", "current"),
        _edge("demag_limit", "I_demag", "chk_demag", "limit", "limit"),
        _edge("voltage", "I", "chk_controller", "I", "current"),
        _edge("powers", "I_batt", "chk_controller", "I_batt", "current"),
        _edge("board_limit", "I_board", "chk_controller", "limit", "limit"),
        _edge("powers", "I_batt", "chk_battery", "I_batt", "current"),
        _edge("drive", "pack", "chk_battery", "pack", "pack"),
        _edge("chk_winding", "ok", "verdict", "winding", "verdict"),
        _edge("chk_magnet", "ok", "verdict", "magnet", "verdict"),
        _edge("chk_demag", "ok", "verdict", "demag", "verdict"),
        _edge("chk_controller", "ok", "verdict", "controller", "verdict"),
        _edge("chk_battery", "ok", "verdict", "battery", "verdict"),
        _edge("verdict", "verdict", "rpm_search", "verdict", "verdict", feedback=True, label="pass / fail + cause"),
        _edge("rpm_search", "rating", "result", "rating", "s1_rating"),
    ]
    # How the chain is drawn (the view reads these hints; the data above is untouched).  Row 0 is the main chain
    # speed search -> propeller load -> shaft torque -> current -> voltage -> losses -> thermal network -> limit
    # checks (a column in front of the verdict) -> point verdict -> rating; helper blocks sit above / below it.
    at = {"rpm_search": (1, 0), "propeller": (2, 0), "torque_demand": (3, 0), "housing_film": (3, -1.5),
          "current": (4, 0), "voltage": (5, 0), "losses": (6, 0), "thermal": (7, 0),
          "demag_limit": (8, -1), "board_limit": (8, 1), "powers": (8, 2),
          "chk_winding": (9, -2), "chk_magnet": (9, -1), "chk_demag": (9, 0), "chk_controller": (9, 1),
          "chk_battery": (9, 2), "verdict": (10, 0), "result": (11, 0)}
    context = {"conditions", "model", "limits", "drive", "slipstream"}      # parameter sources: chips, not wires
    minor = {"rpm_search.rpm->torque_demand.rpm": "rpm", "rpm_search.rpm->current.rpm": "rpm",
             "rpm_search.rpm->voltage.rpm": "rpm", "rpm_search.rpm->losses.rpm": "rpm",
             "propeller.shaft_power->powers.shaft_power": "shaft power",
             "propeller.air_speed->board_limit.air_speed": "air speed",
             "voltage.I->chk_demag.I": "converged current", "voltage.I->chk_controller.I": "converged current"}
    lane = {"rpm_search.rating->result.rating"}
    for n in N:
        if n["id"] in at:
            n["layout"] = {"col": at[n["id"]][0], "row": at[n["id"]][1]}
        n["context"] = n["id"] in context
    for e in E:
        if e["id"] in minor:
            e["minor"], e["label"] = True, minor[e["id"]]
        if e["id"] in lane:
            e["route"] = "lane"
    winding_c, _ = const("report.py", "PROJECT_INSULATION_C")
    cond = {"chk_winding": {"key": "winding", "params": {"limit_C": winding_c, "basis": "project_class"}},
            "chk_magnet": {"key": "magnet", "params": {}},
            "chk_demag": {"key": "demag", "params": {}},
            "chk_controller": {"key": "controller", "params": {}},
            "chk_battery": {"key": "battery", "params": {}}}
    for n in N:
        if n["id"] in cond:
            n["condition"] = cond[n["id"]]
    missing = (set(at) | context | set(cond)) - {n["id"] for n in N}
    stale = (set(minor) | lane) - {e["id"] for e in E}
    if missing or stale:
        raise LookupError(f"system graph layout hints name unknown nodes/edges: {sorted(missing | stale)}")
    tol_k, tol_l = const(_S1, "FIXED_POINT_TOL_K")
    max_it, it_l = const(_S1, "FIXED_POINT_MAX_IT")
    runaway, _ = const(_S1, "RUNAWAY_C")
    first_call, retry_call = call_args(_S1, "solve_point", "_fixed_point")[:2]
    damp0 = float(first_call[0])
    halving = damping_rule(_S1, "_fixed_point")
    states = state_values(_S1, "_fixed_point")
    n_scan = default_arg(_S1, "s1_rating", "n_points")
    tol_rpm = default_arg(_S1, "s1_rating", "tol_rpm")
    passes = for_ranges(_S1, "s1_rating")[0]
    fp_nodes = ["current", "voltage", "losses", "thermal"]
    fp_edges = [e["id"] for e in E if e["feedback"] and e["to"]["node"] in fp_nodes] + [
        "current.I->voltage.I", "voltage.I->losses.I", "losses.losses->thermal.losses"]
    exits = [{"id": "converged", "kind": "continue"}] + [
        {"id": st, "kind": "fail", **({"param": {"above_C": runaway}} if st == "runaway" else {})}
        for st in states if st != "converged"]
    loops = [
        {"id": "thermal_fixed_point", "kind": "fixed_point", "title": "Current - losses - temperature",
         "nodes": fp_nodes, "edges": fp_edges, "max_iterations": max_it, "tolerance": tol_k,
         "tolerance_unit": "K",
         "detail": {"start_damping": damp0, "damping_halved_when_residual_stalls": True, "min_damping": halving["min"],
                    "retry_if_not_converged": {"damping": retry_call[0], "max_iterations": retry_call[1]},
                    "runaway_above_C": runaway, "outcomes": states},
         "rule": {"iterates": "thermal_fixed_point",
                  "stop": {"kind": "max_delta", "quantity": "T", "value": tol_k, "unit": "K"},
                  "limit": {"max": max_it},
                  "damping": {"start": damp0, "factor": halving["factor"], "min": halving["min"]},
                  "fallback": {"damping": retry_call[0], "max": retry_call[1]},
                  "exits": exits},
         "source": S("_fixed_point"), "convergence": None},
        {"id": "speed_search", "kind": "search", "title": "Speed search",
         "nodes": [n["id"] for n in N if n["id"] not in ("conditions", "model", "limits", "drive", "slipstream", "result")],
         "edges": [], "max_iterations": None, "tolerance": tol_rpm, "tolerance_unit": "rpm",
         "detail": {"scan_points": n_scan, "refinement_passes": passes, "bisection": "every pass/fail edge to the tolerance",
                    "limit": "upper edge of the highest passing band; lower bound if the scan ends passing"},
         "rule": {"iterates": "speed_search",
                  "steps": {"scan_points": n_scan, "refinement_passes": passes, "tolerance": tol_rpm, "unit": "rpm"},
                  "stop": {"kind": "all_pass"}, "limit": None, "damping": None, "fallback": None,
                  "exits": [{"id": "limit_found", "kind": "continue"}, {"id": "lower_bound", "kind": "warn"}]},
         "source": S("s1_rating"), "convergence": None},
    ]
    for lp in loops[1:]:
        lp["edges"] = [e["id"] for e in E if e["from"]["node"] in lp["nodes"] and e["to"]["node"] in lp["nodes"]]
    if set(n["id"] for n in N) != set(_WORKFLOW_OWNERS):
        raise LookupError("propeller workflow module ownership map is incomplete or stale")
    for n in N:
        _attach_module(n, _WORKFLOW_OWNERS[n["id"]])
    doc = _doc("propeller_s1", "Propeller S1 rating", N, E, loops, [
        "Drawn from propeller_s1.solve_point and s1_rating; each node's hover gives function, file and line.",
        "The slipstream factor of a model comes from its thermal calibration (bench fit); only a model without one "
        "uses the propeller module's default 0.4.",
        "Controller losses enter the battery power only; they are not heat in the motor's thermal network."])
    return doc


# ---------------------------------------------------------------------------
# Status layer: read-only, from records that already exist
# ---------------------------------------------------------------------------

#: job kind (prefix) -> node of the modules view
_JOB_NODE = (("transient", "solver-em-transient"), ("thermal.coupled", "solver-em-thermal"),
             ("coupled", "solver-em-thermal"), ("thermal", "solver-thermal"),
             ("mechanical", "solver-mechanical"))
#: run-history kind -> node of the modules view
_HISTORY_NODE = {"thermal.field": "solver-thermal", "coupled.run": "solver-em-thermal",
                 "controller.solve": "controller-foc", "mechanical.rotor_stress": "solver-mechanical",
                 "mechanical.limit_speed": "solver-mechanical"}


def _matches(blob: Any, want: Dict[str, Optional[str]]) -> bool:
    """Every given filter value appears in the record's request (no filter = match all)."""
    flt = [v for v in want.values() if v]
    if not flt:
        return True
    try:
        text = json.dumps(blob, default=str, ensure_ascii=False)
    except Exception:                               # noqa: BLE001
        return False
    return all(v in text for v in flt)


def _job_status(want) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    try:
        from motor_ai_sim import jobs as _J
        recs = _J.queue().list_for_owner(_J.current_owner(), limit=100, is_admin=False)
    except Exception as exc:                        # noqa: BLE001 - no queue, no status
        log.debug("system graph: jobs unavailable: %s", exc)
        return out
    for r in recs:                                  # newest first
        node = next((n for pfx, n in _JOB_NODE if str(r.kind).startswith(pfx)), None)
        if node is None or node in out or not _matches(r.body, want):
            continue
        pub = r.public()
        state = {"queued": "running", "running": "running", "done": "done"}.get(str(r.state), "error")
        out[node] = {"state": state, "time_s": pub.get("elapsed_s") or None,
                     "finished_at": r.finished_at or None, "run_id": r.run_id, "source": f"job:{r.kind}",
                     "summary": (r.error or str(r.state))[:160]}
    return out


def _history_status(want) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    try:
        from motor_ai_sim import run_history as _RH
    except Exception:                               # noqa: BLE001
        return out
    for kind, node in _HISTORY_NODE.items():
        try:
            for e in _RH.history_for(kind).list(limit=20):
                if node in out or not _matches(e.get("params"), want):
                    continue
                out[node] = {"state": "cached", "time_s": e.get("elapsed_s"), "finished_at": e.get("computed_at"),
                             "source": f"run_history:{kind}", "summary": str(e.get("summary") or "")[:160]}
        except Exception as exc:                    # noqa: BLE001
            log.debug("system graph: run history %s unavailable: %s", kind, exc)
    return out


def _coupled_convergence(want) -> Optional[Dict[str, Any]]:
    """Iterations and final residual of the newest stored coupled run of this motor (read only: the history is not
    touched); None when there is none."""
    try:
        import pickle
        from motor_ai_sim import run_history as _RH
        h = _RH.history_for("coupled.run")
        for e in h.list(limit=20):
            if not _matches(e.get("params"), want):
                continue
            path = h._payload_path(str(e.get("key")))
            if not path.is_file():
                continue
            with open(path, "rb") as fh:
                cp = (pickle.load(fh) or {}).get("coupling") or {}
            if cp.get("iterations") is None:
                continue
            res = [v for v in (cp.get("residual_coil_K"), cp.get("residual_magnet_K")) if v is not None]
            return {"iterations": int(cp["iterations"]), "max_iterations": cp.get("max_iter"),
                    "converged": bool(cp.get("converged")), "residual": max(res) if res else None, "unit": "K",
                    "finished_at": e.get("computed_at"), "source": "run_history:coupled.run"}
    except Exception as exc:                        # noqa: BLE001
        log.debug("system graph: no coupled convergence: %s", exc)
    return None


def _s1_model_status(die: str, config: str) -> Dict[str, Dict[str, Any]]:
    try:
        from motor_ai_sim import propeller_s1 as S1
        m = S1.load_model(die, config)
    except Exception as exc:                        # noqa: BLE001 - no model for this machine
        return {"model": {"state": "unknown", "summary": str(exc)[:160]}}
    cal = m.get("thermal_calibration") or {}
    try:
        lim = S1.limits_of(m)
    except Exception:                               # noqa: BLE001 - a model without a magnet limit
        lim = {}
    return {"model": {
        "state": "cached", "source": "propeller_s1.load_model", "summary": f"{die} {config}",
        "values": {"schema": m.get("schema"), "R_phase_ohm": m.get("R_phase_ohm"),
                   "slipstream_factor": cal.get("slipstream_factor"),
                   "slipstream_factor_status": cal.get("slipstream_factor_status"),
                   "magnet_limit_C": (m.get("limits") or {}).get("magnet_C"),
                   "winding_limit_C": lim.get("winding_C"), "winding_basis": lim.get("winding_basis")}}}


def attach_status(doc: Dict[str, Any], die: Optional[str] = None, config: Optional[str] = None,
                  duty: Optional[str] = None, visible: bool = True) -> Dict[str, Any]:
    """Fill ``node['status']`` from existing records.  Never computes; no record = ``unknown``."""
    want = {"die": die, "config": config, "duty": duty}
    doc["status_context"] = {k: v for k, v in want.items() if v} or None
    found: Dict[str, Dict[str, Any]] = {}
    if doc["view"] == "modules":
        found.update(_history_status(want))
        found.update(_job_status(want))             # a job (running / finished / failed) is fresher than a stored result
    elif die and config:
        if visible:
            found.update(_s1_model_status(die, config))
        else:
            # a configuration the caller may not see answers like a missing model
            found.update({"model": {"state": "unknown",
                                    "summary": f"no propeller S1 model for {die} {config}"[:160]}})
    for n in doc["nodes"]:
        st = found.get(n["id"])
        n["status"] = st if st else {"state": "unknown"}
    mv = (found.get("model") or {}).get("values")
    if doc["view"] == "propeller_s1" and mv:                   # the limits of THIS motor into the checks' conditions
        for n in doc["nodes"]:
            c = n.get("condition")
            if n["id"] == "chk_winding" and mv.get("winding_limit_C") is not None:
                c["params"] = {"limit_C": mv["winding_limit_C"],
                               "basis": "project_class" if "project" in str(mv.get("winding_basis")) else "model"}
            if n["id"] == "chk_magnet" and mv.get("magnet_limit_C") is not None:
                c["params"] = {"limit_C": mv["magnet_limit_C"]}
    if doc["view"] == "modules":
        conv = _coupled_convergence(want)
        for lp in doc["loops"]:
            if lp["id"] == "em_thermal_orchestrator" and conv:
                lp["convergence"] = conv
    if doc["view"] == "propeller_s1" and mv:                   # what the model hands over, on the wires it travels
        vals = {"model.calibration->slipstream.calibration":
                    {"slipstream_factor": mv.get("slipstream_factor"), "status": mv.get("slipstream_factor_status")},
                "model.limits->limits.limits": {"magnet_limit_C": mv.get("magnet_limit_C")}}
        for e in doc["edges"]:
            v = vals.get(e["id"])
            if v and any(x is not None for x in v.values()):
                e["values"] = {k: x for k, x in v.items() if x is not None}
    return doc


def build(view: str = "modules", die: Optional[str] = None, config: Optional[str] = None,
          duty: Optional[str] = None, visible: bool = True) -> Dict[str, Any]:
    if view == "modules":
        doc = build_modules_graph()
    elif view == "propeller_s1":
        doc = build_propeller_s1_graph()
    else:
        raise ValueError(f"unknown view {view!r}; one of {VIEWS}")
    if die or config or duty:
        attach_status(doc, die, config, duty, visible=visible)
    return doc


# Stage 2: User-composed graphs, validation, topological sort, study execution and storage
from motor_ai_sim.system_graph_edit import (  # noqa: E402
    CycleRefusalError,
    TEMPLATE_PROPELLER_S1_NAME,
    WiringError,
    delete_user_graph,
    get_propeller_s1_template,
    graph_to_study_steps,
    list_user_graphs,
    load_user_graph,
    run_graph_study,
    save_user_graph,
    topological_sort,
    validate_graph_name,
    validate_graph_wiring,
    validate_wire,
)

