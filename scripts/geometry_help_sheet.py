#!/usr/bin/env python
"""Regenerate the static Geometry-tab Help pictures — TWO of them, tabbed in
the Help window: "Sector" (geometry_parameters.svg/.png) and "Radii"
(geometry_parameters_radii.svg/.png).

ONE pair of pictures, for every model — not a per-machine render.  The
Geometry tab's Help button opens them (static assets, no backend call), so
labels never carry a value: a number from whichever machine this script
happened to load would be wrong on every other model that shares the page
(owner's correction, 2026-09-20 — the original brief asked for a live
per-machine render; keep that as the still-available dev route
``GET /api/geometry/dimension_sheet``, but the button no longer opens it).

Run this whenever the geometry schema grows (a new parameter needs a legend
row) or the drawing needs a tweak:

    python scripts/geometry_help_sheet.py

Draws CIANO20 150_35 new / L35, an OPEN die that is committed in this
repository (the first pictures drew a machine that left it on 2026-10-19 with
the private data, so nobody could run this script from a checkout), and gives
it a retaining sleeve, with a gap that holds it, for the drawing (DRAWN_ONLY),
so the picture has a real leader for as much of the schema as possible. The
polygons are the real
``CadQueryMotor.get_2d_polygons()`` section for that machine, enlarged to one
sector (owner's addendum, 2026-09-20: the full ring was too small to letter);
only the printed labels are name-only.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

OUT_DIR = REPO_ROOT / "web" / "public" / "help"
DIE_PATH = REPO_ROOT / "config" / "dies" / "CIANO20 150_35 new" / "die.yaml"
DUTY_PATH = REPO_ROOT / "config" / "dies" / "CIANO20 150_35 new" / "L35.yaml"
#: for the drawing only: the machine itself has no sleeve and a gap of 0.5 mm
DRAWN_ONLY = {"air_gap": 1.8, "sleeve_thickness": 1.0}
CONFIG_PATH = REPO_ROOT / "config" / "motor_config.yaml"


def main() -> None:
    import yaml

    from motor_ai_sim.geometry.motor_geometry import MotorGeometryParams
    from motor_ai_sim.routes._validation import (
        RETIRED_GEOMETRY_KEYS, SCHEMA_DESCRIPTION_OVERRIDE, SCHEMA_FALLBACK)
    from motor_ai_sim.services.dimension_sheet import build_dimension_sheet

    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    schema = {k: dict(v) for k, v in (cfg.get("geometry_schema") or {}).items()}
    for k, v in SCHEMA_FALLBACK.items():
        schema.setdefault(k, dict(v))
    # as GET /api/geometry/schema serves it: the server's own wording, and no retired key
    for k, text in SCHEMA_DESCRIPTION_OVERRIDE.items():
        if k in schema:
            schema[k]["description"] = text
    for k in RETIRED_GEOMETRY_KEYS:
        schema.pop(k, None)
    groups_cfg = cfg.get("parameter_groups", {}) or {}
    groups = sorted(
        [{"id": gid, "label": meta.get("label", gid.title()), "order": meta.get("order", 99)}
         for gid, meta in groups_cfg.items()],
        key=lambda g: g["order"])

    die = yaml.safe_load(DIE_PATH.read_text(encoding="utf-8"))
    duty = yaml.safe_load(DUTY_PATH.read_text(encoding="utf-8"))
    full_geo = {**die["geometry"], **(duty.get("geometry_overrides") or {}), **DRAWN_ONLY}
    geo = MotorGeometryParams(full_geo, {}).to_dict()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    title = "Geometry parameters — one sector, enlarged (bore to sleeve)"

    svg = build_dimension_sheet(geo, schema, groups, fmt="svg", show_values=False,
                                 layout="sector", title=title)
    (OUT_DIR / "geometry_parameters.svg").write_bytes(svg)
    print(f"wrote {OUT_DIR / 'geometry_parameters.svg'} ({len(svg):,} bytes)")

    png = build_dimension_sheet(geo, schema, groups, fmt="png", show_values=False,
                                 layout="sector", title=title)
    (OUT_DIR / "geometry_parameters.png").write_bytes(png)
    print(f"wrote {OUT_DIR / 'geometry_parameters.png'} ({len(png):,} bytes)")

    missing = [k for k in schema if k.encode() not in svg]
    if missing:
        print(f"WARNING: {len(missing)} schema key(s) not found verbatim in the SVG text: "
              f"{missing}", file=sys.stderr)
    else:
        print(f"all {len(schema)} schema keys are present in the SVG text.")

    # Second Help-window tab: every diameter/radius on one big ring, plus a
    # magnified callout of the air-gap zone (owner, 2026-09-20 — the small
    # ring inset on the sector page was too small to letter the coarse
    # radii, and air_gap/magnet_up_gap/sleeve_thickness are illegible at the
    # sector's own scale).
    radii_title = "Geometry parameters — every diameter / radius"
    radii_svg = build_dimension_sheet(geo, schema, groups, fmt="svg", show_values=False,
                                       layout="radii", title=radii_title)
    (OUT_DIR / "geometry_parameters_radii.svg").write_bytes(radii_svg)
    print(f"wrote {OUT_DIR / 'geometry_parameters_radii.svg'} ({len(radii_svg):,} bytes)")

    radii_png = build_dimension_sheet(geo, schema, groups, fmt="png", show_values=False,
                                       layout="radii", title=radii_title)
    (OUT_DIR / "geometry_parameters_radii.png").write_bytes(radii_png)
    print(f"wrote {OUT_DIR / 'geometry_parameters_radii.png'} ({len(radii_png):,} bytes)")

    radii_keys = ("stator_diameter", "stator_inner_radius", "rotor_outer_radius",
                  "rotor_inner_radius", "shaft_height", "air_gap", "magnet_up_gap",
                  "sleeve_thickness")
    radii_missing = [k for k in radii_keys if k.encode() not in radii_svg]
    if radii_missing:
        print(f"WARNING: {len(radii_missing)} radii key(s) not found verbatim in the "
              f"radii SVG text: {radii_missing}", file=sys.stderr)
    else:
        print(f"all {len(radii_keys)} radii-page keys are present in the radii SVG text.")


if __name__ == "__main__":
    main()
