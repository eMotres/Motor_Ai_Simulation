"""The settings a flow run has and the 2-D side has not: case, air, fineness, coupled or flow only.  And what a run is expected to take."""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Mapping, Optional

#: what can be ordered.  A case stands here once it was held against a published or measured one, not before
CASES = ("gap",)
FINENESS = ("coarse", "medium", "fine")
#: name -> (lowest, highest) that is a number for this field at all; outside = refused with a sentence, never moved into the range.  Which orders are calculated says ``area``
LIMITS = {"air_speed_ms": (0.0, 60.0), "air_temp_c": (-60.0, 90.0), "rpm": (0.0, 60000.0)}
AIR_TEMP_C = 25.0


def problem(field: str, code: str, text: str, **values: Any) -> Dict[str, Any]:
    return {"field": field, "code": code, "text": text, "values": values}


def defaults(today: Mapping[str, Any]) -> Dict[str, Any]:
    """Settings that work without knowing anything about flow: those of the duty, and where each came from."""
    closed = today.get("open") is False                      # a housed motor: the ends of the gap are closed, whatever blows along its outside
    speed = 0.0 if closed else today.get("air_speed_ms")
    air = today.get("air_temp_c")
    return {"values": {"case": "gap", "air_speed_ms": speed if speed is not None else 10.0, "air_temp_c": air if air is not None else AIR_TEMP_C, "rpm": today.get("rpm"), "fineness": "medium", "coupled": bool(today.get("current_a")) and not closed},
            "basis": {"air_speed_ms": "closed" if closed else "duty" if speed is not None else "assumed", "air_temp_c": "duty" if air is not None else "assumed", "rpm": "duty" if today.get("rpm") is not None else "missing"}}


def validate(raw: Mapping[str, Any], base: Mapping[str, Any]) -> Dict[str, Any]:
    """``{"settings", "problems"}``.  ``None`` or a missing key = the default of the duty."""
    out, bad = dict(base), []
    unknown = sorted(set(raw) - set(base))
    bad += [problem(k, "unknown", "unknown setting %s" % k) for k in unknown]
    for k, have in (("case", CASES), ("fineness", FINENESS)):
        v = raw.get(k)
        if v is not None:
            out[k] = v
            if v not in have:
                bad.append(problem(k, "choice", "%s: unknown choice %r" % (k, v)))
    if raw.get("coupled") is not None:
        out["coupled"] = raw["coupled"]
        if not isinstance(raw["coupled"], bool):
            bad.append(problem("coupled", "choice", "coupled: yes or no"))
    for k, (lo, hi) in LIMITS.items():
        v = raw.get(k)
        if v is None:
            v = base.get(k)
        out[k] = v
        if v is None:
            bad.append(problem(k, "missing", "%s is missing" % k))
        elif isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            bad.append(problem(k, "number", "%s is not a number" % k))
        elif not lo <= v <= hi:
            bad.append(problem(k, "range", "%s must lie between %g and %g" % (k, lo, hi), low=lo, high=hi))
    return {"settings": out, "problems": bad}


# ── time and memory, from measured runs only ──

def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0 else None


def measured_of(doc: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """What a finished result says about its own cost; ``None`` when it does not say for which settings."""
    s, m, solver = doc.get("settings") or {}, (doc.get("run") or {}).get("measured") or {}, doc.get("solver") or {}
    minutes = _num(m.get("minutes")) or (60.0 * _num(solver.get("hours")) if _num(solver.get("hours")) else None)
    if doc.get("state") != "finished" or s.get("case") not in CASES or s.get("fineness") not in FINENESS or not minutes:
        return None
    return {"case": s["case"], "fineness": s["fineness"], "coupled": bool(s.get("coupled")), "minutes": minutes, "cpus": _num(m.get("cpus") or solver.get("cpus")), "memory_gb": _num(m.get("memory_gb")),
            "cells": _num(m.get("cells")), "die": (doc.get("belongs_to") or {}).get("die"), "configuration": (doc.get("belongs_to") or {}).get("configuration"), "at": doc.get("created_at")}


def estimate(settings: Mapping[str, Any], measured: Iterable[Mapping[str, Any]], motor: Optional[tuple] = None) -> Optional[Dict[str, Any]]:
    """Expected minutes and memory of these settings.  No measured run of the same case, fineness and coupling = ``None``: nothing is guessed.

    A run of the same motor counts first (the newest).  Of other motors the longest one is taken: a motor of another size can take several times as long.
    """
    same = [m for m in measured if (m.get("case"), m.get("fineness"), bool(m.get("coupled"))) == (settings.get("case"), settings.get("fineness"), bool(settings.get("coupled"))) and _num(m.get("minutes"))]
    if not same:
        return None
    own = [m for m in same if motor and (m.get("die"), m.get("configuration")) == tuple(motor)]
    pick = max(own, key=lambda m: str(m.get("at") or "")) if own else max(same, key=lambda m: float(m["minutes"]))
    memory = _num(pick.get("memory_gb")) or max([x for x in (_num(m.get("memory_gb")) for m in same) if x], default=None)
    return {"minutes": round(float(pick["minutes"]), 1), "memory_gb": round(memory, 1) if memory else None, "cpus": _num(pick.get("cpus")), "cells": _num(pick.get("cells")),
            "basis": "same_motor" if own else "other_motor", "runs": len(same)}


def clean_measured(rows: Any) -> List[Dict[str, Any]]:
    """The list the solver side sends in ``runner.json``: only whole, known rows."""
    out = []
    for m in rows if isinstance(rows, list) else []:
        if isinstance(m, dict) and m.get("case") in CASES and m.get("fineness") in FINENESS and _num(m.get("minutes")):
            out.append({k: m.get(k) for k in ("case", "fineness", "minutes", "cpus", "memory_gb", "cells", "die", "configuration", "at")} | {"coupled": bool(m.get("coupled"))})
    return out[:500]
