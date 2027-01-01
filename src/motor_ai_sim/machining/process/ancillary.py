"""Geometry and source-linked paths for non-milling process animations.

Every fixture returned here is an explicit planning assumption. Hole paths use
only source thread axes and ranges; turning profiles use exact target triangles
when they are supplied by the caller.
"""
from __future__ import annotations

import math

import numpy as np


def _finite_box(value) -> np.ndarray | None:
    try:
        box = np.asarray(value, dtype=float)
    except (TypeError, ValueError):
        return None
    if box.shape == (2, 3) and np.isfinite(box).all() and np.all(box[1] > box[0]):
        return box
    return None


def _first_box(*values) -> np.ndarray | None:
    for value in values:
        candidate = _finite_box(value)
        if candidate is not None:
            return candidate
    return None


def _route(part: dict, route: dict | None = None) -> dict:
    if isinstance(route, dict):
        return route
    selected = part.get("selected_machine_route")
    if isinstance(selected, dict):
        return selected
    routes = part.get("machine_routes", part.get("routes", []))
    if isinstance(routes, dict):
        routes = routes.get("routes", routes.get("options", []))
    if not isinstance(routes, list):
        return {}
    return next((row for row in routes if row.get("id") == selected), None) or next(
        (row for row in routes if row.get("selected")), {})


def _unit(vector) -> np.ndarray | None:
    try:
        value = np.asarray(vector, dtype=float)
    except (TypeError, ValueError):
        return None
    norm = float(np.linalg.norm(value)) if value.shape == (3,) else 0.
    return value / norm if math.isfinite(norm) and norm > 1e-12 else None


def _corners(box: np.ndarray) -> np.ndarray:
    return np.asarray([[box[i, 0], box[j, 1], box[k, 2]]
                       for i in (0, 1) for j in (0, 1) for k in (0, 1)], float)


