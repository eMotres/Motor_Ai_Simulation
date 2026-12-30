"""Contract tests for the administrator-owned 3-D point-result store.

These tests use invented catalogue names and deliberately small entries; they do
not invoke a field solver.
"""
from __future__ import annotations

import ast
import copy
import json
import math
from pathlib import Path

import pytest

from test_config_visibility import DIE, DUTY, PUB, PRIV, client, env  # noqa: F401


def _catalogue():
    die = {"geometry": {"num_slots": 12, "num_poles": 14, "stator_diameter": 40.0,
                        "magnet_height": 3.0, "motor_length": 40.0}}
    duty = {"name": "rated", "mode": "motor", "current_arms": 10.0, "gamma_deg": 12.0, "rpm": 600.0,
            "summary": {"I_phase_rms_A": 10.0, "gamma_deg": 12.0, "rpm": 600.0,
                        "coil_temp_C": 60.0, "magnet_temp_used_c": 50.0,
                        "T_shaft_Nm": 3.0, "T_em_avg_Nm": 4.0, "efficiency_pct": 80.0,
                        "shaft_convention": "fe_on_shaft_k3d_v1",
                        "ripple_pct": 5.0, "v_ll_peak_v": 40.0, "loss_w": 20.0,
                        "loss_mech_w": 2.0, "demag": {"loss_pct": 1.0}}}
    cfg = {"geometry_overrides": {}, "materials": {"magnet": "Synthetic Magnet A"},
           "bearings": {"assignment": {"A": {"card": "Synthetic Bearing A"}, "B": {"card": "Synthetic Bearing B"}}, "named": True},
           "duties": [duty]}
    return die, cfg, duty


def _run(*, mode="motor", solve_type="period", geometry=None):
    from motor_ai_sim.field3d import card2d

    die, cfg, _ = _catalogue()
    return {"format": "static3d-run", "format_version": 1, "status": "done", "solve_type": solve_type,
            "states": [{} for _ in range(96)], "series": {}, "warnings": [],
            "inputs": {"die": "foreign run name", "config": "foreign config", "duty": "foreign duty",
                       "current_A_rms": 10.0, "gamma_deg": 12.0 if mode == "motor" else 192.0,
                       "rpm": 600.0, "mode": mode, "coil_temp_c": 60.0, "magnet_temp_c": 50.0,
                       "materials": {"magnet": "Synthetic Magnet A"}, "connection": "star"},
            "geometry": copy.deepcopy(geometry if geometry is not None else card2d.geometry_of(die, cfg)),
            "settings": {"coupled": {"bearings": {"assignment": {"A": {"card": "Synthetic Bearing A"},
                                                                "B": {"card": "Synthetic Bearing B"}}, "named": True}}},
            "solver": {"name": "Synthetic Solver", "version": "1", "converged": True},
            "finished_utc": "2026-12-01T00:00:00Z",
            "numbers": {k: {"value": v} for k, v in {
                "torque_mean_Nm": 4.0, "torque_ripple_pct": 6.0,
                "voltage_line_peak_V": 42.0, "voltage_line_rms_V": 30.0,
                "loss_copper_dc_W": 5.0, "loss_copper_ac_W": 1.0,
                "loss_iron_stator_W": 4.0, "loss_iron_rotor_W": 2.0,
                "loss_magnet_W": 1.0, "loss_shaft_W": 1.0,
                "magnet_lost_pct": 2.6, "demag_volume_pct": 3.0,
                "inductance_d_H": 0.001, "inductance_q_H": 0.002}.items()}}


def _thermal(run, *, bearing=2.0, air=1.0, added=0.0):
    from motor_ai_sim.field3d.coupled_thermal import ALL_TERMS

    ledger = {key: 0.0 for key in ALL_TERMS}
    ledger.update(copper_dc_slot=5.0, copper_ac_slot=1.0, stator_iron=4.0,
                  rotor_iron=2.0, magnets=1.0, shaft=1.0, bearing=bearing, air=air)
    if added:
        ledger["external_added_heat"] = added
    watts = sum(ledger.values())
    balance = {"losses_in_W": watts, "model_input_W": watts, "heat_out_W": watts,
               "relative_error": 0.0, "limit": 0.005}
    run["thermal"] = {"file": "thermal.json", "passes": 3, "heat_balance": balance}
    return {"coupling": {"converged": True}, "field": {"components": {}},
            "retained_state": {"peak_bytes": 1000, "peak_kind": "bounded", "buffers": {"mesh": 400}},
            "em_summary": {"nonlinear_converged": True}, "solve_to": "steady",
            "temperatures_C": {"coil": 80.0, "magnets": 65.0, "bearing": 50.0},
            "losses_W": ledger, "heat_balance": balance, "balances": [balance] * 3,
            "passes": 3, "pass_log": [{"angles": 96, "balance": balance}]}


def _form(run=None, thermal=None, **options):
    from motor_ai_sim.field3d import point_results as p

    die, cfg, duty = _catalogue()
    return p.form_entry(run if run is not None else _run(), thermal,
                        kind=options.pop("kind", "field"), missing=options.pop("missing", []),
                        limits=options.pop("limits", {}), note=options.pop("note", "synthetic"),
                        equivalent=options.pop("equivalent", None),
                        die_doc=options.pop("die_doc", die), cfg_doc=options.pop("cfg_doc", cfg),
                        duty=options.pop("duty", duty), stored_cooling=options.pop("stored_cooling", None),
                        assumed=options.pop("assumed", ()))


def _entry():
    return {"kind": "field", "missing": [], "numbers": {"gap_torque_Nm": 4.0},
            "point": {"current_A_rms": 8.0}, "history": [], "note": "synthetic"}


