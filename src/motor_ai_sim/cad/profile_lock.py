"""Pure inspection of the profile in a stored SolidCraft design.

No catalogue mutation or application imports belong in this module. The
schema partition below is pinned against the actual YAML and route fallback
by tests; changes to either schema must deliberately update this partition.
"""
from __future__ import annotations

import ast
import hashlib
import io
import json
import math
import operator
import re
import zipfile
import zlib
from pathlib import Path
from typing import Any


# Primary geometry_schema keys and server SCHEMA_FALLBACK keys. The latter
# includes optional knobs absent from older saved YAML files.
LOCKED_KEYS = frozenset("""
    air_gap core_thickness cut_width magnet_chamfer magnet_chamfer_bottom
    magnet_down_height magnet_fill_down magnet_fill_radius magnet_fill_up
    magnet_flat magnet_heel magnet_height magnet_lamination
    magnet_pocket_clearance magnet_up_gap magnet_width motor_length
    num_poles_per_segment num_seg num_slots_per_segment pocket_corner_r
    pocket_follows_chamfer rotor_fill_r rotor_hole rotor_house_height rotor_rib_root_fillet_r
    slot_height stator_diameter stator_fillet_r stator_fillet_r1
    stator_outer_notches tooth2_width tooth_width
""".split())
FREE_KEYS = frozenset("""
    insulation_thickness k_end_by_turns num_wires_per_slot
    shaft_diameter shaft_height sleeve_thickness slot_hs
    wire_bore_margin wire_height wire_omit wire_parallel wire_spacing_x
    wire_spacing_y wire_split wire_width
""".split())
GEOMETRY_KEYS = tuple(sorted(LOCKED_KEYS | FREE_KEYS))
assert not (LOCKED_KEYS & FREE_KEYS)

# Derived fields are not schema inputs, but can be saved as parameters in a
# SolidCraft model. slot_width follows the free wire stack; the rest describe
# a sheet outline or its topology. Shaft-only radius stays free.
LOCKED_DERIVED_KEYS = frozenset("""
    stator_outer_radius stator_inner_radius rotor_outer_radius
    rotor_inner_radius angle_slot angle_pole slot_pitch pole_pitch
    num_slots num_poles stator_slot_radius rotor_core_radius
""".split())
FREE_DERIVED_KEYS = frozenset("slot_width shaft_radius shaft_inner_radius".split())
PROFILE_KEYS = LOCKED_KEYS | LOCKED_DERIVED_KEYS
ALL_KNOWN_KEYS = PROFILE_KEYS | FREE_KEYS | FREE_DERIVED_KEYS
MAX_DOCUMENT = 64 * 1024 * 1024
_MISSING = object()


class ProfileLockError(ValueError):
    """The stored design cannot be inspected safely."""


