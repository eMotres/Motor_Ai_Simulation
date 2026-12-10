"""A configuration's own coil: ``wire_beng_r`` / ``coil_straight_extra`` per configuration (owner 2026-11-02: «все бери из Fusion»).

Three machines on one die with one wire can have different coils in their Fusion models; a die-level value moved all of them.
Pinned here:

* without a ``coil_overrides`` block the die's value (or the coil rule) stands, exactly as before;
* a configuration's value wins over the die's and moves k_end of THAT configuration only - the sibling on the same die keeps its
  k_end, also when the computation is scoped to a named configuration (catalog mass, datasheet);
* the values are validated (mm, > 0, sane upper bound) and a refused write writes nothing; a locked configuration refuses;
* PATCH / GET ``/api/family/config/{die}/{cfg}/coil`` round-trip through the yaml, ``null`` clears, an unsent field is kept;
* the Fusion import reads them (formula -> evaluated Value, ``coil_straight_len - motor_length``) into the LOADED configuration.

Throwaway catalog under the pytest tmp area; nothing reads or writes ``config/dies``.  No FEM.
"""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException, UploadFile

from motor_ai_sim import coil_build
from motor_ai_sim.masses import end_winding_factor
from motor_ai_sim.routes import family as fam

DIE = "TEST 85 shared die"
MOTOR, GEN1, GEN2 = "M1-L40", "G1-L40", "G2-L40"


class P:
    """The few params the coil length reads (metres)."""

    def __init__(self, L_mm: float):
        self.stack_length = L_mm * 1e-3
        self.num_slots = 12
        self.slot_width_m = 0.0
        self.r_stator_in = 0.0
        self.slot_height_m = 0.0


#: a tooth-coil cross-section, generic numbers (7 mm flat wire on edge)
GEO = {"stator_diameter": 85.0, "num_seg": 1, "num_slots_per_segment": 12, "num_poles_per_segment": 14,
       "tooth_width": 9.0, "wire_width": 7.0, "wire_height": 1.0, "num_wires_per_slot": 8, "insulation_thickness": 0.25,
       "wire_spacing_x": 0.1, "wire_spacing_y": 0.1, "motor_length": 40.0}


