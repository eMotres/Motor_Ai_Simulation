"""The specification of a PROPELLER or OTHER project (owner 2026-12-13: «для пропеллеров нужно сделать спецификацию, и для Другие
гибкую спецификацию, в которой можно описать все что нужно»).

One engine for every project type whose form is a data file: ``<kind>_schema.json`` beside this module holds the steps and the
fields in EN + zh-CN, so the list changes without code.  The answers are stored beside the project as ``<kind>_spec.json``
(``{schema_version, revision, updated_at, updated_by, fields}``) and every save appends what changed to
``<kind>_spec_history.jsonl``, as the controller specification does.  The same edit rule as the motor and the controller
specification (``access.can_edit_spec``).  Internal only: no order flow, no prices, no MCP tool; the help assistant prepares changes of it
for the people of that rule (``assistant_sheets``).

Field kinds: ``text`` / ``longtext``, ``number`` (``min`` / ``max`` are hard validation limits, ``integer``), ``range`` (min / max),
``choice``, ``multi``, ``bool``, ``list`` (short texts) and ``rows`` (a table: typed columns of ``text`` / ``longtext`` / ``number`` /
``choice``, ``max_rows``).  ``required`` marks what the form counts as answered; it never blocks a save.  Values are stored in SI
or the unit the schema names; a display hint such as ``inch`` (show inches beside mm) is the form's business."""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

KINDS = ("propeller", "other")
_TEXT_MAX = {"text": 200, "longtext": 4000}
_LIST_MAX = 30
_ROWS_MAX = 100


@lru_cache(maxsize=None)
def schema(kind: str) -> dict:
    if kind not in KINDS:
        raise KeyError(kind)
    with Path(__file__).with_name(f"{kind}_schema.json").open(encoding="utf-8") as fh:
        return json.load(fh)


def file_name(kind: str) -> str:
    return f"{kind}_spec.json"


def history_name(kind: str) -> str:
    return f"{kind}_spec_history.jsonl"


def fields(kind: str) -> dict[str, dict]:
    return {f["id"]: f for s in schema(kind)["sections"] for f in s["fields"]}


def empty(kind: str) -> dict:
    return {"schema_version": schema(kind)["schema_version"], "revision": 0, "updated_at": None, "updated_by": None, "fields": {}}


def _number(spec: dict, v: Any, path: str) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        raise ValueError(f"{path}: a number is expected")
    x = float(v)
    if spec.get("integer") and x != int(x):
        raise ValueError(f"{path}: a whole number is expected")
    lo, hi = spec.get("min"), spec.get("max")
    if lo is not None and x < float(lo):
        raise ValueError(f"{path}: at least {lo:g}")
    if hi is not None and x > float(hi):
        raise ValueError(f"{path}: at most {hi:g}")
    return int(x) if spec.get("integer") else x


def _text(v: Any, path: str, limit: int) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ValueError(f"{path}: text is expected")
    if len(v) > limit:
        raise ValueError(f"{path}: at most {limit} characters")
    return v.strip()


def _choice(spec: dict, v: Any, path: str) -> str | None:
    if v is None or v == "":
        return None
    if not isinstance(v, str) or v not in {o["value"] for o in spec.get("options") or []}:
        raise ValueError(f"{path}: not one of the choices")
    return v


def _cell(spec: dict, v: Any, path: str) -> Any:
    kind = spec.get("kind", "text")
    if kind in _TEXT_MAX:
        return _text(v, path, _TEXT_MAX[kind])
    if kind == "number":
        return _number(spec, v, path)
    if kind == "choice":
        return _choice(spec, v, path)
    raise ValueError(f"{path}: unknown column kind {kind}")


def _blank(x: Any) -> bool:
    return x is None or x == "" or x == [] or (isinstance(x, dict) and all(_blank(y) for y in x.values()))


