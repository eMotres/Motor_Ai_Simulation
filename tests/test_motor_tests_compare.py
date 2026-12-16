"""Tests section: every conversion between a bench measurement and the model value of the same quantity.

SYNTHETIC inputs only (round invented numbers; no motor's bench data in the public repository), each checked against an
expectation computed by hand in the test:

* R pairs 20.0 / 20.1 / 19.9 mOhm at 30 C; model R_phase 9.0 mOhm at 20 C; two 200 mm leads of 10 mm2
  -> winding 2 * 9.0 * 264.5 / 254.5 = 18.707, leads 2 * 0.017241 * 0.2 / 10 * 264.5 / 254.5 = 0.717, model 19.424 mOhm,
  delta (19.424 - 20.0) / 20.0 = -2.88 %;
* L pairs 100 / 80 / 104 uH -> mean 94.667 = Ld + Lq, amplitude sqrt(2/3 * 330.667) = 14.847 = Lq - Ld,
  Ld 39.910, Lq 54.757 uH;
* free-run generated from E = 0.04 V/rpm (V_LL peak) and P = 100 N + 40 N^2 W (N in krpm).
"""
from __future__ import annotations

import math

import pytest

from motor_ai_sim.motor_tests import compare as C
from motor_ai_sim.motor_tests import comparison, model_source, models

R_PAIRS_MOHM = (20.0, 20.1, 19.9)
R_TEMP_C = 30.0
L_PAIRS_UH = (100.0, 80.0, 104.0)
LEADS_10MM2 = {"count": 3, "length_mm": 200, "area_mm2": 10.0}
R_PHASE_20C = 9.0e-3

# hand-computed expectations for the synthetic inputs above
K30 = (234.5 + 30.0) / (234.5 + 20.0)                         # 1.039293
WINDING_MOHM = 2 * 9.0 * K30                                  # 18.70727
LEADS_MOHM = 2 * 0.017241 * 0.2 / 10.0 * K30 * 1000           # 0.71674
MODEL_MOHM = WINDING_MOHM + LEADS_MOHM                        # 19.42401
L_MEAN = (100 + 80 + 104) / 3                                 # 94.6667
L_AMP = math.sqrt(2 / 3 * ((100 - L_MEAN) ** 2 + (80 - L_MEAN) ** 2 + (104 - L_MEAN) ** 2))   # 14.8474

FREE_RUN = [(n, 100.0 * n / 1000 + 40.0 * (n / 1000) ** 2) for n in range(1000, 5001, 500)]


# ── resistance ──────────────────────────────────────────────────────────────────────────────

def test_copper_temperature_factor_is_234_5_plus_t():
    assert C.cu_temp_factor(20.0, 20.0) == 1.0
    assert C.cu_temp_factor(30.0, 20.0) == pytest.approx(1.039293, abs=1e-6)
    # alpha = 0.00393 1/K about 20 C
    assert (C.cu_temp_factor(21.0, 20.0) - 1.0) == pytest.approx(0.00393, rel=1e-3)


def test_lead_cable_resistance_from_awg_or_cross_section():
    assert C.awg_area_mm2(10) == pytest.approx(5.261, abs=0.005)    # AWG table value
    one = C.lead_resistance_ohm(500, awg=10, temp_c=20.0)
    assert one * 1000 == pytest.approx(0.017241 * 0.5 / 5.261 * 1000, rel=1e-3)   # 1.6386 mOhm
    assert C.lead_resistance_ohm(200, area_mm2=10.0, temp_c=30.0) * 2000 == pytest.approx(LEADS_MOHM, rel=1e-9)
    assert C.lead_resistance_ohm(200) is None                    # no section -> no number, never zero


def test_resistance_model_winding_plus_leads_against_the_mean_of_three_pairs():
    res = C.resistance_compare([v / 1000 for v in R_PAIRS_MOHM], R_TEMP_C, r_phase_ohm=R_PHASE_20C, coil_temp_c=20.0,
                               connection="star", leads=LEADS_10MM2)
    assert res["winding_ohm"] * 1000 == pytest.approx(18.707, abs=0.001)
    assert res["leads_ohm"] * 1000 == pytest.approx(0.717, abs=0.001)
    assert res["model_ohm"] * 1000 == pytest.approx(19.424, abs=0.001)
    assert res["model_ohm"] * 1000 == pytest.approx(MODEL_MOHM, rel=1e-9)
    assert res["measured_ohm"] * 1000 == pytest.approx(20.0, abs=1e-9)
    assert res["delta_pct"] == pytest.approx(-2.880, abs=0.001)
    assert res["remaining_ohm"] * 1000 == pytest.approx(0.576, abs=0.001)
    assert res["spread_pct"] == pytest.approx(1.0, abs=1e-9)       # (20.1 - 19.9) / 20.0
    assert "phase board" in res["not_modelled"]


def test_resistance_delta_connection_is_two_thirds_of_the_phase():
    star = C.resistance_compare([1.0], 20.0, r_phase_ohm=1.0, coil_temp_c=20.0, connection="star")
    delta = C.resistance_compare([1.0], 20.0, r_phase_ohm=1.0, coil_temp_c=20.0, connection="delta")
    assert star["model_ohm"] == pytest.approx(2.0)
    assert delta["model_ohm"] == pytest.approx(2.0 / 3.0)


# ── inductance ──────────────────────────────────────────────────────────────────────────────

def test_ld_lq_fit_from_three_pairs():
    fit = C.ldq_fit_from_pairs(L_PAIRS_UH)
    assert fit["sum"] == pytest.approx(94.667, abs=0.001)         # Ld + Lq
    assert fit["amp"] == pytest.approx(14.847, abs=0.001)         # Lq - Ld
    assert fit["ld"] == pytest.approx(39.910, abs=0.001)
    assert fit["lq"] == pytest.approx(54.757, abs=0.001)
    assert C.ldq_fit_from_pairs([1, 2]) is None