def parse_design(source: Any) -> dict[str, Any]:
    """Read a bounded JSON or .sc ZIP document (or accept an existing dict)."""
    if isinstance(source, dict):
        return source
    if isinstance(source, Path):
        try:
            if source.is_symlink() or source.stat().st_size > MAX_DOCUMENT:
                raise ProfileLockError("the base version cannot be read safely")
            raw = source.read_bytes()
        except OSError as exc:
            raise ProfileLockError("the base version cannot be read") from exc
    elif isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
    else:
        raise ProfileLockError("the base version has an unknown format")
    if len(raw) > MAX_DOCUMENT:
        raise ProfileLockError("the base version is too large")
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                names = archive.namelist()
                if names.count("document.json") != 1 or len(names) != len(set(names)):
                    raise ProfileLockError("the base version has no unique document.json")
                info = archive.getinfo("document.json")
                if (info.file_size > MAX_DOCUMENT or
                        (info.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ProfileLockError("the base version document is unsafe")
                with archive.open(info) as stream:
                    raw = stream.read(MAX_DOCUMENT + 1)
        except (OSError, KeyError, zipfile.BadZipFile, RuntimeError,
                EOFError, NotImplementedError, zlib.error) as exc:
            raise ProfileLockError("the base version archive cannot be read") from exc
    if len(raw) > MAX_DOCUMENT:
        raise ProfileLockError("the base version document is too large")
    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate JSON key %s" % key)
            value[key] = item
        return value
    def nonfinite(token: str) -> Any:
        raise ValueError("nonfinite JSON value %s" % token)
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs,
                         parse_constant=nonfinite)
    except (UnicodeError, ValueError) as exc:
        raise ProfileLockError("the base version is not valid JSON") from exc
    if not isinstance(doc, dict):
        raise ProfileLockError("the base version is not a design object")
    return doc


def _load(path: Path) -> dict[str, Any]:
    try:
        return parse_design(Path(path))
    except (OSError, ProfileLockError) as exc:
        raise ProfileLockError("the base version cannot be read: %s" % exc) from exc


def _param_value(value: Any) -> Any:
    if isinstance(value, dict):
        # A stored parameter's expression and declared unit define its value.
        for key in ("expr", "expression", "value", "evaluated", "current", "default"):
            if key in value and value[key] is not None and not (
                    isinstance(value[key], str) and not value[key].strip()):
                expression = value[key]
                unit = value.get("unit")
                if isinstance(unit, str) and unit.strip():
                    if isinstance(expression, (int, float)):
                        return "%s %s" % (expression, unit)
                    if isinstance(expression, str):
                        embedded = _UNIT.search(expression)
                        if embedded is None:
                            # A named expression may already evaluate to a
                            # dimensioned value. Applying a non-base unit
                            # again could falsely declare a changed profile
                            # equal. Keep it unevaluated and follow its names.
                            if unit.strip().lower() in {"cm", "m", "in", "rad"} and re.search(
                                    r"\b[A-Za-z_][A-Za-z_0-9]*\b", expression):
                                return expression + " [declared unit: " + unit + "]"
                            return "(%s) %s" % (expression, unit)
                        length_units = {"mm", "cm", "m", "in"}
                        angle_units = {"deg", "rad"}
                        declared = unit.strip().lower()
                        written = embedded.group(1).lower()
                        if not ((declared in length_units and written in length_units) or
                                (declared in angle_units and written in angle_units)):
                            return expression + " [declared unit: " + unit + "]"
                return expression
    return value


def _param_map(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return {str(k): _param_value(v) for k, v in value.items()
                if isinstance(k, str)}
    if isinstance(value, list):
        result = {}
        for row in value:
            if isinstance(row, dict) and isinstance(row.get("name"), str):
                if row["name"] in result and row["name"] in ALL_KNOWN_KEYS:
                    raise ProfileLockError("duplicate geometry parameter %s" % row["name"])
                result[row["name"]] = _param_value(row)
        return result
    return {}


def parameters(doc: Any) -> dict[str, Any]:
    """Return all recognized parameter tables, preserving their expressions.

    A second table cannot hide a locked value in the first. Component-local
    tables are inspected too. Ambiguous known names fail closed.
    """
    if not isinstance(doc, dict):
        return {}
    result: dict[str, Any] = {}
    def visit(node: dict[str, Any], depth: int) -> None:
        if depth > 4:
            raise ProfileLockError("parameter nesting is too deep")
        for key in ("parameters", "params", "profile", "geometry"):
            if key not in node:
                continue
            value = node[key]
            if isinstance(value, dict) and "parameters" in value:
                value = value["parameters"]
            for name, expression in _param_map(value).items():
                if name in result and name in ALL_KNOWN_KEYS and result[name] != expression:
                    raise ProfileLockError("ambiguous geometry parameter %s" % name)
                result.setdefault(name, expression)
        for key in ("document", "design", "root", "result"):
            nested = node.get(key)
            if isinstance(nested, dict):
                visit(nested, depth + 1)
        components = node.get("components")
        if isinstance(components, list):
            for component in components:
                if isinstance(component, dict):
                    visit(component, depth + 1)
    visit(doc, 0)
    return result


def locked_model(model: Any, doc: Any = None) -> bool:
    meta = model if isinstance(model, dict) else {}
    if meta.get("die"):
        return True
    values = parameters(doc) | parameters(meta)
    return bool(values.keys() & PROFILE_KEYS or _config_snapshot(doc))


_UNIT = re.compile(r"(?<=[\d)])\s*(mm|cm|m|in|deg|rad)\b", re.I)
_UNITLESS = frozenset("""
    magnet_fill_down magnet_fill_up magnet_flat magnet_heel
    num_poles_per_segment num_seg num_slots_per_segment num_slots num_poles
    pocket_follows_chamfer rotor_hole stator_outer_notches
""".split())
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub,
        ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow}


def _numeric(value: Any, values: dict[str, Any], seen: frozenset[str] = frozenset(),
             key: str = "") -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if not isinstance(value, str) or len(value) > 1024:
        return None
    expected = "unitless" if key in _UNITLESS else "angle" if key in {"angle_slot", "angle_pole"} else "length"
    invalid_unit = False
    def replace_unit(match: re.Match[str]) -> str:
        nonlocal invalid_unit
        unit = match.group(1).lower()
        if unit in {"deg", "rad"}:
            if expected != "angle":
                invalid_unit = True
            factor = 1 if unit == "deg" else 180 / math.pi
        else:
            if expected != "length":
                invalid_unit = True
            factor = {"mm": 1, "cm": 10, "m": 1000, "in": 25.4}[unit]
        return "*" + repr(factor)
    expr = _UNIT.sub(replace_unit, value.strip())
    if invalid_unit:
        return None
    if not expr:
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError):
        return None

    def walk(node: ast.AST, depth: int = 0) -> float:
        if depth > 24:
            raise ValueError("expression too deep")
        if isinstance(node, ast.Expression):
            return walk(node.body, depth + 1)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in values and node.id not in seen:
            number = _numeric(values[node.id], values, seen | {node.id}, node.id)
            if number is None:
                raise ValueError("unresolved parameter")
            return number
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            n = walk(node.operand, depth + 1)
            return n if isinstance(node.op, ast.UAdd) else -n
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            left, right = walk(node.left, depth + 1), walk(node.right, depth + 1)
            if isinstance(node.op, ast.Pow) and abs(right) > 12:
                raise ValueError("power too large")
            number = _OPS[type(node.op)](left, right)
            if not math.isfinite(number) or abs(number) > 1e15:
                raise ValueError("nonfinite result")
            return number
        raise ValueError("unsupported expression")

    try:
        number = walk(tree)
        return number if math.isfinite(number) else None
    except (ArithmeticError, OverflowError, ValueError, RecursionError, TypeError):
        return None


