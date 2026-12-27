"""WHO gets a core next?  (migration Stage 4)

WHY
===
Stages 1-3 made the *answers* per user: the config path, the disk stores, the
in-memory caches.  What is still one-per-server is the *machine*: sixteen cores,
128 GB, and a single solve that happily takes all of it.  Measured in this very
repo (``routes/optimization.py``, the worker-count note): a pool of ten pinned
workers stretched a 60 s eval to a 231 s median — six users pressing Run at the
same moment do not get six answers in a minute, they get six answers in twenty
and a server that looks hung to all of them.

``field_jobs._FifoGate`` already solved a small version of this for field views
in 2026-09-03: a ticket deque under one condition, FIFO by construction because
``threading.Semaphore``'s wake order is undefined.  This module generalises that
gate along the two axes it lacks — **priority** (an interactive transient must
not queue behind a four-hour optimizer campaign) and **fairness** (one account
must not hold every worker while three others wait).

THE BACKEND SEAM (the user's requirement, 2026-09-15)
-----------------------------------------------------
Today the queue is in-process; tomorrow the workers are *other machines* that
never touch this process's memory.  So the interface, not the implementation, is
the deliverable:

    a job = {run_id, workspace id, kind, request body, priority, owner}

Everything in that record is JSON.  Nothing in it is a Python object, a closure
or a file handle, because a Redis-backed worker on another host has to be able
to reconstitute the whole job from the record alone: it sets the workspace from
``ws_id``, looks ``kind`` up in :data:`HANDLERS`, calls it with ``body``, and
writes the answer into the per-workspace *disk* stores that Stage 2 gave every
workspace.  :class:`RedisQueue` is that contract, spelled out and unimplemented,
so the seam exists before it is needed and the in-process queue cannot quietly
grow an API that only works in one process.

TWO ADMISSION MODES, AND WHY THE DEFAULT IS THE BLOCKING ONE
------------------------------------------------------------
* **Blocking (default).**  The HTTP call waits in the queue and then solves, on
  the request's own thread, exactly as today.  The frontend polls progress and
  gets ``queued: true, position: 3`` while it waits.  Today's web keeps working
  with no change at all — which is the whole point, because the alternative is
  a Stage-4 that cannot ship until the frontend ships.
* **202 (``QUEUE_ASYNC=1``).**  The call returns ``202 {run_id, queued,
  position}`` immediately and a worker runs the job; the client polls
  ``GET /api/jobs/{run_id}`` for the progress and then the result.  This is the
  mode a Redis-backed deployment needs (there is no thread on this host to
  block), and it is why every admitted route is submitted with its whole body as
  a callable rather than a context manager — the same call site serves both.

  The blocking mode's one cost, stated out loud: a waiting request holds a
  thread of FastAPI's threadpool (40 by default).  With ``QUEUE_WORKERS=4`` and
  one running job per user that is a handful of threads, not forty — but it is
  the reason the 202 mode exists at all, and the number to watch first if polls
  ever go slow while the queue is deep.

WHERE THE FIELD-VIEW GATE STAYS
-------------------------------
``field_jobs`` keeps its own gate and its own dedupe (two in-flight requests
with the same cache key are ONE solve — something a generic queue cannot know).
What moves here is its ADMISSION RULE, as the :data:`Priority.FIELD` class with
the same ``SB_FIELD_MAX_CONCURRENT`` cap read from the same env var: a field
view is admitted against that cap and against nothing else, so a transient
holding the only worker slot still does not stop one, exactly as today.

RE-ENTRANCY IS NOT OPTIONAL
---------------------------
A coupled run calls ``get_fem_transient`` twelve times; a duty cycle calls the
coupled loop; an optimizer campaign calls both.  If the inner call re-entered
the queue it would wait for a slot its own caller is holding — a deadlock the
first time two users ran anything.  So admission is **per context**: a call that
is already inside an admitted job runs inline.  :data:`_IN_JOB` is that flag,
and a ContextVar for the same reason everything else here is one.

A RUN ID ALONE DOES NOT NAME A RUN
----------------------------------
The Simulate page numbers its runs 1, 2, 3 ... in every browser and sends the
number as ``run_id``, so two accounts are regularly at the same number.  An id
therefore always means "the run of the account that asks": inside a job it is
that job (:data:`_JOB`), in a request the caller's own run, and only then
somebody else's (an admin's view).  Stop, the slot of a running job, the record
and the machine a run is for all go by that rule.

WHAT DOES NOT CHANGE FOR THE SINGLE USER
-----------------------------------------
With ``WORKSPACES_ROOT`` unset (this workstation) the per-user fairness rule is
OFF: it is a rule *among users*, and with one user it would only throttle them.
Concurrency is then bounded by ``QUEUE_WORKERS`` alone, and field views keep
their own ``SB_FIELD_MAX_CONCURRENT`` gate untouched.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from abc import ABC, abstractmethod
from collections import OrderedDict
from contextlib import contextmanager
import contextvars
from contextvars import ContextVar
import dataclasses
from dataclasses import asdict, dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from motor_ai_sim import workspace as _WSP
from motor_ai_sim.json_store import atomic_write_text

log = logging.getLogger(__name__)

__all__ = [
    "Priority", "JobState", "JobRecord", "JobQueue", "InProcessQueue",
    "RedisQueue", "JobCancelled", "JobAccepted", "NotOwner",
    "queue", "reset_queue", "run_job", "admit", "queued",
    "cancel_run", "is_cancelled", "clear_cancelled", "current_run_id",
    "check_cancelled", "time_limit", "JobTimedOut", "ComputeNotHere", "WorkerDraining", "set_draining", "is_draining",
    "recover_stale_records", "live_targets", "schedule", "server_load", "recent_failures",
    "current_owner", "current_role", "priority_for",
    "new_run_id", "async_mode", "store_path",
    "HANDLERS", "register_handler", "register_cancel_hook", "register_not_started_hook",
    "ENV_WORKERS", "ENV_ASYNC", "ENV_PER_USER", "ENV_FIELD_LIMIT",
]

#: How many jobs may RUN at once on this host.  ``cores // 4`` because a single
#: solve already fans out across the machine internally: the measurement behind
#: the number is in ``routes/optimization.py`` (ten pinned workers → 60 s eval
#: became 231 s).  Four on the AX102, two on an AX42, and never less than one.
ENV_WORKERS = "QUEUE_WORKERS"
#: ``1`` → the 202 mode (see the module docstring).  Anything else → blocking.
ENV_ASYNC = "QUEUE_ASYNC"
#: How many jobs ONE workspace may have running at once.  Unset = 1 when
#: multi-user is on, unlimited when it is off (a rule among users is no rule
#: when there is one user).  ``0`` disables the rule explicitly.
ENV_PER_USER = "QUEUE_PER_USER"
#: The field-view class keeps the cap it has had since 2026-09-03, under its own
#: name, so ``field_jobs``' contract and this one cannot drift apart.
ENV_FIELD_LIMIT = "SB_FIELD_MAX_CONCURRENT"

#: What a job record file is called, per workspace.
JOBS_FILE = ".jobs.json"
#: How many finished records one workspace keeps on disk.
KEEP_RECORDS = 60
#: How many records this process keeps in memory.  Only a run that is OVER is ever dropped.
KEEP_IN_MEMORY = 512
#: Of the jobs of these kinds, all together, ONE runs at a time in this process, whoever started it: each may take as much memory
#: as the server has for such a run (``field3d.settings.limits``), and two of them would be the end of the worker.  The next one
#: waits like any other job and holds nothing while it does: no slot, and nobody behind it.
ONE_AT_A_TIME = frozenset({"static3d.run", "static3d.solve"})
#: A Stop also holds for a run of the same account and id that arrives after it: the request it overtook, or the next step of
#: the run that was stopped.  After this many seconds such an arrival is a new run (another browser at the same number).
STOP_HOLDS_S = 600.0


class Priority(IntEnum):
    """Lower runs first.  The order is the user's, and it is about ATTENTION.

    ``INTERACTIVE`` is a transient somebody is watching a bar for; ``FIELD`` is
    a view they opened; ``DUTY`` is a run they started and walked away from;
    ``CAMPAIGN`` is an optimizer sweep that will still be going at lunch.  A
    campaign that overtook a transient would be right by arrival order and wrong
    by every other measure.
    """

    INTERACTIVE = 0
    FIELD = 1
    DUTY = 2
    CAMPAIGN = 3


class JobState(str):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    #: A record that was RUNNING when the process died.  Not an error — nobody
    #: knows what happened to it — but it must never read as "still running",
    #: which is what a restored ``running`` record would say for ever.
    INTERRUPTED = "interrupted"


class JobCancelled(BaseException):
    """The job was cancelled while it waited.

    ``BaseException`` for the reason ``simulation._RunCancelled`` gives: a
    cancellation is a REQUEST, not an error, and the paths it travels are full
    of ``except Exception`` guards that exist to keep a broken callback from
    killing a solve.
    """


class NotOwner(Exception):
    """Somebody asked to cancel a run that is not theirs (→ 403)."""


class ComputeNotHere(Exception):
    """This process is the web-facing API of a two-process deployment and never runs a queued computation (→ 503).

    Deploy stage 2 (``MOTRES_ROLE=api``): nginx sends every computation route to the compute worker, so this is only
    reachable by a misrouted request or a code path that was not moved.  Refusing is the safe answer: a multi-hour job
    started in a process that is switched out by the next update would be lost.
    """


class WorkerDraining(Exception):
    """The compute worker is being updated: it finishes what it has and takes nothing new (→ 503, retry shortly)."""


class JobAccepted(Exception):
    """The 202 mode's answer: the job is queued, here is where to poll.

    An exception and not a return value because it must be able to leave a
    route from the middle of a call chain without every intermediate frame
    learning about the queue.
    """

    def __init__(self, record: "JobRecord") -> None:
        super().__init__(record.run_id)
        self.record = record
        #: The place at the moment it was accepted (a worker may start it before the answer is written).
        self.position = record.position

    def payload(self) -> Dict[str, Any]:
        return {"queued": True, "run_id": self.record.run_id,
                "position": self.position,
                "kind": self.record.kind,
                "poll": "/api/jobs/%s" % self.record.run_id}


@dataclass
class JobRecord:
    """One unit of work — and everything a worker on ANOTHER machine needs.

    Every field is JSON-serialisable on purpose (see the module docstring): the
    record *is* the wire format.  ``body`` is the request as the route received
    it, trimmed to what the handler needs; it is what a Redis worker replays.
    """

    run_id: str
    ws_id: str
    owner: str
    kind: str
    priority: int = int(Priority.DUTY)
    state: str = JobState.QUEUED
    body: Dict[str, Any] = field(default_factory=dict)
    queued_at: float = 0.0
    started_at: float = 0.0
    finished_at: float = 0.0
    error: str = ""
    #: 1-based place in the queue while QUEUED; 0 once it is running or over.
    position: int = 0
    #: Arrival order within this process — the FIFO half of the ordering.
    seq: int = 0
    #: Where it ran: ``""`` = this platform, else a user-owned compute node id
    #: (``compute_nodes``, docs/BYO_COMPUTE.md).
    node: str = ""
    #: The machine this run is FOR - ``{"die", "config"[, "duty"]}`` or ``{}`` (``run_target``: what the request named, else
    #: the workspace's loaded context).  Written once at registration; the project "live activity" reads it.
    target: Dict[str, str] = field(default_factory=dict)
    #: True when ``target`` is what the REQUEST named (a ``die`` / ``config`` in its body or query), False when it was only copied from the workspace's
    #: loaded context at registration: the first is an explicit machine, the second a guess (``coil_build.context_with_source``).
    target_named: bool = False
    #: Results of this run the take rule REFUSED to file (``run_recording.note_not_recorded``): ``[{code: take_required | held_by, message, holder, ...}]``.
    #: A parked (202) run answers long after its request is gone, so the refusal rides on the run's own record (``GET /api/jobs/{id}`` says it too).
    not_recorded: List[Dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> Dict[str, Any]:
        d = asdict(self)
        d.pop("seq", None)
        return d

    def public(self) -> Dict[str, Any]:
        """What ``GET /api/jobs`` prints, progress merged in by the route."""
        out = self.to_json()
        out["elapsed_s"] = round(
            (self.finished_at or time.time()) - self.started_at, 1
        ) if self.started_at else 0.0
        out["waited_s"] = round(
            (self.started_at or time.time()) - self.queued_at, 1
        ) if self.queued_at else 0.0
        out["where"] = ("node:%s" % self.node) if self.node else "platform"
        return out


# ─────────────────────────────────────────────────────────────────────────────
#  Environment
# ─────────────────────────────────────────────────────────────────────────────

def _int_env(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, "")).strip() or default)
    except (TypeError, ValueError):
        return default


def default_workers() -> int:
    """``QUEUE_WORKERS``, else ``max(1, cores // 4)``.  Read per call.

    With the solve pool on (``SOLVE_POOL=1``) the solves of admitted jobs run
    in pool processes that the pool itself bounds (``QUEUE_PROCS``), so the
    unset default follows the pool: as many jobs as there are process slots.
    An explicit ``QUEUE_WORKERS`` still wins.
    """
    n = _int_env(ENV_WORKERS, 0)
    if n > 0:
        return n
    try:
        cores = os.cpu_count() or 4
    except Exception:                                   # noqa: BLE001
        cores = 4
    try:
        from motor_ai_sim import solve_pool as _SP
        if _SP.enabled():
            return max(1, cores // 4, _SP.default_procs())
    except Exception:                                   # noqa: BLE001
        pass
    return max(1, cores // 4)


def async_mode() -> bool:
    """Is the 202 mode on?  Read PER CALL so a test can flip it."""
    return str(os.environ.get(ENV_ASYNC, "")).strip() in ("1", "true", "yes", "on")


def _field_limit() -> int:
    return max(1, _int_env(ENV_FIELD_LIMIT, 2))


def _per_user_limit() -> int:
    """How many jobs one workspace may run at once.  0 = no rule.

    Unset: 1 when ``WORKSPACES_ROOT`` is set, 0 otherwise.  That default is the
    promise at the bottom of the module docstring — fairness is a rule AMONG
    users, and applying it to a single-user workstation would only make the
    owner's own second solve wait for their first.
    """
    raw = str(os.environ.get(ENV_PER_USER, "")).strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return 1 if _WSP.workspaces_root() is not None else 0


def store_path() -> Path:
    """``<ws>/.jobs.json`` — the job records of the workspace of THIS call."""
    return Path(str(_WSP.root())) / JOBS_FILE


# ─────────────────────────────────────────────────────────────────────────────
#  Who is asking
# ─────────────────────────────────────────────────────────────────────────────

def current_owner() -> str:
    """The identity a job belongs to, for the ownership check on cancel.

    The signed-in e-mail when there is one; the workspace id otherwise (which
    for a single-user install is the string ``process`` — one owner, every job
    is theirs, and the check is a tautology exactly as it should be).
    """
    try:
        who = _WSP.caller() or {}
        ident = str(who.get("id") or "").strip()
        if ident:
            return ident
    except Exception:                                   # noqa: BLE001
        pass
    try:
        return _WSP.workspace().id
    except Exception:                                   # noqa: BLE001
        return _WSP.PROCESS_WS_ID


def current_role() -> str:
    """The role of the caller this job belongs to, or ``""`` outside a request.

    ``""`` on purpose and not ``"user"``: a direct call (a test, a CLI run, the
    migration script) has no role to be demoted by, and guessing the lowest one
    would quietly reorder work nobody is queueing against.
    """
    try:
        who = _WSP.caller() or {}
        return str(who.get("role") or "").strip().lower()
    except Exception:                                   # noqa: BLE001
        return ""


#: Roles with no claim on the front of the queue.  ``user`` is what every
#: invited and every self-registered account starts as, ``engineer`` is a user with the simulation UI (it queues like one); ``anon`` can only appear
#: on a host that still has the public exhibit open.
_BASE_ROLES = frozenset({"user", "oem", "engineer", "anon"})
#: The job KINDS that are somebody's campaign — matched on the family (the part
#: before the first dot), so ``optimizer.scan`` / ``optimizer.doe`` /
#: ``optimizer.descent`` need no list to maintain.
_CAMPAIGN_FAMILIES = frozenset({"optimizer", "pipeline", "sweep"})


def priority_for(kind: str, role: str,
                 requested: Priority = Priority.DUTY) -> Priority:
    """The class one job actually gets — the role's half of admission.

    The rule (Stage 10): a non-admin account's optimizer run is a CAMPAIGN and
    everything else it submits is at best a DUTY.  ``admin`` keeps the class the
    route asked for, INTERACTIVE included, so an operator's transient still
    goes in front of the bar they are watching.

    It never promotes: a campaign stays a campaign whoever submits it, which is
    why the non-optimizer answer is a ``max`` and not a constant.  An unknown or
    empty role is left alone (see :func:`current_role`).
    """
    r = str(role or "").strip().lower()
    if r not in _BASE_ROLES:
        return Priority(int(requested))
    family = str(kind or "").split(".", 1)[0].strip().lower()
    if family in _CAMPAIGN_FAMILIES:
        return Priority.CAMPAIGN
    return Priority(max(int(requested), int(Priority.DUTY)))


def new_run_id(prefix: str = "run") -> str:
    """A server-side run id, for a client that sent none.

    Every run has one from now on: it is what progress, cancel and the job list
    are all keyed by, and a client that does not send one must not thereby lose
    the ability to watch or stop its own solve.
    """
    return "%s-%s" % (prefix, uuid.uuid4().hex[:12])


# ─────────────────────────────────────────────────────────────────────────────
#  The kind → handler table (the Redis contract's other half)
# ─────────────────────────────────────────────────────────────────────────────

#: ``kind`` -> ``handler(body: dict) -> Any``.  A worker process that pulled a
#: record off Redis has nothing but the record; this is how it finds the work.
HANDLERS: "Dict[str, Callable[[Dict[str, Any]], Any]]" = {}
#: ``compute_nodes.remote_router`` once that module is imported: called with a
#: fresh record, returns True when the job went to one of the owner's nodes.
REMOTE_ROUTER: "Optional[Callable[[JobRecord], bool]]" = None


def _region_router(rec: "JobRecord") -> bool:
    """Cross-region compute (docs/regions/DESIGN.md section 9): True when the job went to the other region's server.
    One environment read when ``MOTRES_CROSS_REGION_COMPUTE`` is not ``1`` - the default - and nothing else is imported."""
    if str(os.environ.get("MOTRES_CROSS_REGION_COMPUTE", "")).strip().lower() not in ("1", "true", "yes", "on"):
        return False
    try:
        from motor_ai_sim.regions import foreign as _foreign
        return bool(_foreign.route(rec))
    except Exception:                                   # noqa: BLE001 - the job simply runs here
        log.warning("cross-region routing failed; the job runs here", exc_info=True)
        return False


#: Called with a fresh record of a kind that has a handler (after the owner's own nodes were offered it); True = it was sent
#: to the peer region (``regions/foreign.py``).  Replaceable by a test.
REGION_ROUTER: "Optional[Callable[[JobRecord], bool]]" = _region_router
#: ``kind`` -> ``hook(run_id)``, called ONCE when a RUNNING job of that kind is
#: cancelled, in the workspace of that job.  The optimizer's subprocess killer and
#: static3d's cancel flag hang here (``campaign_hooks``), so
#: ``POST /api/jobs/{run_id}/cancel`` reaches them without this module importing a
#: single route.
_CANCEL_HOOKS: "Dict[str, Callable[[str], None]]" = {}
#: ``kind`` -> ``hook(run_id, reason)``: a BACKGROUND job (:func:`admit`) ended before its work began - stopped while it
#: waited, or refused by the queue.  Its route has answered "started" long ago, so somebody has to say that nothing runs.
_NOT_STARTED_HOOKS: "Dict[str, Callable[[str, str], None]]" = {}


#: Set by ``POST /api/worker/drain`` (deploy stage 2): no NEW job is admitted; queued and running ones finish.
_DRAINING = threading.Event()


def set_draining(on: bool) -> bool:
    """Start / stop draining; returns the new state."""
    if on:
        _DRAINING.set()
    else:
        _DRAINING.clear()
    return _DRAINING.is_set()


def is_draining() -> bool:
    return _DRAINING.is_set()


def _admission_guard() -> None:
    """Refuse a NEW submission in a process that must not take one (see :class:`ComputeNotHere`, :class:`WorkerDraining`)."""
    from motor_ai_sim import roles as _roles
    if not _roles.serves_compute():
        raise ComputeNotHere("this is the API process - computations run on the compute worker")
    if _DRAINING.is_set():
        raise WorkerDraining("the compute service is being updated - try again in a minute")


def register_handler(kind: str, fn: Callable[[Dict[str, Any]], Any]) -> None:
    HANDLERS[str(kind)] = fn


def register_cancel_hook(kind: str, fn: Callable[[str], None]) -> None:
    _CANCEL_HOOKS[str(kind)] = fn


def register_not_started_hook(kind: str, fn: Callable[[str, str], None]) -> None:
    _NOT_STARTED_HOOKS[str(kind)] = fn


def _tell_not_started(kind: str, run_id: str, exc: BaseException) -> None:
    hook = _NOT_STARTED_HOOKS.get(str(kind))
    if hook is None:
        return
    why = ("stopped before it started" if isinstance(exc, JobCancelled)
           else str(getattr(exc, "detail", "") or exc) or type(exc).__name__)
    try:
        hook(str(run_id or ""), why)
    except Exception as err:                            # noqa: BLE001
        log.warning("%s %s never started, and its page could not be told: %s", kind, run_id, err)


# ─────────────────────────────────────────────────────────────────────────────
#  The interface
# ─────────────────────────────────────────────────────────────────────────────

class JobQueue(ABC):
    """What a queue must do, whatever is behind it.

    Five methods, and they are the five things the API process asks of a queue
    it cannot see inside: put work in, ask about one job, stop one job, list a
    user's jobs, and — for a worker, which today is a thread and tomorrow is a
    process on another host — run the loop that drains it.
    """

    @abstractmethod
    def submit(self, record: JobRecord,
               work: Optional[Callable[[], Any]] = None,
               block: Optional[bool] = None) -> Any:
        """Queue ``record``.

        ``block`` (default: not :func:`async_mode`) runs ``work`` on the calling
        thread once the queue admits it and returns its result.  Otherwise the
        job is parked and :class:`JobAccepted` is raised with the record and its
        queue position.
        """

    @abstractmethod
    def status(self, run_id: str) -> Optional[JobRecord]:
        """The record for ``run_id``, or ``None``."""

    @abstractmethod
    def cancel(self, run_id: str, requester: str = "",
               is_admin: bool = False) -> Dict[str, Any]:
        """Stop ``run_id``.  Raises :class:`NotOwner` unless it is the
        requester's own run (or the requester is an admin)."""

    @abstractmethod
    def list_for_owner(self, owner: str, limit: int = 50,
                       is_admin: bool = False) -> List[JobRecord]:
        """This caller's jobs, newest first.  An admin sees everyone's."""

    @abstractmethod
    def worker_loop(self, stop: Optional[threading.Event] = None) -> None:
        """Drain the queue until ``stop`` is set.  In-process this is a thread;
        under Redis it is the whole body of a worker process."""

    # ── not abstract: only a queue that hands out admission needs it ─────────
    def finish(self, record: JobRecord, state: str, error: str = "") -> None:
        """Release the slot of a job the CALLER ran itself (:func:`admit`).

        The background-thread shape: ``submit`` admits, the caller's own thread
        does the work, and this hands the slot back.  A remote queue whose
        workers own the whole lifecycle never needs it, which is why it has a
        default and is not part of the abstract contract.
        """
        raise NotImplementedError("this queue does not hand out admission")

    def held_back(self, record: JobRecord) -> bool:
        """Does this job wait for another one of the kinds in :data:`ONE_AT_A_TIME`?  Not whose that one is: it may be another account's."""
        return False


# ─────────────────────────────────────────────────────────────────────────────
#  Re-entrancy + the run id of the call in flight
# ─────────────────────────────────────────────────────────────────────────────

#: Set for the duration of one admitted job.  A nested solve sees it and runs
#: inline — see RE-ENTRANCY in the module docstring.
_IN_JOB: "ContextVar[Optional[str]]" = ContextVar("motor_ai_sim_in_job",
                                                  default=None)


#: The RECORD of that job.  Its run id alone would not do: another account may be
#: at the same number (see the module docstring).
_JOB: "ContextVar[Optional[JobRecord]]" = ContextVar("motor_ai_sim_job_record",
                                                     default=None)


def current_run_id() -> Optional[str]:
    """The run id of the admitted job this call is inside, if any."""
    return _IN_JOB.get()


def _asking_owner() -> str:
    """The account a bare run id is about in this call: the job's own inside a job, else the caller's."""
    rec = _JOB.get()
    return str(rec.owner) if rec is not None else current_owner()


# ─────────────────────────────────────────────────────────────────────────────
#  The in-process implementation
# ─────────────────────────────────────────────────────────────────────────────

class _Waiter:
    """One blocked caller (blocking mode) or one parked job (202 mode)."""

    __slots__ = ("record", "work", "ws", "who", "ctx", "claimed", "done",
                 "result", "error")

    def __init__(self, record: JobRecord,
                 work: Optional[Callable[[], Any]] = None) -> None:
        self.record = record
        self.work = work
        self.ws = None          # the Workspace a parked job must be run in
        self.who = None
        self.ctx = None         # a parked job's copy of the submitter's context
        self.claimed = False
        self.done = threading.Event()
        self.result: Any = None
        self.error: Optional[BaseException] = None


class InProcessQueue(JobQueue):
    """Priority + FIFO + one-running-job-per-user, on this host's threads.

    THE ORDERING, in one place, because it is the whole design:

      1. a job whose CLASS has no free slot is not a candidate.  Field views
         count against ``SB_FIELD_MAX_CONCURRENT`` and against nothing else —
         that gate is machine-wide and predates this queue; everything else
         counts against ``QUEUE_WORKERS``;
      2. a job whose WORKSPACE already has ``per_user`` jobs running is not a
         candidate (fairness; off for a single-user install);
      3. a job of a kind in :data:`ONE_AT_A_TIME` is not a candidate while
         another one of these runs, whoever started it;
      4. among what is left: lowest :class:`Priority` first; then the workspace
         that has STARTED the fewest jobs (round robin among waiting users, so
         one account cannot hold the queue by submitting fastest); then arrival
         order, which is what makes it FIFO within a priority for one user.

    Rule 4's middle term is the difference between this and ``_FifoGate``: pure
    FIFO gives the whole machine to whoever queued a hundred evals first.
    """

    def __init__(self, workers: Optional[int] = None,
                 field_limit: Optional[int] = None,
                 per_user: Optional[int] = None,
                 persist: bool = True) -> None:
        self._cv = threading.Condition()
        self._workers = int(workers) if workers else 0
        self._field_limit = int(field_limit) if field_limit else 0
        self._per_user = per_user
        self._persist = bool(persist)
        self._waiting: "List[_Waiter]" = []
        #: Both by ARRIVAL NUMBER (``seq``), never by run id: two accounts may use the same id at the same moment, and a
        #: map by id made the second hide the first (its slot, its record, its Stop).
        self._running: "Dict[int, JobRecord]" = {}
        self._records: "OrderedDict[int, JobRecord]" = OrderedDict()
        self._served: "Dict[str, int]" = {}
        #: ``(owner, run id)`` -> when Stop was pressed.  ``("", id)`` = an internal stop that names no account.
        self._cancelled: "OrderedDict[Tuple[str, str], float]" = OrderedDict()
        #: The live jobs whose cancel hook has run.
        self._hooked: "set" = set()
        #: seq -> the workspace of a live job, held (``WorkspaceState.hold``) so that its memory is not evicted under the work.
        self._spaces: "Dict[int, Any]" = {}
        #: ws_id -> the rows an earlier process of this server left in the file.
        self._left: "Dict[str, List[Dict[str, Any]]]" = {}
        #: One writer of record files at a time.  Taken BEFORE ``_cv``, never inside it.
        self._file_lock = threading.Lock()
        self._seq = 0
        self._threads: "List[threading.Thread]" = []
        self._stop = threading.Event()
        #: ws_id -> that workspace's ROOT, as a string.  Why a path and not the
        #: Workspace: :meth:`_save` runs on whatever thread finished the job,
        #: and in the 202 mode that is a worker thread whose ContextVar is empty
        #: — ``store_path()`` there would resolve to the PROCESS workspace and
        #: file one account's job records under another's.  A path is also the
        #: thing that must not keep an evicted workspace's caches alive.
        self._roots: Dict[str, str] = {}

    # ── knobs, read per call so a test can move them ─────────────────────────
    @property
    def workers(self) -> int:
        return self._workers if self._workers > 0 else default_workers()

    @property
    def field_limit(self) -> int:
        return self._field_limit if self._field_limit > 0 else _field_limit()

    @property
    def per_user(self) -> int:
        return _per_user_limit() if self._per_user is None else int(self._per_user)

    # ── the scheduler ────────────────────────────────────────────────────────
    def _running_counts(self):
        n_field = sum(1 for r in self._running.values()
                      if r.priority == int(Priority.FIELD))
        per_ws: Dict[str, int] = {}
        for r in self._running.values():
            if r.priority != int(Priority.FIELD):
                per_ws[r.ws_id] = per_ws.get(r.ws_id, 0) + 1
        return n_field, len(self._running) - n_field, per_ws

    def _order_key(self, w: _Waiter):
        return (w.record.priority, self._served.get(w.record.ws_id, 0),
                w.record.seq)

    def _one_of_them_runs(self) -> bool:
        return any(r.kind in ONE_AT_A_TIME for r in self._running.values())

    def held_back(self, record: JobRecord) -> bool:
        with self._cv:
            return record.state == JobState.QUEUED and record.kind in ONE_AT_A_TIME and self._one_of_them_runs()

    def _candidates(self) -> "List[_Waiter]":
        """Every waiter that COULD start right now, best first.

        Capacity is re-checked as the list is walked so the answer describes a
        whole admission round, not just its first step: that is what lets one
        ``notify_all`` start two field views and one transient together.
        """
        n_field, n_other, per_ws = self._running_counts()
        per_user = self.per_user
        workers = self.workers
        field_limit = self.field_limit
        alone = self._one_of_them_runs()
        out: List[_Waiter] = []
        for w in sorted(self._waiting, key=self._order_key):
            if w.claimed or (alone and w.record.kind in ONE_AT_A_TIME):
                continue
            is_field = w.record.priority == int(Priority.FIELD)
            if is_field:
                if n_field >= field_limit:
                    continue
            else:
                if n_other >= workers:
                    continue
                if per_user and per_ws.get(w.record.ws_id, 0) >= per_user:
                    continue
            out.append(w)
            alone = alone or w.record.kind in ONE_AT_A_TIME
            if is_field:
                n_field += 1
            else:
                n_other += 1
                per_ws[w.record.ws_id] = per_ws.get(w.record.ws_id, 0) + 1
        return out

    def _positions_locked(self) -> None:
        """Re-number every waiting job.  1 = next."""
        for i, w in enumerate(sorted(self._waiting, key=self._order_key), 1):
            w.record.position = i

    def _start_locked(self, w: _Waiter) -> None:
        w.claimed = True
        try:
            self._waiting.remove(w)
        except ValueError:                              # pragma: no cover
            pass
        rec = w.record
        rec.state = JobState.RUNNING
        rec.started_at = time.time()
        rec.position = 0
        self._running[rec.seq] = rec
        self._served[rec.ws_id] = self._served.get(rec.ws_id, 0) + 1
        self._positions_locked()

    def _finish_locked(self, rec: JobRecord, state: str, error: str = "") -> None:
        self._running.pop(rec.seq, None)
        self._hooked.discard(rec.seq)
        space = self._spaces.pop(rec.seq, None)
        if space is not None:
            space.state.let_go()
        rec.state = state
        rec.error = str(error or "")[:400]
        rec.finished_at = time.time()
        rec.position = 0
        self._positions_locked()

    # ── records ──────────────────────────────────────────────────────────────
    @staticmethod
    def _over(rec: JobRecord) -> bool:
        return rec.state not in (JobState.QUEUED, JobState.RUNNING)

    def _remember(self, rec: JobRecord) -> None:
        """Keep the record.  What is dropped for it is OVER: an earlier run of the same account and id, or the oldest of a
        full table.  A live record is never dropped - its Stop, its progress and its machine are looked up here."""
        for seq, old in list(self._records.items()):
            if self._over(old) and old.run_id == rec.run_id and old.owner == rec.owner and old.ws_id == rec.ws_id:
                self._records.pop(seq, None)
        self._records[rec.seq] = rec
        surplus = len(self._records) - KEEP_IN_MEMORY
        if surplus > 0:
            for seq in [s for s, r in self._records.items() if self._over(r)][:surplus]:
                self._records.pop(seq, None)

    def _named(self, run_id: str) -> "List[JobRecord]":
        """Every record with this run id, newest first."""
        return [r for r in reversed(self._records.values()) if r.run_id == run_id]

    def _meant(self, run_id: str, who: str) -> Optional[JobRecord]:
        """The run this id means to ``who``: the own one first, then a live one, then the newest."""
        same = self._named(run_id)
        return min(same, key=lambda r: (str(r.owner) != who, self._over(r))) if same else None

    def _stopped(self, rec: JobRecord) -> bool:
        return ((str(rec.owner), rec.run_id) in self._cancelled
                or ("", rec.run_id) in self._cancelled)

    def _drop_old_stop(self, rec: JobRecord) -> None:
        """A new run is not stopped by the Stop of a run that is long over (``STOP_HOLDS_S``)."""
        now = time.time()
        for key in ((str(rec.owner), rec.run_id), ("", rec.run_id)):
            at = self._cancelled.get(key)
            if at is None or now - at <= STOP_HOLDS_S:
                continue
            if any(not self._over(r) and (not key[0] or str(r.owner) == key[0]) for r in self._named(rec.run_id)):
                continue                                # it is still stopping: the mark is its own
            self._cancelled.pop(key, None)

    # ── submit ───────────────────────────────────────────────────────────────
    def submit(self, record: JobRecord,
               work: Optional[Callable[[], Any]] = None,
               block: Optional[bool] = None) -> Any:
        if block is None:
            block = not async_mode()
        if work is None and not block:
            raise ValueError("the 202 mode needs a work callable")
        _admission_guard()

        w = _Waiter(record, work)
        accepted: Optional[JobAccepted] = None
        space = None
        try:
            # Remembered HERE, on the submitter's thread, because this is the
            # last moment the workspace is certainly resolvable: ``_save`` may
            # run on a worker thread whose context is empty.
            here = _WSP.workspace()
            self._roots[record.ws_id] = str(here.root)
            here.state.hold()                           # before the job is in the queue: nothing below may fail half way
            space = here
        except Exception:                               # noqa: BLE001
            pass
        with self._cv:
            self._seq += 1
            record.seq = self._seq
            record.queued_at = record.queued_at or time.time()
            record.state = JobState.QUEUED
            self._drop_old_stop(record)
            self._waiting.append(w)
            self._remember(record)
            if space is not None:
                self._spaces[record.seq] = space
            self._positions_locked()
            if not block:
                # The parked job must be run in the SUBMITTER's workspace and
                # as the submitter — a worker thread starts with an empty
                # context and would otherwise solve the owner's machine.
                w.ws = _WSP.workspace()
                w.who = _WSP.caller()
                # ...and in a COPY of the submitter's whole context, taken
                # here.  A ``job-worker`` thread is long-lived: a ContextVar a
                # job sets in the thread's own context (the transient route
                # sets its ``mat=`` override in its body) stayed set for the
                # NEXT job that thread ran, and the request's own vars (the
                # router dependency's ``mat=``, record / dry-run) never reached
                # the work at all.  Same rule as
                # ``workspace.WorkspaceThreadPoolExecutor``: one fresh copy per
                # job, never one context shared by two.
                w.ctx = contextvars.copy_context()
                accepted = JobAccepted(record)
                self._ensure_workers()
            self._cv.notify_all()
        if accepted is not None:
            self._save(record.ws_id)                    # not under ``_cv``: see ``_file_lock``
            raise accepted

        # Blocking mode: this thread IS the worker.  Wait for our turn.
        try:
            self._await_turn(w)
        except JobCancelled:
            raise
        except BaseException as exc:                    # noqa: BLE001
            with self._cv:                              # a caller that leaves takes its place in the queue with it
                if w in self._waiting:
                    self._waiting.remove(w)
                self._finish_locked(record, JobState.FAILED, repr(exc))
                self._cv.notify_all()
            raise
        finally:
            self._save(record.ws_id)
        if work is None:
            return None
        return self._run_admitted(w, inline=True)

    def _await_turn(self, w: _Waiter) -> None:
        with self._cv:
            while True:
                if self._stopped(w.record):
                    self._finish_locked(w.record, JobState.CANCELLED)
                    try:
                        self._waiting.remove(w)
                    except ValueError:
                        pass
                    self._cv.notify_all()
                    raise JobCancelled(w.record.run_id)
                # ``_candidates`` describes a whole admission ROUND, not just
                # its first step, so "am I in it" is the right question: with
                # four free slots the first four waiters all start on one
                # ``notify_all`` instead of one per finished job.
                if any(c is w for c in self._candidates()):
                    self._start_locked(w)
                    self._cv.notify_all()
                    return
                self._cv.wait(timeout=1.0)

    def _run_admitted(self, w: _Waiter, inline: bool) -> Any:
        """Run an ALREADY-ADMITTED job and release its slot (metered)."""
        from motor_ai_sim import job_usage as _USAGE
        meter = _USAGE.start(w.record)
        try:
            return self._run_admitted_inner(w, inline)
        finally:
            _USAGE.finish(meter, w.record.state)

    def _run_admitted_inner(self, w: _Waiter, inline: bool) -> Any:
        rec = w.record

        def _body():
            with _WSP.use_workspace(w.ws) if (not inline and w.ws is not None) \
                    else _nullctx():
                with _WSP.use_caller(w.who) if (not inline and w.who is not None) \
                        else _nullctx():
                    with _job_context(rec):
                        out = w.work()
                        try:                                    # what the take rule refused to file during this run (the request's list, copied by reference)
                            from motor_ai_sim import run_recording as _rr
                            rec.not_recorded = _rr.not_recorded()
                        except Exception:                       # noqa: BLE001 - bookkeeping never fails a run
                            pass
                        return out

        try:
            # A parked job (202 mode) runs in ITS submitter's context copy, so
            # nothing it sets outlives it on this worker thread; a blocking
            # caller is already in its own request's context.
            w.result = (w.ctx.run(_body) if (not inline and w.ctx is not None)
                        else _body())
        except JobCancelled:
            with self._cv:
                self._finish_locked(rec, JobState.CANCELLED)
                self._cv.notify_all()
            self._save(rec.ws_id)
            w.done.set()
            raise
        except BaseException as exc:                    # noqa: BLE001
            w.error = exc
            with self._cv:
                self._finish_locked(rec, JobState.FAILED, repr(exc))
                self._cv.notify_all()
            self._save(rec.ws_id)
            w.done.set()
            raise
        else:
            with self._cv:
                state = JobState.CANCELLED if self._stopped(rec) else JobState.DONE
                self._finish_locked(rec, state)
                self._cv.notify_all()
            self._save(rec.ws_id)
            if state == JobState.DONE:
                _note_duration(rec)
            w.done.set()
            return w.result

    # ── the workers (202 mode only) ──────────────────────────────────────────
    def _ensure_workers(self) -> None:
        alive = [t for t in self._threads if t.is_alive()]
        self._threads = alive
        want = self.workers + self.field_limit
        while len(self._threads) < want:
            t = threading.Thread(target=self.worker_loop, daemon=True,
                                 name="job-worker-%d" % (len(self._threads) + 1))
            self._threads.append(t)
            t.start()

    def worker_loop(self, stop: Optional[threading.Event] = None) -> None:
        """Take parked jobs and run them.  The Redis worker's shape, in a thread.

        It only ever claims a job that was submitted with ``block=False``: a
        blocking caller is its own worker and is waiting on the same condition.
        """
        stop = stop or self._stop
        while not stop.is_set():
            w = None
            with self._cv:
                for cand in self._candidates():
                    if cand.work is not None and cand.ws is not None:
                        self._start_locked(cand)
                        w = cand
                        break
                if w is None:
                    self._cv.wait(timeout=0.25)
                    continue
                self._cv.notify_all()
            try:
                self._run_admitted(w, inline=False)
            except BaseException:                       # noqa: BLE001
                pass                                    # recorded on the job

    # ── the rest of the interface ────────────────────────────────────────────
    def finish(self, record: JobRecord, state: str, error: str = "") -> None:
        with self._cv:
            self._finish_locked(record, state, error)
            self._cv.notify_all()
        self._save(record.ws_id)

    def status(self, run_id: str) -> Optional[JobRecord]:
        rid = str(run_id)
        inside = _JOB.get()
        if inside is not None and inside.run_id == rid:
            return inside
        who = _asking_owner()
        with self._cv:
            rec = self._meant(rid, who)
        if rec is not None and str(rec.owner) == who:
            return rec
        # Not one of the caller's in memory: his own earlier run on disk still comes before somebody else's.
        return self._load_one(rid) or rec

    def result(self, run_id: str) -> Any:
        """The answer of a finished 202-mode job, if this process still holds it."""
        with self._cv:
            for w in list(self._waiting):
                if w.record.run_id == run_id:
                    return w.result
        return None

    def cancel(self, run_id: str, requester: str = "",
               is_admin: bool = False) -> Dict[str, Any]:
        rid = str(run_id or "")
        if not rid:
            return {"cancelled": False, "run_id": "", "found": False}
        inside = _JOB.get()
        # From INSIDE a job (the coupled loop and the transient it drives) and from its own cancel hook the id means that job.
        who = (str(inside.owner) if inside is not None and (inside.run_id == rid or not requester)
               else str(requester or ""))
        old: Optional[JobRecord] = None
        with self._cv:
            same = self._named(rid)
            hit = [r for r in same if who and str(r.owner) == who]
            if not hit and (is_admin or not requester):
                hit = [r for r in same if not self._over(r)] or same[:1]
        if not hit:
            old = self._load_one(rid)                   # an earlier run, in the caller's own file
            if old is not None and (is_admin or not requester or str(old.owner) == who):
                hit = [old]
        foreign = not hit and (bool(same) or old is not None)
        with self._cv:
            # Also when nothing is known by this id: the Stop may have overtaken the request it is meant for.
            now = time.time()
            for owner in ({str(r.owner) for r in hit} or {who}):
                self._cancelled[(owner, rid)] = now
                self._cancelled.move_to_end((owner, rid))
            while len(self._cancelled) > 256:
                self._cancelled.popitem(last=False)
            for w in [w for w in self._waiting if any(w.record is r for r in hit)]:
                self._waiting.remove(w)
                self._finish_locked(w.record, JobState.CANCELLED)
            hooks = [(r, self._spaces.get(r.seq)) for r in hit
                     if r.state == JobState.RUNNING and r.kind in _CANCEL_HOOKS and r.seq not in self._hooked]
            # Marked BEFORE they are called: a hook that stops the run through this very function (the transient's does) must
            # not call itself again.  Until 2026-12-24 every Stop of a running transient recursed to the interpreter's limit.
            self._hooked.update(r.seq for r, _space in hooks)
            self._cv.notify_all()
        if foreign:
            raise NotOwner(rid)
        for r, space in hooks:
            which = _JOB.set(r)                         # in the hook this id is THIS record, whoever pressed Stop
            try:
                with _WSP.use_workspace(space) if space is not None else _nullctx():
                    _CANCEL_HOOKS[r.kind](rid)
            except Exception as exc:                    # noqa: BLE001
                log.warning("cancel hook for %s failed: %s", r.kind, exc)
            finally:
                _JOB.reset(which)
        for ws_id in {r.ws_id for r in hit if r.seq}:
            self._save(ws_id)
        return {"cancelled": True, "run_id": rid, "found": bool(hit)}

    def is_cancelled(self, run_id: str) -> bool:
        rid = str(run_id or "")
        if not rid:
            return False
        with self._cv:
            if not self._cancelled:
                return False
            names = {owner for owner, r in self._cancelled if r == rid}
        if not names:
            return False
        who = _asking_owner()
        if who in names or "" in names:
            return True
        # Another account stopped ITS run with this id.  That is an answer only for a caller that has no such run itself (a solver
        # thread that carries no identity): better one stop too many there than a Stop that nobody hears.
        with self._cv:
            return not any(str(r.owner) == who for r in self._named(rid))

    def clear_cancelled(self, run_id: str = "") -> None:
        with self._cv:
            if run_id:
                for key in [k for k in self._cancelled if k[1] == str(run_id)]:
                    self._cancelled.pop(key, None)
            else:
                self._cancelled.clear()

    def list_for_owner(self, owner: str, limit: int = 50,
                       is_admin: bool = False) -> List[JobRecord]:
        with self._cv:
            live = list(self._records.values())
        seen = {(str(r.owner), r.run_id) for r in live}
        for r in self._load_all():
            if (str(r.owner), r.run_id) not in seen:
                live.append(r)
                seen.add((str(r.owner), r.run_id))
        if not is_admin:
            live = [r for r in live if str(r.owner) == str(owner)]
        live.sort(key=lambda r: (r.queued_at, r.seq), reverse=True)
        return live[:max(1, int(limit))]

    def live_records(self) -> "List[JobRecord]":
        """Copies of every RUNNING and QUEUED record of this process (all workspaces), running first.  With their ``seq``: it
        is what tells two runs at the same number apart (:func:`schedule`)."""
        with self._cv:
            running = sorted(self._running.values(), key=lambda r: r.started_at)
            waiting = [w.record for w in sorted(self._waiting, key=self._order_key)]
            return [JobRecord(**asdict(r)) for r in running + waiting]

    def failed_records(self, since: float) -> "List[JobRecord]":
        """Copies of the FAILED records of this process that ended after ``since`` (epoch seconds), newest first."""
        with self._cv:
            recs = [r for r in self._records.values() if r.state == JobState.FAILED and r.finished_at >= since]
            recs.sort(key=lambda r: r.finished_at, reverse=True)
            return [JobRecord(**{k: v for k, v in asdict(r).items() if k != "seq"}) for r in recs]

    def schedule_inputs(self) -> Dict[str, Any]:
        """Everything :func:`job_eta.simulate` needs to replay this scheduler, as plain data (no ids leave the process).

        ``runs`` are the RUNNING and QUEUED records of every workspace (``ws`` is the workspace id, used only to count the
        accounts; ``owner`` finds the run's own progress bar); ``env`` is the scheduler's own knobs and the per-workspace START
        counters of rule 4.
        """
        with self._cv:
            runs = [{"run_id": r.run_id, "owner": r.owner, "state": "running", "priority": int(r.priority), "ws": r.ws_id, "seq": r.seq,
                     "kind": r.kind, "started_at": r.started_at, "queued_at": r.queued_at}
                    for r in sorted(self._running.values(), key=lambda x: x.started_at)]
            runs += [{"run_id": w.record.run_id, "owner": w.record.owner, "state": "queued", "priority": int(w.record.priority), "ws": w.record.ws_id,
                      "seq": w.record.seq, "kind": w.record.kind, "started_at": 0.0, "queued_at": w.record.queued_at}
                     for w in sorted(self._waiting, key=self._order_key)]
            env = {"workers": self.workers, "field_limit": self.field_limit, "per_user": self.per_user,
                   "field_priority": int(Priority.FIELD), "one_at_a_time": sorted(ONE_AT_A_TIME), "served": dict(self._served)}
        return {"runs": runs, "env": env}

    def snapshot(self) -> Dict[str, Any]:
        """``{running, queued, workers, field_limit, per_user, items}`` — the
        shape ``field_jobs.snapshot()`` established, for the same panel."""
        with self._cv:
            running = [r.public() for r in self._running.values()]
            waiting = [w.record.public()
                       for w in sorted(self._waiting, key=self._order_key)]
        return {"running": len(running), "queued": len(waiting),
                "workers": self.workers, "field_limit": self.field_limit,
                "per_user": self.per_user, "items": running + waiting}

    # ── persistence ──────────────────────────────────────────────────────────
    def _save(self, ws_id: str) -> None:
        """Write this workspace's records to ``<ws>/.jobs.json``, atomically.

        Why bother: a restart during a four-hour campaign otherwise leaves the
        user with a panel that says nothing ever ran.  The file is the answer to
        "what was this server doing when it went down", and it is small — sixty
        records of a dozen scalars.  So the rows an earlier process left are KEPT
        (:meth:`_left_rows`): the first job after a restart used to replace the file
        that says which campaign the restart cut off.

        Never raises: a slot must be released whatever the disk says.
        """
        if not self._persist:
            return
        # One writer at a time, and the rows are taken inside: two jobs that end together must not write the older list last.
        with self._file_lock:
            try:
                with self._cv:
                    # ``target_named`` is a property of the LIVE record (coil_build reads it inside the running job): it is not written, so a rollback to code
                    # that does not know the field still reads every row (review of #1149)
                    rows = [{k: v for k, v in r.to_json().items() if k != "target_named"} for r in self._records.values()
                            if r.ws_id == ws_id]
                    root = self._roots.get(ws_id)
                p = (Path(root) / JOBS_FILE) if root else store_path()
                here = {(str(r.get("owner")), r.get("run_id")) for r in rows}
                left = [r for r in self._left_rows(ws_id, p) if (str(r.get("owner")), r.get("run_id")) not in here]
                atomic_write_text(p, json.dumps({"jobs": (left + rows)[-KEEP_RECORDS:]}, indent=1))
            except Exception as exc:                    # noqa: BLE001
                log.warning("the job records of workspace %s are not written: %s", ws_id, exc)

    def _left_rows(self, ws_id: str, p: Path) -> List[Dict[str, Any]]:
        """What the file held when this process first wrote it: runs of an earlier one, so none of them is running now."""
        rows = self._left.get(ws_id)
        if rows is None:
            rows = []
            for row in _rows_of(p):
                if row.get("state") in (JobState.RUNNING, JobState.QUEUED):
                    row = {**row, "state": JobState.INTERRUPTED, "position": 0}
                rows.append(row)
            self._left[ws_id] = rows
        return rows

    def _load_all(self) -> List[JobRecord]:
        """The records on disk for the workspace of THIS call.

        A record that was RUNNING when the process stopped comes back as
        ``interrupted``: nobody knows how it ended, and the one answer that is
        certainly wrong is "still running".
        """
        out: List[JobRecord] = []
        for row in _rows_of(store_path()):
            try:
                row.pop("seq", None)
                known = {f.name for f in dataclasses.fields(JobRecord)}
                rec = JobRecord(**{k: v for k, v in row.items() if k in known})      # a row written by newer code keeps loading
            except TypeError:
                continue
            if rec.state in (JobState.RUNNING, JobState.QUEUED):
                rec.state = JobState.INTERRUPTED
            out.append(rec)
        return out

    def _load_one(self, run_id: str) -> Optional[JobRecord]:
        for r in self._load_all():
            if r.run_id == run_id:
                return r
        return None


def _rows_of(path: Path) -> List[Dict[str, Any]]:
    """The rows of one record file, each a dict of its own; ``[]`` for a file that is missing or is not one."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = raw.get("jobs") if isinstance(raw, dict) else None
    return [dict(r) for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


class RedisQueue(JobQueue):
    """The seam.  Same interface, workers on OTHER MACHINES.

    THE CONTRACT, so that the day this is written there is nothing to design:

    * **Transport.**  One Redis list (or stream) per :class:`Priority`, plus a
      hash ``job:<run_id>`` holding the :class:`JobRecord` as JSON.  ``submit``
      writes the hash and pushes the id; a worker ``BRPOP``s the highest
      priority list it is allowed to serve.  Nothing but JSON crosses the wire.
    * **Fairness.**  The one-running-job-per-workspace rule becomes a Redis SET
      ``running:<ws_id>``; a worker that pops a job whose workspace is already
      at its limit pushes the id onto ``deferred:<ws_id>`` and takes the next.
      Round robin among waiting users is a sorted set keyed by the workspace's
      started-job count — the same ordering :class:`InProcessQueue` computes in
      :meth:`InProcessQueue._order_key`, evaluated centrally instead of locally.
    * **The worker.**  A process on any host with the same code and the same
      mounted ``WORKSPACES_ROOT`` / ``SHARED_ROOT``.  It sets the workspace
      ContextVar from ``record.ws_id`` (``workspace.workspace_for_identity``),
      looks ``record.kind`` up in :data:`HANDLERS`, calls it with
      ``record.body``, and writes the answer into the per-workspace DISK stores.
      **It never touches the API process's memory** — which is the whole reason
      the Stage 1-3 work had to land first, and why no handler may return a
      mesh object or a numpy array to its caller.
    * **Progress.**  ``ProgressTracker.snapshot()`` is a flat JSON dict; the
      worker writes it to ``progress:<run_id>`` every second with a TTL, and the
      API process's :class:`~motor_ai_sim.progress.ProgressRegistry` reads it
      through the same key when the local registry misses.
    * **Cancel.**  A ``cancel:<run_id>`` key with a TTL, polled by the worker at
      the same points ``jobs.is_cancelled`` is polled today.
    * **Liveness.**  A worker heartbeats ``worker:<id>``; a job whose worker's
      heartbeat lapsed goes back on its priority list, once, and then to
      ``failed``.

    Every method raises :class:`NotImplementedError`.  That is deliberate: a
    half-working Redis queue that silently degraded to in-process would be a
    two-user server pretending to be a cluster.
    """

    def __init__(self, url: str = "", **kw: Any) -> None:
        self.url = url or os.environ.get("REDIS_URL", "")
        self._kw = kw

    def _unimplemented(self, what: str):
        raise NotImplementedError(
            "RedisQueue.%s: the multi-host queue is the documented Stage-4 seam, "
            "not yet implemented — see the class docstring for the contract" % what)

    def submit(self, record: JobRecord,
               work: Optional[Callable[[], Any]] = None,
               block: Optional[bool] = None) -> Any:
        self._unimplemented("submit")

    def status(self, run_id: str) -> Optional[JobRecord]:
        self._unimplemented("status")

    def cancel(self, run_id: str, requester: str = "",
               is_admin: bool = False) -> Dict[str, Any]:
        self._unimplemented("cancel")

    def list_for_owner(self, owner: str, limit: int = 50,
                       is_admin: bool = False) -> List[JobRecord]:
        self._unimplemented("list_for_owner")

    def worker_loop(self, stop: Optional[threading.Event] = None) -> None:
        self._unimplemented("worker_loop")


# ─────────────────────────────────────────────────────────────────────────────
#  The process queue
# ─────────────────────────────────────────────────────────────────────────────

_QUEUE: Optional[JobQueue] = None
_QUEUE_GUARD = threading.Lock()


def queue() -> JobQueue:
    """The one queue this process submits to (built on first use)."""
    global _QUEUE
    with _QUEUE_GUARD:
        if _QUEUE is None:
            _QUEUE = InProcessQueue()
            log.info("job queue: %d worker slot(s) (%s), field views %d (%s), "
                     "%s per user", _QUEUE.workers, ENV_WORKERS,
                     _QUEUE.field_limit, ENV_FIELD_LIMIT,
                     _QUEUE.per_user or "unlimited")
        return _QUEUE


def reset_queue(q: Optional[JobQueue] = None) -> JobQueue:
    """Replace the process queue.  Tests, and a future ``RedisQueue`` switch."""
    global _QUEUE
    with _QUEUE_GUARD:
        _QUEUE = q if q is not None else InProcessQueue()
        return _QUEUE


@contextmanager
def _nullctx():
    yield None


@contextmanager
def _job_context(rec: JobRecord) -> Iterator[JobRecord]:
    """Inside an admitted job: the run id is set, and so is the progress run."""
    from motor_ai_sim import progress as _prog

    token = _IN_JOB.set(rec.run_id)
    which = _JOB.set(rec)
    try:
        with _prog.use_run(rec.run_id, route=rec.kind, owner=rec.owner,
                           ws_id=rec.ws_id):
            yield rec
    finally:
        _JOB.reset(which)
        _IN_JOB.reset(token)


def make_record(kind: str, *, priority: Priority = Priority.DUTY,
                run_id: str = "", body: Optional[Dict[str, Any]] = None,
                owner: str = "", target: Optional[Dict[str, Any]] = None) -> JobRecord:
    """A record for THIS call: workspace, owner, tier and run id resolved here.

    The ONE funnel every submission goes through — ``run_job``, ``admit`` and
    the ``queued`` decorator all build their record here — which is why the
    per-tier class (:func:`priority_for`) is applied at this line and not at
    eight call sites that would drift apart.
    """
    ws = _WSP.workspace()
    prio = priority_for(str(kind), current_role(), Priority(int(priority)))
    from motor_ai_sim import run_target as _RT
    return JobRecord(run_id=str(run_id) or new_run_id(str(kind).split(".")[0]),
                     ws_id=ws.id, owner=str(owner) or current_owner(),
                     kind=str(kind), priority=int(prio),
                     body=dict(body or {}), queued_at=time.time(),
                     target=_RT.resolve(target), target_named=bool(_RT.clean(target) if target else False))


def run_job(kind: str, work: Callable[[], Any], *,
            priority: Priority = Priority.DUTY, run_id: str = "",
            body: Optional[Dict[str, Any]] = None,
            block: Optional[bool] = None,
            target: Optional[Dict[str, Any]] = None) -> Any:
    """Submit ``work`` and, in blocking mode, return its result.

    THE call site for a route whose whole body is a closure; :func:`queued` is
    the decorator that makes any endpoint into one.  Re-entrant: a nested solve
    runs inline and never queues (see the module docstring).
    """
    if current_run_id() is not None:
        return work()
    rec = make_record(kind, priority=priority, run_id=run_id, body=body, target=target)
    # BYO compute: a kind with a registered handler may go to the owner's own
    # node instead (their routing preference decides).  Always 202 then: the
    # answer comes back from another machine.
    if REMOTE_ROUTER is not None and kind in HANDLERS and REMOTE_ROUTER(rec):
        raise JobAccepted(rec)
    # The other REGION's server (docs/regions/DESIGN.md section 9): only a kind with a handler can be shipped, only with
    # MOTRES_CROSS_REGION_COMPUTE=1 and a configured peer, and only when the payload is clean (regions/compute.py).
    if REGION_ROUTER is not None and kind in HANDLERS and REGION_ROUTER(rec):
        raise JobAccepted(rec)
    return queue().submit(rec, work, block=block)


@contextmanager
def admit(kind: str, *, priority: Priority = Priority.DUTY, run_id: str = "",
          body: Optional[Dict[str, Any]] = None,
          target: Optional[Dict[str, Any]] = None) -> Iterator[Optional[JobRecord]]:
    """``with admit(...)``: block until the queue admits this work, then solve.

    For the places a closure is the wrong shape — a background thread that
    already owns its own lifecycle (``static3d._solve_worker``, the optimizer's
    campaign threads).  BLOCKING ONLY, by construction: there is no body to hand
    a worker.  Re-entrant, like everything here.

    A job that never gets to its work (stopped while it waited, or refused: the
    worker is being updated) raises here, in a thread nobody listens to; the
    kind's not-started hook tells the page that shows it as started.
    """
    if current_run_id() is not None:
        yield None
        return
    try:
        require_solve_allowed()
        rec = make_record(kind, priority=priority, run_id=run_id, body=body, target=target)
        q = queue()
        q.submit(rec, None, block=True)      # returns once admitted
    except BaseException as exc:                        # noqa: BLE001
        _tell_not_started(kind, run_id, exc)
        raise
    try:
        with _job_context(rec):
            yield rec
    except JobCancelled:
        q.finish(rec, JobState.CANCELLED)
        raise
    except BaseException as exc:                        # noqa: BLE001
        q.finish(rec, JobState.FAILED, repr(exc))
        raise
    else:
        q.finish(rec, JobState.DONE)


#: A file in the workspaces root that postpones the worker's start-up recovery.  The one-time cutover (deploy/cutover_stage2.sh)
#: starts the worker while the OLD single API process still computes: its running records are alive, not stale.  The cutover
#: writes the marker before the worker starts and removes it - then runs the recovery by hand - once the old process is gone.
#: A marker older than :data:`RECOVERY_DEFER_MAX_S` is ignored (a cutover that died must not switch recovery off for ever).
RECOVERY_DEFER_FILE = ".recovery_deferred"
RECOVERY_DEFER_MAX_S = 6 * 3600


def recovery_deferred(base: Path) -> bool:
    try:
        age = time.time() - (Path(str(base)) / RECOVERY_DEFER_FILE).stat().st_mtime
    except OSError:
        return False
    return age < RECOVERY_DEFER_MAX_S


def recover_stale_records(root: Optional[Path] = None, before: Optional[float] = None) -> int:
    """Mark every ``queued`` / ``running`` record on disk as ``interrupted``.  Returns how many were changed.

    For the START of the compute worker (deploy stage 2): nothing can be running in a process that has just started, so a
    record still saying so was left by a crash.  ``live_status`` counts such a record as work in progress, and the deploy
    waits for idle - one stale record would hold the next worker update for ever.  (The in-process queue already reads such
    a record back as ``interrupted``; this makes the file say it too.)

    ``before`` (epoch seconds): only records queued before that moment are touched - for a process that is ALREADY serving
    (the cutover calls it once the old API is gone: the worker's own jobs, queued since the switch, must stay as they are).
    With no ``root`` the start-up call is postponed while :data:`RECOVERY_DEFER_FILE` is present in the workspaces root.
    """
    base = root if root is not None else _WSP.workspaces_root()
    if base is None:
        return 0
    if root is None and recovery_deferred(base):
        log.warning("stale job records NOT recovered: %s is present - the old API may still be computing; the cutover "
                    "runs the recovery itself once that process is gone", RECOVERY_DEFER_FILE)
        return 0
    n = 0
    for f in Path(str(base)).glob("*/" + JOBS_FILE):
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = (raw or {}).get("jobs") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            continue
        changed = 0
        for row in rows:
            if isinstance(row, dict) and row.get("state") in (JobState.RUNNING, JobState.QUEUED):
                if before is not None and float(row.get("queued_at") or 0.0) >= before:
                    continue
                row["state"] = JobState.INTERRUPTED
                row["position"] = 0
                row["error"] = row.get("error") or "the compute worker restarted"
                changed += 1
        if changed:
            try:
                atomic_write_text(f, json.dumps({"jobs": rows}, indent=1))
                n += changed
            except OSError as exc:                      # noqa: BLE001
                log.warning("could not mark stale job records in %s: %s", f, exc)
    return n


def body_run_id(prefix: str) -> Callable[[Dict[str, Any]], str]:
    """``run_id`` out of a POST body — ``coupled.run``, ``thermal.duty_cycle``.

    Also INJECTS a server-side id when the client sent none, because those two
    routes read it back out of the body to key their own cancel checks: an id
    the queue knows and the loop does not is a Stop button that does nothing.
    """

    def _extract(kw: Dict[str, Any]) -> str:
        b = kw.get("body")
        if not isinstance(b, dict):
            return ""
        rid = str(b.get("run_id") or "")
        if not rid:
            rid = new_run_id(prefix)
            b["run_id"] = rid
        return rid

    return _extract


def require_solve_allowed() -> None:
    """SOLVE_ADMIN_ONLY (auth.py, owner 2026-11-04): while ``MOTRES_SOLVE_ADMIN_ONLY`` is on (the default) only an admin STARTS a
    compute job - HTTP 403 ``solve.admin_only`` for any other caller.  The role gate in front of the routes already refuses them;
    this is the second lock at the queue's own door, for a path that never meets the middleware (an in-process call, a route added
    without a tier).  A call without a resolved caller (a CLI run, a test, a background thread) is never refused here.  Jobs that are
    already inside the queue (``current_run_id()``) are not touched: nothing running or queued is cancelled."""
    from motor_ai_sim import auth as _auth
    _auth.refuse_solve_unless_admin(_WSP.caller())


def require_agreement_at_simulation() -> None:
    """The Platform Agreement at the START of a simulation (owner 2026-11-01, platform_agreement.py): while env
    ``PLATFORM_AGREEMENT_AT_SIMULATION=1`` a non-staff, non-MOTRES account with neither a company acceptance nor its own agreement
    acceptance of the current public version cannot START a compute job - HTTP 428 ``{"code": "agreement_required", "version"}``; the
    web (lib/apiAuth.ts) opens the agreement dialog and repeats the call once.  Off = no gate (one environment read).  A direct call
    without a signed-in identity is never gated."""
    from motor_ai_sim import platform_agreement as _PA
    if _PA.agreement_at_simulation():
        _PA.require_agreement_at_simulation(current_owner(), current_role())


def _identified_non_admin() -> bool:
    """A request caller is bound and names a real, non-admin account (the web API, an agent key, an MCP tool acting as someone).  No caller (the
    headless optimiser's subprocess, an agent-job container, a CLI) and the local single-user owner are not."""
    from motor_ai_sim import auth as _auth
    who = _WSP.caller()
    return (isinstance(who, dict) and not who.get("is_admin")
            and str(who.get("id") or "") not in ("", _auth.ADMIN_OWNER, _auth.ANON_OWNER))


#: ``run_target.clean`` cuts a die / configuration name at 120 characters; a name that long cannot be looked up from the target
_NAME_CUT = 120


def check_named_target(tgt: Dict[str, Any]) -> None:
    """A solve that NAMES its machine (``die`` + ``config`` in the query or the body, ``run_target.from_call``) solves THAT machine or nothing
    (coordinator 2026-12-17): the run takes the named configuration's coil edits and mechanical losses (``coil_build``, ``mech_losses``), so a
    name that does not resolve must not quietly fall back to the loaded context.

    * the named configuration does not exist (for this caller's layers: workspace, take, published, shared; for an unbound process the
      folder ``MOTOR_AI_SIM_CONFIG`` names) -> 404 ``configuration not found: <cfg>.yaml``, for EVERY caller - a typo never solves the
      loaded machine, and a job in a container fails loudly;
    * an identified non-admin caller who may not see it -> the same 404 (a hidden motor reads like a missing one); a die the caller works on
      in his own take passes, as today;
    * nothing named -> unchanged (the loaded context, as before);
    * the check itself fails (anything but its answer) -> logged, the named target is KEPT, never dropped.
    A valid, visible target is not touched: the run, its target and its numbers are exactly what they were."""
    if not tgt:
        return
    from fastapi import HTTPException
    die, cfg = str(tgt.get("die") or ""), str(tgt.get("config") or "")
    if len(die) >= _NAME_CUT or len(cfg) >= _NAME_CUT:
        return                                              # run_target.clean cut the name: it cannot be looked up, keep the target as before
    missing = HTTPException(status_code=404, detail=f"configuration not found: {cfg}.yaml")
    try:
        from motor_ai_sim.routes import family as _fam
        exists = _fam._die_file(die).is_file() and _fam._cfg_file(die, cfg).is_file()
    except HTTPException:
        raise                                               # a name the catalog refuses (422): loud, like on every catalog route
    except Exception:                                       # noqa: BLE001
        log.warning("solve target check: cannot tell whether %s/%s exists; the named target is kept", die, cfg, exc_info=True)
        return
    if not exists:
        raise missing
    try:
        if not _identified_non_admin() or _fam._die_in_take(die):
            return
        _fam._require_die_access(die, None, cfg)            # layer-aware: his own workspace copy and a published die pass
    except HTTPException as exc:
        if exc.status_code == 404:
            raise missing
        log.warning("solve target check: %s/%s answered %s; the named target is kept", die, cfg, exc.status_code)
    except Exception:                                       # noqa: BLE001
        log.warning("solve target check: visibility of %s/%s unknown; the named target is kept", die, cfg, exc_info=True)


def queued(kind: str, *, priority: Priority = Priority.DUTY,
           skip: Optional[Callable[[Dict[str, Any]], bool]] = None,
           run_id_from: Optional[Callable[[Dict[str, Any]], str]] = None,
           body_keys: "tuple" = ()) -> Callable:
    """Decorator: this endpoint's work goes through the queue.

    ONE line per route, and it serves both modes — which is why it is a
    decorator and not a context manager inside the body: the 202 mode needs the
    endpoint's whole body as a callable, and ``functools.wraps`` keeps
    ``inspect.signature`` (which is what FastAPI *and* ``modules.solvers.
    _call_filtered`` read) pointing at the real parameters.

    ``skip(kwargs) -> bool`` keeps the cheap paths out of the queue: a ledger
    PROBE and a ``restore`` read answer from disk in milliseconds and must never
    wait behind a solve — least of all behind the very solve they are asking
    about.  ``body_keys`` names the request fields worth recording on the job.
    """
    import functools

    def _decorate(fn):
        @functools.wraps(fn)
        def _wrapped(*a, **kw):
            if current_run_id() is not None or (skip is not None and skip(kw)):
                return fn(*a, **kw)
            require_solve_allowed()
            require_agreement_at_simulation()
            rid = (str(run_id_from(kw) or "") if run_id_from is not None
                   else str(kw.get("run_id") or ""))
            body = {k: kw.get(k) for k in body_keys if k in kw}
            from motor_ai_sim import run_target as _RT
            tgt = _RT.from_call(kw)          # the machine the request names (else the loaded context, at registration)
            check_named_target(tgt)          # a named machine must exist (and be visible to an identified caller): never solve another
            if not rid:
                rid = new_run_id(str(kind).split(".")[0])
                if "run_id" in kw or _accepts(fn, "run_id"):
                    kw["run_id"] = rid
            try:
                out = run_job(kind, lambda: fn(*a, **kw), priority=priority,
                              run_id=rid, body=body, target=tgt)
            except JobAccepted as acc:
                # THE 202 MODE.  The body is already parked with a worker; the
                # answer is where to poll.  A real ``Response`` and not a dict,
                # because the status code is half the message.
                from fastapi.responses import JSONResponse
                return JSONResponse(status_code=202, content=acc.payload())
            except (ComputeNotHere, WorkerDraining) as exc:
                # Deploy stage 2: not admitted here (API process) or not now (worker draining for an update).
                from fastapi import HTTPException
                raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "30"})
            except JobCancelled:
                # Stopped BEFORE it ever started.  499 is what this backend
                # already answers for a transient stopped mid-march
                # (``simulation._RunCancelled``), and the frontend already
                # treats it as "the run you cancelled", not as an error.
                from fastapi import HTTPException
                raise HTTPException(
                    status_code=499,
                    detail="simulation stopped while it waited in the queue")
            # EVERY run id is generated server-side when the client sends none,
            # and the ANSWER has to carry it — otherwise a client that did not
            # send one has no way to poll or stop the run it just started.
            if isinstance(out, dict) and not out.get("run_id"):
                out["run_id"] = rid
            return out
        # which routes queue work: tests/test_deploy_stage2_roles.py checks every one is a compute-worker path (roles.py)
        _wrapped.__job_kind__ = kind
        return _wrapped

    return _decorate