def test_ld_lq_fit_recovers_a_synthetic_machine_at_any_rotor_angle():
    ld, lq = 40.0, 65.0
    for phi in (0.0, 0.3, 1.1, 2.0):
        pairs = [(ld + lq) - (lq - ld) * math.cos(2 * (k * 2 * math.pi / 3) + phi) for k in range(3)]
        fit = C.ldq_fit_from_pairs(pairs)
        assert fit["ld"] == pytest.approx(ld, abs=1e-9) and fit["lq"] == pytest.approx(lq, abs=1e-9)


def test_model_ldq_line_uses_the_star_equivalent_in_delta():
    assert C.model_ldq_line(0.03, 0.06, "star") == (0.03, 0.06)
    assert C.model_ldq_line(0.03, 0.06, "delta") == pytest.approx((0.01, 0.02))


# ── EMF and Br ──────────────────────────────────────────────────────────────────────────────

CARDS = [(20.0, 1.40), (100.0, 1.30), (150.0, 1.20)]


def test_br_interpolates_between_cards_and_extrapolates_with_the_end_slope():
    assert C.br_at(CARDS, 20.0) == pytest.approx(1.40)
    assert C.br_at(CARDS, 60.0) == pytest.approx(1.35)
    assert C.br_at(CARDS, 125.0) == pytest.approx(1.25)
    assert C.br_at(CARDS, 0.0) == pytest.approx(1.425)             # end slope -0.1 / 80 K
    assert C.br_at([(150.0, 1.2)], 20.0) == 1.2                    # one card: no temperature information
    assert C.br_ratio(CARDS, None, 150.0) == 1.0


def test_emf_scales_with_speed_and_br():
    ref = {"rpm": 1000.0, "v_ll_peak": 40.0, "v_ll_rms": 28.0}     # E = 0.04 V/rpm
    ratio = C.br_ratio(CARDS, 60.0, 150.0)
    assert ratio == pytest.approx(1.125)                           # 1.35 / 1.20
    emf = C.emf_model_at(2000.0, ref, ratio)
    assert emf["peak"] == pytest.approx(90.0)                      # 80 V x 1.125
    assert emf["rms"] == pytest.approx(63.0)


# ── no-load loss ────────────────────────────────────────────────────────────────────────────

def test_noload_loss_scales_each_term_by_its_own_speed_law():
    ref = {"rpm": 1000.0, "hyst": 10.0, "eddy": 5.0, "excess": 2.0, "p_solid": 1.0}
    out = C.noload_em_loss_at(2000.0, ref)
    assert out["core"] == pytest.approx(10 * 2 + 5 * 4 + 2 * 2 ** 1.5)
    assert out["solid"] == pytest.approx(4.0)
    hot = C.noload_em_loss_at(1000.0, ref, ratio=1.1)
    assert hot["em"] == pytest.approx((17.0 + 1.0) * 1.21)        # loss ~ B^2
    assert C.noload_em_loss_at(2000.0, {"rpm": 1000.0, "p_core": 8.0})["core"] == pytest.approx(8 * 2 ** 1.5)


def test_loss_fit_a_n_plus_b_n2_recovers_the_generating_law():
    fit = C.fit_an_bn2(FREE_RUN)
    assert fit["a"] == pytest.approx(100.0) and fit["b"] == pytest.approx(40.0) and fit["rmse"] < 1e-9
    noisy = [(n, p + (5.0 if i % 2 else -5.0)) for i, (n, p) in enumerate(FREE_RUN)]
    nf = C.fit_an_bn2(noisy)
    assert nf["a"] == pytest.approx(100.0, abs=10.0) and nf["b"] == pytest.approx(40.0, abs=3.0)
    assert 4.0 < nf["rmse"] < 5.1
    assert C.fit_an_bn2([(1000, 1.0)]) is None


# ── loads ───────────────────────────────────────────────────────────────────────────────────

def test_a_load_point_matches_a_duty_only_within_2_pct_speed_and_3_pct_current():
    duties = [{"name": "a", "rpm": 3000.0, "current": 100.0}, {"name": "b", "rpm": 4000.0, "current": 100.0}]
    assert C.match_duty(3050, 102, duties)["name"] == "a"
    assert C.match_duty(3070, 100, duties) is None                # 2.3 % speed
    assert C.match_duty(3000, 104, duties) is None                # 4 % current
    assert C.match_duty(None, 100, duties) is None


# ── one record against a model built from documents ───────────────────────────────────────

def _cfg_doc():
    return {"winding": {"star_delta": "star"}, "materials": {"magnet": "GRADE_150C"}, "duties": [
        {"name": "rated", "rpm": 3000, "current_arms": 100, "summary": {
            "rpm": 3000, "I_phase_rms_A": 100, "R_phase_ohm": R_PHASE_20C, "coil_temp_C": 20.0,
            "Ld_mH": 0.045, "Lq_mH": 0.060, "T_em_avg_Nm": 30.0, "efficiency": 0.95, "mass_total_kg": 9.0,
            "V_line_peak_V": 400.0, "P_mech_W": 30.0 * 3000 * math.pi / 30.0, "P_loss_total_W": 500.0}},
        {"name": "no-load 3000", "rpm": 3000, "current_arms": 0, "summary": {
            "rpm": 3000, "I_phase_rms_A": 0.0, "V_line_peak_V": 120.0, "V_line_rms_V": 84.0, "magnet_temp_used_c": 60.0,
            "P_core_terms": {"stator": {"hysteresis_W": 200.0, "eddy_W": 100.0, "excess_W": 50.0},
                             "rotor": {"hysteresis_W": 10.0, "eddy_W": 5.0, "excess_W": 2.0}},
            "P_core_W": 367.0, "P_solid_W": 40.0, "P_mag_W": 30.0}},
    ]}


