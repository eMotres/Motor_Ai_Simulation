"""The 3-D printed parts category (owner 2026-12-17): one more row of production/categories.py.  A supplier sees print3d parts only when its
scope holds the category, like every other one; nothing is re-categorised; the name/material rule only PROPOSES it for a part.  Synthetic
data only."""
from __future__ import annotations

from motor_ai_sim.production import categories as C
from motor_ai_sim.production import scope


def _row(name, material="", kind="made"):
    return {"name": {"en": name, "zh": ""}, "material": material, "spec": "", "kind": kind}


def test_the_category_is_listed_with_its_labels_and_no_dxf():
    row = next(c for c in C.CATEGORIES if c["id"] == "print3d")
    assert (row["en"], row["zh"], row["colour"]) == ("3D printed parts", "3D 打印件", "#0891b2")
    assert C.wants_dxf("print3d") is False and C.is_laser("print3d") is False
    assert C.known_ids()[-3:] == ("print3d", "tooling_setup", "other")                    # before "everything else"
    assert C.normalize("print3d") == "print3d" and C.DEFAULT_CATEGORY == "other"


def test_printed_parts_are_proposed_from_name_or_material_only_as_a_proposal():
    for row in (_row("Propeller adapter", "PA12 (MJF)"), _row("Fan shroud", "SLS nylon"), _row("Cable clip", "FDM PETG"),
                _row("Sensor cover, 3D printed"), _row("Light guide", "resin")):
        assert C.proposal(row)[0] == "print3d", row
    assert C.proposal(_row("Rotor shaft", "40Cr"))[0] == "cnc"                # the other rules are unchanged
    assert C.proposal(_row("Coil 40_12"))[0] == "coil"
    # two rules that fit stay "other" (ambiguous), never a guess
    assert C.proposal(_row("Coil former", "PA12 (MJF)"))[0] == "other"


def test_a_supplier_sees_printed_parts_only_with_the_category(monkeypatch):
    parts = [{"id": "p1", "kind": "made", "category": "print3d"}, {"id": "p2", "kind": "made", "category": "cnc"}]
    monkeypatch.setattr(scope.store, "load_file", lambda die, cfg, name: {"parts": parts} if name == "parts.json" else {})
    assert scope.Scope("D", "C", frozenset({"cnc"})).part_ids == {"p2"}                 # an existing scope is unchanged
    assert scope.Scope("D", "C", frozenset({"print3d"})).part_ids == {"p1"}
    assert scope.clean_categories(["print3d", "CNC"], "oem") == ["cnc", "print3d"]
    assert scope.clean_categories(None, "oem") is None                                   # nobody gets it by default
