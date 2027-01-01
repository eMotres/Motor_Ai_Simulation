"""Recoverable, clearance-aware display paths from a safe cutter-tip map.

The returned ``order`` keeps every checker-grid cutter centre available to the
material sweep. ``path`` is a bounded display polyline; its companion
``path_spec`` and safe-tip map hash describe the deterministic raster
that produced it.
"""
from __future__ import annotations

import hashlib
import base64
import math
import zlib

import numpy as np
from scipy import ndimage as ndi


def _grid_values(grid):
    def get(name):
        return getattr(grid, name) if hasattr(grid, name) else grid[name]
    frame = np.asarray(get("frame"), dtype=float)
    origin = np.asarray(get("origin"), dtype=float)
    pitch = float(get("pitch"))
    top, bottom = float(get("top")), float(get("bottom"))
    if frame.shape != (3, 3) or origin.shape != (2,) or not np.isfinite(frame).all() or not np.isfinite(origin).all():
        raise ValueError("grid needs a finite 3x3 frame and XY origin")
    if not math.isfinite(pitch) or pitch <= 0 or not math.isfinite(top) or not math.isfinite(bottom) or bottom > top:
        raise ValueError("grid pitch and axial bounds must be finite and positive")
    return frame, origin, pitch, top, bottom


def _rate(source, key):
    value = source.get(key)
    if value is None:
        value = (source.get("basis") or {}).get(key)
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def _world(frame, x, y, z):
    return np.asarray([x, y, z], dtype=float) @ frame


