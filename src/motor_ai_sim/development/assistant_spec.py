"""The assistant fills in the answers of a motor specification (owner 2026-12-25), for the people who may change it: the owner of the project and
administrators.  The server reads the answers the person said, turns their units into the unit of the question, and applies them with the rules of the
specification itself (``spec_order.apply_answers``).  The card shows was -> now, what has to be calculated again because of it and what contradicts; the
person's press saves through the same function as the page.  Nothing is submitted and nothing is calculated here, and a submitted version stays as it is.

Asked on the page only: dates, budget, ownership, the mission profile, the load curve and the lists of sizes and of voltages by point."""
from __future__ import annotations

import copy
import math
import re
from functools import lru_cache
from typing import Any, Iterator, Optional

from fastapi import HTTPException

from motor_ai_sim import assistant_ops as ops
from motor_ai_sim.development import access, models, project_type, spec_order, spec_proposals
from motor_ai_sim.production import assistant_fields as AF, assistant_words
from motor_ai_sim.production.assistant_orders import Refused, _hit
from motor_ai_sim.production.order import OrderError

NAME = "specification.fill"
VERSION = spec_order.SCHEMA_VERSION
POINTS = models.KEY_POINTS_FIELD
#: answered on the page only, besides what no agent writes (``spec_order``)
ON_PAGE = frozenset({"1_3", "2_2", "6_2", "6_5", "mission_profile", "load_source", "load_characteristic", "4_1.od_accepted_sizes"})
UNKNOWN = ("not known yet", "暂不清楚")
CONTINUOUS = ("continuous", "连续")
YES_NO = {True: ("yes", "是"), False: ("no", "否")}
NEW_POINT = ("new", "新")
MAX_POINT_NAME = 60

