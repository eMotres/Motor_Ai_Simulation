"""Each sweep point continues the previous one — the seed, and its honesty.

User, 2026-09-06: "we already agreed that the demagnetization pass is done
only once per sweep; the geometry changes are small, and each
next computation is taken from the previous one."  Sweep points had gone from 700-800 s
to 1100-1700 s because every subprocess eval started COLD: the eddy warm-up
march from zero, plus — since the 2026-09-05 reproducibility fix — a whole extra
electrical period of demag PRE-PASS in front of the reported window.

The fix has three parts and this file guards all three:

  * the warm cache carries the Br RATCHET state (per-magnet-element de-rating
    factor + element centroids + the magnet domain tag that lets another mesh
    pick it up), published by EVERY coupled-eddy demag run — the interactive
    Simulation included, so one Run at the base point is the "once" of a sweep;
  * ``SB_SEED_FROM_PREVIOUS=1``, set in ``routes/optimization._EVAL_ENV`` and
    nowhere else, lets an eval CONTINUE that state: the eddy seed is accepted at
    any current and γ (the settle test still judges the handoff) and, when a Br
    map came with it, the dedicated pre-pass period is skipped;
  * the coordinator solves the first queued point ALONE when nothing usable
    exists yet and the queue is longer than the worker pool.

The INTERACTIVE path never sets the flag.  Since 2026-10-31 (owner: a motor
already in the catalog must always hot-start, and the demag state is carried
between coupled passes) an interactive run seeded by a state of the SAME
geometry and mesh carries that state's Br map — the irreversible fraction —
and verifies it with one checking pre-pass period instead of the whole
pre-pass: ``test_interactive_continues_the_same_machine_magnet`` and the
carried-magnet cases below say so out loud.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict

import numpy as np
import pytest

from motor_ai_sim.material_context import set_request_materials
from motor_ai_sim.simulation import fem_solver_2d as F
from motor_ai_sim.simulation.fem_solver_2d import fem_transient_sliding_band

from tests.test_physics_regression import (CASES, CONNECTION, GEO_30MM,
                                           OVERRIDE, RPM)

CASE = dict(CASES["p2_demag_eddy"])

# What "the seeded eval is the same machine" means, measured on the sandbox
# 30 mm 12s14p at 60 A / 12 steps (see the module docstring of the fixture).
RTOL_T = 5e-3          # 0.5 % on T_avg
ATOL_BR_PP = 0.5       # 0.5 percentage points on Br kept


def _clear_warm_cache() -> None:
    """Make the next run a COLD one (the sandbox path follows the config)."""
    F._SB_WARM_CACHE.clear()
    try:
        p = F._warm_cache_path()
        if p.exists():
            p.unlink()
    except Exception:      # noqa: BLE001 — a missing file is the goal
        pass


# ── (a) the Br map round-trips through the npz ──────────────────────────────
def test_br_map_round_trips_through_the_npz():
    """A seed that loses the magnet on the way to disk is not a seed.

    The mirror is what an eval SUBPROCESS reads (its in-memory slot is empty),
    so the disk format — not the dict — is what has to carry the ratchet.
    """
    _clear_warm_cache()
    rng = np.random.default_rng(7)
    n_dof, n_mag = 40, 11
    wc = {
        "doflocs": rng.random((n_dof, 2)).astype(np.float32),
        "A": rng.random(n_dof), "Ued": rng.random(3),
        "solid": rng.random(12),
        # nspp 54 SOLVED against 36 REQUESTED — the snap the solver applies to
        # land the rotor on whole slip nodes.
        "meta": {"nspp": 54, "npd": 1.0, "conn": "np2", "temp": 120.0,
                 "mscale": 1.0},
        "nspp_req": 36,
        "I": 60.0, "rpm": 15000.0, "gam": 0.0, "geo_fp": "abc123",
        "br_val": np.clip(rng.random(n_mag), 0.0, 1.0),
        "br_cen": rng.random((n_mag, 2)) * 1e-2,
        "br_tag": np.array([300 + (i % 3) for i in range(n_mag)], int),
        "br_accepted": True,              # left by a run that was accepted
    }
    try:
        F._warm_cache_store(wc)
        F._SB_WARM_CACHE.clear()          # force the DISK path, not the slot
        back = F._warm_cache_load()
        assert back is not None, "the disk mirror did not come back at all"
        assert back["geo_fp"] == "abc123"
        assert np.allclose(back["br_val"], wc["br_val"])
        assert np.allclose(back["br_cen"], wc["br_cen"])
        assert np.array_equal(back["br_tag"], wc["br_tag"])
        # …and the light identity read the coordinator uses agrees with it.
        meta = F._warm_cache_meta()
        assert meta is not None and meta["has_br"] is True
        assert meta["meta"] == wc["meta"] and meta["geo_fp"] == "abc123"
        assert meta["nspp_req"] == 36, (
            "the REQUESTED steps/period did not survive; the coordinator can "
            "only compare against that one — the solved count is snapped up to "
            "a divisor of the slip ring and it does not know the ring")
        # The coordinator's question, asked the way it asks it: the request is
        # 36 steps even though the parent SOLVED 54.
        from motor_ai_sim.routes.optimization import (_seed_usable_for,
                                                      _warm_seed_memo)
        _warm_seed_memo.clear()
        ok, why = _seed_usable_for(36, 120.0, 15000.0, 1.0, need_br=True)
        assert ok is True, why
        _warm_seed_memo.clear()
        ok, why = _seed_usable_for(48, 120.0, 15000.0, 1.0, need_br=True)
        assert ok is False and "steps/period" in why
        _warm_seed_memo.clear()
        ok, why = _seed_usable_for(36, 120.0, 20000.0, 1.0, need_br=True)
        assert ok is False and "rpm" in why
    finally:
        _clear_warm_cache()
        from motor_ai_sim.routes.optimization import _warm_seed_memo as _m
        _m.clear()


def test_a_cache_without_a_br_map_still_loads():
    """Backward compatibility: a mirror written before 2026-09-06 (or by a run
    with demag off) carries no Br keys, and the reader must not care."""
    _clear_warm_cache()
    rng = np.random.default_rng(3)
    wc = {"doflocs": rng.random((8, 2)).astype(np.float32), "A": rng.random(8),
          "Ued": rng.random(2), "solid": rng.random(12),
          "meta": {"nspp": 12, "npd": 1.0, "conn": "np2", "temp": 120.0,
                   "mscale": 1.0},
          "I": 60.0, "rpm": 15000.0, "gam": 0.0,
          "br_val": None, "br_cen": None, "br_tag": None}
    try:
        F._warm_cache_store(wc)
        F._SB_WARM_CACHE.clear()
        back = F._warm_cache_load()
        assert back is not None and back.get("br_val") is None
        assert F._warm_cache_meta()["has_br"] is False
    finally:
        _clear_warm_cache()


def test_the_br_map_projects_onto_a_different_mesh_per_magnet():
    """Small geometry steps mean a DIFFERENT mesh, so the map is picked up by
    nearest centroid — but only ever within the same magnet domain, or a magnet
    would inherit its neighbour's de-rating across the gap between them."""
    wc = {"br_val": np.array([0.5, 0.6, 0.9, 0.95]),
          "br_cen": np.array([[0.0, 0.0], [1.0, 0.0],      # tag 300
                              [10.0, 0.0], [11.0, 0.0]]),  # tag 301
          "br_tag": np.array([300, 300, 301, 301], int)}
    # New mesh: the magnets moved a little and each got one extra element.
    # 0.55 sits nearer the seed's 1.0 element than its 0.0 one, so it inherits
    # 0.6 — nearest CENTROID, not nearest index.
    cen = np.array([[0.05, 0.0], [0.55, 0.0], [1.05, 0.0],
                    [10.05, 0.0], [11.05, 0.0]])
    tag = np.array([300, 300, 300, 301, 301], int)
    out, n_hit = F._project_br(wc, cen, tag)
    assert n_hit == 5
    assert out.tolist() == [0.5, 0.6, 0.6, 0.9, 0.95]
    # A tag the seed never saw keeps its pristine 1.0 rather than borrowing.
    out2, n2 = F._project_br(wc, np.array([[0.0, 0.0], [0.5, 0.0]]),
                             np.array([300, 999], int))
    assert n2 == 1 and out2.tolist() == [0.5, 1.0]


