"""Reader of one flow result: ``result.json`` and the ``.glb`` pictures beside it.

The file comes from another program, so nothing in it is taken on trust: the structure is checked here again (not with the solver's own ``validate``), only
the files the views name can be opened, and ``verdict`` decides on the server whether the numbers are a result.  The limits are those of this server; what the
file says about limits and success can only refuse a result, never let it pass, and sums and differences are counted here again from their parts: every mesh, every
start of the coupled rounds and the heat that comes out answer for themselves.  A run that failed one of its checks, or that lacks one of the checks a result of
its kind needs, leaves this module without its numbers.  One that passed is still a calculation: ``conditions`` go with its numbers, a point with few time steps is
a preview, and a motor whose shape nobody has compared before is called "not checked" (``unproved``).
"""
from __future__ import annotations

import json
import math
import re
import struct
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from . import area as A

FORMAT, VERSION = "flow-result", 1
RESULT = "result.json"
KINDS = ("gap", "housing_inside", "housing_outside", "open_motor", "whole_motor", "propeller", "check")
BASIS = ("given", "measured", "calculated", "assumed", "app_estimate", "published")
MAX_JSON, MAX_GLB = 8 * 2 ** 20, 200 * 2 ** 20
#: everything that is a number of the run; a run with a failed check is answered without these
NUMBERS = ("headline", "statements", "tables", "series", "heat_paths", "losses", "limits", "compare", "coupling", "temperatures", "mesh_study", "meshes", "conditions")
#: words of a verdict that let the numbers out: a result, a result for a shape nobody has compared before, a look with too few time steps
USABLE = ("passed", "unproved", "preview")
#: time steps an electrical period from which a coupled point is a final one (the rule of the company); less = a preview
FINAL_STEPS = 96
#: the limits of this server by the id of the check: at most (of the amount) or at least.  %, %, %, W (1 % of the heat, see ``limits_of``), -, -, %, %, %, times the speed of the rotor,
#: %, times that friction crosses a cell in a step, %, number of records, %; and for losses and temperatures together %, %, K, K, K, K, K
MOST, LEAST = "<=", ">="
LIMITS = {"complete": (LEAST, 99.9), "heat_balance": (MOST, 2.0), "mass_balance": (MOST, 0.5), "watts": (MOST, None), "y_plus": (MOST, 1.0), "y_plus_sides": (MOST, 4.0), "mesh": (MOST, 10.0),
          "settled_heat": (MOST, 3.0), "torque_balance": (MOST, 3.0), "top_speed": (MOST, 1.15), "settled_cross_flow": (MOST, 20.0), "viscous_number": (MOST, 2.0), "records": (MOST, 2.0), "both_sides": (MOST, 0.0), "one_shape": (MOST, 0.5),
          "loop_balance": (MOST, 2.0), "loop_table": (MOST, 1.0), "loop_change": (MOST, 0.3), "loop_in_out": (MOST, 0.3), "loop_bearing": (MOST, 5.0), "loop_starts": (MOST, 0.6), "loop_starts_bearing": (MOST, 5.0)}
#: of the air around a whole motor: % of its walls under wall layers, % of the cells, reasons why it has not come to rest, % of the heat, % of the thrust, % of the air through the slot
#: mouths.  Its gap is a calculation of its own, with the limits from above under names that begin with "gap_"
_INSIDE = ("complete", "heat_balance", "mass_balance", "y_plus", "y_plus_sides", "mesh", "settled_heat", "viscous_number", "records", "both_sides", "one_shape")
LIMITS.update({"wall_layers": (LEAST, 90.0), "speed_limit": (MOST, 0.001), "settled": (MOST, 0.0), "swing": (MOST, 5.0), "thrust": (MOST, 2.0), "stream": (MOST, 6.0)}, **{"gap_" + i: LIMITS[i] for i in _INSIDE})
#: share of the heat that two ways of counting the same watts may differ by, and kelvin for the same temperature written twice
SAME_WATTS, SAME_K = 0.01, 0.06
#: what a result has to prove before its numbers are shown: every one of these checks is there and passed.  A kind without a list has no reference case
#: behind it yet, so nothing can prove it; it gets its list together with that case.
_GAP = ("complete", "heat_balance", "watts", "y_plus", "y_plus_sides", "mesh", "settled_heat", "viscous_number", "records", "both_sides", "one_shape")
#: Behind the whole motor stand a cylinder with measured heat and one motor on a test stand; what the method missed there comes with every result (condition ``one_motor``).
REQUIRED = {("gap", "open"): (*_GAP, "mass_balance"), ("gap", "closed"): (*_GAP, "torque_balance", "top_speed"),
            ("open_motor", "open"): ("heat_balance", "y_plus", "wall_layers", "speed_limit", "settled", "mesh", "swing", "stream", *("gap_" + i for i in _INSIDE))}