def as_job(kind: str, *, priority: Priority = Priority.DUTY,
           run_id: str = "") -> Callable:
    """Wrap a BACKGROUND worker so it holds a queue slot while it runs.

    For the campaign threads and the 3-D solve worker: the HTTP call returns
    "started" straight away (it always did), and the thread then waits its turn
    like everything else instead of starting a four-hour sweep across cores four
    other people are solving on.  The wait is visible — the campaign's own state
    still says what it says, and ``GET /api/jobs`` says ``queued, position N``.
    """
    import functools

    def _decorate(fn):
        @functools.wraps(fn)
        def _wrapped(*a, **kw):
            with admit(kind, priority=priority, run_id=run_id):
                return fn(*a, **kw)
        return _wrapped

    return _decorate


def _accepts(fn, name: str) -> bool:
    try:
        import inspect
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):                     # pragma: no cover
        return False


# ─────────────────────────────────────────────────────────────────────────────
#  Cancellation — the module-level surface the routes use
# ─────────────────────────────────────────────────────────────────────────────

def cancel_run(run_id: str, requester: Optional[str] = None,
               is_admin: Optional[bool] = None) -> Dict[str, Any]:
    """Cancel by run id, with the OWNERSHIP check.

    ``requester=None`` means "this request's caller"; pass ``""`` for an
    internal cancel that must not be refused (the coupled loop forwarding a
    cancel into the transient it is running).
    """
    who = current_owner() if requester is None else str(requester)
    admin = _WSP.is_admin() if is_admin is None else bool(is_admin)
    return queue().cancel(str(run_id), requester=who, is_admin=admin)


