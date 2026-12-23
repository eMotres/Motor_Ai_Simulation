"""THE CONTINUOUS RATING — what the machine may pull for ever, pinned five ways.

``coupled_continuous_rating`` is pure, so this suite solves nothing
electromagnetic and nothing two-dimensional.  It pins the feature where it can
be wrong:

  (a) ANALYTIC — on a machine with ONE thermal node and the copper feedback off,
      the steady state is ``T = T∞ + s²·P/G``, so the current scale that puts it
      exactly on a limit has a closed form and the bisection must find it;
  (b) WHICH PART BINDS — a magnet with a lower limit than the insulation class
      takes the answer over from the winding, and the rating drops accordingly;
  (c) THE REFUSALS — a cooling that cannot hold the losses which do NOT come
      from the current reports ``feasible: false`` with the temperature at
      ``s → 0``, never a number; a re-solved map that comes back COLDER with
      more copper in it stops the iteration and says so;
  (d) ρ(T) — the copper feedback makes the machine harder to cool the hotter it
      gets, so the rating with the feedback on must be BELOW the one with it
      off.  A sign error here would flatter every design;
  (e) THE FEM LOOP — with the 2-D solve monkeypatched to a linear map (hotter in
      proportion to the copper it is handed) the outer iteration must converge
      in two or three "solves" and must move ``s*`` in the direction the
      re-fitted network asks for.

The L13 (Ø85 / 13 mm robot joint) fixtures come from
``tests.test_thermal_duty_cycle`` — the same maps the duty-cycle and
time-to-limit suites are built on, so the three features cannot disagree about
the machine.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping

import pytest

import motor_ai_sim.coupled_continuous_rating as ccr
import motor_ai_sim.coupled_time_to_limit as ttl
import motor_ai_sim.thermal_duty_cycle as dc
from motor_ai_sim.thermal_capacities import NODES, part_capacities
from tests.test_thermal_capacities import (L13_MATERIALS, L13_PARTS,
                                           L13_SUMMARY)
from tests.test_thermal_duty_cycle import (D_HOUSING_M, L13_GEO, RATED_MAP,
                                           STACK_M)
from tests.test_thermal_duty_cycle import RATED_SUMMARY as _RATED_SUMMARY

#: The L13 rated run WITH the two numbers a rating is a multiple of.  The
#: duty-cycle fixtures never needed them (a cycle integrates watts, it does not
#: scale a current); this feature is defined against them, so they are stated
#: here rather than pushed into a fixture three suites share.
RATED_SUMMARY = dict(_RATED_SUMMARY, I_phase_rms_A=42.0, T_em_avg_Nm=3.4,
                     P_mech_W=356.0, gamma_deg=10.0)


@pytest.fixture(scope="module")
def caps():
    return part_capacities(L13_SUMMARY, L13_MATERIALS, L13_PARTS)


# ---------------------------------------------------------------------------
# A synthetic one-node machine, where the answer is a formula
# ---------------------------------------------------------------------------

def _one_node_network(g_w_per_k: float, t_amb: float = 25.0) -> dc.Network:
    """Every node merged into one lump with a single conductance to a sink."""
    return dc.Network(
        G={"w_s": 0.0, "r_s": 0.0, "m_r": 0.0, "s_mount": float(g_w_per_k),
           "r_bore": 0.0, "r_shaft": 0.0, "w_open": 0.0},
        areas={}, t_ambient_c=t_amb, t_mount_c=t_amb,
        node_of={n: "stator" for n in NODES},
        merged=(("winding", "stator"), ("rotor", "stator"),
                ("magnet", "stator")))


def _loss(p_cu: float, p_other: float = 0.0,
          coil_ref_c: float = 20.0) -> Dict[str, Any]:
    """A ``losses_by_node``-shaped dict, without a map to derive it from."""
    return {"winding": float(p_cu), "stator": float(p_other),
            "rotor": 0.0, "magnet": 0.0, "coil_ref_c": float(coil_ref_c),
            "rpm": 1000.0, "notes": [], "total_W": p_cu + p_other}


def _limit(part: str, node: str, limit_c: float,
           offset_k: float = 0.0) -> ttl.PartLimit:
    return ttl.PartLimit(part, node, float(limit_c), float(offset_k), 0.0,
                         "given by the test")


# ---------------------------------------------------------------------------
# (a) analytic — s* where the closed form puts it
# ---------------------------------------------------------------------------

def test_the_scale_is_where_the_closed_form_puts_it(monkeypatch):
    """One node, no copper feedback: T = T∞ + s²P/G, so s* = √(GΔT/P)."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    G, P, t_amb, t_lim = 2.0, 100.0, 25.0, 60.0
    net = _one_node_network(G, t_amb)
    caps = {n: 50.0 for n in NODES}
    exact = math.sqrt(G * (t_lim - t_amb) / P)         # 0.8366…

    got = ccr._search_scale(_loss(P), P, net, caps,
                            [_limit("winding", "winding", t_lim)], "test",
                            tol_k=0.01)
    assert got["feasible"] is True
    assert got["s"] == pytest.approx(exact, rel=2e-3), got
    assert got["limiting_part"] == "winding"
    assert abs(got["residual_K"]) <= 0.01


