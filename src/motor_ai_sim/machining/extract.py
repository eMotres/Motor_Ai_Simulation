"""FreeCAD-only STEP component extraction for the isolated machining worker.

Each exported shape is centred and its dominant cylindrical axis is aligned to Z.
The parent API never imports this module.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
import zipfile
import ast
from pathlib import Path


def design_document(path: Path) -> dict:
    """Read a bounded SolidCraft source, including its packed document form."""
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Design source exceeds 64 MiB")
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("document.json")
            if info.file_size > 32 * 1024 * 1024:
                raise ValueError("Design document exceeds 32 MiB")
            raw = archive.read(info)
    else:
        raw = path.read_bytes()
    document = json.loads(raw)
    return document if isinstance(document, dict) else {}


def design_components(document: dict) -> list[dict]:
    """Build the design's component index, including feature-owned bodies."""
    components = {str(c.get("id")): c for c in document.get("components", []) if isinstance(c, dict) and c.get("id") is not None}
    body_components = dict(document.get("body_components") or {})
    for feature in document.get("features", []):
        if not isinstance(feature, dict) or feature.get("suppressed"):
            continue
        ident = feature.get("component") or feature.get("made_component")
        if ident is None or str(ident) not in components:
            continue
        for body in feature.get("body_names") or []:
            if isinstance(body, str):
                body_components.setdefault(body, ident)
    counts = {}
    transforms = {}
    for occurrence in document.get("occurrences") or []:
        if isinstance(occurrence, dict):
            ident = str(occurrence.get("component"))
            counts[ident] = counts.get(ident, 0) + 1
            transforms[ident] = occurrence.get("transform")
    materials = document.get("materials") or {}
    rows = []
    for ident, component in components.items():
        name = component.get("name")
        if not isinstance(name, str) or not name:
            continue
        metadata = component.get("metadata") if isinstance(component.get("metadata"), dict) else {}
        bodies = [body for body, owner in body_components.items() if str(owner) == ident]
        aliases = list(dict.fromkeys([name, *bodies]))
        material = metadata.get("material") or materials.get(name) or ""
        if not material:
            values = [materials.get(body) for body in bodies if materials.get(body)]
            if values and len(set(values)) == 1:
                material = values[0]
        rows.append({"name": name, "component_name": name, "aliases": aliases,
                     "component_id": ident, "material": str(material),
                     "count": max(1, counts.get(ident, 0)), "solids": 1,
                     "occurrence_count": max(1, counts.get(ident, 0)),
                     "occurrence_transform": transforms.get(ident) if counts.get(ident) == 1 else None,
                     "library_part": bool(component.get("library_part") or metadata.get("bom_type") == "purchased" or metadata.get("virtual") or
                                          str(metadata.get("part_number") or "").upper().startswith(("ISO ", "DIN ")))})
    if not rows:
        # Older sources have named bodies but no component-ID table.
        for key in ("components", "bodies", "objects", "parts", "features"):
            value = document.get(key) or []
            iterable = value.values() if isinstance(value, dict) else value
            for item in iterable:
                if not isinstance(item, dict):
                    continue
                name = item.get("name") or item.get("label")
                if not isinstance(name, str) or not name:
                    continue
                material = item.get("material") or item.get("material_name") or (item.get("params") or {}).get("material") or ""
                rows.append({"name": name, "component_name": name, "aliases": [name],
                             "component_id": None, "material": str(material),
                             "count": item.get("count") or item.get("quantity") or 1,
                             "solids": 1, "library_part": bool(item.get("library") or item.get("library_part"))})
    return rows

