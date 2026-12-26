"""The assistant sets the state of a remark and enters a test of the motor (owner 2026-12-25).  Rules as in ``assistant_fields``: ONE kind of card shows was -> now, the
person's press writes it through the function of the page.  A rejected remark needs the person's own answer, so it is written on the page; the points of a load or a free-run
test are entered in the table of the Tests page."""
from __future__ import annotations

import re
from typing import Any, Callable, Optional

from motor_ai_sim import assistant_day
from motor_ai_sim.production import access, assistant_fields as AF, assistant_orders as AO, assistant_words, remarks, scope, store
from motor_ai_sim.production.assistant_orders import BY_ID, Choose, Refused

STATES = {"open": ("Open", "未处理"), "fixed": ("Fixed", "已修复"), "answered": ("Answered", "已答复"), "rejected": ("Not agreed", "不同意")}
AF.FIELDS.update({
    "remark_state": ("State", "状态"), "fixed_in": ("Fixed in revision", "修正于版本"), "test_date": ("Date of the test", "测试日期"), "test_title": ("Test", "测试"), "instrument": ("Instrument", "仪器"),
    "resistance": ("Resistance", "电阻"), "at_temp": ("Winding temperature", "绕组温度"), "inductance": ("Inductance", "电感"), "at_freq": ("Frequency", "频率"),
    "insulation": ("Insulation resistance", "绝缘电阻"), "hipot": ("Hipot, leakage", "耐压，漏电流"), "surge": ("Surge test", "匝间冲击测试"), "weight": ("Weight", "重量"),
    "dimension": ("Dimension", "尺寸"), "cogging": ("Cogging peak to peak", "齿槽转矩峰峰值"), "test_note": ("Note", "备注")})


# ── the state of a remark ────────────────────────────────────────────────────

def _remarks(user: dict, production: dict) -> dict[str, tuple[dict, dict]]:
    """``{id: (remark, thread)}`` this person reads; the numbers are the ones of the page."""
    out = {}
    for t in store.load_file(production["die"], production["config"], "threads.json").get("threads", []):
        if isinstance(t, dict) and scope.order_thread_visible(user, production, t):
            out.update({m["id"]: (m, t) for m in t.get("messages") or [] if remarks.is_remark(m)})
    return out


def _start(m: dict) -> str:
    """The number and the first words of a remark, for the person who reads it anyway; the model does not see it."""
    text = m.get("text") if isinstance(m.get("text"), dict) else {}
    words = " ".join(str(text.get(text.get("src_lang") or "en") or text.get("en") or text.get("zh") or "").split())
    return " ".join(x for x in ("#%s" % m["number"] if m.get("number") else "", words[:80]) if x) or str(m["id"])


def _may_set(user: dict, production: dict, new: str, remark: dict) -> bool:
    return remarks.may_set(new, is_editor=AF._editor(user, production), actor=AF._email(user).lower(), remark=remark)


