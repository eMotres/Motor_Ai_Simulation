"""The runs of one workspace: ``<workspace>/.static3d_cache/runs/<run_id>/``.  Finished runs only; a run in work has the ending ``.part``."""
from __future__ import annotations

import re
import secrets
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .run_format import OLD, OldRun, Run
from .runner import PART
from .settings import PRISMS

KEEP_PER_MOTOR = 20
KEEP_BYTES = 10 * 10 ** 9
_ID = re.compile(r"^(r3d-[0-9]{8}T[0-9]{6}-[0-9a-f]{4}|%s[0-9A-Za-z_.\-]{5,160})$" % OLD)


def cache_dir() -> Path:
    from motor_ai_sim.routes import static3d
    return Path(static3d._cache_dir())


def runs_dir() -> Path:
    return cache_dir() / "runs"


def new_id() -> str:
    return "r3d-%s-%s" % (time.strftime("%Y%m%dT%H%M%S", time.gmtime()), secrets.token_hex(2))


def open_run(run_id: str) -> Run:
    """``KeyError`` for an id that is not a finished run of this workspace (an id never becomes a path before it matched the pattern)."""
    if not _ID.match(str(run_id or "")):
        raise KeyError(run_id)
    try:
        if run_id.startswith(OLD):
            return OldRun.read(cache_dir() / (run_id[len(OLD):] + ".npz"))
        return Run.open(runs_dir() / run_id)
    except (OSError, ValueError) as e:
        raise KeyError(run_id) from e


def all_runs() -> List[Run]:
    """Newest first."""
    out = []
    root = runs_dir()
    for d in sorted(root.iterdir(), reverse=True) if root.is_dir() else []:
        if d.is_dir() and not d.name.endswith(PART):
            try:
                out.append(Run.open(d))
            except (OSError, ValueError):
                continue
    return out


def of_motor(die: str, config: str) -> List[Run]:
    return [r for r in all_runs() if (r.doc.get("inputs") or {}).get("die") == die and (r.doc.get("inputs") or {}).get("config") == config]


def older(fingerprints: Iterable[str]) -> List[Run]:
    """Solves of the older tab whose geometry and materials are exactly these: they carry no name of a motor, so nothing else can be said to belong here."""
    want = {f for f in fingerprints if f}
    out = []
    for npz in sorted(cache_dir().glob("*__magnet_*.npz")) if want and cache_dir().is_dir() else []:
        if npz.name.split("__")[0] in want:
            try:
                out.append(OldRun.read(npz))
            except (OSError, ValueError):
                continue
    return out


def size(run: Run) -> int:
    return sum(int(f.get("bytes") or 0) for f in (run.doc.get("files") or {}).values())


def row(run: Run) -> Dict[str, Any]:
    d = run.doc
    return {"run_id": run.id, "created_utc": d.get("created_utc"), "finished_utc": d.get("finished_utc"), "preset": d.get("preset"), "solve_type": d.get("solve_type"),
            "duty": (d.get("inputs") or {}).get("duty"), "older": bool(d.get("older")), "cells": (d.get("mesh") or {}).get("cells"), "states": len(d.get("states") or []),
            "wall_s": (d.get("solver") or {}).get("wall_s"), "converged": (d.get("solver") or {}).get("converged"), "bytes": size(run)}


def delete(run_id: str) -> None:
    if str(run_id).startswith(OLD):
        raise PermissionError("a solve of the older tab is not deleted here")
    shutil.rmtree(open_run(run_id).folder)


def drop_unfinished() -> None:
    """Folders of runs that were cut off by a restart.  Called when a run starts, and a workspace has one run at a time: none of them is alive."""
    root = runs_dir()
    for d in root.glob("*" + PART) if root.is_dir() else []:
        shutil.rmtree(d, ignore_errors=True)


def tidy(keep_per_motor: int = KEEP_PER_MOTOR, keep_bytes: int = KEEP_BYTES) -> List[str]:
    """Remove the oldest runs above the two limits; the newest run of every preset of every motor stays."""
    held, count, total, gone = set(), {}, 0, []
    for r in all_runs():
        i = r.doc.get("inputs") or {}
        motor = (i.get("die"), i.get("config"))
        first = (*motor, r.doc.get("preset")) not in held
        held.add((*motor, r.doc.get("preset")))
        if not first and (count.get(motor, 0) >= keep_per_motor or total + size(r) > keep_bytes):
            shutil.rmtree(r.folder, ignore_errors=True)
            gone.append(r.id)
            continue
        count[motor] = count.get(motor, 0) + 1
        total += size(r)
    return gone


def measured(engine_cost: Mapping[str, str], version: Optional[str] = None) -> List[Dict[str, Any]]:
    """Finished runs of this workspace in the shape of ``settings.MEASURED``.  A run at one rotor angle counts with its whole time, from the start of the process to
    the files: the angle alone leaves out the inductances and the start, a third of it.  Without the time of measuring the d axis: a motor needs that once.
    ``version``: of the solver that answers now; the runs of its other versions were faster or slower and are left out."""
    out = []
    for r in all_runs():
        d, t, s = r.doc, r.doc.get("timing") or {}, r.doc.get("solver") or {}
        engine = d.get("cost_engine") or engine_cost.get(str(d.get("solve_type")))
        if version and engine in PRISMS and str(s.get("version") or "") != version:
            continue
        if engine and t.get("first_s") and (d.get("mesh") or {}).get("unknowns"):
            whole = float(s.get("wall_s") or 0.0) - float(d.get("daxis_s") or 0.0) if t.get("states") == 1 else 0.0
            out.append({"engine": engine, "cells": d["mesh"].get("cells"), "unknowns": d["mesh"]["unknowns"], "first_s": max(t["first_s"], whole), "next_s": t.get("next_s"),
                        "gb": s.get("peak_gb") or None, "threads": s.get("threads"), "from": "run of %s UTC" % str(d.get("finished_utc") or "")[:16].replace("T", " ")})
    return out


def axis_seconds() -> Optional[float]:
    """How long measuring the d axis took in the runs of this workspace that had to do it, the middle one of them; ``None`` = no run had to."""
    took = sorted(float(r.doc["daxis_s"]) for r in all_runs() if r.doc.get("daxis_s"))
    return took[len(took) // 2] if took else None
