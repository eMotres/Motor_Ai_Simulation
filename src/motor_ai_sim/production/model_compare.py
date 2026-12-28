"""What changed between two versions of the assembly model (owner 2026-12-04, the production 3D tab).

``solid_rows`` lists the solids of a STEP exactly as ``step_glb`` enumerates them (the GLB nodes are ``Part_<n>``, n = 1, 2, ... in that order), with the component
label, the assembly path, the volume, the bounding box and the centroid; ``compare`` matches the solids of the previous version with those of the new one and names
the changed, the added and the removed.  Only the matching is pure (no OCC): it is what the tests drive with small hand-made rows.

Matching, in this order (a solid is used once):
  1. same assembly path + label + signature              -> unchanged
  2. same signature (volume, size, centroid), any name   -> unchanged (renamed or moved in the tree)
  3. same path + label, the signature differs            -> changed (the nearest centroid first, so repeated names pair up sensibly)
  4. what is left of the new model                       -> added;  what is left of the old one -> removed
The signature rounds the volume to 4 significant digits and the size and the centroid to 0.01 mm: a re-export of the same body does not read as a change."""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

SCHEMA = "motres-cad-solids/1"
CHANGES_SCHEMA = "motres-cad-changes/1"


def signature(row: dict) -> str:
    b = row.get("bbox") or [0, 0, 0, 0, 0, 0]
    size = [round(abs(float(b[i + 3]) - float(b[i])), 2) for i in range(3)]
    c = [round(float(x), 2) + 0.0 for x in (row.get("centroid") or [0, 0, 0])]      # + 0.0: "-0.0" and "0.0" are one place
    return "v%.4g|s%s|c%s" % (float(row.get("volume") or 0.0), size, c)


def _key(row: dict) -> tuple:
    return (tuple(str(x) for x in (row.get("path") or [])), str(row.get("label") or ""))


def _dist(a: dict, b: dict) -> float:
    return math.dist([float(x) for x in a.get("centroid") or [0, 0, 0]], [float(x) for x in b.get("centroid") or [0, 0, 0]])


def compare(old: List[dict], new: List[dict]) -> Dict[str, List[Any]]:
    """``{unchanged, changed, added, removed}`` as lists of rows: ``changed`` holds the NEW rows, ``removed`` the OLD ones."""
    old_left, new_left = list(range(len(old))), list(range(len(new)))
    unchanged: List[dict] = []

    def take(pairs):
        for i, j in pairs:
            unchanged.append(new[j])
            old_left.remove(i)
            new_left.remove(j)

    # 1. path + label + signature
    index: Dict[tuple, List[int]] = defaultdict(list)
    for i in old_left:
        index[(_key(old[i]), signature(old[i]))].append(i)
    pairs = []
    for j in new_left:
        bucket = index.get((_key(new[j]), signature(new[j])))
        if bucket:
            pairs.append((bucket.pop(0), j))
    take(pairs)
    # 2. signature alone
    index = defaultdict(list)
    for i in old_left:
        index[signature(old[i])].append(i)
    pairs = []
    for j in new_left:
        bucket = index.get(signature(new[j]))
        if bucket:
            pairs.append((bucket.pop(0), j))
    take(pairs)
    # 3. same path + label, another signature: changed
    changed: List[dict] = []
    by_key: Dict[tuple, List[int]] = defaultdict(list)
    for i in old_left:
        by_key[_key(old[i])].append(i)
    for j in list(new_left):
        bucket = by_key.get(_key(new[j]))
        if not bucket:
            continue
        i = min(bucket, key=lambda k: _dist(old[k], new[j]))
        bucket.remove(i)
        changed.append(new[j])
        old_left.remove(i)
        new_left.remove(j)
    return {"unchanged": unchanged, "changed": changed, "added": [new[j] for j in new_left], "removed": [old[i] for i in old_left]}


def display_name(row: dict) -> str:
    label = str(row.get("label") or "").strip()
    if label:
        return label
    path = row.get("path") or []
    return str(path[-1]) if path else "Solid"


def grouped_names(rows: List[dict]) -> List[Dict[str, Any]]:
    """``[{name, count}]`` with the repeated solids of one name counted once ("FR4 disc", count 4), in the order the names first appear."""
    counts = Counter(display_name(r) for r in rows)
    out, seen = [], set()
    for r in rows:
        n = display_name(r)
        if n not in seen:
            seen.add(n)
            out.append({"name": n, "count": counts[n]})
    return out


def changes_document(old: List[dict], new: List[dict], from_version: str, to_version: str) -> dict:
    """The ``changes.json`` the viewer reads: the node ids to highlight, the names grouped, the removed ones listed (they are not in the new model)."""
    r = compare(old, new)
    return {
        "schema": CHANGES_SCHEMA, "from": from_version, "to": to_version,
        "counts": {"changed": len(r["changed"]), "added": len(r["added"]), "removed": len(r["removed"]), "unchanged": len(r["unchanged"])},
        "changed": [x["id"] for x in r["changed"]], "added": [x["id"] for x in r["added"]],
        "changed_names": grouped_names(r["changed"]), "added_names": grouped_names(r["added"]),
        "removed_names": grouped_names(r["removed"]),
        "removed": [{"label": display_name(x), "path": list(x.get("path") or []), "bbox": x.get("bbox")} for x in r["removed"]],
    }


def solids_document(rows: List[dict], version: str, step_sha256: Optional[str] = None) -> dict:
    return {"schema": SCHEMA, "version": version, **({"step_sha256": step_sha256} if step_sha256 else {}), "solids": rows}


def solid_rows(step_path: str, coloured: bool) -> List[dict]:
    """The solids of a STEP in the order ``step_glb`` numbers its GLB nodes (``Part_<n>``; one solid is plainly ``Part``).  ``coloured`` = the GLB came from the colour
    path (component names and the assembly path are read); otherwise the plain path's enumeration (no names).  Needs cadquery / OCP (the API image has them)."""
    import cadquery as cq
    from motor_ai_sim.production import step_glb

    if coloured:
        found = step_glb.coloured_solids(step_path, with_paths=True, always=True) or []
        items = [(e[0], e[2], list(e[3])) for e in found]
    else:
        wp = cq.importers.importStep(step_path)
        shapes = [v for v in wp.vals() if hasattr(v, "Solids")]
        solids = [s for sh in shapes for s in sh.Solids()] or shapes
        items = [(s, "", []) for s in solids]
    rows = []
    for i, (solid, label, path) in enumerate(items, 1):
        bb, c = solid.BoundingBox(), solid.Center()
        rows.append({"id": "Part_%d" % i if len(items) > 1 else "Part", "label": label, "path": path,
                     "volume": round(float(solid.Volume()), 3),
                     "bbox": [round(bb.xmin, 3), round(bb.ymin, 3), round(bb.zmin, 3), round(bb.xmax, 3), round(bb.ymax, 3), round(bb.zmax, 3)],
                     "centroid": [round(c.x, 3), round(c.y, 3), round(c.z, 3)]})
    return rows