# ── (d) the coordinator's serial-first rule ─────────────────────────────────
def test_serial_first_decision_covers_the_four_cases():
    from motor_ai_sim.routes.optimization import serial_first_decision as D

    # no seed, more tasks than workers -> pay the warm-up + pre-pass ONCE
    ok, why = D(40, 10, demag=True, rotor_eddy=True, seed_ok=False)
    assert ok is True and "no usable seed" in why
    # no seed, but the whole queue fits one wave -> a solo point only adds time
    ok, why = D(8, 10, demag=True, rotor_eddy=True, seed_ok=False)
    assert ok is False and "one parallel wave" in why
    ok, _ = D(10, 10, demag=True, rotor_eddy=True, seed_ok=False)
    assert ok is False, "tasks == workers is still one wave"
    # a usable seed exists -> nothing to amortise, fan out
    ok, why = D(40, 10, demag=True, rotor_eddy=True, seed_ok=True)
    assert ok is False and "already exists" in why
    ok, _ = D(8, 10, demag=True, rotor_eddy=True, seed_ok=True)
    assert ok is False
    # …and a run with no coupled-eddy demag has no one-off to pay for at all
    for dm, re_ in ((False, True), (True, False), (False, False)):
        ok, why = D(40, 10, demag=dm, rotor_eddy=re_, seed_ok=False)
        assert ok is False and "no coupled-eddy demag" in why


def test_the_optimizer_env_sets_the_flag_and_the_process_does_not():
    """The flag is a SWEEP flag.  If it ever leaked into os.environ the
    interactive Simulation run would silently start continuing other people's
    magnets, and the 2026-09-05 reproducibility fix would be gone."""
    from motor_ai_sim.routes.optimization import _EVAL_ENV
    assert _EVAL_ENV.get("SB_SEED_FROM_PREVIOUS") == "1"
    assert os.environ.get("SB_SEED_FROM_PREVIOUS") is None
    assert F._seed_from_previous() is False