def test_the_hot_spot_offset_is_what_is_judged(monkeypatch):
    """A 10 K hot spot takes 10 K off the node the limit is reached at."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    G, P, t_amb, t_lim = 2.0, 100.0, 25.0, 60.0
    net = _one_node_network(G, t_amb)
    caps = {n: 50.0 for n in NODES}
    flat = ccr._search_scale(_loss(P), P, net, caps,
                             [_limit("winding", "winding", t_lim)], "t")["s"]
    hot = ccr._search_scale(_loss(P), P, net, caps,
                            [_limit("winding", "winding", t_lim, 10.0)],
                            "t")["s"]
    assert hot < flat
    assert hot == pytest.approx(math.sqrt(G * (t_lim - 10.0 - t_amb) / P),
                                rel=2e-3)


# ---------------------------------------------------------------------------
# (b) which part binds
# ---------------------------------------------------------------------------

def test_a_magnet_with_a_lower_limit_takes_the_answer_over(monkeypatch):
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    net = _one_node_network(2.0, 25.0)
    caps = {n: 50.0 for n in NODES}
    winding_only = ccr._search_scale(
        _loss(100.0), 100.0, net, caps,
        [_limit("winding", "winding", 200.0)], "t")
    with_magnet = ccr._search_scale(
        _loss(100.0), 100.0, net, caps,
        [_limit("winding", "winding", 200.0),
         _limit("magnet", "magnet", 120.0)], "t")
    assert winding_only["limiting_part"] == "winding"
    assert with_magnet["limiting_part"] == "magnet"
    assert with_magnet["s"] < winding_only["s"]


# ---------------------------------------------------------------------------
# (c) the refusals
# ---------------------------------------------------------------------------

def test_losses_that_do_not_come_from_the_current_can_make_it_infeasible(
        monkeypatch):
    """Iron alone over the limit → no rating, and the s→0 temperature with it."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    net = _one_node_network(1.0, 25.0)               # 1 W/K
    caps = {n: 50.0 for n in NODES}
    # 100 W of IRON on a 1 W/K machine settles at 125 °C, past a 60 °C limit
    # however small the current is.
    got = ccr._search_scale(_loss(10.0, p_other=100.0), 10.0, net, caps,
                            [_limit("winding", "winding", 60.0)], "t")
    assert got["feasible"] is False
    assert got["s"] is None
    assert got["limiting_part"] == "winding"
    assert got["parts"][0]["quantity_c"] == pytest.approx(125.0, abs=1.0)
    assert "at s → 0" in got["note"]
    # The refusal names the heat that is left and where it settles (owner case
    # 2026-10-19: "88 K over at zero current" read as a bug without them).
    assert got["held_W"] == pytest.approx(100.0)
    assert "100.0 W left" in got["note"]
    assert "at 125.0 °C" in got["note"] and "60 °C limit" in got["note"]


def test_no_part_with_a_limit_is_refused_by_name(caps):
    with pytest.raises(dc.DutyCycleError) as exc:
        ccr.rate(thermal_result=RATED_MAP, em_summary=RATED_SUMMARY, caps=caps,
                 limits=[], geometry=L13_GEO,
                 cooling={"ambient_temp": 40.0}, d_housing_m=D_HOUSING_M)
    assert exc.value.code == "no_part_limits"


# ---------------------------------------------------------------------------
# (d) ρ(T) — the feedback must make the rating SMALLER
# ---------------------------------------------------------------------------

def test_the_copper_feedback_lowers_the_rating():
    """Hotter copper is more copper loss, so s* with ρ(T) on is the smaller."""
    net = _one_node_network(2.0, 25.0)
    caps = {n: 50.0 for n in NODES}
    limits = [_limit("winding", "winding", 180.0)]
    with_feedback = ccr._search_scale(_loss(100.0, coil_ref_c=20.0), 100.0,
                                      net, caps, limits, "t")["s"]

    # …the same machine with the feedback removed, by pinning ρ to 1.
    real = dc.cu_rho_ratio
    try:
        dc.cu_rho_ratio = lambda *a, **k: 1.0            # noqa: E731
        without = ccr._search_scale(_loss(100.0, coil_ref_c=20.0), 100.0,
                                    net, caps, limits, "t")["s"]
    finally:
        dc.cu_rho_ratio = real
    assert with_feedback < without, (with_feedback, without)


# ---------------------------------------------------------------------------
# (e) the FEM loop, with the 2-D solve monkeypatched to a linear map
# ---------------------------------------------------------------------------

def _linear_map(p_cu_w: float, *, t_amb: float = 40.0,
                k_per_w: float = 1.0) -> Dict[str, Any]:
    """A 'solved map' whose temperatures are linear in the copper it carries.

    Not a physics model — a MONOTONE stand-in for the 2-D solve, so the outer
    iteration can be exercised without a mesh.  Everything the network fitter
    reads is present and self-consistent: the four node means, a housing that
    removes exactly what the machine makes, and the copper total.
    """
    p_other = 5.0
    total = float(p_cu_w) + p_other
    t_w = t_amb + k_per_w * total
    t_s = t_amb + 0.9 * k_per_w * total
    t_r = t_amb + 0.6 * k_per_w * total
    t_m = t_amb + 0.6 * k_per_w * total - 0.2
    return {
        "components": {"winding": {"avg": t_w, "max": t_w + 3.0},
                       "stator": {"avg": t_s, "max": t_s + 2.0},
                       "rotor": {"avg": t_r, "max": t_r + 1.0},
                       "magnet": {"avg": t_m, "max": t_m + 1.0}},
        "cooling": {
            "outer": {"mode": "manual", "h_conv": 300.0, "t_sink_c": t_amb,
                      "area_m2": 0.004, "heat_removed_W": total - 1.0},
            "heat_budget": {"losses_W": total, "housing_W": total - 1.0,
                            "bore_W": 1.0, "gap_W": 0.5, "shaft_ends_W": 0.0,
                            "coil_W": float(p_cu_w), "residual_pct": 0.0},
            "mech_losses": {"P_bearings_W": 0.0, "P_windage_gap_W": 0.0,
                            "shaft_ends_open": False}},
        "P_cu_exact_W": float(p_cu_w), "P_mag_eddy_W": 0.3,
        "ambient_temp": t_amb, "T_max": t_w + 3.0,
        "computed_at": "2026-09-20T00:00:00",
    }


def test_the_outer_loop_re_solves_the_map_and_converges(caps):
    """Two or three 'FEM solves', a converged s*, and the record says so."""
    p_cu_ref = float(RATED_MAP["P_cu_exact_W"])
    calls = []

    def resolve(factor: float) -> Mapping[str, Any]:
        calls.append(float(factor))
        return _linear_map(p_cu_ref * float(factor))

    out = ccr.rate(thermal_result=_linear_map(p_cu_ref),
                   em_summary=RATED_SUMMARY, caps=caps,
                   limits=[_limit("winding", "winding", 180.0, 3.0)],
                   geometry=L13_GEO, cooling={"ambient_temp": 40.0},
                   d_housing_m=D_HOUSING_M, resolve=resolve, duty="rated")
    assert out["feasible"] is True
    assert out["trustworthy"] is True
    assert out["converged"] is True, out["passes"]
    assert 2 <= out["n_thermal_fem_solves"] <= ccr.MAX_MAP_PASSES
    assert len(calls) == out["n_thermal_fem_solves"] - 1
    # the rating is a real current, and it is the reference current times s*
    assert out["I_cont_A_rms"] == pytest.approx(
        out["reference"]["I_phase_rms_A"] * out["s"], abs=1e-3)
    assert out["I_cont_A_peak"] == pytest.approx(
        out["I_cont_A_rms"] * math.sqrt(2.0), abs=1e-3)
    # …and the winding hot spot really is on the limit
    assert out["temperatures_c"]["winding"] == pytest.approx(180.0,
                                                             abs=ccr.TOL_K)
    assert out["power"]["T_em_Nm"] == pytest.approx(
        float(RATED_SUMMARY["T_em_avg_Nm"]) * out["s"], abs=1e-3)
    assert "LINEAR IN CURRENT" in out["power"]["torque_basis"]


