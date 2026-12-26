# -*- coding: utf-8 -*-
"""Results solved before the coils came onto their own teeth (2026-12-26) never pass for results of today.

``geometry_2d.coils_tag`` marks the slot counts whose coils moved (24, 48, ...).  Pinned here, with stubs in place of the
field solve: every store that is looked up by the machine (run ledger, field picture, loss map of the Thermal tab, bench
inductances), every page that shows a stored number (Simulation, Motors tree, datasheet, test sheet, report, comparison),
an angle of the d axis typed in the older slot numbers, a resumed passport run, and the no-load flux, whose twelve rotor
positions are twelve different ones.
"""
from __future__ import annotations

import copy
import json
import math

import numpy as np
import pytest

from motor_ai_sim.simulation import geometry_2d as G
from tests.test_coils_on_their_teeth import GEO_24, _solve

TAG = G.COILS_TAG
GEO_12 = dict(GEO_24, num_seg=2, num_slots=12, num_poles=14, stator_diameter=50.0)


# ── the d axis somebody typed ────────────────────────────────────────────────────────────────────────────────────────

def _axis(given, n=24, poles=28):
    layout = G.build_winding_layout(n, poles // 2)
    got, moved = G.daxis_in_these_slots(given, n, poles, layout)
    return got, moved, G.foreign_daxis(got, n, poles, layout)


@pytest.mark.parametrize("given,now", [(45.5, 195.5), (75.5, 225.5), (60.0, 210.0), (59.9989, 209.9989)])
def test_an_angle_of_the_older_numbers_is_turned_by_exactly_the_slot_the_coils_moved(given, now):
    got, moved, foreign = _axis(given)
    assert moved and foreign is None and got == pytest.approx(now, abs=1e-9)
    assert _axis(now) == (pytest.approx(now, abs=1e-9), False, None), "turned once, never twice"


@pytest.mark.parametrize("given", [0.0, 120.0, 300.0, 330.0, 95.0, 25.0, 175.0, 245.0])
def test_an_angle_of_another_machine_is_neither_turned_nor_accepted(given):
    assert _axis(given) == (given, False, 210.0)


def test_the_angle_says_by_itself_which_numbers_it_was_measured_in():
    """On every slot / pole pair whose coils moved the older and the present axis are so far apart (108 deg and more between
    0.6 and 1.4 poles per slot, 72 at 1.6) that no angle is near both; so nothing has to be stored beside a typed angle."""
    pairs = 0
    for n in range(8, 98, 2):
        if not G.coils_tag(n) or n % 4:
            continue
        for poles in range(max(4, 2 * (3 * n // 10)), int(1.6 * n) + 1, 2):
            layout = G.build_winding_layout(n, poles // 2)
            now = G.daxis_of_layout(n, poles, layout)
            if poles == n or now is None:
                continue
            pairs += 1
            old = (now + poles / 2 * 360.0 / n) % 360.0
            assert G._far(old, now) > 2.0 * G.DAXIS_FOREIGN_DEG + 10.0, (n, poles, old, now)
            for off in (-29.9, -14.5, 0.0, 15.5, 29.9):
                got, moved = G.daxis_in_these_slots(old + off, n, poles, layout)
                assert moved and G._far(got, now + off) < 1e-5, (n, poles, off)
                assert G.foreign_daxis(got, n, poles, layout) is None
                assert not G.daxis_in_these_slots(got, n, poles, layout)[1]
    assert pairs > 200


@pytest.fixture
def no_axis_on_file(tmp_path, monkeypatch):
    from motor_ai_sim.simulation import fem_solver_2d as F
    monkeypatch.setattr(F, "_daxis_disk_path", lambda: str(tmp_path / "axes.json"))
    monkeypatch.setattr(F, "_DAXIS_CACHE", {})
    return tmp_path / "axes.json"


def test_a_foreign_angle_is_refused_on_a_machine_nobody_has_measured(no_axis_on_file):
    with pytest.raises(ValueError, match=r"does not belong to this machine.*24s machine with this winding is at 210\.0"):
        _solve(daxis_deg=120.0)


def test_imposed_current_samples_need_no_turning(no_axis_on_file):
    """Samples are given against the drive angle, which does not count slots: the older pin, today's pin and a measured axis
    are one operating point - also with a wave that is no sine."""
    wave = json.dumps([[float(a), 65.0 * math.cos(math.radians(a)) + 9.0 * math.cos(math.radians(5 * a + 40.0))]
                       for a in range(0, 360, 5)])
    kw = dict(drive="custom_current", waveform=wave)
    old, now, measured = _solve(daxis_deg=60.0, **kw), _solve(daxis_deg=210.0, **kw), _solve(**kw)
    assert old["daxis_deg"] == 210.0 and measured["daxis_source"] == "calibrated"
    assert old["T_avg_Nm"] == pytest.approx(now["T_avg_Nm"], rel=1e-9) and now["T_avg_Nm"] > 1.0
    assert measured["T_avg_Nm"] == pytest.approx(now["T_avg_Nm"], rel=0.01)
    assert np.allclose(old["psi_A_Wb"], now["psi_A_Wb"], rtol=1e-9, atol=1e-15)


# ── the no-load flux ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def probe(no_axis_on_file, monkeypatch):
    """The field solve as a known flux: 50 mWb on the d axis at 210 deg with a sixth harmonic of 2 mWb in the rotor frame."""
    from motor_ai_sim.simulation import fem_solver_2d as F
    asked = []

    def solve(**kw):
        asked.append(kw)
        steps = int(round(kw["n_steps_per_period"] * kw["n_periods"]))
        el = np.arange(steps) * 360.0 / kw["n_steps_per_period"]
        th = np.radians(el + 210.0 - 90.0)
        d = 0.050 + 0.002 * np.cos(np.radians(6 * el))
        psi = [d * np.cos(th - k * 2 * np.pi / 3) for k in range(3)]
        return {"picard_converged": True, "rotor_angle_deg": list(el / 14.0), "daxis_deg": 210.0, "psi_A_Wb": list(psi[0]),
                "psi_B_Wb": list(psi[1]), "psi_C_Wb": list(psi[2]), "inc_ldq": {"Ld_mH": 0.1, "Lq_mH": 0.2}}
    monkeypatch.setattr(F, "em_transient_eval", solve)
    return asked


def test_the_magnet_flux_is_read_in_the_axis_the_solve_used(probe, no_axis_on_file):
    """Asked with the angle of the older numbers: the solve turns it, the flux is converted with the turned one."""
    from motor_ai_sim.simulation.fem_solver_2d import noload_psi_pm
    psi, q0 = noload_psi_pm(dict(GEO_24), {"connection": "4P"}, 14, 0, 60.0, geo_override=dict(GEO_24))
    assert psi == pytest.approx(0.050, rel=1e-6) and abs(q0) < 1e-9
    (saved,) = [v for v in json.loads(no_axis_on_file.read_text()).values() if isinstance(v, list)]
    assert saved == [psi, q0], "the pair on file is the right one"
    n = len(probe)
    assert noload_psi_pm(dict(GEO_24), {"connection": "4P"}, 14, 0, 210.0, geo_override=dict(GEO_24)) == (psi, q0)
    assert len(probe) == n, "one entry for both spellings of the angle"
    # an entry filed when the probe stood at ONE position six times has another name and is not taken
    before = {k.replace("psipm_v4_", "psipm_v3_"): v for k, v in json.loads(no_axis_on_file.read_text()).items()}
    no_axis_on_file.write_text(json.dumps(before))
    noload_psi_pm(dict(GEO_24), {"connection": "4P"}, 14, 0, 210.0, geo_override=dict(GEO_24))
    assert len(probe) == n + 1


def test_the_rotor_positions_of_the_probe_are_different_ones(probe, no_axis_on_file):
    """The d-q values of a three-phase machine repeat every 60 electrical degrees: six positions a period are ONE position.
    Then the sixth harmonic (2 mWb here) stood in the result; twelve positions over 60 degrees average it out."""
    from motor_ai_sim.simulation.fem_solver_2d import noload_incremental_ldq, noload_psi_pm
    noload_psi_pm(dict(GEO_24), {}, 14, 0, 210.0, geo_override=dict(GEO_24))
    noload_incremental_ldq(dict(GEO_24), {}, 14, 210.0, geo_override=dict(GEO_24))
    assert len(probe) == 2
    for kw in probe:
        steps = int(round(kw["n_steps_per_period"] * kw["n_periods"]))
        in_the_sixth = {round(k * 360.0 / kw["n_steps_per_period"] % 60.0, 6) for k in range(steps)}
        assert steps >= 12 and len(in_the_sixth) == steps, kw["n_steps_per_period"]


def test_a_solved_probe_has_twelve_positions():
    from motor_ai_sim.simulation.fem_solver_2d import PROBE_POSITIONS
    r = _solve(I_phase_rms=0.0, gamma_deg=0.0, daxis_deg=210.0, sampling_purpose="internal_probe", **PROBE_POSITIONS)
    el = [round(a * 14.0 % 60.0, 3) % 60.0 for a in r["rotor_angle_deg"]]
    assert len(el) == 12 and len(set(el)) == 12, el


# ── the bench inductances ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def bench(tmp_path, monkeypatch):
    from motor_ai_sim.routes import simulation as S
    from motor_ai_sim.simulation import fem_solver_2d as F
    p, ipk, tag = tmp_path / ".bench_ldq.json", 2.0 * math.sqrt(2.0), [TAG]
    monkeypatch.setattr(S, "_bench_cache_path", lambda: p)
    monkeypatch.setattr(S, "_geometry_fingerprint", lambda *a, **k: "fp0")

    def solve(*, gamma_deg, **_k):
        d = gamma_deg == 90.0
        return {"daxis_deg": 210.0, "i_q_A": 0.0 if d else ipk, "i_d_A": ipk if d else 0.0, "psi_q_Wb": 1e-3 * ipk,
                "psi_d_Wb": 0.050 + 0.8e-3 * ipk, **({"coil_placement": tag[0]} if tag[0] else {})}
    monkeypatch.setattr(F, "em_transient_eval", solve)
    monkeypatch.setattr(F, "noload_psi_pm", lambda *a, **k: (0.050, 0.0))
    return S, p, tag


def test_the_bench_store_never_answers_for_the_other_coils(bench):
    S, path, tag = bench
    tag[0] = None
    S._bench_compute(dict(GEO_24), "4P")                                       # an answer filed without the mark
    old = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**old, **{k.replace("_P12", ""): v for k, v in old.items()}}), encoding="utf-8")
    assert S._bench_read("fp0", "4P", placement=TAG) is None
    assert S._bench_read("fp0", "4P")["Ld_mH"] == 0.8, "a machine whose coils never moved keeps its answer"
    tag[0] = TAG
    new = S._bench_compute(dict(GEO_24), "4P")
    assert new["coil_placement"] == TAG and S._bench_read("fp0", "4P", placement=TAG)["coil_placement"] == TAG


def test_an_entry_measured_at_one_rotor_position_does_not_answer(bench):
    S, path, _tag = bench
    S._bench_compute(dict(GEO_24), "4P")
    path.write_text(json.dumps({k.replace("_P12", ""): v for k, v in json.loads(path.read_text(encoding="utf-8")).items()}),
                    encoding="utf-8")
    assert S._bench_read("fp0", "4P", placement=TAG) is None


def test_the_sheets_take_the_probe_of_todays_coils_and_mark_an_older_one():
    from motor_ai_sim.production import motor_test_sheet as TS
    from motor_ai_sim.run_currency import bench_ldq
    old = {"name": "rated", "summary": {"bench_ldq": {"Ld_mH": 0.10, "Lq_mH": 0.20}}}
    new = {"name": "peak", "summary": {"bench_ldq": {"Ld_mH": 0.11, "Lq_mH": 0.22}, "coil_placement": TAG}}
    assert bench_ldq([old, new], 24)["duty"] == "peak" and bench_ldq([old, new], 12)["duty"] == "rated"
    assert bench_ldq([old], 24) == {"duty": "rated", "block": old["summary"]["bench_ldq"], "older_coils": True}
    assert bench_ldq([{"name": "x", "summary": {}}], 24) is None

    def row(slots, duties):
        sheet = TS.build_sheet(die="D", config="C", cfg_doc={"duties": duties, "winding": {}}, production={}, model={},
                               die_doc={"geometry": {"num_slots": slots, "num_poles": slots + slots // 6}})
        return next(r for r in sheet["rows"] if r["key"] == "inductance")
    assert "older build" in row(24, [old])["stale"]["en"] and "rated" in row(24, [old])["stale"]["en"]
    assert row(24, [old, new])["stale"] is None and row(12, [old])["stale"] is None


# ── what a run is filed under: ledger, field picture, loss map ───────────────────────────────────────────────────────

SNAP = dict(gamma_deg=8.0, I_phase_rms=46.0, mesh_size_mm=1.0, min_size_mm=0.3, outer_air_factor=1.2, n_sectors=4,
            stator_fillet_mm=0.0, gap_layers=2.0, coil_temp_c=120.0, comp_mesh={}, pole_copy=False, iron_template=True,
            geo_mesh=True, structured_gap=True, airgap_macro=False, n_steps_per_period=48, n_periods=1.0, eddy=True,
            rotor_eddy=True, demag=False, drive="current", element_order=2, mat_ov=None)


def _snap_fields(geo):
    from motor_ai_sim.routes import simulation as S
    return S._field_snap_key_fields(cfg_fingerprint=S._config_physics_fingerprint(with_request_materials=False),
                                    geo_ov=dict(geo), **SNAP)


def test_the_field_picture_of_a_moved_machine_has_the_mark_in_its_key():
    assert _snap_fields(GEO_24)["coil_placement"] == TAG
    assert "coil_placement" not in _snap_fields(GEO_12)


def test_the_run_ledger_keeps_the_older_run_apart(tmp_path, monkeypatch):
    from motor_ai_sim.routes import simulation as S
    monkeypatch.setattr(S, "_ledger_dir", lambda: tmp_path / ".run_ledger")
    S.clear_simulation_caches(reason="test")
    calls = []

    def solve(**kw):
        calls.append(kw)
        return {"time_s": [0.0, 0.5, 1.0], "T_avg_Nm": 1.2, "T_em_Nm": [1.2, 1.2, 1.2], "rpm": 1000.0, "f_elec_Hz": 100.0,
                "P_loss_total_W": [10.0] * 3, "n_frames_solved": 3, "coil_placement": TAG}
    monkeypatch.setattr("motor_ai_sim.simulation.fem_solver_2d.em_transient_eval", solve)
    monkeypatch.setattr(S, "_bench_read", lambda *a, **k: {"stubbed": True})
    monkeypatch.setattr(S, "_bench_compute", lambda *a, **k: None)
    monkeypatch.setattr(S, "_append_run_journal", lambda *a, **k: None)
    run = dict(n_steps_per_period=4, n_periods=1.0, gamma_deg=0.0, I_phase_rms=10.0, daxis_deg=0.0)                     # the motor in work: only its runs are filed
    assert S._coil_placement_tag(None) == TAG, "the motor of the default configuration has 24 slots"
    try:
        S.get_fem_transient(**run)
        assert S.get_fem_transient(**run)["ledger_hit"] is True and len(calls) == 1
        # a run filed by the code of before: no mark in its key
        with monkeypatch.context() as before:
            before.setattr(S, "_coil_placement_tag", lambda *a, **k: None)
            assert not S.get_fem_transient(**run).get("ledger_hit") and len(calls) == 2, "today's run does not answer for the older one"
        assert S.get_fem_transient(**run)["ledger_hit"] is True and len(calls) == 2
    finally:
        S.clear_simulation_caches(reason="test")


def test_a_loss_map_of_the_older_coils_never_heats_todays_machine(monkeypatch):
    from motor_ai_sim.routes import simulation as S
    from motor_ai_sim.routes import thermal as T
    probe = dict(_snap_fields(GEO_24))
    older = {k: v for k, v in probe.items() if k != "coil_placement"}

    def look(fields):
        entry = {"meta": {"computed_at": "2026-12-25T10:00:00", "key_fields": fields},
                 "field": {"T": [[0], [1], [2]], "loss_dens": [1.0]}}
        monkeypatch.setattr(S, "_transient_field_snap", {tuple(fields.values()): entry}, raising=False)
        return T._snapshot_loss_entry(probe)
    entry, fields, why = look(older)
    assert entry is None and "before 26 December 2026" in why
    entry, fields, why = look(probe)
    assert entry is not None and why == ""
    assert T._physics_identity(probe) != T._physics_identity(older)
    twelve = dict(_snap_fields(GEO_12))
    assert T._physics_identity(twelve) == T._physics_identity({**twelve, "coil_placement": None}), "nothing moves there"


def test_a_coupled_pass_of_before_is_no_pass_of_this_machine(monkeypatch):
    from collections import OrderedDict
    from motor_ai_sim.routes import thermal as T
    monkeypatch.setattr(T, "_COUPLED_PASSES", OrderedDict())
    monkeypatch.setattr(T, "_loss_maps_load", lambda: None)
    monkeypatch.setattr(T, "_coupled_passes_persist", lambda: None)
    probe, em = dict(_snap_fields(GEO_24)), {"loss_density_per_tri": [1.0], "triangles": [[0, 1, 2]]}
    older = {k: v for k, v in probe.items() if k != "coil_placement"}
    T.register_coupled_pass(phase="s1", probe=older, em=em)
    assert T._coupled_pass_get(T._physics_identity(probe)) is None and T._coupled_passes_hint(probe) == ""
    T.register_coupled_pass(phase="s1", probe=probe, em=em)
    assert T._coupled_pass_get(T._physics_identity(probe)) is not None and T._coupled_passes_hint(probe) != ""


def test_the_thermal_tab_says_why_the_older_run_is_not_this_machine():
    from motor_ai_sim.routes import thermal as T
    machine = {"geometry": dict(GEO_24), "assignment": {}, "parts": {}, "winding": {}}
    assert T._machine_diff({"coil_placement": TAG}, machine, copy.deepcopy(machine), None) == {}
    diff = T._machine_diff({}, machine, copy.deepcopy(machine), None)
    assert list(diff) == ["winding"] and "before 26 December 2026" in diff["winding"][0]
    twelve = {**machine, "geometry": dict(GEO_12)}
    assert T._machine_diff({}, twelve, copy.deepcopy(twelve), None) == {}


# ── a stored run shown again ─────────────────────────────────────────────────────────────────────────────────────────

SOLVED = {"T_avg_Nm": 10.0, "rpm": 3800.0, "f_elec_Hz": 886.7, "T_em_Nm": [10.0, 10.0], "geo_fingerprint": "fp0",
          "connection": "4P", "i_d_A": -10.0, "i_q_A": 60.0, "psi_d_Wb": 0.04, "psi_q_Wb": 0.01, "daxis_deg": 60.0,
          "dq_torque_check_pct": 0.1}


def test_rebuilding_an_older_run_keeps_the_values_it_was_reported_with(monkeypatch):
    """The droop, Ld and the bench block of a run come from a no-load probe; one of today's coils is another machine's."""
    from motor_ai_sim.routes import simulation as S
    from motor_ai_sim.simulation import fem_solver_2d as F
    monkeypatch.setattr(S, "_bench_read", lambda *a, **k: {"Ld_mH": 9.9, "Lq_mH": 9.9, "psi_pm_mWb": 99.0})
    monkeypatch.setattr(F, "noload_psi_pm", lambda *a, **k: pytest.fail("a probe of today for a run of before"))
    then = {"bench_ldq": {"Ld_mH": 0.05, "Lq_mH": 0.07, "psi_pm_mWb": 45.0}, "psi_pm_Wb": 0.045}

    def build(**more):
        return S._build_transient_summary({**SOLVED, **more}, I_phase_rms=46.0, gamma_deg=8.0, coil_temp_c=120.0,
                                          geo_override=dict(GEO_24))
    s = build(summary=then)
    assert s["bench_ldq"] == then["bench_ldq"] and s["psi_pm_Wb"] == pytest.approx(0.045) and "coil_placement" not in s


def test_todays_run_carries_the_mark_into_its_summary(monkeypatch):
    from motor_ai_sim.routes import simulation as S
    from motor_ai_sim.simulation import fem_solver_2d as F
    asked = []
    monkeypatch.setattr(S, "_bench_read", lambda *a, **k: asked.append(k.get("placement")) or None)
    monkeypatch.setattr(F, "noload_psi_pm", lambda *a, **k: (0.05, 0.0))
    s = S._build_transient_summary({**SOLVED, "daxis_deg": 210.0, "coil_placement": TAG}, I_phase_rms=46.0, gamma_deg=8.0,
                                   coil_temp_c=120.0, geo_override=dict(GEO_24))
    assert s["coil_placement"] == TAG and asked and set(asked) == {TAG} and s["psi_pm_Wb"] == pytest.approx(0.05)


def test_a_restored_older_run_is_shown_as_one_of_another_machine():
    from motor_ai_sim.routes import simulation as S
    out = {"T_avg_Nm": 1.0, "stale_geometry": False}
    S._mark_older_coils(out, dict(GEO_24))
    assert out["stale_geometry"] is True and "before 26 December 2026" in out["stale_note"]
    for keep, geo in (({"T_avg_Nm": 1.0, "coil_placement": TAG, "stale_geometry": False}, GEO_24),
                      ({"T_avg_Nm": 1.0, "stale_geometry": False}, GEO_12)):
        S._mark_older_coils(keep, dict(geo))
        assert keep["stale_geometry"] is False and "stale_note" not in keep


def test_the_last_coupled_result_of_before_is_outdated_and_rates_nothing(monkeypatch):
    from motor_ai_sim.routes import coupled as K
    from motor_ai_sim.routes import simulation as S
    from motor_ai_sim.routes import thermal as T
    monkeypatch.setattr(K, "_load_last", lambda: None)
    monkeypatch.setattr(T, "_live_fingerprint", lambda *_a: "fp0")
    for geo, em, stale in ((GEO_24, {"T_em_avg_Nm": 1.0}, True), (GEO_24, {"T_em_avg_Nm": 1.0, "coil_placement": TAG}, False),
                           (GEO_12, {"T_em_avg_Nm": 1.0}, False)):
        monkeypatch.setattr(K, "_LAST", {"geometry_fingerprint": "fp0", "coupling": {"em": em}})
        assert K.last(geo=json.dumps(geo))["stale_geometry"] is stale
    # the rating is computed from the last run of the motor in work, whose coils must be today's
    monkeypatch.setattr(S, "_coil_placement_tag", lambda *_a: TAG)
    for run, got in (({"summary": {"T_em_avg_Nm": 2.0}}, {}), ({"summary": {"T_em_avg_Nm": 2.0}, "coil_placement": TAG}, {"T_em_avg_Nm": 2.0})):
        monkeypatch.setattr(S, "_last_transient_ref", {"result": run})
        assert K._cr_em_summary() == got


def test_the_mark_goes_into_the_records_of_a_duty():
    """A run is filed as numbers and words, a coupled result with the face of its last run: both have to keep the mark, or
    every page would take today's result for an older one."""
    from motor_ai_sim import duty_results as DR
    from motor_ai_sim.routes import coupled as K
    row = DR.compact_em_run({"summary": {"T_em_avg_Nm": 1.0, "coil_placement": TAG}, "geo_fingerprint": "fp0"})
    assert row["text"]["coil_placement"] == TAG and "coil_placement" in K._EM_FACE_KEYS
    kept = DR.compact_coupled({"coupling": {"em": {"T_em_avg_Nm": 1.0, "coil_placement": TAG}}})
    assert kept["em"] == {"T_em_avg_Nm": 1.0, "coil_placement": TAG}


# ── the catalogue ────────────────────────────────────────────────────────────────────────────────────────────────────

def _docs(slots=24, **cfg):
    geo = GEO_24 if slots == 24 else GEO_12
    return {"name": "D", "geometry": dict(geo)}, {"name": "C", "materials": {"magnet": "M"}, "winding": {"connection": "4P"}, **cfg}


def test_a_stored_duty_of_before_reads_as_an_older_build():
    from motor_ai_sim.routes import family as F
    die, cfg = _docs()
    was, now = F._build_sigs(die, cfg, coils=False), F._build_sigs(die, cfg)
    assert not set(was) & set(now)
    cfg["duties"] = [{"name": "a", "result": {"build_sig": was[0]}}, {"name": "b", "result": {"build_sig": now[0]}}]
    assert F.stored_build_stale(die, cfg, "a") is True and F.stored_build_stale(die, cfg, "b") is False
    die, cfg = _docs(12)
    assert F._build_sigs(die, cfg, coils=False) == F._build_sigs(die, cfg), "no stamp moves where no coil moved"


def test_the_slot_count_of_a_stamp_is_the_one_the_cad_draws():
    """The die names segments, the configuration its own: the merged machine decides (``merge_geo_override``)."""
    from motor_ai_sim.routes import family as F
    die, cfg = _docs(12)
    assert F._slots_of(die, cfg) == 12 and F._slots_of(die, {**cfg, "geometry_overrides": {
        "num_seg": 4, "num_slots_per_segment": 6, "num_poles_per_segment": 7}}) == 24
    assert F._slots_of({}, {}) == 0


def test_a_run_of_before_that_is_saved_now_stays_an_older_build():
    from motor_ai_sim.routes import family as F
    die, cfg = _docs()
    was, now = F._build_sigs(die, cfg, coils=False)[0], F._build_sigs(die, cfg)[0]
    assert F._stamp_for(die, cfg, {"T_em_avg_Nm": 1.0}) == was
    assert F._stamp_for(die, cfg, {"T_em_avg_Nm": 1.0, "coil_placement": TAG}) == now
    assert F._stamp_for(die, cfg, None) == now, "nothing known about the numbers: the stamp it always had"


def test_a_cogging_result_of_before_stays_current():
    """No current flows in that run: which teeth are wound does not change it."""
    from motor_ai_sim import cogging as C
    from motor_ai_sim.routes import family as F
    die, cfg = _docs()
    was, now = F._build_sigs(die, cfg, coils=False)[0], F._build_sigs(die, cfg)[0]
    for sig in (was, now):
        assert not C.is_stale({"build_sig": sig}, C.block_build_sigs(die, cfg))
    assert C.is_stale({"build_sig": was}, C.current_build_sigs(die, cfg)), "a duty with current is judged strictly"
    other = {**cfg, "materials": {"magnet": "N"}}
    assert C.is_stale({"build_sig": was}, C.block_build_sigs(die, other)), "another magnet is another cogging torque"


def test_the_run_row_names_the_reason():
    from motor_ai_sim import run_currency as R
    run = {"recorded_at": "2026-12-20T10:00:00", "solved_at": "2026-12-20T10:00:00+00:00",
           "summary": {"rpm": 3000.0, "gamma_deg": 0.0, "I_phase_rms_A": 40.0}}
    duty = {"name": "a", "rpm": 3000.0, "gamma_deg": 0.0, "current_arms": 40.0, "runs": {"current": run}}
    row = {"computed_at": "2026-12-24T10:00:00+00:00", "drive": "sine", "converged": True,
           "point": {"rpm": 3000.0, "gamma_deg": 0.0, "I_phase_rms": 40.0}, "em": {"T_em_avg_Nm": 1.0}}
    assert R.superseded(duty, "current", {}, 24) == {"reason": "before_coil_placement"}
    assert R.superseded(duty, "current", {}, 12) is None and R.superseded(duty, "current", {}) is None
    assert R.superseded(duty, "current", {"coupled": row}, 24) == {"reason": "before_coil_placement"}, \
        "a coupled result from before is no newer answer"
    fresh = {**row, "em": {"T_em_avg_Nm": 1.0, "coil_placement": TAG}}
    assert R.superseded(duty, "current", {"coupled": fresh}, 24)["reason"] == "newer_coupled"
    now = {**duty, "runs": {"current": {**run, "summary": {**run["summary"], "coil_placement": TAG}}}}
    assert R.superseded(now, "current", {}, 24) is None
    assert R.rows(duty, {}, 24)[0]["reason"] == "before_coil_placement"


RUN = {"recorded_at": "2026-12-20T10:00:00", "build_sig": "x", "summary": {"rpm": 3000.0, "gamma_deg": 0.0, "I_phase_rms_A": 40.0}}


def test_the_development_page_and_a_take_name_an_older_run():
    from motor_ai_sim import take_promote as TP
    from motor_ai_sim.development import sim_view as V

    def said(slots):
        die, cfg = _docs(slots, duties=[{"name": "rated", "rpm": 3000.0, "current_arms": 40.0, "gamma_deg": 0.0,
                                         "result": {"torque_nm": 1.0}, "runs": {"current": copy.deepcopy(RUN)}}])
        (point,) = V.points_for("D", "C", cfg, die)["duties"]
        page = [r.get("superseded") for r in point["runs"]]
        with pytest.MonkeyPatch.context() as m:
            m.setattr(TP, "_load", lambda p: die if str(p).endswith("die.yaml") else cfg)
            m.setattr(TP, "_ledger", lambda *_a: {})
            take = TP.superseded_run_rows({"die": "D", "id": "t1"}, [{"config": "C", "duty": "rated", "kind": "coupled", "status": "new"}])
        return page, [r["reason"] for r in take]
    assert said(24) == ([{"reason": "before_coil_placement"}], ["before_coil_placement"])
    assert said(12) == ([None], [])


def test_the_project_page_calls_an_older_calculation_by_its_name():
    from motor_ai_sim.development import motor_view as V
    now, before = {"T_em_avg_Nm": 100.0, "coil_placement": TAG}, {"T_em_avg_Nm": 100.0}
    source = lambda slots, **kw: V.build_panel(kw.get("summary"), kw.get("kept") or {}, None, kw.get("run"), None, slots)["source"]  # noqa: E731
    assert source(24, summary=before)["older_coils"] is True
    assert "older_coils" not in source(24, summary=now) and "older_coils" not in source(12, summary=before) and "older_coils" not in source(0, summary=before)
    # the coupled loop's own numbers win, and with them its own mark
    loop = lambda em: {"coupled": {"converged": True, "drive": "sine", "coil_temp_c": 100.0, "em": em}}  # noqa: E731
    assert source(24, summary=now, kept=loop(before))["older_coils"] is True and "older_coils" not in source(24, summary=before, kept=loop(now))
    # nothing saved: the last run on file, whose mark is among its words
    filed = lambda **text: V.em_run_block({"em_run": {"numbers": {"T_em_avg_Nm": 100.0}, "text": text}})  # noqa: E731
    assert source(24, run=filed(connection="4P"))["older_coils"] is True and "older_coils" not in source(24, run=filed(coil_placement=TAG))


def test_the_project_page_knows_the_slots_of_its_motor(monkeypatch):
    """Both feeds of the page: the view of one motor and the steps table."""
    from motor_ai_sim import duty_fields, duty_results
    from motor_ai_sim.development import motors as M
    from motor_ai_sim.routes import family as F
    monkeypatch.setattr(duty_results, "get", lambda *_a: {})
    monkeypatch.setattr(duty_fields, "have", lambda *_a: {})
    monkeypatch.setattr(M, "configure_duties_for_motor", lambda *_a: set())
    for slots, older in ((24, True), (12, None)):
        die, cfg = _docs(slots, duties=[{"name": "rated", "rpm": 3000.0, "current_arms": 40.0, "gamma_deg": 0.0,
                                         "summary": {"T_em_avg_Nm": 100.0, "rpm": 3000.0}, "result": {"torque_nm": 100.0}}])
        monkeypatch.setattr(F, "_die_doc_for_sig", lambda *_a, _die=die: _die)
        (duty,) = M.motor_view_for("D", "C", None, cfg, None)["duties"]
        assert duty["panel"]["source"].get("older_coils") is older
        points = [{"duty": "rated"}]
        M._attach_panels(points, "D", "C", cfg)
        assert points[0]["panel"]["source"].get("older_coils") is older


def test_the_datasheet_names_an_older_probe():
    import io
    from openpyxl import load_workbook
    from motor_ai_sim.datasheet import build_datasheet

    def older_rows(slots, **more):
        die, cfg = _docs(slots, duties=[{"name": "rated", "rpm": 3000.0, "current_arms": 40.0, "summary": {
            "T_em_avg_Nm": 1.0, "bench_ldq": {"Ld_mH": 0.1, "Lq_mH": 0.2, "Rs_ohm": 0.01, "L_ll_min_mH": 0.2, "L_ll_max_mH": 0.4}, **more}}])
        sheet = load_workbook(io.BytesIO(build_datasheet(die="D", cfg="C", die_doc=die, cfg_doc=cfg)))["Motor card"]
        return [c.value for row in sheet.iter_rows() for c in row if isinstance(c.value, str) and "before 26 December 2026" in c.value]
    assert older_rows(24) and not older_rows(24, coil_placement=TAG) and not older_rows(12)


def test_a_comparison_row_of_before_says_so(monkeypatch):
    from motor_ai_sim.routes import saved_sims as V
    row = {"id": "1", "name": "x", "params": dict(GEO_24), "results": {"T_em_avg_Nm": 10.0}}
    assert "before 26 December 2026" in V._with_note(row)["note"] and "note" not in row, "the stored row is not touched"
    for other in ({**row, "results": {"T_em_avg_Nm": 10.0, "coil_placement": TAG}}, {**row, "params": dict(GEO_12)},
                  {**row, "results": {"mechanical": {"sf": 2.0}}}, {**row, "params": {}}):
        assert "note" not in V._with_note(other)


def test_the_optimiser_takes_no_sweep_of_before_and_marks_its_own_rows(monkeypatch):
    from motor_ai_sim.routes import optimization as O
    from motor_ai_sim.routes import saved_sims as V
    assert O._winding_beyond_label({"geometry": dict(GEO_24)}) == {"coil_placement": TAG}
    assert O._winding_beyond_label({"geometry": dict(GEO_12)}) == {}
    rows = []
    monkeypatch.setattr(V, "append_sim", lambda _bucket, _name, params, results: rows.append({"params": params, "results": results}))

    class Any_(dict):                                                          # the settings this test says nothing about
        def __missing__(self, _k):
            return None
    plan = Any_(operating_point={"current_a": 40.0, "gamma_deg": 0.0, "rpm": 3000.0}, variables=[], eval=Any_(coil_temp_c=100.0, element_order=2))
    result = {"final_validation": {"status": "certified"}, "best": {"overrides": {}, "metrics": Any_(
        T_em_Nm=10.0, T_ripple_pct=1.0, cogging_cycles_per_electrical_period=6, cogging_raw_samples_per_cycle=8)}}
    for geo in (GEO_24, GEO_12):
        monkeypatch.setattr(O, "get_config", lambda _g=geo: {"geometry": dict(_g)})
        monkeypatch.setattr(O, "_auto_result_metrics", lambda *_a: {"T_em_avg_Nm": 10.0})
        O._auto_compare_point("b", "n", plan, result)
    assert rows[0]["results"]["coil_placement"] == TAG and "coil_placement" not in rows[1]["results"]
    assert "note" not in V._with_note(rows[0]), "today's own row is never called an older one"


def test_the_report_marks_the_duty_and_the_source_of_before(monkeypatch):
    from motor_ai_sim import duty_results as DR
    from motor_ai_sim import report as R
    from motor_ai_sim.routes import family as F
    monkeypatch.setattr(DR, "get", lambda *_a: {})

    def column(slots, **more):
        die, cfg = _docs(slots, duties=[{"name": "rated", "rpm": 3000.0, "summary": {"T_em_avg_Nm": 1.0, "geo_fingerprint": "fp0", **more}}])
        monkeypatch.setattr(F, "_die_doc_for_sig", lambda *_a: die)
        (col,), _owners = R._duty_columns("D", "C", cfg, {}, {}, None)
        return col["fp_agree"], "before 26 December 2026" in (col["fp_note"] or "")
    assert column(24) == (False, True)
    assert column(24, coil_placement=TAG)[1] is False and column(12)[1] is False
    assert R._Source("x", None, "fp0", "fp0", report_fp="fp0", older_coils=True).stale is True
    assert R._Source("x", None, "fp0", "fp0", report_fp="fp0").stale is False


def test_the_report_leaves_out_the_last_runs_of_before(monkeypatch):
    from motor_ai_sim import duty_results as DR
    from motor_ai_sim import report as R
    from motor_ai_sim.routes import family as F
    monkeypatch.setattr(DR, "get", lambda *_a: {})
    monkeypatch.setattr(R, "_report_fingerprint", lambda *_a, **_k: "fp0")
    monkeypatch.setattr(R, "_live_fingerprint", lambda *_a, **_k: "fp0")
    for name in ("_last_thermal", "_last_mechanical"):
        monkeypatch.setattr(R, name, lambda: {})
    monkeypatch.setattr(R, "_last_field_snapshot", lambda: None)
    die, cfg = _docs(duties=[{"name": "rated", "rpm": 3000.0, "current_arms": 40.0}])
    monkeypatch.setattr(F, "_die_doc_for_sig", lambda *_a: die)
    monkeypatch.setattr(R, "_live_geometry", lambda: dict(die["geometry"]))

    def printed(**mark):                                                       # an outdated source is taken out of the report, with its numbers
        em = {"T_em_avg_Nm": 1.0, "rpm": 3000.0, **mark}
        monkeypatch.setattr(R, "_last_transient", lambda: {"geo_fingerprint": "fp0", "summary": dict(em), **mark})
        monkeypatch.setattr(R, "_last_coupled", lambda: {"geometry_fingerprint": "fp0", "coupling": {"em": dict(em)}})
        return {s.name for s in R.gather_report_data(die="D", cfg="C", die_doc=die, cfg_doc=cfg)["sources"]}
    assert printed(coil_placement=TAG) == {"Electromagnetic transient", "Coupled EM/thermal run"} and printed() == set()


def test_the_report_lists_an_older_duty_as_to_be_recomputed(monkeypatch):
    from motor_ai_sim import duty_results as DR
    from motor_ai_sim import report_missing as RM
    from motor_ai_sim.routes import family as F
    die, cfg = _docs(duties=[{"name": "rated", "rpm": 3000.0, "summary": {"T_em_avg_Nm": 1.0}, "result": {"torque_nm": 1.0}}])
    monkeypatch.setattr(F, "_die_doc_for_sig", lambda *_a: die)
    monkeypatch.setattr(DR, "get", lambda *_a: {"rated": {"coupled": {"em": {"T_em_avg_Nm": 1.0}, "converged": True}}})

    def reasons():
        return {r["item"]: r["reason"] for r in RM.still_to_compute("D", "C", cfg) if r["duty"] == "rated"}
    got = reasons()
    assert got[RM.ITEM_EM] == RM.REASON_COILS and got[RM.ITEM_COUPLED] == RM.REASON_COILS
    cfg["duties"][0]["summary"]["coil_placement"] = TAG
    assert RM.ITEM_EM not in reasons()
    die["geometry"] = dict(GEO_12)
    cfg["duties"][0]["summary"].pop("coil_placement")
    assert RM.REASON_COILS not in reasons().values()


# ── the 3-D page ─────────────────────────────────────────────────────────────────────────────────────────────────────

POINT = {"die": "D", "config": "C", "duty": "rated", "current_A_rms": 10, "gamma_deg": 5, "rpm": 3000, "magnet_temp_c": 80}


@pytest.mark.parametrize("typed,taken,foreign", [(60.0, 210.0, False), (210.0, 210.0, False), (120.0, 120.0, True)])
def test_a_3d_run_takes_its_axis_in_todays_slots(typed, taken, foreign, monkeypatch, no_axis_on_file):
    """The coils of the 3-D model stand on their teeth: an axis in the older numbers (a pinned duty has 60) would put its current 210 deg off."""
    from motor_ai_sim.field3d import store as ST
    from motor_ai_sim.routes import field3d as P
    monkeypatch.setattr(ST, "all_runs", lambda: [])
    from motor_ai_sim.field3d import settings as S
    for solve_type, needs_it in (("static", True), ("period", False)):
        asked = P.PlanRequest(point={**POINT, "die": "", "config": "", "daxis_deg": typed}, geo=json.dumps(GEO_24), settings={**S.presets(150.0, 0.7)["quick"], "solve_type": solve_type})
        plan = P._plan(asked, None)
        assert plan["inputs"]["daxis_deg"] == taken
        said = [p for p in plan["problems"] if p["field"] == "daxis_deg"]
        assert [p["code"] for p in said] == (["foreign_axis"] if foreign and needs_it else []) and all(p["args"]["own"] == 210.0 for p in said)          # a turning rotor finds its axis itself


def test_the_3d_model_and_the_2d_layout_have_every_coil_on_the_same_tooth():
    """No turning between the two is left, so the axis of the 2-D side is the one of the 3-D winding."""
    from motor_ai_sim.simulation.static3d.coil_source import strip_currents
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    from motor_ai_sim.simulation.static3d.strip_coil import strip_coil_from_geo
    for more in ({}, {"num_poles_per_segment": 5, "num_poles": 20}):
        section = load_motor_section(geo_override=dict(GEO_24, **more))
        drive, turned = strip_currents(section, strip_coil_from_geo(section.geo, None, stack_mm=section.stack_mm))
        assert turned == 0 and sorted(drive) == ["A", "B", "C"]


def test_a_loaded_3d_run_of_before_is_outdated_and_one_of_the_magnets_alone_is_not():
    from motor_ai_sim.field3d import inputs as I
    mats = {"assignment": {"magnet": "M", "stator_core": "S", "rotor_core": "S"}, "materials": {}}
    now = I.block(POINT, GEO_24, mats)
    then = {k: v for k, v in now.items() if k != "coil_placement"}
    assert now["coil_placement"] == TAG and [c["key"] for c in I.changes(then, now)] == ["coils"]
    assert I.changes(then, now, solve_type="no_load") == [] and I.changes(now, dict(now)) == []
    assert "coil_placement" not in I.block(POINT, GEO_12, mats)


def test_a_3d_run_of_split_strips_of_before_is_outdated_with_and_without_current():
    """Until 27 Dec 2026 each strip of a split row carried only its share of the ampere of the coil, so the linkage of the magnets alone was wrong as well."""
    from motor_ai_sim.field3d import inputs as I
    mats = {"assignment": {"magnet": "M", "stator_core": "S", "rotor_core": "S"}, "materials": {}}
    split = dict(GEO_12, num_wires_per_slot=10, wire_split=2)
    now = I.block(POINT, split, mats)
    then = {k: v for k, v in now.items() if k != "strips"}
    assert now["strips"] == 20 and "strips" not in I.block(POINT, dict(split, wire_split=1), mats)
    assert I.block(POINT, dict(split, wire_omit=1), mats)["strips"] == 19
    for kind in ("no_load", "static"):
        assert [c["key"] for c in I.changes(then, now, solve_type=kind)] == ["strips"] and I.changes(now, dict(now), solve_type=kind) == []
    with pytest.raises(ValueError, match="empties the whole wire row"):
        I.block(POINT, dict(split, wire_omit=3), mats)


def test_a_3d_run_is_not_compared_with_a_2d_result_of_before(monkeypatch):
    from motor_ai_sim import duty_results as DR
    from motor_ai_sim.field3d import compare as C
    from motor_ai_sim.routes import family as F
    numbers = {"I_phase_rms_A": 10.0, "gamma_deg": 5.0, "rpm": 3000.0, "magnet_temp_used_c": 80.0, "daxis_deg": 60.0}

    def run(**more):                                                           # filed the way the ledger files it
        return {"em_run": {**DR.compact_em_run({"summary": {**numbers, **more}}), "geometry_fingerprint_v2": "aa"}}
    filed = {"rated": run()}
    die, cfg = _docs(duties=[{"name": "rated", "summary": {**numbers, "T_em_avg_Nm": 1.0}}])
    monkeypatch.setattr(DR, "get", lambda *_a: filed)
    monkeypatch.setattr(F, "config_doc", lambda *_a: cfg)
    monkeypatch.setattr(F, "_die_doc_for_sig", lambda *_a: die)
    assert C.stored_2d(POINT, "aa", GEO_24) == {"missing": "older_coils", "daxis_deg": 60.0}, "the caller turns the axis, it is not measured again"
    assert C.stored_2d(POINT, "bb", GEO_24) == {"missing": "older_coils"}, "said before anything else that differs; the axis of another motor is not taken"
    filed["rated"] = run(coil_placement=TAG)
    assert C.stored_2d(POINT, "bb", GEO_24)["missing"] == "other_motor", "a run of today is judged by its motor"
    filed.clear()
    assert C.stored_2d(POINT, "aa", GEO_24) == {"missing": "older_coils"}, "nor with the result the catalogue motor carries"
    filed["rated"] = run(coil_placement=TAG, daxis_deg=210.0)
    assert C.stored_2d(POINT, "aa", GEO_24)["numbers"]["daxis_deg"] == 210.0
    filed["rated"] = run()
    assert "missing" not in C.stored_2d(POINT, "aa", GEO_12)


# ── the passport, two layers ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_passport_folder_of_before_is_not_continued():
    from motor_ai_sim.passport_v1.snapshot import older_coils_problem
    assert "prepare a new work folder" in older_coils_problem({"geometry": dict(GEO_24)})
    assert older_coils_problem({"geometry": dict(GEO_24), "coil_placement": TAG}) is None
    assert older_coils_problem({"geometry": dict(GEO_12)}) is None


def test_the_passport_script_and_the_card_stop_at_such_a_folder(tmp_path):
    from motor_ai_sim.passport_v1 import fullcard
    from scripts import passport_pilot
    folder = tmp_path / "out" / "M"
    folder.mkdir(parents=True)
    (folder / "snapshot.json").write_text(json.dumps({"geometry": GEO_24}), encoding="utf-8")
    with pytest.raises(SystemExit, match="prepare a new work folder"):
        passport_pilot._snap(folder)
    with pytest.raises(ValueError, match="prepare a new work folder"):
        fullcard.build_full(tmp_path, tmp_path, "M", {})
    (folder / "snapshot.json").write_text(json.dumps({"geometry": GEO_24, "coil_placement": TAG}), encoding="utf-8")
    assert passport_pilot._snap(folder)["coil_placement"] == TAG


def test_a_passport_snapshot_says_where_the_coils_stand(monkeypatch):
    from motor_ai_sim import terminals
    from motor_ai_sim.passport_v1 import snapshot as P
    monkeypatch.setattr(terminals, "validate_terminals", lambda _t: {})
    monkeypatch.setattr(P, "resolve_materials", lambda *_a, **_k: {})
    monkeypatch.setattr(P, "library_cards", lambda *_a: {})
    monkeypatch.setattr(P, "duty_mesh_settings", lambda _d: {})
    duty = {"name": "rated", "current_arms": 40.0, "rpm": 3000.0, "gamma_deg": 0.0,
            "mesh": {"sim.coilTemp": "100", "sim.endWinding": "1.2", "sim.stepsPP": "96"}}
    for geo, mark in ((GEO_24, TAG), (GEO_12, None)):
        monkeypatch.setattr(P, "resolve_geometry", lambda *_a, _g=geo: dict(_g))
        snap = P.machine_snapshot(tag="t", die={"name": "D"}, cfg={"name": "C", "winding": {"connection": "4P"}, "duties": [duty],
                                  "battery": {"v_min": 40, "v_nom": 48, "v_max": 54}}, rated_duty="rated", peak_duty=None, materials_lib={},
                                  fallback_parts={}, fallback_source="", source_files={}, owner_inputs={})
        assert snap.get("coil_placement") == mark and P.older_coils_problem(snap) is None


def test_two_layers_without_a_typed_layout_are_refused(monkeypatch):
    from motor_ai_sim import config as cfgmod
    live = {"geometry": dict(GEO_24), "winding": {"layers": 2}}
    monkeypatch.setattr(cfgmod, "get_config", lambda *a, **k: live)
    p = G.params_from_config(geo_override=dict(GEO_24))
    with pytest.raises(ValueError, match="one coil on every second tooth"):
        G.MotorDomains2D(p)
    typed = [("A", 1), ("A", -1), ("B", 1), ("B", -1), ("C", 1), ("C", -1)] * 4
    live["winding"]["layout"] = "|".join(x if d > 0 else x.lower() for x, d in typed)
    assert G.MotorDomains2D(p).winding_layout == typed, "used as typed"
    live["winding"]["layout"] = "A|a|B"
    with pytest.raises(ValueError, match=r"24 entries"):
        G.MotorDomains2D(p)
    live["winding"] = {"layers": 1}
    assert G.MotorDomains2D(p).winding_layout == G.build_winding_layout(24, 14)