#: what a unit is worth in the unit of the question: ``{unit of the question: {unit said: (factor, offset)}}``
_LENGTH_MM = {"mm": 1, "cm": 10, "m": 1000, "in": 25.4, "inch": 25.4, "inches": 25.4, "\"": 25.4, "мм": 1, "см": 10, "м": 1000, "毫米": 1, "厘米": 10, "米": 1000}
_TIME_S = {"s": 1, "sec": 1, "second": 1, "seconds": 1, "с": 1, "сек": 1, "秒": 1, "min": 60, "minute": 60, "minutes": 60, "мин": 60, "分钟": 60, "h": 3600, "hour": 3600, "hours": 3600, "ч": 3600, "小时": 3600}
_COUNT = {"units": 1, "unit": 1, "pcs": 1, "pieces": 1, "шт": 1, "件": 1, "台": 1}
_UNITS: dict[str, dict[str, Any]] = {
    "n·m": {"nm": 1, "knm": 1000, "mnm": 1e-3, "ncm": 1e-2, "нм": 1, "кнм": 1000, "牛米": 1, "lbft": 1.3558179, "ftlb": 1.3558179},
    "rpm": {"rpm": 1, "r/min": 1, "1/min": 1, "min-1": 1, "krpm": 1000, "rps": 60, "об/мин": 1, "转/分": 1, "rad/s": 60 / (2 * math.pi)},
    "w": {"w": 1, "kw": 1000, "mw": 1e6, "hp": 745.7, "вт": 1, "квт": 1000, "瓦": 1, "千瓦": 1000}, "s": _TIME_S, "h": {k: v / 3600 for k, v in _TIME_S.items()},
    "%": {"%": 1, "percent": 1}, "%pk-pk": {"%": 1, "percent": 1, "%pkpk": 1, "%pk-pk": 1, "%p-p": 1},
    "hz": {"hz": 1, "khz": 1000, "гц": 1, "кгц": 1000}, "db(a)": {"db(a)": 1, "dba": 1, "db": 1, "дб": 1, "дба": 1},
    "cycles": {"cycles": 1, "cycle": 1, "次": 1}, "cells": {"cells": 1, "cell": 1, "s": 1, "串": 1}, "phases": {"phases": 1, "phase": 1, "相": 1}, "units": _COUNT, "": _COUNT,
    "v": {"v": 1, "volt": 1, "volts": 1, "vdc": 1, "vac": 1, "kv": 1000, "mv": 1e-3, "в": 1, "伏": 1}, "a": {"a": 1, "amp": 1, "amps": 1, "ka": 1000, "ma": 1e-3, "а": 1, "安": 1},
    "arms": {"arms": 1, "a": 1, "amp": 1, "amps": 1, "a(rms)": 1, "а": 1}, "m": {k: v / 1000 for k, v in _LENGTH_MM.items()} | {"km": 1000, "ft": 0.3048, "км": 1000}, "mm": _LENGTH_MM,
    "m/s": {"m/s": 1, "km/h": 1 / 3.6, "kmh": 1 / 3.6, "kn": 0.514444, "м/с": 1, "км/ч": 1 / 3.6},
    "c": {"c": 1, "degc": 1, "celsius": 1, "с": 1, "℃": 1, "f": (5 / 9, -32 * 5 / 9), "k": (1, -273.15)},
    "l/min": {"l/min": 1, "lpm": 1, "l/h": 1 / 60, "l/s": 60, "m3/h": 1000 / 60, "л/мин": 1}, "pa": {"pa": 1, "kpa": 1000, "bar": 1e5, "mbar": 100, "mpa": 1e6, "па": 1, "кпа": 1000, "бар": 1e5},
    "kg": {"kg": 1, "g": 1e-3, "lb": 0.45359237, "lbs": 0.45359237, "кг": 1, "г": 1e-3, "公斤": 1, "千克": 1, "克": 1e-3},
    "n": {"n": 1, "kn": 1000, "kgf": 9.80665, "lbf": 4.4482216, "н": 1, "кн": 1000, "кгс": 9.80665}, "rad/s": {"rad/s": 1, "deg/s": math.pi / 180}, "g": {"g": 1, "m/s2": 1 / 9.80665},
    "kgm2": {"kgm2": 1, "kgm^2": 1, "gm2": 1e-3, "gcm2": 1e-7, "kgcm2": 1e-4},
    # the sheets of the other projects (``assistant_sheets``)
    "gram": {"g": 1, "kg": 1000, "mg": 1e-3, "lb": 453.59237, "lbs": 453.59237, "oz": 28.349523, "г": 1, "кг": 1000, "克": 1, "公斤": 1000, "千克": 1000}, "pcs": _COUNT,
    "µf": {"µf": 1, "μf": 1, "uf": 1, "nf": 1e-3, "mf": 1000, "мкф": 1, "微法": 1}, "mω": {"mω": 1, "mohm": 1, "ω": 1000, "ohm": 1000, "µω": 1e-3, "μω": 1e-3, "мом": 1, "ом": 1000, "毫欧": 1},
    "khz": {"khz": 1, "hz": 1e-3, "mhz": 1000, "кгц": 1, "гц": 1e-3, "千赫": 1}, "kbit/s": {"kbit/s": 1, "kbps": 1, "mbit/s": 1000, "mbps": 1000, "кбит/с": 1, "мбит/с": 1000},
    "rpm/v": {"rpm/v": 1, "kv": 1, "об/мин/в": 1}, "kg/m3": {"kg/m3": 1, "kg/m^3": 1, "g/cm3": 1000, "кг/м3": 1},
}
#: SI writes these prefixes apart by the letter's case only: mN·m and MN·m, mW and MW, mPa and MPa, mΩ and MΩ.  Said in the wrong case they would be a million times off
_CASE = re.compile(r"\s*(MN|mW|mPa|MV|MA|Kn|M[ΩΩ]|M[Oo]hm|МОм|mHz)")
_NUMBER = re.compile(r"([-+−]?)\s*(\d{1,3}(?: \d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?|\.\d+)\s*(.*)", re.S)
#: a price said inside a text: commercial terms do not belong to the answers
_PRICE = re.compile(r"\d\s*(?:€|\$|£|¥|₽|usd\b|eur\b|rmb\b|cny\b|euros?\b|dollars?\b|евро|доллар|руб|юан|元|美元|欧元)|(?:€|\$|£|¥|₽|\busd|\beur|\brmb|\bcny)\s*\d", re.I)
_CHEMISTRY = {"nmc": "NMC", "li-ion nmc": "NMC", "lifepo4": "LiFePO4", "lfp": "LiFePO4", "li-fepo4": "LiFePO4"}
#: a value that is asked only for one kind of supply or cooling says the kind
_IMPLIES = {"2_1.dc_source_V": ("2_1.supply_type", "dc_source"), "2_1.ac_line_voltage_V": ("2_1.supply_type", "ac_mains"), "2_1.ac_frequency_Hz": ("2_1.supply_type", "ac_mains"),
            **{f"2_1.{k}": ("2_1.supply_type", "battery") for k in ("series_cells", "cell_voltage_min_V", "cell_voltage_nominal_V", "cell_voltage_max_V")},
            **{f"3_1.{k}": ("3_1.cooling_medium", "liquid") for k in ("coolant", "inlet_temperature_C", "flow_rate", "pressure_drop_Pa")},
            **{f"3_1.{k}": ("3_1.cooling_medium", "submerged") for k in ("water_temperature_C", "water_speed_mps")}}


