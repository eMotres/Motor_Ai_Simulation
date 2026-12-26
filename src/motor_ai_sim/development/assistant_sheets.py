"""The assistant fills in the sheet of a controller, propeller or other project (owner 2026-12-25), for the people who may change it: the owner of
the project and administrators.  As for a motor (``assistant_spec``): the server reads what the person said, in the units the person used; the card shows
was -> now and what contradicts; the person's press saves through the same function as the page.  Nothing is calculated here.

A sheet of a controller holds three values side by side: only the REQUIREMENT is written here, what engineers simulated and measured stays as it is.
Asked on the page only: removing a row of a table or a build, and the numbers per year."""
from __future__ import annotations

import copy
import re
from functools import lru_cache
from typing import Any, Iterator, Optional

from fastapi import HTTPException

from motor_ai_sim import assistant_ops as ops
from motor_ai_sim.development import access, controller_spec as CS, project_type as PT, store, typed_spec as TS
from motor_ai_sim.development.assistant_spec import _NUMBER, _PRICE, YES_NO, Left, _choices, _label, _line, _plain, _shown, number
from motor_ai_sim.production import assistant_fields as AF, assistant_words
from motor_ai_sim.production.assistant_orders import Refused, _hit, _meant
from motor_ai_sim.production.order import OrderError

NAME = "specification.sheet"
KINDS = (PT.CONTROLLER, *TS.KINDS)
ON_PAGE = frozenset({"quantity_series"})
ENDS = {"min": ("smallest", "最小"), "nom": ("nominal", "额定"), "max": ("largest", "最大")}
NEW_ROW = ("new", "新")
#: the column a row is called by, besides its number
_NAMES = ("parameter", "interface", "constraint", "item", "test", "question", "label", "name")
#: one letter means another thing on a motor sheet (g: acceleration)
_UNIT = {"g": "gram"}
_N = r"([-+−]?\s*\d+(?:[.,]\d+)?)"
_SPAN = re.compile(rf"(?:from\b|от\b|从)?\s*{_N}\s*([^\d]*?)\s*(?:\.\.+|…|–|—|-|\bto\b|\bдо\b|至|到|~)\s*{_N}\s*(.*)", re.S | re.I)
#: two numbers with their units; a longer text is no range, and is not searched for one
MAX_SPAN = 120


# ── the questions ────────────────────────────────────────────────────────────

def _fields(kind: str) -> dict[str, dict]:
    return CS.fields() if kind == PT.CONTROLLER else TS.fields(kind)


def _ends(kind: str) -> tuple[str, ...]:
    return ("min", "nom", "max") if kind == PT.CONTROLLER else ("min", "max")


def _hint(kind: str, field: dict) -> str:
    unit, choices = field.get("unit"), " | ".join(str(v) for v, _ in _choices(field))
    what = {"range": "/".join("." + e for e in _ends(kind)), "multi": "several", "list": "list", "bool": "yes | no", "thresholds": ".<one of>, value with unit"}.get(field.get("kind") or "text", "")
    return "".join((f" ({unit})" if unit else "", f" [{what}]" if what else "", " [per build]" if field.get("per_build") else "", f": {choices}" if choices else ""))


