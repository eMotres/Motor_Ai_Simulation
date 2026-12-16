"""The take layer, results (take layer PR 1, owner 2026-11-30): until the save, the catalogue and everything that reads it looks as before the take; only the
holder's requests read his working copy on top; two sessions of one account work in two layers."""
from __future__ import annotations

import json

import pytest

from motor_ai_sim import duty_results as dr
from motor_ai_sim import takes
from motor_ai_sim import workspace as W

DIE, CFG, OTHER_CFG, OTHER_DIE = "Generic Die 1", "L50", "L60", "Generic Die 2"
SHARED_ROWS = {"results": {DIE: {CFG: {"rated": {"thermal": {"kind": "thermal", "t_winding_c": 70.0}, "em_run": {"kind": "em_run", "torque_nm": 30.0}}},
                                  OTHER_CFG: {"rated": {"thermal": {"kind": "thermal", "t_winding_c": 55.0}}}},
                          OTHER_DIE: {"X": {"rated": {"thermal": {"kind": "thermal", "t_winding_c": 40.0}}}}},
               "history": {}}


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)
    monkeypatch.setattr(W, "is_verified_admin_request", lambda: True)             # sandboxes and the owner write the shared catalogue
    shared = dr.shared_store_path()
    shared.parent.mkdir(parents=True, exist_ok=True)
    shared.write_text(json.dumps(SHARED_ROWS), encoding="utf-8")

    class Lab:
        shared_file = shared

        @staticmethod
        def as_(email, take_id=""):
            """A request of this account (the caller, its workspace, the X-Take-Id the middleware would read)."""
            from contextlib import ExitStack
            es = ExitStack()
            es.enter_context(W.use_workspace(W.workspace_for_identity(email)))
            es.enter_context(W.use_caller({"id": email, "is_admin": True, "role": "admin"}))
            tok = takes.set_request_take_id(take_id)
            es.callback(takes.reset_request_take_id, tok)
            return es

        @staticmethod
        def take(email, cfg=CFG, scope="config", die=DIE):
            t = takes.create(die, cfg, scope, email, "US · " + email, "recompute", "fp")
            with Lab.as_(email, t["id"]):
                dr.seed_take_ledger(t)
            return t

        @staticmethod
        def shared_doc():
            return json.loads(shared.read_text(encoding="utf-8"))
    return Lab


def _thermal(die=DIE, cfg=CFG, duty="rated"):
    return (dr.get(die, cfg).get(duty) or {}).get("thermal", {}).get("t_winding_c")


def test_the_holders_results_go_to_his_layer_and_the_catalogue_stays_as_before(lab):
    before = lab.shared_file.read_bytes()
    t = lab.take("agent1@example.com")
    with lab.as_("agent1@example.com", t["id"]):
        assert dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 99.0}) is True
        assert _thermal() == 99.0                                                    # the holder sees his own answer ...
        assert (dr.get(DIE, CFG)["rated"]["em_run"]["torque_nm"]) == 30.0            # ... and the other kinds of the duty (the layer was seeded)
    assert lab.shared_file.read_bytes() == before                                    # the catalogue ledger is byte for byte what it was
    assert takes.ledger_path(t["id"]).is_file()


def test_everybody_else_reads_the_catalogue_until_the_save(lab):
    t = lab.take("agent1@example.com")
    with lab.as_("agent1@example.com", t["id"]):
        dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 99.0})
    with lab.as_("agent2@example.com"):
        assert _thermal() == 70.0                                                    # another account: the catalogue
        assert dr.index(DIE)[CFG]["rated"]["thermal"]["t_winding_c"] == 70.0         # the per-die index too (the catalogue tree)
    with lab.as_("agent1@example.com"):                                             # the SAME account without the id (his editor, another session): the catalogue
        assert _thermal() == 70.0


def test_a_linked_motors_stored_result_through_a_project_page_is_the_catalogues(lab):
    from motor_ai_sim.development import motor_view
    t = lab.take("agent1@example.com")
    with lab.as_("agent1@example.com", t["id"]):
        dr.record(DIE, CFG, "rated", "thermal", {"kind": "thermal", "t_winding_c": 99.0, "t_magnet_c": 80.0})
    with lab.as_("owner2@example.com"):                                              # the project page of ANOTHER account builds its view from dr.get
        stored = dr.get(DIE, CFG)["rated"]
        assert stored["thermal"]["t_winding_c"] == 70.0
        block = motor_view.thermal_block(stored)
        assert block is None or "99" not in json.dumps(block)                        # nothing of the holder's number reaches the page
    with lab.as_("agent1@example.com", t["id"]):
        assert dr.get(DIE, CFG)["rated"]["thermal"]["t_winding_c"] == 99.0


