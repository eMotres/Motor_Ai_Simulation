"""A die's sheet (PATCH /api/family/die/{die}/geometry) is the owner's, except for an agent account that holds an open take of scope "die" on THAT die and
names it in X-Take-Id (the same rule as #1031 for load / materials / simulation config).  Over the real stack; generic fixtures only."""
from __future__ import annotations

import pytest

from motor_ai_sim import takes
from test_agent_take_path import AGENT, AGENT2, DIE, ENG, stack  # noqa: F401 - the fixture and its generic names

OTHER = "Other Die"
BODY = {"keys": {"air_gap": 1.1}, "dry_run": True}


def _patch(c, headers, die=DIE, path="geometry", body=None):
    return c.patch(f"/api/family/die/{die}/{path}", json=BODY if body is None else body, headers=headers)


def _take(c, who=None, scope="die", die=DIE, **kw):
    r = c.post("/api/take", json={"die": die, "config": "L50", "scope": scope, "load": False, "purpose": "sheet", **kw}, headers=who or c.agent())
    assert r.status_code == 200, r.text
    return r.json()["take"]["id"]


def test_an_agent_with_its_own_die_take_may_change_the_sheet(stack):
    c = stack
    tid = _take(c)
    r = _patch(c, c.agent(**{"X-Take-Id": tid}))
    assert r.status_code == 200, r.text
    assert "air_gap" in r.json()["changed"]


def test_the_write_lands_in_the_take_layer_not_in_the_catalogue(stack):
    c = stack
    before = c.bytes()
    tid = _take(c)
    r = _patch(c, c.agent(**{"X-Take-Id": tid}), body={"keys": {"air_gap": 1.1}})
    assert r.status_code == 200, r.text
    assert c.bytes() == before


def test_without_a_take_the_agent_is_refused(stack):
    c = stack
    assert _patch(c, c.agent()).status_code == 403
    assert _patch(c, c.agent(**{"X-Take-Id": "tk_unknown"})).status_code == 403


def test_a_configuration_take_does_not_open_the_sheet(stack):
    c = stack
    tid = _take(c, scope="config")
    assert _patch(c, c.agent(**{"X-Take-Id": tid})).status_code == 403


def test_a_take_of_another_die_does_not_open_this_one(stack):
    c = stack
    own = takes.create(OTHER, "A", "die", AGENT, "x", "x", "fp")
    assert _patch(c, c.agent(**{"X-Take-Id": own["id"]})).status_code == 403


def test_another_accounts_take_does_not_open_it(stack):
    c = stack
    other = _take(c, c.agent(AGENT2))
    assert _patch(c, c.agent(AGENT, **{"X-Take-Id": other})).status_code == 403


def test_a_released_take_closes_it_again(stack):
    c = stack
    tid = _take(c)
    assert c.delete(f"/api/take/{tid}", headers=c.agent()).status_code == 200
    assert _patch(c, c.agent(**{"X-Take-Id": tid})).status_code == 403


def test_a_plain_engineer_with_a_die_take_stays_refused(stack):
    c = stack
    t = takes.create(DIE, "L50", "die", ENG, "x", "x", "fp")
    assert _patch(c, c.eng(**{"X-Take-Id": t["id"]})).status_code in (401, 403)


def test_the_admin_keeps_working_as_before(stack):
    c = stack
    r = _patch(c, c.owner())
    assert r.status_code == 200, r.text


def test_the_die_lock_route_follows_the_same_take(stack):
    c = stack
    tid = _take(c)
    r = c.patch(f"/api/family/die/{DIE}/lock", json={"locked": True}, headers=c.agent(**{"X-Take-Id": tid}))
    assert r.status_code == 200, r.text


# ── the pole count (an identity key) is changed in place only under the die's whole-motor take ──────────────────────────────────────────────────────────

