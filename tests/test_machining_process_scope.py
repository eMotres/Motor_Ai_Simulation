"""Synthetic guards for process ownership; no private CAD fixture required."""
import copy
import math
import numpy as np

from motor_ai_sim.machining.engine import _plain_verdict
from motor_ai_sim.machining.planner.geometry_scope import (
    annular_process_review, annular_groove_proof, gear_issue_owned, gear_tooth_scope,
    gear_missing_sample_fallback, turning_residual_proof, annotate_pin_grooves)


def _shoulder():
    return {'kind': 'swept_residual', 'diagnosis': 'occluded ledge / undercut',
            'point_mm': [10, 0, 3],
            'bbox_mm': [[9.5, -.5, 2.4], [10.5, .5, 3.025]]}


def _model():
    return {'faces': [{'face': 7, 'type': 'Cylinder', 'radius_mm': 10,
                       'internal': False, 'axis': [0, 0, 1],
                       'axis_origin_mm': [0, 0, 1],
                       'axial_range_mm': [0, 2]}]}


def _mesh():
    return np.array([[[10, 0, 3], [10, .02, 2.95],
                      [10, -.02, 2.95]]]), np.array([7])


def test_occluded_shoulder_review_requires_exact_external_endpoint_and_no_samples():
    issue, model = _shoulder(), _model()
    tri, faces = _mesh()
    empty = np.empty((0, 3))
    assert annular_process_review(issue, model, empty, tri, faces)
    for changed in ({'point_mm': [10, 0, 2.0]},
                    {'point_mm': [7, 0, 3]},
                    {'feature_kind': 'pin_groove'}):
        candidate = dict(issue, **changed)
        assert not annular_process_review(candidate, model, empty, tri, faces)
    internal = copy.deepcopy(model)
    internal['faces'][0]['internal'] = True
    assert not annular_process_review(issue, internal, empty, tri, faces)
    missing_range = copy.deepcopy(model)
    del missing_range['faces'][0]['axial_range_mm']
    assert not annular_process_review(issue, missing_range, empty, tri, faces)
    sampled = np.array([[10, 0, 2.9]])
    assert not annular_process_review(issue, model, sampled, tri, faces)


def test_gear_scope_never_owns_unrelated_bore_or_shoulder_issue():
    scope = {'face_ids': [11, 12], 'radial_band_mm': [5.3, 6.7],
             'axial_band_mm': [2, 8]}
    bore = {'kind': 'sharp_concave_edge', 'severity': 'refuse', 'faces': [90],
            'point_mm': [2, 0, 5]}
    shoulder = {'kind': 'swept_residual', 'severity': 'refuse',
                'bbox_mm': [[-6, -6, .3], [6, 6, 7.9]]}
    points = np.array([[6, 0, 3], [5.8, 0, .4]])
    assert not gear_issue_owned(bore, scope, {'faces': []}, points)
    assert not gear_issue_owned(shoulder, scope, {'faces': []}, points)


def test_periodic_holes_without_tooth_flanks_are_not_gears():
    model = {'faces': [{'face': i, 'type': 'Cylinder'} for i in range(60)],
             'design_features': []}
    assert gear_tooth_scope(model, np.zeros((1, 3, 3)), np.array([1])) is None


def test_plain_verdict_counts_physical_places_and_neutral_gear():
    part = {'issues': [{'severity': 'refuse', 'id': 1, 'place_id': 'slot_1'},
                       {'severity': 'refuse', 'id': 2, 'place_id': 'slot_1'},
                       {'severity': 'refuse', 'id': 3, 'place_id': 'slot_2'}]}
    _plain_verdict(part)
    assert part['verdict'] == 'Cannot be made: 2 places'
    part = {'gear_scope': {'kind': 'gear_teeth'}, 'issues': [], 'regions': []}
    _plain_verdict(part)
    assert part['verdict'] == 'Gear: teeth are cut on a gear machine, not checked here'
    part = {'issues': [{'severity': 'refuse'}, {'severity': 'refuse'}]}
    _plain_verdict(part)
    assert part['verdict'] == 'Cannot be made: 2 places'


