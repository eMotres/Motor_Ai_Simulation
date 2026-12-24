"""``store_run: true`` of the coupled run files the finished answer with the numbers of the editor's Save.

The solve is a prepared answer (``coupled._run`` replaced); the catalogue is a throw-away one and the three saves are the
real ones."""
from __future__ import annotations

import copy

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim import run_save
from motor_ai_sim.routes import coupled as rc
from motor_ai_sim.routes import family as fam
from tests.test_no_implicit_die import CFG, DIE, GEO, MATS, _yaml, cat      # noqa: F401

STATOR = {"tooth2_width": 4.5, "cut_width": 1.2}
BODY = {"die": DIE, "config": CFG, "duty": "rated", "I_phase_rms": 30.0, "rpm": 3000.0, "gamma_deg": 0.0,
        "n_steps_per_period": 96, "gap_layers": 2, "hold_torque": False, "store_run": True}
SUMMARY = {"shaft_convention": "fe_on_shaft_k3d_v1", "op_mode": "motor", "drive": "current", "I_phase_rms_A": 30.0,
           "rpm": 3000.0, "gamma_deg": 0.0, "T_shaft_Nm": 10.0, "T_field_k_Nm": 10.4, "T_em_avg_Nm": 10.5,
           "P_mech_W": 3141.6, "P_mech_extra_W": 41.6, "P_bearings_W": 30.0, "P_windage_W": 11.6,
           "P_loss_total_W": 158.4, "P_core_W": 40.0, "P_stranded_W": 110.0, "P_solid_W": 8.4, "T_ripple_pct": 3.3,
           "ripple_refined": {"T_ripple_pct": 2.5}, "V_line_peak_V": 90.0, "V_phase_peak_V": 55.0, "mass_total_kg": 1.7,
           "J_coil_A_per_mm2": 12.0, "efficiency": 0.95, "coil_temp_C": 120.4, "magnet_temp_used_c": 88.2,
           "magnet_limit_c": 180.0, "n_steps_per_period": 96, "gap_layers_effective": 2, "end_winding_factor": 1.31,
           "demag": {"loss_pct": 0.4}}
TRANSIENT = {"computed_at": "2026-12-23T20:00:00", "torque": [1.0, 2.0], "frames": [[1]], "field": {"a": 1}}
COUPLING = {"mode": "steady", "converged": True, "warning_code": None, "magnet_temp_max_c": 90.0,
            "br_loss": {"loss_pct": 0.4, "over": False}}
LIMITED = {"mode": "limited", "converged": False, "warning_code": "limited_operation", "magnet_temp_max_c": 90.0,
           "start": {"coil_temp_c": 35.0, "magnet_temp_c": 35.0},
           "limited": {"part": "winding", "limit_c": 200.0, "t_cold_s": 146.0, "em_run": True,
                       "at_limit_c": {"winding": 200.1, "magnet": 88.0}}}


def _answer(summary=None, coupling=None):
    return {"ok": True, "coupling": copy.deepcopy({**COUPLING, **(coupling or {})}),
            "transient": copy.deepcopy({**TRANSIENT, "summary": {**SUMMARY, **(summary or {})}}), "thermal": {}}


@pytest.fixture()
def shop(cat, monkeypatch):                                                                          # noqa: F811
    """The catalogue with a stored duty, the live machine being that die, and a prepared answer in place of the solve."""
    d = _yaml(cat / DIE / "die.yaml"); d["geometry"].update(STATOR)
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    live = {"geometry": dict(GEO, **STATOR), "materials": dict(MATS), "winding": {"connection": "4S"}}
    monkeypatch.setattr("motor_ai_sim.config.get_config", lambda *a, **k: live)
    monkeypatch.setattr(fam, "_live_cfg", lambda: live)
    monkeypatch.setattr(fam, "_require_catalog_write_core",
                        lambda a=None: {"is_admin": True, "user": {"email": "owner@example.com"}, "authorization": a})
    monkeypatch.setattr(rc, "_with_eddy_steps", lambda b: dict(b))

    class Shop:
        path, calls, answer = cat / DIE / f"{CFG}.yaml", [], _answer()

        def run(self, **over):
            body = {k: v for k, v in {**BODY, **over}.items() if v is not ...}
            return rc.run.__wrapped__(body, None) if hasattr(rc.run, "__wrapped__") else rc.run(body, None)

        def duty(self):
            return _yaml(self.path)["duties"][0]

        def edit(self, **kv):
            c = _yaml(self.path); c["duties"][0].update(kv)
            self.path.write_text(yaml.safe_dump(c, sort_keys=False), encoding="utf-8")

    s = Shop(); s.calls = []
    monkeypatch.setattr(rc, "_run", lambda body, auth=None: (s.calls.append(body), s.answer)[1])
    return s


