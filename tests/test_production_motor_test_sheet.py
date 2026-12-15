"""The motor test sheet of a motor production (owner 2026-12-15; TASK_production_motor_tests_sheet.md).  Synthetic motors only.

Pinned: coil R without leads and line-to-line R with the two leads of the ``terminals`` block, at 20 °C; L from the simulated LCR
pair or the incremental one; back-EMF, Kv and Kt from the no-load duty x the 3-D flux factor, at the test speed and 20 °C, never
the 2-D voltage; a missing input shown as missing with its reason; a stale source duty marked; limits labelled as factory checks
and approved (2026-12-15); R, L, 500 V and mass on every sheet; a non-motor production gets no sheet; the Excel and PDF exports; the checklist
item of a motor production."""
import io
import math

import pytest

from motor_ai_sim.production import motor_test_sheet as TS

T20 = (234.5 + 20.0) / (234.5 + 120.0)


def _model(**over):
    m = {"connection": "star", "r_ref": {"duty": "rated", "r_phase_ohm": 0.1, "coil_temp_c": 120.0, "connection": "star"},
         "l_ref": {"duty": "rated", "ld_mh": 0.1, "lq_mh": 0.12, "current": 5.0, "connection": "star"},
         "noload": [{"duty": "noload", "rpm": 3000.0, "v_ll_peak": 30.0, "v_ll_rms": 21.0, "v_ll_fund_peak": 31.0,
                     "magnet_temp_c": 20.0}],
         "magnet": {"points": [(20.0, 1.2), (100.0, 1.1)]}, "mass_kg": 0.8,
         "end3d": {"k_flux": 0.9, "stale": False}}
    m.update(over)
    return m


def _cfg(*, sig="new", terminals=True, **wind):
    duty = lambda n: {"name": n, "rpm": 3000, "result": {"build_sig": sig}, "mesh": {"sim.stepsPP": 96}}   # noqa: E731
    doc = {"winding": {"star_delta": "star", "n_parallel": 1, **wind}, "duties": [duty("rated"), duty("noload")]}
    if terminals:
        doc["terminals"] = {"lead_length_mm": 100.0, "lead_awg": 22}
    return doc


DIE = {"geometry": {"num_slots": 12, "num_poles": 14, "air_gap": 0.5}}
PROD = {"order_quantity": 2, "product_type": "motor"}


def _sheet(cfg=None, model=None, die=None, **kw):
    return TS.build_sheet(die="D", config="C", cfg_doc=cfg or _cfg(), die_doc=die or DIE, production=PROD,
                          model=model or _model(), build_sigs=("new",), mass_info={"full_kg": 1.2, "active_kg": 0.8, "partial": False},
                          rated_rpm=3000, **kw)


def _rows(sheet):
    return {r["key"]: r for r in sheet["rows"]}


def test_round_wire_motor_star():
    s = _sheet()
    r = _rows(s)
    assert [x["key"] for x in s["rows"]] == ["coil_r", "line_r", "inductance", "insulation", "dielectric", "rotation", "emf", "kv_kt",
                                             "run", "mass"]
    r20 = 0.1 * T20
    assert r["coil_r"]["value"] == pytest.approx(r20 / 2)                    # 12 slots: 2 coils per phase in series
    lead = 1.724e-8 * 0.1 / 0.326e-6                                         # 100 mm of 22 AWG (0.326 mm²) at 20 °C
    assert r["line_r"]["value"] == pytest.approx(2 * r20 + 2 * lead)
    assert "two leads included" in r["line_r"]["expected"]["en"]
    assert r["inductance"]["value"] == pytest.approx(0.2) and "0.240" in r["inductance"]["expected"]["en"]
    assert s["test_speed_rpm"] == 2000
    vp = 30.0 * 2000 / 3000 * 0.9
    assert r["emf"]["value"] == pytest.approx(vp) and "3-D corrected (k 0.9000)" in r["emf"]["expected"]["en"]
    kv = 2000 / (31.0 * 2000 / 3000 * 0.9)                                    # the fundamental, 3-D corrected
    assert r["kv_kt"]["value"] == pytest.approx(kv)
    from motor_ai_sim.kv_kt import KT_TIMES_KV
    assert "Kt %.4f" % (KT_TIMES_KV / kv) in r["kv_kt"]["expected"]["en"]
    assert r["mass"]["value"] == 1.2 and "complete motor" in r["mass"]["expected"]["en"]
    assert all(r[k]["required"] for k in ("coil_r", "line_r", "inductance", "insulation", "dielectric", "mass"))
    assert r["insulation"]["limit"]["en"] == "≥ 100 MΩ" and r["dielectric"]["method"]["en"] == "500 V DC, 60 s"
    assert {x["limit_kind"] for x in s["rows"]} <= {"factory_check", "record"}
    assert "not a guaranteed value" in s["limit_label"]["en"] and s["limits"]["r_tol"] == 0.05
    assert s["warnings"][0]["en"].startswith("Open leads carry up to 18 V peak")
    assert not any(x["missing"] or x["stale"] for x in s["rows"])


