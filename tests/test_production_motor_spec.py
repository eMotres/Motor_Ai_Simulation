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


def _vals(block):
    return {r["key"]: r["value"] for r in block["rows"]}


def test_peak_and_rated_blocks_come_from_the_named_duties():
    t = _table()
    assert t["blocks"]["peak"]["duty"]["name"] == "peak" and t["blocks"]["rated"]["duty"]["name"] == "rated"
    peak, rated = _vals(t["blocks"]["peak"]), _vals(t["blocks"]["rated"])
    assert peak["power_W"] == 1170 and peak["torque_Nm"] == 0.74 and peak["speed_rpm"] == 15096
    assert rated["i_phase_A"] == 48.9 and rated["efficiency_pct"] == 89.8 and rated["v_min_V"] == 16.8
    assert rated["j_A_mm2"] == 32.6 and rated["loss_W"] == 100.4
    assert rated["torque_per_mass_Nm_kg"] == round(0.62 / 0.095, 2)       # no CAD mass here: the active mass
    assert t["per_mass_basis"] == "active"


def test_the_full_mass_is_used_for_the_per_mass_rows_when_it_is_known():
    t = _table(mass={"full_kg": 0.5, "active_kg": 0.095, "partial": False})
    assert t["per_mass_basis"] == "full"
    assert _vals(t["blocks"]["rated"])["torque_per_mass_Nm_kg"] == round(0.62 / 0.5, 2)


def test_motor_data_block_reads_geometry_and_winding():
    d = _vals(_table()["blocks"]["data"])
    assert d["poles"] == 14 and d["slots"] == 12 and d["stack_mm"] == 12.0
    assert d["turns"] == 7 and d["wires_parallel"] == 2 and d["wire_height_mm"] == 0.6 and d["wire_width_mm"] == 2.5
    assert d["phase_section_mm2"] == round(2.5 * 0.6 * 2, 2) and d["kv_rpm_V"] == 91.0 and d["ripple_pct"] == 3.1
    assert d["active_mass_kg"] == 0.095 and d["cooling"] == "air"


def test_test_duties_never_count_and_a_missing_kind_is_an_empty_block():
    cfg = dict(CFG, duties=[_duty("peak", 1.17, 0.74, 15096, 56.6)])
    t = _table(cfg)
    assert t["blocks"]["rated"]["duty"] is None and all(r["value"] is None for r in t["blocks"]["rated"]["rows"])
    only_test = dict(CFG, duties=[CFG["duties"][2]])
    assert _table(only_test)["blocks"]["peak"]["duty"] is None


def test_marks_older_build_and_fewer_than_96_steps():
    t = _table(sigs=("other",))
    assert t["blocks"]["rated"]["duty"]["older_build"] is True
    assert _table()["blocks"]["rated"]["duty"]["older_build"] is False
    cfg = dict(CFG, duties=[_duty("rated", 0.88, 0.62, 13628, 48.9, steps=48), CFG["duties"][1]])
    t2 = _table(cfg)
    assert t2["blocks"]["rated"]["duty"]["low_steps"] is True and t2["blocks"]["peak"]["duty"]["low_steps"] is False


def test_xlsx_is_bilingual_names_the_motor_and_has_no_price():
    t = _table()
    t.update(designation="DESIG", revision="1.2", generated_at="2026-12-08")
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(motor_spec_xlsx.build_workbook(t))).active
    cells = [str(c.value) for r in ws.iter_rows() for c in r if c.value is not None]
    text = "\n".join(cells)
    assert "Power / 功率" in text and "T 1 / L12" in text and "DESIG" in text
    assert "price" not in text.lower() and "价" not in text
    assert motor_spec_xlsx.file_name(t) == "Motor_specification_T_1_L12_spec_rev1.2.xlsx"


def test_the_configure_link_follows_the_catalog_rule_not_the_production_membership(monkeypatch):
    from fastapi import HTTPException
    from motor_ai_sim.production import motor_spec_routes as R
    from motor_ai_sim.routes import family

    class Req:
        headers = {"authorization": "Bearer x"}

    def refuse(die, authorization, cfg=None, style="file"):
        raise HTTPException(404, detail="not found")
    monkeypatch.setattr(family, "_require_die_access", refuse)
    assert R._configure_open(Req(), "T 1", "L12") is False
    monkeypatch.setattr(family, "_require_die_access", lambda die, authorization, cfg=None, style="file": {})
    assert R._configure_open(Req(), "T 1", "L12") is True


def _route_table(monkeypatch):
    def fake(die, config, production):
        t = _table()
        t.update(die=die, config=config, designation="DESIG", revision=str(production.get("current_revision") or "1.0"), generated_at="2026-12-08")
        return t
    monkeypatch.setattr(motor_spec_routes, "_table", fake)
    monkeypatch.setattr(motor_spec_routes, "_configure_open", lambda request, die, config: False)


def test_routes_serve_members_and_the_factory_behind_the_nda_gate_only(prod_env, monkeypatch):
    _route_table(monkeypatch)
    _create(prod_env)
    c, base = prod_env["client"], "/api/production/%s/%s/motor_spec" % (PDIE, PCONFIG)
    r = c.get(base, headers=prod_env["engineer"])
    assert r.status_code == 200 and r.json()["blocks"]["peak"]["duty"]["name"] == "peak" and r.json()["configure_open"] is False
    assert c.get(base, headers=prod_env["admin"]).status_code == 200
    assert c.get(base, headers=prod_env["non_member"]).status_code == 404
    assert c.get(base + ".xlsx", headers=prod_env["non_member"]).status_code == 404
    assert c.get(base, headers=prod_env["oem_no_nda"]).status_code in (403, 404)
    x = c.get(base + ".xlsx", headers=prod_env["engineer"])
    assert x.status_code == 200 and x.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "Motor_specification_" in x.headers["content-disposition"] and "_spec_rev" in x.headers["content-disposition"]
    assert c.post(base, headers=prod_env["engineer"], json={}).status_code in (404, 405)       # read only