def stock_geometry(part: dict, result: dict, model: dict):
    """Return selected stock bounds, provenance, and a Z/Y/X occupancy mask.

    ``stock_mask(shape, pitch, origin=None)`` samples voxel centres. ``origin``
    is the world-space lower corner of the requested grid; omitting it uses the
    returned box's lower corner.
    """
    route = _route(part)
    variant_id = route.get("stock_variant") or part.get("selected_stock_variant")
    variants = part.get("stock_variants") or []
    variant = next((row for row in variants if row.get("id") == variant_id), None)
    if variant is None:
        variant = next((row for row in variants if row.get("selected")), {})
    stock = dict(variant.get("stock") or {})
    stock["variant_id"] = variant.get("id") or variant_id

    target_box = _first_box((part.get("geometry") or {}).get("bbox_mm"),
                            model.get("bbox_mm"),
                            result.get("input", {}).get("part_bbox_mm"))
    box = _first_box(stock.get("bbox_mm"), result.get("input", {}).get("stock_bbox_mm"),
                     model.get("stock_bbox_mm"))
    form = str(stock.get("form") or "").lower()
    is_round = form.startswith("round") or "diameter_mm" in stock
    axis = _unit(stock.get("axis") or [0., 0., 1.]) if is_round else None
    center = None
    if is_round:
        if axis is None:
            raise ValueError("Round stock has no finite axis")
        diameter = float(stock.get("diameter_mm") or 0.)
        length = float(stock.get("length_mm") or 0.)
        if not math.isfinite(diameter) or diameter <= 0 or not math.isfinite(length) or length <= 0:
            raise ValueError("Round stock needs positive diameter and length")
        axis_origin = np.asarray(stock.get("origin_mm") or (target_box.mean(axis=0) if target_box is not None
                                                              else box.mean(axis=0) if box is not None
                                                              else [0., 0., 0.]), float)
        if axis_origin.shape != (3,) or not np.isfinite(axis_origin).all():
            raise ValueError("Round stock axis origin is invalid")
        # The planner's origin is an axis-line reference, not necessarily the
        # centre of the stock segment. Centre the segment on the target's
        # projected axial extent while retaining the source axis line.
        if target_box is not None:
            projections = _corners(target_box) @ axis
            axial_center = float((projections.min() + projections.max()) / 2.)
        elif box is not None:
            projections = _corners(box) @ axis
            axial_center = float((projections.min() + projections.max()) / 2.)
        else:
            axial_center = float(axis_origin @ axis)
        center = axis_origin + (axial_center - float(axis_origin @ axis)) * axis
        half_axis = length * .5 * np.abs(axis)
        # A cylinder's axis-aligned radial extent on coordinate i is
        # r*sqrt(1-axis_i^2).
        radial = diameter * .5 * np.sqrt(np.maximum(0., 1. - axis * axis))
        box = np.asarray([center - half_axis - radial, center + half_axis + radial])
        stock["center_mm"] = center.tolist()
        stock["center_source"] = "target bounding-box axial midpoint; source axis line retained"
        stock["axis"] = axis.tolist()
    if box is None:
        box = target_box
    if box is None:
        raise ValueError("Selected stock has no finite bounding box")
    if not is_round:
        stock.setdefault("form", "rectangular billet")
        stock.setdefault("bbox_mm", box.tolist())

    def stock_mask(shape, pitch, origin=None):
        shape = tuple(int(value) for value in shape)
        if len(shape) != 3 or any(value < 0 for value in shape):
            raise ValueError("Stock mask shape must be a non-negative Z/Y/X triple")
        pitch_value = float(pitch)
        if not math.isfinite(pitch_value) or pitch_value <= 0:
            raise ValueError("Stock mask pitch must be positive")
        grid_origin = box[0] if origin is None else np.asarray(origin, dtype=float)
        if np.asarray(grid_origin).shape != (3,) or not np.isfinite(grid_origin).all():
            raise ValueError("Stock mask origin must be a finite XYZ vector")
        z = grid_origin[2] + (np.arange(shape[0]) + .5) * pitch_value
        y = grid_origin[1] + (np.arange(shape[1]) + .5) * pitch_value
        x = grid_origin[0] + (np.arange(shape[2]) + .5) * pitch_value
        if not is_round:
            return (((x >= box[0, 0]) & (x <= box[1, 0]))[None, None, :] &
                    ((y >= box[0, 1]) & (y <= box[1, 1]))[None, :, None] &
                    ((z >= box[0, 2]) & (z <= box[1, 2]))[:, None, None])
        output = np.zeros(shape, dtype=bool)
        radius_squared = (float(stock["diameter_mm"]) / 2.) ** 2
        dx = x[None, :] - center[0]
        dy = y[:, None] - center[1]
        for zi, zvalue in enumerate(z):
            dz = float(zvalue - center[2])
            axial = dx * axis[0] + dy * axis[1] + dz * axis[2]
            distance_squared = dx * dx + dy * dy + dz * dz - axial * axial
            output[zi] = ((distance_squared <= radius_squared) &
                          (np.abs(axial) <= float(stock["length_mm"]) / 2.))
        return output

    return box, stock, stock_mask


def _frame_for_setup(setup: dict, direction) -> np.ndarray:
    frame = setup.get("frame")
    try:
        value = np.asarray(frame, dtype=float)
        if value.shape == (3, 3) and np.isfinite(value).all():
            return value
    except (TypeError, ValueError):
        pass
    axis = _unit(setup.get("direction") or direction or [0., 0., 1.])
    if axis is None:
        return np.eye(3)
    seed = np.array([1., 0., 0.]) if abs(axis[0]) < .85 else np.array([0., 1., 0.])
    x_axis = _unit(np.cross(seed, axis))
    y_axis = _unit(np.cross(axis, x_axis))
    return np.vstack((x_axis, y_axis, axis))


def _world_aabb(local_box: np.ndarray, frame: np.ndarray) -> list[list[float]]:
    world = _corners(local_box) @ frame
    return [world.min(axis=0).tolist(), world.max(axis=0).tolist()]


