"""The bearing friction of a run belongs to the run's OWN operating point.

A machine whose bearing temperature comes "from the thermal map" reads the one map its workspace remembers, the last.  Until 27 December 2026 the geometry was all that
was compared: a run was billed at the bearing of whichever duty had been solved before it, and the map a coupled loop leaves behind at a winding limit gave the bearing
of a steady state the machine never reached.  The grease thins with temperature, so both make the friction too small, by a factor of two and more, on a number that is
stored with the run and shown as a result.

The rule: a map counts for the point it was solved at and for nothing else, the map of a moment gives the bearing of that moment, and without a map that fits it is the
temperature saved on the machine, else 70 °C, with the reason beside it."""
from __future__ import annotations

import pytest

#: a public pair of catalogue bearings; "thermal" = take the temperature off the map
MACHINE = {"A": {"card": "61811-2RS1"}, "B": {"card": "61811-2RS1"}, "lubrication": "grease", "preload_n": 0, "temp_source": "thermal"}
POINT = {"rpm": 3000.0, "I_phase_rms": 40.0, "gamma_deg": 5.0}
STEADY = {"winding": {"avg": 150.0, "max": 160.0}, "stator": {"avg": 110.0, "max": 120.0}, "rotor": {"avg": 100.0, "max": 104.0},
          "magnet": {"avg": 101.0, "max": 103.0}, "shaft": {"avg": 97.0, "max": 99.0}}
COOLING_ID = {"cooling_mode": "air", "air_speed_mps": 5.0}
MATERIALS_ID = {"assignment": {"stator_core": "synthetic"},
                "cards": {"stator_core": {"k": 20.0}},
                "insulation": {}, "slot_k": 0.0}
BEARING_ID = {"raw": MACHINE, "assignment": MACHINE,
              "cards": {}, "lubricants": {}}


def _map_provenance(fp, params, result):
    from motor_ai_sim.thermal_map_identity import capture

    return capture(geometry_fingerprint=fp, point=params, cooling=COOLING_ID,
                   bearings=BEARING_ID, materials=MATERIALS_ID,
                   state=str(result.get("state") or "steady"))


def _solved(bearing=90.0, **parts):
    """A solved map as far as the bearing is concerned."""
    return {"ok": True, "components": {k: dict(v, **({"avg": parts[k]} if k in parts else {})) for k, v in STEADY.items()},
            "cooling": {"bearing_node": {"mode": "solved", "t_bearing_max_c": bearing}}}


@pytest.fixture
def last_map(monkeypatch):
    """``last_map(result, **point)``: what the workspace remembers."""
    from motor_ai_sim import mech_losses as ml
    from motor_ai_sim import thermal_map_identity as identity
    from motor_ai_sim.routes import thermal as th

    monkeypatch.setattr(ml, "_cooling_of_this_request", lambda authorization=None: dict(COOLING_ID))
    monkeypatch.setattr(identity, "effective_bearing_identity", lambda raw: {
        "raw": dict(raw or {}), "assignment": dict(raw or {}),
        "cards": {}, "lubricants": {}})
    monkeypatch.setattr(identity, "effective_material_identity",
                        lambda **_kw: dict(MATERIALS_ID))

    def remember(result, fp="MINE", **point):
        monkeypatch.setattr(th, "_load_last", lambda: None)
        params = {**POINT, "coil_temp_c": 150.0, **point}
        monkeypatch.setattr(th, "_LAST", {"field": {
            "geometry_fingerprint": fp, "params": params, "result": result,
            "provenance": _map_provenance(fp, params, result)}})
    return remember


def _resolve(point=POINT, fp="MINE", machine=MACHINE, **over):
    from motor_ai_sim.mech_losses import resolve_bearing_temp
    return resolve_bearing_temp(machine, geometry_fingerprint=fp,
                                point=None if point is None else {**point, **over},
                                cooling_identity=COOLING_ID, materials=MATERIALS_ID, slot_k=0.0)


# ── which map ──

@pytest.mark.parametrize("other", [{"rpm": 1500.0}, {"I_phase_rms": 55.0}, {"gamma_deg": 20.0}, {"rpm": None}])
def test_the_map_of_another_point_is_not_this_runs(last_map, other):
    last_map(_solved(168.0), **other)
    t, source, note = _resolve()
    assert (t, source) == (70.0, "default") and "70 °C assumed" in note
    assert note.startswith("no thermal map of this operating point — " if None not in other.values() else "the last thermal map does not say its operating point — ")


