"""Reader of one flow result: ``result.json`` and the ``.glb`` pictures beside it.

The file comes from another program, so nothing in it is taken on trust: the structure is checked here again (not with the solver's own ``validate``), only
the files the views name can be opened, and ``verdict`` decides on the server whether the numbers are a result.  A run that failed one of its checks, or
that lacks one of the checks a result of its kind needs, leaves this module without its numbers.
"""
from __future__ import annotations

import json
import math
import re
import struct
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

FORMAT, VERSION = "flow-result", 1
RESULT = "result.json"
KINDS = ("gap", "housing_inside", "housing_outside", "open_motor", "whole_motor", "propeller", "check")
BASIS = ("given", "measured", "calculated", "assumed", "app_estimate", "published")
MAX_JSON, MAX_GLB = 8 * 2 ** 20, 200 * 2 ** 20
#: everything that is a number of the run; a run with a failed check is answered without these
NUMBERS = ("headline", "statements", "tables", "series", "heat_paths", "losses", "limits", "compare", "coupling", "temperatures", "mesh_study")
#: what a result has to prove before its numbers are shown: every one of these checks is there and passed.  A kind without a list has no reference case
#: behind it yet, so nothing can prove it; it gets its list together with that case.
REQUIRED = {("gap", "open"): ("complete", "heat_balance", "mass_balance", "y_plus", "mesh", "settled_heat"),
            ("gap", "closed"): ("complete", "heat_balance", "torque_balance", "top_speed", "y_plus", "mesh", "settled_heat")}
#: on top of those of its kind when losses and temperatures were ordered or delivered
REQUIRED_COUPLED = ("loop_balance", "loop_table", "loop_change")
_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,79}\.glb$")
_LISTS = ("inputs", "checks", "tables", "series", "views", "losses", "limits", "statements", "sources")


class ResultError(ValueError):
    """The folder does not hold a result this version can read."""


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _dict(v: Any) -> Dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _rows(v: Any) -> List[Dict[str, Any]]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def files_of(doc: Mapping[str, Any]) -> List[str]:
    return [str(f.get("file")) for v in _rows(doc.get("views")) for f in _rows(v.get("files"))]


def problems(doc: Any, folder: Optional[Path] = None) -> List[str]:
    """What keeps this document from being read; empty = it can be shown."""
    if not isinstance(doc, dict):
        return ["not an object"]
    if doc.get("format") != FORMAT or doc.get("version") != VERSION:
        return ["format %r version %r, this page reads %s %d" % (doc.get("format"), doc.get("version"), FORMAT, VERSION)]
    bad = ["%s is not a list" % k for k in _LISTS if not isinstance(doc.get(k), list)]
    if doc.get("kind") not in KINDS:
        bad.append("unknown kind %r" % doc.get("kind"))
    if doc.get("state") not in ("running", "finished", "stopped", "failed"):
        bad.append("unknown state %r" % doc.get("state"))
    b = _dict(doc.get("belongs_to"))
    if not all(isinstance(b.get(k), str) for k in ("die", "configuration", "duty")):
        bad.append("belongs_to does not name die, configuration and duty")
    bad += ["input %r has the unknown basis %r" % (q.get("name"), q.get("basis")) for q in _rows(doc.get("inputs")) if q.get("basis") not in BASIS]
    for c in _rows(doc.get("checks")):
        if c.get("ok") not in (True, False, None):
            bad.append("check %r is neither passed, failed nor open" % c.get("name"))
    for s in _rows(doc.get("series")):
        for ln in _rows(s.get("lines")):
            if len(ln.get("x") or []) != len(ln.get("y") or []):
                bad.append("series %r: x and y differ in length" % s.get("id"))
    for name in files_of(doc):
        if not _FILE.match(name):
            bad.append("file name %r is not allowed" % name)
        elif folder is not None:
            why = glb_problem(folder / name)
            if why:
                bad.append("%s: %s" % (name, why))
    return bad


def glb_problem(path: Path) -> Optional[str]:
    """Header and description of a binary glTF: one buffer inside the file, every view inside the buffer, nothing loaded from elsewhere."""
    try:
        if path.is_symlink() or not path.is_file():
            return "missing"
        size = path.stat().st_size
        if size > MAX_GLB:
            return "larger than %d MB" % (MAX_GLB // 2 ** 20)
        with open(path, "rb") as f:
            head = f.read(20)
            if len(head) < 20:
                return "not a glb file"
            magic, version, total, n, kind = struct.unpack("<IIIII", head)
            if magic != 0x46546C67 or version != 2 or total != size or kind != 0x4E4F534A or n > size - 20:
                return "not a glb file"
            d = json.loads(f.read(n))
        buffers = d.get("buffers") or []
        if len(buffers) > 1 or any("uri" in x for x in buffers) or d.get("images") or d.get("extensionsRequired"):
            return "refers to something outside the file"
        room = size - 28 - n
        for v in d.get("bufferViews") or []:
            if int(v.get("byteOffset", 0)) < 0 or int(v.get("byteOffset", 0)) + int(v["byteLength"]) > room:
                return "is cut off"
    except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error):
        return "not a glb file"
    return None


