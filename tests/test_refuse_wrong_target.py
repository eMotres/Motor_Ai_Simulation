"""An explicit target is never silently filed under another machine (owner 2026-11-30, incident CIANO42 150_30 / L30).

A recompute script activated a configuration (which loads NO geometry), solved with overrides and saved ``from_current``: the duty landed in the die
the live machine was, and ``coupled/run`` filed 80 mm geometry at 150 mm currents under the 150 mm motor.  Pinned here:

* ``POST /duty`` from the live machine, naming a configuration that is not the loaded machine (a die-level difference, or an active context that is
  another configuration): 409 ``target_not_live`` with the differences, and nothing is written;
* the editor's own Save (``allow_move: true``) keeps the move path and its refusals;
* ``POST /coupled/run`` and the mechanics solves that NAME a configuration refuse the same way before solving anything.
"""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from motor_ai_sim.routes import family as fam
from tests.test_duty_save_lamination_move import CFG, DIE, GEO, LIVE_GEO, MATS, WIRE, _bytes, _ctx, _names, dies  # noqa: F401


def _live(monkeypatch, **geo):
    live = {"geometry": dict(LIVE_GEO, **geo), "simulation": {"current_a": 420.0, "rpm": 3000.0, "gamma_deg": 22.0, "mode": "motor"},
            "winding": {"connection": "8S"}, "materials": dict(MATS)}
    monkeypatch.setattr(fam, "_live_cfg", lambda: live)


def _save(allow_move: bool = False, die: str = DIE, cfg: str = CFG):
    spec = fam.DutySpec(name="peak", mode="motor", from_current=True)
    return fam.upsert_duty(fam.DutyCreate(die=die, config=cfg, duty=spec, allow_move=allow_move), _w={})


def test_a_target_that_is_not_the_live_machine_is_refused_and_nothing_is_written(dies, monkeypatch):
    _live(monkeypatch, magnet_height=23.0)                       # the live machine is another lamination (a die-level key)
    before, ctx = _bytes(dies), _ctx()
    with pytest.raises(HTTPException) as e:
        _save()
    assert e.value.status_code == 409 and e.value.detail["code"] == "target_not_live"
    assert any("magnet_height" in d for d in e.value.detail["diffs"]) and e.value.detail["target"] == {"die": DIE, "config": CFG}
    assert "allow_move" in e.value.detail["message"]
    assert _bytes(dies) == before and _names(dies) == {DIE} and _ctx() == ctx


def test_the_editors_own_save_keeps_its_move_path_and_its_refusal(dies, monkeypatch):
    _live(monkeypatch, magnet_height=23.0)
    with pytest.raises(HTTPException) as e:
        _save(allow_move=True)
    assert e.value.detail["code"] == fam.NEW_DIE_REQUIRES_EXPLICIT_SAVE                      # the old answer of the UI path, unchanged


def test_an_active_context_on_another_configuration_is_refused(dies, monkeypatch, tmp_path):
    fam._ctx_file().write_text(json.dumps({"die": DIE, "config": "SOME-OTHER-CONFIG", "duty": "peak"}), encoding="utf-8")
    before = _bytes(dies)
    with pytest.raises(HTTPException) as e:
        _save()
    assert e.value.status_code == 409 and e.value.detail["code"] == "target_not_live"
    assert e.value.detail["context"] == {"die": DIE, "config": "SOME-OTHER-CONFIG"} and "active context" in e.value.detail["diffs"][0]
    assert _bytes(dies) == before


def test_the_loaded_machine_is_saved_as_before(dies):
    out = _save()                                               # context = the target, the live machine differs only by the derived slot
    assert out.get("die", DIE) == DIE and "transitioned" not in out
    assert fam.live_target_problems(DIE, CFG)["ok"] is True


def test_with_no_active_context_the_die_level_check_still_decides(dies, monkeypatch):
    fam._ctx_file().unlink()
    _live(monkeypatch, tooth_width=11.0)
    with pytest.raises(HTTPException) as e:
        _save()
    assert e.value.detail["code"] == "target_not_live" and any("tooth_width" in d for d in e.value.detail["diffs"])


