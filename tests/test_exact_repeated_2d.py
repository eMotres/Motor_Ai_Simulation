"""Small policy tests for the isolated repeated-cell projection and PM source."""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from motor_ai_sim.simulation.exact_repeated_2d import (
    audit_reduced_covariance, canonical_pm_vectors, prepare_projection,
)
from motor_ai_sim.simulation.p2_projection import SlipProjection
from motor_ai_sim.simulation.sixth_static_2d import SixthStaticRefused


def _projection(sign):
    # Two cut chains share vertex 0. The native pairs omit the first P2 edge.
    facets = np.array([[0, 1, 0, 3], [1, 2, 3, 4]], dtype=int)
    return SlipProjection(
        n_dof=9, facets=facets, vdof=np.arange(5),
        fdof=np.arange(5, 9), rring=np.array([], dtype=int),
        sring=np.array([], dtype=int), nsn=0, n_ring=0,
        full_ring=False, bc_sign=sign,
        Mn=np.array([1, 2]), Sn=np.array([3, 4]),
        dirichlet_dofs=np.array([], dtype=int),
    )


def _cut_mesh():
    points = np.array([[0.0, 1.0, 2.0, -1.0, -2.0],
                       [0.0, 0.0, 0.0, 0.0, 0.0]])
    facets = np.array([[0, 1, 0, 3], [1, 2, 3, 4]], dtype=int)
    return {"mesh_points": points, "mesh_facets": facets,
            "boundary_facet_mask": np.ones(4, dtype=bool), "n_sectors": 2}


@pytest.mark.parametrize("sign", [-1, 1])
def test_first_p2_cut_edge_is_paired_for_both_signs(sign):
    ordinary = _projection(sign)
    ordinary_edges = tuple(ordinary._cut_e)
    experimental = _projection(sign)
    prepare_projection(experimental, centre_vertex=0,
                       master_cut_vertices=[1, 2], slave_cut_vertices=[3, 4],
                       **_cut_mesh())
    assert tuple(ordinary._cut_e) == ordinary_edges
    assert (7, 5, float(sign)) in experimental._cut_e
    pro, outer = experimental.build(0)
    assert np.array_equal(pro.getrow(7).toarray(),
                          sign * pro.getrow(5).toarray())
    if sign < 0:
        assert pro.getrow(0).indices[0] in outer
    else:
        assert pro.getrow(0).indices[0] not in outer


def test_missing_first_midpoint_refuses():
    projection = _projection(-1)
    projection._emap.pop((0, 3))
    with pytest.raises(SixthStaticRefused, match="cut P2 edge"):
        prepare_projection(projection, centre_vertex=0,
                           master_cut_vertices=[1, 2], slave_cut_vertices=[3, 4],
                           **_cut_mesh())


def test_missing_boundary_cut_vertex_refuses():
    geometry = _cut_mesh()
    with pytest.raises(SixthStaticRefused, match="omits boundary vertices"):
        prepare_projection(_projection(1), centre_vertex=0,
                           master_cut_vertices=[1], slave_cut_vertices=[3],
                           **geometry)


def _magnet(cx, cy, polarity=1):
    return (SimpleNamespace(is_empty=False, area=2.0,
                            centroid=SimpleNamespace(x=cx, y=cy)), polarity)


@pytest.mark.parametrize("first_sign", [-1, 1])
def test_pm_vectors_use_canonical_copy_not_each_polygon_centroid(first_sign):
    # The second CAD centroid is slightly offset within the accepted CAD
    # tolerance; its direction must still be a rotation of the first pole.
    vectors = canonical_pm_vectors({"magnets": [
        _magnet(10.0, 0.0, first_sign),
        _magnet(0.001, 10.0, -first_sign),
        _magnet(-10.0, 0.0, first_sign),
        _magnet(0.0, -10.0, -first_sign),
    ]})
    assert vectors[0] == pytest.approx((0.0, float(first_sign)))
    assert vectors[1] == pytest.approx((float(first_sign), 0.0), abs=1e-14)
    assert math.hypot(*vectors[1]) == pytest.approx(1.0)


def test_nonuniform_pm_area_refuses():
    second = _magnet(0.0, 10.0, -1)
    second[0].area = 2.1
    with pytest.raises(SixthStaticRefused, match="areas differ"):
        canonical_pm_vectors({"magnets": [
            _magnet(10.0, 0.0), second,
            _magnet(-10.0, 0.0), _magnet(0.0, -10.0, -1),
        ]})


