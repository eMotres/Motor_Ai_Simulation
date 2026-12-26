"""Reader of one flow result: ``result.json`` and the ``.glb`` pictures beside it.

The file comes from another program, so nothing in it is taken on trust: the structure is checked here again (not with the solver's own ``validate``), only
the files the views name can be opened, and ``verdict`` decides on the server whether the numbers are a result.  The limits are those of this server; what the
file says about limits and success can only refuse a result, never let it pass.  A run that failed one of its checks, or that lacks one of the checks a result
of its kind needs, leaves this module without its numbers.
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
NUMBERS = ("headline", "statements", "tables", "series", "heat_paths", "losses", "limits", "compare", "coupling", "temperatures", "mesh_study", "meshes")
#: the limits of this server by the id of the check: at most (of the amount) or at least.  %, %, %, W (1 % of the heat, see ``limits_of``), -, -, %, %, %, times the speed of the rotor,
#: %, times that friction crosses a cell in a step, %; and for losses and temperatures together %, %, K, K, K, K
MOST, LEAST = "<=", ">="
LIMITS = {"complete": (LEAST, 99.9), "heat_balance": (MOST, 2.0), "mass_balance": (MOST, 0.5), "watts": (MOST, None), "y_plus": (MOST, 1.0), "y_plus_sides": (MOST, 4.0), "mesh": (MOST, 10.0),
          "settled_heat": (MOST, 3.0), "torque_balance": (MOST, 3.0), "top_speed": (MOST, 1.15), "settled_cross_flow": (MOST, 20.0), "viscous_number": (MOST, 2.0), "records": (MOST, 2.0),
          "loop_balance": (MOST, 2.0), "loop_table": (MOST, 1.0), "loop_change": (MOST, 0.3), "loop_in_out": (MOST, 0.3), "loop_bearing": (MOST, 5.0), "loop_starts": (MOST, 0.6)}
#: share of the heat that two ways of counting the same watts may differ by
SAME_WATTS = 0.01
#: what a result has to prove before its numbers are shown: every one of these checks is there and passed.  A kind without a list has no reference case
#: behind it yet, so nothing can prove it; it gets its list together with that case.
_GAP = ("complete", "heat_balance", "watts", "y_plus", "y_plus_sides", "mesh", "settled_heat", "viscous_number", "records")
REQUIRED = {("gap", "open"): (*_GAP, "mass_balance"), ("gap", "closed"): (*_GAP, "torque_balance", "top_speed")}
#: on top of those of its kind when losses and temperatures were ordered or delivered
REQUIRED_COUPLED = ("loop_balance", "loop_table", "loop_change", "loop_in_out")
#: numbers of ONE mesh (a row of ``meshes``) -> the check whose limit it has to keep by itself: a mesh that is out of balance is not made good by a finer one
ROW = {"reached_pct": "complete", "heat_balance_pct": "heat_balance", "heat_halves_pct": "settled_heat", "viscous_number": "viscous_number", "unrecorded_pct": "records"}
ROW_OPEN, ROW_CLOSED, ROW_DEEP = {"mass_balance_pct": "mass_balance"}, {"torque_pct": "torque_balance", "top_speed": "top_speed"}, {"cross_flow_pct": "settled_cross_flow"}
#: two meshes are two when the finer one has so many times the cells of the coarser one
FINER = 1.3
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

def _keeps(value: Optional[float], way: str, limit: Optional[float]) -> Optional[bool]:
    if value is None or limit is None:
        return None
    return value >= limit if way == LEAST else abs(value) <= limit


def limits_of(doc: Mapping[str, Any]) -> Dict[str, tuple]:
    """``LIMITS`` for this result: the one in watts follows from the heat that its warm surfaces give."""
    given = [w for w in (_num(k.get("watts")) for k in _rows(_dict(doc.get("heat_paths")).get("links")) if k.get("to") == "air") if w is not None and w > 0]
    return {**LIMITS, "watts": (MOST, SAME_WATTS * sum(given) if given else None)}


def _judge(c: Mapping[str, Any], own: Mapping[str, tuple]) -> Optional[bool]:
    """Passed, failed or open.  A check of this server keeps the limit of this server, whatever stands in the file; one that only the solver knows is taken at its word, against it and
    not for the result.  The solver must have held the value against a limit of its own as well: a file without one was not written by the solver that this server knows."""
    value, theirs, known = _num(c.get("value")), _num(c.get("limit")), own.get(str(c.get("id") or ""))
    if c.get("ok") is False:
        return False
    if known is None:
        return False if _keeps(value, MOST, theirs) is False else True if c.get("ok") is True and value is not None and theirs is not None else None
    good = _keeps(value, *known)
    return True if good and c.get("ok") is True and (known[0] == LEAST or theirs is not None) else False if good is False else None


def required(doc: Mapping[str, Any]) -> Optional[tuple]:
    """Ids of the checks this result needs; ``None`` = nobody has a reference case for its kind."""
    need = REQUIRED.get((str(doc.get("kind")), str(doc.get("variant"))))
    if need is None:
        return None
    settings, loop = _dict(doc.get("settings")), _dict(doc.get("coupling"))
    if doc.get("variant") == "closed" and any((_num(m.get("layers")) or 0) > 1 for m in _rows(doc.get("meshes"))):
        need += ("settled_cross_flow",)
    if loop or settings.get("coupled"):
        need += REQUIRED_COUPLED
        if any(x.get("id") == "bearings" for x in _rows(doc.get("losses"))):
            need += ("loop_bearing",)
        if settings.get("fineness") == "fine" or loop.get("other_start"):
            need += ("loop_starts",)
    return need


def _cases(doc: Mapping[str, Any], own: Mapping[str, tuple]) -> tuple:
    """Every case behind the answer against the limits by itself -> (failed, missing).  Two different meshes at least, and what they differ by is counted here again."""
    rows, is_open = _rows(doc.get("meshes")), doc.get("variant") == "open"
    failed, missing = [], []
    for m in rows:
        for key, check in {**ROW, **(ROW_OPEN if is_open else ROW_CLOSED), **(ROW_DEEP if not is_open and (_num(m.get("layers")) or 0) > 1 else {})}.items():
            good = _keeps(_num(m.get(key)), *own[check])
            if not good:
                (missing if good is None else failed).append(check)
    levels = sorted((m for m in rows if m.get("role") == "mesh"), key=lambda m: _num(m.get("cells")) or 0.0)
    cells, values = [_num(m.get("cells")) for m in levels], [_num(m.get("value")) for m in levels]
    if len(levels) < 2 or None in cells or None in values or any(b < FINER * a for a, b in zip(cells, cells[1:])):
        return failed, [*missing, "meshes"]
    if is_open and not any(m.get("role") == "half_head" for m in rows):          # the lower end of the range comes from it
        missing.append("half_head")
    if not _keeps(300.0 * abs(values[-1] - values[-2]) / max(abs(values[-1]), 1e-30), *own["mesh"]):      # three times the change between the two finest ones
        failed.append("mesh")
    study = [(_num(x.get("cells")), _num(x.get("value"))) for x in _rows(_dict(doc.get("mesh_study")).get("levels"))]
    answer = [_num(h.get("value")) for h in _rows(doc.get("headline")) if h.get("unit") == levels[-1].get("unit")]
    near = lambda a, b: a is not None and b is not None and abs(a - b) <= 1e-3 * abs(b)  # noqa: E731
    if len(study) != len(levels) or not all(near(a, c) and near(b, v) for (a, b), c, v in zip(sorted(study, key=lambda x: x[0] or 0.0), cells, values)) or not any(near(v, values[-1]) for v in answer):
        missing.append("same_numbers")
    elif not _arrows(doc, levels[-1]):
        failed.append("arrows")
    return failed, missing


def _arrows(doc: Mapping[str, Any], finest: Mapping[str, Any]) -> bool:
    """Do the heat arrows speak of the same motor as the answer?  Open ends: together they are its watts.  Closed: what the rotor side gives lies between the smallest and the largest
    difference of temperature times its W/K.  A per cent cannot see that one of them is counted for a slice and the other one for the stack."""
    paths = _dict(doc.get("heat_paths"))
    watts = {str(k.get("from")): _num(k.get("watts")) for k in _rows(paths.get("links")) if k.get("to") == "air"}
    at = {str(n.get("id")): _num(_dict(n.get("temperature_c")).get("mean")) for n in _rows(paths.get("nodes"))}
    value, side = _num(finest.get("value")), [w for w in ("rotor", "magnet") if w in watts]
    if value is None or not watts or None in watts.values():
        return False
    if doc.get("variant") == "open":
        return finest.get("unit") == "W" and abs(sum(watts.values()) - value) <= SAME_WATTS * abs(value)
    drops = [at[a] - at[b] for a in side for b in ("stator", "winding") if at.get(a) is not None and at.get(b) is not None]
    if finest.get("unit") != "W/K" or not drops:
        return False
    room = SAME_WATTS * abs(value) * max(abs(x) for x in drops) + 1e-12
    return value * min(drops) - room <= sum(watts[a] for a in side) <= value * max(drops) + room


def verdict(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """``status``: passed | failed | unchecked | unfinished.  Only ``passed`` lets the numbers out.

    ``failed`` and ``missing``: ids of the checks of this server, and names of others: one that failed, one that has a limit and no answer.
    """
    own = limits_of(doc)
    rows = [(c, _judge(c, own)) for c in _rows(doc.get("checks"))]
    word = lambda c: str(c["id"]) if c.get("id") in own else str(c.get("name"))  # noqa: E731
    failed, need = [word(c) for c, ok in rows if ok is False], required(doc)
    passed = {str(c.get("id")) for c, ok in rows if ok is True}
    if need is None:
        missing = ["reference_case"]
    else:
        missing = [i for i in need if i not in passed]
        more, gaps = _cases(doc, own)
        failed, missing = failed + more, missing + gaps
        mark = _dict(doc.get("fingerprint"))
        prints = _dict(mark.get("cases"))
        if not mark.get("order") or not mark.get("solver") or not prints or len({str(p) for p in prints.values()}) < len(prints) or any(m.get("name") not in prints for m in _rows(doc.get("meshes"))):
            missing.append("fingerprint")                    # of the order, and one of its own for every case behind the answer
        loop = _dict(doc.get("coupling"))
        if "loop_change" in need and loop.get("settled") is not True:
            (failed if loop else missing).append("loop_settled")
    missing += [word(c) for c, ok in rows if ok is None and c.get("limit") is not None]
    failed = list(dict.fromkeys(failed))
    missing = [m for m in dict.fromkeys(missing) if m not in failed]
    status = "unfinished" if doc.get("state") != "finished" else "failed" if failed else "unchecked" if missing else "passed"
    judged = sum(ok is not None for _c, ok in rows)
    return {"status": status, "usable": status == "passed", "failed": failed, "missing": missing, "judged": judged, "open": len(rows) - judged}


def checks(doc: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The checks for the page: with the limit and the answer of this server, ``at_least`` = the limit is the least."""
    own = limits_of(doc)
    return [{**c, "ok": _judge(c, own), **({"limit": own[c["id"]][1], "at_least": own[c["id"]][0] == LEAST} if c.get("id") in own else {})} for c in _rows(doc.get("checks"))]


