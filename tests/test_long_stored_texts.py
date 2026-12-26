"""A stored sentence or an uploaded cell is read once, however long it is: the time of an answer, a report or an import does not grow with the
square of the length of one text.  Nothing is cut for it: every text gives what the plain form of the same pattern gives (``PLAIN``)."""
from __future__ import annotations

import random
import re
import time

import pytest

from motor_ai_sim import agent_designs as AD
from motor_ai_sim import construction_privacy as CP
from motor_ai_sim import report as R
from motor_ai_sim import report_docx as D
from motor_ai_sim.cad import store as CS
from motor_ai_sim.routes import construction as RC
from motor_ai_sim.routes import mechanical as RM
from motor_ai_sim.simulation import cooling_models as CM

N = 200_000


def _long(unit: str) -> str:
    return (unit * (N // len(unit) + 1))[:N]


def _within(seconds: float, f, *a, **kw):
    t0 = time.process_time()
    out = f(*a, **kw)
    assert time.process_time() - t0 < seconds
    return out


# ── the same answer as the plain pattern ──────────────────────────────

def _found(pattern: str, s: str):
    m = re.search(pattern, s, re.I)
    return R._numf(re.sub(r"[\s,]", "", m.group(1))) if m else None


def _plain_point(s: str) -> dict:
    out = {"I_line_A": _found(r"I_line\s+([\d.,\s]*\d)\s*A", s), "winding_C": _found(r"winding\s+([\d.,]+)\s*°?\s*C", s),
           "magnets_C": _found(r"magnets?\s+([\d.,]+)\s*°?\s*C", s)}
    return {k: v for k, v in out.items() if v is not None}


def _plain_source(s: str) -> str:
    s = s.strip()
    tail = s.split(" — ", 1)[1] if " — " in s else ""
    tail = re.sub(r"\s*\b\d{1,2}:\d{2}(?::\d{2})?\b", "", re.sub(r"\s*\([^()]*[\\/][^()]*\)", "", tail))
    tail = re.sub(r"\s{2,}", " ", tail).strip(" ;,")
    return "" if not s else R.PWM_SOURCE_HEAD + ((" — " + tail) if tail else "")


def _plain_cell(s: str):
    m = re.match(r"^\s*([-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?)\s*([A-Za-z]*)\s*$", s)
    return m and (float(m[1].replace(",", ".")), (m[2] or "mm").lower())


def _cell(s: str):
    v = RC._plain(s, "mm")
    return v if v is None or v != v else (v, "mm")


_FACTOR = {"mm": 1.0, "deg": 1.0, "cm": 10.0, "m": 1000.0}
_BLANK = ["", " ", "   ", "\u202f"]
#: name -> (as the program reads it, as the plain pattern reads it, the pieces of such a text in their order)
PLAIN = {
    "the note of the open rotor face": (
        CP._without_end_face_notes,
        lambda s: re.sub(r"\d+ × [-+0-9.eE]+ cm² of (?P<name>.+?) in the wash: rotating disc at .*?flat plate at [-+0-9.eE]+ m/s.*?(?:photographs\.|$)",
                         lambda m: CP._END_FACE_NEUTRAL.format(name=m["name"]), s, flags=re.S),
        [["2 × 4.1 cm² of ", "12 × 1e-3 cm² of "], ["rotor core end face", "x", ""], [" in the wash: rotating disc at "], ["900 rpm with ", "\n"],
         ["flat plate at 17.3 m/s"], [" (Re_D 1e5). ", ""], ["photographs.", "", "\n"], ["", " after; "]]),
    "the point of a carrier study": (
        lambda s: R.pwm_study_point({"source": s}), _plain_point,
        [["I_line", "i_line"], _BLANK, ["750.947", "20 000", "1,097.5"], _BLANK, ["A", "B"], [", winding"], _BLANK, ["134.7", "1,2"], _BLANK, ["°", ""], _BLANK, ["C", "K"],
         ["; magnets", "; magnet"], _BLANK, ["158.8"], _BLANK, ["°", ""], _BLANK, ["C"]]),
    "the source line of a carrier study": (
        R.pwm_source_text, _plain_source,
        [["study (C:\\work\\a.json) 12:30", "study"], [" — "], ["I_line 41.5 A", ""], _BLANK, ["(C:\\b.json)", "(a/b/c)", "(no path)", "(a/b"], _BLANK, ["14:05", "1:05:59", "112:30"],
         ["", " ;", ", y"]]),
    "the first clause of a sentence": (
        lambda s: R.short_cell(s, 10 ** 9),
        lambda s: re.split(r"\s+[—–-]\s+|;\s+|\.\s+", s.strip(), maxsplit=1)[0].strip().rstrip(".") if s.strip() else None,
        [["held by the key", "1.5 mm"], _BLANK, ["—", "-", ";", ".", ""], _BLANK, ["see section 6"], _BLANK, ["–", ";", "."], _BLANK]),
    "a cell that is a measurement": (
        D._looks_numeric,
        lambda s: s.strip() not in ("", "—", "-") and bool(re.match(r"^[\s−+-]*[\d][\d\s.,'’]*(?:[eE][+-]?\d+)?\s*[^\s]{0,12}$", s.strip())),
        [["", "−", "- ", "x"], ["12", "1,234"], [".5", " 000", "'500", ""], ["e5", "E-3", ""], _BLANK, ["W", "N·m", "abcdefghijkl", "abcdefghijklm", ""], _BLANK]),
    "a cell of an uploaded table": (
        _cell, lambda s: (lambda p: p and ((p[0] * _FACTOR[p[1]], "mm") if p[1] in _FACTOR else p[0] * float("nan")))(_plain_cell(s)),
        [_BLANK, ["-", "+", ""], ["7", "120"], [".", ",", ""], ["25", ""], ["e5", "E-2", ""], _BLANK, ["mm", "cm", "deg", "m", "in", ""], _BLANK, ["", "", "\n", "!"]]),
    "the units of an expression": (
        lambda s: CS._NUM_UNIT.sub(r"[\1|\2]", s), lambda s: re.sub(r"(\d+\.?\d*(?:[eE][-+]?\d+)?)\s*(mm|cm|um|deg|rad|in|m)\b", r"[\1|\2]", s),
        [["", "=", "("], ["7", "12"], [".", "", ".5", ".."], ["e5", ""], _BLANK, ["mm", "cm", "um", "deg", "rad", "in", "m"], [" ", "", "x"], ["* ", "+", ""], ["2", "x1", "3 mm"], ["", ")"]]),
}


@pytest.mark.parametrize("name", list(PLAIN))
def test_every_text_is_read_as_by_the_plain_pattern(name):
    ours, plain, pieces = PLAIN[name]
    rnd, found = random.Random(name), set()
    for _ in range(3000):
        s = ""
        for piece in pieces * rnd.choice((1, 1, 1, 2)):
            chance = rnd.random()                             # now and then a piece is missing, doubled or from another place
            s += "" if chance < 0.03 else rnd.choice(rnd.choice(pieces) if chance < 0.06 else piece) + (rnd.choice(piece) if chance > 0.97 else "")
        a, b = ours(s), plain(s)
        assert a == b or (a != a and b != b), (s, a, b)       # nan: a unit nobody knows
        found.add(repr(a) not in ("None", "{}", "False", repr(s)))
    assert found == {True, False} or name.startswith(("the source", "the units", "the first"))


# ── the filter every answer passes ────────────────────────────────────

@pytest.mark.parametrize("unit", ["1 × 1 cm² of x", "1 × 1 cm² of x in the wash: rotating disc at ", "1", "1 of ", "1 × ", " ", "1 × 1 cm² of x in the wash: rotating disc at flat plate at 1 m/s"])
def test_a_long_note_in_an_answer(unit):
    lead = "flat plate at in the wash: rotating disc open axial channels; the air reaches the rotor face at holder open fraction "
    _within(1.0, CP.redact, {"notes": [lead + _long(unit)]})


@pytest.mark.parametrize("name", ["rotor core end face", "magnet end face", "rotor hub outer face"])
@pytest.mark.parametrize("holder", [((1.0, 1.0, None),), ((0.6, 0.4, 0.002), (0.4, 1.0, None))])
def test_the_note_the_solver_writes_is_still_replaced_whole(name, holder):
    note = CM.rotor_end_faces_open(air_speed_mps=17.3, rpm=24000, t_wall_c=90, t_ambient_c=25, area_m2=0.0042, radius_m=0.06, name=name, holder=holder)["note"]
    assert "flat plate at 17.3 m/s" in note
    out = CP.redact({"a": note, "b": ["before; " + note + " after", note + " " + note, "9" * 3000 + " " + note + "x" * 3000]})
    for text in (out["a"], *out["b"]):
        assert "17.3" not in text and "Re_" not in text and name in text
    assert out["b"][0].startswith("before; ") and out["b"][0].endswith(" after") and out["b"][1].count(name) == 2


# ── the report ────────────────────────────────────────────────────────

@pytest.mark.parametrize("unit", [" ", "capacity", "capacity,", ",.", "1", "1,", "(/", "(", "<", "I_line 1", " 1", "winding 1,", ". ", " —"])
def test_a_long_stored_sentence_in_a_report(unit):
    text = "a" + _long(unit) + "b"
    for f, a in ((R.short_cell, text), (R.torque_path_cell, {"torque_path": {"verdict": text}}), (R.torque_path_cell, {"torque_path": {"verdict": "capacity 1 N·m" + text}}),
                 (R.pwm_source_text, "MOTRES — " + text), (R.pwm_study_point, {"source": text}), (R.pwm_study_point, {"source": "I_line 1" + text}),
                 (R.pwm_study_point, {"source": "winding 1" + text}), (R.bearing_note_text, {"bearing_temp_note": text}), (R.em_map_figures, {"label": text}), (D._looks_numeric, "1" + text)):
        _within(1.0, f, a)


def test_the_verdict_of_the_torque_path():
    said = ("no verdict — friction-only capacity on magnet–rotor is 1,097 N·m at 722 N·m applied; this excludes pocket-wall normal forces and parallel iron paths, "
            "so it is not a rotor torque capacity; a load-path capacity assessment is required")
    assert R.torque_path_cell({"torque_path": {"verdict": said}}) == "no verdict (friction alone 1,097 N·m vs 722 applied)"
    assert R.torque_path_cell({"torque_path": {"verdict": said + " " + "x" * 1000}}) == "no verdict"        # not a sentence of the solver: no numbers from it
    assert R.torque_path_cell({"torque_path": {"verdict": "poles held: no — every joint is open"}}) == "poles held: no"


def test_the_markup_of_a_word_paragraph():
    docx = pytest.importorskip("docx")
    doc, rnd = docx.Document(), random.Random(3)
    par = doc.add_paragraph()
    _within(1.0, D._rich, par, "a" + _long("<"))
    assert len(par.text) == N + 1
    for _ in range(300):
        s = "".join(rnd.choice(["<", ">", "<b>", "</b>", '<font color="#ff0000">', "</font>", "x", " ", "5 < 6", "<>", "a>b"]) for _ in range(rnd.randrange(1, 9)))
        par = doc.add_paragraph()
        D._rich(par, s)
        assert par.text == re.sub(r"<[^>]+>", "", s), s
    D._rich(par := doc.add_paragraph(), "<b>Thermal</b> below 6 K, <font color=\"#ff0000\">red</font> and <b>done</b>")
    assert [r.text for r in par.runs if r.bold] == ["Thermal", "done"] and par.text == "Thermal below 6 K, red and done"


def test_a_connection_label_and_the_name_of_a_die(monkeypatch):
    pay = {"geometry": {"num_slots": 12, "num_wires_per_slot": 20}, "winding": {}, "sim": {}}
    monkeypatch.setattr(AD, "_payload", lambda *a: pay)
    for label, paths in (("2S2P", 2), ("star, two coils in series, " + "x" * 100 + " 4 P", 4), ("12P", 12), ("", 1), ("2S", 1)):
        pay["winding"]["connection"] = label
        assert AD._winding_of("d", "c", "x")["n_parallel"] == paths, label
    pay["winding"]["connection"] = _long("1")
    assert _within(1.0, AD._winding_of, "d", "c", "x")["n_parallel"] == 1
    assert RM._resolve_die_diameter("NO SUCH DIE 80 mm") == 80.0 and _within(1.0, RM._resolve_die_diameter, _long("1")) == 40.0


# ── cells of an uploaded file ─────────────────────────────────────────

def test_a_long_cell_is_refused_or_read_whole():
    for unit in ("1", "1 ", "1.", "1e", "a", " "):
        with pytest.raises(ValueError):
            _within(1.0, CS.evaluate, {"x": "1" + _long(unit) + " q"})
        with pytest.raises((ValueError, OverflowError)):
            _within(1.0, CS.evaluate, {"x": "1" + _long(unit)[:480] + " q"})
    with pytest.raises(ValueError, match="too long"):
        CS.evaluate({"x": "1" + " " * 600 + "mm"})
    assert _within(1.0, RC._plain, "1" + _long(" ") + "!", "mm") is None              # wrong at its end is wrong, however far the end is
    assert _within(1.0, RC._plain, "1" + _long(" ") + "cm", "mm") == 10.0 and _within(1.0, RC._plain, " 7,5" + _long(" "), "mm") == 7.5


@pytest.mark.parametrize("cell, value", [
    ("7.1 mm", 7.1), ("7.1mm", 7.1), ("=2 * 3.5 mm + 1 cm", 17.0), ("1. mm", 1.0), ("12e-1 mm", 1.2), ("1.5E2um", 0.15), ("360 deg / 12", 30.0), ("3.141592653589793 rad", 180.0),
    ("1 in", 25.4), ("0.002 m * 2", 4.0), ("(10 mm + 2) / 4", 3.0), ("min(3 mm; 0.2 cm)", 2.0), ("2 mm^2", 4.0), ("100000 um", 100.0)])
def test_cells_with_units_are_read_as_before(cell, value):
    assert CS.evaluate({"x": cell})["x"] == pytest.approx(value, rel=1e-12)
