"""The mesh of a 3-D run without the run: the same generator with the same settings, a few seconds instead of minutes or hours.

What comes out is stored like a run without a solution (``run_format``), so the page reads mesh and winding of both in one way.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

import numpy as np

from .run_format import COIL, MESH, RUN, FormatError, RunWriter, write_json

#: in the head of a request, in place of a kind of solution
KIND = "mesh"
#: what decides the mesh; the rest of the settings belongs to the solution
SETTINGS = ("symmetry", "coil_model", "element_order", "h_gap_mm", "h_solid_mm", "h_end_mm", "h_stack_mm", "h_winding_mm", "n_thin", "layers_stack", "layers_end", "layers_air",
            "air_radial", "air_axial")


def steps_of(settings: Mapping[str, Any]) -> int:
    """A run that turns the rotor has a mesh that can be turned: its divisions in the gap follow the number of rotor angles."""
    return int(settings["n_angles"]) if settings.get("solve_type") == "period" else 0


def name_of(plan: Mapping[str, Any], motor_file: str) -> str:
    """The same motor with the same mesh settings has the same name, and with it the same stored mesh."""
    s = plan["settings"]
    said = {"motor": hashlib.sha256(motor_file.encode("utf-8")).hexdigest(), "override": plan.get("override"), "materials": plan.get("materials"), "geometry": plan.get("geometry"),
            "who": [plan["inputs"].get("die"), plan["inputs"].get("config")], "steps": steps_of(s), "version": plan["capabilities"].get("version"), **{k: s.get(k) for k in SETTINGS}}
    return "m3d-" + hashlib.sha256(json.dumps(said, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:20]


def rows_over_the_gap(p2: np.ndarray, t2: np.ndarray, air: np.ndarray, radius: float, gap: float) -> Optional[int]:
    """Rows of elements one crosses at least on the way from the rotor to the stator: the shortest way along the edges of the elements in the gap.  ``air``: which
    triangles are air; lengths in one unit.  ``None`` when there is no way, so that nothing is told."""
    r = np.hypot(p2[0], p2[1])
    lo, hi, tol = radius - 0.5 * gap, radius + 0.5 * gap, 0.05 * gap
    t = t2[:, air & np.all((r[t2] > lo - tol) & (r[t2] < hi + tol), axis=0)]
    if not t.size:
        return None
    at, far = r <= lo + tol, r >= hi - tol
    here = np.zeros(r.size, bool)
    here[t.ravel()] = True
    reached = at & here
    for n in range(1, 60):
        grown = reached.copy()
        grown[t[:, reached[t].any(axis=0)].ravel()] = True
        if (grown & far & here).any():
            return n
        if (grown == reached).all():
            return None
        reached = grown
    return None


def build(spec: Mapping[str, Any], folder: Path) -> Dict[str, Any]:
    """Mesh, parts and winding of the request in ``folder``."""
    from . import engine as E
    if E._new() is None:
        raise E.NotDelivered("this version of the solver cannot build its mesh alone")
    from motor_ai_sim.simulation.static3d import engine as G
    began = time.perf_counter()
    out = RunWriter(folder, {**spec["head"], "inputs": spec["inputs"], "settings": spec["settings"], "geometry": spec["geometry"]})
    m = G._machine(spec, steps_of(spec["settings"]))
    try:
        G._describe(m, out)
        # a mesh to look at is shown also where a Final run would be refused for it: that is the moment to see it
        thin = G._thin_iron(m, {**spec, "head": {**spec["head"], "preset": KIND}}, out)
        G._Winding(m).describe(out)
        air = {r["id"] for r in out.doc["regions"] if r["kind"] == "air"}
        of, size = spec["head"]["machine"], out.doc["mesh"]
        size["gap_rows"] = rows_over_the_gap(np.asarray(m.space.p) * 1e3, np.asarray(m.space.t), np.isin(np.asarray(m.model.material)[0], list(air)), float(of["gap_radius_mm"]), float(of["gap_mm"]))
        size["thin_iron"] = thin
    finally:
        m.release()
    return finish(out, round(time.perf_counter() - began, 1))


def finish(out: RunWriter, seconds: float) -> Dict[str, Any]:
    if not out.cells:
        raise FormatError("there is no mesh")
    files = {n: {"bytes": (out.folder / n).stat().st_size} for n in (MESH, COIL) if (out.folder / n).is_file()}
    out.doc.update(status="done", finished_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), files=files, timing={"mesh_s": seconds})
    write_json(out.folder / RUN, out.doc)
    return out.doc
