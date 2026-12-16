# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""THE part tree of a motor: one data source, used everywhere (owner 2026-10-15: "one part tree everywhere").

Geometry (Full), Materials (Full), the 3-D model viewer, the component card ``parts`` and the BOM export all read their part
list from :func:`part_tree`.  Same part ids, same names (EN and zh-CN), same order and the same grouping everywhere:

    Stator / Winding / Rotor / Magnets / Shaft / Housing & holders / Bearings / Electronics / Fasteners  (+ Other)

The rows come from :func:`motor_ai_sim.modules.motor_mass.full_part_list` (the CAD bill of materials of the built model with the
ACTIVE electromagnetic parts mapped onto it - ``em: true`` marks a part the electromagnetic simulation uses).  This module only
adds what every surface needs to agree on: the group of a part, its position, its two names and the viewer nodes that draw
it (``glb`` = the ``family`` of the GLB groups, so a selection in the tree highlights the part in the 3-D viewer).

Read-only; nothing here is solved or written.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

#: (group id, English name, zh-CN name), in display order
GROUPS: Tuple[Tuple[str, str, str], ...] = (
    ("stator", "Stator", "定子"),
    ("winding", "Winding", "绕组"),
    ("rotor", "Rotor", "转子"),
    ("magnets", "Magnets", "磁钢"),
    ("shaft", "Shaft", "轴"),
    ("housing", "Housing & holders", "外壳与支架"),
    ("bearings", "Bearings", "轴承"),
    ("electronics", "Electronics", "电子部件"),
    ("fasteners", "Fasteners", "紧固件"),
    # the GEARBOX's own groups (owner 2026-11-30: the gearbox in the same tree): a motor never has a part in them, so a motor tree never lists them
    ("gears", "Gears", "齿轮"),
    ("carriers", "Carriers & pins", "行星架与销轴"),
    ("other", "Other", "其他"),
)
GROUP_IDS: Tuple[str, ...] = tuple(g[0] for g in GROUPS)

