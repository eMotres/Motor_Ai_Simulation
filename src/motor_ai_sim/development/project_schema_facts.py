"""What the diagram of a project shows on a block and on a link: values read from the specification of each part, never written.

``read(project)`` returns ``{"kind", "facts", "limits"}``.  ``facts`` are three to five values for the block, each as it was entered
(``{"key", "text"}``: the page names the key in the reader's language); ``limits`` are the numbers of the same values, for the
comparison of the two sides of a link.  A value nobody entered is in neither.  Prices, sources and remarks of a specification are
never read here.

A motor, a controller and a propeller have their own forms.  Every other part has free rows, so its values are found by the name and
the unit of a row, and a row that does not read clearly gives nothing."""
from __future__ import annotations

import re
from typing import Any, Callable, Optional

from motor_ai_sim.development import project_type, store

MAX_FACTS = 5
BATTERY, CHARGER, GENERATOR, DISTRIBUTION, CONTROLLER, CONTROL = "battery", "charger", "generator", "distribution", "controller", "control"
MOTOR, GEARBOX, PROPELLER, SENSOR, COOLING, CHASSIS, OTHER = "motor", "gearbox", "propeller", "sensor", "cooling", "chassis", "other"
SUPPLY, LOAD, SWITCH = "supply", "load", "switch"
KINDS = (BATTERY, CHARGER, GENERATOR, DISTRIBUTION, CONTROLLER, CONTROL, MOTOR, GEARBOX, PROPELLER, SENSOR, COOLING, CHASSIS, SUPPLY, LOAD, SWITCH, OTHER)

#: the kind of a part without a form of its own, by its name; the first line that fits counts ("Battery charger" is a charger)
_BY_NAME = tuple((kind, re.compile(text, re.I)) for kind, text in (
    (CHARGER, r"\bcharg(er|ing)\b"),
    (DISTRIBUTION, r"power (distribution|box|unit)|\bpdu\b|junction box|switchgear"),
    (BATTERY, r"batter|accumulator|\bbms\b"),
    (GEARBOX, r"gear ?box|reducer|\bgears?\b|gear ?set|transmission"),
    (CONTROLLER, r"motor[- ]?(wheel )?controller|controller|inverter|\besc\b|motor drive"),
    (GENERATOR, r"\bgenerator\b|\bengine\b"),
    (PROPELLER, r"propell|\bfan\b|impeller"),
    (MOTOR, r"\bmotors?\b|actuator|thruster|\bjoint\b"),
    (COOLING, r"cooling|radiator|\bpump\b|heat exchanger"),
    (SENSOR, r"\bsensors?\b|encoder|resolver"),
    (CHASSIS, r"chassis|frame|\bhull\b|\bbody\b|housing|\bmast\b|\bwings?\b|structure"),
    (CONTROL, r"\bcontrol\b|autopilot|\bvcu\b|electronics|computer|remote"),
))

_NUMBER = r"\d+(?:[.,]\d+)*"
_FIRST = re.compile(rf"^\s*(?:up to|max\.?|about|approx\.?|not (?:more|less) than|[~≈≤≥<>=])?\s*({_NUMBER})(?:\s*(?:-|–|—|to|\.\.\.?|…)\s*({_NUMBER}))?(?![\d:x×])", re.I)


def number(text: str) -> Optional[float]:
    """``1,200`` is twelve hundred, ``9,2`` is nine point two; ``None`` for anything else that is not one number."""
    text = text.strip()
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    text = text.replace(",", ".")
    return float(text) if re.fullmatch(r"\d+(\.\d+)?", text) else None


def span(value: Any) -> Optional[tuple[float, float]]:
    """The number or the range a value begins with: ``78.4-99.4`` -> (78.4, 99.4), ``179 at 212 rpm`` -> (179, 179)."""
    m = _FIRST.match(str(value or ""))
    if not m:
        return None
    low = number(m.group(1))
    high = number(m.group(2)) if m.group(2) else low
    return (low, high) if low is not None and high is not None and high >= low else None