def test_without_the_flag_nothing_is_filed_and_the_answer_is_the_solves_own_object(shop):
    before = shop.path.read_bytes()
    out = shop.run(store_run=...)
    assert out is shop.answer and "stored_run" not in out
    assert shop.path.read_bytes() == before
    assert shop.run(store_run=False) is shop.answer and "store_run" not in shop.calls[-1]


def test_a_steady_run_is_filed_with_the_numbers_of_the_editors_save(shop):
    shop.edit(note="keep me", mesh={"sim.coilTemp": 60, "mesh.meshSize": 1.5, "sim.stepsPP": 48})
    out = shop.run()
    done = out["stored_run"]
    assert done["ok"] is True and done["filed"] == ["duty", "result", "run"], done
    assert "stored_run" not in shop.answer and "_geoSig" not in shop.answer["transient"]["summary"]   # the history object
    assert "store_run" not in shop.calls[-1]                                                         # nor its key
    d = shop.duty()
    assert (d["current_arms"], d["rpm"], d["gamma_deg"], d["note"]) == (30.0, 3000.0, 0.0, "keep me")
    assert d["torque_nm"] == pytest.approx(10.0) and d["power_kw"] == pytest.approx(3.1)
    r = d["result"]
    assert r["efficiency_pct"] == pytest.approx(100 * 3100.0 / 3300.0, abs=2e-3)                      # shaft out over electric in
    assert (r["ripple_pct"], r["loss_w"], r["loss_mech_w"], r["mass_kg"]) == (2.5, 158.4, 41.6, 1.7)
    run = d["runs"]["current"]
    assert run["settings"]["mesh.meshSize"] == 1.5 and run["settings"]["sim.stepsPP"] == 96
    assert run["settings"]["sim.coilTemp"] == 120.4 and run["settings"]["sim.magnetTempC"] == "88.2"
    assert run["settings"]["mesh.note"].startswith("Final point 2026-12-23")
    assert run["summary"]["_geoSig"] and run["summary"]["_runAt"] == TRANSIENT["computed_at"]
    pay = fam._read_run_payload(DIE, run["payload_file"])
    assert pay["torque"] == [1.0, 2.0] and "frames" not in pay and "field" not in pay


def test_a_time_limited_run_is_filed_marked(shop):
    shop.edit(note="hover\nTime-limited, not continuous: winding 200 C after 99 s, from cold (35 C)")
    shop.answer = _answer(coupling=LIMITED)
    done = shop.run()["stored_run"]
    assert done["ok"] and done["time_limited"]["seconds"] == 146.0
    d = shop.duty()
    assert d["note"] == "hover\nTime-limited, not continuous: winding 200 C after 146 s, from cold (35 C)"
    assert d["runs"]["current"]["settings"]["mesh.note"].startswith("TIME-LIMITED point 2026-12-23, not continuous")


@pytest.mark.parametrize("code, summary, coupling", [
    ("runaway", {}, {"runaway": True, "converged": False}),
    ("not_converged", {}, {"converged": False}),
    ("not_a_record", {}, {**LIMITED, "limited": {**LIMITED["limited"], "t_cold_s": None}}),
    ("not_a_record", {}, {**LIMITED, "limited": {**LIMITED["limited"], "at_limit_c": {"winding": 180.0}}}),
    ("magnet_over_limit", {}, {"magnet_temp_max_c": 181.0}),
    ("br_loss", {"demag": {"loss_pct": 2.0}}, {}),
    ("br_loss", {}, {"br_loss": {"loss_pct": 0.1, "cold_start": {"judged": True, "loss_pct": 3.0}}}),
    ("operating_point_moved", {"I_phase_rms_A": 31.0}, {}),
    ("numbers_missing", {"T_shaft_Nm": None}, {}),
    ("not_final_settings", {"n_steps_per_period": 95}, {}),
    ("not_final_settings", {"n_steps_per_period": None}, {}),
    ("not_final_settings", {"gap_layers_effective": 1.0}, {}),
])
def test_an_answer_that_is_no_result_is_refused_and_not_lost(shop, code, summary, coupling):
    shop.answer = _answer(summary, coupling)
    before = shop.path.read_bytes()
    out = shop.run()
    assert out["stored_run"]["ok"] is False and out["stored_run"]["code"] == code, out["stored_run"]
    assert out["stored_run"]["filed"] == []
    assert out["transient"] is shop.answer["transient"]
    assert shop.path.read_bytes() == before


def test_an_unverified_run_writes_none_of_the_three(shop, monkeypatch):
    monkeypatch.setattr("motor_ai_sim.result_verification.assess",
                        lambda *a: {"status": "reject", "verified": False, "reasons": ["rings disagree"]})
    before = shop.path.read_bytes()
    assert shop.run()["stored_run"]["code"] == "result_not_verified"
    assert shop.path.read_bytes() == before


