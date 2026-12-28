"""Absent and explicit zero external heat preserve the legacy thermal identity.

These are deliberately exact assertions: zero watts must not grow a physical
cache key, add report rows, or perturb the source array. The cases cover the
three distinct node topologies that consume thermal maps.
"""
from __future__ import annotations

import pytest

from tests.test_thermal_routes import GEO_30MM, store_em_run


_FAST = {
    "n_steps_per_period": 4, "n_periods": 1.0, "mesh_size_mm": 2.5,
    "min_size_mm": 0.6, "n_sectors": 2, "I_phase_rms": 20.0,
    "rpm": 3000.0, "gamma_deg": 0.0, "coil_temp_c": 120.0,
}


@pytest.fixture(scope="module")
def _real_em_map():
    """Use the existing small real map fixture, with all stores redirected."""
    import pathlib
    import tempfile
    import time

    from motor_ai_sim.routes import simulation as sim
    from motor_ai_sim.routes import thermal as th

    mp = pytest.MonkeyPatch()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="added_heat_zero_"))
    old_snap = dict(sim._transient_field_snap)
    old_loss_maps = dict(th._LOSS_MAPS)
    mp.setattr(sim, "_transient_field_store_path", lambda: str(tmp / "snap.pkl"))
    mp.setattr(th, "_last_store_path", lambda: str(tmp / "last.pkl"))
    mp.setattr(th, "_loss_maps_path", lambda: str(tmp / "loss.pkl"))
    mp.setattr(th, "_LAST", {}, raising=True)
    mp.setattr(th, "_LAST_LOADED", True, raising=True)
    mp.setattr(th, "_LOSS_MAPS_LOADED", True, raising=True)
    sim._transient_field_snap.clear()
    th._LOSS_MAPS.clear()
    th._FIELD_CACHE.clear()
    run = store_em_run(GEO_30MM, run_id="added-heat-zero", phys=_FAST)
    time.sleep(0.3)
    yield run
    sim._transient_field_snap.clear()
    sim._transient_field_snap.update(old_snap)
    th._LOSS_MAPS.clear()
    th._LOSS_MAPS.update(old_loss_maps)
    th._FIELD_CACHE.clear()
    mp.undo()

_KEY = {
    "ambient_temp": 40.0, "h_conv": 25.0, "slot_k": 0.0,
    "rpm": 2520.0, "gamma_deg": 0.0, "I_phase_rms": 11.6,
    "n_steps_per_period": 4, "n_periods": 1.0,
    "mesh_size_mm": 2.5, "min_size_mm": 0.6, "outer_air_factor": 1.3,
    "n_sectors": 2, "coil_temp_c": 120.0, "component_mesh": "",
    "cooling_mode": "robotics", "air_speed_mps": 0.0,
    "fluid": "water", "fluid_temp_in_c": 25.0, "flow_lpm": 0.0,
}


