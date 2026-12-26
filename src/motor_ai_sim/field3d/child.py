"""The process that solves one run: ``python -m motor_ai_sim.field3d.child <folder>``.

The server (or its worker) starts it, reads ``progress.json`` and may end it at any moment; a crash of a native library ends this process only.  The folder
holds ``spec.json`` (inputs, settings, geometry, materials, head); the result is written into the same folder, ``run.json`` last.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict

SPEC, PROGRESS, CANCEL, ERROR = "spec.json", "progress.json", "cancel", "error.json"
STAGES = ("daxis", "mesh", "coil", "solve", "demag", "torque", "losses", "write")


def _end_with_parent(pid: int) -> None:
    """The process that watches memory, time and Cancel is gone (a restart of the server): nobody would ever stop this one."""
    import psutil
    while psutil.pid_exists(pid) and os.getppid() == pid:
        time.sleep(3.0)
    os._exit(4)


def main(folder: Path) -> int:
    from .run_format import RunWriter, write_json
    from .settings import AXIS_OF_2D
    spec: Dict[str, Any] = json.loads((folder / SPEC).read_text(encoding="utf-8"))
    t0, last = time.time(), [0.0, ""]

    def progress(stage: str, fraction: float = 0.0, text: str = "") -> None:
        """At most four times a second on disk; a new stage always."""
        now = time.time()
        if stage == last[1] and now - last[0] < 0.25:
            return
        last[:] = [now, stage]
        write_json(folder / PROGRESS, {"stage": stage if stage in STAGES else "solve", "fraction": min(max(float(fraction), 0.0), 1.0), "text": str(text)[:200],
                                       "elapsed_s": round(now - t0, 1)})

    def cancelled() -> bool:
        return (folder / CANCEL).exists()

    try:
        from motor_ai_sim.material_context import set_request_materials
        from .engine import solve
        set_request_materials(spec["materials"])
        if spec["inputs"].get("daxis_deg") is None and spec["head"].get("solve_type") in AXIS_OF_2D:
            from . import daxis
            progress("daxis", 0.0)
            begun = time.time()
            spec["inputs"]["daxis_deg"] = round(daxis.measure(spec.get("override"), spec["inputs"].get("connection"), progress), 4)
            spec["head"]["daxis_s"] = round(time.time() - begun, 1)
            if cancelled():
                return 3
        progress("mesh", 0.01)
        out = RunWriter(folder, {**spec["head"], "inputs": spec["inputs"], "settings": spec["settings"], "geometry": spec["geometry"]})
        solve(spec, out, progress, cancelled)
        if cancelled():
            return 3
        progress("write", 0.99)
        out.finish()
        return 0
    except BaseException as e:                               # noqa: BLE001 - the page shows the reason, whatever it is
        traceback.print_exc()
        write_json(folder / ERROR, {"type": type(e).__name__, "text": (str(e) or type(e).__name__)[:1500]})
        return 1


if __name__ == "__main__":
    threading.Thread(target=_end_with_parent, args=(os.getppid(),), daemon=True).start()
    raise SystemExit(main(Path(sys.argv[1])))