LIB = {"magnet": {"GRADE_20C": {"grade": "GRADE", "temperature_c": 20, "Br": 1.40},
                  "GRADE_100C": {"grade": "GRADE", "temperature_c": 100, "Br": 1.30},
                  "GRADE_150C": {"grade": "GRADE", "temperature_c": 150, "Br": 1.20}}}


def _model(mech=None):
    return model_source.from_docs({}, _cfg_doc(), {}, LIB, mech=mech)


def test_model_source_reads_r_ldq_noload_and_the_magnet_grade():
    m = _model()
    assert m["r_ref"]["duty"] == "rated" and m["r_ref"]["coil_temp_c"] == 20.0
    assert m["l_ref"]["duty"] == "rated"                         # the no-load duty stores no Ld/Lq here
    assert [r["duty"] for r in m["noload"]] == ["no-load 3000"]
    nl = m["noload"][0]
    assert nl["hyst"] == 210.0 and nl["eddy"] == 105.0 and nl["excess"] == 52.0 and nl["p_solid"] == 40.0
    assert m["magnet"]["grade"] == "GRADE" and len(m["magnet"]["points"]) == 3
    assert nl["magnet_temp_c"] == 60.0                           # the temperature the run was solved at (its stamp)
    assert m["mass_kg"] == 9.0


def _record(kind, **kw):
    base = {"kind": kind, "date": "2026-01-15"}
    base.update(kw)
    return models.normalize(base, who="eng@example.test")


def test_parameters_record_resistance_and_inductance_rows():
    rec = _record("parameters", conditions={"rotor": "in"}, leads=LEADS_10MM2,
                  resistance={"temp_c": R_TEMP_C, "pairs": [{"pair": p, "value_mohm": v}
                                                            for p, v in zip(("1-2", "2-3", "1-3"), R_PAIRS_MOHM)]},
                  inductance={"freq_hz": 1000, "pairs": [{"pair": p, "value_uh": v}
                                                         for p, v in zip(("1-2", "3-2", "1-3"), L_PAIRS_UH)]},
                  weight=[{"what": "motor", "mass_g": 9300}])
    out = comparison.compare_record(rec, _model(), "D", "C")
    groups = {g["key"]: g for g in out["groups"]}
    r = groups["resistance"]["rows"][0]
    assert r["key"] == "r_ll_mean" and r["model"] == pytest.approx(19.424, abs=0.001)
    assert r["delta_pct"] == pytest.approx(-2.880, abs=0.001)
    assert r["extra"]["leads_mohm"] == pytest.approx(0.717, abs=0.001)
    assert r["extra"]["remaining_mohm"] == pytest.approx(0.576, abs=0.001)
    lrows = {x["key"]: x for x in groups["inductance"]["rows"]}
    assert lrows["l_sum"]["model"] == pytest.approx(105.0) and lrows["l_amp"]["model"] == pytest.approx(15.0)
    assert lrows["l_sum"]["measured"] == pytest.approx(L_MEAN) and lrows["l_amp"]["measured"] == pytest.approx(L_AMP)
    assert lrows["l_d"]["measured"] == pytest.approx(39.910, abs=0.001) and lrows["l_d"]["model"] == pytest.approx(45.0)
    assert lrows["l_q"]["measured"] == pytest.approx(54.757, abs=0.001) and lrows["l_q"]["model"] == pytest.approx(60.0)
    assert lrows["l_sum"]["extra"]["high_freq"] is True          # 1 kHz vs a low-frequency model: flagged
    w = groups["mass"]["rows"][0]
    assert w["measured"] == 9300 and w["model"] == pytest.approx(9000.0)
    # the run mass is the ACTIVE parts only: shown as such, never compared with the whole motor on the bench
    # (owner 2026-10-27; tests/test_motor_tests_weight.py has the full-mass case)
    assert w["delta_pct"] is None and w["params"]["model_scope"] == "active"


def test_rotor_out_inductance_without_a_stator_only_run_is_no_model_point():
    rec = _record("parameters", conditions={"rotor": "out"},
                  inductance={"pairs": [{"pair": "1-2", "value_uh": 120.0}, {"pair": "2-3", "value_uh": 121.0},
                                        {"pair": "1-3", "value_uh": 122.0}]})
    row = comparison.compare_record(rec, _model(), "D", "C")["groups"][0]["rows"][0]
    assert row["key"] == "l_mean_rotor_out" and row["measured"] == pytest.approx(121.0)
    assert row["model"] is None and row["status"] == "no_model"