def match_design_component(step_component: dict, design_rows: list[dict]) -> dict:
    """Return the design row for an imported solid, using stable public aliases.

    FreeCAD appends numeric suffixes and may replace a component name with an
    internal body label.  Callers should use this before proposing parts; an
    unmatched row is deliberately empty rather than guessed from ordering.
    """
    label = str(step_component.get("source_label") or step_component.get("name") or "").strip().casefold()
    for row in design_rows:
        names = [row.get("name"), row.get("component_name"), *(row.get("aliases") or [])]
        for value in names:
            if isinstance(value, str) and value.strip().casefold() == label:
                return row
    # FreeCAD's generated suffix is at least three digits. Short digits can
    # be part of a real part name (S1_sun, M3, 6705-ZZ).
    stem = re.sub(r"(?:\s*\(\d+\)|\d{3,})$", "", label).strip()
    if stem:
        candidates = []
        for row in design_rows:
            names = [row.get("name"), row.get("component_name"), *(row.get("aliases") or [])]
            if any(isinstance(v, str) and v.casefold().strip() == stem for v in names):
                candidates.append(row)
        if len(candidates) == 1:
            return candidates[0]
    return {}


def match_components(components: list[dict], document: dict) -> list[dict]:
    """Attach authoritative design identity and material to STEP solids.

    Unmatched solids have no trustworthy design identity and are omitted.
    """
    rows = design_components(document)
    matched = {}
    for source in components:
        component = dict(source)
        row = match_design_component(component, rows)
        if not row:
            continue
        component["import_label"] = component["name"]
        component["name"] = row["name"]
        component["design_name"] = row["name"]
        component["material"] = row.get("material", "")
        component["material_given"] = bool(row.get("material"))
        component["library_part"] = bool(row.get("library_part"))
        component["count"] = max(int(component.get("count", 1)), int(row.get("count", 1)))
        component["solids"] = max(1, int(source.get("solids", 1)))
        component["design_component_id"] = row.get("component_id")
        component["occurrence_transform"] = row.get("occurrence_transform")
        component["occurrence_count"] = row.get("occurrence_count", 1)
        # A design occurrence explicitly instantiates the same component ID.
        # The invariant is corroboration for those copies, never a generic
        # deduplication key for unrelated same-labelled solids.
        variant = (component.get("congruence_id") if int(row.get("count", 1)) > 1
                   else None) or component.get("shape_hash") or round(component.get("volume_mm3", 0), 3)
        previous = matched.get(row["name"])
        if previous is None:
            component["geometry_variants"] = [variant]
            matched[row["name"]] = component
            continue
        if variant not in previous["geometry_variants"]:
            previous["geometry_variants"].append(variant)
        previous["solids"] = max(previous["solids"], len(previous["geometry_variants"]), component["solids"])
        previous["count"] = max(previous["count"], component["count"])
    return list(matched.values())


