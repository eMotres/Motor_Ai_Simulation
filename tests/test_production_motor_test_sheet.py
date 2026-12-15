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
    assert "no no-load result stored" in r2["emf"]["missing"]["en"] and "phase resistance" in r2["coil_r"]["missing"]["en"]


def test_without_a_no_load_result_the_emf_is_missing_never_a_loaded_duty():
    """2026-12-15: a loaded duty's no-load Kv is not a no-load result; with none stored the sheet says so."""
    cfg = _cfg()
    cfg["duties"][0]["summary"] = {"KV_noload_rpm_per_V_line": 100.0, "magnet_temp_used_c": 100.0}
    r = _rows(_sheet(cfg=cfg, model=_model(noload=[])))
    assert r["emf"]["value"] is None and "no no-load result stored" in r["emf"]["missing"]["en"] and "无已存空载结果" in r["emf"]["missing"]["zh"]
    assert r["kv_kt"]["value"] is None and r["kv_kt"]["missing"]


def test_low_power_motor_loaded_duty_is_not_no_load():
    """A generator duty at 0.3 A (rated below 0.5 A) is a LOADED point: the no-load list takes only the stored no-load duty."""
    from motor_ai_sim.motor_tests import model_source as MS
    assert not MS.is_noload_duty("generator 1900", 0.3) and not MS.is_noload_duty("rated", 0.45)
    assert MS.is_noload_duty("rated", 0.0) and MS.is_noload_duty("test 2000 rpm", 0.1) and MS.is_noload_duty("no-load 2000 rpm", 0.1)
    assert MS.is_noload_duty("open circuit", None) and not MS.is_noload_duty("rated", None)
    s = lambda name, rpm, cur, v: {"name": name, "rpm": rpm, "current_arms": cur,                                         # noqa: E731
                                   "summary": {"V_line_peak_V": v, "I_phase_rms_A": cur, "magnet_temp_used_c": 20.0}}
    cfg = {"winding": {"star_delta": "star"}, "duties": [s("generator", 1900, 0.3, 74.1), s("no load", 2000, 0.0, 75.0)]}
    model = MS.from_docs({"geometry": {"num_slots": 12, "num_poles": 14}}, cfg, {}, {}, end3d=None)
    assert [r["duty"] for r in model["noload"]] == ["no load"]
    cfg_only_loaded = {"winding": {"star_delta": "star"}, "duties": [s("generator", 1900, 0.3, 74.1)]}
    assert MS.from_docs({"geometry": {"num_slots": 12, "num_poles": 14}}, cfg_only_loaded, {}, {}, end3d=None)["noload"] == []


def test_bench_point_current_classes():
    from motor_ai_sim.motor_tests import comparison as CMP
    assert CMP.gamma_for(None, 0.0)[1] == "no-load point" and CMP.gamma_for(None, 0.1)[1] == "no-load point"
    model = {"duties": [{"name": "gen", "current": 0.3, "gamma_deg": -20.0}]}
    assert CMP.gamma_for(model, 0.3) == (-20.0, "duty 'gen' (0.3 A)")           # a 0.3 A point copies the 0.3 A duty, not 0 deg
    act = CMP._create_duty("D", "C", rpm=1900, current=0.3, model=model)["body"]["duty"]
    assert act["name"] == "test 1900 rpm 0.3 A" and act["current_arms"] == 0.3
    nl = CMP._create_duty("D", "C", rpm=2000, current=0.0, model=model)["body"]["duty"]
    assert nl["name"] == "test 2000 rpm no-load" and nl["current_arms"] == 0.1 and nl["gamma_deg"] == 0.0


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


# ── rows chosen per production and the winding connection (TASK_motor_test_sheet_per_production.md) ─────────────────────────────

SEVEN = {"off": ["inductance", "dielectric", "kv_kt"], "notes": {"insulation": "500 V DC, then repeated after the run"}}


def test_no_setting_is_the_sheet_as_before():
    base = _sheet()
    for st in (None, {}, {"off": [], "notes": {}}):
        s = _sheet(settings=st)
        assert s["rows"] == base["rows"] and s["notes"] == base["notes"] and s["warnings"] == base["warnings"]
        assert "not_requested" not in s and not any("note" in r for r in s["rows"])
    assert [r["no"] for r in base["rows"]] == list(range(1, 11))
    assert "Do test 5 before test 7." in base["warnings"][0]["en"] and "第 5 项须在第 7 项之前完成" in base["warnings"][0]["zh"]