def with_unit(value: Any, unit: Any) -> str:
    """The value as it was entered, with its unit behind the number: ``650 N·m at 88 rpm``."""
    value, unit = " ".join(str(value or "").split()), " ".join(str(unit or "").split())
    if not unit or value.lower().endswith(unit.lower()):
        return value
    head, sep, tail = value.partition(" at ")
    return f"{head} {unit}{sep}{tail}"


def num(value: float) -> str:
    """A calculated or stored number for a label: at most four digits, no trailing zeros."""
    digits = 0 if abs(value) >= 1000 else 1 if abs(value) >= 100 else 2 if abs(value) >= 1 else 4
    text = f"{value:.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


class _Out:
    """Collects the values of one part; the first value of a key stays."""

    def __init__(self) -> None:
        self.facts: list[dict] = []
        self.limits: dict[str, float] = {}
        self.words: dict[str, str] = {}

    def fact(self, key: str, text: str) -> None:
        if text and len(text) <= 60 and all(f["key"] != key for f in self.facts):
            self.facts.append({"key": key, "text": text})

    def limit(self, key: str, value: Optional[float]) -> None:
        if value is not None and key not in self.limits:
            self.limits[key] = float(value)

    def result(self, kind: str) -> dict:
        return {"kind": kind, "facts": self.facts[:MAX_FACTS], "limits": self.limits, "words": self.words}


def kind_of(project: dict, fields: Optional[dict] = None) -> str:
    """The kind of a part, for its icon and for the links drawn automatically."""
    form = project_type.of(project)
    if form == project_type.CONTROLLER:
        return CONTROLLER
    if form == project_type.PROPELLER:
        return PROPELLER
    if form == project_type.MOTOR:
        return MOTOR
    fields = fields or {}
    for text in (project.get("title"), fields.get("title"), fields.get("deliverable_detail"), str(project.get("id") or "").replace("-", " ")):
        for kind, pattern in _BY_NAME:
            if isinstance(text, str) and pattern.search(text):
                return kind
    return OTHER


# ── free rows (the form "other") ──────────────────────────────────────────────────────────────────────────────────────────────────

_VOLT, _AMP, _TORQUE, _RPM = r"v(olts?)?( ?dc)?", r"a( ?rms)?|amps?", r"n[·.* ]?m", r"rpm|1/min|min-1|r/min"
_NOT_MAIN = re.compile(r"charg|electronic|insulation|auxiliar|logic|cell|sensor|brake", re.I)


def _rows(fields: dict) -> list[dict]:
    rows = fields.get("requirements")
    return [r for r in rows if isinstance(r, dict) and str(r.get("value") or "").strip()] if isinstance(rows, list) else []


def _find(rows: list[dict], name: str, unit: str, *, group: str = "", other: Optional[re.Pattern] = _NOT_MAIN) -> list[dict]:
    """The rows whose parameter (with its group) and unit fit."""
    out = []
    for r in rows:
        parameter, section = str(r.get("parameter") or ""), str(r.get("group") or "")
        if not re.search(name, parameter, re.I) or not re.fullmatch(unit, str(r.get("unit") or "").strip(), re.I):
            continue
        if group and not re.search(group, section, re.I) or other is not None and other.search(parameter):
            continue
        out.append(r)
    return out


def _largest(rows: list[dict]) -> Optional[dict]:
    read = [(span(r["value"]), r) for r in rows]
    read = [(s, r) for s, r in read if s]
    return max(read, key=lambda sr: sr[0][1])[1] if read else None


def _row_fact(out: _Out, key: str, row: Optional[dict], *limits: str) -> None:
    """The row as a value of the block; ``limits``: one name for its largest number, or two names for the ends of its range."""
    if row is None:
        return
    out.fact(key, with_unit(row["value"], row.get("unit")))
    low, high = span(row["value"]) or (None, None)
    if len(limits) == 2:
        out.limit(limits[0], low if low != high else None)
        out.limit(limits[1], high)
    elif limits:
        out.limit(limits[0], high)