@pytest.mark.parametrize("case", ["housing", "bearing", "open"])
def test_absent_and_explicit_zero_sources_keep_exact_physics_identity(
        case, _real_em_map, monkeypatch):
    from motor_ai_sim.routes import thermal as th
    from motor_ai_sim.thermal_added_heat import active_heat_key, by_place, named_budget

    kw = dict(_KEY)
    if case == "housing":
        kw.update(frame="housed", heat_path="housing")
    elif case == "bearing":
        # A shaft path with a bearing node has the separate holder topology.
        kw.update(frame="housed", heat_path="shaft", bore_mode="none")
    else:
        kw.update(frame="open", open_air_speed_mps=8.0, heat_path="none")

    base = th._field_cache_key(None, {}, **kw)
    absent_key = base + active_heat_key(None)
    empty_key = base + active_heat_key([])
    explicit_zero_key = base + active_heat_key([
        {"name": "zero source", "W": 0.0, "into": "housing"},
    ])
    assert absent_key == empty_key == explicit_zero_key

    absent_places = by_place(None)
    zero_places = by_place([{"name": "zero source", "W": 0.0, "into": "housing"}])
    assert absent_places == zero_places
    assert named_budget(None) == named_budget([
        {"name": "zero source", "W": 0.0, "into": "housing"},
    ]) == []

    # Clear the field cache before EACH calculation, then compare the real map
    # and budget exactly. Timing fields are the only expected differences.
    from motor_ai_sim.routes import thermal as th
    import json

    solve_kw = {
        **_FAST,
        "geo": json.dumps(GEO_30MM),
        "ambient_temp": 40.0,
        "cooling_mode": "robotics" if case == "housing" else "air",
        "air_speed_mps": 10.0,
        "frame": "open" if case == "open" else "housed",
        "open_air_speed_mps": 8.0 if case == "open" else 0.0,
        "heat_path": "housing" if case == "housing" else "none",
        "bearing_node": "auto" if case == "bearing" else "off",
        "end_faces": "still",
    }
    if case == "bearing":
        # Pin a public, readable pair so this case cannot silently degenerate
        # into the no-bearing branch when the developer's active die changes.
        from motor_ai_sim import mech_losses as ml
        assignment = {
            "A": {"card": "618/8-2Z"},
            "B": {"card": "618/8-2Z"},
            "lubrication": "grease", "preload_n": 0,
            "temp_source": "manual", "temp_c": 59,
        }
        monkeypatch.setattr(
            ml, "machine_bearings",
            lambda die=None, cfg=None: (dict(assignment), "synthetic", "test"),
            raising=True)
        # Candidate geometry is correctly refused by the production resolver,
        # because it cannot borrow the active machine's bearing assignment.
        # This synthetic test supplies its own assignment and delegates the
        # actual loss calculation to the public mechanical model instead.
        def _synthetic_mech(geo_ov, *, rpm, bearing_temp_c=None, point=None,
                            cooling_identity=None, slot_k=None,
                            authorization=None):
            geo_live = ml.live_geometry(geo_ov)
            mech = ml.machine_mech_losses(
                rpm=float(rpm), assignment=dict(assignment),
                geo_override=geo_ov, geometry=geo_live,
                geometry_fingerprint=th._live_fingerprint(geo_ov),
                point=point, temp_c=bearing_temp_c,
                cooling_identity=cooling_identity, slot_k=slot_k,
                authorization=authorization, resolve_machine=False)
            out = {
                "has_any": False, "has_bearings": bool(mech),
                "P_bearings_W": 0.0, "P_windage_gap_W": 0.0,
                "P_windage_faces_W": 0.0, "per_end_W": {},
                "mech": mech, "windage": None,
                "bearing_temp_c": None, "bearing_temp_source": None,
                "assignment": dict(assignment), "note": "synthetic assignment",
            }
            if mech:
                out["bearing_temp_c"] = mech.get("bearing_temp_c")
                out["bearing_temp_source"] = mech.get("bearing_temp_source")
                out["P_bearings_W"] = float(mech.get("P_bearings_W") or 0.0)
                out["per_end_W"] = {
                    str(b.get("end")): float(b.get("P_W") or 0.0)
                    for b in (mech.get("bearings") or [])}
                windage = mech.get("windage") or {}
                out["windage"] = windage
                out["P_windage_gap_W"] = float(windage.get("P_gap_W") or 0.0)
                out["P_windage_faces_W"] = float(
                    windage.get("P_faces_W") or 0.0)
            out["has_any"] = bool(out["P_bearings_W"] > 0.0
                                  or out["P_windage_gap_W"] > 0.0
                                  or out["P_windage_faces_W"] > 0.0)
            return out
        monkeypatch.setattr(th, "_resolve_mech_losses", _synthetic_mech,
                            raising=True)
    if case == "bearing":
        zero_source = [{"name": "zero cover source", "W": 0.0,
                        "into": "bearing_cover_front"}]
    else:
        zero_source = [{"name": "zero housing source", "W": 0.0,
                        "into": "housing"}]
    th._FIELD_CACHE.clear()
    absent = th.solve_thermal_field(**solve_kw)
    th._FIELD_CACHE.clear()
    explicit_zero = th.solve_thermal_field(**solve_kw, added_heat=zero_source,
                                           arm_g_w_per_k=0.0)
    if case == "bearing":
        assert absent["cooling"]["bearing_node"]["mode"] == "solved"
        assert explicit_zero["cooling"]["bearing_node"]["mode"] == "solved"
    volatile = {"solve_time_s", "elapsed_s", "cached"}
    assert {k: v for k, v in absent.items() if k not in volatile} == {
        k: v for k, v in explicit_zero.items() if k not in volatile
    }


