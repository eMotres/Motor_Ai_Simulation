"""A rename follows the links that name the motor from OUTSIDE the catalogue (code review 2026-12-24).

``test_die_rename.py`` and ``test_config_rename.py`` each build one synthetic motor that is referenced from every store the
transaction knew at the time.  Each test here puts ONE more reference to that motor into the same world - a store that named
the motor by its name and was left behind - renames the die or the configuration, and checks that the reference followed.

Everything lives in the throwaway trees of those two modules.  Synthetic names only.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from motor_ai_sim import config_move as CM
from motor_ai_sim import die_rename as DRN
from tests.test_config_move import CFG as M_CFG
from tests.test_config_move import DST as M_DST
from tests.test_config_move import SIB as M_SIB
from tests.test_config_move import SRC as M_SRC
from tests.test_config_move import _move as move_config
from tests.test_config_move import world as move_world  # noqa: F401 - the fixture
from tests.test_config_rename import CFG as C_CFG
from tests.test_config_rename import DIE as C_DIE
from tests.test_config_rename import NEW as C_NEW
from tests.test_config_rename import PROJECT as C_PROJECT
from tests.test_config_rename import SIB as C_SIB
from tests.test_config_rename import _digest as cfg_digest
from tests.test_config_rename import _rename as rename_config
from tests.test_config_rename import layered as cfg_layered  # noqa: F401 - the fixture
from tests.test_config_rename import world as cfg_world  # noqa: F401 - the fixture
from tests.test_die_rename import CFG, LAYER_OWN_DIE, LAYER_SHARED_DIE, NEW, OLD, OTHER, PROJECT, _tree_digest
from tests.test_die_rename import _rename as rename_die
from tests.test_die_rename import layered as die_layered  # noqa: F401 - the fixture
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


# ── purchases of one production for another ───────────────────────────────────────────────────────────────────────────────

ELSEWHERE = ("ANOTHER 20", "L5")


def _purchase(world: Path, home: tuple, bought_for: list) -> None:
    """A shop order stored in the production ``home``: 10 pieces at 2.00 EUR for each production of ``bought_for``."""
    from motor_ai_sim.production import shop_orders as SO
    from motor_ai_sim.production.store import _safe_slug
    _write(world / "production" / _safe_slug(home[0]) / _safe_slug(home[1]) / SO.FILE, {"orders": [{
        "id": "shp_1", "number": "S-1", "kind": "shop", "shop": "a shop", "currency": "EUR", "status": "received", "fees": [],
        "lines": [{"line_id": f"l{i}", "code": f"c{i}", "qty": 10, "unit_price": 2.0, "to_stock": 0,
                   "allocations": [{"die": d, "config": c, "part_id": "", "qty": 10}]} for i, (d, c) in enumerate(bought_for)]}]})


def _bought_for(die: str, cfg: str) -> int:
    from motor_ai_sim.production import shop_orders as SO
    return sum(b["landed_cents"] for b in SO.allocated_to(die, cfg))


def test_a_die_rename_keeps_the_purchases_other_productions_made_for_it(die_world):  # noqa: F811
    _purchase(die_world, ELSEWHERE, [(OLD, CFG), ELSEWHERE])
    _purchase(die_world, (OLD, CFG), [(OLD, CFG), ELSEWHERE])
    assert (_bought_for(OLD, CFG), _bought_for(*ELSEWHERE)) == (4000, 4000)
    plan = rename_die(die_world, dry_run=True)
    assert len([c for c in plan["changes"] if c["store"] == "shop_allocations"]) == 1      # its own orders move with its folder
    rename_die(die_world)
    assert (_bought_for(NEW, CFG), _bought_for(OLD, CFG), _bought_for(*ELSEWHERE)) == (4000, 0, 4000)


def test_a_configuration_rename_keeps_the_purchases_other_productions_made_for_it(cfg_world):  # noqa: F811
    _purchase(cfg_world, (C_DIE, C_SIB), [(C_DIE, C_CFG), (C_DIE, C_SIB)])
    _purchase(cfg_world, (C_DIE, C_CFG), [(C_DIE, C_CFG), (C_DIE, C_SIB)])
    rename_config()
    assert (_bought_for(C_DIE, C_NEW), _bought_for(C_DIE, C_CFG), _bought_for(C_DIE, C_SIB)) == (4000, 0, 4000)


def test_a_configuration_move_takes_only_its_own_purchases(move_world):  # noqa: F811
    """The moved production had bought for its sibling as well: the sibling stays on the source die, and so does its share."""
    _purchase(move_world, (M_SRC, M_CFG), [(M_SRC, M_CFG), (M_SRC, M_SIB)])
    _purchase(move_world, (M_SRC, M_SIB), [(M_SRC, M_CFG), (M_SRC, M_SIB)])
    move_config()
    assert (_bought_for(M_DST, M_CFG), _bought_for(M_SRC, M_CFG)) == (4000, 0)
    assert (_bought_for(M_SRC, M_SIB), _bought_for(M_DST, M_SIB)) == (4000, 0)


def test_a_message_posted_during_the_move_stays(tmp_path):
    """The records of a folder that moved are rewritten as they are NOW, not as they were when the plan was read."""
    p = tmp_path / "production" / "threads.json"
    _write(p, {"die": "old", "messages": ["first"]})
    planned = [Path("threads.json")]
    _write(p, {"die": "old", "messages": ["first", "posted meanwhile"]})
    ctx = SimpleNamespace(undo=[])
    DRN.rewrite_records(ctx, p.parent, planned, lambda doc: DRN.walk_replace(doc, "old", "new"))
    assert _read(p) == {"die": "new", "messages": ["first", "posted meanwhile"]}
    ctx.undo[0]()
    assert _read(p) == {"die": "old", "messages": ["first", "posted meanwhile"]}


# ── the activity digest of the production ─────────────────────────────────────────────────────────────────────────────────

def _digest_records(world: Path, monkeypatch, die: str, cfg: str, new: tuple) -> str:
    """The owner switched the mails of this production off, one member left, one draft waits; another production is on approve.
    A record of the NEW name is left over from a production that no longer exists."""
    monkeypatch.setenv("MOTRES_DIGEST_ROOT", str(world / "digests"))
    from motor_ai_sim.digest import store as DG
    old = DG.production_scope(die, cfg)
    DG.set_settings(old, {"mode": "off", "recipients": "chosen", "chosen": ["a@example.com"]}, by="owner@example.com")
    DG.set_optout(old, "left@example.com", True, by="left@example.com")
    DG.set_settings(DG.production_scope("ANOTHER 20", "L5"), {"mode": "approve"}, by="owner@example.com")
    DG.set_settings(DG.production_scope(*new), {"mode": "auto"}, by="owner@example.com")
    draft = DG.draft_id_for(old, "2026-12-20T06:00:00Z")
    DG.save_draft({"id": draft, "scope": old, "status": "pending", "subject": "Updates"})
    DG.set_state(old, cursor="2026-12-20T06:00:00Z", draft_id=draft)
    return draft


def _check_digest(draft: str, die: str, cfg: str, old: tuple) -> None:
    from motor_ai_sim.digest import store as DG
    new, was = DG.production_scope(die, cfg), DG.production_scope(*old)
    s = DG.get_settings(new)
    assert (s["mode"], s["recipients"], s["chosen"], s["optouts"]) == ("off", "chosen", ["a@example.com"], ["left@example.com"])
    assert was not in DG.all_settings()
    assert DG.get_settings(DG.production_scope("ANOTHER 20", "L5"))["mode"] == "approve"
    assert DG.get_state(new) == {"cursor": "2026-12-20T06:00:00Z", "draft_id": draft} and DG.get_state(was) == {}
    assert DG.load_draft(draft)["scope"] == new


def test_a_die_rename_carries_who_gets_the_mails(die_world, monkeypatch):  # noqa: F811
    draft = _digest_records(die_world, monkeypatch, OLD, CFG, (NEW, CFG))
    assert {"digest_settings", "digest_state", "digest_draft"} <= _stores(rename_die(die_world, dry_run=True))
    rename_die(die_world)
    _check_digest(draft, NEW, CFG, (OLD, CFG))


def test_a_configuration_rename_carries_who_gets_the_mails(cfg_world, monkeypatch):  # noqa: F811
    draft = _digest_records(cfg_world, monkeypatch, C_DIE, C_CFG, (C_DIE, C_NEW))
    rename_config()
    _check_digest(draft, C_DIE, C_NEW, (C_DIE, C_CFG))


# ── the workspaces: whoever solved, loaded or remembered the shared motor ─────────────────────────────────────────────────

WHO = "alice@example.com"
MEMORIES = (".duty_results.json", ".family_context.json", ".panel_settings.json", "user_motors.json", ".user_prefs.json",
            "saved_simulations.json", "agent_designs/d-0123456789ab/design.json", "system_graphs/mine.json")
STAYS = {"die": "ANOTHER 60", "config": "L9"}


def _remember(ws: Path, die: str, cfg: str, **other_results) -> None:
    """Every store of a workspace that names a motor, naming ``die`` / ``cfg``."""
    _write(ws / ".duty_results.json", {"version": 1, "results": {
        die: {cfg: {"rated": {"coupled": {"t_max": 88.0}}}}, **other_results}})
    _write(ws / ".family_context.json", {"die": die, "config": cfg, "duty": "rated"})
    _write(ws / ".panel_settings.json", {"thermal": {WHO: {"settings": {}, "motor": f"{die}|{cfg}",
                                                           "by_motor": {f"{die}|{cfg}": {"settings": {"a": 1}}}}}})
    _write(ws / "user_motors.json", {WHO: {"um_1": {"id": "um_1", "name": "mine", "src": {"die": die, "config": cfg}}}})
    _write(ws / ".user_prefs.json", {WHO: {"locale": "en", "last_motor": {
        "ref_id": None, "die": die, "config": cfg, "duty": "rated"}}})
    _write(ws / "saved_simulations.json", {"local": [{"id": "s1", "name": "a run", "results": {"T": 1.0},
                                                      "source": {"die": die, "config": cfg, "layer": "shared"}}]})
    _write(ws / "agent_designs" / "d-0123456789ab" / "design.json", {
        "id": "d-0123456789ab", "owner": WHO, "base": {"die": die, "config": cfg, "duty": "rated", "slots": 12},
        "alternatives": [dict(STAYS), {"die": die, "config": cfg, "duty": "peak"}]})
    _write(ws / "system_graphs" / "mine.json", {"name": "mine", "edges": [], "nodes": [
        {"id": "motor", "parameters": {"die": die, "config": cfg}}, {"id": "prop", "parameters": {"diameter_in": 10.0}},
        {"id": "motor2", "parameters": dict(STAYS)}]})


def _remembered(ws: Path) -> dict:
    ctx, thermal = _read(ws / ".family_context.json"), _read(ws / ".panel_settings.json")["thermal"][WHO]
    src, last = _read(ws / "user_motors.json")[WHO]["um_1"]["src"], _read(ws / ".user_prefs.json")[WHO]["last_motor"]
    sim = _read(ws / "saved_simulations.json")["local"][0]["source"]
    design, nodes = _read(ws / MEMORIES[6]), _read(ws / MEMORIES[7])["nodes"]
    assert design["alternatives"][0] == STAYS and nodes[2]["parameters"] == STAYS          # another motor is not touched
    alt, node = design["alternatives"][1], nodes[0]["parameters"]
    return {"results": {f"{d}|{c}" for d, cs in _read(ws / ".duty_results.json")["results"].items() for c in cs},
            "context": f"{ctx['die']}|{ctx['config']}", "panel": thermal["motor"], "panel_keys": list(thermal["by_motor"]),
            "my_motor": f"{src['die']}|{src['config']}", "last_motor": f"{last['die']}|{last['config']}",
            "saved_simulation": f"{sim['die']}|{sim['config']}", "graph": f"{node['die']}|{node['config']}",
            "design": f"{design['base']['die']}|{design['base']['config']}", "design_alternative": f"{alt['die']}|{alt['config']}"}


def _all_name(key: str, *more_results: str) -> dict:
    return {"results": {key, *more_results}, "context": key, "panel": key, "panel_keys": [key], "my_motor": key,
            "last_motor": key, "saved_simulation": key, "graph": key, "design": key, "design_alternative": key}


def _private_copy(works: Path, name: str, die: str, cfg: str) -> Path:
    """The workspace of another account that holds its OWN die of the same name, and remembers that one."""
    ws = works / name
    (ws / "dies" / die).mkdir(parents=True)
    (ws / "dies" / die / "die.yaml").write_text(f"name: {die}\ngeometry: {{}}\n", encoding="utf-8")
    _remember(ws, die, cfg)
    return ws


def test_a_shared_die_rename_follows_into_every_workspace(die_layered):  # noqa: F811
    ws, new = die_layered["ws"], "SHAREDA 40 admin"
    _remember(ws, LAYER_SHARED_DIE, CFG, **{LAYER_OWN_DIE: {CFG: {"rated": {"thermal": {"t_max": 80.0}}}}})
    copy = _private_copy(ws.parent, "copyholder", LAYER_SHARED_DIE, CFG)
    before = [(copy / n).read_bytes() for n in MEMORIES]
    url, h = f"/api/family/die/{LAYER_SHARED_DIE}", die_layered["admin"]
    dry = die_layered["client"].patch(url + "?dry_run=1", json={"name": new}, headers=h).json()
    assert {Path(c["where"]).relative_to(ws).as_posix() for c in dry["changes"] if ws in Path(c["where"]).parents} == set(MEMORIES)
    r = die_layered["client"].patch(url, json={"name": new}, headers=h)
    assert r.status_code == 200, r.text
    assert _remembered(ws) == _all_name(f"{new}|{CFG}", f"{LAYER_OWN_DIE}|{CFG}")
    # an own die of the same name: the name means that copy, which keeps its name - and so do its results
    assert [(copy / n).read_bytes() for n in MEMORIES] == before


def test_a_shared_configuration_rename_leaves_a_private_copy_alone(cfg_layered):  # noqa: F811
    ws = cfg_layered["ws"]
    _remember(ws, C_DIE, C_CFG)
    copy = _private_copy(ws.parent, "copyholder", C_DIE, C_CFG)
    before = [(copy / n).read_bytes() for n in MEMORIES]
    r = cfg_layered["client"].post(f"/api/family/config/{C_DIE}/{C_CFG}/rename", json={"name": C_NEW},
                                   headers=cfg_layered["admin"])
    assert r.status_code == 200, r.text
    assert _remembered(ws) == _all_name(f"{C_DIE}|{C_NEW}")
    assert [(copy / n).read_bytes() for n in MEMORIES] == before


def test_a_private_die_of_the_new_name_does_not_block_the_rename(die_layered):  # noqa: F811
    """Somebody's workspace has a die of the NEW name with results: his own machine.  It is neither merged nor in the way."""
    ws, new = die_layered["ws"], "SHAREDA 40 admin"
    own = _private_copy(ws.parent, "copyholder", new, CFG)
    before = (own / ".duty_results.json").read_bytes()
    r = die_layered["client"].patch(f"/api/family/die/{LAYER_SHARED_DIE}", json={"name": new}, headers=die_layered["admin"])
    assert r.status_code == 200, r.text
    assert (own / ".duty_results.json").read_bytes() == before


