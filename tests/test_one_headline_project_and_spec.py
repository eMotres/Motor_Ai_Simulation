"""The project table and the factory specification print the torque, the power and the efficiency of the catalogue row
(results review, 2026-12-24).

The project table stood beside the catalogue with the electromagnetic efficiency of an earlier run for the shaft one, a power
before the bearings and a generator's drive torque for its electromagnetic one; the specification printed what had been saved,
a 2-D torque 5 % above every other page.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.development import motors
from motor_ai_sim.production import motor_spec
from motor_ai_sim.routes import family as fam
from test_duty_headline import CFG, DIE, E3, GEO, SAVED, _row, duty, earlier, marked, motor  # noqa: F401 - the fixture and its runs


def _both():
    cfg = fam._load_yaml(fam._cfg_file(DIE, CFG), "c")
    row = _row(cfg)["duties"][0]
    project = motors._results(DIE, CFG, cfg, {})[0]["comparison"]
    table = motor_spec.build_table(die=DIE, config=CFG, die_doc={"name": DIE, "geometry": GEO}, cfg_doc=cfg)
    spec = {r["key"]: r["value"] for r in next(s for s in table["sections"] if s["id"] == "optimal")["rows"]}
    return row, project, spec


@pytest.mark.parametrize("case", list(SAVED))
def test_the_project_table_and_the_specification_print_the_catalogue_row(motor, case):  # noqa: F811
    d = SAVED[case][0]()
    d["result"]["mass_kg"] = 10.0
    motor(d)
    row, project, spec = _both()
    assert project["torque_nm"] == pytest.approx(row["torque_nm"], abs=0.006)
    assert project["power_w"] == pytest.approx(1000 * row["power_kw"], abs=6)
    assert project["efficiency_pct"] == pytest.approx(row["result"]["efficiency_pct"], abs=0.001)
    assert project["torque_to_mass_nm_kg"] == pytest.approx(project["torque_nm"] / 10.0)
    assert spec["torque_Nm"] == pytest.approx(row["torque_nm"], abs=0.006)
    assert spec["power_W"] == pytest.approx(1000 * row["power_kw"], abs=6)
    assert spec["efficiency_pct"] == pytest.approx(row["result"]["efficiency_pct"], abs=0.051)


def test_a_row_without_a_run_of_its_own_keeps_what_the_projection_found(motor):  # noqa: F811
    motor({"name": "rated", "mode": "motor", "rpm": 3000.0, "current_arms": 80.0, "torque_nm": 12.0,
           "result": {"t_em_avg_nm": 6.0, "p_mech_w": 400.0, "efficiency_pct": 95.0}})
    cfg = fam._load_yaml(fam._cfg_file(DIE, CFG), "c")
    c = motors._results(DIE, CFG, cfg, {})[0]["comparison"]
    assert (c["torque_nm"], c["power_w"], c["efficiency_pct"]) == (6.0, 400.0, 95.0)


def test_a_motor_that_delivers_nothing_has_no_efficiency_in_the_project_table(motor):  # noqa: F811
    motor(duty(earlier(t=0.0, amps=0.0), torque=0.0, power=0.0, eta=0.0))
    cfg = fam._load_yaml(fam._cfg_file(DIE, CFG), "c")
    assert "efficiency_pct" not in motors._results(DIE, CFG, cfg, {})[0]["comparison"]
