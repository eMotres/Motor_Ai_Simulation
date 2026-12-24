"""One torque, one power and one efficiency of a stored duty (results review, 2026-12-24).

The catalogue row, the public list, the motor card and the point a coupled run holds all read the headline of the duty's own run
(``duty_headline``).  Before, the number that happened to be saved was shown: a 2-D torque beside a 3-D voltage, a generator's
torque without its 3-D factor, a motor's field torque under the name of its shaft torque, and a generator's efficiency by the
motor's formula.

The runs are synthetic: 3000 rpm, 100 N*m of 2-D field torque, 900 W of loss of which 200 W on the shaft side, 50 W of bearings
and windage, a 3-D factor of 0.95.
"""
from __future__ import annotations

import json
import math

import pytest
import yaml

from motor_ai_sim import duty_headline as DH
from motor_ai_sim import public_motors
from motor_ai_sim import shaft_convention as SC
from motor_ai_sim.routes import family as fam

DIE, CFG = "TEST 200 die", "L50"
GEO = {"stator_diameter": 200.0, "num_seg": 4, "num_slots_per_segment": 6, "num_poles_per_segment": 7, "motor_length": 50}
W = 2.0 * math.pi * 3000.0 / 60.0
T, LOSS, DRAG, X, K = 100.0, 900.0, 200.0, 50.0, 0.95
E3 = {"k_flux": K, "status": "ok"}
AIR = T * W                                                 # 31415.93 W


def marked(mode="motor", *, k=K, friction=X, t=T, amps=80.0):
    """The summary of a run on the shaft-side convention."""
    b = SC.balance(t_field_nm=t if mode == "motor" else -t, rpm=3000.0, k=k, d_w=DRAG, p_loss_w=LOSS)
    return {"T_em_avg_Nm": t, "rpm": 3000.0, "I_phase_rms_A": amps, "op_mode": mode, "P_loss_total_W": LOSS,
            "shaft_convention": SC.SHAFT_CONVENTION, "shaft_k3d": k, "T_shaft_Nm": b["T_shaft_Nm"], "T_field_k_Nm": b["T_field_k_Nm"],
            "P_mech_W": b["P_mech_W"], "efficiency": b["efficiency"], "end3d": dict(E3),
            **({} if friction is None else {"P_bearings_W": friction - 1.0, "P_windage_W": 1.0, "P_mech_extra_W": friction})}


def earlier(*, friction=None, t=T, loss=LOSS, amps=80.0, **kw):
    """The summary of an earlier run: 2-D torque and power, every loss on the electrical side."""
    p = t * W
    return {"T_em_avg_Nm": t, "rpm": 3000.0, "I_phase_rms_A": amps, "P_loss_total_W": loss, "P_mech_W": p,
            "efficiency": p / (p + loss) if p else 0.0,
            **({} if friction is None else {"P_bearings_W": friction - 1.0, "P_windage_W": 1.0, "P_mech_extra_W": friction}), **kw}


def duty(summary, *, torque, power=None, eta=None, mode="motor", loss=LOSS, stamp=None, name="rated", **kw):
    return {"name": name, "mode": mode, "saved_at": "2026-12-01T10:00:00", "current_arms": summary.get("I_phase_rms_A", 80.0),
            "rpm": 3000.0, "gamma_deg": 0.0, "note": "", "torque_nm": torque, "power_kw": power, "summary": summary,
            "result": {"efficiency_pct": eta, "loss_w": loss, "v_ll_peak_v": 300.0, **({"end3d_k": stamp} if stamp else {})}, **kw}


# -- the definition ----------------------------------------------------------------------------------------------------