def _write(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _fresh_cache():
    coil_build.clear_cache()
    yield
    coil_build.clear_cache()


@pytest.fixture
def dies(tmp_path, monkeypatch):
    """One die, three configurations on it; only the motor sets its own coil."""
    root = tmp_path / "dies"
    _write(root / DIE / "die.yaml", {"name": DIE, "locked": True, "geometry": dict(GEO, wire_beng_r=4.2)})
    _write(root / DIE / f"{MOTOR}.yaml", {"name": MOTOR, "die": DIE, "geometry_overrides": {"motor_length": 40.0},
                                           "coil_overrides": {"wire_beng_r": 2.0, "coil_straight_extra": 6.0},
                                           "duties": [{"name": "rated", "summary": {"torque_Nm": 1.0}}]})
    _write(root / DIE / f"{GEN1}.yaml", {"name": GEN1, "die": DIE, "geometry_overrides": {"motor_length": 40.0}})
    _write(root / DIE / f"{GEN2}.yaml", {"name": GEN2, "die": DIE, "geometry_overrides": {"motor_length": 40.0}})
    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(fam, "_CTX_FILE", tmp_path / ".family_context.json")
    monkeypatch.setattr(fam, "_require_die_access", lambda *_a, **_k: None)
    monkeypatch.setattr(fam, "_require_die_write", lambda *_a, **_k: None)
    return root


# ── the resolution order ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_without_a_block_the_die_value_stands_and_without_a_die_value_the_rule():
    geo = dict(GEO, wire_beng_r=4.2)
    c = coil_build.coil_parameters(geo, die="d", config="c", cad_overrides={}, coil_overrides={})
    assert c["wire_beng_r"] == 4.2 and c["config_keys"] == [] and c["typed"] == ["wire_beng_r"]
    assert c["coil_straight_extra"] == pytest.approx(coil_build.coil_rule(geo)["coil_straight_extra"])
    rule = coil_build.coil_parameters(GEO, die="d", config="c", cad_overrides={}, coil_overrides={})
    assert rule["wire_beng_r"] == pytest.approx(coil_build.K_BEND * 7.0)
    # an absent / null / invalid stored key means "not set" - never a crash and never a zero
    for blk in ({"wire_beng_r": None}, {"wire_beng_r": -1}, {"wire_beng_r": "x"}, {"other": 3.0}, None):
        assert coil_build.coil_parameters(geo, die="d", config="c", cad_overrides={}, coil_overrides=blk)["wire_beng_r"] == 4.2


def test_the_configuration_value_wins_over_the_die_value():
    geo = dict(GEO, wire_beng_r=4.2, coil_straight_extra=1.0)
    c = coil_build.coil_parameters(geo, die="d", config="c", cad_overrides={},
                                   coil_overrides={"wire_beng_r": 2.0, "coil_straight_extra": 6.0})
    assert c["wire_beng_r"] == 2.0 and c["coil_straight_extra"] == 6.0
    assert c["config_keys"] == ["wire_beng_r", "coil_straight_extra"]
    assert c["source"].startswith("configuration 'c' sets wire_beng_r = 2 mm, coil_straight_extra = 6 mm;")
    # only one key set: the other keeps the die's
    one = coil_build.coil_parameters(geo, die="d", config="c", cad_overrides={}, coil_overrides={"coil_straight_extra": 6.0})
    assert one["wire_beng_r"] == 4.2 and one["coil_straight_extra"] == 6.0


def test_k_end_moves_for_that_configuration_only(dies):
    geo = dict(GEO, wire_beng_r=4.2)
    k_motor = end_winding_factor(P(40), geo, die=DIE, config=MOTOR)
    k_gen1 = end_winding_factor(P(40), geo, die=DIE, config=GEN1)
    k_gen2 = end_winding_factor(P(40), geo, die=DIE, config=GEN2)
    k_die = end_winding_factor(P(40), geo, die=DIE, config=GEN1, coil_overrides={})
    assert k_gen1 == pytest.approx(k_die, rel=1e-12) and k_gen2 == pytest.approx(k_die, rel=1e-12)
    assert k_motor != pytest.approx(k_die, rel=1e-4)
    # by hand: per turn the legs grow by 2 x (6 - 1) mm; the +z end turn = bridge 2(x1 - r) + pi(r + w/2), and the -z one
    # sqrt(plus^2 + pitch^2): the motor's smaller bend radius shortens both
    x1 = 9.0 / 2 + 0.25 + 0.1 / 2

    def mean_turn(r, extra):
        plus = 2 * (x1 - r) + 3.141592653589793 * (r + 3.5)
        minus = (plus ** 2 + 1.1 ** 2) ** 0.5
        lead = coil_build.coil_rule(geo)["coil_lead_total"]
        return (2 * 8 * (40 + extra) + 8 * plus + 7 * minus + 2 * lead) / 8

    rule_extra = coil_build.coil_rule(geo)["coil_straight_extra"]
    assert k_motor - k_die == pytest.approx((mean_turn(2.0, 6.0) - mean_turn(4.2, rule_extra)) / 80.0, rel=1e-9)


def test_a_scoped_catalog_computation_bills_the_named_configuration(dies, tmp_path):
    """The loaded machine is the MOTOR; the mass / datasheet of a sibling (machine_scope) must not take the motor's coil."""
    (tmp_path / ".family_context.json").write_text(json.dumps({"die": DIE, "config": MOTOR}), encoding="utf-8")
    geo = dict(GEO, wire_beng_r=4.2)
    with coil_build.machine_scope(DIE, GEN1):
        k_gen1 = end_winding_factor(P(40), geo)
    with coil_build.machine_scope(DIE, MOTOR):
        k_motor = end_winding_factor(P(40), geo)
    k_die = end_winding_factor(P(40), geo, die=DIE, config=GEN1, coil_overrides={})
    assert k_gen1 == pytest.approx(k_die, rel=1e-12) and k_motor != pytest.approx(k_die, rel=1e-4)
    # a scope that carries the very document read by the caller uses it as it is
    with coil_build.machine_scope(DIE, GEN2, {"coil_overrides": {"wire_beng_r": 2.0, "coil_straight_extra": 6.0}}):
        assert end_winding_factor(P(40), geo) == pytest.approx(k_motor, rel=1e-12)
    # outside the scope the loaded context answers again
    assert coil_build.context_machine() != {"die": DIE, "config": GEN2}


# ── validation ────────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("key,value", [("wire_beng_r", 0), ("wire_beng_r", -0.5), ("wire_beng_r", 50.01), ("wire_beng_r", "abc"),
                                       ("wire_beng_r", True), ("wire_beng_r", float("nan")), ("coil_straight_extra", 0.0),
                                       ("coil_straight_extra", 100.5), ("coil_straight_extra", float("inf")),
                                       ("coil_lead_total", 5.0)])
