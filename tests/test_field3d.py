"""3-D field runs: the stored format, what counts as changed on the 2-D side, settings and estimate, the comparison tables, the watched process, the routes.

No field is solved here.  The solving process is replaced by small scripts, so Cancel, a crash and the memory limit are tested on a real process.
"""
from __future__ import annotations

import json
import math
import os
import sys
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from motor_ai_sim.api import app
from motor_ai_sim.field3d import compare as C, engine as E, inputs as I, runner as R, settings as S, store as ST
from motor_ai_sim.field3d.pack import coil_block, field_block, mesh_block, pack, unpack
from motor_ai_sim.field3d.run_format import FormatError, OldRun, Run, RunWriter, sector_copies
from test_config_visibility import DIE, PRIV, PUB, env  # noqa: F401 - the accounts and the catalogue of the visibility tests

client = TestClient(app)
REGIONS = [{"id": 0, "name": "air", "kind": "air"}, {"id": 1, "name": "stator_core", "kind": "stator"}]


def write_run(folder, *, run_id=None, inputs=None, preset="quick", numbers=(), solve_type="static", geometry=None, coil=False, **head):
    """Two prisms on top of each other over one triangle: iron below, air above."""
    w = RunWriter(folder, {"run_id": run_id or folder.name, "preset": preset, "solve_type": solve_type, "inputs": inputs or {}, "geometry": geometry or {}, "settings": {}, **head})
    w.mesh_prism([[0, 1e-3, 0], [0, 0, 1e-3]], [[0], [1], [2]], [0, 1e-3, 2e-3], [[1], [0]], REGIONS,
                 {"sector_deg": 180, "antiperiodic": True, "half_length": True, "copies": sector_copies(2, 180, True, True)}, unknowns=9)
    if coil:
        w.coil(np.arange(24, dtype=float).reshape(3, 8, 1) * 1e-3, [{"rot_deg": 0, "phase": "A"}, {"rot_deg": 90, "phase": "B"}])
    w.state(0.0, B=np.arange(6, dtype=float).reshape(3, 2), B_corner=np.arange(36, dtype=float).reshape(3, 2, 6))
    for name, value, method in numbers:
        w.number(name, value, method)
    w.finish()
    return Run.open(folder)


# ── format ──

def test_a_run_comes_back_as_it_was_written(tmp_path):
    r = write_run(tmp_path / "r3d-20261226T100000-abcd", coil=True)
    assert r.doc["status"] == "done" and r.doc["mesh"]["cells"] == 2 and r.doc["timing"]["states"] == 1
    m = unpack(mesh_block(r))
    assert m["head"]["kind"] == "prism" and m["arrays"]["z"].tolist() == [0, 1, 2] and m["arrays"]["material"].tolist() == [[1], [0]]
    assert [c["sign"] for c in m["head"]["symmetry"]["copies"]] == [1, -1, 1, -1]
    b = unpack(field_block(r, 0, "B"))
    assert b["head"]["location"] == "corner" and b["arrays"]["data"].shape == (3, 2, 6) and b["arrays"]["data"][2, 1, 5] == 35
    c = unpack(coil_block(r))
    assert [g["name"] for g in c["head"]["regions"]] == ["coil_A", "coil_B"] and c["arrays"]["x"].shape == (3, 8, 2)
    assert not any(k["mirror_z"] for k in c["head"]["symmetry"]["copies"])          # a coil body is whole, the mesh is half
    assert "faces" not in c["arrays"]                                                 # a run from before they were told
    with pytest.raises(KeyError):
        field_block(r, 0, "J")


def test_what_the_winding_carries_comes_back(tmp_path):
    """Three cells of one coil, two coils in the sector: a vector, two numbers of the state and one of the period."""
    w = RunWriter(tmp_path / "r3d-20261226T100000-abcd", {"run_id": "r3d-20261226T100000-abcd", "preset": "quick", "solve_type": "period", "inputs": {}, "geometry": {}, "settings": {}})
    w.mesh_prism([[0, 1e-3, 0], [0, 0, 1e-3]], [[0], [1], [2]], [0, 1e-3, 2e-3], [[1], [0]], REGIONS,
                 {"sector_deg": 180, "antiperiodic": True, "half_length": True, "copies": sector_copies(2, 180, True, True)}, unknowns=9)
    x, coils = np.arange(72, dtype=float).reshape(3, 8, 3) * 1e-3, [{"rot_deg": 0, "phase": "A"}, {"rot_deg": 90, "phase": "B"}]
    with pytest.raises(FormatError, match="faces.*4"):
        w.coil(x, coils, faces=[1, 0, 0, 2])
    w.coil(x, coils, across=[0, 1, 1], thick=[0, 0, 1], volume=[1e-9, 2e-9, 3e-9], faces=[1, 0, 63])
    with pytest.raises(FormatError):
        w.state(0.0, coil_B=np.zeros((2, 3)))                                                 # a vector has three parts
    B, J = np.arange(18, dtype=float).reshape(3, 2, 3), np.arange(6, dtype=float).reshape(2, 3)
    w.state(0.0, B=np.zeros((3, 2)), coil_B=B, coil_J=J, coil_J_eddy=np.where(J > 4.0, np.nan, J))
    w.mean(coil_p=10.0 * J)
    w.finish()
    r = Run.open(tmp_path / "r3d-20261226T100000-abcd")
    assert set(r.fields(0)) == {"B", "coil_B", "coil_J", "coil_J_eddy", "coil_p"}
    c = r.coil()
    assert c["faces"].dtype == np.uint8 and c["faces"].tolist() == [1, 0, 63] and c["volume"] == pytest.approx([1e-9, 2e-9, 3e-9]) and c["thick"].tolist() == [0, 0, 1]
    got = {k: unpack(field_block(r, 0, k)) for k in ("coil_B", "coil_J", "coil_J_eddy", "coil_p")}      # coil after coil, like the pieces of the body
    assert got["coil_B"]["head"]["comps"] == 3 and np.array_equal(got["coil_B"]["arrays"]["data"], B.reshape(3, 6))
    assert got["coil_J"]["head"]["comps"] == 1 and got["coil_J"]["arrays"]["data"].tolist() == J.ravel().tolist() and got["coil_p"]["arrays"]["data"].tolist() == (10.0 * J).ravel().tolist()
    assert np.isnan(got["coil_J_eddy"]["arrays"]["data"]).sum() == 1
    body = unpack(coil_block(r))["arrays"]
    assert body["x"].shape == (3, 8, 6) and body["faces"].dtype == np.uint8 and body["faces"].tolist() == [1, 0, 63, 1, 0, 63]


def test_the_knee_is_where_two_percent_of_the_remanence_stay_away():
    from types import SimpleNamespace
    from motor_ai_sim.field3d.engine import knee_flux_density
    mu, br = 1.05 * 4e-7 * np.pi, 1.2
    top = [(-1e5 * k, br - mu * 1e5 * k) for k in range(8)]                                    # reversible down to -700 kA/m, then the fall
    card = SimpleNamespace(bh_curve=[(-8e5, -0.8), *top[::-1]], h_knee=-8e5)
    knee = knee_flux_density(card)
    last, end = top[-1][1], -0.8
    assert end < knee < last and (knee - last) / (end - last) == pytest.approx(0.02 * br / (br - (end + mu * 8e5)), rel=1e-3)
    assert knee_flux_density(SimpleNamespace(bh_curve=top, h_knee=-7e5)) == pytest.approx(last)  # a curve that ends before gives its last point
    assert knee_flux_density(SimpleNamespace(bh_curve=[], h_knee=None)) is None


def test_the_share_of_the_magnet_beyond_the_knee_counts_volume_and_every_angle(tmp_path):
    parts = [{"id": 0, "name": "air", "kind": "air"}, {"id": 1, "name": "magnet_0", "kind": "magnet"}]
    w = RunWriter(tmp_path / "a", {})
    w.mesh_prism([[0, 1, 0], [0, 0, 1]], [[0], [1], [2]], [0, 1, 4, 5, 6], [[1], [1], [1], [0]], parts, {})        # heights 1, 3, 1; the last one is air
    for margin in ([0.2, 0.1, -0.3, np.nan], [-0.1, 0.4, 0.2, np.nan]):
        w.state(0.0, demag_margin=margin)
    n = w.finish()["numbers"]
    assert n["demag_volume_pct"]["value"] == pytest.approx(100 * 2 / 5) and n["demag_margin_min_T"]["value"] == pytest.approx(-0.3)
    t = RunWriter(tmp_path / "b", {})
    t.mesh_tet([[0, 1, 0, 0, 0], [0, 0, 1, 0, 0], [0, 0, 0, 1, -3]], [[0, 0], [1, 1], [2, 2], [3, 4]], [1, 1], parts, {})  # volumes 1 to 3
    t.state(0.0, demag_margin=[-0.1, 0.1])
    assert t.finish()["numbers"]["demag_volume_pct"]["value"] == pytest.approx(25)
    assert "demag_volume_pct" not in write_run(tmp_path / "c").doc["numbers"]                    # no magnet field, no number


def test_the_loss_map_holds_every_solid_part_and_is_absent_without_losses(tmp_path):
    parts = [{"id": 0, "name": "air", "kind": "air"}, {"id": 1, "name": "stator_core", "kind": "stator"}, {"id": 2, "name": "magnet_0", "kind": "magnet"}]
    w = RunWriter(tmp_path / "a", {})
    w.mesh_prism([[0, 1, 0], [0, 0, 1]], [[0], [1], [2]], [0, 1, 2, 3], [[1], [2], [0]], parts, {})
    w.state(0.0, B=np.zeros((3, 3)))
    w.mean(p_iron=[7.0, np.nan, np.nan], p_magnet=[np.nan, 3.0, np.nan])
    w.finish()
    r = Run.open(tmp_path / "a")
    assert "loss" in r.fields(0) and "loss" not in (r.doc["mean"]["names"])
    np.testing.assert_array_equal(unpack(field_block(r, 0, "loss"))["arrays"]["data"], [7.0, 3.0, np.nan])
    none = write_run(tmp_path / "b")
    assert "loss" not in none.fields(0)
    with pytest.raises(KeyError):
        none.field(0, "loss")


def test_the_demagnetisation_map_is_the_rule_of_the_2d_page():
    """A magnet above its knee keeps everything; beyond it the loss is what the 2-D class says for the same field."""
    from types import SimpleNamespace
    from motor_ai_sim.field3d.engine import remanence_left
    from motor_ai_sim.simulation.demag import MagnetDemag
    mu0, mu, br = 4e-7 * np.pi, 1.05, 1.2
    top = [(-1e5 * k, br - mu * mu0 * 1e5 * k) for k in range(6)]                              # reversible to -500 kA/m, then the fall
    card = SimpleNamespace(bh_curve=[(-6e5, -0.6), *top[::-1]])
    M = br / mu0
    B = np.array([[0.9, 0.2, -0.9, 5.0], [0.0, 0.0, 0.0, 0.0], [0.3, 0.3, 0.3, 0.3]])          # two cells along +x, one of a magnet along -x, one outside
    east, west = SimpleNamespace(M=(M, 0.0, 0.0), mu_r=mu), SimpleNamespace(M=(-M, 0.0, 0.0), mu_r=mu)
    left = remanence_left(B, [(np.array([0, 1]), east), (np.array([2]), west)], card)["br_left_pct"]
    assert left[0] == pytest.approx(100.0, abs=0.1) and left[2] == pytest.approx(left[0]) and np.isnan(left[3])
    own = np.ones(1)
    MagnetDemag({0: np.array([0])}, {0: SimpleNamespace(Mx=M, My=0.0, mu_r=mu, bh_curve=card.bh_curve)}, None, own).update(np.array([0.2]), np.array([0.0]))
    assert left[1] == pytest.approx(100.0 * own[0]) and left[1] < 98.0
    assert remanence_left(B, [(np.array([0]), east)], SimpleNamespace(bh_curve=None)) == {}


def test_a_run_that_is_not_whole_is_not_opened(tmp_path):
    """A result is all of its files, as long as they were written, and all of its rotor angles; what broke off is never shown as one."""
    import shutil

    def broken(name, change):
        d = tmp_path / name
        shutil.copytree(tmp_path / "good", d)
        doc = json.loads((d / "run.json").read_text(encoding="utf-8"))
        change(d, doc)
        (d / "run.json").write_text(json.dumps(doc), encoding="utf-8")
        with pytest.raises(FormatError) as e:
            Run.open(d)
        return str(e.value)

    def cut(d, doc):                                                                             # noqa: ARG001 (the document stays as it is)
        (d / "mesh.npz").write_bytes((d / "mesh.npz").read_bytes()[:-1])

    write_run(tmp_path / "good", coil=True)
    assert "end" in broken("a", lambda d, doc: doc.update(status="running"))
    assert "state_000.npz" in broken("b", lambda d, doc: (d / "state_000.npz").rename(d / "gone"))
    assert "mesh.npz" in broken("c", cut)
    assert "coil.npz" in broken("d", lambda d, doc: doc["files"].pop("coil.npz"))
    w = RunWriter(tmp_path / "period", {"solve_type": "period", "settings": {"n_angles": 6}})
    w.mesh_prism([[0, 1, 0], [0, 0, 1]], [[0], [1], [2]], [0, 1], [[1]], REGIONS, {})
    for j in range(5):
        w.state(10.0 * j)
    with pytest.raises(FormatError, match="6 rotor angles is not complete: 5"):
        w.finish()
    w.state(50.0)
    w.series("torque_Nm", [1.0] * 5, "energy")
    with pytest.raises(FormatError, match="torque_Nm 5"):
        w.finish()
    w.series("torque_Nm", [1.0] * 6, "energy")
    w.finish()
    assert len(Run.open(tmp_path / "period").doc["states"]) == 6


