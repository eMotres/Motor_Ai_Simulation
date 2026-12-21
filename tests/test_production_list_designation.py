"""The production list carries the motor designation first in a row (owner 2026-12-17: a factory user looks for the motor by the name
on the motor page, not by the die / configuration keys).  The keys stay; a designation that cannot be computed is "" and never breaks
the list."""
from __future__ import annotations

from motor_ai_sim import motor_designation
from motor_ai_sim.production import routes as R

import pytest

from tests.test_production_access import CONFIG, DIE, OEM_NDA, prod_env  # noqa: F401 - the fixture


@pytest.fixture(autouse=True)
def catalog_files(tmp_path, monkeypatch):
    """Every die / configuration of these tests exists as a file (the helper reads only what the catalog has, cached by file and mtime)."""
    from motor_ai_sim.routes import family
    for name in ("die.yaml", "C.yaml"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(family, "_die_file", lambda d: tmp_path / "die.yaml")
    monkeypatch.setattr(family, "_cfg_file", lambda d, c: tmp_path / "C.yaml")
    R._DESIGNATION_CACHE.clear()
    yield
    R._DESIGNATION_CACHE.clear()


def test_list_designation_is_the_displayed_name(monkeypatch):
    monkeypatch.setattr(motor_designation, "for_motor", lambda die, cfg: {"designation": f"{die} 12R4SY", "built": None})
    assert R._list_designation({"die": "CIANO28 80_12", "config": "L12-F475"}) == "CIANO28 80_12 12R4SY"
    R._DESIGNATION_CACHE.clear()
    monkeypatch.setattr(motor_designation, "for_motor",
                        lambda die, cfg: {"designation": "CIANO28 80_12 12F4SY", "built": {"designation": "CIANO28 80_12 12R4SY"}})
    assert R._list_designation({"die": "x", "config": "y"}) == "CIANO28 80_12 12R4SY"     # the built name, as the motor page shows


def test_list_designation_never_breaks(monkeypatch):
    def boom(die, cfg):
        raise FileNotFoundError(die)
    monkeypatch.setattr(motor_designation, "for_motor", boom)
    assert R._list_designation({"die": "gone", "config": "L1"}) == ""
    assert R._list_designation({"die": "x", "config": "y", "product_type": "electronics"}) == ""


def test_member_list_rows_carry_the_designation(prod_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(motor_designation, "for_motor", lambda die, cfg: {"designation": f"{die} 60R4SY"})
    client = prod_env["client"]
    body = {"title": {"en": "T", "zh": "T", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}},
            "order_quantity": 5, "members": [{"email": OEM_NDA, "role": "oem"}]}
    assert client.post(f"/api/admin/production/{DIE}/{CONFIG}", headers=prod_env["admin"], json=body).status_code == 200
    rows = client.get("/api/production", headers=prod_env["oem_nda"]).json()["productions"]
    assert [(r["die"], r["config"], r["designation"]) for r in rows] == [(DIE, CONFIG, f"{DIE} 60R4SY")]
