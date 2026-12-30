"""The process that solves one run: ``python -m motor_ai_sim.field3d.child <folder>``.

The server (or its worker) starts it, reads ``progress.json`` and may end it at any moment; a crash of a native library ends this process only.  The folder
holds ``spec.json`` (inputs, settings, geometry, materials, head); the result is written into the same folder, ``run.json`` last.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator

SPEC, PROGRESS, CANCEL, ERROR = "spec.json", "progress.json", "cancel", "error.json"
#: the folder of the workspace a run belongs to.  This process reads its motor from a copy beside the request, so the folder of its motor file is not that one
LIVE_ROOT = "MOTRES_FIELD3D_WORKSPACE"
STAGES = ("daxis", "mesh", "coil", "solve", "demag", "torque", "losses", "thermal", "pass", "write")


#: the process that started this one and watches its memory, its time and Cancel
STARTER = "MOTRES_FIELD3D_STARTER"
#: the most a single process of a run may ask for, GB
PROCESS_GB = "MOTRES_FIELD3D_PROCESS_GB"


def _guard() -> None:
    """Before the first library is loaded: without its watcher (a restart of the server) nobody would ever stop this process, and between two looks of the watcher
    it could ask for any amount.  What it starts itself, the mesher and the processes side by side, gets the same limit and ends with it in the same way."""
    from motor_ai_sim.process_guard import die_with, follow, limit_memory
    limit_memory(float(os.environ.get(PROCESS_GB) or 0.0))
    starter = int(os.environ.get(STARTER) or os.getppid())
    die_with(starter)                                        # started by the thread that watches it, which waits until it ends
    follow(starter)


def _why(e: BaseException) -> str:
    """The reason in words.  A request beyond the limit of a process comes back from the libraries as a MemoryError, from a process side by side as its name."""
    detail = getattr(e, "detail", None)
    reason = detail.get("error") if isinstance(detail, dict) else detail
    text = reason if isinstance(reason, str) and reason else (str(e) or type(e).__name__)
    if isinstance(e, MemoryError) or "MemoryError" in text:
        limit = os.environ.get(PROCESS_GB)
        return "stopped: one process of the run asked for more memory than %s (%s)" % ("the %s GB it may have" % limit if limit else "the server has", text)
    return text


@contextmanager
def _in_the_workspace() -> Iterator[None]:
    """The motor is still the copy, the folder is the workspace's own: a d axis measured here is kept where the page and the 2-D side look for it."""
    from motor_ai_sim import workspace as ws
    here, live = ws.process_workspace(), os.environ.get(LIVE_ROOT, "").strip()
    own = ws.Workspace(id=here.id, email="", root=Path(live), shared_root=here.shared_root, config_file=here.config_file, is_process=True) if live else None
    with ws.use_workspace(own):
        yield


def main(folder: Path) -> int:
    from .run_format import MESH, MESH_ONLY, RunWriter, write_json
    from .settings import AXIS_OF_2D
    spec: Dict[str, Any] = json.loads((folder / SPEC).read_text(encoding="utf-8"))
    t0, last = time.time(), [0.0, ""]

    def progress(stage: str, fraction: float = 0.0, text: str = "", **extra: Any) -> None:
        """At most four times a second on disk; a new stage always."""
        now = time.time()
        if stage == last[1] and now - last[0] < 0.25:
            return
        last[:] = [now, stage]
        extra = {**extra, **({"pass": extra["pass_number"]} if "pass_number" in extra else {})}
        write_json(folder / PROGRESS, {"stage": stage if stage in STAGES else "solve", "fraction": min(max(float(fraction), 0.0), 1.0), "text": str(text)[:200],
                                       "elapsed_s": round(now - t0, 1), **{k: v for k, v in extra.items() if k in ("pass", "passes", "temperatures_C")}})

    def cancelled() -> bool:
        return (folder / CANCEL).exists()

    try:
        from motor_ai_sim.material_context import set_request_materials
        from .engine import mesh_only
        if spec["settings"].get("solve_type") == "coupled":
            from .coupled import solve
        else:
            from .engine import solve
        from .inputs import WINDING, winding_in_work
        from .library_print import used
        mine, asked = winding_in_work(), {k: spec["inputs"][k] for k in WINDING if spec["inputs"].get(k) is not None}
        if mine != asked:                                    # nothing may be solved with another winding than the one that was checked and is written down
            raise RuntimeError("the winding in the motor file (%s) is not the one this run was asked for (%s)" % (mine or "automatic", asked or "automatic"))
        set_request_materials(spec["materials"])
        alone = spec.get("only") == MESH_ONLY
        if not alone and spec["inputs"].get("daxis_deg") is None and spec["head"].get("solve_type") in AXIS_OF_2D:
            from . import daxis
            progress("daxis", 0.0)
            begun = time.time()
            with _in_the_workspace():
                spec["inputs"]["daxis_deg"] = round(daxis.measure(spec.get("override"), spec["inputs"].get("connection"), progress), 4)
            spec["head"]["daxis_s"] = round(time.time() - begun, 1)
            if cancelled():
                return 3
        progress("mesh", 0.01)
        out = RunWriter(folder, {**spec["head"], "inputs": spec["inputs"], "settings": spec["settings"], "geometry": spec["geometry"],
                                 **({"only": MESH_ONLY} if alone else {"library": used(spec)})})
        if alone:
            mesh_only(spec, out)
            from .gap_rows import count
            out.doc["mesh"]["gap_rows"] = count(folder / MESH, out.doc["regions"], spec["head"]["machine"])
        else:
            if spec["settings"].get("solve_type") == "coupled":
                from motor_ai_sim.mech_losses import given_machine
                frozen = ((spec["settings"].get("coupled") or {}).get("bearings") or {})
                if frozen.get("die") and frozen.get("config"):
                    with given_machine(frozen.get("assignment"), frozen.get("die"), frozen.get("config")):
                        solve(spec, out, progress, cancelled)
                else:
                    solve(spec, out, progress, cancelled)
            else:
                solve(spec, out, progress, cancelled)
        if cancelled():
            return 3
        progress("write", 0.99)
        out.finish()
        return 0
    except BaseException as e:                               # noqa: BLE001 - the page shows the reason, whatever it is
        traceback.print_exc()
        write_json(folder / ERROR, {"type": type(e).__name__, "text": _why(e)[:1500]})
        return 1


if __name__ == "__main__":
    _guard()
    raise SystemExit(main(Path(sys.argv[1])))
