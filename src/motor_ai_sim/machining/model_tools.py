"""Choose checked minimum-piece routes, then share catalogue tools across a model."""
from __future__ import annotations

import copy
import math


def _minutes(candidate):
    value = candidate.get("totals", {}).get("total_min")
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0 else None


def _piece_slots(operations):
    """Physical magazine identities, including drills, taps and turning inserts."""
    slots = set()
    for op in operations:
        explicit = op.get("tool_slots") or ([op["tool_piece_slot"]] if op.get("tool_piece_slot") else [])
        if explicit:
            # Planner legacy output used ``article:rough`` / ``article:finish``
            # for the same physical article.  Catalogue identity is canonical;
            # explicit slots remain distinct only for unselected/required tools.
            if op.get("catalogue_id") and not op.get("required_tool"):
                slots.add(str(op["catalogue_id"]))
            else:
                slots.update(slot.removesuffix(":rough").removesuffix(":finish")
                             for slot in explicit if isinstance(slot, str) and slot
                             and not op.get("required_tool"))
                if op.get("required_tool"):
                    slots.update(slot for slot in explicit if isinstance(slot, str) and slot)
            continue
        ident = op.get("catalogue_id")
        if not ident and op.get("required_tool"):
            slots.add(f"required:{op.get('type', 'tool')}:{op.get('diameter_mm')}:{op.get('required_reach_mm')}")
            continue
        if not ident:
            continue
        # Legacy operations often have no explicit slot.  The catalogue article
        # identifies one physical cutter, including when it has rough and finish
        # passes; never manufacture separate pieces from the stage name.
        slots.add(str(ident))
    return frozenset(slots)


def _all_tool_ids(operations):
    return sorted({op["catalogue_id"] for op in operations if op.get("catalogue_id")
                   and not op.get("required_tool")})


def _bulk_rougher_count(operations):
    return len({slot for op in operations if op.get("machine") == "mill"
                and op.get("stage") == "rough" and not op.get("small_shared_piece")
                and op.get("type") in ("roughing", "milling")
                for slot in _piece_slots([op])})


def _milling_ids(operations):
    return sorted({op["catalogue_id"] for op in operations
                   if op.get("catalogue_id") and op.get("machine") == "mill"
                   and op.get("type") in ("roughing", "milling")})


def _milling_slots(operations):
    return frozenset(slot for op in operations if op.get("machine") == "mill"
                     and op.get("type") in ("roughing", "milling")
                     for slot in _piece_slots([op]))


def _radius_ids(operations, catalogue):
    return frozenset(float(catalogue.get(op["catalogue_id"], {}).get("corner_radius_mm")
                            or op.get("corner_radius_mm") or 0)
                     for op in operations if op.get("catalogue_id") and op.get("machine") == "mill"
                     and float(catalogue.get(op["catalogue_id"], {}).get("corner_radius_mm")
                               or op.get("corner_radius_mm") or 0) > 0)


def _options(part, cap, catalogue):
    options = []
    routes = part.get("machine_routes", [])
    # Compare every checked process.  A slower lathe/mill route may use fewer
    # physical tools than the fastest mill route while meeting the time cap.
    feasible = [r for r in routes if r.get("feasible") and _minutes(r) is not None]
    for route in feasible:
        if not route.get("feasible"):
            continue
        for candidate in route.get("candidate_frontier", []):
            minutes = _minutes(candidate)
            if (minutes is None
                    or not candidate.get("totals", {}).get("complete")
                    or not candidate.get("coverage_complete")):
                continue
            options.append({"route_id": route["id"], "candidate": candidate,
                            "tools": frozenset(_milling_ids(candidate.get("operations", []))),
                            "all_tools": frozenset(_all_tool_ids(candidate.get("operations", []))),
                            "bulk_roughers": candidate.get("bulk_rougher_count",
                                _bulk_rougher_count(candidate.get("operations", []))),
                            "pieces": _piece_slots(candidate.get("operations", [])),
                            "milling_pieces": _milling_slots(candidate.get("operations", [])),
                            "radii": _radius_ids(candidate.get("operations", []), catalogue),
                            "time": minutes,
                            "proven": bool(candidate.get("optimality_proven") and route.get("optimality_proven"))})
    if not options:
        return [], None
    checked = [r.get("fastest_checked_machine_min") for r in feasible]
    checked = [float(t) for t in checked if isinstance(t, (int, float)) and math.isfinite(t) and t >= 0]
    fastest = min([o["time"] for o in options] + [_minutes(r) for r in feasible] + checked)
    options = [option for option in options if option["time"] <= fastest * cap + 1e-8]
    if not options:
        return [], fastest
    # Piece count is the first per-part objective; sharing cannot add a piece.
    minimum_pieces = min(len(option["pieces"]) for option in options)
    options = [option for option in options if len(option["pieces"]) == minimum_pieces]
    # Keep all minimum-piece routes.  Bulk roughing is evidence, not an
    # objective tier; common inventory is decided after all parts are compared.
    unique = {}
    for option in options:
        key = (option["pieces"], option["all_tools"], option["radii"])
        old = unique.get(key)
        if old is None or (option["time"], option["route_id"]) < (old["time"], old["route_id"]):
            unique[key] = option
    return sorted(unique.values(), key=lambda o: (len(o["pieces"]), o["time"], sorted(o["pieces"]))), fastest


