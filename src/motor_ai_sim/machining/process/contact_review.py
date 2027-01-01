"""Evidence-based display adjudication of accepted replay contacts.

Raw contacts are preserved. A contact point is a sampled component witness,
not a tool centre; proximity to an AABB is not proof of a boundary artefact.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import json
import math


def classify_contact(contact: dict, *, resolution_mm: float, bounds=None,
                     deep_target_cells=None) -> tuple[str, str]:
    category = contact.get("category") or contact.get("against")
    component = contact.get("component")
    penetration = contact.get("verified_penetration_mm")
    if (contact.get("physical_contact_confirmed") is True
            and isinstance(penetration, (int, float)) and not isinstance(penetration, bool)
            and math.isfinite(penetration) and math.isfinite(resolution_mm)
            and resolution_mm > 0 and penetration > resolution_mm):
        return "confirmed_physical", "independently verified penetration exceeds replay resolution"
    if category in ("clamp", "fixture", "assumed vise jaw") or contact.get("assumed_fixture"):
        return "assumed_fixture", "fixture position is assumed; sampled overlap requires clamp verification"
    if component == "cutter" and category == "part" and contact.get("sampled_target_cells") is not None:
        if deep_target_cells == 0:
            return "target_surface_grid", "target voxels were swept, but the saved STEP-triangle depth check found no removal beyond one replay cell"
        return "target_removal_unresolved", "target cells were swept; deep-target evidence is unavailable or positive"
    if component in ("holder", "nut", "collet", "spindle_nose") and contact.get("assumed_geometry"):
        return "assumed_assembly", "sampled envelope uses assumed axial placement or assembly contour; physical clearance unverified"
    if component == "shank" and category in ("stock", "part"):
        if contact.get("assumed_geometry"):
            return "shank_geometry_unresolved", "shank or free-length geometry is assumed"
        return "shank_clearance_unresolved", "selected shank sample touches remaining material; axial boundary or neck and exact path clearance is unverified"
    if category in ("stock", "part", "remaining stock"):
        return "unresolved_material_contact", "material overlap reported without sufficient independent path and component provenance"
    return "unknown", "insufficient provenance for a physical contact claim"


def audit_process(path: str | Path) -> dict:
    source = Path(path)
    process = json.loads(source.read_text(encoding="utf-8"))
    resolution = float(process.get("resolution_mm", 0.2))
    deep = ((process.get("calculation") or {}).get("volume_check") or {}).get("target_cells_removed_beyond_one_cell")
    rows = []
    counts = Counter()
    for index, raw in enumerate(process.get("collisions", [])):
        classification, reason = classify_contact(raw, resolution_mm=resolution, deep_target_cells=deep)
        display_color = "red" if classification == "confirmed_physical" else "amber"
        counts[classification] += 1
        rows.append({"index": index, "operation_id": raw.get("operation_id"),
                     "setup_id": raw.get("setup_id"), "original": raw,
                     "classification": classification, "display_color": display_color,
                     "reason": reason})
    return {"schema_version": "round3-contact-audit-2", "source": str(source),
            "meaning": "Every raw replay contact and display adjudication; no calculation field changed.",
            "resolution_mm": resolution, "deep_target_cells": deep,
            "original_count": len(rows), "retained_count": len(rows),
            "reclassified_count": sum(r["original"].get("color") == "red" and
                                      r["display_color"] != "red" for r in rows),
            "counts": dict(counts), "contacts": rows}


def audit_manifest(manifest: str | Path, root: str | Path = ".") -> dict:
    manifest_path = Path(manifest)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    root = Path(root)
    if str(root) == ".":
        root = manifest_path.parent.parent
    parts = []
    for entry in data["parts"]:
        audit = audit_process(root / entry["process_path"])
        audit["slug"] = entry["slug"]
        parts.append(audit)
    totals = Counter()
    for part in parts:
        totals.update(part["counts"])
    return {"schema_version": "round3-contact-audit-table-2",
            "meaning": "Eight accepted sidecars audited without replay or field mutation.",
            "parts": parts, "totals": dict(totals),
            "original_count": sum(p["original_count"] for p in parts),
            "retained_count": sum(p["retained_count"] for p in parts),
            "reclassified_count": sum(p["reclassified_count"] for p in parts)}