_EXAMPLES = {
    PT.CONTROLLER: "An id marked per build takes the name of the build after a dot (i_cont.12S HV=40 A; bus_voltage.12S HV.min=36 V) whenever the person names one; without a build the value is meant for every one of them. "
                   "protections.<name>= takes the value it acts at with its unit (protections.over_current=120 A), or yes when only the protection is wanted. Only when the person wants a NEW build: builds+=12S.\n"
                   "Examples: [[OPERATION: specification.sheet, set=\"i_cont=40 A; can_protocol=dronecan; bus_voltage.min=18 V; bus_voltage.max=26 V; protections.ot_board=95 °C\"]]; "
                   "[[OPERATION: specification.sheet, rows=\"tests Thermal: pass=board below 95 °C after 30 min at 40 A\"]]",
    PT.PROPELLER: "The row of design_points is called by its name; a point with another name is custom and gets the name as its label.\n"
                  "Examples: [[OPERATION: specification.sheet, set=\"diameter_max_mm=22 in; blade_count=2; material+=carbon_fibre\"]]; "
                  "[[OPERATION: specification.sheet, rows=\"design_points hover: thrust_N=45 N, rpm=3200, airspeed_ms=0; design_points cruise: airspeed_ms=18 m/s\"]]",
    PT.OTHER: "What the thing has to do, reach or withstand is a row of requirements (parameter = what, value = the number, unit = its unit); a rule it must keep is a row of constraints; what is not decided yet is a row of open_questions.\n"
              "Examples: [[OPERATION: specification.sheet, rows=\"requirements new: parameter=Thrust range, value=0-500, unit=N, priority=must\"]]; "
              "[[OPERATION: specification.sheet, rows=\"requirements R12: value=600; acceptance_tests new: test=Repeatability, pass=within 0.5 % in 10 runs, requirements=R12\"]]",
}


@lru_cache(maxsize=None)
def words(kind: str) -> str:
    """The questions of one kind of sheet as the model reads them: examples, id, name, unit, choices.  No answer of any project."""
    lines, tables = [], []
    for fid, field in _fields(kind).items():
        if fid in ON_PAGE:
            continue
        if field["kind"] == "rows":
            tables.append(f"{fid} ({_label(field)['en']}): " + ", ".join(f"{c['id']}{_hint(kind, c)}" for c in field["columns"]))
        else:
            lines.append(f"{fid} {_label(field)['en']}{_hint(kind, field)}")
    return "\n".join([_EXAMPLES[kind], "The ids for set, with name, unit and choices:", *lines, "The tables for rows, with their columns:", *tables])


# ── the stored sheet ─────────────────────────────────────────────────────────

def _file(kind: str) -> str:
    return CS.FILE if kind == PT.CONTROLLER else TS.file_name(kind)


def _doc(project: dict) -> dict:
    doc = store.load_json(project["id"], _file(PT.of(project)), {})
    return doc if isinstance(doc, dict) else {}


def _stored(kind: str, raw: Any) -> dict:
    return CS.stored(raw) if kind == PT.CONTROLLER else TS.stored(kind, raw)


def _normal(kind: str, values: dict) -> dict:
    return CS.normalize(values) if kind == PT.CONTROLLER else TS.normalize(kind, values)


def _builds(values: dict) -> list[str]:
    answer = values.get("builds")
    return list(answer.get("value") or []) if isinstance(answer, dict) else []


def _get(kind: str, field: dict, answer: Any, build: str = "") -> Any:
    """The requirement in one answer: a number, ``{min, nom, max}``, ``{protection: {value, unit}}``, a text, a list or the rows."""
    if kind != PT.CONTROLLER:
        return answer
    if isinstance(answer, dict) and "builds" in answer:
        answer = answer["builds"].get(build)
    answer = answer if isinstance(answer, dict) else {}
    if field["kind"] in ("number", "range"):
        return ((answer.get("values") or {}).get("requirement") or {}).get("value")
    if field["kind"] == "thresholds":
        return {opt: {"unit": item.get("unit") or "", "value": ((item.get("values") or {}).get("requirement") or {}).get("value")} for opt, item in (answer.get("value") or {}).items()}
    return answer.get("value")