def test_validation_refuses_nonsense(key, value):
    v, why = coil_build.validate_coil_override(key, value)
    assert v is None and why


def test_validation_accepts_lengths_in_mm():
    assert coil_build.validate_coil_override("wire_beng_r", "1.72") == (1.72, None)
    assert coil_build.validate_coil_override("coil_straight_extra", 100) == (100.0, None)


def test_a_refused_write_writes_nothing_and_a_locked_configuration_refuses(dies):
    f = dies / DIE / f"{GEN1}.yaml"
    before = f.read_text(encoding="utf-8")
    for body in ({"wire_beng_r": 0}, {"wire_beng_r": 2.0, "coil_straight_extra": -1}, {"coil_lead_total": 5}):
        with pytest.raises(HTTPException) as e:
            fam.set_config_coil(DIE, GEN1, body)
        assert e.value.status_code == 422
    assert f.read_text(encoding="utf-8") == before
    doc = _yaml(f)
    doc["locked"] = True
    _write(f, doc)
    with pytest.raises(HTTPException) as e:
        fam.patch_config_coil(DIE, GEN1, fam.CoilPatch(wire_beng_r=2.0), _w={})
    assert e.value.status_code == 423
    assert "coil_overrides" not in _yaml(f)


# ── the route round trip ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_patch_and_get_round_trip_through_the_configuration_yaml(dies):
    f = dies / DIE / f"{GEN2}.yaml"
    sig0 = fam._build_sig(_yaml(dies / DIE / "die.yaml"), _yaml(f))
    view0 = fam.get_config_coil(DIE, GEN2)
    assert view0["overrides"] == {} and view0["die_values"] == {"wire_beng_r": 4.2, "coil_straight_extra": None}
    assert view0["coil"]["wire_beng_r"] == 4.2 and view0["coil"]["config_keys"] == []

    out = fam.patch_config_coil(DIE, GEN2, fam.CoilPatch(wire_beng_r=1.72, coil_straight_extra=9.0), _w={})
    assert out["changed"] == ["coil_straight_extra", "wire_beng_r"]
    assert _yaml(f)["coil_overrides"] == {"wire_beng_r": 1.72, "coil_straight_extra": 9.0}
    got = fam.get_config_coil(DIE, GEN2)
    assert got["overrides"] == {"wire_beng_r": 1.72, "coil_straight_extra": 9.0}
    assert got["coil"]["wire_beng_r"] == 1.72 and got["coil"]["coil_straight_extra"] == 9.0
    assert got["coil"]["config_keys"] == ["wire_beng_r", "coil_straight_extra"]
    assert view0["k_end"] and got["k_end"]
    assert out["k_end_before"] == pytest.approx(view0["k_end"]) and out["k_end_after"] == pytest.approx(got["k_end"])
    assert got["k_end"] != pytest.approx(view0["k_end"], rel=1e-4)
    assert out["results_stale"] is False                     # this configuration has no stored results
    # the coil is part of the build: results computed before the edit are on an older build
    assert fam._build_sig(_yaml(dies / DIE / "die.yaml"), _yaml(f)) != sig0

    # an unsent field is kept, an explicit null clears (the die's value stands again)
    out = fam.patch_config_coil(DIE, GEN2, fam.CoilPatch(wire_beng_r=None), _w={})
    assert out["changed"] == ["wire_beng_r"] and _yaml(f)["coil_overrides"] == {"coil_straight_extra": 9.0}
    assert fam.get_config_coil(DIE, GEN2)["coil"]["wire_beng_r"] == 4.2
    out = fam.patch_config_coil(DIE, GEN2, fam.CoilPatch(coil_straight_extra=None), _w={})
    assert "coil_overrides" not in _yaml(f)
    assert fam._build_sig(_yaml(dies / DIE / "die.yaml"), _yaml(f)) == sig0          # back to the old build exactly
    # the sibling configurations were never touched
    assert _yaml(dies / DIE / f"{MOTOR}.yaml")["coil_overrides"] == {"wire_beng_r": 2.0, "coil_straight_extra": 6.0}
    assert "coil_overrides" not in _yaml(dies / DIE / f"{GEN1}.yaml")


