"""The worker that makes the files (STEP, 3-D view) of the stored SolidCraft models.

There is no request file: a stored version without files IS the request.  The worker looks at the newest version of every model,
builds what is missing, one model at a time, and writes ``<out>/<model>/<version>/``:

  state.json      building | done | failed, with the reason in words; written before and after a build
  model.step, view.glb, manifest.json      only after a build that passed

It has its own image (``deploy/Dockerfile.solidcraft``), its own lock and its own folder.  The FreeCAD queue (``rebuild_queue``) is
not read, not written and never waits for it.  The models are only read.  A failed version is not tried again by itself: store a
better version, or ``retry``.

  python -m motor_ai_sim.cad.solidcraft_queue run  --models /models --out /out [--loop]
  python -m motor_ai_sim.cad.solidcraft_queue list --models /models --out /out
  python -m motor_ai_sim.cad.solidcraft_queue retry MODEL VERSION --models /models --out /out
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

#: a build of the largest model so far takes about 1 minute
BUILD_LIMIT_S = 900
#: a "building" older than this has no worker any more
LOST_AFTER_S = BUILD_LIMIT_S + 300
#: a build that takes its worker down (out of memory) does not go round for ever
MAX_INTERRUPTED = 3
POLL_S = 30
#: how many finished versions of a model keep their files (the models themselves are never touched)
KEEP = 5
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_VERSION = re.compile(r"v\d{4}\.sc")


def folder(out: Path, model: str, version: str) -> Path:
    if not _MODEL.fullmatch(model) or not _VERSION.fullmatch(version):
        raise ValueError("not the name of a stored version")
    return Path(out) / model / version[:-3]


def read_state(out: Path, model: str, version: str) -> Optional[Dict[str, Any]]:
    """What is known about the files of one version, None where nobody has started; ``lost`` = its worker went away."""
    try:
        rec = json.loads((folder(out, model, version) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("state") not in ("building", "done", "failed"):
        return None
    if rec["state"] == "building":
        try:
            old = time.time() - float(rec.get("started_at") or 0) > LOST_AFTER_S
        except (TypeError, ValueError):
            old = True
        if old:
            rec["state"] = "lost"
    return rec


def _write_state(out: Path, model: str, version: str, **rec: Any) -> Dict[str, Any]:
    d = folder(out, model, version)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / ".state.tmp"
    tmp.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / "state.json")
    return rec


def newest(models: Path) -> Iterator[Tuple[str, str]]:
    for d in sorted(Path(models).iterdir()) if Path(models).is_dir() else ():
        if d.is_dir() and _MODEL.fullmatch(d.name) and (d / "model.json").is_file():
            versions = sorted(f.name for f in d.iterdir() if _VERSION.fullmatch(f.name) and f.is_file())
            if versions:
                yield d.name, versions[-1]


def todo(models: Path, out: Path) -> List[Tuple[str, str]]:
    return [(m, v) for m, v in newest(models) if (read_state(out, m, v) or {}).get("state") not in ("done", "failed")]


def _only_worker(out: Path):
    """The lock of this folder, held as long as the file is open; None where another worker holds it."""
    import fcntl

    fh = open(Path(out) / "worker.lock", "a")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def _run(cmd: List[str], limit: float, env: Dict[str, str]) -> Tuple[Optional[int], str]:
    """``(exit code, output)``, the code None after the time limit.  The program runs as a child of the build: all of them are stopped."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         start_new_session=True, env=env, preexec_fn=lambda: os.nice(19))
    try:
        text = p.communicate(timeout=limit)[0]
        return p.returncode, text
    except BaseException as e:                                  # the time limit, or this worker is told to stop: nothing stays behind
        os.killpg(p.pid, signal.SIGKILL)
        text = p.communicate()[0]
        if isinstance(e, subprocess.TimeoutExpired):
            return None, text
        raise


def _reason(code: Optional[int], text: str, limit: float) -> str:
    last = (text or "").strip()[-1200:]
    if code is None:
        return "The build was stopped after %d minutes." % round(limit / 60)
    if code in (-9, 137):
        return "The build was stopped by the system, probably out of memory."
    return last or "The build ended with code %d and said nothing." % code


