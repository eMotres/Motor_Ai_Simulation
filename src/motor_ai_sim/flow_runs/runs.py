"""Runs seen from the application: is a solver connected, start, progress, stop, and filing of what it delivered.

The state of a run is its folder (``host``), not the memory of this process: a run of the outside runner goes on while the application is updated.
"""
from __future__ import annotations

import logging
import math
import os
import shlex
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from . import host as H, result as R, settings as S, store as ST

log = logging.getLogger(__name__)
KIND = "thermal.flow"
SILENT_S = 90.0                                              # a runner that has not said anything for this long is not there
LIVE = ("queued", "running", "stopping")
KEEP_RUNS = 60
_lock = threading.RLock()


# ── the solver ──

def command() -> List[str]:
    return shlex.split(os.environ.get("MOTRES_FLOW_COMMAND", ""), posix=os.name == "posix")


def engine() -> Dict[str, Any]:
    """``{"connected", "kind", "why", "cases", "fineness", "coupled", "cpus", "memory_gb", "measured"}``.  What the solver does not name it cannot do."""
    if command():
        caps, kind = H.read(Path(os.environ.get("MOTRES_FLOW_CAPABILITIES", "") or os.devnull)) or {}, "command"
    else:
        caps, kind = H.read(ST.root() / H.RUNNER), "handover"
        if caps is None:
            return {"connected": False, "kind": None, "why": "none", "cases": [], "fineness": [], "coupled": False, "measured": []}
    at = caps.get("at") if isinstance(caps.get("at"), (int, float)) else None
    silent = kind == "handover" and (at is None or time.time() - at > SILENT_S)

    def some(key: str, all_: tuple) -> List[str]:
        return [x for x in all_ if x in caps[key]] if isinstance(caps.get(key), list) else []
    return {"connected": not silent, "kind": kind, "why": "silent" if silent else None, "last_seen": at, "cases": some("cases", S.CASES), "fineness": some("fineness", S.FINENESS), "coupled": caps.get("coupled") is True,
            "cpus": S._num(caps.get("cpus")), "memory_gb": S._num(caps.get("memory_gb")), "measured": S.clean_measured(caps.get("measured"))}