def evaluated_values(doc: Any) -> dict[str, float | None]:
    raw = parameters(doc)
    return {key: _numeric(value, raw, frozenset({key}), key) for key, value in raw.items()}


def _equal(a: Any, b: Any, old: dict[str, Any], new: dict[str, Any], key: str,
           visited: frozenset[str] = frozenset()) -> bool:
    if a is _MISSING or b is _MISSING:
        return a is b
    if key in visited:
        return False
    x, y = _numeric(a, old, frozenset({key}), key), _numeric(b, new, frozenset({key}), key)
    if x is not None and y is not None:
        return math.isclose(x, y, rel_tol=0, abs_tol=1e-9)
    if a != b or x is not None or y is not None:
        return False
    # An unsupported expression can be kept only while every dependency of
    # that expression also remains unchanged, including transitive ones.
    if not isinstance(a, str):
        return True
    try:
        names = {node.id for node in ast.walk(ast.parse(a, mode="eval"))
                 if isinstance(node, ast.Name)}
    except (SyntaxError, ValueError):
        # Unit suffixes and some SolidCraft syntax are not valid Python AST;
        # still follow every named parameter that appears in the text.
        names = set(re.findall(r"\b[A-Za-z_][A-Za-z_0-9]*\b", a))
    for name in names & (old.keys() | new.keys()):
        if not _equal(old.get(name, _MISSING), new.get(name, _MISSING),
                      old, new, name, visited | {key}):
            return False
    return True


def _display(value: Any) -> Any:
    return "(missing)" if value is _MISSING else value


def _display_value(value: Any, values: dict[str, Any], key: str) -> Any:
    if value is _MISSING:
        return _display(value)
    number = _numeric(value, values, frozenset({key}), key)
    return number if number is not None else value


