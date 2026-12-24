"""A formula typed into the parameter sheet of the exported FreeCAD file comes back as its value.

The import read cells that hold a plain number only.  A cell of a motor parameter with a formula ("=2 * wire_height + 0.1 mm") was left out
without a word: the answer was "every recognised parameter already has this value" while the user had changed one.  Found 2026-12-24.
"""
from __future__ import annotations

import asyncio
import io
import zipfile
from xml.sax.saxutils import quoteattr

import pytest
from fastapi import HTTPException, UploadFile

from motor_ai_sim import freecad_io as F
from motor_ai_sim.config import get_config
from motor_ai_sim.routes import freecad as R


def _file(**cells) -> bytes:
    rows = "".join("<Cell address=\"B%d\" content=%s alias=%s/>" % (i, quoteattr(c), quoteattr(a)) for i, (a, c) in enumerate(cells.items(), 2))
    xml = ("<Document><ObjectData Count=\"1\"><Object name=\"Parameters\"><Properties Count=\"1\"><Property name=\"cells\"><Cells>%s</Cells>"
           "</Property></Properties></Object></ObjectData></Document>" % rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Document.xml", xml)
    return buf.getvalue()


def _read(**cells):
    unread = []
    return F.read_fcstd_params(_file(**cells), unread), unread


def test_a_formula_is_calculated_from_the_cells_it_names():
    vals, unread = _read(total="=gap + 1 mm", gap="=2 * wire_height + 0.1 mm", wire_height="0.6", least="=min(gap; 0.5 cm)", plain="=7.1 mm", neg="=-wire_height")
    assert vals == pytest.approx(dict(wire_height=0.6, gap=1.3, total=2.3, least=1.3, plain=7.1, neg=-0.6)) and unread == []


@pytest.mark.parametrize("text", ["'about 2 mm", "=B7 * 2", "=other_sheet_name", "=1 / 0", "=a", "=__import__('os')", "", "=" + "1+" * 400 + "1"])
def test_a_cell_that_gives_no_number_is_named(text):
    vals, unread = _read(a=text, uses_a="=a + 1", b="3")
    assert vals == {"b": 3.0} and unread == ["a", "uses_a"]


def test_a_long_chain_of_formulas_ends():
    n = 400
    vals, unread = _read(c0="1", **{"c%d" % i: "=c%d + 1" % (i - 1) for i in range(1, n)})
    assert len(vals) + len(unread) == n and vals["c10"] == 11.0 and unread


@pytest.fixture
def sheet(monkeypatch):
    from motor_ai_sim.routes import geometry as G
    sent = []
    monkeypatch.setattr(G, "update_geometry", lambda m, *a, **k: sent.append(m.model_dump()) or {})
    geo = get_config()["geometry"]

    def send(**cells):
        blob = _file(**cells)
        return asyncio.run(R.import_freecad(file=UploadFile(file=io.BytesIO(blob), filename="x.FCStd"), _admin={}))
    return dict(send=send, sent=sent, geo=geo)


def test_the_import_applies_the_value_of_a_formula(sheet):
    h = float(sheet["geo"]["magnet_height"])
    r = sheet["send"](air_gap=str(sheet["geo"]["air_gap"]), my_height=str(h), magnet_height="=my_height + 0.25 mm", note="'a housing remark")
    assert r["applied"] == {"magnet_height": pytest.approx(h + 0.25)} and r["unchanged"] == ["air_gap"] and r["unknown"] == ["my_height"]
    assert sheet["sent"] == [{"magnet_height": pytest.approx(h + 0.25)}]


def test_the_import_changes_nothing_when_a_parameter_cannot_be_read(sheet):
    with pytest.raises(HTTPException) as e:
        sheet["send"](air_gap="0.9", magnet_height="=C12 + 0.25 mm")
    assert e.value.status_code == 422 and "magnet_height" in e.value.detail and "nothing was changed" in e.value.detail
    assert sheet["sent"] == []


@pytest.mark.parametrize("notches", [True, False, None])
def test_an_untouched_exported_sheet_changes_nothing(monkeypatch, notches):
    """Every row the export writes reads back as a number, the yes/no options included: a file that nobody edited is no error."""
    geo = dict(get_config()["geometry"])
    geo.pop("stator_outer_notches", None)
    if notches is not None:
        geo["stator_outer_notches"] = notches
    monkeypatch.setattr(R, "get_config", lambda: {"geometry": geo})
    blob = F.write_fcstd({}, R._params_rows(geo), "x")
    r = asyncio.run(R.import_freecad(file=UploadFile(file=io.BytesIO(blob), filename="x.FCStd"), _admin={}))
    assert r["applied"] == {} and r["unchanged"]
