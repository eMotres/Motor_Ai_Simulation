# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""A machine solved again and again while its temperatures settle, against the same machine solved once at the last of them."""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d import engine, section_heat, session
from test_static3d_engine import AT_WORK, MATERIALS, solved, spec_of

KEYS = {"copper_dc_slot", "copper_ac_slot", "copper_dc_end", "copper_ac_end", "stator_iron", "rotor_iron", "magnets", "shaft", "sleeve", "bolts", "covers"}
COLD, HOT = (100.0, 60.0), (130.0, 90.0)


def at(warm, **more):
    folder, config, point, sizes = AT_WORK["12 slots"]
    return spec_of(folder, config, "period", dict(point, coil_temp_c=warm[0], magnet_temp_c=warm[1], **more), **{**sizes, "tol": 2e-3})


@pytest.fixture(scope="module")
def looped(tmp_path_factory):
    """Two passes, the second one warmer and at all angles, and a run at once at its temperatures."""
    pytest.importorskip("motor_ai_sim.field3d.run_format")
    from motor_ai_sim.field3d.run_format import Run, RunWriter
    from motor_ai_sim.material_context import set_request_materials
    set_request_materials(MATERIALS)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(session, "ANGLES", 24)
        m.setenv("MOTRES_FIELD3D_WORKERS", "2")
        spec, amps = at(COLD), AT_WORK["12 slots"][2]["current_A_rms"]
        q = engine.prepare_coupled(spec, progress=lambda *a: None, cancelled=lambda: False)
        try:
            before = q.retained_state
            first = q.solve_pass(body={"I_phase_rms": amps}, coil_temp_c=COLD[0], magnet_temp_c=COLD[1], n_angles=12)
            with pytest.raises(ValueError, match="only the last pass"):
                q.write_final(None, first)
            last = q.solve_pass(body={"I_phase_rms": amps}, coil_temp_c=HOT[0], magnet_temp_c=HOT[1], n_angles=24)
            out = RunWriter(tmp_path_factory.mktemp("looped"), {**spec["head"], "settings": spec["settings"], "inputs": spec["inputs"]})
            q.write_final(out, last)
            out.finish()
            after = q.retained_state
        finally:
            q.close()
        once = solved(at(HOT), tmp_path_factory.mktemp("once"))[1]
        yield {"first": first, "last": last, "run": Run.open(out.folder), "once": once, "state": (before, after), "geometry": spec["geometry"]}
    set_request_materials(None)


def test_the_last_pass_is_the_run_at_its_temperatures(looped):
    """Every number and every picture of a run that knew the temperatures from the start."""
    a, b = looped["run"].doc, looped["once"].doc
    assert set(a["numbers"]) == set(b["numbers"]) and a["warnings"] == b["warnings"] and a["mesh"] == b["mesh"]
    for k, v in b["numbers"].items():
        far = {"demag_margin_min_T": 0.02, "magnet_lost_pct": 2e-3}.get(k, 1e-9)                # the margin is that of the one worst cell
        assert a["numbers"][k]["value"] == pytest.approx(v["value"], rel=3e-3, abs=far), k
    for name in ("B", "coil_p"):
        p, q = (np.nan_to_num(np.asarray(r.field(0, name), float)) for r in (looped["run"], looped["once"]))
        assert np.linalg.norm(p - q) < 1e-2 * np.linalg.norm(q), name
    assert a["solver"]["settled"] == {"passes": 2, "coil_temp_c": HOT[0], "magnet_temp_c": HOT[1], "current_A_rms": AT_WORK["12 slots"][2]["current_A_rms"]}


def test_a_warmer_machine(looped):
    """Weaker magnets, less torque; the winding by its resistance."""
    a, b = looped["first"], looped["last"]
    assert all(e["summary"]["nonlinear_converged"] is True for e in (a, b)) and 0.93 < b["summary"]["T_em_avg_Nm"] / a["summary"]["T_em_avg_Nm"] < 0.99
    for k in ("copper_dc_slot", "copper_dc_end"):
        assert b["losses_W"][k] / a["losses_W"][k] == pytest.approx((1.0 + 0.00393 * (HOT[0] - 20.0)) / (1.0 + 0.00393 * (COLD[0] - 20.0)), rel=5e-3)
    assert "demag" in b["summary"] and "demag" not in a["summary"] and b["summary"]["n_steps_per_period"] == 2 * a["summary"]["n_steps_per_period"]