def _put(kind: str, field: dict, answer: Any, build: str, value: Any) -> Any:
    """The answer with this requirement in it; the results beside it and their sources stay."""
    if kind != PT.CONTROLLER:
        return value
    if build:
        answers = dict(answer["builds"]) if isinstance(answer, dict) and "builds" in answer else {}
        return {"builds": {**answers, build: _put(kind, field, answers.get(build), "", value)}}
    if field["kind"] in ("number", "range"):
        columns = dict((answer or {}).get("values") or {})
        return {"values": {**columns, "requirement": {"value": value, "ref": (columns.get("requirement") or {}).get("ref") or ""}}}
    if field["kind"] == "thresholds":
        out = {}
        for opt, asked in value.items():
            columns = dict((((answer or {}).get("value") or {}).get(opt) or {}).get("values") or {})
            out[opt] = {"unit": asked["unit"], "values": {**columns, "requirement": {"value": asked["value"], "ref": (columns.get("requirement") or {}).get("ref") or ""}}}
        return {"value": out}
    return {"value": value}


# ── what the person said ─────────────────────────────────────────────────────

def _said(text: str) -> list[tuple[str, str, str]]:
    """``"i_cont.12S HV=40 A; can_protocol=dronecan; standards+=CE"`` -> ``[(id, "+" | "-" | "", value)]``: what stands after the dot may be the name of a build."""
    marks = list(re.finditer(r"(?:^|[;\n])\s*([A-Za-z0-9_]+(?:\.[^=;\n]*?)?)\s*([+-]?)=", text))
    return [(m[1].strip(), m[2], text[m.end():(marks[i + 1].start() if i + 1 < len(marks) else len(text))].strip(" ;\n\t")) for i, m in enumerate(marks)]


def _nothing(said: str) -> bool:
    return not said or said.lower() == "empty"


def _text(key: str, said: str) -> str:
    if _PRICE.search(said):
        raise Left("spec_price")
    return assistant_words.english(key, said, fix=False)


def _number(said: str, field: dict) -> float | int:
    unit = field.get("unit") or ""
    return number(said, _UNIT.get(unit, unit))


def _one(key: str, field: dict, said: str) -> Any:
    """One number, choice, yes / no or text."""
    typ = field.get("kind") or "text"
    if typ == "number":
        return _number(said, field)
    if typ in ("choice", "bool", "multi", "thresholds"):
        found = _plain(said, list(YES_NO.items()) if typ == "bool" else _choices(field))
        if found is None:
            raise Left("spec_choice")
        return found
    return _text(key, said)


def _span(said: str) -> Optional[re.Match]:
    """"from 40 to 60 V": the two ends of a range."""
    said = " ".join(said.split())
    return _SPAN.fullmatch(said) if len(said) <= MAX_SPAN else None


def _several(key: str, field: dict, before: Optional[list], sign: str, said: str) -> list:
    given = [_one(key, field, x) for x in (s.strip() for s in re.split(r"[;,，、\n]", said)) if x]
    before = list(before or [])
    known = {str(x).lower() for x in before}
    if sign == "-":
        drop = {str(x).lower() for x in given}
        if not drop <= known:
            raise Left("spec_choice")
        return [x for x in before if str(x).lower() not in drop]
    return [*before, *(x for x in given if str(x).lower() not in known)] if sign else given


def _range(field: dict, before: Any, end: str, said: str, ends: tuple[str, ...]) -> dict:
    out = {e: (before or {}).get(e) for e in ends}
    if end:
        return {**out, end: None if _nothing(said) else _number(said, field)}
    if _nothing(said):
        return dict.fromkeys(ends)
    span = _span(said)
    if span:
        low, unit, high, last = span.groups()                                            # "40-60 V": the unit is said once
        return {**out, "min": _number(f"{low} {unit or last}", field), "max": _number(f"{high} {last or unit}", field)}
    if "nom" not in ends:
        raise Left("sheet_ends")
    return {**out, "nom": _number(said, field)}


