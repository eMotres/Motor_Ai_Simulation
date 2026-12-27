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
from typing import Any, Dict, List, Mapping, Optional, Tuple

from . import area as A, host as H, prints as P, result as R, settings as S, store as ST

log = logging.getLogger(__name__)
KIND = "thermal.flow"
WAITS = "Waiting for a free place on the server"             # so says a solver that does not tell since when and behind whom
SILENT_S = 90.0                                              # a runner that has not said anything for this long is not there
LIVE = ("queued", "running", "stopping")
KEEP_RUNS = 60
#: bytes of the largest order that is taken: half of what is read, so that it can still be read when its motor gets another name.  The largest motor stored so far has 0.14 MB
MAX_ORDER = H.MAX_DOC // 2
#: said behind the reason why an order cannot be read when its result has come back
KEPT = "; the result that came back is kept and not taken over"
_lock = threading.RLock()


# ── the solver ──

def command() -> List[str]:
    return shlex.split(os.environ.get("MOTRES_FLOW_COMMAND", ""), posix=os.name == "posix")


def engine() -> Dict[str, Any]:
    """``{"connected", "kind", "why", "solver", "cases", "fineness", "coupled", "cpus", "memory_gb", "measured"}``.  What the solver does not name it cannot do; ``solver`` = the
    fingerprint of its code, which every order and every result carries."""
    if command():
        caps, kind = H.read(Path(os.environ.get("MOTRES_FLOW_CAPABILITIES", "") or os.devnull)) or {}, "command"
    else:
        caps, kind = H.read(ST.root() / H.RUNNER), "handover"
        if caps is None:
            return {"connected": False, "kind": None, "why": "none", "solver": None, "cases": [], "fineness": [], "coupled": False, "measured": []}
    at = caps.get("at") if isinstance(caps.get("at"), (int, float)) else None
    silent = kind == "handover" and (at is None or time.time() - at > SILENT_S)

    def some(key: str, all_: tuple) -> List[str]:
        return [x for x in all_ if x in caps[key]] if isinstance(caps.get(key), list) else []
    return {"connected": not silent, "kind": kind, "why": "silent" if silent else None, "last_seen": at, "solver": str(caps.get("solver") or "")[:80] or None, "cases": some("cases", S.CASES), "fineness": some("fineness", S.FINENESS), "coupled": caps.get("coupled") is True,
            "cpus": S._num(caps.get("cpus")), "memory_gb": S._num(caps.get("memory_gb")), "measured": S.clean_measured(caps.get("measured"))}


def _count(v: Any) -> Optional[int]:
    n = R._num(v)
    return int(n) if n is not None and n >= 0 else None