def is_cancelled(run_id: str) -> bool:
    """Has this run been asked to stop?  Polled from inside solver callbacks."""
    q = queue()
    getter = getattr(q, "is_cancelled", None)
    return bool(getter(run_id)) if getter is not None else False


#: An opt-in wall-clock cap on one long solve (``time_limit``): the monotonic time after which ``check_cancelled`` raises ``JobTimedOut``.  None = no cap (every
#: existing caller).  A ContextVar, so a cap set in one worker thread reaches only the loops that thread runs.
_DEADLINE: ContextVar[Optional[float]] = ContextVar("job_deadline", default=None)


class JobTimedOut(BaseException):
    """The solve ran past its ``time_limit``.  ``BaseException`` for the reason ``JobCancelled`` is: the ``except Exception`` guards around a solve must not
    turn a cap into an ordinary failure; the caller that set the cap catches it."""


@contextmanager
def time_limit(seconds: Optional[float]) -> Iterator[None]:
    """Cap the loops that call ``check_cancelled`` inside this block at ``seconds`` of wall clock (they stop at their next check, not in the middle of one
    linear solve).  0 / None = no cap, the block is exactly as without it."""
    if not seconds or float(seconds) <= 0.0:
        yield
        return
    token = _DEADLINE.set(time.monotonic() + float(seconds))
    try:
        yield
    finally:
        _DEADLINE.reset(token)