def test_point_store_put_replace_keeps_three_history_and_remove(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    path = tmp_path / "field3d_points.json"
    monkeypatch.setattr(p, "_path", lambda: path)
    assert p.rows("Synthetic Die", "Config A") == {}
    for i in range(5):
        item = _entry()
        item["numbers"]["gap_torque_Nm"] = float(i)
        p.put("Synthetic Die", "Config A", "Point 1", item)
    row = p.rows("Synthetic Die", "Config A")["Point 1"]
    assert row["numbers"]["gap_torque_Nm"] == 4.0
    assert len(row["history"]) == 3
    assert [old["numbers"]["gap_torque_Nm"] for old in row["history"]] == [3.0, 2.0, 1.0]
    assert all("history" not in old for old in row["history"])
    assert p.remove("Synthetic Die", "Config A", "Point 1") is True
    assert p.remove("Synthetic Die", "Config A", "Point 1") is False


def test_point_store_unreadable_file_is_read_as_empty_and_not_overwritten(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    path = tmp_path / "field3d_points.json"
    path.write_text("{broken", encoding="utf-8")
    before = path.read_bytes()
    monkeypatch.setattr(p, "_path", lambda: path)
    assert p.rows("Synthetic Die", "Config A") == {}
    with pytest.raises(Exception):
        p.put("Synthetic Die", "Config A", "Point 1", _entry())
    assert path.read_bytes() == before


def test_form_entry_rejects_unknown_missing_and_nonfinite_limits():
    from motor_ai_sim.field3d import point_results as p

    run = {"format": "wrong", "format_version": 0, "status": "done"}
    with pytest.raises(ValueError):
        p.form_entry(run, None, kind="field", missing=[], limits={}, note="", equivalent=None,
                     die_doc={}, cfg_doc={}, duty={})


def test_store_file_has_only_point_result_namespace(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    path = tmp_path / "field3d_points.json"
    monkeypatch.setattr(p, "_path", lambda: path)
    p.put("Synthetic Die", "Config A", "Point 1", _entry())
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert set(doc) == {"Synthetic Die"}
    assert set(doc["Synthetic Die"]) == {"Config A"}
    assert "duty_results" not in doc and "geometry" not in doc


@pytest.mark.parametrize("change", [
    lambda r: r.update(format="other"),
    lambda r: r.update(format_version=99),
    lambda r: r.update(status="running"),
    lambda r: r.update(solve_type="static"),
    lambda r: r["states"].pop(),
    lambda r: r["solver"].update(converged=False),
])
def test_refuses_unfinished_unknown_or_unconverged_run(change):
    run = _run()
    change(run)
    with pytest.raises(ValueError):
        _form(run)


@pytest.mark.parametrize("kind,paired", [("field", True), ("coupled", False), ("body", False), ("unknown", False)])
def test_kind_requires_its_correct_thermal_pair(kind, paired):
    run = _run(solve_type="coupled" if kind in ("coupled", "body") else "period")
    thermal = _thermal(run) if paired else None
    with pytest.raises(ValueError):
        _form(run, thermal, kind=kind)


def test_coupled_record_accepts_a_sidecar_without_large_map_arrays_and_rejects_bad_pairs():
    from motor_ai_sim.field3d import coupled_result

    run = _run(solve_type="coupled")
    thermal = _thermal(run)
    assert coupled_result.validate_record(run, thermal) == thermal
    assert _form(run, thermal, kind="coupled")["temperatures"] == "settled"
    bad = copy.deepcopy(thermal)
    bad["em_summary"]["nonlinear_converged"] = False
    with pytest.raises(ValueError, match="field"):
        _form(run, bad, kind="coupled")


@pytest.mark.parametrize("part,value", [("magnet_height", 4.0), ("motor_length", 41.0)])
def test_refuses_changed_motor_geometry_with_named_values(part, value):
    from motor_ai_sim.field3d import point_results as p

    run = _run()
    before = run["geometry"][part]
    run["geometry"][part] = value
    with pytest.raises(p.MotorDiffers) as error:
        _form(run)
    assert any(d.get("part") == part and d.get("to") == value for d in error.value.differs)
    assert str(before) in str(error.value) and str(value) in str(error.value)


def test_refuses_changed_magnet_material_and_connection():
    from motor_ai_sim.field3d import point_results as p

    for key, value in (("materials", {"magnet": "Synthetic Magnet B"}), ("star_delta", "delta")):
        run = _run()
        run["inputs"][key] = value
        duty = _catalogue()[2]
        duty["star_delta"] = "star"
        with pytest.raises(p.MotorDiffers):
            _form(run, duty=duty)


@pytest.mark.parametrize("key,value", [("current_A_rms", 11.0), ("gamma_deg", 20.0),
                                        ("rpm", 650.0), ("mode", "generator")])
def test_refuses_a_different_point_and_names_both_values(key, value):
    run = _run()
    run["inputs"][key] = value
    with pytest.raises(ValueError) as error:
        _form(run)
    assert str(value) in str(error.value)


def test_generator_angle_accepts_a_half_turn():
    duty = _catalogue()[2]
    duty["mode"] = "generator"
    assert _form(_run(mode="generator"), duty=duty)["point"]["mode"] == "generator"


def test_fundamental_equivalence_requires_a_curve_and_marks_missing_harmonics():
    duty = _catalogue()[2]
    duty["primary_drive"] = "custom_current"
    run = _run()
    run["inputs"].update(current_A_rms=9.9, gamma_deg=70.0)
    with pytest.raises(ValueError):
        _form(run, duty=duty)
    entry = _form(run, duty=duty, equivalent="fundamental")
    assert entry["equivalent"] == "fundamental" and "current_harmonics" in entry["missing"]
    run["inputs"]["current_A_rms"] = 10.1
    with pytest.raises(ValueError):
        _form(run, duty=duty, equivalent="fundamental")
    with pytest.raises(ValueError):
        _form(_run(), equivalent="fundamental")


@pytest.mark.parametrize("key,value", [("coil_temp_c", 62.0), ("magnet_temp_c", 52.0)])
def test_field_temperatures_match_the_stored_point_within_six_tenths_k(key, value):
    run = _run()
    run["inputs"][key] = value
    with pytest.raises(ValueError):
        _form(run)
    duty = _catalogue()[2]
    duty["summary"].pop("coil_temp_C")
    duty["summary"].pop("magnet_temp_used_c")
    assert _form(run, duty=duty)["temperatures"] == "stored"


def test_missing_names_and_limits_are_strict_and_auto_added():
    run = _run()
    run["warnings"] = [{"code": "leads_and_star_not_in_field"}]
    assert _form(run, missing=["cooling", "cooling"])["missing"] == ["cooling", "leads_and_star"]
    with pytest.raises(ValueError):
        _form(run, missing=["invented_part"])
    with pytest.raises(ValueError):
        _form(run, limits={"invented_limit": 10})
    with pytest.raises(ValueError):
        _form(run, limits={"winding_C": math.inf})
    coupled = _run(solve_type="coupled")
    coupled["settings"]["coupled"]["bearings"] = {}
    assert "bearing_card" in _form(coupled, _thermal(coupled), kind="coupled")["missing"]


def test_nonfinite_numbers_are_rejected_and_exceeding_limits_are_stored():
    run = _run()
    run["numbers"]["torque_mean_Nm"]["value"] = math.nan
    with pytest.raises(ValueError):
        _form(run)
    entry = _form(limits={"voltage_line_peak_V": 40.0})
    marks = {x["key"]: x for x in entry["marks"]}
    assert marks["magnet_lost_pct"]["limit"] == 2.0
    assert marks["voltage_line_peak_V"]["value"] == 42.0
    assert len(_form(limits={"voltage_line_peak_V": 50.0})["marks"]) == 1
    coupled = _run(solve_type="coupled")
    thermal = _thermal(coupled)
    marked = _form(coupled, thermal, kind="body", limits={"winding_C": 75.0,
                                                           "magnet_C": 60.0, "bearing_C": 45.0})
    assert {m["key"] for m in marked["marks"]} == {"magnet_lost_pct", "winding_C", "magnet_C", "bearing_C"}
    assert marked["limits"]["magnet_lost_pct"] == 2.0
    with pytest.raises(ValueError):
        _form(limits={"magnet_lost_pct": 10.0})


@pytest.mark.parametrize("mode", ["motor", "generator"])
@pytest.mark.parametrize("mechanical", [(0.0, 0.0, 0.0), (2.0, 1.0, 3.0)])
def test_shaft_balance_by_hand_for_both_modes_with_and_without_mechanical_losses(mode, mechanical):
    bearing, air, added = mechanical
    run = _run(mode=mode, solve_type="coupled")
    thermal = _thermal(run, bearing=bearing, air=air, added=added)
    duty = _catalogue()[2]
    duty["mode"] = mode
    got = _form(run, thermal, kind="coupled", duty=duty)["numbers"]
    omega = 20 * math.pi
    em_loss = 14.0
    total = em_loss + bearing + air + added
    shaft_load = 8.0 + bearing + air
    shaft_power = 4.0 * omega + shaft_load if mode == "generator" else 4.0 * omega - shaft_load
    electrical = shaft_power - total if mode == "generator" else shaft_power + total
    efficiency = 100.0 * (electrical / shaft_power if mode == "generator" else shaft_power / electrical)
    assert got["loss_total_W"] == pytest.approx(total)
    assert got["loss_bearing_W"] == pytest.approx(bearing)
    assert got["loss_air_W"] == pytest.approx(air)
    assert got["loss_added_W"] == pytest.approx(added)
    assert got["power_shaft_W"] == pytest.approx(shaft_power)
    assert got["torque_shaft_Nm"] == pytest.approx(shaft_power / omega)
    assert got["efficiency_pct"] == pytest.approx(efficiency)


def test_rotor_share_overrides_do_not_hide_bearing_loads_or_added_heat():
    run = _run(solve_type="coupled")
    run["solver"]["taken_from_the_rotor_W"] = {"loss_iron_stator_W": 1.0, "loss_copper_ac_W": 0.5}
    thermal = _thermal(run, bearing=2.0, air=1.0, added=3.0)
    numbers = _form(run, thermal, kind="coupled")["numbers"]
    expected_shaft = 4 * (20 * math.pi) - (1 + 2 + 1 + 1 + 2 + 1 + 0.5)
    assert numbers["power_shaft_W"] == pytest.approx(expected_shaft)
    assert numbers["loss_total_W"] == pytest.approx(20.0)


@pytest.mark.parametrize("missing", ["loss_copper_ac_W", "loss_iron_stator_W", "magnet_lost_pct"])
def test_core_loss_and_demagnetisation_numbers_cannot_be_missing(missing):
    run = _run()
    run["numbers"].pop(missing)
    with pytest.raises(ValueError):
        _form(run)


def test_the_thermal_outside_model_loads_are_also_on_the_shaft():
    run = _run(solve_type="coupled")
    thermal = _thermal(run, bearing=1.0, air=1.0)
    thermal["heat_balance"]["heat_not_in_the_thermal_model_W"] = {"bearing": 2.0, "air": 3.0}
    got = _form(run, thermal, kind="coupled")["numbers"]
    assert got["loss_bearing_W"] == pytest.approx(3.0)
    assert got["loss_air_W"] == pytest.approx(4.0)


def test_continuous_adoption_checks_final_current_not_initial_request():
    run = _run(solve_type="coupled")
    thermal = _thermal(run)
    run["solver"]["settled"] = {"current_A_rms": 11.0}
    thermal["em_summary"]["I_phase_rms_A"] = 11.0
    with pytest.raises(ValueError):
        _form(run, thermal, kind="coupled")


def test_view_reports_changes_bearings_and_renamed_duty(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    die, cfg, duty = _catalogue()
    p.put("Synthetic Die", "Config A", "old name", _form())
    rows = p.view("Synthetic Die", "Config A", die, cfg)
    assert len(rows) == 1 and rows[0]["duty"] == "rated"
    assert rows[0]["outdated"] == []
    assert {r["key"] for r in rows[0]["rows"]} >= {"torque_shaft_Nm", "torque_mean_Nm", "magnet_lost_pct"}
    shown = {r["key"]: r for r in rows[0]["rows"]}
    assert shown["torque_mean_Nm"]["two_d"] == 4.0 and shown["torque_mean_Nm"]["diff"] == 0.0
    assert shown["loss_total_W"]["two_d"] == 22.0
    assert shown["torque_ripple_pct"]["diff"] == 1.0
    assert shown["magnet_lost_pct"]["diff"] == pytest.approx(1.6)
    cfg["bearings"]["assignment"]["A"]["card"] = "Synthetic Bearing C"
    rows = p.view("Synthetic Die", "Config A", die, cfg)
    assert rows[0]["other_bearings"] == {"run": ["Synthetic Bearing A", "Synthetic Bearing B"],
                                           "stored": ["Synthetic Bearing C", "Synthetic Bearing B"]}
    assert rows[0]["outdated"] == []
    # A name orphan stops matching once its motor or point changes; a direct entry stays visible as outdated.
    p.put("Synthetic Die", "Config A", "rated", _form())
    duty["current_arms"] = 11.0
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"]
    duty["current_arms"] = 10.0
    die["geometry"]["magnet_height"] = 4.0
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"]
    die["geometry"]["magnet_height"] = 3.0
    cfg["materials"]["magnet"] = "Synthetic Magnet B"
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"]


def test_a_record_without_the_shaft_mark_gives_no_shaft_or_efficiency_comparison():
    from motor_ai_sim.field3d import point_results as store
    _, _, duty = _catalogue()
    entry = {"numbers": {"torque_shaft_Nm": 3.0, "efficiency_pct": 81.0, "torque_mean_Nm": 4.0}}
    marked = {r["key"]: r for r in store._display_rows(entry, duty)}
    assert marked["torque_shaft_Nm"]["two_d"] == 3.0 and marked["efficiency_pct"]["diff"] == 1.0
    del duty["summary"]["shaft_convention"]
    older = {r["key"]: r for r in store._display_rows(entry, duty)}
    for key in ("torque_shaft_Nm", "efficiency_pct"):
        assert older[key]["two_d"] is None and older[key]["diff"] is None and older[key]["three_d"] is not None
    assert older["torque_mean_Nm"]["two_d"] == 4.0


def test_the_2d_torque_and_voltage_carry_the_stored_end_correction_and_say_so():
    """By hand: a solve without ends gives 4.0 N m and 40 V, the ends leave 95 %: 3.8 N m and 38 V.  A 3-D run with
    3.724 N m and 38.76 V is 2 % below the one and 2 % above the other, not 6.9 % and 3.1 % below both."""
    from motor_ai_sim.field3d import point_results as store
    _, _, duty = _catalogue()
    entry = {"numbers": {"torque_shaft_Nm": 2.94, "torque_mean_Nm": 3.724, "voltage_line_peak_V": 38.76,
                         "torque_ripple_pct": 6.0, "loss_total_W": 22.0}}

    def shown(ends=None):
        return {r["key"]: r for r in store._display_rows(entry, duty, ends)}

    def by_hand(rows):
        assert rows["torque_mean_Nm"]["two_d"] == pytest.approx(3.8) and rows["torque_mean_Nm"]["diff"] == pytest.approx(-2.0)
        assert rows["torque_mean_Nm"]["two_d_ends"] == "with"
        assert rows["torque_ripple_pct"]["two_d_ends"] is None and rows["loss_total_W"]["two_d_ends"] is None

    bare = shown()
    assert bare["torque_mean_Nm"]["two_d"] == 4.0 and bare["voltage_line_peak_V"]["two_d"] == 40.0
    assert {bare[k]["two_d_ends"] for k in ("torque_mean_Nm", "torque_shaft_Nm", "voltage_line_peak_V")} == {"without"}
    duty["summary"]["shaft_k3d"] = 0.95                    # a run on the shaft side keeps the factor it was solved with
    marked = shown({"k_T": 0.90, "k_flux": 0.95})
    by_hand(marked)
    assert marked["torque_shaft_Nm"]["two_d"] == 3.0 and marked["torque_shaft_Nm"]["two_d_ends"] == "with"      # it is in there already
    duty["summary"].update(V_line_peak_V=40.0)
    volts = shown({"k_flux": 0.95})["voltage_line_peak_V"]
    assert volts["two_d"] == pytest.approx(38.0) and volts["diff"] == pytest.approx(2.0) and volts["two_d_ends"] == "with"
    del duty["summary"]["shaft_convention"], duty["summary"]["shaft_k3d"]
    by_hand(shown({"k_T": 0.95, "k_flux": 0.93}))          # an earlier run: the motor's record of today, the measured factor first
    duty["summary"]["end3d"] = {"k_flux": 0.95}
    by_hand(shown())                                       # without a record of today: the factor its own summary kept
    assert duty["summary"]["T_em_avg_Nm"] == 4.0           # and the stored point is not touched


def test_view_uses_null_for_absent_2d_values_and_no_curve_difference(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    die, cfg, duty = _catalogue()
    duty["primary_drive"] = "custom_current"
    run = _run()
    run["inputs"]["gamma_deg"] = 70.0
    p.put("Synthetic Die", "Config A", "rated", _form(run, duty=duty, equivalent="fundamental"))
    duty["summary"].pop("coil_temp_C")
    rows = {r["key"]: r for r in p.view("Synthetic Die", "Config A", die, cfg)[0]["rows"]}
    assert rows["winding_C"]["two_d"] is None and rows["winding_C"]["diff"] is None
    assert rows["torque_ripple_pct"]["diff"] is None
    assert rows["voltage_line_peak_V"]["diff"] is None


def test_only_the_point_route_imports_the_store():
    root = Path(__file__).resolve().parents[1] / "src" / "motor_ai_sim"
    users = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = any(
            (isinstance(n, ast.Import) and any(a.name.endswith(".field3d.point_results") for a in n.names)) or
            (isinstance(n, ast.ImportFrom) and (
                (n.module or "").endswith("field3d.point_results") or
                ((n.module or "").endswith("field3d") and any(a.name == "point_results" for a in n.names)) or
                (n.level and path.parent.name == "field3d" and any(a.name == "point_results" for a in n.names))))
            for n in ast.walk(tree))
        if imported:
            users.append(path.relative_to(root).as_posix())
    assert users == ["routes/field3d_points.py"]


def test_point_route_writes_only_its_store_and_hides_internal_fields(env, monkeypatch):
    from motor_ai_sim.field3d import point_results as p

    store = env["tmp"] / "field3d_points.json"
    monkeypatch.setattr(p, "_path", lambda: store)
    formed = _form()
    monkeypatch.setattr(p, "form_entry", lambda *a, **kw: copy.deepcopy(formed))
    yaml_file = env["dies_dir"] / DIE / f"{PUB}.yaml"
    ledger_file = env["dies_dir"] / DIE / ".duty_results.json"
    ledger_file.write_text('{"synthetic": true}', encoding="utf-8")
    before = (yaml_file.read_bytes(), ledger_file.read_bytes())
    body = {"die": DIE, "config": PUB, "duty": DUTY, "kind": "field", "run": _run(), "note": "synthetic"}
    response = client.post("/api/static3d/points", json=body, headers=env["admin"])
    assert response.status_code == 200, response.text
    entry = response.json()["entry"]
    assert response.json()["ok"] and not response.json()["replaced"]
    assert "geometry" not in entry and "inputs" not in entry and "history" not in entry
    assert str(env["tmp"]) not in response.text and "field3d_points.json" not in response.text
    assert (yaml_file.read_bytes(), ledger_file.read_bytes()) == before
    assert store.exists() and p.rows(DIE, PUB)[DUTY]["kind"] == "field"
    read = client.get("/api/static3d/points", params={"die": DIE, "config": PUB}, headers=env["admin"])
    assert read.status_code == 200 and len(read.json()["rows"]) == 1
    shown = read.json()["rows"][0]
    assert set(shown) == {"duty", "kind", "missing", "assumed", "equivalent", "rows", "marks", "outdated",
                          "other_bearings", "other_cards", "temperatures", "bearing_rings", "rings_apart",
                          "cooling_words", "solver", "note", "adopted_utc"}
    assert all(name not in read.text for name in (str(env["tmp"]), "field3d_points.json", "vertices", "triangles"))
    second = client.post("/api/static3d/points", json=body, headers=env["admin"])
    assert second.status_code == 200 and second.json()["replaced"] is True
    assert len(p.rows(DIE, PUB)[DUTY]["history"]) == 1
    assert (yaml_file.read_bytes(), ledger_file.read_bytes()) == before
    removed = client.delete("/api/static3d/points", params={"die": DIE, "config": PUB, "duty": DUTY}, headers=env["admin"])
    assert removed.status_code == 200 and removed.json()["ok"]
    assert (yaml_file.read_bytes(), ledger_file.read_bytes()) == before
    assert p.rows(DIE, PUB) == {}


@pytest.mark.parametrize("filed, shown", [
    ("field at the stored temperatures. Run abc3d-00-x-f", "field at the stored temperatures."),
    ("Run abc3d-7_b", ""), ("Run 3 was repeated", "Run 3 was repeated"), ("second Run", "second Run"), ("", ""), (None, "")])
def test_the_remark_is_shown_without_the_name_of_the_job(filed, shown):
    from motor_ai_sim.field3d import point_results as p
    assert p._note_for_people(filed) == shown


def test_point_route_removes_a_renamed_duty(env, monkeypatch):
    from motor_ai_sim.field3d import point_results as p
    from motor_ai_sim.routes import family

    monkeypatch.setattr(p, "_path", lambda: env["tmp"] / "field3d_points.json")
    die_doc, cfg_doc = family._die_doc_for_sig(DIE), family.config_doc(DIE, PUB)
    duty = cfg_doc["duties"][0]
    run = _run(geometry=p.card2d.geometry_of(die_doc, cfg_doc))
    run["inputs"].update(current_A_rms=duty["current_arms"], rpm=duty["rpm"], gamma_deg=duty["gamma_deg"])
    run["inputs"]["materials"] = cfg_doc["materials"]
    saved = p.form_entry(run, None, kind="field", missing=[], limits={}, note="synthetic", equivalent=None,
                         die_doc=die_doc, cfg_doc=cfg_doc, duty=duty)
    p.put(DIE, PUB, "old synthetic name", saved)
    assert p.view(DIE, PUB, die_doc, cfg_doc)[0]["duty"] == DUTY
    response = client.delete("/api/static3d/points", params={"die": DIE, "config": PUB, "duty": DUTY}, headers=env["admin"])
    assert response.status_code == 200 and p.rows(DIE, PUB) == {}


def test_point_route_access_matrix_and_hidden_motor(env, monkeypatch):
    from motor_ai_sim import agent_keys as k, users as u
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: env["tmp"] / "field3d_points.json")
    monkeypatch.setattr(p, "view", lambda *a: [{"duty": DUTY, "kind": "field"}])
    monkeypatch.setenv("MCP_KEYS_DIR", str(env["tmp"] / "keys"))
    k.reset_quotas()
    u.create_agent_user("synthetic-agent@example.test", role="engineer", name="Synthetic Agent")
    u.set_motor_grants("synthetic-agent@example.test", all_motors=True)
    agent = {"Authorization": "Bearer " + k.create_key("synthetic-agent@example.test", "point read", scopes=["web_api"])[0]}
    params = {"die": DIE, "config": PUB}
    for who, rows, can_write in ((env["admin"], True, True), (env["eng"], True, False),
                                 (agent, True, False), (env["plain"], False, False)):
        response = client.get("/api/static3d/points", params=params, headers=who)
        assert response.status_code == 200, response.text
        assert bool(response.json()["rows"]) is rows
        assert response.json()["can_write"] is can_write
        assert response.headers["cache-control"] == "no-store"
    hidden = {"die": DIE, "config": PRIV}
    missing = {"die": DIE, "config": "missing"}
    for who in (env["eng"], env["plain"]):
        a = client.get("/api/static3d/points", params=hidden, headers=who)
        b = client.get("/api/static3d/points", params=missing, headers=who)
        assert a.status_code == b.status_code == 404
        # the answer names what was asked for and nothing else: a hidden motor reads like one that does not exist
        assert a.text.replace(PRIV.replace(".yaml", ""), "missing") == b.text


def test_point_route_writes_are_admin_only_even_for_staff_and_agents(env, monkeypatch):
    from motor_ai_sim import agent_keys as k, users as u

    monkeypatch.setenv("MCP_KEYS_DIR", str(env["tmp"] / "keys"))
    k.reset_quotas()
    u.create_agent_user("synthetic-agent@example.test", role="engineer", name="Synthetic Agent")
    u.set_motor_grants("synthetic-agent@example.test", all_motors=True)
    agent = {"Authorization": "Bearer " + k.create_key("synthetic-agent@example.test", "point write", scopes=["web_api"])[0]}
    body = {"die": DIE, "config": PUB, "duty": DUTY, "kind": "field", "run": _run()}
    params = {"die": DIE, "config": PUB, "duty": DUTY}
    for who in (env["eng"], agent, env["plain"]):
        assert client.post("/api/static3d/points", json=body, headers=who).status_code == 403
        assert client.delete("/api/static3d/points", params=params, headers=who).status_code == 403


def test_point_route_reports_validation_motor_conflict_and_unreadable_store(env, monkeypatch):
    from motor_ai_sim.field3d import point_results as p

    path = env["tmp"] / "field3d_points.json"
    monkeypatch.setattr(p, "_path", lambda: path)
    body = {"die": DIE, "config": PUB, "duty": DUTY, "kind": "field", "run": _run()}
    assert client.post("/api/static3d/points", json={**body, "duty": "missing"}, headers=env["admin"]).status_code == 404
    assert client.post("/api/static3d/points", json={**body, "config": "missing"}, headers=env["admin"]).status_code == 404
    assert client.delete("/api/static3d/points", params={"die": DIE, "config": PUB, "duty": DUTY}, headers=env["admin"]).status_code == 404
    with monkeypatch.context() as patch:
        patch.setattr(p, "form_entry", lambda *a, **kw: (_ for _ in ()).throw(ValueError("synthetic invalid point")))
        response = client.post("/api/static3d/points", json=body, headers=env["admin"])
        assert response.status_code == 422 and "synthetic invalid point" in response.text
    with monkeypatch.context() as patch:
        patch.setattr(p, "form_entry", lambda *a, **kw: (_ for _ in ()).throw(
            p.MotorDiffers([{"key": "material", "part": "magnet", "from": "A", "to": "B"}])))
        response = client.post("/api/static3d/points", json=body, headers=env["admin"])
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "motor_differs"
        assert response.json()["detail"]["differs"][0]["part"] == "magnet"
    path.write_text("{broken", encoding="utf-8")
    before = path.read_bytes()
    formed = _form()
    with monkeypatch.context() as patch:
        patch.setattr(p, "form_entry", lambda *a, **kw: copy.deepcopy(formed))
        response = client.post("/api/static3d/points", json=body, headers=env["admin"])
        assert response.status_code == 500 and "nothing was changed" in response.text
    assert path.read_bytes() == before


def test_marked_result_is_saved_with_its_marks(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    item = _form(limits={"voltage_line_peak_V": 40.0})
    p.put("Synthetic Die", "Config A", "rated", item)
    assert {mark["key"] for mark in p.rows("Synthetic Die", "Config A")["rated"]["marks"]} == {
        "magnet_lost_pct", "voltage_line_peak_V"}


def test_store_reads_malformed_nested_nodes_as_empty_and_refuses_to_write(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    path = tmp_path / "field3d_points.json"
    monkeypatch.setattr(p, "_path", lambda: path)
    path.write_text('{"Synthetic Die": {"Config A": []}}', encoding="utf-8")
    before = path.read_bytes()
    assert p.rows("Synthetic Die", "Config A") == {}
    with pytest.raises(p.StoreUnreadable):
        p.put("Synthetic Die", "Config A", "rated", _form())
    assert path.read_bytes() == before


def _cooling(speed=10.0, sink=40.0, mode="air"):
    return {"outer": {"mode": mode, "air_speed_mps": speed, "t_sink_c": sink}, "inner": {"mode": "none"}}


def test_cooling_snapshot_is_pure_narrow_and_prefers_coupled():
    from motor_ai_sim.field3d import point_results as p

    raw = _cooling()
    raw["outer"].update(h_conv=20.0, note="discard", path="/discard")
    raw["inner"]["h_conv"] = 30.0
    raw["field"] = {"vertices": [1, 2, 3]}
    assert p.cooling_snapshot(raw) == _cooling()
    raw["outer"]["mode"] = "manual"
    assert p.cooling_snapshot(raw)["outer"]["h_conv"] == 20.0
    assert p.catalogue_cooling({"coupled": {"cooling": raw}, "thermal": {"cooling": _cooling(20)}}) == p.cooling_snapshot(raw)
    assert p.catalogue_cooling({"thermal": {"cooling": _cooling()}}) == _cooling()
    assert p.catalogue_cooling({}) is None
    raw["outer"]["h_conv"] = math.inf
    with pytest.raises(ValueError, match="cooling h_conv"):
        p.cooling_snapshot(raw)


@pytest.mark.parametrize("kind", ["coupled", "body"])
def test_cooling_is_saved_and_read_changes_mark_heated_results(monkeypatch, tmp_path, kind):
    from motor_ai_sim import duty_results
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    die, cfg, duty = _catalogue()
    ledger = {"rated": {"coupled": {"cooling": _cooling()}}}
    monkeypatch.setattr(duty_results, "get", lambda *a: ledger)
    run = _run(solve_type="coupled")
    item = _form(run, _thermal(run), kind=kind, stored_cooling=_cooling())
    assert item["stored_cooling"] == _cooling()
    p.put("Synthetic Die", "Config A", "rated", item)
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"] == []
    ledger["rated"]["coupled"]["cooling"] = _cooling(10.05, 40.4)
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"] == []
    ledger["rated"]["coupled"]["cooling"] = _cooling(15)
    changes = p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"]
    assert changes == [{"key": "cooling", "from": _cooling(), "to": _cooling(15)}]
    ledger.clear()
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"][0]["to"] is None
    p.put("Synthetic Die", "Config A", "rated", _form(run, _thermal(run), kind=kind))
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"] == []


def test_cooling_tolerances_include_manual_coefficient_and_inner_mode():
    from motor_ai_sim.field3d import point_results as p

    assert p._cooling_diff(None, None) is None
    assert p._cooling_diff(None, _cooling())
    assert p._cooling_diff(_cooling(sink=100), _cooling(sink=100.6))
    manual = _cooling(mode="manual")
    manual["outer"]["h_conv"] = 20.0
    changed = copy.deepcopy(manual)
    changed["outer"]["h_conv"] = 20.1
    assert p._cooling_diff(manual, changed) is None
    changed["outer"]["h_conv"] = 21.0
    assert p._cooling_diff(manual, changed)
    changed = copy.deepcopy(manual)
    changed["inner"]["mode"] = "air"
    assert p._cooling_diff(manual, changed)


def test_overwrite_delete_recreate_and_field_temperature_changes_are_outdated(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    die, cfg, duty = _catalogue()
    p.put("Synthetic Die", "Config X", "rated", _form())
    changed = copy.deepcopy(cfg)
    changed["geometry_overrides"]["motor_length"] = 50.0
    rows = p.view("Synthetic Die", "Config X", die, changed)
    assert any(d.get("part") == "motor_length" for d in rows[0]["outdated"])
    changed = copy.deepcopy(cfg)
    changed["materials"]["magnet"] = "Synthetic Magnet B"
    assert any(d.get("part") == "magnet" for d in p.view("Synthetic Die", "Config X", die, changed)[0]["outdated"])
    assert p.view("Synthetic Die", "Config X", die, {}) == []
    recreated = copy.deepcopy(cfg)
    recreated["geometry_overrides"]["magnet_height"] = 5.0
    assert any(d.get("part") == "magnet_height" for d in p.view("Synthetic Die", "Config X", die, recreated)[0]["outdated"])
    for source, key in (("coil_temp_C", "winding_C"), ("magnet_temp_used_c", "magnet_C")):
        changed = copy.deepcopy(cfg)
        changed["duties"][0]["summary"][source] += 1.0
        assert any(d["key"] == key for d in p.view("Synthetic Die", "Config X", die, changed)[0]["outdated"])


def test_mirrored_snapshot_matches_renamed_duty_and_still_shows_cooling_changes(monkeypatch, tmp_path):
    from motor_ai_sim import duty_results
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    monkeypatch.setattr(duty_results, "get", lambda *a: {"rated": {"thermal": {"cooling": _cooling(15)}}})
    die, cfg, duty = _catalogue()
    run = _run(solve_type="coupled")
    item = _form(run, _thermal(run), kind="coupled", stored_cooling=_cooling())
    item.pop("inputs")
    p.put("Synthetic Die", "Config A", "old point", item)
    shown = p.view("Synthetic Die", "Config A", die, cfg)
    assert shown[0]["duty"] == "rated"
    assert shown[0]["outdated"][0]["key"] == "cooling"
    assert p.resolve_name("Synthetic Die", "Config A", "rated", die, cfg) == "old point"
    p.put("Synthetic Die", "Config A", "rated", item)
    cfg["materials"]["magnet"] = "Synthetic Magnet B"
    assert any(d.get("part") == "magnet" for d in p.view("Synthetic Die", "Config A", die, cfg)[0]["outdated"])


def test_renamed_duty_uses_its_material_when_configuration_override_is_empty(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    die, cfg, duty = _catalogue()
    entry = _form()
    cfg["materials"]["magnet"] = ""
    duty["materials"] = {"magnet": "Synthetic Magnet A"}
    p.put("Synthetic Die", "Config A", "old point", entry)
    shown = p.view("Synthetic Die", "Config A", die, cfg)
    assert [row["duty"] for row in shown] == ["rated"]
    assert shown[0]["outdated"] == []


def test_adoption_passes_catalogue_cooling_into_the_pure_entry(env, monkeypatch):
    from motor_ai_sim import duty_results
    from motor_ai_sim.field3d import point_results as p

    monkeypatch.setattr(p, "_path", lambda: env["tmp"] / "field3d_points.json")
    monkeypatch.setattr(duty_results, "get", lambda *a: {DUTY: {"coupled": {"cooling": _cooling()}}})
    captured = {}
    monkeypatch.setattr(p, "form_entry", lambda *a, **kw: captured.update(kw) or {**_entry(), "solver": {}, "stored_cooling": kw["stored_cooling"]})
    response = client.post("/api/static3d/points", json={"die": DIE, "config": PUB, "duty": DUTY,
                           "kind": "body", "run": _run()}, headers=env["admin"])
    assert response.status_code == 200, response.text
    assert captured["stored_cooling"] == _cooling()
    assert p.rows(DIE, PUB)[DUTY]["stored_cooling"] == _cooling()


def _ring_field(inner=90.0, outer=65.0):
    return {"cooling": {"bearing_node": {"ends": [
        {"end": "A", "card": "Synthetic Bearing A", "inner_ring_c": inner,
         "balls_c": 75.0, "outer_ring_c": outer, "holder_c": 55.0,
         "shaft_seat_mean_c": 88.0, "friction_W": 2.0},
        {"end": "B", "card": "Synthetic Bearing B", "inner_ring_c": 66.0,
         "balls_c": 66.5, "outer_ring_c": 65.0, "holder_c": 55.0,
         "shaft_seat_mean_c": 67.0, "friction_W": 1.0}]}}}


def test_heated_entry_normalises_trusted_rings_uses_hottest_ring_and_marks_limit(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import coupled, point_results as p

    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    run = _run(solve_type="coupled")
    thermal = _thermal(run)
    thermal["field"] = _ring_field(inner=90.125)
    second = thermal["field"]["cooling"]["bearing_node"]["ends"][1]
    second.update(inner_ring_c=94.0, outer_ring_c=95.25, balls_c=120.0,
                  holder_c=130.0, shaft_seat_mean_c=140.0)
    thermal["bearing_rings"] = coupled.bearing_rings(thermal["field"])
    thermal["bearing_rings"][0]["difference_K"] = 0.0  # sender's stale value is not trusted
    entry = _form(run, thermal, kind="body", limits={"bearing_C": 85.0})
    assert entry["bearing_rings"][0]["difference_K"] == 25.12
    assert entry["bearing_rings"][0]["inner_ring_C"] == 90.125
    assert entry["temperatures_C"]["bearing_C"] == 95.25
    assert {mark["key"] for mark in entry["marks"]} >= {"bearing_C", "magnet_lost_pct"}
    die, cfg, _ = _catalogue()
    p.put("Synthetic Die", "Config A", "rated", entry)
    shown = p.view("Synthetic Die", "Config A", die, cfg)[0]
    assert [ring["end"] for ring in shown["bearing_rings"]] == ["A", "B"]
    assert shown["rings_apart"] == ["A"]
    assert shown["rows"] and any(row["key"] == "magnet_C" for row in shown["rows"])


def test_old_thermal_without_normalised_rings_uses_final_map_only():
    run = _run(solve_type="coupled")
    thermal = _thermal(run)
    thermal["field"] = _ring_field()
    entry = _form(run, thermal, kind="coupled")
    assert [ring["end"] for ring in entry["bearing_rings"]] == ["A", "B"]
    assert entry["temperatures_C"]["bearing_C"] == 90.0
    thermal["field"] = {"components": {}}
    entry = _form(run, thermal, kind="coupled")
    assert entry["bearing_rings"] == []
    assert entry["temperatures_C"]["bearing_C"] == 50.0


def test_malformed_thermal_ring_list_does_not_make_a_temperature():
    run = _run(solve_type="coupled")
    thermal = _thermal(run)
    thermal["temperatures_C"].pop("bearing")
    thermal["bearing_rings"] = [{"end": "A", "inner_ring_C": float("nan"), "outer_ring_C": 60.0},
                                {"end": "B", "inner_ring_C": True, "outer_ring_C": 60.0}]
    entry = _form(run, thermal, kind="coupled", limits={"bearing_C": 40.0})
    assert entry["bearing_rings"] == []
    assert "bearing_C" not in entry["temperatures_C"]
    assert not any(mark["key"] == "bearing_C" for mark in entry["marks"])


def test_assumed_sheet_parts_and_given_source_merge():
    run = _run()
    run["solver"].update(sheet_resistivity_assumed=["rotor", "stator"],
                         sheet_resistivity_Ohm_m={"stator": 5.5e-7, "rotor": 6e-7})
    row = _form(run, assumed=[{"what": "sheet_resistivity", "value": 6.06e-7,
                               "source": "steel card has no value"}])["assumed"]
    assert row == [{"what": "sheet_resistivity", "value": 6e-7, "unit": "Ohm m",
                    "source": "steel card has no value", "parts": ["rotor", "stator"]}]
    run["solver"]["sheet_resistivity_assumed"] = []
    assert _form(run)["assumed"] == []
    run["solver"]["sheet_resistivity_assumed"] = ["stator"]
    run["solver"]["sheet_resistivity_Ohm_m"] = {"stator": 5.5e-7, "unrelated": 9e-7}
    assert _form(run)["assumed"][0]["value"] == 5.5e-7


def test_assumed_air_film_faces_and_holder_are_formed_from_thermal_record():
    run = _run(solve_type="coupled")
    thermal = _thermal(run)
    thermal["field"]["cooling"] = {
        "inside_air": {"mode": "default", "ends": [{"h_W_per_m2K": 20.0},
                 {"h_W_per_m2K": 40.0}, {"h_W_per_m2K": float("nan")}, {}]},
        "bearing_node": {"mode": "solved", "cad": False}}
    rows = {r["what"]: r for r in _form(run, thermal, kind="body")["assumed"]}
    assert rows == {
        "inside_air_film": {"what": "inside_air_film", "value": 30.0, "unit": "W/(m2 K)", "source": ""},
        "inside_air_faces": {"what": "inside_air_faces", "value": None, "unit": None, "source": ""},
        "holder_geometry": {"what": "holder_geometry", "value": None, "unit": None, "source": ""}}
    thermal["field"]["cooling"]["inside_air"] = {"mode": "stated", "ends": [{"h_W_per_m2K": 1e308}, {"h_W_per_m2K": 1e308}]}
    thermal["field"]["cooling"]["bearing_node"]["cad"] = True
    rows = _form(run, thermal, kind="coupled")["assumed"]
    assert rows == [{"what": "inside_air_film", "value": 1e308, "unit": "W/(m2 K)", "source": ""}]
    thermal["field"]["cooling"]["inside_air"]["ends"] = []
    assert _form(run, thermal, kind="coupled")["assumed"][0]["value"] is None
    thermal["field"]["cooling"]["inside_air"]["ends"] = [{"h_W_per_m2K": float("inf")},
                                                            {"h_W_per_m2K": "40"}]
    assert _form(run, thermal, kind="coupled")["assumed"][0]["value"] is None
    with pytest.raises(ValueError, match="inside_air_film differs.*None"):
        _form(run, thermal, kind="coupled", assumed=[{"what": "inside_air_film", "value": 40.0}])
    assert _form(run, thermal, kind="coupled", assumed=[{"what": "inside_air_film",
                   "source": "estimated film"}])["assumed"][0]["source"] == "estimated film"
    thermal["field"]["cooling"]["bearing_node"]["cad"] = False
    rows = {r["what"]: r for r in _form(run, thermal, kind="coupled", assumed=[
        {"what": "holder_geometry", "source": "sketched holder"}])["assumed"]}
    assert rows["holder_geometry"]["value"] is None and rows["holder_geometry"]["source"] == "sketched holder"
    with pytest.raises(ValueError, match="holder_geometry differs.*None"):
        _form(run, thermal, kind="coupled", assumed=[{"what": "holder_geometry", "value": 1.0}])


@pytest.mark.parametrize("given,match", [
    ([{"what": "unknown"}], "unknown assumed item: unknown"),
    ([{"what": "seat_resistance"}, {"what": "seat_resistance"}], "repeated"),
    ([{"what": "seat_resistance", "value": float("nan")}], "finite number"),
    ([{"what": "seat_resistance", "value": float("inf")}], "finite number"),
    ([{"what": "seat_resistance", "value": True}], "finite number"),
    ([{"what": "seat_resistance", "value": "0.01"}], "finite number"),
    ([{"what": "seat_resistance", "source": "two\nlines"}], "one line"),
    ([{"what": "seat_resistance", "source": "two\rlines"}], "one line"),
    ([{"what": "seat_resistance", "source": "two\u2028lines"}], "one line"),
    ([{"what": "seat_resistance", "source": 3}], "one line"),
    ([{"what": "seat_resistance", "source": "x" * 201}], "200 characters"),
    ([{"what": 2}], "unknown assumed item"),
    (["seat_resistance"], "unknown assumed item"),
])
def test_assumed_rows_refuse_bad_administrator_data(given, match):
    with pytest.raises(ValueError, match=match):
        _form(assumed=given)


def test_standalone_assumption_boundary_and_sorted_view(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p
    die, cfg, _ = _catalogue()
    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    entry = _form(assumed=[{"what": "seat_resistance", "value": 0.01, "source": "s" * 200},
                           {"what": "holder_geometry", "value": None, "source": ""}])
    assert [r["what"] for r in entry["assumed"]] == ["holder_geometry", "seat_resistance"]
    assert entry["assumed"][1] == {"what": "seat_resistance", "value": 0.01,
                                    "unit": "m2 K/W", "source": "s" * 200}
    p.put("Synthetic Die", "Config A", "rated", entry)
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["assumed"] == entry["assumed"]
    with pytest.raises(ValueError, match="assumed must be a list"):
        _form(assumed={})


def test_assumed_merge_uses_run_relative_one_percent_and_none_is_source_only():
    run = _run()
    run["solver"].update(sheet_resistivity_assumed=["stator"],
                         sheet_resistivity_Ohm_m={"stator": 1e-12})
    assert _form(run, assumed=[{"what": "sheet_resistivity", "value": 1.01e-12}])["assumed"][0]["value"] == 1e-12
    with pytest.raises(ValueError, match="1.02e-12.*1e-12"):
        _form(run, assumed=[{"what": "sheet_resistivity", "value": 1.02e-12}])
    assert _form(run, assumed=[{"what": "sheet_resistivity", "value": None,
                                "source": "declared"}])["assumed"][0]["source"] == "declared"
    run["solver"]["sheet_resistivity_Ohm_m"]["stator"] = 0.0
    with pytest.raises(ValueError, match="1e-12.*0.0"):
        _form(run, assumed=[{"what": "sheet_resistivity", "value": 1e-12}])
    run["solver"]["sheet_resistivity_Ohm_m"].clear()
    with pytest.raises(ValueError, match="missing for assumed parts"):
        _form(run)
    run["solver"]["sheet_resistivity_assumed"] = [{}]
    with pytest.raises(ValueError, match="parts must be names"):
        _form(run)
    run["solver"]["sheet_resistivity_assumed"] = ["stator"]
    for bad in (float("inf"), "5.5e-7"):
        run["solver"]["sheet_resistivity_Ohm_m"] = {"stator": bad}
        with pytest.raises(ValueError, match="finite number"):
            _form(run)


@pytest.mark.parametrize("cooling,settings,expected", [
    ({"frame": "housed"}, {}, True),
    ({"frame": "open"}, {}, False),
    ({"frame": "housed", "inside_air": {"mode": "stated"}}, {}, False),
    ({"frame": "housed", "inside_air": {"mode": "default"}}, {}, False),
    ({"frame": "housed", "inside_air": {"mode": "off", "why": "open"}}, {}, False),
    ({"frame": "housed", "outer": {"mode": "robotics"}, "end_faces": {"mode": "still"}}, {}, False),
    ({"frame": "housed", "mode": "robotics", "end_faces_mode": "still"}, {}, False),
    ({}, {"frame": "housed", "coolMode": "robotics", "endFaces": "still"}, False),
    ({}, {"frame": "housed", "mode": "robotics", "end_faces_mode": "still"}, False),
    ({"frame": "housed", "outer": "bad", "end_faces": []}, {}, True),
])
def test_inside_air_missing_uses_payload_and_run_fallback(cooling, settings, expected):
    run = _run(solve_type="coupled")
    run["settings"]["coupled"]["thermal_settings"] = settings
    thermal = _thermal(run)
    thermal["field"]["cooling"] = cooling
    assert ("inside_air" in _form(run, thermal, kind="body")["missing"]) is expected
    assert "inside_air" not in _form()["missing"]


@pytest.mark.parametrize("kind", ["coupled", "body"])
def test_inside_air_payload_precedes_conflicting_settings_and_admin_name(kind):
    run = _run(solve_type="coupled")
    run["settings"]["coupled"]["thermal_settings"] = {"frame": "housed", "coolMode": "robotics", "endFaces": "still"}
    thermal = _thermal(run)
    thermal["field"]["cooling"] = {"frame": "housed", "outer": {"mode": "air"},
                                     "end_faces": {"mode": "off"}}
    assert "inside_air" in _form(run, thermal, kind=kind)["missing"]
    thermal["field"]["cooling"] = {"frame": "open", "outer": {"mode": "air"},
                                     "end_faces": {"mode": "off"}}
    assert "inside_air" not in _form(run, thermal, kind=kind)["missing"]
    assert "inside_air" in _form(run, thermal, kind=kind, missing=["inside_air"])["missing"]
    field_run = _run()
    field_run["settings"]["coupled"]["thermal_settings"] = {"frame": "housed"}
    assert "inside_air" not in _form(field_run)["missing"]


def test_assumed_old_entry_reads_empty_and_route_passes_value(env, monkeypatch):
    from motor_ai_sim.field3d import point_results as p
    die, cfg, _ = _catalogue()
    monkeypatch.setattr(p, "_path", lambda: env["tmp"] / "field3d_points.json")
    old = _form()
    old.pop("assumed")
    p.put("Synthetic Die", "Config A", "rated", old)
    assert p.view("Synthetic Die", "Config A", die, cfg)[0]["assumed"] == []
    recorded = {}
    monkeypatch.setattr(p, "form_entry", lambda *a, **kw: recorded.update(kw) or copy.deepcopy(old))
    body = {"die": DIE, "config": PUB, "duty": DUTY, "kind": "field", "run": _run(),
            "assumed": [{"what": "seat_resistance", "value": 0.01, "source": "synthetic"}]}
    response = client.post("/api/static3d/points", json=body, headers=env["admin"])
    assert response.status_code == 200 and recorded["assumed"] == body["assumed"]
    monkeypatch.setattr(p, "form_entry", lambda *a, **kw: (_ for _ in ()).throw(ValueError("unknown assumed item")))
    response = client.post("/api/static3d/points", json=body, headers=env["admin"])
    assert response.status_code == 422 and "unknown assumed item" in response.text