def _config_snapshot(doc: Any) -> dict[str, tuple[Any, dict[str, Any], str]]:
    """All profile cells in SolidCraft's named configuration table.

    Rows and columns may be reordered. Their names and parameter names are
    semantic; duplicate names make the table ambiguous and fail closed.
    """
    if not isinstance(doc, dict):
        return {}
    base = parameters(doc)
    out: dict[str, tuple[Any, dict[str, Any], str]] = {}
    def visit(node: dict[str, Any], depth: int) -> None:
        if depth > 4:
            raise ProfileLockError("configuration nesting is too deep")
        table = node.get("configs")
        if isinstance(table, dict):
            columns, rows = table.get("columns"), table.get("rows")
            if columns is not None or rows is not None:
                if not isinstance(columns, list) or not isinstance(rows, list):
                    raise ProfileLockError("configuration table cannot be read")
                names = [str(c.get("param")) if isinstance(c, dict) and isinstance(c.get("param"), str) else ""
                         for c in columns]
                active = [name for name in names if name in PROFILE_KEYS]
                if len(active) != len(set(active)):
                    raise ProfileLockError("duplicate locked configuration column")
                seen_rows: set[str] = set()
                for row in rows:
                    if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                        raise ProfileLockError("configuration row has no name")
                    name = row["name"]
                    if name in seen_rows:
                        raise ProfileLockError("duplicate configuration row %s" % name)
                    seen_rows.add(name)
                    cells = row.get("cells")
                    if not isinstance(cells, list) or len(cells) != len(columns):
                        raise ProfileLockError("configuration row %s has missing values" % name)
                    context = dict(base)
                    context.update({key: cells[i] for i, key in enumerate(names) if key})
                    for i, key in enumerate(names):
                        if key in PROFILE_KEYS:
                            slot = "config:%s:%s" % (name, key)
                            if slot in out and out[slot][0] != cells[i]:
                                raise ProfileLockError("ambiguous configuration value %s" % slot)
                            out[slot] = (cells[i], context, key)
        for key in ("document", "design", "root", "result"):
            nested = node.get(key)
            if isinstance(nested, dict):
                visit(nested, depth + 1)
    visit(doc, 0)
    return out


def config_values(doc: Any) -> dict[str, Any]:
    """Evaluated locked configuration cells, keyed as config:row:parameter."""
    return {name: _display_value(value, context, key)
            for name, (value, context, key) in _config_snapshot(doc).items()}


def differences(old: Any, new: Any, model: Any = None) -> list[dict[str, Any]]:
    """Changed profile inputs; additions and removals are changes."""
    if model is not None and not (locked_model(model, old) or locked_model(model, new)):
        return []
    before, after = parameters(old), parameters(new)
    keys = PROFILE_KEYS | (set(model.get("profile_keys") or ()) if isinstance(model, dict) else set())
    out = [{"key": key, "old": _display_value(before.get(key, _MISSING), before, key),
            "new": _display_value(after.get(key, _MISSING), after, key)}
           for key in sorted(keys & (before.keys() | after.keys()))
           if not _equal(before.get(key, _MISSING), after.get(key, _MISSING), before, after, key)]
    old_rows, new_rows = _config_snapshot(old), _config_snapshot(new)
    for key in sorted(old_rows.keys() | new_rows.keys()):
        old_value, old_context, parameter = old_rows.get(key, (_MISSING, before, key.rsplit(":", 1)[-1]))
        new_value, new_context, _ = new_rows.get(key, (_MISSING, after, parameter))
        if not _equal(old_value, new_value, old_context, new_context, parameter):
            out.append({"key": key,
                        "old": _display_value(old_value, old_context, parameter),
                        "new": _display_value(new_value, new_context, parameter)})
    return out


def changed(model: dict[str, Any], base: Any, new: Any) -> list[tuple[str, Any, Any]]:
    return [(row["key"], row["old"], row["new"])
            for row in differences(base, new, model)]


def refusal(changes: list[Any]) -> str:
    parts = []
    for row in changes:
        key, old, new = (row["key"], row["old"], row["new"]) if isinstance(row, dict) else row
        parts.append("%s (%s -> %s)" % (key, old, new))
    return "Profile values cannot change: " + ", ".join(parts)


_PROFILE_PART = re.compile(
    r"^(?:stator|rotor|magnet)[ _-]*(?:core|sheet|lamination|profile|sketch|pocket|pattern|extrude|body)?(?:[ _-]*\d+)?$",
    re.I)