def test_the_seed_gate_relaxes_current_and_gamma_only_under_the_flag():
    meta = {"nspp": 12, "npd": 1.0, "conn": "np2", "temp": 120.0, "mscale": 1.0}
    wc = {"meta": dict(meta), "I": 60.0, "rpm": 15000.0, "gam": 0.0}
    # Interactive: a far-away current or γ is refused up front, as before.
    assert F._warm_seed_accept(wc, meta, 200.0, 15000.0, 0.0)[0] is False
    assert F._warm_seed_accept(wc, meta, 60.0, 15000.0, 30.0)[0] is False
    assert F._warm_seed_accept(wc, meta, 60.0, 15000.0, 0.0)[0] is True
    os.environ["SB_SEED_FROM_PREVIOUS"] = "1"
    try:
        # Sweep mode: any current, any γ — the settle test guards the handoff.
        assert F._warm_seed_accept(wc, meta, 200.0, 15000.0, 30.0)[0] is True
        # …but NEVER a different schedule/machine or a different speed.
        assert F._warm_seed_accept(wc, meta, 60.0, 20000.0, 0.0)[0] is False
        bad = dict(meta, nspp=36)
        assert F._warm_seed_accept(wc, bad, 60.0, 15000.0, 0.0)[0] is False
        assert F._warm_seed_accept(None, meta, 60.0, 15000.0, 0.0)[0] is False
    finally:
        os.environ.pop("SB_SEED_FROM_PREVIOUS", None)


def test_the_seed_gate_refuses_a_state_from_another_symmetry():
    """2026-09-07: the Thermal tab's FULL-RING loss solve published its state and
    the next 1/2-sector sweep priced every point as seeded, then refused the
    seed in the subprocess and died at the seeded hang cap (10 of 10 timeout).
    A state carries the sector count it was solved on; a run on another
    symmetry must refuse it, and a mirror without the field (0) is still
    accepted, as before."""
    meta = {"nspp": 12, "npd": 1.0, "conn": "np2", "temp": 120.0, "mscale": 1.0}
    wc = {"meta": dict(meta), "I": 60.0, "rpm": 15000.0, "gam": 0.0, "nsect": 1}
    assert F._warm_seed_accept(wc, meta, 60.0, 15000.0, 0.0, n_sectors=2)[0] is False
    assert F._warm_seed_accept(wc, meta, 60.0, 15000.0, 0.0, n_sectors=1)[0] is True
    assert F._warm_seed_accept(wc, meta, 60.0, 15000.0, 0.0, n_sectors=-1)[0] is True
    assert F._warm_seed_accept(wc, meta, 60.0, 15000.0, 0.0)[0] is True   # caller did not say
    old = dict(wc, nsect=0)                                                 # pre-2026-09-07 mirror
    assert F._warm_seed_accept(old, meta, 60.0, 15000.0, 0.0, n_sectors=2)[0] is True
    # the coordinator's cheap gate agrees with the solver's
    from motor_ai_sim.routes import optimization as O
    O._warm_seed_state = lambda: {"meta": dict(meta), "I": 60.0, "rpm": 15000.0, "gam": 0.0,
                                  "geo_fp": "", "nspp_req": 12, "nsect": 1, "has_br": True}
    try:
        assert O._seed_usable_for(12, 120.0, 15000.0, 1.0, n_sectors=2)[0] is False
        assert O._seed_usable_for(12, 120.0, 15000.0, 1.0, n_sectors=1)[0] is True
    finally:
        import importlib; importlib.reload(O)


def test_a_simulation_state_at_another_coil_temperature_seeds_the_sweep():
    """Owner 2026-10-30: a 150 C Simulation, then a sweep sent at 120 C (no
    panel sent the field) — "sweep seeding: FIRST POINT SOLO ... cached state is
    at 150.0 C coil, this run 120.0 C", and the warm-up ran again.  On the
    current-drive eddy path the copper temperature is the winding resistance,
    not the field state: neither gate refuses it, both still refuse a real
    difference (steps, winding, magnet scale)."""
    sim = {"nspp": 12, "npd": 1.0, "conn": "np2", "temp": 150.0, "mscale": 1.0}
    run = dict(sim, temp=120.0)
    wc = {"meta": dict(sim), "I": 60.0, "rpm": 15000.0, "gam": 0.0, "nsect": 1}
    assert F._warm_seed_accept(wc, run, 60.0, 15000.0, 0.0, n_sectors=1)[0] is True
    for k, v in (("conn", "np1"), ("mscale", 0.9), ("nspp", 36)):
        assert F._warm_seed_accept(wc, dict(run, **{k: v}), 60.0, 15000.0, 0.0,
                                   n_sectors=1)[0] is False, k
    from motor_ai_sim.routes import optimization as O
    O._warm_seed_state = lambda: {"meta": dict(sim), "I": 60.0, "rpm": 15000.0,
                                  "gam": 0.0, "geo_fp": "", "nspp_req": 12,
                                  "nsect": 1, "has_br": True}
    try:
        assert O._seed_usable_for(12, 120.0, 15000.0, 1.0, n_sectors=1) == (True, "")
        assert O._seed_usable_for(24, 150.0, 15000.0, 1.0, n_sectors=1)[0] is False
    finally:
        import importlib; importlib.reload(O)