def test_a_marked_motor_shows_its_shaft_torque_and_the_power_after_the_bearings():
    s = marked()
    h = DH.of(duty(s, torque=T, power=AIR / 1000, eta=97.2), E3)            # saved: the 2-D field torque
    shaft_w = K * AIR - DRAG
    assert h["basis"] == DH.SHAFT and h["k"] == K and h["k_name"] == "k_flux"
    assert h["torque_nm"] == pytest.approx(shaft_w / W)
    assert h["power_kw"] == pytest.approx((shaft_w - X) / 1000)
    assert h["efficiency_pct"] == pytest.approx(100 * (shaft_w - X) / (shaft_w + LOSS))
    assert h["loss_mech_w"] == pytest.approx(X)


def test_a_generator_shows_its_field_torque_with_the_factor_and_output_over_input():
    s = marked("generator")
    h = DH.of(duty(s, torque=T, power=(K * AIR + DRAG) / 1000, eta=97.3, mode="generator"), E3)
    put_in = K * AIR + DRAG
    assert h["basis"] == DH.FIELD_K and h["torque_nm"] == pytest.approx(K * T)
    assert h["power_kw"] == pytest.approx((put_in + X) / 1000)              # what the shaft has to bring
    assert h["efficiency_pct"] == pytest.approx(100 * (put_in - LOSS) / (put_in + X))


def test_the_efficiency_of_a_generator_is_not_the_motor_formula():
    s = marked("generator", friction=None)
    h = DH.of(duty(s, torque=K * T, power=(K * AIR + DRAG) / 1000, eta=97.1, mode="generator"), E3)
    put_in = K * AIR + DRAG
    assert h["efficiency_pct"] == pytest.approx(100 * (put_in - LOSS) / put_in)
    assert h["efficiency_pct"] < 100 * put_in / (put_in + LOSS) - 0.05


def test_an_earlier_run_saved_with_the_3d_view_off_gets_the_factor_once():
    """Its voltage is shown 3-D corrected, so its torque and power are too (owner 2026-12-15)."""
    h = DH.of(duty(earlier(friction=X), torque=T, power=(AIR - X) / 1000, eta=97.1), E3)
    assert h["basis"] == DH.EM_3D and h["k"] == K
    assert h["torque_nm"] == pytest.approx(K * T)
    assert h["power_kw"] == pytest.approx((K * AIR - X) / 1000)
    assert h["efficiency_pct"] == pytest.approx(100 * (K * AIR - X) / (K * AIR + LOSS))


def test_a_result_that_carries_the_factor_already_is_not_corrected_a_second_time():
    d = duty(earlier(friction=X), torque=K * T, power=(K * AIR - X) / 1000, eta=97.0, stamp=K)
    h = DH.of(d, E3)
    assert h["torque_nm"] == pytest.approx(K * T) and h["power_kw"] == pytest.approx((K * AIR - X) / 1000)


def test_the_measured_torque_factor_goes_before_the_flux_factor():
    """Owner 2026-09-30: torque and power carry the measured k_T, else the flux factor."""
    h = DH.of(duty(earlier(), torque=K * T, eta=97.0, stamp=K), {**E3, "k_T": 0.98})
    assert h["torque_nm"] == pytest.approx(0.98 * T) and h["k_name"] == "k_T"


def test_the_factor_is_named_by_what_was_applied():
    """The record of a winding's own linked flux says so; its name goes with the number."""
    assert DH.factor_name({"k_flux": K, "k_flux_applied": "k_link"}) == "k_link"
    assert DH.factor_name({"k_flux": K, "k_flux_applied": "k_flux"}) == DH.factor_name({"k_flux": K}) == DH.factor_name(None) == "k_flux"


def test_a_geometry_without_a_3d_record_stays_2d_and_says_so():
    h = DH.of(duty(earlier(), torque=T, power=AIR / 1000, eta=97.2), None)
    assert h["basis"] == DH.EM_2D and h["k"] is None and h["k_name"] is None
    assert h["torque_nm"] == pytest.approx(T)