def _hot_housing_map(*, added_rows=None, bearing_delta=None):
    """Hand-solvable map: Ts=61.2, Th=80.8, Qbody=100 W.

    The stator also has a direct 1 W/K path to the 20 C room and makes 2 W.
    Contact G=2 W/K therefore carries -39.2 W (body to stator), while the
    body film carries 60.8 W. Eliminating the body must give Tref=120 C and
    Gseries=2/3 W/K without turning the signed flow into a negative G.
    """
    delta = dict(bearing_delta or {})
    return {
        "components": {
            "winding": {"avg": 66.2, "max": 66.2},
            "stator": {"avg": 61.2, "max": 61.2},
            "rotor": {"avg": 71.2, "max": 71.2},
            "magnet": {"avg": 76.2, "max": 76.2},
        },
        "ambient_temp": 20.0,
        "P_cu_exact_W": 0.5,
        "P_mag_eddy_W": 0.5,
        "added_heat": ([{"name": "housing heater", "W": 100.0,
                          "into": "housing"}]
                       if added_rows is None else added_rows),
        "cooling": {
            "outer": {"area_m2": 0.0, "t_sink_c": 20.0,
                      "emissivity": 0.9},
            "heat_budget": {"losses_W": 2.0, "coil_W": 0.5,
                            "gap_W": 1.0, "bore_W": 0.0,
                            "shaft_ends_W": 0.0, "bearings_W": 0.0,
                            "housing_W": 60.8},
            "heat_path": {
                "option": "housing", "body": "housing", "t_body_c": 80.8,
                "G_film_W_per_K": 1.0, "added_heat_W": 100.0,
                "contact": {"G_W_per_K": 2.0, "heat_W": -39.2},
            },
            "bearing_node": ({"mode": "solved", "delta": delta}
                             if delta else {"mode": "off"}),
        },
    }


def _solve_stator_body(p_stator_w):
    """Fresh 2x2 solve of the unreduced stator/body system."""
    # 3*Ts - 2*Th = Pstat + 1*Tamb; -2*Ts + 3*Th = Qbody + 1*Tamb.
    rhs_s = float(p_stator_w) + 20.0
    rhs_h = 100.0 + 20.0
    det = 3.0 * 3.0 - 2.0 * 2.0
    return ((3.0 * rhs_s + 2.0 * rhs_h) / det,
            (2.0 * rhs_s + 3.0 * rhs_h) / det)


