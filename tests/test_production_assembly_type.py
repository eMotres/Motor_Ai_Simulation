"""The ``assembly`` product type and the process templates (owner 2026-12-14: the thrust stand - one project, four productions:
the stand itself, a control unit and two meters in boxes).  Motor and electronics productions keep what they had."""
from __future__ import annotations

import pytest

from tests.test_production_access import ADMIN, CONFIG, DIE, ENGINEER, OEM_NDA, prod_env  # noqa: F401  (fixture)

URL = "/api/production/%s/%s" % (DIE, CONFIG)


def _create(env, product_type="assembly"):
    payload = {"title": {"en": "Thrust stand", "zh": "推力台", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}},
               "order_quantity": 1, "product_type": product_type,
               "members": [{"email": ENGINEER, "role": "engineer"}, {"email": OEM_NDA, "role": "oem"}]}
    r = env["client"].post("/api/admin/production/%s/%s" % (DIE, CONFIG), json=payload, headers=env["admin"])
    assert r.status_code in (200, 201), r.text


def test_assembly_type_is_kept_and_unknown_stays_motor():
    from motor_ai_sim.production import models as M
    assert M.normalize_production({"product_type": "assembly"}, "D", "C")["product_type"] == "assembly"
    assert M.product_type_of({"product_type": "assembly"}) == "assembly"
    assert M.normalize_production({"product_type": "stand"}, "D", "C")["product_type"] == "motor"
    assert M.build_assembly_tree([], "assembly")["name"]["en"] == "Assembly"
    assert M.build_assembly_tree([], "motor")["name"]["en"] == "Motor"


def test_motor_and_electronics_defaults_are_unchanged():
    from motor_ai_sim.production import process_steps as PS
    motor = PS.default_steps("motor")
    assert [s["id"] for s in motor] == ["s%d" % i for i in range(1, 14)] and motor[0]["title"]["en"] == "Press the coils"
    assert PS.default_steps() == motor and PS.default_steps("toaster") == motor
    el = PS.default_steps("electronics")
    assert el[0]["id"] == "e1" and len(el) == 15 and el[-1]["id"] == "t5"
    assert PS.default_steps("assembly")[0]["id"] == "a1"


@pytest.mark.parametrize("template", ["motor", "controller", "pcba_box", "assembly", "blank"])
def test_every_template_is_a_valid_process(template):
    from motor_ai_sim.production import process_steps as PS
    steps = PS.validate_steps(PS.template_steps(template))
    assert steps and all(s["title"]["en"] and s["title"]["zh"] for s in steps)


def test_pcba_box_template_has_the_hipot_and_calibration_steps():
    from motor_ai_sim.production import process_steps as PS
    titles = [s["title"]["en"] for s in PS.template_steps("pcba_box")]
    assert any("SMT" in t for t in titles) and any("drill" in t for t in titles)
    assert "Insulation (hipot) test, 100 V" in titles and any("Calibration" in t for t in titles)


def test_assembly_production_tree_process_and_templates(prod_env):
    _create(prod_env)
    c = prod_env["client"]
    pr = c.get(URL + "/assembly_process", headers=prod_env["engineer"]).json()
    assert pr["default"] is True and pr["steps"][0]["id"] == "a1" and pr["default_template"] == "assembly"
    assert [t["id"] for t in pr["templates"]] == ["motor", "controller", "pcba_box", "assembly", "blank"]
    tree = c.get(URL + "/assembly", headers=prod_env["engineer"]).json()["tree"]
    assert tree["name"]["en"] == "Assembly" and tree["sub_assemblies"] == []
    assert c.post(URL + "/assembly/default", headers=prod_env["engineer"]).status_code == 422


def test_apply_template_writes_steps_and_keeps_saved_ones_unless_replace(prod_env):
    _create(prod_env, "electronics")
    c = prod_env["client"]
    tpl = URL + "/assembly_process/template"
    assert c.post(tpl, json={"template": "pcba_box"}, headers=prod_env["oem_nda"]).status_code == 403
    assert c.post(tpl, json={"template": "toaster"}, headers=prod_env["engineer"]).status_code == 422
    r = c.post(tpl, json={"template": "pcba_box"}, headers=prod_env["engineer"])
    assert r.status_code == 200, r.text
    assert r.json()["steps"][0]["id"] == "p1"
    pr = c.get(URL + "/assembly_process", headers=prod_env["engineer"]).json()
    assert pr["default"] is False and pr["steps"][0]["id"] == "p1"
    assert c.post(tpl, json={"template": "blank"}, headers=prod_env["engineer"]).status_code == 409
    r = c.post(tpl, json={"template": "blank", "replace": True}, headers=prod_env["engineer"])
    assert r.status_code == 200 and [s["id"] for s in r.json()["steps"]] == ["b1"]


def test_registry_and_overview_give_an_assembly_its_own_item():
    from motor_ai_sim import object_registry as OR
    from motor_ai_sim.routes import overview as OV
    prods = [{"die": "Stand", "config": "S1", "status": "active", "product_type": "assembly"},
             {"die": "CTRL", "config": "R07", "status": "active", "product_type": "electronics"}]
    doc: dict = {}
    OR.plan(doc, {}, [], prods)
    kinds = {o.get("config"): o.get("item_kind") for o in doc["objects"].values() if o.get("kind") == "item"}
    assert kinds == {"S1": "assembly", "R07": "board"}
    assert not [r for r in doc["review"] if r.get("code") == "production_without_item"]
    ans = OV.build([], prods, doc, {}, has_results=lambda *_a: False)
    assert ans["items"]["Stand/S1"]["kind"] == "assembly" and ans["items"]["CTRL/R07"]["kind"] == "board"
    assert "computed" in ans["items"]["Stand/S1"] and ans["items"]["Stand/S1"]["computed"] is False