def test_a_sweep_runs_at_the_simulation_tabs_coil_temperature(monkeypatch):
    """No sweep / optimizer panel sends coil_temp_c: an unset request takes the
    Simulation tab's saved value, an explicit one is kept, and only a config
    without one falls back to 120 C."""
    from motor_ai_sim.routes import optimization as O
    monkeypatch.setattr(O, "get_config",
                        lambda: {"simulation": {"coil_temp_c": 150.0}})
    assert O.ScanRequest().coil_temp_c is None
    assert O.OptRequest().coil_temp_c is None
    assert O.RefineRequest().coil_temp_c is None
    assert O._sim_coil_temp_c(None) == 150.0
    assert O._sim_coil_temp_c(90.0) == 90.0
    monkeypatch.setattr(O, "get_config", lambda: {"simulation": {}})
    assert O._sim_coil_temp_c(None) == 120.0


def test_the_library_key_does_not_name_the_coil_temperature():
    """A state stored by a 120 C sweep point and one by a 150 C Simulation are
    the same machine discretisation for the warm library."""
    from motor_ai_sim.simulation import warm_library as W
    a = {"nspp": 12, "npd": 1.0, "conn": "np2", "temp": 120.0, "mscale": 1.0}
    b = dict(a, temp=150.0)
    k = lambda m: W.machine_key("g", "m", F._seed_field_identity(m), 1)
    assert k(a) == k(b)
    assert k(a) != k(dict(a, conn="np1"))


def test_the_warm_cache_gate_is_per_call_as_well_as_per_process():
    """The Thermal route disables the seed for ITS solve without touching the
    process-wide env var another request's transient may be relying on."""
    assert F._warm_cache_disabled() is False
    tok = F._NO_WARM_CACHE_CTX.set(True)
    try:
        assert F._warm_cache_disabled() is True
    finally:
        F._NO_WARM_CACHE_CTX.reset(tok)
    assert F._warm_cache_disabled() is False


# ── (b)+(c) the real solves ─────────────────────────────────────────────────
pytestmark_slow = pytest.mark.slow


def _run() -> Dict[str, Any]:
    set_request_materials(OVERRIDE)
    # the carried magnet is what these legs measure, so they name it
    tok = F._UNDAMAGED_MAGNET_CTX.set(False)
    try:
        # the warm seed is the MARCH's (TDM solves the orbit and ignores it)
        return fem_transient_sliding_band(geo_override=dict(GEO_30MM), rpm=RPM,
                                          connection=CONNECTION, eddy_method="march",
                                          **CASE)
    finally:
        F._UNDAMAGED_MAGNET_CTX.reset(tok)
        set_request_materials(None)


@pytest.fixture(scope="module")
def legs() -> Dict[str, Dict[str, Any]]:
    """Three real transients of the pinned eddy+demag case, in order.

    cold      — nothing cached: full warm-up march + full demag pre-pass.
                This is the run that PUBLISHES the state (the "once").
    seeded    — SB_SEED_FROM_PREVIOUS=1: continues the cold run's eddy field
                AND its Br map, so the pre-pass period is skipped.
    flag_off  — the interactive path with a cache sitting right there: it may
                seed the eddy history (it always could) but never the magnet,
                so it still runs the whole pre-pass.
    """
    out: Dict[str, Dict[str, Any]] = {}
    _clear_warm_cache()
    t0 = time.monotonic(); out["cold"] = _run()
    out["cold"]["_secs"] = time.monotonic() - t0
    # Snapshot what the cold run PUBLISHED before anything else touches the
    # slot — the assertions below run after all three legs, by which time the
    # cache holds the last leg's state (and then none at all).
    _pub = F._SB_WARM_CACHE.get("last")
    assert _pub is not None, (
        "the cold run published no warm-cache state, so nothing below is a "
        "seeded run")
    out["_published"] = {"br_val": (None if _pub.get("br_val") is None
                                    else np.asarray(_pub["br_val"]).copy()),
                         "geo_fp": _pub.get("geo_fp")}
    os.environ["SB_SEED_FROM_PREVIOUS"] = "1"
    try:
        t0 = time.monotonic(); out["seeded"] = _run()
        out["seeded"]["_secs"] = time.monotonic() - t0
    finally:
        os.environ.pop("SB_SEED_FROM_PREVIOUS", None)
    t0 = time.monotonic(); out["flag_off"] = _run()
    out["flag_off"]["_secs"] = time.monotonic() - t0
    _clear_warm_cache()
    print("\n--- warm seed, measured on this machine ---")
    for _n in ("cold", "seeded", "flag_off"):
        _d = out[_n]
        print("  %-9s T_avg %.6g Nm | Br kept %.3f %% | discarded frames %d "
              "(pre-pass %d) | %.1f s"
              % (_n, _t(_d), _br(_d), int(_d["eddy_warmup_frames"]),
                 int(_d["demag_prepass_frames"]), _d["_secs"]))
    return out


def _t(d):
    return float(d["T_avg_Nm"])


def _br(d):
    return float((d.get("demag_summary") or {})["br_kept_vol_pct"])


