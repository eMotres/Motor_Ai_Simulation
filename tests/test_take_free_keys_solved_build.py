"""A take holder's free keys travel with the take; a result carries the build sig of the machine it was SOLVED on; a result of another machine than the configuration says is
not filed into a take (2026-12-08, CILNFA14-type incident).  Generic fixtures only."""
from __future__ import annotations

from motor_ai_sim import duty_results as dr
from motor_ai_sim import takes as tk
from motor_ai_sim import workspace as W
from motor_ai_sim.routes import family
from tests.test_agent_take_path import AGENT2, CFG, OWNER, DIE, _take, stack  # noqa: F401


def test_the_solved_sig_is_the_configurations_when_the_machine_is_its_own_and_another_when_not():
    die = {"geometry": {"stator_diameter": 100.0}}
    c = {"geometry_overrides": {"motor_length": 155, "num_wires_per_slot": 10, "wire_height": 1.0}, "winding": {"connection": "4S"}, "materials": {}}
    own = {"motor_length": 155.0, "num_wires_per_slot": 10, "wire_height": 1.0}
    other = {"motor_length": 150.0, "num_wires_per_slot": 7, "wire_height": 1.4}
    assert family._solved_free_diffs(c, own) == []
    assert family._solved_build_sig(die, c, own) == family._build_sig(die, c)                 # 155 and 155.0 are one machine
    diffs = family._solved_free_diffs(c, other)
    assert [d.split(":")[0] for d in diffs] == ["motor_length", "wire_height", "num_wires_per_slot"]
    assert family._solved_build_sig(die, c, other) != family._build_sig(die, c)
    assert family._solved_build_sig(die, c, other) == family._build_sig(die, dict(c, geometry_overrides=other))


def test_the_holder_of_a_take_sets_free_keys_in_his_copy_and_the_report_shows_them(stack):
    c = stack
    tid = _take(c)["take"]["id"]
    mine = c.agent(**{"X-Take-Id": tid})
    r = c.patch(f"/api/family/config/{DIE}/{CFG}/free_keys", json={"keys": {"motor_length": 60}}, headers=mine)
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == ["motor_length"]
    assert b"motor_length: 50" in c.bytes()[f"{CFG}.yaml"]                                    # the catalogue is untouched until the save
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    row = next(k for k in rep["keys"] if k["path"].endswith("motor_length"))
    assert (row["before"], row["after"]) == (50, 60) and rep["needs_approval"] and not rep["approved"]
    assert c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.owner()).status_code == 200
    assert c.post(f"/api/take/{tid}/promote", json={}, headers=mine).status_code == 200
    assert b"motor_length: 60" in c.bytes()[f"{CFG}.yaml"]


def test_nobody_else_sets_free_keys_without_a_take(stack):
    c = stack
    url = f"/api/family/config/{DIE}/{CFG}/free_keys"
    assert c.patch(url, json={"keys": {"motor_length": 60}}, headers=c.agent()).status_code == 403
    assert c.patch(url, json={"keys": {"motor_length": 60}}, headers=c.eng()).status_code == 403
    tid = _take(c)["take"]["id"]
    assert c.patch(url, json={"keys": {"motor_length": 60}}, headers=c.agent(AGENT2, **{"X-Take-Id": tid})).status_code in (403, 409)
    assert b"motor_length: 50" in c.bytes()[f"{CFG}.yaml"]


def test_a_result_of_another_machine_is_not_filed_into_the_take_until_the_take_carries_the_keys(stack, monkeypatch):
    c = stack
    tid = _take(c, c.owner())["take"]["id"]
    mine = c.owner(**{"X-Take-Id": tid})
    from motor_ai_sim.routes import simulation as sim
    monkeypatch.setattr(family, "_live_cfg", lambda: {"geometry": {"motor_length": 60}})        # the machine on screen: 60 mm, the configuration says 50
    monkeypatch.setattr(sim, "_geometry_fingerprint", lambda geo_override=None: "fp-live")
    entry = {"computed_at": "2026-12-08T10:00:00", "geometry_fingerprint": "fp-live", "torque_nm": 5.0}

    def file_it(duty="peak", e=entry):
        with W.use_workspace(W.workspace_for_identity(OWNER)), W.use_caller({"id": OWNER, "is_admin": True, "role": "admin"}):
            tok = tk.set_request_take_id(tid)
            try:
                return dr.record(DIE, CFG, duty, "coupled", dict(e))
            finally:
                tk.reset_request_take_id(tok)

    assert file_it() is False                                                                  # 60 vs 50: refused, the answer says why
    # a run on another machine on purpose (its print is not the live one) is not judged against the live machine
    assert file_it("peak", {**entry, "geometry_fingerprint": "fp-other"}) is True
    # the take carries the keys: the same result is filed
    assert c.patch(f"/api/family/config/{DIE}/{CFG}/free_keys", json={"keys": {"motor_length": 60}}, headers=mine).status_code == 200
    assert file_it() is True