_IGNORE = {"id", "uuid", "version", "format_version", "program_version",
           "created", "modified", "timestamp", "index", "order",
           "feature_ids",
           "error", "warning", "status", "display", "visible", "selected"}
# Written by SolidCraft 0.78 into steps saved by an earlier version ("this pick was stored the old way"), only as true: no size and no shape.
# The same list as solidcraft.OLD_FILE_MARKS (a test compares them); this module imports nothing of the application.
OLD_FILE_MARKS = frozenset({"guessed_side_names", "exact_box_pick", "to_guessed_end"})
_CORE_COMPONENTS = frozenset({"stator", "rotor", "magnet"})
_CORE_FEATURES = frozenset({"statorsheet", "magnetslice", "rotorpack",
                            "pocket", "rotor pockets"})


# Words for people or fixed terms of the file, never expressions.
_TEXT_FIELDS = frozenset({"id", "name", "label", "component", "kind", "type", "op", "operation", "body_names", "comment", "note", "notes", "param_names"})


def _known_references(doc: dict[str, Any]) -> dict[str, str]:
    refs: dict[str, str] = {}
    ambiguous: set[str] = set()
    name_ids: dict[str, set[str]] = {}
    def rows(node: dict[str, Any], depth: int) -> None:
        if depth > 8:
            raise ProfileLockError("feature nesting is too deep")
        for kind in ("components", "sketches", "features", "timeline", "patterns"):
            entries = node.get(kind)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                name, ident = entry.get("name"), entry.get("id")
                if isinstance(name, str) and name and isinstance(ident, (str, int)):
                    tag = str(ident)
                    if tag in refs and refs[tag] != name:
                        ambiguous.add(tag)
                    else:
                        refs[tag] = name
                    name_ids.setdefault(name, set()).add(tag)
                for body_name in entry.get("body_names", []) if isinstance(entry.get("body_names"), list) else []:
                    if isinstance(body_name, str):
                        refs.setdefault(body_name, body_name)
                if kind == "components":
                    rows(entry, depth + 1)
    rows(doc, 0)
    for ids in name_ids.values():
        if len(ids) > 1:
            ambiguous.update(ids)
    return {key: value for key, value in refs.items() if key not in ambiguous}


def _canonical(value: Any, refs: dict[str, str], unresolved: list[str]) -> Any:
    def reference(item: Any, field: str) -> Any:
        if isinstance(item, list):
            return sorted((reference(v, field) for v in item), key=str)
        if isinstance(item, dict):
            if isinstance(item.get("name"), str):
                return item["name"]
            return reference(item.get("id"), field)
        tag = str(item)
        if tag in refs:
            return refs[tag]
        if tag in refs.values():
            return tag
        unresolved.append(field + ":" + tag)
        return "(unresolved reference)"
    if isinstance(value, dict):
        out = {}
        for key, item in sorted(value.items()):
            if key in _IGNORE or (key in OLD_FILE_MARKS and item is True):
                continue
            if (key in {"component", "owner", "references", "refs", "sketch", "target", "tools", "bodies",
                        "body_names", "requested_body_names", "edge_names", "param_names"}
                    or key.endswith("_id") or key.endswith("_ids")
                    or (key in {"features", "sketches"} and isinstance(item, list)
                        and all(not isinstance(v, dict) for v in item))):
                if key == "sketch" and isinstance(item, dict):
                    out[key] = _canonical(item, refs, unresolved)
                else:
                    out[key] = reference(item, key)
            else:
                out[key] = _canonical(item, refs, unresolved)
        return out
    if isinstance(value, list):
        rows = [_canonical(v, refs, unresolved) for v in value]
        # Named entities have no semantic list order; polygon points and
        # transforms absolutely do, so their order is retained.
        if all(isinstance(v, dict) and v.get("name") for v in rows):
            return sorted(rows, key=lambda v: str(v["name"]))
        return rows
    return value


def _used_names(row: dict[str, Any], params: dict[str, Any]) -> set[str]:
    """Parameters that the fields of one feature name in an expression."""
    found: set[str] = set()
    pending: list[Any] = [value for key, value in row.items() if key not in _TEXT_FIELDS]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(item for key, item in value.items() if key not in _TEXT_FIELDS)
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, str) and len(value) <= 1000:
            found.update(name for name in re.findall(r"[A-Za-z_]\w*", value) if name in params)
    return found