#: on top of those of its kind when losses and temperatures were ordered or delivered
REQUIRED_COUPLED = ("loop_balance", "loop_table", "loop_change", "loop_in_out")
#: numbers of ONE mesh (a row of ``meshes``) -> the check whose limit it has to keep by itself: a mesh that is out of balance is not made good by a finer one
ROW = {"reached_pct": "complete", "heat_balance_pct": "heat_balance", "heat_halves_pct": "settled_heat", "viscous_number": "viscous_number", "unrecorded_pct": "records", "y_plus": "y_plus", "y_plus_sides": "y_plus_sides"}
ROW_OPEN, ROW_CLOSED, ROW_DEEP = {"mass_balance_pct": "mass_balance"}, {"torque_pct": "torque_balance", "top_speed": "top_speed"}, {"cross_flow_pct": "settled_cross_flow"}
ROW_AROUND, ROW_BLADES = {"heat_balance_pct": "heat_balance", "y_plus": "y_plus", "layers_pct": "wall_layers", "at_limit_pct": "speed_limit", "open": "settled", "swing_pct": "swing"}, {"thrust_pct": "thrust"}
#: the arrows of a whole motor that its gap calculation answers for
AT_GAP = ("rotor", "magnet", "stator", "winding")
#: two meshes are two when the finer one has so many times the cells of the coarser one
FINER = 1.3
#: the conditions whose number has to be known; the others are words
WITH_NUMBER = ("steps", "preview", "air_at", "no_radiation", "wash", "pole_pattern", "no_radiation_out", "distance", "one_motor")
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
    if doc.get("kind") == "open_motor" and _dict(doc.get("scope")).get("propeller"):
        need += ("thrust",)                                  # the blades are not in the mesh: they are there as forces on the air
    if doc.get("variant") == "closed" and any((_num(m.get("layers")) or 0) > 1 for m in _rows(doc.get("meshes"))):
        need += ("settled_cross_flow",)
    if loop or settings.get("coupled"):
        need += REQUIRED_COUPLED
        turning = any(x.get("id") == "bearings" for x in _rows(doc.get("losses"))) or any(x.get("bearings") is True for x in _rows(loop.get("starts")))
        if turning:
            need += ("loop_bearing",)
        if settings.get("fineness") == "fine" or loop.get("other_start") or len(_rows(loop.get("starts"))) > 1:
            need += ("loop_starts", "loop_starts_bearing") if turning else ("loop_starts",)
    return need


# The solver writes these numbers into its checks, and here they are counted once more from their parts.  Both sides count them by one rule, so that a sound run is not refused for a
# second definition (``test_both_sides_count_the_same``).

def heat_open_pct(into: Optional[float], out: Optional[float], back: Optional[float] = 0.0) -> Optional[float]:
    """Per cent of the heat passing through the air that one side misses (``gap_result.heat_paths``).  What passes is the larger side, or half of all that surfaces and stream carry: where one
    surface takes ``back`` what another one gives, both sides are small and what passes is not."""
    return None if into is None or out is None else 100.0 * (into - out) / max(abs(into), abs(out), 0.5 * (abs(into) + abs(out)) + (back or 0.0), 1e-30)