def design_features(document: dict, component: str) -> list[dict]:
    """Preserve explicit hole and thread callouts associated with a component."""
    found = []
    body_components = document.get("body_components") or {}
    owner_id = str(body_components.get(component, ""))
    names = {str(c.get("id")): str(c.get("name")) for c in document.get("components", []) if isinstance(c, dict)}
    if not owner_id:
        for ident, name in names.items():
            if name == component:
                owner_id = ident
                break
    body_aliases = {body for body, ident in body_components.items() if str(ident) == owner_id}
    parameters = {p["name"]: p.get("expr") for p in document.get("params", [])
                  if isinstance(p, dict) and isinstance(p.get("name"), str)}
    def walk(value, owner=""):
        if isinstance(value, dict):
            current = str(value.get("name") or value.get("label") or owner)
            kind = str(value.get("type") or value.get("kind") or value.get("operation") or "").lower()
            target = str(value.get("component") or value.get("body") or value.get("target") or value.get("owner") or "")
            targets = value.get("target_bodies") or value.get("participants") or []
            matched = (target == component or owner == component or component in targets or
                       target in body_aliases or owner in body_aliases or
                       (owner_id and target == owner_id) or names.get(target) == component)
            if kind in {"solid.hole", "solid.thread", "hole", "thread"} and matched and not value.get("suppressed"):
                feature = {k: v for k, v in value.items() if isinstance(v, (str, int, float, bool, list, dict))}
                params = feature.get("params") or feature.get("parameters")
                if isinstance(params, dict):
                    feature.update({k: v for k, v in params.items() if k not in feature})
                feature["type"] = kind
                if "designation" in feature and "size" not in feature:
                    feature["size"] = feature["designation"]
                for field in ("depth", "diameter"):
                    if field in feature:
                        number = _quantity(feature[field], parameters)
                        if number is not None:
                            feature[field + "_mm"] = number
                found.append(feature)
            for child in value.values():
                if isinstance(child, (dict, list)):
                    walk(child, current)
        elif isinstance(value, list):
            for child in value:
                walk(child, owner)
    walk(document)
    holes_by_id = {str(f.get("id")): f for f in found if f.get("type") in {"hole", "solid.hole"}}
    for feature in found:
        if feature.get("type") not in {"thread", "solid.thread"} or feature.get("depth_mm") is not None:
            continue
        referenced = {match.group(1) for label in feature.get("face_names") or []
                      if isinstance(label, str)
                      for match in [re.match(r"F(\d+):", label)] if match}
        if len(referenced) == 1 and next(iter(referenced)) in holes_by_id:
            hole = holes_by_id[next(iter(referenced))]
            depth = hole.get("depth_mm")
            if not isinstance(depth, (int, float)) or not math.isfinite(depth) or depth <= 0:
                continue
            feature["depth_mm"] = hole.get("depth_mm")
            feature["hole_diameter_mm"] = hole.get("diameter_mm")
            feature["hole_id"] = hole.get("id")
    # A periodic cut pattern is positive manufacturing intent only when the
    # same component has an unsuppressed subtractive combine consuming every
    # patterned tool body. Keep this compact; downstream geometry must still
    # corroborate the affected faces before qualifying a verdict.
    top = [f for f in document.get("features", []) if isinstance(f, dict) and not f.get("suppressed")]
    # Propagate only explicit feature-pattern references. Equal bore sizes are
    # not evidence that an uncalled-out bore is threaded.
    for pattern_feature in top:
        pattern = pattern_feature.get("pattern") or {}
        references = {str(v) for v in pattern_feature.get("features", [])}
        if pattern_feature.get("type") != "pattern" or pattern.get("type") != "circular" or not references:
            continue
        count = _quantity(pattern.get("count"), parameters)
        angle = _quantity(re.sub(r"\s*deg$", "", str(pattern.get("angle", ""))), parameters)
        origin, axis = pattern.get("origin"), pattern.get("axis")
        if (count is None or count != int(count) or not 2 <= count <= 128 or
                angle is None or abs(angle-360) > 1e-6 or
                not isinstance(origin, list) or len(origin) != 3 or
                not isinstance(axis, list) or len(axis) != 3):
            continue
        try:
            length = math.sqrt(sum(float(v)**2 for v in axis))
            if length < 1e-9: continue
            axis = [float(v)/length for v in axis]
            origin = [float(v) for v in origin]
            for feature in found:
                point = feature.get("face")
                if str(feature.get("id")) not in references or not isinstance(point, list) or len(point) != 3:
                    continue
                q = [float(point[i])-origin[i] for i in range(3)]
                cross = [axis[1]*q[2]-axis[2]*q[1], axis[2]*q[0]-axis[0]*q[2], axis[0]*q[1]-axis[1]*q[0]]
                dot = sum(q[i]*axis[i] for i in range(3))
                copies = []
                for index in range(1, int(count)):
                    theta = 2*math.pi*index/int(count); c, sn = math.cos(theta), math.sin(theta)
                    copies.append([origin[i]+q[i]*c+cross[i]*sn+axis[i]*dot*(1-c) for i in range(3)])
                feature["additional_faces"] = list(feature.get("additional_faces", []))+copies
                feature["source_pattern_id"] = pattern_feature.get("id")
        except (TypeError, ValueError):
            continue
    for pattern_feature in top:
        pattern = pattern_feature.get("pattern") or {}
        if pattern_feature.get("type") != "pattern" or pattern.get("type") != "circular":
            continue
        try:
            count = int(pattern.get("count"))
        except (TypeError, ValueError):
            continue
        tools = set(pattern_feature.get("bodies") or []) | set(pattern_feature.get("body_names") or [])
        if count < 3 or len(tools) != count or not tools:
            continue
        for combine in top:
            if (combine.get("type") != "combine" or combine.get("operation") != "cut" or
                    str(combine.get("component")) != owner_id or
                    combine.get("target") not in ({component} | body_aliases) or
                    not tools.issubset(set(combine.get("tools") or [])) or
                    not re.search(r"\b(?:tooth|teeth)\b", str(pattern_feature.get("name", "")) + " " +
                                  str(combine.get("name", "")), re.I)):
                continue
            origin, axis = pattern.get("origin"), pattern.get("axis")
            if not (isinstance(origin, list) and len(origin) == 3 and
                    isinstance(axis, list) and len(axis) == 3):
                continue
            found.append({"type": "gear_tooth_pattern", "count": count,
                          "origin": origin, "axis": axis,
                          "pattern_feature_id": pattern_feature.get("id"),
                          "combine_feature_id": combine.get("id"),
                          "pattern_name": pattern_feature.get("name"),
                          "combine_name": combine.get("name"),
                          "tool_count": len(tools), "target": component})
            break
    return found