# ── the motor cards: tied to their motor by the name alone ─────────────────────────────────────────────────────────────────

def _cards(base: Path, die: str, cfg: str) -> None:
    _write(base / "motor_catalog.json", {"tiers": [], "diameters_mm": [], "motors": [
        {"id": "c1", "name": f"{die} {cfg}", "passport": {"passport": {"L0_mm": 12.0}}}, {"id": "c2", "name": "ANOTHER 60 L9"},
        {"id": "c3", "name": "a name of its own", "die": die, "config": cfg}]})
    _write(base / "motor_presets.json", {"p1": {"id": "p1", "name": f"{die} {cfg}"}, "p2": {"id": "p2", "name": "ANOTHER 60 L9"}})


def _card_names(base: Path) -> list:
    cards, presets = _read(base / "motor_catalog.json")["motors"], _read(base / "motor_presets.json")
    return [c["name"] for c in cards] + [f"{cards[2]['die']} {cards[2]['config']}"] + [p["name"] for p in presets.values()]


def _named(die: str, cfg: str) -> list:
    return [f"{die} {cfg}", "ANOTHER 60 L9", "a name of its own", f"{die} {cfg}", f"{die} {cfg}", "ANOTHER 60 L9"]


def _card_places(world, die: str, cfg: str) -> tuple:
    """The reference cards every account reads, the cards of a workspace, and those beside a private copy of the die."""
    places = (world["shared"], world["ws"], _private_copy(world["ws"].parent, "copyholder", die, cfg))
    for base in places:
        _cards(base, die, cfg)
    return places