def _value(field: dict, v: Any, path: str) -> Any:
    kind = field["kind"]
    if kind in _TEXT_MAX:
        return _text(v, path, _TEXT_MAX[kind])
    if kind == "number":
        return _number(field, v, path)
    if kind == "range":
        if v is None:
            return None
        if not isinstance(v, dict) or set(v) - {"min", "max"}:
            raise ValueError(f"{path}: min / max expected")
        out = {k: _number(field, v.get(k), f"{path}.{k}") for k in ("min", "max")}
        if out["min"] is not None and out["max"] is not None and out["min"] > out["max"]:
            raise ValueError(f"{path}: min is above max")
        return out
    if kind == "choice":
        return _choice(field, v, path)
    if kind == "bool":
        if v is None or v == "":
            return None
        if not isinstance(v, bool):
            raise ValueError(f"{path}: yes / no expected")
        return v
    if kind == "multi":
        v = [] if v is None else v
        opts = [o["value"] for o in field.get("options") or []]
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v) or set(v) - set(opts):
            raise ValueError(f"{path}: not among the choices")
        return [o for o in opts if o in v]
    if kind == "list":
        v = v or []
        if not isinstance(v, list) or len(v) > _LIST_MAX:
            raise ValueError(f"{path}: a list of at most {_LIST_MAX} entries")
        out = []
        for i, item in enumerate(v):
            t = _text(item, f"{path}[{i}]", 200)
            if t and t not in out:
                out.append(t)
        return out
    if kind == "rows":
        v = v or []
        cols = {c["id"]: c for c in field["columns"]}
        limit = int(field.get("max_rows") or _ROWS_MAX)
        if not isinstance(v, list) or len(v) > limit:
            raise ValueError(f"{path}: at most {limit} rows")
        out = []
        for i, row in enumerate(v):
            if not isinstance(row, dict) or set(row) - set(cols):
                raise ValueError(f"{path}[{i}]: columns {', '.join(cols)} expected")
            r = {c: _cell(spec, row.get(c), f"{path}[{i}].{c}") for c, spec in cols.items()}
            if not _blank(r):                             # an empty row is dropped, the order of the others is kept
                out.append(r)
        return out
    raise ValueError(f"{path}: unknown kind {kind}")


def normalize(kind: str, raw: Any) -> dict:
    """The submitted ``fields`` map checked against the schema of ``kind``; ``ValueError`` names the first wrong value.  An empty
    answer is left out, so an untouched field and a cleared one store the same."""
    if not isinstance(raw, dict):
        raise ValueError("fields must be an object")
    known = fields(kind)
    unknown = sorted(set(raw) - set(known))
    if unknown:
        raise ValueError(f"unknown fields: {', '.join(unknown)}")
    out = {}
    for fid, v in raw.items():
        value = _value(known[fid], v, fid)
        if not _blank(value):
            out[fid] = value
    rule = CHECKS.get(kind)
    if rule:
        errors = [c for c in rule(out) if c["level"] == "error"]
        if errors:
            raise ValueError(f"{errors[0]['field']}: {errors[0]['message']}")
    return out


def stored(kind: str, raw: Any) -> dict:
    """A stored ``fields`` map read under today's schema: a value that no longer fits (a field removed from the schema, a choice
    renamed) is left out rather than failing the read; the file itself is never rewritten by a read."""
    if not isinstance(raw, dict):
        return {}
    known = fields(kind)
    out = {}
    for fid, v in raw.items():
        if fid not in known:
            continue
        try:
            value = _value(known[fid], v, fid)
        except ValueError:
            continue
        if not _blank(value):
            out[fid] = value
    return out


def changes(kind: str, before: dict, after: dict) -> list[dict]:
    """Field by field what a save changed, in schema order (a removed answer is ``None``).  A table also names the rows that were
    added, removed or edited (``rows``: ``{"added": n, "removed": n, "edited": n}``)."""
    out = []
    known = fields(kind)
    for fid in [f for f in known if f in before or f in after]:
        b, a = before.get(fid), after.get(fid)
        if b == a:
            continue
        row = {"field": fid, "before": b, "after": a}
        if known[fid]["kind"] == "rows":
            bl, al = list(b or []), list(a or [])
            common = sum(1 for x, y in zip(bl, al) if x != y)
            row["rows"] = {"added": max(0, len(al) - len(bl)), "removed": max(0, len(bl) - len(al)), "edited": common}
        out.append(row)
    return out


def completeness(kind: str, values: dict) -> dict:
    """``{answered, total, missing}`` over the fields the schema marks ``required`` (a table counts with at least one row)."""
    req = [fid for fid, f in fields(kind).items() if f.get("required")]
    missing = [fid for fid in req if _blank(values.get(fid))]
    return {"answered": len(req) - len(missing), "total": len(req), "missing": missing}


def checks(kind: str, values: dict) -> list[dict]:
    """The cross-field checks of ``kind`` on a stored map: ``[{field, level: error | warning | info, code, message, ...}]``."""
    rule = CHECKS.get(kind)
    return rule(values) if rule else []


# ── propeller (fields and rules from US · propeller, ~/jobs/propeller_spec_fields_2026-12-13.md) ──────────────────────────────

G = 9.80665
RHO = {"air": 1.225, "sea_water": 1025.0, "fresh_water": 998.0}


def _isa_speed_of_sound(t_c: float) -> float:
    return math.sqrt(1.4 * 287.05 * (t_c + 273.15))


