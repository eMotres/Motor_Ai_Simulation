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
    {"id": "lamination", "en": "Lamination", "zh": "叠片", "colour": "#7c3aed", "dxf": True, "laser": False},
    {"id": "magnet", "en": "Magnets", "zh": "磁钢", "colour": "#dc2626", "dxf": True},
    {"id": "coil", "en": "Coils", "zh": "线圈", "colour": "#ea580c", "dxf": False},
    {"id": "copper_plate", "en": "Copper plates", "zh": "铜板", "colour": "#b45309", "dxf": True, "laser": True},
    {"id": "fr4_insulation", "en": "FR4 insulation", "zh": "FR4 绝缘件", "colour": "#16a34a", "dxf": True, "laser": True},
    {"id": "fastener", "en": "Bolts and fasteners", "zh": "螺栓紧固件", "colour": "#64748b", "dxf": False},
    # circuit boards (owner 2026-12-25): ordered from a recorded file set (Gerber, BOM, placement), never from single files (``board_sets.py``)
    {"id": "board", "en": "Circuit boards", "zh": "电路板", "colour": "#0d9488", "dxf": False, "laser": False},
    # 3-D printed parts (owner 2026-12-17: «это должно быть категория 3d printed»): no DXF, not laser cut; a supplier sees them only when
    # its company holds the category, like every other one
    {"id": "print3d", "en": "3D printed parts", "zh": "3D 打印件", "colour": "#0891b2", "dxf": False, "laser": False},
    # costs of the ORDER that are not components (owner 2026-12-22): coil tooling, machine set-up.  A service line is a BOM line like the others, but
    # it is no part of the motor: never in part counts, the assembly, the 3-D view, the checklist or a nesting (``is_service``)
    {"id": "tooling_setup", "en": "Tooling and setup", "zh": "模具与调试", "colour": "#be185d", "dxf": False, "laser": False, "service": True},
    {"id": "other", "en": "Everything else", "zh": "其他", "colour": "#9ca3af", "dxf": False},
)
DEFAULT_CATEGORY = "other"
BOARD = "board"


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


def is_laser(category: Optional[str]) -> bool:
    """A flat part that is laser cut from sheet (copper plate, FR4 insulation): its DXFs are nested on a sheet when the order has any.  Laminations are not
    laser cut: their DXF goes into the package as it is."""
    return any(c["id"] == category and c.get("laser") for c in CATEGORIES)


def is_service(category: Optional[str]) -> bool:
    """A category of services and work (tooling, set-up), not of components."""
    return any(c["id"] == category and c.get("service") for c in CATEGORIES)


def is_service_part(part) -> bool:
    """A line whose STORED category is a service.  A proposal never makes one."""
    return isinstance(part, dict) and is_service(normalize(part.get("category")))


def service_part_ids(parts) -> set:
    return {str(p.get("id")) for p in parts or [] if is_service_part(p)}


def components_first(rows, parts) -> list:
    """The rows of the MOTOR list as they are read and numbered: every component, then the services and work (owner 2026-12-22); the list order is
    kept inside both, so a list without such lines is unchanged."""
    service = service_part_ids(parts)
    return sorted((r for r in rows or [] if isinstance(r, dict)), key=lambda r: str(r.get("part_id")) in service)