def test_a_motor_the_take_does_not_hold_is_filed_exactly_as_before(lab):
    t = lab.take("agent1@example.com")
    with lab.as_("agent1@example.com", t["id"]):
        assert dr.record(DIE, OTHER_CFG, "rated", "thermal", {"t_winding_c": 61.0}) is True       # another configuration of the die: not held, filed in the catalogue
    assert lab.shared_doc()["results"][DIE][OTHER_CFG]["rated"]["thermal"]["t_winding_c"] == 61.0
    assert lab.shared_doc()["results"][DIE][CFG]["rated"]["thermal"]["t_winding_c"] == 70.0


def test_where_a_take_is_required_another_motor_is_refused_and_a_whole_die_take_covers_its_configurations(lab, monkeypatch):
    monkeypatch.setenv("MOTRES_TAKE_ENFORCE", "all")
    from motor_ai_sim.routes import family as fam
    monkeypatch.setattr(fam, "_is_free_new_motor", lambda d, i: False)
    t = lab.take("agent1@example.com", scope="die")
    with lab.as_("agent1@example.com", t["id"]):
        assert dr.record(DIE, OTHER_CFG, "rated", "thermal", {"t_winding_c": 61.0}) is True        # covered by the whole-die take: into the layer
        assert dr.record(OTHER_DIE, "X", "rated", "thermal", {"t_winding_c": 41.0}) is False       # another die: no take -> refused
        assert _thermal(DIE, OTHER_CFG) == 61.0
    assert lab.shared_doc()["results"][DIE][OTHER_CFG]["rated"]["thermal"]["t_winding_c"] == 55.0


def test_same_account_two_sessions_the_one_without_the_id_works_in_the_catalogue_view(lab):
    """Blocker of the review: the owner's editor and every sandbox session are ONE account; a request that sends no X-Take-Id must never work inside a take's layer."""
    a = lab.take("agent1@example.com")
    with lab.as_("agent1@example.com", a["id"]):                                     # session A holds the take and sends the id
        assert dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 99.0}) is True
        assert _thermal() == 99.0
    with lab.as_("agent1@example.com"):                                              # session B, same account, no id
        assert takes.take_of_request() is None
        assert _thermal() == 70.0                                                    # reads the catalogue values
        assert dr.index(DIE)[CFG]["rated"]["thermal"]["t_winding_c"] == 70.0
        assert dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 5.0}) is False       # its solve of the held motor is refused, stored nowhere
        info = takes.system_write_refusal_info(DIE, CFG)
        assert info["code"] == "held_by" and info["label"] == "US · agent1@example.com" and "X-Take-Id" in info["message"]
        assert dr.record(DIE, OTHER_CFG, "rated", "thermal", {"t_winding_c": 61.0}) is True      # another motor: filed as before
    assert lab.shared_doc()["results"][DIE][CFG]["rated"]["thermal"]["t_winding_c"] == 70.0
    assert lab.shared_doc()["results"][DIE][OTHER_CFG]["rated"]["thermal"]["t_winding_c"] == 61.0
    assert json.loads(takes.ledger_path(a["id"]).read_text(encoding="utf-8"))["results"][DIE][CFG]["rated"]["thermal"]["t_winding_c"] == 99.0   # B wrote nothing into A's layer
    with lab.as_("agent1@example.com", a["id"]):
        assert _thermal() == 99.0


def test_two_sessions_of_one_account_work_in_two_layers(lab, monkeypatch):
    takes.set_limit("agent1@example.com", 2, "owner@example.com")
    a = lab.take("agent1@example.com", cfg=CFG)
    b = lab.take("agent1@example.com", cfg=OTHER_CFG)
    with lab.as_("agent1@example.com", a["id"]):
        dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 91.0})
    with lab.as_("agent1@example.com", b["id"]):
        dr.record(DIE, OTHER_CFG, "rated", "thermal", {"t_winding_c": 92.0})
        assert _thermal(DIE, CFG) == 70.0                                           # session B does not see session A's working copy
    with lab.as_("agent1@example.com", a["id"]):
        assert _thermal(DIE, CFG) == 91.0 and _thermal(DIE, OTHER_CFG) == 55.0
    with lab.as_("agent1@example.com"):                                              # two takes and no id: no take
        assert takes.take_of_request() is None and _thermal(DIE, CFG) == 70.0


def test_a_header_naming_somebody_elses_take_selects_nothing(lab):
    t = lab.take("agent1@example.com")
    with lab.as_("agent2@example.com", t["id"]):
        assert takes.take_of_request() is None
        assert dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 5.0}) is False       # held by agent1: refused, not redirected into his layer
    with lab.as_("agent3@example.com"):
        assert _thermal() == 70.0                                                    # and nothing of agent2's refused number anywhere


def test_discard_drops_only_the_layer(lab):
    t = lab.take("agent1@example.com")
    with lab.as_("agent1@example.com", t["id"]):
        dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 99.0})
    before = lab.shared_file.read_bytes()
    assert takes.discard_layer(t["id"]) is True
    assert not takes.layer_dir(t["id"]).exists() and lab.shared_file.read_bytes() == before
    takes.release(t["id"], "agent1@example.com", False)
    with lab.as_("agent1@example.com"):
        assert _thermal() == 70.0
