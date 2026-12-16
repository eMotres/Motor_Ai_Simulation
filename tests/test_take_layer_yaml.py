"""The take layer, die files (take layer PR 2, owner 2026-11-30): the holder's saves land in HIS copy of the die; the catalogue's die / configuration files stay as before
the take for everybody else until the save; whole-die structure is refused inside a take."""
from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim import takes
from motor_ai_sim import workspace as W
from motor_ai_sim.routes import family as fam

DIE, CFG, OTHER_CFG = "Generic Die 1", "L50", "L60"
GEO = {"stator_diameter": 100.0, "num_slots": 12, "num_poles": 14, "core_thickness": 6.5, "slot_height": 19.3, "air_gap": 1.0, "magnet_height": 5.0,
       "rotor_house_height": 4.0, "tooth_width": 9.0, "slot_width": 7.74, "motor_length": 50}


def _cfg(name, **extra):
    return {"name": name, "die": DIE, "role": "motor", "locked": False, "geometry_overrides": {"motor_length": 50}, "winding": {"connection": "4S"},
            "materials": {"magnet": "N52UH"}, "duties": [{"name": "peak", "mode": "motor", "current_arms": 40.0, "rpm": 3000.0, "gamma_deg": 10.0}], **extra}


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setenv(W.ENV_SHARED_ROOT, str(tmp_path / "shared"))
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)
    monkeypatch.setattr(W, "is_verified_admin_request", lambda: True)
    monkeypatch.setattr(fam, "_acting_account", lambda *a, **k: ("Owner", "owner@example.com"))
    monkeypatch.setattr(fam, "_autolink_new_config", lambda *a, **k: None)
    monkeypatch.setattr(fam, "may_see_die", lambda *a, **k: True)
    monkeypatch.setattr(fam, "_live_parts", lambda: {})
    root = tmp_path / "shared" / "dies" / DIE
    root.mkdir(parents=True)
    (root / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": dict(GEO)}, sort_keys=False), encoding="utf-8")
    for c in (CFG, OTHER_CFG):
        (root / f"{c}.yaml").write_text(yaml.safe_dump(_cfg(c), sort_keys=False), encoding="utf-8")

    class Lab:
        shared = root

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
        def take(email, scope="config"):
            t = takes.create(DIE, CFG, scope, email, "US · " + email, "work", fam.catalog_fingerprint(DIE, CFG, scope))
            with Lab.as_(email, t["id"]):
                assert takes.seed_yaml_layer(t) == 3
            return t

        @staticmethod
        def bytes_of(d=None):
            d = d or root
            return {p.name: p.read_bytes() for p in sorted(d.glob("*.yaml"))}
    return Lab


def _duty_names(cfg=CFG):
    return [d["name"] for d in fam._load_yaml(fam._cfg_file(DIE, cfg), "configuration").get("duties") or []]


def _save_duty(who, name="rated"):
    spec = fam.DutySpec(name=name, mode="motor", current_arms=55.0, rpm=2000.0, gamma_deg=0.0)
    return fam.upsert_duty(fam.DutyCreate(die=DIE, config=CFG, duty=spec), _w=who)


def test_the_holders_save_lands_in_his_copy_and_the_catalogue_files_stay_as_before(lab):
    before = lab.bytes_of()
    t = lab.take("owner@example.com")
    with lab.as_("owner@example.com", t["id"]):
        _save_duty(lab.who("owner@example.com", t["id"]))
        assert "rated" in _duty_names()                                              # the holder reads his own copy first
        assert fam._cfg_file(DIE, CFG).parent == takes.dies_layer_dir(t["id"]) / DIE
    assert lab.bytes_of() == before                                                   # the shared die folder is byte-for-byte what it was
    layer_duties = [d["name"] for d in yaml.safe_load((takes.dies_layer_dir(t["id"]) / DIE / f"{CFG}.yaml").read_text(encoding="utf-8"))["duties"]]
    assert "rated" in layer_duties


def test_everybody_else_reads_the_catalogue_files_until_the_save(lab):
    t = lab.take("owner@example.com")
    with lab.as_("owner@example.com", t["id"]):
        _save_duty(lab.who("owner@example.com", t["id"]))
    with lab.as_("other@example.com"):
        assert _duty_names() == ["peak"] and fam._cfg_file(DIE, CFG).parent == lab.shared       # another account: the catalogue
    with lab.as_("owner@example.com"):
        assert _duty_names() == ["peak"]                                                          # the SAME account without the id (his editor, another session): the catalogue
    with lab.as_("owner@example.com", t["id"]):
        assert _duty_names() == ["peak", "rated"]


def test_the_seeded_copy_holds_every_yaml_of_the_die_and_a_baseline_of_hashes(lab):
    t = lab.take("owner@example.com")
    d = takes.dies_layer_dir(t["id"]) / DIE
    assert sorted(p.name for p in d.glob("*.yaml")) == ["L50.yaml", "L60.yaml", "die.yaml"]
    man = takes.layer_manifest(t["id"])
    assert man["die"] == DIE and set(man["baseline"]) == {"L50.yaml", "L60.yaml", "die.yaml"}
    import hashlib
    assert man["baseline"]["die.yaml"] == hashlib.sha256((lab.shared / "die.yaml").read_bytes()).hexdigest()


def test_whole_die_structure_is_refused_inside_a_take_but_a_configuration_edit_is_not(lab):
    t = lab.take("owner@example.com", scope="die")
    with lab.as_("owner@example.com", t["id"]):
        for what in (lambda: fam._refuse_while_taken(DIE, "Renaming a die"),):
            with pytest.raises(HTTPException) as e:
                what()
            assert e.value.status_code == 409 and e.value.detail["code"] == "die_is_taken"
        w = lab.who("owner@example.com", t["id"])
        with pytest.raises(HTTPException) as e:
            fam.delete_die(DIE, True, w)
        assert e.value.detail["code"] == "die_is_taken"
        with pytest.raises(HTTPException) as e:
            fam.duplicate_die(DIE, fam.DieDuplicate(name="Copy"), w)
        assert e.value.detail["code"] == "die_is_taken"
        fam.duplicate_config(DIE, CFG, fam.ConfigDuplicate(name="L70"), w)                        # a configuration added in the take is an edit of the motor
        assert (takes.dies_layer_dir(t["id"]) / DIE / "L70.yaml").is_file() and not (lab.shared / "L70.yaml").exists()
    with lab.as_("other@example.com"):                                                            # outside the take nothing is refused for this reason
        fam._refuse_while_taken(DIE, "Renaming a die")


def test_a_lamination_change_inside_a_take_makes_no_other_die(lab):
    t = lab.take("owner@example.com")
    with lab.as_("owner@example.com", t["id"]):
        with pytest.raises(HTTPException) as e:
            fam._auto_transition_die(DIE, CFG, "peak", {}, dict(GEO, stator_diameter=120.0), [], allow_create=True)
        assert e.value.detail["code"] == "die_is_taken"
    assert sorted(p.name for p in (lab.shared.parent).iterdir()) == [DIE]


def test_a_different_die_is_still_written_where_it_was(lab, tmp_path):
    other = tmp_path / "shared" / "dies" / "Generic Die 2"
    other.mkdir(parents=True)
    (other / "die.yaml").write_text(yaml.safe_dump({"name": "Generic Die 2", "locked": False, "geometry": dict(GEO)}), encoding="utf-8")
    t = lab.take("owner@example.com")
    with lab.as_("owner@example.com", t["id"]):
        assert fam._die_in_take("Generic Die 2") is False and fam._die_in_take(DIE) is True
        assert fam._write_target(other / "die.yaml").parent == other                               # a die the take does not hold: the shared die, as before
        assert fam._in_take_layer(takes.dies_layer_dir(t["id"]) / DIE / "die.yaml") is True


def test_discard_drops_the_copy_and_the_catalogue_files_were_never_touched(lab):
    before = lab.bytes_of()
    t = lab.take("owner@example.com")
    with lab.as_("owner@example.com", t["id"]):
        _save_duty(lab.who("owner@example.com", t["id"]))
    assert takes.discard_layer(t["id"]) is True
    assert lab.bytes_of() == before and not takes.layer_dir(t["id"]).exists()
    with lab.as_("owner@example.com", t["id"]):
        assert _duty_names() == ["peak"]


def test_the_layer_says_what_the_holder_changed_against_the_baseline(lab):
    t = lab.take("owner@example.com", scope="die")
    assert takes.layer_changes(t["id"]) == []
    with lab.as_("owner@example.com", t["id"]):
        _save_duty(lab.who("owner@example.com", t["id"]))
        fam.duplicate_config(DIE, CFG, fam.ConfigDuplicate(name="L70"), lab.who("owner@example.com", t["id"]))
    (takes.dies_layer_dir(t["id"]) / DIE / "L60.yaml").unlink()
    got = {(c["file"], c["status"]) for c in takes.layer_changes(t["id"])}
    assert got == {("L50.yaml", "changed"), ("L70.yaml", "added"), ("L60.yaml", "removed")}          # die.yaml untouched: not listed


# ── 2026-12-11 (US · ferrite): a configuration created inside a take keeps its name, and a rename of a layer-only one says why it is refused ────────────

def test_inside_a_take_of_the_die_a_new_configuration_keeps_the_requested_name(lab, monkeypatch):
    monkeypatch.setattr(fam, "catalog_access", lambda *a, **k: {"is_admin": False})
    monkeypatch.setattr(fam, "_ws_layering", lambda: True)
    t = lab.take("agent@example.com", scope="die")
    with lab.as_("agent@example.com", t["id"]):
        assert fam._caller_config_name(DIE, "L65", None) == "L65"                      # in the take: as asked
        out = fam.duplicate_config(DIE, CFG, fam.ConfigDuplicate(name="L65"), lab.who("agent@example.com", t["id"]))
        assert out["config"] == "L65"
        assert (takes.dies_layer_dir(t["id"]) / DIE / "L65.yaml").is_file() and not (lab.shared / "L65.yaml").exists()      # addressable in the layer, the catalogue untouched
        assert fam._load_yaml(fam._cfg_file(DIE, "L65"), "configuration")["name"] == "L65"
    with lab.as_("agent@example.com", ""):                                             # outside a take the suffix rule is what it was
        monkeypatch.setattr(fam, "_src_die_dir", lambda die: lab.shared)
        assert fam._caller_config_name(DIE, "L65", None) != "L65"


def test_the_rename_of_a_configuration_that_exists_only_in_the_take_layer_is_refused_with_its_reason(lab):
    from motor_ai_sim.routes import takes as RT
    t = lab.take("owner@example.com", scope="die")
    with lab.as_("owner@example.com", t["id"]):
        fam.duplicate_config(DIE, CFG, fam.ConfigDuplicate(name="L65"), lab.who("owner@example.com", t["id"]))
        with pytest.raises(HTTPException) as exc:
            RT.take_rename(t["id"], RT.RenameRequest(name="L66", config="L65"), lab.who("owner@example.com", t["id"]))
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "new_in_this_take"
