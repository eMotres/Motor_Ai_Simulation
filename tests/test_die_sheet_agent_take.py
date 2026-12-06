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
