"""The one entry of the child processes: ``python -m motor_ai_sim.structural.child <step> <folder>``.

A STEP is somebody else's file and OpenCASCADE or gmsh may crash or eat memory on it, so reading, meshing and solving each run in their
own process with limits on memory, time and file size.  ``<folder>/task.json`` says what to do, ``<folder>/<step>.json`` is the answer:
``{"ok": true, ...}`` or ``{"ok": false, "error": text}``; the text is ours and may be shown.  ``call`` is the other side of it.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

log = logging.getLogger(__name__)

GB = 1024 ** 3
#: seconds and memory of every step
LIMITS = {"geometry": (300, 6), "mesh": (600, 8), "solve": (1800, 12), "report": (180, 4)}
MAX_NODES = 250_000
#: the coarse mesh of the two-mesh check has elements this much larger
COARSE = 1.6
MAX_OUTPUT_BYTES = 2 * GB


class ChildError(Exception):
    """The step did not end well; the text may be shown.  ``sizes``: mesh sizes that may work instead."""

    def __init__(self, text: str, sizes=()):
        super().__init__(text)
        self.sizes = tuple(sizes)


class Stopped(Exception):
    """Somebody stopped the run."""


# ── the process that asks ────────────────────────────────────────────────────────────────────────────────────────

def call(step: str, folder: Path, task: dict, *, should_stop=None, threads: int = 1) -> dict:
    """Run one step and return its answer.  When a part cannot be meshed with the size asked for, the neighbouring sizes are tried, and the
    first one that works stands in the message.  The run itself never goes on with another size than the one asked for."""
    try:
        return _one(step, folder, task, should_stop=should_stop, threads=threads)
    except ChildError as ex:
        if step != "mesh" or not ex.sizes:
            raise
        first = ex
    for size in first.sizes:
        try:
            _one(step, folder, {**task, "setup": {**task["setup"], "mesh": {**task["setup"]["mesh"], "size": size}}}, should_stop=should_stop, threads=threads)
        except ChildError:
            continue
        raise ChildError("%s. %g mm works for this part (tried): set it as the mesh size and run again" % (first, size))
    raise ChildError("%s. %s mm were tried as well and do not work either. Set another mesh size, leave out small bodies, or repair the STEP" %
                     (first, " and ".join("%g" % s for s in first.sizes)))


def _one(step: str, folder: Path, task: dict, *, should_stop=None, threads: int = 1) -> dict:
    """The step in its own process.  The child gets no secret of the server: an environment of its own, nothing inherited."""
    seconds, mem = LIMITS[step]
    if step == "mesh":
        threads = 1                                             # gmsh and the libraries beside it: one thread, whatever the caller has
    folder = Path(folder)
    (folder / "task.json").write_text(json.dumps(task), encoding="utf-8")
    answer = folder / (step + ".json")
    answer.unlink(missing_ok=True)
    (folder / "mesh.at").unlink(missing_ok=True)
    src = str(Path(__file__).resolve().parents[2])
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": src, "HOME": str(folder), "TMPDIR": str(folder), "PYTHONDONTWRITEBYTECODE": "1",
           "OMP_NUM_THREADS": str(threads), "MKL_NUM_THREADS": str(threads), "OPENBLAS_NUM_THREADS": str(threads), "MALLOC_ARENA_MAX": "2",
           "MOTRES_CHILD_MEM_GB": str(mem), "MOTRES_CHILD_SECONDS": str(seconds), "STRUCTURAL_THREADS": str(threads)}
    for k in ("MKL_THREADING_LAYER", "LD_LIBRARY_PATH", "SB_NO_PARDISO", "PYPARDISO_MKL_RT", "SYSTEMROOT", "TEMP"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    p = subprocess.Popen([sys.executable, "-m", "motor_ai_sim.structural.child", step, str(folder)], cwd=str(folder), env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=open(folder / (step + ".log"), "wb"), start_new_session=os.name == "posix")
    t0 = time.monotonic()
    try:
        while True:
            try:
                code = p.wait(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if should_stop and should_stop():
                    raise Stopped()
                if time.monotonic() - t0 > seconds:
                    raise ChildError("%s took longer than %d minutes and was stopped. Choose a coarser mesh or a simpler part" % (_WHAT[step], seconds // 60))
    finally:
        if p.poll() is None:
            _kill(p)
    try:
        out = json.loads(answer.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _tell(folder, step, code)
        if step == "mesh":                                      # gmsh crashed: another size often works
            from motor_ai_sim.structural.mesher import _where, neighbours
            size = task["setup"]["mesh"]["size"]
            raise ChildError("%s could not be meshed with a size of %g mm: the mesher stopped (%s)" % (_where(folder), size, code), neighbours(size))
        raise ChildError("%s stopped without an answer (%s). The part may be too large or damaged" % (_WHAT[step], code))
    if not out.get("ok"):
        _tell(folder, step, code)
        raise ChildError(str(out.get("error") or "%s failed" % _WHAT[step]), out.get("sizes") or ())
    return out


_WHAT = {"geometry": "Reading the STEP", "mesh": "Meshing", "solve": "The calculation", "report": "The PDF"}


def _tell(folder: Path, step: str, code) -> None:
    """The end of what the child wrote, for the log of the server: the folder is deleted, the person sees only our own text."""
    try:
        end = (folder / (step + ".log")).read_bytes()[-2000:].decode("utf-8", "replace").strip()
    except OSError:
        end = ""
    if end:
        log.warning("structural: %s ended with %s\n%s", step, code, end)


def _kill(p) -> None:
    try:
        if os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            p.kill()
    except (OSError, ProcessLookupError):
        pass
    p.wait()


# ── the child ────────────────────────────────────────────────────────────────────────────────────────────────────

def _limit() -> None:
    try:
        import resource
    except ImportError:                                         # not on Windows (a developer's machine)
        return
    mem = int(float(os.environ.get("MOTRES_CHILD_MEM_GB", "8")) * GB)
    sec = int(os.environ.get("MOTRES_CHILD_SECONDS", "600"))
    cpu = sec * max(1, int(os.environ.get("STRUCTURAL_THREADS", "1")))
    for what, v in ((resource.RLIMIT_DATA, mem), (resource.RLIMIT_CPU, cpu + 30), (resource.RLIMIT_FSIZE, MAX_OUTPUT_BYTES), (resource.RLIMIT_CORE, 0)):
        try:
            resource.setrlimit(what, (v, v))
        except (ValueError, OSError):
            pass
    try:
        os.nice(5)
    except OSError:
        pass


def _geometry(folder: Path, task: dict) -> dict:
    from motor_ai_sim.structural import geometry
    if task.get("list_only"):
        return {"bodies": [{"name": n, "volume": round(s.Volume(), 1)} for s, n in geometry.read_step(task["step"])]}
    return {"geometry": geometry.describe(task["step"], str(folder), task.get("bodies"))}


def _mesh(folder: Path, task: dict) -> dict:
    from motor_ai_sim.simulation.gmsh_worker_main import _BlockProprietary
    sys.meta_path.insert(0, _BlockProprietary())                # gmsh (GPL) never meets Intel MKL
    from motor_ai_sim.structural import mesher, setup
    geo, st = task["geometry"], task["setup"]
    seats, size, out = setup.seats(st, geo), st["mesh"]["size"], {}
    ratio = None

    def build(name, h):
        return mesher.build_impl(str(folder), geo, size=h, name=name, seats=seats, ratio=ratio, max_nodes=task.get("max_nodes") or MAX_NODES)
    for name, h in (("fine", size), ("coarse", size * COARSE)):
        out[name] = build(name, h)
        ratio = out[name]["ratio"]
    # a size above the thickness or the width of the part changes nothing any more: both meshes are then the same one and the comparison would
    # always say "no change".  The finer mesh is made finer until the two differ.
    for _ in range(4):
        if out["fine"]["nodes"] >= 1.3 * out["coarse"]["nodes"]:
            break
        size /= COARSE
        try:
            finer = build("finer", size)
        except mesher.MeshingError:                             # too many points: the result says that the two meshes check nothing
            break
        if out["fine"]["nodes"] > out["coarse"]["nodes"]:
            os.replace(folder / "fine.npz", folder / "coarse.npz")
            out["coarse"] = out["fine"]
        os.replace(folder / "finer.npz", folder / "fine.npz")
        out["fine"] = finer
    return {"meshes": out}


def _solve(folder: Path, task: dict) -> dict:
    from motor_ai_sim.structural import analysis
    return {"result": analysis.run(folder, task["geometry"], task["setup"])}


def _report(folder: Path, task: dict) -> dict:
    from motor_ai_sim.structural import report
    report.build(folder, task)
    return {}


STEPS = {"geometry": _geometry, "mesh": _mesh, "solve": _solve, "report": _report}


def main(argv) -> int:
    step, folder = argv[1], Path(argv[2])
    _limit()
    try:
        out = {"ok": True, **STEPS[step](folder, json.loads((folder / "task.json").read_text(encoding="utf-8")))}
    except MemoryError:
        out = {"ok": False, "error": "%s needs more memory than one run may use. Choose a coarser mesh" % _WHAT[step]}
    except Exception as ex:                                     # noqa: BLE001 - the parent shows only texts that are ours
        traceback.print_exc()
        ours = isinstance(ex, ValueError) and type(ex).__module__.startswith("motor_ai_sim.structural")
        out = {"ok": False, "error": str(ex) if ours else "%s failed. The part may be damaged" % _WHAT[step], "sizes": getattr(ex, "sizes", ())}
    tmp = folder / (step + ".json.tmp")
    tmp.write_text(json.dumps(out), encoding="utf-8")
    os.replace(tmp, folder / (step + ".json"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