def _structural_items(doc: Any, depth: int = 0) -> tuple[dict[str, Any], dict[str, Any]]:
    """Attribute stored feature chains to the three sheet-making components."""
    if not isinstance(doc, dict):
        return {}, {}
    if depth > 4:
        raise ProfileLockError("feature nesting is too deep")
    refs = _known_references(doc)
    protected: dict[str, list[Any]] = {}
    unknown: dict[str, list[Any]] = {}
    components = {str(c.get("id")): c.get("name")
                  for c in doc.get("components", []) if isinstance(c, dict)
                  and isinstance(c.get("id"), (str, int))}
    features = [f for f in doc.get("features", []) if isinstance(f, dict)]
    by_id = {str(f["id"]): f for f in features
             if isinstance(f.get("id"), (str, int))}
    ids_by_name: dict[str, set[str]] = {}
    for ident, feature in by_id.items():
        if isinstance(feature.get("name"), str):
            ids_by_name.setdefault(feature["name"], set()).add(ident)
    core_ids: set[str] = set()
    for row in features:
        name = str(row.get("name") or "")
        owner = components.get(str(row.get("component")), row.get("component"))
        body_names = row.get("body_names") or []
        free_rotor = (owner == "Rotor" and
                      (re.search(r"\b(key|hub|shaft)\b", name, re.I) or
                       any(re.search(r"(?:key|hub|shaft)", str(b), re.I)
                           for b in body_names)))
        is_core = (owner in {"Stator", "Magnet"} or
                   owner == "Rotor" and not free_rotor or
                   name.casefold() in _CORE_FEATURES or
                   bool(_PROFILE_PART.fullmatch(name)))
        if is_core and isinstance(row.get("id"), (str, int)):
            core_ids.add(str(row["id"]))
    # Follow the full dependency chain regardless of feature list order.
    pending = list(core_ids)
    while pending:
        row = by_id.get(pending.pop())
        if row is None:
            continue
        for field in ("sketch", "features"):
            item = row.get(field)
            for ident in item if isinstance(item, list) else [item]:
                if not isinstance(ident, (str, int)):
                    continue
                candidates = {str(ident)} if str(ident) in by_id else ids_by_name.get(str(ident), set())
                if len(candidates) != 1:
                    continue
                dependency = next(iter(candidates))
                if dependency not in core_ids:
                    core_ids.add(dependency)
                    pending.append(dependency)
    params = parameters(doc)
    for kind in ("sketches", "features", "timeline", "patterns"):
        entries = doc.get(kind)
        if not isinstance(entries, list):
            continue
        for row in entries:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or row.get("label") or "")
            owner = components.get(str(row.get("component")), row.get("component"))
            protected_row = (str(row.get("id")) in core_ids or
                             bool(_PROFILE_PART.fullmatch(name)))
            key = kind + ":" + name
            unresolved: list[str] = []
            value = _canonical(row, refs, unresolved)
            if protected_row:
                # CAD constraint dimensions can be named d44 rather than
                # geometry schema keys. Follow all names used by this feature.
                # An extrusion or a pattern names them in its own fields.
                symbols = set(row.get("param_names") or []) | _used_names(row, params)
                if isinstance(row.get("sketch"), dict):
                    for constraint in row["sketch"].get("constraints", []):
                        if isinstance(constraint, dict) and isinstance(constraint.get("param"), str):
                            symbols.add(constraint["param"])
                if symbols:
                    value["dependent_parameters"] = {
                        symbol: _display_value(params.get(symbol, _MISSING), params, symbol)
                        for symbol in sorted(symbols) if isinstance(symbol, str)}
                protected.setdefault(key, []).append(value)
            else:
                unknown.setdefault(key, []).append(value)
            if unresolved:
                unknown.setdefault("references:" + key, []).append(sorted(unresolved))
    # Older documents may nest feature rows directly under components.
    for component in doc.get("components", []) if isinstance(doc.get("components"), list) else []:
        if not isinstance(component, dict):
            continue
        owner = component.get("name")
        if not isinstance(owner, str):
            continue
        for kind in ("sketches", "features", "timeline", "patterns"):
            entries = component.get(kind)
            if not isinstance(entries, list):
                continue
            for row in entries:
                if not isinstance(row, dict):
                    continue
                name = str(row.get("name") or row.get("label") or "")
                key = kind + ":" + owner + ":" + name
                unresolved: list[str] = []
                value = _canonical(row, refs, unresolved)
                target = protected if owner in {"Stator", "Magnet", "Rotor"} or _PROFILE_PART.fullmatch(name) else unknown
                target.setdefault(key, []).append(value)
                if unresolved:
                    unknown.setdefault("references:" + key, []).append(sorted(unresolved))
    # Placement and imported part topology have no reliable core attribution
    # in the saved document; surface their changes as uncertainty.
    for kind in ("bodies", "shapes", "breps", "brep", "shape",
                 "occurrences", "assembly", "parts", "links"):
        if kind in doc:
            unknown[kind] = [_canonical(doc[kind], refs, [])]
    for wrapper in ("document", "design", "root", "result"):
        nested = doc.get(wrapper)
        if isinstance(nested, dict):
            child_protected, child_unknown = _structural_items(nested, depth + 1)
            for key, values in child_protected.items():
                protected[wrapper + ":" + key] = values
            for key, values in child_unknown.items():
                unknown[wrapper + ":" + key] = values
    normalize = lambda items: {key: sorted(values, key=lambda value: json.dumps(value, sort_keys=True, default=str))
                               for key, values in items.items()}
    return normalize(protected), normalize(unknown)