def test_rows_off_are_absent_numbered_and_listed():
    s = _sheet(settings=SEVEN)
    r = _rows(s)
    assert [x["key"] for x in s["rows"]] == ["coil_r", "line_r", "insulation", "rotation", "emf", "run", "mass"]
    assert [x["no"] for x in s["rows"]] == list(range(1, 8))
    assert [x["key"] for x in s["not_requested"]] == SEVEN["off"]
    assert s["notes"][0]["en"].startswith("3 standard checks not requested for this motor: Inductance") and "本电机不要求 3 项" in s["notes"][0]["zh"]
    assert r["insulation"]["note"] == SEVEN["notes"]["insulation"]
    assert "Do test 3 before test 5." in s["warnings"][0]["en"]                # insulation (3) before the back-EMF (5)
    assert r["line_r"]["method"]["en"].startswith("as no. 1;")
    s2 = _sheet(settings={"off": ["coil_r"]})
    assert "4-wire ohmmeter" in _rows(s2)["line_r"]["method"]["en"]           # "as no. 1" would point at nothing


def test_rows_off_in_the_files(tmp_path):
    from openpyxl import load_workbook
    from motor_ai_sim.production import motor_test_sheet_export as X
    s = dict(_sheet(settings=SEVEN), revision="1.0", generated_at="2026-12-15")
    cells = [str(c.value) for row in load_workbook(io.BytesIO(X.build_workbook(s))).active.iter_rows() for c in row if c.value is not None]
    assert not any(c.startswith("Inductance") or c.startswith("Dielectric") or c.startswith("Kv and Kt") for c in cells)
    assert any("not requested for this motor" in c for c in cells)
    assert any("Note / 备注: 500 V DC" in c for c in cells)
    assert any("oscilloscope pictures of test 5" in c for c in cells)
    assert any(c.startswith("Winding: star connection, 2S = 2 coils per phase") for c in cells)
    off_emf = dict(_sheet(settings={"off": ["emf", "kv_kt"]}), revision="1.0", generated_at="2026-12-15")
    assert X.send_back(off_emf) == X.SEND_BACK_NO_EMF
    try:
        from motor_ai_sim.production.process_pdf import _register_cjk_font
        _register_cjk_font()
    except Exception:                                                         # noqa: BLE001
        pytest.skip("no CJK font / ReportLab here")
    assert X.build_pdf(s)[:5] == b"%PDF-"


@pytest.mark.parametrize("bad", [{"off": ["nope"]}, {"off": list(TS.STANDARD_ROWS)}, {"off": ["emf"]}, {"notes": {"run": "x" * 301}},
                                 {"off": "inductance"}, {"notes": {"run": 5}}])
def test_bad_settings_are_refused(bad):
    with pytest.raises(ValueError):
        TS.clean_settings(bad)


def _phasor_sums(w, geo):
    """The sum of the coil EMF phasors of each parallel path, from the coils' slot positions and signs alone."""
    import cmath
    S, pp = geo["num_slots"], geo["num_poles"] // 2
    out = {}
    for letter, paths in w["phases"].items():
        out[letter] = [sum((1 if c["sign"] == "+" else -1) * cmath.exp(1j * math.radians(pp * 360.0 / S * (c["slots"][0] - 1)))
                           for c in path) for path in paths]
    return out


def test_winding_links_series():
    w = _sheet()["winding"]
    assert (w["label"], w["coils_per_phase"], w["n_series"], w["n_parallel"], w["missing"]) == ("2S", 2, 2, 1, None)
    coils = [c["coil"] for paths in w["phases"].values() for path in paths for c in path]
    assert sorted(coils) == list(range(1, 7))                                 # 12 slots: 6 coils, each in one phase once
    assert all(len(paths) == 1 and len(paths[0]) == 2 for paths in w["phases"].values())


def test_winding_links_parallel_paths_link_the_same_flux():
    geo = {"num_slots": 24, "num_poles": 28}
    w = TS.winding_links(geo, {"star_delta": "delta", "n_parallel": 2})
    assert (w["label"], w["connection"], w["missing"]) == ("2S-2P", "delta", None)
    for letter, sums in _phasor_sums(w, geo).items():
        assert len(sums) == 2 and abs(sums[0] - sums[1]) < 1e-9, letter       # balanced: no circulating current
        assert abs(sums[0]) > 1.0
    lines = TS.winding_text(w)
    assert lines[1]["en"].startswith("Phase U: path 1: C") and "the paths in parallel" in lines[1]["en"]


