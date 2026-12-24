"""The exported .FCStd as FreeCAD 1.1.3 reads it.

Opened in FreeCAD 1.1.3 on 2026-12-24 the export showed nothing: the Parameters sheet had no cell and every solid was hidden.
The reader's three conditions are pinned here on the XML (no FreeCAD in the test image):

* ``<Cells xlink="1">`` must be followed by an ``<XLinks>`` element, else the whole ``cells`` property is dropped;
* GuiDocument.xml must hold a ``<Camera>`` after the view providers, else the whole file is dropped;
* an object without a stored ``Visibility`` opens hidden.
"""
from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from types import SimpleNamespace

from motor_ai_sim import freecad_io as F

ROWS = [("motor_length", 35.0, "mm", "stack length"), ("magnet_fill_up", 0.45, "", "=1+1 is a note, not a formula"),
        ("wire_omit", 16777216.0, "", "")]


class _Shape:
    def exportBrep(self, buf):
        buf.write(b"brep")

    def BoundingBox(self):
        return SimpleNamespace(xmin=-75.0, ymin=-75.0, zmin=0.0, xmax=75.0, ymax=75.0, zmax=35.0)


def _file():
    blob = F.write_fcstd({"Stator": _Shape(), "Magnets": _Shape()}, ROWS, "a <b> & c")
    z = zipfile.ZipFile(io.BytesIO(blob))
    return blob, ET.fromstring(z.read("Document.xml")), ET.fromstring(z.read("GuiDocument.xml")), z.namelist()


def _visible(props) -> bool:
    p = [x for x in props if x.get("name") == "Visibility"]
    return len(p) == 1 and p[0].find("Bool").get("value") == "true"


def test_the_parameter_sheet_is_readable():
    blob, doc, _gui, names = _file()
    assert names[0] == "Document.xml"
    cells = doc.find(".//Cells")
    assert cells.get("xlink") in (None, "0") or cells.find("XLinks") is not None
    got = cells.findall("Cell")
    assert int(cells.get("Count")) == len(got) == 4 * (len(ROWS) + 1)
    # text cells carry FreeCAD's apostrophe: a description is never evaluated
    for c in got:
        if not c.get("alias"):
            assert c.get("content") == "" or c.get("content").startswith("'"), c.attrib
    assert F.read_fcstd_params(blob) == {n: v for n, v, _u, _d in ROWS}


def test_every_solid_opens_visible_and_framed():
    _blob, doc, gui, _names = _file()
    for obj in doc.find("ObjectData"):
        if obj.get("name") != "Parameters":
            props = obj.find("Properties")
            assert int(props.get("Count")) == len(list(props))
            assert _visible(props), obj.get("name")
    vps = gui.find("ViewProviderData")
    assert int(vps.get("Count")) == len(list(vps)) == 2
    for vp in vps:
        props = vp.find("Properties")
        assert int(props.get("Count")) == len(list(props))
        assert _visible(props), vp.get("name")
    tags = [e.tag for e in gui]
    assert tags[-1] == "Camera" and tags.index("Camera") > tags.index("ViewProviderData")
    cam = gui.find("Camera").get("settings")
    assert cam.startswith("#Inventor V2.1 ascii\n") and "OrthographicCamera {" in cam
    height = float(cam.split("height ")[1].split()[0])
    assert 150.0 < height < 400.0                      # the 150 mm machine fills the first view