def temperatures(doc: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Temperatures this run CALCULATED: ``[{part, mean_c, max_c, unc, low_c, high_c, max_low_c, max_high_c, from}]``; ``low_c`` / ``high_c`` are the range of the mean, ``max_low_c`` /
    ``max_high_c`` that of the hottest place, and only when the run calculated it.

    The nodes of ``heat_paths`` are not read here: in a run without coupling they are the surface temperatures it was given, not an answer.
    """
    out = [{"part": str(t.get("part")), "mean_c": _num(t.get("mean")), "max_c": _num(t.get("max")), "unc": _num(t.get("unc")), "low_c": _num(t.get("low")), "high_c": _num(t.get("high")),
            "max_low_c": _num(t.get("max_low")), "max_high_c": _num(t.get("max_high")), "from": "result"} for t in _rows(doc.get("temperatures")) if t.get("basis") == "calculated"]
    if out:
        return [t for t in out if t["mean_c"] is not None or t["max_c"] is not None]
    c = _dict(doc.get("coupling"))
    passes = _rows(c.get("passes"))
    if not passes or c.get("settled") is not True:
        return []
    last = passes[-1]
    return [{"part": part, "mean_c": _num(last.get(key)), "max_c": None, "unc": None, "low_c": None, "high_c": None, "max_low_c": None, "max_high_c": None, "from": "coupling"}
            for part, key in (("winding", "winding_c"), ("magnet", "magnet_c"), ("housing", "housing_c"), ("bearing", "bearing_c")) if _num(last.get(key)) is not None]


def public(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The document for the browser.  Without a passed verdict every number of the run is taken out here, on the server, and named under ``withheld``."""
    v = verdict(doc)
    out = {k: doc.get(k) for k in ("id", "kind", "variant", "title", "subtitle", "belongs_to", "created_at", "state", "solver", "run", "settings", "inputs", "method", "checks", "views", "sources", *NUMBERS)}
    out["temperatures"], out["checks"] = temperatures(doc), checks(doc)
    if not v["usable"]:
        out["withheld"] = [k for k in NUMBERS if out.get(k)]
        for k in NUMBERS:
            out[k] = [] if isinstance(doc.get(k), list) or k in ("temperatures", "headline") else None
        out["run"] = {k: x for k, x in _dict(doc.get("run")).items() if k != "history"}
    out["verdict"] = v
    return out