def test_the_reference_cards_follow_a_die_rename(die_layered):  # noqa: F811
    new = "SHAREDA 40 admin"
    shared, ws, copy = _card_places(die_layered, LAYER_SHARED_DIE, CFG)
    r = die_layered["client"].patch(f"/api/family/die/{LAYER_SHARED_DIE}", json={"name": new}, headers=die_layered["admin"])
    assert r.status_code == 200, r.text
    assert _card_names(shared) == _card_names(ws) == _named(new, CFG) and _card_names(copy) == _named(LAYER_SHARED_DIE, CFG)


def test_the_reference_cards_follow_a_configuration_rename(cfg_layered):  # noqa: F811
    shared, ws, copy = _card_places(cfg_layered, C_DIE, C_CFG)
    r = cfg_layered["client"].post(f"/api/family/config/{C_DIE}/{C_CFG}/rename", json={"name": C_NEW}, headers=cfg_layered["admin"])
    assert r.status_code == 200, r.text
    assert _card_names(shared) == _card_names(ws) == _named(C_DIE, C_NEW) and _card_names(copy) == _named(C_DIE, C_CFG)


def test_a_rename_in_a_workspace_leaves_the_reference_cards_alone(die_layered):  # noqa: F811
    shared, ws, new = die_layered["shared"], die_layered["ws"], "OWNA 40 alice"
    _cards(shared, LAYER_OWN_DIE, CFG)
    _cards(ws, LAYER_OWN_DIE, CFG)
    r = die_layered["client"].patch(f"/api/family/die/{LAYER_OWN_DIE}", json={"name": new}, headers=die_layered["alice"])
    assert r.status_code == 200, r.text
    assert _card_names(ws) == _named(new, CFG) and _card_names(shared) == _named(LAYER_OWN_DIE, CFG)