_NUMBERED = re.compile(r"^d\d+$")   # dimensions that the editor numbers itself


def _closure(names: Any, values: dict[str, Any], stop: frozenset[str] = frozenset()) -> set[str]:
    """The names and every parameter that their expressions use; what a name in ``stop`` is made of is not followed."""
    found: set[str] = set()
    pending = [name for name in names if name in values]
    while pending:
        name = pending.pop()
        if name in found:
            continue
        found.add(name)
        if name not in stop and isinstance(values[name], str):
            pending.extend(other for other in re.findall(r"[A-Za-z_]\w*", values[name])
                           if other in values and other not in found)
    return found


def _dependents(rows: Any) -> set[str]:
    return {name for row in rows if isinstance(row, dict)
            for name in (row.get("dependent_parameters") or {})}


_DECLARED = re.compile(r"\s*\[declared unit: [^\]]*\]$")   # written by _param_value, not by the design


def formula_names(doc: Any) -> list[str]:
    """The parameters that the model works out itself: their expression names another parameter or a function.  They are no input fields."""
    out = []
    for name, value in parameters(doc).items():
        if isinstance(value, str) and re.search(r"\b[A-Za-z_]\w*", _UNIT.sub("", _DECLARED.sub("", value))):
            out.append(name)
    return sorted(name for name in out if not _NUMBERED.match(name))


def redefined(base: Any, new: Any) -> list[dict[str, Any]]:
    """Parameters behind a protected feature, directly or through formulas, whose OWN definition was changed.

    The evaluated numbers of the features do not show every such change: a formula with ``sin`` or ``sqrt`` is not worked out here, and what
    hangs on it keeps its text.  A free input (the wire, the insulation) is not one of them, nor what it is made of; whether it moves the sheet
    is decided on the evaluated values as before."""
    before, after = parameters(base), parameters(new)
    free = FREE_KEYS | FREE_DERIVED_KEYS
    direct: set[str] = set()
    names: set[str] = set()
    for doc, values in ((base, before), (new, after)):
        rows = _dependents(row for rows in _structural_items(doc)[0].values() for row in rows)
        direct |= rows
        names |= _closure(rows, values, free)
    out = []
    for name in sorted(names - free):
        old, fresh = before.get(name, _MISSING), after.get(name, _MISSING)
        # A dimension that the editor numbers itself is seen in its feature already.
        if old == fresh or _NUMBERED.match(name) and name in direct or _equal(old, fresh, before, after, name):
            continue
        out.append({"key": name, "old": _display_value(old, before, name), "new": _display_value(fresh, after, name)})
    return out