def test_a_map_that_gets_colder_with_more_copper_stops_the_loop(caps):
    """The non-monotone guard: one pass, flagged, and NOT called a rating."""
    p_cu_ref = float(RATED_MAP["P_cu_exact_W"])

    def resolve(factor: float) -> Mapping[str, Any]:
        # colder the more copper it is handed — the robotics-mode pathology
        return _linear_map(p_cu_ref * float(factor),
                           k_per_w=1.0 / max(float(factor), 1e-6) ** 2)

    out = ccr.rate(thermal_result=_linear_map(p_cu_ref),
                   em_summary=RATED_SUMMARY, caps=caps,
                   limits=[_limit("winding", "winding", 180.0, 3.0)],
                   geometry=L13_GEO, cooling={"ambient_temp": 40.0},
                   d_housing_m=D_HOUSING_M, resolve=resolve, duty="rated")
    assert out["trustworthy"] is False
    assert out["n_thermal_fem_solves"] == 1
    assert any("NOT MONOTONE" in n for n in out["notes"])
    assert ccr.headline(out).startswith("NOT A RATING")


def test_an_explicit_failed_verification_is_not_a_positive_headline():
    # Pure network estimates omit `verified` and remain valid estimates before
    # the route's physical check.  Once the route stamps False, the sentence
    # must no longer claim a continuous S1 rating.
    estimate = {"feasible": True, "trustworthy": True,
                "I_cont_A_rms": 30.0, "limiting_part": "magnet",
                "limits_c": {"magnet": 150.0},
                "power": {"P_shaft_W": 1000.0}}
    assert ccr.headline(estimate).startswith("30.0 A rms continuously")
    failed = {**estimate, "verified": False,
              "note": "still 6.1 K over its limit after 2 verification passes"}
    line = ccr.headline(failed)
    assert line.startswith("NOT VERIFIED")
    assert "6.1 K over" in line


def test_without_a_resolve_callback_the_answer_says_so(caps):
    out = ccr.rate(thermal_result=_linear_map(float(RATED_MAP["P_cu_exact_W"])),
                   em_summary=RATED_SUMMARY, caps=caps,
                   limits=[_limit("winding", "winding", 180.0, 3.0)],
                   geometry=L13_GEO, cooling={"ambient_temp": 40.0},
                   d_housing_m=D_HOUSING_M, duty="rated")
    assert out["n_thermal_fem_solves"] == 1
    assert any("no loss map was re-solved" in n for n in out["notes"])


# ---------------------------------------------------------------------------
# The cooling conditions themselves
# ---------------------------------------------------------------------------

def test_a_condition_is_a_patch_over_the_duty_s_saved_setup():
    defaults = {"cooling_mode": "air", "ambient_temp": 30.0,
                "air_speed_mps": 40.0, "bore_mode": "air",
                "bore_air_speed_mps": 10.0, "frame": "open"}
    got = ccr.Condition("20 m/s", {"air_speed_mps": 20.0}).merged(defaults)
    assert got["air_speed_mps"] == 20.0
    assert got["bore_mode"] == "air" and got["bore_air_speed_mps"] == 10.0
    assert got["frame"] == "open"


def test_a_mode_only_gets_the_parameters_it_reads():
    """A liquid request carries no air speed, an air one carries no flow."""
    liquid = ccr.Condition("jacket", {
        "cooling_mode": "liquid", "fluid": "water", "flow_lpm": 2.0,
        "fluid_temp_in_c": 25.0}).merged(
            {"cooling_mode": "air", "air_speed_mps": 40.0,
             "ambient_temp": 30.0, "bore_mode": "none"})
    assert "air_speed_mps" not in liquid
    assert liquid["flow_lpm"] == 2.0
    air = ccr.Condition("10 m/s", {"cooling_mode": "air",
                                   "air_speed_mps": 10.0}).merged(
        {"cooling_mode": "liquid", "flow_lpm": 8.0, "ambient_temp": 30.0,
         "bore_mode": "none"})
    assert "flow_lpm" not in air and "fluid" not in air
    assert air["air_speed_mps"] == 10.0


def test_propeller_air_source_survives_condition_merge_as_request_provenance():
    defaults = {"cooling_mode": "air", "ambient_temp": 25.0,
                "air_speed_mps": 0.0, "air_speed_source": "propeller",
                "propeller_id": "G32x11", "propeller_position": "behind_hub",
                "bore_mode": "none"}
    got = ccr.Condition("assigned propeller", {}).merged(defaults)
    assert got == {k: v for k, v in defaults.items() if k != "air_speed_mps"}


def test_manual_air_condition_keeps_legacy_shape_and_drops_propeller_provenance():
    defaults = {"cooling_mode": "air", "ambient_temp": 25.0,
                "air_speed_mps": 8.0, "bore_mode": "none",
                "air_speed_source": "propeller", "propeller_id": "old-id",
                "propeller_position": "behind_hub"}
    got = ccr.Condition("manual airflow", {
        "air_speed_source": "manual", "air_speed_mps": 8.0,
    }).merged(defaults)
    assert got == {"cooling_mode": "air", "ambient_temp": 25.0,
                   "air_speed_mps": 8.0, "bore_mode": "none"}


def test_the_saved_cooling_is_read_back_out_of_a_duty_s_thermal_block():
    """The duty record keeps the ANSWER; the question is reconstructed from it."""
    block = {
        "point": {"cooling_mode": "air", "ambient_temp": 30.0, "h_conv": 50.0,
                  "flow_lpm": 0.0},
        "cooling": {
            "outer": {"mode": "air", "air_speed_mps": 40.0, "t_sink_c": 30.0},
            "inner": {"mode": "air", "air_speed_mps": 10.0},
            "end_windings": {"mode": "end turns in the airflow",
                             "air_speed_mps": 40.0},
            "shaft_ends": {"mode": "off", "length_each_side_mm": 0.0},
            "mount": {"mode": "off", "G_W_per_K": 0.0},
            "end_faces": {"mode": "off", "sides": 0}},
    }
    got = ccr.cooling_from_duty_thermal(block)
    assert got == {"cooling_mode": "air", "ambient_temp": 30.0,
                   "air_speed_mps": 40.0, "bore_mode": "air",
                   "bore_air_speed_mps": 10.0, "frame": "open"}