def test_the_block_never_reaches_the_live_geometry(dies):
    """Loading a configuration PUTs the payload's geometry; the coil stays in the configuration document."""
    out = fam.payload(DIE, MOTOR, authorization=None)
    geo = out.get("geometry") or {}
    assert "coil_overrides" not in geo
    assert geo.get("wire_beng_r") == 4.2                     # the die's own key, as before


# ── Fusion ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
CSV = ("Name,Unit,Expression,Value,Comment,Favorite\n"
       "wire_beng_r,mm,tooth_width / 2 + insulation_thickness + wire_spacing_x / 2 - 0.05 mm,1.85,,false\n"
       "coil_straight_len,mm,motor_length + 3 mm,43,,false\n"
       "motor_length,mm,40 mm,40,,false\n")


def _import(text: str, dry_run: int):
    from motor_ai_sim.routes.fusion import import_params
    up = UploadFile(filename="params.csv", file=io.BytesIO(text.encode("utf-8-sig")))
    return asyncio.run(import_params(file=up, dry_run=dry_run, _admin={"role": "admin"}))


def test_the_fusion_import_sets_the_loaded_configuration_coil(dies, tmp_path, monkeypatch):
    from motor_ai_sim.routes import fusion
    monkeypatch.setattr(fusion, "get_config", lambda: {"geometry": dict(GEO)})
    (tmp_path / ".family_context.json").write_text(json.dumps({"die": DIE, "config": GEN1}), encoding="utf-8")
    dry = _import(CSV, 1)
    assert dry["applied"] == {} and dry["unchanged"] == ["motor_length"]
    assert dry["coil"]["config"] == GEN1
    assert dry["coil"]["applied"] == {"coil_straight_extra": 3.0, "wire_beng_r": 1.85}
    assert "coil_overrides" not in _yaml(dies / DIE / f"{GEN1}.yaml")          # a dry run writes nothing
    done = _import(CSV, 0)
    assert done["coil"]["applied"] == {"coil_straight_extra": 3.0, "wire_beng_r": 1.85}
    assert _yaml(dies / DIE / f"{GEN1}.yaml")["coil_overrides"] == {"wire_beng_r": 1.85, "coil_straight_extra": 3.0}
    assert "coil_overrides" not in _yaml(dies / DIE / f"{GEN2}.yaml")
    # the same file again: nothing to apply
    again = _import(CSV, 0)
    assert again["coil"]["applied"] == {} and "nothing to apply" in again["note"]


def test_the_fusion_import_without_a_loaded_configuration_says_so(dies, monkeypatch):
    from motor_ai_sim.routes import fusion
    monkeypatch.setattr(fusion, "get_config", lambda: {"geometry": dict(GEO)})
    out = _import(CSV, 0)
    assert out["coil"]["applied"] == {} and "no configuration is loaded" in out["coil"]["not_applied"]
    for name in (MOTOR, GEN1, GEN2):
        assert _yaml(dies / DIE / f"{name}.yaml").get("coil_overrides") in (None, {"wire_beng_r": 2.0, "coil_straight_extra": 6.0})


# ── the loaded context is not the machine being billed (2026-12-10: k_end 1.6025 vs 1.6203 for one geometry in two workspaces) ──
_REAL_CONTEXT = coil_build.context_with_source


def _ctx(monkeypatch, die, config, source="workspace"):
    monkeypatch.setattr(coil_build, "context_with_source", lambda: ({"die": die, "config": config} if die else {}, source))


def _foreign(**kw):
    """the geometry of MOTOR's machine (die sheet GEO + wire_beng_r 4.2 + its motor_length 40) with some keys changed"""
    return {**GEO, "wire_beng_r": 4.2, "motor_length": 40.0, **kw}