def fixtures(part: dict, route: dict, setups: list[dict], box) -> list[dict]:
    """Build labelled assumed clamp solids, one record for each route setup."""
    route = _route(part, route)
    bounds = _finite_box(box)
    if bounds is None:
        return []
    operations = route.get("operations") or []
    setup_ids = list(dict.fromkeys(op.get("setup") for op in operations if op.get("setup")))
    setup_lookup = {row.get("id"): row for row in setups or []}
    stock_row = next((row for row in (part.get("stock_variants") or [])
                      if row.get("id") == (route.get("stock_variant") or part.get("selected_stock_variant"))), {})
    stock = stock_row.get("stock") or {}
    round_stock = str(stock.get("form") or "").lower().startswith("round")
    machine = str(route.get("machine") or route.get("id") or "").lower()
    output = []
    for setup_id in setup_ids:
        members = [op for op in operations if op.get("setup") == setup_id]
        direction = next((op.get("side_up") for op in members if op.get("side_up") is not None), None)
        setup = setup_lookup.get(setup_id, {})
        frame = _frame_for_setup(setup, direction)
        local = _corners(bounds) @ frame.T
        lo, hi = local.min(axis=0), local.max(axis=0)
        span = hi - lo
        assumed_plan = next((op.get("clamping") for op in members if op.get("clamping")), None)
        plan = str(assumed_plan or "").lower().replace("-", " ").replace("_", " ")
        if "soft jaw" in plan:
            fixture_type = "soft_jaws"
        elif "vice" in plan or "vise" in plan:
            fixture_type = "vice"
        elif "chuck" in plan:
            fixture_type = "chuck"
        elif "plate" in plan or "screw" in plan:
            fixture_type = "plate_screws"
        elif round_stock or "lathe" in machine:
            fixture_type = "chuck"
        else:
            fixture_type = "vice"
        if fixture_type == "chuck":
            diameter = max(float(stock.get("diameter_mm") or max(span[:2])), 1.)
            chuck_length = max(float(stock.get("chuck_length_mm") or min(12., span[2] * .35)), 2.)
            chuck_axis = _unit(stock.get("axis") or frame[2])
            if chuck_axis is None:
                chuck_axis = frame[2]
            center = bounds.mean(axis=0)
            grip_center = center - chuck_axis * (float(stock.get("length_mm") or span[2]) / 2. + chuck_length / 2. - 1.)
            radius = diameter * .625
            extent = radius * np.sqrt(np.maximum(0., 1. - chuck_axis * chuck_axis)) + chuck_length * .5 * np.abs(chuck_axis)
            chuck_box = [grip_center - extent, grip_center + extent]
            solid = {"fixtures": [{"kind": "box", "bbox_mm": [chuck_box[0].tolist(), chuck_box[1].tolist()],
                                   "shape_assumption": "cylindrical chuck envelope"}],
                     "meaning": "assumed chuck envelope behind one stock end; fixture contact not verified"}
        elif fixture_type == "plate_screws":
            plate_height = max(3., min(8., float(span[2]) * .2))
            plate_lo = np.array([lo[0] - 4., lo[1] - 4., lo[2] - plate_height])
            plate_hi = np.array([hi[0] + 4., hi[1] + 4., lo[2]])
            plate_bbox = _world_aabb(np.asarray([plate_lo, plate_hi]), frame)
            screw_boxes = []
            inset_x = max(2., float(span[0]) * .1)
            inset_y = max(2., float(span[1]) * .1)
            screw_size = 3.
            for x_sign in (-1., 1.):
                for y_sign in (-1., 1.):
                    x = lo[0] + inset_x if x_sign < 0 else hi[0] - inset_x
                    y = lo[1] + inset_y if y_sign < 0 else hi[1] - inset_y
                    screw = np.asarray([[x - screw_size / 2, y - screw_size / 2, lo[2] - plate_height],
                                        [x + screw_size / 2, y + screw_size / 2, lo[2]]])
                    screw_boxes.append(_world_aabb(screw, frame))
            solid = {"fixtures": [{"kind": "box", "bbox_mm": plate_bbox,
                                   "shape_assumption": "base plate"}] +
                                  [{"kind": "box", "bbox_mm": row,
                                    "shape_assumption": "screw head envelope"} for row in screw_boxes],
                     "meaning": "assumed base plate and screw envelopes; fixture contact not verified"}
        else:
            jaw_width = max(4., min(8., float(span[1]) * .15))
            jaw_height = max(3., min(8., float(span[2]) * .25))
            # Two simple jaw envelopes along setup-local Y. Their overlap with
            # stock is intentional contact geometry for an assumed clamp.
            jaw_boxes = []
            local_jaws = []
            for sign in (-1., 1.):
                jaw_lo = np.array([lo[0], lo[1] if sign < 0 else hi[1]-jaw_width,
                                   lo[2] - jaw_height * .5])
                jaw_hi = np.array([hi[0], lo[1]+jaw_width if sign < 0 else hi[1],
                                   lo[2] + jaw_height * .5])
                local_jaws.append([jaw_lo.tolist(), jaw_hi.tolist()])
                jaw_boxes.append(_world_aabb(np.asarray([jaw_lo, jaw_hi]), frame))
            solid = {"fixtures": [{"kind": "box", "bbox_mm": box_row,
                                   "local_bbox_mm": local_box,
                                   "shape_assumption": fixture_type}
                                  for local_box, box_row in zip(local_jaws, jaw_boxes)],
                     "meaning": "assumed jaw envelopes; fixture contact not verified"}
        output.append({"setup_id": setup_id, "type": fixture_type,
                       "assumed": True, "status": "assumed_clamp",
                       "label": "check clamp", "source": assumed_plan or "route setup; fixture geometry unspecified",
                       "frame": frame.tolist(), "solid": solid})
    return output