class Left(Exception):
    """One answer that is not taken: the reason stands on the card."""
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ── the questions ────────────────────────────────────────────────────────────

def _label(spec: dict) -> dict:
    text = spec.get("short_label") or spec.get("label") or {}
    return AF._pair((text.get("en") or spec.get("id") or "", text.get("zh-CN") or text.get("en") or spec.get("id") or ""))


def _inside(prefix: str, spec: dict) -> Iterator[tuple[str, dict]]:
    if spec.get("ui_hidden") or prefix in ON_PAGE:
        return
    if spec.get("properties"):
        for prop in spec["properties"]:
            if (prefix, prop["id"]) not in spec_order.EXCLUDED_PROPERTIES:
                yield from _inside(f"{prefix}.{prop['id']}", prop)
    elif spec.get("type", "string") in ("string", "number", "boolean"):
        yield prefix, spec


@lru_cache(maxsize=1)
def questions() -> dict[str, dict]:
    """``{id of the answer: its schema}``: ``1_7``, ``2_1.series_cells``, ``3_1.airflow.mode``.  The key points are read on their own."""
    return {key: spec for fid, (_section, field) in spec_order.writable_fields().items() if fid not in ON_PAGE for key, spec in _inside(fid, field)}


def _field(fid: str) -> dict:
    return spec_order._lookup(fid) or {}


def _choices(spec: dict) -> list[tuple[Any, tuple[str, str]]]:
    out = []
    for raw in [*(spec.get("options") or []), *(spec.get("suggestions") or [])]:
        value = raw.get("value") if isinstance(raw, dict) else raw
        label = (raw.get("label") if isinstance(raw, dict) else None) or {}
        out.append((value, (str(label.get("en") or value), str(label.get("zh-CN") or label.get("en") or value))))
    return out


@lru_cache(maxsize=1)
def words() -> str:
    """The questions as the model reads them: id, name, unit, choices.  No answer of any project."""
    lines = []
    for key, spec in questions().items():
        choices = [str(v) for v, _ in _choices(spec) if not isinstance(v, (int, float))]
        lines.append(f"{key} {_label(spec)['en']}" + (f" ({spec['unit']})" if spec.get("unit") else "") + (f": {' | '.join(choices)}" if choices else ""))
    return "\n".join(lines)


# ── what the person said ─────────────────────────────────────────────────────

def _unit(text: str) -> str:
    return re.sub(r"[°·*⋅ .\s]|(?<=[a-zа-я])-(?=[a-zа-я])", "", str(text or "").lower().replace("²", "2").replace("³", "3"))


def number(said: str, unit: str) -> float | int:
    """The number in the unit of the question.  Nothing is guessed: "1,500" can mean two numbers, "mW" is not "MW"."""
    m = _NUMBER.fullmatch(" ".join(said.split()))
    if not m:
        raise Left("spec_number")
    sign, digits, rest = m.groups()
    if re.match(r"(?:-|–|—|\.\.|to\b|до\b|至|~)\s*[-+−]?\d", rest):
        raise Left("spec_range")
    if re.fullmatch(r"\d+,\d{3}", digits):
        raise Left("spec_number")
    value = float(digits.replace(" ", "").replace(",", ".")) * (-1 if sign in ("-", "−") else 1)
    if rest.strip():
        want = "%pk-pk" if _unit(unit).startswith("%pk") else "n·m" if _unit(unit) == "nm" else _unit(unit)
        known = _UNITS.get(want, {}).get(_unit(rest) or rest.strip())
        if known is None or _CASE.match(rest):
            raise Left("spec_unit")
        factor, offset = known if isinstance(known, tuple) else (known, 0)
        if (factor, offset) != (1, 0):
            value = float("%.6g" % (value * factor + offset))
    return int(value) if float(value).is_integer() else value