@pytestmark_slow
def test_the_cold_run_publishes_a_br_map(legs):
    """Without a published magnet there is nothing for a sweep to continue —
    and the publish must happen on the INTERACTIVE path too (this leg is one)."""
    assert legs["cold"]["demag_seeded"] is False
    wc = legs["_published"]
    assert wc.get("br_val") is not None, "no Br map beside the eddy state"
    assert wc.get("geo_fp"), "the published state does not say which design"
    assert np.min(wc["br_val"]) < 0.999, (
        "the published magnet is pristine — this case ratchets nothing and "
        "guards nothing")


@pytestmark_slow
def test_the_seeded_eval_is_the_same_machine_for_fewer_frames(legs):
    """The point of the whole change: same answer, less work."""
    cold, seed = legs["cold"], legs["seeded"]
    assert seed["demag_seeded"] is True and seed["warm_seeded"] is True
    assert (seed.get("demag_seed_from") or {}).get("same_geometry") is True
    t0, t1 = _t(cold), _t(seed)
    assert abs(t1 - t0) <= RTOL_T * abs(t0), (
        f"T_avg moved {100.0 * (t1 - t0) / t0:+.3f} % between the cold run and "
        f"the seeded one ({t0:.6g} -> {t1:.6g} N·m)")
    b0, b1 = _br(cold), _br(seed)
    assert abs(b1 - b0) <= ATOL_BR_PP, (
        f"Br kept moved {b1 - b0:+.3f} pp ({b0:.3f} -> {b1:.3f} %)")
    # …and it got there on fewer SOLVED frames — the whole point.  The pre-pass
    # period is gone entirely; the warm-up march is whatever the settle test
    # still asks for.
    assert int(seed["demag_prepass_frames"]) == 0, (
        "the seeded run re-ran the demag pre-pass the parent already paid for")
    n0 = int(cold["eddy_warmup_frames"]); n1 = int(seed["eddy_warmup_frames"])
    assert n1 < n0, (
        f"the seeded run solved {n1} discarded frame(s) against the cold run's "
        f"{n0} — no work was saved")


@pytestmark_slow
def test_interactive_continues_the_same_machine_magnet(legs):
    """Owner 2026-10-31: the interactive path, with a state of the same
    machine sitting beside the config, CARRIES that state's magnet (the Br
    ratchet map, an irreversible fraction) and verifies it with one checking
    pre-pass period instead of running the whole pre-pass again.

    The state it may carry is one with a pre-pass of its own: the warm library
    keeps the cold leg's (the production setting, SB_WARM_LIB=1).  With the
    library off, the only state left is the legacy slot, which the SWEEP leg
    published last: a sweep lineage's magnet has no pre-pass of its own (the
    library never marks one reproducible either), and it is never carried —
    the interactive run re-runs the whole pre-pass.  The legacy slot's own
    carry is pinned by the carried-magnet cases below."""
    from motor_ai_sim.simulation import warm_library as _W
    d = legs["flag_off"]
    if not _W.enabled():
        assert d["demag_seeded"] is False, (
            "a sweep lineage's magnet was carried into an interactive run")
        assert d.get("demag_seed_from") is None
        nrep = len(d.get("T_em_Nm") or [])
        nper = int((d.get("demag_settle") or {}).get("prepass_periods") or 0)
        assert nper >= 1 and int(d["demag_prepass_frames"]) == nper * nrep > 0
        t0, t1 = _t(legs["cold"]), _t(d)
        assert abs(t1 - t0) <= 3e-3 * abs(t0), (
            f"two interactive runs disagree by {100.0 * (t1 - t0) / t0:+.3f} %")
        return
    assert d["demag_seeded"] is True, (
        "an interactive run of the same machine re-ran the whole pre-pass "
        "instead of carrying the stored magnet")
    src = d.get("demag_seed_from") or {}
    assert src.get("source") in ("last_run", "library")
    assert src.get("same_geometry") is True
    nrep = len(d.get("T_em_Nm") or [])
    # whole periods, and fewer than the cold run's full pre-pass
    nper = int((d.get("demag_settle") or {}).get("prepass_periods") or 0)
    assert nper >= 1 and int(d["demag_prepass_frames"]) == nper * nrep > 0, (
        "the checking pre-pass is not a whole number of electrical periods")
    assert int(d["demag_prepass_frames"]) < int(legs["cold"]["demag_prepass_frames"])
    # It agrees with the cold leg to the same tolerance test_demag_reproducible
    # pins.
    t0, t1 = _t(legs["cold"]), _t(d)
    assert abs(t1 - t0) <= 3e-3 * abs(t0), (
        f"two interactive runs disagree by {100.0 * (t1 - t0) / t0:+.3f} %")


# ── (d2) the carried magnet: continued at its own point, never from a hotter one ─
# The stored map holds the irreversible de-rating alone.  A run that names the
# stored magnet continues it at the same point and into a hotter one; since
# 2026-11-04 (`_br_carry_hot_refusal`) a map ratcheted on a hotter magnet is
# NOT given to a colder run, whose loss is then its own.
def _run_at(t_mag: float, undamaged: bool = False) -> Dict[str, Any]:
    set_request_materials(OVERRIDE)
    tok = F._UNDAMAGED_MAGNET_CTX.set(undamaged)
    try:
        return fem_transient_sliding_band(
            geo_override=dict(GEO_30MM), rpm=RPM, connection=CONNECTION,
            eddy_method="march", **dict(CASE, magnet_temp_c=float(t_mag)))
    finally:
        F._UNDAMAGED_MAGNET_CTX.reset(tok)
        set_request_materials(None)