def _voltage(out: _Out, rows: list[dict]) -> None:
    found = _find(rows, r"voltage|power supply", _VOLT)
    row = next((r for r in found if re.search(r"operating|bus|range", str(r.get("parameter")), re.I)), None) or next(
        (r for r in found if not re.search(r"abs|max|short|peak|over", str(r.get("parameter")), re.I)), None)
    if row is None:
        return
    m = re.match(rf"^\s*{_NUMBER}\s*\(\s*({_NUMBER})\s*(?:-|–|to)\s*({_NUMBER})\s*\)\s*$", str(row["value"]))
    if m:                                                     # "24 (16-32)": the range is what the part accepts
        out.fact("voltage", with_unit(row["value"], row.get("unit")))
        out.limit("v_min", number(m.group(1)))
        out.limit("v_max", number(m.group(2)))
        return
    _row_fact(out, "voltage", row, "v_min", "v_max")


def _current(out: _Out, rows: list[dict]) -> None:
    _row_fact(out, "current", _largest(_find(rows, r"^(rated |nominal )?(continuous|current)", _AMP, other=re.compile("charg|cell", re.I))), "i_cont")
    _row_fact(out, "current_peak", _largest(_find(rows, r"burst|peak|short.?time|maximum current", _AMP, other=re.compile("charg|cell", re.I))), "i_peak")


def _torque(out: _Out, rows: list[dict], *, output: bool = False) -> None:
    prefix = "t_out" if output else "t"
    rows = [r for r in rows if not (output and re.search("input", f"{r.get('group')} {r.get('parameter')}", re.I))]
    cont = _largest(_find(rows, r"^continuous|(rated|nominal|continuous).*torque", _TORQUE))
    _row_fact(out, "torque_out" if output else "torque", cont, f"{prefix}_cont")
    _row_fact(out, "torque_out_peak" if output else "torque_peak",
              _largest(_find(rows, r"burst|peak|maximum torque|max\.? torque", _TORQUE)), f"{prefix}_peak")
    speed = _largest(_find(rows, r"speed|^rpm$", _RPM))
    if speed is not None:
        _row_fact(out, "speed_out" if output else "speed", speed, "rpm_out" if output else "rpm_max")


def _power(out: _Out, rows: list[dict]) -> None:
    row = _largest(_find(rows, r"power", r"k?w"))
    if row is not None:
        out.fact("power", with_unit(row["value"], row.get("unit")))
        out.limit("p_kw", span(row["value"])[1] / (1 if str(row["unit"]).strip().lower() == "kw" else 1000))


def _ratio(out: _Out, rows: list[dict]) -> None:
    for r in rows:
        if re.search(r"ratio", str(r.get("parameter") or ""), re.I):
            m = re.match(rf"^\s*({_NUMBER})\s*(?::\s*1)?\s*$", str(r["value"]))
            if m and number(m.group(1)):
                out.fact("ratio", " ".join(str(r["value"]).split()))
                out.limit("ratio", number(m.group(1)))
                return


def _energy(out: _Out, rows: list[dict]) -> None:
    for r in rows:
        m = re.search(rf"({_NUMBER})\s*(kWh|Wh)\b", with_unit(r["value"], r.get("unit")), re.I)
        if m and not re.search(r"cell|per ", str(r.get("parameter") or ""), re.I):
            out.fact("energy", f"{m.group(1)} {m.group(2)}")
            return


def _bus(out: _Out, rows: list[dict], fields: dict) -> None:
    texts = [str(r["value"]) for r in rows if re.search(r"communicat|\bcan\b|protocol|\bbus\b", str(r.get("parameter") or ""), re.I)]
    texts += [str(r.get("interface") or "") for r in fields.get("interfaces") or [] if isinstance(r, dict) and r.get("kind") == "data"]
    for text in texts:
        m = re.search(r"\bCAN(?:[ -]?FD|open)?\b|\bEtherCAT\b|\bRS-?485\b|\bUART\b|\bEthernet\b", text, re.I)
        if m:
            out.fact("bus", m.group(0))
            out.words["bus"] = m.group(0)
            return


def _plain(out: _Out, rows: list[dict], *names: tuple[str, str, str]) -> None:
    for key, name, unit in names:
        _row_fact(out, key, next(iter(_find(rows, name, unit)), None))


_MASS = ("mass", r"^(gross |total |empty |block |frame |gear |complete )?(mass|weight)$", r"k?g|t")