def test_free_run_emf_and_loss_with_bearings_windage_and_unexplained_remainder():
    def mech(rpm, temp):
        return {"bearings_w": 0.01 * rpm, "windage_w": 1e-6 * rpm ** 2}
    mech.has_bearings = True
    # E = 0.04 V/rpm peak, P = 100 N + 40 N^2 (N in krpm); magnets at 60 C
    rows = [{"rpm": n, "shaft_power_w": p, "v_ll_pp_v": 2 * 0.04 * n, "v_ll_rms_v": 0.04 * n / math.sqrt(2)}
            for n, p in FREE_RUN]
    rec = _record("free_run", conditions={"ambient_c": 25.0, "magnet_temp_c": 60.0}, rows=rows)
    out = comparison.compare_record(rec, _model(mech), "D", "C")
    g = {x["key"]: x for x in out["groups"]}
    e3000 = [r for r in g["emf_peak"]["rows"] if r["params"]["rpm"] == 3000][0]
    assert e3000["measured"] == pytest.approx(120.0)               # Vpp / 2
    assert e3000["model"] == pytest.approx(120.0)                  # the no-load duty solved at 60 C, compared directly
    assert e3000["delta_pct"] == pytest.approx(0.0)
    loss = [r for r in g["loss"]["rows"] if r["params"]["rpm"] == 3000][0]
    em = (210 + 105 + 52 + 40)                                     # 407 W at the duty's own speed, not scaled with Br^2
    assert loss["measured"] == pytest.approx(660.0)                # 100 * 3 + 40 * 9
    assert loss["extra"]["em_w"] == pytest.approx(em)
    assert loss["model"] == pytest.approx(em + 30.0 + 9.0)         # + bearings 0.01 n + windage 1e-6 n^2
    assert loss["extra"]["unexplained_w"] == pytest.approx(660.0 - (em + 39.0))
    assert out["fit"]["measured"]["a"] == pytest.approx(100.0) and out["fit"]["measured"]["b"] == pytest.approx(40.0)
    assert out["fit"]["model"] is not None


def test_free_run_without_voltages_shows_no_emf_groups():
    # owner 2026-10-30: a free-run logged as torque / speed / power only must not show empty EMF tables
    rec = _record("free_run", conditions={"magnet_temp_c": 55.0},
                  rows=[{"rpm": n, "shaft_power_w": p} for n, p in FREE_RUN])
    keys = [g["key"] for g in comparison.compare_record(rec, _model(), "D", "C")["groups"]]
    assert "emf_peak" not in keys and "emf_rms" not in keys
    assert "loss" in keys


def test_free_run_without_a_noload_duty_offers_to_create_one():
    doc = _cfg_doc()
    doc["duties"] = doc["duties"][:1]
    m = model_source.from_docs({}, doc, {}, LIB)
    rec = _record("free_run", rows=[{"rpm": 2000, "v_ll_pp_v": 160}, {"rpm": 5000, "v_ll_pp_v": 400}])
    out = comparison.compare_record(rec, m, "D", "C")
    first = out["groups"][0]["rows"][0]
    assert first["status"] == "no_model"
    body = first["action"]["body"]
    # 0.1 A (the duty API refuses 0; exactly 0.1 A reads back as a no-load point), 0 deg, a test point
    assert body["die"] == "D" and body["duty"]["rpm"] == 5000 and body["duty"]["current_arms"] == 0.1
    assert body["duty"]["gamma_deg"] == 0.0 and body["duty"]["kind"] == "test"


def test_load_rows_match_a_duty_or_offer_to_create_it():
    rec = _record("load", rows=[{"rpm": 3030, "i_phase_a": 101, "torque_nm": 29.0, "eff_pct": 94.0},
                                {"rpm": 1000, "i_phase_a": 50, "torque_nm": 10.0}])
    out = comparison.compare_record(rec, _model(), "D", "C")
    hit, miss = out["groups"]
    t = hit["rows"][0]
    assert t["key"] == "torque" and t["model"] == 30.0 and t["delta_pct"] == pytest.approx((30 - 29) / 29 * 100)
    assert hit["rows"][1]["model"] == pytest.approx(95.0)
    assert miss["rows"][0]["status"] == "no_model"
    assert miss["rows"][0]["action"]["body"]["duty"]["rpm"] == 1000.0


def test_a_row_without_a_simulation_point_keeps_everything_the_bench_measured():
    rec = _record("load", rows=[{"rpm": 1000, "i_phase_a": 50, "torque_nm": 10.0, "eff_pct": 90.0, "temp_winding_c": 62.0,
                                 "temp_magnet_c": 40.0, "j_a_mm2": 9.8, "time_min": 5.0, "duration_s": 300}])
    group = comparison.compare_record(rec, _model(), "D", "C")["groups"][0]
    rows = {r["key"]: r for r in group["rows"]}
    assert {"torque", "eff", "t_winding", "t_magnet", "j_coil"} <= set(rows)
    assert rows["t_winding"]["measured"] == 62.0 and rows["t_winding"]["model"] is None and rows["t_winding"]["status"] == "no_model"
    assert rows["t_magnet"]["measured"] == 40.0 and rows["t_winding"]["extra"]["duration_s"] == 300
    assert group["params"]["point"] == group["label"] == "5 min · 1000 rpm · 50 A"    # what the web's tests.group.load_point prints
    # a row with no temperature gets no empty temperature row
    bare = comparison.compare_record(_record("load", rows=[{"rpm": 1000, "torque_nm": 10.0}]), _model(), "D", "C")["groups"][0]
    assert [r["key"] for r in bare["rows"]] == ["torque"] and bare["params"]["point"] == "1000 rpm"



def test_a_dc_side_efficiency_is_the_system_efficiency_never_compared_with_the_motor():
    # 30 N*m at 3000 rpm = 9424.8 W shaft; 48 V x 220 A = 10560 W DC in -> 89.25 % system efficiency
    row = {"rpm": 3000, "i_phase_a": 100, "torque_nm": 30.0, "v_dc_v": 48.0, "i_dc_a": 220.0}
    sys_pct = 30.0 * 3000 * math.pi / 30.0 / (48.0 * 220.0) * 100
    rec = _record("load", rows=[row])
    rows = {r["key"]: r for r in comparison.compare_record(rec, _model(), "D", "C")["groups"][0]["rows"]}
    assert "eff" not in rows                                     # no motor efficiency was measured
    s = rows["eff_system"]
    assert s["measured"] == pytest.approx(sys_pct) and s["measured"] == pytest.approx(89.25, abs=0.01)
    assert s["model"] is None and s["delta_pct"] is None and s["status"] == "info"
    # with the duty's controller record stored, it is compared with ITS wall-to-shaft efficiency
    stored = {"rated": {"controller": {"efficiency": {"wall_to_shaft": 0.91}}}}
    m = model_source.from_docs({}, _cfg_doc(), stored, LIB)
    s = {r["key"]: r for r in comparison.compare_record(rec, m, "D", "C")["groups"][0]["rows"]}["eff_system"]
    assert s["model"] == pytest.approx(91.0) and s["delta_pct"] == pytest.approx((91.0 - sys_pct) / sys_pct * 100)
    # a measured motor efficiency is still compared with the motor's
    both = _record("load", rows=[{**row, "eff_pct": 94.0}])
    r2 = {r["key"]: r for r in comparison.compare_record(both, _model(), "D", "C")["groups"][0]["rows"]}
    assert r2["eff"]["model"] == pytest.approx(95.0) and r2["eff_system"]["status"] == "info"


