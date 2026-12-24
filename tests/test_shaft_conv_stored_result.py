"""A stored result says which shaft-power convention its run is on (PR 916, ported to the present save path 2026-12-24).

``shaft_conv`` was no key of the save: the server dropped it, and the project table, the public list and the assistant took a run
of the shaft-side convention for an earlier one.  Now the run says it, on every route and in either order of the page's requests;
a client can not claim it.  A machine that delivers nothing has no efficiency instead of 0 %.
"""
from __future__ import annotations

from motor_ai_sim import duty_headline as DH, shaft_convention as SC
from test_duty_headline import E3, LOSS, duty, earlier, marked
from test_family_duty_runs import CFG, DIE, DUTY, _duty_doc, _save_duty, _summary, client, dies  # noqa: F401 - fixture

MARKED = {"shaft_convention": SC.SHAFT_CONVENTION, "shaft_k3d": 0.97, "T_shaft_Nm": 4.0, "T_field_k_Nm": 4.07, "op_mode": "motor"}


def result(drive="current", **extra):
    return client.post("/api/family/duty_result", json={"die": DIE, "config": CFG, "duty": DUTY, "drive": drive,
                                                        "result": {"efficiency_pct": 90.0, "mass_kg": 1.0, **extra}})


def run(summary, drive="current", **extra):
    return client.post("/api/family/duty_run", json={"die": DIE, "config": CFG, "duty": DUTY, "drive": drive, "summary": summary,
                                                     "allow_unverified": True, **extra})


def test_a_marked_run_marks_its_result_and_a_client_cannot(dies):
    assert _save_duty("current", summary=_summary("current", **MARKED)).status_code == 200 and result().status_code == 200
    d = _duty_doc(dies)
    assert d["result"]["shaft_conv"] == 1 and d["runs"]["current"]["result"]["shaft_conv"] == 1
    assert _save_duty("current").status_code == 200 and result(shaft_conv=1).status_code == 200              # an earlier run, a wrong claim
    d = _duty_doc(dies)
    assert "shaft_conv" not in d["result"] and "shaft_conv" not in d["runs"]["current"]["result"]


def test_the_order_of_the_requests_does_not_matter(dies):
    assert result().status_code == 200                                                                         # the numbers first
    assert "shaft_conv" not in _duty_doc(dies)["result"]
    assert run(_summary("current", **MARKED)).status_code == 200                                               # then the run
    d = _duty_doc(dies)
    assert d["result"]["shaft_conv"] == 1 and d["runs"]["current"]["result"]["shaft_conv"] == 1


def test_a_result_of_another_excitation_does_not_borrow_the_mark(dies):
    assert _save_duty("current", summary=_summary("current", **MARKED)).status_code == 200 and result().status_code == 200
    assert result("pwm_voltage").status_code == 200
    assert "shaft_conv" not in _duty_doc(dies)["runs"]["pwm_voltage"]["result"] and _duty_doc(dies)["result"]["shaft_conv"] == 1


def test_the_result_of_an_older_run_keeps_its_own_statement():
    res = {"efficiency_pct": 90.0, "loss_w": LOSS}
    DH.set_convention(res, marked())
    assert res["shaft_conv"] == 1
    DH.set_convention(res, earlier(loss=2 * LOSS))                                                             # not this result's run
    assert res["shaft_conv"] == 1
    DH.set_convention(res, earlier())
    assert "shaft_conv" not in res
    DH.set_convention(None, marked()), DH.set_convention({}, None)


def test_rows_stored_without_the_flag_are_served_with_it():
    row = DH.view(duty(marked(), torque=marked()["T_shaft_Nm"], eta=96.0), E3)
    assert row["result"]["shaft_conv"] == 1
    assert "shaft_conv" not in DH.view(duty(earlier(), torque=100.0, eta=96.0), E3)["result"]


def test_nothing_delivered_is_missing_and_not_zero(dies):
    assert _save_duty("current", summary=_summary("current", **MARKED)).status_code == 200 and result(efficiency_pct=0.0).status_code == 200
    d = _duty_doc(dies)
    assert "efficiency_pct" not in d["result"] and d["result"]["mass_kg"] == 1.0


def test_a_run_result_is_checked_like_a_posted_result(dies):
    assert run(_summary("current"), result={"efficiency_pct": "x"}).status_code == 422
    assert run(_summary("current"), result={"efficiency_pct": 91.0, "unknown": 1}).status_code == 200
    assert _duty_doc(dies)["runs"]["current"]["result"] == {"efficiency_pct": 91.0}