def _plain(said: str, choices: list[tuple[Any, tuple[str, str]]]) -> Any:
    word = " ".join(said.replace("_", " ").lower().split())
    return next((v for v, names in choices if word in (str(v).replace("_", " ").lower(), *(n.lower() for n in names))), None)


def _value(key: str, spec: dict, said: str) -> Any:
    typ = spec.get("type", "string")
    if typ == "number":
        return number(said, spec.get("unit") or "")
    if typ == "boolean":
        found = _plain(said, [(v, names) for v, names in YES_NO.items()])
        if found is None:
            raise Left("spec_choice")
        return found
    found = _plain(said, _choices(spec))
    if found is not None:
        return found
    if spec.get("options"):
        raise Left("spec_choice")
    if _PRICE.search(said):
        raise Left("spec_price")
    if key == "2_1.chemistry":
        return _CHEMISTRY.get(said.lower(), said)
    return assistant_words.english(key, said, fix=False)


def _said(text: str) -> list[tuple[str, bool, str]]:
    """``"2_1.series_cells=14; 1_1=Drone; 5_1+=CE"`` -> ``[(id, added, value)]``.  A ``;`` inside a text stays: the next answer starts with an id."""
    marks = list(re.finditer(r"(?:^|[;\n])\s*([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*)\s*(\+?)=", text))
    return [(m[1], bool(m[2]), text[m.end():(marks[i + 1].start() if i + 1 < len(marks) else len(text))].strip(" ;\n\t")) for i, m in enumerate(marks)]


def _at(value: Any, path: list[str]) -> Any:
    for part in path:
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _stored(draft: dict, key: str) -> Any:
    fid, *path = key.split(".")
    answer = (draft.get("fields") or {}).get(fid)
    return _at(answer.get("value"), path) if isinstance(answer, dict) and answer.get("status") == "filled" else None


def _left(key: str, said: str, reason: str) -> dict:
    spec = questions().get(key) or _field(key.partition(".")[0])
    word = " ".join(said.split())[:80]
    if not spec:
        return {"word": f"{key} {word}".strip(), "reason": reason}
    label = _label(spec)
    return {"name": AF._pair(tuple(f"{label[lang]}: {word}" if word else label[lang] for lang in ("en", "zh"))), "reason": reason}


def _read(draft: dict, text: str) -> tuple[dict[str, Any], list[dict]]:
    """``({id: value}, what is not taken)``."""
    ids, answers, left = {k.lower(): k for k in questions()}, {}, []
    asked = _said(text)
    if not asked:
        raise Refused("nothing_said")
    for raw, added, said in asked:
        key = ids.get(raw.lower(), raw)
        try:
            fid = key.partition(".")[0]
            alone = [k for k in questions() if k.partition(".")[0] == fid]
            if key == fid and len(alone) == 1:                                           # "1_6=6000": the one value of this question
                key = alone[0]
            if said.lower() in ("unknown", "not known yet", "not_known_yet"):
                if key not in questions() and key not in {k.partition(".")[0] for k in questions()} | {POINTS}:
                    raise Left("spec_page" if _field(fid) else "spec_unknown")
                if not _field(fid).get("allow_not_known_yet") or key != fid and len(alone) > 1:
                    raise Left("spec_no_unknown")
                answers[fid] = spec_order.NOT_KNOWN_YET
                continue
            if key not in questions():
                raise Left("spec_page" if _field(fid) else "spec_unknown")
            if not said and added:
                continue
            if not said or said.lower() == "empty":                                      # the card shows "was -> empty" before the press
                answers[key] = None
                continue
            value = _value(key, questions()[key], said)
            if added:
                if not isinstance(value, str) or questions()[key].get("options"):
                    raise Left("spec_added")
                before = _stored(draft, key)
                value = f"{before}; {value}" if before and str(value).lower() not in str(before).lower() else before or value
            answers[key] = value
        except Left as exc:
            left.append(_left(key, said, exc.reason))
    return answers, left


# ── the battery, as the page keeps it (specBattery.ts, supply.ts) ────────────

