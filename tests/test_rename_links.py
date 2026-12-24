"""A rename follows the links that name the motor from OUTSIDE the catalogue (code review 2026-12-24).

``test_die_rename.py`` and ``test_config_rename.py`` each build one synthetic motor that is referenced from every store the
transaction knew at the time.  Each test here puts ONE more reference to that motor into the same world - a store that named
the motor by its name and was left behind - renames the die or the configuration, and checks that the reference followed.

Everything lives in the throwaway trees of those two modules.  Synthetic names only.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from motor_ai_sim import config_move as CM
from motor_ai_sim import die_rename as DRN
from tests.test_config_rename import CFG as C_CFG
from tests.test_config_rename import DIE as C_DIE
from tests.test_config_rename import NEW as C_NEW
from tests.test_config_rename import PROJECT as C_PROJECT
from tests.test_config_rename import SIB as C_SIB
from tests.test_config_rename import _digest as cfg_digest
from tests.test_config_rename import _rename as rename_config
from tests.test_config_rename import world as cfg_world  # noqa: F401 - the fixture
from tests.test_die_rename import CFG, NEW, OLD, OTHER, PROJECT, _tree_digest
from tests.test_die_rename import _rename as rename_die
from tests.test_die_rename import world as die_world  # noqa: F401 - the fixture


def _write(p: Path, doc) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc), encoding="utf-8")


def _read(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def _stores(out) -> set:
    return {c["store"] for c in out["changes"]}


# ── the documents of a project: cost estimate, timeline, order requests, hand-linked productions ──────────────────────────

def _project_documents(pid: str, die: str, cfg: str, other: tuple) -> None:
    from motor_ai_sim.development import store as PS
    base = PS.path_for(pid)
    _write(base / "cost_estimate" / "estimate.json", {
        "version": 2, "schema_version": 1, "project_id": pid, "revision": 3,
        "settings": {"currency": "EUR", "target_motor": {"die": die, "config": cfg}}, "iterations": []})
    _write(base / "timeline" / "timeline.json", {
        "version": 1, "revision": 7, "production": {"die": die, "config": cfg}, "iterations": [], "baseline": None})

    def add(doc: dict) -> None:
        doc["order_requests"] = [{"id": "r1", "die": die, "config": cfg, "quantity": 2, "status": "open"},
                                 {"id": "r2", "die": other[0], "config": other[1], "quantity": 1, "status": "open"}]
        doc["linked_productions"] = [{"die": die, "config": cfg, "status": "current"}]
    PS.mutate_project(pid, add)


def _check_project_documents(pid: str, die: str, cfg: str, other: tuple) -> None:
    from motor_ai_sim.development import cost_estimate_store as CS
    from motor_ai_sim.development import store as PS
    from motor_ai_sim.development import timeline_routes as TR
    est, plan = CS.load(pid), TR.load(pid)
    assert est["settings"]["target_motor"] == {"die": die, "config": cfg} and est["revision"] == 4
    assert plan["production"] == {"die": die, "config": cfg} and plan["revision"] == 8
    assert any(a["action"] == "target_motor.follow" for a in CS.read_audit(pid))
    assert any(a["action"] == "production.follow" for a in TR.read_audit(pid))
    p = PS.get_project(pid)
    assert [(r["id"], r["die"], r["config"]) for r in p["order_requests"]] == [("r1", die, cfg), ("r2", *other)]
    assert [(r["die"], r["config"]) for r in p["linked_productions"]] == [(die, cfg)]


def test_a_die_rename_carries_the_project_documents(die_world):  # noqa: F811
    _project_documents(PROJECT, OLD, CFG, (OTHER, "L1"))
    assert {"cost_estimate", "project_timeline"} <= _stores(rename_die(die_world, dry_run=True))
    rename_die(die_world)
    _check_project_documents(PROJECT, NEW, CFG, (OTHER, "L1"))


def test_a_configuration_rename_carries_the_project_documents(cfg_world):  # noqa: F811
    _project_documents(C_PROJECT, C_DIE, C_CFG, (C_DIE, C_SIB))
    assert {"cost_estimate", "project_timeline"} <= _stores(rename_config(dry=True))
    rename_config()
    _check_project_documents(C_PROJECT, C_DIE, C_NEW, (C_DIE, C_SIB))


def test_a_workspace_die_a_cost_estimate_names_is_linked(die_world):  # noqa: F811
    """A workspace rename does not rewrite the project's documents, so the link probe has to see them."""
    from motor_ai_sim.development import store as PS
    from motor_ai_sim.routes import family as fam
    before = set(DRN.linked_stores(fam, OTHER, die_world / "dies" / OTHER))
    _write(PS.path_for(PROJECT) / "cost_estimate" / "estimate.json", {
        "version": 2, "revision": 1, "settings": {"target_motor": {"die": OTHER, "config": "L1"}}, "iterations": []})
    assert set(DRN.linked_stores(fam, OTHER, die_world / "dies" / OTHER)) - before == {"project_files"}


# ── a failure after all of them puts every one back ───────────────────────────────────────────────────────────────────────

def _boom(_ctx) -> None:
    raise RuntimeError("disk full")


def test_a_failed_die_rename_restores_the_links(die_world, monkeypatch):  # noqa: F811
    _project_documents(PROJECT, OLD, CFG, (OTHER, "L1"))
    before = _tree_digest(die_world)
    monkeypatch.setattr(DRN, "GLOBAL_STEPS", DRN.GLOBAL_STEPS + (_boom,))
    with pytest.raises(RuntimeError, match="disk full"):
        rename_die(die_world)
    assert _tree_digest(die_world) == before


def test_a_failed_configuration_rename_restores_the_links(cfg_world, monkeypatch):  # noqa: F811
    from fastapi import HTTPException
    _project_documents(C_PROJECT, C_DIE, C_CFG, (C_DIE, C_SIB))
    before = cfg_digest(cfg_world)
    monkeypatch.setattr(CM, "GLOBAL_STEPS", CM.GLOBAL_STEPS + (_boom,))
    with pytest.raises((RuntimeError, HTTPException)):
        rename_config()
    assert cfg_digest(cfg_world) == before
