"""The words of the PDF report: the markup is the module's own; a name a person typed is printed as it was typed."""
from __future__ import annotations

import pytest

from motor_ai_sim import report as R


def _style():
    from reportlab.lib.styles import getSampleStyleSheet
    return getSampleStyleSheet()["BodyText"]


def _printed(paragraph) -> str:
    assert not [f for f in paragraph.frags if getattr(f, "cbDefn", None)], "something else than text"
    return "".join(f.text for f in paragraph.frags)


@pytest.mark.parametrize("make", [R._para, R._cell_paragraph])
def test_a_name_is_printed_as_it_was_typed(tmp_path, make):
    from PIL import Image
    picture = tmp_path / "part.png"
    Image.new("RGB", (8, 8), "blue").save(picture)
    for typed in ('Shaft <img src="%s" width="9" height="9"/>' % picture.as_posix(), 'Вал <img src="%s"/>' % picture.as_posix(),
                  'Core <onDraw name="part" label="x"/>', "Core <index item='x'/>", "gap < 0.5 mm, wire > 1 mm", "<3 kg", "steel <new>"):
        assert _printed(make(typed, _style())) == typed


@pytest.mark.parametrize("make", [R._para, R._cell_paragraph])
def test_the_markup_of_the_module_stays(make):
    p = make('<b>Loss</b> <font color="#aa0000">P<sub>Fe</sub></font><br/>next', _style())
    assert "".join(f.text for f in p.frags) == "Loss PFenext"
    assert p.frags[0].text == "Loss" and p.frags[0].fontName.endswith("Bold")