@pytest.fixture(scope="module")
def hot_cold() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    _clear_warm_cache()
    out["hot"] = _run_at(130.0)            # publishes its magnet
    out["hot_again"] = _run_at(130.0)      # the same point: continues it
    out["cold_after"] = _run_at(67.0)      # a hotter parent: refused
    _clear_warm_cache()
    out["cold_fresh"] = _run_at(67.0)      # nothing to continue
    out["hot_after"] = _run_at(130.0)      # a colder parent: continued
    _clear_warm_cache()
    print("\n--- the stored magnet, measured on this machine ---")
    for _n, _d in out.items():
        print("  %-12s T_avg %.6g Nm | Br kept %.4f %% | seeded %s | pre-pass %d"
              % (_n, _t(_d), _br(_d), _d.get("demag_seeded"),
                 int(_d["demag_prepass_frames"])))
    return out


@pytestmark_slow
def test_the_same_point_again_continues_the_stored_magnet(hot_cold):
    h, a = hot_cold["hot"], hot_cold["hot_again"]
    assert h["demag_seeded"] is False and a["demag_seeded"] is True
    src = a.get("demag_seed_from") or {}
    assert src.get("same_geometry") is True and src.get("same_operating_point") is True
    assert _br(a) == pytest.approx(_br(h), abs=0.05)
    assert _t(a) == pytest.approx(_t(h), rel=3e-3)
    # checked by a pre-pass of its own, shorter than the full one
    assert 0 < int(a["demag_prepass_frames"]) < int(h["demag_prepass_frames"])


@pytestmark_slow
def test_a_colder_run_does_not_take_the_magnet_of_a_hotter_one(hot_cold):
    h, c, f = hot_cold["hot"], hot_cold["cold_after"], hot_cold["cold_fresh"]
    assert c["demag_seeded"] is False and c.get("demag_seed_from") is None
    # the eddy history is still used: the rule is about the magnet alone
    assert c["warm_seeded"] is True
    assert _br(c) == pytest.approx(_br(f), abs=0.05)
    assert _t(c) == pytest.approx(_t(f), rel=3e-3)
    # the case can tell: the hot magnet lost more than the cold one
    assert _br(h) < _br(f) - 0.1


@pytestmark_slow
def test_a_hotter_run_continues_the_magnet_of_a_colder_one(hot_cold):
    h, a = hot_cold["hot"], hot_cold["hot_after"]
    assert a["demag_seeded"] is True
    assert (a.get("demag_seed_from") or {}).get("same_geometry") is True
    # it goes on de-rating from there and ends where the hot point ends
    assert _br(a) == pytest.approx(_br(h), abs=0.05)
    assert _t(a) == pytest.approx(_t(h), rel=3e-3)


@pytestmark_slow
def test_the_route_answers_which_magnet_the_run_started_from(monkeypatch):
    """The EM route, unstubbed: the default start, then the same request naming
    the stored magnet."""
    from motor_ai_sim.routes import simulation as sim
    monkeypatch.setenv("SB_WARM_LIB", "1")
    from motor_ai_sim.simulation import warm_library as _W
    ask = dict(n_steps_per_period=12, n_periods=1.0, gamma_deg=0.0, I_phase_rms=60.0,
               rpm=RPM, connection=CONNECTION, daxis_deg=60.0, mesh_size_mm=1.4,
               min_size_mm=0.35, gap_layers=1.0, n_sectors=2, structured_gap=True,
               iron_template=True, geo_mesh=True, coil_temp_c=120.0,
               magnet_temp_c=130.0, eddy=True, rotor_eddy=True, demag=True,
               ledger=False, geo=json.dumps(dict(GEO_30MM)))
    sim.clear_simulation_caches(reason="stored magnet")
    _clear_warm_cache(); _W.clear()
    set_request_materials(OVERRIDE)
    try:
        first = sim.get_fem_transient(**ask)["summary"]
        again = sim.get_fem_transient(**ask, demag_start="stored")["summary"]
        default = sim.get_fem_transient(**ask)["summary"]
    finally:
        set_request_materials(None)
        _clear_warm_cache(); _W.clear()
        sim.clear_simulation_caches(reason="stored magnet done")
    for _n, _s in (("first", first), ("stored", again), ("default", default)):
        print("  %-8s %s | seeded %s | T_avg %s Nm | Br loss %s %%" % (
            _n, _s.get("demag_start"), _s.get("demag_seeded"), _s.get("T_em_avg_Nm"),
            (_s.get("demag") or {}).get("loss_pct")))
    assert [s["demag_start"] for s in (first, again, default)] == [
        "undamaged", "stored", "undamaged"]
    assert (again.get("demag_seed_from") or {}).get("same_geometry") is True
    assert again["T_em_avg_Nm"] == pytest.approx(first["T_em_avg_Nm"], rel=3e-3)
    assert again["demag"]["loss_pct"] == pytest.approx(first["demag"]["loss_pct"], abs=0.05)