def test_a_load_sweep_carries_every_row_as_a_series_for_the_chart():
    # rows given out of order; the 3030 rpm / 101 A row matches the stored duty (30 N*m, 95 %), the others have no model
    rows = [{"rpm": 1000, "i_phase_a": 50, "torque_nm": 10.0, "v_dc_v": 48.0, "i_dc_a": 20.0, "temp_housing_c": 31.0},
            {"rpm": 3030, "i_phase_a": 101, "torque_nm": 29.0, "eff_pct": 94.0, "temp_housing_c": 45.0},
            {"rpm": 2000, "i_phase_a": 70, "torque_nm": 20.0}]
    out = comparison.compare_record(_record("load", rows=rows), _model(), "D", "C")
    q = {x["key"]: x for x in out["series"]["quantities"]}
    assert out["series"]["x"] == "rpm" and len(out["groups"]) == 3                 # the per-point tables are unchanged
    assert [p["rpm"] for p in q["torque"]["points"]] == [1000, 2000, 3030]       # sorted by rpm
    last = q["torque"]["points"][-1]
    assert last["measured"] == 29.0 and last["model"] == 30.0 and last["delta_pct"] == pytest.approx((30 - 29) / 29 * 100)
    assert q["torque"]["points"][0]["model"] is None                             # no model point: no model value
    assert [p["rpm"] for p in q["eff"]["points"]] == [3030] and q["eff"]["points"][0]["model"] == pytest.approx(95.0)
    assert [p["measured"] for p in q["i_dc"]["points"]] == [20.0]                # only the row that has it
    assert q["p_dc"]["points"][0]["measured"] == pytest.approx(960.0)
    assert q["p_shaft"]["points"][0]["measured"] == pytest.approx(10.0 * 1000 * math.pi / 30.0)
    assert q["p_shaft"]["points"][-1]["model"] == pytest.approx(30.0 * 3030 * math.pi / 30.0)
    assert [(p["rpm"], p["measured"]) for p in q["t_housing"]["points"]] == [(1000, 31.0), (3030, 45.0)]
    assert "t_winding" not in q and "t_magnet" not in q                           # nothing measured or modelled: dropped
    assert all(p["measured"] is not None or p["model"] is not None for x in q.values() for p in x["points"])
    # the raw rows for the per-speed plots (torque / loss / efficiency against torque or current), model only where matched
    pts = out["series"]["points"]
    assert [(p["rpm"], p["current"], p["torque"], p["v_dc"], p["i_dc"]) for p in pts] == [
        (1000, 50, 10.0, 48.0, 20.0), (3030, 101, 29.0, None, None), (2000, 70, 20.0, None, None)]
    assert pts[1]["model"]["torque"] == 30.0 and pts[0]["model"] == {} and pts[2]["model"] == {}
    # no rows with anything to plot -> no series at all; the other kinds do not carry one
    assert comparison.compare_record(_record("load", rows=[{"rpm": 1000}]), _model(), "D", "C")["series"] is None
    assert "series" not in comparison.compare_record(_free_run_rec(), _model(), "D", "C")


# ── 3-D end effect on the model ──────────────────────────────────────────────────────────────

def _free_run_rec():
    rows = [{"rpm": n, "shaft_power_w": p, "v_ll_pp_v": 2 * 0.04 * n, "v_ll_rms_v": 0.04 * n / math.sqrt(2)}
            for n, p in FREE_RUN]
    return _record("free_run", conditions={"ambient_c": 25.0, "magnet_temp_c": 60.0}, rows=rows)


def test_free_run_emf_carries_the_stage_a_flux_factor_and_says_so():
    m = model_source.from_docs({}, _cfg_doc(), {}, LIB, end3d={"k_flux": 0.95})
    assert m["end3d"]["k_flux"] == 0.95 and m["end3d"]["source"] == "Stage A"
    out = comparison.compare_record(_free_run_rec(), m, "D", "C")
    g = {x["key"]: x for x in out["groups"]}
    pk = [r for r in g["emf_peak"]["rows"] if r["params"]["rpm"] == 3000][0]
    rms = [r for r in g["emf_rms"]["rows"] if r["params"]["rpm"] == 3000][0]
    assert pk["model"] == pytest.approx(120.0 * 0.95)
    assert pk["extra"]["corrected"] is True and "model_2d" not in pk["extra"] and "k_3d" not in pk["extra"]
    assert rms["model"] == pytest.approx(84.0 * 0.95)
    assert "stored point within 10 K, compared directly" in pk["detail"] and pk["detail"].endswith("corrected")
    # the stored no-load point is at the bench temperature: compared directly, no temperature clause
    assert g["emf_peak"]["basis"] == "magnets at 60 C, corrected"
    assert g["emf_peak"]["basis_key"] == "emf_3d" and pk["extra"]["emf_temp_basis"] == "stored_point"
    # losses are not scaled by the flux factor
    loss = [r for r in g["loss"]["rows"] if r["params"]["rpm"] == 3000][0]
    assert loss["extra"]["em_w"] == pytest.approx(210 + 105 + 52 + 40)
    assert "2-D" not in g["loss"]["basis"] and "3-D" not in g["loss"]["basis"]