def _periodic_faces():
    """Generated array fixture, unrelated to any stored design or STEP."""
    faces, triangles = [], []
    for index in range(48):
        angle = 2 * math.pi * (index + .5) / 48
        radial = np.array([math.cos(angle), math.sin(angle), 0.])
        faces.append({'face': index, 'type': 'BSplineSurface', 'area_mm2': 1.,
                      'center_mm': (10 * radial + [0, 0, 1]).tolist()})
        triangles.append([9.8 * radial, 10.2 * radial, 10 * radial + [0, 0, 2]])
    return {'faces': faces}, np.array(triangles), np.arange(48)


def test_periodic_surface_count_alone_does_not_clear_a_part():
    model, triangles, ids = _periodic_faces()
    scope = gear_tooth_scope(model, triangles, ids)
    assert scope['tooth_count'] == 12
    assert scope['cutting_time_min'] is None
    changed = copy.deepcopy(model)
    changed['faces'][0]['area_mm2'] = 3.
    assert gear_tooth_scope(changed, triangles, ids) is None
    changed = copy.deepcopy(model)
    changed['faces'][0]['center_mm'] = changed['faces'][4]['center_mm']
    assert gear_tooth_scope(changed, triangles, ids) is None
    changed = triangles.copy()
    changed[0, 0] *= 3
    assert gear_tooth_scope(model, changed, ids) is None


def _external_band():
    model = _model()
    model['bbox_mm'] = [[-10, -10, 0], [10, 10, 4]]
    model['faces'][0]['u_span_rad'] = 2 * math.pi
    triangles = []
    for angle in np.linspace(0, 2 * math.pi, 33)[:-1]:
        a = np.array([10 * math.cos(angle), 10 * math.sin(angle), 1.])
        b = np.array([10 * math.cos(angle + math.pi / 16),
                      10 * math.sin(angle + math.pi / 16), 1.])
        triangles.extend([[a, b, a + [0, 0, 2]], [b, b + [0, 0, 2], a + [0, 0, 2]]])
    angles = np.linspace(0, 2 * math.pi, 1200)
    points = np.column_stack((10.2 * np.cos(angles), 10.2 * np.sin(angles),
                              np.linspace(1.05, 2.95, 1200)))
    issue = {'kind': 'swept_residual',
             'diagnosis': 'finite cutter, shank/holder or depth limit',
             'bbox_mm': [[-11, -11, 1], [11, 11, 3]]}
    return issue, model, points, np.array(triangles)


def test_od_blade_requires_full_band_and_holder_clearance():
    issue, model, points, triangles = _external_band()
    proof = turning_residual_proof(issue, model, points, triangles, np.full(len(triangles), 7))
    assert proof and proof['insert_width_mm'] == .6
    # Obstruction near the band edge: three interior slices would miss it.
    obstacle = np.array([[[12, 0, 1.02], [12, .1, 1.08], [12, -.1, 1.08]]])
    blocked = np.concatenate((triangles, obstacle))
    assert turning_residual_proof(issue, model, points, blocked, np.zeros(len(blocked))) is None
    # Large flange outside the blade band still obstructs the holder envelope.
    flange = np.array([[[30, 0, 0], [30, 1, .2], [30, -1, .2]]])
    blocked = np.concatenate((triangles, flange))
    assert turning_residual_proof(issue, model, points, blocked, np.zeros(len(blocked))) is None
    for patch in ({'internal': True}, {'u_span_rad': math.pi}):
        changed = copy.deepcopy(model)
        changed['faces'][0].update(patch)
        assert turning_residual_proof(issue, changed, points, triangles, np.zeros(len(triangles))) is None