# ── (d3) from an undamaged magnet, the default start: cold -> hot -> cold ────
@pytest.fixture(scope="module", params=["seed", "library"])
def cold_hot(request) -> Dict[str, Dict[str, Any]]:
    """A cold point, then a hot one at the same current in one process, the hot
    one alone, and a cold one after it, over each carrier: the process seed and
    the warm library."""
    from motor_ai_sim.simulation import warm_library as _W
    before = os.environ.get("SB_WARM_LIB")
    os.environ["SB_WARM_LIB"] = "1" if request.param == "library" else "0"
    out: Dict[str, Dict[str, Any]] = {}
    try:
        _clear_warm_cache(); _W.clear()
        out["cold"] = _run_at(67.0, undamaged=True)
        out["hot_after"] = _run_at(130.0, undamaged=True)
        _clear_warm_cache(); _W.clear()
        out["hot_alone"] = _run_at(130.0, undamaged=True)
        # only the hot point's state is there to be taken
        out["cold_after"] = _run_at(67.0, undamaged=True)
    finally:
        _clear_warm_cache(); _W.clear()
        if before is None:
            os.environ.pop("SB_WARM_LIB", None)
        else:
            os.environ["SB_WARM_LIB"] = before
    return out


@pytestmark_slow
def test_a_hot_point_after_a_cold_one_is_the_hot_point_alone(cold_hot):
    c, a, h = cold_hot["cold"], cold_hot["hot_after"], cold_hot["hot_alone"]
    for d in (c, a, h):
        assert d["demag_seeded"] is False and d.get("demag_seed_from") is None
    # the eddy history is still used: the guard is on the magnet alone
    assert a["warm_seeded"] is True
    assert _br(a) == pytest.approx(_br(h), abs=0.05)
    assert _t(a) == pytest.approx(_t(h), rel=3e-3)
    # the case can tell: the cold point's magnet is not the hot one's
    assert _br(c) > _br(h) + 0.1


@pytestmark_slow
def test_a_cold_point_after_a_hot_one_is_the_cold_point_alone(cold_hot):
    # the cold-start pass of a coupled run is solved right after the hot ones
    c, a, h = cold_hot["cold"], cold_hot["cold_after"], cold_hot["hot_alone"]
    assert a["demag_seeded"] is False and a.get("demag_seed_from") is None
    assert a["warm_seeded"] is True
    assert _br(a) == pytest.approx(_br(c), abs=0.05)
    assert _t(a) == pytest.approx(_t(c), rel=3e-3)
    assert _br(a) > _br(h) + 0.1


def test_an_undamaged_magnet_is_the_default_of_every_caller():
    import contextvars
    assert contextvars.Context().run(F._UNDAMAGED_MAGNET_CTX.get) is True


# ── (e) the warm LIBRARY: many settled states, interactive reuse ────────────
# Owner, 2026-10-30: "we set 40 frames and it is already 280 steps — why is the
# warm-up not kept?  It could have been taken from the sweep or from earlier
# runs."  The library (simulation/warm_library.py) keeps one settled state per
# (machine discretisation, operating point); an interactive run picks the best
# one of its OWN geometry + mesh.  These are the unit checks; the real solves
# that pin "seeded == cold" are in tests/test_demag_reproducible.py.
from motor_ai_sim.simulation import warm_library as W


@pytest.fixture()
def lib_on(monkeypatch):
    monkeypatch.setenv("SB_WARM_LIB", "1")
    W.clear()
    yield
    W.clear()


def _state(rng, I, gam, rpm=15000.0, br=True):
    wc = {"doflocs": rng.random((30, 2)).astype(np.float32), "A": rng.random(30),
          "A2": rng.random(30), "Ued": rng.random(4), "solid": rng.random(12),
          "solid_grp": {"mag": rng.random(12)},
          "meta": {"nspp": 12, "npd": 1.0, "conn": "np2", "temp": 120.0,
                   "mscale": 1.0, "ts": "bdf2"},
          "I": float(I), "rpm": float(rpm), "gam": float(gam), "geo_fp": "g1",
          "nspp_req": 12, "nsect": 2, "br_val": None, "br_cen": None, "br_tag": None}
    if br:
        wc.update(br_val=np.clip(rng.random(9), 0.0, 1.0), br_cen=rng.random((9, 2)),
                  br_tag=np.full(9, 300, int))
    return wc


def test_library_is_off_unless_switched_on(monkeypatch):
    """Default OFF like every FEM speed-up switch: the suite's cold runs clear
    the legacy slot only, and must not be seeded by a library behind it."""
    monkeypatch.delenv("SB_WARM_LIB", raising=False)
    assert W.enabled() is False
    assert W.candidates("anything") == []