def protected_names(doc: Any) -> list[str]:
    """Locked names of this design: the schema and the helpers that shape its stator, rotor and magnets.

    A helper that also follows a free dimension (the wire, the insulation) is left out: whether a change of it
    touches the sheet is decided on the evaluated values when the version is stored.
    """
    values = parameters(doc)
    protected, _ = _structural_items(doc)
    used = _closure(_dependents(row for rows in protected.values() for row in rows), values)
    free = FREE_KEYS | FREE_DERIVED_KEYS
    return sorted(PROFILE_KEYS | {name for name in used
                                  if not _NUMBERED.match(name) and not (_closure([name], values) & free)})


def _changed_dimensions(old_rows: Any, new_rows: Any, before: dict[str, Any],
                        after: dict[str, Any]) -> list[dict[str, Any]]:
    """Named dimensions behind a changed feature; empty when the feature itself or an unnamed dimension was edited."""
    if old_rows is _MISSING or new_rows is _MISSING:
        return []
    plain = lambda rows: sorted((json.dumps({k: v for k, v in row.items() if k != "dependent_parameters"},
                                            sort_keys=True, default=str) for row in rows if isinstance(row, dict)))
    if plain(old_rows) != plain(new_rows):
        return []
    direct = _dependents(old_rows) | _dependents(new_rows)
    names = _closure(direct, before) | _closure(direct, after)
    changed_names = [name for name in sorted(names)
                     if not _equal(before.get(name, _MISSING), after.get(name, _MISSING), before, after, name)]
    named = [name for name in changed_names if not _NUMBERED.match(name)]

    def shown(values: dict[str, Any], name: str) -> Any:
        value = _display_value(values.get(name, _MISSING), values, name)
        return round(value, 6) if isinstance(value, float) else value

    return [{"key": name, "old": shown(before, name),
             "new": shown(after, name)} for name in named]


def structural_differences(base: Any, new: Any) -> dict[str, Any]:
    old, old_unknown = _structural_items(base)
    fresh, new_unknown = _structural_items(new)
    def fingerprint(value: Any) -> str:
        if value is _MISSING:
            return "(missing)"
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), default=str).encode("utf-8")
        return "sha256:" + hashlib.sha256(encoded).hexdigest()
    before, after = parameters(base), parameters(new)
    changes: list[dict[str, Any]] = []
    for key in sorted(old.keys() | fresh.keys()):
        if old.get(key, _MISSING) == fresh.get(key, _MISSING):
            continue
        rows = _changed_dimensions(old.get(key, _MISSING), fresh.get(key, _MISSING), before, after)
        changes.extend(row for row in rows if row not in changes)
        if not rows:
            changes.append({"key": key, "old": fingerprint(old.get(key, _MISSING)),
                            "new": fingerprint(fresh.get(key, _MISSING))})
    warnings = []
    if old_unknown != new_unknown:
        warnings.append("Profile sketches and features cannot be attributed reliably in this design")
    return {"changes": changes, "warnings": warnings}


def compare(model: dict[str, Any], base: Any, new: Any) -> dict[str, Any]:
    if not (locked_model(model, base) or locked_model(model, new)):
        return {"changes": [], "warnings": []}
    structure = structural_differences(base, new)
    direct = differences(base, new, model)
    changes = list(direct)
    for row in structure["changes"] + redefined(base, new):
        if row["key"] not in {known["key"] for known in changes}:
            changes.append(row)
    return {"changes": changes,
            "warnings": structure["warnings"]}


def catalogue_differences(model: dict[str, Any], doc: Any,
                          catalogue: dict[str, Any]) -> list[dict[str, Any]]:
    """Compare present locked model values with composed die/config geometry."""
    if not locked_model(model, doc):
        return []
    current = parameters(doc)
    reference = parameters(catalogue)
    # Derived aliases in die YAML can lag a configuration override. The
    # catalogue's authoritative dimensions are the schema inputs.
    keys = (LOCKED_KEYS - {"motor_length"}) & current.keys() & reference.keys()
    if model.get("config") or model.get("configs"):
        keys |= {"motor_length"} & current.keys() & reference.keys()
    return [{"key": key,
             "model": _display_value(current.get(key, _MISSING), current, key),
             "catalogue": _display_value(reference.get(key, _MISSING), reference, key)}
            for key in sorted(keys)
            if not _equal(current.get(key, _MISSING), reference.get(key, _MISSING),
                          current, reference, key)]
