# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""A run of the 3-D page with the real coils, through the page's own caller, writer and reader."""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d import engine as real


def test_two_axes_and_a_terminal_pair_of_a_star():
    """Phase matrix of a salient machine written down from its two axes and read back."""
    Ld, Lq, L0, th = 2.0, 3.0, 0.4, 0.7
    a = th - 2.0 * np.pi / 3.0 * np.arange(3)
    P = np.sqrt(2.0 / 3.0) * np.stack([np.cos(a), -np.sin(a), np.full(3, math.sqrt(0.5))])
    M = P.T @ np.diag([Ld, Lq, L0]) @ P
    pm = np.cos(a)
    assert real.dq_inductances(M, pm) == pytest.approx((Ld, Lq))
    assert real.line_to_line(M) == pytest.approx(Ld + Lq)
    assert real.amplitude(pm + 0.3) == pytest.approx(1.0)


def test_knee_is_where_two_percent_of_the_remanence_is_gone():
    """A curve drawn by hand: recoil slope 1.05 mu0 down to -400 kA/m, then a steep fall; the recoil line from the knee must come back to 0.98 Br."""
    from types import SimpleNamespace as Card
    mu = 1.05 * 4e-7 * math.pi
    straight = [(h, 1.2 + mu * h) for h in (0.0, -1e5, -2e5, -3e5, -4e5)]
    fall = [(-4.1e5, 1.2 - 0.12 + mu * -4.1e5), (-4.2e5, -0.4), (-4.3e5, -1.2)]
    card = Card(bh_curve=straight + fall, h_knee=-4.2e5)
    b = real.knee_flux_density(card)
    h = -4e5 - 1e4 * 0.02 * 1.2 / 0.12                             # the lost part grows evenly from 0 to 10 % over these 10 kA/m
    assert b == pytest.approx(1.2 - 0.024 + mu * h, abs=1e-9)
    assert real.knee_flux_density(Card(bh_curve=straight, h_knee=-4e5)) == pytest.approx(1.2 - mu * 4e5)      # nothing lost within the table: its end
    assert real.knee_flux_density(Card(bh_curve=None, h_knee=None)) is None


def test_knee_of_a_hot_magnet_of_the_library():
    from motor_ai_sim import materials
    cold = materials.get_magnet("F52SH")
    knees = [real.knee_flux_density(cold.at_temperature(t)) for t in (20.0, 120.0, 150.0)]
    assert knees[0] < 0.0 < knees[1] < knees[2] < 0.6 * cold.at_temperature(150.0).Br                          # the hotter, the earlier


#: public motors: folder of the card (``None`` = the motor of the default configuration), configuration, changes.  The last one is the 100 mm sheet with twice the
#: segments, on the diameter that keeps its slot pitch.
MOTORS = {"12 slots, 14 poles, 30 mm": ("CIANO14 30_10", "L10.yaml", {}), "24 slots, 28 poles, 100 mm": ("100 mm \u00b7 24s-28p mid-torque", "L15.yaml", {}),
          "24 slots, 20 poles, 150 mm": ("CIANO20 150_35 new", "L35.yaml", {}), "24 slots, 28 poles, 200 mm": (None, None, {}),
          "48 slots, 56 poles, 175 mm": ("100 mm \u00b7 24s-28p mid-torque", "L15.yaml", {"stator_diameter": 175.0, "num_seg": 8, "num_slots": 48, "num_poles": 56})}


def current_from_magnets_deg(section, m, daxis_deg, gammas):
    """Angle between the space vectors of the current and of the magnets' own flux in one and the same 3-D model (its section), for each gamma [electrical deg]."""
    from motor_ai_sim.field3d.engine import currents
    turn, flat = np.exp(2j * np.pi / 3.0 * np.arange(3)), m.plane()
    try:
        linkage = flat.solve({}, tol=1e-2, max_newton=60).linkage
    finally:
        flat.release()
    amps = [currents({"inputs": {"current_A_rms": 10.0, "gamma_deg": g, "connection": "1S", "daxis_deg": daxis_deg}}, section, 0.0, m.axis_turned_deg) for g in gammas]
    vector = lambda q: complex(np.array([q[p] for p in "ABC"]) @ turn)                                                             # noqa: E731
    return [float(np.degrees(np.angle(vector(i) / vector(linkage)))) for i in amps]