def _thresholds(field: dict, before: dict, opt: str, sign: str, said: str, answer: Any) -> dict:
    """The protections: ticked by name, or with the value one of them acts at.  One with results of the engineers stays ticked."""
    out = dict(before or {})
    if not opt:
        given = [_one("", field, x.strip()) for x in re.split(r"[;,，、\n]", said) if x.strip()]
        if sign == "-":
            for name in given:
                out = _thresholds(field, out, name, "", "empty", answer)
            return out
        return {**out, **{name: {"unit": "", "value": None} for name in given if name not in out}}
    name = _plain(opt, _choices(field))
    if name is None:
        raise Left("spec_choice")
    if _nothing(said):
        columns = (((answer or {}).get("value") or {}).get(name) or {}).get("values") or {}
        if set(columns) - {"requirement"}:
            raise Left("sheet_results")
        out.pop(name, None)
        return out
    if _plain(said, list(YES_NO.items())) is True:
        return {**out, name: out.get(name) or {"unit": "", "value": None}}
    found = _NUMBER.fullmatch(" ".join(said.split()))
    if not found or _span(said):
        raise Left("spec_range" if found else "spec_number")
    value, unit = number(found[1] + found[2], ""), found[3].strip() or (out.get(name) or {}).get("unit") or ""     # each acts in its own unit: it is kept as said
    if not unit:
        raise Left("sheet_unit")
    if len(unit) > 20 or _PRICE.search(said):
        raise Left("spec_unit")
    return {**out, name: {"unit": unit, "value": value}}


def _checked(kind: str, fid: str, field: dict, value: Any) -> Any:
    """The limits of the sheet itself.  The two ends of a range are compared when both are said."""
    if value is None or field["kind"] == "thresholds":
        return value
    each = ({e: value[e]} for e in value) if field["kind"] == "range" else (value,)
    try:
        for part in each:
            (CS if kind == PT.CONTROLLER else TS)._value(field, part, fid)
    except ValueError:
        raise Left("spec_limit")
    return value


def _hidden(kind: str, values: dict, field: dict, asked: set[str]) -> None:
    """A question the sheet asks only after another answer: that answer is set with it, when there is one way only."""
    rule = field.get("show_if")
    if not rule:
        return
    now = values.get(rule["field"])
    if "equals" in rule:
        if now != rule["equals"]:
            if rule["field"] in asked:
                raise Left("sheet_hidden")
            values[rule["field"]] = rule["equals"]
    elif ("in" in rule and now not in rule["in"]) or now in rule.get("not_in", ()):
        raise Left("sheet_hidden")


def _left(kind: str, raw: str, said: str, reason: str) -> dict:
    field, word = _fields(kind).get(raw.partition(".")[0].lower()) or _by_id(kind).get(raw.partition(".")[0].lower()), " ".join(said.split())[:80]
    if not field:
        return {"word": f"{raw} {word}".strip()[:120], "reason": reason}
    rest = raw.partition(".")[2]
    option = next((n for v, n in _choices(field) if str(v) == rest.lower()), (rest, rest)) if rest not in ENDS else ENDS[rest]
    label = _label(field)
    return {"name": AF._pair(tuple(f"{label[lang]}{', ' + option[i] if rest else ''}" + (f": {word}" if word else "") for i, lang in enumerate(("en", "zh")))), "reason": reason}


@lru_cache(maxsize=None)
def _by_id(kind: str) -> dict[str, dict]:
    return {fid.lower(): field for fid, field in _fields(kind).items()}


def _answers(kind: str, values: dict, text: str) -> list[dict]:
    """Writes the answers into ``values``; returns what is not taken."""
    known, left, asked = _by_id(kind), [], _said(text)
    if not asked:
        raise Refused("nothing_said")
    asked.sort(key=lambda a: a[0].lower() != "builds")                                    # a new build first: its values may stand in the same sentence
    named = {known[head]["id"] for head in (raw.partition(".")[0].lower() for raw, _s, _t in asked) if head in known}
    for raw, sign, said in asked:
        head, _, rest = raw.partition(".")
        try:
            field = known.get(head.lower())
            if field is None:
                raise Left("spec_unknown")
            fid = field["id"]
            if fid in ON_PAGE or field["kind"] == "rows":
                raise Left("spec_page" if fid in ON_PAGE else "sheet_table")
            if said.lower() in ("unknown", "not known yet", "not_known_yet"):
                raise Left("sheet_no_unknown")
            if sign and not said:
                continue
            if not _nothing(said):
                _hidden(kind, values, field, named)
            for build, rest_of in _where(kind, values, field, rest):
                answer = values.get(fid)
                now = _get(kind, field, answer, build)
                new = _new(kind, field, now, rest_of, sign, said, answer)
                if fid == "builds" and set(now or []) - set(new or []):
                    raise Left("spec_page")                                              # the page asks before the values of a build go
                values[fid] = _put(kind, field, answer, build, _checked(kind, fid, field, new))
        except Left as exc:
            left.append(_left(kind, raw, said, exc.reason))
    return left