def _other(project: dict, fields: dict) -> dict:
    rows, out, kind = _rows(fields), _Out(), kind_of(project, fields)
    if kind == BATTERY:
        _voltage(out, rows), _energy(out, rows), _current(out, rows), _plain(out, rows, _MASS)
    elif kind in (DISTRIBUTION, CHARGER, GENERATOR, CONTROL, SENSOR, COOLING):
        _voltage(out, rows), _current(out, rows), _power(out, rows), _bus(out, rows, fields), _plain(out, rows, _MASS)
    elif kind == CONTROLLER:
        _voltage(out, rows), _current(out, rows), _bus(out, rows, fields), _plain(out, rows, _MASS)
    elif kind == MOTOR:
        _torque(out, rows), _power(out, rows), _ratio(out, rows), _voltage(out, rows), _current(out, rows), _plain(out, rows, _MASS)
    elif kind == GEARBOX:
        _ratio(out, rows), _torque(out, rows, output=True), _plain(out, rows, _MASS)
        losses = [s[0] for r in rows if str(r.get("unit") or "").strip() == "%" and re.search("efficien", f"{r.get('group')} {r.get('parameter')}", re.I)
                  for s in [span(r["value"])] if s and 50 <= s[0] <= 100]
        out.limit("eff", min(losses) / 100 if losses else None)
        _row_fact(out, "torque_in", _largest(_find(rows, r"input torque", _TORQUE)), "t_in_max")
        _row_fact(out, "speed_in", _largest(_find(rows, r"input speed", _RPM)), "rpm_in_max")
    else:
        _plain(out, rows, _MASS, ("payload", r"payload|^load$", r"k?g|t"), ("speed_travel", r"^(top |maximum )?speed$", r"km/h|m/s|kn(ots)?"),
               ("range", r"^range", r"n?km|nmi"), ("size", r"^(dimensions|size|length)", r"m?m"))
        _voltage(out, rows), _energy(out, rows), _power(out, rows)
    return out.result(kind)


# ── the forms of their own ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _plus(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def _controller(fields: dict) -> dict:
    out = _Out()

    def read(field: str) -> list:
        """The requirement of a field (else the model value), one per build."""
        answer = fields.get(field)
        parts = answer.get("builds", {None: answer}).values() if isinstance(answer, dict) else []
        found = []
        for part in parts:
            columns = (part or {}).get("values") or {}
            cell = columns.get("requirement") or columns.get("model") or {}
            value = cell.get("value") if isinstance(cell, dict) else None
            if value not in (None, "", {}) and value not in found:
                found.append(value)
        return found

    def plain(field: str) -> list:
        answer = fields.get(field)
        parts = answer.get("builds", {None: answer}).values() if isinstance(answer, dict) else []
        return list(dict.fromkeys(p["value"] for p in parts if isinstance(p, dict) and isinstance(p.get("value"), str) and p["value"]))

    volts = [v for v in read("bus_voltage") if isinstance(v, dict)]
    ends = [(_plus(v.get("min")), _plus(v.get("max") or v.get("nom"))) for v in volts]
    out.fact("voltage", " / ".join(f"{num(a)}-{num(b)}" if a and a != b else num(b) for a, b in ends if b) + " V" if any(b for _, b in ends) else "")
    if len(ends) == 1:                                        # builds for different batteries: no single number to compare with
        out.limit("v_min", ends[0][0]), out.limit("v_max", _plus(volts[0].get("max")))
    for field, key, limit, unit in (("i_cont", "current", "i_cont", "A rms"), ("i_peak", "current_peak", "i_peak", "A rms"), ("rpm_max", "speed", "rpm_max", "rpm")):
        values = [v for v in map(_plus, read(field)) if v]
        out.fact(key, " / ".join(map(num, values)) + f" {unit}" if values else "")
        if len(values) == 1:
            out.limit(limit, values[0])
    can = [c for c in plain("can") if c != "none"]
    if can:
        out.words["bus"] = "CAN FD" if can == ["fd"] else "CAN"
        out.fact("bus", out.words["bus"])
    return out.result(CONTROLLER)


