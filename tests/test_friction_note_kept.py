# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""An answer solved without friction keeps saying so: in the stored duty result and in the report."""
import pytest

from motor_ai_sim import duty_results, report

NOTE = "the frictional contact never settled at this speed"


def _case(note, held=True, verdict="poles held: 5.0x"):
    return {"rpm": 1000.0, "sf_min": 3.0, "sf_min_part": "magnet", "parts": {}, "interfaces": {},
            "contact": {"converged": True, "iterations": 5, "residual_um": 0.0, "unretained_parts": [], "friction_note": note},
            "torque_path": {"verdict": verdict, "held": held}}


def _stored(note):
    return duty_results.compact_mechanical("rotor_stress", {"primary_case": "rated", "cases": {"rated": _case(note)}}, {}, None)


def test_the_stored_result_keeps_the_note_and_is_unchanged_without_one():
    assert _stored(NOTE)["contact"]["friction_note"] == NOTE
    assert "friction_note" not in _stored(None)["contact"]


def _rows(case):
    rows = report.mech_compare_rows([{"res": {"rotor_stress": case}}])[1]
    return {r[0]: r[1] for r in rows}


def test_the_report_says_it_beside_the_numbers():
    rows = _rows(_case(NOTE))
    assert rows["Contact friction"] == "none: with friction the contact did not settle"
    assert rows["Torque path"] == "no verdict (solved without friction)"
    assert "frictionless joints" in report.mech_percentile_text(_case(NOTE))


def test_the_report_of_an_answer_with_friction_is_unchanged():
    rows = _rows(_case(None))
    assert "Contact friction" not in rows and rows["Torque path"] == "held"
    assert "frictionless" not in report.mech_percentile_text(_case(None))


@pytest.mark.parametrize("note", [NOTE, None])
def test_poles_held_by_the_pocket_walls_need_no_friction(note):
    case = _case(note, held=None, verdict="poles held by the pocket walls")
    assert report.torque_path_cell(case) == report.torque_path_cell(_case(None, None, "poles held by the pocket walls"))


def _limit_solver(loose_above):
    """SF = (20 000 / rpm)^2; above ``loose_above`` the answer is a frictionless one."""
    def solve(polys, assign, rpm, *a, **kw):
        case = {"rpm": rpm, "sf_min": (20_000.0 / rpm) ** 2, "sf_min_part": "sleeve", "sf_min_per_part": {}, "parts": {},
                "interfaces": {}, "contact": {"converged": True, "friction_note": NOTE if rpm > loose_above else None}}
        return {"cases": {f"{rpm:,.0f} rpm": case}, "materials": {}, "lift_off_rpm": {}}
    return solve


@pytest.mark.parametrize("loose_above, some", [(15_000.0, True), (1e9, False)])
def test_the_limit_speed_names_the_speeds_solved_without_friction(monkeypatch, loose_above, some):
    from fastapi.testclient import TestClient
    from motor_ai_sim.api import app
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm
    monkeypatch.setattr(rsm, "solve_rotor_stress", _limit_solver(loose_above))
    r = TestClient(app).post("/api/mechanical/limit_speed",
                             params={"rpm": 10_000, "loads": "centrifugal", "torque_nm": 0, "fresh": True})
    assert r.status_code == 200, r.text
    ls = r.json()["limit_speed"]
    want = sorted(rpm for rpm, _sf, _part in ls["log"] if rpm > loose_above)
    assert bool(want) is some
    assert ls.get("without_friction_rpm", []) == pytest.approx(want)
    assert ("without_friction_rpm" in ls) is some
    stored = duty_results.compact_mechanical("rotor_stress", {**r.json(), "primary_case": None}, {}, None)["limit_speed"]
    assert ("without_friction_rpm" in stored) is some
    assert ("solved without friction at %d of %d speeds" % (len(want), ls["n_solves"] + 1)
            in report._limit_speed_words(stored)) is some


