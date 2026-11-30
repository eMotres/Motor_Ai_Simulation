"""Renaming a configuration inside a take: asked by the holder, part of the change list and its hash, approved, executed by the save with the one executor
(config_move) - saved optimisation runs, results, project links follow; nothing is renamed before the save (owner 2026-11-30).  Generic fixtures only."""
from __future__ import annotations

import json

import yaml

from tests.test_take_promote_http import CFG, DIE, GEO, OTHER, OWNER, CUST, stack  # noqa: F401

NEW = "L50-16t"


def _take(c, who=OWNER, **kw):
    r = c.post("/api/take", json={"die": DIE, "config": CFG, "load": False, "purpose": "rename", **kw}, headers=c.hdr(who))
    assert r.status_code == 200, r.text
    return r.json()["take"]["id"]


def _seed_runs(c):
    p = c.shared / "optimization_runs" / CFG
    p.mkdir(parents=True)
    (p / "r1.json").write_text(json.dumps({"schema": 1, "run_id": "r1"}), encoding="utf-8")


def test_the_rename_is_asked_approved_and_done_by_the_save(stack):
    c = stack
    _seed_runs(c)
    tid = _take(c)
    mine = c.hdr(OWNER, **{"X-Take-Id": tid})
    r = c.post(f"/api/take/{tid}/rename", json={"name": NEW}, headers=mine)
    assert r.status_code == 200, r.text
    stores = {ch["store"] for ch in r.json()["plan"]["changes"]}
    assert {"catalog", "optimization_runs", "duty_results"} <= stores
    assert (c.shared / f"{CFG}.yaml").is_file() and not (c.shared / f"{NEW}.yaml").exists()           # nothing renamed yet
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    assert rep["class"] == "design" and any(k["path"] == "name (rename)" and k["after"] == NEW for k in rep["keys"])
    assert c.post(f"/api/take/{tid}/promote", json={}, headers=mine).json()["detail"]["code"] == "approval_required"
    assert c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.hdr(OWNER)).status_code == 200
    dry = c.post(f"/api/take/{tid}/promote", json={"dry_run": True}, headers=mine).json()
    assert dry["ok"] is True and dry["rename"] == {"from": CFG, "to": NEW} and dry["rename_plan"]["changes"]
    assert (c.shared / f"{CFG}.yaml").is_file()
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=mine)
    assert r.status_code == 200, r.text
    assert r.json()["renamed"]["to"] == NEW
    assert not (c.shared / f"{CFG}.yaml").exists()
    doc = yaml.safe_load((c.shared / f"{NEW}.yaml").read_text(encoding="utf-8"))
    assert doc["name"] == NEW and doc["die"] == DIE
    assert (c.shared / "optimization_runs" / NEW / "r1.json").is_file() and not (c.shared / "optimization_runs" / CFG).exists()
    led = json.loads((c.shared.parent.parent / ".duty_results.json").read_text(encoding="utf-8"))["results"][DIE]
    assert NEW in led and CFG not in led
    r = c.get("/api/projects/alpha/motors", headers=c.hdr(OWNER))
    assert NEW in json.dumps(r.json()) and f'"{CFG}"' not in json.dumps(r.json())


def test_only_the_holder_asks_and_a_clash_or_a_bad_name_is_refused(stack):
    c = stack
    tid = _take(c)
    assert c.post(f"/api/take/{tid}/rename", json={"name": NEW}, headers=c.hdr(OTHER)).status_code == 403
    mine = c.hdr(OWNER, **{"X-Take-Id": tid})
    assert c.post(f"/api/take/{tid}/rename", json={"name": CFG}, headers=mine).status_code == 422
    assert c.post(f"/api/take/{tid}/rename", json={"name": "die"}, headers=mine).status_code == 422
    (c.shared / "Taken.yaml").write_text(yaml.safe_dump({"name": "Taken", "die": DIE}), encoding="utf-8")
    assert c.post(f"/api/take/{tid}/rename", json={"name": "taken"}, headers=mine).status_code in (409, 422)
    assert c.post(f"/api/take/{tid}/rename", json={"name": NEW, "config": "Taken"}, headers=mine).status_code == 409      # a configuration take covers its own only


def test_a_changed_name_voids_the_approval_and_withdrawing_it_leaves_a_plain_take(stack):
    c = stack
    tid = _take(c)
    mine = c.hdr(OWNER, **{"X-Take-Id": tid})
    c.post(f"/api/take/{tid}/rename", json={"name": NEW}, headers=mine)
    h1 = c.get(f"/api/take/{tid}/report", headers=mine).json()["hash"]
    assert c.post(f"/api/take/{tid}/approve", json={"hash": h1}, headers=c.hdr(OWNER)).status_code == 200
    c.post(f"/api/take/{tid}/rename", json={"name": "L50-20t"}, headers=mine)
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    assert rep["hash"] != h1 and rep["approved"] is False
    assert c.delete(f"/api/take/{tid}/rename", headers=mine).status_code == 200
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    assert rep["keys"] == [] and rep["class"] == "recompute"


def test_a_clash_that_appears_after_the_ask_stops_the_save_and_changes_nothing(stack):
    c = stack
    tid = _take(c)
    mine = c.hdr(OWNER, **{"X-Take-Id": tid})
    c.post(f"/api/take/{tid}/rename", json={"name": NEW}, headers=mine)
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.hdr(OWNER))
    (c.shared / f"{NEW}.yaml").write_text(yaml.safe_dump({"name": NEW, "die": DIE}), encoding="utf-8")
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=mine)
    assert r.status_code == 409 and r.json()["detail"]["code"] in ("rename_refused", "catalog_changed")
    assert (c.shared / f"{CFG}.yaml").is_file()
