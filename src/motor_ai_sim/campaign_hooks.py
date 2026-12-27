"""What the job queue has to tell the optimiser and the 3-D solve.

A sweep, a descent, a refinement, a screening and a 3-D solve run in a thread of
their own and keep their own state (``running``, ``cancel``), because their page
polls that state and not the queue.  Two things happen in the queue that the state
never hears of:

* **Stop from the job list or from the Admin panel.**  ``jobs.cancel_run`` marks the
  run; a transient looks at that mark after every frame, a campaign looks only at its
  own ``cancel`` flag.  The answer was "cancelled" and the campaign went on for hours.
* **The queue never starts the work**: it was stopped while it waited behind another
  run, or the worker was being updated.  The route had already answered "started" and
  set ``running``; the thread ended, nobody took the flag back, so the page showed a
  run at 0 %, every new start was refused ("already running") and the update of the
  worker waited for a run that did not exist - until the next restart.

Both are answered here, one entry per kind of work, in the workspace of the run.
``jobs`` calls the hooks (``register_cancel_hook``, ``register_not_started_hook``);
``routes/jobs_api`` imports this module, so they are there whenever the queue is
served over HTTP.
"""
from __future__ import annotations

import logging
from typing import Dict, Optional, Tuple

from motor_ai_sim import jobs as _JOBS

log = logging.getLogger(__name__)

#: kind -> (its state, the state's lock, its Stop route) in ``routes/optimization.py``.  The screening has no Stop.
_CAMPAIGNS: Dict[str, Tuple[str, str, Optional[str]]] = {
    "optimizer.scan": ("_scan_state", "_scan_lock", "scan_cancel"),
    "optimizer.descent": ("_descent_state", "_descent_lock", "descent_cancel"),
    "optimizer.refine": ("_refine_state", "_refine_lock", "refine_cancel"),
    "optimizer.doe": ("_doe_state", "_doe_lock", None),
}
SOLVE_3D = "static3d.solve"
FLOW = "thermal.flow"
RUN_3D = "static3d.run"


def _stop_campaign(kind: str):
    def _hook(run_id: str) -> None:
        from motor_ai_sim.routes import optimization as _opt
        # Its own Stop: the flag, and the solver processes that are already running.
        getattr(_opt, _CAMPAIGNS[kind][2])(run_id)
    return _hook


def _campaign_not_started(kind: str):
    def _hook(run_id: str, reason: str) -> None:
        from motor_ai_sim.routes import optimization as _opt
        name, lock = _CAMPAIGNS[kind][0], _CAMPAIGNS[kind][1]
        state = getattr(_opt, name)
        with getattr(_opt, lock):
            here = str(state.get("run_id") or "")
            if not state.get("running") or (here and run_id and here != run_id):
                return                                  # another run of the same account has the state by now
            state.update(running=False, cancel=False, error=reason)
        log.info("%s %s never started: %s", kind, run_id, reason)
    return _hook


def _stop_3d(run_id: str) -> None:
    from motor_ai_sim.routes import static3d as _s3
    with _s3._solve_lock:
        state = _s3._solve_state.for_run(run_id)
        if state is not None:
            state["cancel"] = True


def _not_started_3d(run_id: str, reason: str) -> None:
    from motor_ai_sim.routes import static3d as _s3
    with _s3._solve_lock:
        state = _s3._solve_state.for_run(run_id)
        if state is not None and state.get("running"):
            state.update(running=False, cancel=False, phase="cancelled", message=reason)


def _stop_flow(run_id: str) -> None:
    from motor_ai_sim.flow_runs import runs
    try:
        runs.cancel(run_id)
    except KeyError:                                         # its folder is gone: nothing left to stop
        pass


def _flow_not_started(run_id: str, reason: str) -> None:
    from motor_ai_sim.flow_runs import runs
    runs.not_started(run_id, reason, cancelled=False)


def _stop_run(run_id: str) -> None:
    from motor_ai_sim.routes import field3d as _f3
    _f3._set(run_id, cancel=True)


def _run_not_started(run_id: str, reason: str) -> None:
    from motor_ai_sim.routes import field3d as _f3
    with _f3._lock:
        state = _f3._state.for_run(run_id)
        if state is not None and state.get("status") in _f3.BUSY:
            state.update(status="cancelled" if state.get("cancel") else "error", error=None if state.get("cancel") else reason)


for _kind, (_state, _lock, _stop) in _CAMPAIGNS.items():
    if _stop is not None:
        _JOBS.register_cancel_hook(_kind, _stop_campaign(_kind))
    _JOBS.register_not_started_hook(_kind, _campaign_not_started(_kind))
_JOBS.register_cancel_hook(SOLVE_3D, _stop_3d)
_JOBS.register_not_started_hook(SOLVE_3D, _not_started_3d)
_JOBS.register_cancel_hook(FLOW, _stop_flow)
_JOBS.register_not_started_hook(FLOW, _flow_not_started)
_JOBS.register_cancel_hook(RUN_3D, _stop_run)
_JOBS.register_not_started_hook(RUN_3D, _run_not_started)
