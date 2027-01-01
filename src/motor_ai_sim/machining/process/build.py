"""Translate existing machining evidence into a compact animation manifest.

No NC code is generated. A route row is preserved as the source of ordering,
tool and time. Paths are only admitted when a caller supplies retained checker
height fields; otherwise the operation is visibly unsupported.
"""
from __future__ import annotations

import json
import hashlib
import math
import time
from pathlib import Path
from typing import Any


_ER_ENVELOPES = {
    # DIN 6499-B / ISO 15488 standard-series outer envelopes, mm.
    # Dimensions source: Diager Industrie catalogue, ER collet table, p. 52.
    "ER20": (21.0, 31.5),
    "ER25": (26.0, 34.0),
    "ER32": (33.0, 40.0),
}
_ER_SOURCE = "DIN 6499-B / ISO 15488; Diager Industrie 2024 catalogue, p. 52"
_ER_SOURCE_URL = "https://www.diager-industrie.com/contenu/uploads/2024/07/WEB-ENG-CATALOGUE-DIAGER-INDUSTRIE-2024_compressed.pdf#page=52"


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _first_value(*values: Any) -> Any:
    return next((value for value in values if value is not None), None)


def _route(part: dict) -> tuple[list[dict], str | None]:
    """Use exactly the already-selected route and report its source."""
    selected = part.get("selected_machine_route")
    if isinstance(selected, dict):
        return list(selected.get("operations") or []), selected.get("id")
    routes = part.get("machine_routes", part.get("routes"))
    if isinstance(routes, dict):
        candidates = routes.get("routes", routes.get("options", []))
    elif isinstance(routes, list):
        candidates = routes
    else:
        candidates = []
    chosen = next((r for r in candidates if r.get("id") == selected), None)
    if chosen is None:
        chosen = next((r for r in candidates if r.get("selected")), None)
    if chosen:
        return list(chosen.get("operations") or []), chosen.get("id")
    route = part.get("route")
    if isinstance(route, list):
        return route, None
    return [], None