# What a proposal reads (owner / coordinator 2026-11-30, after the first run on real data): the NAME and the MATERIAL of the part, never its
# specification (a specification names neighbouring parts and screw holes).  Whole words only, so "coil" is not found inside another word.
# Rules that fit are collected; exactly one decides, two different ones are "ambiguous" (-> other).  A part of kind assembly gets no proposal,
# a printed circuit board is a board and no coil.
_NAME_RULES: tuple[tuple[str, str, "re.Pattern[str]"], ...] = tuple((c, r, re.compile(p, re.I)) for c, r, p in (
    ("magnet", "the name or material says magnet / NdFeB / a magnet grade", r"\bmagnets?\b(?!\s*wire)|ndfeb|\bN\d{2}[A-Z]{1,2}\b|磁钢|磁铁|钕铁硼"),
    ("fr4_insulation", "the name or material says FR4 / insulation", r"\bfr-?4\b|\binsulat\w*|\bslot liners?\b|\bnomex\b|环氧板|绝缘"),
    ("copper_plate", "the name says a copper plate / bar / busbar", r"\bcopper\s*(plates?|bars?|rings?|sheets?)\b|\bbus\s?bars?\b|铜板|铜排|铜片|铜环"),
    ("lamination", "the name or material says lamination / stack / electrical steel", r"\blaminations?\b|\bsilicon steel\b|\belectrical steel\b|\bstacks?\b|\b(stator|rotor) core\b|硅钢|叠片|冲片|铁芯"),
    ("print3d", "the name or material says 3-D printed / SLS / MJF / FDM / PA12 / resin",
     r"\b3-?d[\s-]?print\w*|\b(sls|mjf|fdm|sla)\b|\bpa-?12\b|\bresin\b|3D\s?打印|三维打印|光敏树脂"),
    ("coil", "the name says coil / winding / magnet wire", r"\bcoils?\b|\bwindings?\b|\bmagnet wire\b|\benamel(l)?ed wire\b|线圈|绕组|漆包线"),
))
#: a bought part is a fastener only by its NAME: a screw / bolt / nut / washer or a standard part (DIN / ISO / GB)
_FASTENER = re.compile(r"\b(bolts?|screws?|nuts?|washers?|rivets?|studs?|dowels?|circlips?|set screws?)\b|\b(DIN|ISO|GB)\s?\d|螺栓|螺钉|螺母|垫圈|铆钉|销钉|卡簧", re.I)
#: a circuit board is its own kind of part: never a coil, never classified by the words around it
_BOARD = re.compile(r"\bpcbs?\b|\bcircuit boards?\b|电路板|线路板", re.I)
#: a machined metal (with the names of parts that are machined): a MADE part of one, with none of the sheet / lamination words, is CNC
_METAL = re.compile(r"\b(al|alu|aluminum|aluminium|6061|7075|5052|2024|steel|stainless|ss|40cr|45#|1045|304|316|ti|titanium|brass|bronze|cu|copper)\b|铝|钢|不锈钢|钛|黄铜|铜", re.I)
_NOT_MACHINED = re.compile(r"\b(silicon|electrical)\s+steel\b|\blaminat\w*|\bsheets?\b|硅钢", re.I)
_MACHINED_NAME = re.compile(r"\b(shaft|housing|holder|flange|end cap|endcap|cover|hub|adapter|bracket|spacer|bushing|sleeve|fitting|plate|ring|cap|block|base|mount|manifold)\b|轴|壳体|法兰|端盖|盖板|衬套|隔套|接头|机加工|数控", re.I)


def _both(v) -> str:
    return " ".join(str(v.get(k) or "") for k in ("en", "zh")) if isinstance(v, dict) else str(v or "")


def _name(part: dict) -> str:
    return _both(part.get("name"))


def _material(part: dict) -> str:
    return " ".join([_both(part.get("material_i18n")), str(part.get("material") or "")])


def named_machined(name: str) -> bool:
    """A name of a part that is machined (shaft, housing, cover ...)."""
    return bool(_MACHINED_NAME.search(name or ""))


def proposal(part: dict) -> tuple[str, Optional[str]]:
    """``(category id, reason)`` suggested for a part; ``("other", None)`` when no rule recognises it, ``("other", "ambiguous: ...")`` when two
    rules fit.  A part of kind assembly gets no proposal; a part named a circuit board is a board, whatever else its name says.  Reads the name and the
    material, never the spec."""
    kind = str(part.get("kind") or "")
    name, material = _name(part), _material(part)
    if kind == "assembly":
        return DEFAULT_CATEGORY, None
    if _BOARD.search(name):
        return BOARD, "the name says PCB / circuit board"
    text = name + " " + material
    fits = [(c, r) for c, r, rx in _NAME_RULES if rx.search(text)]
    if kind in ("purchased", "consumable") and _FASTENER.search(name):
        fits.append(("fastener", "the name says bolt / screw / nut / washer / a standard part"))
    if len({c for c, _r in fits}) > 1:
        return DEFAULT_CATEGORY, "ambiguous: " + " / ".join(sorted({c for c, _r in fits}))
    if fits:
        return fits[0]
    if kind == "made" and not _NOT_MACHINED.search(text) and (_METAL.search(material) or _MACHINED_NAME.search(name)):
        return "cnc", "a made part of a machined metal or named like a machined part"
    return DEFAULT_CATEGORY, None


def describe(part: dict) -> dict:
    """What the BOM shows for one part: the stored category (or None), the proposal with its reason, and the effective category."""
    stored = normalize(part.get("category"))
    cat, reason = proposal(part)
    effective = stored or cat
    return {"assembly": str(part.get("kind") or "") == "assembly", "category": stored, "proposed": cat, "reason": reason, "effective": effective, "source": "manual" if stored else ("proposal" if reason else "none"),
            "coating_proposed": COATING_PROPOSALS.get(effective)}
