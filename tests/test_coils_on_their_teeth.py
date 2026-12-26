# -*- coding: utf-8 -*-
"""The coils stand on the teeth they are wound on (2026-12-26).

The CAD winds every second tooth and one of the wound teeth stands at +Y.  Every reader of a winding layout takes slots 2c
and 2c + 1 as the two sides of coil c, so the slot numbers have to begin at a wound tooth.  They used to begin at +x: right
on 12, 20, 28, 36, 60 slots, and one slot too far on 8, 16, 24, 40, 48: there the solver excited pairs of slots around the
narrow tooth BETWEEN two coils (200 mm, 24 slots / 28 poles: torque 2.2 % low).

Pinned here: the numbering against the CAD's own polygons, the machines on which nothing may move, a typed layout, a d axis
stored in the old numbers (gamma keeps its meaning), the keys of stored results, and a sector against the full ring on a
machine whose sector cuts run through the middle of two wound teeth.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.simulation import geometry_2d as G

MOVED, KEPT, BORDER = (8, 16, 24, 32, 40, 48, 72), (12, 20, 28, 36, 60), (18, 30, 42)

# config/dies/100 mm . 24s-28p mid-torque: the public 24-slot example (wound tooth 6.5 mm, narrow tooth 2.4 mm)
GEO_24 = {
    "stator_diameter": 100.0, "slot_height": 9.0, "core_thickness": 3.3, "num_seg": 4, "num_slots_per_segment": 6,
    "num_poles_per_segment": 7, "air_gap": 0.5, "tooth_width": 6.5, "tooth2_width": 2.4, "cut_width": 4.0,
    "insulation_thickness": 0.2, "wire_width": 3.2, "wire_height": 0.65, "wire_spacing_x": 0.1, "wire_spacing_y": 0.13,
    "num_wires_per_slot": 10, "wire_split": 1, "wire_parallel": 1, "slot_hs": 0.13, "magnet_height": 11.5,
    "rotor_house_height": 1.0, "shaft_height": 4.0, "magnet_fill_down": 0.9, "magnet_fill_up": 0.5,
    "magnet_fill_radius": 1.5, "magnet_up_gap": 1.3, "rotor_hole": 0.6, "magnet_down_height": 1.3, "magnet_lamination": 0,
    "stator_fillet_r": 0.0, "stator_fillet_r1": 0.0, "rotor_fill_r": 0.3, "motor_length": 15.0, "num_slots": 24,
    "num_poles": 28,
}


def _text(layout):
    return "|".join(p if d > 0 else p.lower() for p, d in layout)


def _wound_teeth(n):
    """Angles of the teeth the CAD winds, counter-clockwise from the first one PAST +x (a tooth at +x itself is the last)."""
    from motor_ai_sim.simulation.static3d.strip_coil import coil_angles_deg
    return sorted((90.0 + a) % 360.0 or 360.0 for a in coil_angles_deg({"num_slots": n}))


# ── the numbers ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("n", MOVED + KEPT + BORDER)
def test_slots_2c_and_2c_plus_1_are_the_two_sides_of_one_wound_tooth(n):
    pitch, seen = 360.0 / n, []
    for tooth in _wound_teeth(n):
        for away in (0.2, 0.5, 0.8, 0.99):          # wherever the copper lies between the wound tooth and the narrow one
            before, after = G.slot_of_angle(tooth - away * pitch, n), G.slot_of_angle(tooth + away * pitch, n)
            assert before % 2 == 0 and after == before + 1, (n, tooth, away, before, after)
        seen.append(before // 2)
    assert seen == list(range(n // 2)), "counted counter-clockwise from +x, none twice"


@pytest.mark.parametrize("n", KEPT)
def test_nothing_moves_where_the_numbers_were_right(n):
    for a in np.arange(0.013, 360.0, 0.37):
        assert G.slot_of_angle(a, n) == int(a * n / 360.0)
    assert G.coils_tag(n) is None and not G.slots_renumbered(n)


@pytest.mark.parametrize("n", MOVED)
def test_the_others_move_by_exactly_one_slot(n):
    for a in np.arange(0.013, 360.0, 0.37):
        assert G.slot_of_angle(a, n) == (int(a * n / 360.0) - 1) % n
    assert G.coils_tag(n) == G.COILS_TAG and G.slots_renumbered(n)


def test_the_solver_excites_the_coils_the_cad_draws():
    """On the CAD's polygons of the 24-slot example: the two sides of a coil carry opposite current, and the iron between
    them is the WOUND tooth (6.5 mm wide), not the narrow one (2.4 mm)."""
    from shapely.geometry import LineString
    from motor_ai_sim.cadquery_geometry import CadQueryMotor
    from motor_ai_sim.simulation.fem_solver_2d import _params_from_geo_dict, build_materials
    from motor_ai_sim.simulation.field_ops import coil_slot_index
    p = _params_from_geo_dict(dict(GEO_24))
    layout = G.MotorDomains2D(p).winding_layout
    motor = CadQueryMotor()
    motor.set_parameters(dict(GEO_24))
    polys = motor.get_2d_polygons(rotor_angle_deg=0.0)
    mats = build_materials({"A": 37.0, "B": -11.0, "C": -26.0}, layout, polys, 0.0,
                           p.slot_width_m * p.slot_height_m * p.fill_factor, 10)
    sides = {}
    for i, cp in enumerate(polys["coils"]):
        sides.setdefault(coil_slot_index(cp, 24), []).append((cp.centroid.x, cp.centroid.y, mats[200 + i].J_z))
    assert sorted(sides) == list(range(24)) and {len(v) for v in sides.values()} == {10}
    r = 0.5 * GEO_24["stator_diameter"] - GEO_24["core_thickness"] - 0.5 * GEO_24["slot_height"]
    for c in range(12):
        a, b = np.mean(sides[2 * c], axis=0), np.mean(sides[2 * c + 1], axis=0)
        assert a[2] == pytest.approx(-b[2]) and a[2] != 0.0
        th = math.atan2(a[1] + b[1], a[0] + b[0])
        across = np.array([-math.sin(th), math.cos(th)]) * 6.0
        mid = np.array([math.cos(th), math.sin(th)]) * r
        iron = polys["stator"].intersection(LineString([mid - across, mid + across])).length
        assert iron == pytest.approx(GEO_24["tooth_width"], abs=0.1), "coil %d embraces %.2f mm of iron" % (c + 1, iron)


# ── a typed layout ───────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("n,poles", [(12, 14), (24, 28), (24, 20), (48, 56)])
def test_a_typed_layout_puts_its_coils_on_the_wound_teeth_too(n, poles):
    auto = G.build_winding_layout(n, poles // 2)
    assert G.build_winding_layout(n, poles // 2, layout_str=_text(auto)) == auto
    # a winding tool may begin its text in the middle of a coil
    turned = auto[-1:] + auto[:-1]
    got = G.build_winding_layout(n, poles // 2, layout_str=_text(turned))
    assert got == auto and all(got[2 * c][0] == got[2 * c + 1][0] and got[2 * c][1] == -got[2 * c + 1][1] for c in range(n // 2))
    # two coil sides per slot: used as typed
    assert G.build_winding_layout(n, poles // 2, single_layer=False, layout_str=_text(turned)) == turned


# ── the d axis ───────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("n,poles,old,new", [(24, 28, 60.0, 210.0), (24, 20, 120.0, 330.0), (48, 56, 60.0, 210.0)])
def test_a_d_axis_of_the_old_numbers_is_turned_with_the_coils(n, poles, old, new):
    layout = G.build_winding_layout(n, poles // 2)
    assert G.daxis_of_layout(n, poles, layout) == pytest.approx(new, abs=1e-9)
    for off in (-12.0, 0.0, 0.2, 14.0):
        got, moved = G.daxis_in_these_slots(old + off, n, poles, layout)
        assert moved and got == pytest.approx(new + off)
        assert G.daxis_in_these_slots(new + off, n, poles, layout) == (pytest.approx(new + off), False)


@pytest.mark.parametrize("n,poles,axis", [(12, 14, 60.0), (12, 10, 120.0), (36, 42, 60.0)])
def test_a_d_axis_of_a_machine_that_did_not_move_is_left_alone(n, poles, axis):
    layout = G.build_winding_layout(n, poles // 2)
    assert G.daxis_of_layout(n, poles, layout) == pytest.approx(axis, abs=1e-9)
    for given in (0.0, 60.0, 120.0, 299.0):
        assert G.daxis_in_these_slots(given, n, poles, layout) == (given, False)


# ── keys of stored results ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("n,poles", [(12, 14), (24, 28), (24, 20), (48, 56)])
def test_the_still_picture_keeps_its_operating_point(monkeypatch, n, poles):
    """The static field picture places gamma with one constant, written for the old slot numbers.  The wave of the ampere-turns round the gap
    has to stand where it stood: counted from the places of the slots, not from their numbers."""
    from motor_ai_sim import cadquery_geometry
    from motor_ai_sim.simulation import fem_solver_2d as F
    geo = dict(GEO_24, num_seg=n // 6, num_slots=n, num_poles=poles, num_poles_per_segment=poles * 6 // n)
    seen = {}

    class NoDrawing:
        def get_2d_polygons(self, **_kw):
            return {}

    monkeypatch.setattr(cadquery_geometry, "CadQueryMotor", NoDrawing)
    monkeypatch.setattr(G, "params_from_config", lambda: F._params_from_geo_dict(geo))
    monkeypatch.setattr(F, "build_materials", lambda currents, layout, *_a, **_kw: seen.update(currents=currents, layout=layout) or {})
    F._field2d_static_inputs(rotor_angle_deg=1.3, gamma_deg=20.0, I_phase_rms=10.0)
    p, pitch = poles // 2, 2.0 * math.pi / n

    def wave(currents, first):                      # the working wave of slots whose number 0 begins `first` slots past +x
        return sum(d * currents[phase] * np.exp(-1j * p * (j + 0.5 + first) * pitch) for j, (phase, d) in enumerate(seen["layout"]))

    was = math.radians(1.3 * p + 20.0 + F.DAXIS_SHIFT_DEG)
    before = wave({"A": math.cos(was), "B": math.cos(was - 2 * math.pi / 3), "C": math.cos(was + 2 * math.pi / 3)}, 0)
    after = wave(seen["currents"], 1 if G.slots_renumbered(n) else 0)
    assert abs(after) > 0.0
    assert G._far(math.degrees(np.angle(after)), math.degrees(np.angle(before))) < 1e-6


def test_results_of_the_other_placement_never_answer(monkeypatch):
    from motor_ai_sim import config as cfgmod
    from motor_ai_sim.routes import simulation as S
    from motor_ai_sim.routes.optimization import _winding_beyond_label
    from motor_ai_sim.simulation.fem_solver_2d import _winding_cache_identity
    g24, g12 = {"num_slots": 24, "num_poles": 28}, {"num_slots": 12, "num_poles": 14}
    assert _winding_cache_identity(g24, {}).startswith("w3-") and _winding_cache_identity(g12, {}).startswith("w2-")
    live = {"geometry": g24, "winding": {}}
    monkeypatch.setattr(cfgmod, "get_config", lambda *a, **k: live)
    assert S._coil_placement_tag() == G.COILS_TAG and S._coil_placement_tag(g12) is None
    assert _winding_beyond_label(live) == {"coil_placement": G.COILS_TAG}
    live["geometry"] = dict(g12)
    assert S._coil_placement_tag() is None and S._coil_placement_tag(g24) == G.COILS_TAG
    assert _winding_beyond_label(live) == {}


# ── the solver: 24 slots, the cuts of a sector run through the middle of two wound teeth ─────────────────────────────

RUN = dict(n_steps_per_period=6, n_periods=1.0, mesh_size_mm=3.0, min_size_mm=0.6, gap_layers=1.0, structured_gap=True,
           iron_template=True, geo_mesh=True, coil_temp_c=120.0, element_order=2, demag=False, rotor_eddy=False,
           rpm=3800.0, I_phase_rms=46.0, gamma_deg=12.0, connection="4P", end_winding_factor=1.8)


def _solve(geo=None, **kw):
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.simulation.fem_solver_2d import fem_transient_sliding_band
    from tests.test_physics_regression import OVERRIDE
    set_request_materials(OVERRIDE)
    try:
        return fem_transient_sliding_band(geo_override=dict(GEO_24, **(geo or {})), **{**RUN, "eddy": False, "n_sectors": 4, **kw})
    finally:
        set_request_materials(None)


def test_the_axis_is_measured_where_the_symmetry_puts_it_and_an_old_pin_is_the_same_point():
    measured = _solve()
    assert measured["daxis_source"] == "calibrated"
    assert abs(measured["daxis_deg"] - 210.0) < 1.5
    assert measured["coil_placement"] == G.COILS_TAG
    now, old = _solve(daxis_deg=210.0), _solve(daxis_deg=60.0)
    assert old["daxis_deg"] == 210.0 and "60 deg in the slot numbering of before 2026-12-26" in old["daxis_source"]
    assert now["daxis_source"] == "manual"
    assert old["T_avg_Nm"] == pytest.approx(now["T_avg_Nm"], rel=1e-9)
    assert np.allclose(old["psi_A_Wb"], now["psi_A_Wb"], rtol=1e-9, atol=1e-15)


@pytest.mark.parametrize("change,sectors,axis", [({"num_poles_per_segment": 5, "num_poles": 20}, 4, 330.0),
                                                 ({"stator_diameter": 175.0, "num_seg": 8, "num_slots": 48, "num_poles": 56}, 8, 210.0)])
def test_the_axis_of_20_poles_and_of_48_slots_is_measured_where_their_layout_puts_it(change, sectors, axis):
    """The 100 mm sheet with 5 poles to a segment, and with twice the segments on the diameter that keeps its slot pitch."""
    got = _solve(change, n_sectors=sectors, n_steps_per_period=3, connection="%dP" % sectors)
    assert got["daxis_source"] == "calibrated" and got["coil_placement"] == G.COILS_TAG
    assert G._far(got["daxis_deg"], axis) < 1.5
    layout = G.build_winding_layout(24 * sectors // 4, change["num_poles"] // 2)
    assert G._far(G.daxis_of_layout(len(layout), change["num_poles"], layout), axis) < 1e-6


def test_the_sector_is_the_full_ring():
    quarter, ring = _solve(daxis_deg=210.0), _solve(daxis_deg=210.0, n_sectors=1)
    assert quarter["T_avg_Nm"] == pytest.approx(ring["T_avg_Nm"], rel=0.01)
    assert np.allclose(quarter["psi_A_Wb"], ring["psi_A_Wb"], atol=0.01 * np.max(np.abs(ring["psi_A_Wb"])))


def test_strands_in_hand_find_both_sides_of_their_coil_in_a_sector():
    """The quarter holds one side of a coil at each cut (slots 24 and 5): two images of one coil.  With the strands soldered
    at the ends the current of a strand is one unknown over both sides, so the pair has to be found."""
    kw = dict(geo={"wire_parallel": 2}, eddy=True, strand_bonding="series", daxis_deg=210.0)
    quarter, half = _solve(**kw), _solve(n_sectors=2, **kw)
    a, b = float(np.mean(quarter["P_cu_W"])), float(np.mean(half["P_cu_W"]))
    assert a > 0.0 and a == pytest.approx(b, rel=0.01)
    assert quarter["T_avg_Nm"] == pytest.approx(half["T_avg_Nm"], rel=0.01)
