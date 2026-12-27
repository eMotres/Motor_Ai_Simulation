"""Carry out flow runs: one folder per run, a fixed command, nothing else.  Standard library only.

It is used in two places.  Inside the application, when the server has the solver itself (``MOTRES_FLOW_COMMAND``), ``execute`` is called by the worker.
On a host whose solver lives in a container image of its own, ``scripts/flow_runner.py`` runs ``serve`` as a service: the application writes the orders, the
service carries them out, and the application never needs the docker socket.

A run folder::

    spec.json       the order (written by the application)
    state.json      status, owner, time (written by the application)
    claimed.json    taken by exactly one runner; its time stamp is the sign of life while the command runs
    progress.json   {"stage", "fraction", "text", "passes"} (written by the solver, whole file each time); one whose steps wait for a place on the server adds
                    "waiting": {"since", "before"} while nothing runs, "ran_s": seconds of the finished steps, "since": start of the step that runs
    cancel          exists = stop (written by the application)
    result/         result.json and the pictures (written by the solver)
    finished.json   {"ok", "cancelled", "error", "seconds"} (written by the runner, last)
    log.txt         output of the command

The command comes from the configuration of the server.  Nothing out of an order is ever part of it: the run folder is its only argument.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

SPEC, STATE, CLAIM, PROGRESS, CANCEL, FINISHED, LOG, RESULT = "spec.json", "state.json", "claimed.json", "progress.json", "cancel", "finished.json", "log.txt", "result"
RUNNER = "runner.json"
RUN_ID = re.compile(r"^flow-[0-9]{8}T[0-9]{6}-[0-9a-f]{6}$")
#: the command sees these and what starts with MOTRES_FLOW_, not the secrets of the process that starts it
_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TZ", "PYTHONPATH", "SYSTEMROOT", "LD_LIBRARY_PATH")
GRACE_S = 15.0
BEAT_S = 10.0
#: bytes: a file of a run that is larger is not read, so it is not written either, and a command whose output grows beyond this is stopped
MAX_DOC, MAX_LOG = 16 * 2 ** 20, 64 * 2 ** 20


class TooLarge(ValueError):
    """More than ``read`` takes; the argument is the size in bytes."""


def packed(doc: Mapping[str, Any]) -> bytes:
    return json.dumps(doc, ensure_ascii=False).encode("utf-8")


def write(path: Path, doc: Mapping[str, Any]) -> None:
    raw = packed(doc)
    if len(raw) > MAX_DOC:
        raise TooLarge(len(raw))
    tmp = path.with_name(".%s.%d.%d.tmp" % (path.name, os.getpid(), threading.get_ident()))
    tmp.write_bytes(raw)
    os.replace(tmp, path)


def read(path: Path) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_DOC + 1)
        d = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_DOC else None
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def claim(folder: Path, by: str) -> bool:
    """True for exactly one caller."""
    try:
        fd = os.open(str(folder / CLAIM), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"by": by, "at": time.time()}, f)
    return True


def finish(folder: Path, ok: bool, error: Optional[str] = None, cancelled: bool = False, seconds: Optional[float] = None) -> None:
    write(folder / FINISHED, {"ok": ok, "cancelled": cancelled, "error": error, "seconds": seconds, "at": time.time()})


def _signal(proc: "subprocess.Popen[bytes]", hard: bool) -> None:
    """To the command and everything it started (it got a process group of its own)."""
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL if hard else signal.SIGTERM)
        elif hard:
            proc.kill()
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError):
        pass


def _tail(path: Path, n: int = 400) -> str:
    """The last ``n`` bytes of a file as text; what stands before them is not read, however long it has grown."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - n))
            return f.read(n).decode("utf-8", "replace").strip()
    except OSError:
        return ""