def build_one(models: Path, out: Path, model: str, version: str, cli: Optional[str] = None, limit: float = BUILD_LIMIT_S) -> Dict[str, Any]:
    before = read_state(out, model, version) or {}
    cut = int(before.get("interrupted") or 0) + (1 if before.get("state") in ("building", "lost") else 0)
    base = dict(started_at=round(time.time(), 3), interrupted=cut)
    if cut >= MAX_INTERRUPTED:
        return _write_state(out, model, version, **base, state="failed", finished_at=round(time.time(), 3),
                            message="The build was cut off %d times before it finished, probably out of memory." % cut)
    _write_state(out, model, version, **base, state="building", message="")
    work = Path(out) / ".work"                                  # on the disk: the meshes are some hundred MB, too much for a memory /tmp
    shutil.rmtree(work, ignore_errors=True)
    done = work / "files"
    try:
        (work / "tmp").mkdir(parents=True)
        cmd = [sys.executable, "-m", "motor_ai_sim.cad.solidcraft_build", str(Path(models) / model / version), str(done)]
        code, text = _run(cmd + (["--cli", cli] if cli else []), limit, dict(os.environ, TMPDIR=str(work / "tmp")))
        if code or not (done / "manifest.json").is_file():
            return _write_state(out, model, version, **base, state="failed", finished_at=round(time.time(), 3), message=_reason(code, text, limit))
        d = folder(out, model, version)
        for f in sorted(done.iterdir(), key=lambda f: f.name == "manifest.json"):
            os.replace(f, d / f.name)
        return _write_state(out, model, version, **base, state="done", finished_at=round(time.time(), 3), message="")
    except SystemExit:                                          # `docker stop`: not a failure, the next worker starts this version again
        (folder(out, model, version) / "state.json").unlink(missing_ok=True)
        raise
    except OSError as e:
        return _write_state(out, model, version, **base, state="failed", finished_at=round(time.time(), 3), message="The files could not be written: %s" % e)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def prune(out: Path, model: str, keep: int = KEEP) -> List[str]:
    """Remove the made files of old versions; they can be made again from the stored version."""
    d = Path(out) / model
    old = sorted(x for x in d.iterdir() if x.is_dir() and not x.is_symlink() and re.fullmatch(r"v\d{4}", x.name))[:-keep]
    for x in old:
        shutil.rmtree(x, ignore_errors=True)
    return [x.name for x in old]


def one_pass(models: Path, out: Path, cli: Optional[str] = None) -> int:
    n = 0
    for model, version in todo(models, out):
        try:
            rec = build_one(models, out, model, version, cli=cli)
            prune(out, model)
        except OSError as e:                                    # e.g. a full disk: said in the log, the other models go on
            print("%s %s: %s" % (model, version, e), flush=True)
            continue
        n += 1
        print("%s %s -> %s %s" % (model, version, rec["state"], rec["message"][:300]), flush=True)
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Make the STEP and the 3-D view of the stored SolidCraft models.")
    ap.add_argument("action", choices=("run", "list", "retry"))
    ap.add_argument("version", nargs="*", help="retry: MODEL VERSION")
    ap.add_argument("--models", type=Path, default=Path(os.environ.get("SOLIDCRAFT_MODELS") or "/models"))
    ap.add_argument("--out", type=Path, default=Path(os.environ.get("SOLIDCRAFT_OUT") or "/out"))
    ap.add_argument("--loop", action="store_true", help="look again every %d s instead of one pass" % POLL_S)
    ap.add_argument("--cli")
    a = ap.parse_args(argv)
    if a.action == "list":
        for m, v in newest(a.models):
            rec = read_state(a.out, m, v) or dict(state="waiting", message="")
            print("%s %s %s %s" % (m, v, rec["state"], rec.get("message") or ""))
        return 0
    if a.action == "retry":
        if len(a.version) != 2:
            ap.error("retry needs MODEL VERSION")
        (folder(a.out, *a.version) / "state.json").unlink(missing_ok=True)
        return 0
    lock = _only_worker(a.out)
    if lock is None:
        print("another worker makes the files in %s" % a.out)
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        one_pass(a.models, a.out, cli=a.cli)
        if not a.loop:
            return 0
        time.sleep(POLL_S)


if __name__ == "__main__":
    sys.exit(main())
