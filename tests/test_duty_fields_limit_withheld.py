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


# ── a limit DUTY files its limit-point maps; a limit search on a steady duty does not ──

_LIMIT_ROW = {"solve_to": "limits", "mode": "limited", "coil_temp_c": 180.0}
_STEADY_ROW = {"solve_to": "steady", "coil_temp_c": 128.5}


def _rows(monkeypatch, rows):
    from motor_ai_sim import duty_results as dr
    monkeypatch.setattr(dr, "get", lambda die, cfg: {DUTY: rows} if (die, cfg) == (DIE, CFG) else {})


@pytest.mark.parametrize("rows, limit", [
    ({"coupled": _LIMIT_ROW, "coupled_limit": _LIMIT_ROW}, True),   # the limit answer mirrored as the duty's own
    ({"coupled_limit": _LIMIT_ROW, "em_run": {"I": 1}}, True),      # only a limit answer
    ({}, True),                                                     # nothing yet: its first answer is the limit
    ({"coupled": _STEADY_ROW, "coupled_limit": _LIMIT_ROW}, False), # a steady point answer of its own
    ({"em_run": {"I": 1}}, False),                                  # a steady EM answer, never a limit one
    ({"thermal": {"state": "steady"}}, False),
])
def test_which_duty_is_a_limit_duty(dies, monkeypatch, rows, limit):
    _rows(monkeypatch, rows)
    assert df.active_duty_is_limit() is limit


def _coupled_run(monkeypatch, body):
    """``POST /api/coupled/run`` with the loop replaced by one map save: what was filed?"""
    from motor_ai_sim.routes import coupled as cp
    filed = {}
    monkeypatch.setattr(cp, "_with_mesh_preset", lambda b: (b, None))
    monkeypatch.setattr(cp, "_with_eddy_steps", lambda b: b)
    monkeypatch.setattr(cp, "_run", lambda b, a=None: filed.update(
        em=df.save_active("em", _em()), maps_own=rr.limit_maps_own()) or {})
    cp.run.__wrapped__(dict(body), None)
    assert not rr.limit_maps_own() and not rr.kind_suppressed("em_run")   # nothing leaks past the run
    return filed


def test_limit_search_on_a_limit_duty_files_its_maps(dies, monkeypatch):
    _rows(monkeypatch, {"coupled": _LIMIT_ROW, "coupled_limit": _LIMIT_ROW})
    filed = _coupled_run(monkeypatch, {"solve_to": "limits"})
    assert filed["maps_own"] and filed["em"]
    assert df.load(DIE, CFG, DUTY, "em") is not None
    tok = rr.suppress_kinds(rr.LIMIT_SEARCH_WITHHELD)    # the rows stay withheld either way
    try:
        assert rr.kind_suppressed("em_run")
    finally:
        rr.restore_kinds(tok)


def test_limit_search_on_a_steady_duty_still_withholds_its_maps(dies, monkeypatch):
    _rows(monkeypatch, {"coupled": _STEADY_ROW, "em_run": {"I": 1}})
    filed = _coupled_run(monkeypatch, {"solve_to": "continuous"})
    assert not filed["maps_own"] and filed["em"] is None
    assert df.load(DIE, CFG, DUTY, "em") is None


def test_steady_run_on_a_limit_duty_files_as_before(dies, monkeypatch):
    _rows(monkeypatch, {"coupled": _LIMIT_ROW})
    filed = _coupled_run(monkeypatch, {"solve_to": "steady"})
    assert not filed["maps_own"] and filed["em"]