def test_segmented_pm_vectors_keep_two_insulated_pieces_per_pole():
    magnets = []
    for i in range(4):
        angle = math.pi * i / 2.0
        c, s = math.cos(angle), math.sin(angle)
        for x, y in ((10.0, -0.5), (10.0, 0.5)):
            magnets.append(_magnet(c * x - s * y, s * x + c * y,
                                   -1 if i % 2 else 1))
    vectors = canonical_pm_vectors({"magnets": magnets}, num_poles=4)
    assert len(vectors) == 8
    assert all(math.hypot(*v) == pytest.approx(1.0) for v in vectors)
    assert vectors[2] == pytest.approx((vectors[0][1], -vectors[0][0]))


def test_public_cad_tangential_pieces_have_signed_rotated_pole_copies(monkeypatch):
    from shapely.affinity import rotate
    from motor_ai_sim import cadquery_geometry as cad
    from motor_ai_sim.cadquery_geometry import CadQueryMotor
    from motor_ai_sim.simulation.exact_repeated_2d import exact_segmented_motor

    from test_physics_regression import GEO_30MM

    geo = dict(GEO_30MM, magnet_lamination_tan=1.5)
    cache_before = tuple(cad._POLY_CACHE)
    private_cls = exact_segmented_motor(CadQueryMotor)
    native_split = private_cls._laminate_magnets
    split_output = []

    def capture_split(parents, seg_mm, num_poles):
        pieces = native_split(parents, seg_mm, num_poles)
        split_output.append(pieces)
        return pieces

    monkeypatch.setattr(private_cls, "_laminate_magnets",
                        staticmethod(capture_split))
    motor = private_cls()
    motor.set_parameters(geo)
    n = motor._polygon_circle_count()
    assert n >= 256 and n % (motor.parameters["num_slots"] // 2) == 0
    assert n % motor.parameters["num_poles"] == 0
    magnets = motor.get_2d_polygons(rotor_angle_deg=0.0)["magnets"]
    assert tuple(cad._POLY_CACHE) == cache_before
    assert len(magnets) > 14
    per_pole = len(magnets) // 14
    for i in range(14):
        assert all(magnets[i * per_pole + j][1] == (-1 if i % 2 == 0 else 1)
                   for j in range(per_pole))

    # Capture the actual splitter output from this public build. The native
    # builder welds all rotor domains afterward, which can move vertices.
    assert len(split_output) == 1
    exact = split_output[0]
    assert len(exact) == len(magnets)
    exact_per_pole = len(exact) // 14
    for i in range(14):
        assert all(exact[i * exact_per_pole + j][1] == (-1 if i % 2 == 0 else 1)
                   for j in range(exact_per_pole))
        for j in range(exact_per_pole):
            reference = rotate(exact[j][0], 360.0 * i / 14,
                               origin=(0, 0))
            assert exact[i * exact_per_pole + j][0].symmetric_difference(reference).area < 1e-10
    # The directions come from the exact pieces.  After the weld of this small
    # machine the pieces differ by more than the guard's 0.1 % of area; the
    # guard then refuses and the full calculation is used, which is intended.
    assert len(canonical_pm_vectors({"magnets": exact}, num_poles=14)) == len(exact)
    with pytest.raises(SixthStaticRefused, match="piece areas differ"):
        canonical_pm_vectors({"magnets": magnets}, num_poles=14)


def test_private_circle_grid_preserves_native_default_and_all_public_periods():
    from motor_ai_sim.cadquery_geometry import (CadQueryMotor, _circle_points,
                                               _magnet_top_arc_global)
    from motor_ai_sim.simulation.exact_repeated_2d import exact_segmented_motor

    assert CadQueryMotor._polygon_circle_count(None) == 256
    assert _circle_points(12.0) == _circle_points(12.0, 256)
    cls = exact_segmented_motor(CadQueryMotor)
    for slots, poles in ((12, 14), (24, 20), (24, 28)):
        motor = cls.__new__(cls)
        motor.parameters = {"num_slots": slots, "num_poles": poles}
        count = motor._polygon_circle_count()
        assert count >= 256
        assert count % (slots // 2) == count % poles == 0
        assert 2.0 * math.pi / count <= 2.0 * math.pi / 256
        ring = set(_circle_points(12.0, count))
        top = _magnet_top_arc_global(12.0, 0.2, 0.0, n_circle=count)
        assert top and all(point in ring for point in top)

    motor = cls.__new__(cls)
    motor.parameters = {"num_seg": 2, "num_slots_per_segment": 6,
                        "num_poles_per_segment": 7}
    count = motor._polygon_circle_count()
    assert count >= 256 and count % 6 == count % 14 == 0
    motor.parameters.update(num_slots=24, num_poles=20)
    count = motor._polygon_circle_count()
    assert count >= 256 and count % 12 == count % 20 == 0


def test_private_circle_grid_refuses_extended_pocket_before_cad():
    from motor_ai_sim.simulation.exact_repeated_2d import exact_segmented_motor

    class NativeStub:
        parameters = {"rotor_hole": 1.0}

        def _get_2d_polygons_built(self, angle):
            raise AssertionError("CAD ran before the unsupported-pocket refusal")

    motor = exact_segmented_motor(NativeStub)()
    with pytest.raises(SixthStaticRefused, match="extended rotor pockets"):
        motor.get_2d_polygons()


def test_private_segmenter_refuses_nonrotated_parent_before_native_split():
    from shapely.affinity import rotate, translate
    from shapely.geometry import box
    from motor_ai_sim.cadquery_geometry import CadQueryMotor
    from motor_ai_sim.simulation.exact_repeated_2d import exact_segmented_motor

    first = box(9.0, -1.0, 11.0, 1.0)
    parents = [(first, 1),
               (translate(rotate(first, 90, origin=(0, 0)), xoff=0.01), -1),
               (rotate(first, 180, origin=(0, 0)), 1),
               (rotate(first, 270, origin=(0, 0)), -1)]
    with pytest.raises(SixthStaticRefused, match="parent poles are not exact rotations"):
        exact_segmented_motor(CadQueryMotor)._laminate_magnets(parents, 0.5, 4)


def test_nonfinite_other_pole_centroid_refuses():
    with pytest.raises(SixthStaticRefused, match="nonfinite geometry"):
        canonical_pm_vectors({"magnets": [
            _magnet(10.0, 0.0), _magnet(float("nan"), 10.0, -1),
            _magnet(-10.0, 0.0), _magnet(0.0, -10.0, -1),
        ]})


def test_reduced_covariance_accepts_duplicate_cut_alias():
    from scipy import sparse

    # Full DOFs 0 and 1 are distinct cut aliases of one reduced DOF.
    # A geometric image can map both raw rows to 0 while remaining a
    # bijection in the constrained space.
    projection = sparse.csr_matrix([[1, 0], [1, 0], [0, 1]], dtype=float)
    maps = [
        (np.array([0, 1]), [(np.array([0, 0]), np.ones(2))] * 5),
        (np.array([2]), [(np.array([0]), np.ones(1))] * 5),
    ]
    result = audit_reduced_covariance(
        frame=8, sixth=1, maps=maps, sign=1,
        source_projection=projection, source_free=np.array([0, 1]),
        projection=projection, free=np.array([0, 1]),
        matrix=sparse.eye(3, format="csr"),
        rhs_reference=np.array([1.0, 1.0, 2.0]),
        rhs_current=np.array([1.0, 1.0, 2.0]),
        pm_reference=np.zeros(3), pm_current=np.zeros(3),
    )
    assert result["signed_permutation"]
    assert result["max_constraint_defect"] == 0.0
    assert result["operator_constant_reduced"] == 0.0


def test_nonfinite_reduced_covariance_refuses():
    from scipy import sparse

    projection = sparse.eye(2, format="csr")
    maps = [
        (np.array([0]), [(np.array([0]), np.ones(1))] * 5),
        (np.array([1]), [(np.array([0]), np.ones(1))] * 5),
    ]
    with pytest.raises(SixthStaticRefused, match="covariance"):
        audit_reduced_covariance(
            frame=8, sixth=1, maps=maps, sign=1,
            source_projection=projection, source_free=np.array([0, 1]),
            projection=projection, free=np.array([0, 1]),
            matrix=sparse.csr_matrix([[float("nan"), 0.0], [0.0, 1.0]]),
            rhs_reference=np.zeros(2), rhs_current=np.zeros(2),
            pm_reference=np.zeros(2), pm_current=np.zeros(2),
        )
