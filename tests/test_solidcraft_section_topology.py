"""Invented material interfaces, with no external CAD process."""
import pytest
from shapely.geometry import Polygon, box

from motor_ai_sim.cad.solidcraft_section_topology import conform, shaft_from_bore, check_sleeve_contact


def regions(left, right):
    return {"stator": left, "rotor": right, "shaft": box(4, 0, 5, 1),
            "sleeve": None, "magnets": [], "coils": [],
            "in_band": box(6, 0, 7, 1), "out_band": box(8, 0, 9, 1)}


def test_common_interface_inserts_the_same_subdivision_on_both_sides():
    left = box(0, 0, 1, 1)
    right = Polygon([(1, 0), (2, 0), (2, 1), (1, 1), (1, .4)])
    result = conform(regions(left, right), 10)
    a = {tuple(p) for p in result["stator"].exterior.coords if p[0] == 1}
    b = {tuple(p) for p in result["rotor"].exterior.coords if p[0] == 1}
    assert a == b
    assert result["stator"].area == pytest.approx(1)
    assert result["rotor"].area == pytest.approx(1)


def test_material_overlap_is_a_refusal():
    with pytest.raises(ValueError, match="overlap"):
        conform(regions(box(0, 0, 1.1, 1), box(1, 0, 2, 1)), 10)


def test_nominal_shaft_uses_the_model_bore_vertices():
    bore = Polygon([(1, 0), (0, 1), (-1, 0), (0, -1)])
    rotor = box(-2, -2, 2, 2).difference(bore)
    shaft = shaft_from_bore(rotor, None, 1, 1e-8)
    assert set(shaft.exterior.coords) == set(bore.exterior.coords)
    assert rotor.intersection(shaft).area == 0
    with pytest.raises(ValueError, match="nominal"):
        shaft_from_bore(rotor, None, 2, 1e-8)


def test_sleeve_must_share_the_actual_rotor_contact_chords():
    from shapely.geometry import Point
    rotor = Point(0, 0).buffer(1, resolution=8)
    outer = Point(0, 0).buffer(2, resolution=8)
    check_sleeve_contact(rotor, outer.difference(rotor), 1, 1e-8)
    mismatch = outer.difference(Point(0, 0).buffer(1, resolution=16))
    with pytest.raises(ValueError, match="contact borders"):
        check_sleeve_contact(rotor, mismatch, 1, 1e-8)
