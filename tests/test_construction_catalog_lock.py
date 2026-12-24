"""Saving the CAD-only parameters is a catalogue save: it reads, changes and writes the configuration while nobody else does."""
from __future__ import annotations

import threading

import pytest
from fastapi import HTTPException

from motor_ai_sim import catalog_lock as CL
from motor_ai_sim.routes import construction as K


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

    def load(path, what):
        seen.append(_another_save_could_start())
        raise HTTPException(404, detail="enough")

    monkeypatch.setattr(K.fam, "_cfg_file", lambda die, cfg: "x")
    monkeypatch.setattr(K.fam, "_load_yaml", load)
    with pytest.raises(HTTPException):
        K._change("a die", "a configuration", {}, {"ring_t": 1.0}, bearing_set=False, bearing_card=None, dry_run=False, source="test")
    assert seen == [False] and _another_save_could_start() is True