def test_winding_links_say_what_is_missing():
    assert "slot and pole" in TS.winding_links({}, {})["missing"]["en"]
    assert "do not divide" in TS.winding_links({"num_slots": 12, "num_poles": 14}, {"n_parallel": 3})["missing"]["en"]
    assert "single-layer" in TS.winding_links({"num_slots": 12, "num_poles": 14}, {"layers": 2})["missing"]["en"]
    m = TS.winding_links({"num_slots": 18, "num_poles": 16}, {"n_parallel": 3})["missing"]   # 3 coils of different phase angle
    assert "whole winding sections (1 section)" in m["en"]                    # no balanced 3P split: said, not guessed


@pytest.fixture()
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from motor_ai_sim import auth, users as U
    from motor_ai_sim.api import app
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-motor-test-sheet-rows-1234")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"admin@example.com"})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setenv("ADMIN_AUDIT_FILE", str(tmp_path / "admin_audit.jsonl"))
    U.create_user("admin@example.com", "password-admin", role="admin", name="Admin")
    U.create_user("eng@example.com", "password-eng", role="engineer", name="Engineer")
    U.create_user("oem@example.com", "password-oem", role="oem", name="Factory")
    U.set_nda("oem@example.com", True, "2026-10-01", by="admin@example.com")
    h = {e: {"Authorization": f"Bearer {U.issue_token(e)}"} for e in ("admin@example.com", "eng@example.com", "oem@example.com")}
    client = TestClient(app)
    r = client.post("/api/admin/production/D/M1", headers=h["admin@example.com"], json={
        "title": {"en": "Motor", "zh": "电机", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}},
        "order_quantity": 2, "product_type": "motor",
        "members": [{"email": "eng@example.com", "role": "engineer"}, {"email": "oem@example.com", "role": "oem"}]})
    assert r.status_code == 200, r.text
    return client, h


def test_settings_route_editor_sets_factory_reads(api):
    from motor_ai_sim.production import store
    client, h = api
    url = "/api/production/D/M1/motor_test_sheet/settings"
    got = client.get(url, headers=h["oem@example.com"]).json()
    assert got["off"] == [] and got["can_edit"] is False and "history" not in got and got["rows"] == list(TS.STANDARD_ROWS)
    assert client.put(url, headers=h["oem@example.com"], json=SEVEN).status_code == 403          # the factory does not choose its tests
    assert client.put(url, headers=h["eng@example.com"], json={"off": ["emf"]}).status_code == 422
    r = client.put(url, headers=h["eng@example.com"], json=SEVEN)
    assert r.status_code == 200 and r.json()["changed"] is True
    got = client.get(url, headers=h["eng@example.com"]).json()
    assert got["off"] == SEVEN["off"] and got["can_edit"] is True
    assert got["history"][-1]["by"] == "eng@example.com" and got["history"][-1]["old"] == {"off": [], "notes": {}}
    assert got["history"][-1]["new"]["off"] == SEVEN["off"]
    audit = store.audit_path("D", "M1").read_text(encoding="utf-8")
    assert "motor_test_sheet_settings" in audit
    assert client.put(url, headers=h["eng@example.com"], json=SEVEN).json()["changed"] is False   # no change, no history row
    assert len(client.get(url, headers=h["eng@example.com"]).json()["history"]) == 1


def test_checklist_item_follows_the_setting(tmp_path, monkeypatch):
    from motor_ai_sim.production import checklist, store
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    store.save_file("D", "M1", "production.json", {"die": "D", "config": "M1", "title": {"en": "M", "zh": "M"}, "product_type": "motor", "members": []})
    item = lambda: next(i for i in checklist.generate("D", "M1")["items"] if i["key"] == "sheet:motor_tests")   # noqa: E731
    before = item()
    assert "oscilloscope pictures of the back-EMF" in before["requirement"]["en"]
    store.save_file("D", "M1", "test_sheet.json", {"off": ["emf", "kv_kt"], "notes": {}})
    after = item()
    assert "oscilloscope" not in after["requirement"]["en"] and "not requested for this motor: emf, kv_kt" in after["requirement"]["en"]
    assert after["revision_hash"] != before["revision_hash"]