def test_a_robotics_setup_reads_back_its_mount_and_its_end_faces():
    block = {
        "point": {"cooling_mode": "robotics", "ambient_temp": 30.0},
        "cooling": {
            "outer": {"mode": "robotics", "emissivity": 0.9, "t_sink_c": 30.0},
            "inner": {"mode": "still"},
            "end_windings": {"mode": "housed"},
            "mount": {"mode": "conduction", "G_W_per_K": 1.0,
                      "t_sink_c": 30.0},
            "end_faces": {"mode": "still", "sides": 2, "emissivity": 0.9}},
    }
    got = ccr.cooling_from_duty_thermal(block)
    assert got["cooling_mode"] == "robotics"
    assert got["bore_mode"] == "still"
    assert got["mount_g_w_per_k"] == 1.0 and got["mount_temp_c"] == 30.0
    assert got["end_faces"] == "still" and got["end_face_sides"] == 2
    assert "frame" not in got


# ---------------------------------------------------------------------------
# The open frame's own paths, in the network (2026-09-20)
# ---------------------------------------------------------------------------

def _open_frame_map() -> Dict[str, Any]:
    """A map whose winding sends most of its heat STRAIGHT to the room."""
    m = _linear_map(100.0)
    m["cooling"]["end_windings"] = {"mode": "end turns in the airflow",
                                    "heat_removed_W": 70.0,
                                    "G_W_per_K": 0.7, "t_sink_c": 40.0}
    m["cooling"]["slot_channels"] = {"mode": "ventilated slot channels",
                                     "heat_removed_W": 15.0,
                                     "G_W_per_K": 0.15, "t_sink_c": 40.0}
    m["cooling"]["heat_budget"]["end_windings_W"] = 70.0
    m["cooling"]["heat_budget"]["slot_channels_W"] = 15.0
    m["cooling"]["heat_budget"]["housing_W"] = 20.0
    m["cooling"]["outer"]["heat_removed_W"] = 20.0
    return m


def test_the_open_frame_s_winding_path_is_carried_by_the_network():
    """85 of the 100 W of copper leave the winding directly; the network knows."""
    net = dc.network_from_steady(_open_frame_map(), t_ambient_c=40.0,
                                 d_housing_m=D_HOUSING_M, geometry=L13_GEO)
    assert net.G["w_open"] > 0.0
    means = {"winding": 145.0, "stator": 134.5, "rotor": 103.0,
             "magnet": 102.8}
    state = {net.rep(n): means[n] for n in NODES}
    flows = dc._flows(state, net)
    assert flows["winding_open"] == pytest.approx(85.0, rel=1e-6)
    # …and the winding→stator link is fitted to what actually crosses, not to
    # the whole copper loss.
    assert flows["w_s"] == pytest.approx(100.0 - 85.0, rel=1e-6)
    assert any("leave the winding DIRECTLY" in n for n in net.notes)


def test_the_surface_fit_is_the_default_and_can_still_be_asked_off():
    """ON since 2026-09-21 (owner's word), and the old fit is still reachable.

    The default carries the map's surfaces; ``surface_fit=False`` restores the
    pre-2026-09-21 network exactly, which is what a record written before that
    date has to be read back with.
    """
    on = dc.network_from_steady(_open_frame_map(), t_ambient_c=40.0,
                                d_housing_m=D_HOUSING_M, geometry=L13_GEO)
    assert on.G["w_open"] > 0.0 and on.G_fit

    off = dc.network_from_steady(_open_frame_map(), t_ambient_c=40.0,
                                 d_housing_m=D_HOUSING_M, geometry=L13_GEO,
                                 surface_fit=False)
    assert off.G.get("w_open", 0.0) == 0.0
    assert off.G_fit == {} and off.film_kind == {}
    means = {"winding": 145.0, "stator": 134.5, "rotor": 103.0,
             "magnet": 102.8}
    state = {off.rep(n): means[n] for n in NODES}
    flows = dc._flows(state, off)
    assert flows["winding_open"] == 0.0
    # …and the winding→stator link is the whole copper loss, as it always was
    assert flows["w_s"] == pytest.approx(100.0, rel=1e-6)


def test_a_housed_map_is_untouched_by_the_open_frame_paths():
    """Zero watts, zero conductance — nothing computed before this moves."""
    net = dc.network_from_steady(RATED_MAP, t_ambient_c=40.0,
                                 d_housing_m=D_HOUSING_M, geometry=L13_GEO,
                                 surface_fit=True)
    assert net.G.get("w_open", 0.0) == 0.0
    state = {net.rep(n): float(RATED_MAP["components"][n]["avg"])
             for n in NODES}
    assert dc._flows(state, net)["winding_open"] == 0.0


def test_a_forced_housing_film_is_held_and_a_natural_one_moves():
    """The map's own conductance is the level; only a natural film re-scales."""
    m = _linear_map(100.0)
    m["cooling"]["outer"]["regime"] = "forced"
    net = dc.network_from_steady(m, t_ambient_c=40.0, d_housing_m=D_HOUSING_M,
                                 geometry=L13_GEO, surface_fit=True)
    t_fit = net.t_fit_c["housing"]
    assert net.film_kind["housing"] == "forced"
    assert dc.still_air_G(t_fit + 100.0, net, "housing") == pytest.approx(
        dc.still_air_G(t_fit, net, "housing"))

    m2 = _linear_map(100.0)
    m2["cooling"]["outer"]["mode"] = "robotics"
    net2 = dc.network_from_steady(m2, t_ambient_c=40.0,
                                  d_housing_m=D_HOUSING_M, geometry=L13_GEO,
                                  surface_fit=True)
    assert net2.film_kind["housing"] == "natural"
    t0 = net2.t_fit_c["housing"]
    assert dc.still_air_G(t0 + 100.0, net2, "housing") > dc.still_air_G(
        t0, net2, "housing")


# ---------------------------------------------------------------------------
# The stored record must be ONE machine (2026-09-21)
# ---------------------------------------------------------------------------
# A `solve_to: limits` run files the machine AT the crossing.  Until today that
# record carried the LIMITED components beside the STEADY cooling block with
# nothing saying so, and the L13 peak on this disk is the measured case: a
# 183.5 °C winding beside a 297.3 °C housing wall and a 682.8 W heat budget,
# refitting to a 55-67 % residual and no time to any limit.  These pin the
# label and the calibration means that make it readable again.