def test_flat_wire_motor_delta_two_paths_magnets_scaled_to_20c():
    die = {"geometry": {"num_slots": 24, "num_poles": 28, "air_gap": 0.4}}
    model = _model(connection="delta", noload=[{"duty": "noload", "rpm": 4000.0, "v_ll_peak": 40.0, "v_ll_rms": 28.0,
                                                "v_ll_fund_peak": None, "magnet_temp_c": 100.0}])
    s = _sheet(cfg=_cfg(star_delta="delta", n_parallel=2), model=model, die=die)
    r = _rows(s)
    r20 = 0.1 * T20
    assert r["coil_r"]["value"] == pytest.approx(r20 * 4 / 4)                # 24 slots: 4 coils = 2 paths of 2
    lead = 1.724e-8 * 0.1 / 0.326e-6
    assert r["line_r"]["value"] == pytest.approx(2 / 3 * r20 + 2 * lead)     # delta: 2/3 of a winding
    vp = 40.0 * 2000 / 4000 * (1.2 / 1.1) * 0.9                               # Br at 20 °C over Br at 100 °C
    assert r["emf"]["value"] == pytest.approx(vp)
    assert "waveform peak (the fundamental is not stored)" in r["kv_kt"]["expected"]["en"]
    from motor_ai_sim.kv_kt import KT_TIMES_KV
    assert "Kt %.4f" % (KT_TIMES_KV / (2000 / vp) * math.sqrt(3)) in r["kv_kt"]["expected"]["en"]   # per winding current
    assert r["inductance"]["value"] == pytest.approx(2 * 0.1 / 3)            # the star equivalent of the delta


def test_missing_values_are_shown_missing_never_defaulted():
    s = TS.build_sheet(die="D", config="C", cfg_doc=_cfg(terminals=False), die_doc=DIE, production=PROD,
                       model=_model(end3d={"k_flux": None}, l_ref=None, mass_kg=None), build_sigs=("new",), mass_info=None,
                       rated_rpm=3000)
    r = _rows(s)
    assert r["line_r"]["value"] is None and "terminals" in r["line_r"]["missing"]["en"]
    assert "winding alone" in r["line_r"]["missing"]["en"]                   # the winding part is said, the leads are not guessed
    assert r["emf"]["value"] is None and "3-D" in r["emf"]["missing"]["en"] and "二维" in r["emf"]["missing"]["zh"]
    assert r["kv_kt"]["value"] is None and r["kv_kt"]["missing"]
    assert r["inductance"]["missing"] and r["mass"]["missing"]
    assert r["coil_r"]["value"] is not None                                   # what can be derived still is
    assert not any(w["en"].startswith("Open leads") for w in s["warnings"])
    s2 = _sheet(model=_model(noload=[], r_ref=None))
    r2 = _rows(s2)
    assert "no-load Kv" in r2["emf"]["missing"]["en"] and "phase resistance" in r2["coil_r"]["missing"]["en"]


def test_without_a_no_load_duty_the_no_load_kv_gives_the_fundamental():
    cfg = _cfg()
    cfg["duties"][0]["summary"] = {"KV_noload_rpm_per_V_line": 100.0, "magnet_temp_used_c": 100.0}
    r = _rows(_sheet(cfg=cfg, model=_model(noload=[])))
    v1 = 2000 / 100.0 * (1.2 / 1.1) * 0.9                                    # 2-D fundamental at 100 °C -> 20 °C, x k
    assert r["emf"]["value"] == pytest.approx(v1) and "fundamental (from the no-load Kv of duty rated" in r["emf"]["expected"]["en"]
    assert r["kv_kt"]["value"] == pytest.approx(2000 / v1)


def test_a_stale_or_coarse_source_duty_is_marked():
    s = _sheet(cfg=_cfg(sig="old"))
    r = _rows(s)
    assert "older build" in r["coil_r"]["stale"]["en"] and "older build" in r["emf"]["stale"]["en"]
    cfg = _cfg()
    cfg["duties"][1]["mesh"]["sim.stepsPP"] = 48
    assert "48 steps" in _rows(_sheet(cfg=cfg))["emf"]["stale"]["en"]


def test_a_non_motor_production_gets_no_sheet():
    from fastapi import HTTPException
    from motor_ai_sim.production import motor_spec_routes
    with pytest.raises(HTTPException) as e:
        motor_spec_routes._test_sheet("Thrust stand", "R09", {"product_type": "electronics"})
    assert e.value.status_code == 404 and "motor productions only" in e.value.detail


def test_exports():
    from openpyxl import load_workbook
    from motor_ai_sim.production import motor_test_sheet_export as X
    s = dict(_sheet(), revision="1.0", generated_at="2026-12-15")
    assert X.file_name(s, "xlsx") == "Motor_tests_D_C_tests_rev1.0.xlsx"
    ws = load_workbook(io.BytesIO(X.build_workbook(s))).active
    cells = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert any("Coil resistance" in c and "线圈电阻" in c for c in cells)
    assert "Motor 2 / 2 号" in cells and "Motor 3 / 3 号" not in cells           # one column per motor of the order
    try:
        from motor_ai_sim.production.process_pdf import _register_cjk_font
        _register_cjk_font()
    except Exception:                                                         # noqa: BLE001
        pytest.skip("no CJK font / ReportLab here")
    pdf = X.build_pdf(s)
    assert pdf[:5] == b"%PDF-" and len(pdf) > 5000


def test_checklist_item_for_motor_productions_only(tmp_path, monkeypatch):
    from motor_ai_sim.production import checklist, store
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    for cfg, ptype in (("M1", "motor"), ("R09", "electronics")):
        store.save_file("D", cfg, "production.json", {"die": "D", "config": cfg, "title": {"en": cfg, "zh": cfg},
                                                      "product_type": ptype, "members": []})
    keys = lambda cfg: {i["key"] for i in checklist.generate("D", cfg)["items"]}       # noqa: E731
    assert "sheet:motor_tests" in keys("M1") and "sheet:motor_tests" not in keys("R09")
