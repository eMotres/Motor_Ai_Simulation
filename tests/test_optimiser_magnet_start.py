"""An optimiser candidate always starts from an UNDAMAGED magnet.

Every candidate is evaluated in its own process, so the only state of another
candidate it can see is the disk mirror ``.warm_cache.npz``.  The mirror does not
name the winding, the run does, and the seed check refuses it.  Keep it so: a
mirror that is accepted hands one candidate the Br loss of its neighbour, and the
ranking of the designs moves with the order they were computed in.
"""
from __future__ import annotations

import numpy as np
import pytest

from motor_ai_sim.simulation import fem_solver_2d as F

from tests.test_warm_seed import _br, _clear_warm_cache, _run, _t

META = {"nspp": 12, "npd": 1.0, "conn": "np2", "temp": 120.0, "mscale": 1.0,
        "wind": "0123456789abcdef"}


def _state() -> dict:
    return {"doflocs": np.zeros((4, 2)), "A": np.zeros(4), "Ued": np.zeros(1),
            "solid": np.zeros(1), "meta": dict(META), "I": 60.0, "rpm": 15000.0,
            "gam": 0.0, "nsect": 1, "br_val": np.array([0.7, 1.0]),
            "br_cen": np.zeros((2, 2)), "br_tag": np.array([200, 200]),
            "br_accepted": True}


def _accept(wc):
    return F._warm_seed_accept(wc, dict(META), 60.0, 15000.0, 0.0, n_sectors=1)


def test_the_state_of_another_candidate_is_refused(monkeypatch):
    monkeypatch.setenv("SB_SEED_FROM_PREVIOUS", "1")
    _clear_warm_cache()
    try:
        F._warm_cache_store(_state())
        F._SB_WARM_CACHE.clear()                 # the next candidate's process
        wc = F._warm_cache_load()
        assert wc is not None and wc["br_val"].min() == pytest.approx(0.7)
        ok, why = _accept(wc)
        assert ok is False and "winding" in why
        # the winding is all that keeps this state out: with it the check says yes
        wc["meta"]["wind"] = META["wind"]
        assert _accept(wc)[0] is True
    finally:
        _clear_warm_cache()


@pytest.mark.slow
def test_a_candidate_after_a_damaged_one_computes_its_own_loss(monkeypatch):
    """Two real solves: the first leaves a damaged magnet on disk, the second is
    the next candidate.  It runs its own pre-pass and gives the cold numbers."""
    monkeypatch.delenv("SB_SEED_FROM_PREVIOUS", raising=False)
    _clear_warm_cache()
    try:
        first = _run()
        F._SB_WARM_CACHE.clear()
        left = F._warm_cache_load()
        assert left is not None and np.min(left["br_val"]) < 0.999
        F._SB_WARM_CACHE.clear()
        monkeypatch.setenv("SB_SEED_FROM_PREVIOUS", "1")
        second = _run()
    finally:
        _clear_warm_cache()
    assert second["demag_seeded"] is False and not second.get("demag_seed_from")
    assert int(second["demag_prepass_frames"]) == int(first["demag_prepass_frames"]) > 0
    assert _t(second) == pytest.approx(_t(first), rel=1e-9)
    assert _br(second) == pytest.approx(_br(first), abs=1e-9)