def test_pin_groove_needs_both_actual_cylinder_end_caps():
    model = {'faces': [{'face': 1, 'type': 'Cylinder', 'internal': True,
                        'radius_mm': 1.5, 'u_span_rad': math.pi,
                        'axis': [0, 0, 1], 'axis_origin_mm': [4, 0, 0],
                        'axial_range_mm': [0, 5]},
                       {'face': 2, 'type': 'Plane'}, {'face': 3, 'type': 'Plane'}],
             'concave_edges': [{'curve': 'Circle', 'faces': [1, 2], 'point_mm': [4, 0, 0]},
                               {'curve': 'Circle', 'faces': [1, 3], 'point_mm': [4, 0, 5]}]}
    issue = {'id': 1, 'kind': 'swept_residual', 'diagnosis': 'occluded ledge / undercut',
             'bbox_mm': [[2, -2, 0], [6, 2, 5]]}
    rows = [copy.deepcopy(issue)]
    annotate_pin_grooves(rows, model)
    assert rows[0]['closed_ends'] and rows[0]['diameter_mm'] == 3
    changed = copy.deepcopy(model)
    changed['concave_edges'][1]['point_mm'][2] = 2
    rows = [copy.deepcopy(issue)]
    annotate_pin_grooves(rows, changed)
    assert 'closed_ends' not in rows[0]


def test_missing_tooth_samples_need_congruent_measured_periodic_siblings():
    scope = {'tooth_count': 12, 'radial_band_mm': [9.5, 10.5],
             'axial_band_mm': [0, 3]}
    issues, samples = [], []
    for sector in range(12):
        angle = 2 * math.pi * sector / 12
        point = np.array([10 * math.cos(angle), 10 * math.sin(angle), 1.5])
        issue = {'kind': 'swept_residual', 'severity': 'refuse',
                 'diagnosis': 'finite cutter, shank/holder or depth limit',
                 'line_of_sight_setups': ['S1'], 'volume_mm3': 1.0,
                 'point_mm': point.tolist(),
                 'bbox_mm': [point - [.3, .3, 1.5], point + [.3, .3, 1.5]]}
        issue['bbox_mm'] = [row.tolist() for row in issue['bbox_mm']]
        issues.append(issue)
        if sector < 11:
            samples.extend([point.tolist()] * 10)
    samples = np.asarray(samples)
    fallback = lambda rows, cloud: gear_missing_sample_fallback(
        rows, scope, cloud, sample_cap_reached=True)
    assert gear_missing_sample_fallback(issues, scope, samples) == []
    assert fallback(issues, samples) == [issues[11]]

    # A separate defect inside the same radial and axial tooth envelope must
    # survive even though the other sectors establish a periodic tooth family.
    other = copy.deepcopy(issues[11])
    other['volume_mm3'] = 2.0
    assert fallback(issues + [other], samples) == [issues[11]]
    other = copy.deepcopy(issues[11])
    other['diagnosis'] = 'occluded ledge / undercut'
    assert fallback(issues + [other], samples) == [issues[11]]
    other = copy.deepcopy(issues[11])
    other['bbox_mm'][0][2] = .8
    assert fallback(issues + [other], samples) == [issues[11]]
    other = copy.deepcopy(issues[11])
    other['bbox_mm'][1][0] += .5
    assert fallback(issues + [other], samples) == [issues[11]]
    other = copy.deepcopy(issues[11])
    shift = 2 * math.pi * .25 / 12
    center = np.mean(other['bbox_mm'], axis=0)
    rotated = np.array([center[0] * math.cos(shift) - center[1] * math.sin(shift),
                        center[0] * math.sin(shift) + center[1] * math.cos(shift), center[2]])
    other['bbox_mm'] = (np.asarray(other['bbox_mm']) + rotated - center).tolist()
    assert fallback(issues + [other], samples) == [issues[11]]

    # Sparse or out-of-band samples are insufficient periodic proof.
    assert fallback(issues, samples[:50]) == []
    concentrated = [copy.deepcopy(issues[index % 3]) for index in range(26)]
    assert fallback(concentrated + [issues[11]], samples[:30]) == []
    outside = samples.copy()
    outside[:40, 2] = 4.
    assert fallback(issues, outside) == []