def test_the_losses_are_those_of_the_table(looped):
    watts, n = looped["last"]["losses_W"], {k: v["value"] for k, v in looped["run"].doc["numbers"].items()}
    assert set(watts) == KEYS and all(math.isfinite(v) and v >= 0.0 for v in watts.values())
    assert watts["copper_dc_slot"] + watts["copper_dc_end"] == pytest.approx(n["loss_copper_dc_W"], rel=1e-9)
    assert watts["copper_ac_slot"] + watts["copper_ac_end"] == pytest.approx(n["loss_copper_ac_W"], rel=1e-9)
    for k, name in (("stator_iron", "loss_iron_stator_W"), ("rotor_iron", "loss_iron_rotor_W"), ("magnets", "loss_magnet_W"), ("shaft", "loss_shaft_W")):
        assert watts[k] == pytest.approx(n[name], rel=1e-9) and watts[k] > 0.0, k
    assert looped["last"]["summary"]["P_loss_total_W"] == pytest.approx(sum(v for k, v in n.items() if k.startswith("loss_")), rel=1e-9)


@pytest.mark.parametrize("which", ["first", "last"])
def test_the_heat_on_the_section_is_the_loss_of_the_machine(looped, which):
    """Every part keeps its watts, and what the nearest places alone would have given is close to them."""
    e = looped[which]
    m, watts = e["thermal_projection"], e["losses_W"]
    p, t, tag, q = (np.asarray(m[k]) for k in ("vertices", "triangles", "domain_per_tri", "loss_density_per_tri"))
    a, b, c = (p[t[:, k]] for k in range(3))
    area = 0.5 * np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))
    assert q.min() >= 0.0 and np.isfinite(q).all() and m["n_sectors"] * m["poles_per_sector"] == looped["geometry"]["num_poles"]
    length = 1e-3 * looped["geometry"]["motor_length"] * m["n_sectors"]
    parts = {"stator": watts["stator_iron"], "rotor": watts["rotor_iron"], "magnets": watts["magnets"], "shaft": watts["shaft"], "winding": sum(v for k, v in watts.items() if k.startswith("copper"))}
    on = np.zeros(len(t), bool)
    for part, W in parts.items():
        here = np.isin(tag, section_heat.PLACES[part])
        on |= here
        assert length * float((q * area)[here].sum()) == pytest.approx(W, rel=1e-6), part
        assert m["scaled_by"][part] == pytest.approx(1.0, abs=0.15) or part == "winding", (part, m["scaled_by"][part])
    assert not q[~on].any() and m["represented_loss_nodes_W"] == watts and m["end_turns_in_slot"] is True and m["P_loss_total_exact_W"] == pytest.approx(sum(watts.values()))


def test_the_strips_at_the_opening_are_hotter(looped):
    """The copper keeps the loss of its strips: the ones next to the gap, in the field of the rotor and of the teeth, have more of it than the mean."""
    m = looped["last"]["thermal_projection"]
    p, t, tag, q = (np.asarray(m[k]) for k in ("vertices", "triangles", "domain_per_tri", "loss_density_per_tri"))
    on = np.isin(tag, section_heat.PLACES["winding"])
    r = np.linalg.norm(p[t[on]].mean(1), axis=1)
    near = np.argsort(r)[:max(int(0.1 * on.sum()), 1)]
    assert q[on][near].mean() > 1.02 * q[on].mean()


def test_what_the_machine_holds(looped):
    before, after = looped["state"]
    assert before["peak_kind"] == "bounded" and before["peak_bytes"] == session.MOST and after["peak_kind"] == "measured"
    for s in (before, after):
        assert s["buffers"] and all(isinstance(v, int) and v >= 0 for v in s["buffers"].values()) and 0 < sum(s["buffers"].values()) < s["peak_bytes"] <= session.MOST
    assert after["buffers"]["last_fields"] > 0


def test_a_stop_and_what_cannot_be_asked(monkeypatch):
    from motor_ai_sim.material_context import set_request_materials
    monkeypatch.setattr(session, "ANGLES", 24)
    monkeypatch.delenv("MOTRES_FIELD3D_WORKERS", raising=False)
    set_request_materials(MATERIALS)
    try:
        spec, stop = at(COLD), [False]
        q = engine.prepare_coupled(spec, progress=lambda *a: None, cancelled=lambda: stop[0])
        with pytest.raises(ValueError, match="no even part"):
            q.solve_pass(body={"I_phase_rms": 28.0}, coil_temp_c=100.0, magnet_temp_c=60.0, n_angles=10)
        stop[0] = True
        with pytest.raises(engine._Cancelled):
            q.solve_pass(body={"I_phase_rms": 28.0}, coil_temp_c=100.0, magnet_temp_c=60.0, n_angles=12)
        q.close()
        banded = dict(spec, geometry=dict(spec["geometry"], sleeve_thickness=0.5), materials=MATERIALS)
        monkeypatch.setattr("motor_ai_sim.field3d.engine.sleeve_conductivity", lambda warm: 1.4e6)
        with pytest.raises(ValueError, match="currents in the sleeve"):
            engine.prepare_coupled(banded, progress=lambda *a: None, cancelled=lambda: False)
    finally:
        set_request_materials(None)