def _region_face_ids(part: dict, source: dict) -> set[int]:
    explicit = source.get("source_feature_id")
    explicit_many = source.get("source_feature_ids") or []
    wanted = set()
    for value in ([explicit] if explicit is not None else []) + list(explicit_many):
        try:
            wanted.add(int(value))
        except (TypeError, ValueError, OverflowError):
            continue
    if wanted:
        return wanted
    region_ids = set(source.get("regions") or [])
    face_ids: set[int] = set()
    for region in part.get("regions") or []:
        if region.get("id") in region_ids:
            for value in region.get("faces") or []:
                try:
                    face_ids.add(int(value))
                except (TypeError, ValueError):
                    pass
    return face_ids


def hole_paths(part: dict, source: dict, op: dict) -> list[dict]:
    """Return only thread/hole motions linked by source feature, tool and setup."""
    kind = str(source.get("type") or op.get("kind") or "").lower()
    role = "tap" if "thread" in kind else "drill"
    setup_id = source.get("setup") or op.get("setup_id")
    tool_data = op.get("tool") if isinstance(op.get("tool"), dict) else {}
    catalogue_id = source.get("catalogue_id") or tool_data.get("catalogue_id")
    source_faces = _region_face_ids(part, source)
    feature_id = source.get("source_feature_id")
    linked = []
    for thread in part.get("thread_tools") or []:
        try:
            thread_feature = int(thread.get("source_feature_id"))
        except (TypeError, ValueError, OverflowError):
            thread_feature = None
        if feature_id is not None:
            try:
                if thread_feature != int(feature_id):
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
        thread_faces = set()
        for value in thread.get("faces", []):
            try:
                thread_faces.add(int(value))
            except (TypeError, ValueError, OverflowError):
                continue
        if feature_id is None and source_faces and not source_faces.intersection(thread_faces):
            continue
        ownership = (thread.get("tools") or {}).get(role) or {}
        record = ownership.get("record") or {}
        owner_id = record.get("catalogue_id")
        if ownership and ownership.get("setup") != setup_id:
            continue
        if catalogue_id and owner_id != catalogue_id:
            continue
        # Without a feature/face link, tool+setup alone can select an unrelated
        # coaxial hole. Refuse that association rather than guessing by distance.
        if feature_id is None and not source_faces:
            continue
        if not ownership:
            # Some source rows retain the exact threaded-hole axis and faces
            # but omit the drill ownership when its catalogue tool is absent.
            # Allow a display-only path only when the source explicitly links
            # those faces, the thread designation is present, and its axis
            # agrees with the selected setup direction.
            if role != "drill" or catalogue_id or not thread.get("thread"):
                continue
            if not source_faces or not source_faces.intersection(thread_faces):
                continue
            source_axis = _unit(source.get("side_up") or op.get("axis_world"))
            thread_axis = _unit(thread.get("axis"))
            if source_axis is None or thread_axis is None or abs(float(np.dot(source_axis, thread_axis))) < .999:
                continue
            thread_setup = ((thread.get("tools") or {}).get("tap") or {}).get("setup")
            if thread_setup is not None and thread_setup != setup_id:
                continue
            record = {}
        linked.append((thread, ownership, record))

    path: list[dict] = []
    for thread, ownership, record in linked:
        axis = _unit(thread.get("axis"))
        try:
            origin = np.asarray(thread.get("origin_mm"), dtype=float)
            axial_range = thread.get("process_axial_range_mm") or thread.get("axial_range_mm")
            low, high = map(float, axial_range)
        except (TypeError, ValueError):
            continue
        if axis is None or origin.shape != (3,) or not np.isfinite(origin).all() or not (math.isfinite(low) and math.isfinite(high)):
            continue
        setup_axis = _unit(source.get("side_up") or op.get("axis_world") or [0., 0., 1.])
        direction = -1. if setup_axis is not None and float(np.dot(axis, setup_axis)) > 0 else 1.
        start, end = (high, low) if direction < 0 else (low, high)
        steps = max(2, int(math.ceil(abs(high - low) / .5)) + 1)
        clearance = origin + axis * (start - direction * 3.)
        base = {"source_feature_id": thread.get("source_feature_id"),
                "thread": thread.get("thread"), "tool_catalogue_id": record.get("catalogue_id"),
                "tool_name": record.get("name"), "tool_missing": not bool(record.get("catalogue_id")),
                "setup_id": setup_id,
                "missing_reason": "Source-linked hole geometry only; no selected drill catalogue geometry." if not record.get("catalogue_id") else None,
                "source_geometry": bool(not record.get("catalogue_id"))}
        path.append({**base, "x": float(clearance[0]), "y": float(clearance[1]),
                     "z": float(clearance[2]), "kind": "rapid"})
        for axial in np.linspace(start, end, steps):
            point = origin + axis * axial
            path.append({**base, "x": float(point[0]), "y": float(point[1]),
                         "z": float(point[2]), "kind": "cut"})
        path.append({**base, "x": float(clearance[0]), "y": float(clearance[1]),
                     "z": float(clearance[2]), "kind": "rapid"})
    return path