def test_without_a_factor_the_value_stays_and_says_not_corrected_yet():
    out = comparison.compare_record(_free_run_rec(), _model(), "D", "C")
    g = {x["key"]: x for x in out["groups"]}
    pk = [r for r in g["emf_peak"]["rows"] if r["params"]["rpm"] == 3000][0]
    assert pk["model"] == pytest.approx(120.0) and pk["extra"]["corrected"] is False
    assert pk["detail"].endswith("not corrected yet")
    assert g["emf_peak"]["basis"].endswith("not corrected yet")


def test_the_passport_stored_with_a_duty_is_used_when_none_is_resolved():
    doc = _cfg_doc()
    doc["duties"][0]["summary"]["end3d"] = {"k_flux": 0.9}
    m = model_source.from_docs({}, doc, {}, LIB)
    assert m["end3d"]["k_flux"] == 0.9 and "stored with the duty" in m["end3d"]["source"]
    # an absurd factor is not a passport (outside end3d_factors.FACTOR_BAND = (0.5, 1.5)); a factor above 1 inside the
    # band is a real correction and is kept (EMF audit 2026-11-07)
    assert model_source.factors_from_end3d({"k_flux": 1.6})["k_flux"] is None
    assert model_source.factors_from_end3d({"k_flux": 1.4})["k_flux"] == 1.4


def test_torque_carries_the_torque_factor_k_t_else_the_flux_factor():
    rec = _record("load", rows=[{"rpm": 3000, "i_phase_a": 100, "torque_nm": 29.0}])
    flux = model_source.from_docs({}, _cfg_doc(), {}, LIB, end3d={"k_flux": 0.95})
    t = comparison.compare_record(rec, flux, "D", "C")["groups"][0]["rows"][0]
    assert t["model"] == pytest.approx(30.0 * 0.95) and t["detail"].endswith("corrected") and t["extra"]["corrected"] is True
    meas = model_source.from_docs({}, _cfg_doc(), {}, LIB, end3d={"k_flux": 0.95, "k_T": 0.98})
    t = comparison.compare_record(rec, meas, "D", "C")["groups"][0]["rows"][0]
    assert t["model"] == pytest.approx(30.0 * 0.98) and t["detail"].endswith("corrected")
    grp = comparison.compare_record(rec, meas, "D", "C")["groups"][0]
    assert grp["basis"] == "torque and efficiency on the corrected shaft power"
    # the motor efficiency is formed on the corrected shaft power (T * omega * k_T), the stored losses as they are
    rec2 = _record("load", rows=[{"rpm": 3000, "i_phase_a": 100, "torque_nm": 29.0, "eff_pct": 94.0}])
    eff = comparison.compare_record(rec2, meas, "D", "C")["groups"][0]["rows"][1]
    pm = 30.0 * 3000 * math.pi / 30.0 * 0.98
    assert eff["model"] == pytest.approx(100.0 * pm / (pm + 500.0)) and eff["model"] < 95.0
    # without a factor the stored (uncorrected) efficiency stays, and the row says so
    plain = comparison.compare_record(rec2, _model(), "D", "C")["groups"][0]["rows"][1]
    assert plain["model"] == pytest.approx(95.0) and plain["detail"].endswith("not corrected yet")
    # a factor but a duty that lacks the rotor power or the losses: no value, never the uncorrected one
    doc = _cfg_doc()
    del doc["duties"][0]["summary"]["P_mech_W"]
    bare = model_source.from_docs({}, doc, {}, LIB, end3d={"k_flux": 0.95, "k_T": 0.98})
    none = comparison.compare_record(rec2, bare, "D", "C")["groups"][0]["rows"][1]
    assert none["model"] is None


def test_generator_efficiency_is_formed_on_the_corrected_shaft_power():
    # T 87.43 N*m (uncorrected) at 3023 rpm, factor 0.9502: corrected shaft power 26.30 kW, terminal power 25.01 kW,
    # total loss 1289 W -> 95.1 %, not the 95.34 % of the uncorrected rotor power
    omega = 3023 * math.pi / 30.0
    doc = {"winding": {"star_delta": "star"}, "duties": [{"name": "gen", "rpm": 3023, "current_arms": 60, "mode": "generator",
           "summary": {"rpm": 3023, "I_phase_rms_A": 60, "T_em_avg_Nm": 87.43, "op_mode": "generator",
                       "P_mech_W": 87.43 * omega, "P_loss_total_W": 1289.0, "efficiency": 0.9534}}]}
    rec = _record("load", rows=[{"rpm": 3023, "i_phase_a": 60, "torque_nm": 80.0, "eff_pct": 95.0}])
    m = model_source.from_docs({}, doc, {}, LIB, end3d={"k_flux": 0.9502})
    eff = comparison.compare_record(rec, m, "D", "C")["groups"][0]["rows"][1]
    assert eff["key"] == "eff" and eff["model"] == pytest.approx(95.1, abs=0.05)
    assert abs(eff["model"] - 95.34) > 0.2
    # the chart's model side carries the same number
    assert comparison.compare_record(rec, m, "D", "C")["series"]["quantities"][1]["points"][0]["model"] == pytest.approx(eff["model"])