def test_library_round_trip_and_pick(lib_on):
    rng = np.random.default_rng(11)
    key = W.machine_key("g1", "mesh1", {"nspp": 12}, 2)
    op60 = W.op_digest({"I": 60.0, "gam": 0.0, "rpm": 15000.0})
    op80 = W.op_digest({"I": 80.0, "gam": 20.0, "rpm": 15000.0})
    s60, s80 = _state(rng, 60.0, 0.0), _state(rng, 80.0, 20.0)
    W.store(s60, key=key, op=op60, origin="interactive", br_repro_op=op60,
            extra_meta={"br_accepted": True},
            demag_history={"prepass_periods": 7,
                           "last_torque": {"T_mean": 1.0, "ripple_pct": 2.0}})
    W.store(s80, key=key, op=op80, origin="sweep", br_repro_op="")
    # another machine's state is never a candidate of this one
    W.store(_state(rng, 60.0, 0.0), key=W.machine_key("g2", "mesh2", {"nspp": 12}, 2),
            op=op60, origin="interactive")
    cands = W.candidates(key)
    assert len(cands) == 2
    # SAME operating point, reproducible Br -> that one, Br and all
    m = W.pick(cands, I=60.0, gam=0.0, rpm=15000.0, op=op60, want_br=True)
    assert m["op"] == op60 and m["br_repro_op"] == op60
    wc = W.load(m)
    assert np.allclose(wc["A"], s60["A"]) and np.allclose(wc["A2"], s60["A2"])
    assert np.allclose(wc["br_val"], s60["br_val"])
    assert wc["demag_history"]["prepass_periods"] == 7
    assert wc["meta"] == s60["meta"] and wc["nsect"] == 2
    assert np.allclose(wc["solid_grp"]["mag"], s60["solid_grp"]["mag"])
    # another operating point -> the NEAREST state, for its eddy history only
    op78 = W.op_digest({"I": 78.0, "gam": 18.0, "rpm": 15000.0})
    m = W.pick(cands, I=78.0, gam=18.0, rpm=15000.0, op=op78, want_br=True)
    assert m["op"] == op80
    # a sweep lineage's map is never offered as THIS point's magnet
    assert m.get("br_repro_op") != op78
    # outside the 5 % speed band: nothing
    assert W.pick(cands, I=60.0, gam=0.0, rpm=17000.0, op=op60, want_br=True) is None


def test_op_digest_survives_a_json_round_trip():
    a = W.op_digest({"I": 0.1 + 0.2, "gam": 12.5, "rpm": 15000.0})
    b = W.op_digest({"I": float(json.loads(json.dumps(0.1 + 0.2))), "gam": 12.5,
                     "rpm": 15000.0})
    assert a == b
    assert a != W.op_digest({"I": 0.3001, "gam": 12.5, "rpm": 15000.0})


def test_sweep_lineage_never_replaces_a_reproducible_map(lib_on):
    rng = np.random.default_rng(5)
    key = W.machine_key("g1", "mesh1", {"nspp": 12}, 2)
    op = W.op_digest({"I": 60.0, "gam": 0.0, "rpm": 15000.0})
    good = _state(rng, 60.0, 0.0)
    W.store(good, key=key, op=op, origin="interactive", br_repro_op=op,
            extra_meta={"br_accepted": True},
            demag_history={"prepass_periods": 7,
                           "last_torque": {"T_mean": 1.0, "ripple_pct": 2.0}})
    W.store(_state(rng, 60.0, 0.0), key=key, op=op, origin="sweep", br_repro_op="")
    (m,) = W.candidates(key)
    assert m["br_repro_op"] == op and m["origin"] == "interactive"
    assert np.allclose(W.load(m)["br_val"], good["br_val"])


def test_library_trims_to_its_budget_sweep_entries_first(lib_on, monkeypatch):
    rng = np.random.default_rng(9)
    key = W.machine_key("g1", "mesh1", {"nspp": 12}, 2)
    big = lambda I: dict(_state(rng, I, 0.0), A=rng.random(60000))   # ~0.5 MB
    W.store(big(1.0), key=key, op="i1", origin="interactive")
    one = W.candidates(key)[0]["_bytes"]
    monkeypatch.setenv("SB_WARM_LIB_MB", "%.6f" % (4.5 * one / 1024 / 1024))
    for i in range(6):
        W.store(big(10.0 + i), key=key, op="s%d" % i, origin="sweep")
    left = W.candidates(key)
    # sweep entries were held to half the budget, the interactive one stayed
    assert any(m["op"] == "i1" for m in left)
    assert sum(1 for m in left if m["origin"] == "sweep") <= 2
    assert sum(m["_bytes"] for m in left) <= 4.5 * one


def test_relax_op_drops_current_and_gamma_but_nothing_else():
    """The library's gate: any current / γ of the SAME machine — the settle
    test decides — but never another speed, schedule or symmetry."""
    meta = {"nspp": 12, "npd": 1.0, "conn": "np2", "temp": 120.0, "mscale": 1.0}
    wc = {"meta": dict(meta), "I": 60.0, "rpm": 15000.0, "gam": 0.0, "nsect": 2}
    A = F._warm_seed_accept
    assert A(wc, meta, 200.0, 15000.0, 40.0, n_sectors=2)[0] is False
    assert A(wc, meta, 200.0, 15000.0, 40.0, n_sectors=2, relax_op=True)[0] is True
    assert A(wc, meta, 60.0, 20000.0, 0.0, n_sectors=2, relax_op=True)[0] is False
    assert A(wc, dict(meta, nspp=36), 60.0, 15000.0, 0.0, relax_op=True)[0] is False
    assert A(wc, meta, 60.0, 15000.0, 0.0, n_sectors=4, relax_op=True)[0] is False