def test_the_same_geometry_gives_the_same_k_end_in_any_workspace(dies, monkeypatch):
    other = dict(GEO, wire_beng_r=4.2, motor_length=150.0, tooth_width=6.0)        # a geometry that is NOT the loaded motor's
    ks = []
    for die, cfg in ((DIE, MOTOR), (DIE, GEN1), (None, None)):                       # three workspaces: on the motor, on a sibling, on nothing
        _ctx(monkeypatch, die, cfg)
        ks.append(end_winding_factor(P(150), other))
    assert ks[0] == pytest.approx(ks[1], rel=1e-12) == pytest.approx(ks[2], rel=1e-12)
    _ctx(monkeypatch, DIE, MOTOR)
    c = coil_build.coil_parameters(other)
    assert c["config_keys"] == [] and c["config"] is None
    assert c["context_mismatch"] == ["tooth_width"]                                 # the stack length is not an input of the coil rule
    assert "another machine" in c["source"] and "tooth_width" in c["source"]


def test_the_loaded_machine_itself_still_gets_its_own_coil(dies, monkeypatch):
    mine = _foreign()                                                                # = the die sheet + the motor's overrides
    _ctx(monkeypatch, DIE, MOTOR)
    c = coil_build.coil_parameters(mine)
    assert c["config_keys"] == ["wire_beng_r", "coil_straight_extra"] and c["config"] == MOTOR and "context_mismatch" not in c
    assert end_winding_factor(P(40), mine) == pytest.approx(end_winding_factor(P(40), mine, die=DIE, config=MOTOR), rel=1e-12)
    # a longer stack is the same coil rule: the motor's own edits stay (the stack is not an input of the rule)
    assert coil_build.coil_parameters(_foreign(motor_length=41.0))["config_keys"] == ["wire_beng_r", "coil_straight_extra"]
    # a sibling on the same sheet has no coil edits of its own: the loaded motor's are not applied to it
    _ctx(monkeypatch, DIE, GEN1)
    assert coil_build.coil_parameters(mine)["config_keys"] == []


@pytest.mark.parametrize("change", [{"core_thickness": 15.0}, {"slot_height": 20.0}, {"num_slots": 24.0}, {"stator_diameter": 90.0},
                                    {"wire_width": 6.0}, {"wire_height": 8.0}, {"insulation_thickness": 0.3}, {"wire_spacing_x": 0.2}])
def test_every_input_of_the_rule_decides_whose_edits_apply(dies, monkeypatch, change):
    """review of #1149 (P1-1): the lead radius reads core_thickness, slot_height and an explicit num_slots - they are inputs like the rest"""
    _ctx(monkeypatch, DIE, MOTOR)
    c = coil_build.coil_parameters(_foreign(**change))
    assert c["config_keys"] == [] and c["context_mismatch"], change


def test_the_guard_and_the_rule_read_one_normalised_record(dies, monkeypatch):
    """review of #1149 (P2-4): a spelling the rule reads as the default is the default for the guard too; unknown is not agreement"""
    rec = coil_build.effective_inputs
    assert rec(_foreign(wire_width="7.0"))["wire_width"] == 2.5 and rec(_foreign(wire_width=None))["wire_width"] == 2.5
    assert rec(_foreign(wire_width=True))["wire_width"] == 2.5 and rec(_foreign(wire_width=float("nan")))["wire_width"] == 2.5
    _ctx(monkeypatch, DIE, MOTOR)
    for bad in ("7.0", None, True, "bad"):                                           # the rule bills width 2.5, the stored machine has 7: not the same machine
        c = coil_build.coil_parameters(_foreign(wire_width=bad))
        assert c["config_keys"] == [] and "wire_width" in c["context_mismatch"], bad
    assert coil_build.coil_parameters(_foreign())["config_keys"]                     # the real agreement still passes
    # an unreadable stored machine, or no geometry at all, is "not known to be this machine": the edits are NOT applied
    monkeypatch.setattr(coil_build, "_machine_geometry", lambda die, config: None)
    c = coil_build.coil_parameters(_foreign())
    assert c["config_keys"] == [] and c["context_mismatch"] == ["unknown"] and "cannot be read" in c["source"]