def test_the_reason_names_the_point_of_the_map_that_was_left_out(last_map):
    from motor_ai_sim.report import bearing_note_text
    last_map(_solved(168.0), rpm=1500.0, I_phase_rms=15.0, gamma_deg=3.7)
    note = _resolve()[2]
    assert "the last one is of 1500 rpm, 15 A, 3.7°; 70 °C assumed" in note
    # a report prints the clause and keeps the other duty to itself
    text = bearing_note_text({"bearing_temp_c": 70.0, "bearing_temp_source": "default", "bearing_temp_note": note})
    assert "(no thermal map of this operating point)" in text and "1500" not in text
    # and the temperature somebody saved on the machine still comes before the assumed one
    t, source, note = _resolve(machine={**MACHINE, "temp_c": 59})
    assert (t, source) == (59.0, "assigned") and note.startswith("the bearing temperature saved on this machine — no thermal map of this operating point")


def test_the_map_of_this_very_point_is(last_map):
    last_map(_solved(90.0))
    t, source, note = _resolve()
    assert (t, source) == (90.0, "thermal") and note.startswith("from the thermal map of this operating point — ")
    # the rounding of a stored duty, and an angle written the other way round
    assert _resolve(rpm=3000.4, I_phase_rms=40.04, gamma_deg=5.04)[:2] == (90.0, "thermal")
    assert _resolve(gamma_deg=-355.0)[:2] == (90.0, "thermal")


def test_a_run_on_the_way_to_the_maps_state_has_not_its_bearing(last_map):
    """A short peak is solved at the winding limit; the steady state of the same point lies beyond it."""
    last_map(_solved(168.0, winding=210.0))
    t, source, note = _resolve(coil_temp_c=175.0)
    assert (t, source) == (70.0, "default") and "a state not reached here — its winding is at 210 °C, this one at 175 °C; 70 °C assumed" in note
    assert _resolve(coil_temp_c=206.0)[:2] == (168.0, "thermal")          # the same state, to a few kelvin
    assert _resolve(coil_temp_c=230.0)[:2] == (168.0, "thermal")          # a cautious typed value says nothing about the way
    assert _resolve()[:2] == (168.0, "thermal")                           # a run that names no winding temperature: a thermal solve


def test_a_calculation_that_names_no_point_gets_no_map(last_map):
    """Without a point and without a fingerprint even another MOTOR's map used to be taken."""
    last_map(_solved(168.0), fp="ANOTHER-MOTOR")
    for point, fp in ((None, None), (None, "ANOTHER-MOTOR"), ({"rpm": 3000.0}, "ANOTHER-MOTOR"), (POINT, "MINE")):
        assert _resolve(point, fp)[:2] == (70.0, "default")
    last_map({"components": {"winding": {"avg": 90.0}}})                   # the right map, with nothing about a shaft in it
    assert _resolve()[:2] == (70.0, "default")


def test_the_loop_and_a_typed_temperature_stay_above_all_maps(last_map):
    from motor_ai_sim import mech_losses as ml
    last_map(_solved(168.0))
    assert ml.resolve_bearing_temp(MACHINE, geometry_fingerprint="MINE", point=POINT, override_c=93.4)[:2] == (93.4, "coupled")
    assert _resolve(machine={**MACHINE, "temp_source": "manual", "temp_c": 59})[:2] == (59.0, "assigned")


# ── the map of a moment ──

MOMENT = {"winding": 190.0, "stator": 95.0, "rotor": 60.0, "magnet": 58.0}


def _runaway():
    """The map a loop was at when it stopped, with triangles: a steady state far beyond the winding limit."""
    parts = [(2, 420.0), (1, 330.0), (5, 320.0), (4, 321.0), (6, 310.0)]          # winding, stator, rotor, magnet, shaft: one triangle each
    m = _solved(300.0, winding=420.0, stator=330.0, rotor=320.0, magnet=321.0, shaft=310.0)
    return {**m, "ambient_temp": 40.0, "triangles": [[3 * i, 3 * i + 1, 3 * i + 2] for i in range(len(parts))], "domain_per_tri": [p for p, _ in parts],
            "temperature_per_node": [t for _, t in parts for _ in range(3)]}