def test_inductance_and_resistance_take_no_flux_factor():
    m = model_source.from_docs({}, _cfg_doc(), {}, LIB, end3d={"k_flux": 0.9})
    rec = _record("parameters", conditions={"rotor": "in"}, leads=LEADS_10MM2,
                  resistance={"temp_c": R_TEMP_C, "pairs": [{"pair": p, "value_mohm": v}
                                                            for p, v in zip(("1-2", "2-3", "1-3"), R_PAIRS_MOHM)]},
                  inductance={"freq_hz": 100, "pairs": [{"pair": p, "value_uh": v}
                                                        for p, v in zip(("1-2", "3-2", "1-3"), L_PAIRS_UH)]})
    g = {x["key"]: x for x in comparison.compare_record(rec, m, "D", "C")["groups"]}
    assert g["resistance"]["rows"][0]["model"] == pytest.approx(19.424, abs=0.001)
    ls = {r["key"]: r for r in g["inductance"]["rows"]}
    assert ls["l_sum"]["model"] == pytest.approx(105.0) and "2-D" not in ls["l_sum"]["detail"]
    assert g["inductance"]["basis"] == "no end-winding inductance"


def test_resolve_end3d_looks_the_passport_up_by_the_configuration_geometry(monkeypatch):
    from motor_ai_sim.routes import simulation as sim
    seen = {}
    monkeypatch.setattr(sim, "_geometry_fingerprint", lambda geo=None: seen.setdefault("geo", geo) and "fp1")
    monkeypatch.setattr(sim, "_end3d_lookup", lambda fp, geo=None, exact=False: {"k_flux": 0.93} if fp == "fp1" else None)
    die = {"geometry": {"motor_length": 20.0, "wire_height": 1.0}}
    got = model_source.resolve_end3d(die, {"geometry_overrides": {"motor_length": 25.0, "wire_height": None}})
    assert got == {"k_flux": 0.93}
    assert seen["geo"]["motor_length"] == 25.0 and seen["geo"]["wire_height"] == 1.0


# ── validation is loud ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("body, msg", [
    ({"kind": "parameters", "date": "2026-13-01", "weight": [{"mass_g": 1}]}, "date"),
    ({"kind": "parameters", "date": "2026-01-15"}, "at least one"),
    ({"kind": "free_run", "date": "2026-01-15", "rows": [{"rpm": "abc"}]}, "not a number"),
    ({"kind": "free_run", "date": "2026-01-15", "rows": [{"rpm": -5}]}, "outside"),
    ({"kind": "load", "date": "2026-01-15", "rows": []}, "at least one row"),
    ({"kind": "x", "date": "2026-01-15"}, "kind"),
    ({"kind": "parameters", "date": "2026-01-15", "resistance": {"pairs": [{"pair": "1 2 3", "value_mohm": 1}]}},
     "terminal pair"),
    ({"kind": "parameters", "date": "2026-01-15", "weight": [{"mass_g": 1}], "leads": {"length_mm": 200}}, "AWG"),
])
def test_bad_input_is_refused_with_the_field_named(body, msg):
    with pytest.raises(models.TestInputError, match=msg):
        models.normalize(body, who="x@example.test")


# ---------------------------------------------------------------------------
# the rotor-out inductance from a <config>-stator-only sibling (2026-10-31, G2-L40)
# ---------------------------------------------------------------------------

def _so_doc(parts=None, materials=None, ld=0.4969, lq=0.497):
    return {"winding": {"star_delta": "star"}, "parts": parts or {}, "materials": materials or {},
            "duties": [{"name": "stator-only", "current_arms": 1.0,
                        "summary": {"Ld_inc_mH": ld, "Lq_inc_mH": lq, "I_phase_rms_A": 1.0,
                                    "ldq_method": "differential (tangent reluctivity)"}}]}


def test_stator_only_sibling_with_excluded_rotor_is_the_rotor_out_reference():
    ref = model_source.stator_only_from_doc(_so_doc(parts={"magnet": "excluded", "rotor_core": "excluded"}),
                                            "G2-L40-stator-only")
    assert ref["duty"] == "G2-L40-stator-only / stator-only"
    assert ref["ld_mh"] == pytest.approx(0.4969) and ref["lq_mh"] == pytest.approx(0.497)
    assert ref["connection"] == "star" and ref["current"] == 1.0
    # star: L line-line = Ld + Lq (no saliency without a rotor)
    ld, lq = C.model_ldq_line(ref["ld_mh"], ref["lq_mh"], "star")
    assert (ld + lq) * 1000.0 == pytest.approx(993.9, abs=0.1)


def test_stator_only_sibling_filed_with_air_parts_still_counts():
    ref = model_source.stator_only_from_doc(_so_doc(materials={"magnet": "air", "rotor_core": "air"}), "L50-stator-only")
    assert ref is not None and ref["duty"] == "L50-stator-only / stator-only"


def test_a_sibling_that_still_has_its_rotor_is_not_a_rotor_out_reference():
    assert model_source.stator_only_from_doc(_so_doc(parts={"magnet": "excluded"}), "x") is None
    assert model_source.stator_only_from_doc(_so_doc(), "x") is None
    assert model_source.stator_only_from_doc(_so_doc(parts={"magnet": "excluded", "rotor_core": "excluded"}, ld=None),
                                             "x") is None


# ---------------------------------------------------------------------------
# no-load cogging in Tests (owner 2026-10-31: «он должен быть в тестах»)
# ---------------------------------------------------------------------------

def _cog_rec(cogging):
    return models.normalize({"kind": "parameters", "date": "2026-10-31", "title": "cogging",
                             "conditions": {"rotor": "in", "magnet_temp_c": 20}, "cogging": cogging}, who="t@x")