def execute(folder: Path, command: Sequence[str], by: str = "worker", hours: float = 24.0, poll_s: float = 0.5, grace_s: float = GRACE_S) -> Optional[bool]:
    """Claim the run, start the command on its folder, wait for the end.  ``None`` = somebody else has it; else whether it delivered."""
    if not claim(folder, by):
        return None
    t0 = beat = time.monotonic()
    if (folder / CANCEL).exists():
        finish(folder, False, cancelled=True, seconds=0.0)
        return False
    env = {k: v for k, v in os.environ.items() if k in _ENV or k.startswith("MOTRES_FLOW_")}
    asked = 0.0
    why: Optional[str] = None
    try:
        with open(folder / LOG, "wb") as log:
            proc = subprocess.Popen([*command, str(folder)], cwd=str(folder), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=os.name == "posix")
            try:
                while proc.poll() is None:
                    time.sleep(poll_s)
                    now = time.monotonic()
                    if now - beat > BEAT_S:
                        beat = now
                        os.utime(folder / CLAIM)
                    too_much = os.fstat(log.fileno()).st_size > MAX_LOG
                    if not asked and ((folder / CANCEL).exists() or too_much or now - t0 > hours * 3600):
                        asked = now
                        why = None if (folder / CANCEL).exists() else "stopped: its output grew beyond %d MB" % (MAX_LOG // 2 ** 20) if too_much else "stopped: it ran longer than %g hours" % hours
                        _signal(proc, hard=False)
                    elif asked and now - asked > grace_s:
                        _signal(proc, hard=True)
            finally:
                _signal(proc, hard=True)                     # what the command left behind ends with it
                proc.wait(timeout=60)
    except OSError as e:
        finish(folder, False, "the solver could not be started: %s" % e.__class__.__name__, seconds=time.monotonic() - t0)
        return False
    seconds = round(time.monotonic() - t0, 1)
    if asked:
        finish(folder, False, why, cancelled=why is None, seconds=seconds)
        return False
    if proc.returncode != 0 or not (folder / RESULT / "result.json").is_file():
        said = (read(folder / PROGRESS) or {}).get("error")
        finish(folder, False, str(said or "the solver ended without a result (code %s): %s" % (proc.returncode, _tail(folder / LOG)))[:600], seconds=seconds)
        return False
    finish(folder, True, seconds=seconds)
    return True


# ── the service on the host ──

def waiting(runs: Path) -> List[Path]:
    """Orders nobody has taken, oldest first."""
    out = []
    for d in sorted(runs.iterdir()) if runs.is_dir() else []:
        if RUN_ID.match(d.name) and d.is_dir() and not d.is_symlink() and (d / SPEC).is_file() and not (d / CLAIM).exists() and (read(d / STATE) or {}).get("engine") == "handover":
            out.append(d)
    return out


def left_over(runs: Path, by: str) -> None:
    """Runs this runner had in work when it was ended: nobody works on them any more."""
    for d in sorted(runs.iterdir()) if runs.is_dir() else []:
        if RUN_ID.match(d.name) and (read(d / CLAIM) or {}).get("by") == by and not (d / FINISHED).exists():
            finish(d, False, "the runner of the solver was restarted during this run")


def serve(root: Path, command: Sequence[str], capabilities: Path, by: str = "host", every_s: float = 2.0, at_once: int = 1, hours: float = 24.0, stop: Optional[threading.Event] = None) -> None:
    """Until ``stop``: say that the solver is here (``runner.json``) and carry out the orders."""
    runs, stop = root / "runs", stop or threading.Event()
    left_over(runs, by)
    busy: List[threading.Thread] = []
    said = 0.0
    while not stop.is_set():
        if time.monotonic() - said > 15.0 or not said:
            write(root / RUNNER, {**(read(capabilities) or {}), "by": by, "at": time.time(), "at_once": at_once})
            said = time.monotonic()
        busy = [t for t in busy if t.is_alive()]
        for d in waiting(runs)[:max(0, at_once - len(busy))]:
            t = threading.Thread(target=execute, args=(d, command, by, hours), daemon=False, name=d.name)
            t.start()
            busy.append(t)
        stop.wait(every_s)
    for t in busy:
        t.join()