# part id -> (group, English name, zh-CN name, viewer families (GLB ``family`` extras))
# The ORDER of this table is the order of the parts inside their group and in every flat list.
_PARTS: Tuple[Tuple[str, str, str, str, Tuple[str, ...]], ...] = (
    ("stator_core", "stator", "Stator core", "定子铁芯", ("Core",)),
    ("slot", "winding", "Winding copper", "绕组铜线", ("Coils",)),
    ("wire_insulation", "winding", "Wire enamel", "漆包线绝缘", ("Coils",)),
    ("slot_insulation", "winding", "Slot insulation", "槽绝缘", ()),
    ("insulation_ceramic", "stator", "Ceramic insulation", "陶瓷绝缘件", ("Insulation_ceramic",)),
    ("rotor_core", "rotor", "Rotor core", "转子铁芯", ("Rotor",)),
    ("sleeve", "rotor", "Retaining sleeve", "护套", ()),
    ("magnet", "magnets", "Magnets", "磁钢", ("Magnets", "Magnets_S")),
    ("shaft", "shaft", "Shaft", "轴", ("Shaft",)),
    ("carrier_front", "shaft", "Rotor carrier, front", "转子支架(前)", ("Shaft", "Rotor_holder_front")),
    ("carrier_rear", "shaft", "Rotor carrier, rear", "转子支架(后)", ("Shaft_rear", "Rotor_holder_rear")),
    ("holder_front", "housing", "Stator holder, front", "定子支架(前)", ("Holder_front",)),
    ("holder_back", "housing", "Stator holder, back", "定子支架(后)", ("Holder_back",)),
    ("holder", "housing", "Stator holder", "定子支架", ("Holder_front", "Holder_back", "Holder_bearing")),
    ("housing", "housing", "Housing sleeve", "外壳套筒", ("Housing",)),
    ("fittings", "housing", "Coolant fittings", "冷却接口", ("Fittings",)),
    ("fan", "housing", "Fan", "风扇", ("Fan",)),
    ("rings", "housing", "Glass-fibre rings", "玻璃纤维环", ("Ring_front", "Ring_back")),
    ("prop_fix", "housing", "Propeller fixing plate", "螺旋桨固定板", ("Prop_fix",)),
    ("fan_plates", "housing", "Fan plates", "风扇板", ("Fan_front", "Fan_back")),
    ("bearings", "bearings", "Bearings", "轴承", ("Bearings_front", "Bearings_front_balls", "Bearings_front_seals",
                                                    "Bearings_back", "Bearings_back_balls", "Bearings_back_seals")),
    ("board", "electronics", "Phase board", "相位板", ("PhaseBoard_FR4", "PhaseBoard_copper", "PhaseBoard_other")),
    ("board_copper", "electronics", "Phase board copper layers", "相位板铜层", ("PhaseBoard_copper",)),
    ("board_insulation", "electronics", "Phase board insulation plates", "相位板绝缘板", ("PhaseBoard_FR4",)),
    ("pins", "electronics", "Phase pins", "相位针脚", ("PhaseBoard_pins",)),
    ("screws", "fasteners", "Screws", "螺钉", ("Screws",)),
    # ---- the gearbox (gears/construction.py): ids ``gb_*``; the viewer family is the member's role in the Gears 3-D answer
    ("gb_sun", "gears", "Sun gear", "太阳轮", ("sun",)),
    ("gb_planet", "gears", "Planet gears", "行星轮", ("planet",)),
    ("gb_planet2", "gears", "Planet gears, second step", "行星轮(第二级)", ("planet2",)),
    ("gb_ring", "gears", "Ring gear", "齿圈", ("ring",)),
    ("gb_gear1", "gears", "Gear 1", "齿轮 1", ("gear1",)),
    ("gb_gear2", "gears", "Gear 2", "齿轮 2", ("gear2",)),
    ("gb_carrier_plate", "carriers", "Carrier plate", "行星架板", ("carrier_plate",)),
    ("gb_carrier_post", "carriers", "Carrier posts", "行星架立柱", ("carrier_post",)),
    ("gb_planet_pin", "carriers", "Planet pins", "行星销", ("planet_pin",)),
    ("gb_carrier_hub", "carriers", "Carrier hub", "行星架轴毂", ("carrier_hub",)),
    ("gb_planet_bearing", "bearings", "Planet bearings", "行星轮轴承", ("planet_bearing",)),
    ("gb_input_bearing", "bearings", "Input bearing", "输入轴承", ("input_bearing",)),
    ("gb_output_bearing", "bearings", "Output bearing", "输出轴承", ("output_bearing",)),
    ("gb_pair_bearing", "bearings", "Shaft bearings", "轴承(定轴级)", ("pair_bearing",)),
    ("gb_input_shaft", "shaft", "Input shaft", "输入轴", ("input_shaft",)),
    ("gb_output_shaft", "shaft", "Output shaft", "输出轴", ("output_shaft",)),
    ("gb_shaft", "shaft", "Shaft", "轴", ("shaft",)),
    ("gb_spline", "shaft", "Spline", "花键", ("spline",)),
    ("gb_key", "shaft", "Key", "键", ("key",)),
    ("gb_housing", "housing", "Gearbox housing", "减速箱壳体", ("housing",)),
    ("gb_housing_cap", "housing", "Bearing cap", "轴承盖", ("housing_cap",)),
    ("gb_flange_bolt", "fasteners", "Flange bolts", "法兰螺栓", ("flange_bolt",)),
    ("gb_flange_pin", "fasteners", "Ring pins", "齿圈销", ("flange_pin",)),
)
_BY_ID: Dict[str, Tuple[str, str, str, Tuple[str, ...]]] = {p[0]: p[1:] for p in _PARTS}
_ORDER: Dict[str, int] = {p[0]: i for i, p in enumerate(_PARTS)}
_GROUP_ORDER: Dict[str, int] = {g: i for i, g in enumerate(GROUP_IDS)}

#: Role labels (the roles of ``ComponentPart``) are not translated here; the web owns that.

_OTHER = re.compile(r"^other_")


def gearbox_part_ids() -> List[str]:
    """The ids of the gearbox's parts (``gb_*``), in tree order."""
    return [p[0] for p in _PARTS if p[0].startswith("gb_")]


def gearbox_tree() -> Dict[str, Any]:
    """The gearbox's share of THE tree for the Gears 3-D view: the groups that hold gearbox parts, the parts (id, group, names, the viewer family = the member role) and
    ``roles`` (a member role of the assembly answer -> its part id).  Same ids, names, groups and order as every other surface."""
    ids = gearbox_part_ids()
    parts = [{"id": pid, "group": group_of(pid), "names": names_of(pid), "role": families_of(pid)[0]} for pid in ids]
    present = {p["group"] for p in parts}
    return {"groups": [{"id": g, "name": {"en": en, "zh": zh}} for g, en, zh in GROUPS if g in present], "parts": parts,
            "roles": {p["role"]: p["id"] for p in parts}}


def part_ids() -> List[str]:
    """Every known part id, in tree order (the unknown ``other_*`` rows of a BOM come after them)."""
    return [p[0] for p in _PARTS]


