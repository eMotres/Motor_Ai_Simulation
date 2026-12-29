"""Server-only checks for exact repeated-cell material ownership."""
import math
import numpy as np
import pytest
from shapely.geometry import Point, Polygon
from shapely.affinity import rotate
from shapely.ops import unary_union

from motor_ai_sim.simulation import geo_mesh
from motor_ai_sim.simulation.sixth_static_2d import SixthStaticRefused


def _two_cells():
    one = np.array([[1.0, 0.1], [1.4, 0.1], [1.0, 0.5]])
    vertices = np.vstack((one, -one))
    triangles = np.array([[0, 1, 2], [3, 4, 5]])
    centre = one.mean(axis=0)
    return vertices, triangles, centre


def _polys(centre, target_radius):
    source = Point(centre).buffer(0.1)
    target = Point(-centre).buffer(target_radius)
    return {"stator": unary_union((source, target)),
            "rotor": unary_union((source, target)),
            "coils": [source, target],
            "magnets": [(source, 1), (target, -1)]}


def _repair(tags_s, tags_r, polys):
    vertices, triangles, _ = _two_cells()
    return geo_mesh._canonicalize_exact_tiled_tags(
        vertices, triangles, np.array(tags_s, dtype=np.int16),
        vertices, triangles, np.array(tags_r, dtype=np.int16),
        polys, 2, 2, np.pi, np.pi)


def test_exact_owner_refuses_small_unproven_blob_asymmetry():
    _, _, centre = _two_cells()
    with pytest.raises(SixthStaticRefused, match="stator.*material regions"):
        _repair([geo_mesh.DOM_STATOR, geo_mesh.DOM_AIR],
                [geo_mesh.DOM_ROTOR, geo_mesh.DOM_AIR],
                _polys(centre, 0.001))


@pytest.mark.parametrize("triangle_scale, accepted", [(1.0, True), (1000.0, False)])
def test_exact_owner_bounds_same_local_fillet_with_shifted_chords(triangle_scale, accepted):
    # A centroid can lie between two inscribed representations of the same
    # circle. The four-station, requested-radius witness admits this case.
    radius = 0.1
    sagitta = radius * (1.0 - math.cos(math.pi / 256.0))
    x = 1.2 + radius - sagitta / 2.0
    one = np.array([[x - triangle_scale * 1e-5, -triangle_scale * 1e-5],
                    [x + triangle_scale * 1e-5, -triangle_scale * 1e-5],
                    [x, triangle_scale * 2e-5]])
    vertices = np.vstack((one, -one))
    triangles = np.array([[0, 1, 2], [3, 4, 5]])
    first = Point(1.2, 0).buffer(radius, resolution=64)
    second = rotate(rotate(first, 180.0, origin=(0, 0)),
                    360.0 / 512.0, origin=(-1.2, 0))
    polys = {"stator": unary_union((first, second)), "rotor": first,
             "coils": [], "magnets": []}
    def repair():
        return geo_mesh._canonicalize_exact_tiled_tags(
            vertices, triangles,
            np.array([geo_mesh.DOM_STATOR, geo_mesh.DOM_AIR], dtype=np.int16),
            vertices, triangles,
            np.array([geo_mesh.DOM_AIR, geo_mesh.DOM_AIR], dtype=np.int16),
            polys, 2, 2, np.pi, np.pi, radius)
    if accepted:
        stator, _ = repair()
        assert stator.tolist() == [geo_mesh.DOM_STATOR] * 2
    else:
        with pytest.raises(SixthStaticRefused, match="changed triangle area"):
            repair()


def test_exact_owner_refuses_tiny_notch_at_same_circle_edge():
    radius = 0.1
    x = 1.2 + radius - 1e-5
    one = np.array([[x - 1e-6, -1e-6], [x + 1e-6, -1e-6],
                    [x, 2e-6]])
    vertices = np.vstack((one, -one))
    triangles = np.array([[0, 1, 2], [3, 4, 5]])
    first = Point(1.2, 0).buffer(radius, resolution=64)
    notch = Polygon([(-1.301, -0.0001), (-1.301, 0.0001),
                     (-1.2999, 0.0)])
    second = rotate(first, 180.0, origin=(0, 0)).difference(notch)
    polys = {"stator": unary_union((first, second)), "rotor": first,
             "coils": [], "magnets": []}
    with pytest.raises(SixthStaticRefused, match="stator.*material regions"):
        geo_mesh._canonicalize_exact_tiled_tags(
            vertices, triangles,
            np.array([geo_mesh.DOM_STATOR, geo_mesh.DOM_AIR], dtype=np.int16),
            vertices, triangles,
            np.array([geo_mesh.DOM_AIR, geo_mesh.DOM_AIR], dtype=np.int16),
            polys, 2, 2, np.pi, np.pi, radius)


def test_exact_owner_refuses_unproven_coil_and_magnet_boundaries():
    _, _, centre = _two_cells()
    with pytest.raises(SixthStaticRefused, match="stator.*material regions"):
        _repair([geo_mesh.DOM_COIL_BASE, geo_mesh.DOM_AIR],
                [geo_mesh.DOM_MAG_BASE, geo_mesh.DOM_AIR],
                _polys(centre, 0.001))


def test_exact_owner_refuses_interior_material_asymmetry():
    _, _, centre = _two_cells()
    polys = _polys(centre, 0.001)
    polys["stator"] = Point(centre).buffer(0.1)
    with pytest.raises(SixthStaticRefused, match="stator.*material regions"):
        _repair([geo_mesh.DOM_STATOR, geo_mesh.DOM_AIR],
                [geo_mesh.DOM_ROTOR, geo_mesh.DOM_ROTOR], polys)


def test_exact_owner_refuses_nonidentical_triangle_image():
    vertices, triangles, centre = _two_cells()
    vertices[4, 0] += 0.01
    tags = np.array([geo_mesh.DOM_AIR, geo_mesh.DOM_AIR], dtype=np.int16)
    with pytest.raises(SixthStaticRefused, match="triangle"):
        geo_mesh._canonicalize_exact_tiled_tags(
            vertices, triangles, tags, vertices, triangles, tags,
            _polys(centre, 0.001), 2, 2, np.pi, np.pi)


def test_ordinary_ownership_scope_defaults_off():
    assert geo_mesh._EXACT_LABEL_OWNERSHIP.get() is False


def test_exact_refuses_unavailable_tile_before_cdt(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("CDT ran before structural refusal")
    monkeypatch.setattr(geo_mesh, "_SB_GEO_TILE", False)
    monkeypatch.setattr(geo_mesh, "_mesh_stator_sector", forbidden)
    monkeypatch.setattr(geo_mesh, "_mesh_rotor_sector", forbidden)
    token = geo_mesh._EXACT_LABEL_OWNERSHIP.set(True)
    try:
        with pytest.raises(SixthStaticRefused, match="valid cell tile before meshing"):
            geo_mesh.geo_mesh_halves(
                {"num_slots": 24, "num_poles": 20,
                 "stator_inner_radius": 1.0, "rotor_outer_radius": 0.9},
                {"stator": Point(0, 0).buffer(2.0),
                 "rotor": Point(0, 0).buffer(0.9), "coils": []},
                n_sectors=4)
    finally:
        geo_mesh._EXACT_LABEL_OWNERSHIP.reset(token)