def test_a_typed_torque_and_a_duty_without_a_run_are_shown_as_saved():
    d = duty(earlier(), torque=87.0, power=27.3, eta=97.2)                  # not a number of this run
    assert DH.of(d, E3)["torque_nm"] == 87.0 and DH.view(d, E3) == d
    bare = {"name": "wish", "mode": "motor", "rpm": 3000.0, "current_arms": 10.0, "torque_nm": 5.0, "power_kw": 1.57}
    assert DH.of(bare, E3)["basis"] == DH.AS_STORED and DH.view(bare, E3) == bare


def test_nothing_delivered_has_no_efficiency():
    """0 % would be a statement; a spinning motor without current has no efficiency."""
    for s in (earlier(t=0.0, amps=0.0), marked(t=0.0, amps=0.0)):
        h = DH.of(duty(s, torque=0.0, power=0.0, eta=0.0), E3)
        assert h["efficiency_pct"] is None and h["torque_nm"] == 0.0 and h["power_kw"] == 0.0


def test_an_efficiency_of_another_run_is_left_alone():
    d = duty(earlier(), torque=T, eta=91.0, loss=2500.0)                    # the result block belongs to another solve
    assert DH.of(d, E3)["efficiency_pct"] == 91.0


def test_the_view_names_the_basis_and_the_saved_numbers():
    d = duty(earlier(friction=X), torque=T, power=round((AIR - X) / 1000, 2), eta=97.093)
    v = DH.view(d, E3, number=fam._card_number)
    assert v["torque_nm"] == 95.0 and v["headline"]["basis"] == DH.EM_3D and v["headline"]["k_name"] == "k_flux"
    assert v["headline"]["saved"]["torque_nm"] == T and d["torque_nm"] == T     # the stored duty is not touched
    same = duty(earlier(friction=X), torque=95.0, power=round((K * AIR - X) / 1000, 2), eta=None, stamp=K)
    assert "saved" not in DH.view(same, E3, number=fam._card_number)["headline"]


# -- the same number in every reader -----------------------------------------------------------------------------------