def test_a_run_without_a_winding_body_has_none(tmp_path):
    assert coil_block(write_run(tmp_path / "a")) is None


def test_the_d_axis_outdates_a_run_only_when_it_really_moved():
    a = I.block({**PT, "daxis_deg": 60.0}, GEO, MATS)
    for now, moved in ((60.02, False), (None, False), (-299.9, False), (47.5, True)):
        got = I.changes(a, I.block({**PT, **({} if now is None else {"daxis_deg": now})}, GEO, MATS))
        assert [c["key"] for c in got] == (["daxis_deg"] if moved else []), now
    for finds_its_own in ("no_load", "period"):
        assert I.changes(a, I.block({**PT, "daxis_deg": 47.5}, GEO, MATS), solve_type=finds_its_own) == []


@pytest.mark.parametrize("given, solve_type, measured", [(None, "static", True), (12.5, "static", False), (None, "no_load", False), (None, "period", False)])
def test_the_process_measures_the_d_axis_when_nobody_has(tmp_path, monkeypatch, given, solve_type, measured):
    from motor_ai_sim import workspace
    from motor_ai_sim.field3d import child, daxis, engine
    seen, motor = [], workspace.config_file()
    monkeypatch.setattr(daxis, "measure", lambda override, connection, progress: seen.append((override, connection, workspace.root())) or 60.00004)
    monkeypatch.setenv(child.LIVE_ROOT, str(tmp_path / "account"))                                     # the motor is a copy beside the request, its d axis belongs to the account
    monkeypatch.setattr(engine, "solve", lambda spec, out, progress, cancelled: (out.mesh_prism([[0, 1, 0], [0, 0, 1]], [[0], [1], [2]], [0, 1], [[1]], REGIONS, {}), out.state(0.0, B=np.zeros((3, 1)))))
    inputs = {"connection": "2S", **({} if given is None else {"daxis_deg": given})}
    spec = {"head": {"solve_type": solve_type}, "inputs": inputs, "override": {"air_gap": 1}, "geometry": {}, "materials": {}, "settings": {}}
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    assert child.main(tmp_path) == 0
    assert seen == ([({"air_gap": 1}, "2S", tmp_path / "account")] if measured else []) and workspace.root() == motor.parent
    assert json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))["inputs"].get("daxis_deg") == (60.0 if measured else given)


