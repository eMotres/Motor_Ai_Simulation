"""Mission stage 1 in a process pool: same rows in the same order as the sequential loop, bounded workers, stop, a failing candidate."""
from __future__ import annotations

import os

import pytest

from motor_ai_sim import propeller_mission as pm

KEYS = ("id", "name", "source")


def _cands(n):
    return [{"id": "c%d" % i, "name": "cand %d" % i, "source": "catalogue", "rows": [i]} for i in range(n)]


def _fake(c, bank, ms, cfg, turns_override=None):
    if c["id"] == "c3":
        raise ValueError("boom")
    return {"id": c["id"], "name": c["name"], "source": c["source"], "passed": True, "objectives": {"x": c["rows"][0] * 2.0}}


def _run(monkeypatch, workers, cands, stop=None, fake=_fake):
    monkeypatch.setenv(pm.ENV_WORKERS, str(workers))
    monkeypatch.setattr(pm, "evaluate_candidate", fake)
    return list(pm._stage1(cands, None, {"cancel": stop}, {"candidates": {"rpm_step": 100}}, None, KEYS, stop))


def test_parallel_equals_sequential_and_keeps_the_order(monkeypatch):
    seq = _run(monkeypatch, 1, _cands(12))
    par = _run(monkeypatch, 3, _cands(12))
    assert [r["id"] for r, _ in par] == ["c%d" % i for i in range(12)]
    assert [r for r, _ in par] == [r for r, _ in seq]
    assert [c["rows"] for _, c in par] == [c["rows"] for _, c in seq]                 # the candidate comes back with its curve


def test_a_failing_candidate_is_reported_not_fatal(monkeypatch):
    for w in (1, 3):
        rows = _run(monkeypatch, w, _cands(8))
        bad = [r for r, _ in rows if not r["passed"]]
        assert [r["id"] for r in bad] == ["c3"] and bad[0]["failures"][0]["rule"] == "evaluation_error"
        assert len(rows) == 8


def test_a_dead_worker_loses_only_the_candidate_that_kills_its_process(monkeypatch):
    def die(c, bank, ms, cfg, turns_override=None):
        if c["id"] == "c2":
            os._exit(1)
        return {"id": c["id"], "name": c["name"], "source": c["source"], "passed": True, "objectives": {}}
    rows = _run(monkeypatch, 2, _cands(8), fake=die)
    assert [r["id"] for r, _ in rows] == ["c%d" % i for i in range(8)]
    assert [r["passed"] for r, _ in rows] == [True, True, False, True, True, True, True, True]
    assert rows[2][0]["failures"][0]["rule"] == "evaluation_error"
    assert all(c is not None for i, (_, c) in enumerate(rows) if i != 2)


def test_a_worker_that_dies_once_is_survived_by_every_candidate(monkeypatch, tmp_path):
    flag = tmp_path / "died"

    def die_once(c, bank, ms, cfg, turns_override=None):
        if c["id"] == "c1" and not flag.exists():
            flag.write_text("x")
            os._exit(1)
        return {"id": c["id"], "name": c["name"], "source": c["source"], "passed": True, "objectives": {}}
    rows = _run(monkeypatch, 2, _cands(8), fake=die_once)
    assert all(r["passed"] for r, _ in rows) and len(rows) == 8


def test_pool_workers_start_with_one_blas_thread():
    pm._pool_init()                                                               # never raises, with or without threadpoolctl
    try:
        import threadpoolctl
    except ImportError:
        return
    assert all(i["num_threads"] == 1 for i in threadpoolctl.threadpool_info())


def test_a_stop_ends_the_run_with_the_rows_already_made(monkeypatch):
    seen = []
    stop = lambda: len(seen) >= 2                                                 # noqa: E731
    monkeypatch.setenv(pm.ENV_WORKERS, "3")
    monkeypatch.setattr(pm, "evaluate_candidate", _fake)
    got = []
    with pytest.raises(pm.MissionCancelled):
        for item in pm._stage1(_cands(12), None, {"cancel": stop}, {"candidates": {"rpm_step": 100}}, None, KEYS, stop):
            got.append(item)
            seen.append(1)
    assert 2 <= len(got) < 12


def test_worker_count_is_bounded(monkeypatch):
    monkeypatch.delenv(pm.ENV_WORKERS, raising=False)
    assert 1 <= pm.mission_workers(100) <= 4 and pm.mission_workers(1) == 1
    monkeypatch.setenv(pm.ENV_WORKERS, "9")
    assert pm.mission_workers(100) == 9 and pm.mission_workers(3) == 3
    monkeypatch.setenv(pm.ENV_WORKERS, "junk")
    assert pm.mission_workers(100) >= 1
