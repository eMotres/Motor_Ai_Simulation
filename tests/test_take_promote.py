"""Take layer part 3: scope, report, approval, promote (atomic, with backup and post-check), discard; two takes of one die (owner 2026-11-30)."""
from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim import duty_results as dr
from motor_ai_sim import take_promote as tp
from motor_ai_sim import takes
from motor_ai_sim import workspace as W
from motor_ai_sim.routes import family as fam
from motor_ai_sim.routes import takes as rt

DIE, CFG, OTHER_CFG = "Generic Die 1", "L50", "L60"
GEO = {"stator_diameter": 100.0, "num_slots": 12, "num_poles": 14, "core_thickness": 6.5, "slot_height": 19.3, "air_gap": 1.0, "magnet_height": 5.0,
       "rotor_house_height": 4.0, "tooth_width": 9.0, "slot_width": 7.74, "motor_length": 50}
A, B = "owner@example.com", "other@example.com"


def _cfg(name):
    return {"name": name, "die": DIE, "role": "motor", "locked": False, "geometry_overrides": {"motor_length": 50}, "winding": {"connection": "4S"},
            "materials": {"magnet": "N52UH"}, "duties": [{"name": "peak", "mode": "motor", "current_arms": 40.0, "rpm": 3000.0, "gamma_deg": 10.0}]}


