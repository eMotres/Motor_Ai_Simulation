"""How an API process asks the compute worker about itself (deploy stage 2).

Stdlib only, short timeouts, never raises: the worker being restarted must not turn an admin page into an error.  The
channel is authenticated with :func:`motor_ai_sim.roles.internal_headers` (an HMAC of the deployment's auth secret), so
nothing new lives in ``api.env`` and the worker's ``/api/worker/*`` routes stay closed to the outside (nginx does not
route them; the door only opens for loopback or this key).
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from motor_ai_sim import roles

log = logging.getLogger(__name__)

STATE_PATH = "/api/worker/state"
DRAIN_PATH = "/api/worker/drain"


class WorkerSilent(RuntimeError):
    """The compute worker did not answer.  "Nothing runs" and "nobody could be asked" are two different answers."""


def _call(method: str, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 2.0) -> Optional[Dict[str, Any]]:
    url = roles.worker_url() + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = dict(roles.internal_headers())
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:                  # noqa: S310 - fixed internal URL
            out = json.loads(r.read().decode("utf-8") or "{}")
            return out if isinstance(out, dict) else None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log.debug("worker %s %s failed: %s", method, path, exc)
        return None


def fetch_state(timeout: float = 2.0) -> Optional[Dict[str, Any]]:
    """The worker's ``/api/worker/state`` payload, or None when it cannot be reached."""
    return _call("GET", STATE_PATH, timeout=timeout)


def set_drain(on: bool, timeout: float = 5.0) -> Optional[Dict[str, Any]]:
    return _call("POST", DRAIN_PATH, {"on": bool(on)}, timeout=timeout)


def live_runs(timeout: float = 5.0) -> List[Dict[str, Any]]:
    """The queued and running computations that belong to a machine (``jobs.live_targets`` of the worker: kind, state, die, config).
    Raises :class:`WorkerSilent` when they cannot be read."""
    rows = (fetch_state(timeout=timeout) or {}).get("activity")
    if not isinstance(rows, list):
        raise WorkerSilent("the compute worker did not say what is running")
    return [r for r in rows if isinstance(r, dict)]


def stop_job(run_id: str, owner: str = "", timeout: float = 10.0) -> Dict[str, Any]:
    """Stop one job of the worker's queue (the Admin panel's button)."""
    out = _call("POST", STATE_PATH, {"stop": {"run_id": str(run_id), "owner": str(owner or "")}}, timeout=timeout)
    if not isinstance((out or {}).get("stop"), dict):
        raise WorkerSilent("the compute service did not answer - the job was not stopped")
    return out["stop"]