def test_a_named_machine_a_scope_and_a_named_job_are_trusted_the_guessed_ones_are_not(dies, monkeypatch):
    other = dict(GEO, wire_beng_r=4.2, motor_length=150.0, tooth_width=6.0)
    _ctx(monkeypatch, None, None)
    assert coil_build.coil_parameters(other, die=DIE, config=MOTOR)["config_keys"] == ["wire_beng_r", "coil_straight_extra"]   # the caller names it
    _ctx(monkeypatch, DIE, MOTOR, source="scope")                                    # machine_scope(die, config) WITHOUT a document (review P2-3)
    assert coil_build.coil_parameters(other)["config_keys"] == ["wire_beng_r", "coil_straight_extra"]
    _ctx(monkeypatch, DIE, MOTOR, source="job")                                      # a job whose request named the machine
    assert coil_build.coil_parameters(other)["config_keys"] == ["wire_beng_r", "coil_straight_extra"]
    _ctx(monkeypatch, DIE, MOTOR, source="job_context")                              # a job that only copied the workspace's context at registration
    assert coil_build.coil_parameters(other)["config_keys"] == []
    monkeypatch.setattr(coil_build, "context_with_source", _REAL_CONTEXT)
    coil_build.clear_cache()
    with coil_build.machine_scope(DIE, MOTOR):                                       # the real scope, no document
        c = coil_build.coil_parameters(other)
        assert c["config_keys"] == ["wire_beng_r", "coil_straight_extra"] and c["config"] == MOTOR
    with coil_build.machine_scope(DIE, MOTOR, {"coil_overrides": {"wire_beng_r": 2.0}}):
        assert coil_build.coil_parameters(other)["config_keys"] == ["wire_beng_r"]


def test_a_geometry_write_is_seen_by_the_next_solve(dies, monkeypatch):
    """review of #1149 (P2-5): nothing about the stored machine is cached for a solve to read stale"""
    _ctx(monkeypatch, DIE, MOTOR)
    assert coil_build.coil_parameters(_foreign())["config_keys"]
    d = _yaml(dies / DIE / "die.yaml")
    d["geometry"]["tooth_width"] = 10.0                                              # a sheet edit within the old 2-second window
    _write(dies / DIE / "die.yaml", d)
    c = coil_build.coil_parameters(_foreign())
    assert c["config_keys"] == [] and "tooth_width" in c["context_mismatch"]


def test_a_job_registered_with_no_machine_never_adopts_a_workspace_loaded_later(dies, monkeypatch, tmp_path):
    """review of #1149 (P2-6): an empty registered target is authoritative"""
    from motor_ai_sim import run_target
    monkeypatch.setattr(run_target, "job_machine", lambda: {})                       # inside a job registered with no machine
    monkeypatch.setattr(run_target, "job_machine_named", lambda: False)
    ctxfile = tmp_path / ".family_context.json"
    ctxfile.write_text(json.dumps({"die": DIE, "config": MOTOR}), encoding="utf-8")
    from motor_ai_sim import config as CFGM
    monkeypatch.setattr(CFGM, "config_path", lambda: tmp_path / "motor_config.yaml")
    coil_build.clear_cache()
    assert coil_build.context_with_source() == ({}, "job_context")
    assert coil_build.coil_parameters(_foreign())["config_keys"] == []
    monkeypatch.setattr(run_target, "job_machine", lambda: None)                     # outside a job the workspace answers as before
    coil_build.clear_cache()
    assert coil_build.context_with_source() == ({"die": DIE, "config": MOTOR}, "workspace")


def test_the_solver_bills_and_reports_one_resolution(dies, monkeypatch):
    """review of #1149 (P2-7): the note is the snapshot of the billed coil, with the resolved values and the k"""
    mine = _foreign()
    _ctx(monkeypatch, DIE, MOTOR)
    snap = coil_build.solve_snapshot(P(40), mine, 0.0)
    assert snap["k"] == pytest.approx(end_winding_factor(P(40), mine, die=DIE, config=MOTOR), rel=1e-12)
    n = snap["note"]
    assert n["config"] == MOTOR and n["config_keys"] == ["wire_beng_r", "coil_straight_extra"] and n["context_mismatch"] == []
    assert (n["wire_beng_r"], n["coil_straight_extra"]) == (2.0, 6.0) and n["resolution"] == coil_build.RESOLUTION_VERSION
    assert n["k_end"] == pytest.approx(snap["k"], abs=1e-6)
    # the block is edited AFTER the snapshot: the snapshot (billed k and note) does not move
    c = _yaml(dies / DIE / f"{MOTOR}.yaml")
    c["coil_overrides"] = {"wire_beng_r": 3.0, "coil_straight_extra": 10.0}
    _write(dies / DIE / f"{MOTOR}.yaml", c)
    assert (snap["note"]["wire_beng_r"], snap["note"]["coil_straight_extra"]) == (2.0, 6.0)
    assert coil_build.solve_snapshot(P(40), mine, 1.6) is None                       # a pinned k_end has no coil source
    # stored with the numbers it explains and shown in the nested summary
    from motor_ai_sim import duty_results as DR
    row = DR.compact_em_run({"summary": {}, "end_winding_coil": n})
    assert row["end_winding_coil"]["wire_beng_r"] == 2.0 and row["end_winding_coil"]["config"] == MOTOR


