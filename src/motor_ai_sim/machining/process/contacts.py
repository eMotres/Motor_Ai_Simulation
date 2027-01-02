"""Conservative, time-aware checks for non-cutting tool assembly envelopes."""
from __future__ import annotations

import math
import time

import numpy as np


def _value(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _finite_positive(value):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def _finite_nonnegative(value):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _unit(vector):
    vector = np.asarray(vector, dtype=float)
    length = float(np.linalg.norm(vector))
    if vector.shape != (3,) or not math.isfinite(length) or length <= 1e-12:
        return None
    return vector / length


def _find_tool(operation, catalogue, motion):
    tool = motion.get("tool") if motion else None
    source = motion.get("source") if motion else None
    model = operation.get("tool") if isinstance(operation.get("tool"), dict) else {}
    dimensions = model.get("dimensions_mm") or {}
    ident = operation.get("catalogue_id") or operation.get("tool_catalogue_id")
    if ident is None and isinstance(source, dict):
        ident = source.get("catalogue_id")
    if ident is None and tool is not None:
        ident = _value(tool, "catalogue_id")
    row = next((item for item in (catalogue or {}).get("tools", [])
                if ident and item.get("id") == ident), {})
    def dim(catalogue_key, tool_key):
        return (_finite_positive(dimensions.get(tool_key)) or
                _finite_positive(row.get(catalogue_key)))
    diameter = dim("diameter_mm", "cutting_diameter")
    flute = dim("flute_length_mm", "cutting_length")
    shank = dim("shank_mm", "shank_diameter")
    stickout = (_finite_positive(operation.get("needed_stickout_mm")) or
                _finite_positive(dimensions.get("free_length")) or
                (_finite_positive(source.get("needed_stickout_mm")) if isinstance(source, dict) else None))
    neck = dim("neck_diameter_mm", "neck_diameter")
    reach = dim("reach_mm", "reach")
    components = []
    unknown = []
    if diameter and flute:
        # The flute is the cutting envelope and is checked against assumed
        # fixtures, but omitted from stock collisions because engagement is
        # intentional stock removal.
        components.append({"name": "cutter", "radius": diameter / 2.,
                           "start": 0., "end": flute, "checks_stock": False})
    else:
        unknown.append("cutter diameter/flute length")
    shank_start = max(flute or 0., reach or 0.) if neck and reach and reach > (flute or 0.) else flute
    if shank and flute and stickout and shank_start is not None and stickout > shank_start:
        components.append({"name": "shank", "radius": shank / 2.,
                           "start": shank_start, "end": stickout, "checks_stock": True,
                           "provenance": "selected tool dimensions/free length",
                           "assumed": bool(model.get("free_length_assumed"))})
    else:
        unknown.append("shank/stickout geometry")
    if neck and reach and flute and reach > flute:
        components.append({"name": "cutter_neck", "radius": neck / 2.,
                           "start": flute, "end": reach, "checks_stock": True})
    elif row.get("neck_diameter_mm") is None:
        unknown.append("cutter neck geometry")
    # Holder steps may come from the selected process-tool assembly, which is
    # explicit but may be assumed rather than maker-certified.
    steps = row.get("holder_steps")
    holder_step_source = "selected catalogue holder_steps"
    if not steps and tool is not None:
        candidate = _value(tool, "holder_steps")
        try:
            normalized = [(float(item[0]), float(item[1])) for item in candidate]
        except (TypeError, ValueError, IndexError, OverflowError):
            normalized = []
        # Cutter's own fallback is (16 mm, offset 0). Only accept a different
        # selected process-tool assembly contour; never turn that fallback
        # into physical evidence.
        if normalized and normalized != [(16., 0.)]:
            steps = normalized
            holder_step_source = "selected process-tool holder_steps (assumed assembly)"
    if steps and stickout:
        parsed = []
        for item in steps:
            try:
                dia, offset = float(item[0]), float(item[1])
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
            if math.isfinite(dia) and dia > 0 and math.isfinite(offset) and offset >= 0:
                parsed.append((dia / 2., stickout + offset))
        parsed.sort(key=lambda item: item[1])
        for index, (radius, start) in enumerate(parsed):
            end = parsed[index + 1][1] if index + 1 < len(parsed) else None
            if end is not None and end > start:
                components.append({"name": "holder", "radius": radius,
                                   "segment_index": index, "start": start, "end": end,
                                   "checks_stock": True,
                                   "provenance": holder_step_source,
                                   "assumed": holder_step_source.startswith("selected process-tool")})
        if parsed:
            unknown.append("terminal holder-step extent")
    else:
        unknown.append("holder axial geometry")

    assembly = model.get("assembly") or {}
    free_length = _finite_positive(dimensions.get("free_length")) or flute
    for name in ("collet", "nut"):
        part = assembly.get(name) or {}
        part_dims = part.get("dimensions_mm") or {}
        outer = _finite_positive(part_dims.get("outer_diameter"))
        length = _finite_positive(part_dims.get("length"))
        if outer and length and free_length:
            components.append({"name": name, "radius": outer / 2.,
                               "start": free_length, "end": free_length + length,
                               "checks_stock": True,
                               "provenance": ((part.get("source") or part.get("source_url") or
                                               ("assumed assembly dimensions" if part.get("assumed") else "selected assembly dimensions")) +
                                              "; axial placement at free length is assumed"),
                               "assumed": True, "placement_assumed": True})
        else:
            unknown.append(f"{name} dimensions/axial placement")
    holder = assembly.get("holder") or {}
    holder_dims = holder.get("dimensions_mm") or {}
    holder_dia = _finite_positive(holder_dims.get("outer_diameter"))
    holder_start = _finite_nonnegative(holder_dims.get("start_from_nut_mm"))
    holder_length = _finite_positive(holder.get("axial_extent_mm") or holder_dims.get("length"))
    if holder_dia and holder_start is not None and holder_length and free_length:
        components.append({"name": "holder", "radius": holder_dia / 2.,
                           "segment_index": 0, "start": free_length + holder_start,
                           "end": free_length + holder_start + holder_length,
                           "checks_stock": True, "provenance": holder.get("note"),
                           "assumed": bool(holder.get("assumed"))})
    else:
        unknown.append("holder axial extent")
    spindle = assembly.get("spindle_nose") or {}
    spindle_dims = spindle.get("dimensions_mm") or {}
    spindle_dia = _finite_positive(spindle_dims.get("outer_diameter"))
    spindle_start = _finite_nonnegative(spindle_dims.get("start_from_tool_tip_mm"))
    spindle_length = _finite_positive(spindle.get("axial_extent_mm") or spindle_dims.get("length"))
    if spindle_dia and spindle_start is not None and spindle_length:
        components.append({"name": "spindle_nose", "radius": spindle_dia / 2.,
                           "start": spindle_start, "end": spindle_start + spindle_length,
                           "checks_stock": True, "provenance": spindle.get("note"),
                           "assumed": bool(spindle.get("assumed"))})
    else:
        unknown.append("spindle nose axial extent")
    for index, component in enumerate(components):
        component["key"] = f"{component['name']}:{index}"
    return components, unknown, row


def _cylinder_offsets(axis, component, pitch):
    axis = _unit(axis)
    if axis is None:
        return np.empty((0, 3), dtype=float)
    helper = np.asarray([1., 0., 0.]) if abs(axis[0]) < .8 else np.asarray([0., 1., 0.])
    u = _unit(np.cross(axis, helper))
    v = _unit(np.cross(axis, u))
    radius = float(component["radius"])
    length = max(0., float(component["end"]) - float(component["start"]))
    axial_count = max(1, int(math.ceil(length / max(pitch, 1e-6))))
    angles = np.arange(16, dtype=float) * (2. * math.pi / 16.)
    radial = [(0., 0.)]
    for r in (.5 * radius, radius):
        radial.extend((r * math.cos(angle), r * math.sin(angle)) for angle in angles)
    offsets = np.asarray([axis * distance + u * x + v * y
                          for distance in np.linspace(component["start"], component["end"], axial_count + 1)
                          for x, y in radial], dtype=float)
    return offsets


def _component_bounds(center, axis, component):
    a = np.asarray(center, dtype=float) + axis * float(component["start"])
    b = np.asarray(center, dtype=float) + axis * float(component["end"])
    radial_extent = float(component["radius"]) * np.sqrt(np.maximum(0., 1. - axis * axis))
    return np.minimum(a, b) - radial_extent, np.maximum(a, b) + radial_extent


def _boxes_overlap(a, b):
    return bool(np.all(a[0] <= b[1]) and np.all(b[0] <= a[1]))


def _index_samples(points, origin, pitch, stock_initial, removed_at, tick, target=None):
    shape_zyx = np.asarray(stock_initial.shape, dtype=int)
    ijk = np.floor((points - origin) / pitch).astype(np.int64)
    valid = np.all((ijk >= 0) & (ijk < shape_zyx[::-1]), axis=1)
    if not np.any(valid):
        empty = np.zeros(len(points), bool)
        return empty, empty.copy()
    out = np.zeros(len(points), bool)
    target_out = np.zeros(len(points), bool)
    x, y, z = ijk[valid].T
    initial = np.asarray(stock_initial[z, y, x], dtype=bool)
    removed = np.asarray(removed_at[z, y, x], dtype=np.uint16)
    remaining = initial & ((removed == 65535) | (removed >= int(tick)))
    out[valid] = remaining
    if target is not None:
        target_out[valid] = remaining & np.asarray(target[z, y, x], dtype=bool)
    return out, target_out


def _path_poses(points, pitch):
    if not points:
        return
    parsed = []
    for point in points:
        try:
            xyz = np.asarray([point["x"], point["y"], point["z"]], dtype=float)
            tick = int(point.get("tick", 0))
        except (TypeError, ValueError, KeyError, OverflowError):
            continue
        if xyz.shape == (3,) and np.isfinite(xyz).all():
            parsed.append((xyz, tick))
    if not parsed:
        return
    yield parsed[0]
    for (a, ta), (b, tb) in zip(parsed, parsed[1:]):
        steps = max(1, int(math.ceil(float(np.linalg.norm(b - a)) / max(pitch, 1e-6))))
        for index in range(1, steps + 1):
            fraction = index / steps
            yield a + (b - a) * fraction, int(round(ta + (tb - ta) * fraction))


def _full_center_poses(motion):
    """Stream exact admitted checker centres and their removal-clock ticks."""
    if 'timed_path' in motion:
        path = motion['timed_path']
        frame = np.asarray(motion['grid'].frame)
        total = path['timing']['total_minutes']
        lo, span = motion['start_tick'], motion['tick_span']
        for segment, clock in zip(path['primitives'], path['timing']['records']):
            a, b = np.asarray(segment['start_mm']), np.asarray(segment['end_mm'])
            count = max(1, int(math.ceil(np.linalg.norm(b-a)/motion['grid'].pitch)))
            for index in range(count+1):
                fraction=index/count
                minute=clock['start_min']+fraction*(clock['end_min']-clock['start_min'])
                yield (a+fraction*(b-a))@frame, int(lo+min(span-1,math.ceil(minute/max(total,1e-12)*span)))
        return
    grid, tip = motion.get("grid"), np.asarray(motion.get("tip"), dtype=float)
    if grid is None or tip.ndim != 2 or not tip.size:
        return
    frame = np.asarray(_value(grid, "frame"), dtype=float)
    origin_xy = np.asarray(_value(grid, "origin"), dtype=float)
    pitch = float(_value(grid, "pitch"))
    top, bottom = float(_value(grid, "top")), float(_value(grid, "bottom"))
    start, span = int(motion.get("start_tick", 0)), int(motion.get("tick_span", 1))
    clock = motion.get("motion_clock")
    def timed(raw_tick):
        if not clock:
            return int(raw_tick)
        fraction = (raw_tick-start)/max(1, span)
        mapped = np.interp(fraction, [row[0] for row in clock],
                           [row[1] for row in clock])
        return int(min(start+span-1, math.ceil(start+mapped*span-1e-10)))
    order = np.asarray(motion.get("order"), dtype=np.int64)
    order_span = int(motion.get("order_span") or max(1, int(order.max()) + 1))
    step_down = motion.get("step_down")
    rows, cols = tip.shape
    yy, xx = np.indices(tip.shape)
    xy = np.stack((origin_xy[0] + xx * pitch, origin_xy[1] + yy * pitch), axis=-1)
    if step_down and float(step_down) > 0:
        ap = float(step_down)
        explicit = (motion.get('source') or {}).get('replay_rough_levels_mm')
        heights = (np.asarray(explicit, float) if explicit is not None else
                   top - np.arange(max(1, int(math.ceil((top-bottom+2.)/ap))))*ap)
        nlevels = len(heights)
        for level in range(nlevels):
            z = float(heights[level])
            valid = np.isfinite(tip) & (tip <= z + pitch * .5)
            for row, col in np.argwhere(valid):
                rank = level * order_span + int(order[row, col])
                denominator = max(1, nlevels * order_span)
                tick = start + max(1, min(span - 1,
                                          (rank*span+denominator-1)//denominator))
                local = np.asarray([xy[row, col, 0], xy[row, col, 1], z])
                yield local @ frame, timed(tick)
    else:
        for row, col in np.argwhere(np.isfinite(tip)):
            rank = int(order[row, col])
            denominator = max(1, order_span)
            tick = start + max(1, min(span - 1,
                                      (rank*span+denominator-1)//denominator))
            local = np.asarray([xy[row, col, 0], xy[row, col, 1], tip[row, col]])
            yield local @ frame, timed(tick)


def assembly_contacts(operations, route, catalogue, setups, stock_initial, removed_at,
                      origin, pitch, target=None, clamps=None, *, full_motion=None,
                      max_contacts=1000, max_poses=50000, time_budget_seconds=2.0):
    """Check timed non-cutting assembly envelopes against stock and clamps.

    ``operations`` and optional ``full_motion`` are route-aligned. Each full
    motion entry carries ``grid``, ``tip``, ``tool``, ``order``, ``order_span``,
    ``step_down``, ``start_tick`` and ``tick_span``. The serialized path is
    sampled with spacing no greater than ``pitch`` to include ramps and links.
    Missing assembly dimensions are reported as unknown coverage.
    """
    pitch = float(pitch)
    origin = np.asarray(origin, dtype=float)
    if not math.isfinite(pitch) or pitch <= 0 or origin.shape != (3,) or not np.isfinite(origin).all():
        raise ValueError("contacts need finite world origin and positive pitch")
    initial = np.asarray(stock_initial, dtype=bool)
    removed = np.asarray(removed_at, dtype=np.uint16)
    if initial.ndim != 3 or removed.shape != initial.shape:
        raise ValueError("stock and removal-time arrays must share a ZYX shape")
    if target is not None:
        target = np.asarray(target, dtype=bool)
        if target.shape != initial.shape:
            raise ValueError("target mask must share the stock ZYX shape")
    stock_bounds = (origin.copy(), origin + np.asarray(initial.shape[::-1], float) * pitch)
    route_operations = (route or {}).get("operations", []) if isinstance(route, dict) else route or []
    full_motion = full_motion or [None] * len(operations)
    clamps = clamps or []
    setup_lookup = {item.get("id"): item for item in (setups or []) if isinstance(item, dict)}
    collisions, coverage = [], []
    pose_budget = max(1, int(max_poses))
    for index, operation in enumerate(operations or []):
        source = route_operations[index] if index < len(route_operations) else {}
        motion = full_motion[index] if index < len(full_motion) else None
        tool_operation = dict(source or {})
        tool_operation.update(operation or {})
        components, unknown, catalogue_row = _find_tool(tool_operation, catalogue, motion)
        setup_id = (source or {}).get("setup") or (operation or {}).get("setup_id")
        setup = setup_lookup.get(setup_id, {})
        frame = np.asarray(_value(setup, "frame", np.eye(3)), dtype=float)
        if motion and motion.get("grid") is not None:
            frame = np.asarray(_value(motion["grid"], "frame"), dtype=float)
        axis = _unit(frame[2]) if frame.shape == (3, 3) else None
        if axis is None:
            unknown.append("setup tool axis")
            axis = np.asarray([0., 0., 1.])
        fixture_rows = [item for item in clamps if item.get("setup_id") == setup_id]
        fixture_boxes = []
        for clamp in fixture_rows:
            for solid in (clamp.get("solid") or {}).get("fixtures", []):
                bounds = np.asarray(solid.get("bbox_mm"), dtype=float)
                if bounds.shape == (2, 3) and np.isfinite(bounds).all() and np.all(bounds[1] > bounds[0]):
                    fixture_boxes.append((bounds, clamp))

        path = (operation or {}).get("path") or []
        pose_iterators = []
        display_iter = None if motion and 'timed_path' in motion else _path_poses(path, pitch)
        if display_iter is not None:
            pose_iterators.append(display_iter)
        if motion:
            pose_iterators.append(_full_center_poses(motion))
        samples = 0
        checked_components = set()
        stock_hit = {}
        part_hit = {}
        fixture_hit = {}
        exhausted = False
        deadline = time.perf_counter() + max(0., float(time_budget_seconds))
        offsets_by_component = {component["key"]: _cylinder_offsets(axis, component, pitch)
                                for component in components}
        for pose_iter in pose_iterators:
            if pose_iter is None:
                continue
            for center, tick in pose_iter:
                samples += 1
                if samples > pose_budget or time.perf_counter() > deadline:
                    exhausted = True
                    break
                for component in components:
                    checked_components.add(component["name"])
                    component_key = component["key"]
                    component_bounds = _component_bounds(center, axis, component)
                    if component["checks_stock"] and _boxes_overlap(component_bounds, stock_bounds):
                        points = center[None, :] + offsets_by_component[component_key]
                        remains, target_remains = _index_samples(
                            points, origin, pitch, initial, removed, tick, target)
                        if np.any(target_remains):
                            target_index = int(np.flatnonzero(target_remains)[0])
                            part_hit.setdefault(component_key, (points[target_index].copy(), tick, component))
                        elif np.any(remains):
                            contact_index = int(np.flatnonzero(remains)[0])
                            stock_hit.setdefault(component_key, (points[contact_index].copy(), tick, component))
                    for bounds, clamp in fixture_boxes:
                        if not _boxes_overlap(component_bounds, bounds):
                            continue
                        points = center[None, :] + offsets_by_component[component_key]
                        inside = np.all((points >= bounds[0]) & (points <= bounds[1]), axis=1)
                        if np.any(inside):
                            key = (component_key, clamp.get("setup_id"), clamp.get("type"))
                            fixture_hit.setdefault(key, (points[np.flatnonzero(inside)[0]].copy(), tick,
                                                         clamp, component))
            if exhausted:
                break

        for _, (point, tick, component) in part_hit.items():
            if len(collisions) >= max_contacts:
                exhausted = True
                break
            collisions.append({"operation_id": (operation or {}).get("id"), "setup_id": setup_id,
                               "category": "part", "against": "part", "component": component["name"],
                               "component_segment": component.get("segment_index"),
                               "point_mm": [float(v) for v in point], "tick": int(tick),
                               "detail": "Non-cutting tool assembly envelope intersects retained target geometry.",
                               "provenance": component.get("provenance"),
                               "assumed_geometry": bool(component.get("assumed")),
                               "severity": "assembly in part", "color": "red"})
        for _, (point, tick, component) in stock_hit.items():
            if len(collisions) >= max_contacts:
                exhausted = True
                break
            collisions.append({"operation_id": (operation or {}).get("id"), "setup_id": setup_id,
                               "category": "stock", "against": "stock", "component": component["name"],
                               "component_segment": component.get("segment_index"),
                               "point_mm": [float(v) for v in point], "tick": int(tick),
                               "detail": "Non-cutting tool assembly envelope intersects stock remaining at this route tick.",
                               "provenance": component.get("provenance"),
                               "assumed_geometry": bool(component.get("assumed")),
                               "severity": "assembly in stock", "color": "red"})
        for (_, _, _), (point, tick, clamp, component) in fixture_hit.items():
            if len(collisions) >= max_contacts:
                exhausted = True
                break
            collisions.append({"operation_id": (operation or {}).get("id"), "setup_id": setup_id,
                               "category": "clamp", "against": "clamp", "component": component["name"],
                               "component_segment": component.get("segment_index"),
                               "point_mm": [float(v) for v in point], "tick": int(tick),
                               "detail": "Tool assembly sample intersects an assumed fixture AABB; check clamp geometry.",
                               "provenance": component.get("provenance"),
                               "assumed_geometry": bool(component.get("assumed")),
                               "severity": "possible fixture contact", "color": "yellow",
                               "fixture_type": clamp.get("type"), "assumed_fixture": True})
        coverage.append({"operation_id": (operation or {}).get("id"),
                         "sampled_poses": min(samples, pose_budget),
                         "components_checked": sorted(checked_components),
                         "unknown_components": sorted(set(unknown)),
                         "complete": not exhausted and bool(samples),
                         "status": "sampled" if samples and not exhausted else
                                   ("truncated" if exhausted else "unsupported")})
    return {"collisions": collisions[:max_contacts], "coverage": coverage}