def test_the_browser_block_starts_every_array_at_a_multiple_of_eight():
    block = pack({"name": "µ"}, {"a": np.array([1, 2, 3], np.int16), "b": np.array([1.5, -2.5], np.float32)})
    n = int.from_bytes(block[4:8], "little")
    assert block[:4] == b"F3D1" and (-(-(8 + n) // 8) * 8) % 8 == 0
    out = unpack(block)
    assert out["head"]["name"] == "µ" and out["head"]["arrays"]["b"]["offset"] == 8
    assert out["arrays"]["a"].tolist() == [1, 2, 3] and out["arrays"]["b"].tolist() == [1.5, -2.5]


@pytest.mark.parametrize("name", ["torque_mean_Nm", "torque_ripple_pct"])
def test_a_torque_that_is_not_from_the_energy_is_refused(tmp_path, name):
    w = RunWriter(tmp_path / "t", {})
    with pytest.raises(FormatError, match="Maxwell"):
        w.number(name, 1.0, "maxwell")
    w.number(name, 1.0, "energy")
    with pytest.raises(FormatError):
        w.series("torque_Nm", [1.0], "maxwell")


def test_a_field_of_another_mesh_is_refused(tmp_path):
    w = RunWriter(tmp_path / "t", {})
    with pytest.raises(FormatError, match="mesh comes before"):
        w.state(0.0, B=np.zeros((3, 2)))
    with pytest.raises(FormatError, match="part"):
        w.mesh_prism([[0, 1, 0], [0, 0, 1]], [[0], [1], [2]], [0, 1], [[7]], REGIONS, {})
    w.mesh_prism([[0, 1, 0], [0, 0, 1]], [[0], [1], [2]], [0, 1], [[1]], REGIONS, {})
    with pytest.raises(FormatError, match="shape"):
        w.state(0.0, B=np.zeros((3, 5)))
    with pytest.raises(FormatError, match="unknown"):
        w.state(0.0, Bmaxwell=np.zeros((3, 1)))


def test_a_solve_of_the_older_tab_reads_as_a_run(tmp_path):
    stem = "0123456789abcdef__coarse__magnet_nonlinear"
    np.savez(tmp_path / (stem + ".npz"), p=np.eye(3, 4) * 1e-3, t=np.array([[0], [1], [2], [3]]), cell_region=np.array([1]), B=np.ones((3, 1), np.float32),
             Bmag=np.ones(1, np.float32), demag_el=np.zeros(1, np.float32))
    (tmp_path / (stem + ".json")).write_text(json.dumps({"fingerprint": stem[:16], "fidelity": "coarse", "names": {"air": 0, "stator": 1}, "solve": {"tets": 1, "picard_converged": True},
                                                         "mesh_meta": {"sector_deg": 180.0, "antiperiodic": True}, "spill": {"k_flux_self": 0.96}}), encoding="utf-8")
    r = OldRun.read(tmp_path / (stem + ".npz"))
    assert r.id == "old-" + stem and r.fields(0) == ["B", "demag_el"] and len(r.doc["symmetry"]["copies"]) == 4
    assert unpack(field_block(r, 0, "B"))["arrays"]["data"].tolist() == [[1], [1], [1]]
    rows = {x["key"]: x for x in C.tables(r.doc, {"missing": "no_duty"})["main"]}
    assert rows["axial_leakage_pct"]["value"] == pytest.approx(4.0) and rows["torque_mean_Nm"]["value"] is None


# ── what comes from 2-D ──

GEO = {"num_slots": 12, "num_poles": 14, "motor_length": 12.0, "tooth_width": 4.0, "airgap_mesh": 3}
MATS = {"assignment": {"stator_core": "S", "rotor_core": "S", "magnet": "M", "slot_insulation": "X"}, "materials": {}}
PT = {"die": "D", "config": "C", "duty": "rated", "current_A_rms": 10, "gamma_deg": 5, "rpm": 3000, "magnet_temp_c": 80}


def test_the_checksum_moves_with_the_field_and_with_nothing_else():
    a = I.block(PT, GEO, MATS)
    assert I.changes(a, I.block({**PT, "current_A_rms": "10.0", "duty": "other name"}, {**GEO, "airgap_mesh": 1}, MATS)) == []
    assert I.changes(a, I.block(PT, GEO, {**MATS, "assignment": {**MATS["assignment"], "slot_insulation": "Y"}})) == []
    ch = I.changes(a, I.block({**PT, "current_A_rms": 12}, GEO, MATS))
    assert [(c["key"], c["from"], c["to"], c["unit"]) for c in ch] == [("current_A_rms", 10, 12, "A")]
    ch = I.changes(a, I.block(PT, {**GEO, "tooth_width": 4.1}, MATS), GEO, {**GEO, "tooth_width": 4.1})
    assert [(c["key"], c["part"], c["from"], c["to"]) for c in ch] == [("geometry", "tooth_width", 4.0, 4.1)]
    ch = I.changes(a, I.block(PT, GEO, {**MATS, "assignment": {**MATS["assignment"], "magnet": "N"}}))
    assert [(c["key"], c["part"]) for c in ch] == [("material", "magnet")]


def test_which_phase_lies_in_which_slot_belongs_to_the_run(monkeypatch):
    """The typed layout and the number of layers stand in the motor file, not in the request of the page: they are taken over when the run is asked for, so that they
    are checked, shown, and outdate the run when somebody changes them."""
    from motor_ai_sim import config
    typed = lambda **w: monkeypatch.setattr(config, "get_config", lambda: {"winding": {"connection": "2S", **w}})                # noqa: E731
    block = lambda: I.block({**PT, "connection": "2S"}, GEO, MATS)                                                               # noqa: E731
    text = "A|a|c|C|B|b|a|A|C|c|b|B"
    typed(layers=1)
    plain = block()
    typed(layers=1, layout=" %s " % text)
    own = block()
    typed(layers=2)
    two = block()
    assert not {"layout", "layers"} & set(plain) and own["layout"] == text and "layers" not in own and two["layers"] == 2
    assert [(c["key"], c["from"], c["to"]) for c in I.changes(own, plain)] == [("layout", text, None)] and I.changes(own, dict(own)) == []
    assert [(c["key"], c["from"], c["to"]) for c in I.changes(plain, two, solve_type="no_load")] == [("layers", None, 2)]        # the magnets' flux goes through the same coils
    typed(layout="A|b|c|C|B|a|a|A|C|c|b|B")                                                                                      # another winding in the file by now
    assert I.ready(own, "period", GEO) == []                                                                                    # what is checked is the winding of the run ...
    assert [e.problem["code"] for e in I.ready(block(), "period", GEO)] == ["layout_coils"]                                     # ... and never the file behind its back


def test_the_current_of_a_duty_is_that_of_the_leads(monkeypatch):
    """In a star each winding carries it, in a delta 1/sqrt(3) of it.  A run from before 27 Dec 2026 gave a winding of a delta all of it: it is outdated and says why;
    a run of a star, or of the magnets alone, still stands."""
    star, delta = ({**PT, "connection": "2S", "star_delta": k} for k in ("star", "delta"))
    one, now = I.block(star, GEO, MATS), I.block(delta, GEO, MATS)
    assert (one["current_A_rms"], I.winding_current(one), I.OF_A_WINDING in one) == (10, 10.0, False)
    assert (now["current_A_rms"], I.winding_current(now), now[I.OF_A_WINDING]) == (10, pytest.approx(10.0 / math.sqrt(3.0)), pytest.approx(10.0 / math.sqrt(3.0), abs=1e-6))
    then = {k: v for k, v in now.items() if k != I.OF_A_WINDING}
    for kind, want in (("static", [I.OF_A_WINDING]), ("period", [I.OF_A_WINDING]), ("no_load", [])):
        assert [c["key"] for c in I.changes(then, now, solve_type=kind)] == want, kind
        assert I.changes(one, I.block(star, GEO, MATS), solve_type=kind) == []
    assert [c["key"] for c in I.changes(now, I.block({**delta, "current_A_rms": 12}, GEO, MATS))] == ["current_A_rms"]              # one change is named once
    assert [c["key"] for c in I.changes(one, now)] == ["star_delta"]
    from motor_ai_sim import config
    for k, want in (("delta", "delta"), ("star", None)):                                                                          # a request without the word: the motor file has it, as for the 2-D run
        monkeypatch.setattr(config, "get_config", lambda: {"winding": {"connection": "2S", "star_delta": k}})
        assert I.block(PT, GEO, MATS).get("star_delta") == want


def test_an_edited_card_of_the_same_name_outdates_a_run():
    own = lambda br: {**MATS, "materials": {"M": {"category": "magnet", "Br": br}}}                                            # noqa: E731
    assert [c["key"] for c in I.changes(I.block(PT, GEO, own(1.2)), I.block(PT, GEO, own(1.3)))] == ["own_cards"]


def test_a_run_of_the_magnets_alone_does_not_depend_on_the_current():
    a, b = I.block(PT, GEO, MATS), I.block({**PT, "current_A_rms": 99, "rpm": 1}, GEO, MATS)
    assert I.changes(a, b, solve_type="no_load") == [] and I.changes(a, b, solve_type="static")
    assert [c["key"] for c in I.changes(a, I.block({**PT, "magnet_temp_c": 100}, GEO, MATS), solve_type="no_load")] == ["magnet_temp_c"]
    one, two = (I.block({**PT, "connection": c}, GEO, MATS) for c in ("2S", "2P"))
    assert [c["key"] for c in I.changes(one, two, solve_type="no_load")] == ["connection"]                                        # half the turns in series: half the flux linkage of a phase


def test_what_is_missing_on_the_2d_side_is_named():
    a = I.block({"current_A_rms": 5, "drive": "voltage"}, GEO, {"assignment": {"stator_core": "S"}, "materials": {}})
    assert {e.field for e in I.ready(a, "static")} == {"gamma_deg", "rpm", "drive", "materials"}
    assert {e.field for e in I.ready(a, "no_load")} == {"materials"}
    with pytest.raises(I.InputError):
        I.block({"current_A_rms": -1}, GEO, MATS)


def test_a_point_that_a_3d_run_cannot_feed_is_refused_and_never_changed(monkeypatch):
    """The run gives all phases a balanced sine, the same in every parallel path.  Everything else is named before anything is solved."""
    from motor_ai_sim import config
    ask = lambda point, solve_type="period", geo=GEO: [e.problem for e in I.ready(I.block({**PT, "connection": "2S", **point}, geo, MATS), solve_type, geo)]  # noqa: E731
    code = lambda *a, **k: [p["code"] for p in ask(*a, **k)]                                                                                                 # noqa: E731
    assert ask({}) == [] and ask({"drive": "current", "six_phase_open_set": 0}) == []
    assert code({"drive": "pwm_voltage"}) == ["voltage"] and code({"drive": "custom_current"}) == code({"drive": "bldc_current"}) == ["waveform"]
    assert [p["args"] for p in ask({"some_new_key": 1})] == [{"value": "some_new_key"}] and code({"some_new_key": 1}, "no_load") == []
    unequal = {"set_current_scale": {"1": 1.0, "2": 0.5}}                                                                       # two winding sets, one of them with half the current
    assert [(p["code"], p["args"]) for p in ask(unequal)] == [("set_shares", {"value": "1 / 0.5"})] == [(p["code"], p["args"]) for p in ask({"set_current_scale": json.dumps(unequal["set_current_scale"])})]
    assert code(unequal, "no_load") == [] and code({"set_current_scale": {"1": 1.0, "2": 1.0}}) == [] and code({"set_current_scale": "??"}) == ["set_shares"]
    assert code({"six_phase_open_set": 2}) == ["open_set"] and code({"drive": "voltage", "six_phase_open_set": 2}, "no_load") == []                          # without current there is nothing to feed
    wrong, = ask({"connection": "4P"})
    assert (wrong["code"], wrong["field"], wrong["args"]) == ("connection", "connection", {"value": "4P", "coils": 2})
    big = {**GEO, "num_slots": 24, "num_poles": 22}
    paths, = ask({"connection": "4P"}, geo=big)                                                                                 # 4 coils of a phase, but only in pairs with the same voltage
    assert (paths["code"], paths["args"]) == ("paths", {"paths": 4}) and ask({"connection": "2S-2P"}, geo=big) == []
    typed = lambda text: monkeypatch.setattr(config, "get_config", lambda: {"winding": {"layers": 1, "layout": text, "connection": "2S"}})                    # noqa: E731
    typed("A|a|c|C|B|b|a|A|C|c|b|B")
    assert ask({}) == [] and ask({"connection": None}) == []
    typed("A|a|c|C|B|b|a|A|C|c||")                                                                                              # two slots left empty: 2-D takes the automatic winding in silence
    gaps, = ask({})
    assert (gaps["code"], gaps["args"]) == ("layout_gaps", {"have": 10, "slots": 12})
    typed("A|b|c|C|B|a|a|A|C|c|b|B")
    assert code({}) == code({}, "static") == ["layout_coils"]
    typed("A|a|B|b|c|C|a|A|C|c|b|B")                                                                                            # as many coils in every phase, two of them changed over
    assert code({}) == ["sixth"] and code({}, "static") == []


def test_every_refusal_has_its_words_in_both_languages():
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1]
    codes = set(re.findall(r'InputError\("\w+", "(\w+)"', (root / "src/motor_ai_sim/field3d/inputs.py").read_text(encoding="utf-8")))
    assert {"voltage", "waveform", "open_set", "set_shares", "layout_gaps", "layout_coils", "connection", "paths", "sixth"} <= codes
    codes.add("unknown")                                                                                                         # its field is the value itself
    warned = set(re.findall(r'(?:out\.warning|bad\.append)\("(\w+)"\)', (root / "src/motor_ai_sim/simulation/static3d/engine.py").read_text(encoding="utf-8")))
    assert {"work_apart", "magnets_still_losing", "magnet_conductivity_assumed", "sleeve_currents_missing", "sleeve_conductivity_unknown", "thin_iron_coarse"} <= warned
    for lang in ("en", "zh-CN"):
        said = json.loads((root / "web/src/locales" / lang / "field3d.json").read_text(encoding="utf-8"))
        assert codes <= set(said["problem"]) and warned <= set(said["warning"]), lang
        assert {"sampled", "magnet_slices", "sheet_resistivity", "sheet_currents", "shaft_currents", "few_angles", "voltage_model", "not_settled", "not_complete"} <= set(said["note"]), lang
        assert {*C.LEFT_OUT, "sleeve"} <= set(said["leftOut"]), lang


#: read by web/src/modules/viewer3d/tests/fieldPicture.test.mjs too: both ends of the wire against the same bytes
BLOCK_B64 = "RjNEMccAAAB7ImNvbXBzIjogMywgIm5hbWUiOiAi0JEiLCAiYXJyYXlzIjogeyJkYXRhIjogeyJkdHlwZSI6ICJmNCIsICJzaGFwZSI6IFszLCAyXSwgIm9mZnNldCI6IDB9LCAicGFydCI6IHsiZHR5cGUiOiAiaTIiLCAic2hhcGUiOiBbM10sICJvZmZzZXQiOiAyNH0sICJ0IjogeyJkdHlwZSI6ICJpNCIsICJzaGFwZSI6IFsxLCAyXSwgIm9mZnNldCI6IDMyfX19AAAAwD8AABDAAAAAAAAAQEBvEoM6AADgwP//AgAsAQAAAAAAAHARAQA="


def test_the_block_for_the_browser_is_written_byte_for_byte():
    import base64
    got = pack({"comps": 3, "name": "Б"}, {"data": np.array([[1.5, -2.25], [0.0, 3.0], [1e-3, -7.0]], np.float32), "part": np.array([-1, 2, 300], np.int16), "t": np.array([[0, 70000]], np.int32)})
    assert base64.b64encode(got).decode() == BLOCK_B64


# ── settings, estimate, limits ──

MACHINE = {"od_mm": 40.0, "gap_mm": 0.5, "gap_radius_mm": 12.0, "slots": 12, "poles": 14, "sectors": 2, "sector_deg": 180.0, "stack_mm": 12.0}


def test_both_presets_have_one_mesh_and_final_more_rotor_angles():
    p = S.presets(40.0, 0.5)
    q, f = S.validate(p["quick"]), S.validate(p["final"])
    assert {k for k in q if q[k] != f[k]} == {"n_angles"} and (q["n_angles"], f["n_angles"]) == (48, 96)
    assert S.preset_of(q, p) == "quick" and S.preset_of({**f, "solve_type": "static"}, p) == "final" and S.preset_of({**q, "layers_stack": 6}, p) == "custom"
    big = S.presets(200.0, 2.0)["final"]
    assert big["h_solid_mm"] == pytest.approx(6.5) and big["h_gap_mm"] == 2.0 and S.validate(big)                               # no edge on a face of the gap longer than the gap is high


@pytest.mark.parametrize("slots,poles,longest,air", [(12, 14, 1, 1.0), (12, 10, 1, 1.0), (24, 20, 2, 0.5), (24, 28, 2, 0.5), (36, 42, 3, 0.33), (48, 40, 4, 0.3), (0, 0, 1, 1.0)])
def test_the_air_above_the_ends_follows_the_longest_wave_of_the_winding(slots, poles, longest, air):
    """The field of a wave of order t fades as exp(-t z / r): a winding that repeats itself t times round the machine needs t times less air."""
    assert S.lowest_order(slots, poles) == longest
    assert {q["air_axial"] for q in S.presets(200.0, 0.65, slots, poles).values()} == {air}


@pytest.mark.parametrize("field,value", [("h_gap_mm", 0), ("h_gap_mm", "x"), ("h_gap_mm", None), ("layers_stack", 2.5), ("tol", float("nan")), ("n_angles", 1), ("n_angles", 50),
                                         ("solve_type", "all"), ("element_order", 3), ("max_iter", True)])
def test_a_wrong_setting_is_named_and_not_corrected(field, value):
    with pytest.raises(S.SettingsError) as e:
        S.validate({**S.presets(40.0, 0.5)["quick"], field: value})
    assert field in {p["field"] for p in e.value.problems}


def test_final_has_the_steps_a_final_ripple_needs_and_fits_the_limits():
    f = S.validate(S.presets(40.0, 0.25)["final"])
    assert f["n_angles"] == 96 and f["solve_type"] == "period"
    e = S.estimate({**MACHINE, "gap_mm": 0.25, "gap_radius_mm": 11.875}, f, "turning")
    assert e["seconds"] > 0 and e["memory_gb"] > 0 and S.too_large(e, S.limits()) == []


@pytest.mark.parametrize("n, idle, busy", [(48, 8, 8), (96, 8, 16), (192, 16, 32), (24, 4, 4), (6, 1, 1), (90, 15, 15), (102, 17, 17)])
def test_a_period_is_solved_as_one_sixth_and_once_more_without_current(n, idle, busy):
    assert S.passes(n) == (idle, busy) and busy % idle == 0 and 6 * idle >= min(n, S.IDLE_ANGLES)
    assert S.estimate(MACHINE, S.validate({**S.presets(40.0, 0.5)["quick"], "n_angles": n}), "turning")["states"] == idle + busy


def test_the_estimate_says_what_it_stands_on_and_leaves_out_what_nobody_measured(monkeypatch):
    s = S.validate({**S.presets(40.0, 0.5)["quick"], "solve_type": "static"})
    e = S.estimate(MACHINE, s, "prisms")
    assert e["cells"] > 0 and e["states"] == 1 and e["seconds"] > 0 and e["memory_gb"] > 0
    assert e["basis"]["from"] in {r["from"] for r in S.MEASURED if r["engine"] == "prisms"}
    assert S.estimate(MACHINE, {**s, "h_solid_mm": 0.7}, "prisms")["seconds"] > e["seconds"]
    loaded = S.estimate(MACHINE, {**s, "solve_type": "static", "element_order": 1}, "edges")
    assert loaded["seconds"] > 0 and loaded["memory_gb"] > 0 and loaded["states"] == 1 and "s3ui-api4" in loaded["memory_basis"]
    with monkeypatch.context() as m:
        m.setattr(S, "MEASURED", [r for r in S.MEASURED if r["engine"] != "edges"])
        unknown = S.estimate(MACHINE, {**s, "solve_type": "static"}, "edges")
    assert unknown["seconds"] is None and unknown["memory_gb"] is None and unknown["basis"] is None and unknown["cells"] > 0
    period = S.estimate(MACHINE, {**s, "solve_type": "period", "n_angles": 24, "element_order": 1}, "edges")
    assert period["states"] == 8 and loaded["seconds"] < period["seconds"] < 8 * loaded["seconds"]                              # the next angle starts from the last one
    own = [{"engine": "edges", "cells": 10, "unknowns": loaded["unknowns"], "first_s": 11.0, "next_s": 11.0, "gb": 2.0, "threads": 2, "from": "run of today"}]
    mine = S.estimate(MACHINE, {**s, "solve_type": "static", "element_order": 1}, "edges", own)
    assert mine["seconds"] == 11 and mine["memory_gb"] == 2.0 and mine["basis"]["from"] == "run of today"


@pytest.mark.parametrize("od,gap,r,slots,poles,sector,hg,hs,box,tri", [(40, .25, 11.875, 12, 14, 180, .6, 1.5, 2, 4147), (40, .25, 11.875, 12, 14, 180, .15, .6, 3, 10587),
                                                                       (80, .3, 29.25, 24, 28, 90, .3, 1.2, 3, 5418), (200, .65, 72.875, 24, 20, 90, 3, 7.5, 2, 2138)])
def test_the_estimated_mesh_is_close_to_the_meshes_that_were_made(od, gap, r, slots, poles, sector, hg, hs, box, tri):
    m = {"od_mm": od, "gap_mm": gap, "gap_radius_mm": r, "slots": slots, "poles": poles, "sector_deg": sector}
    assert S.triangles(m, {"h_gap_mm": hg, "h_solid_mm": hs, "air_radial": box - 1}) == pytest.approx(tri, rel=0.12)


@pytest.mark.parametrize("od,gap,r,slots,poles,sector,tri", [(100, .5, 37.45, 24, 28, 90, 8084), (150, .5, 55.55, 24, 20, 90, 7606)])
def test_care_for_thin_iron_is_in_the_estimate_and_can_be_left_out(od, gap, r, slots, poles, sector, tri):
    m, s = {"od_mm": od, "gap_mm": gap, "gap_radius_mm": r, "slots": slots, "poles": poles, "sector_deg": sector}, S.presets(od, gap)["quick"]
    then = {**s, "h_gap_mm": min(0.6 * od / 40.0, gap), "h_solid_mm": S._round(1.5 * od / 40.0), "n_thin": 2}                   # meshes of 27 Dec 2026
    assert S.triangles(m, then) == pytest.approx(tri, rel=0.15)                                                                 # a guide: how many thin places there are is not known yet
    assert 1.1 * S.triangles(m, {**then, "n_thin": 0}) < S.triangles(m, then) and S.triangles(m, {**s, "n_thin": 0}) < S.triangles(m, s)
    old = {k: v for k, v in s.items() if k != "n_thin"}                                                                        # a page or a script from before this setting
    assert S.validate(old) == S.validate(s) and S.validate({**s, "n_thin": 0})["n_thin"] == 0


@pytest.mark.parametrize("od,stack,leg,end", [(40.0, 12.0, 0.5, 4.5), (80.0, 80.0, 0.5, 9.3), (200.0, 50.0, 0.5, 13.2), (400.0, 90.0, 0.0, 31.0), (70.0, 12.0, 2.5, 7.0)])
def test_the_levels_along_the_shaft_are_counted_as_the_mesh_makes_them(od, stack, leg, end):
    from motor_ai_sim.simulation.static3d.wound_machine import Sizes, shaft_levels
    for s in S.presets(od, 0.5).values():
        half = stack / 2.0
        z = shaft_levels(half, half + leg, end, half + end + s["air_axial"] * od / 2.0,
                         Sizes(gap=s["h_gap_mm"], solid=s["h_solid_mm"], end=s["h_end_mm"], stack=s["h_stack_mm"], winding=s["h_winding_mm"], growth=S.GROWTH, air_growth=S.GROWTH))
        assert S.layers(S.validate(s), {"od_mm": od, "stack_mm": stack, "leg_mm": leg, "end_mm": end}, "turning") == len(z) - 1


def test_a_run_that_is_too_large_is_refused_before_it_starts():
    lim = {"cells": 100, "memory_gb": 1.0, "hours": 0.001}
    assert {p["field"] for p in S.too_large({"cells": 101, "memory_gb": 2.0, "seconds": 60}, lim)} == {"cells", "memory", "time"}
    assert S.too_large({"cells": 99, "memory_gb": None, "seconds": 1}, lim) == []


@pytest.mark.parametrize("threads", [1, 2, 4])
def test_the_shares_of_the_processes_add_up_to_the_memory_of_a_run(monkeypatch, threads):
    """Those that compute side by side and the one that started them; a run that needs no others shares with its mesher.  A share can be made smaller, never larger."""
    monkeypatch.setenv("MOTRES_FIELD3D_THREADS", str(threads))
    monkeypatch.setenv("MOTRES_FIELD3D_MAX_GB", "24")
    monkeypatch.delenv("MOTRES_FIELD3D_MAX_PROCESS_GB", raising=False)
    for kind in S.CHOICES["solve_type"]:
        others = S.side_by_side(kind)
        whole, share = S.limits(kind)["memory_gb"], S.limits(kind)["process_gb"]
        expected_whole = 20.0 if kind == "coupled" else 24.0
        expected_others = threads if kind in ("period", "coupled") and hasattr(os, "fork") else 1
        assert whole == expected_whole and others == expected_others
        assert whole - 0.1 < (others + 1) * share <= whole
        with monkeypatch.context() as m:
            for typed, gives in (("1.5", 1.5), ("23", share)):
                m.setenv("MOTRES_FIELD3D_MAX_PROCESS_GB", typed)
                assert S.limits(kind)["process_gb"] == gives


@pytest.mark.skipif(not hasattr(os, "fork"), reason="a run is one process there")
def test_a_mesh_that_does_not_fit_the_share_of_a_process_is_refused_with_the_reason(monkeypatch):
    """Four processes have less each than two, and what one of them needs stays: the mesh that two can solve is refused to four, although the sum would be allowed."""
    monkeypatch.setenv("MOTRES_FIELD3D_MAX_GB", "24")
    monkeypatch.delenv("MOTRES_FIELD3D_MAX_PROCESS_GB", raising=False)
    s, said = {**S.validate(S.presets(40.0, 0.5)["final"]), "h_gap_mm": 0.3, "h_solid_mm": 0.33, "h_end_mm": 0.35, "h_stack_mm": 2.0, "h_winding_mm": 1.0, "n_thin": 2, "air_radial": 2.0}, {}
    for threads in ("2", "4"):
        monkeypatch.setenv("MOTRES_FIELD3D_THREADS", threads)
        e = S.estimate(MACHINE, s, "turning")
        assert e["memory_gb"] < 24.0 and 4.8 < e["process_gb"] < 8.0
        said[threads] = S.too_large(e, S.limits("period"))
    assert said["2"] == [] and [(p["code"], p["args"]["limit"], p["args"]["memory"]) for p in said["4"]] == [("process", 4.8, 24)]


def test_what_the_solver_does_not_do_yet_is_said():
    assert E.capabilities()["solve_types"] == ["no_load", "static", "period"]
    asked = {"solve_type": "period", "coil_model": "strip", "element_order": 1, "symmetry": "sector_half"}
    assert {b["field"] for b in E.not_delivered(asked)} == {"element_order"}                                                   # the solver of the real coils
    assert {b["field"] for b in E.not_delivered(asked, E.TODAY)} == {"solve_type", "coil_model"}                               # the ones before it


# ── beside the 2-D numbers ──

TWO_D = {"numbers": {"T_em_avg_Nm": 0.5, "psi_pm_Wb": 1e-3, "psi_d_Wb": 3e-3, "psi_q_Wb": 4e-3, "Ld_mH": 0.02, "T_ripple_pct": 4.0, "n_steps_per_period": 48, "P_cu_dc_W": 10.0,
                     "P_core_stator_W": 2.0}, "computed_at": "2026-12-26T09:00:00Z"}


def test_a_number_that_was_not_calculated_is_empty_and_never_zero():
    t = C.tables({"numbers": {}, "states": [{}]}, TWO_D)
    assert all(r["value"] is None and r["diff"] is None for r in t["main"] + t["losses"]) and t["total"]["value"] is None
    assert {r["key"] for r in t["losses"]} == {k for k, _ in C.LOSSES}


def test_difference_in_percent_of_the_2d_value():
    doc = {"numbers": {"torque_mean_Nm": {"value": 0.45}, "flux_linkage_Wb": {"value": 4e-3}, "inductance_d_H": {"value": 2.2e-5}, "gap_spill": {"value": 0.97}}, "states": [{}]}
    rows = {r["key"]: r for r in C.tables(doc, TWO_D)["main"]}
    assert rows["torque_mean_Nm"]["diff"] == pytest.approx(-10.0)
    assert (rows["flux_linkage_Wb"]["value"], rows["flux_linkage_Wb"]["ref"]) == (pytest.approx(4.0), pytest.approx(5.0))
    assert rows["inductance_d_H"]["ref"] == pytest.approx(20) and rows["inductance_d_H"]["unit"] == "µH" and rows["inductance_d_H"]["diff"] == pytest.approx(10.0)
    assert rows["axial_leakage_pct"]["value"] == pytest.approx(3.0) and rows["axial_leakage_pct"]["ref"] is None


def test_inductances_without_current_are_not_compared_with_those_under_load():
    doc = {"solve_type": "no_load", "numbers": {"inductance_d_H": {"value": 2.2e-5}, "flux_linkage_pm_Wb": {"value": 0.97e-3}, "k_flux": {"value": 0.98}}, "states": [{}]}
    rows = {r["key"]: r for r in C.tables(doc, TWO_D)["main"]}
    ld = rows["inductance_d_H"]
    assert ld["value"] == pytest.approx(22) and ld["ref"] is None and ld["diff"] is None and ld["notes"] == ["ref_at_current"]
    assert rows["flux_linkage_pm_Wb"]["diff"] == pytest.approx(-3.0)
    assert rows["axial_leakage_pct"]["value"] == pytest.approx(2.0) and "k_flux" not in rows


def test_torque_lost_at_the_ends_stands_beside_the_share_the_application_takes_off():
    doc = {"inputs": {"current_A_rms": 10.0}, "numbers": {"torque_mean_Nm": {"value": 9.6}, "k_flux": {"value": 0.985}}, "solver": {"section_torque_Nm": 10.0}, "states": [{}]}
    both = lambda q, n: {r["key"]: r for r in C.tables(q, {"numbers": {**TWO_D["numbers"], **n}})["main"]}["torque_leakage_pct"]                                       # noqa: E731
    row = both(doc, {"shaft_k3d": 0.99})
    assert (row["value"], row["ref"], row["diff"]) == (pytest.approx(4.0), pytest.approx(1.0), pytest.approx(3.0)) and row["notes"] == ["ends_torque", "ref_end_share"]
    alone = both(doc, {})
    assert alone["value"] == pytest.approx(4.0) and alone["ref"] is None and alone["notes"] == ["ends_torque"]
    generator = {**doc, "inputs": {"current_A_rms": 10.0, "mode": "generator"}, "numbers": {"torque_mean_Nm": {"value": 9.6}}}
    assert both(generator, {})["value"] == pytest.approx(4.0)                              # both torques are quoted positive
    for without in ({**doc, "inputs": {"current_A_rms": 0.0}}, {**doc, "solver": {}}, {**doc, "numbers": {}}):
        assert both(without, {"shaft_k3d": 0.99})["value"] is None


def test_a_ripple_of_few_steps_is_no_reference_and_no_result():
    rows = {r["key"]: r for r in C.tables({"numbers": {"torque_ripple_pct": {"value": 5.0}}, "states": [{}] * 12}, TWO_D)["main"]}
    assert rows["torque_ripple_pct"]["ref"] is None and set(rows["torque_ripple_pct"]["notes"]) == {"ref_few_steps", "few_angles", "sampled"}
    many = {r["key"]: r for r in C.tables({"numbers": {"torque_ripple_pct": {"value": 5.0}}, "states": [{}] * 96}, TWO_D)["main"]}
    assert set(many["torque_ripple_pct"]["notes"]) == {"ref_few_steps", "sampled"}                                                # read at 96 places: said as well, a peak between them is not seen


def test_a_loss_says_what_it_was_taken_from():
    doc = {"numbers": {"loss_magnet_W": {"value": 2.0}, "loss_iron_stator_W": {"value": 3.0}, "loss_iron_rotor_W": {"value": 1.0}}, "states": [{}],
           "solver": {"magnet_slices": 2, "magnet_slice_mm": 6.0, "sheet_resistivity_assumed": ["stator"]}}
    notes = lambda d: {r["key"]: r["notes"] for r in C.tables(d, TWO_D)["losses"] if r["value"] is not None}                      # noqa: E731
    assert notes(doc) == {"loss_magnet_W": ["magnet_slices"], "loss_iron_stator_W": ["sheet_resistivity"], "loss_iron_rotor_W": []}
    assert notes({**doc, "solver": {}}) == {"loss_magnet_W": [], "loss_iron_stator_W": [], "loss_iron_rotor_W": []}
    assert notes({**doc, "solver": {"sheets_across_W": 0.2}})["loss_iron_rotor_W"] == ["sheet_currents"]                          # currents in the plane of the sheets: how far their model was checked


def test_the_voltage_says_that_it_is_that_of_a_field_without_eddy_currents():
    """Linkages of the magnetostatic field and the direct-current resistance: the reaction of the eddy currents is not in it, and a reader has to see that beside the number."""
    doc = {"numbers": {"voltage_line_peak_V": {"value": 21.0}, "voltage_line_rms_V": {"value": 14.0}, "emf_phase_rms_V": {"value": 8.0}}, "states": [{}]}
    rows = {r["key"]: r["notes"] for r in C.tables(doc, TWO_D)["main"]}
    assert "voltage_model" in rows["voltage_line_peak_V"] and "voltage_model" in rows["voltage_line_rms_V"] and "voltage_model" not in rows["emf_phase_rms_V"]
    assert "voltage_model" not in {r["key"]: r["notes"] for r in C.tables({"numbers": {}, "states": [{}]}, TWO_D)["main"]}["voltage_line_peak_V"]


#: a run that vouches for itself: field, magnets and the current of a closed delta settled, and the work of the currents is that of the torque
SOUND = {"converged": True}


def test_the_total_is_given_only_when_every_part_is_there():
    some = {"numbers": {"loss_copper_dc_W": {"value": 11.0}}, "states": [{}]}
    assert C.tables(some, TWO_D)["total"]["value"] is None and "not_complete" in C.tables(some, TWO_D)["total"]["notes"]
    every = {"numbers": {k: {"value": 1.0} for k, _ in C.LOSSES}, "states": [{}], "solver": SOUND}
    assert C.tables(every, TWO_D)["total"]["value"] == 6.0 and C.tables(every, TWO_D)["total"]["ref"] is None


@pytest.mark.parametrize("solver", [{"converged": False}, {}, {"converged": None}])
def test_a_run_that_did_not_settle_has_no_total_and_no_efficiency(solver):
    """The magnets still losing, the current round a delta still moving, a torque that is not the work of the currents: the engine then does not say ``converged``.
    The parts stay on the page, the sum and what follows from it do not; a file that says nothing vouches for nothing."""
    numbers = {**{k: {"value": 1.0} for k, _ in C.LOSSES}, "torque_mean_Nm": {"value": 2.0}}
    doc = {"numbers": numbers, "states": [{}], "inputs": {"rpm": 3000.0, "mode": "motor"}, "solver": solver}
    t = C.tables(doc, TWO_D)
    assert t["total"]["value"] is None and t["total"]["notes"] == ["not_settled"] and t["shaft"] == [] and t["left_out"] == []
    assert [r["value"] for r in t["losses"]] == [1.0] * 6
    good = C.tables({**doc, "solver": SOUND}, TWO_D)
    assert good["total"]["value"] == 6.0 and [r["key"] for r in good["shaft"]] == ["power_shaft_W", "efficiency_pct"]


def test_beside_the_total_stands_everything_that_is_not_in_it():
    every = {"numbers": {k: {"value": 1.0} for k, _ in C.LOSSES}, "states": [{}], "solver": SOUND}
    assert C.tables(every, TWO_D)["left_out"] == list(C.LEFT_OUT) and {"bearings", "air", "housing"} <= set(C.LEFT_OUT)
    own = [*C.LEFT_OUT, "sleeve"]                                                              # the run itself knows best
    assert C.tables({**every, "solver": {**SOUND, "left_out": own}}, TWO_D)["left_out"] == own
    assert C.tables({**every, "numbers": {}}, TWO_D)["left_out"] == []                         # nothing to stand beside


@pytest.mark.parametrize("why", ["sleeve_currents_missing", "sleeve_conductivity_unknown"])
def test_a_sleeve_that_conducts_leaves_the_total_open(why):
    """Its currents are not calculated: a row without a number, named, and no total that would be too small.  So it is when nobody knows whether it conducts."""
    every = {"numbers": {k: {"value": 1.0} for k, _ in C.LOSSES}, "states": [{}], "warnings": [why], "solver": SOUND}
    t = C.tables(every, {"numbers": {"P_sleeve_W": 7.0}})
    assert t["losses"][-1]["key"] == "loss_sleeve_W" and t["losses"][-1]["value"] is None and t["losses"][-1]["ref"] == 7.0 and t["total"]["value"] is None and t["shaft"] == []


def test_a_run_that_never_asked_about_its_sleeve_has_no_total():
    """A version from before the question filed a sum that may lack a loss, and knows nothing of it.  Its parts stay on the page; the total, the power at the shaft and the
    efficiency do not, and the page says why."""
    every = {"solve_type": "period", "geometry": {"sleeve_thickness": 0.5}, "inputs": {"rpm": 3000.0, "mode": "motor"}, "states": [{}], "solver": SOUND,
             "numbers": {**{k: {"value": 1.0} for k, _ in C.LOSSES}, "torque_mean_Nm": {"value": 2.0}}}
    t = C.tables(every, TWO_D)
    row = t["losses"][-1]
    assert row["key"] == "loss_sleeve_W" and row["value"] is None and "sleeve_not_asked" in row["notes"] and [r["value"] for r in t["losses"][:-1]] == [1.0] * 6
    assert t["total"]["value"] is None and t["total"]["notes"] == ["not_complete", "sleeve_not_asked"] and t["shaft"] == [] and t["left_out"] == []
    for known in ({"solver": {**SOUND, "sleeve_conductivity_S_m": 0.0}}, {"geometry": {"sleeve_thickness": 0.0}}, {"geometry": {}}):          # it asked, or there is none
        good = C.tables({**every, **known}, TWO_D)
        assert good["total"]["value"] == 6.0 and [r["key"] for r in good["shaft"]] == ["power_shaft_W", "efficiency_pct"], known
    asked = C.tables({**every, "warnings": ["sleeve_conductivity_unknown"]}, TWO_D)                                                            # it asked and nobody knew
    assert asked["total"]["value"] is None and "sleeve_not_asked" not in asked["total"]["notes"]


class Said:
    """Where the engine writes, as far as a warning goes."""
    def __init__(self):
        self.warnings = []
        self.warning = self.warnings.append


def test_what_is_not_known_of_a_sleeve_is_never_a_zero():
    """The card's own word, a zero as well; a card without one and a material of no library give nothing, whatever the kind of the card."""
    from motor_ai_sim.field3d.engine import sleeve_conductivity
    from motor_ai_sim.material_context import get_request_materials, set_request_materials
    from motor_ai_sim.simulation.static3d.engine import LEFT_OUT, SLEEVE_CONDUCTS, _sleeve
    cards = {"steel band": {"category": "steel", "sigma": 1.4e6}, "wound fibre": {"category": "insulator", "sigma": 90.0}, "says zero": {"category": "insulator", "sigma": 0.0},
             "fibre, no word": {"category": "insulator"}, "metal, no word": {"category": "steel"}}
    unknown = (None, ["sleeve_conductivity_unknown"], [])
    want = {"steel band": (1.4e6, ["sleeve_currents_missing"], []), "wound fibre": (90.0, [], ["sleeve"]), "says zero": (0.0, [], []),
            "fibre, no word": unknown, "metal, no word": unknown, "of no library": unknown}
    assert SLEEVE_CONDUCTS <= 1e4
    before = get_request_materials()
    try:
        for name, (sigma, warned, named) in want.items():
            set_request_materials({"assignment": {"sleeve": name}, "materials": cards})
            assert sleeve_conductivity(20.0) == (sigma if sigma is None else pytest.approx(sigma)), name
            for thick, says, adds in ((0.5, warned, named), (0.0, [], [])):                  # without a sleeve nothing is said about one
                out, more = Said(), {"left_out": list(LEFT_OUT)}
                _sleeve({"sleeve_thickness": thick}, 20.0, out, more)
                assert out.warnings == says and more["left_out"] == [*LEFT_OUT, *adds], (name, thick)
    finally:
        set_request_materials(before)


def test_power_at_the_shaft_and_efficiency_by_the_rule_of_the_application():
    """What brakes the rotor is taken off the torque, the copper is paid at the terminals; a generator, whose torque is quoted positive, turns the signs."""
    lost = {"loss_copper_dc_W": 30.0, "loss_copper_ac_W": 10.0, "loss_iron_stator_W": 20.0, "loss_iron_rotor_W": 5.0, "loss_magnet_W": 4.0, "loss_shaft_W": 1.0}
    doc = lambda torque, mode="motor", **more: {"numbers": {k: {"value": v} for k, v in {**lost, "torque_mean_Nm": torque, **more}.items()}, "states": [{}],      # noqa: E731
                                                "inputs": {"rpm": 3000.0, "coil_temp_c": 100.0, "mode": mode}, "solver": SOUND}
    marked = {"P_mech_W": 610.0, "efficiency": 0.9, "P_shaft_drag_W": 28.0, "shaft_k3d": 0.98, "coil_temp_C": 100.0}
    w = 2.0 * math.pi * 50.0
    t = C.tables(doc(2.0), {"numbers": marked})
    power, eff = t["shaft"]
    assert (power["key"], eff["key"]) == ("power_shaft_W", "efficiency_pct") and t["two_d"]["end_factor"] == 0.98
    assert power["value"] == pytest.approx(2.0 * w - 30.0) and power["ref"] == 610.0
    assert eff["value"] == pytest.approx(100.0 * (2.0 * w - 30.0) / (2.0 * w + 40.0)) and eff["ref"] == 90.0
    assert power["diff"] is None and eff["diff"] is None                                                                     # the 2-D torque holds the drag on the strips, this one does not
    assert power["notes"] == ["shaft_side", "ref_end_factor"]
    power, eff = C.tables(doc(2.0, "generator"), {"numbers": marked})["shaft"]                                                # what goes in at the shaft, what comes out
    assert power["value"] == pytest.approx(2.0 * w + 30.0) and eff["value"] == pytest.approx(100.0 * (2.0 * w - 40.0) / (2.0 * w + 30.0))
    power, eff = C.tables(doc(2.0), {"numbers": {**marked, "coil_temp_C": 20.0}})["shaft"]                                    # copper of another temperature: no efficiency beside it
    assert power["ref"] == 610.0 and eff["ref"] is None and eff["notes"] == ["shaft_side", "ref_other_temp"]
    power, eff = C.tables(doc(2.0), {"numbers": {k: v for k, v in marked.items() if k != "P_shaft_drag_W"}})["shaft"]         # a result of the older rule counts the losses elsewhere
    assert power["ref"] is None and eff["ref"] is None and power["value"] is not None
    assert C.tables(doc(2.0, loss_shaft_W=None), {"numbers": marked})["shaft"] == []                                          # a loss missing: neither of them


def test_what_eddy_currents_take_from_the_rotor_goes_off_the_shaft():
    """A run that knows it takes off that, not all of their loss, in the motor and in the generator, and may then be compared with 2-D, whose torque holds the same drag.  Nothing and less
    than nothing are answers, too."""
    lost = {"loss_copper_dc_W": 30.0, "loss_copper_ac_W": 10.0, "loss_iron_stator_W": 20.0, "loss_iron_rotor_W": 5.0, "loss_magnet_W": 4.0, "loss_shaft_W": 1.0}
    marked, w = {"P_mech_W": 610.0, "efficiency": 0.9, "P_shaft_drag_W": 28.0, "coil_temp_C": 100.0}, 2.0 * math.pi * 50.0
    for mode, sign in (("motor", 1.0), ("generator", -1.0)):
        for taken in ({"loss_copper_ac_W": 6.0, "loss_magnet_W": 1.5, "loss_shaft_W": -0.5}, {"loss_copper_ac_W": 0.0}):
            brakes = 25.0 + (7.0 if len(taken) > 1 else 5.0)                                                              # W, with that of the iron
            t = C.tables({"numbers": {k: {"value": v} for k, v in {**lost, "torque_mean_Nm": 2.0}.items()}, "states": [{}], "inputs": {"rpm": 3000.0, "coil_temp_c": 100.0, "mode": mode},
                          "solver": {**SOUND, "taken_from_the_rotor_W": taken}}, {"numbers": marked})
            power, eff = t["shaft"]
            assert power["value"] == pytest.approx(2.0 * w - sign * brakes) and power["notes"] == eff["notes"] == ["shaft_side_eddies"]
            into, out = (power["value"] + 70.0, power["value"]) if sign > 0 else (power["value"], power["value"] - 70.0)
            assert eff["value"] == pytest.approx(100.0 * out / into) and eff["diff"] == pytest.approx(eff["value"] - 90.0)
            assert power["diff"] == pytest.approx(100.0 * (power["value"] / 610.0 - 1.0)) and t["total"]["value"] == 70.0


def test_a_closed_delta_has_a_loss_more():
    """The current round the triangle: a row of its own behind the copper losses, and without it no total."""
    every = {k: {"value": 1.0} for k, _ in C.LOSSES}
    two_d = {"numbers": {"P_cu_circulating_W": 0.5, "P_cu_dc_W": 4.0, "P_stranded_W": 6.0}}
    t = C.tables({"numbers": every, "states": [{}], "inputs": {"star_delta": "delta"}, "solver": SOUND}, two_d)
    assert [r["key"] for r in t["losses"]][:3] == ["loss_copper_dc_W", "loss_copper_ac_W", "loss_copper_circulating_W"] and len(t["losses"]) == 7
    assert t["total"]["value"] is None and t["losses"][2]["value"] is None and [t["losses"][k]["ref"] for k in (0, 1, 2)] == [4.0, 1.5, 0.5]        # 2-D: the sum of all three, less the two that are known
    t = C.tables({"numbers": {**every, "loss_copper_circulating_W": {"value": 2.0}}, "states": [{}], "inputs": {"star_delta": "delta"}, "solver": SOUND}, two_d)
    assert t["total"]["value"] == 8.0
    t = C.tables({"numbers": every, "states": [{}], "inputs": {"star_delta": "star"}, "solver": {**SOUND, "copper_beyond_dc_in_end_turns_W": 0.4}}, TWO_D)
    assert len(t["losses"]) == 6 and t["total"]["value"] == 6.0 and t["losses"][1]["notes"] == ["copper_ac_parts"]


def test_the_winding_has_the_resistivity_of_its_own_conductor():
    """Copper: to the last digit what the 2-D solver takes.  Another conductor: its card, also one that came with the request."""
    from motor_ai_sim.field3d.engine import winding_resistivity
    from motor_ai_sim.material_context import get_request_materials, set_request_materials
    from motor_ai_sim.simulation.field_ops import ALPHA_CU, RHO_CU_20
    before = get_request_materials()
    try:
        set_request_materials({"assignment": {"slot": "copper"}, "materials": {}})
        assert [winding_resistivity(t) for t in (20.0, 87.5)] == [RHO_CU_20 * (1.0 + ALPHA_CU * (t - 20.0)) for t in (20.0, 87.5)]
        set_request_materials({"assignment": {"slot": "Light wire"}, "materials": {"Light wire": {"category": "conductor", "sigma": 35.0e6, "thermal_alpha": 0.004}}})
        assert winding_resistivity(20.0) == pytest.approx(1.0 / 35.0e6) and winding_resistivity(120.0) == pytest.approx(1.4 / 35.0e6)
    finally:
        set_request_materials(before)


def test_a_magnet_that_does_not_conduct_is_left_so():
    """A zero on the card is a zero.  Only a card without the value is helped out: a ferrite with nothing, a rare-earth magnet with what the 2-D solver takes."""
    from motor_ai_sim.field3d.engine import magnet_conductivity
    from motor_ai_sim.material_context import get_request_materials, set_request_materials
    from motor_ai_sim.simulation.fem_solver_2d import SIGMA_NDFEB
    mine = {"sintered": {"Br": 1.3, "sigma": 6.25e5}, "coated grains": {"Br": 1.3, "sigma": 0.0}, "no word": {"Br": 1.3}, "ceramic": {"Br": 0.38, "sigma": 1e-4}, "ceramic, no word": {"Br": 0.38}}
    want = {"sintered": (6.25e5, True), "coated grains": (0.0, True), "no word": (SIGMA_NDFEB, False), "ceramic": (1e-4, True), "ceramic, no word": (0.0, False), "Ferrite_F45": (100.0, True)}
    before = get_request_materials()
    try:
        got = {}
        for name in want:
            set_request_materials({"assignment": {"magnet": name}, "materials": {k: {"category": "magnet", "mu_rec": 1.05, **v} for k, v in mine.items()}})
            got[name] = magnet_conductivity()
        assert got == want
    finally:
        set_request_materials(before)


def test_the_conductivity_of_a_shaft_comes_from_its_card_at_its_temperature():
    """The rule of the 2-D solver; only an insulator, and a card that says zero, carry nothing here."""
    from motor_ai_sim.field3d.engine import conductivity_of, shaft_conductivity
    from motor_ai_sim.material_context import get_request_materials, set_request_materials
    from motor_ai_sim.simulation.fem_solver_2d import SIGMA_SHAFT
    mine = {"hub": {"category": "conductor", "sigma": 3.0e7, "thermal_alpha": 0.004}, "tube": {"category": "steel", "sigma": 0.0}, "no word": {"category": "steel"}, "fibre": {"category": "insulator"}}
    want = {"hub": (3.0e7 / 1.4, True), "tube": (0.0, True), "no word": (SIGMA_SHAFT, False), "fibre": (0.0, True), "of no library": (SIGMA_SHAFT, False)}
    before = get_request_materials()
    try:
        for name, (sigma, said) in want.items():
            set_request_materials({"assignment": {"shaft": name, "sleeve": "no word"}, "materials": mine})
            got = shaft_conductivity(120.0)
            assert got == (pytest.approx(sigma), said), name
        assert conductivity_of("sleeve", 120.0, 0.0) == (0.0, False)
        set_request_materials({"assignment": {"shaft": "Aluminium_6061"}, "materials": {}})
        cold, hot = shaft_conductivity(20.0), shaft_conductivity(120.0)
        assert cold[1] and hot[1] and 0.6 < hot[0] / cold[0] < 0.8 and 2.0e7 < cold[0] < 3.0e7
    finally:
        set_request_materials(before)


def test_the_loss_of_the_shaft_says_what_it_was_calculated_with(card):
    """With every part there is a total; the shaft's row names the conductivity it stands on, and a loss of nothing needs no words."""
    from motor_ai_sim.field3d.compare import LOSSES
    run = {"numbers": {k: {"value": 2.0} for k, _p in LOSSES}, "states": [{}], "solver": {**SOUND, "shaft_conductivity_S_m": 1.8e7, "shaft_conductivity_of_the_card": True}}
    t = C.tables(run, {"missing": "no_run"})
    assert t["total"]["value"] == pytest.approx(2.0 * len(LOSSES)) and "not_complete" not in t["total"]["notes"]
    assert [r["key"] for r in t["losses"] if "shaft_currents" in r["notes"]] == ["loss_shaft_W"]
    run["numbers"]["loss_shaft_W"] = {"value": 0.0}
    assert not any("shaft_currents" in r["notes"] for r in C.tables(run, {"missing": "no_run"})["losses"])


def test_the_permanent_loss_of_the_magnets_stands_beside_that_of_the_2d_run(card):
    """Per cent of the remanence, mean over the volume: the number the limit of 2 % is read against.  A 2-D run without it has no number, never a zero."""
    from motor_ai_sim import duty_results
    from motor_ai_sim.routes import family
    pt = {**PT, "connection": "2S", "star_delta": "star", "materials": {"magnet": "M1"}}
    summary = family.config_doc("D", "C")["duties"][0]["summary"]
    summary["demag"] = {"loss_pct": 0.91, "bh_loss_pct": 1.11, "br_corner": {"br_pct": 0.0}}
    run = {"numbers": {"magnet_lost_pct": {"value": 1.05}}, "states": [{}]}
    row = {r["key"]: r for r in C.tables(run, C.stored_2d(pt, "aa", CARD_GEO))["main"]}["magnet_lost_pct"]
    assert (row["value"], row["ref"], row["diff"], row["diff_unit"], row["notes"]) == (1.05, 0.91, pytest.approx(0.14), "%", ["lost"])
    assert duty_results.compact_em_run({"summary": summary})["numbers"]["magnet_lost_pct"] == 0.91
    assert "magnet_lost_pct" not in duty_results.compact_em_run({"summary": {"T_em_avg_Nm": 1.0, "demag": None}})["numbers"]
    none = {r["key"]: r for r in C.tables({"numbers": {}, "states": [{}]}, {"missing": "no_run"})["main"]}["magnet_lost_pct"]
    assert none["value"] is None and none["ref"] is None


def test_the_2d_result_must_be_of_the_same_motor_and_the_same_point(monkeypatch):
    from motor_ai_sim import duty_results
    numbers = {"I_phase_rms_A": 10.0, "gamma_deg": 5.0, "rpm": 3000.0, "magnet_temp_used_c": 80.0, "daxis_deg": 12.5}
    row = {"numbers": numbers, "computed_at": "x", "geometry_fingerprint_v2": "aa"}
    monkeypatch.setattr(duty_results, "get", lambda d, c: {"rated": {"em_run": row}})
    assert C.stored_2d(PT, "aa")["daxis_deg"] == 12.5 and C.stored_2d(PT, "aa")["checked"] is True
    assert C.stored_2d(PT, None)["checked"] is False
    assert C.stored_2d(PT, "bb") == {"missing": "other_motor"}
    for k, v in (("current_A_rms", 11), ("gamma_deg", 6), ("rpm", 3100), ("magnet_temp_c", 90)):
        assert C.stored_2d({**PT, k: v}, "aa") == {"missing": "other_point", "daxis_deg": 12.5}, k      # the d axis belongs to the motor
        assert C.stored_2d({**PT, k: v}, None) == {"missing": "other_point"}, k
    assert C.stored_2d({**PT, "duty": "peak"}, "aa") == {"missing": "no_run"} and C.stored_2d({**PT, "die": ""}, "aa") == {"missing": "no_duty"}


def test_a_2d_run_with_two_unequal_winding_sets_is_not_the_same_point(monkeypatch):
    """Current, angle and speed are the same, and still one set carried less than the other or was switched off: a 3-D run feeds both alike."""
    from motor_ai_sim import duty_results
    row = {"numbers": {"I_phase_rms_A": 10.0, "gamma_deg": 5.0, "rpm": 3000.0, "magnet_temp_used_c": 80.0, "daxis_deg": 12.5}, "computed_at": "x", "geometry_fingerprint_v2": "aa"}
    monkeypatch.setattr(duty_results, "get", lambda d, c: {"rated": {"em_run": row}})
    assert "missing" not in C.stored_2d(PT, "aa")
    row["numbers"]["copper_heat_uniform_factor"] = 1.2
    assert C.stored_2d(PT, "aa") == {"missing": "unequal_sets", "daxis_deg": 12.5}               # the axis is that of the motor


def test_the_result_of_a_card_with_two_unequal_winding_sets_is_not_the_same_point(card):
    from motor_ai_sim.routes import family
    pt = {**PT, "connection": "2S", "star_delta": "star", "materials": {"magnet": "M1"}}
    summary = family.config_doc("D", "C")["duties"][0]["summary"]
    for six, want in (({"degraded": False}, None), ({"degraded": True, "open_set": 2}, "unequal_sets")):
        summary["six_phase"] = six
        assert C.stored_2d(pt, "aa", CARD_GEO).get("missing") == want


def test_a_2d_result_with_another_curve_of_the_current_is_not_the_same_point(card, monkeypatch):
    """A generator on a rectifier is stored with the recorded curve of its current.  Its rms value, angle and speed are those of the 3-D run and its torque is not:
    no comparison, and the page says why.  The run with a sine that is kept beside it is of the same point."""
    from motor_ai_sim import duty_results
    from motor_ai_sim.routes import family
    pt = {**PT, "connection": "2S", "star_delta": "star", "materials": {"magnet": "M1"}}
    row = {"numbers": {"I_phase_rms_A": 10.0, "gamma_deg": 5.0, "rpm": 3000.0, "magnet_temp_used_c": 80.0, "daxis_deg": 12.5}, "computed_at": "x", "geometry_fingerprint_v2": "aa"}
    monkeypatch.setattr(duty_results, "get", lambda d, c: {"rated": {"em_run": row}} if row else {})
    duty = family.config_doc("D", "C")["duties"][0]
    for drive in ("custom_current", "inverter"):
        row["text"], duty["summary"]["drive"] = {"drive": drive}, drive
        assert C.stored_2d(pt, "aa", CARD_GEO) == {"missing": "other_drive", "daxis_deg": 12.5}, drive
    duty["runs"] = {"current": {"summary": {**CARD["num"], "T_em_avg_Nm": 0.6}, "result": {"recorded_at": "2026-12-01T00:00:00"}}}
    got = C.stored_2d(pt, "aa", CARD_GEO)
    assert (got["source"], got["numbers"]["T_em_avg_Nm"], got["computed_at"]) == ("card", 0.6, "2026-12-01T00:00:00")
    row["text"] = {"drive": "current"}
    assert C.stored_2d(pt, "aa", CARD_GEO)["source"] == "run"


CARD_GEO = {"stator_outer_radius": 0.02, "air_gap": 0.0003, "num_poles": 14}
CARD = {"num": {"I_phase_rms_A": 10.0, "gamma_deg": 5.0, "rpm": 3000.0, "magnet_temp_used_c": 80.0, "coil_temp_C": 150.0, "R_phase_ohm": 0.01, "P_stranded_W": 3.5, "T_em_avg_Nm": 0.5, "connection": "2S", "ok": True}}


@pytest.fixture
def card(monkeypatch):
    """A catalogue motor with one point, no filed 2-D run."""
    from motor_ai_sim import duty_results
    from motor_ai_sim.routes import family
    duty = {"name": "rated", "summary": dict(CARD["num"]), "result": {"recorded_at": "2026-11-25T03:44:18"}, "star_delta": "star"}
    doc, state = {"duties": [duty], "geometry_overrides": {"air_gap": 0.0003, "hub_width": None}, "materials": {"magnet": "M1"}}, {"stale": False}
    monkeypatch.setattr(duty_results, "get", lambda d, c: {})
    monkeypatch.setattr(family, "config_doc", lambda d, c: doc if (d, c) == ("D", "C") else None)
    monkeypatch.setattr(family, "_die_doc_for_sig", lambda d: {"geometry": {**CARD_GEO, "air_gap": 0.0005}})
    monkeypatch.setattr(family, "stored_build_stale", lambda a, b, n: state["stale"])
    return state


def test_a_catalogue_motor_brings_its_own_2d_result(card):
    pt = {**PT, "connection": "2S", "star_delta": "star", "materials": {"magnet": "M1"}}
    got = C.stored_2d(pt, "aa", CARD_GEO)
    assert (got["source"], got["checked"], got["computed_at"]) == ("card", True, "2026-11-25T03:44:18") and "ok" not in got["numbers"] and "connection" not in got["numbers"]
    assert C.stored_2d(pt, "aa", None)["checked"] is False and "magnet_lost_pct" not in got["numbers"]
    assert C.stored_2d({**pt, "rpm": 3100}, "aa", CARD_GEO) == {"missing": "other_point"} and C.stored_2d({**pt, "duty": "peak"}, "aa", CARD_GEO) == {"missing": "no_run"}
    for other in ({"connection": "4P"}, {"star_delta": "delta"}, {"materials": {"magnet": "M2"}}, {"own_cards": "x"}):
        want = {"connection": {"key": "connection", "from": "2S", "to": "4P"}, "star_delta": {"key": "star_delta", "from": "star", "to": "delta"},
                "materials": {"key": "material", "part": "magnet", "from": "M1", "to": "M2"}, "own_cards": {"key": "own_cards", "from": None, "to": None}}[next(iter(other))]
        got = C.stored_2d({**pt, **other}, "aa", CARD_GEO)
        assert got == {"missing": "other_motor", "differs": [{**want, "unit": ""}]}, other
        assert C.tables({"numbers": {}}, got)["two_d"] == got                                           # and the page gets the names
    assert C.stored_2d(pt, "aa", {**CARD_GEO, "air_gap": 0.0005}) == {
        "missing": "other_motor", "differs": [{"key": "geometry", "part": "air_gap", "from": 0.0003, "to": 0.0005, "unit": ""}]}
    both = C.stored_2d(pt, "aa", {**CARD_GEO, "air_gap": 0.0005, "stator_outer_radius": 0.021})["differs"]
    assert [d["part"] for d in both] == ["air_gap"]                                                      # a radius that follows from others is left out ...
    only = C.stored_2d(pt, "aa", {**CARD_GEO, "stator_outer_radius": 0.021})["differs"]
    assert [d["part"] for d in only] == ["stator_outer_radius"]                                          # ... unless it is all there is
    card["stale"] = True
    assert C.stored_2d(pt, "aa", CARD_GEO) == {"missing": "other_motor"}                                # the card was changed after its result
    card["stale"] = None
    assert C.stored_2d(pt, "aa", CARD_GEO)["checked"] is False


def test_copper_losses_of_two_temperatures_are_not_compared(card):
    every = {k: {"value": 2.0} for k, _ in C.LOSSES}
    two_d = C.stored_2d(PT, "aa", CARD_GEO)
    for temp, dc, ac, notes in ((150, 3.0, 0.5, []), (120, None, None, ["ref_other_temp"]), (None, 3.0, 0.5, [])):
        rows = {r["key"]: r for r in C.tables({"numbers": every, "states": [{}], "inputs": {**PT, "coil_temp_c": temp}}, two_d)["losses"]}
        assert (rows["loss_copper_dc_W"]["ref"], rows["loss_copper_ac_W"]["ref"], rows["loss_copper_dc_W"]["notes"]) == (dc if dc is None else pytest.approx(dc), ac if ac is None else pytest.approx(ac), notes), temp
        assert rows["loss_magnet_W"]["notes"] == []


def test_the_copper_loss_of_a_stored_delta_is_that_of_its_windings():
    """The stored result has the current of the leads, that of a winding and the resistance of a winding."""
    n = {"I_phase_rms_A": 30.0, "I_winding_rms_A": 17.32, "R_phase_ohm": 0.01, "P_stranded_W": 11.0, "P_cu_circulating_W": 0.5}
    dc, ac = (dict(C.LOSSES)[k](n) for k in ("loss_copper_dc_W", "loss_copper_ac_W"))
    assert dc == pytest.approx(9.0, abs=0.01) and ac == pytest.approx(1.5, abs=0.01)
    assert dict(C.LOSSES)["loss_copper_dc_W"]({"I_phase_rms_A": 10.0, "R_phase_ohm": 0.01}) == pytest.approx(3.0)                 # an older result names one current


def test_a_magnet_without_a_typed_temperature_stands_at_the_one_of_its_card():
    n = {"I_phase_rms_A": 10.0, "gamma_deg": 5.0, "rpm": 3000.0, "magnet_card_temp_c": 150.0}
    untyped = {k: v for k, v in PT.items() if k != "magnet_temp_c"}
    assert C.same_point(untyped, {**n, "magnet_temp_used_c": 150.0}) and not C.same_point(untyped, {**n, "magnet_temp_used_c": 88.0}) and C.same_point(untyped, n)


def test_a_generator_is_solved_half_a_turn_further_as_in_2d():
    assert E.solved_gamma({"gamma_deg": 20, "mode": "motor"}) == 20 and E.solved_gamma({"gamma_deg": 20}) == 20 and E.solved_gamma({"gamma_deg": 20, "mode": "generator"}) == 200
    n = {"I_phase_rms_A": 10.0, "rpm": 3000.0}
    for mode, theirs, same in (("motor", 5, True), ("motor", 185, False), ("generator", 5, True), ("generator", 185, True), ("generator", -175, True), ("generator", 95, False)):
        assert C.same_point({**PT, "mode": mode}, {**n, "gamma_deg": theirs}) is same, (mode, theirs)


# ── the solving process ──

FAKE = """
import json, sys, time
from pathlib import Path
import numpy as np
from motor_ai_sim.field3d.run_format import RunWriter, write_json
folder, mode = Path(sys.argv[2]), sys.argv[1]
spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
write_json(folder / "progress.json", {"stage": "solve", "fraction": 0.4, "text": "x", "elapsed_s": 1})
if mode == "crash": raise SystemExit("native library died")
if mode == "killed": import os; os.kill(os.getpid(), 9)
if mode == "refuse": write_json(folder / "error.json", {"type": "ValueError", "text": "the slot is empty"}); raise SystemExit(1)
if mode == "hang":
    while True: time.sleep(0.1)
if spec.get("only"):
    w = RunWriter(folder, {**spec["head"], "inputs": spec["inputs"], "geometry": spec["geometry"], "settings": spec["settings"], "only": spec["only"]})
    w.mesh_prism([[0, 1e-3, 0], [0, 0, 1e-3]], [[0], [1], [2]], [0, 1e-3], [[1]], [{"id": 1, "name": "stator_core", "kind": "stator"}], {}, unknowns=9)
    w.finish(); raise SystemExit(0)
if mode == "slow": time.sleep(1.2)
if mode == "winding":
    time.sleep(1.0)
    from motor_ai_sim.config import get_config
    spec["settings"]["seen"] = str(dict((get_config() or {}).get("winding") or {}).get("layout") or "")
w = RunWriter(folder, {**spec["head"], "inputs": spec["inputs"], "geometry": spec["geometry"], "settings": spec["settings"], "library": {"version": 1, "files": {}, "cards": []}})
w.mesh_prism([[0, 1e-3, 0], [0, 0, 1e-3]], [[0], [1], [2]], [0, 1e-3], [[1]], [{"id": 1, "name": "stator_core", "kind": "stator"}], {}, unknowns=9)
for j in range(spec["settings"]["n_angles"] if spec["head"].get("solve_type") == "period" else 1):
    w.state(1.0 * j, **({"B": np.ones((3, 1))} if j == 0 else {}))
w.finish()
"""
SPEC = {"head": {"solve_type": "static", "preset": "quick"}, "inputs": {}, "geometry": {}, "settings": {}}


@pytest.fixture
def fake(tmp_path):
    f = tmp_path / "fake_solver.py"
    f.write_text(FAKE, encoding="utf-8")
    return lambda mode: [sys.executable, str(f), mode]


def go(folder, command, cancelled=lambda: False, seen=None, **lim):
    return R.run(folder, SPEC, (seen if seen is not None else []).append, cancelled, limits=lim, poll_s=0.05, command=command)


def test_a_finished_process_leaves_a_run_with_its_time_and_memory(tmp_path, fake):
    seen = []
    go(tmp_path / "r", fake("slow"), seen=seen)
    d = Run.open(tmp_path / "r").doc
    assert d["solver"]["wall_s"] > 1 and d["solver"]["peak_gb"] > 0 and seen and seen[0]["fraction"] == 0.4
    assert sorted(p.name for p in (tmp_path / "r").iterdir()) == ["mesh.npz", "run.json", "state_000.npz"] and not (tmp_path / "r.part").exists()


@pytest.mark.parametrize("mode,text", [("crash", "native library died"), ("refuse", "the slot is empty")])
def test_a_process_that_dies_says_why_and_leaves_nothing(tmp_path, fake, mode, text):
    with pytest.raises(R.RunFailed, match=text):
        go(tmp_path / "r", fake(mode))
    assert not (tmp_path / "r").exists() and not (tmp_path / "r.part").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="no signals there")
