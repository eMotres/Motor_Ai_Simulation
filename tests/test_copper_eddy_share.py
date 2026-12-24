"""The eddy share of the copper falls with temperature in the network too.

The loss map splits the winding loss into an ohmic part (∝ ρ_Cu) and the eddy
loss solved in the conductors (∝ 1/ρ_Cu): ``routes.thermal._scaled_copper_map``,
pinned in ``tests/test_thermal_loss_reuse.py``.  The four-node network behind the
time to a limit, the duty cycle and the continuous rating used to bill the WHOLE
copper on ρ_Cu.  On a winding with a fifth of eddy loss that takes far too much
off the loss of a cold machine, and a pull from cold to the limit read 10-20 %
too long.  Everything here has a closed form; nothing is solved in 2-D.
"""
from __future__ import annotations

import math

import pytest

import motor_ai_sim.coupled_continuous_rating as ccr
import motor_ai_sim.coupled_time_to_limit as ttl
import motor_ai_sim.thermal_duty_cycle as dc
from motor_ai_sim.thermal_capacities import NODES
from tests.test_thermal_duty_cycle import RATED_MAP, RATED_SUMMARY

SHARE = 0.20


def _q(t_c: float, ref_c: float) -> float:
    a = float(dc.ALPHA_CU_PER_K)
    return (1.0 + a * (t_c - 20.0)) / (1.0 + a * (ref_c - 20.0))


def _law(t_c: float, ref_c: float, x: float) -> float:
    return (1.0 - x) * _q(t_c, ref_c) + x / _q(t_c, ref_c)


def _one_node_network(g_w_per_k: float, t_amb: float = 20.0) -> dc.Network:
    """Every node in one lump with a single conductance to a sink."""
    return dc.Network(
        G={"w_s": 0.0, "r_s": 0.0, "m_r": 0.0, "s_mount": float(g_w_per_k),
           "r_bore": 0.0, "r_shaft": 0.0},
        areas={}, t_ambient_c=t_amb, t_mount_c=t_amb,
        node_of={n: "stator" for n in NODES},
        merged=(("winding", "stator"), ("rotor", "stator"),
                ("magnet", "stator")))


def _loss(p_cu: float, ref_c: float, x: float) -> dict:
    return {"winding": p_cu, "stator": 0.0, "rotor": 0.0, "magnet": 0.0,
            "coil_ref_c": ref_c, "cu_ac_fraction": x, "rpm": 1000.0,
            "notes": [], "total_W": p_cu}


@pytest.mark.parametrize("t_c", [20.0, 90.0, 180.0, 250.0])
def test_the_network_moves_the_copper_by_the_law_of_the_loss_map(t_c):
    """One law for the map and for the network that is fitted to it."""
    from motor_ai_sim.routes.thermal import _scaled_copper_map

    em = {"P_cu_exact_W": 1000.0, "P_cu_ac_exact_W": 1000.0 * SHARE}
    rep = _scaled_copper_map(em, t_ref_c=180.0, t_c=t_c)[1]
    net = _one_node_network(1.0)
    seg = ccr._segment_at(_loss(1000.0, 180.0, SHARE), 1000.0, 1.0, "peak")
    got = dc._seg_powers(seg, {"stator": t_c}, net)["winding"]
    assert got == pytest.approx(1000.0 * rep["effective"], rel=1e-9)
    assert got == pytest.approx(1000.0 * _law(t_c, 180.0, SHARE), rel=1e-9)


def test_the_share_is_read_off_the_map_and_reaches_every_segment():
    """The map states it; the pull, the rating and the cycle all carry it."""
    p = float(RATED_MAP.get("P_cu_exact_W") or RATED_SUMMARY["P_stranded_W"])
    th = {**RATED_MAP, "P_cu_exact_W": p, "P_cu_ac_exact_W": SHARE * p}
    loss = dc.losses_by_node(RATED_SUMMARY, th)
    assert loss["cu_ac_fraction"] == pytest.approx(SHARE, abs=1e-6)
    assert ttl._segment(RATED_SUMMARY, th, "rated").cu_ac_fraction == (
        pytest.approx(SHARE, abs=1e-6))
    assert ccr._segment_at(loss, p, 1.3, "rated").cu_ac_fraction == (
        pytest.approx(SHARE, abs=1e-6))
    # a map written before the share was stated: the whole copper on ρ_Cu
    old = {k: v for k, v in th.items() if k != "P_cu_ac_exact_W"}
    assert dc.losses_by_node(RATED_SUMMARY, old)["cu_ac_fraction"] == 0.0


@pytest.mark.parametrize("x", [0.0, SHARE])
def test_a_pull_without_cooling_lasts_the_integral_of_c_over_p(x):
    """C dT = P(T) dt with nothing leaving: t = ∫ C dT / P(T), 20 → 180 °C."""
    C, p_ref, ref, t0, lim = 400.0, 1000.0, 180.0, 20.0, 180.0
    n = 4000
    h = (lim - t0) / n
    exact = sum(h * C / (p_ref * _law(t0 + (i + 0.5) * h, ref, x))
                for i in range(n))
    seg = ccr._segment_at(_loss(p_ref, ref, x), p_ref, 1.0, "peak")
    rec = dc.time_to_limits(seg, _one_node_network(1e-6),
                            {k: C / 4.0 for k in NODES},
                            [("winding", "winding", lim, 0.0)], t_max_s=600.0)
    got = rec["targets"]["winding"]["time_s"]
    assert got == pytest.approx(exact, rel=1e-3)
    if x:
        by_rho_alone = sum(h * C / (p_ref * _q(t0 + (i + 0.5) * h, ref))
                           for i in range(n))
        assert by_rho_alone / got > 1.10, "the share must shorten the pull"


def test_the_continuous_current_follows_the_same_law():
    """p_ref·s²·law(T_lim) = G·ΔT, so s is a formula — and the copper loss the
    answer prints at that state is the heat the sink takes."""
    G, lim, amb, ref, p_ref = 2.0, 180.0, 20.0, 100.0, 100.0
    loss = _loss(p_ref, ref, SHARE)
    res = ccr._search_scale(
        loss, p_ref, _one_node_network(G, amb), {k: 50.0 for k in NODES},
        [ttl.PartLimit("winding", "winding", lim, 0.0, 0.0, "test")], "t")
    s = math.sqrt(G * (lim - amb) / (p_ref * _law(lim, ref, SHARE)))
    assert res["s"] == pytest.approx(s, rel=2e-3)
    p = ccr._power_block({"T_em_avg_Nm": 1.0, "rpm": 1000.0}, loss, p_ref, s,
                         lim)["P_cu_W"]
    assert p == pytest.approx(G * (lim - amb), rel=1e-6)
