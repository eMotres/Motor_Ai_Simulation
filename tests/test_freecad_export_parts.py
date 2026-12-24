"""Both FreeCAD bundles carry the same parts of the same section.

The solid bundle (FCStd + STEP, the one the servers send) listed stator, rotor, shaft, magnets and coils: a machine with a
retaining sleeve was exported without it, while the DXF bundle had it (2026-12-24).  The parts are compared by area, with the
CAD kernel replaced by a stand-in (the kernel only extrudes).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from motor_ai_sim import freecad_io as F
from motor_ai_sim.config import get_config


@pytest.fixture()
def fake_kernel(monkeypatch):
    monkeypatch.setattr(F, "_cq", lambda: SimpleNamespace(Compound=SimpleNamespace(makeCompound=lambda parts: list(parts))))
    monkeypatch.setattr(F, "_extrude", lambda poly, length: (float(poly.area), float(length)))


def _area(solid) -> float:
    return sum(a for a, _l in solid) if isinstance(solid, list) else solid[0]


@pytest.mark.parametrize("sleeve", [0.0, 0.4])
def test_the_solids_are_the_parts_of_the_dxf(fake_kernel, sleeve):
    geo = dict(get_config().get("geometry") or {})
    geo.update(sleeve_thickness=sleeve, air_gap=float(geo["air_gap"]) + sleeve)
    want = {}
    for layer, poly in F.part_polygons(geo):
        name = {"magnet": "Magnets", "coil": "Coils"}.get(layer.split("_")[0], layer.capitalize())
        want[name] = want.get(name, 0.0) + float(poly.area)
    got = {name: _area(s) for name, s in F.build_solids(geo).items()}
    assert set(got) == set(want)
    assert ("Sleeve" in got) is (sleeve > 0)
    for name in want:
        assert got[name] == pytest.approx(want[name], rel=1e-12), name
    assert set(got) <= set(F._COLORS)