# ── the way back ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(os.name != "posix", reason="an open file cannot be replaced on Windows: it is written in place there")
def test_an_undo_puts_a_file_back_whole(tmp_path):
    p = tmp_path / "store.json"
    p.write_bytes(b"after " * 5000)
    p.chmod(0o640)
    with open(p, "rb", buffering=0) as reader:                      # somebody has just opened the store to read it
        DRN._restore_bytes(p, b"before")
        assert reader.read() == b"after " * 5000                      # ... and gets all of what he opened
    assert p.read_bytes() == b"before" and p.stat().st_mode & 0o777 == 0o640 and list(tmp_path.iterdir()) == [p]
    gone = tmp_path / "folder" / "was_moved.json"
    DRN._restore_bytes(gone, b"back")
    assert gone.read_bytes() == b"back" and [f.name for f in gone.parent.iterdir()] == [gone.name]


# ── the product revision ──────────────────────────────────────────────────────────────────────────────────────────────────

def _revision_a(world: Path, monkeypatch, die: str, cfg: str) -> Path:
    """Rev A of the motor, with the snapshot of its two documents.  -> the snapshot folder."""
    from motor_ai_sim import motor_revisions as MR
    monkeypatch.setenv("MOTRES_MOTOR_REVISIONS_ROOT", str(world / "revisions"))
    snap = world / "revisions" / "snapshots" / "line1" / "A"
    snap.mkdir(parents=True)
    shutil.copyfile(world / "dies" / die / "die.yaml", snap / "die.yaml")
    shutil.copyfile(world / "dies" / die / f"{cfg}.yaml", snap / "config.yaml")
    _write(world / "revisions" / "revisions.json", {"lineages": {"line1": {
        "id": "line1", "title": MR._title(die, cfg), "revisions": [{"rev": "A", "die": die, "config": cfg, "frozen": False, "snapshot": {
            "taken_at": "2026-12-01T10:00:00Z", "die_sha256": MR._sha(snap / "die.yaml"),
            "config_sha256": MR._sha(snap / "config.yaml")}}]}}})
    return snap