def test_a_duty_with_explicit_values_does_not_need_the_live_machine(dies, monkeypatch):
    _live(monkeypatch, magnet_height=23.0)
    spec = fam.DutySpec(name="manual", mode="motor", current_arms=100.0, rpm=1000.0, gamma_deg=0.0)       # from_current is false: no live machine involved
    out = fam.upsert_duty(fam.DutyCreate(die=DIE, config=CFG, duty=spec), _w={})
    assert out["ok"] if "ok" in out else True


@pytest.fixture()
def client(dies, monkeypatch):
    from motor_ai_sim import auth
    from motor_ai_sim.api import app
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    return TestClient(app)


def test_a_coupled_run_that_names_a_configuration_refuses_before_solving(client, dies, monkeypatch):
    _live(monkeypatch, magnet_height=23.0)
    r = client.post("/api/coupled/run", json={"die": DIE, "config": CFG, "duty": "peak"})
    assert r.status_code == 409, r.text
    d = r.json()["detail"]
    assert d["code"] == "target_not_live" and d["target"] == {"die": DIE, "config": CFG}
    assert not (dies.parent / ".duty_results.json").exists()                                  # nothing was filed anywhere


def test_the_mechanics_solves_that_name_a_configuration_refuse_the_same_way(client, dies, monkeypatch):
    _live(monkeypatch, magnet_height=23.0)
    for path in ("/api/mechanical/rotor_stress", "/api/mechanical/modes", "/api/mechanical/critical_speeds"):
        r = client.get(path, params={"die": DIE, "config": CFG})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "target_not_live", (path, r.text)

WIRE_ONLY = dict(GEO)


# ── the same pocket from another wire stack is not another lamination (owner 2026-12-05, 72-turn recompute) ─────────────────────────────
def test_a_wire_stack_with_the_same_pocket_but_another_stored_slot_width_is_the_live_target(dies, monkeypatch):
    """Die: wire 7.0 / spacing 0.2 / liner 0.17, stored slot_width 7.74 (pocket 7.54).  Six strips with spacing 0.1 are sized so the pocket is the die's
    7.54 while the derived slot_width is 7.64: only the derived copy differs, the iron is the same."""
    # pocket = 6w + 5*2*0.1 + 2*0.17 + 0.1 = 7.54
    w = (7.54 - 0.34 - 0.1 - 5 * 2 * 0.1) / 6
    ov = {"wire_width": w, "wire_spacing_x": 0.1, "wire_split": 6}
    c = fam._load_yaml(fam._cfg_file(DIE, CFG), "configuration")
    c["geometry_overrides"] = dict(c["geometry_overrides"], **ov)
    fam._cfg_file(DIE, CFG).write_text(__import__("yaml").safe_dump(c), encoding="utf-8")
    from motor_ai_sim.geometry.motor_geometry import derived_geometry
    sw = derived_geometry(dict(LIVE_GEO, **ov))["slot_width"]
    assert abs(sw - 7.74) > 0.01                                 # the derived copy really differs (7.54 + 0.1 vs 7.74)
    assert fam.die_shape_diffs({**fam._load_yaml(fam._die_file(DIE), "die")["geometry"], **c["geometry_overrides"]}, dict(LIVE_GEO, **ov)) == []
    _live(monkeypatch, slot_width=sw, **ov)
    assert fam.live_target_problems(DIE, CFG)["ok"] is True


def test_a_stale_stored_slot_width_in_the_die_is_still_refused(dies, monkeypatch):
    d = fam._load_yaml(fam._die_file(DIE), "die")
    d["geometry"]["slot_width"] = 9.99
    fam._die_file(DIE).write_text(__import__("yaml").safe_dump(d), encoding="utf-8")
    _live(monkeypatch, **WIRE_ONLY)                          # the live machine is the die's own stack: only the stored copy of the die is off
    assert fam.live_target_problems(DIE, CFG)["ok"] is False