def _where(kind: str, values: dict, field: dict, rest: str) -> Iterator[tuple[str, str]]:
    """``(build, the rest of the id)``: a value without a build is meant for each of them."""
    builds = _builds(values) if field.get("per_build") else []
    if not builds:
        if rest and field["kind"] not in ("range", "thresholds"):
            raise Left("sheet_build" if field.get("per_build") else "spec_unknown")
        yield "", rest
        return
    named = sorted((b for b in builds if rest.lower() == b.lower() or rest.lower().startswith(b.lower() + ".")), key=len)[-1:]
    tail = rest[len(named[0]) + 1:] if named else rest
    if tail and not (field["kind"] == "range" and tail.lower() in _ends(kind)):
        raise Left("sheet_build")
    for build in named or builds:
        yield build, tail


def _new(kind: str, field: dict, now: Any, rest: str, sign: str, said: str, answer: Any) -> Any:
    typ, key = field["kind"], field["id"]
    if typ == "range":
        if sign or rest and rest.lower() not in _ends(kind):
            raise Left("spec_added" if sign else "spec_unknown")
        return _range(field, now, rest.lower(), said, _ends(kind))
    if typ == "thresholds":
        return _thresholds(field, now, rest, sign, said, answer)
    if _nothing(said):
        return None
    if typ in ("multi", "list"):
        return _several(key, field, now, sign, said)
    value = _one(key, field, said)
    if sign:
        if sign == "-" or typ not in ("text", "longtext"):
            raise Left("spec_added")
        return _joined(now, value)
    return value


def _joined(now: Any, value: str) -> str:
    return f"{now}; {value}" if now and value.lower() not in str(now).lower() else now or value


# ── the rows of a table ──────────────────────────────────────────────────────

def _called(row: dict) -> str:
    """How a row is called on the card: its number and its name."""
    name = next((str(row[c]) for c in _NAMES if row.get(c)), "")
    return " ".join(x for x in (str(row.get("no") or ""), name[:60] + ("…" if len(name) > 60 else "")) if x)


def _next(rows: list[dict]) -> str:
    """The number of a new row, as the page gives it (``nextNo`` in specSheet.ts): R19 -> R20."""
    last = next((n for n in (str(r.get("no") or "").strip() for r in reversed(rows)) if n), "")
    m = re.fullmatch(r"(.*?)(\d+)", last)
    return f"{m[1]}{int(m[2]) + 1}" if m else ""


def _find(field: dict, rows: list[dict], name: str) -> Optional[int]:
    """The row the person means; None: a new one."""
    columns = {c["id"]: c for c in field["columns"]}
    if name.lower() in ("", "new"):
        return None
    if "no" in columns:
        same = [i for i, r in enumerate(rows) if str(r.get("no") or "").strip().lower() == name.lower()]
        if len(same) == 1:
            return same[0]
        if len(same) > 1:
            raise Refused("row_several", value=name[:80], words=[_called(rows[i]) for i in same])
    choice = _plain(name, _choices(columns["name"])) if columns.get("name", {}).get("kind") == "choice" else None
    called = [[r.get(c) for c in _NAMES if c in columns and c != "name"] + ([r.get("name")] if choice is None else []) for r in rows]
    ranked = [2 if choice is not None and r.get("name") == choice else _hit(name, [n for n in called[i] if n]) for i, r in enumerate(rows)]
    hits = [i for i, h in enumerate(ranked) if h == 2] or [i for i, h in enumerate(ranked) if h == 1]
    if len(hits) > 1:
        raise Refused("row_several", value=name[:80], words=[_called(rows[i]) for i in hits])
    if not hits and "no" in columns:
        raise Left("sheet_row")
    return hits[0] if hits else None