def test_hot_housing_signed_reduction_matches_fresh_full_linear_solves():
    from dataclasses import replace
    from motor_ai_sim import coupled_continuous_rating as rating
    from motor_ai_sim import thermal_duty_cycle as duty

    net = duty.network_from_steady(_hot_housing_map(), mount_g_w_per_k=1.0,
                                   mount_temp_c=20.0, t_ambient_c=20.0,
                                   surface_fit=True)
    assert net.housing_G_fixed == pytest.approx(2.0 / 3.0)
    assert net.sink("housing") == pytest.approx(120.0)
    assert net.G["s_mount"] == pytest.approx(1.0)
    assert "housing" in net.virtual_sink_flows
    assert net.t_start_c == pytest.approx(20.0)

    assert net.G["w_s"] == pytest.approx(0.1)
    assert net.G["r_s"] == pytest.approx(0.1)
    assert net.G["m_r"] == pytest.approx(0.1)
    assert all(float(g) >= 0.0 for g in net.G.values())

    loss = {"winding": 0.5, "stator": 0.5, "rotor": 0.5,
            "magnet": 0.5, "coil_ref_c": 66.2, "rpm": 0.0,
            "split": {}, "cu_ac_fraction": 0.0, "eddy_f0": 1.0}
    caps = {node: 20.0 for node in duty.NODES}
    for scale, p_total in ((1.0, 2.0), (0.5, 1.625)):
        # Exercise the rating current law, then disable copper-temperature
        # feedback so the independent linear oracle remains exact.
        segment = replace(rating._segment_at(loss, 0.5, scale, "continuous"),
                          copper_feedback=False)
        state, ok = duty.steady_state_checked(segment, net, caps, tol_k=1e-4)
        assert ok
        ts_full, th_full = _solve_stator_body(p_total)
        assert state["stator"] == pytest.approx(ts_full, abs=0.01)
        assert state["winding"] == pytest.approx(
            ts_full + segment.losses["winding"] / 0.1, abs=0.01)
        assert state["rotor"] == pytest.approx(ts_full + 10.0, abs=0.01)
        assert state["magnet"] == pytest.approx(ts_full + 15.0, abs=0.01)
        assert th_full == pytest.approx((100.0 + 20.0 + 2.0 * ts_full) / 3.0)
        flows = duty._flows(state, net)
        external = flows["mount"] + flows["housing"]
        assert external == pytest.approx(segment.total_W, abs=0.01)
        if scale == 1.0:
            ttl = duty.time_to_limit(
                duty.Profile("S2", (segment,), cycle_s=1.0, t_start_c=20.0),
                net, caps, limits={node: 200.0 for node in duty.NODES})
            assert ttl["s1_established"] is True
            assert ttl["s2_time_to_limit_s"] is None
            assert ttl["settles_at_c"]["stator"] == pytest.approx(61.2,
                                                                   abs=0.02)
    assert _solve_stator_body(2.0) == pytest.approx((61.2, 80.8))


def test_a_rotor_leg_into_the_hot_housing_is_eliminated_with_the_stator_leg():
    """Rotor and stator both end in the housing, which is hotter than either: one exact
    elimination, every conductance positive, the solved flows given back."""
    from motor_ai_sim import thermal_duty_cycle as duty
    from motor_ai_sim.simulation.bearing_holder import _delta_through_body

    g_r, g_s, g_film = 0.5, 2.0, 1.0
    ts, tr, amb, q = 61.2, 71.2, 20.0, 100.0
    tb = (g_s * ts + g_r * tr + g_film * amb + q) / (g_s + g_r + g_film)
    assert tb > tr > ts
    delta = _delta_through_body(
        {"G_rotor_stator_W_per_K": g_r, "G_rotor_air_W_per_K": 0.0, "G_stator_air_W_per_K": 0.0,
         "P_to_air_W": 0.0, "P_to_stator_W": 0.0, "P_to_rotor_W": 0.0},
        t_rotor_c=tr, t_body_c=tb, t_ambient_c=amb, body_network={"body_has_own_heat": True})
    assert delta["G_rotor_stator_W_per_K"] == 0.0 and delta["rotor_to_body_W"] < 0.0
    thermal = _hot_housing_map(bearing_delta=delta)
    thermal["cooling"]["heat_path"].update(t_body_c=tb, contact={"G_W_per_K": g_s, "heat_W": g_s * (ts - tb)})
    thermal["cooling"]["heat_budget"]["housing_W"] = g_film * (tb - amb)
    net = duty.network_from_steady(thermal, mount_g_w_per_k=1.0, mount_temp_c=amb, t_ambient_c=amb, surface_fit=True)
    total = g_r + g_s + g_film
    t_ref = amb + q / g_film
    assert net.housing_G_fixed == pytest.approx(g_s * g_film / total)
    assert net.G["r_bearings_body"] == pytest.approx(g_r * g_film / total)
    assert net.G["r_s_holders"] == pytest.approx(g_r * g_s / total)
    assert net.sink("housing") == net.sink("bearings_body") == pytest.approx(t_ref)
    assert all(float(g) >= 0.0 for g in net.G.values())
    # what leaves the stator and the rotor towards the housing is what the full system says
    link = net.G["r_s_holders"] * (tr - ts)
    assert net.housing_G_fixed * (ts - t_ref) - link == pytest.approx(g_s * (ts - tb))
    assert net.G["r_bearings_body"] * (tr - t_ref) + link == pytest.approx(g_r * (tr - tb))