def route_signature(part: dict) -> str:
    """Identity of the actual selected source rows, including model tool choice."""
    operations, route_id = _route(part)
    raw = json.dumps({'route_id': route_id, 'operations': operations},
                     sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _stage(operation: dict) -> str:
    value = _first_value(operation.get("stage"), operation.get("basis", {}).get("stage"))
    if value in ("rough", "finish", "other"):
        return value
    kind = str(operation.get("type", "")).lower()
    title = str(operation.get("title", "")).lower()
    if kind in {"roughing"} or "rough" in title or "bulk" in title:
        return "rough"
    if kind in {"milling", "turning", "boring", "threading", "drilling", "reaming"}:
        return "finish"
    return "other"


def _tool_record(operation: dict, part: dict, catalogue: dict) -> dict | None:
    basis = operation.get("basis", {})
    ident = operation.get("catalogue_id") or basis.get("catalogue_id")
    name = operation.get("tool") or basis.get("tool")
    process_rows = list(part.get("process_tools") or [])
    catalogue_rows = list(catalogue.get("tools") or [])
    def matches(row: dict) -> bool:
        return bool((ident and row.get("catalogue_id", row.get("id")) == ident)
                    or (not ident and name and row.get("name") == name))
    # Catalogue rows hold the full manufacturer dimensions; process rows may
    # carry the selected tool's resolved values. Merge rather than letting a
    # sparse process row hide dimensions present in its catalogue definition.
    matched = [row for row in catalogue_rows if matches(row)] + [row for row in process_rows if matches(row)]
    if not matched:
        return None
    combined = {}
    for row in matched:
        combined.update(row)
    return combined


def _tool(operation: dict, part: dict, catalogue: dict) -> dict:
    record = _tool_record(operation, part, catalogue) or {}
    basis = operation.get("basis", {})
    ident = operation.get("catalogue_id") or basis.get("catalogue_id") or record.get("catalogue_id") or record.get("id")
    name = operation.get("tool") or basis.get("tool") or record.get("name")
    checker_cutters = [r for r in (part.get("checker_cutters") or part.get("input", {}).get("cutters", []))
                       if (ident and r.get("catalogue_id") == ident) or (name and r.get("name") == name)]
    checker_cutter = max(checker_cutters, key=lambda row: _finite(row.get("stickout")) or 0, default={})
    source = record
    route_stickout = _first_value(operation.get("needed_stickout_mm"), basis.get("needed_stickout_mm"))
    checker_stickout = _finite(checker_cutter.get("stickout"))
    fields = {
        "cutting_diameter": _first_value(source.get("diameter_mm"), source.get("diameter")),
        "corner_radius": _first_value(source.get("corner_radius_mm"), source.get("corner_radius")),
        "cutting_length": _first_value(source.get("flute_length_mm"), source.get("flute_length")),
        "neck_diameter": _first_value(source.get("neck_diameter_mm"), source.get("neck_diameter")),
        "reach": _first_value(source.get("reach_mm"), source.get("reach"), source.get("flute_length_mm"), source.get("flute_length")),
        "shank_diameter": _first_value(source.get("shank_mm"), source.get("shank_diameter")),
        "total_length": _first_value(source.get("overall_length_mm"), source.get("overall_length")),
        # Prefer the route's actual chosen stickout; checker maximum is only a
        # fallback when an older route omitted the assembly used.
        "free_length": route_stickout if route_stickout is not None else checker_stickout,
        "flutes": source.get("teeth"),
    }
    fields = {k: _finite(v) if k != "flutes" else (int(v) if v is not None else None) for k, v in fields.items()}
    has_route_stickout = route_stickout is not None
    free_length_source = ("selected route needed_stickout_mm" if has_route_stickout
                          else "maximum checker stickout fallback" if checker_stickout is not None
                          else None)
    free_length_assumed = not has_route_stickout and checker_stickout is not None
    missing = [key for key, value in fields.items() if value is None]
    machine = catalogue.get("machine", {})
    er_size = operation.get("collet_size") or source.get("collet_size") or machine.get("collet_size")
    er_dims = _ER_ENVELOPES.get(er_size)
    shank = fields["shank_diameter"]
    collet_rows = [r for r in catalogue.get("tools", []) if r.get("kind") == "collet"
                   and r.get("enabled") is True
                   and r.get("collet_size") == er_size
                   and _finite(r.get("clamp_min_mm")) is not None
                   and _finite(r.get("clamp_max_mm")) is not None
                   and shank is not None
                   and r["clamp_min_mm"] <= shank <= r["clamp_max_mm"]]
    collet_row = min(collet_rows,
                     key=lambda r: (r["clamp_max_mm"] - r["clamp_min_mm"], r.get("id", "")),
                     default=None)
    if not collet_row:
        missing.append("collet.catalogue_match")
        er_dims = None
    if collet_row and collet_row.get("diameter_mm") is not None and collet_row.get("overall_length_mm") is not None:
        er_dims = (_finite(collet_row["diameter_mm"]), _finite(collet_row["overall_length_mm"]))
    collet = {
        "standard": "DIN 6499-B / ISO 15488",
        "source": _ER_SOURCE if er_dims else None,
        "source_url": _ER_SOURCE_URL if er_dims else None,
        "size": er_size,
        "dimensions_mm": ({"outer_diameter": er_dims[0], "length": er_dims[1]} if er_dims else None),
        "catalogue_id": collet_row.get("id") if collet_row else None,
        "maker": collet_row.get("maker") if collet_row else None,
        "article": collet_row.get("article") if collet_row else None,
        "assumed_fields": (["standard-series outer envelope; selected clamping row omits dimensions"]
                           if er_dims and (not collet_row or collet_row.get("diameter_mm") is None) else []),
    }
    nut = next((r for r in catalogue.get("tools", []) if r.get("id") == machine.get("nut_id")), {})
    slim = bool(_first_value(operation.get("needs_slim_nut"), basis.get("needs_slim_nut"), False))
    if slim:
        slim_diameter = next((step[0] for step in source.get("slim_holder_steps", []) if step[1] == 0), None)
        nut = next((r for r in catalogue.get("tools", []) if r.get("enabled")
                    and r.get("kind") == "nut" and r.get("collet_size") == er_size
                    and r.get("diameter_mm") == slim_diameter), {})
    nut_dims = {"outer_diameter": _finite(nut.get("diameter_mm")), "length": _finite(nut.get("overall_length_mm"))}
    for key, value in nut_dims.items():
        if value is None:
            missing.append("nut." + key)
    holder_dims = {"outer_diameter": _finite(machine.get("body_diameter_mm")),
                   "start_from_nut_mm": _finite(machine.get("body_start_mm"))}
    spindle = {"outer_diameter": _finite(machine.get("body_diameter_mm")),
               "start_from_tool_tip_mm": _finite(machine.get("body_start_mm"))}
    assembly = {
        "collet": collet,
        "nut": {"catalogue_id": nut.get("id"), "dimensions_mm": nut_dims,
                "thread": nut.get("thread"), "assumed": bool(machine.get("assumed", True)),
                "requires_alternative_holder": slim,
                "source_url": nut.get("source_url")},
        "holder": {"dimensions_mm": holder_dims,
                   "note": "Catalogue machine body envelope; no separate holder geometry is declared.",
                   "axial_extent_mm": None, "display_truncated": True, "assumed": True},
        "spindle_nose": {"dimensions_mm": spindle,
                         "axial_extent_mm": None, "display_truncated": True,
                         "note": machine.get("source"), "assumed": bool(machine.get("assumed", True))},
    }
    if record.get('kind') in {'turning_insert', 'boring_bar', 'thread_turning', 'grooving'}:
        import re
        note = record.get('dimension_note') or ''
        def noted(label):
            match = re.search(label + r"\s+([0-9.]+)\s*mm", note, re.I)
            return float(match.group(1)) if match else None
        assembly['insert'] = {'code': record.get('article'), 'source_url': record.get('source_url'),
                              'standard': 'ISO 1832 shape designation; dimensions from selected catalogue',
                              'dimensions_mm': {'inscribed_circle_mm': record.get('inscribed_circle_mm') or noted('inscribed circle'),
                                                'thickness_mm': record.get('thickness_mm') or noted('thickness'),
                                                'nose_radius_mm': record.get('corner_radius_mm')}}
    return {"catalogue_id": ident, "name": name, "dimensions_mm": fields,
            "free_length_source": free_length_source, "free_length_assumed": free_length_assumed,
            "assembly": assembly, "missing_dimensions": sorted(set(missing))}


def _frame_for(operation: dict, setups: list[dict]) -> tuple[int | None, list[list[float]] | None]:
    sid = operation.get("setup")
    setup = next((s for s in setups if s.get("id") == sid), None)
    if setup is None:
        setup = next((s for s in setups if s.get("index") == sid), None)
    if setup is None:
        return None, None
    frame = setup.get("frame")
    if frame is None:
        direction = setup.get("direction")
        if isinstance(direction, list) and len(direction) == 3:
            # World tool axis is recorded; orientation is insufficient for a full
            # transform, so keep the axis separately and do not invent roll.
            return setups.index(setup), None
    try:
        rows = [[float(v) for v in row] for row in frame]
        if len(rows) == 3 and all(len(row) == 3 and all(math.isfinite(v) for v in row) for row in rows):
            return setups.index(setup), rows
    except (TypeError, ValueError):
        pass
    return setups.index(setup), None


def _empty_stock() -> dict:
    return {"origin_mm": None, "shape": None, "pitch_mm": None,
            "encoding": "uint32le", "removed_at_base64": None,
            "valid": False, "reason": "A retained checker height map is required for path-sweep material replay."}


def build_process(part: dict, result: dict, setups: list[dict], model: dict,
                  catalogue: dict, rates: dict, *, triangles=None, pitch_mm: float | None = None) -> dict:
    """Build animation metadata from the already chosen route and tool evidence.

    Exact engine STEP triangles are used by the numerical producer only when
    live checker grids are also supplied. Without those grids this remains a
    metadata-only record, including for callers with display triangles.
    """
    started = time.perf_counter()
    route, route_id = _route(part)
    setup_rows = list(result.get("setups") or setups or [])
    # The fresh check may retain fewer setups than the selected source route.
    # Keep source frames for those operations; fields.py reconstructs their
    # checker raster from the same exact STEP triangles when needed.
    known_setup_ids = {row.get("id") for row in setup_rows}
    for row in part.get("setups") or []:
        if row.get("id") not in known_setup_ids:
            setup_rows.append(row)
            known_setup_ids.add(row.get("id"))
    operations = []
    global_index = 0
    for ordinal, source in enumerate(route):
        setup_index, frame = _frame_for(source, setup_rows)
        basis = source.get("basis", {})
        minutes = _finite(_first_value(source.get("cutting_min"), basis.get("cutting_min"), source.get("minutes")))
        total_minutes = _finite(_first_value(source.get("total_min"), basis.get("total_min")))
        op = {
            "id": source.get("id", f"op-{ordinal + 1}"),
            "index": ordinal,
            "name": source.get("title") or source.get("type") or f"Operation {ordinal + 1}",
            "stage": _stage(source),
            "kind": source.get("type", "other"),
            "setup_index": setup_index,
            "setup_id": source.get("setup"),
            "axis_world": next((s.get("direction") for s in setup_rows if s.get("id") == source.get("setup")), source.get("side_up")),
            "frame": frame,
            "path": [],
            "path_sample_start": global_index,
            "tool": _tool(source, part, catalogue),
            "feed_mm_min": _finite(_first_value(source.get("feed_mm_min"), basis.get("feed_mm_min"))),
            "tool_axis_convention": "local +Z points from cutter tip toward spindle",
            "cutting_minutes": minutes,
            "total_minutes": total_minutes,
            "unsupported_reason": "Checker height map and a sweep-derived path are not retained with this part result.",
        }
        operations.append(op)
    setup_output = []
    for index, setup in enumerate(setup_rows):
        setup_output.append({"index": index, "id": setup.get("id", f"S{index + 1}"),
                             "axis": setup.get("direction"), "frame": setup.get("frame"),
                             "stock_bbox_mm": result.get("input", {}).get("stock_bbox_mm") or model.get("stock_bbox_mm"),
                             "clamp_geometry_status": "unknown; no fixture solids were checked"})
    checker_verdict = part.get("verdict") or result.get("verdict")
    limits = ["No stored checker height fields are available, so no path or material removal is claimed.",
              "Fixture geometry is absent; holder and clamp collision safety is not certified.",
              "This is a visualization record, not an NC program."]
    has_live_grids = any(s.get("grid") is not None for s in setups)
    if has_live_grids:
        limits[0] = "Paths are calculated from the supplied setup height fields; discretisation is reported."
    if triangles is not None and not has_live_grids:
        limits.append("Supplied triangles are display-mesh evidence only; they are not labelled as the checker height map.")
    payload = {
        "schema_version": 1,
        "units": "mm",
        "is_nc_program": False,
        "route_id": route_id,
        "source_route_sha256": route_signature(part),
        "provenance": {"height_fields": "supplied_checker_grids" if has_live_grids else "missing",
                       "input_sha256": result.get("input_sha256", model.get("input_sha256"))},
        "resolution_mm": _finite(pitch_mm) or _finite(result.get("resolution", {}).get("reach_grid_mm")),
        "calculation": {"seconds": time.perf_counter() - started,
                        "volume_check": {"checker_mm3": _finite((result.get("remaining_material") or {}).get("volume_mm3")),
                                         "replay_mm3": None, "relative_difference_pct": None,
                                         "within_2_percent": None}},
        "operations": operations,
        "setups": setup_output,
        "stock": _empty_stock(),
        "collisions": [],
        "verdict": {"checker_verdict": checker_verdict,
                    "animation_collision_verdict": "unknown",
                    "agrees": None,
                    "coverage": "unverified",
                    "notes": ["No collision sweep was calculated because no executable path or complete fixture model is stored."]},
        "limits": limits,
    }
    # A numerical claim requires retained checker fields and exact geometry.
    # The old simulation module remains available only through its legacy API.
    populate_replay = None
    if has_live_grids and triangles is not None and len(triangles):
        from .fields import populate_replay
    if populate_replay is not None:
        updated = populate_replay(payload, part, result, setups, model, catalogue,
                                  rates, triangles=triangles, pitch_mm=pitch_mm)
        if updated is not None:
            payload = updated
    return payload


def write_process(path: str | Path, payload: dict) -> bytes:
    """Write stable, compact UTF-8 JSON and return the exact bytes written."""
    path = Path(path)
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(raw) >= 3_000_000:
        raise ValueError("process.json exceeds the 3 MB per-part limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(raw)
    temp.replace(path)
    return raw