def test_two_named_configurations_of_one_geometry_do_not_share_a_cache_identity(dies, monkeypatch):
    """review of #1149 (P1-2): the identity of the resolved coil is in the transient memo / ledger key; no edit = no change of any key"""
    mine = _foreign()
    ids = {}
    for name in (MOTOR, GEN1):
        _ctx(monkeypatch, DIE, name, source="job")                                   # the same workspace, two named solves
        ids[name] = coil_build.coil_identity(coil_build.coil_parameters(mine))
    assert ids[MOTOR] is not None and ids[MOTOR][0] == coil_build.RESOLUTION_VERSION and ids[MOTOR][3] == (2.0, 6.0, ids[MOTOR][3][2])
    assert ids[GEN1] is None                                                         # no edit of its own: the key it always had
    assert coil_build.coil_identity({}) is None


def _named_run(monkeypatch, named, workspace):
    """What a job registered with a named machine sees: the run's target is the machine the request named, whatever workspace is loaded."""
    from motor_ai_sim import run_target
    monkeypatch.setattr(run_target, "job_machine", lambda: dict(named) if named else None)
    monkeypatch.setattr(run_target, "job_machine_named", lambda: bool(named))
    monkeypatch.setattr(run_target, "active", lambda: dict(workspace) if workspace else {})
    coil_build.clear_cache()


def test_the_reported_case_a_named_solve_gives_the_configurations_coil_in_any_workspace(dies, monkeypatch):
    """One geometry (the motor's), solved by three accounts: the motor loaded, another motor, nothing."""
    mine = _foreign()
    named = {"die": DIE, "config": MOTOR}
    ks, cs = [], []
    for ws in ({"die": DIE, "config": MOTOR}, {"die": "OTHER DIE", "config": "L150"}, None):
        _named_run(monkeypatch, named, ws)
        cs.append(coil_build.coil_parameters(mine))
        ks.append(end_winding_factor(P(40), mine))
    assert ks[0] == pytest.approx(ks[1], rel=1e-12) == pytest.approx(ks[2], rel=1e-12)
    assert all(c["config_keys"] == ["wire_beng_r", "coil_straight_extra"] and c["config"] == MOTOR for c in cs)
    assert ks[0] == pytest.approx(end_winding_factor(P(40), mine, die=DIE, config=MOTOR), rel=1e-12)
    # unnamed: only a workspace that IS the machine applies its edits
    from motor_ai_sim import run_target
    monkeypatch.setattr(run_target, "job_machine", lambda: None)
    monkeypatch.setattr(run_target, "active", lambda: {"die": "OTHER DIE", "config": "L150"})
    coil_build.clear_cache()
    assert coil_build.coil_parameters(mine)["config_keys"] == []


def test_the_transient_route_accepts_the_machine_it_solves_for():
    import inspect
    from motor_ai_sim import run_target
    from motor_ai_sim.routes import simulation
    sig = inspect.signature(simulation.get_fem_transient.__wrapped__ if hasattr(simulation.get_fem_transient, "__wrapped__") else simulation.get_fem_transient)
    assert "die" in sig.parameters and "config" in sig.parameters and sig.parameters["die"].default is None
    assert run_target.from_call({"die": DIE, "config": MOTOR}) == {"die": DIE, "config": MOTOR}


from tests.test_physics_cache_refresh import clean, sim, solver, RUN  # noqa: E402,F401  (the route's fixtures: a counting solver stub)


