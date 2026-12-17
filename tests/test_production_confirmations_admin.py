"""Confirmations PR 3: the admin settings of a switched-on production and the Production-list badge.  Synthetic data only."""
from __future__ import annotations

from motor_ai_sim.production import confirmations as C, store

from tests.test_production_access import ENGINEER, OEM_NDA, prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_confirmations import ADMIN_URL, _publish, _switch  # noqa: F401
from tests.test_production_order import CONFIG, DIE, URL, env  # noqa: F401 - the fixture


def test_engineers_on_exclude_and_switch_off(env):
    c = env["client"]
    _switch(env, "A")
    _publish("1.1", changes=[{"en": "a change", "zh": "修改"}])
    assert c.get(f"{URL}/confirmations/mine", headers=env["engineer"]).json()["items"] == []
    r = c.put(ADMIN_URL, headers=env["admin"], json={"engineers": True})
    assert r.status_code == 200 and r.json()["settings"]["engineers"] is True
    assert [i["id"] for i in c.get(f"{URL}/confirmations/mine", headers=env["engineer"]).json()["items"]] == ["1.1:c:0"]
    assert c.put(ADMIN_URL, headers=env["admin"], json={"exclude": [OEM_NDA]}).status_code == 200
    assert c.get(f"{URL}/confirmations/mine", headers=env["oem_nda"]).json()["items"] == []
    assert c.put(ADMIN_URL, headers=env["admin"], json={"exclude": ["stranger@example.test"]}).json()["detail"]["code"] == "bad_exclude"
    before = C.settings(store.load_file(DIE, CONFIG, "production.json"))
    assert c.put(ADMIN_URL, headers=env["admin"], json={"enabled": False}).status_code == 200
    after = C.settings(store.load_file(DIE, CONFIG, "production.json"))
    assert after["enabled"] is False and after["after_rev"] == before["after_rev"] and after["enabled_at"] == before["enabled_at"]
    assert c.put(ADMIN_URL, headers=env["engineer"], json={"engineers": False}).status_code in (401, 403)


def test_the_list_badge_is_for_staff_only(env):
    c = env["client"]
    _switch(env, "A")
    _publish("1.1", changes=[{"en": "a change", "zh": "修改"}])
    for who in ("admin", "engineer"):
        row = [p for p in c.get("/api/production", headers=env[who]).json()["productions"] if p["config"] == CONFIG][0]
        assert row["confirm"]["required"] == 1 and row["confirm"]["no_answer"] == 1, who
    row = [p for p in c.get("/api/production", headers=env["oem_nda"]).json()["productions"] if p["config"] == CONFIG][0]
    assert "confirm" not in row