def test_the_map_at_a_limit_gives_the_bearing_of_that_moment(last_map):
    from motor_ai_sim.mech_losses import bearing_temp_from_map
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes

    steady = _runaway()
    at_limit = rescale_map_to_nodes(steady, MOMENT)
    assert at_limit["state"] == "limited" and at_limit["cooling"]["bearing_node"]["t_bearing_max_c"] == 300.0   # labelled, and still the steady one
    assert bearing_temp_from_map(steady)[0] == 300.0
    assert bearing_temp_from_map(at_limit)[0] == pytest.approx(60.0 + (300.0 - 320.0))
    last_map(at_limit)
    t, source, note = _resolve(coil_temp_c=200.0)
    assert (t, source) == (pytest.approx(40.0), "limit") and note.startswith("at the moment this operating point reached its limit — ")
    # a run of the same point with a cold winding is not at that moment, and a thermal solve is after the steady state
    assert _resolve(coil_temp_c=20.0)[:2] == (70.0, "default")
    assert _resolve()[:2] == (70.0, "default") and "of the moment it reached a limit" in _resolve()[2]


def test_the_loops_own_last_pass_and_a_later_run_read_one_number():
    """The loop bills its pass at the limit with ``bearing_seat_at_limit_c``; a plain run after it reads the map the loop left."""
    from motor_ai_sim.mech_losses import bearing_temp_from_map
    from motor_ai_sim.routes import coupled as cp
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    from tests.test_coupled_limited_state import _ttl_block

    steady = _runaway()
    block = cp._limited_block(_ttl_block(), cooling={}, field=steady, passes=2, steady_converged=False, steady_runaway=False)
    moment = block["temperatures_at_limit"]
    assert block["bearing_seat_at_limit_c"] == pytest.approx(moment["rotor"] + 300.0 - 320.0, abs=0.01)
    assert bearing_temp_from_map(rescale_map_to_nodes(steady, moment))[0] == pytest.approx(block["bearing_seat_at_limit_c"], abs=0.01)


def test_a_moment_whose_map_cannot_say_it_gives_nothing():
    from motor_ai_sim.mech_losses import bearing_temp_from_map
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes

    at_limit = rescale_map_to_nodes(_runaway(), MOMENT)
    snap = at_limit["transient_snapshot"]
    for broken in ({**snap, "node_temps_c": {"winding": 190.0}}, {k: v for k, v in snap.items() if k != "calibration_components_c"}):
        assert bearing_temp_from_map({**at_limit, "transient_snapshot": broken}) is None


# ── who asks, and with which point ──

def test_a_stored_run_is_billed_at_its_own_point(last_map, monkeypatch):
    from motor_ai_sim import mech_losses as ml
    from motor_ai_sim.routes import simulation as sim

    monkeypatch.setattr(ml, "machine_bearings", lambda die=None, cfg=None: (dict(MACHINE), "TESTDIE", "L35"))
    monkeypatch.setattr(ml, "live_geometry", lambda ov=None: {"rotor_outer_radius": 56.3, "air_gap": 0.5, "motor_length": 35, "sleeve_thickness": 0})

    def fields(**over):
        return sim._mech_loss_fields({"geo_fingerprint": "MINE"}, geo_override=None, rpm=3000.0, p_mech_w=5000.0, p_loss_w=300.0, efficiency=0.94, op_mode="motor",
                                     mass_components=[{"name": "Shaft (steel)", "mass_kg": 1.3}], point={**POINT, "coil_temp_c": 150.0, **over})
    last_map(_solved(168.0), I_phase_rms=90.0)
    foreign = fields()
    assert (foreign["bearing_temp_c"], foreign["bearing_temp_source"]) == (70.0, "default") and "no thermal map of this operating point" in foreign["bearing_temp_note"]
    own = fields(I_phase_rms=90.0)
    assert (own["bearing_temp_c"], own["bearing_temp_source"]) == (168.0, "thermal")
    assert own["P_bearings_W"] < foreign["P_bearings_W"]                   # the grease of the other point is thinner: that much friction would have gone missing


