"""Geometric machining screen and complete one-part route.

Numerical and CAD dependencies load only when the isolated worker runs a job.
The file-reading API can import this module without FreeCAD, NumPy or SciPy.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ENGINE_VERSION = "machining-engine-5.2"


def build_candidate(step, output, rates, config=None, name=None, design_features=None):
    """Analyse one STEP solid and write its self-contained part and GLB files."""
    import numpy as np
    from .checker.freecad_adapter import load_step, export_geometry
    from .checker.check import analyse, write_result
    from .checker.kernel import Cutter
    from .planner.assemble import build_part, atomic
    from .storage import public_part

    step, output = Path(step), Path(output)
    if output.exists():
        raise ValueError("Candidate output must be a fresh directory")
    output.mkdir(parents=True)
    model, triangles, face_ids = load_step(step)
    if name:
        model["name"] = name
    model["design_features"] = list(design_features or [])
    cfg = config or {}
    from .catalogue import seed, select_cutters, digest
    catalogue = cfg.get("catalogue") or seed()
    cutters = select_cutters(catalogue, cfg.get("material", "6061"))
    result, setups, samples = analyse(
        model, triangles, face_ids, output, cutters=cutters,
        allowed=cfg.get("allowed_setups"), material=cfg.get("material", "6061"),
        pitch=cfg.get("pitch_mm", .05), stock_allowance=cfg.get("stock_allowance_mm", 1.),
        stock_bbox=cfg.get("stock_bbox_mm"), drills=cfg.get("drills_mm"),
        taps=[], allow_turning=False, catalogue=catalogue)
    write_result(result, setups, samples, output)
    np.savez_compressed(output/'tool_reach.npz',**{
        f'{si}_{ti}':mask for si,setup in enumerate(setups) for ti,mask in setup.get('tool_reach',{}).items()})
    export_geometry(output, model, triangles, face_ids)
    np.savez_compressed(output / "witnesses.npz", **dict(zip(
        ["points", "normals", "faces", "areas", "cutter", "setup"], samples)))
    meta = {k: result[k] for k in ("input_sha256", "engine_source_sha256", "config_sha256")}
    meta["witnesses_sha256"] = hashlib.sha256((output / "witnesses.npz").read_bytes()).hexdigest()
    atomic(output / "witnesses_meta.json", json.dumps(meta).encode())
    rates_data = json.loads(Path(rates).read_text(encoding="utf-8")) if isinstance(rates, (str, Path)) else dict(rates)
    material = str(cfg.get("material", "6061"))
    profiles = rates_data.get("material_profiles", {})
    from .catalogue import material_group
    family = material_group(material)
    if not family or family not in profiles:
        raise ValueError(f"No declared machining rate profile for material: {material}")
    rates_data.update(profiles[family])
    rates_data["material"] = material
    rates_data["machine"] = catalogue["machine"]
    rates_data["catalogue_only"] = True
    rate_path = output / "rates.snapshot.json"
    rate_path.write_text(json.dumps(rates_data, sort_keys=True), encoding="utf-8")
    part = build_part(output, output, rate_path, replay_setups=setups)
    _plain_verdict(part)
    part["engine_version"] = ENGINE_VERSION
    part["catalogue_sha256"] = digest(catalogue)
    part["machine"] = catalogue["machine"]
    part["resolution"] = result["resolution"]
    part["tool_notes"] = result.get("tool_notes", [])
    part["setup_notes"] = result.get("setup_notes", [])
    # Optional replay is computed in the existing isolated part worker.
    try:
        from .process import build_process, write_process
        from .process.artifact import describe_artifact
        if any(route.get('feasible') and any(op.get('type') in ('roughing','milling') or str(op.get('type','')).startswith('turning')
               for op in route.get('operations',[])) for route in part.get('machine_routes',[])):
            from .planner.path_routes import retime_frontiers
            reference={}
            path_cache=retime_frontiers(part, lambda trial: build_process(trial, result, setups, model,
                catalogue, rates_data, triangles=triangles), rates_data,reference_cache=reference)
        if cfg.get('defer_process'):
            replay_setups = []
            for index, setup in enumerate(setups):
                grid = setup.get('grid')
                if grid is None:
                    continue
                filename = f'replay_setup_{index}.npy'
                np.save(output / filename, np.asarray(grid.height), allow_pickle=False)
                replay_setups.append({'id': setup.get('id'), 'frame': np.asarray(grid.frame).tolist(),
                                      'direction': (np.asarray(setup['direction']).tolist()
                                                    if setup.get('direction') is not None else None),
                                      'origin_mm': np.asarray(grid.origin).tolist(),
                                      'pitch_mm': float(grid.pitch), 'top_mm': float(grid.top),
                                      'bottom_mm': float(grid.bottom), 'height_file': filename})
            atomic(output / 'replay_setups.json', json.dumps(replay_setups, allow_nan=False).encode())
            part['process'] = {'available': False,
                               'reason': 'Model-level selected route is pending; replay will be built after selection.'}
        else:
            part['_strategy_reference_cache']=locals().get('reference',{})
            part['_strategy_path_cache']=locals().get('path_cache',{})
            try:
                replay = build_process(part, result, setups, model, catalogue, rates_data,
                                       triangles=triangles)
            finally:
                part.pop('_strategy_reference_cache',None)
                part.pop('_strategy_path_cache',None)
            write_process(output / "process.json", replay)
            part["process"] = describe_artifact(output)
            part["process"]["route_id"] = replay.get("route_id")
    except Exception as error:
        # A visualization failure must not invalidate the machining check.
        part["process"] = {"available": False, "reason": str(error)[:500]}
    atomic(output / "part.json", json.dumps(part, separators=(",", ":"), allow_nan=False).encode())
    atomic(output / "public.part.json", json.dumps(public_part(part, False), separators=(",", ":"), allow_nan=False).encode())
    return part


def _plain_verdict(part: dict) -> None:
    issues = [i for i in part.get("issues", []) if i.get("length_mm",1)>=.05]
    selected = next((v for v in part.get("stock_variants", []) if v.get("selected")), {})
    turned = set(selected.get("stock", {}).get("turned_faces", []))
    # A coaxial cone/torus is cut with a turning or chamfer tool. It cannot
    # justify an end-mill warning merely because a witness landed on it.
    issues = [i for i in issues if not (i.get("kind") == "sharp_concave_edge"
              and i.get("faces") and set(i["faces"]).issubset(turned))]
    part["issues"] = issues
    for region in part.get("regions", []):
        if region.get("small_cutter") and set(region.get("faces", [])).issubset(turned):
            region["small_cutter"] = False
    small = [r for r in part.get("regions", []) if r.get("small_cutter")]
    requirements=part.get("tool_requirements",[])
    from .small_tools import small_cutter_explanations
    part['small_cutter_explanations']=small_cutter_explanations(part)
    hard = [i for i in issues if i.get("severity") in {"refuse", "blocked", "owner_restriction"}]
    warnings = [i for i in issues if i not in hard and i.get("severity") not in {"info", "note"}]
    def places(rows):
        return len({i.get("place_id") or (f"issue_{i['id']}" if i.get('id') is not None
                    else f"unidentified_{index}") for index,i in enumerate(rows)})
    if hard:
        n = places(hard)
        part["verdict"] = f"Cannot be made: {n} {'place' if n==1 else 'places'}"
    elif warnings:
        n = places(warnings)
        part["verdict"] = f"Look here: {n} {'place' if n==1 else 'places'}"
    elif part.get("gear_scope"):
        part["verdict"] = "Gear: teeth are cut on a gear machine, not checked here"
    elif small or requirements:
        names = {r.get("cutter") for r in small}
        diameters = [float(t["diameter"]) for t in part.get("process_tools", []) if t.get("name") in names]
        diameters += [r["diameter_mm"] for r in requirements]
        part["verdict"] = f"Needs a small cutter: D{min(diameters):g}" if diameters else "Look here: 1 place"
    else:
        part["verdict"] = "Can be made"
