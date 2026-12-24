"""Filing a cogging result is a catalogue save: it reads, changes and writes the configuration while nobody else does."""
from __future__ import annotations

import threading

import pytest
from fastapi import HTTPException

from motor_ai_sim import catalog_lock as CL
from motor_ai_sim.routes import cogging as RC
from motor_ai_sim.routes import family as fam


def _another_save_could_start() -> bool:
    """Would a save of somebody else (another thread) get the catalogue now?"""
    got = []

    def other():
        got.append(CL.LOCK.acquire(timeout=0.05))
        if got[0]:
            CL.LOCK.release()

    t = threading.Thread(target=other)
    t.start()
    t.join(5)
    return got == [True]


def test_the_configuration_is_read_and_written_in_one_save(monkeypatch):
    seen = []

    def docs(die, cfg):
        seen.append(_another_save_could_start())
        raise HTTPException(404, detail="enough")

    monkeypatch.setattr(RC, "_docs", docs)
    with pytest.raises(HTTPException):
        RC._save("a die", "a configuration", {}, {"is_admin": True})
    assert seen == [False] and _another_save_could_start() is True


def test_a_solve_that_files_itself_waits_for_the_save_before_it(monkeypatch):
    """``save: true`` runs inside the queued job: its answer is not refused because somebody else is saving."""
    from motor_ai_sim import jobs
    monkeypatch.setattr(CL, "CLICK_WAIT_S", 0.05)
    held = threading.Event()

    def other():
        with CL.LOCK:
            held.set()
            threading.Event().wait(0.4)

    th = threading.Thread(target=other)
    th.start()
    assert held.wait(5)

    def docs(die, cfg):
        raise HTTPException(404, detail="reached")

    monkeypatch.setattr(RC, "_docs", docs)
    with jobs._job_context(jobs.make_record("cogging", body={})), pytest.raises(HTTPException) as e:
        RC._save("a die", "a configuration", {}, {"is_admin": True})
    th.join(5)
    assert e.value.detail == "reached"