def test_two_named_configurations_never_share_a_memo_entry_through_the_route(dies, solver, sim, monkeypatch):
    """review of #1149 (P1-2): the SAME request but for ``config=``: the internal memo (re-entry mode) must not serve MOTOR's solve to SIBLING"""
    monkeypatch.setattr(coil_build, "_CTX_TTL_S", 0.0)
    tok = sim._TRANSIENT_MEMO.set(True)
    try:
        sim.get_fem_transient(die=DIE, config=MOTOR, **RUN)
        n = len(solver)
        assert any("coil-v2" in str(k) for k in sim._fem_transient_cache), "the resolved coil is not in the key of the named solve"
        sim.get_fem_transient(die=DIE, config=MOTOR, **RUN)
        assert len(solver) == n, "the same named machine is served from the memo"
        sim.get_fem_transient(die=DIE, config=GEN1, **RUN)
        assert len(solver) == n + 1, "a sibling with another coil was served MOTOR's memo entry"
    finally:
        sim._TRANSIENT_MEMO.reset(tok)


@pytest.mark.parametrize("stored, billed, same", [("10", "100", False), ("10", "10", True), (10.0, "10", True), ("x", "100", False)])
def test_a_typed_coil_key_is_compared_as_it_is_applied(dies, monkeypatch, stored, billed, same):
    """review of #1149 (R2.1): a numeric string typed in the geometry is a number for the guard AND for the application"""
    d = _yaml(dies / DIE / "die.yaml")
    d["geometry"]["coil_lead_total"] = stored
    _write(dies / DIE / "die.yaml", d)
    _ctx(monkeypatch, DIE, MOTOR)
    c = coil_build.coil_parameters(_foreign(coil_lead_total=billed))
    if same:
        assert c["config_keys"] and "context_mismatch" not in c
    else:
        assert c["config_keys"] == [] and "coil_lead_total" in c["context_mismatch"]
    if billed == "100":
        assert c["coil_lead_total"] == 100.0                                           # applied exactly as compared


def test_typed_values_are_normalised_once():
    tv = coil_build.typed_coil_values
    assert tv({"coil_lead_total": "10", "wire_beng_r": True, "coil_straight_extra": float("nan")}) == {"coil_lead_total": 10.0}
    assert tv({"coil_lead_total": "x", "wire_beng_r": None}) == {} and tv(None) == {}
    assert coil_build.effective_inputs({"coil_lead_total": "10"})["coil_lead_total"] == 10.0


def test_the_pool_child_bills_the_machine_the_parent_resolved(dies, monkeypatch):
    """review of #1149 (R2.2): a solve-pool child has no job registry or workspace file of the parent's; the parent's RESOLVED machine and its trust
    travel through ``solve_pool.capture_context`` and ``solve_pool_child._apply_context`` and are billed there"""
    import contextlib
    from motor_ai_sim import run_target, solve_pool, solve_pool_child
    other = dict(GEO, wire_beng_r=4.2, motor_length=150.0, tooth_width=6.0)           # not the named machine's geometry: trust is what applies the edits
    monkeypatch.setattr(run_target, "job_machine", lambda: {"die": DIE, "config": MOTOR})
    monkeypatch.setattr(run_target, "job_machine_named", lambda: True)
    coil_build.clear_cache()
    parent = coil_build.coil_parameters(other)
    assert parent["config_keys"] == ["wire_beng_r", "coil_straight_extra"]
    ctx = solve_pool.capture_context()
    assert ctx["vars"]["motor_ai_sim.coil_build:_carried"] == {"machine": {"die": DIE, "config": MOTOR}, "source": "job"}
    # the child: a bare interpreter - no job registry, a workspace that is another motor
    monkeypatch.setattr(run_target, "job_machine", lambda: None)
    monkeypatch.setattr(run_target, "active", lambda: {"die": "OTHER DIE", "config": "L150"})
    coil_build.clear_cache()
    assert coil_build.coil_parameters(other)["config_keys"] == []                      # without the transfer the child bills the rule
    tok = coil_build._carried.set(None)
    try:
        with contextlib.ExitStack() as stack:
            solve_pool_child._apply_context(ctx, stack)
        child = coil_build.coil_parameters(other)
        assert child["config_keys"] == parent["config_keys"] and child["coil_straight_extra"] == parent["coil_straight_extra"]
        assert end_winding_factor(P(150), other) == pytest.approx(end_winding_factor(P(150), other, die=DIE, config=MOTOR), rel=1e-12)
    finally:
        coil_build._carried.reset(tok)