def _started(field: dict, rows: list[dict], name: str) -> dict:
    """A new row as the page starts it: the next number and the group of the last one; a named one gets its name."""
    columns = {c["id"]: c for c in field["columns"]}
    row: dict[str, Any] = {c: None for c in columns}
    if "no" in columns:
        row["no"] = _next(rows) or None
        if "group" in columns and rows:
            row["group"] = rows[-1].get("group")
    elif name.lower() not in ("", "new"):
        if columns["name"].get("kind") == "choice":
            choice = _plain(name, _choices(columns["name"]))
            row["name"] = choice or "custom"
            if choice is None:
                row["label"] = _text("label", name)
        else:
            row["name"] = _text("name", name)
    return row


def _cells(kind: str, field: dict, row: dict, said: str) -> tuple[dict, list[dict]]:
    columns, given, left = {c["id"].lower(): c for c in field["columns"]}, {}, []
    marks = list(re.finditer(r"(?:^|,)\s*(%s)\s*(\+?)=" % "|".join(sorted(columns, key=len, reverse=True)), said, re.I))
    stray = said[:marks[0].start() if marks else len(said)].strip(" ,")
    if stray:
        left.append({"word": stray[:80], "reason": "spec_unknown"})
    for i, m in enumerate(marks):
        column, word = columns[m[1].lower()], said[m.end():(marks[i + 1].start() if i + 1 < len(marks) else len(said))].strip()
        try:
            value = None if _nothing(word) else _one(column["id"], column, word)
            if m[2] and value is not None:
                if not isinstance(value, str) or column.get("options"):
                    raise Left("spec_added")
                value = _joined(row.get(column["id"]), value)
            if value is not None:
                try:
                    value = TS._cell(column, value, column["id"])
                except ValueError:
                    raise Left("spec_limit")
            given[column["id"]] = value
        except Left as exc:
            label = _label(column)
            left.append({"name": AF._pair(tuple(f"{_called(row)} {label[lang]}: {word[:80]}".strip() for lang in ("en", "zh"))), "reason": exc.reason})
    return given, left


def _rows(kind: str, values: dict, text: str) -> tuple[dict[str, dict[int, bool]], list[dict]]:
    """Writes the rows into ``values``; returns ``({table: {row: is it new}}, what is not taken)``."""
    tables = {f["id"].lower(): f for f in _fields(kind).values() if f["kind"] == "rows"}
    marks = list(re.finditer(r"(?:^|[;\n])\s*(%s)\b\s*([^:=;\n]*?)\s*:(?=\s)" % "|".join(sorted(tables, key=len, reverse=True)), text, re.I))
    if not marks:
        raise Refused("nothing_said")
    touched, left = {}, []
    for i, m in enumerate(marks):
        field, name = tables[m[1].lower()], " ".join(m[2].strip(" \"'").split())
        said = text[m.end():(marks[i + 1].start() if i + 1 < len(marks) else len(text))].strip(" ;\n\t")
        fid = field["id"]
        answer = values.get(fid)
        rows = [dict(r) for r in _get(kind, field, answer) or []]
        try:
            at = _find(field, rows, name)
            row = _started(field, rows, name) if at is None else rows[at]
            given, missed = _cells(kind, field, row, said)
            left += missed
            if not given:
                continue
            if at is None:
                if len(rows) >= (CS._ROWS_MAX if kind == PT.CONTROLLER else int(field.get("max_rows") or TS._ROWS_MAX)):
                    raise Left("sheet_full")
                at = len(rows)
                rows.append(row)
                touched.setdefault(fid, {})[at] = True
            row.update(given)
            touched.setdefault(fid, {}).setdefault(at, False)
            values[fid] = _put(kind, field, answer, "", rows)
        except Left as exc:
            left.append({"name": AF._pair(tuple(f"{_label(field)[lang]}: {name or said[:80]}" for lang in ("en", "zh"))), "reason": exc.reason})
    return touched, left


