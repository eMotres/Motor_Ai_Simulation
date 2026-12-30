"""Which cards of the library a 3-D run was calculated with.

A run names its materials and bearings, and a name does not say what stood on the card: a card that is corrected keeps its name, and another copy of the library
gives other numbers under the same names.  So every run keeps a short print of the numbers of each card it read, group by group (:func:`used`), and whoever shows
a stored result can say which card is another one today and in what (:func:`changed`).  Prints and no numbers: a card may hold values of a supplier's private paper.

Cards that a user brought with the run are not here: they travel with it, ``inputs["own_cards"]`` is their print."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .inputs import MAGNETIC_PARTS

#: raised when a group gets another field: prints of two versions are not compared
VERSION = 1
#: the fields of a card that move a stored 3-D result, under the words the page has for them
GROUPS: Dict[str, Dict[str, tuple]] = {
    "SteelMaterial": {"curve": ("bh_curve",), "losses": ("core_loss_kh", "core_loss_kc", "core_loss_ke", "core_loss_curves", "core_loss_curve_unit", "stacking_factor", "density"),
                      "conductivity": ("sigma",), "heat": ("thermal_conductivity",)},
    "MagnetMaterial": {"remanence": ("Br", "Hc", "mu_rec"), "curve": ("bh_curve",), "conductivity": ("sigma",), "heat": ("thermal_conductivity",),
                       "temperature": ("temperature_c", "alpha_br_pct_per_k", "beta_hcj_pct_per_k", "demag_model")},
    "ConductorMaterial": {"conductivity": ("sigma", "thermal_alpha"), "heat": ("thermal_conductivity",)},
    "InsulatorMaterial": {"conductivity": ("sigma", "mu_r"), "heat": ("thermal_conductivity", "thermal_conductivity_axial")},
    "CoolantMaterial": {"heat": ("density", "specific_heat", "thermal_conductivity", "kinematic_viscosity", "prandtl")},
    "BearingCard": {"size": ("type", "d", "D", "B", "d_m", "contact_angle_deg", "balls", "n_balls", "ball_d", "C0_kn"),
                    "friction": ("seals", "seal_ks1", "seal_ks2", "seal_beta", "seal_ds", "friction")},
    "Lubricant": {"viscosity": ("nu40", "nu100")},
}
#: what a card says besides: names and texts, strength, mass of parts without iron loss, limits, the heat stored while a part warms up
SILENT = {
    "SteelMaterial": ("name", "description", "form", "specific_heat", "thickness_mm", "core_loss_model", "youngs_modulus_gpa", "poisson_ratio", "yield_strength_mpa"),
    "MagnetMaterial": ("name", "description", "density", "specific_heat", "max_working_temp_c", "youngs_modulus_gpa", "poisson_ratio", "tensile_strength_mpa",
                       "compressive_strength_mpa", "grade_card"),
    "ConductorMaterial": ("name", "description", "density", "specific_heat", "wire_width_mm", "wire_height_mm", "youngs_modulus_gpa", "poisson_ratio", "yield_strength_mpa"),
    "InsulatorMaterial": ("name", "description", "density", "specific_heat", "tensile_strength_mpa", "youngs_modulus_gpa", "max_service_temp_c",
                          "youngs_modulus_transverse_gpa", "shear_modulus_gpa", "poisson_ratio"),
    "CoolantMaterial": ("name", "description", "phase", "sigma", "mu_r"),
    "BearingCard": ("name", "description", "default_lubricant", "n_limit_grease_rpm", "n_limit_oil_air_rpm", "C_kn", "stiffness_n_per_m", "note"),
    "Lubricant": ("name", "description", "kind", "temp_range_c", "note"),
}
BEARING, LUBRICANT, GONE = "bearing", "lubricant", "gone"
_PRINT, _MOST = re.compile(r"[0-9a-f]{12}"), 32


def _plain(value: Any) -> Any:
    """625000 and 625000.0 are one number, and so are two that differ in the tenth digit."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "%.9g" % value
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value if value is None or isinstance(value, bool) else str(value)