def not_delivered(settings: Mapping[str, Any], eng: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Settings that are valid but that the connected solver does not have yet."""
    if not eng["connected"]:
        return [S.problem("engine", "engine_" + str(eng["why"]), "no flow solver is connected to this server")]
    if not eng["solver"]:
        return [S.problem("engine", "engine_unnamed", "the connected solver does not say which version it is, so nobody could tell whose results it brings")]
    out = [S.problem(k, "not_delivered", "the connected solver does not have %s = %s yet" % (k, settings[k])) for k, have in (("case", eng["cases"]), ("fineness", eng["fineness"])) if settings[k] not in have]
    if settings["coupled"] and not eng["coupled"]:
        out.append(S.problem("coupled", "not_delivered", "the connected solver calculates the flow only, not the coupling yet"))
    return out


# ── start ──

class Busy(RuntimeError):
    pass


def start(spec: Dict[str, Any], owner: str, eng: Mapping[str, Any], expected: Optional[Mapping[str, Any]]) -> str:
    """Write the order.  A run for the worker is started by the caller (``carry_out``); one for the outside runner is complete with its folder.  ``H.TooLarge``: nothing was written."""
    with _lock:
        if any(s.get("owner") == owner for s in (_state(d) for d in _live())):
            raise Busy("a flow run of yours is already in work")
        run_id = ST.new_run_id()
        order = {"format": "flow-run", "version": 1, "id": run_id, "solver": eng["solver"], **spec}
        order["fingerprint"] = P.of_order(order)
        size = len(H.packed(order))
        if size > MAX_ORDER:
            raise H.TooLarge(size)
        base = ST.runs_dir()
        base.mkdir(parents=True, exist_ok=True)
        part = base / (".%s.part" % run_id)
        part.mkdir()
        H.write(part / H.SPEC, order)
        # motor and settings a second time: a run keeps its place in the list when its order can no longer be read
        H.write(part / H.STATE, {"engine": eng["kind"], "owner": owner, "created": time.time(), "expected": dict(expected or {}), "cpus": eng.get("cpus"), "belongs_to": spec["belongs_to"], "settings": spec["settings"]})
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


def _order(d: Path) -> Tuple[Dict[str, Any], Optional[str]]:
    """The order of a run, and why it cannot be read."""
    spec = H.read(d / H.SPEC)
    if spec is not None:
        return spec, None
    try:
        size = (d / H.SPEC).stat().st_size
    except OSError:
        size = 0
    return {}, "the order of this run cannot be read, " + ("it has %d MB and at most %d are read" % (math.ceil(size / 2 ** 20), H.MAX_DOC // 2 ** 20) if size > H.MAX_DOC else "its file is damaged or gone")


def _live() -> List[Path]:
    base = ST.runs_dir()
    return [d for d in sorted(base.iterdir()) if ST.RUN_ID.match(d.name) and status(d.name)["status"] in LIVE] if base.is_dir() else []


def _progress(p: Mapping[str, Any]) -> Dict[str, Any]:
    """What the solver wrote, reduced to what the page shows."""
    f = p.get("fraction")
    keys = ("n", "loss_w", "winding_c", "magnet_c", "housing_c", "bearing_c", "change_k")
    return {"stage": str(p.get("stage") or "")[:40], "text": str(p.get("text") or "")[:200], "fraction": min(1.0, max(0.0, float(f))) if isinstance(f, (int, float)) and math.isfinite(f) else 0.0,
            "passes": [{k: R._num(x.get(k)) for k in keys} for x in R._rows(p.get("passes"))[:60]]}


def _clock(p: Mapping[str, Any], began: float, now: float) -> Tuple[Optional[Dict[str, Any]], Optional[float]]:
    """(waiting for a place on the server {"since", "before"}, seconds of calculation so far).  Waiting is not calculation; a solver that does not keep the two apart gives the time since it
    took the order, and one that has not said anything yet gives none."""
    w = p.get("waiting")
    if isinstance(w, dict):
        wait = {"since": R._num(w.get("since")), "before": _count(w.get("before"))}
    else:
        wait = {"since": began if p.get("stage") == "prepare" else None, "before": None} if p.get("text") == WAITS else None
    ran, since = R._num(p.get("ran_s")), R._num(p.get("since"))
    if ran is None:
        return wait, now - began if p and wait is None else None
    return wait, ran + (max(0.0, now - since) if since is not None and wait is None else 0.0)


def ahead(of: Optional[str] = None) -> Optional[int]:
    """How many orders have to end before the outside runner takes this one; without a name: one that is given now.  ``None``: another queue decides."""
    if command():
        return None
    base, n, now = ST.runs_dir(), 0, time.time()
    created = R._num(_state(base / of).get("created")) or 0.0 if of else now
    for o in base.iterdir() if base.is_dir() else ():
        if o.name == of or not ST.RUN_ID.match(o.name) or not (o / H.SPEC).is_file() or (o / H.FINISHED).exists() or (R._num(_state(o).get("created")) or 0.0) > created:
            continue
        try:
            n += now - (o / H.CLAIM).stat().st_mtime < SILENT_S
        except OSError:
            n += 1
    return max(0, n + 1 - (_count((H.read(ST.root() / H.RUNNER) or {}).get("at_once")) or 1))


def status(run_id: str) -> Dict[str, Any]:
    d = _folder(run_id)
    if d is None:
        return {"id": run_id, "status": "unknown"}
    st, (spec, lost) = _state(d), _order(d)
    who, asked = (spec.get(k) or st.get(k) or {} for k in ("belongs_to", "settings"))
    p = H.read(d / H.PROGRESS) or {}
    out = {"id": run_id, "belongs_to": who, "settings": asked, "created": st.get("created"), "owner": st.get("owner"), "error": lost, "result_id": None, **_progress(p)}
    done = H.read(d / H.FINISHED)
    if done is not None:
        if done.get("cancelled"):
            return {**out, "status": "cancelled"}
        if not done.get("ok"):
            return {**out, "status": "error", "error": str(done.get("error") or "the solver ended without a result")}
        why = lost + KEPT if lost and not st.get("filed") else _file(d, spec, done)      # without the order nobody can say whose result it is: it waits until somebody has looked
        return {**out, "status": "error", "error": why} if why else {**out, "status": "done", "error": None, "fraction": 1.0, "result_id": run_id}
    now = time.time()
    try:
        beat = (d / H.CLAIM).stat().st_mtime
    except OSError:
        waits = st.get("engine") == "handover" and not engine()["connected"]
        return {**out, "status": "queued", "waits_for": "solver" if waits else "queue", "waiting": None if waits else {"since": R._num(st.get("created")), "before": ahead(run_id)}}
    if now - beat > SILENT_S:
        return {**out, "status": "error", "error": "the solver stopped answering"}
    began = float((H.read(d / H.CLAIM) or {}).get("at") or beat)
    wait, ran = _clock(p, began, now)
    out["elapsed_s"] = None if ran is None else round(max(0.0, ran))
    out["left_s"] = None if ran is None or wait else _left(out["fraction"], out["elapsed_s"], (st.get("expected") or {}).get("minutes"))
    return {**out, "waiting": wait, "status": "stopping" if (d / H.CANCEL).exists() else "queued" if wait else "running"}


def _left(fraction: float, elapsed: float, minutes: Any) -> Optional[int]:
    """At the beginning from the measured runs, from half way on from the pace of this run, between them from both; neither = not known."""
    own = elapsed / fraction if fraction > 0.1 and elapsed > 20 else None
    told = 60.0 * float(minutes) if isinstance(minutes, (int, float)) else None
    if own is None or told is None:
        whole = told if own is None else own
    else:
        w = min(1.0, (fraction - 0.1) / 0.4)
        whole = (1.0 - w) * told + w * own
    return None if whole is None else round(max(whole - elapsed, 0.0))


def foreign(doc: Mapping[str, Any], spec: Mapping[str, Any], st: Mapping[str, Any]) -> Optional[str]:
    """Why this is not the result of this order; ``None`` = it is.  Both sides count the fingerprint from what they have: the order as it lies here, the order that was calculated."""
    mark = R._dict(doc.get("fingerprint"))
    if not mark.get("order"):
        return "it does not say which order it was calculated for"
    # the motor may have got another name while it was calculated: the order as it was before is this order too (store.retag)
    asked = next((a for a in ({"fingerprint": P.of_order(spec), "belongs_to": spec.get("belongs_to")}, *R._rows(st.get("renamed"))) if a.get("fingerprint") == mark["order"]), None)
    if asked is None or doc.get("id") != spec.get("id") or doc.get("belongs_to") != asked.get("belongs_to") or doc.get("settings") != spec.get("settings"):
        return "it was calculated for another motor, operating point or setting"
    if doc.get("kind") == "gap" and (doc.get("variant") == "open") != ((R._num(R._dict(spec.get("settings")).get("air_speed_ms")) or 0.0) > 0.0):
        return "it was calculated with %s ends of the gap, and the order asks for the other" % doc.get("variant")
    if not spec.get("solver") or mark.get("solver") != spec["solver"]:
        return "it was calculated with another version of the solver"
    if doc.get("kind") == "gap" and _other_motor(R._dict(doc.get("scope")), R._dict(spec.get("machine")), doc.get("variant") == "open"):
        return "its slots, poles or length are not those of the motor"
    return None


def _other_motor(scope: Mapping[str, Any], machine: Mapping[str, Any], is_open: bool) -> bool:
    """Does the result name other slots, poles or another length than the motor that was sent?  Whether a motor of this shape was ever compared is decided by these numbers.  What the
    result leaves out is not judged here (``result.not_compared`` misses it)."""
    try:
        want = A.stored_shape(A.geometry(R._dict(machine.get("die")), R._dict(machine.get("configuration"))), is_open)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return False
    have = {k: R._num(scope.get(k)) for k in want}
    return any(have[k] is not None and abs(have[k] - v) > 0.01 * abs(v) for k, v in want.items())


def _file(d: Path, spec: Mapping[str, Any], done: Mapping[str, Any]) -> Optional[str]:
    """Take the result into the store, once.  The answer is what is wrong with it.  Whose it is comes first: nothing in it is changed before that is known."""
    with _lock:
        st = _state(d)                                       # as it is now: whoever held the lock before may have filed or refused it
        if st.get("filed"):
            return st.get("refused")
        refused = None
        try:
            if not (ST.results_dir() / d.name).exists():
                src = d / H.RESULT
                doc = R.read(src)
                why = foreign(doc, spec, st)
                if why:
                    raise R.ResultError("not the result of this order: " + why)
                doc["belongs_to"], doc["build"] = spec["belongs_to"], spec.get("build")      # its name of today, and the build of the motor that was sent
                run = R._dict(doc.get("run"))
                measured = R._dict(run.get("measured"))
                doc["run"] = {**run, "measured": {"minutes": round(float(done.get("seconds") or 0) / 60, 2), "cpus": st.get("cpus"), **measured}}
                ST.write_json(src / R.RESULT, doc)
                ST.file_result(src, d.name)
        except (R.ResultError, OSError, KeyError, TypeError, ValueError) as e:
            log.warning("flow run %s: result refused: %s", d.name, e)
            refused = str(e) if str(e).startswith("not the result") else "the result of the solver cannot be read: %s" % (e if isinstance(e, R.ResultError) else e.__class__.__name__)
        H.write(d / H.STATE, {**st, "filed": True, "refused": refused})
        if refused is None:                                  # one copy, in the store; what was refused stays beside its order as long as the run is kept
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
    """The oldest ended runs go, but none that delivered a result nobody has looked at yet (``_file``)."""
    ended = [d for d in sorted(ST.runs_dir().iterdir(), reverse=True) if ST.RUN_ID.match(d.name) and (d / H.FINISHED).exists()]
    for d in ended[keep:]:
        if not (H.read(d / H.FINISHED) or {}).get("ok") or _state(d).get("filed"):
            shutil.rmtree(d, ignore_errors=True)