def _propeller(fields: dict) -> dict:
    out = _Out()
    points = [p for p in fields.get("design_points") or [] if isinstance(p, dict)]

    def top(key: str) -> Optional[float]:
        return max((v for v in (_plus(p.get(key)) for p in points) if v), default=None)
    thrust, power = top("thrust_N"), top("shaft_power_W")
    speed = _plus(fields.get("rpm_max")) or top("rpm_max") or top("rpm")
    diameter = _plus(fields.get("diameter_max_mm"))
    out.fact("thrust", f"{num(thrust)} N" if thrust else "")
    out.fact("diameter", f"{num(diameter)} mm" if diameter else "")
    out.fact("speed", f"{num(speed)} rpm" if speed else "")
    out.fact("power", f"{num(power / 1000)} kW" if power else "")
    out.limit("rpm_max", speed), out.limit("rpm_point", top("rpm")), out.limit("p_kw", power / 1000 if power else None)
    return out.result(PROPELLER)


def _motor_draft(project: dict) -> dict:
    stored = store.load_json(str(project["id"]), "draft.json", None)
    draft = stored.get("draft") if isinstance(stored, dict) else None
    return draft if isinstance(draft, dict) else {}


def _answers(draft: dict) -> Callable[[str], Any]:
    fields = draft.get("fields") if isinstance(draft.get("fields"), dict) else {}

    def value(field: str) -> Any:
        answer = fields.get(field)
        return answer.get("value") if isinstance(answer, dict) and answer.get("status") in ("filled", None) else None
    return value


def _part(value: Any, key: str) -> Any:
    return value.get(key) if isinstance(value, dict) else None


def _motor(draft: dict) -> dict:
    from motor_ai_sim.development import models
    out, value = _Out(), _answers(draft)
    cont, peak = models.derive_continuous_peak(models.key_points_effective(draft))

    def torque(point: dict) -> str:
        return f"{num(abs(point['torque_Nm']))} N·m" + (f" at {num(point['speed_rpm'])} rpm" if _plus(point.get("speed_rpm")) else "")
    if cont:
        out.fact("torque", torque(cont)), out.limit("t_cont", abs(cont["torque_Nm"]))
    if peak:
        out.fact("torque_peak", torque(peak)), out.limit("t_peak", abs(peak["torque_Nm"]))
    points = [p for p in (cont, peak) if p and _plus(p.get("speed_rpm"))]
    top = _plus(models._worst_number(_part(value("1_6"), "maximum_rpm"))) or max((p["speed_rpm"] for p in points), default=None)
    out.fact("speed", f"{num(top)} rpm" if top else ""), out.limit("rpm_max", top)
    powers = [abs(models._shaft_power(p["torque_Nm"], p["speed_rpm"])) / 1000 for p in points]
    if powers and powers[0]:
        out.fact("power", f"{num(powers[0])} kW")
    out.limit("p_kw", max(powers, default=None))
    supply = _supply(value)
    out.limit("v_min", supply["limits"].get("v_min")), out.limit("v_max", supply["limits"].get("v_max"))
    amps = value("2_6")
    out.limit("i_cont", _plus(models._worst_number(_part(amps, "continuous_Arms")))), out.limit("i_peak", _plus(models._worst_number(_part(amps, "peak_Arms"))))
    mass = _plus(models._worst_number(_part(value("4_2"), "complete_mass_kg")))
    out.fact("mass", f"{num(mass)} kg" if mass else "")
    return out.result(MOTOR)