def test_a_die_rename_keeps_the_revision_intact(die_world, monkeypatch):  # noqa: F811
    """The snapshot matched the live documents before the rename.  Only the name changed, so it still does."""
    from motor_ai_sim import motor_revisions as MR
    snap = _revision_a(die_world, monkeypatch, OLD, CFG)
    assert MR._intact(MR.find(OLD, CFG)[1]) is True
    rename_die(die_world)
    lin, rev = MR.find(NEW, CFG)
    assert lin["title"] == MR._title(NEW, CFG) and MR._intact(rev) is True
    assert rev["snapshot"]["die_sha256"] == MR._sha(snap / "die.yaml") == MR._sha(die_world / "dies" / NEW / "die.yaml")


def test_a_die_rename_does_not_hide_an_edit_made_since_the_revision(die_world, monkeypatch):  # noqa: F811
    from motor_ai_sim import motor_revisions as MR
    snap = _revision_a(die_world, monkeypatch, OLD, CFG)
    live = die_world / "dies" / OLD / f"{CFG}.yaml"
    live.write_text(live.read_text(encoding="utf-8") + "note: changed since\n", encoding="utf-8")
    held = (snap / "config.yaml").read_bytes()
    rename_die(die_world)
    assert MR._intact(MR.find(NEW, CFG)[1]) is False and (snap / "config.yaml").read_bytes() == held