def test_the_summary_names_the_current_of_the_leads(monkeypatch):
    """A thermal map is filed with the current of the request, that of the leads; the solver behind a summary speaks of the winding, 1/sqrt(3) of it in a delta."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_physics_regression as T
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.routes import simulation as S
    from tests.test_shaft_convention import _sb

    seen = []
    monkeypatch.setattr(S, "_mech_loss_fields", lambda sbres, **k: seen.append(k["point"]) or {})
    set_request_materials(T.OVERRIDE)
    try:
        for joined in ("star", "delta"):
            S._build_transient_summary({**_sb(0.3), "star_delta": joined}, I_phase_rms=32.0, gamma_deg=7.0, coil_temp_c=120.0, geo_override=dict(T.GEO_30MM),
                                       skip_psi_pm_probe=True)
    finally:
        set_request_materials(None)
    assert [round(p["I_phase_rms"], 3) for p in seen] == [32.0, 55.426]
    assert all((p["rpm"], p["gamma_deg"], p["coil_temp_c"]) == (15000.0, 7.0, 120.0) for p in seen)


@pytest.mark.parametrize("joined, filed_with, temp, source", [
    ("star", 32.0, 168.0, "thermal"),
    ("delta", 32.0 * 3 ** 0.5, 168.0, "thermal"),        # the map of this very point: filed with the current of the leads
    ("delta", 32.0, 70.0, "default"),                    # a map whose LEADS carry what this machine's winding carries: another point
])
def test_a_delta_finds_the_map_of_its_leads_and_not_of_its_winding(last_map, monkeypatch, joined, filed_with, temp, source):
    """The whole way of a run, from the solver's result to the friction on its summary.  The solver behind it speaks of the winding, 32 A here in both connections."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_physics_regression as T
    from motor_ai_sim import mech_losses as ml
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.routes import simulation as S
    from tests.test_shaft_convention import _sb

    monkeypatch.setattr(ml, "machine_bearings", lambda die=None, cfg=None: (dict(MACHINE), "TESTDIE", "L35"))
    monkeypatch.setattr(S, "_geometry_fingerprint", lambda geo=None: "MINE")         # the machine of the request is the one on screen
    last_map(_solved(168.0), rpm=15000.0, I_phase_rms=filed_with, gamma_deg=7.0)
    set_request_materials(T.OVERRIDE)
    try:
        s = S._build_transient_summary({**_sb(0.3), "star_delta": joined, "geo_fingerprint": "MINE"}, I_phase_rms=32.0, gamma_deg=7.0, coil_temp_c=150.0,
                                       geo_override=dict(T.GEO_30MM), skip_psi_pm_probe=True)
    finally:
        set_request_materials(None)
    assert s["I_phase_rms_A"] == pytest.approx(32.0 * (3 ** 0.5 if joined == "delta" else 1.0), abs=0.01)
    assert (s["bearing_temp_c"], s["bearing_temp_source"]) == (temp, source)


def test_a_thermal_solve_asks_for_its_own_point(monkeypatch):
    """And names no winding temperature: it solves the steady state itself."""
    from motor_ai_sim.routes import thermal as th

    class _Stop(Exception):
        pass
    seen = []

    def resolve(geo, **k):
        seen.append(k)
        raise _Stop()
    monkeypatch.setattr(th, "_validate_field_params", lambda **kw: (kw["cooling_mode"], kw["bore_mode"]))
    monkeypatch.setattr(th, "_auto_coil_mesh", lambda c, m, g: c)
    monkeypatch.setattr(th, "_assignments", lambda: {})
    monkeypatch.setattr(th, "_resolve_mech_losses", resolve)
    with pytest.raises(_Stop):
        th.solve_thermal_field(rpm=2600.0, I_phase_rms=12.0, gamma_deg=3.0, cooling_mode="air", air_speed_mps=5.0)
    cooling = seen[0].pop("cooling_identity")
    assert (cooling["cooling_mode"], cooling["air_speed_mps"]) == ("air", 5.0)
    seen[0].pop("slot_k", None)
    assert seen == [{"rpm": 2600.0, "bearing_temp_c": None, "point": {"rpm": 2600.0, "I_phase_rms": 12.0, "gamma_deg": 3.0}}]


# ── the same point is not enough: everything that shaped the map must be the same ──