def _synthetic_steady_map() -> Dict[str, Any]:
    """A solved steady map, in the shape `rescale_map_to_nodes` takes."""
    return {
        "ok": True,
        "state": "steady",
        "components": {"winding": {"avg": 392.4, "max": 408.9},
                       "stator": {"avg": 300.0, "max": 312.0},
                       "rotor": {"avg": 120.0, "max": 121.0},
                       "magnet": {"avg": 119.0, "max": 120.5}},
        "cooling": {"outer": {"mode": "robotics", "heat_removed_W": 26.86,
                              "t_sink_c": 40.0},
                    "mount": {"mode": "conduction", "G_W_per_K": 2.0,
                              "t_housing_mean_c": 297.3,
                              "heat_removed_W": 514.6, "t_sink_c": 40.0},
                    "heat_budget": {"losses_W": 682.8, "housing_W": 26.86,
                                    "bore_W": 8.49, "residual_pct": 0.0}},
        "P_cu_exact_W": 676.2, "P_mag_eddy_W": 1.0, "ambient_temp": 40.0,
        # the two arrays the shift needs
        "triangles": [[0, 1, 2], [1, 2, 3]],
        "domain_per_tri": [2, 2],
        "temperature_per_node": [390.0, 392.0, 394.0, 396.0],
        "T_max": 408.9, "T_min": 40.0,
    }


def test_a_limited_snapshot_says_which_state_it_is_and_what_it_came_from():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes

    steady = _synthetic_steady_map()
    at_limit = {"winding": 183.5, "stator": 125.06, "rotor": 45.68,
                "magnet": 43.7}
    snap = rescale_map_to_nodes(steady, at_limit)

    assert snap["state"] == "limited"
    assert snap["cooling"]["from_state"] == "steady"
    assert "NOT to the limited instant" in snap["cooling"]["state_note"]
    # …and the state the cooling block DOES belong to travels with it
    cal = snap["transient_snapshot"]["calibration_components_c"]
    assert cal["winding"]["avg"] == pytest.approx(392.4)
    assert cal["magnet"]["avg"] == pytest.approx(119.0)
    # the original is untouched — the snapshot is a copy
    assert steady["state"] == "steady"
    assert "from_state" not in steady["cooling"]


def test_the_duty_record_carries_the_state_and_stays_readable():
    from motor_ai_sim.duty_results import compact_thermal
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes

    steady = _synthetic_steady_map()
    rec_steady = compact_thermal(steady, {}, "fp0", "2026-09-21T00:00:00")
    assert rec_steady["state"] == "steady"
    assert "from_state" not in rec_steady["cooling"]
    assert "calibration_components_c" not in rec_steady

    snap = rescale_map_to_nodes(steady, {"winding": 183.5, "stator": 125.06,
                                         "rotor": 45.68, "magnet": 43.7})
    rec = compact_thermal(snap, {}, "fp0", "2026-09-21T00:00:00")
    assert rec["state"] == "limited"
    assert rec["cooling"]["from_state"] == "steady"
    # the components are the LIMITED instant …
    assert rec["components"]["winding"]["avg"] == pytest.approx(183.5, abs=1.0)
    # … and the means the cooling block belongs to are beside them, so the
    # steady state can be refitted from the record alone
    assert rec["calibration_components_c"]["winding"]["avg"] == pytest.approx(
        392.4)
    assert rec["transient_snapshot"]["state"] == "limited"


def test_the_time_to_limit_record_carries_all_four_calibration_means(caps):
    """`map_means_c` — what makes a limited record refittable read-only."""
    m = _linear_map(float(RATED_MAP["P_cu_exact_W"]))
    net = dc.network_from_steady(m, t_ambient_c=40.0,
                                 d_housing_m=D_HOUSING_M, geometry=L13_GEO)
    seg = ttl._segment(RATED_SUMMARY, m, "rated")
    got = ttl._fit_residual(seg, net, caps, m)
    assert got["available"] is True
    assert set(got["map_means_c"]) == set(NODES)
    assert got["map_means_c"]["winding"] == pytest.approx(
        float(m["components"]["winding"]["avg"]), abs=0.01)


# ---------------------------------------------------------------------------
# (f) the eddy law and the speed search (owner case 2026-10-19, CIANO28
#     150_35 new / L35: "S1: NOT A RATING" under a propeller that holds it)
# ---------------------------------------------------------------------------

def _eddy_loss(p_cu: float, p_mag: float, p_iron_eddy: float = 0.0,
               coil_ref_c: float = 20.0) -> Dict[str, Any]:
    """A loss split whose iron is ALL Bertotti eddy (∝ r²) on the stator."""
    return {"winding": float(p_cu), "stator": float(p_iron_eddy),
            "rotor": 0.0, "magnet": float(p_mag), "coil_ref_c": coil_ref_c,
            "rpm": 4000.0, "notes": [],
            "split": {"stator_core": {"hysteresis_W": 0.0,
                                      "eddy_W": float(p_iron_eddy),
                                      "excess_W": 0.0},
                      "rotor_core": {}, "rotor_solid_W": 0.0},
            "total_W": p_cu + p_mag + p_iron_eddy}


def test_the_magnet_eddy_loss_goes_with_the_current_over_a_no_load_share():
    loss = _eddy_loss(100.0, p_mag=40.0)
    f0 = ccr.EDDY_NOLOAD_FRACTION
    assert ccr._segment_at(loss, 100.0, 0.0, "t").losses["magnet"] \
        == pytest.approx(40.0 * f0)
    assert ccr._segment_at(loss, 100.0, 1.0, "t").losses["magnet"] \
        == pytest.approx(40.0)
    assert ccr._segment_at(loss, 100.0, 2.0, "t").losses["magnet"] \
        == pytest.approx(40.0 * (f0 + (1 - f0) * 4.0))