@pytest.mark.parametrize("note", [NOTE, None])
def test_the_automatic_limit_speed_counts_the_analysed_speed_too(monkeypatch, note):
    from motor_ai_sim.routes import mechanical as rm
    from motor_ai_sim.simulation.mechanical import rotor_stress as rsm
    monkeypatch.setattr(rm, "_limit_speed_auto_enabled", lambda: True)
    monkeypatch.setattr(rsm, "solve_rotor_stress", _limit_solver(1e9))
    out = {"primary_case": "a", "rpm": 10_000.0, "loads": "centrifugal", "torque_nm": 0.0, "contacts": {}, "geo_fingerprint": None,
           "cases": {"a": {"rpm": 10_000.0, "sf_min": 4.0, "sf_min_part": "sleeve", "contact": {"friction_note": note}}}}
    block = rm._auto_limit_speed(out, None)
    assert block["reached"]
    assert block.get("without_friction_rpm") == ([10_000.0] if note else None)


@pytest.mark.parametrize("note", [NOTE, None])
def test_the_coupled_block_carries_the_note(monkeypatch, note):
    from motor_ai_sim.routes import coupled, mechanical as rm
    monkeypatch.setattr(rm, "run_rotor_stress_at", lambda temps, **kw: {"primary_case": "a", "rpm": 1000.0, "cases": {"a": _case(note)}})
    monkeypatch.setattr(rm, "_mech_panel_settings", lambda _a: {})
    monkeypatch.setattr(coupled, "_component", lambda _f, comp: comp)
    monkeypatch.setattr(coupled, "_bulk_temp", lambda _c: 80.0)
    block = coupled._mechanical_step({"mechanical": True}, {}, rpm=1000.0)
    assert block["ok"] and block.get("friction_note") == note


LIMIT = {"rpm_sf1": 12_900.0, "reached": True, "limiting_part": "sleeve", "n_solves": 5, "analysed_rpm": 9000.0}


@pytest.mark.parametrize("loose", [True, False])
def test_every_reader_of_the_stored_factor_says_it(loose):
    from motor_ai_sim import datasheet, report_customer
    from motor_ai_sim.development import motor_view
    from motor_ai_sim.digest import readable
    words = "solved without friction"
    case = _case(NOTE if loose else None)
    ls = {**LIMIT, **({"without_friction_rpm": [12_800.0, 13_000.0]} if loose else {})}
    rs = duty_results.compact_mechanical("rotor_stress", {"primary_case": "a", "cases": {"a": case}, "limit_speed": ls}, {}, None)
    kinds = {"rotor_stress": rs}

    block = motor_view.duty_rotor_stress(kinds)
    assert block["sf_min"] == 3.0
    assert block.get("without_friction") is (True if loose else None)
    assert block.get("limit_speed_without_friction") == ([2, 6] if loose else None)
    assert NOTE not in str(block)                           # the short form only
    assert motor_view.worst_case_rotor_stress({"d": kinds}).get("without_friction") is (True if loose else None)

    texts = [report_customer.overspeed_cell([{"res": kinds}], 1000)[0], report.overspeed_case_cell(rs, 1000), readable.headline(kinds),
             *[v for k, v in _rows(rs).items() if k.startswith("Lowest safety factor")],
             datasheet.limit_speed_datasheet_row({"d": kinds})[2]]
    assert len(texts) == 5
    for text in texts:
        assert (words in text) is loose, text
    en, zh = readable.result_line("d", kinds)
    assert (words in en) is loose and ("无摩擦" in zh) is loose
    warned = [w["quantity"] for w in report.duty_warnings({"sf_min": 1.5, "sf_min_part": "magnet", "sf_without_friction": loose})
              if w["rule"] == "safety_factor"]
    assert warned and all((words in q) is loose for q in warned)


def test_the_stored_coupled_result_keeps_the_note():
    def kept(mech):
        return duty_results.compact_coupled({"coupling": {"mechanical": {"sf_min": 3.0, **mech}}})["mechanical"]
    assert kept({"friction_note": NOTE})["friction_note"] == NOTE
    assert "friction_note" not in kept({})
