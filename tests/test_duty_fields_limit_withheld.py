"""A limit search never files its maps over the duty's own (2026-12-21).

A coupled run with ``solve_to`` "limits" / "continuous" withholds the duty's
result rows (``run_recording.LIMIT_SEARCH_WITHHELD``; 2026-11-30: 190.33 A filed
over a 145.2 A duty).  ``duty_fields.save_active`` checked only ``suppressed()``,
so the same search filed its limit-point em / thermal / rotor-stress / modes maps
and warm state over the duty's own.  Under test: inside the withheld window no
map and no warm state is filed; outside it, filing is as before.
"""
from __future__ import annotations

import numpy as np
import pytest

from motor_ai_sim import duty_fields as df
from motor_ai_sim import run_recording as rr

DIE, CFG, DUTY = "LIMITDIE 40", "L40", "rated"


def _em():
    p = np.array([[0.0, 1.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0]])
    t = np.array([[0, 1], [1, 3], [2, 2]])
    return {"field": {"P_mm": p, "T": t, "Bx": np.array([0.5, 0.5]), "By": np.array([0.0, 0.0])},
            "scalars": {"rpm": 3000.0}, "meta": {"computed_at": "2026-12-21T13:00:00"}}


@pytest.fixture()
def dies(tmp_path, monkeypatch):
    from motor_ai_sim.routes import family as fam
    root = tmp_path / "dies"
    (root / DIE).mkdir(parents=True)
    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(df, "active_context", lambda: (DIE, CFG, DUTY))
    return root


def test_inside_a_limit_search_no_map_is_filed(dies):
    tok = rr.suppress_kinds(rr.LIMIT_SEARCH_WITHHELD)
    try:
        for kind in ("em", "thermal", "rotor_stress", "modes"):
            assert df._withheld(kind), kind
        assert df.save_active("em", _em()) is None
    finally:
        rr.restore_kinds(tok)
    assert df.load(DIE, CFG, DUTY, "em") is None
    # outside the window: filed as before
    assert not df._withheld("em")
    assert df.save_active("em", _em())
    assert df.load(DIE, CFG, DUTY, "em") is not None


def test_inside_a_limit_search_no_warm_state_is_filed(dies, monkeypatch):
    from motor_ai_sim.simulation import warm_library as wl
    calls = []
    monkeypatch.setattr(wl, "store_at", lambda path, wc, **kw: calls.append(path) or path)
    pub = {"wc": object(), "key": "k", "op": {}, "origin": "test"}
    tok = rr.suppress_kinds(rr.LIMIT_SEARCH_WITHHELD)
    try:
        assert df.save_warm_active(pub) is None
    finally:
        rr.restore_kinds(tok)
    assert calls == []
    assert df.save_warm_active(pub)
    assert len(calls) == 1