def _supply(value: Callable[[str], Any]) -> dict:
    from motor_ai_sim.development.models import _worst_number as worst
    out, answer, amps = _Out(), value("2_1"), value("2_3")
    low, high = _plus(worst(_part(answer, "voltage_min_V"))), _plus(worst(_part(answer, "voltage_max_V")))
    source, mains = _plus(worst(_part(answer, "dc_source_V"))), _plus(worst(_part(answer, "ac_line_voltage_V")))
    form = _part(answer, "supply_type")
    if form == "ac_mains":
        out.fact("voltage", f"{num(mains)} V AC" if mains else "")
    elif form == "dc_source" and source:
        out.fact("voltage", f"{num(source)} V"), out.limit("v_max", source)
    else:
        nominal = _plus(worst(_part(answer, "voltage_nominal_V")))
        out.fact("voltage_empty", f"{num(low)} V" if low else ""), out.fact("voltage_full", f"{num(high)} V" if high else "")
        out.fact("voltage", f"{num(nominal)} V" if nominal and not (low and high) else "")
        out.limit("v_min", low), out.limit("v_max", high)
    cells = _plus(_part(answer, "series_cells"))
    out.fact("cells", f"{num(cells)}S" if cells else "")
    cont, peak = _plus(worst(_part(amps, "continuous_A"))), _plus(worst(_part(amps, "peak_A")))
    out.fact("current", f"{num(cont)} A" if cont else ""), out.fact("current_peak", f"{num(peak)} A" if peak else "")
    out.limit("i_cont", cont), out.limit("i_peak", peak)
    return out.result(BATTERY if form == "battery" else SUPPLY)


def role(project: dict, name: str) -> dict:
    """A box beside a motor that has no parts: its supply, controller, load and cooling as the motor's own specification states them."""
    from motor_ai_sim.development.models import _worst_number as worst
    draft = _motor_draft(project) if project_type.is_motor(project) else {}
    value, out = _answers(draft), _Out()
    if name == SUPPLY:
        return _supply(value)
    if name == CONTROLLER:
        answer, amps = value("2_4"), value("2_6")
        model = _part(answer, "manufacturer_model") if isinstance(answer, dict) else answer
        out.fact("model", " ".join(model.split()) if isinstance(model, str) else "")
        for key, limit, field in (("current", "i_cont", "continuous_Arms"), ("current_peak", "i_peak", "peak_Arms")):
            amp = _plus(worst(_part(amps, field)))
            out.fact(key, f"{num(amp)} A rms" if amp else "")          # no limit: it is the motor's own answer, not a second side
        count = _plus(_part(answer, "count"))
        out.fact("count", num(count) if count and count > 1 else "")
        return out.result(CONTROLLER)
    if name == COOLING:
        answer = value("3_1")
        medium, form, coolant = (_part(answer, k) for k in ("cooling_medium", "cooling_type", "coolant"))
        out.fact("medium", medium if isinstance(medium, str) else ""), out.fact("cooling_type", form if isinstance(form, str) else "")
        out.fact("coolant", coolant if isinstance(coolant, str) else "")
        for key, field, unit in (("inlet", "inlet_temperature_C", "°C"), ("flow", "flow_rate", "L/min"), ("inlet", "water_temperature_C", "°C")):
            amount = _plus(worst(_part(answer, field)))
            out.fact(key, f"{num(amount)} {unit}" if amount else "")
        return out.result(COOLING)
    if name == LOAD:
        kind, shaft = value("load_type"), value("4_4")
        out.fact("load_type", kind if isinstance(kind, str) else ""), out.fact("shaft", " ".join(shaft.split()) if isinstance(shaft, str) else "")
        return out.result(PROPELLER if kind in ("air_propeller", "marine_propeller") else LOAD)
    return out.result(OTHER)


def read(project: dict) -> dict:
    """The kind, the values and the numbers of one part, from its own specification."""
    from motor_ai_sim.development import controller_spec, typed_spec
    form, pid = project_type.of(project), str(project["id"])
    if form == project_type.MOTOR:
        return _motor(_motor_draft(project))
    if form == project_type.CONTROLLER:
        return _controller(controller_spec.stored((store.load_json(pid, controller_spec.FILE, None) or {}).get("fields")))
    fields = typed_spec.stored(form, (store.load_json(pid, typed_spec.file_name(form), None) or {}).get("fields"))
    return _propeller(fields) if form == project_type.PROPELLER else _other(project, fields)


def interfaces(project: dict) -> list[dict]:
    """The interfaces a part of the free form names (``{"kind", "title"}``): the boxes around it while it has no parts."""
    from motor_ai_sim.development import typed_spec
    if project_type.of(project) != project_type.OTHER:
        return []
    fields = typed_spec.stored(project_type.OTHER, (store.load_json(str(project["id"]), typed_spec.file_name(project_type.OTHER), None) or {}).get("fields"))
    return [{"kind": str(r.get("kind") or ""), "title": " ".join(str(r["interface"]).split())[:80]}
            for r in fields.get("interfaces") or [] if isinstance(r, dict) and str(r.get("interface") or "").strip()][:12]