# ── the card ─────────────────────────────────────────────────────────────────

def _show(field: dict, value: Any) -> dict:
    if isinstance(value, list):
        parts = [_shown(field, v) for v in value]
        return AF._pair((", ".join(p["en"] for p in parts), "、".join(p["zh"] for p in parts)))
    return _shown(field, value)


def _threshold(item: Optional[dict]) -> dict:
    if item is None:
        return AF._two("")
    return AF._pair(YES_NO[True]) if item["value"] is None else AF._two(f"{'%.10g' % item['value']} {item['unit']}".strip())


def _field_lines(kind: str, field: dict, old: dict, new: dict) -> Iterator[dict]:
    fid, label = field["id"], _label(field)
    for build in (_builds(new) or [""]) if field.get("per_build") else [""]:
        was, now = _get(kind, field, old.get(fid), build), _get(kind, field, new.get(fid), build)
        of = AF._two(build) if build else None
        if was == now:
            continue
        if field["kind"] == "range":
            for end in _ends(kind):
                a, b = (was or {}).get(end), (now or {}).get(end)
                if a != b:
                    yield _line(of, AF._pair(tuple(f"{label[lang]}, {ENDS[end][i]}" for i, lang in enumerate(("en", "zh")))), _show(field, a), _show(field, b))
        elif field["kind"] == "thresholds":
            for opt, names in _choices(field):
                a, b = (was or {}).get(opt), (now or {}).get(opt)
                if a != b:
                    yield _line(label, AF._pair(names), _threshold(a), _threshold(b))
        else:
            yield _line(of, label, _show(field, was), _show(field, now))


def _row_lines(field: dict, before: list[dict], after: list[dict], touched: dict[int, bool]) -> Iterator[dict]:
    label = _label(field)
    for at in sorted(touched):
        row, was = after[at], {} if touched[at] else before[at]
        called = _called(row)
        of = AF._pair(tuple(f"{label[lang]}: {called}" + ((" (%s)" if lang == "en" else "（%s）") % NEW_ROW[i] if touched[at] else "") for i, lang in enumerate(("en", "zh"))))
        for column in field["columns"]:
            a, b = was.get(column["id"]), row.get(column["id"])
            if (a or None) != (b or None) or a != b and 0 in (a, b):
                yield _line(of, _label(column), _show(column, a), _show(column, b))


def _checks(kind: str, values: dict) -> dict[tuple, dict]:
    """What contradicts or is missing in the sheet, as the page warns (a controller has no such checks)."""
    out = {}
    for c in TS.checks(kind, values) if kind in TS.KINDS else []:
        if c["level"] == "warning":
            field = _fields(kind)[c["field"]]
            row = (values.get(c["field"]) or [])[c["row"]] if "row" in c else None
            out[(c["code"], c["field"], _called(row) if row is not None else "")] = {"code": c["code"], "of": _label(field), "field": AF._two(_called(row)) if row is not None else _label(field)}
    return out


def _in_order(kind: str, values: dict, changed: list[str]) -> None:
    """The smallest above the largest: the sheet does not take it, the person says both."""
    for fid in changed:
        field = _fields(kind)[fid]
        if field["kind"] == "range":
            for build in _builds(values) or [""] if field.get("per_build") else [""]:
                ends = _get(kind, field, values.get(fid), build) or {}
                if ends.get("min") is not None and ends.get("max") is not None and ends["min"] > ends["max"]:
                    raise Refused("sheet_order", names=[_label(field)])
    for c in TS.checks(kind, values) if kind in TS.KINDS else []:
        if c["level"] == "error":
            raise Refused("sheet_order", names=[_label(_fields(kind)[c["field"]])])