def test_bearing_holders_that_end_in_the_housing_are_the_housings_leg_not_the_stators():
    """Nothing added, holders in the housing, solved bearing nodes: the friction and the rotor leg enter the
    housing, and the network gives the map back.  A stator holder and a level path keep their own reading."""
    from motor_ai_sim import thermal_duty_cycle as duty

    g_r, g_s, g_film, fric = 0.5, 2.0, 1.0, 3.0
    ts, tr, amb = 61.2, 48.0, 20.0
    tb = (g_s * ts + g_r * tr + g_film * amb + fric) / (g_s + g_r + g_film)
    assert tr < tb < ts                                       # the heat runs from the housing into the rotor
    raw = {"G_rotor_stator_W_per_K": g_r, "G_rotor_air_W_per_K": 0.0, "G_stator_air_W_per_K": 0.0,
           "P_to_air_W": 0.0, "P_to_stator_W": fric, "P_to_rotor_W": 0.0}
    thermal = _hot_housing_map(added_rows=[])
    cool = thermal["cooling"]
    thermal["components"]["rotor"].update(avg=tr, max=tr)
    cool["heat_path"].update(t_body_c=tb, added_heat_W=0.0, contact={"G_W_per_K": g_s, "heat_W": g_s * (ts - tb)})
    cool["heat_budget"]["housing_W"] = g_film * (tb - amb)
    cool["bearing_node"] = {"mode": "solved", "holder_to": "heat_path", "t_ambient_c": amb, "delta": dict(raw),
                            "ends": [{"end": "A", "shaft_seat_mean_c": tr, "delta": dict(raw)}]}

    delta = duty.solved_bearing_delta(cool)
    assert delta["P_to_body_W"] == pytest.approx(fric) and delta["P_to_stator_W"] == 0.0
    assert delta["rotor_to_body_W"] == pytest.approx(g_r * (tr - tb)) and delta["G_rotor_stator_W_per_K"] == 0.0
    assert cool["bearing_node"]["delta"] == raw               # the map is not touched
    net = duty.network_from_steady(thermal, t_ambient_c=amb, surface_fit=True)
    t_ref, link = net.sink("housing"), net.G["r_s_holders"] * (tr - ts)
    assert t_ref == pytest.approx(amb + fric / g_film)
    assert net.housing_G_fixed * (ts - t_ref) - link == pytest.approx(g_s * (ts - tb), rel=1e-5)
    assert net.G["r_bearings_body"] * (tr - t_ref) + link == pytest.approx(g_r * (tr - tb), rel=1e-5)
    assert all(float(g) >= 0.0 for g in net.G.values())

    for keep in ({"holder_to": "stator"}, {"level": "low"}):
        assert duty.solved_bearing_delta({**cool, "bearing_node": {**cool["bearing_node"], **keep}}) == raw
    assert duty.solved_bearing_delta({"bearing_node": {"mode": "off", "delta": raw}}) == {}


