"""Rebuild requests for the server CAD model of a die/config (Geometry tab "Full", owner 2026-10-15).

The API image has no FreeCAD: a saved CAD edit (``cad_overrides`` of the configuration) is turned into a new model by the CAD
runtime (``motor_ai_sim.cad.build``, the ``motres-cad`` image).  This module is the hand-over between the two:

* the API writes a request file ``<cad root>/.rebuild/<id>.json`` (state ``pending``) when an edit is saved or an admin asks;
* a worker next to the CAD runtime runs ``python -m motor_ai_sim.cad.rebuild_queue run`` (once, or ``--loop``): it builds the
  pending requests of the shared catalog one at a time at low priority, and writes the outcome (``done`` / ``failed`` with the
  tail of the build output - e.g. the pre-check sentence the template refused with) back into the request;
* the old model stays on disk and in use until the build has passed every check (``build.py`` replaces the directory last), so
  the UI shows it with a "rebuilding" badge instead of blocking.

``status()`` is pure and cheap: it compares the override hash the model was built with (``manifest.cad_overrides_hash``) with the
hash of the saved overrides and takes the list of simulated dimensions changed since the build (``cad_params.changed_since_build``),
so it needs no FreeCAD and no queue entry to know that a model is stale.

Stdlib only (like the rest of this package).  Requests of a user's workspace die (``layer != "shared"``) are listed but not built
by the worker unless it is told where that workspace's dies are (``--include-layer``).

A build whose worker went away (every API release restarts the worker's service, a reboot, out of memory) leaves its request
``building``.  The next worker puts such a request back in the queue (it holds the store's lock, so nobody else is building), and
for everyone who reads it a build older than ``LOST_AFTER_S`` is ``lost``: the model could otherwise never be built again.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time

STATES = ("pending", "building", "done", "failed")         # and "lost", which is never written: see ``read``
QUEUE_DIRNAME = ".rebuild"
BUILD_LIMIT_S = 3600                                       # one build; all its processes are stopped then
LOST_AFTER_S = BUILD_LIMIT_S + 600                         # a "building" older than this has no worker any more
MAX_INTERRUPTED = 3                                        # a build that was cut off this often is not tried again


def _id(die, config):
    return hashlib.sha1(("%s\x00%s" % (die, config)).encode("utf-8")).hexdigest()[:16]


def queue_dir(root):
    return os.path.join(str(root), QUEUE_DIRNAME)


def _path(root, die, config):
    return os.path.join(queue_dir(root), _id(die, config) + ".json")


def _write(root, rec):
    os.makedirs(queue_dir(root), exist_ok=True)
    p = _path(root, rec["die"], rec["config"])
    tmp = p + ".tmp-%d-%d" % (os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, p)
    return rec


def read(root, die, config):
    try:
        with open(_path(root, die, config), encoding="utf-8") as fh:
            rec = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict):
        return None
    return dict(rec, state="lost") if _is_lost(rec) else rec


def _is_lost(rec):
    try:
        return rec.get("state") == "building" and time.time() - float(rec.get("started_at") or 0) > LOST_AFTER_S
    except (TypeError, ValueError):
        return True


def request(root, die, config, *, requested_by="", overrides_hash="none", layer="shared"):
    """Queue (or re-queue) a rebuild.  A request that is already ``pending`` / ``building`` for the same overrides is kept as it is
    (one build per state, however many clicks)."""
    cur = read(root, die, config)
    if cur and cur.get("state") in ("pending", "building") and cur.get("overrides_hash") == overrides_hash:
        return cur
    now = time.time()
    rec = dict(die=die, config=config, layer=layer, state="pending", overrides_hash=overrides_hash,
               requested_by=str(requested_by or "")[:200], requested_at=round(now, 3),
               requested_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), message="", finished_at=None)
    return _write(root, rec)


def pending(root, layer="shared"):
    return _listed(root, layer, "pending")


def _listed(root, layer, state):
    d = queue_dir(root)
    out = []
    if not os.path.isdir(d):
        return out
    for f in sorted(os.listdir(d)):
        if not f.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and rec.get("state") == state and (layer is None or rec.get("layer") == layer):
            out.append(rec)
    return sorted(out, key=lambda r: r.get("requested_at") or 0)


def status(root, die, config, current_hash, *, manifest=None, changed=None, body_differences=()):
    """What the UI shows about the model of this die/config.

    ``state``: ``none`` (no model built), ``current`` (the model was built from the saved motor), ``pending`` (stale; queued or
    waiting for a request), ``building``, ``failed`` (the last build for these edits was refused; ``message`` says why).
    ``stale`` = the model on the server does not reflect the saved motor: other CAD edits, or a simulated dimension was changed
    after the build (``changed`` = their names; ``None`` = cannot be told, the CAD edits alone decide), or a Fusion body in the model
    was drawn for other dimensions (``body_differences``; a rebuild does not cure it, ``message`` says what does)."""
    if manifest is None:
        return dict(state="none", stale=False, requested=False, message="", built_hash=None, current_hash=current_hash)
    built = manifest.get("cad_overrides_hash") or "none"
    if manifest.get("kind") == "imported":                    # installed from Fusion: not generated from this store, nothing here makes it old
        return dict(state="current", stale=False, requested=False, message="", built_hash=built, current_hash=current_hash,
                    changed=None, body_differences=[])
    differ = [dict(r) for r in body_differences or ()]
    stale = built != current_hash or bool(changed) or bool(differ)
    rec = read(root, die, config)
    same = bool(rec) and rec.get("overrides_hash") == current_hash
    if not stale:
        return dict(state="current", stale=False, requested=False, message="", built_hash=built, current_hash=current_hash,
                    changed=changed, body_differences=[])
    if same and rec.get("state") == "building":
        state = "building"
    elif same and rec.get("state") == "failed":
        state = "failed"
    else:
        state = "pending"
    message = (rec.get("message") if same and state != "pending" else "") or ""
    if differ and not message:
        message = "The model carries Fusion bodies drawn for other dimensions (%s): export the Fusion design again." % "; ".join(
            "%s: %s %g, the motor has %g" % (r.get("body"), r.get("name"), r.get("body_value"), r.get("motor_value")) for r in differ)
    return dict(state=state, stale=True, requested=bool(same and rec.get("state") in ("pending", "building")),
                message=message, built_hash=built, current_hash=current_hash, changed=changed, body_differences=differ,
                requested_at=(rec.get("requested_iso") if same else None), requested_by=(rec.get("requested_by") if same else None))


# ------------------------------------------------------------------------------------------------ the worker
def _tail(text, n=1200):
    text = (text or "").strip()
    return text[-n:]


def _only_worker(root):
    """The lock of the store's worker, held as long as the returned file is open; None where another worker holds it.  Where there
    is no ``fcntl`` (Windows) nobody is kept out, as before."""
    os.makedirs(queue_dir(root), exist_ok=True)
    fh = open(os.path.join(queue_dir(root), "worker.lock"), "a")
    try:
        import fcntl
    except ImportError:
        return fh
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def take_back_interrupted(root, layers=("shared",)):
    """Called by the only worker before it starts: what still says ``building`` was cut off with the worker before it.  It goes back
    to the queue; after ``MAX_INTERRUPTED`` times it is ``failed`` (a build that takes its worker down must not go round for ever).
    Returns the records it changed."""
    out = []
    for ly in layers:
        for rec in _listed(root, ly, "building"):
            n = int(rec.get("interrupted") or 0) + 1
            rec = dict(rec, interrupted=n, state="pending")
            if n >= MAX_INTERRUPTED:
                rec.update(state="failed", finished_at=round(time.time(), 3),
                           message="the build was cut off %d times before it finished" % n)
            out.append(_write(root, rec))
    return out


def _build(cmd, **kw):
    """Runs the build: ``(exit code, output)``, the code None after the time limit.  All its processes are stopped then: the build
    starts FreeCAD as a child of its own, which went on calculating beside the next build."""
    posix = os.name != "nt"
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         start_new_session=posix, **kw)
    try:
        out = p.communicate(timeout=BUILD_LIMIT_S)[0]
        return p.returncode, out
    except subprocess.TimeoutExpired:
        if posix:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
        p.kill()
        return None, p.communicate()[0]


def run_one(root, rec, dies_dir=None, extra_args=()):
    """Build one request; returns the updated record.  The build runs in a child process at low priority."""
    rec = dict(rec, state="building", started_at=round(time.time(), 3))
    _write(root, rec)
    cmd = [sys.executable, "-m", "motor_ai_sim.cad.build", "build", "--die", rec["die"], "--config", rec["config"],
           "--out-root", str(root)]
    if dies_dir:
        cmd += ["--dies-dir", str(dies_dir)]
    cmd += list(extra_args)
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x00004000                       # BELOW_NORMAL_PRIORITY_CLASS
    else:
        kw["preexec_fn"] = lambda: os.nice(19)
    try:
        code, out = _build(cmd, **kw)
        ok = code == 0
        msg = ("built" if ok else "build timed out after one hour: %s" % _tail(out) if code is None
               else "build refused or failed (exit %d): %s" % (code, _tail(out)))
    except OSError as e:
        ok, msg = False, "could not start the build: %s" % e
    done = dict(rec, state="done" if ok else "failed", message=msg, finished_at=round(time.time(), 3))
    now = read(root, rec["die"], rec["config"])
    if now is None or any(now.get(k) != rec.get(k) for k in ("requested_at", "overrides_hash")):
        return done                 # edited, asked for again or renamed while this build ran: that request is not lost under this answer
    return _write(root, done)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the pending CAD rebuild requests of the shared catalog.")
    ap.add_argument("action", choices=("run", "list"))
    ap.add_argument("--root", default=os.environ.get("MOTRES_CAD_ROOT") or "/srv/motres/shared/cad")
    ap.add_argument("--dies-dir", help="store of dies (default as for cad.build)")
    ap.add_argument("--loop", action="store_true", help="keep polling every 30 s instead of one pass")
    ap.add_argument("--include-layer", action="append", default=[], help="also build requests of this layer (e.g. a workspace)")
    a = ap.parse_args(argv)
    layers = ["shared"] + list(a.include_layer)
    if a.action == "list":
        for r in pending(a.root, layer=None):
            print(json.dumps(r, ensure_ascii=False))
        return 0
    alone = _only_worker(a.root)                               # (kept until the end: the lock lives as long as the file is open)
    if alone is None:
        print("another worker is building the requests of %s" % a.root)
        return 0
    for r in take_back_interrupted(a.root, layers):
        print("%s/%s was cut off with its worker -> %s" % (r["die"], r["config"], r["state"]))
    while True:
        todo = [r for ly in layers for r in pending(a.root, layer=ly)]
        for r in todo:
            done = run_one(a.root, r, dies_dir=a.dies_dir)
            print("%s/%s -> %s %s" % (r["die"], r["config"], done["state"], done["message"][:200]))
        if not a.loop:
            return 0
        time.sleep(30)


if __name__ == "__main__":
    sys.exit(main())