def _said(card: Any, field: str) -> Any:
    """A field as the card says it: the loader repeats the remanence, the temperature and the coefficients inside the model of the curve (``ref``), and they have groups."""
    value = getattr(card, field)
    return {k: v for k, v in value.items() if k != "ref"} if field == "demag_model" and isinstance(value, Mapping) else value


def prints(card: Any) -> Dict[str, str]:
    """``{group: print}`` of one card."""
    return {group: hashlib.sha256(json.dumps([_plain(_said(card, f)) for f in fields], sort_keys=True).encode("utf-8")).hexdigest()[:12]
            for group, fields in GROUPS[type(card).__name__].items()}


def _today(part: str, name: str) -> Optional[Dict[str, str]]:
    """The prints of the card as the library has it now, ``None`` when it has no such card."""
    from motor_ai_sim import bearings, materials
    try:
        return prints(bearings.get_bearing(name) if part == BEARING else bearings.get_lubricant(name) if part == LUBRICANT else materials.resolve_assigned(part, name))
    except (bearings.UnknownBearingError, materials.UnknownMaterialError):
        return None


def _file(path: Any) -> Optional[str]:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]
    except (OSError, TypeError):
        return None


def used(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """The block ``library`` of the run of ``spec``.  Called in the process that solves it: this is the library the solver reads."""
    from motor_ai_sim import bearings, materials
    mats, coupled = spec.get("materials") or {}, (spec.get("settings") or {}).get("coupled") or {}
    own = mats.get("materials") or {}
    names = {(part, str(name)) for part, name in (mats.get("assignment") or {}).items() if name and name not in own and (coupled or part in (*MAGNETIC_PARTS, "slot"))}
    given = (coupled.get("bearings") or {}).get("assignment") if coupled else None
    if bearings.has_bearings(given):
        ends = bearings.resolve_assignment(given)
        for end in (ends["A"], ends["B"]):
            names.add((BEARING, str(end["card"])))
            try:
                names.add((LUBRICANT, str(end.get("grease") or end.get("lubricant") or bearings.get_bearing(str(end["card"])).default_lubricant or "")))
            except bearings.UnknownBearingError:
                pass                                         # the run refuses such a bearing in its own words
    cards = [{"part": part, "name": name, "prints": now} for part, name in sorted(names) if name and (now := _today(part, name)) is not None]
    files = {"materials": _file(materials._lib_path()), "private": _file(materials._private_overlay_path()), "bearings": _file(bearings._lib_path())}
    return {"version": VERSION, "files": {k: v for k, v in files.items() if v}, "cards": cards}


def clean(block: Any) -> Optional[Dict[str, Any]]:
    """The block of a run as it goes into the store, ``None`` for a run without one."""
    if block is None:
        return None
    try:
        cards = [{"part": str(c["part"])[:40], "name": str(c["name"])[:80], "prints": {str(g)[:20]: str(p) for g, p in c["prints"].items()}} for c in block["cards"]]
        files = {str(k)[:20]: str(v) for k, v in (block.get("files") or {}).items()}
        version = int(block["version"])
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("the library block of the run is broken") from exc
    if len(cards) > _MOST or not all(_PRINT.fullmatch(p) for p in (*files.values(), *(p for c in cards for p in c["prints"].values()))):
        raise ValueError("the library block of the run is broken")
    return {"version": version, "files": files, "cards": cards}


def changed(block: Any) -> List[Dict[str, Any]]:
    """The cards of a stored result that are others today: ``[{"part", "card", "what"}]``, ``what`` the changed groups or ``gone``.  Empty as well for a result that
    does not say which cards it had: nothing is claimed about it."""
    if not isinstance(block, Mapping) or block.get("version") != VERSION:
        return []
    out = []
    for c in block.get("cards") or []:
        now = _today(c["part"], c["name"])
        what = [GONE] if now is None else [g for g, p in c["prints"].items() if now.get(g) != p]
        if what:
            out.append({"part": c["part"], "card": c["name"], "what": what})
    return out