def read(folder: Path) -> Dict[str, Any]:
    """The document of a folder, checked.  ``ResultError`` says what is wrong with it."""
    p = folder / RESULT
    try:
        if p.is_symlink() or p.stat().st_size > MAX_JSON:
            raise ResultError("result.json is too large")
        doc = json.loads(p.read_text(encoding="utf-8"), parse_constant=lambda s: None)
    except (OSError, UnicodeDecodeError) as e:
        raise ResultError("result.json cannot be read") from e
    except json.JSONDecodeError as e:
        raise ResultError("result.json is not JSON") from e
    bad = problems(doc, folder)
    if bad:
        raise ResultError("; ".join(bad[:6]))
    return doc


# ── may the numbers be shown? ──

def _judge(c: Mapping[str, Any]) -> Optional[bool]:
    """Passed, failed or open.  A value beyond its limit has failed whatever the file says; without a value nothing has passed."""
    value, limit = _num(c.get("value")), _num(c.get("limit"))
    if c.get("ok") is False or (value is not None and limit is not None and abs(value) > limit * (1 + 1e-9)):
        return False
    return True if c.get("ok") is True and value is not None else None


def required(doc: Mapping[str, Any]) -> Optional[tuple]:
    """Ids of the checks this result needs; ``None`` = nobody has a reference case for its kind."""
    own = REQUIRED.get((str(doc.get("kind")), str(doc.get("variant"))))
    coupled = doc.get("coupling") or _dict(doc.get("settings")).get("coupled")
    return own and own + (REQUIRED_COUPLED if coupled else ())


def verdict(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """``status``: passed | failed | unchecked | unfinished.  Only ``passed`` lets the numbers out.

    ``missing``: ids of required checks that are not there or not answered, and names of other checks that have a limit and no answer.
    """
    rows = [(c, _judge(c)) for c in _rows(doc.get("checks"))]
    failed, need = [str(c.get("name")) for c, ok in rows if ok is False], required(doc)
    seen = {str(c.get("id")) for c, ok in rows if ok is not None}
    missing = ["reference_case"] if need is None else [i for i in need if i not in seen]
    missing += [str(c.get("name")) for c, ok in rows if ok is None and c.get("limit") is not None and str(c.get("id")) not in missing]
    status = "unfinished" if doc.get("state") != "finished" else "failed" if failed else "unchecked" if missing else "passed"
    judged = sum(ok is not None for _c, ok in rows)
    return {"status": status, "usable": status == "passed", "failed": failed, "missing": missing, "judged": judged, "open": len(rows) - judged}


def temperatures(doc: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Temperatures this run CALCULATED: ``[{part, mean_c, max_c, unc, low_c, high_c, from}]``; ``low_c`` / ``high_c`` are the range of the mean.

    The nodes of ``heat_paths`` are not read here: in a run without coupling they are the surface temperatures it was given, not an answer.
    """
    out = [{"part": str(t.get("part")), "mean_c": _num(t.get("mean")), "max_c": _num(t.get("max")), "unc": _num(t.get("unc")), "low_c": _num(t.get("low")), "high_c": _num(t.get("high")), "from": "result"}
           for t in _rows(doc.get("temperatures")) if t.get("basis") == "calculated"]
    if out:
        return [t for t in out if t["mean_c"] is not None or t["max_c"] is not None]
    c = _dict(doc.get("coupling"))
    passes = _rows(c.get("passes"))
    if not passes or c.get("settled") is not True:
        return []
    last = passes[-1]
    return [{"part": part, "mean_c": _num(last.get(key)), "max_c": None, "unc": None, "low_c": None, "high_c": None, "from": "coupling"}
            for part, key in (("winding", "winding_c"), ("magnet", "magnet_c"), ("housing", "housing_c"), ("bearing", "bearing_c")) if _num(last.get(key)) is not None]


def public(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The document for the browser.  Without a passed verdict every number of the run is taken out here, on the server, and named under ``withheld``."""
    v = verdict(doc)
    out = {k: doc.get(k) for k in ("id", "kind", "variant", "title", "subtitle", "belongs_to", "created_at", "state", "solver", "run", "settings", "inputs", "method", "checks", "views", "sources", *NUMBERS)}
    out["temperatures"] = temperatures(doc)
    if not v["usable"]:
        out["withheld"] = [k for k in NUMBERS if out.get(k)]
        for k in NUMBERS:
            out[k] = [] if isinstance(doc.get(k), list) or k in ("temperatures", "headline") else None
        out["run"] = {k: x for k, x in _dict(doc.get("run")).items() if k != "history"}
    out["verdict"] = v
    return out