def _propeller_checks(v: dict) -> list[dict]:
    out: list[dict] = []
    d_max, d_min = v.get("diameter_max_mm"), v.get("diameter_min_mm")
    if d_max is not None and d_min is not None and d_min > d_max:
        out.append({"field": "diameter_min_mm", "level": "error", "code": "diameters", "message": "the smallest diameter is above the largest"})
    points = v.get("design_points") or []
    for i, p in enumerate(points):
        if p.get("thrust_N") is None and p.get("shaft_power_W") is None:
            out.append({"field": "design_points", "row": i, "level": "warning", "code": "no_load", "message": "give a thrust or a shaft power at this point"})
        if p.get("altitude_m") is not None and p.get("density_kgm3") is not None:
            out.append({"field": "design_points", "row": i, "level": "warning", "code": "two_airs",
                        "message": "altitude and density are both given: the density is used, the altitude is ignored"})
        if p.get("airspeed_ms") is None:
            out.append({"field": "design_points", "row": i, "level": "warning", "code": "no_airspeed", "message": "give the axial airspeed (0 for hover / static)"})
    fluid = v.get("fluid") or ("sea_water" if v.get("application") == "marine" else "air")
    d_m = (d_max or 0.0) / 1000.0
    for i, p in enumerate(points):
        rpm = p.get("rpm") or v.get("rpm_max")
        if not (rpm and d_m):
            continue
        tip = math.pi * d_m * float(rpm) / 60.0
        if fluid == "air":
            mach_max = v.get("tip_mach_max") or 0.7
            a = _isa_speed_of_sound(float(p.get("temperature_C") if p.get("temperature_C") is not None else 15.0))
            if tip > mach_max * a:
                out.append({"field": "design_points", "row": i, "level": "warning", "code": "tip_speed", "tip_speed_ms": round(tip, 1),
                            "message": f"tip speed {tip:.0f} m/s at the largest diameter is above Mach {mach_max:g} ({mach_max * a:.0f} m/s)"})
        elif v.get("tip_speed_max_ms") and tip > float(v["tip_speed_max_ms"]):
            out.append({"field": "design_points", "row": i, "level": "warning", "code": "tip_speed", "tip_speed_ms": round(tip, 1),
                        "message": f"tip speed {tip:.0f} m/s at the largest diameter is above the limit {v['tip_speed_max_ms']:g} m/s"})
    mass, rotors = v.get("vehicle_mass_kg"), v.get("rotor_count")
    if mass and rotors and not any(p.get("name") == "hover" for p in points):
        out.append({"field": "design_points", "level": "info", "code": "no_hover", "hover_thrust_N": round(mass * G / rotors, 2),
                    "message": f"no hover point: the vehicle mass gives {mass * G / rotors:.1f} N per rotor"})
    if fluid != "air" and v.get("application") not in (None, "marine"):
        out.append({"field": "fluid", "level": "warning", "code": "fluid", "message": "a water propeller on an application that is not marine"})
    return out


# ── other (the flexible specification; worked example: our thrust stand, US · thruststand) ──────────────────────────────────────

_OPEN_TABLES = ("requirements", "interfaces", "constraints", "safety", "acceptance_tests")


def _other_checks(v: dict) -> list[dict]:
    out: list[dict] = []
    ids: dict[str, int] = {}
    for i, r in enumerate(v.get("requirements") or []):
        no = (r.get("no") or "").strip()
        if not no:
            continue
        if no.casefold() in ids:
            out.append({"field": "requirements", "row": i, "level": "warning", "code": "number_twice", "message": f"the number {no} is used twice (also row {ids[no.casefold()] + 1})"})
        else:
            ids[no.casefold()] = i
        if r.get("priority") == "must" and not r.get("verification"):
            out.append({"field": "requirements", "row": i, "level": "warning", "code": "unverified", "message": "a must requirement without a verification"})
    # a test may prove a requirement, a safety item, an interface or a constraint (A6 -> S1, R24: US · thruststand 2026-12-13)
    provable = set(ids) | {(r.get("no") or "").strip().casefold() for t in ("safety", "interfaces", "constraints") for r in v.get(t) or []}
    for i, r in enumerate(v.get("acceptance_tests") or []):
        named = [x.strip() for x in (r.get("requirements") or "").replace(";", ",").split(",") if x.strip()]
        stray = [x for x in named if x.casefold() not in provable]
        if stray:
            out.append({"field": "acceptance_tests", "row": i, "level": "warning", "code": "unknown_rows", "message": f"no requirement, safety, interface or constraint row numbered {', '.join(stray)}"})
    for table in _OPEN_TABLES:
        n = sum(1 for r in v.get(table) or [] if r.get("status") == "open")
        if n:
            out.append({"field": table, "level": "info", "code": "rows_open", "open": n, "message": f"{n} row(s) still open"})
    q = sum(1 for r in v.get("open_questions") or [] if r.get("state") != "answered")
    if q:
        out.append({"field": "open_questions", "level": "info", "code": "questions_open", "open": q, "message": f"{q} question(s) not answered"})
    return out


CHECKS: dict[str, Callable[[dict], list[dict]]] = {"propeller": _propeller_checks, "other": _other_checks}
