"""The runs of one workspace: ``<workspace>/.static3d_cache/runs/<run_id>/``.  Finished runs only; a run in work has the ending ``.part``.  Beside them, in
``meshes/``, the last few meshes that were made without a run, for the page that shows the mesh; they open like runs and stand in no list of runs.

An administrator also reads the finished runs of the agent accounts, where they lie: nothing is copied, deleted or counted there.  Such a run is called
``<run_id>@<workspace>``, because two workspaces may hold the same id.  Whether the caller is an administrator is asked by the routes, not here."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import quote, urlencode

from .run_format import OLD, OldRun, Run
from .runner import PART
from .settings import PRISMS
from .coupled_result import validate as validate_coupled

KEEP_PER_MOTOR = 20
KEEP_BYTES = 10 * 10 ** 9
KEEP_MESHES = 12
_NEW = r"r3d-[0-9]{8}T[0-9]{6}-[0-9a-f]{4}"
MESH = "m3d-"
_ID = re.compile(r"^(%s|%s[0-9a-f]{24}|%s[0-9A-Za-z_.\-]{5,160})$" % (_NEW, MESH, OLD))
_OF_AGENT = re.compile(r"^(%s)@([0-9a-f]{16})$" % _NEW)


def cache_dir() -> Path:
    from motor_ai_sim.routes import static3d
    return Path(static3d._cache_dir())


def runs_dir() -> Path:
    return cache_dir() / "runs"


def meshes_dir() -> Path:
    return cache_dir() / "meshes"


def mesh_id(what: Mapping[str, Any]) -> str:
    """The name of the mesh that comes out of ``what``: asked for again, it is there already."""
    return MESH + hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:24]


def tidy_meshes(keep: int = KEEP_MESHES) -> None:
    """Room for the next mesh: all but the newest ones go, and what a restart cut off.  Called before one is made, and one is made at a time: none is in work."""
    root = meshes_dir()
    there = [d for d in root.iterdir() if d.is_dir()] if root.is_dir() else []
    made = sorted((d for d in there if not d.name.endswith(PART)), key=lambda d: d.stat().st_mtime, reverse=True)
    for d in made[keep:] + [d for d in there if d.name.endswith(PART)]:
        shutil.rmtree(d, ignore_errors=True)


def new_id() -> str:
    return "r3d-%s-%s" % (time.strftime("%Y%m%dT%H%M%S", time.gmtime()), secrets.token_hex(2))


def open_run(run_id: str) -> Run:
    """``KeyError`` for an id that is not a finished run of this workspace (an id never becomes a path before it matched the pattern)."""
    if not _ID.match(str(run_id or "")):
        raise KeyError(run_id)
    try:
        if run_id.startswith(OLD):
            return OldRun.read(cache_dir() / (run_id[len(OLD):] + ".npz"))
        run = Run.open((meshes_dir() if run_id.startswith(MESH) else runs_dir()) / run_id)
        validate_coupled(run.folder, run.doc)
        return run
    except (OSError, ValueError) as e:
        raise KeyError(run_id) from e


def _agents() -> Dict[str, Tuple[Path, str]]:
    """``{workspace: (its runs, the name of the account)}`` of the agent accounts, without the workspace of the caller.  Empty where all share one workspace."""
    from motor_ai_sim import users, workspace as W
    base = W.workspaces_root()
    if base is None:
        return {}
    mine = W.workspace().id
    return {w: (base / w / ".static3d_cache" / "runs", name) for w, name in ((W.workspace_id(e), n) for e, n in users.agent_accounts().items()) if w != mine}


def _of_agent(run: Run, ws: str, name: str) -> Run:
    run.doc = {**run.doc, "run_id": "%s@%s" % (run.folder.name, ws), "ran_by": name}
    return run


def is_of_agent(run_id: str) -> bool:
    return bool(_OF_AGENT.match(str(run_id or "")))


def open_of_agent(run_id: str) -> Run:
    """A finished run of an agent account; ``KeyError`` for everything else.  For administrators only."""
    m = _OF_AGENT.match(str(run_id or ""))
    at = _agents().get(m.group(2)) if m else None
    if m is None or at is None:
        raise KeyError(run_id)
    try:
        run = Run.open(at[0] / m.group(1))
        validate_coupled(run.folder, run.doc)
        return _of_agent(run, m.group(2), at[1])
    except (OSError, ValueError) as e:
        raise KeyError(run_id) from e


def agents_of_motor(die: Optional[str], config: Optional[str]) -> List[Run]:
    """The finished runs of the agent accounts for this motor of the catalogue.  For administrators only."""
    if not die or not config:
        return []
    return [_of_agent(r, ws, name) for ws, (folder, name) in _agents().items() for r in _in(folder) if _is_motor(r, die, config)]


def newest_first(runs: Iterable[Run]) -> List[Run]:
    return sorted(runs, key=lambda r: r.id, reverse=True)                            # an id begins with the time of its start


def all_runs() -> List[Run]:
    """Newest first."""
    return _in(runs_dir())


def _in(root: Path) -> List[Run]:
    out = []
    for d in sorted(root.iterdir(), reverse=True) if root.is_dir() else []:
        if d.is_dir() and not d.name.endswith(PART):
            try:
                run = Run.open(d)
                validate_coupled(run.folder, run.doc)
                out.append(run)
            except (OSError, ValueError):
                continue
    return out


def of_motor(die: str, config: str) -> List[Run]:
    return [r for r in all_runs() if _is_motor(r, die, config)]


def _is_motor(run: Run, die: Optional[str], config: Optional[str]) -> bool:
    i = run.doc.get("inputs") or {}
    return i.get("die") == die and i.get("config") == config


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
    total = sum(int(f.get("bytes") or 0) for f in (run.doc.get("files") or {}).values())
    if run.doc.get("solve_type") == "coupled":
        total += (run.folder / "thermal.json").stat().st_size
    return total


def link(run: Run) -> Optional[str]:
    """The address on this site that opens the 3-D page with this motor and this run (web/src/lib/linkedMotor.ts reads it); ``None`` for a run without a motor
    and for a mesh without a run."""
    i = run.doc.get("inputs") or {}
    if run.doc.get("older") or run.doc.get("only") or not i.get("die") or not i.get("config"):
        return None
    return "/?tab=static3d&" + urlencode({"die": i["die"], "config": i["config"], "run": run.id}, quote_via=quote)


def row(run: Run) -> Dict[str, Any]:
    d = run.doc
    return {"run_id": run.id, "created_utc": d.get("created_utc"), "finished_utc": d.get("finished_utc"), "preset": d.get("preset"), "solve_type": d.get("solve_type"),
            "duty": (d.get("inputs") or {}).get("duty"), "older": bool(d.get("older")), "cells": (d.get("mesh") or {}).get("cells"), "states": len(d.get("states") or []),
            "wall_s": (d.get("solver") or {}).get("wall_s"), "converged": (d.get("solver") or {}).get("converged"), "bytes": size(run), "link": link(run),
            **({"ran_by": d["ran_by"]} if d.get("ran_by") else {}),
            **({"thermal": {"passes": d["thermal"]["passes"], "heat_balance": d["thermal"]["heat_balance"]}} if d.get("solve_type") == "coupled" else {})}


def delete(run_id: str) -> None:
    if str(run_id).startswith(OLD):
        raise PermissionError("a solve of the older tab is not deleted here")
    if is_of_agent(run_id):
        raise PermissionError("a run of another account is not deleted here")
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