def check_cancelled(run_id: Optional[str] = None) -> None:
    """Raise :class:`JobCancelled` if THIS job (or ``run_id``) was asked to stop.

    For the long loops that sit INSIDE a job and have no progress callback of
    their own to carry a cancel — the rotor-stress contact iterations, the
    limit-speed search, the modal sweep, the thermal solves of a coupled run
    (owner 2026-09-25: Stop must stop every phase, not only the frame march).
    Outside a job, with no id given, it does nothing.
    """
    deadline = _DEADLINE.get()
    if deadline is not None and time.monotonic() > deadline:
        raise JobTimedOut("time limit")
    rid = run_id if run_id is not None else current_run_id()
    if rid and is_cancelled(rid):
        raise JobCancelled(str(rid))


def clear_cancelled(run_id: str = "") -> None:
    q = queue()
    fn = getattr(q, "clear_cancelled", None)
    if fn is not None:
        fn(run_id)


# ─────────────────────────────────────────────────────────────────────────────
#  What is running RIGHT NOW, per machine (the project "live activity")
# ─────────────────────────────────────────────────────────────────────────────

def _note_duration(rec: JobRecord) -> None:
    """File a DONE run's duration for the ETA statistics (``job_eta``); the run's own step count is its size class."""
    try:
        from motor_ai_sim import job_eta, progress as _prog
        entry = _prog.registry().entry(rec.run_id, owner=rec.owner)
        total = entry.snapshot().get("total") if entry is not None else None
        job_eta.note_finished(rec.kind, rec.started_at, rec.finished_at, total)
    except Exception:                                       # noqa: BLE001 - statistics must never fail a run
        log.debug("duration of %s not noted", rec.run_id, exc_info=True)