@pytest.fixture
def motor(tmp_path, monkeypatch):
    root = tmp_path / "dies"
    (root / DIE).mkdir(parents=True)
    (root / DIE / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": GEO}, sort_keys=False), encoding="utf-8")

    def write(*duties, **cfg):
        (root / DIE / f"{CFG}.yaml").write_text(yaml.safe_dump({
            "name": CFG, "die": DIE, "role": "motor", "geometry_overrides": {"motor_length": 50, "wire_height": 1.0},
            "winding": {"connection": "4S", "star_delta": "star"}, "materials": {"magnet": "N45SH"}, **cfg,
            "duties": list(duties)}, sort_keys=False), encoding="utf-8")

    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(fam, "_CTX_FILE", tmp_path / ".family_context.json")
    monkeypatch.setattr(fam, "_acting_account", lambda *_a, **_k: ("A", "a@example.com"))
    monkeypatch.setattr(fam, "may_see_die", lambda *_a, **_k: True)
    monkeypatch.setattr(fam, "_live_cfg", lambda: {})
    monkeypatch.setattr(DH, "config_end3d", lambda die_doc, cfg_doc: dict(E3))
    return write


def _row(cfg_doc=None):
    return fam._build_config_row({"name": DIE, "geometry": GEO}, cfg_doc or fam._load_yaml(fam._cfg_file(DIE, CFG), "c"), CFG, {})


SAVED = {
    "motor, saved with the field torque": (lambda: duty(marked(), torque=T, power=29.6, eta=97.0), (K * AIR - DRAG) / W),
    "generator, saved without the factor": (lambda: duty(marked("generator"), torque=T, power=30.0, eta=97.1, mode="generator"), K * T),
    "earlier run, saved with the 3-D view off": (lambda: duty(earlier(friction=X), torque=T, power=31.37, eta=97.1), K * T)}


@pytest.mark.parametrize("case", list(SAVED))
def test_catalogue_public_list_result_page_and_held_point_agree(motor, case):
    make, want = SAVED[case]
    motor(make())
    row = _row()["duties"][0]
    assert row["torque_nm"] == pytest.approx(want, abs=0.006)
    pub = public_motors.build_row({"name": DIE}, {"name": CFG, "application": "drone", "duties": [row], "card_date": "2026-12-01"})
    assert pub["rated"]["torque_nm"] == row["torque_nm"]
    assert pub["rated"]["efficiency_pct"] == round(row["result"]["efficiency_pct"], 1)
    held = fam.duty_entry(DIE, CFG, "rated")                              # what a coupled run aims at
    assert held["torque_nm"] == pytest.approx(want)
    from motor_ai_sim.routes.coupled import _shaft_torque_nm
    assert held["torque_nm"] == pytest.approx(_shaft_torque_nm({**held["summary"], "end3d": E3})[0], rel=1e-6)   # ... is what its passes are measured by


def test_the_row_says_which_factor_and_keeps_the_saved_number(motor):
    motor(duty(earlier(friction=X), torque=T, power=31.37, eta=97.1))
    row = _row()["duties"][0]
    assert row["headline"] == {"basis": "em_3d", "k": K, "k_name": "k_flux",
                               "saved": {"torque_nm": T, "power_kw": 31.37, "efficiency_pct": 97.1}}
    motor({"name": "wish", "mode": "motor", "saved_at": "2026-12-01", "rpm": 3000.0, "current_arms": 10.0, "torque_nm": 5.0})
    assert "headline" not in _row()["duties"][0]


def test_friction_is_the_dutys_own_and_never_that_of_another_speed(motor):
    slow = {"summary": {"rpm": 1000.0, "P_bearings_W": 5.0, "P_windage_W": 0.1}, "recorded_at": "2026-12-01"}
    own = {"summary": {"rpm": 3000.0, "P_bearings_W": 40.0, "P_windage_W": 2.0}, "recorded_at": "2026-12-01"}
    d = duty(earlier(friction=X), torque=T, eta=97.0, runs={"current": slow, "voltage": own})
    assert fam._with_mech_loss({**d, "result": {"loss_w": LOSS}})["loss_mech_w"] == X          # the duty's own summary first
    bare = {**d, "summary": earlier()}
    assert fam._with_mech_loss(bare)["loss_mech_w"] == 42.0                                      # not the 1000 rpm run
    assert "loss_mech_w" not in fam._with_mech_loss({**bare, "runs": {"current": slow}})        # unknown, not a wrong speed


def test_the_efficiency_at_the_terminals_starts_from_the_printed_one(motor):
    """Leads and board come on top of the power and the efficiency the row prints, not of the 2-D ones of the solve."""
    motor(duty(earlier(friction=X, efficiency_shaft=0.9707, P_shaft_net_W=AIR - X), torque=T, power=31.37, eta=97.1),
          terminals={"lead_length_mm": 200.0, "lead_area_mm2": 6.0})
    row = _row()["duties"][0]
    tl, eta, p = row["terminal_loss"], row["result"]["efficiency_pct"] / 100, row["power_kw"] * 1000
    assert tl["P_leads_board_W"] > 5.0
    assert tl["efficiency_at_terminals"] == pytest.approx(p / (p / eta + tl["P_leads_board_W"]), abs=2e-5)
    assert tl["efficiency_at_terminals"] < eta


def test_a_new_3d_record_refreshes_the_cached_row(motor, tmp_path, monkeypatch):
    """The row's torque, power and voltage carry the factor of the 3-D record: a new record is a new row."""
    from motor_ai_sim import end3d_store
    store = tmp_path / "end_effect_passports.json"
    monkeypatch.setattr(end3d_store, "shared_path", lambda: store)
    monkeypatch.setattr(end3d_store, "workspace_path", lambda: store)
    store.write_text(json.dumps({"a": {"k_flux": 0.95}}), encoding="utf-8")
    first = fam._end3d_stamps()
    store.write_text(json.dumps({"a": {"k_flux": 0.95}, "b": {"k_flux": 0.9}}), encoding="utf-8")
    assert fam._end3d_stamps() != first