def test_held_eddy_no_longer_condemns_a_machine_at_zero_current(monkeypatch):
    """100 W of MAGNET eddy on a 1 W/K lump: held at every current it sat at
    125 °C at s → 0 and the 60 °C limit made it unrateable.  With the law it
    is 25 W at s → 0, and s* is the closed form of
    25 + s²·P_cu + 100·(f0 + (1 − f0)s²) = 60."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    net = _one_node_network(1.0, 25.0)
    caps = {n: 50.0 for n in NODES}
    f0 = ccr.EDDY_NOLOAD_FRACTION
    got = ccr._search_scale(_eddy_loss(100.0, p_mag=100.0), 100.0, net, caps,
                            [_limit("magnet", "magnet", 60.0)], "t",
                            tol_k=0.01)
    assert got["feasible"] is True
    exact = math.sqrt((60.0 - 25.0 - 100.0 * f0) / (100.0 + 100.0 * (1 - f0)))
    assert got["s"] == pytest.approx(exact, rel=2e-3)


def test_the_speed_search_finds_where_the_load_line_meets_the_limit(
        monkeypatch):
    """One 1 W/K lump, 100 W of iron eddy (∝ r²), 100 W of copper at s = 1
    and a propeller load line s = r²: 25 + 100 r² + 100 r⁴ = 60 at the
    answer, so r² = (−1 + √2.4)/2."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    net = _one_node_network(1.0, 25.0)
    caps = {n: 50.0 for n in NODES}
    loss = _eddy_loss(100.0, p_mag=0.0, p_iron_eddy=100.0)
    lim = [_limit("winding", "winding", 60.0)]
    # At the duty's own speed the iron alone is 125 °C: no rating.
    assert ccr._search_scale(loss, 100.0, net, caps, lim, "t")["feasible"] \
        is False
    got = ccr._search_speed(loss, 100.0, net, caps, lim, "t", rpm_ref=4000.0,
                            factors_at=lambda r: {"housing": 1.0, "gap": 1.0},
                            load_s_at=lambda n: (n / 4000.0) ** 2,
                            tol_k=0.01)
    r2 = (-1.0 + math.sqrt(2.4)) / 2.0
    assert got["feasible"] is True and got["basis"] == "load_line"
    assert got["r"] == pytest.approx(math.sqrt(r2), abs=3e-3)
    assert got["rpm"] == pytest.approx(4000.0 * math.sqrt(r2), abs=12.0)
    assert got["s"] == pytest.approx(r2, rel=2e-2)


def test_without_a_load_line_the_speed_search_takes_the_most_power(
        monkeypatch):
    """No load line: the answer maximises s*(n)·n, and it holds."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    net = _one_node_network(1.0, 25.0)
    caps = {n: 50.0 for n in NODES}
    loss = _eddy_loss(100.0, p_mag=0.0, p_iron_eddy=100.0)
    got = ccr._search_speed(loss, 100.0, net, caps,
                            [_limit("winding", "winding", 60.0)], "t",
                            rpm_ref=4000.0,
                            factors_at=lambda r: {"housing": 1.0, "gap": 1.0})
    # s*(r)² = (35 − 100 r²)/100, power ∝ r·s* → max at r² = 35/200.
    assert got["feasible"] is True and got["basis"] == "max_power"
    assert got["r"] == pytest.approx(math.sqrt(35.0 / 200.0), abs=0.02)


def test_the_infeasible_headline_names_the_speed_that_holds():
    block = {"feasible": False, "limiting_part": "magnet",
             "reference": {"rpm": 4000.0},
             "continuous_point": {"feasible": True, "rpm": 3120.4,
                                  "I_cont_A_rms": 54.07, "verified": True,
                                  "power": {"P_shaft_W": 7912.0}}}
    assert ccr.headline(block) == ("S1 at 4000 rpm: none (magnet); "
                                   "continuous: 3120 rpm, 54.1 A rms, 7.9 kW "
                                   "(FEM-verified)")
    block["continuous_point"]["verified"] = None
    assert ccr.headline(block).endswith("(network estimate)")
    # …and with no point at all, the old refusal sentence stands.
    assert ccr.headline({"feasible": False, "note": "x"}) == "x"


def test_a_propeller_film_follows_the_slipstream_and_a_typed_one_does_not():
    m = {"rpm": 4000.0,
         "cooling": {"outer": {"air_speed_mps": 12.1},
                     "gap": {"delta_mm": 0.5, "r_mean_mm": 56.55,
                             "T_gap_c": 100.0}}}
    prop = {"cooling_mode": "air", "air_speed_source": "propeller",
            "propeller_id": "x", "ambient_temp": 40.0}
    typed = {"cooling_mode": "air", "air_speed_mps": 12.1,
             "ambient_temp": 40.0}
    f_p = ccr.speed_factors(m, prop, 0.75, d_housing_m=0.15)
    f_t = ccr.speed_factors(m, typed, 0.75, d_housing_m=0.15)
    assert 0.6 < f_p["housing"] < 1.0
    assert f_t["housing"] == 1.0
    assert f_p["gap"] <= 1.0 + 1e-9 and f_t["gap"] == f_p["gap"]


# ---------------------------------------------------------------------------
# (g) review of PR #311 — the laws term by term, the edges, end to end
# ---------------------------------------------------------------------------

def test_the_eddy_law_against_the_passport_it_was_taken_from():
    """CIANO28 L13 passport, 4000 rpm: rotor eddy 30.6 W at 25.9 A and 81.4 W
    at 46.0 A.  The fit is P = 7.0 + 0.0352·I² (f0 8.6 % at 46 A, so the
    0.25 floor holds); referenced to 46 A the law is conservative at 25.9 A
    (≥ the measured 30.6 W), referenced to 25.9 A it lands within 3 % of the
    measured 81.4 W."""
    fit = ccr.eddy_floor_from_grid([4000.0], [25.9, 46.0], [[30.6, 81.4]],
                                   4000.0, 46.0)
    assert fit["a_W"] == pytest.approx(7.0, abs=0.2)
    assert fit["b_W_per_A2"] == pytest.approx(0.0352, abs=5e-4)
    assert fit["f0"] == pytest.approx(0.086, abs=0.005)
    f0 = ccr.EDDY_NOLOAD_FRACTION
    assert max(f0, fit["f0"]) == f0
    down = 81.4 * ccr.eddy_factor(25.9 / 46.0)
    assert down >= 30.6
    up = 30.6 * ccr.eddy_factor(46.0 / 25.9)
    assert up == pytest.approx(81.4, rel=0.03)


def test_a_stated_no_load_share_rides_the_loss_split():
    loss = dict(_eddy_loss(100.0, p_mag=40.0), eddy_f0=0.5)
    assert ccr._held_watts(loss, 0.0)["magnet"] == pytest.approx(20.0)


def test_losses_at_speed_term_by_term():
    loss = {"winding": 50.0, "stator": 60.0 + 4.0, "rotor": 8.0 + 3.0 + 5.0,
            "magnet": 20.0, "coil_ref_c": 20.0, "rpm": 4000.0, "notes": [],
            "split": {"stator_core": {"hysteresis_W": 30.0, "eddy_W": 20.0,
                                      "excess_W": 10.0},
                      "rotor_core": {"lumped_W": 8.0},
                      "rotor_solid_W": 3.0}}
    r = 0.5
    got = ccr.losses_at_speed(loss, r)
    # stator: the 4 W that is not iron (windage) is held
    assert got["stator"] == pytest.approx(30 * r + 20 * r * r + 10 * r ** 1.5
                                          + 4.0)
    # rotor: lumped iron r^1.5, the solid (shaft) share r^1.5 (skin-limited),
    # the 5 W of mechanical held
    assert got["rotor"] == pytest.approx(8 * r ** 1.5 + 3 * r ** 1.5 + 5.0)
    assert got["split"]["rotor_solid_W"] == pytest.approx(3 * r ** 1.5)
    assert got["magnet"] == pytest.approx(20 * r * r)
    assert got["winding"] == 50.0 and got["rpm"] == pytest.approx(2000.0)
    # A PWM drive: the iron is held, the eddy still falls.
    pwm = ccr.losses_at_speed(loss, r, hold_iron=True)
    assert pwm["stator"] == pytest.approx(64.0)
    assert pwm["rotor"] == pytest.approx(8.0 + 3 * r ** 1.5 + 5.0)


def test_network_at_speed_moves_only_the_forced_film_and_the_gap():
    net = dc.Network(G={"w_s": 5.0, "r_s": 2.0, "m_r": 40.0},
                     G_fit={"housing": 3.0, "rotor_ends": 0.4},
                     film_kind={"housing": "forced", "rotor_ends": "natural"},
                     housing_G_fixed=3.0)
    got = ccr.network_at_speed(net, housing_factor=0.5, gap_factor=0.8)
    assert got.G["r_s"] == pytest.approx(1.6) and got.G["w_s"] == 5.0
    assert got.G_fit["housing"] == pytest.approx(1.5)
    assert got.G_fit["rotor_ends"] == pytest.approx(0.4)
    assert got.housing_G_fixed == pytest.approx(1.5)
    assert net.G["r_s"] == 2.0                      # the original is untouched


def test_every_path_of_the_propeller_s_air_moves_with_it():
    """An open machine loses most of its heat off the end turns, the slot
    channels, the gap stream and the holders — all in the propeller's air.  Only
    the housing film used to follow the speed; conduction inside never does."""
    wash = {"w_open": 7.0, "r_gap_flow": 0.4, "s_gap_flow": 0.6,
            "s_holders": 2.0, "r_channels": 0.3, "m_channels": 0.1}
    inside = {"w_s": 30.0, "r_s": 1.0, "m_r": 40.0, "r_bearings": 0.2}
    net = dc.Network(G={**wash, **inside}, G_fit={"housing": 3.0},
                     film_kind={"housing": "forced"}, housing_G_fixed=3.0)
    m = {"rpm": 4000.0,
         "cooling": {"outer": {"air_speed_mps": 12.0},
                     "gap": {"delta_mm": 0.5, "r_mean_mm": 56.55,
                             "T_gap_c": 100.0}}}
    prop = {"cooling_mode": "air", "air_speed_source": "propeller",
            "propeller_id": "x", "ambient_temp": 40.0}
    f = ccr.speed_factors(m, prop, 0.5, d_housing_m=0.15)
    assert f["wash"] == f["housing"] < 0.8
    got = ccr.network_at_speed(net, housing_factor=f["housing"],
                               gap_factor=f["gap"], wash_factor=f["wash"])
    for k, g in wash.items():
        assert got.G[k] == pytest.approx(g * f["housing"]), k
    for k in ("w_s", "m_r", "r_bearings"):
        assert got.G[k] == inside[k], k
    # …and a typed air speed does not know how fast the rotor turns.
    typed = {"cooling_mode": "air", "air_speed_mps": 12.0, "ambient_temp": 40.0}
    assert ccr.speed_factors(m, typed, 0.5, d_housing_m=0.15)["wash"] == 1.0


def test_the_speed_search_moves_the_open_paths_of_a_propeller_motor(monkeypatch):
    """The whole cooling is ``w_open`` ∝ the film ratio r: the copper it carries
    at the limit is ∝ r too, so the current the search allows is √r of the
    duty-speed one — not all of it."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    G, lim, amb = 2.0, 180.0, 20.0
    net = dc.Network(G={"w_s": 50.0, "r_s": 50.0, "m_r": 50.0, "w_open": G},
                     areas={}, t_ambient_c=amb, t_mount_c=amb)
    p = G * (lim - amb)                       # exactly the limit at r = 1
    res = ccr._search_speed(
        _loss(p), p, net, {n: 5.0 for n in NODES},
        [_limit("winding", "winding", lim)], "t", rpm_ref=1000.0,
        factors_at=lambda r: {"housing": r, "gap": 1.0, "wash": r},
        r_min=0.5, n_scan=2)
    rpm, s, _need = res["curve"][0]
    assert rpm == pytest.approx(500.0)
    assert s == pytest.approx(math.sqrt(0.5), rel=0.02)


