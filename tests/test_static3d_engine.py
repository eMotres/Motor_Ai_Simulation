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


MATERIALS = {"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}}


def spec_of(folder, config, kind, point, **sizes):
    """A run of the page on a public motor: its Quick preset with the sizes of a test."""
    import pathlib
    import yaml
    from motor_ai_sim.field3d import settings
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    d = pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / folder
    geo = resolve_geometry(*(yaml.safe_load((d / n).read_text(encoding="utf-8")) for n in ("die.yaml", config)))
    machine = settings.machine_of(geo)
    s = settings.validate({**settings.presets(machine["od_mm"], machine["gap_mm"])["quick"], "solve_type": kind, "coil_model": "strip", "tol": 1e-2, **sizes})
    return {"head": {"run_id": kind, "solve_type": kind, "preset": "custom", "machine": machine}, "geometry": geo, "override": geo, "materials": MATERIALS, "settings": s,
            "inputs": {"gamma_deg": 0.0, "mode": "motor", "daxis_deg": 0.0, "magnet_temp_c": 20.0, "star_delta": "star", **point}}


def solved(spec, folder, progress=lambda *a: None, cancelled=lambda: False):
    """In this process, through the page's caller and its writer."""
    from motor_ai_sim.field3d import engine as page
    from motor_ai_sim.field3d.run_format import Run, RunWriter
    w = RunWriter(folder, {**spec["head"], "settings": spec["settings"], "inputs": spec["inputs"]})
    page.solve(spec, w, progress, cancelled)
    return w.finish(), Run.open(folder)


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    pytest.importorskip("motor_ai_sim.field3d.run_format")          # the page's own package
    from motor_ai_sim.material_context import set_request_materials
    set_request_materials(MATERIALS)
    given = {"current_A_rms": 28.0, "rpm": 6000.0, "connection": "2S"}
    points = {"no_load": ("no_load", 0.0), "static": ("static", 0.0), "against": ("static", 90.0)}                                    # the last one: all of the current against the magnets
    yield {n: solved(spec_of("CIANO14 30_10", "L10.yaml", k, dict(given, gamma_deg=g), h_solid_mm=2.0, h_winding_mm=2.0), tmp_path_factory.mktemp(n)) for n, (k, g) in points.items()}
    set_request_materials(None)


#: public motors at work: folder, configuration, the point, sizes of the mesh
AT_WORK = {"12 slots": ("CIANO14 30_10", "L10.yaml", {"current_A_rms": 28.0, "rpm": 15000.0, "connection": "2S", "coil_temp_c": 100.0}, {"h_solid_mm": 2.0, "h_winding_mm": 2.0, "n_angles": 24}),
           "24 slots": ("100 mm \u00b7 24s-28p mid-torque", "L15.yaml", {"current_A_rms": 52.0, "rpm": 3800.0, "connection": "2S-2P", "star_delta": "delta", "coil_temp_c": 100.0}, {"h_solid_mm": 6.0, "h_winding_mm": 5.0, "n_angles": 12})}


@pytest.fixture(scope="module", params=list(AT_WORK))
def at_work(request, tmp_path_factory):
    """The run over a period as the page starts it: watched, in its own process and, where there is a fork, with two more for the positions."""
    pytest.importorskip("motor_ai_sim.field3d.run_format")
    from motor_ai_sim.field3d import runner
    from motor_ai_sim.field3d.run_format import Run
    folder, config, point, sizes = AT_WORK[request.param]
    spec, told, where = spec_of(folder, config, "period", point, **sizes), [], tmp_path_factory.mktemp("at_work") / "r3d"
    with pytest.MonkeyPatch.context() as m:
        m.setenv("MOTRES_FIELD3D_THREADS", "2")
        runner.run(where, spec, told.append, lambda: False, poll_s=0.2)
    return spec, Run.open(where), told


def winding(given):
    """The current of a duty is that of the leads; written out here once more, so that a mistake in the one function of the page shows."""
    return given["current_A_rms"] / (math.sqrt(3.0) if given["star_delta"] == "delta" else 1.0)


def test_the_2d_run_of_the_same_request_says_the_same(at_work):
    """A star and a delta, the very numbers of the request given to the 2-D route of the application and to the 3-D page: the section of the 3-D run has the torque
    of the 2-D run, the terminals see its voltage and the copper has its loss.  The last two hold the ends of the motor, which the 2-D run only estimates."""
    import json
    from motor_ai_sim.field3d.compare import LOSSES
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.routes import simulation as route
    spec, run, _told = at_work
    given, od = spec["inputs"], spec["head"]["machine"]["od_mm"]
    same = {k: given[k] for k in ("gamma_deg", "rpm", "connection", "star_delta", "mode", "coil_temp_c", "magnet_temp_c")}
    route.clear_simulation_caches(reason="a 2-D run beside the 3-D one")
    set_request_materials(MATERIALS)
    try:
        two_d = route.get_fem_transient(I_phase_rms=given["current_A_rms"], **same, n_steps_per_period=24, mesh_size_mm=od / 25.0, min_size_mm=od / 100.0, gap_layers=1.0,
                                        n_sectors=spec["geometry"]["num_slots"] // 6, structured_gap=True, rotor_eddy=False, ledger=False, geo=json.dumps(spec["geometry"]))["summary"]
    finally:
        set_request_materials(None)
        route.clear_simulation_caches(reason="the 2-D run beside the 3-D one is done")
    n, copper = {k: v["value"] for k, v in run.doc["numbers"].items()}, dict(LOSSES)["loss_copper_dc_W"](two_d)                 # as the table of the page takes it
    print("%s: torque %.4f / %.4f N m, line voltage %.2f / %.2f V rms, copper %.2f / %.2f W" % (
        given["star_delta"], run.doc["solver"]["section_torque_Nm"], two_d["T_em_avg_Nm"], n["voltage_line_rms_V"], two_d["V_line_rms_V"], n["loss_copper_dc_W"], copper))
    assert two_d["I_winding_rms_A"] == pytest.approx(winding(given), abs=0.01)
    assert run.doc["solver"]["section_torque_Nm"] == pytest.approx(two_d["T_em_avg_Nm"], rel=0.02)
    assert n["voltage_line_rms_V"] == pytest.approx(two_d["V_line_rms_V"], rel=0.15)
    assert n["loss_copper_dc_W"] == pytest.approx(copper, rel=0.3)


def test_the_rotor_at_rest_gets_the_current_of_the_winding():
    """One rotor angle of the same motor, once in a star and once in a delta with sqrt(3) times the current in its leads: the same coils carry the same."""
    pytest.importorskip("motor_ai_sim.field3d.run_format")
    from motor_ai_sim.field3d.engine import currents
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    spec = spec_of("CIANO14 30_10", "L10.yaml", "static", {"current_A_rms": 28.0, "rpm": 6000.0, "connection": "2S"})
    section = load_motor_section(geo_override=spec["geometry"])
    delta = {**spec, "inputs": {**spec["inputs"], "star_delta": "delta", "current_A_rms": 28.0 * math.sqrt(3.0)}}
    one, other = currents(spec, section, 0.0), currents(delta, section, 0.0)
    assert max(abs(v) for v in one.values()) > 20.0 and other == pytest.approx(one)


def test_no_load_run_gives_flux_ends_and_inductances(runs):
    n = runs["no_load"][0]["numbers"]
    assert 0.8 < n["k_flux"]["value"] < 1.0
    assert 0.0 < n["inductance_end_H"]["value"] < n["inductance_d_H"]["value"] <= n["inductance_q_H"]["value"]
    assert runs["no_load"][0]["solver"]["name"] == "wound_machine"


@pytest.mark.parametrize("folder, config", [("CIANO14 30_10", "L10.yaml"), ("100 mm \u00b7 24s-28p mid-torque", None), ("CIANO20 150_35 new", None)])
def test_the_end_turn_of_the_expected_mesh_is_that_of_the_coil(folder, config):
    import pathlib
    import yaml
    from motor_ai_sim.field3d import settings
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    from motor_ai_sim.simulation.static3d.strip_coil import strip_coil_from_geo
    d = pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / folder
    names = [config] if config else sorted(p.name for p in d.glob("*.yaml") if p.name != "die.yaml")
    assert names
    for n in names:
        geo = resolve_geometry(*(yaml.safe_load((d / q).read_text(encoding="utf-8")) for q in ("die.yaml", n)))
        coil, machine = strip_coil_from_geo(geo), settings.machine_of(geo)
        assert machine["end_mm"] == pytest.approx(coil.end_height, abs=1e-6) and machine["leg_mm"] == pytest.approx(coil.z_leg - coil.stack_half, abs=1e-6)


def test_the_expected_mesh_is_close_to_the_one_that_was_made(runs):
    from motor_ai_sim.field3d import settings
    for doc, _ in runs.values():
        e = settings.estimate(doc["machine"], doc["settings"], "prisms")
        assert settings.layers(doc["settings"], doc["machine"], "prisms") == len(doc["mesh"]["levels_mm"]) - 1
        assert e["cells"] == pytest.approx(doc["mesh"]["cells"], rel=0.25) and e["unknowns"] == pytest.approx(doc["mesh"]["unknowns"], rel=0.25)


def test_loaded_run_carries_the_current_in_the_wire(runs):
    doc, _ = runs["static"]
    amps = doc["states"][0]["current_A"]
    assert abs(sum(amps.values())) < 1e-9 * max(map(abs, amps.values())) and max(map(abs, amps.values())) > 20.0
    assert {c["phase"] for c in doc["coils"]} <= {"A", "B", "C"} and all(c["sense"] in (-1, 1) for c in doc["coils"])
    assert doc["numbers"]["flux_linkage_Wb"]["value"] > runs["no_load"][0]["numbers"]["flux_linkage_pm_Wb"]["value"]
    assert "br_left_pct" in doc["states"][0]["names"]
    assert 0.0 < doc["numbers"]["demag_margin_min_T"]["value"] < 2.1                                                               # cold: knee near -0.6 T, B in a magnet below 1.44 T


def in_the_magnets(run, name):
    """``(volumes, values)`` of one map in every element of the magnets."""
    g, v = run.mesh(), np.asarray(run.field(0, name), float).ravel()
    x, y = g["p2"][:, g["t2"]]
    volume = np.outer(np.diff(g["z"]), 0.5 * np.abs((x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0]))).ravel()
    return volume[np.isfinite(v)], v[np.isfinite(v)]


def test_current_against_the_magnets_weakens_them(runs):
    """gamma = 90 degrees is current on the negative d axis: less flux in the phases, less flux density in the magnets.  A current turned by one slot does not do this.
    Asked of the magnets as a whole (0.0075 T less on three meshes): their worst point lies in a corner beside a rib of a tenth of a millimetre, and there the rib
    decides, not the current."""
    idle, against = (runs[k][0]["numbers"] for k in ("no_load", "against"))
    assert against["flux_linkage_Wb"]["value"] < 0.98 * idle["flux_linkage_pm_Wb"]["value"]
    (volume, weak), (_v, strong) = (in_the_magnets(runs[k][1], "demag_margin") for k in ("against", "no_load"))
    assert 0.005 < volume @ (strong - weak) / volume.sum() < 0.01


def test_what_speaks_against_a_period():
    """The mean torque must be the work of the currents, the magnets must have come to rest; what cannot be judged is not called right."""
    good = {"torque": 10.0, "torque_from_linkages": 10.05, "lost": {"settled": True}}
    assert real._doubts(good, 11.0) == ([], {"torque_from_linkages_Nm": 10.05, "work_apart_pct": pytest.approx(0.5)})
    assert real._doubts({**good, "torque_from_linkages": 10.2}, 11.0)[0] == ["work_apart"]
    assert real._doubts({**good, "torque": 0.01, "torque_from_linkages": -0.01}, 11.0) == ([], {"torque_from_linkages_Nm": -0.01, "work_apart_pct": pytest.approx(100.0 * 0.02 / 2.2)})
    assert real._doubts({**good, "torque_from_linkages": math.nan, "lost": {"settled": False}}, 11.0)[0] == ["work_apart", "magnets_still_losing"]
    assert real._doubts({**good, "loop": {"settled": False}}, 11.0)[0] == ["delta_current_unsettled"] and real._doubts({**good, "loop": {"settled": True}}, 11.0)[0] == []
    assert real._doubts({"torque": 0.0, "torque_from_linkages": 0.0}, 0.0) == ([], {})                                             # no current: nothing to check
    assert real._doubts({"torque": -10.0, "torque_from_linkages": -10.05}, 11.0, -1.0) == ([], {"torque_from_linkages_Nm": 10.05, "work_apart_pct": pytest.approx(0.5)})      # a generator: quoted positive


@pytest.mark.parametrize("n, want", [(1, [0]), (3, [0, 1, 2]), (4, [0, 1, 2, 3]), (6, [0, 1, 2, 3, 4, 5]), (8, [0, 2, 4, 6]), (16, [0, 4, 8, 12]), (32, [0, 8, 16, 24])])
def test_an_inductance_is_read_at_places_that_cancel_its_ripple(n, want):
    """It repeats itself every 60 degrees.  Four places within them leave nothing of the harmonics 6, 12 and 18; two of them would keep the twelfth."""
    assert list(real._spread(n)) == want
    if len(want) == 4:
        x = 2.0 * np.pi * np.array(want) / (6 * n)
        assert [abs(np.cos(h * x + 0.3).mean()) < 1e-12 for h in (6, 12, 18, 24)] == [True, True, True, False]


def test_a_machine_that_is_another_one_after_a_sixth_is_refused():
    class Machine:
        def __init__(self, *got):
            self.got, self.asked = list(got), []

        def symmetry(self, amplitude=0.0, gamma=0.0):
            self.asked.append((amplitude, gamma))
            return self.got.pop(0)

    fine = Machine((1e-4, 1e-3), (2e-4, 5e-3))
    assert real._repeats(fine, 12.0, 30.0) == pytest.approx([0.01, 0.1, 0.02, 0.5]) and fine.asked == [(0.0, 0.0), (12.0, 30.0)]
    with pytest.raises(ValueError, match="without current: its linkages are 3 % apart"):
        real._repeats(Machine((0.03, 1e-3)), 12.0, 30.0)
    with pytest.raises(ValueError, match="with the current of this point.*sheets 9 %"):                                             # the linkages of the magnets alone would not have shown it
        real._repeats(Machine((1e-4, 1e-3), (1e-3, 0.09)), 12.0, 30.0)
    with pytest.raises(ValueError, match="nan"):                                                                                    # what cannot be compared has not passed
        real._repeats(Machine((1e-4, math.nan)), 12.0, 30.0)


def test_paths_that_do_not_share_the_current_evenly_are_refused(monkeypatch):
    from types import SimpleNamespace
    from motor_ai_sim.simulation.geometry_2d import build_winding_layout
    from motor_ai_sim.simulation.static3d import winding3d
    monkeypatch.setattr(winding3d, "winding_layout", lambda s: build_winding_layout(s.slots, s.pole_pairs))
    odd = SimpleNamespace(slots=24, pole_pairs=11)
    assert real._paths({"connection": "2S-2P"}, odd) == 2 and real._paths({}, odd) == 1
    with pytest.raises(ValueError, match="4 parallel paths"):
        real._paths({"connection": "4P"}, odd)


def test_values_between_the_solved_ones_follow_the_same_series():
    x = 2.0 * np.pi * np.arange(24) / 24
    wave = lambda t: np.cos(t - 0.4) + 0.2 * np.sin(5.0 * t)                                                                       # noqa: E731
    assert real._between(wave(x)[::2], 24) == pytest.approx(wave(x), abs=1e-12) and real._between(wave(x), 24) == pytest.approx(wave(x))
    assert real._between([1.0, -1.0], 4) == pytest.approx([1.0, 0.0, -1.0, 0.0], abs=1e-12)


def test_a_period_gives_every_number_of_the_page(at_work):
    """Torque, voltage, inductances and all losses of one run."""
    from motor_ai_sim.field3d import compare
    spec, run, told = at_work
    n = {k: v["value"] for k, v in run.doc["numbers"].items()}
    assert {"torque_mean_Nm", "torque_ripple_pct", "emf_phase_rms_V", "voltage_line_peak_V", "voltage_line_rms_V", "flux_linkage_pm_Wb", "flux_linkage_Wb", "inductance_d_H", "inductance_q_H", "inductance_end_H", "k_flux", "loss_copper_dc_W",
            "loss_copper_ac_W", "loss_iron_stator_W", "loss_iron_rotor_W", "loss_magnet_W", "loss_shaft_W", "demag_margin_min_T", "magnet_lost_pct"} <= set(n)
    assert all(n[k] > 0.0 for k in n if k.startswith(("loss_", "inductance_", "flux_", "torque_", "emf_"))) and 0.8 < n["k_flux"] < 1.0
    assert run.doc["numbers"]["torque_mean_Nm"]["method"] == "energy" and n["inductance_end_H"] < 0.5 * n["inductance_q_H"]
    volume, left = in_the_magnets(run, "br_left_pct")                                          # the number of the magnets is the mean of their map
    assert n["magnet_lost_pct"] == pytest.approx(100.0 - (volume @ left) / volume.sum(), abs=1e-4) and 0.0 <= n["magnet_lost_pct"] < 2.0
    assert run.doc["solver"]["magnets_settled"] is True
    t = compare.tables(run.doc, {"missing": "no_run"})
    assert t["total"]["value"] == pytest.approx(sum(v for k, v in n.items() if k.startswith("loss_"))) and "not_complete" not in t["total"]["notes"]
    assert any(p["stage"] == "solve" and "/" in p["text"] for p in told) and run.doc["solver"]["converged"] is True
    how = run.doc["solver"]
    assert how["work_apart_pct"] < 1.0 and "work_apart" not in run.doc["warnings"] and how["torque_from_linkages_Nm"] == pytest.approx(n["torque_mean_Nm"], rel=0.01)
    sixth = spec["settings"]["n_angles"] // 6
    assert how["positions"] == 2 * sixth and how["inductance_positions"] == min(4, sixth)
    assert len(how["sixth_apart_pct"]) == 4 and max(how["sixth_apart_pct"][::2]) < 0.1 and max(how["sixth_apart_pct"][1::2]) < 0.5
    assert how["magnet_slices"] >= 1 and how["magnet_slice_mm"] * how["magnet_slices"] == pytest.approx(spec["geometry"]["motor_length"])
    assert how["sheet_resistivity_assumed"] == ["stator", "rotor"] and set(how["sheet_resistivity_Ohm_m"].values()) == {5.5e-7}            # the card of this steel says nothing
    assert n["loss_copper_ac_W"] == pytest.approx(how["copper_beyond_dc_in_slots_W"] + how["copper_beyond_dc_in_end_turns_W"]) and min(how["slots_up_to_harmonic"], how["end_turns_up_to_harmonic"]) >= 5
    assert 0.5 < how["copper_beyond_dc_in_slots_W"] / how["copper_beyond_dc_in_slots_of_the_section_W"] < 0.95                   # towards the ends of a stack the field across the slots falls: 0.8 and 0.7 here
    taken = how["taken_from_the_rotor_W"]                                                                                        # what of the eddy currents' loss is taken off at the shaft
    assert set(taken) == {"loss_copper_ac_W", "loss_magnet_W", "loss_shaft_W"} and 0.0 < taken["loss_copper_ac_W"] < n["loss_copper_ac_W"] and 0.0 < taken["loss_magnet_W"] < n["loss_magnet_W"]
    assert [r["notes"][0] for r in t["shaft"]] == ["shaft_side_eddies"] * 2
    assert t["shaft"][0]["value"] == pytest.approx(n["torque_mean_Nm"] * spec["inputs"]["rpm"] * math.pi / 30.0 - sum(taken.values()) - n["loss_iron_stator_W"] - n["loss_iron_rotor_W"])
    assert how["shaft_conductivity_S_m"] > 1e6 and 0.0 < n["loss_shaft_W"] < min(how["loss_shaft_unhindered_W"], how["loss_shaft_of_the_section_W"])   # held off by their own field and by the way round
    delta = spec["inputs"]["star_delta"] == "delta"                                                                              # what a closed triangle has on top
    assert ("round_the_delta" in how) == ("loss_copper_circulating_W" in n) == delta and not {"delta_current_missing", "delta_current_unsettled"} & set(run.doc["warnings"])
    if delta:
        loop, paths = how["round_the_delta"], 2.0
        assert loop["settled"] is True and loop["rounds"] <= 5 and loop["harmonics_A_rms"][0][0] == 3
        i = np.array([[s["current_A"][p] for p in "ABC"] for s in run.doc["states"]]).mean(1) * paths                            # the pictures have it too
        assert math.sqrt(float((i ** 2).mean())) == pytest.approx(loop["current_A_rms"], abs=3e-3 * winding(spec["inputs"]))
        assert n["loss_copper_circulating_W"] == pytest.approx(n["loss_copper_dc_W"] * (loop["current_A_rms"] / winding(spec["inputs"])) ** 2, rel=1e-6)
    assert [r["key"] for r in t["losses"]].count("loss_copper_circulating_W") == int(delta)
    assert [p["fraction"] for p in told] == sorted(p["fraction"] for p in told)


def test_the_period_is_there_with_one_picture(at_work):
    spec, run, _told = at_work
    d, n = run.doc, spec["settings"]["n_angles"]
    assert len(d["states"]) == n and [bool(s["fields"]) for s in d["states"]] == [True] + [False] * (n - 1)
    assert [s["electrical_deg"] for s in d["states"]] == pytest.approx([360.0 * j / n for j in range(n)])
    assert all(len(d["series"][k]) == n for k in ("torque_Nm", "flux_linkage_A_Wb", "emf_A_V"))
    assert np.mean(d["series"]["torque_Nm"]) == pytest.approx(d["numbers"]["torque_mean_Nm"]["value"])
    assert {"B", "coil_B", "coil_J", "coil_J_eddy", "coil_p", "J", "demag_margin", "br_left_pct", "p_iron", "p_magnet", "p_solid"} <= set(run.fields(0)) and run.fields(1) == []


def test_the_current_works_against_the_voltage_of_the_magnets(at_work):
    """The standing check of every run with current, on 12 and on 24 slots: gamma = 0 is current in phase with the voltage the magnets induce, and the power of
    the shaft is what this voltage gives the current.  A winding turned by one slot is 30 electrical degrees off and more, and fails both."""
    spec, run, _told = at_work
    d, given = run.doc, spec["inputs"]
    e, i = np.array(d["series"]["emf_A_V"]), np.array([s["current_A"]["A"] for s in d["states"]])
    phase = lambda v: float(np.degrees(np.angle(np.fft.fft(v)[1])))                                                                # noqa: E731
    assert (phase(e) - phase(i) + 180.0) % 360.0 - 180.0 == pytest.approx(0.0, abs=2.0)
    paths = 2.0 if given["connection"].endswith("P") else 1.0
    first = lambda v: float(np.abs(np.fft.fft(v)[1]) * 2.0 / len(v) / math.sqrt(2.0))                                               # noqa: E731
    assert first(i) * paths == pytest.approx(winding(given), rel=1e-6)
    power = d["numbers"]["torque_mean_Nm"]["value"] * 2.0 * math.pi * given["rpm"] / 60.0
    assert power == pytest.approx(3.0 * first(e) * winding(given), rel=0.1)
    assert d["numbers"]["emf_phase_rms_V"]["value"] == pytest.approx(math.sqrt(float((e ** 2).mean())), rel=1e-3)
    assert ("daxis_2d_elsewhere" in d["warnings"]) == (abs(d["solver"]["daxis_2d_off_deg"]) > 2.0)


def test_the_voltage_at_the_terminals(at_work):
    """Resistance and change of the linkage of the run's own curves, two phases against each other in a star, without what they have in common in a delta."""
    spec, run, _told = at_work
    d, given, n = run.doc, spec["inputs"], {k: v["value"] for k, v in run.doc["numbers"].items()}
    paths = 2.0 if given["connection"].endswith("P") else 1.0
    psi, i = np.array(d["series"]["flux_linkage_A_Wb"]), np.array([s["current_A"]["A"] for s in d["states"]]) * paths
    N, w = len(psi), 2.0 * math.pi * given["rpm"] / 60.0 * spec["geometry"]["num_poles"] / 2.0
    k = np.fft.fftfreq(N, 1.0 / N) * (np.arange(N) != N // 2)
    v = w * np.fft.ifft(1j * k * np.fft.fft(psi)).real + n["loss_copper_dc_W"] / (3.0 * winding(given) ** 2) * i
    b, c = np.roll(v, N // 3), np.roll(v, 2 * N // 3)
    line = v - (v + b + c) / 3.0 if given["star_delta"] == "delta" else v - b
    assert n["voltage_line_rms_V"] == pytest.approx(math.sqrt(float((line ** 2).mean())), rel=2e-3)
    assert n["voltage_line_peak_V"] == pytest.approx(np.abs(line).max(), rel=1e-2)
    assert n["voltage_line_peak_V"] > n["voltage_line_rms_V"] * math.sqrt(2.0) * 0.95


def test_the_pictures_hold_the_losses_of_the_table(at_work):
    """Summed over the mesh, a loss map gives the watts of its part."""
    _spec, run, _told = at_work
    m = run.mesh()
    corners = np.asarray(m["p2"], float)[:, np.asarray(m["t2"], int)]
    a, b = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
    volume = 0.5 * np.abs(a[0] * b[1] - a[1] * b[0])[None] * np.diff(np.asarray(m["z"], float))[:, None]
    copies = len(run.doc["symmetry"]["copies"])
    n = {k: v["value"] for k, v in run.doc["numbers"].items()}
    for name, watts in (("p_iron", n["loss_iron_stator_W"] + n["loss_iron_rotor_W"]), ("p_magnet", n["loss_magnet_W"]), ("p_solid", n["loss_shaft_W"])):
        q = np.asarray(run.field(0, name), float).reshape(volume.shape)
        assert copies * float(np.nansum(q * volume)) == pytest.approx(watts, rel=1e-2), name


def test_the_winding_carries_its_field_its_current_and_its_loss(at_work):
    """On the cells of the copper: the watts of the table, the current of the strip through every cross-section, and the field of the mesh around it."""
    spec, run, _told = at_work
    d, c, n = run.doc, run.coil(), {k: v["value"] for k, v in run.doc["numbers"].items()}
    copies, coils, volume = sum(not k["mirror_z"] for k in d["symmetry"]["copies"]), d["coils"], np.asarray(c["volume"], float)                      # a coil is there whole
    p, J, uneven, B = (np.asarray(run.field(0, k), float) for k in ("coil_p", "coil_J", "coil_J_eddy", "coil_B"))
    assert p.shape == J.shape == uneven.shape == (len(coils), volume.size) and B.shape == (3,) + p.shape and np.isfinite(B).all() and np.isfinite(p).all() and p.min() >= 0.0
    copper = sum(n.get(k, 0.0) for k in ("loss_copper_dc_W", "loss_copper_ac_W", "loss_copper_circulating_W"))
    assert copies * float((p * volume).sum()) == pytest.approx(copper, rel=1e-2)
    told = d["solver"]["winding"]
    assert told["loss_W"] == pytest.approx(copies * float((p * volume).sum()), rel=1e-4) and told["loss_apart_pct"] <= 1.0 and "copper_picture_apart" not in d["warnings"]
    assert set(told["at_the_end_face"]) == {"in_the_last_slab_W_m3", "right_outside_W_m3"} and told["cells"] == volume.size
    # through a cross-section goes the current of the strip, whichever way the coil is wound; the leads know no more than that
    across = told["cells_across"] * told["cells_over_the_thickness"]
    size = volume[c["part"] == 0].sum() / (np.ptp(np.asarray(c["x"], float)[2], axis=0)[c["part"] == 0].sum())                 # m2 of one cell
    for i, q in enumerate(coils):
        amps = d["states"][0]["current_A"][q["phase"]] * q["sense"]                             # of one coil
        assert np.abs(J[i].reshape(-1, across).sum(1) * size - amps).max() < 1e-3 * max(abs(amps), 1.0) and np.abs(np.nan_to_num(uneven[i]).reshape(-1, across).sum(1) * size).max() < 1e-2
        assert np.array_equal(np.isnan(uneven[i]), c["part"] == 3) and np.nanmax(np.abs(uneven[i])) > 0.0
    # the field on the copper is the one the mesh has there
    m = run.mesh()
    corners, z = np.asarray(m["p2"], float)[:, np.asarray(m["t2"], int)], np.asarray(m["z"], float)
    field = np.asarray(run.field(0, "B"), float).reshape(3, len(z) - 1, -1)
    X, whole = np.asarray(c["x"], float).mean(1), 2.0 * math.pi / copies
    a, b = [], []
    for i, q in enumerate(coils):
        t = math.radians(q["rot_deg"])
        x, y = math.cos(t) * X[0] - math.sin(t) * X[1], math.sin(t) * X[0] + math.cos(t) * X[1]
        for k in np.flatnonzero((np.arctan2(y, x) % (2.0 * math.pi) < whole) & (X[2] > 0.0))[::29]:
            u, v, w = (corners[:, j] - np.array([[x[k]], [y[k]]]) for j in range(3))
            s = np.stack([u[0] * v[1] - u[1] * v[0], v[0] * w[1] - v[1] * w[0], w[0] * u[1] - w[1] * u[0]])
            there = np.flatnonzero(np.all(s >= 0.0, axis=0) | np.all(s <= 0.0, axis=0))
            if there.size:
                a.append(B[:, i, k])
                b.append(field[:, np.searchsorted(z, X[2, k]) - 1, there[0]])
    a, b = np.array(a), np.array(b)
    assert len(a) > 100 and (a * b).sum() / math.sqrt((a * a).sum() * (b * b).sum()) > 0.95 and np.linalg.norm(a) == pytest.approx(np.linalg.norm(b), rel=0.05)


def test_cancel_ends_a_run_over_a_period(tmp_path, monkeypatch):
    """In this process: the run stops at the next step of the solver and leaves no state behind."""
    pytest.importorskip("motor_ai_sim.field3d.run_format")
    from motor_ai_sim.field3d import engine as page
    from motor_ai_sim.field3d.run_format import RunWriter
    from motor_ai_sim.material_context import set_request_materials
    monkeypatch.delenv("MOTRES_FIELD3D_WORKERS", raising=False)
    set_request_materials(MATERIALS)
    try:
        folder, config, point, sizes = AT_WORK["12 slots"]
        spec, asked = spec_of(folder, config, "period", point, **sizes), []
        w = RunWriter(tmp_path / "r", {"run_id": "r", "settings": spec["settings"], "inputs": spec["inputs"]})
        page.solve(spec, w, lambda stage, part, text="": asked.append(text), lambda: sum("/" in q for q in asked) > 3)
        assert w.doc["states"] == [] and w.doc["numbers"] == {} and len(asked) < 12
    finally:
        set_request_materials(None)