def _quantity(value, parameters: dict, seen: frozenset[str] = frozenset()) -> float | None:
    """Resolve simple SolidCraft millimetre expressions without evaluating code."""
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if not isinstance(value, str) or len(value) > 160:
        return None
    source = re.sub(r"(?<=\d)\s*mm\b", "", value)
    try:
        node = ast.parse(source, mode="eval").body
    except SyntaxError:
        return None
    def evaluate(item):
        if isinstance(item, ast.Constant) and isinstance(item.value, (int, float)):
            return float(item.value)
        if isinstance(item, ast.Name) and item.id in parameters and item.id not in seen:
            return _quantity(parameters[item.id], parameters, seen | {item.id})
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, (ast.UAdd, ast.USub)):
            right = evaluate(item.operand)
            return (right if isinstance(item.op, ast.UAdd) else -right) if right is not None else None
        if isinstance(item, ast.BinOp) and isinstance(item.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left, right = evaluate(item.left), evaluate(item.right)
            if left is None or right is None or (isinstance(item.op, ast.Div) and right == 0):
                return None
            return (left + right if isinstance(item.op, ast.Add) else left - right if isinstance(item.op, ast.Sub)
                    else left * right if isinstance(item.op, ast.Mult) else left / right)
        return None
    result = evaluate(node)
    return result if result is not None and math.isfinite(result) else None


def extract_components(step: Path, destination: Path, document: dict | None = None) -> list[dict]:
    """Import whole-model STEP and export each unique one-solid component."""
    import FreeCAD as App
    import Part
    eligible = None
    design_rows = []
    if document is not None:
        from .parts import propose
        design_rows = design_components(document)
        # A design-stage proposal supplies only candidate names. The measured
        # solid volume and final true/false selection are decided after export.
        eligible = set(propose(design_rows))
    destination.mkdir(parents=True, exist_ok=True)
    doc = App.newDocument("MachiningExtract")
    try:
        try:
            import Import
            Import.insert(str(step), doc.Name)
            doc.recompute()
            def label_for(obj):
                # Import.insert puts anonymous SOLID children under the named
                # STEP PRODUCT group. That parent is the design identity.
                if not re.fullmatch(r"SOLID\d*|COMPOUND\d*", obj.Label, re.I):
                    return obj.Label
                queue = list(obj.InList)
                visited = set()
                while queue:
                    parent = queue.pop(0)
                    if parent.Name in visited:
                        continue
                    visited.add(parent.Name)
                    if not re.fullmatch(r"SOLID\d*|COMPOUND\d*", parent.Label, re.I):
                        return parent.Label
                    queue.extend(parent.InList)
                return obj.Label
            candidates = [(label_for(o), o.Shape) for o in doc.Objects
                          if hasattr(o, "Shape") and not o.Shape.isNull() and len(o.Shape.Solids) == 1
                          and not any(hasattr(child, "Shape") and not child.Shape.isNull()
                                      and len(child.Shape.Solids) == 1 for child in o.OutList)]
        except Exception:
            candidates = []
        if not candidates:
            whole = Part.Shape()
            whole.read(str(step))
            candidates = [("Part %d" % (i + 1), solid) for i, solid in enumerate(whole.Solids)]
        out = []
        seen: dict[tuple[str, str], dict] = {}
        congruent: dict[tuple[str, str], list[tuple[object, str]]] = {}
        names: set[str] = set()
        for index, (label, shape) in enumerate(candidates):
            if len(shape.Solids) != 1 or shape.Volume <= 0:
                continue
            if eligible is not None:
                matched = match_design_component({"source_label": label}, design_rows)
                if matched.get("name") not in eligible:
                    continue
            # STEP occurrences can serialize the same solid with different
            # BREP bytes after placement. Invariants only prefilter the later
            # bidirectional Boolean congruence proof.
            signature_data = [round(shape.Volume, 4), round(shape.Area, 4),
                              sorted(round(face.Area, 4) for face in shape.Faces),
                              sorted(round(edge.Length, 4) for edge in shape.Edges)]
            signature = hashlib.sha256(json.dumps(signature_data, separators=(",", ":")).encode()).hexdigest()
            box = shape.BoundBox
            center = App.Vector((box.XMin + box.XMax) / 2, (box.YMin + box.YMax) / 2, (box.ZMin + box.ZMax) / 2)
            local = shape.copy()
            local.translate(-center)
            rotation = App.Rotation()
            cylinders = []
            for face in local.Faces:
                surface = face.Surface
                if hasattr(surface, "Radius") and hasattr(surface, "Axis"):
                    cylinders.append((face.Area, surface.Axis))
            if cylinders:
                axis = max(cylinders, key=lambda row: row[0])[1]
                if axis.z < 0:
                    axis = -axis
                rotation = App.Rotation(axis, App.Vector(0, 0, 1))
                local.rotate(App.Vector(0, 0, 0), rotation.Axis, math.degrees(rotation.Angle))
            brep = destination / (".shape-" + uuid.uuid4().hex + ".brep")
            try:
                local.exportBrep(str(brep))
                digest = hashlib.sha256(brep.read_bytes()).hexdigest()
            finally:
                brep.unlink(missing_ok=True)
            name = re.sub(r"\s+", " ", str(label or "Part %d" % (index + 1))).strip()[:120]
            name = re.sub(r"\s+(?:\(\d+\)|#\d+)$", "", name)
            stem = re.sub(r"\d{3,}$", "", name).strip() or name
            canonical = shape.copy()
            canonical.Placement = App.Placement()
            congruence_id = digest
            key = (stem, signature)
            group = congruent.setdefault(key, []) if stem == name or key in congruent else []
            for prior_shape, prior_id in group:
                try:
                    tolerance = max(1e-6, canonical.Volume * 1e-9)
                    forward = canonical.cut(prior_shape)
                    reverse = prior_shape.cut(canonical)
                    if (canonical.isValid() and prior_shape.isValid() and
                            not forward.isNull() and forward.isValid() and
                            not reverse.isNull() and reverse.isValid() and
                            forward.Volume <= tolerance and reverse.Volume <= tolerance):
                        congruence_id = prior_id
                        break
                except Exception:
                    continue
            else:
                # Numeric FreeCAD suffixes only inherit an established base
                # product. This avoids comparing unrelated numbered hardware.
                if stem != name and key not in congruent:
                    group = []
                group.append((canonical, digest))
            identity = (name, digest)
            if identity in seen:
                seen[identity]["count"] += 1
                continue
            if name in names:
                name = "%s (%s)" % (name[:106], digest[:8])
            names.add(name)
            slug = hashlib.sha256(name.encode("utf-8")).hexdigest()[:20]
            target = destination / (slug + ".step")
            local.exportStep(str(target))
            row = {"name": name, "source_label": str(label), "count": 1, "solids": 1, "shape_hash": digest,
                   "geometry_signature": signature,
                   "congruence_id": congruence_id,
                   "step": str(target), "translation_mm": [center.x, center.y, center.z],
                   "rotation_matrix": [[v.x, v.y, v.z] for v in
                                       (rotation.multVec(App.Vector(1, 0, 0)),
                                        rotation.multVec(App.Vector(0, 1, 0)),
                                        rotation.multVec(App.Vector(0, 0, 1)))],
                   "volume_mm3": shape.Volume}
            seen[identity] = row
            out.append(row)
        return out
    finally:
        App.closeDocument(doc.Name)