def test_a_housing_that_does_not_balance_is_refused():
    from motor_ai_sim.thermal_duty_cycle import DutyCycleError, network_from_steady

    thermal = _hot_housing_map()
    thermal["cooling"]["heat_path"]["contact"]["heat_W"] = 39.2
    with pytest.raises(DutyCycleError) as error:
        network_from_steady(thermal, mount_g_w_per_k=1.0, mount_temp_c=20.0, t_ambient_c=20.0, surface_fit=True)
    assert error.value.code == "duty_cycle_bad_housing_balance"


def test_fixed_shaft_heat_is_converted_once_and_never_scales_with_current():
    from motor_ai_sim import coupled_continuous_rating as rating
    from motor_ai_sim import thermal_duty_cycle as duty

    summary = {"P_stranded_W": 40.0, "P_core_W": 6.0,
               "P_solid_W": 4.0, "coil_temp_C": 120.0,
               "rpm": 3000.0, "T_em_avg_Nm": 2.0,
               "I_phase_rms_A": 10.0}
    thermal = {"P_cu_exact_W": 40.0, "P_mag_eddy_W": 3.0,
               "added_heat": [{"name": "shaft heater", "W": 12.5,
                                "into": "shaft"}],
               "cooling": {"mech_losses": {}}}
    loss = duty.losses_by_node(summary, thermal)
    assert loss["added_heat_shaft_W"] == pytest.approx(12.5)
    assert loss["total_W"] == pytest.approx(sum(loss[n] for n in duty.NODES))
    assert "added_heat_shaft_W" not in rating._held_watts(loss, 1.0)

    full = rating._segment_at(loss, 40.0, 1.0, "rated")
    half = rating._segment_at(loss, 40.0, 0.5, "rated")
    for seg in (full, half):
        powers = duty._seg_powers(seg, {n: 120.0 for n in duty.NODES},
                                  duty.Network(G={}))
        assert seg.losses["added_heat_shaft_W"] == pytest.approx(12.5)
        assert powers["rotor"] == pytest.approx(
            seg.losses["rotor"] + 12.5)
        assert seg.total_W == pytest.approx(
            sum(seg.losses[n] for n in duty.NODES) + 12.5)
    assert half.losses["winding"] == pytest.approx(10.0)

    ref = {"T_em_avg_Nm": 2.0, "rpm": 3000.0,
           "I_phase_rms_A": 10.0}
    with_heat = rating._power_block(ref, loss, 40.0, 0.5, 120.0)
    without_heat = rating._power_block(
        ref, {k: v for k, v in loss.items() if k != "added_heat_shaft_W"},
        40.0, 0.5, 120.0)
    assert with_heat["P_loss_em_W"] == pytest.approx(without_heat["P_loss_em_W"])
    assert with_heat["P_other_loss_W"] == pytest.approx(
        without_heat["P_other_loss_W"])


@pytest.mark.parametrize("into", ["bearing_cover_front", "bearing_cover_rear"])
def test_positive_cover_heat_is_refused_by_name_and_zero_is_inactive(into):
    from motor_ai_sim.thermal_duty_cycle import DutyCycleError, network_from_steady

    positive = _hot_housing_map(added_rows=[
        {"name": "named seat heater", "W": 1.0, "into": into}])
    with pytest.raises(DutyCycleError) as error:
        network_from_steady(positive, t_ambient_c=20.0)
    assert error.value.code == "duty_cycle_bearing_cover_heat_unsupported"
    assert "named seat heater" in str(error.value) and into in str(error.value)
    assert "high-side" in str(error.value)

    zero = _hot_housing_map(added_rows=[
        {"name": "inactive seat heater", "W": 0.0, "into": into}])
    # Remove the active housing-source metadata as a zero cover source must not
    # activate that reduction either.
    zero["cooling"]["heat_path"].pop("added_heat_W")
    net = network_from_steady(zero, t_ambient_c=20.0)
    assert not net.virtual_sink_flows
