"""Share checked milling cutter sets across a model, with per-part time caps."""
from __future__ import annotations

import copy
import math


def _minutes(candidate):
    value = candidate.get("totals", {}).get("total_min")
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0 else None


def _milling_ids(operations):
    return sorted({op["catalogue_id"] for op in operations
                   if op.get("catalogue_id") and op.get("machine") == "mill"
                   and op.get("type") in ("roughing", "milling")})


def _options(part, cap):
    options = []
    routes = part.get("machine_routes", [])
    selected = next((r for r in routes if r.get("id") == part.get("selected_machine_route")), None)
    if selected is None:
        selected = min((r for r in routes if r.get("feasible") and _minutes(r) is not None),
                       key=_minutes, default=None)
    # Sharing cutter identities must not change the chosen machining process.
    for route in ([selected] if selected else []):
        if not route.get("feasible"):
            continue
        for candidate in route.get("candidate_frontier", []):
            minutes = _minutes(candidate)
            if (minutes is None or not candidate.get("totals", {}).get("complete")
                    or not candidate.get("coverage_complete")):
                continue
            options.append({"route_id": route["id"], "candidate": candidate,
                            "tools": frozenset(_milling_ids(candidate.get("operations", []))),
                            "time": minutes,
                            "proven": bool(candidate.get("optimality_proven") and route.get("optimality_proven"))})
    if not options:
        return [], None
    fastest = min(option["time"] for option in options)
    options = [option for option in options if option["time"] <= fastest * cap + 1e-8]
    # Identical type sets cannot improve the shared inventory by taking longer.
    unique = {}
    for option in options:
        old = unique.get(option["tools"])
        if old is None or (option["time"], option["route_id"]) < (old["time"], old["route_id"]):
            unique[option["tools"]] = option
    return sorted(unique.values(), key=lambda o: (len(o["tools"]), o["time"], sorted(o["tools"]))), fastest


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


def select_model_routes(parts, cap=1.15, max_states=4096):
    """Minimize the union among supplied checked candidates; never invent reach.

    Each DP state is a catalogue-id union plus its fastest assignment. If the
    explicit state bound is reached, retain safe choices and disclose that the
    global minimum has not been proved. A missing frontier is left untouched.
    """
    groups, skipped = [], []
    fixed_tools, fixed_minutes = set(), 0.
    for part in parts:
        options, fastest = _options(part, cap)
        if options:
            groups.append((part, options, fastest))
        else:
            skipped.append(part.get("id"))
            fixed = next((r for r in part.get("machine_routes", [])
                          if r["id"] == part.get("selected_machine_route")), {})
            fixed_tools.update(_milling_ids(fixed.get("operations", [])))
            fixed_minutes += _minutes(fixed) or 0.
    states = {frozenset(fixed_tools): (fixed_minutes, [])}
    truncated = False
    for _part, alternatives, _fastest in groups:
        following = {}
        for union, (minutes, choices) in states.items():
            for option in alternatives:
                merged = union | option["tools"]
                total = minutes + option["time"]
                if merged not in following or total < following[merged][0]:
                    following[merged] = (total, choices + [option])
        if len(following) > max_states:
            truncated = True
            ranked = sorted(following, key=lambda ids: (len(ids), following[ids][0], sorted(ids)))[:max_states]
            following = {ids: following[ids] for ids in ranked}
        states = following
    union = min(states, key=lambda ids: (len(ids), states[ids][0], sorted(ids)))
    total, choices = states[union]
    evidence = []
    for (part, alternatives, fastest), choice in zip(groups, choices):
        route = next(r for r in part["machine_routes"] if r["id"] == choice["route_id"])
        candidate = choice["candidate"]
        route["operations"] = copy.deepcopy(candidate["operations"])
        route["totals"] = copy.deepcopy(candidate["totals"])
        route["unknown_tool_count"] = route["totals"].get("missing_tool_count", 0)
        _route_colours(route)
        part["selected_machine_route"] = route["id"]
        comparison = {"part_id": part.get("id"), "fastest_machine_min": fastest,
                      "selected_machine_min": choice["time"], "time_limit_min": fastest * cap,
                      "growth_pct": 100 * (choice["time"] / fastest - 1) if fastest else 0.,
                      "minimum_part_cutter_count": min(len(o["tools"]) for o in alternatives),
                      "selected_cutter_count": len(choice["tools"]),
                      "milling_tool_ids": sorted(choice["tools"])}
        part["cutter_selection"] = comparison
        evidence.append(comparison)
        feasible = [r for r in part["machine_routes"] if r.get("feasible") and _minutes(r) is not None]
        fastest_route = min(feasible, key=lambda r: _minutes(r), default=None)
        for item in part["machine_routes"]:
            item["fastest"] = item is fastest_route
    return {"scope": "checked candidate frontiers; machine time per part", "time_limit_factor": cap,
            "milling_tool_ids": sorted(union), "different_cutters": len(union), "machine_min": total,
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
            row = uses.setdefault(ident, {"stages": set(), "parts": set(), "part_names": {}, "uses": set(), "tool": op.get("tool")})
            row["stages"].add(stage)
            row["parts"].add(part["id"])
            row["part_names"][part["id"]] = part.get("name", part["id"])
            row["uses"].add((part["id"], stage))
    result = []
    for ident, use in sorted(uses.items()):
        definition = definitions[ident]
        stages = sorted(use["stages"], key=lambda s: {"rough": 0, "finish": 1, "other": 2}.get(s, 3))
        result.append({"id": ident, "catalogue_id": ident,
                       "tool": use["tool"] or " ".join(str(definition.get(k) or "") for k in ("maker", "article")),
                       "maker": definition.get("maker"), "article": definition.get("article"),
                       "kind": definition.get("kind"), "diameter_mm": definition.get("diameter_mm"),
                       "source_url": definition.get("source_url"),
                       "pieces": len(stages), "stages": stages, "parts": sorted(use["parts"]),
                       "part_names": use["part_names"],
                       "uses": [{"part_id": part, "stage": stage} for part, stage in sorted(use["uses"])],
                       "piece_basis": "one separately marked piece per stage, shared sequentially across parts"})
    return result


def apply_model_result(result, parts, catalogue):
    result["cutter_selection"] = select_model_routes(parts)
    result["common_cutters"] = build_common_list(parts, catalogue)
    result["common_tool_count"] = len(result["common_cutters"])
    result["common_tool_pieces"] = sum(row["pieces"] for row in result["common_cutters"])
    return result
