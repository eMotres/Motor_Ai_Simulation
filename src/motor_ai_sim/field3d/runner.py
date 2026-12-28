"""Start the solving process, watch it, end it: on Cancel, over the memory limit, over the time limit."""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from . import settings as S
from .child import CANCEL, ERROR, LIVE_ROOT, PROCESS_GB, PROGRESS, SPEC, STARTER
from .run_format import RUN, Run, write_json

PART = ".part"
GRACE_S = 4.0
#: the motor file of a run beside its request: the copy of the moment the run was asked for
MOTOR = "motor_config.yaml"


class RunFailed(RuntimeError):
    pass


class RunCancelled(RuntimeError):
    pass


def _motor_file(text: Optional[str], work: Path) -> Path:
    """The motor the run was asked for, as a file of its own.  The solver reads the winding, the materials and the mesh settings from the motor file, minutes or
    hours after the request when others wait before it; the live file may be another motor by then."""
    from motor_ai_sim import workspace as ws
    from motor_ai_sim.config import config_path
    if text is None:
        try:
            text = Path(str(config_path())).read_text(encoding="utf-8")
        except Exception as e:                               # noqa: BLE001
            raise RunFailed("the motor configuration %scannot be read: %s" % ("of this account " if ws.layering() else "", e)) from e
    (work / MOTOR).write_text(text, encoding="utf-8")
    return work / MOTOR


def _env(motor: Path, solve_type: str, lim: Mapping[str, float]) -> Dict[str, str]:
    """The child reads the machine from ``motor``; what belongs to the workspace and not to the motor (the shared library of materials, the d axes measured
    before) it finds where the server has it.  Every process of the run gets the same share of its memory (:func:`settings.limits`)."""
    from motor_ai_sim import workspace as ws
    here = ws.workspace()
    env = {**os.environ, "MOTOR_AI_SIM_CONFIG": str(motor.resolve()), ws.ENV_SHARED_ROOT: str(here.shared_root), LIVE_ROOT: str(here.root)}
    side_by_side = S.side_by_side(solve_type)
    env.update({STARTER: str(os.getpid()), PROCESS_GB: "%g" % min(lim["memory_gb"], lim["process_gb"]), "MOTRES_FIELD3D_WORKERS": str(side_by_side)})
    env.update({k: str(S.threads() // side_by_side) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")})
    src = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = os.pathsep.join([src] + [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p and p != src])
    from motor_ai_sim.simulation.pardiso_runtime import pardiso_subprocess_env
    return pardiso_subprocess_env(env)


def _tree(pid: int) -> List[Any]:
    import psutil
    try:
        p = psutil.Process(pid)
        return [p, *p.children(recursive=True)]
    except psutil.Error:
        return []


def _memory_gb(pid: int) -> float:
    total = 0
    for p in _tree(pid):
        try:
            total += p.memory_info().rss
        except Exception:                                    # noqa: BLE001 - it ended between the two calls
            pass
    return total / 1e9


def _end(proc: subprocess.Popen) -> None:
    for p in _tree(proc.pid)[::-1]:
        try:
            p.kill()
        except Exception:                                    # noqa: BLE001
            pass
    proc.wait(timeout=30)


def _read(path: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _watch(proc: subprocess.Popen, work: Path, on_progress: Callable[[Dict[str, Any]], None], cancelled: Callable[[], bool], lim: Mapping[str, float], poll_s: float) -> float:
    """Until the process ends; the answer is the largest memory seen, GB."""
    t0 = time.monotonic()
    asked = seen = peak = 0.0
    while proc.poll() is None:
        time.sleep(poll_s)
        now = time.monotonic()
        if cancelled():
            if not asked:
                asked = now
                (work / CANCEL).touch()
            elif now - asked > GRACE_S:
                _end(proc)
                break
        if now - seen < 2 * poll_s:
            continue
        seen = now
        used = _memory_gb(proc.pid)
        peak = max(peak, used)
        if used > lim["memory_gb"]:
            _end(proc)
            raise RunFailed("stopped: its processes together needed more than %g GB of memory" % lim["memory_gb"])
        if now - t0 > lim["hours"] * 3600:
            _end(proc)
            raise RunFailed("stopped: it ran longer than %g hours" % lim["hours"])
        p = _read(work / PROGRESS)
        if p:
            on_progress({**p, "memory_gb": round(used, 2)})
    return peak


def run(folder: Path, spec: Mapping[str, Any], on_progress: Callable[[Dict[str, Any]], None], cancelled: Callable[[], bool],
        limits: Optional[Mapping[str, float]] = None, poll_s: float = 0.5, command: Optional[List[str]] = None) -> Path:
    """Solve ``spec`` into ``folder``.  The folder appears only when the run is complete; a run that failed or was cancelled leaves nothing."""
    kind = str((spec.get("settings") or {}).get("solve_type") or "")
    lim = {**S.limits(kind), **(limits or {})}
    if kind == "coupled":
        safe = S.limits(kind)
        asked_memory = float(lim.get("memory_gb", safe["memory_gb"]))
        asked_process = float(lim.get("process_gb", safe["process_gb"]))
        if not math.isfinite(asked_memory) or asked_memory <= 0 or not math.isfinite(asked_process) or asked_process <= 0:
            raise RunFailed("coupled memory limits must be positive finite GB")
        lim["memory_gb"] = min(asked_memory, safe["memory_gb"])
        lim["process_gb"] = min(asked_process,
                                lim["memory_gb"] / (S.side_by_side(kind) + 1), safe["process_gb"])
    work = folder.with_name(folder.name + PART)
    work.mkdir(parents=True, exist_ok=False)
    t0 = time.monotonic()
    try:
        env = _env(_motor_file(spec.get("motor_file"), work), kind, lim)
        write_json(work / SPEC, {k: v for k, v in spec.items() if k != "motor_file"})
        with open(work / "log.txt", "wb") as log:
            proc = subprocess.Popen((command or [sys.executable, "-m", "motor_ai_sim.field3d.child"]) + [str(work)], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            try:
                peak = _watch(proc, work, on_progress, cancelled, lim, poll_s)
            finally:
                if proc.poll() is None:
                    _end(proc)
        if cancelled():
            raise RunCancelled("cancelled")
        doc = _read(work / RUN)
        if proc.returncode != 0 or doc is None:
            why = _read(work / ERROR) or {}
            if proc.returncode == -9 and not why:
                raise RunFailed("the system ended the solver, most likely because the memory of the server ran out; it had used %.1f GB" % peak)
            tail = (work / "log.txt").read_text(encoding="utf-8", errors="replace")[-600:].strip()
            raise RunFailed(str(why.get("text") or "the solver ended without a result (code %s): %s" % (proc.returncode, tail)))
        if kind == "coupled":
            from .coupled_result import validate
            try:
                if doc.get("solve_type") != kind:
                    raise ValueError("coupled worker returned another solve type")
                Run.open(work)
                validate(work, doc)
            except ValueError as exc:
                raise RunFailed(str(exc)) from exc
        doc["solver"] = {**(doc.get("solver") or {}), "wall_s": round(time.monotonic() - t0, 1), "peak_gb": round(peak, 2), "threads": S.threads()}
        for name in (SPEC, PROGRESS, MOTOR, "log.txt"):
            (work / name).unlink(missing_ok=True)
        write_json(work / RUN, doc)
        if cancelled():
            raise RunCancelled("cancelled")
        os.replace(work, folder)
        return folder
    finally:
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)