def _route_colours(route):
    palette = ["#2563eb", "#059669", "#7c3aed", "#0891b2", "#db2777", "#65a30d"]
    tools = sorted({o["tool"] for o in route["operations"] if o.get("tool") and not o.get("required_tool")})
    colours = {tool: palette[i % len(palette)] for i, tool in enumerate(tools)}
    regions = {key: "#94a3b8" for key in route.get("region_colors", {})}
    weights = {}
    for op in route["operations"]:
        if op.get("machine") == "lathe" and op.get("tool"):
            colours[op["tool"]] = "#f59e0b"
        for region in op.get("regions", []):
            weight = op.get("region_weights", {}).get(region, 0)
            if weight < weights.get(region, -1):
                continue
            weights[region] = weight
            regions[region] = colours.get(op.get("tool"), "#94a3b8")
    route["region_colors"], route["tool_colors"] = regions, colours


def _time_cap_rejections(part, selected_count, fastest, cap):
    """Cheapest disclosed smaller-piece witnesses above the global time cap."""
    if not fastest:
        return []
    limit = fastest * cap
    cheapest = {}
    for route in part.get("machine_routes", []):
        if not route.get("feasible"):
            continue
        rows = [dict(physical_piece_slots=sorted(_piece_slots(c.get("operations", []))),
                     total_min=_minutes(c)) for c in route.get("candidate_frontier", [])]
        rows += route.get("time_cap_rejections", [])
        for row in rows:
            minutes = row.get("total_min")
            slots = row.get("physical_piece_slots") or []
            count = len(slots) or row.get("tool_count")
            if not isinstance(minutes, (int, float)) or not math.isfinite(minutes) or not count:
                continue
            if count >= selected_count or minutes <= limit + 1e-8:
                continue
            entry = {"route_id": route.get("id"), "physical_piece_slots": sorted(slots),
                     "piece_count": count, "machine_min": minutes,
                     "additional_min": minutes - limit,
                     "growth_pct": 100 * (minutes / fastest - 1)}
            if count not in cheapest or minutes < cheapest[count]["machine_min"]:
                cheapest[count] = entry
    return [cheapest[count] for count in sorted(cheapest)]