def test_a_cogging_entry_is_a_measurement_or_an_explicit_pending_check():
    assert _cog_rec({"pkpk_nm": 3.6, "magnet_temp_c": 22})["cogging"] == {"pkpk_nm": 3.6, "magnet_temp_c": 22.0}
    assert _cog_rec({"pending": True})["cogging"] == {"pending": True}
    with pytest.raises(models.TestInputError):
        _cog_rec({"magnet_temp_c": 22})


def test_cogging_row_compares_the_bench_with_the_configuration_block():
    model = model_source.from_docs({}, {"cogging": {"pkpk_Nm": 4.745, "magnet_temp_c": 20.0, "fundamental_order": 12,
                                                    "dominant_order": 6}, "duties": []}, {}, {})
    assert model["cogging"]["pkpk_nm"] == pytest.approx(4.745)
    out = comparison.compare_record(_cog_rec({"pkpk_nm": 3.6}), model, "CILN28", "G2-L40")
    g = [x for x in out["groups"] if x["key"] == "cogging"][0]
    r = g["rows"][0]
    assert r["measured"] == 3.6 and r["model"] == pytest.approx(4.745) and r["status"] == "ok"
    assert r["delta_pct"] == pytest.approx(C.delta_pct(4.745, 3.6))
    pend = comparison.compare_record(_cog_rec({"pending": True}), model, "CILN28", "G2-L40")
    r = [x for x in pend["groups"] if x["key"] == "cogging"][0]["rows"][0]
    assert r["measured"] is None and r["model"] == pytest.approx(4.745) and r["extra"]["pending"] is True


def test_a_record_without_a_cogging_entry_gets_no_cogging_group():
    model = model_source.from_docs({}, {"cogging": {"pkpk_Nm": 4.745}, "duties": []}, {}, {})
    rec = models.normalize({"kind": "parameters", "date": "2026-10-31", "title": "r",
                            "resistance": {"temp_c": 21.7, "pairs": [{"pair": "1-2", "value_mohm": 140}]}}, who="t@x")
    assert not [g for g in comparison.compare_record(rec, model, "d", "c")["groups"] if g["key"] == "cogging"]


def test_system_efficiency_of_a_generator_row_stays_under_100_and_a_timed_row_says_its_minute():
    # 100 N*m at 3000 rpm = 31416 W on the shaft, 600 V x 47.6 A = 28560 W on the DC link: generating
    row = {"rpm": 3000, "torque_nm": 100.0, "v_dc_v": 600.0, "i_dc_a": 47.6, "time_min": 12}
    rec = _record("load", rows=[row])
    cmp = comparison.compare_record(rec, _model(), "D", "C")
    group = cmp["groups"][0]
    rows = {r["key"]: r for r in group["rows"]}
    assert rows["eff_system"]["measured"] == pytest.approx(28560 / (100 * 3000 * math.pi / 30) * 100)
    assert rows["eff_system"]["measured"] < 100
    assert group["label"].startswith("12 min · 3000 rpm")
    assert cmp["series"]["points"][0]["time_min"] == 12


def test_a_load_row_keeps_its_current_density_and_shows_it():
    rec = _record("load", rows=[{"rpm": 3000, "torque_nm": 103.4, "time_min": 44, "j_a_mm2": 18.8}])
    assert rec["rows"][0]["j_a_mm2"] == pytest.approx(18.8)
    cmp = comparison.compare_record(rec, _model(), "D", "C")
    rows = {r["key"]: r for r in cmp["groups"][0]["rows"]}
    assert rows["j_coil"]["measured"] == pytest.approx(18.8)
    assert rows["j_coil"]["unit"] == "A/mm²"


def test_the_per_mass_columns_prefer_the_weighed_motor_then_cad_then_active():
    weighed = {"tests": [{"date": "2026-10-26", "conditions": {"rotor": "in"}, "weight": [{"what": "motor as photographed", "mass_g": 9400.0}]},
                         {"date": "2026-11-05", "conditions": {"rotor": "out"}, "weight": [{"what": "stator, bare", "mass_g": 3351.5}]}]}
    cad = {"mass": {"full_kg": 9.72, "active_kg": 7.33, "partial": False}}
    assert comparison.motor_mass(weighed, cad) == {"kg": 9.4, "basis": "weighed"}
    stated = {"tests": [{"date": "2026-11-02", "conditions": {"rotor": "in"}, "weight": [{"what": "motor, owner's figure, not weighed", "mass_g": 9000.0}]}]}
    assert comparison.motor_mass(stated, cad) == {"kg": 9.0, "basis": "stated"}
    assert comparison.motor_mass({"tests": []}, cad) == {"kg": 9.72, "basis": "cad"}
    assert comparison.motor_mass({"tests": []}, {"mass": {"full_kg": 2.23, "active_kg": 2.23, "partial": True}}) == {"kg": 2.23, "basis": "active"}
    assert comparison.motor_mass({"tests": []}, {}) is None


def test_noload_loss_includes_the_stored_ac_copper():
    # G2 audit 2026-11-16: the no-load AC copper (strand eddy) is part of the no-load loss; it scales like the solid eddy
    ref = {"rpm": 1000.0, "hyst": 10.0, "eddy": 5.0, "excess": 2.0, "p_solid": 1.0, "p_cu_ac": 3.0}
    out = C.noload_em_loss_at(2000.0, ref, ratio=1.1)
    assert out["copper"] == pytest.approx(3.0 * 4 * 1.21)
    assert out["em"] == pytest.approx(out["core"] + out["solid"] + out["copper"])
    # an older reference without the field gives the same numbers as before
    old = dict(ref); old.pop("p_cu_ac")
    o = C.noload_em_loss_at(2000.0, old, ratio=1.1)
    assert o["copper"] == 0.0 and o["em"] == pytest.approx(o["core"] + o["solid"])
