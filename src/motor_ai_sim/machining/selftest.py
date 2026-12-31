"""Bounded machining engine smoke test and route invariants.

Run with FreeCAD Python and a single STEP solid. A synthetic cylindrical
shaft can be generated with ``--synthetic-shaft``; no model data is stored in
the repository. The output directory must be new.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from .engine import build_candidate
from .planner.stock_routes import design_number


def verify(part: dict, output: Path, expected_threads: bool = False) -> int:
    checks = 0
    assert (output / "scene.glb").stat().st_size <= 3_000_000
    checks += 1
    assert (output / "part.json").is_file()
    checks += 1
    assert part["verdict"] != "ready"
    checks += 1
    if expected_threads:
        assert part["selected_stock_variant"] == "round_turn_mill"
        assert any(o["type"] == "turning" and o["included"] for o in part["route"])
        checks += 1
    variants = part["stock_variants"]
    assert sum(bool(v["selected"]) for v in variants) == 1
    checks += 1
    for variant in variants:
        rows = variant["route"]
        nominal = sum(o["minutes"]["nominal"] for o in rows)
        assert math.isclose(nominal, variant["estimate"]["minutes"]["nominal"], abs_tol=1e-6)
        checks += 1
        cost = variant["estimate"]["owner_cost"]
        assert math.isclose(cost["material"]["nominal"] + cost["process"]["nominal"],
                            cost["total"]["nominal"], abs_tol=1e-6)
        checks += 1
        if expected_threads:
            assert any(o["type"] == "threading" and o["included"] and "M5" in o["title"] for o in rows)
            checks += 1
    assert design_number("8/2+3") == 7
    checks += 1
    return checks


def synthetic_shaft(path: Path) -> None:
    import FreeCAD as App
    import Part
    body = Part.makeCylinder(8, 24)
    neck = Part.makeCylinder(5, 6, App.Vector(0, 0, 24))
    body = body.fuse(neck).cut(Part.makeCylinder(2.1, 8, App.Vector(0, 0, 22))).removeSplitter()
    assert body.isValid() and len(body.Solids) == 1
    body.exportStep(str(path))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--step", type=Path)
    parser.add_argument("--synthetic-shaft", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--scratch", type=Path, help="New writable directory for generated input and result")
    args = parser.parse_args(argv)
    if not args.step and not args.synthetic_shaft:
        raise SystemExit("Specify --step or --synthetic-shaft")
    if args.synthetic_shaft and not args.scratch:
        raise SystemExit("--synthetic-shaft requires --scratch with a new writable directory")
    if args.scratch:
        args.scratch.mkdir(parents=True, exist_ok=False)
    step = args.step or args.scratch / "shaft.step"
    if args.synthetic_shaft:
        synthetic_shaft(step)
    output = args.output or (args.scratch / "candidate" if args.scratch else None)
    if output is None:
        raise SystemExit("--step requires --output or --scratch")
    rates = Path(__file__).with_name("default_rates.json")
    features = ([{"type": "solid.thread", "size": "M5", "depth_mm": 8, "faces": []}]
                if args.synthetic_shaft else [])
    part = build_candidate(step, output, rates,
                           name="synthetic shaft" if args.synthetic_shaft else step.stem,
                           design_features=features)
    checks = verify(part, output, expected_threads=args.synthetic_shaft)
    print(json.dumps({"passed": True, "checks": checks,
                      "verdict": part["verdict"],
                      "selected_stock_variant": part["selected_stock_variant"],
                      "glb_bytes": (output / "scene.glb").stat().st_size}))


if __name__ == "__main__":
    main()
