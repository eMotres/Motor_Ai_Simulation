"""A coupled LIMIT SEARCH files its own answer and nothing else under the duty's point (2026-11-30, CIANO42 L30: 190.33 A filed over a 145.2 A duty)."""
from __future__ import annotations

from motor_ai_sim import duty_results as dr

DIE, CFG = "Generic Die 1", "L50"


# ── a limit search never re-files the duty's own thermal / em_run / rotor_stress / modes / critical_speeds ──

def test_a_limit_search_withholds_the_kinds_it_would_refile_and_files_its_own():
    from motor_ai_sim import run_recording as rr
    tok = rr.suppress_kinds(rr.LIMIT_SEARCH_WITHHELD)
    try:
        for kind in rr.LIMIT_SEARCH_WITHHELD:
            assert dr.record(DIE, CFG, "rated", kind, {"x": 1}) is False                    # withheld during the search
        assert rr.kind_suppressed("coupled_limit") is False and rr.kind_suppressed("coupled") is False
    finally:
        rr.restore_kinds(tok)
    assert rr.kind_suppressed("thermal") is False                                           # and filed again after it
    tok = rr.suppress_kinds({"thermal"})
    rr.restore_kinds(tok)
    assert not rr.kind_suppressed("thermal")


def test_the_coupled_wrapper_withholds_for_a_limit_search_only():
    import re
    src = open("src/motor_ai_sim/routes/coupled.py", "rb").read().decode("utf-8")
    assert re.search(r'_solve_to\(body\) in \("limits", "continuous"\):\r?\n\s+tok_kinds = _rr\.suppress_kinds\(_rr\.LIMIT_SEARCH_WITHHELD\)', src)
    assert "_rr.restore_kinds(tok_kinds)" in src