def _synthetic_ring(internal=False):
    """Independent revolved STEP-like surface, with two distinct shoulders."""
    floor = 6.
    left, right = (5.8, 4.) if internal else (8., 7.)
    triangles, face_ids = [], []
    for radius, low, high, face in ((left, -1., 0., 2), (floor, 0., 1., 1),
                                    (right, 1., 2., 3)):
        for i in range(72):
            a, b = 2 * math.pi * i / 72, 2 * math.pi * (i + 1) / 72
            p = lambda angle, z: [radius * math.cos(angle), radius * math.sin(angle), z]
            triangles.extend(([p(a, low), p(b, low), p(b, high)],
                              [p(a, low), p(b, high), p(a, high)]))
            face_ids.extend((face, face))
    for z, outer, inner in ((0., max(left, floor), min(left, floor)),
                            (1., max(right, floor), min(right, floor))):
        for i in range(72):
            a, b = 2 * math.pi * i / 72, 2 * math.pi * (i + 1) / 72
            p = lambda radius, angle: [radius * math.cos(angle), radius * math.sin(angle), z]
            triangles.extend(([p(outer, a), p(outer, b), p(inner, b)],
                              [p(outer, a), p(inner, b), p(inner, a)]))
            face_ids.extend((4, 4))
    faces = [{'face': 1, 'type': 'Cylinder', 'radius_mm': floor,
              'internal': internal, 'u_span_rad': 2 * math.pi,
              'axis': [0, 0, 1], 'axis_origin_mm': [0, 0, 0],
              'axial_range_mm': [0, 1]}]
    model = {'faces': faces, 'bbox_mm': [[-8, -8, -1], [8, 8, 2]]}
    radii = np.linspace(floor + (-.05 if internal else .05),
                        floor + (-.01 if internal else .5), 120)
    angles = np.linspace(-math.pi, math.pi, 120, endpoint=False)
    points = np.column_stack((radii * np.cos(angles), radii * np.sin(angles),
                              np.full(120, .5)))
    issue = {'kind': 'swept_residual', 'diagnosis': 'occluded ledge / undercut',
             'bbox_mm': [points.min(axis=0).tolist(), points.max(axis=0).tolist()]}
    return issue, model, points, np.asarray(triangles), np.asarray(face_ids)


def test_full_ring_needs_coaxial_floor_two_shoulders_and_owned_residual():
    issue, model, points, triangles, face_ids = _synthetic_ring()
    proof = annular_groove_proof(issue, model, points, triangles, face_ids)
    assert proof and proof['face_id'] == 1 and proof['depth_mm'] > 1.9
    assert proof['width_mm'] == 1 and not proof['amber']
    for patch in ({'u_span_rad': 2 * math.pi - .02},
                  {'axis': [.01, 0, math.sqrt(1 - .01**2)]},
                  {'axis_origin_mm': [.1, 0, 0]}):
        changed = copy.deepcopy(model)
        changed['faces'][0].update(patch)
        assert annular_groove_proof(issue, changed, points, triangles, face_ids) is None
    assert annular_groove_proof(dict(issue, feature_kind='pin_groove'), model,
                               points, triangles, face_ids) is None
    assert annular_groove_proof(issue, model, points[:20], triangles, face_ids) is None


def test_internal_ring_rejects_closed_bore_and_external_ring_rejects_shell():
    issue, model, points, triangles, face_ids = _synthetic_ring(internal=True)
    proof = annular_groove_proof(issue, model, points, triangles, face_ids)
    assert proof and proof['internal'] and proof['entry_side'] == 'before'
    assert abs(proof['depth_mm'] - .2) < .02
    cap = np.array([[[0, 0, -.5], [5.8, 0, -.5], [0, 5.8, -.5]]])
    blocked = np.concatenate((triangles, cap))
    assert annular_groove_proof(issue, model, points, blocked,
                                np.r_[face_ids, 9]) is None
    issue, model, points, triangles, face_ids = _synthetic_ring()
    shell = np.array([[[7, 0, .45], [7, 0, .55], [7, .1, .5]]])
    blocked = np.concatenate((triangles, shell))
    assert annular_groove_proof(issue, model, points, blocked,
                                np.r_[face_ids, 9]) is None