def test_the_speed_search_never_quotes_more_than_the_duty_current(monkeypatch):
    """A cooling that holds the duty current at a lower speed: s is CAPPED at
    1 (no extrapolation), flagged, and the most-power answer stays a real
    point, judged on the winding."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    net = _one_node_network(10.0, 25.0)              # 10 W/K
    caps = {n: 50.0 for n in NODES}
    loss = _eddy_loss(10.0, p_mag=0.0, p_iron_eddy=400.0)
    got = ccr._search_speed(loss, 10.0, net, caps,
                            [_limit("winding", "winding", 60.0)], "t",
                            rpm_ref=4000.0,
                            factors_at=lambda r: {"housing": 1.0, "gap": 1.0})
    assert got["feasible"] is True
    assert got["s"] <= 1.0 + 1e-9
    # 25 + (10 s² + 400 r²)/10 = 60 → at s = 1: r = √(340/400)
    assert got["r"] == pytest.approx(math.sqrt(340.0 / 400.0), abs=0.02)


def test_a_load_line_that_returns_nothing_is_a_failed_line_not_zero_load(
        monkeypatch):
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    net = _one_node_network(1.0, 25.0)
    caps = {n: 50.0 for n in NODES}
    loss = _eddy_loss(100.0, p_mag=0.0, p_iron_eddy=100.0)
    got = ccr._search_speed(loss, 100.0, net, caps,
                            [_limit("winding", "winding", 60.0)], "t",
                            rpm_ref=4000.0,
                            factors_at=lambda r: {"housing": 1.0, "gap": 1.0},
                            load_s_at=lambda n: None if n > 3000 else 0.1)
    assert got["basis"] == "max_power"
    assert "could not be evaluated" in got["note"]
    assert got["r"] == pytest.approx(math.sqrt(35.0 / 200.0), abs=0.02)


def test_the_load_line_search_finds_the_HIGHEST_crossing(monkeypatch):
    """A load line that fits at the top of the scan, fails below it and fits
    again lower down: the answer is the top crossing, not the bisection's
    luck."""
    monkeypatch.setattr(dc, "cu_rho_ratio", lambda *a, **k: 1.0)
    net = _one_node_network(1.0, 25.0)
    caps = {n: 50.0 for n in NODES}
    loss = _eddy_loss(100.0, p_mag=0.0, p_iron_eddy=30.0)
    # s*(r) = √((35 − 30 r²)/100): a load of 0.2 fits everywhere but in a
    # window 0.55 < r < 0.75, where the made-up line demands 0.9.
    line = lambda n: 0.9 if 2200 < n < 3000 else 0.2       # noqa: E731
    got = ccr._search_speed(loss, 100.0, net, caps,
                            [_limit("winding", "winding", 60.0)], "t",
                            rpm_ref=4000.0,
                            factors_at=lambda r: {"housing": 1.0, "gap": 1.0},
                            load_s_at=line)
    assert got["basis"] == "load_line" and got["r"] == pytest.approx(1.0)


def test_recross_moves_the_point_down_the_load_line():
    curve = [[1000.0, 0.9, 0.05], [2000.0, 0.7, 0.2], [3000.0, 0.45, 0.45],
             [4000.0, None, 0.8]]
    assert ccr.recross(curve, 1.0) == pytest.approx((3000.0, 0.45))
    rpm, s_load = ccr.recross(curve, 0.8)
    # 0.8·s* meets the line between 2000 (0.56 vs 0.2) and 3000 (0.36 vs 0.45)
    assert 2000.0 < rpm < 3000.0 and 0.2 < s_load < 0.45
    assert ccr.recross(curve, 0.01) is None


def test_rate_with_a_speed_search_end_to_end(caps):
    """The L13 rated map with a winding limit just above what its iron alone
    reaches: no current holds at the duty speed, and `rate` returns a
    continuous point below it, on a fan-law load line, with the headline
    naming both."""
    probe = ccr.rate(thermal_result=RATED_MAP, em_summary=RATED_SUMMARY,
                     caps=caps, limits=[_limit("winding", "winding", 41.0)],
                     geometry=L13_GEO, cooling={"ambient_temp": 40.0},
                     d_housing_m=D_HOUSING_M, duty="rated")
    assert probe["feasible"] is False
    t0 = probe["temperatures_c"]["winding"]
    lim = 40.0 + 0.6 * (t0 - 40.0)
    out = ccr.rate(thermal_result=RATED_MAP, em_summary=RATED_SUMMARY,
                   caps=caps, limits=[_limit("winding", "winding", lim)],
                   geometry=L13_GEO, cooling={"ambient_temp": 40.0},
                   d_housing_m=D_HOUSING_M, duty="rated",
                   speed_search={"load_s_at": lambda n: 0.3 * (
                       n / float(RATED_SUMMARY["rpm"])) ** 2})
    assert out["feasible"] is False
    cp = out["continuous_point"]
    assert cp["feasible"] is True and cp["basis"] == "load_line"
    assert 0.1 * RATED_SUMMARY["rpm"] <= cp["rpm"] < RATED_SUMMARY["rpm"]
    assert cp["I_cont_A_rms"] <= cp["I_limit_A_rms"] + 1e-6
    assert cp["temperatures_c"]["winding"] <= lim + ccr.TOL_K
    assert cp["curve"] and all(len(row) == 3 for row in cp["curve"])
    line = ccr.headline(out)
    assert line.startswith("S1 at %.0f rpm: none (winding); continuous: "
                           % float(RATED_SUMMARY["rpm"]))
    assert line.endswith("(network estimate)")
    # …and a limit nothing reaches at any speed (the iron HELD, as on a PWM
    # drive, and the limit below what that iron alone makes) ends in an
    # honest sentence.
    none = ccr.rate(thermal_result=RATED_MAP, em_summary=RATED_SUMMARY,
                    caps=caps, limits=[_limit("winding", "winding", 40.01)],
                    geometry=L13_GEO, cooling={"ambient_temp": 40.0},
                    d_housing_m=D_HOUSING_M, duty="rated",
                    speed_search={"hold_iron": True})
    assert none["continuous_point"]["feasible"] is False
    assert "needs more cooling" in ccr.headline(none)


def test_a_missed_verification_says_by_how_much():
    block = {"feasible": False, "limiting_part": "magnet",
             "reference": {"rpm": 4000.0},
             "continuous_point": {"feasible": True, "rpm": 2600.0,
                                  "I_cont_A_rms": 24.0, "verified": False,
                                  "miss_K": 6.2}}
    assert ccr.headline(block).endswith("(estimate, real pass +6.2 K)")


# ── 2026-12-11 (US · ferrite): a rating whose network did not settle is NOT A RATING ────────────────────────────────────────────────────────────────

def _ferrite_search(net, monkeypatch=None):
    from tests.test_thermal_duty_cycle import FERRITE_CAPS, FERRITE_LOSS
    loss = {**FERRITE_LOSS, "winding": 12262.559, "coil_ref_c": 129.8, "rpm": 0.0, "notes": [], "total_W": sum(FERRITE_LOSS.values())}
    return ccr._search_scale(loss, 12262.559, net, FERRITE_CAPS, [_limit("winding", "winding", 180.0), _limit("magnet", "magnet", 225.0)], "t")


def test_the_search_reports_whether_its_network_settled_and_the_magnet_follows_its_rotor():
    from tests.test_thermal_duty_cycle import _ferrite_net
    got = _ferrite_search(_ferrite_net())
    assert got["feasible"] is True and got["settled"] is True
    st = got["state_c"]
    assert abs(st["magnet"] - st["rotor"]) < 2.0, st                     # on a machine with a strong root the magnet is at its rotor's temperature


def test_a_weak_root_with_the_old_horizon_is_reported_as_unsettled(monkeypatch):
    from tests.test_thermal_duty_cycle import _ferrite_net
    weak = _ferrite_net()
    weak.G["m_r"] = 0.12                                                  # what the fit used to produce
    monkeypatch.setattr(dc, "_slow_time_constant", lambda *a, **k: 0.0)  # and the horizon of the whole machine alone
    got = _ferrite_search(weak)
    assert got["settled"] is False
    assert got["state_c"]["rotor"] - got["state_c"]["magnet"] > 50.0      # the magnet node hangs far below its rotor (ferrite cont5000: 57 vs 193 C)
    assert ccr.headline({"trustworthy": False, "feasible": True, "notes": ["THE NETWORK DID NOT SETTLE: x"], "note": "y"}).startswith("NOT A RATING — THE NETWORK DID NOT SETTLE")
