"""The production's motor specification table: duty picking, the three blocks, the marks and the Excel export (synthetic motor)."""
import io

from motor_ai_sim.production import motor_spec, motor_spec_routes, motor_spec_xlsx
from tests.test_production_access import CONFIG as PCONFIG, DIE as PDIE, prod_env  # noqa: F401  (fixture)
from tests.test_production_files import _create

DIE = {"name": "T 1", "geometry": {"num_poles": 14, "num_slots": 12, "motor_length": 12, "num_wires_per_slot": 7,
                                   "wire_width": 2.5, "wire_height": 0.6}}


def _duty(name, p_kw, t, rpm, i, steps=108, sig="sig1", **extra):
    d = {"name": name, "mode": "motor", "power_kw": p_kw, "torque_nm": t, "rpm": rpm, "current_arms": i,
         "result": {"efficiency_pct": 89.75, "loss_w": 100.4, "mass_kg": 0.095, "v_ll_peak_v": 16.83, "j_coil_a_mm2": 32.6,
                    "ripple_pct": 3.06, "kv_rpm_per_v": 91.0, "build_sig": sig},
         "summary": {"T_ripple_pct": 3.06}, "mesh": {"sim.stepsPP": steps}}
    d.update(extra)
    return d


CFG = {"winding": {"n_parallel": 2, "connection": "2S"}, "geometry_overrides": {"motor_length": 12},
       "duties": [_duty("rated", 0.88, 0.62, 13628, 48.9), _duty("peak", 1.17, 0.74, 15096, 56.6),
                  _duty("noload_1", 0.0, 0.01, 1000, 0.1, kind="test")]}


def _table(cfg=CFG, sigs=("sig1",), mass=None):
    return motor_spec.build_table(die="T 1", config="L12", die_doc=DIE, cfg_doc=cfg, build_sigs=sigs, mass_info=mass)


def _sec(t, sid):
    return next(x for x in t["sections"] if x["id"] == sid)


def _vals(section):
    return {r["key"]: r["value"] for r in section["rows"]}


def test_the_sheet_has_the_factorys_sections_labels_and_order():
    t = _table()
    assert [(x["id"], (x["title"] or {}).get("en")) for x in t["sections"]] == [("peak", "Peak"), ("optimal", "Optimal (continuous)"), ("data", "Motor data")]
    ten = ["Power (W)", "Torque (Nm)", "Rotation speed (rpm)", "Efficiency (%)", "Minimal Battery Voltage (V)", "Phase Current RMS (A)",
           "Power per mass (kW/kg)", "Torque per mass (Nm/kg)", "Losses (W)", "Phase current density (Arms/mm^2)"]
    assert [r["en"] for r in _sec(t, "peak")["rows"]] == ten and [r["en"] for r in _sec(t, "optimal")["rows"]] == ten
    assert [r["en"] for r in _sec(t, "data")["rows"]] == [
        "Motor Active material Mass (kg)", "Max Rotation Speed (rpm)", "Lamination length (mm)", "Number of poles", "Number of slots",
        "Cooling system", "Wire turns", "Wire in parallel", "Wire height (mm)", "Wire width (mm)", "Phase cross section (mm^2)",
        "Torque Pulsation (Continuous) (%)", "Motor velocity constant KV (rpm/V)"]
    assert all(r["zh"] for x in t["sections"] for r in x["rows"]) and [x["title"]["zh"] for x in t["sections"]] == ["峰值", "最佳（连续）", "电机数据"]


def test_peak_and_optimal_come_from_the_named_duties():
    t = _table()
    assert t["duties"]["peak"]["name"] == "peak" and t["duties"]["optimal"]["name"] == "rated"
    peak, rated = _vals(_sec(t, "peak")), _vals(_sec(t, "optimal"))
    assert peak["power_W"] == 1170 and peak["torque_Nm"] == 0.74 and peak["speed_rpm"] == 15096
    assert rated["i_phase_A"] == 48.9 and rated["efficiency_pct"] == 89.8 and rated["v_min_V"] == 16.8
    assert rated["j_A_mm2"] == 32.6 and rated["loss_W"] == 100.4
    assert rated["torque_per_mass_Nm_kg"] == round(0.62 / 0.095, 2)       # no CAD mass here: the active mass
    assert t["per_mass_basis"] == "active"


def test_the_full_mass_is_used_for_the_per_mass_rows_when_it_is_known():
    t = _table(mass={"full_kg": 0.5, "active_kg": 0.095, "partial": False})
    assert t["per_mass_basis"] == "full"
    assert _vals(_sec(t, "optimal"))["torque_per_mass_Nm_kg"] == round(0.62 / 0.5, 2)
    assert not any("active mass" in n["en"] for n in motor_spec.build_notes(t))