def select_model_routes(parts, cap=1.15, max_states=4096, catalogue=None):
    """Share tools among checked, time-capped minimum-piece routes.

    Each state keeps physical slots, all catalogue types and radius choices.
    Truncation and missing frontiers are disclosed rather than claimed optimal.
    """
    catalogue = {row["id"]: row for row in (catalogue or {}).get("tools", []) if row.get("id")}
    groups, skipped = [], []
    fixed_tools, fixed_minutes = set(), 0.
    fixed_all_tools = set()
    fixed_pieces = set()
    fixed_milling_slots = set()
    for part in parts:
        options, fastest = _options(part, cap, catalogue)
        if options:
            groups.append((part, options, fastest))
        else:
            skipped.append(part.get("id"))
            fixed = next((r for r in part.get("machine_routes", [])
                          if r["id"] == part.get("selected_machine_route")), {})
            fixed_tools.update(_milling_ids(fixed.get("operations", [])))
            fixed_all_tools.update(_all_tool_ids(fixed.get("operations", [])))
            fixed_pieces.update(_piece_slots(fixed.get("operations", [])))
            fixed_milling_slots.update(_milling_slots(fixed.get("operations", [])))
            fixed_minutes += _minutes(fixed) or 0.
    states = {(frozenset(fixed_pieces), frozenset(fixed_all_tools)): (fixed_minutes, [])}
    truncated = False
    for _part, alternatives, _fastest in groups:
        following = {}
        for (pieces, types), (minutes, choices) in states.items():
            for option in alternatives:
                merged = (pieces | option["pieces"], types | option["all_tools"])
                total = minutes + option["time"]
                if merged not in following or total < following[merged][0]:
                    following[merged] = (total, choices + [option])
        if len(following) > max_states:
            truncated = True
            ranked = sorted(following, key=lambda state: (len(state[0]), following[state][0],
                            tuple(map(sorted, state))))[:max_states]
            following = {ids: following[ids] for ids in ranked}
        states = following
    winner = min(states, key=lambda state: (len(state[0]), states[state][0],
                 tuple(map(sorted, state))))
    union, selected_all_types = winner
    total, choices = states[winner]
    selected_types = set(fixed_tools)
    selected_milling_slots = set(fixed_milling_slots)
    evidence = []
    for (part, alternatives, fastest), choice in zip(groups, choices):
        route = next(r for r in part["machine_routes"] if r["id"] == choice["route_id"])
        candidate = choice["candidate"]
        selected_types.update(choice["tools"])
        selected_milling_slots.update(choice["milling_pieces"])
        route["operations"] = copy.deepcopy(candidate["operations"])
        route["totals"] = copy.deepcopy(candidate["totals"])
        route["milling_assignment_audit"] = copy.deepcopy(candidate.get("milling_assignment_audit", {}))
        route["allocation_mode"] = candidate.get("allocation_mode")
        part["milling_assignment_audit"] = copy.deepcopy(route["milling_assignment_audit"])
        route["unknown_tool_count"] = route["totals"].get("missing_tool_count", 0)
        _route_colours(route)
        part["selected_machine_route"] = route["id"]
        if route.get('path_cost_basis'):
            from .planner.path_routes import refresh_path_cost
            refresh_path_cost(part, route)
        comparison = {"part_id": part.get("id"), "fastest_machine_min": fastest,
                      "selected_machine_min": choice["time"], "time_limit_min": fastest * cap,
                      "growth_pct": 100 * (choice["time"] / fastest - 1) if fastest else 0.,
                      "minimum_part_cutter_count": min(len(o["tools"]) for o in alternatives),
                      "selected_cutter_count": len(choice["tools"]),
                      "minimum_part_piece_count": min(len(o["pieces"]) for o in alternatives),
                      "selected_piece_count": len(choice["pieces"]),
                      "time_cap_rejections": _time_cap_rejections(part, len(choice["pieces"]), fastest, cap),
                      "selected_bulk_rougher_count": choice["bulk_roughers"],
                      "all_tool_ids": sorted(choice["all_tools"]),
                      "physical_piece_slots": sorted(choice["pieces"]),
                      "milling_tool_ids": sorted(choice["tools"])}
        part["cutter_selection"] = comparison
        evidence.append(comparison)
        feasible = [r for r in part["machine_routes"] if r.get("feasible") and _minutes(r) is not None]
        fastest_route = min(feasible, key=lambda r: _minutes(r), default=None)
        for item in part["machine_routes"]:
            item["fastest"] = item is fastest_route
    return {"scope": "checked candidate frontiers; machine time per part", "time_limit_factor": cap,
            "milling_tool_ids": sorted(selected_types), "different_cutters": len(selected_types),
            "physical_piece_slots": sorted(union), "physical_piece_count": len(union),
            "all_tool_ids": sorted(selected_all_types), "different_tool_types": len(selected_all_types),
            "milling_piece_slots": sorted(selected_milling_slots),
            "corner_radii_mm": sorted(set().union(*(o["radii"] for o in choices))),
            "machine_min": total,
            "parts": evidence, "parts_without_frontier": skipped,
            "optimality_proven": not truncated and not skipped and all(o["proven"] for _, opts, _ in groups for o in opts),
            "frontier_optimality_proven": not truncated, "state_limit": max_states,
            "truncated": truncated}


def build_common_list(parts, catalogue):
    definitions = {row["id"]: row for row in catalogue.get("tools", []) if row.get("id")}
    uses = {}
    for part in parts:
        route = next((r for r in part.get("machine_routes", []) if r["id"] == part.get("selected_machine_route")), {})
        for op in route.get("operations", []):
            ident = op.get("catalogue_id")
            if ident not in definitions or op.get("required_tool"):
                continue
            stage = op.get("stage", "other")
            row = uses.setdefault(ident, {"stages": set(), "parts": set(), "part_names": {}, "uses": set(), "tool": op.get("tool"), "slots": set()})
            row["slots"].update(_piece_slots([op]))
            stages={stage}|{pass_row["stage"] for pass_row in op.get("stage_passes", [])}
            row["stages"].update(stages)
            row["parts"].add(part["id"])
            row["part_names"][part["id"]] = part.get("name", part["id"])
            row["uses"].update((part["id"], value) for value in stages)
    result = []
    for ident, use in sorted(uses.items()):
        definition = definitions[ident]
        stages = sorted(use["stages"], key=lambda s: {"rough": 0, "finish": 1, "other": 2}.get(s, 3))
        result.append({"id": ident, "catalogue_id": ident,
                       "tool": use["tool"] or " ".join(str(definition.get(k) or "") for k in ("maker", "article")),
                       "maker": definition.get("maker"), "article": definition.get("article"),
                       "kind": definition.get("kind"), "diameter_mm": definition.get("diameter_mm"),
                       "source_url": definition.get("source_url"),
                       "pieces": len(use["slots"]), "physical_piece_slots": sorted(use["slots"]),
                       "stages": stages, "parts": sorted(use["parts"]),
                       "part_names": use["part_names"],
                       "uses": [{"part_id": part, "stage": stage} for part, stage in sorted(use["uses"])],
                       "piece_basis": "explicit physical slots, shared sequentially across parts"})
    return result


def apply_model_result(result, parts, catalogue):
    result["cutter_selection"] = select_model_routes(parts, catalogue=catalogue)
    result["common_cutters"] = build_common_list(parts, catalogue)
    result["common_tool_count"] = len(result["common_cutters"])
    result["common_tool_pieces"] = sum(row["pieces"] for row in result["common_cutters"])
    return result