def remark_state(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = AF._here(request, user, production, given, "remark.state")
    new = AF._one_of(given, "state", STATES)
    if new is None:
        raise Refused("nothing_said")
    if new == "rejected":
        raise Refused("reject_on_page")
    known, asked = _remarks(user, production), given.get("number", "").strip()
    if not known:
        raise Refused("no_remarks")
    if asked.startswith(BY_ID):
        hits = [asked[len(BY_ID):]] if asked[len(BY_ID):] in known else []
    else:
        hits = [i for i, (m, _t) in known.items() if asked and str(m.get("number")) == re.sub(r"^(?:#|no\.?|№)\s*", "", asked.lower())]
    if len(hits) != 1:
        may = [(i, m) for i, (m, _t) in known.items() if remarks.state_of(m) != new and _may_set(user, production, new, m)]
        if not may:
            raise Refused("no_remarks")
        may.sort(key=lambda x: (remarks.state_of(x[1]) != "open", -int(x[1].get("number") or 0)))
        raise Choose("not_found_remark" if asked else "remark", [{"label": AF._two(_start(m)), "input": {**given, "number": BY_ID + i}} for i, m in may], word=AO._said(asked))
    remark, thread = known[hits[0]]
    if not _may_set(user, production, new, remark):
        raise Refused("no_right")
    fixed_in, was = AF._text(given, "revision", 40) or "", {"state": remarks.state_of(remark), "fixed_in": str(remark.get("fixed_in") or "")}
    if fixed_in and new != "fixed":
        raise Refused("revision_only_fixed")
    if fixed_in:
        numbers = {str(r.get("number")) for r in store.load_file(production["die"], production["config"], "revisions.json").get("revisions", []) if isinstance(r, dict) and r.get("number")}
        fixed_in = next((n for n in numbers if n.lower() in (fixed_in.lower(), re.sub(r"^(?:rev(?:ision)?\.?|r)\s*", "", fixed_in.lower()))), None)
        if fixed_in is None:
            raise Refused("no_revision", value=given["revision"].strip()[:40])
    elif new == was["state"]:
        fixed_in = was["fixed_in"]
    rows = [AF._row(_start(remark), k, a, b) for k, a, b in (("remark_state", AF._pair(STATES[was["state"]]), AF._pair(STATES[new])), ("fixed_in", was["fixed_in"], fixed_in)) if a != b]
    return AF._card(user, production, sid, "remark.state", rows, {"new": new, "fixed_in": fixed_in, "thread_id": thread["id"], "was": was}, item=remark["id"])


def _save_remark(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes
    routes._scoped_thread(user, production, die, config, body["thread_id"])
    remark = _remarks(user, production).get(body["item"], ({}, {}))[0]
    AF._same(remark and {"state": remarks.state_of(remark), "fixed_in": str(remark.get("fixed_in") or "")}, body["was"])
    routes.write_remark_state(user, production, die, config, body["thread_id"], body["item"], body["new"], body["fixed_in"] or None, via)


# ── a test of the motor ──────────────────────────────────────────────────────

#: unit as it is said -> how many of the stored unit; the first one is the stored unit and the one of the card
OHM = {"mΩ": 1, "mω": 1, "mohm": 1, "milliohm": 1, "мом": 1, "毫欧": 1, "ω": 1e3, "ohm": 1e3, "ohms": 1e3, "ом": 1e3, "欧": 1e3, "µω": 1e-3, "μω": 1e-3, "uohm": 1e-3, "мком": 1e-3}
HENRY = {"µH": 1, "μh": 1, "uh": 1, "мкгн": 1, "微亨": 1, "mh": 1e3, "мгн": 1e3, "毫亨": 1e3, "nh": 1e-3}
MEGOHM = {"MΩ": 1, "mω": 1, "mohm": 1, "megohm": 1, "мом": 1, "兆欧": 1, "gω": 1e3, "gohm": 1e3, "гом": 1e3, "吉欧": 1e3}
MILLIAMP = {"mA": 1, "ma": 1, "ма": 1, "毫安": 1, "µa": 1e-3, "μa": 1e-3, "ua": 1e-3, "мка": 1e-3, "微安": 1e-3}
VOLT = {"V": 1, "v": 1, "в": 1, "伏": 1, "kv": 1e3, "кв": 1e3, "千伏": 1e3}
GRAM = {"g": 1, "г": 1, "гр": 1, "克": 1, "kg": 1e3, "кг": 1e3, "千克": 1e3, "公斤": 1e3}
MM = {"mm": 1, "мм": 1, "毫米": 1, "µm": 1e-3, "μm": 1e-3, "um": 1e-3, "мкм": 1e-3}
NEWTON_METRE = {"N·m": 1, "nm": 1, "n·m": 1, "n*m": 1, "нм": 1, "н·м": 1, "mnm": 1e-3, "mn·m": 1e-3, "mn*m": 1e-3, "мнм": 1e-3, "мн·м": 1e-3}
CELSIUS = {"°C": 1, "c": 1, "°c": 1, "с": 1, "度": 1}
HERTZ = {"Hz": 1, "hz": 1, "гц": 1, "赫兹": 1, "khz": 1e3, "кгц": 1e3, "千赫": 1e3}


def _measured(said: str, key: str, units: dict[str, float], asked_unit: bool = True) -> float:
    """A number with its unit, in the unit it is stored in.  A length of motor data without a unit could be anything: it is asked for, not guessed."""
    m = re.fullmatch(r"([+-]?\d+(?:[.,]\d+)?)\s*(\S*)", said.strip())
    base = next(iter(units))
    if m is None:
        raise Refused("bad_number", field=key, value=said.strip()[:40])
    unit = m.group(2)
    if not unit and asked_unit:
        raise Refused("no_unit", field=key, value=said.strip()[:40])
    factor = 1 if not unit else units.get(unit.lower())
    if factor is None or units is OHM and unit[0] in "MМ兆" and len(unit) > 1:      # MΩ is no milliohm
        raise Refused("bad_number", field=key, value=said.strip()[:40])
    return float("%.9g" % (float(m.group(1).replace(",", ".")) * factor))


def _entries(given: dict, key: str) -> list[tuple[str, str]]:
    """``"1-2 = 35.2 mΩ; 2-3 = 35.1 mΩ"`` as pairs; a value alone has no name."""
    out = []
    for x in given.get(key, "").split(";"):
        if x.strip():
            name, eq, value = x.partition("=")
            out.append((name.strip()[:200], value.strip()) if eq else ("", x.strip()))
    return out


def _terminals(name: str, key: str) -> str:
    """The two terminals as the Tests page writes them: 1-2."""
    pair = re.sub(r"\s*[-–/]\s*", "-", name)
    if name and not re.fullmatch(r"[A-Za-z0-9]{1,4}-[A-Za-z0-9]{1,4}", pair):
        raise Refused("bad_number", field=key, value=name[:40])
    return pair


def _values(given: dict) -> tuple[dict, list[tuple[str, str, Any]]]:
    """The body of the Tests page, and what the card shows of it: ``(field, of, value)``."""
    body: dict[str, Any] = {}
    shown: list[tuple[str, str, Any]] = []
    for key, inner, unit, units in (("resistance", "value_mohm", "mΩ", OHM), ("inductance", "value_uh", "µH", HENRY)):
        pairs = [{"pair": _terminals(name, key), inner: _measured(value, key, units)} for name, value in _entries(given, key)]
        if pairs:
            body[key] = {"pairs": pairs}
            shown += [(key, p["pair"], "%g %s" % (p[inner], unit)) for p in pairs]
    for key, of, into, units in (("temperature", "resistance", "temp_c", CELSIUS), ("frequency", "inductance", "freq_hz", HERTZ)):
        if key in given and of in body:
            value = _measured(given[key], key, units, asked_unit=False)
            body[of][into] = value
            shown.append(("at_temp" if key == "temperature" else "at_freq", "", "%g %s" % (value, next(iter(units)))))
    for volts, value in _entries(given, "insulation"):
        more = bool(re.match(r"\s*(>|more than|over|больше|более|大于)", value, re.I))
        row = {"voltage_v": _measured(volts, "insulation", VOLT), "resistance_mohm": _measured(re.sub(r"^\s*(>=?|more than|over|больше|более|大于)\s*", "", value, flags=re.I), "insulation", MEGOHM), "more_than": more}
        body.setdefault("insulation", []).append(row)
        shown.append(("insulation", "%g V" % row["voltage_v"], "%s%g MΩ" % (">" if more else "", row["resistance_mohm"])))
    for volts, value in _entries(given, "hipot"):
        row = {"voltage_v": _measured(volts or value, "hipot", VOLT), **({"leakage_ma": _measured(value, "hipot", MILLIAMP)} if volts else {})}
        body.setdefault("hipot", []).append(row)
        shown.append(("hipot", "%g V" % row["voltage_v"], "%g mA" % row["leakage_ma"] if volts else {"en": "leakage not entered", "zh": "未填写漏电流"}))
    for volts, value in _entries(given, "surge"):
        if not volts:
            raise Refused("bad_number", field="surge", value=value[:40])
        result = AF._one_of({"surge": value}, "surge", {"ok": ("passed", "合格"), "fail": ("failed", "不合格")})
        body.setdefault("surge", []).append({"voltage_v": _measured(volts, "surge", VOLT), "result": result})
        shown.append(("surge", "%g V" % body["surge"][-1]["voltage_v"], {"en": "passed", "zh": "合格"} if result == "ok" else {"en": "failed", "zh": "不合格"}))
    for what, value in _entries(given, "weight"):
        what = assistant_words.english("weight", what, fix=False)
        body.setdefault("weight", []).append({"what": what or "motor", "mass_g": _measured(value, "weight", GRAM)})
        shown.append(("weight", what or "motor", "%g g" % body["weight"][-1]["mass_g"]))
    for what, value in _entries(given, "dimensions"):
        if not what:
            raise Refused("bad_number", field="dimension", value=value[:40])
        what = assistant_words.english("dimensions", what, fix=False)
        body.setdefault("dimensions", []).append({"what": what, "value_mm": _measured(value, "dimension", MM)})
        shown.append(("dimension", what, "%g mm" % body["dimensions"][-1]["value_mm"]))
    if "cogging" in given:
        body["cogging"] = {"pkpk_nm": _measured(given["cogging"], "cogging", NEWTON_METRE)}
        shown.append(("cogging", "", "%g N·m" % body["cogging"]["pkpk_nm"]))
    return body, shown


def _test_right(user: dict, production: dict) -> bool:
    return AF._whole(user, production) and (access.is_admin(user) or access.is_member(AF._email(user), production) in ("owner", "engineer", "oem"))


def test_add(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    from motor_ai_sim.motor_tests import models as T
    production = AF._here(request, user, production, given, "test.add")
    values, shown = _values(given)
    if not values:
        raise Refused("no_measurement")
    head = {"title": AF._text(given, "title", 300) or "", "instrument": AF._text(given, "instrument", 300) or "", "note": AF._text(given, "note", 390) or ""}
    body = {"kind": "parameters", "date": AO._day(given.get("on", "")) or assistant_day.today().isoformat(), **{k: v for k, v in head.items() if v}, **values}
    try:                                                              # the limits of the Tests page
        T.normalize(body, who=AF._email(user), allow_internal=False)
    except T.TestInputError as exc:
        raise Refused("bad_number", field="", value=str(exc)[:120])
    rows = [AF._row(None, "test_date", "", body["date"]), *([AF._row(None, "test_title", "", head["title"])] if head["title"] else []),
            *(AF._row(of or None, field, "", value) for field, of, value in shown),
            *(AF._row(None, k, "", v) for k, v in (("instrument", head["instrument"]), ("test_note", head["note"])) if v)]
    if len(rows) > AF.MAX_ROWS:
        raise Refused("too_many_rows", value=str(AF.MAX_ROWS))
    return AF._card(user, production, sid, "test.add", rows, {"new": body})


def _save_test(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> str:
    from motor_ai_sim.motor_tests import access as TA, routes as tests
    role = access.is_member(AF._email(user), production)
    ctx = {"user": user, "admin": access.is_admin(user), "role": role, "production": production, "internal": access.is_admin(user) or TA.is_global_staff(user) or role in ("owner", "engineer")}
    return str(tests.write_test(ctx, die, config, body["new"], via)["id"])


# ── the tables of ``assistant_fields`` ───────────────────────────────────────

ANSWERS: dict[str, Callable] = {"remark.state": remark_state, "test.add": test_add}
AF.TAB.update({"remark.state": "discussion", "test.add": "tests"})
AF.RIGHTS.update({"remark.state": AF._whole, "test.add": _test_right})
AF.SAVES.update({"remark.state": _save_remark, "test.add": _save_test})