# ── the saved versions of a configuration ─────────────────────────────────────────────────────────────────────────────────

def test_a_rename_takes_only_its_own_saved_versions(cfg_world):  # noqa: F811
    """``<name>.<stamp>.yaml``: a configuration whose name begins with this one and a dot keeps its versions."""
    from motor_ai_sim.routes import family as fam
    hist = Path(str(fam._dies_dir())) / ".history" / C_DIE
    longer = hist / f"{C_CFG}.5.20261101-070300.yaml"
    longer.write_text(f"name: {C_CFG}.5\n", encoding="utf-8")
    rename_config()
    assert longer.is_file() and not (hist / f"{C_NEW}.5.20261101-070300.yaml").exists()
    assert (hist / f"{C_NEW}.20261101-070300.yaml").is_file()


# ── two writers at once ───────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("rewrite", [DRN._json_file_rename, CM._json_rewrite], ids=["die rename", "configuration move"])
def test_a_save_during_the_rename_is_not_lost(tmp_path, rewrite):
    """Somebody saves the same store while the rename holds its document: both changes are in the file afterwards."""
    from motor_ai_sim import json_store
    p = tmp_path / "store.json"
    _write(p, {"motor": "old", "other": 0})
    reading, saved = threading.Event(), threading.Event()

    def somebody_else() -> None:
        reading.wait(5.0)
        json_store.mutate_json(p, lambda d: d.__setitem__("other", 1), default={})
        saved.set()

    def follow(doc: dict) -> int:
        reading.set()
        saved.wait(0.5)                          # without the store's lock the other save lands here
        doc["motor"] = "new"
        return 1
    ctx = SimpleNamespace(dry_run=False, undo=[], add=lambda *a, **k: None, backup=lambda *a, **k: None)
    t = threading.Thread(target=somebody_else, daemon=True)
    t.start()
    assert rewrite(ctx, "x", p, follow, "name")
    t.join(5.0)
    assert _read(p) == {"motor": "new", "other": 1}


# ── a failure after all of them puts every one back ───────────────────────────────────────────────────────────────────────

def _boom(_ctx) -> None:
    raise RuntimeError("disk full")


def test_a_failed_die_rename_restores_the_links(die_world, monkeypatch):  # noqa: F811
    _project_documents(PROJECT, OLD, CFG, (OTHER, "L1"))
    _remember(die_world / "ws", OLD, CFG)
    _digest_records(die_world, monkeypatch, OLD, CFG, (NEW, CFG))
    _purchase(die_world, ELSEWHERE, [(OLD, CFG), ELSEWHERE])
    _revision_a(die_world, monkeypatch, OLD, CFG)
    before = _tree_digest(die_world)
    monkeypatch.setattr(DRN, "GLOBAL_STEPS", DRN.GLOBAL_STEPS + (_boom,))
    with pytest.raises(RuntimeError, match="disk full"):
        rename_die(die_world)
    assert _tree_digest(die_world) == before


def test_a_failed_configuration_rename_restores_the_links(cfg_world, monkeypatch):  # noqa: F811
    from fastapi import HTTPException
    _project_documents(C_PROJECT, C_DIE, C_CFG, (C_DIE, C_SIB))
    _remember(cfg_world / "ws", C_DIE, C_CFG)
    _digest_records(cfg_world, monkeypatch, C_DIE, C_CFG, (C_DIE, C_NEW))
    _purchase(cfg_world, (C_DIE, C_SIB), [(C_DIE, C_CFG), (C_DIE, C_SIB)])
    before = cfg_digest(cfg_world)
    monkeypatch.setattr(CM, "GLOBAL_STEPS", CM.GLOBAL_STEPS + (_boom,))
    with pytest.raises((RuntimeError, HTTPException)):
        rename_config()
    assert cfg_digest(cfg_world) == before