# ── the two sides of a link ───────────────────────────────────────────────────────────────────────────────────────────────────────

#: what a link carries, by its kind: the values of the side it starts at, else of the other side
_CARRIES = {"dc": ("voltage", "voltage_empty", "voltage_full", "current", "current_peak"), "phases": ("current", "current_peak"),
            "shaft": ("torque_out", "torque", "torque_out_peak", "torque_peak", "speed"), "signal": ("bus",), "cooling": ("medium", "coolant", "flow", "inlet")}


def auxiliary(a: dict, b: dict) -> bool:
    """The power distribution feeds a control part over its own low-voltage circuit: the main voltage says nothing about that link."""
    return a["kind"] == DISTRIBUTION and b["kind"] in (CONTROL, SENSOR, COOLING)


def carries(kind: str, a: dict, b: dict) -> list[dict]:
    """What passes through a link, taken from the specification of the side that gives it."""
    keys = _CARRIES.get(kind, ())
    for side in (b, a) if kind == "dc" and auxiliary(a, b) else (a, b):
        found = [f for f in side["facts"] if f["key"] in keys]
        if found:
            return found[:3]
    return []


def compare(kind: str, a: dict, b: dict) -> list[dict]:
    """Where the two sides of a link do not fit: ``{"code", "a", "b"}`` with the two numbers that disagree (``a`` = the side the link
    starts at).  Only what both specifications state is compared; a hundredth is allowed for rounding."""
    la, lb, out = a["limits"], b["limits"], []

    def over(code: str, x: Optional[float], y: Optional[float], unit: str) -> None:
        if x is not None and y is not None and x > y * 1.01:
            out.append({"code": code, "a": f"{num(x)} {unit}", "b": f"{num(y)} {unit}"})

    def under(code: str, x: Optional[float], y: Optional[float], unit: str) -> None:
        if x is not None and y is not None and x < y * 0.99:
            out.append({"code": code, "a": f"{num(x)} {unit}", "b": f"{num(y)} {unit}"})
    if kind == "dc" and not auxiliary(a, b):
        over("voltage_high", la.get("v_max"), lb.get("v_max"), "V")
        under("voltage_low", la.get("v_min"), lb.get("v_min"), "V")
    elif kind == "phases" and {a["kind"], b["kind"]} == {CONTROLLER, MOTOR}:
        c, m, flip = (la, lb, False) if a["kind"] == CONTROLLER else (lb, la, True)
        for code, key in (("phase_current", "i_cont"), ("phase_current_peak", "i_peak")):
            under(code, c.get(key), m.get(key), "A")
        under("speed_low", c.get("rpm_max"), m.get("rpm_max"), "rpm")
        if flip:
            out[:] = [{**row, "a": row["b"], "b": row["a"]} for row in out]
    elif kind == "shaft":
        if b["kind"] == GEARBOX and a["kind"] in (MOTOR, GENERATOR):
            over("torque_in", la.get("t_peak") or la.get("t_cont"), lb.get("t_in_max"), "N·m")
            over("speed_in", la.get("rpm_max"), lb.get("rpm_in_max"), "rpm")
            ratio = 1.0 if la.get("ratio") else lb.get("ratio")            # a motor that states a ratio gives its torque behind the gears
            share = 1.0 if la.get("ratio") else lb.get("eff", 0.95)        # what the gears lose; 5 % is let pass while nobody stated it
            if ratio:
                for code, key in (("torque_out", "cont"), ("torque_out_peak", "peak")):
                    motor = la.get(f"t_{key}")
                    over(code, motor * ratio * share if motor else None, lb.get(f"t_out_{key}"), "N·m")
        elif b["kind"] == PROPELLER:
            under("power_low", la.get("p_kw"), lb.get("p_kw"), "kW")
            under("speed_low", la.get("rpm_max"), lb.get("rpm_point"), "rpm")
    return out