def not_delivered(settings: Mapping[str, Any], eng: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Settings that are valid but that the connected solver does not have yet."""
    if not eng["connected"]:
        return [S.problem("engine", "engine_" + str(eng["why"]), "no flow solver is connected to this server")]
    out = [S.problem(k, "not_delivered", "the connected solver does not have %s = %s yet" % (k, settings[k])) for k, have in (("case", eng["cases"]), ("fineness", eng["fineness"])) if settings[k] not in have]
    if settings["coupled"] and not eng["coupled"]:
        out.append(S.problem("coupled", "not_delivered", "the connected solver calculates the flow only, not the coupling yet"))
    return out


# ── start ──

class Busy(RuntimeError):
    pass


def start(spec: Dict[str, Any], owner: str, eng: Mapping[str, Any], expected: Optional[Mapping[str, Any]]) -> str:
    """Write the order.  A run for the worker is started by the caller (``carry_out``); one for the outside runner is complete with its folder."""
    with _lock:
        if any(s.get("owner") == owner for s in (_state(d) for d in _live())):
            raise Busy("a flow run of yours is already in work")
        run_id = ST.new_run_id()
        base = ST.runs_dir()
        base.mkdir(parents=True, exist_ok=True)
        part = base / (".%s.part" % run_id)
        part.mkdir()
        H.write(part / H.SPEC, {"format": "flow-run", "version": 1, "id": run_id, **spec})
        H.write(part / H.STATE, {"engine": eng["kind"], "owner": owner, "created": time.time(), "expected": dict(expected or {}), "cpus": eng.get("cpus")})
        os.replace(part, base / run_id)
        tidy()
        return run_id


def carry_out(run_id: str) -> None:
    """In the worker, once the job queue let it through."""
    H.execute(ST.runs_dir() / run_id, command())
    status(run_id)                                           # files the result now, not only when somebody looks


def not_started(run_id: str, reason: str, cancelled: bool) -> None:
    d = _folder(run_id)
    if d is not None and H.claim(d, "queue"):
        H.finish(d, False, None if cancelled else reason, cancelled=cancelled)


# ── state ──

def _folder(run_id: str) -> Optional[Path]:
    if not ST.RUN_ID.match(str(run_id or "")):
        return None
    d = ST.runs_dir() / run_id
    return d if d.is_dir() and not d.is_symlink() else None


def _state(d: Path) -> Dict[str, Any]:
    return H.read(d / H.STATE) or {}


def _live() -> List[Path]:
    base = ST.runs_dir()
    return [d for d in sorted(base.iterdir()) if ST.RUN_ID.match(d.name) and status(d.name)["status"] in LIVE] if base.is_dir() else []


def _progress(d: Path) -> Dict[str, Any]:
    """What the solver wrote, reduced to what the page shows."""
    p = H.read(d / H.PROGRESS) or {}
    f = p.get("fraction")
    keys = ("n", "loss_w", "winding_c", "magnet_c", "housing_c", "bearing_c", "change_k")
    return {"stage": str(p.get("stage") or "")[:40], "text": str(p.get("text") or "")[:200], "fraction": min(1.0, max(0.0, float(f))) if isinstance(f, (int, float)) and math.isfinite(f) else 0.0,
            "passes": [{k: R._num(x.get(k)) for k in keys} for x in R._rows(p.get("passes"))[:60]]}


def status(run_id: str) -> Dict[str, Any]:
    d = _folder(run_id)
    if d is None:
        return {"id": run_id, "status": "unknown"}
    st, spec = _state(d), H.read(d / H.SPEC) or {}
    out = {"id": run_id, "belongs_to": spec.get("belongs_to") or {}, "settings": spec.get("settings") or {}, "created": st.get("created"), "owner": st.get("owner"), "error": None, "result_id": None, **_progress(d)}
    done = H.read(d / H.FINISHED)
    if done is not None:
        if done.get("cancelled"):
            return {**out, "status": "cancelled"}
        if not done.get("ok"):
            return {**out, "status": "error", "error": str(done.get("error") or "the solver ended without a result")}
        filed = _file(d, spec, st, done)
        return {**out, "status": "error", "error": filed} if filed else {**out, "status": "done", "fraction": 1.0, "result_id": run_id}
    now = time.time()
    try:
        beat = (d / H.CLAIM).stat().st_mtime
    except OSError:
        waits = st.get("engine") == "handover" and not engine()["connected"]
        return {**out, "status": "queued", "waits_for": "solver" if waits else "queue"}
    if now - beat > SILENT_S:
        return {**out, "status": "error", "error": "the solver stopped answering"}
    began = float((H.read(d / H.CLAIM) or {}).get("at") or beat)
    out["elapsed_s"] = round(max(0.0, now - began))
    out["left_s"] = _left(out["fraction"], out["elapsed_s"], (st.get("expected") or {}).get("minutes"))
    return {**out, "status": "stopping" if (d / H.CANCEL).exists() else "running"}


def _left(fraction: float, elapsed: float, minutes: Any) -> Optional[int]:
    """From the part that is done once that says something, before that from the measured runs; neither = not known."""
    if fraction > 0.1 and elapsed > 20:
        return round(elapsed * (1 - fraction) / fraction)
    return round(max(60.0 * float(minutes) - elapsed, 0.0)) if isinstance(minutes, (int, float)) else None


def _file(d: Path, spec: Mapping[str, Any], st: Mapping[str, Any], done: Mapping[str, Any]) -> Optional[str]:
    """Take the result into the store, once.  The answer is what is wrong with it."""
    with _lock:
        if st.get("filed"):
            return st.get("refused")
        refused = None
        try:
            if not (ST.results_dir() / d.name).exists():
                src = d / H.RESULT
                doc = R.read(src)
                # the order says whose result this is and what was asked, not the file that came back
                doc["belongs_to"], doc["settings"], doc["build"] = spec["belongs_to"], spec["settings"], spec.get("build")
                run = R._dict(doc.get("run"))
                measured = R._dict(run.get("measured"))
                doc["run"] = {**run, "measured": {"minutes": round(float(done.get("seconds") or 0) / 60, 2), "cpus": st.get("cpus"), **measured}}
                ST.write_json(src / R.RESULT, doc)
                ST.file_result(src, d.name)
        except (R.ResultError, OSError, KeyError, TypeError, ValueError) as e:
            log.warning("flow run %s: result refused: %s", d.name, e)
            refused = "the result of the solver cannot be read: %s" % (e if isinstance(e, R.ResultError) else e.__class__.__name__)
        H.write(d / H.STATE, {**st, "filed": True, "refused": refused})
        shutil.rmtree(d / H.RESULT, ignore_errors=True)
        return refused


def cancel(run_id: str) -> None:
    d = _folder(run_id)
    if d is None:
        raise KeyError(run_id)
    (d / H.CANCEL).touch()
    if H.claim(d, "cancel"):                                 # nobody had started it: it ends here
        H.finish(d, False, cancelled=True, seconds=0.0)


def recent(die: str, config: str) -> List[Dict[str, Any]]:
    """Runs of a motor that are in work or ended without a result, newest first."""
    base = ST.runs_dir()
    out = []
    for d in sorted(base.iterdir(), reverse=True) if base.is_dir() else []:
        if ST.RUN_ID.match(d.name):
            s = status(d.name)
            if (s.get("belongs_to") or {}).get("die") == die and s["belongs_to"].get("configuration") == config and s["status"] != "done":
                out.append(s)
    return out[:10]


def tidy(keep: int = KEEP_RUNS) -> None:
    ended = [d for d in sorted(ST.runs_dir().iterdir(), reverse=True) if ST.RUN_ID.match(d.name) and (d / H.FINISHED).exists()]
    for d in ended[keep:]:
        shutil.rmtree(d, ignore_errors=True)