def _positive(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _supply(draft: dict, answers: dict[str, Any]) -> dict[str, Any]:
    """A value of one kind of supply or cooling sets the kind; the pack voltage follows the cells, and a stated pack voltage drops the cell voltage behind it."""
    out = dict(answers)
    for key, (kind, value) in _IMPLIES.items():
        if out.get(key) is not None and kind not in out:
            stored = _stored(draft, kind)
            if stored != value and not (value == "battery" and stored is None):
                out[kind] = value
    cells = out.get("2_1.series_cells", _stored(draft, "2_1.series_cells"))
    for part in ("min", "nominal", "max"):
        cell, pack = f"2_1.cell_voltage_{part}_V", f"2_1.voltage_{part}_V"
        if pack in answers:
            if cell not in answers and _stored(draft, cell) is not None:
                out[cell] = None
            continue
        volts = out.get(cell, _stored(draft, cell))
        if (cell in answers or "2_1.series_cells" in answers) and _positive(volts) and _positive(cells):
            packed = round(cells * volts, 3)
            out[pack] = int(packed) if float(packed).is_integer() else packed
    return out


# ── the operating points ─────────────────────────────────────────────────────

_POINT = {"torque": "torque_Nm", "speed": "speed_rpm", "duration": "duration_s", "power": "power"}
_POINT_WORD = {"torque_Nm": ("torque", "转矩"), "speed_rpm": ("speed", "转速"), "duration_s": ("duration", "持续时间")}


def _columns() -> dict[str, dict]:
    return {p["id"]: p for p in _field(POINTS)["items"]["properties"] if not p.get("ui_hidden")}


#: the beginning of one value of a point: "speed="
_VALUE_OF = re.compile(r"(?<![A-Za-z_])([A-Za-z_]+) ?=")


def _pairs(said: str) -> list[tuple[str, str]]:
    """``"torque=1,5 N·m, speed=300"`` -> ``[("torque", "1,5 N·m"), ("speed", "300")]``.  A value ends at the comma in front of the next one; what has no
    such end is not taken.  Cut at the marks, not searched for: the time grows with the length of the text and no faster."""
    said = " ".join(said.split())
    marks, out = list(_VALUE_OF.finditer(said)), []
    for m, after in zip(marks, [*marks[1:], None]):
        value = said[m.end():after.start() if after else len(said)].strip()
        if "=" not in value and (after is None or value.endswith(",")):
            out.append((m[1], value.removesuffix(",").strip()))
    return out


def _point_values(name: str, said: str) -> tuple[dict[str, Any], list[dict]]:
    given, left, columns = {}, [], _columns()
    for called, word in _pairs(said):
        key = _POINT.get(called.lower().split("_")[0])
        try:
            if key is None:
                raise Left("spec_unknown")
            if key == "duration_s" and word.lower() in ("continuous", "cont", "s1", *CONTINUOUS):
                given[key] = models.CONTINUOUS
            else:
                given[key] = number(word, "W" if key == "power" else columns[key].get("unit") or "")
        except Left as exc:
            left.append({"word": f"{name}: {called} {word}"[:80], "reason": exc.reason})
    return given, left


def _points(draft: dict, text: str) -> tuple[list[dict], list[dict]]:
    """The whole list of points with the changes in it: a point named as one of the list is changed, another name is a new point."""
    rows, left = models.key_points_effective(draft), []
    parts = [p.strip() for p in re.split(r"[;\n]", text) if p.strip()]
    for part in parts:
        name, _, said = part.partition(":")
        name = " ".join(name.split())
        if not said.strip() or not name:
            raise Refused("nothing_said")
        english = assistant_words.english("point", name, fix=False)
        ranked = [max(_hit(n, [row.get("name")]) for n in (name, english)) for row in rows]
        hits = [i for i, h in enumerate(ranked) if h == 2] or [i for i, h in enumerate(ranked) if h == 1]
        given, missed = _point_values(name, said)
        left += missed
        if len(hits) > 1:
            raise Refused("point_several", value=name[:80], words=[str(rows[i].get("name")) for i in hits])
        row = dict(rows[hits[0]]) if hits else {"name": english[:1].upper() + english[1:MAX_POINT_NAME]}
        watts = given.pop("power", None)
        if watts is not None and "torque_Nm" not in given:
            rpm = given.get("speed_rpm", row.get("speed_rpm"))
            if not _positive(rpm):
                raise Refused("point_power", value=str(row["name"])[:80])
            torque = float("%.4g" % (watts / (rpm * 2 * math.pi / 60)))
            given["torque_Nm"] = int(torque) if torque.is_integer() else torque
        if not given:
            continue
        row.update(given)
        missing = [k for k in _POINT_WORD if row.get(k) is None]
        if missing and not hits:
            raise Refused("point_incomplete", value=str(row["name"])[:80], names=[AF._pair(_POINT_WORD[k]) for k in missing], words=[str(r.get("name")) for r in rows])
        if hits:
            rows[hits[0]] = row
        else:
            rows.append(row)
    return rows, left


# ── the card ─────────────────────────────────────────────────────────────────

def _shown(spec: dict, value: Any) -> dict:
    if value in (None, ""):
        return AF._two("")
    if isinstance(value, bool):
        return AF._pair(YES_NO[value])
    if value == models.CONTINUOUS and spec.get("continuous_value"):
        return AF._pair(CONTINUOUS)
    if isinstance(value, dict):                                                          # a range stored before the one-value rule
        value = "%s…%s" % tuple("%.6g" % value[k] if isinstance(value.get(k), (int, float)) else "?" for k in ("minimum", "maximum"))
    elif isinstance(value, (int, float)):
        value = "%.10g" % value
    else:
        names = next((n for v, n in _choices(spec) if v == value), None)
        return AF._pair(names) if names else AF._two(value)
    return AF._two(f"{value} {spec['unit']}" if spec.get("unit") else value)


def _whole(fid: str, answer: Any) -> dict:
    """An answer in one line: used when one side is "not known yet"."""
    if not isinstance(answer, dict) or answer.get("status") == "missing":
        return AF._two("")
    if answer.get("status") == spec_order.NOT_KNOWN_YET:
        return AF._pair(UNKNOWN)
    if fid == POINTS:
        return AF._two(", ".join(str(r.get("name")) for r in answer.get("value") or []))
    parts = [_shown(spec, _at(answer.get("value"), key.split(".")[1:])) for key, spec in questions().items() if key.partition(".")[0] == fid]
    return AF._pair(tuple(", ".join(p[lang] for p in parts if p[lang]) for lang in ("en", "zh")))


def _line(of: Optional[dict], field: dict, was: dict, now: dict) -> dict:
    return {"of": of, "field": field, "was": was, "now": now}


def _point_lines(before: list[dict], after: list[dict]) -> list[dict]:
    lines, old, columns = [], {str(r.get("row_id")): r for r in before}, _columns()
    for row in after:
        was = old.get(str(row.get("row_id")))
        name = str(row.get("name") or "")
        of = AF._two(name) if was else AF._pair((f"{name} ({NEW_POINT[0]})", f"{name}（{NEW_POINT[1]}）"))
        lines += [_line(of, _label(columns[k]), _shown(columns[k], (was or {}).get(k)), _shown(columns[k], row.get(k))) for k in _POINT_WORD if (was or {}).get(k) != row.get(k)]
    return lines


def _lines(old: dict, new: dict, fids: list[str]) -> list[dict]:
    lines = []
    for fid in fids:
        was, now = (old.get("fields") or {}).get(fid), (new.get("fields") or {}).get(fid)
        keys = [k for k in questions() if k.partition(".")[0] == fid]
        if spec_order.NOT_KNOWN_YET in ((was or {}).get("status"), (now or {}).get("status")):
            if _whole(fid, was) != _whole(fid, now):
                lines.append(_line(None, _label(_field(fid)), _whole(fid, was), _whole(fid, now)))
            continue
        if fid == POINTS:
            lines += _point_lines(models.key_points_effective(old), now.get("value") or [])
            continue
        for key in keys:
            a, b = _stored(old, key), _stored(new, key)
            if a != b:
                lines.append(_line(_label(_field(fid)) if len(keys) > 1 else None, _label(questions()[key] if len(keys) > 1 else _field(fid)), _shown(questions()[key], a), _shown(questions()[key], b)))
    return sorted(lines, key=lambda line: line["of"] is not None)                                # a value without a group never stands below somebody else's group


def _checks(draft: dict) -> dict[str, dict]:
    out = {}
    for code, found in (("order", models.ordered_pair_errors(draft)), ("speed", models.speed_limit_errors(draft)), ("cooling", models.cooling_load_errors(draft)), ("size", models.od_size_errors(draft))):
        for error in found:
            fid = spec_order._field_of(error["field"])
            spec = questions().get(error["field"]) or _field(fid)
            out[error["field"]] = {"code": code, "of": _label(_field(fid)), "field": _label(spec)}
    return out


def _recalculation(fids: list[str]) -> dict:
    """The largest calculation one of the changed answers asks for, as the page names it."""
    kinds = {spec_proposals.recalc_for(fid, spec_order.writable_fields()[fid][0]["id"])["kind"] for fid in fids}
    kind = next(k for k in ("thermal_mechanics", "mechanics", "none") if k in kinds or k == "none")
    text = spec_proposals.RECALC_TEXT[kind]
    return {"needed": kind != "none", "text": AF._pair((text["en"], text["zh-CN"]))}


def right(user: dict, project: dict) -> bool:
    return access.can_edit_spec(user, project) and project_type.is_motor(project)


def refuse(user: dict, project: Optional[dict]) -> None:
    """Why this person gets no card at the open project."""
    if project is not None and not access.can_edit_spec(user, project):
        raise Refused("spec_right")
    if project is not None and not project_type.is_motor(project):
        raise Refused("spec_sheet")


def fill(user: dict, project: dict, given: dict, sid: str) -> dict:
    from motor_ai_sim.development import assistant_projects as AP, routes
    for key in ("set", "points"):
        if len(given.get(key) or "") >= ops.most(key):                                   # cut off on its way: the last answer may be half of one
            raise Refused("spec_too_much")
    wrapper = spec_proposals.draft_wrapper(project["id"])
    stored = wrapper.get("draft") or {}
    if spec_proposals.schema_version_of(wrapper) != VERSION:
        raise Refused("spec_old_form")
    try:
        old = models.normalize_draft(stored, schema_version=VERSION)
    except (ValueError, TypeError):
        raise Refused("spec_broken")
    answers, left = _read(old, given["set"]) if given.get("set", "").strip() else ({}, [])
    answers = _supply(old, answers)
    if given.get("points", "").strip():
        rows, missed = _points(old, given["points"])
        left += missed
        if rows != models.key_points_effective(old):
            answers[POINTS] = rows
    new, _taken, rejected = spec_order.apply_answers(old, answers)
    for item in rejected:                                                                # the specification's own limits (0-100 %, at least one cell)
        fid = item["field_id"]
        said = "; ".join(str(v) for k, v in answers.items() if k.partition(".")[0] == fid and v is not None and not isinstance(v, list))
        left.append(_left(fid, said, "spec_limit"))
    fields = {side: draft.get("fields") or {} for side, draft in (("old", old), ("new", new))}
    changed = [f for f in spec_order.writable_fields() if fields["old"].get(f) != fields["new"].get(f)]
    lines = _lines(old, new, changed)
    if not lines:
        raise Refused("spec_nothing_fits", left_out=left) if left else Refused("already_so")
    raw = stored.get("fields") or {}
    body = {"new": {f: copy.deepcopy(fields["new"][f]) for f in changed if f in fields["new"]}, "was": {f: copy.deepcopy(raw.get(f)) for f in changed}}
    card = AP._card(user, project, sid, NAME, lines, body, left=left)
    before, sent = _checks(old), routes._submitted_state(project["id"], wrapper)
    return {**card, "spec": {"recalculation": _recalculation(changed), "submitted": sent["version"] if sent else None,
                             "checks": [c for path, c in _checks(new).items() if path not in before or spec_order._field_of(path) in changed]}}


# ── the person's press ───────────────────────────────────────────────────────

def save(user: dict, project: dict, role: Any, body: dict, via: str) -> None:
    """One save of the page's own kind (the right is asked there again), under the revision read here: a change in between refuses it."""
    from motor_ai_sim.development import routes
    wrapper = spec_proposals.draft_wrapper(project["id"])
    draft = copy.deepcopy(wrapper.get("draft") or {})
    AF._same({f: (draft.get("fields") or {}).get(f) for f in body["was"]}, body["was"])
    draft.setdefault("fields", {}).update(copy.deepcopy(body["new"]))
    try:
        routes.save_spec_for(user, project["id"], {"draft": draft, "revision": int(wrapper.get("revision", 0)), "schema_version": VERSION},
                             audit_details={"via": via, "fields": sorted(body["new"])})
    except HTTPException as exc:
        if exc.status_code == 409:
            raise OrderError("fields_changed", "These values were changed meanwhile. Nothing was written.", status=409)
        if exc.status_code == 422:
            raise OrderError("not_possible", "The specification does not take these answers. Nothing was written.", status=422)
        raise