@pytest.mark.parametrize("name", list(MOTORS))
def test_the_current_stands_a_quarter_turn_from_the_magnets_of_the_same_model(name):
    """gamma = 0 is current on the q axis: 90 degrees ahead of the magnets' flux, on every slot count.  The d axis is the one the 2-D solver MEASURES for this
    motor.  With 24 and 48 slots its slot numbers put every coil one slot further than the tooth it is wound on, where the coil of the 3-D model stands."""
    pytest.importorskip("motor_ai_sim.field3d.engine")
    import pathlib
    import yaml
    from motor_ai_sim.config import get_config
    from motor_ai_sim.field3d import daxis
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
    folder, config, change = MOTORS[name]
    if folder is None:
        geo = dict(get_config()["geometry"])
    else:
        die, cfg = (yaml.safe_load((pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / folder / n).read_text(encoding="utf-8")) for n in ("die.yaml", config))
        geo = resolve_geometry(die, cfg)
    geo = merge_geo_override(geo, change) if change else geo
    set_request_materials({"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}})
    try:
        section = load_motor_section(geo_override=geo)
        assert "%d slots, %d poles" % (section.num_slots, 2 * section.pole_pairs) in name
        m = WoundMachine.build(section.geo, section=section, scale=1.6, check_only=True)
        axis = daxis.measure(geo, "1S", lambda *a: None)
        assert current_from_magnets_deg(section, m, axis, (0.0, 15.0)) == pytest.approx([90.0, 105.0], abs=2.0), "d axis %.2f, winding turned by %d" % (axis, m.turned_slots)
    finally:
        set_request_materials(None)


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    pytest.importorskip("motor_ai_sim.field3d.run_format")          # the page's own package
    import pathlib
    import yaml
    from motor_ai_sim.field3d import engine as page, settings
    from motor_ai_sim.field3d.run_format import Run, RunWriter
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    d = pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / "CIANO14 30_10"
    die, cfg = (yaml.safe_load((d / n).read_text(encoding="utf-8")) for n in ("die.yaml", "L10.yaml"))
    set_request_materials({"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}})
    out = {}
    for kind in ("no_load", "static"):
        s = settings.validate(dict(settings.presets(30.0, 0.3)["quick"], solve_type=kind, coil_model="strip", h_solid_mm=2.0, h_winding_mm=2.0, tol=1e-2))
        given = {"current_A_rms": 28.0, "gamma_deg": 0.0, "rpm": 6000.0, "connection": "2S", "mode": "motor", "daxis_deg": 0.0, "magnet_temp_c": 20.0}
        w = RunWriter(tmp_path_factory.mktemp(kind), {"run_id": kind, "settings": s, "inputs": given})
        page.solve({"geometry": resolve_geometry(die, cfg), "inputs": given, "settings": s}, w, lambda *a: None, lambda: False)
        doc = w.finish()
        out[kind] = (doc, Run.open(w.dir) if hasattr(w, "dir") else None)
    yield out
    set_request_materials(None)


def test_no_load_run_gives_flux_ends_and_inductances(runs):
    n = runs["no_load"][0]["numbers"]
    assert 0.8 < n["k_flux"]["value"] < 1.0
    assert 0.0 < n["inductance_end_H"]["value"] < n["inductance_d_H"]["value"] <= n["inductance_q_H"]["value"]
    assert runs["no_load"][0]["solver"]["name"] == "wound_machine"


def test_loaded_run_carries_the_current_in_the_wire(runs):
    doc, _ = runs["static"]
    amps = doc["states"][0]["current_A"]
    assert abs(sum(amps.values())) < 1e-9 * max(map(abs, amps.values())) and max(map(abs, amps.values())) > 20.0
    assert {c["phase"] for c in doc["coils"]} <= {"A", "B", "C"} and all(c["sense"] in (-1, 1) for c in doc["coils"])
    assert doc["numbers"]["flux_linkage_Wb"]["value"] > runs["no_load"][0]["numbers"]["flux_linkage_pm_Wb"]["value"]
    assert "br_left_pct" in doc["states"][0]["names"]
    assert doc["numbers"]["demag_margin_min_T"]["value"] < runs["no_load"][0]["numbers"]["demag_margin_min_T"]["value"] < 2.1          # cold: knee near -0.6 T, B in a magnet below 1.44 T
