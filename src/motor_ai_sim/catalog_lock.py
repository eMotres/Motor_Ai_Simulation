"""ONE catalogue save at a time, in every process.

A catalogue save is "load the document, change a part, write the document".  Two saves of one motor that overlap would each
write what they had READ, and the later one would drop the change of the earlier one without a word.  Every function that does
such a save runs inside :func:`hold` (or carries :func:`one_save_at_a_time`).

* Re-entrant: a saving function that calls another saving function takes the lock twice in one thread.
* A person's click waits :data:`CLICK_WAIT_S` for the save before it and is then refused (503, nothing written).  Nothing is
  lost by that: the numbers are still on his screen, and the next press goes through.
* A JOB waits :data:`JOB_WAIT_S`.  It holds the answer of a solve nobody has seen yet, so it is never sent away because somebody
  else is saving; it says in the log every minute what it waits for.  "A job" = the call runs inside an admitted job of the
  queue (``jobs.current_run_id``): a coupled run that files itself, a queued test point, the build stamp after a solve.
* It never goes on WITHOUT the lock while another process holds it.  ``file_lock.StoreLock`` does after 20 s, which is right for
  a session touch and wrong here: that save would write over the other process's change, the very thing the lock is for.
  (Only a lock file that cannot be opened at all is passed over, with an error in the log: a broken deployment must not close the
  catalogue for good.)
* ORDER.  The catalogue is taken FIRST, before the archive (``config_archive.lifecycle_lock``), the revision records, a project
  or the results ledger.  Two locks taken in the opposite order would wait for each other.
* A save that held the catalogue longer than :data:`SLOW_HOLD_S` is named in the log with its time.
"""
from __future__ import annotations

import contextlib
import functools
import logging
import os
import threading
import time
from pathlib import Path
from typing import Iterator, Optional

from fastapi import HTTPException

from motor_ai_sim import file_lock as _fl

log = logging.getLogger(__name__)

#: How long a person's save waits for the one before it.
CLICK_WAIT_S = 45.0
#: How long a job waits that has a computed result to file.
JOB_WAIT_S = 3600.0
#: ... and how often it says so.
JOB_SAY_S = 60.0
#: A save that holds the catalogue longer than this is named in the log.
SLOW_HOLD_S = 5.0
#: What a refused client is told to wait before it asks again (the ``Retry-After`` header).
RETRY_AFTER_S = 10


class CatalogBusy(HTTPException):
    """Another save held the catalogue for the whole wait; nothing was written."""

    def __init__(self) -> None:
        super().__init__(503, detail="another save of the catalogue is still running; nothing was changed - save again in a moment",
                         headers={"Retry-After": str(RETRY_AFTER_S)})


def store_path() -> Path:
    from motor_ai_sim.display_state import registry_root
    return registry_root() / "catalog_save"


class CatalogLock(_fl.StoreLock):
    """A ``StoreLock`` whose ``acquire`` says True only when no other process holds it."""

    def __init__(self, path, isolated: bool = False) -> None:
        super().__init__(path, isolated=isolated)
        self._wait = threading.local()                   # per thread: when this acquire gives up, and whether it did

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        w = self._wait
        w.until = None if timeout is None or timeout < 0 else time.monotonic() + timeout
        w.busy = False
        if not super().acquire(blocking, timeout):
            return False
        if w.busy:                                       # the thread lock is ours, the file lock is another process's
            self.release()
            return False
        return True

    def _flock(self) -> Optional[int]:
        lp = self._lock_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(lp), os.O_RDWR | os.O_CREAT, 0o600)
        while True:
            try:
                _fl._fcntl.flock(fd, _fl._fcntl.LOCK_EX | _fl._fcntl.LOCK_NB)
                return fd
            except BlockingIOError:                      # held by another process
                if self._wait.until is not None and time.monotonic() >= self._wait.until:
                    os.close(fd)
                    self._wait.busy = True
                    return None
                time.sleep(_fl._POLL_S)
            except OSError:                              # no lock service on this file system: ``acquire`` logs it and goes on
                os.close(fd)
                raise


LOCK = CatalogLock(store_path)
_DEPTH = threading.local()


def _job() -> Optional[str]:
    """The run id when this call runs inside an admitted job, else None."""
    try:
        from motor_ai_sim import jobs
        return jobs.current_run_id()
    except Exception:                                    # noqa: BLE001 - cannot tell: a click
        return None


def _take(what: str) -> bool:
    job = _job()
    if job is None:
        return LOCK.acquire(timeout=CLICK_WAIT_S)
    t0 = time.monotonic()
    while True:
        left = JOB_WAIT_S - (time.monotonic() - t0)
        if LOCK.acquire(timeout=max(0.0, min(JOB_SAY_S, left))):
            return True
        if left <= JOB_SAY_S:
            return False
        log.warning("catalogue: job %s waits since %.0f s to file its result (%s): another save is still running",
                    job, time.monotonic() - t0, what)


@contextlib.contextmanager
def hold(what: str = "save") -> Iterator[None]:
    """Hold the catalogue for one "load, change, save".  A save that cannot start in time is refused (:class:`CatalogBusy`, 503)
    with nothing written, never merged from an old copy."""
    if not _take(what):
        log.error("catalogue: %s refused, another save holds the catalogue", what)
        raise CatalogBusy()
    depth = getattr(_DEPTH, "n", 0)
    _DEPTH.n = depth + 1
    t0 = time.monotonic()
    try:
        yield
    finally:
        _DEPTH.n = depth
        LOCK.release()
        held = time.monotonic() - t0
        if depth == 0 and held > SLOW_HOLD_S:
            log.warning("catalogue: %s held the catalogue for %.1f s", what, held)


def one_save_at_a_time(fn):
    """Decorator of every function that loads, changes and saves a die or configuration document (:func:`hold`)."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        with hold(fn.__name__):
            return fn(*args, **kwargs)
    return run