def mesh_pct(levels: List[tuple], dims: int) -> float:
    """How much the answer hangs on the mesh, per cent (``gap_result.mesh_study``).  ``levels`` = two or more (cells, value) from coarse to fine, ``dims`` = directions that were refined
    together.  Three meshes that come nearer in order: 1.25 times what is left to a mesh without size (Celik et al.); otherwise three times the last step, or the largest one when they grow."""
    (c2, f2), (c3, f3) = levels[-2:]
    b, size = f3 - f2, max(abs(f3), 1e-30)
    a = f2 - levels[-3][1] if len(levels) > 2 else 0.0
    if len(levels) < 3 or a * b <= 0.0 or abs(b) >= abs(a):
        return 300.0 * (abs(b) if len(levels) < 3 or abs(b) < abs(a) else max(abs(a), abs(b))) / size
    r21, r32, p = (c2 / levels[-3][0]) ** (1.0 / dims), (c3 / c2) ** (1.0 / dims), 1.0
    for _ in range(200):
        p = min(max(abs(math.log(abs(a / b)) + math.log((r32 ** p - 1.0) / (r21 ** p - 1.0))) / math.log(r32), 0.2), 6.0)
    return 125.0 * abs(b) / (r32 ** p - 1.0) / size


def _sum(parts: Any) -> Optional[float]:
    """Of ``{name: watts}``; ``None`` when there are none or one of them is not a number."""
    have = [_num(v) for v in _dict(parts).values()]
    return None if not have or None in have else sum(have)


def _near(a: Optional[float], b: Optional[float], share: float) -> bool:
    return a is not None and b is not None and abs(a - b) <= share * max(abs(b), 1e-30)


def _whole_window(m: Mapping[str, Any]) -> Optional[bool]:
    """Do the records of this case begin before the planned time of averaging and end behind it?"""
    a, b = (([_num(x) for x in m[k]] if isinstance(m.get(k), list) and len(m[k]) == 2 else [None, None]) for k in ("window_turns", "recorded_turns"))
    return None if None in (*a, *b) or not a[1] > a[0] else b[0] <= a[0] * (1 + 1e-9) + 1e-12 and b[1] >= a[1] * (1 - 1e-9)


class _Count:
    """What this server counted again: ``failed`` = id of the check -> the worst number that broke its limit (``None`` = there is no number for it), ``missing`` = what has no answer."""

    def __init__(self, own: Mapping[str, tuple]):
        self.own, self.failed, self.missing = own, {}, []

    def number(self, check: str, value: Optional[float]) -> None:
        good = _keeps(value, *self.own[check])
        if good is None:
            self.missing.append(check)
        elif not good:
            have, least = self.failed.get(check), self.own[check][0] == LEAST
            self.failed[check] = value if have is None or (value < have if least else abs(value) > abs(have)) else have

    def yes(self, check: str, good: Optional[bool]) -> None:
        if good is None:
            self.missing.append(check)
        elif not good:
            self.failed.setdefault(check, None)


def _levels(rows: List[Dict[str, Any]]) -> Optional[List[tuple]]:
    """These meshes from coarse to fine as (cells, value); ``None`` = they are no comparison of two."""
    out = sorted(((_num(m.get("cells")), _num(m.get("value"))) for m in rows), key=lambda x: x[0] or 0.0)
    good = len(out) > 1 and all(v is not None and (n or 0.0) > 0.0 for n, v in out) and all(b >= FINER * a for (a, _), (b, _) in zip(out, out[1:]))
    return out if good else None