def test_motor_data_block_reads_geometry_and_winding():
    d = _vals(_sec(_table(), "data"))
    assert d["poles"] == 14 and d["slots"] == 12 and d["stack_mm"] == 12.0
    assert d["turns"] == 7 and d["wires_parallel"] == 2 and d["wire_height_mm"] == 0.6 and d["wire_width_mm"] == 2.5
    assert d["phase_section_mm2"] == round(2.5 * 0.6 * 2, 2) and d["kv_rpm_V"] == 91.0 and d["ripple_pct"] == 3.1
    assert d["active_mass_kg"] == 0.095 and d["cooling"] == "air"


def test_test_duties_never_count_and_a_missing_kind_is_an_empty_section():
    cfg = dict(CFG, duties=[_duty("peak", 1.17, 0.74, 15096, 56.6)])
    t = _table(cfg)
    assert t["duties"]["optimal"] is None and all(r["value"] is None for r in _sec(t, "optimal")["rows"])
    assert any("no stored duty" in n["en"] for n in motor_spec.build_notes(t))
    only_test = dict(CFG, duties=[CFG["duties"][2]])
    assert _table(only_test)["duties"]["peak"] is None


def test_notes_say_older_build_and_fewer_than_96_steps():
    t = _table(sigs=("other",))
    assert t["duties"]["optimal"]["older_build"] is True and _table()["duties"]["optimal"]["older_build"] is False
    assert any("older build" in n["en"] for n in motor_spec.build_notes(t))
    cfg = dict(CFG, duties=[_duty("rated", 0.88, 0.62, 13628, 48.9, steps=48), CFG["duties"][1]])
    t2 = _table(cfg)
    assert t2["duties"]["optimal"]["low_steps"] is True and t2["duties"]["peak"]["low_steps"] is False
    # the "2-D voltage" note (voltage_3d, 2026-12-15: these synthetic duties carry no 3-D factor) is pinned in test_voltage_3d.py
    notes = [n for n in motor_spec.build_notes(t2) if "Battery Voltage" not in n["en"]]
    assert len(notes) == 2 and "48 steps" in notes[0]["en"] and "96" in notes[0]["en"] and "48" in notes[0]["zh"]
    assert not [n for n in motor_spec.build_notes(_table(mass={"full_kg": 0.5, "active_kg": 0.095, "partial": False}))
                if "Battery Voltage" not in n["en"]]


def test_xlsx_is_one_vertical_table_in_the_factorys_layout():
    t = _table()
    t.update(designation="DESIG", revision="1.2", generated_at="2026-12-08")
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(motor_spec_xlsx.build_workbook(t))).active
    rows = [(r[0].value, r[1].value) for r in ws.iter_rows(max_col=2)]
    assert rows[0] == ("Motor / 电机", "DESIG") and rows[2] == ("Peak / 峰值", None)
    labels = [a for a, _b in rows]
    assert labels[3] == "Power (W) / 功率 (W)" and rows[3][1] == 1170
    # a blank row before the second and before the third part, each part titled in the same way
    assert labels[13] is None and labels[14] == "Optimal (continuous) / 最佳（连续）" and labels[15] == "Power (W) / 功率 (W)"
    assert labels[25] is None and labels[26] == "Motor data / 电机数据" and labels[27] == "Motor Active material Mass (kg) / 电机有效材料质量 (kg)"
    assert rows[27][1] == 0.095 and labels[39] == "Motor velocity constant KV (rpm/V) / 电机转速常数 KV (rpm/V)"
    fills = {ws.cell(row=r, column=1).fill.fgColor.rgb for r in (3, 15, 27)}
    assert len(fills) == 1 and all(ws.cell(row=r, column=1).font.bold for r in (3, 15, 27))
    text = "\n".join(str(v) for r in rows for v in r if v is not None)
    assert "price" not in text.lower() and "价" not in text
    assert motor_spec_xlsx.file_name(t) == "Motor_specification_T_1_L12_spec_rev1.2.xlsx"


def _route_table(monkeypatch):
    def fake(die, config, production):
        t = _table()
        t.update(die=die, config=config, designation="DESIG", revision=str(production.get("current_revision") or "1.0"), generated_at="2026-12-08")
        t["notes"] = motor_spec.build_notes(t)
        return t
    monkeypatch.setattr(motor_spec_routes, "_table", fake)