PANELS = {
    "air": {"coolMode": "air", "airSpeed": "7", "ambientT": "30"},
    "propeller": {"coolMode": "air", "airSpeedSource": "propeller", "propellerId": "made-up", "ambientT": "25"},
    "open frame": {"coolMode": "air", "airSpeed": "20", "frame": "open", "boreMode": "air", "boreAirSpeed": "20"},
    "jacket": {"coolMode": "liquid", "flowLpm": "8", "tIn": "45", "boreMode": "liquid", "boreFlowLpm": "3"},
    "film": {"coolMode": "manual", "hConv": "900", "shaftExtMm": "12"},
    "robot": {"coolMode": "robotics", "heatPath": "both", "ambientT": "40", "endFaceSides": "1"},
    "robot on an arm": {"coolMode": "robotics", "heatPath": "housing", "armGWPerK": "0.3", "armTempC": "35",
                        "addedHeat": '[{"name":"gear","W":4,"into":"housing"},{"name":"drag","W":1,"into":"shaft"}]'},
    "sleeve": {"coolMode": "liquid", "flowLpm": "8", "statorOd": "sleeve_contact"},
}


@pytest.fixture
def own_map(monkeypatch):
    """A remembered map with the REAL ownership functions: solved at the solver's defaults plus what the panel sends."""
    import inspect
    from motor_ai_sim import mech_losses as ml
    from motor_ai_sim import thermal_map_identity as identity
    from motor_ai_sim.routes import thermal as th
    from motor_ai_sim.thermal_settings import cooling_fields

    defaults = {k: p.default for k, p in inspect.signature(th.solve_thermal_field).parameters.items() if k in identity.COOLING_KEYS}

    def remember(panel, machine=MACHINE):
        result = _solved(120.0)
        params = {**POINT, "coil_temp_c": 150.0}
        monkeypatch.setattr(th, "_load_last", lambda: None)
        monkeypatch.setattr(th, "_LAST", {"field": {
            "geometry_fingerprint": "MINE", "params": params, "result": result,
            "provenance": identity.capture(geometry_fingerprint="MINE", point=params, cooling={**defaults, **cooling_fields(panel)},
                                           bearings=identity.effective_bearing_identity(machine), materials=identity.effective_material_identity(slot_k=0.0))}})

    def now(panel, machine=MACHINE):
        monkeypatch.setattr(ml, "_cooling_of_this_request", lambda authorization=None: cooling_fields(panel))
        return ml.resolve_bearing_temp(machine, geometry_fingerprint="MINE", point=POINT)
    return remember, now


@pytest.mark.parametrize("name", sorted(PANELS))
def test_a_plain_run_recognises_the_map_of_its_own_cooling(own_map, name):
    remember, now = own_map
    remember(PANELS[name])
    t, source, note = now(PANELS[name])
    assert (t, source) == (120.0, "thermal"), note


@pytest.mark.parametrize("change, clause", [
    ({"ambientT": "41"}, "ambient temperature"),
    ({"heatPath": "housing"}, "heat_path"),
    ({"armGWPerK": "0.2"}, "arm boundary"),
    ({"addedHeat": '[{"name":"gear","W":4,"into":"housing"}]'}, "added heat"),
    ({"coolMode": "air", "airSpeed": "5"}, "cooling")])
def test_a_map_of_another_cooling_is_not_this_runs(own_map, change, clause):
    remember, now = own_map
    remember(PANELS["robot"])
    t, source, note = now({**PANELS["robot"], **change})
    assert (t, source) == (70.0, "default") and clause in note


def test_a_map_of_the_other_seal_is_not_this_runs(own_map):
    """The same size with other seals has another friction: 2RS1 against 2RZ.  A card nobody can read decides nothing either."""
    remember, now = own_map

    def pair(card):
        return {**MACHINE, "A": {"card": card}, "B": {"card": card}}
    remember(PANELS["film"], pair("61814-2RS1"))
    assert now(PANELS["film"], pair("61814-2RS1"))[:2] == (120.0, "thermal")
    for other in ("61814-2RZ", "61811-2RS1"):
        t, source, note = now(PANELS["film"], pair(other))
        assert (t, source) == (70.0, "default") and "does not match the current bearings" in note