@pytest.mark.parametrize("fails, filed", [("_upsert_duty", []), ("record_duty_result", ["duty"]),
                                          ("record_duty_run", ["duty", "result"])])
@pytest.mark.parametrize("error, code", [(HTTPException(409, detail={"code": "taken", "message": "taken by another"}), "taken"),
                                         (OSError("disk"), "save_failed")])
def test_a_save_refused_half_way_names_what_is_in_the_record(shop, monkeypatch, fails, filed, error, code):
    def no(*_a, **_k):
        raise error
    monkeypatch.setattr(fam, fails, no)
    done = shop.run()["stored_run"]
    assert (done["ok"], done["code"], done["filed"]) == (False, code, filed)
    assert done["message"].startswith("Filed only in part (in the duty: %s)" % ", ".join(filed)) is bool(filed)
    d = shop.duty()
    # the duty save opens the run's row (settings, summary); its waveforms come with the third save
    row = (d.get("runs") or {}).get("current") or {}
    assert ("torque_nm" in d, "result" in d, "payload_file" in row) == tuple(k in filed for k in ("duty", "result", "run"))
    assert bool(row.get("summary")) is ("duty" in filed)


def test_a_duty_changed_during_the_solve_is_not_overwritten(shop, monkeypatch):
    def solve(body, auth=None):
        shop.edit(current_arms=33.0)
        return shop.answer
    monkeypatch.setattr(rc, "_run", solve)
    assert shop.run()["stored_run"]["code"] == "duty_changed"
    assert shop.duty()["current_arms"] == 33.0 and "result" not in shop.duty()


@pytest.mark.parametrize("code, over", [
    ("store_run_target", {"duty": ...}),
    ("store_run_errand", {"record": False}),
    ("store_run_errand", {"six_phase_open_set": 1}),
    ("store_run_errand", {"inverter": {"record_as": "alt_carrier"}}),
    ("store_run_search", {"solve_to": "continuous"}),
    ("store_run_search", {"solve_to": "S1"}),
    ("store_run_point", {"I_phase_rms": 31.0}),
    ("store_run_hold", {"hold_torque": ...}),
    ("store_run_steps", {"n_steps_per_period": 48}),
    ("store_run_steps", {"n_steps_per_period": ...}),
    ("store_run_steps", {"drive": "pwm", "inverter": {"n_steps_per_period": 72}}),
    ("store_run_steps", {"drive": "pwm", "geo": '{"num_poles": 14}', "inverter": {"f_carrier_hz": 1000.0}}),
    ("store_run_gap_layers", {"gap_layers": 1}),
    ("store_run_materials", {"mat": '{"assignment": {"magnet": "F45SH"}}'}),
])
def test_what_can_be_known_is_refused_before_the_solve(shop, code, over):
    with pytest.raises(HTTPException) as e:
        shop.run(**over)
    assert e.value.status_code == 422 and e.value.detail["error_code"] == code
    assert shop.calls == []


def test_the_steps_a_run_will_solve():
    assert run_save.steps_of({"n_steps_per_period": 96}) == (96.0, "n_steps_per_period")
    # a bridge does not solve the sine count; without a count of its own it takes 20 samples of each carrier period,
    # or the next number that makes the period a multiple of 24 (3 and 57 carriers here)
    pwm = {"drive": "pwm", "n_steps_per_period": 96, "rpm": 3000, "geo": '{"num_poles": 14}'}
    assert run_save.steps_of({**pwm, "inverter": {"n_steps_per_period": 240}}) == (240.0, "inverter.n_steps_per_period")
    for f_c, steps in ((1000.0, 72.0), (20000.0, 1368.0)):
        assert run_save.steps_of({**pwm, "inverter": {"f_carrier_hz": f_c}}) == (steps, "inverter.n_steps_per_period")


def test_an_unknown_duty_another_machine_and_a_missing_right_stop_before_the_solve(shop, monkeypatch):
    for over, status in (({"duty": "nope"}, 404), ({"geo": '{"magnet_height": 9.0}'}, 409)):
        with pytest.raises(HTTPException) as e:
            shop.run(**over)
        assert e.value.status_code == status, e.value.detail

    def no(*_a, **_k):
        raise HTTPException(403, detail="no")
    monkeypatch.setattr(fam, "_require_catalog_write_core", no)
    with pytest.raises(HTTPException) as e:
        shop.run()
    assert e.value.status_code == 403 and shop.calls == []


def test_generator_numbers():
    s = {**SUMMARY, "op_mode": "generator"}
    n = run_save.shaft_numbers(s, "generator")
    assert n["torque_nm"] == 10.4 and n["power_kw"] == pytest.approx(3.1832)
    assert n["efficiency_pct"] == pytest.approx(100 * (3141.6 - 158.4) / 3183.2)
