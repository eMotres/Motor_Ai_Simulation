"""A coupled run that files itself makes its three writes as ONE save of the catalogue."""
from __future__ import annotations

import threading

from motor_ai_sim import catalog_lock as CL
from motor_ai_sim.routes import family as fam
from tests.test_coupled_store_run import cat, shop   # noqa: F401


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


def test_nobody_can_save_between_the_check_of_the_duty_and_its_last_write(shop, monkeypatch):                       # noqa: F811
    seen = []
    for name in ("duty_entry", "_upsert_duty", "record_duty_result", "record_duty_run"):
        real = getattr(fam, name)
        monkeypatch.setattr(fam, name, lambda *a, _n=name, _r=real, **k: (seen.append((_n, _another_save_could_start())), _r(*a, **k))[1])
    out = shop.run()
    assert out["stored_run"]["ok"] is True, out["stored_run"]
    assert seen[-4:] == [(n, False) for n in ("duty_entry", "_upsert_duty", "record_duty_result", "record_duty_run")]
    assert _another_save_could_start() is True
