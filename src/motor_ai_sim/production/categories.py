"""Part categories of a production's BOM (owner 2026-11-30): what a part IS for ordering - a machined part, a lamination, magnets, coils,
copper plates, FR4 insulation, bolts, everything else.

The list is DATA (``CATEGORIES``): one more category is one more row here (and nothing in a stored production, because a part keeps only the
category id; an id that is no longer in the list reads as ``other``).  A category is never written for the editor: ``proposal`` is a
suggestion from the name, the material, the spec and the kind of the part, shown as a proposal and applied only when an editor accepts it.
A part no rule recognises is ``other`` with no reason - never a guess presented as a fact."""
from __future__ import annotations

import re
from typing import Optional

#: (id, English label, Chinese label, colour).  The colour is only a marker: the label always goes with it.  ``dxf`` = the order package
#: also carries the DXF files of the part (laser cutting).
CATEGORIES: tuple[dict, ...] = (
    {"id": "cnc", "en": "CNC parts", "zh": "数控加工件", "colour": "#2563eb", "dxf": False},
    {"id": "lamination", "en": "Lamination", "zh": "叠片", "colour": "#7c3aed", "dxf": True},
    {"id": "magnet", "en": "Magnets", "zh": "磁钢", "colour": "#dc2626", "dxf": True},
    {"id": "coil", "en": "Coils", "zh": "线圈", "colour": "#ea580c", "dxf": False},
    {"id": "copper_plate", "en": "Copper plates", "zh": "铜板", "colour": "#b45309", "dxf": True},
    {"id": "fr4_insulation", "en": "FR4 insulation", "zh": "FR4 绝缘件", "colour": "#16a34a", "dxf": False},
    {"id": "fastener", "en": "Bolts and fasteners", "zh": "螺栓紧固件", "colour": "#64748b", "dxf": False},
    {"id": "other", "en": "Everything else", "zh": "其他", "colour": "#9ca3af", "dxf": False},
)
DEFAULT_CATEGORY = "other"


#: the coating PROPOSED for a category (owner 2026-11-30): shown in the BOM and editable, never written to a part by itself
COATING_PROPOSALS = {
    "cnc": {"en": "Anodizing, grey RAL 7033", "zh": "阳极氧化，灰色 RAL 7033"},
    "magnet": {"en": "Epoxy", "zh": "环氧涂层"},
}


def known_ids() -> tuple[str, ...]:
    return tuple(c["id"] for c in CATEGORIES)


def normalize(value) -> Optional[str]:
    """A stored category id as it is read: a known id, or None for none / an id that has left the list."""
    v = str(value or "").strip()
    return v if v in known_ids() else None


def wants_dxf(category: Optional[str]) -> bool:
    return any(c["id"] == category and c["dxf"] for c in CATEGORIES)


# (category, reason, pattern) in priority order: the first rule that matches decides.  Words in English and Chinese; matched on the name,
# the material and the spec together.  Short ASCII words are bounded so "nut" is not found in "minute".
_RULES: tuple[tuple[str, str, "re.Pattern[str]"], ...] = tuple((c, r, re.compile(p, re.I)) for c, r, p in (
    ("fastener", "name or spec says bolt / screw / nut / washer", r"\b(bolts?|screws?|nuts?|washers?|rivets?|studs?|dowels?|circlips?)\b|\bM\d{1,2}\s*[x×]\s*\d|螺栓|螺钉|螺母|垫圈|铆钉|销钉|卡簧"),
    ("coil", "name says magnet wire / enamelled wire", r"magnet wire|enamel(l)?ed wire|漆包线"),
    ("magnet", "name or material says magnet / NdFeB / a magnet grade", r"\bmagnets?\b(?!\s*wire)|ndfeb|\bN\d{2}[A-Z]{1,2}\b|磁钢|磁铁|钕铁硼"),
    ("fr4_insulation", "name or material says FR4 / insulation", r"\bfr-?4\b|insulat|slot liner|环氧|绝缘"),
    ("copper_plate", "name says a copper plate / bar / busbar", r"copper\s*(plate|bar|ring|sheet)|busbar|bus bar|铜板|铜排|铜片|铜环"),
    ("lamination", "name or material says lamination / stack / electrical steel", r"laminat|lamination|silicon steel|electrical steel|\bstack\b|\bstator core\b|\brotor core\b|硅钢|叠片|冲片|铁芯"),
    ("coil", "name says coil / winding / magnet wire", r"\bcoils?\b|winding|magnet wire|enamel(l)?ed wire|线圈|绕组|漆包线"),
))
_MACHINED = re.compile(r"\b(shaft|housing|flange|end cap|endcap|cover|hub|adapter|bracket|spacer|bushing|sleeve|plate|ring)\b|\b(6061|7075|5052|40cr|1045|304|316|aluminum|aluminium|stainless)\b|"
                       r"轴|壳体|法兰|端盖|盖板|衬套|隔套|铝|不锈钢|机加工|数控", re.I)


def _text(part: dict) -> str:
    def both(v):
        return " ".join(str(v.get(k) or "") for k in ("en", "zh")) if isinstance(v, dict) else str(v or "")
    return " ".join([both(part.get("name")), both(part.get("material_i18n")), str(part.get("material") or ""), both(part.get("spec_i18n")),
                     str(part.get("spec") or "")])


def proposal(part: dict) -> tuple[str, Optional[str]]:
    """``(category id, reason)`` suggested for a part; ``("other", None)`` when no rule recognises it."""
    text = _text(part)
    for category, reason, rx in _RULES:
        if rx.search(text):
            return category, reason
    if str(part.get("kind") or "") == "made" and _MACHINED.search(text):
        return "cnc", "a made part named / of a material that is machined"
    return DEFAULT_CATEGORY, None


def describe(part: dict) -> dict:
    """What the BOM shows for one part: the stored category (or None), the proposal with its reason, and the effective category."""
    stored = normalize(part.get("category"))
    cat, reason = proposal(part)
    effective = stored or cat
    return {"category": stored, "proposed": cat, "reason": reason, "effective": effective, "source": "manual" if stored else ("proposal" if reason else "none"),
            "coating_proposed": COATING_PROPOSALS.get(effective)}