def _progress_of(run_id: str, owner: str = ""):
    """``(frac | None, total)`` of one run's live bar."""
    try:
        from motor_ai_sim import progress as _prog
        entry = _prog.registry().entry(run_id, owner=owner)
        if entry is None:
            return None, 0
        snap = entry.snapshot()
        frac = float(snap.get("frac") or 0.0)
        return (round(min(1.0, max(0.0, frac)), 3) if frac > 0 else None), int(snap.get("total") or 0)
    except Exception:                                       # noqa: BLE001 - a bar is optional
        return None, 0


def schedule(now: Optional[float] = None) -> Dict[int, Dict[str, Any]]:
    """``{record.seq: schedule entry}`` for every live run of this process (see :func:`job_eta.simulate`); ``{}`` when the
    queue cannot say.  By ``seq`` and not by run id: two accounts may be at the same number."""
    getter = getattr(queue(), "schedule_inputs", None)
    if getter is None:
        return {}
    try:
        from motor_ai_sim import job_eta
        data = getter()
        for r in data["runs"]:
            if r["state"] == "running":
                r["frac"], r["total"] = _progress_of(r["run_id"], str(r.get("owner") or ""))
            r["run_id"] = r["seq"]
        return job_eta.simulate(data["runs"], data["env"], time.time() if now is None else float(now), job_eta.stats())
    except Exception:                                       # noqa: BLE001 - an estimate must never break the page
        log.debug("queue schedule not computed", exc_info=True)
        return {}