def test_routes_serve_members_and_the_factory_behind_the_nda_gate_only(prod_env, monkeypatch):
    _route_table(monkeypatch)
    _create(prod_env)
    c, base = prod_env["client"], "/api/production/%s/%s/motor_spec" % (PDIE, PCONFIG)
    r = c.get(base, headers=prod_env["engineer"])
    assert r.status_code == 200 and r.json()["duties"]["peak"]["name"] == "peak"
    assert c.get(base, headers=prod_env["admin"]).status_code == 200
    assert c.get(base, headers=prod_env["oem_nda"]).status_code == 200            # the factory, with the NDA
    assert c.get(base, headers=prod_env["non_member"]).status_code == 404
    assert c.get(base + ".xlsx", headers=prod_env["non_member"]).status_code == 404
    assert c.get(base, headers=prod_env["oem_no_nda"]).status_code in (403, 404)
    x = c.get(base + ".xlsx", headers=prod_env["engineer"])
    assert x.status_code == 200 and x.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "Motor_specification_" in x.headers["content-disposition"] and "_spec_rev" in x.headers["content-disposition"]
    assert c.post(base, headers=prod_env["engineer"], json={}).status_code in (404, 405)       # read only


def test_the_stored_motor_view_follows_the_production_not_the_catalog_grants(prod_env, monkeypatch):
    """The factory has no catalog grant on the motor: the production link is its permission, for this one motor, behind the NDA gate."""
    from motor_ai_sim.development import motors
    _create(prod_env)
    seen = {}
    monkeypatch.setattr(motor_spec_routes, "_catalog_motor", lambda die, config: ("p.yaml", {"duties": [{"name": "rated"}]}))
    monkeypatch.setattr(motors, "motor_view_for", lambda die, cfg, path, doc, authorization: seen.setdefault("v", {"die": die, "config": cfg, "duties": []}))
    c, base = prod_env["client"], "/api/production/%s/%s/motor_view" % (PDIE, PCONFIG)
    r = c.get(base, headers=prod_env["oem_nda"])
    assert r.status_code == 200 and r.json()["die"] == PDIE and r.headers["cache-control"] == "no-store"
    assert c.get(base, headers=prod_env["non_member"]).status_code == 404
    assert c.get(base, headers=prod_env["oem_no_nda"]).status_code in (403, 404)
    assert c.get(base + "/nope/field/em", headers=prod_env["oem_nda"]).status_code == 404       # a duty the motor does not have
    assert c.get(base + "/rated/field/em", headers=prod_env["non_member"]).status_code == 404


def test_the_table_and_the_test_sheet_read_the_rated_duty_from_the_same_records(monkeypatch):
    """The sheet left the coupled records out: a duty named "rated" that is short-time by its record was still tested as the rated one."""
    from motor_ai_sim import duty_results, materials, workspace
    from motor_ai_sim.motor_tests import model_source
    from motor_ai_sim.production import motor_test_sheet, spec_config
    from motor_ai_sim.routes import family
    stored = {"rated": {"coupled": {"summary": {"steady": False}}, "em": {}}, "peak": {"em": {}}}
    seen = {}
    monkeypatch.setattr(spec_config, "spec_motor", lambda production, die, config: seen.setdefault("shared", []).append(workspace._SHARED_FIRST.get()) or (die, config))
    monkeypatch.setattr(family, "_load_yaml", lambda p, what: DIE if what == "die" else CFG)
    monkeypatch.setattr(family, "_die_file", lambda die: "d")
    monkeypatch.setattr(family, "_cfg_file", lambda die, config: "c")
    monkeypatch.setattr(duty_results, "get", lambda die, config: stored)
    monkeypatch.setattr(materials, "_load", lambda: {})
    monkeypatch.setattr(model_source, "from_docs", lambda *a, **k: {})
    monkeypatch.setattr(motor_spec_routes, "_sheet_settings", lambda die, config: {})
    monkeypatch.setattr(motor_test_sheet, "build_sheet", lambda **k: {})
    real = motor_spec.build_table
    monkeypatch.setattr(motor_spec, "build_table", lambda **k: seen.setdefault("coupled", []).append(k.get("coupled")) or real(**k))
    motor_spec_routes._table("T 1", "L12", {})
    motor_spec_routes._test_sheet("T 1", "L12", {"product_type": "motor"})
    assert seen["coupled"] == [{"rated": stored["rated"]["coupled"]}] * 2
    assert seen["shared"] and all(seen["shared"])                # both are read from the saved catalog, whoever asks