def right(user: dict, project: dict) -> bool:
    return access.can_edit_spec(user, project) and PT.of(project) in KINDS


def refuse(user: dict, project: Optional[dict], asked: str = "") -> None:
    """Why this person gets no card at the open project.  Each kind of sheet has its own questions, so the project meant (``asked``) has to be the open one."""
    if project is None or asked and not _meant(asked, {project["id"]: (project.get("title"), project["id"], project.get("customer_org"))}):
        raise Refused("sheet_open")
    if not access.can_edit_spec(user, project):
        raise Refused("spec_right")
    if PT.of(project) not in KINDS:
        raise Refused("sheet_motor")


def fill(user: dict, project: dict, given: dict, sid: str) -> dict:
    from motor_ai_sim.development import assistant_projects as AP
    for key in ("set", "rows"):
        if len(given.get(key) or "") >= ops.most(key):                                   # cut off on its way: the last answer may be half of one
            raise Refused("spec_too_much")
    kind = PT.of(project)
    raw = _doc(project).get("fields") or {}
    old = _stored(kind, raw)
    new, left, touched = copy.deepcopy(old), [], {}
    if given.get("set", "").strip():
        left += _answers(kind, new, given["set"])
    if given.get("rows", "").strip():
        touched, missed = _rows(kind, new, given["rows"])
        left += missed
    fields = _fields(kind)
    _in_order(kind, new, [f for f in fields if old.get(f) != new.get(f)])
    try:
        new = _normal(kind, new)
    except ValueError:
        raise Refused("spec_broken")
    lines = [line for fid, field in fields.items() for line in (_row_lines(field, _get(kind, field, old.get(fid)) or [], _get(kind, field, new.get(fid)) or [], touched.get(fid, {})) if field["kind"] == "rows"
                                                                  else _field_lines(kind, field, old, new))]
    if not lines:
        raise Refused("spec_nothing_fits", left_out=left) if left else Refused("already_so")
    lines.sort(key=lambda line: line["of"] is not None)                                  # a value without a group never stands below somebody else's group
    changed = [f for f in fields if old.get(f) != new.get(f)]
    body = {"new": {f: new.get(f) for f in changed}, "was": {f: copy.deepcopy(raw.get(f)) for f in changed}}
    before = _checks(kind, old)
    return {**AP._card(user, project, sid, NAME, lines, body, left=left),
            "spec": {"recalculation": None, "submitted": None, "checks": [c for key, c in _checks(kind, new).items() if key not in before]}}


# ── the person's press ───────────────────────────────────────────────────────

def save(user: dict, project: dict, role: Any, body: dict, via: str) -> None:
    """One save of the page's own kind (the right is asked there again), under the revision read here: a change in between refuses it."""
    from motor_ai_sim.development import routes
    kind, doc = PT.of(project), _doc(project)
    raw = doc.get("fields") or {}
    AF._same({f: raw.get(f) for f in body["was"]}, body["was"])
    fields = {f: v for f, v in {**_stored(kind, raw), **copy.deepcopy(body["new"])}.items() if v is not None}
    write = routes.save_controller_spec_for if kind == PT.CONTROLLER else routes.save_type_spec_for
    try:
        write(user, project, {"fields": fields, "revision": int(doc.get("revision") or 0)}, audit_details={"via": via})
    except HTTPException as exc:
        if exc.status_code == 409:
            raise OrderError("fields_changed", "These values were changed meanwhile. Nothing was written.", status=409)
        if exc.status_code in (404, 422):
            raise OrderError("not_possible", "The sheet does not take these answers. Nothing was written.", status=422)
        raise
