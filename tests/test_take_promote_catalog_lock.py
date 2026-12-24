"""The save of a take is a catalogue save: nobody saves in the middle of it, and one that cannot start keeps the take."""
from __future__ import annotations

import threading

import pytest
from fastapi import HTTPException

from motor_ai_sim import catalog_lock as CL
from motor_ai_sim import take_promote as tp
from motor_ai_sim import takes
from tests.test_take_promote import A, _edit_duty, _promote, _recompute, lab   # noqa: F401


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


def test_nobody_saves_in_the_middle_of_a_promotion(lab, monkeypatch):                                             # noqa: F811
    """The post-check compares the whole catalogue: a save of another motor between the two snapshots rolled the promotion back."""
    t = lab.take(A)
    _recompute(lab, t)
    seen, real = [], tp._merge_ledger
    monkeypatch.setattr(tp, "_merge_ledger", lambda *a, **k: (seen.append(_another_save_could_start()), real(*a, **k))[1])
    assert _another_save_could_start() is True
    assert _promote(lab, t)["ok"] is True
    assert seen == [False] and _another_save_could_start() is True


def test_a_promotion_that_cannot_start_writes_nothing_and_keeps_the_take(lab, monkeypatch):                       # noqa: F811
    monkeypatch.setattr(CL, "CLICK_WAIT_S", 0.05)
    t = lab.take(A)
    _recompute(lab, t)
    rows, files = lab.rows(), lab.bytes_of()
    held, done = threading.Event(), threading.Event()

    def other():
        with CL.LOCK:
            held.set()
            done.wait(10)

    th = threading.Thread(target=other)
    th.start()
    assert held.wait(5)
    try:
        with pytest.raises(HTTPException) as e:
            _promote(lab, t)
        assert e.value.status_code == 503 and e.value.headers["Retry-After"]
    finally:
        done.set()
        th.join(5)
    assert lab.rows() == rows and lab.bytes_of() == files and takes.layer_dir(t["id"]).is_dir()
    assert _promote(lab, t)["ok"] is True


def test_the_second_check_does_not_parse_the_documents_again(lab, monkeypatch):                                    # noqa: F811
    from motor_ai_sim import fscache
    t = lab.take(A)
    _edit_duty(lab, t)
    monkeypatch.setattr(fscache, "FRESH_NS", 0)                    # the files of a test are always "just written"
    tp.plan(t)
    parsed, real = [], fscache.yaml.load
    monkeypatch.setattr(fscache.yaml, "load", lambda *a, **k: (parsed.append(1), real(*a, **k))[1])
    tp.plan(t)
    assert parsed == []