def _row(torque, eff):
    return {"computed_at": "2026-11-01T10:00:00", "torque_nm": torque, "efficiency_pct": eff, "ripple_pct": 3.0}


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setenv(W.ENV_SHARED_ROOT, str(tmp_path / "shared"))
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)
    monkeypatch.setattr(W, "is_verified_admin_request", lambda: True)
    monkeypatch.setattr(fam, "_acting_account", lambda *a, **k: ("Owner", A))
    monkeypatch.setattr(fam, "_autolink_new_config", lambda *a, **k: None)
    monkeypatch.setattr(fam, "may_see_die", lambda *a, **k: True)
    monkeypatch.setattr(fam, "_live_parts", lambda: {})
    state = {"live": True}
    monkeypatch.setattr(fam, "live_target_problems", lambda d, c: {"ok": state["live"], "context": None, "diffs": [] if state["live"] else [{"key": "x"}]})
    root = tmp_path / "shared" / "dies" / DIE
    root.mkdir(parents=True)
    (root / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": dict(GEO)}, sort_keys=False), encoding="utf-8")
    for c in (CFG, OTHER_CFG):
        (root / f"{c}.yaml").write_text(yaml.safe_dump(_cfg(c), sort_keys=False), encoding="utf-8")
    led = tmp_path / "shared" / ".duty_results.json"
    led.write_text(json.dumps({"version": dr.VERSION, "results": {DIE: {CFG: {"peak": {"coupled": _row(5.0, 90.0)}}, OTHER_CFG: {"peak": {"coupled": _row(6.0, 91.0)}}}}, "history": {}}), encoding="utf-8")

    class Lab:
        shared, ledger, live = root, led, state

        @staticmethod
        def as_(email, take_id=""):
            es = ExitStack()
            es.enter_context(W.use_workspace(W.workspace_for_identity(email)))
            es.enter_context(W.use_caller({"id": email, "is_admin": True, "role": "admin"}))
            tok = takes.set_request_take_id(take_id)
            es.callback(takes.reset_request_take_id, tok)
            return es

        @staticmethod
        def who(email, take_id=""):
            return {"user": {"email": email}, "is_admin": True, "authorization": None, "take_id": take_id}

        @staticmethod
        def take(email, cfg=CFG, scope="config"):
            t = takes.create(DIE, cfg, scope, email, "US · " + email, "work", fam.catalog_fingerprint(DIE, cfg, scope))
            assert takes.seed_yaml_layer(t) == 3 and dr.seed_take_ledger(t) >= 1
            return t

        @staticmethod
        def rows():
            return json.loads(led.read_text(encoding="utf-8"))["results"][DIE]

        @staticmethod
        def bytes_of():
            return {p.name: p.read_bytes() for p in sorted(root.glob("*.yaml"))}
    return Lab


def _recompute(lab, t, cfg=CFG, torque=5.5):
    with lab.as_(t["holder"], t["id"]):
        assert dr.record(DIE, cfg, "peak", "coupled", _row(torque, 92.0) | {"computed_at": "2026-11-30T10:00:00"})


def _edit_duty(lab, t, name="rated"):
    with lab.as_(t["holder"], t["id"]):
        spec = fam.DutySpec(name=name, mode="motor", current_arms=55.0, rpm=2000.0, gamma_deg=0.0)
        fam.upsert_duty(fam.DutyCreate(die=DIE, config=t["config"], duty=spec), _w=lab.who(t["holder"], t["id"]))


def _promote(lab, t, dry=False):
    with lab.as_(t["holder"], t["id"]):
        return rt.promote_take(t["id"], rt.PromoteRequest(dry_run=dry), _w=lab.who(t["holder"], t["id"]))


def _code(exc):
    return exc.value.detail["code"]


def test_a_recompute_only_take_is_saved_by_its_holder_and_the_yaml_files_stay_byte_identical(lab):
    before = lab.bytes_of()
    t = lab.take(A)
    _recompute(lab, t)
    assert lab.rows()[CFG]["peak"]["coupled"]["torque_nm"] == 5.0                    # the catalogue still shows the old row
    rep = tp.report(takes.active()[0])
    assert rep["class"] == "recompute" and rep["needs_approval"] is False
    assert [(r["config"], r["duty"], r["kind"], r["status"]) for r in rep["results"]] == [(CFG, "peak", "coupled", "changed")]
    assert rep["results"][0]["before"]["torque_nm"] == 5.0 and rep["results"][0]["after"]["torque_nm"] == 5.5
    out = _promote(lab, t)
    assert out["ok"] and out["saved"] and out["class"] == "recompute"
    assert lab.rows()[CFG]["peak"]["coupled"]["torque_nm"] == 5.5 and lab.rows()[OTHER_CFG]["peak"]["coupled"]["torque_nm"] == 6.0
    assert lab.bytes_of() == before
    assert not takes.layer_dir(t["id"]).exists() and takes.active() == [] and takes.read()["closed"][-1]["status"] == "saved"
    assert any(b.endswith(".json") for b in out["backups"]) and all(Path(b).exists() for b in out["backups"])


def test_a_design_change_needs_the_approval_of_this_exact_change_list(lab):
    t = lab.take(A)
    _edit_duty(lab, t)
    t = takes.active()[0]
    rep = tp.report(t)
    assert rep["class"] == "design" and rep["needs_approval"] and any(k["group"] == "configuration" for k in rep["keys"])
    with pytest.raises(HTTPException) as e:
        _promote(lab, t)
    assert _code(e) == "approval_required"
    with pytest.raises(takes.TakeError) as e2:
        tp.approve(t, "approver@example.com", "0" * 64)
    assert e2.value.code == "hash_mismatch"
    tp.approve(t, "approver@example.com", rep["hash"])
    t = takes.active()[0]
    assert tp.report(t)["approved"] is True
    _edit_duty(lab, t, "second")                                                      # the layer changed after the approval: it no longer covers it
    with pytest.raises(HTTPException) as e:
        _promote(lab, takes.active()[0])
    assert _code(e) == "approval_required"
    t = takes.active()[0]
    tp.approve(t, "approver@example.com", tp.report(t)["hash"])
    other_before = {k: v for k, v in lab.bytes_of().items() if k != f"{CFG}.yaml"}
    out = _promote(lab, takes.active()[0])
    assert out["ok"] and out["class"] == "design"
    saved = yaml.safe_load((lab.shared / f"{CFG}.yaml").read_text(encoding="utf-8"))
    assert [d["name"] for d in saved["duties"]] == ["peak", "rated", "second"]
    assert {k: v for k, v in lab.bytes_of().items() if k != f"{CFG}.yaml"} == other_before            # only the covered file moved
    hist = list((lab.shared.parent / ".history" / DIE).glob(f"{CFG}.*.take-*.yaml"))
    assert len(hist) == 1 and yaml.safe_load(hist[0].read_text(encoding="utf-8"))["duties"][0]["name"] == "peak"


def test_a_configuration_take_cannot_change_the_die_or_another_configuration(lab):
    t = lab.take(A)
    with lab.as_(A, t["id"]):
        d = fam._load_yaml(fam._die_file(DIE), "die")
        same = dict(d)
        fam._save_yaml(fam._die_file(DIE), same)                                      # a write that leaves the file as it is passes
        d["geometry"]["air_gap"] = 1.2
        with pytest.raises(HTTPException) as e:
            fam._save_yaml(fam._die_file(DIE), d)
        assert e.value.status_code == 409 and e.value.detail["code"] == "needs_whole_motor_take"
        c = fam._load_yaml(fam._cfg_file(DIE, OTHER_CFG), "configuration")
        c["winding"]["connection"] = "2S"
        with pytest.raises(HTTPException) as e:
            fam._save_yaml(fam._cfg_file(DIE, OTHER_CFG), c)
        assert e.value.detail["code"] == "not_covered"
    # a file edited in the layer by other means is refused at the save, and nothing is written
    lp = takes.dies_layer_dir(t["id"]) / DIE / "die.yaml"
    d = yaml.safe_load(lp.read_text(encoding="utf-8"))
    d["geometry"]["air_gap"] = 1.2
    lp.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    before = lab.bytes_of()
    with pytest.raises(HTTPException) as e:
        _promote(lab, t)
    assert _code(e) == "needs_whole_motor_take"
    assert lab.bytes_of() == before and takes.active()


def test_promote_refuses_when_the_catalogue_changed_since_the_take_or_the_machine_is_not_the_taken_one(lab):
    t = lab.take(A)
    _recompute(lab, t)
    lab.live["live"] = False
    with pytest.raises(HTTPException) as e:
        _promote(lab, t)
    assert _code(e) == "target_not_live"
    dry = _promote(lab, t, dry=True)
    assert dry["ok"] is False and dry["dry_run"] and dry["problems"][0]["code"] == "target_not_live" and lab.rows()[CFG]["peak"]["coupled"]["torque_nm"] == 5.0
    lab.live["live"] = True
    doc = json.loads(lab.ledger.read_text(encoding="utf-8"))                         # somebody else's write of the catalogue's stored results meanwhile
    doc["results"][DIE][CFG]["peak"]["coupled"]["torque_nm"] = 4.0
    lab.ledger.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(HTTPException) as e:
        _promote(lab, t)
    assert _code(e) == "catalog_changed"
    assert lab.rows()[CFG]["peak"]["coupled"]["torque_nm"] == 4.0


def test_a_whole_motor_save_marks_every_other_result_of_the_die_as_older_sheet(lab):
    t = lab.take(A, scope="die")
    with lab.as_(A, t["id"]):
        d = fam._load_yaml(fam._die_file(DIE), "die")
        d["geometry"]["air_gap"] = 1.2
        fam._save_yaml(fam._die_file(DIE), d)                                         # allowed in a whole-motor take
    _recompute(lab, t, CFG, 5.7)
    t = takes.active()[0]
    rep = tp.report(t)
    assert rep["class"] == "design" and rep["older_sheet_after_save"] and any(k["group"] == "die" for k in rep["keys"])
    tp.approve(t, "approver@example.com", rep["hash"])
    out = _promote(lab, takes.active()[0])
    assert out["ok"] and out["older_sheet_marked"] == 1 and out["to_recompute"] == [{"config": OTHER_CFG, "reason": "sheet changed"}]
    rows = lab.rows()
    assert rows[CFG]["peak"]["coupled"]["torque_nm"] == 5.7 and "older_sheet" not in rows[CFG]["peak"]["coupled"]
    assert rows[OTHER_CFG]["peak"]["coupled"]["older_sheet"]["reason"] == "sheet changed"
    assert yaml.safe_load((lab.shared / "die.yaml").read_text(encoding="utf-8"))["geometry"]["air_gap"] == 1.2
    assert tp.older_sheet_rows(DIE) == [{"config": OTHER_CFG, "duty": "peak", "kind": "coupled", "older_sheet": rows[OTHER_CFG]["peak"]["coupled"]["older_sheet"]}]
    with lab.as_(A):                                                                  # a recompute replaces the row: the mark is gone with it
        assert dr.record(DIE, OTHER_CFG, "peak", "coupled", _row(6.2, 93.0)) is True
    assert tp.older_sheet_rows(DIE) == []


def test_a_change_outside_the_take_found_by_the_post_check_rolls_everything_back(lab, monkeypatch):
    t = lab.take(A)
    _edit_duty(lab, t)
    t = takes.active()[0]
    tp.approve(t, "approver@example.com", tp.report(t)["hash"])
    _recompute(lab, takes.active()[0], CFG, 5.9)
    t = takes.active()[0]
    tp.approve(t, "approver@example.com", tp.report(t)["hash"])
    real = tp._merge_ledger

    def sneaky(*a, **k):
        n = real(*a, **k)
        (lab.shared.parent / "Stray Die").mkdir()
        (lab.shared.parent / "Stray Die" / "die.yaml").write_text("name: x\n", encoding="utf-8")       # somebody else's write under dies/ during the save
        return n
    monkeypatch.setattr(tp, "_merge_ledger", sneaky)
    before, rows = lab.bytes_of(), lab.rows()
    with pytest.raises(HTTPException) as e:
        _promote(lab, t)
    assert e.value.status_code == 500 and _code(e) == "post_check_failed"
    assert lab.bytes_of() == before and lab.rows() == rows                            # yaml and results are as they were
    assert takes.active() and takes.layer_dir(t["id"]).exists()                      # the take is still the holder's


def test_two_takes_of_two_configurations_of_one_die_are_independent(lab):
    ta, tb = lab.take(A, CFG), lab.take(B, OTHER_CFG)
    assert ta["id"] != tb["id"]
    _recompute(lab, ta, CFG, 5.5)
    _recompute(lab, tb, OTHER_CFG, 6.5)
    _edit_duty(lab, tb)
    with lab.as_(B, tb["id"]):
        assert fam._cfg_file(DIE, OTHER_CFG).parent == takes.dies_layer_dir(tb["id"]) / DIE
    assert lab.rows()[CFG]["peak"]["coupled"]["torque_nm"] == 5.0 and lab.rows()[OTHER_CFG]["peak"]["coupled"]["torque_nm"] == 6.0       # neither is in the catalogue yet
    for tk in (ta, tb):
        assert fam.catalog_fingerprint(DIE, tk["config"], "config") == tk["fingerprint"]                                    # no false alarm for the other holder
    assert _promote(lab, takes.active()[0])["ok"] if takes.active()[0]["id"] == ta["id"] else _promote(lab, ta)["ok"]
    rows = lab.rows()
    assert rows[CFG]["peak"]["coupled"]["torque_nm"] == 5.5 and rows[OTHER_CFG]["peak"]["coupled"]["torque_nm"] == 6.0
    tb = next(x for x in takes.active() if x["id"] == tb["id"])
    assert fam.catalog_fingerprint(DIE, OTHER_CFG, "config") == tb["fingerprint"]                                           # A's save did not move B's fingerprint
    tp.approve(tb, "approver@example.com", tp.report(tb)["hash"])
    assert _promote(lab, next(x for x in takes.active() if x["id"] == tb["id"]))["ok"]
    rows = lab.rows()
    assert rows[CFG]["peak"]["coupled"]["torque_nm"] == 5.5 and rows[OTHER_CFG]["peak"]["coupled"]["torque_nm"] == 6.5
    assert [d["name"] for d in yaml.safe_load((lab.shared / f"{OTHER_CFG}.yaml").read_text(encoding="utf-8"))["duties"]] == ["peak", "rated"]
    assert [d["name"] for d in yaml.safe_load((lab.shared / f"{CFG}.yaml").read_text(encoding="utf-8"))["duties"]] == ["peak"]


def test_discard_drops_the_layer_and_the_catalogue_stays_as_it_was(lab):
    before, rows = lab.bytes_of(), lab.rows()
    t = lab.take(A)
    _recompute(lab, t)
    _edit_duty(lab, t)
    with lab.as_(A, t["id"]):
        out = rt.discard_take(t["id"], _w=lab.who(A, t["id"]))
    assert out["discarded"] and out["files_dropped"] >= 1
    assert lab.bytes_of() == before and lab.rows() == rows and not takes.layer_dir(t["id"]).exists() and takes.active() == []


def test_only_the_holder_promotes_and_reads_the_report(lab):
    t = lab.take(A)
    with lab.as_(B, ""):
        with pytest.raises(HTTPException) as e:
            rt.promote_take(t["id"], rt.PromoteRequest(), _w=lab.who(B))
        assert e.value.status_code == 403 and _code(e) == "not_holder"


def _write_layer_cfg(t, edit, cfg=CFG):
    p = takes.dies_layer_dir(t["id"]) / DIE / f"{cfg}.yaml"
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    edit(d)
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")


COGGING = {"build_sig": "abc123", "computed_at": "2026-12-06T10:00:00", "pkpk_Nm": 0.12, "waveform": [0.0, 0.05, -0.05], "runtime_s": 41.0,
           "solver": {"code_version": "x1"}}


def test_a_pure_cogging_recompute_is_not_a_design_change(lab):
    t = lab.take(A)
    _write_layer_cfg(t, lambda d: d.update(cogging=dict(COGGING)))
    rep = tp.report(takes.active()[0])
    assert rep["class"] == "recompute" and rep["needs_approval"] is False
    assert any(k["path"].startswith("cogging") and k["design"] is False for k in rep["keys"])
    t2 = takes.active()[0]
    out = _promote(lab, t2)
    assert out["ok"] and out["saved"]
    assert yaml.safe_load((lab.shared / f"{CFG}.yaml").read_text(encoding="utf-8"))["cogging"]["pkpk_Nm"] == 0.12


def test_a_cogging_rewrite_next_to_a_duty_target_change_is_still_design(lab):
    t = lab.take(A)
    _write_layer_cfg(t, lambda d: (d.update(cogging=dict(COGGING)), d["duties"][0].update(current_arms=41.0)))
    rep = tp.report(takes.active()[0])
    assert rep["class"] == "design" and rep["needs_approval"]
    assert [k["path"] for k in rep["keys"] if k["design"]] == ["duties"]


# ── the pole count of a die changed in place, under its whole-motor take ──────────────────────────────────────────────────────────────────────────────────

def _segmented(lab, pps=5):
    d = yaml.safe_load((lab.shared / "die.yaml").read_text(encoding="utf-8"))
    d["geometry"].update({"num_seg": 2, "num_slots_per_segment": 6, "num_poles_per_segment": pps, "num_poles": 2 * pps, "num_slots": 12})
    (lab.shared / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")


def _sheet(lab, t, keys, dry=False):
    with lab.as_(t["holder"], t["id"]):
        return fam.patch_die_geometry(lab.die, fam.DieGeometryPatch(keys=keys, dry_run=dry), _w=lab.who(t["holder"], t["id"]))


def test_the_pole_count_is_changed_in_the_layer_the_report_names_it_and_the_save_marks_every_result(lab, monkeypatch):
    lab.die = DIE
    monkeypatch.setattr(fam, "_require_writable_die", lambda *_a, **_k: None)
    _segmented(lab)
    d = yaml.safe_load((lab.shared / "die.yaml").read_text(encoding="utf-8"))
    d["locked"] = False
    (lab.shared / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    before = lab.bytes_of()
    t = lab.take(A, scope="die")
    out = _sheet(lab, t, {"num_poles_per_segment": 7})
    assert out["ok"] and out["changed"] == ["num_poles_per_segment"] and out["identity_changed"]["poles"] == {"before": 10, "after": 14}
    assert lab.bytes_of() == before                                                   # nothing reached the catalogue
    layer = yaml.safe_load((takes.dies_layer_dir(t["id"]) / DIE / "die.yaml").read_text(encoding="utf-8"))["geometry"]
    assert layer["num_poles_per_segment"] == 7 and layer["num_poles"] == 14
    t = takes.active()[0]
    rep = tp.report(t)
    assert rep["class"] == "design" and rep["needs_approval"]
    assert rep["identity"] == [{"key": "num_poles_per_segment", "before": 5, "after": 7, "poles": {"before": 10, "after": 14}}]
    assert rep["lines"][0] == "IDENTITY: num_poles_per_segment 5 -> 7 (poles 10 -> 14)"
    with pytest.raises(HTTPException) as e:
        _promote(lab, t)
    assert _code(e) == "approval_required"
    tp.approve(t, "approver@example.com", rep["hash"])
    out = _promote(lab, takes.active()[0])
    assert out["ok"] and out["saved"] and out["older_sheet_marked"] == 2                # every stored result of the die, both configurations
    assert yaml.safe_load((lab.shared / "die.yaml").read_text(encoding="utf-8"))["geometry"]["num_poles_per_segment"] == 7
    assert {r["config"] for r in tp.older_sheet_rows(DIE)} == {CFG, OTHER_CFG}


def test_the_pole_count_and_the_rename_of_a_configuration_go_in_one_take(lab, monkeypatch):
    monkeypatch.setattr(fam, "_require_writable_die", lambda *_a, **_k: None)
    _segmented(lab)
    d = yaml.safe_load((lab.shared / "die.yaml").read_text(encoding="utf-8"))
    d["locked"] = False
    (lab.shared / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    t = lab.take(A, scope="die")
    lab.die = DIE
    _sheet(lab, t, {"num_poles_per_segment": 7})
    with lab.as_(A, t["id"]):
        r = rt.take_rename(t["id"], rt.RenameRequest(name="L51", config=CFG), _w=lab.who(A, t["id"]))
    assert r["rename"] == {"from": CFG, "to": "L51"}
    t = takes.active()[0]
    rep = tp.report(t)
    assert rep["identity"][0]["poles"] == {"before": 10, "after": 14} and any(k["path"] == "name (rename)" for k in rep["keys"])


def test_the_other_identity_keys_and_odd_values_stay_refused(lab, monkeypatch):
    lab.die = DIE
    monkeypatch.setattr(fam, "_require_writable_die", lambda *_a, **_k: None)
    _segmented(lab)
    t = lab.take(A, scope="die")
    for bad in ({"num_seg": 3}, {"stator_diameter": 120.0}, {"num_slots_per_segment": 4}, {"num_poles_per_segment": 6.5}, {"num_poles_per_segment": 0}, {"num_poles_per_segment": True}):
        with pytest.raises(HTTPException) as e:
            _sheet(lab, t, bad, dry=True)
        assert e.value.status_code == 422, bad


def test_a_duty_solved_with_another_material_than_its_configuration_names_is_warned_in_the_report(lab):
    t = lab.take(A)
    with lab.as_(t["holder"], t["id"]):                                              # the duty carries its own pick; the save is not "from the current machine"
        spec = fam.DutySpec(name="rated", mode="motor", current_arms=55.0, rpm=2000.0, gamma_deg=0.0, materials={"magnet": "N48H"})
        fam.upsert_duty(fam.DutyCreate(die=DIE, config=CFG, duty=spec), _w=lab.who(t["holder"], t["id"]))
    rep = tp.report(takes.active()[0])
    assert rep["warnings"] == [{"file": "%s.yaml" % CFG, "config": CFG, "duty": "rated", "key": "magnet", "duty_value": "N48H", "config_value": "N52UH"}]
    assert rep["lines"][0].startswith("WARNING: L50 / duty rated was solved with magnet N48H, the configuration still names N52UH")
    assert not any(k["path"].startswith("materials") for k in rep["keys"])           # the configuration itself did not change: that is the point
    same = lab.take(B, cfg=OTHER_CFG)
    with lab.as_(same["holder"], same["id"]):                                        # a pick equal to the configuration's: nothing to warn about
        spec = fam.DutySpec(name="rated", mode="motor", current_arms=55.0, rpm=2000.0, gamma_deg=0.0, materials={"magnet": "N52UH"})
        fam.upsert_duty(fam.DutyCreate(die=DIE, config=OTHER_CFG, duty=spec), _w=lab.who(B, same["id"]))
    assert tp.report([x for x in takes.active() if x["id"] == same["id"]][0])["warnings"] == []


def test_a_recomputed_duty_whose_saved_run_is_still_the_old_one_is_warned_and_still_saved(lab):
    p = lab.shared / ("%s.yaml" % CFG)
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    doc["duties"][0]["runs"] = {"current": {"recorded_at": "2026-11-01T10:05:00", "summary": {"rpm": 3000.0, "gamma_deg": 10.0, "I_phase_rms_A": 40.0}}}
    p.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    t = lab.take(A)
    assert tp.report(takes.active()[0])["superseded_runs"] == []
    with lab.as_(A, t["id"]):
        row = _row(5.5, 92.0) | {"computed_at": "2026-11-30T10:00:00", "drive": "sine", "point": {"rpm": 3000.0, "I_phase_rms": 40.0, "gamma_deg": 10.0}}
        assert dr.record(DIE, CFG, "peak", "coupled", row)
    rep = tp.report(takes.active()[0])
    want = [{"config": CFG, "duty": "peak", "drive": "current", "recorded_at": "2026-11-01T10:05:00", "reason": "newer_coupled", "coupled_at": "2026-11-30T10:00:00"}]
    assert rep["superseded_runs"] == want and any("the saved run (current, 2026-11-01T10:05:00) is older" in x for x in rep["lines"])
    out = _promote(lab, t)
    assert out["saved"] and out["superseded_runs"] == want


def test_the_recompute_list_has_the_results_solved_on_an_older_build_and_says_why(lab):
    """2026-12-09: an admin sheet write moved the build of every duty of a die; the list showed nothing because only the older_sheet mark was read"""
    cfg_path = lab.shared / f"{CFG}.yaml"
    doc = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    die_doc = yaml.safe_load((lab.shared / "die.yaml").read_text(encoding="utf-8"))
    current = fam._build_sig(die_doc, doc)
    doc["duties"] = [{"name": "peak", "mode": "motor", "current_arms": 40.0, "rpm": 3000.0, "gamma_deg": 10.0, "result": {"efficiency_pct": 90.0, "build_sig": "an-older-build"}},
                     {"name": "rated", "mode": "motor", "current_arms": 30.0, "rpm": 2000.0, "gamma_deg": 0.0, "result": {"efficiency_pct": 91.0, "build_sig": current}},
                     {"name": "unstamped", "mode": "motor", "current_arms": 20.0, "rpm": 1000.0, "gamma_deg": 0.0, "result": {"efficiency_pct": 92.0}}]
    cfg_path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    rows = tp.stale_build_rows(DIE)
    assert [(r["config"], r["duty"], r["reason"], r["stored_build_sig"]) for r in rows] == [(CFG, "peak", "older_build", "an-older-build")]      # current and unstamped are not stale
    out = rt.recompute_list(DIE, _w={"is_admin": True, "user": {"email": A}})
    assert out["rows"] == rows                                                      # no older_sheet mark set in this catalogue: only the build rows
    # an older_sheet row keeps its mark and gets its reason
    led = json.loads(lab.ledger.read_text(encoding="utf-8"))
    led["results"][DIE][OTHER_CFG]["peak"]["coupled"]["older_sheet"] = {"reason": "sheet changed"}
    lab.ledger.write_text(json.dumps(led), encoding="utf-8")
    rows = rt.recompute_list(DIE, _w={"is_admin": True, "user": {"email": A}})["rows"]
    assert {(r["config"], r["reason"]) for r in rows} == {(OTHER_CFG, "older_sheet"), (CFG, "older_build")}
