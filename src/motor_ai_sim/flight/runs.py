"""Flight runs that do not fit an API request: a job of the queue (kind ``flight``), stored in the caller's workspace.

``/api/flight/run`` answers inside the request up to ``sim.API_MAX_STEPS`` (about 20 s); a longer mission is submitted here (up to ``sim.MAX_STEPS``),
polled, stopped or deleted, and its stored run has the same shape as the direct answer.  Only the caller's own workspace is read."""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from motor_ai_sim import jobs as _J
from motor_ai_sim import workspace
from motor_ai_sim.flight import sim
from motor_ai_sim.flight.models import FlightError

log = logging.getLogger(__name__)

RUN_KIND = "flight"
RUN_ID_RX = re.compile(r"^flt-[0-9a-f]{10,12}$")
RUN_DIR = "flight_runs"
KEEP_RUNS = 50
BATCH_LOG_POINTS = 1500


class RunProblem(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _dir() -> Path:
    return workspace.root() / RUN_DIR


def _write(path: Path, doc: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex[:6])
    tmp.write_text(json.dumps(doc, default=str), encoding="utf-8")
    os.replace(tmp, path)


def _utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _check(run_id: str) -> None:
    if not RUN_ID_RX.match(str(run_id)):
        raise RunProblem(404, "no stored flight run %s" % run_id)


def start_run(vehicle: Any, mission: Any, *, background: bool = True) -> Dict[str, Any]:
    """Validate the size, then submit.  The vehicle is resolved by the route (the motor with the caller's visibility) before this call."""
    try:
        total = sim.mission_steps(mission)
    except FlightError as exc:
        raise RunProblem(422, str(exc))
    if total > sim.MAX_STEPS:
        raise RunProblem(422, "mission: %d steps exceed the batch limit %d (raise dt_s or shorten the flight)" % (total, sim.MAX_STEPS))
    _J.require_solve_allowed()
    folder = _dir()
    run_id = _J.new_run_id("flt")
    head = {"schema": "flight-batch-run-1", "run_id": run_id, "created_utc": _utc(), "steps": total, "model": sim.MODEL_VERSION}
    _write(folder / (run_id + ".progress.json"), {**head, "status": "queued", "done": 0, "total": total, "updated_at": _utc()})

    def work() -> None:
        _work(run_id, folder, vehicle, mission, head, total)

    try:
        _J.run_job(RUN_KIND, work, run_id=run_id, body={"steps": total}, block=(not background))
    except _J.JobAccepted as acc:
        return {"run_id": run_id, "status": "queued", "total": total, "position": acc.record.position}
    except BaseException:
        _remove(folder, run_id)
        raise
    return {"run_id": run_id, "status": get_run(run_id)["status"], "total": total, "position": 0}


def _work(run_id: str, folder: Path, vehicle: Any, mission: Any, head: Dict[str, Any], total: int) -> None:
    prog = folder / (run_id + ".progress.json")
    last = [0.0]
    t0 = time.time()

    def progress(done: int, tot: int) -> None:
        if time.time() - last[0] > 0.7:
            last[0] = time.time()
            _write(prog, {**head, "status": "running", "done": done, "total": tot, "updated_at": _utc()})
    try:
        out = sim.simulate(vehicle, mission, log_points=BATCH_LOG_POINTS, progress=progress, should_stop=lambda: _J.is_cancelled(run_id))
        doc = {**head, "status": "done", "elapsed_s": round(time.time() - t0, 1), "finished_utc": _utc(), "run": out}
    except sim.FlightStopped:
        doc = {**head, "status": "stopped", "elapsed_s": round(time.time() - t0, 1), "finished_utc": _utc()}
    except Exception as exc:                                            # noqa: BLE001 - stored as failed with the reason
        doc = {**head, "status": "failed", "elapsed_s": round(time.time() - t0, 1), "finished_utc": _utc(), "error": "%s: %s" % (type(exc).__name__, exc)}
    _write(folder / (run_id + ".run.json"), doc)
    try:
        prog.unlink()
    except OSError:
        pass
    _prune(folder)


def _remove(folder: Path, run_id: str) -> None:
    for suffix in (".run.json", ".progress.json"):
        try:
            (folder / (run_id + suffix)).unlink()
        except OSError:
            pass


def _prune(folder: Path) -> None:
    ended = sorted(folder.glob("flt-*.run.json"), key=lambda f: f.stat().st_mtime)
    for f in ended[: max(0, len(ended) - KEEP_RUNS)]:
        _remove(folder, f.name[: -len(".run.json")])


def _effective(run_id: str, file_status: str) -> str:
    if file_status in ("done", "stopped", "failed"):
        return file_status
    rec = _J.queue().status(run_id)
    if rec is None:
        return "interrupted"
    return {"queued": "queued", "running": "running", "cancelled": "stopped", "interrupted": "interrupted", "failed": "failed", "done": "interrupted"}.get(str(rec.state), str(rec.state))


def _read_run(folder: Path, run_id: str) -> Optional[Dict[str, Any]]:
    """The run with the state a reader is shown, or None.  A run that ends writes its finished file, removes the progress file and leaves the
    queue; it may do so between the looks here, so any other answer than "queued" / "running" looks a second time."""
    for second in (False, True):
        try:
            return json.loads((folder / (run_id + ".run.json")).read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        try:
            j = json.loads((folder / (run_id + ".progress.json")).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        j["status"] = _effective(run_id, str(j.get("status")))
        if second or j["status"] in ("queued", "running"):
            return j
    return None


def get_run(run_id: str) -> Dict[str, Any]:
    _check(run_id)
    j = _read_run(_dir(), run_id)
    if j is None:
        raise RunProblem(404, "no stored flight run %s" % run_id)
    if j.get("status") == "queued":
        rec = _J.queue().status(run_id)
        if rec is not None and rec.state == "queued":
            j["position"] = rec.position
    return j


def stop_run(run_id: str) -> Dict[str, Any]:
    run = get_run(run_id)
    if run.get("status") not in ("queued", "running"):
        return {"run_id": run_id, "stopping": False, "status": run.get("status")}
    try:
        _J.cancel_run(run_id)
    except _J.NotOwner:
        raise RunProblem(404, "no stored flight run %s" % run_id)
    return {"run_id": run_id, "stopping": True, "status": "stopping"}


def delete_run(run_id: str) -> Dict[str, Any]:
    run = get_run(run_id)
    if run.get("status") in ("queued", "running"):
        raise RunProblem(409, "the run is still %s: stop it first" % run.get("status"))
    _remove(_dir(), run_id)
    return {"run_id": run_id, "deleted": True}


def list_runs() -> Dict[str, Any]:
    folder = _dir()
    out: List[Dict[str, Any]] = []
    for rid in sorted({f.name.split(".", 1)[0] for f in folder.glob("flt-*.json")}) if folder.is_dir() else []:
        try:
            j = _read_run(folder, rid)
        except (OSError, ValueError):
            continue
        if j is None:
            continue
        out.append({"run_id": rid, "status": str(j.get("status")), "created_utc": j.get("created_utc"), "steps": j.get("steps"), "done": j.get("done"),
                    "elapsed_s": j.get("elapsed_s")})
    out.sort(key=lambda r: str(r.get("created_utc")), reverse=True)
    return {"runs": out}