def server_load() -> Dict[str, int]:
    """How busy this process's queue is: counts only (no identities)."""
    q = queue()
    live = getattr(q, "live_records", None)
    recs = live() if live is not None else []
    return {"running": sum(1 for r in recs if r.state == JobState.RUNNING),
            "queued": sum(1 for r in recs if r.state == JobState.QUEUED),
            "workers": int(getattr(q, "workers", 0) or 0)}


def recent_failures(window_s: float = 6 * 3600.0) -> List[Dict[str, Any]]:
    """Runs of this process that FAILED within ``window_s`` and belong to a catalogued machine (customer-safe: kind, machine,
    duty, when; never the error text, the run id or the owner)."""
    getter = getattr(queue(), "failed_records", None)
    if getter is None:
        return []
    out: List[Dict[str, Any]] = []
    for rec in getter(time.time() - float(window_s)):
        tgt = rec.target if isinstance(rec.target, dict) else {}
        if tgt.get("die") and tgt.get("config"):
            out.append({"kind": rec.kind, "die": tgt["die"], "config": tgt["config"], "duty": tgt.get("duty", ""),
                        "finished_at": rec.finished_at})
    return out


def live_targets() -> List[Dict[str, Any]]:
    """The running and queued runs of THIS process (every workspace) that belong to a catalogued machine.

    Safe to hand to a project page: no run id, no owner, no workspace, no request body - only what the run is (``kind``),
    which machine it is for, whether it runs or waits, since when and how far it is (``progress`` 0..1, or ``None``), and
    where it stands in the queue (``position`` / ``ahead`` among the queued runs of the WHOLE server - a count, never whose
    - and ``eta``: see :mod:`job_eta`).
    """
    getter = getattr(queue(), "live_records", None)
    if getter is None:
        return []
    now = time.time()
    sched = schedule(now)
    from motor_ai_sim import job_eta
    out: List[Dict[str, Any]] = []
    for rec in getter():
        tgt = rec.target if isinstance(rec.target, dict) else {}
        if not (tgt.get("die") and tgt.get("config")):
            continue
        if rec.state not in (JobState.RUNNING, JobState.QUEUED):
            continue
        progress: Optional[float] = None
        if rec.state == JobState.RUNNING:
            progress, _total = _progress_of(rec.run_id, rec.owner)
        entry = sched.get(rec.seq)
        row = {"kind": rec.kind, "state": rec.state, "die": tgt["die"], "config": tgt["config"],
               "duty": tgt.get("duty", ""),
               "queued_at": rec.queued_at, "started_at": rec.started_at or None, "progress": progress,
               "position": (entry or {}).get("position", 0) if rec.state == JobState.QUEUED else 0,
               "ahead": (entry or {}).get("ahead") if rec.state == JobState.QUEUED else None,
               "eta": job_eta.public_eta(entry, now) if entry else None}
        out.append(row)
    return out