def milling_path(tip, grid, source, *, start_tick, end_tick):
    """Create a safe, deterministic selected-route milling path.

    ``tip`` is a local-grid safe cutter-tip Z map: a pose may cut at a Z only
    when that Z is at or above the corresponding map value. Roughing traverses
    source ``ae_mm`` rows first and adds intervening rows as cleanup passes;
    source ``ap_mm`` levels descend top to bottom. Finishing traces map extrema
    and then the floor raster. Every row transition retracts and links above
    the stock envelope before its next approach.
    """
    # Persisted maps use float32; build the display from that same recovered
    # representation so its recipe reproduces the emitted path exactly.
    safe_tip = np.asarray(tip, dtype=np.float32).astype(float)
    if safe_tip.ndim != 2 or not safe_tip.size:
        raise ValueError("safe tip map must be a non-empty 2D array")
    frame, origin, pitch, top, bottom = _grid_values(grid)
    rows, cols = safe_tip.shape
    finite = np.isfinite(safe_tip)
    if not finite.any():
        raise ValueError("safe tip map has no admitted cutter centres")
    start_tick, end_tick = int(start_tick), int(end_tick)
    if start_tick < 0 or end_tick < start_tick:
        raise ValueError("operation tick interval is invalid")

    ae = _rate(source, "ae_mm") or pitch
    step_down = _rate(source, "ap_mm") if str(source.get("stage") or "").lower() == "rough" or str(source.get("type") or "").lower() == "roughing" else None
    row_stride = max(1, int(round(ae / pitch)))
    primary = list(range(0, rows, row_stride))
    primary_set = set(primary)
    visit_rows = primary + [row for row in range(rows) if row not in primary_set]
    row_rank = np.empty(rows, dtype=np.int32)
    row_rank[np.asarray(visit_rows, dtype=int)] = np.arange(rows, dtype=np.int32)
    cols_order = np.where(row_rank[:, None] % 2 == 0,
                          np.arange(cols)[None, :],
                          np.arange(cols - 1, -1, -1)[None, :])
    center_order = row_rank[:, None] * cols + cols_order
    order_span = int(rows * cols)

    finish_mode = step_down is None
    if finish_mode:
        # Two ordered paths preserve wall transitions before the floor raster.
        levels = np.asarray([0, 1], dtype=np.int32)
        nlevels_for_timing = 1
        sweep_levels = 1
        level_heights = None
    else:
        specified_levels = source.get('replay_rough_levels_mm')
        nlevels = max(1, int(math.ceil((top - bottom + 2.) / step_down)))
        levels = np.arange(nlevels, dtype=np.int32)
        nlevels_for_timing = nlevels
        sweep_levels = nlevels
        level_heights = (np.asarray(specified_levels, dtype=float)
                         if specified_levels is not None else top - levels.astype(float) * step_down)
        if specified_levels is not None:
            if level_heights.ndim != 1 or not len(level_heights) or not np.isfinite(level_heights).all():
                raise ValueError('Explicit rough levels must be a non-empty finite sequence')
            nlevels_for_timing = len(level_heights)
            sweep_levels = len(level_heights)
            levels = np.arange(len(level_heights), dtype=np.int32)
    nlevels = int(sweep_levels)
    safe_height = max(top, float(np.max(safe_tip[finite]))) + max(2. * pitch, 3.)
    tick_span = max(1, end_tick - start_tick)

    def tick(level, row, col):
        if finish_mode and int(level) == 1:
            rank = order_span // 2 + int(center_order[row, col])
        else:
            rank = int(order[row, col])
        event_rank = rank if finish_mode else level * order_span + rank
        event_span = order_span if finish_mode else nlevels_for_timing * order_span
        return int(start_tick + min(tick_span - 1,
                                    event_rank * tick_span // max(1, event_span)))

    # Keep one exact checker-centre rank per grid cell for the voxel removal
    # sweep, regardless of how sparsely the line is displayed.
    order = center_order.astype(np.int32)
    if finish_mode:
        finite_tip = np.where(finite, safe_tip, top + 1000.)
        local_range = ndi.maximum_filter(finite_tip, 3) - ndi.minimum_filter(finite_tip, 3)
        contour_centres_all = finite & (local_range > pitch * .5)
        order = np.where(contour_centres_all, center_order,
                         order_span + center_order).astype(np.int32)
        order_span *= 2

    # Keep the rendered polyline below 400 vertices per operation. The exact
    # generator inputs and full safe-tip map remain in path_spec, so this
    # display thinning does not discard the recoverable route geometry.
    max_display_levels = min(nlevels_for_timing, 6)
    if nlevels_for_timing <= max_display_levels:
        display_levels = levels
    else:
        display_levels = np.unique(np.linspace(0, nlevels_for_timing - 1,
                                               max_display_levels, dtype=np.int32))
    max_rows_per_level = min(rows, max(1, 380 // max(1, len(display_levels) * 30)))
    if rows > 1:
        max_rows_per_level = max(2, max_rows_per_level)
    if len(visit_rows) <= max_rows_per_level:
        display_rows = list(visit_rows)
    else:
        row_indices = np.unique(np.linspace(0, len(visit_rows) - 1,
                                            max_rows_per_level, dtype=np.int32))
        display_rows = [visit_rows[int(index)] for index in row_indices]

    points = []
    last_world = None

    def append(world, kind, value_tick, *, preserve=False):
        nonlocal last_world
        world = np.asarray(world, dtype=float)
        if last_world is not None and np.linalg.norm(world - last_world) <= 1e-10:
            return
        points.append({"x": round(float(world[0]), 6), "y": round(float(world[1]), 6),
                       "z": round(float(world[2]), 9), "kind": kind,
                       "tick": int(value_tick), "preserve": bool(preserve)})
        last_world = world

    # Checker centres are at origin + integer*pitch (same convention as the
    # milling sweep). The surrounding centre maximum bounds approach segments.
    def map_at(x, y):
        u = (x - origin[0]) / pitch
        v = (y - origin[1]) / pitch
        # Include the full neighbouring-cell envelope. The path interpolates
        # between sparse vertices, so a peak at either adjacent checker centre
        # must constrain the whole connecting segment.
        i0, j0 = int(math.floor(u)) - 1, int(math.floor(v)) - 1
        i1, j1 = int(math.ceil(u)) + 1, int(math.ceil(v)) + 1
        values = []
        for j in range(max(0, j0), min(rows, j1 + 1)):
            for i in range(max(0, i0), min(cols, i1 + 1)):
                if 0 <= i < cols and 0 <= j < rows and math.isfinite(float(safe_tip[j, i])):
                    values.append(float(safe_tip[j, i]))
        return max(values) if values else -math.inf

    for level in display_levels:
        cut_height = None if level_heights is None else float(level_heights[level])
        contour_pass = finish_mode and int(level) == 0
        if contour_pass:
            finite_tip = np.where(finite, safe_tip, top + 1000.)
            local_range = ndi.maximum_filter(finite_tip, 3) - ndi.minimum_filter(finite_tip, 3)
            contour_centres = finite & (local_range > pitch * .5)
        else:
            contour_centres = finite
        previous_row_end = None
        for row in display_rows:
            reverse = row_rank[row] % 2 == 1
            scan_cols = range(cols - 1, -1, -1) if reverse else range(cols)
            valid = contour_centres[row].copy()
            if cut_height is not None:
                valid &= safe_tip[row] <= cut_height + 1e-9
            indices = list(scan_cols)
            segments = []
            segment = []
            for col in indices:
                if valid[col]:
                    segment.append(col)
                elif segment:
                    segments.append(segment)
                    segment = []
            if segment:
                segments.append(segment)
            # At most two disconnected islands per row are drawn. The full
            # map and deterministic row spec preserve all islands for replay.
            segments = segments[:2]
            for segment in segments:
                first_col, last_col = segment[0], segment[-1]
                first_xyz = (origin[0] + first_col * pitch, origin[1] + row * pitch)
                first_z = float(safe_tip[row, first_col]) if cut_height is None else cut_height
                # Retract and traverse only at a height above the complete map.
                lead_sign = 1. if reverse else -1.
                lead_start_x = first_xyz[0] + lead_sign * max(3. * pitch, ae)
                if previous_row_end is not None:
                    prev = previous_row_end
                    append(_world(frame, prev[0], prev[1], safe_height), "rapid",
                           tick(int(level), row, first_col), preserve=True)
                    append(_world(frame, lead_start_x, first_xyz[1], safe_height), "rapid",
                           tick(int(level), row, first_col), preserve=True)
                else:
                    append(_world(frame, lead_start_x, first_xyz[1], safe_height), "rapid",
                           tick(int(level), row, first_col), preserve=True)
                # Approach from a safe height. Interpolate the descent and
                # clamp it above the neighbouring safe-tip envelope at every
                # sample, which makes the lead-in ramp robust around peaks.
                ramp_length = abs(first_xyz[0] - lead_start_x)
                ramp_samples = 3
                endpoint_envelope = map_at(first_xyz[0], first_xyz[1])
                first_z = max(first_z, endpoint_envelope)
                for fraction in np.linspace(0., 1., ramp_samples):
                    x = lead_start_x + (first_xyz[0] - lead_start_x) * float(fraction)
                    y = first_xyz[1]
                    # The target for a roughing lead-in is its current ap
                    # level, even when the map permits a much deeper finish
                    # cut at this XY centre. Descending to the raw map here
                    # would spuriously plunge through unmachined stock.
                    z = max(safe_height + (first_z-safe_height)*float(fraction), map_at(x, y))
                    append(_world(frame, x, y, z), "rapid" if fraction == 0. else "cut",
                           tick(int(level), row, first_col), preserve=True)
                # Finish the vertical approach at the exact checker centre;
                # this segment stays above that centre's safe-tip value.
                safe_first_z = max(endpoint_envelope, first_z)
                for fraction in np.linspace(0., 1., 2):
                    z = safe_first_z + (first_z-safe_first_z)*float(fraction)
                    append(_world(frame, first_xyz[0], first_xyz[1], z), "cut",
                           tick(int(level), row, first_col), preserve=True)
                # Constant-Z ap passes need only their endpoints. Finish
                # contours use a bounded per-block upper envelope so the
                # displayed interpolation never dips below an omitted map
                # ridge. Local Z extrema become block boundaries naturally.
                row_envelope = max(map_at(origin[0] + col * pitch, origin[1] + row * pitch)
                                   for col in segment)
                if cut_height is not None or len(segment) <= 2:
                    display_z = max(cut_height, row_envelope) if cut_height is not None else row_envelope
                    selected = [(segment[0], display_z), (segment[-1], display_z)]
                else:
                    blocks = min(4, len(segment))
                    edges = np.linspace(0, len(segment), blocks + 1, dtype=int)
                    slices = [segment[edges[i]:edges[i + 1]] for i in range(blocks)]
                    ceilings = [max(map_at(origin[0] + col * pitch, origin[1] + row * pitch)
                                    for col in block) for block in slices]
                    selected = []
                    for block_index in range(blocks):
                        block = slices[block_index]
                        if not block:
                            continue
                        neighbors = ceilings[max(0, block_index - 1):min(blocks, block_index + 2)]
                        ceiling = max(neighbors)
                        selected.extend(((block[0], ceiling), (block[-1], ceiling)))
                for pos, (col, z) in enumerate(selected):
                    x = origin[0] + col * pitch
                    y = origin[1] + row * pitch
                    append(_world(frame, x, y, z), "cut", tick(int(level), row, col),
                           preserve=(pos == 0 or pos == len(selected)-1))
                last_xyz = (origin[0] + last_col * pitch, origin[1] + row * pitch)
                last_z = float(safe_tip[row, last_col]) if cut_height is None else cut_height
                previous_row_end = (last_xyz[0], last_xyz[1], last_z, row, last_col)
        if previous_row_end is not None:
            # The last requested display row may contain no contour segment.
            # Anchor retract to the final segment actually emitted so finish
            # rank clocks cannot jump past the following floor pass.
            last_row, last_col = previous_row_end[3], previous_row_end[4]
            append(_world(frame, previous_row_end[0], previous_row_end[1], safe_height), "rapid",
                   tick(int(level), last_row, last_col),
                   preserve=True)

    raw = np.asarray(safe_tip, dtype="<f4").tobytes(order="C")
    tip_map = {"encoding": "zlib+float32le", "shape": [rows, cols],
               "sha256": hashlib.sha256(raw).hexdigest(),
               "origin_mm": origin.tolist(), "pitch_mm": pitch,
               "top_mm": top, "bottom_mm": bottom,
               "frame": frame.tolist(),
               "data_base64": base64.b64encode(zlib.compress(raw, 9)).decode("ascii"),
               "quantization": "safe-tip values stored as little-endian float32 for exact path regeneration",
               "source": "retained checker-derived safe-tip map; compressed bytes included"}
    path_spec = {
        "pattern": "source ae rows and full-grid cleanup; ap-level rough raster or detected map-transition passes followed by floor raster",
        "source_ae_mm": ae, "source_row_stride": row_stride,
        "primary_rows": primary, "cleanup_rows": [row for row in range(rows) if row not in primary_set],
        "step_down_mm": step_down, "level_count": nlevels,
        "rough_level_heights_mm": level_heights.tolist() if not finish_mode else None,
        "displayed_levels": [int(value) for value in display_levels],
        "displayed_rows": display_rows,
        "finish_pass_order": ["detected_map_transitions", "floor_raster"] if finish_mode else None,
        "display_segment_limit_per_row": 2,
        "display_vertex_limit": 400,
        "order_span": order_span, "safe_link_height_mm": safe_height,
        "approach": "sampled lead-in ramp clamped at/above surrounding checker-centre safe-tip maximum",
        "time_basis": "checker-centre rank clock shared with dense removal; display link and ramp timestamps are rank anchors",
        "regeneration": {"stage": "rough" if step_down is not None else "finish",
                         "ae_mm": ae, "ap_mm": step_down,
                         "rough_level_heights_mm": level_heights.tolist() if not finish_mode else None,
                         "start_tick": start_tick, "end_tick": end_tick},
        "tip_map": tip_map,
    }
    if finish_mode:
        full_centres = int(np.count_nonzero(finite) + np.count_nonzero(contour_centres_all))
    else:
        ordered_heights = np.sort(safe_tip[finite])
        full_centres = sum(int(np.searchsorted(ordered_heights, float(height) + pitch * .5,
                                               side="right")) for height in level_heights)
    if len(points) > 400:
        raise ValueError("Safe display path exceeded the 400-vertex per-operation bound")
    # Keep display timestamps on the same checker-centre rank clock used by
    # dense removal. Display thinning does not independently retime the path.
    path_spec["display_timing_proxy"] = (
        "checker-centre event ranks stretched across the source interval; not controller feed timing")
    return {"path": points, "order": order, "path_spec": path_spec,
            "full_path_centres": full_centres,
            "nlevels": nlevels, "step_down_mm": step_down,
            "order_span": order_span, "row_visit": visit_rows}
