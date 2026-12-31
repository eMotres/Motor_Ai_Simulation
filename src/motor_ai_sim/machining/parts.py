"""Component selection shared by the API and the FreeCAD worker."""
from __future__ import annotations
import re
from typing import Any

PURCHASED = re.compile(r"(?:^|[ _-])(?:o[ _-]?rings?|seals?|inserts?)(?:$|[ _-])|shaft[ _-]*seal|screw|bolt|nut|bearing(?![_ ]*cap)|connector|board|resistor|washer|fastener|dowel|(?:^|[_ ]+)pin\b|magnet(?![_ ]*carrier)|coil|insulat|laminat|pcb|capacitor|diode|wire|winding|stator(?![_ ]*holder)|(?:^|[_ ]+)rotor(?![_ ]*hub)|sheet|core|encoder[_ ]ring\b(?![_ ]*carrier)|ring_gap|gap[_ ]pad|spring|^ring$|(?:^|[_ ])(?:iso|din)\b|^R_\d|^C_\d|^L_\d|^SOT|^SOIC|^WQFN|^TSSOP|^HTQFP|^WSON|^PG-|^D_S|^LED_|^Crystal_|^Molex_|^CONN-|^app_tmp|^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
METALS = re.compile(r"alumin|aluminium|steel|stainless|6061|bronze|brass|titanium|copper alloy|\b(?:7075|2024|40Cr|42CrMo4|C45|Cr12\w*|SKD11|S235\w*|S355\w*|Q235\w*|1\.\d{4})\b|\b45#|\bPOM\b|\bPEEK\b", re.I)
OWN_SHAPE = re.compile(r"shaft|holder|heatsink|heat sink|housing|carrier|sun|planet|hub|clamp|cover|cap|cheek|plate|tube|gear", re.I)


def valid_name(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 120 and value.strip() == value and all(c.isprintable() for c in value)

def propose(components: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out = {}
    for c in components:
        name = str(c.get("name") or c.get("component") or "")
        material = str(c.get("material") or "").strip()
        try:
            count = int(c.get("count") or c.get("quantity") or 1)
        except (ValueError, TypeError):
            count = 999
        if not valid_name(name):
            continue
        # A missing material is a proposal candidate when the geometry is a
        # single solid.  The worker records the assumption explicitly; it is
        # never silently presented as a specified alloy.
        material_missing = not material
        geometry_candidate = bool(c.get("solids", 1) == 1 and c.get("volume_mm3", 1) > 1)
        own = bool(OWN_SHAPE.search(name) or re.match(r"^S\d+_ring$", name, re.I))
        yes = bool((METALS.search(material) or (material_missing and geometry_candidate and own))
                   and not PURCHASED.search(name) and not c.get("library_part")
                   and count <= 12 and c.get("solids", 1) == 1)
        if PURCHASED.search(name) or c.get("library_part") or not (own or METALS.search(material)):
            continue
        shown_material = material
        out[name] = {"machined": yes, "material": shown_material,
                     "material_given": not material_missing}
    return out

def normalize(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict): return {}
    if len(value) > 500:
        return {}
    return {str(k): {"machined": v.get("machined") is True and not PURCHASED.search(str(k)), "material": str(v.get("material") or "")[:120],
                     "material_given": bool(str(v.get("material") or "").strip())}
            for k, v in value.items() if valid_name(k) and isinstance(v, dict)}


def part_id(name: str) -> str:
    """Stable URL-safe key; names may contain slashes and are never paths."""
    import hashlib
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:20]