def test_a_process_the_system_ended_for_its_memory_says_so(tmp_path, fake):
    with pytest.raises(R.RunFailed, match="memory of the server ran out"):
        go(tmp_path / "r", fake("killed"))
    assert not (tmp_path / "r").exists() and not (tmp_path / "r.part").exists()


def test_cancel_ends_a_process_that_does_not_listen(tmp_path, fake, monkeypatch):
    monkeypatch.setattr(R, "GRACE_S", 0.3)
    t0 = time.monotonic()
    with pytest.raises(R.RunCancelled):
        go(tmp_path / "r", fake("hang"), cancelled=lambda: time.monotonic() - t0 > 0.5)
    assert time.monotonic() - t0 < 15 and not (tmp_path / "r.part").exists()


@pytest.mark.parametrize("lim,text", [({"memory_gb": 0.001}, "memory"), ({"hours": 0.0001}, "longer")])
def test_the_limits_end_a_process(tmp_path, fake, lim, text):
    with pytest.raises(R.RunFailed, match=text):
        go(tmp_path / "r", fake("hang"), **lim)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="only the Linux kernel limits a process from inside")
@pytest.mark.parametrize("kind, threads, limit", [("static", "4", "1.25"), ("period", "1", "1.25"), ("period", "4", "0.5")])
def test_a_process_that_asks_for_too_much_is_refused_before_the_watcher_looks(tmp_path, monkeypatch, kind, threads, limit):
    """The real solving process with a field that asks for 1.5 GB in one go: the kernel refuses it, the run says so in words and leaves nothing behind.  Every process
    has its share of the 2.5 GB of the run: a half with the mesher beside it, a fifth with four side by side."""
    (tmp_path / "greedy").mkdir()
    (tmp_path / "greedy" / "sitecustomize.py").write_text(
        "import motor_ai_sim.field3d.engine as e\ndef solve(spec, out, progress, cancelled):\n    bytearray(int(1.5e9))\ne.solve = solve\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(tmp_path / "greedy"), os.environ.get("PYTHONPATH", "")]))
    monkeypatch.setenv("MOTRES_FIELD3D_THREADS", threads)
    monkeypatch.setenv("MOTRES_FIELD3D_MAX_GB", "2.5")
    monkeypatch.delenv("MOTRES_FIELD3D_MAX_PROCESS_GB", raising=False)
    spec = {**SPEC, "head": {**SPEC["head"], "solve_type": kind}, "settings": {"solve_type": kind}, "inputs": {"daxis_deg": 0.0}, "materials": {}}
    with pytest.raises(R.RunFailed, match="asked for more memory than the %s GB" % limit):
        R.run(tmp_path / "r", spec, lambda p: None, lambda: False, poll_s=0.05)
    assert not (tmp_path / "r").exists() and not (tmp_path / "r.part").exists()


# ── the store ──

@pytest.fixture
def folder(tmp_path, monkeypatch):
    from motor_ai_sim.routes import static3d
    monkeypatch.setattr(static3d, "_CACHE_DIR", tmp_path / "cache", raising=False)
    (tmp_path / "cache" / "runs").mkdir(parents=True)
    return tmp_path / "cache"


def rid(n):
    return "r3d-20261226T1000%02d-abcd" % n


def test_an_id_never_becomes_a_path_by_itself(folder):
    write_run(folder / "runs" / rid(1))
    assert ST.open_run(rid(1)).id == rid(1)
    for bad in ("", "..", "../runs/" + rid(1), "old-../../x", "old-a/b__c", rid(1) + "/..", "r3d-x", "m3d-x", "m3d-../runs/" + rid(1), ST.MESH + "0" * 24):
        with pytest.raises(KeyError):
            ST.open_run(bad)


def test_the_oldest_runs_go_and_the_newest_of_every_preset_stays(folder):
    for n in range(6):
        write_run(folder / "runs" / rid(n), inputs={"die": "D", "config": "C"}, preset="final" if n == 0 else "quick")
    assert ST.tidy(keep_per_motor=3) == [rid(2), rid(1)]
    assert [r.id for r in ST.of_motor("D", "C")] == [rid(5), rid(4), rid(3), rid(0)]
    (folder / "runs" / (rid(9) + R.PART)).mkdir()
    assert rid(9) + R.PART not in [r.id for r in ST.all_runs()]
    ST.drop_unfinished()
    assert not (folder / "runs" / (rid(9) + R.PART)).exists()


def test_the_next_run_is_expected_to_take_as_long_as_the_whole_last_one(folder):
    p = folder / "runs" / rid(1) / "run.json"
    write_run(p.parent)
    for states, seconds in ((1, 130.0), (12, 60.0)):                                                                            # the rest of a run over many angles is not repeated by every angle
        doc = json.loads(p.read_text(encoding="utf-8"))
        doc["timing"], doc["solver"] = {"first_s": 60.0, "next_s": None, "states": states}, {**doc["solver"], "wall_s": 130.0, "peak_gb": 1.5}
        p.write_text(json.dumps(doc), encoding="utf-8")
        row, = ST.measured({"static": "prisms"})
        assert (row["engine"], row["first_s"], row["gb"]) == ("prisms", seconds, 1.5)


def test_the_runs_of_another_version_of_the_solver_say_nothing_about_its_time(folder):
    """The page expects as long as the last runs took: those of a slower solver are not among them."""
    for n, version in enumerate(("1", "2")):
        p = folder / "runs" / rid(n) / "run.json"
        write_run(p.parent)
        doc = json.loads(p.read_text(encoding="utf-8"))
        doc["timing"], doc["solver"] = {"first_s": 40.0, "next_s": None, "states": 1}, {**doc["solver"], "version": version, "wall_s": 100.0 * (n + 1), "peak_gb": 1.5}
        p.write_text(json.dumps(doc), encoding="utf-8")
    assert sorted(r["first_s"] for r in ST.measured({"static": "prisms"})) == [100.0, 200.0]
    assert [r["first_s"] for r in ST.measured({"static": "prisms"}, "2")] == [200.0]


def axis_runs(folder, *seconds):
    """Finished runs of 50 s each that measured their d axis first, in so many seconds."""
    for n, took in enumerate(seconds):
        p = folder / "runs" / rid(n) / "run.json"
        write_run(p.parent)
        doc = json.loads(p.read_text(encoding="utf-8"))
        doc["timing"], doc["solver"], doc["daxis_s"] = {"first_s": 40.0, "next_s": None, "states": 1}, {**doc["solver"], "wall_s": 50.0 + took, "peak_gb": 1.5}, took
        p.write_text(json.dumps(doc), encoding="utf-8")


def test_measuring_the_d_axis_is_learnt_apart_from_the_run_itself(folder):
    """A motor needs it once: it is no part of what its next run takes, and a new motor is told what the others needed."""
    assert ST.axis_seconds() is None
    axis_runs(folder, 20.0, 90.0, 30.0)
    assert ST.axis_seconds() == 30.0 and [r["first_s"] for r in ST.measured({"static": "prisms"})] == [50.0] * 3


# ── routes ──

def wait(run_id, headers, until=("done", "error", "cancelled")):
    for _ in range(400):
        p = client.get("/api/static3d/runs/progress", params={"run_id": run_id}, headers=headers).json()
        if p["status"] in until:
            return p
        time.sleep(0.05)
    raise AssertionError(p)


@pytest.fixture
def solver(fake, monkeypatch):
    real, mode = R.run, {"mode": "slow"}
    monkeypatch.setattr(R, "run", lambda folder, spec, p, c, **kw: real(folder, spec, p, c, poll_s=0.05, command=fake(mode["mode"]), **kw))
    monkeypatch.setattr(R, "GRACE_S", 0.3)
    return mode


BODY = {"point": {"current_A_rms": 10, "gamma_deg": 5, "rpm": 3000, "daxis_deg": 210, "magnet_temp_c": 80}, "preset": "quick",
        "geo": None, "mat": json.dumps({"assignment": {"stator_core": "20SW1200", "rotor_core": "20SW1200", "magnet": "N45SH"}, "materials": {}})}


#: the same with the rotor standing still: the one question that needs the d axis of the 2-D side
STILL = {**BODY, "settings": {**S.presets(40.0, 0.5)["quick"], "solve_type": "static"}}


def test_the_plan_of_a_motor_without_a_d_axis_counts_the_time_to_measure_it(env, folder, solver, monkeypatch):                  # noqa: F811
    from motor_ai_sim.field3d import daxis
    monkeypatch.setattr(daxis, "known", lambda *a: None)
    ask = lambda axis: client.post("/api/static3d/runs/plan", json={**STILL, "point": {**BODY["point"], "daxis_deg": axis}}, headers=env["admin"]).json()["estimate"]  # noqa: E731
    first, typed = ask(None), ask(0)
    assert first["daxis_s"] == daxis.SECONDS and first["seconds"] == typed["seconds"] + daxis.SECONDS and "daxis_s" not in typed
    axis_runs(folder, 20.0, 90.0, 30.0)
    first, typed = ask(None), ask(0)
    assert first["daxis_s"] == 30 and first["seconds"] == typed["seconds"] + 30


def test_the_plan_names_the_limits_of_the_run_it_is_for(env, folder, solver, monkeypatch):                                      # noqa: F811
    monkeypatch.setenv("MOTRES_FIELD3D_THREADS", "4")
    for body, kind in ((BODY, "period"), (STILL, "static")):
        p = client.post("/api/static3d/runs/plan", json=body, headers=env["admin"]).json()
        assert p["settings"]["solve_type"] == kind and p["limits"] == S.limits(kind)


def test_a_run_waits_for_the_3d_run_in_work_and_the_page_says_so(env, folder, solver):                                          # noqa: F811
    """One at a time on the server, whoever started it.  The page learns that it waits for another one, and nothing of whose it is."""
    from motor_ai_sim import jobs as J, workspace as WS
    inside, leave = threading.Event(), threading.Event()

    def another():
        with WS.use_workspace(WS.workspace_for_identity("other@x.com")), WS.use_caller({"id": "other@x.com", "is_admin": False}):
            with J.admit("static3d.run", run_id="theirs"):
                inside.set()
                leave.wait(30)

    t = threading.Thread(target=another, daemon=True)
    t.start()
    try:
        assert inside.wait(10)
        run_id = client.post("/api/static3d/runs", json=BODY, headers=env["admin"]).json()["run_id"]
        ask = lambda: client.get("/api/static3d/runs/progress", params={"run_id": run_id}, headers=env["admin"]).json()                 # noqa: E731
        end = time.monotonic() + 10
        while not (p := ask()).get("after_another") and time.monotonic() < end:
            time.sleep(0.02)
        assert p["status"] == "queued" and p["after_another"] is True and "theirs" not in json.dumps(p) and "other@" not in json.dumps(p)
    finally:
        leave.set()
        t.join(10)
    p = wait(run_id, env["admin"])
    assert p["status"] == "done" and not p.get("after_another")


def test_plan_start_progress_list_read_delete(env, folder, solver):                                                             # noqa: F811
    h = env["admin"]
    p = client.post("/api/static3d/runs/plan", json=BODY, headers=h)
    assert p.status_code == 200, p.text
    p = p.json()
    assert p["problems"] == [] and p["inputs"]["current_A_rms"] == 10 and set(p["presets"]) == {"quick", "final"} and p["runs"] == []
    assert p["settings"]["solve_type"] in p["capabilities"]["solve_types"] and p["estimate"]["basis"]["from"]
    r = client.post("/api/static3d/runs", json=BODY, headers=h)
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    assert client.post("/api/static3d/runs", json=BODY, headers=h).status_code == 409
    assert wait(run_id, h)["status"] == "done"
    one = client.get(f"/api/static3d/runs/{run_id}", headers=h).json()
    assert one["states"][0]["fields"] == ["B"] and one["inputs"]["current_A_rms"] == 10 and one["tables"]["total"]["value"] is None
    assert "library" not in one and json.loads((folder / "runs" / run_id / "run.json").read_text(encoding="utf-8"))["library"]["cards"] == []               # which cards it had stays in the folder
    m = client.get(f"/api/static3d/runs/{run_id}/mesh.bin", headers=h)
    assert unpack(m.content)["head"]["kind"] == "prism"
    assert client.get(f"/api/static3d/runs/{run_id}/mesh.bin", headers={**h, "If-None-Match": m.headers["etag"]}).status_code == 304
    assert client.get(f"/api/static3d/runs/{run_id}/field.bin", params={"field": "B"}, headers=h).status_code == 200
    assert client.get(f"/api/static3d/runs/{run_id}/field.bin", params={"field": "J"}, headers=h).status_code == 404
    assert client.get(f"/api/static3d/runs/{run_id}/coil.bin", headers=h).status_code == 404
    same = client.post("/api/static3d/runs/plan", json=BODY, headers=h).json()["runs"]
    assert [(x["run_id"], x["changes"]) for x in same] == [(run_id, [])]
    other = client.post("/api/static3d/runs/plan", json={**BODY, "point": {**BODY["point"], "current_A_rms": 11}}, headers=h).json()["runs"]
    assert [c["key"] for c in other[0]["changes"]] == ["current_A_rms"]
    assert client.delete(f"/api/static3d/runs/{run_id}", headers=h).status_code == 200
    assert client.get(f"/api/static3d/runs/{run_id}", headers=h).status_code == 404


def test_a_mesh_without_a_run_is_made_once_and_stands_in_no_list(env, folder, solver, monkeypatch):                              # noqa: F811
    """What the page shows under "Mesh": the mesh a run would solve on.  It needs no point of operation, and both presets have the same one."""
    h, made, real = env["admin"], [], R.run
    monkeypatch.setattr(R, "run", lambda folder, spec, p, c, **kw: (made.append(folder.name), real(folder, spec, p, c, **kw))[1])
    r = client.post("/api/static3d/runs/mesh", json={**BODY, "point": {}}, headers=h)
    assert r.status_code == 200, r.text
    one = r.json()
    assert one["run_id"] == made[0] and one["only"] == "mesh" and one["states"] == [] and one["mesh"]["cells"] == 1 and one["link"] is None
    assert unpack(client.get(f"/api/static3d/runs/{one['run_id']}/mesh.bin", headers=h).content)["head"]["kind"] == "prism"
    assert client.get(f"/api/static3d/runs/{one['run_id']}/field.bin", params={"field": "B"}, headers=h).status_code == 404
    assert client.post("/api/static3d/runs/mesh", json={**BODY, "preset": "final"}, headers=h).json()["run_id"] == one["run_id"] and len(made) == 1
    p = client.post("/api/static3d/runs/plan", json=BODY, headers=h).json()
    assert p["runs"] == [] and client.get("/api/static3d/runs", headers=h).json()["runs"] == []
    finer = client.post("/api/static3d/runs/mesh", json={**BODY, "settings": {**p["settings"], "h_solid_mm": 0.9}}, headers=h).json()
    assert finer["run_id"] != one["run_id"] and made == [one["run_id"], finer["run_id"]]
    bad = client.post("/api/static3d/runs/mesh", json={**BODY, "settings": {**p["settings"], "h_solid_mm": 0}}, headers=h)
    assert bad.status_code == 422 and [q["field"] for q in bad.json()["detail"]["problems"]] == ["h_solid_mm"] and len(made) == 2
    solver["mode"] = "refuse"
    lost = client.post("/api/static3d/runs/mesh", json={**BODY, "settings": {**p["settings"], "h_solid_mm": 0.8}}, headers=h)
    assert lost.status_code == 422 and lost.json()["detail"]["problems"][0]["text"] == lost.json()["detail"]["error"] and "the slot is empty" in lost.text
    assert client.delete(f"/api/static3d/runs/{one['run_id']}", headers=h).status_code == 200 and client.get(f"/api/static3d/runs/{one['run_id']}", headers=h).status_code == 404


def test_only_the_last_meshes_stay_and_nothing_that_was_cut_off(folder):
    name = lambda n: ST.MESH + "%024x" % n                                                                                       # noqa: E731
    for n in range(4):
        write_run(folder / "meshes" / name(n))
        os.utime(folder / "meshes" / name(n), (1000.0 + n, 1000.0 + n))
    (folder / "meshes" / (name(9) + ".part")).mkdir()
    ST.tidy_meshes(2)
    assert sorted(d.name for d in (folder / "meshes").iterdir()) == [name(2), name(3)] and ST.open_run(name(3)).id == name(3) and ST.all_runs() == []


def test_a_run_solves_the_motor_it_was_asked_for(env, folder, solver, monkeypatch):                                             # noqa: F811
    """Somebody types another winding while the run waits for its turn: the solver still gets the motor file of the moment of the request, and leaves no copy behind."""
    import os
    import shutil
    from pathlib import Path

    import yaml
    from motor_ai_sim import config
    from motor_ai_sim.simulation.geometry_2d import build_winding_layout
    h, seen, real = env["admin"], [], I.motor_file
    if not os.environ.get("WORKSPACES_ROOT"):                                                   # one account: its file is a throwaway copy of the test
        shutil.copy(config.config_path(), tmp := Path(folder).parent / "motor_config.yaml")
        monkeypatch.setattr(config, "DEFAULT_CONFIG_PATH", tmp)
    monkeypatch.setattr(I, "motor_file", lambda: (seen.append(Path(str(config.config_path()))), real())[1])
    solver["mode"] = "winding"
    first = client.post("/api/static3d/runs", json=BODY, headers=h)
    assert first.status_code == 202, first.text
    assert wait(first.json()["run_id"], h)["status"] == "done" and ST.open_run(first.json()["run_id"]).doc["settings"]["seen"] == ""
    live = seen[-1]
    doc = yaml.safe_load(live.read_text(encoding="utf-8"))

    def typed(text):
        doc["winding"]["layout"] = text
        live.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")

    g = doc["geometry"]
    text = "|".join(p if s > 0 else p.lower() for p, s in build_winding_layout(int(g["num_slots"]), int(g["num_poles"]) // 2))
    typed(text)
    r = client.post("/api/static3d/runs", json=BODY, headers=h)
    assert r.status_code == 202, r.text
    typed(text.swapcase())                                                                      # the solver has not read its motor yet
    run_id = r.json()["run_id"]
    assert wait(run_id, h)["status"] == "done"
    run = ST.open_run(run_id)
    assert run.doc["settings"]["seen"] == text == run.doc["inputs"]["layout"]
    assert sorted(p.name for p in run.folder.iterdir()) == ["mesh.npz", "run.json", "state_000.npz"]
    listed = client.post("/api/static3d/runs/plan", json=BODY, headers=h).json()["runs"]
    assert {x["run_id"]: [c["key"] for c in x["changes"]] for x in listed}[run_id] == ["layout"]   # and the page says that the motor is another one by now


def test_a_motor_that_changes_while_its_run_is_prepared_is_asked_again(monkeypatch):
    """What was checked and what is solved must be of one and the same file."""
    from fastapi import HTTPException
    from motor_ai_sim.routes import field3d as route
    texts, plans = iter(["a", "b", "b", "b"]), []
    monkeypatch.setattr(route, "_plan", lambda req, authorization: plans.append(1) or {"n": len(plans)})
    monkeypatch.setattr(I, "motor_file", lambda: next(texts))
    assert route._asked(route.PlanRequest(), None) == ({"n": 2}, "b")
    n = iter(range(100))
    monkeypatch.setattr(I, "motor_file", lambda: str(next(n)))
    with pytest.raises(HTTPException) as e:
        route._asked(route.PlanRequest(), None)
    assert e.value.status_code == 409 and "changed" in e.value.detail


def test_the_solving_process_refuses_another_winding_than_the_one_asked_for(tmp_path, monkeypatch):
    from motor_ai_sim import config
    from motor_ai_sim.field3d import child, engine
    solves = []
    monkeypatch.setattr(engine, "solve", lambda spec, out, progress, cancelled: solves.append(1))
    monkeypatch.setattr(config, "get_config", lambda: {"winding": {"layout": "A|a|c|C|B|b|a|A|C|c|b|B"}})
    spec = {"head": {"solve_type": "period"}, "inputs": {}, "override": None, "geometry": {}, "materials": {}, "settings": {}}
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    assert child.main(tmp_path) == 1 and solves == []
    assert "not the one this run was asked for" in json.loads((tmp_path / "error.json").read_text(encoding="utf-8"))["text"]


def test_cancel_and_a_failure_reach_the_page(env, folder, solver):                                                              # noqa: F811
    h = env["admin"]
    solver["mode"] = "hang"
    a = client.post("/api/static3d/runs", json=BODY, headers=h).json()["run_id"]
    wait(a, h, until=("running",))
    assert client.post(f"/api/static3d/runs/{a}/cancel", headers=h).json()["cancelled"] is True
    assert wait(a, h)["status"] == "cancelled"
    solver["mode"] = "refuse"
    b = client.post("/api/static3d/runs", json=BODY, headers=h)
    assert b.status_code == 202, b.text
    end = wait(b.json()["run_id"], h)
    assert end["status"] == "error" and end["error"] == "the slot is empty"
    assert client.get("/api/static3d/runs", headers=h).json()["runs"] == []


def test_an_unknown_d_axis_is_no_obstacle_and_a_known_one_is_taken_over(env, folder, monkeypatch):                             # noqa: F811
    from motor_ai_sim.field3d import daxis
    for ask, needed in ((STILL, True), (BODY, False)):
        body = {**ask, "point": {k: v for k, v in BODY["point"].items() if k != "daxis_deg"}}
        for there in (None, 210.0):
            monkeypatch.setattr(daxis, "known", lambda override, connection: there)
            p = client.post("/api/static3d/runs/plan", json=body, headers=env["admin"]).json()
            assert p["inputs"].get("daxis_deg") == there and not [x for x in p["problems"] if x["field"] == "daxis_deg"]
            assert p["estimate"].get("daxis_s") == (daxis.SECONDS if needed and there is None else None)                         # its time is in the expected time


def test_problems_stop_a_start(env, folder, solver):                                                                            # noqa: F811
    h = env["admin"]
    r = client.post("/api/static3d/runs", json={**BODY, "point": {"rpm": 100}}, headers=h)
    assert r.status_code == 422 and {p["field"] for p in r.json()["detail"]["problems"]} == {"current_A_rms", "gamma_deg"}
    bad = {**client.post("/api/static3d/runs/plan", json=BODY, headers=h).json()["settings"], "h_gap_mm": 0}
    p = client.post("/api/static3d/runs/plan", json={**BODY, "settings": bad}, headers=h).json()
    assert [x["field"] for x in p["problems"]] == ["h_gap_mm"] and p["estimate"] is None
    assert client.post("/api/static3d/runs/plan", json={**BODY, "geo": "{"}, headers=h).status_code == 422


def test_a_run_of_a_hidden_motor_does_not_exist_for_a_stranger(env, folder):                                                     # noqa: F811
    for n, cfg in ((1, PRIV), (2, PUB)):
        write_run(folder / "runs" / rid(n), inputs={"die": DIE, "config": cfg})
    nothing = rid(3)
    for who in ("eng", "plain"):
        for path in ("", "/mesh.bin", "/coil.bin", "/field.bin"):
            a = client.get(f"/api/static3d/runs/{rid(1)}{path}", headers=env[who])
            b = client.get(f"/api/static3d/runs/{nothing}{path}", headers=env[who])
            assert (a.status_code, a.json()) == (b.status_code, b.json()) == (404, b.json()), (who, path)
        a = client.get("/api/static3d/runs", params={"die": DIE, "config": PRIV}, headers=env[who])
        b = client.get("/api/static3d/runs", params={"die": DIE, "config": "L99"}, headers=env[who])
        assert a.status_code == b.status_code == 404 and a.text.replace(PRIV, "x") == b.text.replace("L99", "x"), (a.text, b.text)
    assert client.get(f"/api/static3d/runs/{rid(1)}", headers=env["admin"]).status_code == 200
    assert client.get(f"/api/static3d/runs/{rid(2)}/mesh.bin", headers=env["eng"]).status_code == 200


def test_only_an_administrator_starts_and_deletes(env, folder, monkeypatch):                                                     # noqa: F811
    from motor_ai_sim import auth
    monkeypatch.delenv("MOTRES_SOLVE_ADMIN_ONLY", raising=False)
    for method, path in (("POST", "/api/static3d/runs"), ("POST", "/api/static3d/runs/plan"), ("POST", "/api/static3d/runs/mesh"), ("POST", f"/api/static3d/runs/{rid(1)}/cancel"),
                         ("DELETE", f"/api/static3d/runs/{rid(1)}")):
        assert auth.required_role(method, path) == "admin", (method, path)
    assert auth.is_solve_route("POST", "/api/static3d/runs")
