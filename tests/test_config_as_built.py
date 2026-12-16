"""AS BUILT - read only (``motor_ai_sim.config_as_built`` + ``/api/config-as-built`` + the write guard in ``routes.family._save_yaml`` and the
writers that do not pass it).  A built configuration stays VISIBLE and loadable; nothing changes it.

Checked: admin only, reason required, history in the same write, shared catalogue only, a missing configuration refused; the flag in the
die view (who / why for admins only), the project card and the production header; every guarded writer refuses with ``config_as_built``
and leaves the file bytes as they were; a die sheet change that moves an as-built build is refused (``would_alter_as_built``) and one
that does not is allowed; a die rename carries the keys; a damaged store fails closed and is never overwritten; with NO as-built
configuration every guarded route answers as before.  Also (coordinator 2026-12-10): a production's ``spec_config`` follows a
configuration rename and a die rename, and a move it cannot follow is refused.  Temporary layers and stores, neutral names, no solver."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from motor_ai_sim import config_as_built as CAB
from tests.test_config_archive import ADMIN, DIE, NEWCFG, OLDCFG, OTHER, WSDIE, client, env  # noqa: F401  (fixture)


def _shared(env) -> Path:
    return env["srv"] / "shared" / "dies"


def _cfg_bytes(env, die=DIE, cfg=OLDCFG) -> bytes:
    return (_shared(env) / die / f"{cfg}.yaml").read_bytes()


def _put(env, cfg=OLDCFG, as_built=True, reason="built for the first lot", who="admin", die=DIE):
    body = {"as_built": as_built} if reason is None else {"as_built": as_built, "reason": reason}
    return client.put(f"/api/config-as-built/{die}/{cfg}", headers=env[who], json=body)


def _audit(env) -> list:
    p = env["tmp"] / "audit.jsonl"
    return [json.loads(x)["action"] for x in p.read_text().splitlines()] if p.exists() else []


def _tree_cfg(env, who, die=DIE, cfg=OLDCFG) -> dict:
    r = client.get("/api/family/tree", headers=env[who])
    assert r.status_code == 200, r.text
    d = next(x for x in r.json()["dies"] if x["name"] == die)
    return next(c for c in d["configs"] if c["name"] == cfg)


def _code(r) -> str:
    d = r.json().get("detail")
    return (d.get("code") if isinstance(d, dict) else None) or r.json().get("code") or ""


# ── the state and its route ────────────────────────────────────────────────────────────────────────────────────────────────

def test_an_admin_sets_and_clears_it_with_history_and_audit_and_nothing_on_disk_moves(env):
    before = _cfg_bytes(env)
    r = _put(env)
    assert r.status_code == 200, r.text
    assert r.json()["as_built"]["by"] == ADMIN and r.json()["as_built"]["reason"] == "built for the first lot"
    assert CAB.is_as_built(DIE, OLDCFG) and not CAB.is_as_built(DIE, NEWCFG)
    assert _put(env).status_code == 409                                        # already
    listed = client.get("/api/config-as-built", headers=env["admin"]).json()["configs"]
    assert [(c["die"], c["config"]) for c in listed] == [(DIE, OLDCFG)]
    assert _put(env, as_built=False, reason="set by mistake").status_code == 200
    assert not CAB.is_as_built(DIE, OLDCFG)
    assert _put(env, as_built=False, reason="again").status_code == 404
    st = client.get(f"/api/config-as-built/{DIE}/{OLDCFG}", headers=env["admin"]).json()
    assert st["as_built"] is None and [(h["action"], h["reason"]) for h in st["history"]] == [
        ("set", "built for the first lot"), ("clear", "set by mistake")]
    assert _audit(env) == ["config.as_built", "config.as_built_clear"]
    assert _cfg_bytes(env) == before


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_a_reason_is_required(env, reason):
    assert _put(env, reason=reason).status_code == 422
    assert not CAB.store_path().exists()


def test_only_an_admin_only_the_shared_catalogue_only_an_existing_configuration(env):
    assert _put(env, who="a").status_code == 403
    assert client.get("/api/config-as-built", headers=env["a"]).status_code == 403
    assert _put(env, cfg="NOPE-1t").status_code == 404
    r = _put(env, die=WSDIE)
    assert r.status_code == 409 and r.json().get("code") == "config.archive_shared_only"
    assert not CAB.store_path().exists() and _audit(env) == []


def test_allowed_while_a_project_and_a_production_link_it(env):
    from motor_ai_sim.development import store
    store.create_project({"id": "p1", "title": "Pump", "status": "design", "customer_org": "Org", "created_at": "t",
                          "updated_at": "t", "notes": "", "members": [], "pending_invites": [],
                          "linked_motors": [{"die": DIE, "config": OLDCFG, "status": "current"}]})
    _production(env, OLDCFG)
    assert _put(env).status_code == 200


# ── visibility unchanged, the flag in the views ───────────────────────────────────────────────────────────────────────────

def test_it_stays_visible_and_the_listing_says_who_and_why_to_admins_only(env):
    assert "as_built" not in _tree_cfg(env, "admin")                           # no key at all while it is not as built
    _put(env)
    adm = _tree_cfg(env, "admin")["as_built"]
    assert adm["by"] == ADMIN and adm["reason"] == "built for the first lot" and adm["since"]
    usr = _tree_cfg(env, "a")["as_built"]                                       # still listed for a customer, flag and date only
    assert usr == {"since": adm["since"]}
    assert client.get(f"/api/family/payload/{DIE}/{OLDCFG}", headers=env["a"]).status_code == 200
    assert "as_built" not in _tree_cfg(env, "admin", cfg=NEWCFG)


def test_the_project_card_and_the_production_header_carry_the_flag(env):
    from motor_ai_sim.development import store
    from motor_ai_sim.production import routes as PRR
    store.create_project({"id": "p1", "title": "Pump", "status": "design", "customer_org": "Org", "created_at": "t",
                          "updated_at": "t", "notes": "", "members": [], "pending_invites": [],
                          "linked_motors": [{"die": DIE, "config": OLDCFG, "status": "current"},
                                            {"die": DIE, "config": NEWCFG, "status": "trial"}]})
    r = client.get("/api/projects/p1", headers=env["admin"])
    assert r.status_code == 200, r.text
    assert all("as_built" not in m for m in r.json()["linked_motors"])        # before: the entries as they were
    _put(env)
    lm = client.get("/api/projects/p1", headers=env["admin"]).json()["linked_motors"]
    assert lm[0]["as_built"]["reason"] == "built for the first lot" and "as_built" not in lm[1]
    rec = {"die": DIE, "config": OLDCFG}
    assert set(PRR._with_as_built(rec, {"role": "admin"})["as_built"]) == {"since", "by", "reason"}
    assert set(PRR._with_as_built(rec, {"role": "oem"})["as_built"]) == {"since"}
    assert PRR._with_as_built({"die": DIE, "config": NEWCFG}, {"role": "admin"}) == {"die": DIE, "config": NEWCFG}


# ── the write guard: every writer refuses, the bytes stay ─────────────────────────────────────────────────────────────────

_ROUTES = [
    ("patch", f"/api/family/config/{DIE}/{OLDCFG}/limits", {"winding_c": 150}),
    ("put", f"/api/family/config/{DIE}/{OLDCFG}/applications", {"applications": ["robot"]}),
    ("post", f"/api/family/config/{DIE}/{OLDCFG}/rename", {"name": "L60-15t-b"}),
    ("patch", f"/api/family/config/{DIE}/{OLDCFG}", {"name": "L60-15t-b"}),
    ("post", f"/api/family/config/{DIE}/{OLDCFG}/move", {"target_die": OTHER}),
    ("delete", f"/api/family/config/{DIE}/{OLDCFG}", None),
    ("post", "/api/family/duty", {"die": DIE, "config": OLDCFG, "duty": {"name": "rated", "current_arms": 10, "rpm": 1000}}),
]


@pytest.mark.parametrize("method,path,body", _ROUTES)
def test_every_writer_refuses_and_the_file_stays(env, method, path, body):
    _put(env)
    before = _cfg_bytes(env)
    kw = {"json": body} if body is not None else {}
    r = getattr(client, method)(path, headers=env["admin"], **kw)
    assert r.status_code == 409 and _code(r) == CAB.CODE, (path, r.status_code, r.text)
    assert "load it into your workspace and save as a new configuration" in r.text
    assert _cfg_bytes(env) == before


def test_without_any_as_built_configuration_the_routes_answer_as_before(env):
    steps = [_ROUTES[0], _ROUTES[1], _ROUTES[2],                                     # limits, applications, rename to L60-15t-b
             ("post", f"/api/family/config/{DIE}/L60-15t-b/duplicate", {"name": "L60-15t-c"}),
             ("post", f"/api/family/config/{DIE}/L60-15t-c/move", {"target_die": OTHER}),
             ("delete", f"/api/family/config/{DIE}/L60-15t-b", None)]
    for method, path, body in steps:
        kw = {"json": body} if body is not None else {}
        r = getattr(client, method)(path, headers=env["admin"], **kw)
        assert r.status_code == 200, (path, r.text)
    assert yaml.safe_load((_shared(env) / OTHER / "L60-15t-c.yaml").read_text())["applications"] == ["robot"]
    assert not (_shared(env) / DIE / f"{OLDCFG}.yaml").exists() and not (_shared(env) / DIE / "L60-15t-b.yaml").exists()
    assert not CAB.store_path().exists()                                        # the guard never wrote, nor needed, a store


def test_a_copy_of_it_is_a_new_configuration_and_allowed(env):
    _put(env)
    r = client.post(f"/api/family/config/{DIE}/{OLDCFG}/duplicate", headers=env["admin"], json={"name": "L60-15t-v2"})
    assert r.status_code == 200, r.text
    assert (_shared(env) / DIE / "L60-15t-v2.yaml").is_file() and not CAB.is_as_built(DIE, "L60-15t-v2")
    r = client.post(f"/api/family/config/{DIE}/{NEWCFG}/duplicate", headers=env["admin"], json={"name": OLDCFG})
    assert r.status_code == 409                                                # never a copy OVER it


def test_the_history_restore_route_refuses(env):
    assert client.patch(f"/api/family/config/{DIE}/{OLDCFG}/limits", headers=env["admin"], json={"winding_c": 150}).status_code == 200
    snaps = sorted((_shared(env) / ".history" / DIE).glob(f"{OLDCFG}.*.yaml"))
    assert snaps
    stamp = snaps[0].name[len(OLDCFG) + 1:].split(".")[0]
    _put(env)
    before = _cfg_bytes(env)
    r = client.post("/api/family/history/restore", headers=env["admin"], json={"die": DIE, "config": OLDCFG, "stamp": stamp})
    assert r.status_code == 409 and _code(r) == CAB.CODE, r.text
    assert _cfg_bytes(env) == before


def test_the_edit_lock_flag_is_not_a_change_of_the_build(env):
    _put(env)
    r = client.patch(f"/api/family/config/{DIE}/{OLDCFG}/lock", headers=env["admin"], json={"locked": True})
    assert r.status_code == 200, r.text
    assert yaml.safe_load(_cfg_bytes(env))["locked"] is True


def test_a_take_of_it_is_refused(env):
    _put(env)
    r = client.post("/api/take", headers=env["admin"], json={"die": DIE, "config": OLDCFG, "purpose": "recompute", "load": False})
    assert r.status_code == 409 and _code(r) == CAB.CODE, r.text


def test_the_take_save_refuses_its_file_results_runs_and_a_sheet_that_moves_its_build(env, tmp_path, monkeypatch):
    from motor_ai_sim import take_promote as TP
    from motor_ai_sim import takes as TK
    _put(env)
    take = {"id": "t1", "die": DIE, "config": OLDCFG, "scope": "die"}
    assert TP._as_built_problems(take, {"files": [{"file": f"{NEWCFG}.yaml"}]}, [], []) == []
    (code, _m, extra), = TP._as_built_problems(take, {"files": [{"file": f"{OLDCFG}.yaml"}]}, [], [])
    assert code == CAB.CODE and extra["configs"] == [OLDCFG]
    assert TP._as_built_problems(take, {"files": []}, [{"config": OLDCFG}], [])[0][0] == CAB.CODE
    assert TP._as_built_problems(take, {"files": []}, [], [(OLDCFG, "rated")])[0][0] == CAB.CODE
    layer = tmp_path / "layer"
    (layer / DIE).mkdir(parents=True)
    monkeypatch.setattr(TK, "dies_layer_dir", lambda tid: layer)
    die_doc = yaml.safe_load((_shared(env) / DIE / "die.yaml").read_text())
    (layer / DIE / "die.yaml").write_text(yaml.safe_dump({**die_doc, "locked": True}), encoding="utf-8")
    assert TP._as_built_problems(take, {"files": [{"file": "die.yaml"}]}, [], []) == []          # same build: allowed
    die_doc["geometry"]["magnet_height"] = 1.5
    (layer / DIE / "die.yaml").write_text(yaml.safe_dump(die_doc), encoding="utf-8")
    (code, _m, extra), = TP._as_built_problems(take, {"files": [{"file": "die.yaml"}]}, [], [])
    assert code == CAB.CODE_SHEET and extra["configs"] == [OLDCFG]


def test_the_result_ledger_and_the_stored_fields_file_nothing_for_it(env, tmp_path, monkeypatch):
    import numpy as np
    from motor_ai_sim import duty_fields as DF
    from motor_ai_sim import duty_results as DR
    _put(env)
    with DR.using_store(DR.shared_store_path()):
        assert DR.record(DIE, OLDCFG, "rated", "thermal", {"point": {}}) is False
        assert DR.record(DIE, NEWCFG, "rated", "thermal", {"point": {}}) is True
        rows = DR.read_all()["results"][DIE]
    assert OLDCFG not in rows and NEWCFG in rows
    monkeypatch.setitem(DF._PACKERS, "thermal", lambda payload: {"arrays": {"x": np.zeros(2)}, "meta": {}})
    root = tmp_path / "dies"
    assert DF.save(DIE, OLDCFG, "rated", "thermal", {}, root=root) is None
    assert not (root / DIE / "runs" / OLDCFG).exists()
    assert DF.save(DIE, NEWCFG, "rated", "thermal", {}, root=root)


def test_a_config_move_transaction_refuses_it_and_a_copy_passes(env):
    from motor_ai_sim import config_move as CM
    from motor_ai_sim.routes import family as fam
    import sys
    _put(env)
    src = _shared(env) / DIE
    with pytest.raises(CM.MoveBlocked, match="as built"):
        CM.run(sys.modules[fam.__name__], DIE, OLDCFG, DIE, src_dir=src, dst_dir=src, dry_run=True, copy=False, glob_scope=True,
               new_cfg="L60-15t-b")
    out = CM.run(sys.modules[fam.__name__], DIE, OLDCFG, OTHER, src_dir=src, dst_dir=_shared(env) / OTHER, dry_run=True,
                 copy=True, glob_scope=True)
    assert out["ok"] and out["mode"] == "copy"


def test_it_is_not_archived_and_its_die_is_not_retired(env):
    _put(env)
    r = client.post(f"/api/config-archive/{DIE}/{OLDCFG}/archive", headers=env["admin"], json={"reason": "old"})
    assert r.status_code == 409 and r.json().get("code") == CAB.CODE
    r = client.post(f"/api/family/die/{DIE}/retire", headers=env["admin"], json={"confirm": DIE})
    assert r.status_code == 409 and _code(r) == CAB.CODE


# ── the die sheet ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _seam_write(env, doc: dict):
    """``_save_yaml`` of the SHARED die.yaml, in place (the seam itself, not a route)."""
    from motor_ai_sim.routes import family as fam
    tok = fam._IN_PLACE_PARENT.set(str(_shared(env)))
    try:
        fam._save_yaml(_shared(env) / DIE / "die.yaml", doc)
    finally:
        fam._IN_PLACE_PARENT.reset(tok)


def test_a_sheet_write_that_moves_its_build_is_refused_and_one_that_does_not_passes(env):
    from fastapi import HTTPException
    _put(env)
    p = _shared(env) / DIE / "die.yaml"
    doc = yaml.safe_load(p.read_text())
    before = p.read_bytes()
    r = client.patch(f"/api/family/die/{DIE}/geometry", headers=env["admin"], json={"keys": {"magnet_height": 1.5}})
    assert r.status_code in (409, 422), r.text                                   # 422 only when the toy sheet does not fit at all
    if r.status_code == 409:
        assert _code(r) == CAB.CODE_SHEET and r.json()["detail"]["configs"] == [OLDCFG]
    assert p.read_bytes() == before
    moved = {**doc, "geometry": {**doc["geometry"], "magnet_height": 1.5}}
    with pytest.raises(HTTPException) as exc:
        _seam_write(env, moved)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == CAB.CODE_SHEET and exc.value.detail["configs"] == [OLDCFG]
    assert p.read_bytes() == before
    _seam_write(env, {**doc, "locked": True})                                    # the build is the same: allowed
    assert yaml.safe_load(p.read_text())["locked"] is True


def test_without_an_as_built_configuration_the_sheet_writes_as_before(env):
    p = _shared(env) / DIE / "die.yaml"
    doc = yaml.safe_load(p.read_text())
    _seam_write(env, {**doc, "geometry": {**doc["geometry"], "magnet_height": 1.5}})
    assert yaml.safe_load(p.read_text())["geometry"]["magnet_height"] == 1.5


# ── a die rename carries it ───────────────────────────────────────────────────────────────────────────────────────────────

def test_a_die_rename_carries_the_state_and_its_history(env):
    _put(env)
    r = client.patch(f"/api/family/die/{DIE}", headers=env["admin"], json={"name": "NEWDIE 12_40 b"})
    assert r.status_code == 200, r.text
    assert CAB.is_as_built("NEWDIE 12_40 b", OLDCFG) and not CAB.is_as_built(DIE, OLDCFG)
    assert [h["action"] for h in CAB.history("NEWDIE 12_40 b", OLDCFG)] == ["set"]
    assert yaml.safe_load((_shared(env) / "NEWDIE 12_40 b" / f"{OLDCFG}.yaml").read_text())["die"] == "NEWDIE 12_40 b"


# ── fail closed ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_damaged_store_refuses_every_change_and_is_never_overwritten(env):
    _put(env)
    path = CAB.store_path()
    path.write_text("{ not json", encoding="utf-8")
    r = client.patch(f"/api/family/config/{DIE}/{NEWCFG}/limits", headers=env["admin"], json={"winding_c": 150})
    assert r.status_code == 409 and _code(r) == CAB.CODE
    r = client.patch(f"/api/family/die/{DIE}/lock", headers=env["admin"], json={"locked": True})
    assert r.status_code == 503 and _code(r) == "as_built_unavailable"
    assert _put(env, cfg=NEWCFG).status_code == 503
    assert _tree_cfg(env, "a", cfg=NEWCFG)["as_built"] == {"since": None, "unknown": True}   # still listed
    assert path.read_text(encoding="utf-8") == "{ not json"


# ── a production's spec configuration follows (coordinator 2026-12-10) ────────────────────────────────────────────────────

def _production(env, cfg, spec=None, die=DIE) -> Path:
    from motor_ai_sim.production import store as PS
    d = PS.path_for(die, cfg)
    d.mkdir(parents=True, exist_ok=True)
    doc = {"die": die, "config": cfg, "status": "active", **({"spec_config": spec} if spec else {})}
    (d / "production.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return d / "production.json"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_spec_config_follows_a_configuration_rename(env):
    f = _production(env, NEWCFG, spec=OLDCFG)
    plain = _production(env, OLDCFG)                                            # the renamed one's own production, no spec config
    r = client.post(f"/api/family/config/{DIE}/{OLDCFG}/rename", headers=env["admin"], json={"name": "L60-15t-b"})
    assert r.status_code == 200, r.text
    doc = json.loads(f.read_text())
    assert doc["spec_config"] == "L60-15t-b"
    (row,) = doc["spec_config_history"]
    assert row["by"] == "system" and row["old"] == OLDCFG and row["new"] == "L60-15t-b" and "renamed/moved" in row["reason"]
    from motor_ai_sim.production import store as PS
    own = json.loads((PS.path_for(DIE, "L60-15t-b") / "production.json").read_text())
    assert "spec_config" not in own and "spec_config_history" not in own and not plain.exists()


def test_a_rename_with_no_production_naming_it_changes_no_production(env):
    f = _production(env, NEWCFG, spec="L-other")
    before = _sha(f)
    r = client.post(f"/api/family/config/{DIE}/{OLDCFG}/rename", headers=env["admin"], json={"name": "L60-15t-b"})
    assert r.status_code == 200, r.text
    assert _sha(f) == before


def test_a_move_a_spec_configuration_cannot_follow_is_refused_and_a_free_one_moves(env):
    f = _production(env, NEWCFG, spec=OLDCFG)
    before = _sha(f)
    r = client.post(f"/api/family/config/{DIE}/{OLDCFG}/move", headers=env["admin"], json={"target_die": OTHER})
    assert r.status_code == 409 and "specification" in r.text, r.text
    assert _sha(f) == before and (_shared(env) / DIE / f"{OLDCFG}.yaml").is_file()
    f.unlink()
    own = _production(env, OLDCFG, spec=NEWCFG)                                 # its own production reads a configuration that stays
    r = client.post(f"/api/family/config/{DIE}/{OLDCFG}/move", headers=env["admin"], json={"target_die": OTHER})
    assert r.status_code == 409 and "specification" in r.text
    own.unlink()
    r = client.post(f"/api/family/config/{DIE}/{OLDCFG}/move", headers=env["admin"], json={"target_die": OTHER})
    assert r.status_code == 200, r.text


def test_spec_config_follows_a_die_rename(env):
    _production(env, NEWCFG, spec=OLDCFG)
    plain = _production(env, OLDCFG)
    plain_doc = json.loads(plain.read_text())
    r = client.patch(f"/api/family/die/{DIE}", headers=env["admin"], json={"name": "NEWDIE 12_40 b"})
    assert r.status_code == 200, r.text
    from motor_ai_sim.production import store as PS
    doc = json.loads((PS.path_for("NEWDIE 12_40 b", NEWCFG) / "production.json").read_text())
    assert doc["die"] == "NEWDIE 12_40 b" and doc["spec_config"] == OLDCFG
    (row,) = doc["spec_config_history"]
    assert row["by"] == "system" and row["old"] == row["new"] == OLDCFG and f"{DIE}/{OLDCFG} -> NEWDIE 12_40 b/{OLDCFG}" in row["reason"]
    other = json.loads((PS.path_for("NEWDIE 12_40 b", OLDCFG) / "production.json").read_text())
    assert other == {**plain_doc, "die": "NEWDIE 12_40 b"}                     # no spec config: only the die field followed


# ── the guards that had no test of their own (coordinator 2026-12-10) ────────────────────────────────────────────────

def test_the_refile_of_a_sandbox_run_refuses_an_as_built_configuration(env, tmp_path):
    from motor_ai_sim import duty_refile as DRF
    sb = tmp_path / "sandbox"
    sb.mkdir()
    _put(env)
    with pytest.raises(DRF.RefileError) as e:
        DRF.refile(sb, DIE, OLDCFG, "rated", dies_dir=_shared(env), check_mass=False)
    assert "as built and read only" in str(e.value)
    try:                                                                         # another configuration is not stopped by THIS guard
        DRF.refile(sb, DIE, NEWCFG, "rated", dies_dir=_shared(env), check_mass=False)
    except Exception as exc:                                                     # noqa: BLE001 - it may fail for its own reasons (an empty sandbox)
        assert "as built" not in str(exc)


def test_the_construction_and_cogging_saves_refuse_it_and_the_bytes_stay(env):
    _put(env)
    before = _cfg_bytes(env)
    for method, path, body in (
            ("put", f"/api/family/config/{DIE}/{OLDCFG}/cad_params", {"values": {}}),
            ("post", f"/api/family/config/{DIE}/{OLDCFG}/cad_rebuild", None),
            ("put", f"/api/simulation/cogging/{DIE}/{OLDCFG}", {"cogging_id": "none"})):
        kw = {"json": body} if body is not None else {}
        r = getattr(client, method)(path, headers=env["admin"], **kw)
        assert r.status_code == 409 and _code(r) == CAB.CODE, (path, r.status_code, r.text)
    r = client.post("/api/simulation/cogging/run", headers=env["admin"], json={"die": DIE, "config": OLDCFG, "save": True})
    assert r.status_code == 409 and _code(r) == CAB.CODE, r.text                # refused BEFORE any solve
    assert _cfg_bytes(env) == before
    r = client.put(f"/api/family/config/{DIE}/{NEWCFG}/cad_params", headers=env["admin"], json={"values": {}})
    assert _code(r) != CAB.CODE                                                  # a configuration that is not as built is not stopped by this guard


def test_the_die_sync_of_a_live_geometry_edit_is_skipped_while_the_die_holds_one(env, monkeypatch):
    from motor_ai_sim.routes import family as F
    ddoc = _shared(env) / DIE / "die.yaml"
    d = yaml.safe_load(ddoc.read_text(encoding="utf-8"))
    d["locked"] = False
    ddoc.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(F, "_read_ctx", lambda: {"die": DIE, "config": OLDCFG})
    monkeypatch.setattr(F._WS, "is_verified_admin_request", lambda: True)
    live = dict(d["geometry"], air_gap=float(d["geometry"].get("air_gap", 0.5)) + 0.05)
    before = ddoc.read_bytes()
    rep: dict = {}
    assert F.catalog_has_as_built(DIE) is False
    _put(env)
    assert F.catalog_has_as_built(DIE) is True and F.catalog_has_as_built(OTHER) is False
    assert F.sync_active_die_geometry(live, None, report=rep) is None
    assert ddoc.read_bytes() == before and "as_built" in str(rep)
    with CAB.writes_allowed():
        assert F.catalog_has_as_built(DIE) is False                             # the one bypass


def test_the_recompute_list_names_an_as_built_row_apart_and_lists_the_rest_as_before(env, monkeypatch):
    from motor_ai_sim import take_promote as TP
    from motor_ai_sim.routes import takes as T
    rows = [{"config": OLDCFG, "duty": "rated"}, {"config": NEWCFG, "duty": "rated"}]
    monkeypatch.setattr(TP, "older_sheet_rows", lambda die: [dict(r) for r in rows])
    monkeypatch.setattr(TP, "stale_build_rows", lambda die: [])
    path = next(rt.path for rt in T.router.routes if getattr(rt, "endpoint", None) is T.recompute_list)
    path = f"{path}?die={DIE}"
    r = client.get(path, headers=env["admin"])
    assert r.status_code == 200, r.text
    assert [x["config"] for x in r.json()["rows"]] == [OLDCFG, NEWCFG] and "as_built_skipped" not in r.json()
    _put(env)
    j = client.get(path, headers=env["admin"]).json()
    assert [x["config"] for x in j["rows"]] == [NEWCFG] and [x["config"] for x in j["as_built_skipped"]] == [OLDCFG]


# ── review of #1151 (Astra, head 6c311905): the P1s and the P2 ───────────────────────────────────────────────────────────────

def _write_cfg(env, cfg, mutate):
    p = _shared(env) / DIE / f"{cfg}.yaml"
    d = yaml.safe_load(p.read_text())
    mutate(d)
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")


def _pin_magnet_height(env, cfg=OLDCFG):
    die = yaml.safe_load((_shared(env) / DIE / "die.yaml").read_text())
    _write_cfg(env, cfg, lambda d: d.setdefault("geometry_overrides", {}).update({"magnet_height": die["geometry"]["magnet_height"]}))


def test_p1_1_a_sheet_change_of_a_pinned_key_passes_an_unpinned_one_is_refused(env):
    from fastapi import HTTPException
    _pin_magnet_height(env)
    _put(env)
    p = _shared(env) / DIE / "die.yaml"
    doc = yaml.safe_load(p.read_text())
    _seam_write(env, {**doc, "geometry": {**doc["geometry"], "magnet_height": 1.7}})              # the configuration pins it: the resolved build is the same
    assert yaml.safe_load(p.read_text())["geometry"]["magnet_height"] == 1.7
    before = p.read_bytes()
    doc = yaml.safe_load(p.read_text())
    with pytest.raises(HTTPException) as exc:                                                    # a key it does NOT pin moves the build
        _seam_write(env, {**doc, "geometry": {**doc["geometry"], "stator_diameter": float(doc["geometry"]["stator_diameter"]) + 0.5}})
    assert exc.value.status_code == 409 and exc.value.detail["code"] == CAB.CODE_SHEET
    assert p.read_bytes() == before


def test_p1_1_the_pin_route_pins_atomically_and_proves_the_build_unchanged(env):
    from fastapi import HTTPException
    die_geo = yaml.safe_load((_shared(env) / DIE / "die.yaml").read_text())["geometry"]
    before = yaml.safe_load((_shared(env) / DIE / f"{OLDCFG}.yaml").read_text())
    r = client.put(f"/api/config-as-built/{DIE}/{OLDCFG}", headers=env["admin"], json={"as_built": True, "reason": "built, pinned", "pin": True})
    assert r.status_code == 200, r.text
    cfg = yaml.safe_load((_shared(env) / DIE / f"{OLDCFG}.yaml").read_text())
    pinned = cfg["geometry_overrides"]
    assert all(pinned.get(k) == v for k, v in die_geo.items() if k in ("magnet_height", "stator_diameter", "num_slots"))
    assert cfg["coil_overrides"] and CAB.resolved_build_sig(yaml.safe_load((_shared(env) / DIE / "die.yaml").read_text()), cfg, DIE, OLDCFG) \
        == CAB.resolved_build_sig(yaml.safe_load((_shared(env) / DIE / "die.yaml").read_text()), before, DIE, OLDCFG)
    p = _shared(env) / DIE / "die.yaml"
    doc = yaml.safe_load(p.read_text())
    _seam_write(env, {**doc, "geometry": {**doc["geometry"], "stator_diameter": float(doc["geometry"]["stator_diameter"]) + 0.5}})   # now every die key is pinned
    assert CAB.is_as_built(DIE, OLDCFG)
    # pinning an already marked configuration is the same operation (a new die key added later is pinned too), admin only
    assert client.post(f"/api/config-as-built/{DIE}/{OLDCFG}/pin", headers=env["a"], json={"reason": "x"}).status_code == 403
    r = client.post(f"/api/config-as-built/{DIE}/{OLDCFG}/pin", headers=env["admin"], json={"reason": "again"})
    assert r.status_code == 200 and r.json()["pinned"] == []


def test_p1_2_an_inherited_part_material_cannot_change_while_built(env):
    from fastapi import HTTPException
    from motor_ai_sim import part_materials as pm
    parts = pm.mechanical_parts()
    key = next(iter(parts))
    default = parts[key]["material"]
    other = next(m for m in (c["id"] for c in pm.choices()) if m != default)
    p = _shared(env) / DIE / "die.yaml"
    doc = yaml.safe_load(p.read_text())
    _seam_write(env, {**doc, "part_materials": {key: other}})                                      # before marking: free
    _put(env)
    doc = yaml.safe_load(p.read_text())
    before = p.read_bytes()
    with pytest.raises(HTTPException) as exc:                                                      # removing it falls back to the default: the build changes
        _seam_write(env, {k: v for k, v in doc.items() if k != "part_materials"})
    assert exc.value.status_code == 409 and exc.value.detail["code"] == CAB.CODE_SHEET
    assert p.read_bytes() == before
    _seam_write(env, {**doc, "part_materials": {key: other}, "locked": True})                      # same effective materials: allowed


def test_p1_3_a_refused_coupled_record_changes_nothing_in_the_ledger_graft_included(env):
    from motor_ai_sim import duty_results as DR
    _put(env)
    with DR.using_store(DR.shared_store_path()):
        import json as _json
        doc = {"version": 1, "results": {DIE: {OLDCFG: {"rated": {"coupled": {"mode": "steady", "marker": "old"}}}}}}
        DR._write_all(doc)
        before = DR.shared_store_path().read_bytes()
        ok = DR._graft_limit_blocks((DIE, OLDCFG, "rated"), {"continuous_rating": {"torque_nm": 123.0}, "computed_at": "t"})
        assert ok is False
        assert DR.shared_store_path().read_bytes() == before
        DR._write_all(doc)
        assert DR.note_coupled({"computed_at": "t", "coupling": {"solve_to": "continuous", "mode": "limited",
                                                                   "continuous_rating": {"torque_nm": 123.0}}}, ) in (True, False)
        assert "continuous_rating" not in DR.get(DIE, OLDCFG)["rated"]["coupled"]


def test_p1_4_p1_5_the_maintenance_scripts_refuse_an_as_built_configuration(env, tmp_path):
    import importlib.util
    root = env["srv"]
    _put(env)
    cfg_file = _shared(env) / DIE / f"{OLDCFG}.yaml"
    other_file = _shared(env) / DIE / f"{NEWCFG}.yaml"
    assert CAB.protected_path(cfg_file) is True and CAB.protected_path(other_file) is False
    assert CAB.protected_path(_shared(env) / DIE / "die.yaml") is False
    # recompute_k_end
    spec = importlib.util.spec_from_file_location("recompute_k_end", Path(__file__).resolve().parent.parent / "scripts" / "recompute_k_end.py")
    rk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rk)
    before = cfg_file.read_bytes()
    rep = rk.run(root, apply=True, only_die=DIE)
    assert [e["config"] for e in rep.get("skipped_as_built", [])] == [OLDCFG] and cfg_file.read_bytes() == before and str(cfg_file) not in rep["written"]
    # promote_admin_catalog: nothing of an as-built configuration is replaced at APPLY time
    spec = importlib.util.spec_from_file_location("promote_admin_catalog", Path(__file__).resolve().parent.parent / "scripts" / "promote_admin_catalog.py")
    pa = importlib.util.module_from_spec(spec)
    import sys
    sys.modules["promote_admin_catalog"] = pa                                      # a dataclass module must be registered before it runs
    spec.loader.exec_module(pa)
    with pytest.raises(ValueError) as exc:
        pa.apply_plan([pa.PlannedFile(None, cfg_file, b"geometry_overrides: {motor_length: 60}\n", "x")], env["srv"] / "shared")
    assert "AS-BUILT" in str(exc.value) and cfg_file.read_bytes() == before
    # a damaged or lost sidecar protects everything
    CAB.store_path().write_text("{ broken", encoding="utf-8")
    assert CAB.protected_path(other_file) is True


def test_p1_6_a_lost_sidecar_does_not_unlock_the_marked_configurations(env):
    _put(env)
    path = CAB.store_path()
    marker = path.with_name("config_as_built.initialised")
    assert marker.exists()
    path.unlink()
    before = _cfg_bytes(env)
    r = client.patch(f"/api/family/config/{DIE}/{OLDCFG}/limits", headers=env["admin"], json={"winding_c": 150})
    assert r.status_code == 409 and _code(r) == CAB.CODE and _cfg_bytes(env) == before          # fail closed
    assert _put(env, cfg=NEWCFG).status_code == 503 and not path.exists()                         # never re-created over a lost history
    marker.unlink()                                                                                # the administrator's explicit recovery
    r = client.patch(f"/api/family/config/{DIE}/{OLDCFG}/limits", headers=env["admin"], json={"winding_c": 150})
    assert r.status_code == 200
    # a catalogue that never used the protection is not affected
    assert not CAB.is_as_built(DIE, NEWCFG)


def test_p1_7_a_mark_cannot_slip_between_a_writes_check_and_its_commit(env, monkeypatch):
    import threading
    from motor_ai_sim.routes import family as fam
    paused, release, marked = threading.Event(), threading.Event(), threading.Event()
    real = fam._replace_with_retry

    def slow(tmp, p):
        if p.name == f"{OLDCFG}.yaml":
            paused.set()                                                                           # after the guard, before the commit
            assert release.wait(10)
        return real(tmp, p)
    monkeypatch.setattr(fam, "_replace_with_retry", slow)
    errors = []

    def writer():
        try:
            doc = yaml.safe_load((_shared(env) / DIE / f"{OLDCFG}.yaml").read_text())
            doc["limits"] = {"winding_c": 155.0}
            tok = fam._IN_PLACE_PARENT.set(str(_shared(env)))
            try:
                fam._save_yaml(_shared(env) / DIE / f"{OLDCFG}.yaml", doc)
            finally:
                fam._IN_PLACE_PARENT.reset(tok)
        except Exception as exc:                                                                   # noqa: BLE001
            errors.append(exc)

    def marker():
        with CAB.lock(), CAB.writes_allowed():
            CAB.set_as_built(DIE, OLDCFG, by=ADMIN, reason="race")
        marked.set()
    w = threading.Thread(target=writer)
    w.start()
    assert paused.wait(10)
    m = threading.Thread(target=marker)
    m.start()
    assert not marked.wait(0.7), "the mark was granted while a write sat between its check and its commit"
    release.set()
    w.join(10)
    m.join(10)
    assert marked.is_set() and not errors
    assert yaml.safe_load((_shared(env) / DIE / f"{OLDCFG}.yaml").read_text())["limits"] == {"winding_c": 155.0}   # the write finished first, the mark after
    assert CAB.is_as_built(DIE, OLDCFG)


def test_p2_8_the_spec_config_rename_step_never_overwrites_a_concurrent_production_edit(env, monkeypatch):
    from motor_ai_sim import config_move as CM, json_store
    from motor_ai_sim.production import spec_config as SC
    path = _production(env, OLDCFG, spec=NEWCFG)
    real_lock = json_store.lock_for

    class _Edit:
        def __init__(self, lk, p):
            self.lk, self.p = lk, p

        def __enter__(self):
            if Path(self.p) == path and not getattr(_Edit, "done", False):
                _Edit.done = True                                                                  # an edit that completes just before this step gets the lock
                d = json.loads(path.read_text())
                d["marker"] = "concurrent production edit"
                path.write_text(json.dumps(d), encoding="utf-8")
            return self.lk.__enter__()

        def __exit__(self, *a):
            return self.lk.__exit__(*a)
    monkeypatch.setattr(json_store, "lock_for", lambda p: _Edit(real_lock(p), p))
    ctx = type("Ctx", (), {})()
    ctx.die, ctx.cfg, ctx.new_cfg, ctx.copy, ctx.renaming, ctx.dry_run, ctx.undo = DIE, NEWCFG, "renamed", False, True, False, []
    ctx.add = lambda *a, **k: None
    ctx.backup = lambda *a, **k: None
    ctx.after, ctx.actor, ctx.old_key, ctx.new_key = [], "", f"{DIE}/{NEWCFG}", f"{DIE}/renamed"
    CM.step_production_spec_config(ctx)
    d = json.loads(path.read_text())
    assert d["spec_config"] == "renamed" and d["marker"] == "concurrent production edit"


# ── review of #1151, round 2 (Astra, head af269a4c) ─────────────────────────────────────────────────────────────────────────────

def test_r2_9_the_pin_in_put_writes_nothing_when_the_mark_is_refused_or_fails(env, monkeypatch):
    before = _cfg_bytes(env)
    r = client.put(f"/api/config-as-built/{DIE}/{OLDCFG}", headers=env["admin"], json={"as_built": True, "reason": "x", "pin": True})
    assert r.status_code == 200 and _cfg_bytes(env) != before                    # a fresh pin + mark works
    pinned = _cfg_bytes(env)
    r = client.put(f"/api/config-as-built/{DIE}/{OLDCFG}", headers=env["admin"], json={"as_built": True, "reason": "again", "pin": True})
    assert r.status_code == 409 and _code(r) == "already_as_built" and _cfg_bytes(env) == pinned            # already built: nothing is pinned or written
    # a damaged store refuses BEFORE the pin is planned
    CAB.store_path().write_text("{ broken", encoding="utf-8")
    before = _cfg_bytes(env, cfg=NEWCFG)
    r = client.put(f"/api/config-as-built/{DIE}/{NEWCFG}", headers=env["admin"], json={"as_built": True, "reason": "x", "pin": True})
    assert r.status_code == 503 and _cfg_bytes(env, cfg=NEWCFG) == before


def test_r2_9_a_failed_mark_puts_the_pinned_configuration_back(env, monkeypatch):
    before = _cfg_bytes(env, cfg=NEWCFG)

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(CAB, "set_as_built", boom)
    from fastapi.testclient import TestClient
    from motor_ai_sim.api import app
    r = TestClient(app, raise_server_exceptions=False).put(f"/api/config-as-built/{DIE}/{NEWCFG}", headers=env["admin"],
                                                           json={"as_built": True, "reason": "x", "pin": True})
    assert r.status_code == 500 and _cfg_bytes(env, cfg=NEWCFG) == before and not CAB.is_as_built(DIE, NEWCFG)


def test_r2_12_the_protection_lock_fails_closed_when_the_process_lock_cannot_be_taken(env, monkeypatch):
    from motor_ai_sim import file_lock as FL
    before = _cfg_bytes(env, cfg=NEWCFG)
    monkeypatch.setattr(FL, "_enabled", lambda: True)
    monkeypatch.setattr(FL.StoreLock, "_flock", lambda self: None)                 # the flock is busy for good: the generic lock would go on without it
    r = client.patch(f"/api/family/config/{DIE}/{NEWCFG}/limits", headers=env["admin"], json={"winding_c": 177})
    assert r.status_code == 503 and _code(r) == "as_built_unavailable" and _cfg_bytes(env, cfg=NEWCFG) == before
    assert _put(env, cfg=NEWCFG).status_code == 503 and not CAB.is_as_built(DIE, NEWCFG)


def test_r2_11_the_catalogue_locks_are_taken_in_one_order(env):
    """archive lifecycle lock FIRST, then the protection lock: a die rename (archive -> as-built) and a promotion / mark / write (ordered_lock) never cycle"""
    import threading
    import time
    from motor_ai_sim import config_archive as CA
    done = []

    def rename_like():                                                         # holds the archive lock, then wants the protection lock
        with CA.lifecycle_lock():
            time.sleep(0.3)
            with CAB.lock():
                done.append("rename")

    def promote_like():                                                        # the new promotion / mark / commit order
        time.sleep(0.1)
        with CAB.ordered_lock():
            done.append("promote")
    ts = [threading.Thread(target=rename_like), threading.Thread(target=promote_like)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    assert sorted(done) == ["promote", "rename"] and not any(t.is_alive() for t in ts)       # both finished: no cycle
    import inspect
    from motor_ai_sim import take_promote as TP
    assert "_cab.ordered_lock()" in inspect.getsource(TP.promote)


def test_r2_7_a_result_cannot_commit_after_the_mark_succeeds(env, monkeypatch):
    import threading
    from motor_ai_sim import duty_results as DR
    paused, release, marked = threading.Event(), threading.Event(), threading.Event()
    real = DR._write_all

    def slow(doc):
        paused.set()
        assert release.wait(10)
        return real(doc)
    monkeypatch.setattr(DR, "_write_all", slow)
    out = {}

    def writer():
        with DR.using_store(DR.shared_store_path()):
            out["ok"] = DR.record(DIE, OLDCFG, "rated", "coupled", {"marker": "result", "computed_at": "t"})

    def marker():
        with CAB.ordered_lock(), CAB.writes_allowed():
            CAB.set_as_built(DIE, OLDCFG, by=ADMIN, reason="race")
        marked.set()
    w = threading.Thread(target=writer)
    w.start()
    assert paused.wait(10)
    m = threading.Thread(target=marker)
    m.start()
    assert not marked.wait(0.7), "the mark was granted while a result sat between its check and its commit"
    release.set()
    w.join(10)
    m.join(10)
    assert out["ok"] is True and marked.is_set() and CAB.is_as_built(DIE, OLDCFG)
    monkeypatch.setattr(DR, "_write_all", real)
    with DR.using_store(DR.shared_store_path()):
        assert DR.record(DIE, OLDCFG, "rated", "pwm", {"marker": "after", "computed_at": "t"}) is False        # now it is refused


def test_r2_4_a_die_sheet_update_by_script_cannot_move_a_protected_build(env, tmp_path):
    import importlib.util
    import sys
    _pin_magnet_height(env)
    _put(env)
    die_yaml = _shared(env) / DIE / "die.yaml"
    doc = yaml.safe_load(die_yaml.read_text())
    pinned_change = {**doc, "geometry": {**doc["geometry"], "magnet_height": 1.7}}
    unpinned_change = {**doc, "geometry": {**doc["geometry"], "stator_diameter": float(doc["geometry"]["stator_diameter"]) + 0.5}}
    assert CAB.die_sheet_moves_protected(die_yaml, pinned_change) == []
    assert CAB.die_sheet_moves_protected(die_yaml, unpinned_change) == [OLDCFG]
    spec = importlib.util.spec_from_file_location("promote_admin_catalog", Path(__file__).resolve().parent.parent / "scripts" / "promote_admin_catalog.py")
    pa = importlib.util.module_from_spec(spec)
    sys.modules["promote_admin_catalog"] = pa
    spec.loader.exec_module(pa)
    src = tmp_path / "newdie.yaml"
    src.write_text(yaml.safe_dump(unpinned_change), encoding="utf-8")
    before = die_yaml.read_bytes()
    with pytest.raises(ValueError) as exc:
        pa.apply_plan([pa.PlannedFile(src, die_yaml, None, "authoritative sheet update")], env["srv"] / "shared")
    assert "AS-BUILT" in str(exc.value) and die_yaml.read_bytes() == before


def test_r2_5_the_other_maintenance_writers_refuse_an_as_built_configuration(env, tmp_path, monkeypatch):
    import importlib.util
    import sys
    _put(env)
    scripts = Path(__file__).resolve().parent.parent / "scripts"

    def load(name):
        spec = importlib.util.spec_from_file_location(name, scripts / (name + ".py"))
        m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m
        spec.loader.exec_module(m)
        return m
    cfg_file = _shared(env) / DIE / f"{OLDCFG}.yaml"
    before = cfg_file.read_bytes()
    sa = load("set_applications")
    monkeypatch.setattr(sa, "RULES", {DIE: (["propeller"], None)})
    assert sa.run([_shared(env)], True) in (0, 1)
    assert cfg_file.read_bytes() == before                                         # the as-built one is untouched (the other configuration may be set)
    mw = load("migrate_to_workspaces")
    plan = mw.Plan()
    plan.ops.append(("copy", tmp_path / "x.yaml", cfg_file))
    (tmp_path / "x.yaml").write_text("geometry_overrides: {motor_length: 60}\n", encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        plan.run()
    assert "AS-BUILT" in str(exc.value) and cfg_file.read_bytes() == before
    for name in ("rebuild_pwm_loss_parts", "rebuild_inverter_losses"):
        m = load(name)
        store = _shared(env) / "passports"
        assert m._as_built_record({"die": DIE, "config": OLDCFG}, store / DIE / "x.json") is True
        assert m._as_built_record({"die": DIE, "config": NEWCFG}, store / "other" / "y.json") is False
    mm = load("migrate_magnet_cards_20c")
    assert mm._as_built(cfg_file) is True and mm._as_built(_shared(env) / DIE / f"{NEWCFG}.yaml") is False


def test_r2_1_a_die_coil_key_under_a_matching_coil_pin_is_no_change(env):
    from fastapi import HTTPException
    _write_cfg(env, OLDCFG, lambda d: d.update({"coil_overrides": {"wire_beng_r": 2.4}}))
    p = _shared(env) / DIE / "die.yaml"
    doc = yaml.safe_load(p.read_text())
    _seam_write(env, {**doc, "geometry": {**doc["geometry"], "wire_beng_r": 2.4}})
    _put(env)
    doc = yaml.safe_load(p.read_text())
    _seam_write(env, {**doc, "geometry": {**doc["geometry"], "wire_beng_r": 3.0}})        # the pin decides: the effective coil is the same
    assert yaml.safe_load(p.read_text())["geometry"]["wire_beng_r"] == 3.0


def test_r2_10_the_pin_freezes_the_lead_rule_and_a_later_rule_change_does_not_move_it(env, monkeypatch):
    from motor_ai_sim import coil_build as CB
    r = client.put(f"/api/config-as-built/{DIE}/{OLDCFG}", headers=env["admin"], json={"as_built": True, "reason": "x", "pin": True})
    assert r.status_code == 200 and "coil_lead_total" in r.json()["pinned"]
    d = yaml.safe_load((_shared(env) / DIE / "die.yaml").read_text())
    c = yaml.safe_load((_shared(env) / DIE / f"{OLDCFG}.yaml").read_text())
    before = CAB.resolved_build_sig(d, c, DIE, OLDCFG)
    monkeypatch.setattr(CB, "LEAD_STUB_MIN_MM", CB.LEAD_STUB_MIN_MM + 5.0)           # a future change of the lead rule
    assert CAB.resolved_build_sig(d, c, DIE, OLDCFG) == before                       # the pinned configuration does not move
    c2 = yaml.safe_load((_shared(env) / DIE / f"{NEWCFG}.yaml").read_text())
    monkeypatch.setattr(CB, "LEAD_STUB_MIN_MM", CB.LEAD_STUB_MIN_MM - 5.0)
    unpinned_before = CAB.resolved_build_sig(d, c2, DIE, NEWCFG)
    monkeypatch.setattr(CB, "LEAD_STUB_MIN_MM", CB.LEAD_STUB_MIN_MM + 5.0)
    assert CAB.resolved_build_sig(d, c2, DIE, NEWCFG) != unpinned_before             # (control: an unpinned configuration follows the rule)



def test_r2_13_the_dry_run_of_an_unmarked_die_gains_no_fields(env):
    r = client.patch(f"/api/family/die/{DIE}/geometry", headers=env["admin"], json={"keys": {"magnet_height": 1.5}, "dry_run": True, "allow_config_misfit": True})
    assert r.status_code == 200, r.text
    assert "resolved_before" not in json.dumps(r.json()) and "resolved_after" not in json.dumps(r.json())