def _segmented(c):
    import yaml
    d = yaml.safe_load((c.shared / "die.yaml").read_text(encoding="utf-8"))
    d["geometry"].update({"num_seg": 2, "num_slots_per_segment": 6, "num_poles_per_segment": 5, "num_poles": 10, "num_slots": 12})
    (c.shared / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")


POLES = {"keys": {"num_poles_per_segment": 7}, "dry_run": True}


def test_an_agent_with_the_die_take_changes_the_pole_count_in_its_layer_only(stack):
    c = stack
    _segmented(c)
    before = c.bytes()
    tid = _take(c)
    r = _patch(c, c.agent(**{"X-Take-Id": tid}), body={"keys": {"num_poles_per_segment": 7}})
    assert r.status_code == 200, r.text
    assert r.json()["identity_changed"]["poles"] == {"before": 10, "after": 14}
    assert c.bytes() == before
    rep = c.get(f"/api/take/{tid}/report", headers=c.agent(**{"X-Take-Id": tid})).json()
    assert rep["class"] == "design" and rep["identity"][0]["poles"] == {"before": 10, "after": 14}


def test_the_pole_count_is_refused_without_the_die_take(stack):
    c = stack
    _segmented(c)
    assert _patch(c, c.agent(), body=POLES).status_code == 403                         # an agent without a take
    r = _patch(c, c.owner(), body=POLES)                                               # the admin without a take: the identity key is still a new die
    assert r.status_code == 422 and "identity" in str(r.json())
    tid = _take(c, scope="config")
    assert _patch(c, c.agent(**{"X-Take-Id": tid}), body=POLES).status_code == 403     # a configuration take does not open the sheet


def test_the_other_identity_keys_stay_refused_even_under_the_die_take(stack):
    c = stack
    _segmented(c)
    tid = _take(c)
    for k, v in (("num_seg", 3), ("stator_diameter", 120.0), ("num_slots_per_segment", 4)):
        r = _patch(c, c.agent(**{"X-Take-Id": tid}), body={"keys": {k: v}, "dry_run": True})
        assert r.status_code == 422 and k in str(r.json()), k


# ── a locked die and the motor keys, inside the holder's own take ─────────────────────────────────────────────────────────────────────────────────────

MK = {"keys": {"magnet_fill_up": 0.28, "magnet_fill_down": 0.76, "magnet_fill_radius": 3.8}}


def _lock(c, locked=True):
    import yaml
    d = yaml.safe_load((c.shared / "die.yaml").read_text(encoding="utf-8"))
    d["locked"] = locked
    (c.shared / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")


def _mk(c, headers, cfg="L50", body=None, die=DIE):
    return c.patch(f"/api/family/config/{die}/{cfg}/motor_keys", json=MK if body is None else body, headers=headers)


def test_a_locked_die_takes_the_sheet_edit_inside_the_holders_die_take_only(stack):
    c = stack
    _lock(c)
    before = c.bytes()
    r = _patch(c, c.owner(), body={"keys": {"air_gap": 1.1}})                               # outside a take the lock still holds (admin, no take id)
    assert r.status_code == 409 and "locked" in str(r.json())
    tid = _take(c)
    r = _patch(c, c.agent(**{"X-Take-Id": tid}), body={"keys": {"air_gap": 1.1}})
    assert r.status_code == 200, r.text
    assert c.bytes() == before                                                              # the layer took it; the live die stays locked and unchanged


def test_the_lock_is_not_lifted_by_a_config_take_or_another_accounts_take(stack):
    c = stack
    _lock(c)
    tc = _take(c, scope="config")
    assert _patch(c, c.agent(**{"X-Take-Id": tc}), body={"keys": {"air_gap": 1.1}}).status_code == 403
    c.delete(f"/api/take/{tc}", headers=c.agent())
    other = _take(c, c.agent(AGENT2))
    assert _patch(c, c.agent(AGENT, **{"X-Take-Id": other}), body={"keys": {"air_gap": 1.1}}).status_code == 403


def test_motor_keys_open_to_the_holder_of_the_die_take_or_of_that_configuration_take(stack):
    c = stack
    before = c.bytes()
    tid = _take(c)
    r = _mk(c, c.agent(**{"X-Take-Id": tid}))
    assert r.status_code == 200, r.text
    assert sorted(r.json()["changed"]) == ["magnet_fill_down", "magnet_fill_radius", "magnet_fill_up"]
    assert c.bytes() == before
    c.delete(f"/api/take/{tid}", headers=c.agent())
    tc = _take(c, scope="config")
    assert _mk(c, c.agent(**{"X-Take-Id": tc})).status_code == 200


def test_motor_keys_stay_refused_outside_a_take_with_a_foreign_take_or_for_another_configuration(stack):
    import yaml
    c = stack
    other_cfg = yaml.safe_load((c.shared / "L50.yaml").read_text(encoding="utf-8"))
    other_cfg["name"] = "L60"
    (c.shared / "L60.yaml").write_text(yaml.safe_dump(other_cfg, sort_keys=False), encoding="utf-8")
    assert _mk(c, c.agent()).status_code == 403
    assert _mk(c, c.agent(**{"X-Take-Id": "tk_unknown"})).status_code == 403
    foreign = _take(c, c.agent(AGENT2))
    assert _mk(c, c.agent(AGENT, **{"X-Take-Id": foreign})).status_code == 403
    c.delete(f"/api/take/{foreign}", headers=c.agent(AGENT2))
    tc = _take(c, scope="config")                                                           # a take of L50 does not cover L60
    assert _mk(c, c.agent(**{"X-Take-Id": tc}), cfg="L60").status_code == 403
    c.delete(f"/api/take/{tc}", headers=c.agent())
    mine = takes.create(OTHER, "A", "die", AGENT, "x", "x", "fp")                           # a take of another die
    assert _mk(c, c.agent(**{"X-Take-Id": mine["id"]})).status_code == 403


def test_the_first_real_case_poles_and_b3_keys_on_a_locked_die_then_motor_keys_then_the_report(stack):
    c = stack
    _segmented(c)
    _lock(c)
    before = c.bytes()
    tid = _take(c)
    h = c.agent(**{"X-Take-Id": tid})
    r = _patch(c, h, body={"keys": {"num_poles_per_segment": 7, "tooth_width": 8.5, "air_gap": 0.9}})
    assert r.status_code == 200, r.text
    assert _mk(c, h).status_code == 200
    assert c.bytes() == before
    rep = c.get(f"/api/take/{tid}/report", headers=h).json()
    assert rep["class"] == "design" and rep["needs_approval"]
    assert rep["identity"][0]["poles"] == {"before": 10, "after": 14}
    paths = {(k["file"], k["path"]) for k in rep["keys"] if k["design"]}
    assert ("L50.yaml", "geometry_overrides.magnet_fill_up") in paths and ("die.yaml", "geometry.tooth_width") in paths
    assert c.post(f"/api/take/{tid}/promote", json={}, headers=h).status_code in (403, 409)      # the owner's approve still guards the save
