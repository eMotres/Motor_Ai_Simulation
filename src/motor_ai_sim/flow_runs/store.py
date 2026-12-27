"""The folders: ``<shared root>/.flow/results/<id>/`` (finished results) and ``<shared root>/.flow/runs/<id>/`` (runs, see ``host``)."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import host as H, prints as P, result as R

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{2,79}$")
RUN_ID = re.compile(r"^flow-[0-9]{8}T[0-9]{6}-[0-9a-f]{6}$")
_cache: Dict[str, Tuple[Tuple[int, int], Optional[Dict[str, Any]], str]] = {}
_lock = threading.Lock()


def root() -> Path:
    env = os.environ.get("MOTRES_FLOW_DIR", "").strip()
    if env:
        return Path(env)
    from motor_ai_sim import workspace as ws
    return Path(str(ws.shared_root())) / ".flow"


def results_dir() -> Path:
    return root() / "results"


def runs_dir() -> Path:
    return root() / "runs"


def new_run_id() -> str:
    return "flow-%s-%s" % (time.strftime("%Y%m%dT%H%M%S", time.gmtime()), secrets.token_hex(3))


def write_json(path: Path, doc: Any) -> None:
    tmp = path.with_name(".%s.%s.tmp" % (path.name, secrets.token_hex(4)))
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _read(folder: Path) -> Tuple[Optional[Dict[str, Any]], str]:
    """The document and what is wrong with it; read again only when the file changed."""
    try:
        st = (folder / R.RESULT).stat()
    except OSError:
        return None, "result.json is missing"
    key, stamp = str(folder), (st.st_mtime_ns, st.st_size)
    with _lock:
        have = _cache.get(key)
    if have and have[0] == stamp:
        return have[1], have[2]
    try:
        doc, why = R.read(folder), ""
    except R.ResultError as e:
        doc, why = None, str(e)
    with _lock:
        _cache[key] = (stamp, doc, why)
    return doc, why


def folder(result_id: str) -> Path:
    """``KeyError`` for anything that is not the name of a result folder (an id never becomes a path before it matched the pattern)."""
    if not _ID.match(str(result_id or "")):
        raise KeyError(result_id)
    p = results_dir() / result_id
    if p.is_symlink() or not p.is_dir():
        raise KeyError(result_id)
    return p


def open_result(result_id: str) -> Dict[str, Any]:
    doc, _why = _read(folder(result_id))
    if doc is None:
        raise KeyError(result_id)
    return doc


def all_results() -> List[Tuple[str, Dict[str, Any]]]:
    """``(folder name, document)``, newest first.  A folder that cannot be read is left out (``broken`` names it)."""
    base, out = results_dir(), []
    for d in base.iterdir() if base.is_dir() else []:
        if _ID.match(d.name) and d.is_dir() and not d.is_symlink():
            doc, _why = _read(d)
            if doc is not None:
                out.append((d.name, doc))
    return sorted(out, key=lambda x: str(x[1].get("created_at") or ""), reverse=True)


def broken() -> List[Dict[str, str]]:
    base = results_dir()
    return [{"id": d.name, "why": _read(d)[1]} for d in sorted(base.iterdir()) if _ID.match(d.name) and d.is_dir() and _read(d)[0] is None] if base.is_dir() else []


def of_motor(die: str, config: str) -> List[Tuple[str, Dict[str, Any]]]:
    return [(i, d) for i, d in all_results() if (d["belongs_to"]["die"], d["belongs_to"]["configuration"]) == (die, config)]


def size(result_id: str) -> int:
    return sum(p.stat().st_size for p in folder(result_id).iterdir() if p.is_file())


def row(result_id: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    s = R._dict(doc.get("settings"))
    return {"id": result_id, "kind": doc.get("kind"), "title": doc.get("title"), "subtitle": doc.get("subtitle"), "created_at": doc.get("created_at"), "duty": doc["belongs_to"]["duty"],
            "fineness": s.get("fineness"), "coupled": bool(R._dict(doc.get("coupling")).get("passes")), "verdict": R.verdict(doc)["status"], "views": len(doc.get("views") or [])}


def file_result(source: Path, result_id: str) -> Dict[str, Any]:
    """Take a finished result into the store: read and check it first, then only ``result.json`` and the pictures it names are copied."""
    if not _ID.match(result_id):
        raise R.ResultError("bad id")
    doc = R.read(source)
    base = results_dir()
    base.mkdir(parents=True, exist_ok=True)
    part = base / (".%s.part" % result_id)
    part.mkdir()
    try:
        for name in [R.RESULT, *dict.fromkeys(R.files_of(doc))]:
            shutil.copyfile(source / name, part / name)
        os.replace(part, base / result_id)
    finally:
        if part.exists():
            shutil.rmtree(part, ignore_errors=True)
    return doc


def delete(result_id: str) -> None:
    p = folder(result_id)
    gone = p.with_name(".%s.%s.gone" % (p.name, secrets.token_hex(3)))
    os.replace(p, gone)                                      # out of every list at once; a reader that has a file open keeps it
    shutil.rmtree(gone, ignore_errors=True)


def retag(old: Tuple[str, Optional[str]], new: Tuple[str, Optional[str]], *, dry_run: bool = False) -> List[Tuple[Path, bytes]]:
    """The motor was renamed: say the new name in every result and in every waiting run of it.  ``(die, None)`` = every configuration of the die.
    The answer is every file with the bytes it had, so the rename can put them back."""
    done = []
    for base, name in ((results_dir(), R.RESULT), (runs_dir(), "spec.json")):
        for d in sorted(base.iterdir()) if base.is_dir() else []:
            doc = (H.read if name == "spec.json" else read_json)(d / name) if _ID.match(d.name) else None
            state = read_json(d / "state.json") if name == "spec.json" and _ID.match(d.name) else None
            b = R._dict((doc or state or {}).get("belongs_to"))      # an order that cannot be read any more: its motor stands in the state too
            if b.get("die") != old[0] or (old[1] is not None and b.get("configuration") != old[1]):
                continue
            done += [(f, f.read_bytes()) for f, has in ((d / name, doc), (d / "state.json", state)) if has is not None]
            if dry_run:
                continue
            now = {**b, "die": new[0], **({"configuration": new[1]} if new[1] is not None else {})}
            if state is not None:                            # the solver may have the order already, under the old name: its result carries the fingerprint of that one
                write_json(d / "state.json", {**state, "belongs_to": now, **({"renamed": [*R._rows(state.get("renamed")), {"belongs_to": b, "fingerprint": P.of_order(doc)}]} if doc is not None else {})})
            if doc is not None and name == "spec.json":
                doc["belongs_to"] = now
                H.write(d / name, {**doc, "fingerprint": P.of_order(doc)})
            elif doc is not None:
                write_json(d / name, {**doc, "belongs_to": now})
    return done
