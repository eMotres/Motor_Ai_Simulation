"""F45SH_150C and F52SH_150C (live-only former cards, owner's catalog and workspaces hold them) resolve like the other former names: a stored name never stops resolving
when the library holds the 20 C grade card; a library card of the same name still wins; names that are NOT former cards stay unknown and are left alone by the migration."""
from __future__ import annotations

import pytest

from motor_ai_sim import magnet_migration as MM, materials as M


def test_the_two_150c_names_are_former_cards_of_their_grade():
    assert M.legacy_magnet("F52SH_150C") == ("F52SH", 150.0) and M.legacy_magnet("F45SH_150C") == ("F45SH", 150.0)
    for name, grade in (("F52SH_150C", "F52SH"), ("F45SH_150C", "F45SH")):
        c = M.get_material("magnet", name)                                  # the repo library holds no such card: the alias answers
        d = M.get_material("magnet", grade).at_temperature(150.0)
        assert c.name == name and c.grade_card == grade and c.Br == d.Br and c.h_knee == d.h_knee


def test_a_name_that_is_not_a_former_card_is_unknown_and_the_migration_leaves_it_alone():
    for name in ("N52UH_70C_X", "N52UH_70C", "N52UH_150C_X", "F52SH_200C"):
        assert M.legacy_magnet(name) is None
        with pytest.raises(KeyError):
            M.get_material("magnet", name)
    doc = {"materials": {"magnet": "N52UH_70C_X"}, "duties": [{"materials": {"magnet": "N52UH_70C_X"}, "mesh": {}}]}
    out, notes = MM.migrate_config_doc(doc)
    assert notes == [] and out["materials"]["magnet"] == "N52UH_70C_X"              # nothing to do: left exactly as it is


def test_the_150c_names_migrate_to_the_grade_with_the_temperature():
    doc = {"materials": {"magnet": "F52SH_150C"}, "duties": []}
    out, notes = MM.migrate_config_doc(doc)
    assert out["materials"]["magnet"] == "F52SH" and any("F52SH_150C -> F52SH (150" in n for n in notes)
