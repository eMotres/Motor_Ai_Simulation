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
