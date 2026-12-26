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
    """On every slot / pole pair whose coils moved the older and the present axis are so far apart that no angle is near both;
    so nothing has to be stored beside a typed angle."""
    pairs = 0
    for n in range(8, 98, 2):
        if not G.coils_tag(n) or n % 4:
            continue
        for poles in range(max(4, int(0.6 * n)), int(1.6 * n) + 1, 2):
            layout = G.build_winding_layout(n, poles // 2)
            now = G.daxis_of_layout(n, poles, layout)
            if poles == n or now is None:
                continue
            pairs += 1
            old = (now + poles / 2 * 360.0 / n) % 360.0
            assert G._far(old, now) >= 120.0 - 1e-6, (n, poles, old, now)
            for off in (-30.0, -14.5, 0.0, 15.5, 30.0):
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
    run = dict(n_steps_per_period=4, n_periods=1.0, gamma_deg=0.0, I_phase_rms=10.0, daxis_deg=0.0, geo=json.dumps(GEO_24))
    try:
        S.get_fem_transient(**run)
        S.clear_simulation_caches(reason="test")
        assert S.get_fem_transient(**run).get("ledger_hit") and len(calls) == 1
        # a run filed by the code of before: no mark in its key
        monkeypatch.setattr(S, "_coil_placement_tag", lambda *a, **k: None)
        S.clear_simulation_caches(reason="test")
        S.get_fem_transient(**run)
        assert len(calls) == 2, "the older run and today's do not answer for one another"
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
          "connection": "4P", "i_d_A": -10.0, "i_q_A": 60.0, "psi_d_Wb": 0.04, "psi_q_Wb": 0.01, "daxis_deg": 60.0}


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
    assert s["coil_placement"] == TAG and asked and set(asked) == {TAG}


def test_a_restored_older_run_is_shown_as_one_of_another_machine():
    from motor_ai_sim.routes import simulation as S
    out = {"T_avg_Nm": 1.0, "stale_geometry": False}
    S._mark_older_coils(out, dict(GEO_24))
    assert out["stale_geometry"] is True and "before 26 December 2026" in out["stale_note"]
    for keep, geo in (({"T_avg_Nm": 1.0, "coil_placement": TAG, "stale_geometry": False}, GEO_24),
                      ({"T_avg_Nm": 1.0, "stale_geometry": False}, GEO_12)):
        S._mark_older_coils(keep, dict(geo))
        assert keep["stale_geometry"] is False and "stale_note" not in keep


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
    """The die names segments, the configuration another count of them: the merged machine decides."""
    from motor_ai_sim.routes import family as F
    die, cfg = _docs(12)
    assert F._slots_of(die, cfg) == 12 and F._slots_of(die, {**cfg, "geometry_overrides": {"num_seg": 4}}) == 24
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


def test_a_comparison_row_of_before_says_so(monkeypatch):
    from motor_ai_sim.routes import saved_sims as V
    row = {"id": "1", "name": "x", "params": dict(GEO_24), "results": {"T_em_avg_Nm": 10.0}}
    assert "before 26 December 2026" in V._with_note(row)["note"] and "note" not in row, "the stored row is not touched"
    for other in ({**row, "results": {"T_em_avg_Nm": 10.0, "coil_placement": TAG}}, {**row, "params": dict(GEO_12)},
                  {**row, "results": {"mechanical": {"sf": 2.0}}}, {**row, "params": {}}):
        assert "note" not in V._with_note(other)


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


# ── the passport, two layers ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_passport_folder_of_before_is_not_continued():
    from motor_ai_sim.passport_v1.snapshot import older_coils_problem
    assert "prepare a new work folder" in older_coils_problem({"geometry": dict(GEO_24)})
    assert older_coils_problem({"geometry": dict(GEO_24), "coil_placement": TAG}) is None
    assert older_coils_problem({"geometry": dict(GEO_12)}) is None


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