def group_of(part_id: str) -> str:
    """The group a part belongs to; a BOM row no rule recognises (``other_<n>``) is in ``other``."""
    hit = _BY_ID.get(part_id)
    return hit[0] if hit else "other"


def names_of(part_id: str, fallback: str = "") -> Dict[str, str]:
    """``{"en", "zh"}`` of a part.  An unknown part keeps its BOM name in both languages."""
    hit = _BY_ID.get(part_id)
    if hit:
        return {"en": hit[1], "zh": hit[2]}
    return {"en": fallback or part_id, "zh": fallback or part_id}


def families_of(part_id: str) -> List[str]:
    """The viewer (GLB group ``family``) names that draw this part."""
    hit = _BY_ID.get(part_id)
    return list(hit[3]) if hit else []


def sort_key(part_id: str) -> Tuple[int, int, str]:
    """(group position, position in the table, id) - the order of every list."""
    hit = _BY_ID.get(part_id)
    if hit:
        return (_GROUP_ORDER[hit[0]], _ORDER[part_id], part_id)
    return (_GROUP_ORDER["other"], 10_000, part_id)


def card_part_name(part_id: str, fallback: str) -> str:
    """The English name a component card lists for this part (same as the tree)."""
    return names_of(part_id, fallback)["en"] if part_id in _BY_ID else fallback


#: Frameless kit (``cad_variant: frameless``, motor_mass.SCOPE_KIT): only the kit parts are in the tree - the stator, winding, rotor,
#: magnets, phase board and pins.  The simulation's shaft stand-in tube and every housing / mechanics part are not parts of the kit.
KIT_PART_IDS = ("stator_core", "slot", "wire_insulation", "slot_insulation", "rotor_core", "sleeve", "magnet", "board", "pins")


def kit_rows(rows: List[Dict[str, Any]], kit: bool) -> List[Dict[str, Any]]:
    """The rows of THE tree for this assembly variant (a full motor keeps every row)."""
    return [r for r in rows if str(r.get("key")) in KIT_PART_IDS] if kit else list(rows)


def build(rows: List[Dict[str, Any]], *, brief: bool = False, kit: bool = False) -> Dict[str, Any]:
    """Arrange ``full_part_list`` rows into the tree.

    ``brief=True`` is the form the 3-D model tab gets: ids, names, groups, order and viewer nodes only - no material, no mass
    (a viewer is not a bill of materials)."""
    parts: List[Dict[str, Any]] = []
    for r in sorted(kit_rows(rows, kit), key=lambda r: sort_key(str(r.get("key")))):
        pid = str(r.get("key"))
        nm = names_of(pid, str(r.get("name") or ""))
        item: Dict[str, Any] = {
            "id": pid, "key": pid, "group": group_of(pid), "name": nm["en"], "names": nm,
            "role": r.get("role"), "em": bool(r.get("em")), "glb": families_of(pid),
        }
        if not brief:
            for k in ("material_id", "default_material_id", "user_set", "mass_kg", "counted", "status", "basis"):
                item[k] = r.get(k)
        parts.append(item)
    present = {p["group"] for p in parts}
    groups = [{"id": g, "name": {"en": en, "zh": zh}, "parts": [p["id"] for p in parts if p["group"] == g]}
              for g, en, zh in GROUPS if g in present]
    for i, p in enumerate(parts):
        p["order"] = i
    return {"groups": groups, "parts": parts}


def part_tree(die: str, config: str, *, dies_dir: Optional[Any] = None, cad_dir: Optional[Any] = None,
              brief: bool = False) -> Dict[str, Any]:
    """The part tree of ``die`` / ``config`` (see the module doc).  Raises ``MotorMassError`` when the die is not available.

    Keys: ``die, config, source, partial, total_kg, active_kg, rotating_kg, mass_basis`` (omitted when ``brief``),
    ``groups`` and ``parts``."""
    from motor_ai_sim.modules import motor_mass as MM
    fl = MM.full_part_list(die, config, dies_dir=dies_dir, cad_dir=cad_dir)
    kit = bool(fl.get("kit"))
    out: Dict[str, Any] = {"die": die, "config": config, "source": fl["source"], "partial": fl["partial"], "kit": kit,
                           "assembly": "frameless" if kit else "full", "scope": fl.get("scope")}
    if not brief:
        out.update(total_kg=fl["total_kg"], active_kg=fl["active_kg"], rotating_kg=fl["rotating_kg"],
                   mass_basis=fl["mass_basis"])
    out.update(build(fl["parts"], brief=brief, kit=kit))
    return out