def _finest(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return max(rows, key=lambda m: _num(m.get("cells")) or 0.0, default={})


def _dims(m: Mapping[str, Any]) -> int:
    return 3 if (_num(m.get("layers")) or 0) > 1 else 2


def _told(doc: Mapping[str, Any], levels: List[tuple], unit: Any) -> bool:
    """Is the study made of these meshes, and does the headline say what the finest of them says?"""
    study = sorted(((_num(x.get("cells")), _num(x.get("value"))) for x in _rows(_dict(doc.get("mesh_study")).get("levels"))), key=lambda x: x[0] or 0.0)
    answer = [_num(h.get("value")) for h in _rows(doc.get("headline")) if h.get("unit") == unit]
    return len(study) == len(levels) and all(_near(a, n, 1e-3) and _near(b, v, 1e-3) for (a, b), (n, v) in zip(study, levels)) and any(_near(v, levels[-1][1], 1e-3) for v in answer)


def _one_motor(rows: List[Dict[str, Any]], scope: Mapping[str, Any], c: _Count, check: str = "one_shape", role: str = "mesh") -> None:
    """Every case stands for the same motor: built from the same lines, with the poles that the scope names and the cross-section of the air of the finest mesh."""
    prints, areas, poles = [m.get("shape") for m in rows], [_num(m.get("air_mm2")) for m in rows], [_num(m.get("poles")) for m in rows]
    finest = _num(_finest([m for m in rows if m.get("role") == role]).get("air_mm2"))
    if not all(prints) or None in areas or None in poles or not finest or _num(scope.get("poles_in_flow")) is None:
        return c.yes(check, None)
    c.yes(check, len(set(prints)) == 1 and set(poles) == {_num(scope["poles_in_flow"])})
    c.number(check, max((100.0 * (a / finest - 1.0) for a in areas), key=abs))


def _cases(doc: Mapping[str, Any], c: _Count) -> None:
    """Every case behind the answer against the limits by itself.  Two different meshes at least, and what they differ by is counted here again."""
    rows, is_open = _rows(doc.get("meshes")), doc.get("variant") == "open"
    into, out, back = heat_through(doc)
    for m in rows:
        for key, check in {**ROW, **(ROW_OPEN if is_open else ROW_CLOSED), **(ROW_DEEP if not is_open and (_num(m.get("layers")) or 0) > 1 else {})}.items():
            c.number(check, _num(m.get(key)))
        c.number("heat_balance", heat_open_pct(_num(m.get("heat_in_w")), _num(m.get("heat_out_w")), back))      # from the watts, whatever per cent stands beside them; ``back`` is that of the finest mesh
        c.yes("both_sides", _whole_window(m))
    if rows:
        _one_motor(rows, _dict(doc.get("scope")), c)
    meshes = [m for m in rows if m.get("role") == "mesh"]
    levels, finest = _levels(meshes), _finest(meshes)
    if levels is None:
        return c.missing.append("meshes")
    if is_open and not any(m.get("role") == "half_head" for m in rows):          # the lower end of the range comes from it
        c.missing.append("half_head")
    c.number("mesh", mesh_pct(levels, _dims(finest)))
    if _told(doc, levels, finest.get("unit")):
        c.yes("arrows", _arrows(doc, finest))
    else:
        c.missing.append("same_numbers")
    c.number("heat_balance", heat_open_pct(into, out, back))                     # the arrows as they are shown, the air that leaves with them


def _whole_motor(doc: Mapping[str, Any], c: _Count) -> None:
    """A motor in the wash, the same for it: every mesh of the air around it by itself; every mesh of its gap and slot mouths, which were calculated by themselves; what the answer hangs on
    either of them; and that one stream goes through both."""
    rows, scope = _rows(doc.get("meshes")), _dict(doc.get("scope"))
    around, inside = ([m for m in rows if m.get("role") == x] for x in ("mesh", "gap"))
    into, out, back = heat_through(doc)
    mouths = [w for i, w in _given(doc).items() if i in AT_GAP]
    taken = min(sum(w for w in mouths if w > 0), -sum(w for w in mouths if w < 0)) if mouths and None not in mouths else None
    for m in around:
        for key, check in {**ROW_AROUND, **(ROW_BLADES if scope.get("propeller") else {})}.items():
            c.number(check, _num(m.get(key)))
        c.number("heat_balance", heat_open_pct(_num(m.get("heat_in_w")), _num(m.get("heat_out_w"))))
    for m in inside:
        for key, check in {**ROW, **ROW_OPEN}.items():
            c.number("gap_" + check, _num(m.get(key)))
        c.number("gap_heat_balance", heat_open_pct(_num(m.get("heat_in_w")), _num(m.get("heat_out_w")), taken))
        c.yes("gap_both_sides", _whole_window(m))
    a, b, finest = _levels(around), _levels(inside), _finest(around)
    if a is None or b is None or not a[-1][1]:
        return c.missing.append("meshes")
    prints, stream = [m.get("shape") for m in around], _num(finest.get("slots_g_s"))
    c.yes("one_shape", len(set(prints)) == 1 if all(prints) else None)
    _one_motor(inside, scope, c, "gap_one_shape", "gap")
    c.number("mesh", mesh_pct(a, 3))
    c.number("gap_mesh", mesh_pct(b, _dims(_finest(inside))) * abs(b[-1][1] / a[-1][1]))      # of the whole answer
    for m in inside:
        c.number("stream", 100.0 * (_num(m.get("slots_g_s")) / stream - 1.0) if stream and _num(m.get("slots_g_s")) is not None else None)
    if _told(doc, a, finest.get("unit")):
        c.yes("arrows", _arrows(doc, finest) and taken is not None and abs(sum(mouths) - b[-1][1]) <= SAME_WATTS * abs(a[-1][1]))
    else:
        c.missing.append("same_numbers")
    c.number("heat_balance", heat_open_pct(into, out, back))


def _given(doc: Mapping[str, Any]) -> Dict[str, Optional[float]]:
    """What each surface gives to the air, W, by the arrows of the picture."""
    return {str(k.get("from")): _num(k.get("watts")) for k in _rows(_dict(doc.get("heat_paths")).get("links")) if k.get("to") == "air"}


def heat_through(doc: Mapping[str, Any]) -> tuple:
    """(watts into the air, watts out of it, watts that one surface takes back from another one) from the arrows of the picture.  Open ends: what the surfaces give together, and what the
    air carries out.  Closed: what the warm surfaces give, and what the others take."""
    links = _rows(_dict(doc.get("heat_paths")).get("links"))
    to, off = [_num(k.get("watts")) for k in links if k.get("to") == "air"], [_num(k.get("watts")) for k in links if k.get("from") == "air"]
    if not to or None in to:
        return None, None, None
    given, taken = sum(w for w in to if w > 0), -sum(w for w in to if w < 0)
    return (sum(to), None if not off or None in off else sum(off), min(given, taken)) if doc.get("variant") == "open" else (given, taken, 0.0)


def _arrows(doc: Mapping[str, Any], finest: Mapping[str, Any]) -> bool:
    """Do the heat arrows speak of the same motor as the answer?  Open ends: together they are its watts.  Closed: what the rotor side gives lies between the smallest and the largest
    difference of temperature times its W/K.  A per cent cannot see that one of them is counted for a slice and the other one for the stack."""
    paths = _dict(doc.get("heat_paths"))
    watts = _given(doc)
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


def _starts(doc: Mapping[str, Any], c: _Count, twice: bool) -> None:
    """Every start of the rounds of losses and temperatures against the limits by itself: settled, its losses against the heat that leaves, both added up here, and its last changes.  A
    second one that has not settled proves nothing, however near its temperatures lie.  The numbers that are shown have to be those of the first one."""
    loop = _dict(doc.get("coupling"))
    starts = _rows(loop.get("starts"))
    if not starts or (twice and len({str(s.get("start")) for s in starts}) < 2):
        c.missing.append("starts")
    for s in starts:
        given, gone = _sum(s.get("losses_w")), _sum(s.get("paths_w"))
        c.yes("loop_settled", s.get("settled") is True)
        c.number("loop_balance", 100.0 * (given - gone) / given if given and gone is not None else None)      # of the losses, as ``run.start_row`` counts it
        if not (_near(_num(s.get("in_w")), given, SAME_WATTS) and _near(_num(s.get("out_w")), gone, SAME_WATTS)):
            c.missing.append("same_numbers")
        for key, check in (("table_pct", "loop_table"), ("change_k", "loop_change"), ("in_out_k", "loop_in_out"), *((("bearing_k", "loop_bearing"),) if s.get("bearings") is not False else ())):
            c.number(check, _num(s.get(key)))
        if _num(s.get("steps")) is None:
            c.missing.append("conditions")
    if len(starts) > 1:
        for keys, check in ((("winding_c", "magnet_c"), "loop_starts"), *(((("bearing_c",), "loop_starts_bearing"),) if any(s.get("bearings") is not False for s in starts) else ())):
            have = [[_num(s.get(k)) for s in starts] for k in keys]
            c.number(check, None if any(None in row for row in have) else max(max(row) - min(row) for row in have))
    if starts:
        shown = {str(t.get("part")): _num(t.get("mean")) for t in _rows(doc.get("temperatures")) if t.get("basis") == "calculated"}
        last = (_rows(loop.get("passes")) or [{}])[-1]
        same_k = all(a is not None and b is not None and abs(a - b) <= SAME_K for part, key in (("winding", "winding_c"), ("magnet", "magnet_c")) for b in [_num(starts[0].get(key))] for a in (_num(last.get(key)), *([shown[part]] if part in shown else [])))
        losses = {str(i): x.get("watts") for i, x in enumerate(_rows(doc.get("losses"))) if x.get("counted") is True}
        table = next((t for t in _rows(doc.get("tables")) if t.get("id") == "budget"), None)
        if not same_k or not _near(_sum(losses), _sum(starts[0].get("losses_w")), SAME_WATTS) or (table and not _near(_sum({str(i): x.get("watts") for i, x in enumerate(_rows(table.get("rows")))}), _sum(starts[0].get("paths_w")), SAME_WATTS)):
            c.missing.append("same_numbers")


def _again(doc: Mapping[str, Any], own: Mapping[str, tuple], need: Optional[tuple]) -> _Count:
    """The meshes and the starts of the rounds, each held against the limits by itself; nothing for a kind that has no reference case."""
    c = _Count(own)
    if need is not None:
        (_whole_motor if doc.get("kind") == "open_motor" else _cases)(doc, c)
        if _dict(doc.get("coupling")):
            _starts(doc, c, "loop_starts" in need)
    return c


def steps_of(doc: Mapping[str, Any]) -> Optional[float]:
    """Time steps an electrical period of a coupled result, the fewest of its starts; ``None`` = the flow alone, or not said."""
    loop = _dict(doc.get("coupling"))
    have = [x for x in (_num(loop.get("steps")), *(_num(s.get("steps")) for s in _rows(loop.get("starts")))) if x is not None]
    return min(have) if have else None


def not_compared(doc: Mapping[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """What of this motor nobody has calculated and looked at before (``area.not_compared``), and what the solver says about it in its own words when this server sees nothing.  ``None`` = the
    result does not say enough about the motor."""
    s, kind = _dict(doc.get("scope")), str(doc.get("variant"))
    if doc.get("kind") == "open_motor" and (_num(s.get("around")) is None or "propeller" not in s):
        return None
    if kind not in A.SHAPES or any(_num(s.get(k)) is None for k in ("slots", "poles", "poles_in_flow")) or any(_num(x) is None for k in A.SHAPES[kind] for x in (s[k] if isinstance(s.get(k), list) and s[k] else [s.get(k)])):
        return None
    return A.not_compared(s, kind == "open") or [{"key": "words", "text": str(x)[:300]} for x in (s.get("outside") if isinstance(s.get("outside"), list) else [])[:6]]


def conditions(doc: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Under which conditions the numbers hold, to be said beside them: ``[{"id", "text", "value", "unit"}]``.  Which of them belong to a result is decided here; the file gives the numbers
    and may add conditions of its own."""
    said, scope = {str(c.get("id")): c for c in _rows(doc.get("conditions"))}, _dict(doc.get("scope"))
    steps, is_open = steps_of(doc), doc.get("variant") == "open"
    quick = steps is not None and steps < FINAL_STEPS
    loop, poles = ["preview" if quick else "steps", "losses_held"] if _dict(doc.get("coupling")) else ["given_surfaces"], ["pole_pattern"] if _num(scope.get("poles_in_flow")) != _num(scope.get("poles")) else []
    if doc.get("kind") == "open_motor":
        need = ["not_measured_motor", *loop, "one_motor", "conduction_app", "air_at", "no_transition_outside", "touching_parts", "no_radiation_out", *(["distance"] if scope.get("propeller") else []), *poles]
    else:
        need = ["not_measured", *loop, *(["other_paths"] if len(loop) > 1 else []), "air_at", "no_radiation", "no_transition", *(["wash", "fresh_air"] if is_open else []), *poles]
    own = {"steps": steps, "preview": steps, "pole_pattern": _num(scope.get("poles_in_flow"))}
    line = lambda i, c: {"id": i, "text": str(c.get("text") or "")[:300], "value": own[i] if i in own else _num(c.get("value")), "unit": str(c.get("unit") or "")[:20]}  # noqa: E731
    return [line(i, said.get(i, {})) for i in need] + [line(i, c) for i, c in said.items() if i not in need and i not in own and c.get("text")]


def verdict(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """``status``: unfinished | failed | unchecked, and those that let the numbers out: preview (too few time steps), unproved (nobody has compared a motor of this shape before), passed.

    ``failed`` and ``missing``: ids of the checks of this server, and names of others: one that failed, one that has a limit and no answer.  ``preview`` = the time steps when there are too
    few of them, ``not_compared`` = what of the motor is new: both are told, whichever of the two gives the status.
    """
    own, new = limits_of(doc), None
    rows = [(c, _judge(c, own)) for c in _rows(doc.get("checks"))]
    word = lambda c: str(c["id"]) if c.get("id") in own else str(c.get("name"))  # noqa: E731
    failed, need = [word(c) for c, ok in rows if ok is False], required(doc)
    passed = {str(c.get("id")) for c, ok in rows if ok is True}
    if need is None:
        missing = ["reference_case"]
    else:
        again = _again(doc, own, need)
        failed, missing = failed + list(again.failed), [i for i in need if i not in passed] + again.missing
        mark = _dict(doc.get("fingerprint"))
        prints, by = _dict(mark.get("cases")), _dict(mark.get("programs"))
        if not mark.get("order") or not mark.get("solver") or not prints or len({str(p) for p in prints.values()}) < len(prints) or any(m.get("name") not in prints for m in _rows(doc.get("meshes"))):
            missing.append("fingerprint")                    # of the order, and one of its own for every case behind the answer
        if not by.get("app") or not by.get("cfd") or any(m.get("programs") != by["cfd"] for m in _rows(doc.get("meshes"))):
            missing.append("programs")                       # half of an answer from one version of the flow program and half from another
        loop = _dict(doc.get("coupling"))
        if "loop_change" in need and loop.get("settled") is not True:
            (failed if loop else missing).append("loop_settled")
        new = not_compared(doc)
        if new is None:
            missing.append("scope")
        if any(c["value"] is None for c in conditions(doc) if c["id"] in WITH_NUMBER):
            missing.append("conditions")
    missing += [word(c) for c, ok in rows if ok is None and c.get("limit") is not None]
    failed = list(dict.fromkeys(failed))
    missing = [m for m in dict.fromkeys(missing) if m not in failed]
    steps = steps_of(doc)
    quick = steps if steps is not None and steps < FINAL_STEPS else None
    status = "unfinished" if doc.get("state") != "finished" else "failed" if failed else "unchecked" if missing else "preview" if quick is not None else "unproved" if new else "passed"
    judged = sum(ok is not None for _c, ok in rows)
    return {"status": status, "usable": status in USABLE, "failed": failed, "missing": missing, "judged": judged, "open": len(rows) - judged, "preview": quick, "not_compared": new or []}


#: said beside a check that the file calls passed and that failed when it was counted here again
RECOUNTED = "counted again from its parts, the file says otherwise"


def checks(doc: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The checks for the page: with the limit and the answer of this server, ``at_least`` = the limit is the least.  Where one failed that was counted here again, the number that failed
    stands there and not the one of the file."""
    own = limits_of(doc)
    failed, out = _again(doc, own, required(doc)).failed, []
    for c in _rows(doc.get("checks")):
        i = str(c.get("id") or "")
        row = {**c, "ok": _judge(c, own), **({"limit": own[i][1], "at_least": own[i][0] == LEAST} if i in own else {})}
        if i in failed and row["ok"] is not False:
            row.update(ok=False, note=RECOUNTED, **({"value": failed[i]} if failed[i] is not None else {}))
        out.append(row)
    return out


def temperatures(doc: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Temperatures this run CALCULATED: ``[{part, mean_c, max_c, unc, low_c, high_c, max_low_c, max_high_c, formulas_mean_c, formulas_max_c, from}]``; ``low_c`` / ``high_c`` are the range of
    the mean, ``max_low_c`` / ``max_high_c`` that of the hottest place, and only when the run calculated it; ``formulas_*`` = the same losses in the same map with today's formulas.

    The nodes of ``heat_paths`` are not read here: in a run without coupling they are the surface temperatures it was given, not an answer.
    """
    out = [{"part": str(t.get("part")), "mean_c": _num(t.get("mean")), "max_c": _num(t.get("max")), "unc": _num(t.get("unc")), "low_c": _num(t.get("low")), "high_c": _num(t.get("high")),
            "max_low_c": _num(t.get("max_low")), "max_high_c": _num(t.get("max_high")), "formulas_mean_c": _num(t.get("formulas_mean")), "formulas_max_c": _num(t.get("formulas_max")), "from": "result"} for t in _rows(doc.get("temperatures")) if t.get("basis") == "calculated"]
    if out:
        return [t for t in out if t["mean_c"] is not None or t["max_c"] is not None]
    c = _dict(doc.get("coupling"))
    passes = _rows(c.get("passes"))
    if not passes or c.get("settled") is not True:
        return []
    last = passes[-1]
    return [{"part": part, "mean_c": _num(last.get(key)), "max_c": None, "unc": None, "low_c": None, "high_c": None, "max_low_c": None, "max_high_c": None, "formulas_mean_c": None, "formulas_max_c": None, "from": "coupling"}
            for part, key in (("winding", "winding_c"), ("magnet", "magnet_c"), ("housing", "housing_c"), ("bearing", "bearing_c")) if _num(last.get(key)) is not None]


def public(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The document for the browser.  Without a passed verdict every number of the run is taken out here, on the server, and named under ``withheld``."""
    v = verdict(doc)
    out = {k: doc.get(k) for k in ("id", "kind", "variant", "title", "subtitle", "belongs_to", "created_at", "state", "solver", "run", "settings", "inputs", "method", "checks", "views", "sources", "scope", *NUMBERS)}
    out["temperatures"], out["checks"], out["conditions"] = temperatures(doc), checks(doc), conditions(doc)
    if _dict(doc.get("heat_paths")):                         # its balance is counted from the arrows that stand beside it
        into, gone, back = heat_through(doc)
        out["heat_paths"] = {**doc["heat_paths"], "balance": {"in_w": into, "out_w": gone, "open_pct": heat_open_pct(into, gone, back)}}
    if not v["usable"]:
        out["withheld"] = [k for k in NUMBERS if out.get(k)]
        for k in NUMBERS:
            out[k] = [] if isinstance(out.get(k), list) or k in ("temperatures", "headline") else None
        out["run"] = {k: x for k, x in _dict(doc.get("run")).items() if k != "history"}
    out["verdict"] = v
    return out