def _tool_provenance(part: dict, source: dict, op: dict) -> tuple[dict, bool, str | None]:
    tool = op.get("tool") if isinstance(op.get("tool"), dict) else {}
    ident = source.get("catalogue_id") or tool.get("catalogue_id")
    name = source.get("tool") or tool.get("name")
    rows = part.get("process_tools") or []
    record = next((row for row in rows if (ident and row.get("catalogue_id") == ident) or
                   (not ident and name and row.get("name") == name)), None)
    accepted = {"turning_insert", "boring_bar", "thread_turning", "grooving"}
    if record is None:
        return {"catalogue_id": ident, "name": name, "source": "selected route" if ident or name else "missing"}, True, "No matching selected turning tool record."
    provenance = {"catalogue_id": record.get("catalogue_id") or record.get("id"),
                  "name": record.get("name"), "kind": record.get("kind"),
                  "source": record.get("source") or "process_tools"}
    if str(record.get("kind") or "").lower() not in accepted:
        return provenance, True, "Selected record is not a declared turning cutter."
    return provenance, False, None


def turning_path(part: dict, result: dict, source: dict, op: dict) -> dict:
    """Create a revolved target profile path from exact triangles and route data."""
    provenance, tool_missing, reason = _tool_provenance(part, source, op)
    missing = []
    triangles = result.get("triangles")
    if triangles is None:
        triangles = result.get("target_triangles")
    turning = result.get("turning") or part.get("turning") or {}
    stock_axis = (part.get("stock") or {}).get("axis")
    axis = _unit(turning.get("axis") or source.get("side_up") or stock_axis)
    if axis is None:
        missing.append("Turning axis is unavailable.")
    tri = None
    try:
        tri = np.asarray(triangles, dtype=float)
        if tri.ndim != 3 or tri.shape[1:] != (3, 3) or not np.isfinite(tri).all():
            tri = None
    except (TypeError, ValueError):
        tri = None
    if tri is None:
        missing.append("Exact target triangles were not supplied.")
    if missing:
        return {"path": [], "tool_provenance": provenance, "tool_missing": tool_missing,
                "missing_reason": "; ".join(missing)}

    stock = part.get("stock") or {}
    axis_origin = (turning.get("axis_origin_mm") or source.get("axis_origin_mm") or
                   stock.get("axis_origin_mm") or stock.get("origin_mm"))
    if axis_origin is None:
        return {"path": [], "tool_provenance": provenance, "tool_missing": tool_missing,
                "missing_reason": "Turning axis origin is not present in the source geometry."}
    origin = np.asarray(axis_origin, dtype=float)
    if origin.shape != (3,) or not np.isfinite(origin).all():
        return {"path": [], "tool_provenance": provenance, "tool_missing": tool_missing,
                "missing_reason": "Turning axis origin is invalid."}
    pitch = float(result.get("resolution", {}).get("reach_grid_mm") or .2)
    if not math.isfinite(pitch) or pitch <= 0:
        pitch = .2
    relative = tri - origin
    axial_vertices = relative @ axis
    axial_min = float(axial_vertices.min())
    axial_max = float(axial_vertices.max())
    from .turning import slab_profile
    bin_centres, bin_maxima = slab_profile(relative, axial_vertices, axis, pitch)
    if not bin_centres:
        return {"path": [], "tool_provenance": provenance, "tool_missing": tool_missing,
                "missing_reason": "Exact target mesh has no axial profile intersections."}
    bin_centres = np.asarray(bin_centres, dtype=float)
    bin_maxima = np.asarray(bin_maxima, dtype=float)
    # Raise each sample to the maximum of its adjacent bins. Linear
    # interpolation between these overlapping maxima cannot fall below any
    # bin's conservative radius.
    profile = np.maximum(bin_maxima, np.maximum(np.r_[bin_maxima[0], bin_maxima[:-1]],
                                                np.r_[bin_maxima[1:], bin_maxima[-1]]))
    interior = (bin_centres > axial_min + 1e-10) & (bin_centres < axial_max - 1e-10)
    unique = np.r_[axial_min, bin_centres[interior], axial_max]
    profile = np.r_[bin_maxima[0], profile[interior], bin_maxima[-1]]
    external_unique, external_profile = unique.copy(), profile.copy()
    allowance = source.get("allowance_mm")
    if allowance is None:
        allowance = (source.get("basis") or {}).get("allowance_mm", 0.)
    try:
        allowance = float(allowance)
    except (TypeError, ValueError):
        allowance = 0.
    if not math.isfinite(allowance):
        allowance = 0.
    internal = bool(source.get("internal") or source.get("bore"))
    profile_axial_interval = [axial_min, axial_max]
    profile_source = "exact supplied target triangles"
    if internal:
        internal_profile = source.get("internal_profile") or (result.get("internal_turning") or {}).get("profile")
        if not isinstance(internal_profile, list) or not internal_profile:
            return {"path": [], "tool_provenance": provenance, "tool_missing": tool_missing,
                    "missing_reason": "Internal turning has no source-linked bore radius profile."}
        try:
            internal_axial = np.asarray([row["axial_mm"] for row in internal_profile], float)
            internal_radius = np.asarray([row["radius_mm"] for row in internal_profile], float)
            if internal_axial.ndim != 1 or internal_radius.shape != internal_axial.shape or not np.isfinite(internal_axial).all() or not np.isfinite(internal_radius).all():
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return {"path": [], "tool_provenance": provenance, "tool_missing": tool_missing,
                    "missing_reason": "Internal turning bore profile is malformed."}
        bore_seed = source.get("prebore_radius_mm") or (source.get("basis") or {}).get("prebore_radius_mm")
        if bore_seed is None or float(bore_seed) <= 0:
            return {"path": [], "tool_provenance": provenance, "tool_missing": tool_missing,
                    "missing_reason": "Internal turning requires a source-linked pre-bore radius for boring-bar entry."}
        unique = internal_axial
        profile = internal_radius
        allowance = -abs(allowance)
        profile_axial_interval = [float(internal_axial.min()), float(internal_axial.max())]
        profile_source = "source-linked internal bore radius profile"
    else:
        allowance = abs(allowance)
    signed_allowance = allowance
    radial_seed = np.array([1., 0., 0.]) if abs(axis[0]) < .85 else np.array([0., 1., 0.])
    radial_dir = _unit(radial_seed - np.dot(radial_seed, axis) * axis)
    path = []
    # Turning is performed from the free end toward the chuck.  A two-setup
    # route leaves the grip interval untouched in each setup; the second setup
    # is the same profile traversed in the opposite direction after flipping.
    setup_id = str(op.get("setup") or source.get("setup") or "").upper()
    diameter = float(stock.get("diameter_mm") or 0.)
    # Keep explicit chuck data from the original part when stock_geometry has
    # normalized a selected variant and dropped unrelated planning fields.
    original_stock = part.get("stock") or {}
    grip = stock.get("grip_length_mm", original_stock.get("grip_length_mm"))
    if grip is None:
        grip = stock.get("chuck_length_mm", original_stock.get("chuck_length_mm"))
    if grip is None:
        grip = max(10., diameter)
    length = axial_max - axial_min
    replay_pitch = float(source.get("replay_pitch_mm") or pitch)
    jaw_guard = replay_pitch*.5*float(np.abs(axis).sum())
    grip = min(max(0., float(grip)), max(0., length/2.-jaw_guard))
    if grip <= 0:
        return {"path": [], "missing_reason": "No axial length remains for a two-chucking split."}
    split = axial_min + grip
    if setup_id == "T1":
        lo, hi, reverse = split+jaw_guard, axial_max, True
        held_lo, held_hi = axial_min, split
    elif setup_id == "T2":
        lo, hi, reverse = axial_min, split+jaw_guard, False
        held_lo, held_hi = axial_max - grip, axial_max
    else:
        lo, hi, reverse = axial_min, axial_max, True
        held_lo, held_hi = axial_min, axial_min
    if internal:
        lo = max(lo, float(np.min(unique)))
        hi = min(hi, float(np.max(unique)))
        if lo >= hi:
            return {"path": [], "tool_provenance": provenance, "tool_missing": tool_missing,
                    "missing_reason": "Bore interval does not intersect this setup's exposed axial side."}
    order = np.argsort(unique)
    ordered_axial, ordered_radius = np.asarray(unique)[order], np.asarray(profile)[order]
    selected = [(float(lo), float(np.interp(lo, ordered_axial, ordered_radius)))]
    selected += [(float(a), float(r)) for a, r in zip(ordered_axial, ordered_radius) if lo < a < hi]
    selected.append((float(hi), float(np.interp(hi, ordered_axial, ordered_radius))))
    # The second chuck grips an already turned cylindrical band, preferably
    # the longest suitable band in the completed T1 side.
    held_radius = None
    if setup_id == "T2":
        bands = []
        band_start = None
        band_end = None
        band_radius = None
        grip_axial, grip_radius = (external_unique, external_profile) if internal else (ordered_axial, ordered_radius)
        for (a, r), (b, s) in zip(zip(grip_axial, grip_radius), zip(grip_axial[1:], grip_radius[1:])):
            flat = b > a and a >= split+2*jaw_guard-1e-9 and abs(s-r) < max(.02, pitch*.1)
            if flat and band_end is not None and abs(a-band_end) < 1e-9 and abs(r-band_radius) < max(.02, pitch*.1):
                band_end = b
            else:
                if band_start is not None:
                    bands.append((float(band_end-band_start), float(band_start), float(band_end), float(band_radius)))
                band_start, band_end, band_radius = (a, b, r) if flat else (None, None, None)
        if band_start is not None:
            bands.append((float(band_end-band_start), float(band_start), float(band_end), float(band_radius)))
        if bands:
            _, a, b, held_radius = max(bands)
            held_lo, held_hi = a, min(b, a+grip)
        else:
            return {"path": [], "missing_reason": "No finished cylindrical band is available for T2 chucking."}
    elif setup_id == "T1":
        held_radius = diameter / 2.
    if len(selected) >= 2:
        selected.sort(key=lambda row: row[0], reverse=reverse)
        path = []
        basis = source.get("basis") or {}
        ap_source = op.get("ap_mm") or source.get("ap_mm") or basis.get("ap_mm")
        try:
            ap = float(ap_source)
        except (TypeError, ValueError):
            ap = 0.
        stage_finish = str(op.get("stage") or source.get("stage") or source.get("type", "")).endswith("finish")
        if (not math.isfinite(ap) or ap <= 0) and not stage_finish:
            return {"path": [], "missing_reason": "Selected turning operation has no positive radial depth ap."}
        selected.sort(key=lambda row: row[0], reverse=reverse)
        stock_radius = diameter / 2.
        if internal:
            bore_start = float(source.get("prebore_radius_mm") or basis.get("prebore_radius_mm") or 0.)
            depth = max(0., max(r for _, r in selected)-abs(signed_allowance)-bore_start)
        else:
            depth = max(0., stock_radius-min(r for _, r in selected)-signed_allowance)
        rough_count = int(math.ceil(depth/ap - 1e-10)) if not stage_finish else 0
        passes = rough_count + (1 if stage_finish else 0)
        for pass_index in range(passes):
            final = pass_index == passes - 1 and stage_finish
            for axial_position, radius in selected:
                if internal:
                    cutting_radius = min(max(bore_start, radius-abs(signed_allowance)), bore_start+(pass_index+1)*ap) if not final else radius
                else:
                    cutting_radius = max(radius+signed_allowance, stock_radius-(pass_index+1)*ap) if not final else radius
                point = origin + axis * axial_position + radial_dir * max(0., cutting_radius)
                path.append({"x": float(point[0]), "y": float(point[1]), "z": float(point[2]),
                             "kind": "cut", "axial_mm": axial_position,
                             "target_radius_mm": float(cutting_radius), "finished_radius_mm": float(radius),
                             "allowance_mm": signed_allowance,
                             "pass_index": pass_index, "pass_kind": "finish" if final else "rough"})
            if pass_index < passes-1:
                end = path[-1]
                clearance = max(stock_radius, max(r for _, r in selected))+max(ap, 1.)
                if internal:
                    clearance = max(0., bore_start-ap)
                for kind, axial_position in (("retract", end["axial_mm"]), ("rapid", selected[0][0])):
                    point = origin + axis*axial_position + radial_dir*clearance
                    path.append({"x": float(point[0]), "y": float(point[1]), "z": float(point[2]),
                                 "kind": kind, "axial_mm": axial_position, "pass_index": pass_index})
    face_count, face_interval = 0, None
    if not internal and not stage_finish:
        from .turning_face import prepend_facing
        path, face_count, face_interval = prepend_facing(
            path, stock, axis, origin, radial_dir, [axial_min, axial_max], reverse, ap)
        passes += face_count
    return {"path": path, "face_pass_count": face_count, "face_allowance_interval_mm": face_interval,
            "tool_provenance": provenance, "tool_missing": tool_missing,
            "missing_reason": reason if tool_missing else None,
            "clearance_claim": "unverified_missing_tool_geometry" if tool_missing else "assembly_clearance_not_evaluated",
            "profile_pitch_mm": pitch,
            "profile_axial_interval_mm": profile_axial_interval,
            "profile_source": profile_source, "internal": internal,
            "axis": axis.tolist(), "axis_source": (
                "checker turning axis" if turning.get("axis") is not None else
                "source operation side_up" if source.get("side_up") is not None else
                "source round-stock axis"),
            "axis_origin_mm": origin.tolist(), "feed_direction": "free_end_to_chuck",
            "grip_length_mm": held_hi-held_lo, "grip_axial_interval_mm": [held_lo, held_hi],
            "held_radius_mm": held_radius, "cut_axial_interval_mm": [lo, hi],
            "jaw_clearance_axial_mm": jaw_guard, "split_axial_mm": split,
            "turned_interval_mm": [lo, hi], "pass_depth_mm": ap if len(path) else None,
            "passes": passes, "pass_count": passes,
            "axis_origin_source": (
                "checker turning axis origin" if turning.get("axis_origin_mm") is not None else
                "source operation axis origin" if source.get("axis_origin_mm") is not None else
                "source stock axis line origin" if stock.get("axis_origin_mm") is not None else
                "source stock origin")}
