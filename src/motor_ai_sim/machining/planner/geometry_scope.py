"""Conservative process ownership derived from the imported STEP geometry."""
import math
import re
import numpy as np


def gear_tooth_scope(model, triangles, face_ids):
    """Recognise four congruent swept flanks in every angular tooth sector.

    A name, a residual kind, or a high face count alone is insufficient.  The
    periodic spline surfaces must have matching radius, area, and axial centre.
    This intentionally leaves unfamiliar gear representations for review.
    """
    flanks = [f for f in model['faces'] if f['type'] == 'BSplineSurface']
    method = 'periodic_BSpline_tooth_faces'
    if len(flanks) < 48 or len(flanks) % 4:
        flanks = []
    count = len(flanks) // 4
    if not flanks:
        # Source intent alone is insufficient: require its count to appear as
        # congruent radial STEP flank planes in every angular sector.
        patterns = [f for f in model.get('design_features', [])
                    if f.get('type') == 'gear_tooth_pattern'
                    and f.get('count') == f.get('tool_count')
                    and re.search(r'\b(?:tooth|teeth)\b',
                                  str(f.get('pattern_name', '')) + ' ' + str(f.get('combine_name', '')), re.I)]
        for pattern in patterns:
            try:
                candidate_count = int(pattern['count'])
                axis = np.asarray(pattern['axis'], float)
                origin = np.asarray(pattern['origin'], float)
                if candidate_count < 6 or axis.shape != (3,) or origin.shape != (3,) or abs(axis[2]) < .995 or np.linalg.norm(origin[:2]) > .05:
                    continue
                planes = [f for f in model['faces'] if f['type'] == 'Plane'
                          and abs(float((f.get('normal') or [0, 0, 1])[2])) < .1
                          and f.get('center_mm')]
                buckets = {}
                for face in planes:
                    radius = math.hypot(*(np.asarray(face['center_mm'][:2]) - origin[:2]))
                    buckets.setdefault(round(radius * 5), []).append(face)
                for group in sorted(buckets.values(), key=len, reverse=True):
                    if len(group) < candidate_count or len(group) % candidate_count:
                        continue
                    flanks = group
                    count = candidate_count
                    method = 'source_linked_periodic_planar_tooth_faces'
                    break
                if flanks:
                    break
            except (TypeError, KeyError, ValueError):
                continue
        if not flanks:
            return None
    bins = [[] for _ in range(count)]
    for face in flanks:
        center = np.asarray(face.get('center_mm'), float)
        if center.shape != (3,) or not np.isfinite(center).all():
            return None
        angle = math.atan2(center[1], center[0]) % (2 * math.pi)
        bins[min(count - 1, int(angle * count / (2 * math.pi)))].append(face)
    multiplicity=len(flanks)//count
    if multiplicity < 1 or multiplicity > 4 or any(len(group) != multiplicity for group in bins):
        return None
    signatures = []
    for group in bins:
        signatures.append(sorted((math.hypot(*f['center_mm'][:2]),
                                  float(f['area_mm2']), float(f['center_mm'][2])) for f in group))
    reference = np.median(np.asarray(signatures), axis=0)
    for signature in signatures:
        for observed, target in zip(signature, reference):
            if (abs(observed[0] - target[0]) > max(.08, .01 * target[0]) or
                abs(observed[1] - target[1]) > max(.08, .03 * target[1]) or
                abs(observed[2] - target[2]) > .12):
                return None
    ids = {int(f['face']) for f in flanks}
    mask = np.isin(face_ids, list(ids))
    if not mask.any():
        return None
    vertices = triangles[mask].reshape(-1, 3)
    radii = np.linalg.norm(vertices[:, :2], axis=1)
    low, high = float(np.min(radii)), float(np.max(radii))
    zlow, zhigh = float(np.min(vertices[:, 2])), float(np.max(vertices[:, 2]))
    if high - low > max(3., .15 * high) or zhigh - zlow < .5:
        return None
    return {'kind': 'gear_teeth', 'tooth_count': count,
            'method': method, 'scope': 'without_teeth',
            'cutting_time_min': None, 'face_ids': sorted(ids),
            'radial_band_mm': [low, high], 'axial_band_mm': [zlow, zhigh]}


def gear_issue_owned(issue, scope, model, residual_points=None):
    """Only tooth flank/root evidence in the measured band changes process."""
    if issue.get('severity') not in ('refuse', 'check'):
        return False
    lo, hi = scope['radial_band_mm']
    zlo, zhi = scope['axial_band_mm']
    faces = set(issue.get('faces') or [])
    if issue.get('kind') == 'sharp_concave_edge':
        if not faces.intersection(scope['face_ids']):
            return False
        axis = np.asarray(issue.get('axis'), float)
        point = np.asarray(issue.get('point_mm'), float)
        length = float(issue.get('length_mm') or 0.)
        if axis.shape != (3,) or point.shape != (3,) or abs(axis[2]) < .995:
            return False
        if not zlo - .15 <= point[2] - length / 2 <= zhi + .15:
            return False
        if not zlo - .15 <= point[2] + length / 2 <= zhi + .15:
            return False
        return lo - .6 <= np.linalg.norm(point[:2]) <= hi + .6
    if issue.get('kind') != 'swept_residual' or residual_points is None:
        return False
    bbox = np.asarray(issue.get('bbox_mm'), float)
    if bbox.shape != (2, 3):
        return False
    mask = np.all((residual_points >= bbox[0] - .001) &
                  (residual_points <= bbox[1] + .001), axis=1)
    points = residual_points[mask]
    if not len(points):
        return False
    radii = np.linalg.norm(points[:, :2], axis=1)
    if np.min(radii) < lo - .6 or np.max(radii) > hi + .6:
        return False
    tooth_height = zhi - zlo
    if float(bbox[1, 2] - bbox[0, 2]) < .7 * tooth_height:
        return False
    return bool(np.min(points[:, 2]) >= zlo - .12 and np.max(points[:, 2]) <= zhi + .12)


def gear_missing_sample_fallback(issues, scope, residual_points, *, sample_cap_reached=False):
    """Recover capped samples only from measured, congruent periodic siblings."""
    if not sample_cap_reached:
        return []
    count = scope['tooth_count']
    lo, hi = scope['radial_band_mm']
    zlo, zhi = scope['axial_band_mm']
    candidates = []
    for issue in issues:
        if issue.get('kind') != 'swept_residual' or issue.get('severity') not in ('refuse', 'check'):
            continue
        bbox = np.asarray(issue.get('bbox_mm'), float)
        if bbox.shape != (2, 3) or not issue.get('line_of_sight_setups'):
            continue
        if bbox[1, 2] - bbox[0, 2] < .7 * (zhi - zlo):
            continue
        if bbox[0, 2] < zlo - .12 or bbox[1, 2] > zhi + .12:
            continue
        point = np.asarray(issue['point_mm'], float)
        radius = float(np.linalg.norm(point[:2]))
        pitch = 2 * math.pi * radius / count
        if not lo - .6 <= radius <= hi + .6 or max(bbox[1, :2] - bbox[0, :2]) > .9 * pitch:
            continue
        centre = bbox.mean(axis=0)
        if not np.isfinite(centre).all() or np.linalg.norm(centre[:2]) <= 0:
            continue
        angle = math.atan2(centre[1], centre[0]) % (2 * math.pi)
        candidates.append((issue, angle))
    def congruent(a, b):
        if a.get('diagnosis') != b.get('diagnosis'):
            return False
        av, bv = a.get('volume_mm3'), b.get('volume_mm3')
        if av is None or bv is None or not all(math.isfinite(float(v)) and float(v) > 0 for v in (av, bv)):
            return False
        if abs(float(av) - float(bv)) > max(.1, .12 * max(float(av), float(bv))):
            return False
        ab, bb = np.asarray(a['bbox_mm'], float), np.asarray(b['bbox_mm'], float)
        # A rotated rectangular residual may swap X and Y extents. Axial
        # extent, radial location and volume must still agree individually.
        asize, bsize = ab[1] - ab[0], bb[1] - bb[0]
        if (abs(asize[2] - bsize[2]) > .12 or
                np.max(np.abs(np.sort(asize[:2]) - np.sort(bsize[:2]))) > .2):
            return False
        ac, bc = ab.mean(axis=0), bb.mean(axis=0)
        if abs(ac[2] - bc[2]) > .12 or abs(np.linalg.norm(ac[:2]) - np.linalg.norm(bc[:2])) > .2:
            return False
        # Compare periodic phase from the measured bbox centre, not the
        # arbitrary first residual witness selected as issue.point_mm.
        phase = lambda c: (math.atan2(c[1], c[0]) % (2 * math.pi)) * count / (2 * math.pi) % 1
        delta = abs(phase(ac) - phase(bc))
        return min(delta, 1 - delta) <= .16
    measured = []
    for issue, angle in candidates:
        bbox = np.asarray(issue['bbox_mm'], float)
        points = residual_points[np.all((residual_points >= bbox[0] - .001) &
                                        (residual_points <= bbox[1] + .001), axis=1)]
        if len(points) < 10:
            continue
        radii = np.linalg.norm(points[:, :2], axis=1)
        if (radii.min() < lo - .6 or radii.max() > hi + .6 or
                points[:, 2].min() < zlo - .12 or points[:, 2].max() > zhi + .12):
            continue
        measured.append((issue, angle))
    # First establish a sampled periodic family, then match each missing
    # member to that family. A count of nearby but unlike defects is unsafe.
    if not measured:
        return []
    harmonic = sum(complex(math.cos(count * angle), math.sin(count * angle))
                   for _, angle in measured) / len(measured)
    if abs(harmonic) < .9:
        return []  # No coherent sector phase in measured geometry.
    phase = math.atan2(harmonic.imag, harmonic.real) / (2 * math.pi)
    def sector(angle):
        return round(count * angle / (2 * math.pi) - phase) % count
    measured = [(issue, sector(angle)) for issue, angle in measured]
    if len({index for _, index in measured}) < math.ceil(.65 * count):
        return []
    missing = []
    for issue, angle in candidates:
        index = sector(angle)
        bbox = np.asarray(issue['bbox_mm'], float)
        present = np.any(np.all((residual_points >= bbox[0] - .001) &
                                (residual_points <= bbox[1] + .001), axis=1))
        siblings = {other_sector for other, other_sector in measured
                    if other_sector != index and congruent(issue, other)}
        if not present and len(siblings) >= 3:
            missing.append(issue)
    return missing


def annotate_planar_recesses(issues, model):
    """Use shared planar STEP faces to count corners of one physical recess."""
    face_types = {int(f['face']): f['type'] for f in model['faces']}
    # Accessible/inventory-only rims must not join separate blocked recesses.
    candidates = [i for i in issues if i.get('kind') == 'sharp_concave_edge'
                  and i.get('severity') not in ('note', 'info')
                  and i.get('faces') and all(face_types.get(int(f)) == 'Plane' for f in i['faces'])]
    unseen = {id(i): i for i in candidates}
    components = []
    while unseen:
        _, seed = unseen.popitem()
        component = [seed]
        members = set(seed['faces'])
        changed = True
        while changed:
            changed = False
            for key, issue in list(unseen.items()):
                if members.intersection(issue['faces']):
                    component.append(issue)
                    members.update(issue['faces'])
                    del unseen[key]
                    changed = True
        components.append(component)
    by_shape = {}
    for component in components:
        lengths = tuple(sorted(round(float(i.get('length_mm') or 0), 2) for i in component))
        if len(component) in (2, 4):
            by_shape.setdefault(lengths, []).append(component)
    for signature, repeated in by_shape.items():
        if len(repeated) < 3:
            continue
        feature = 'peripheral_rectangular_slot' if len(signature) == 4 else 'planar_recess'
        key = feature + '_' + '_'.join(f'{x:g}' for x in signature)
        for component in repeated:
            place = f"{feature}_{min(min(i['faces']) for i in component)}"
            for issue in component:
                issue.update({'issue_group_key': key, 'place_id': place,
                              'feature_kind': feature})


def turning_residual_proof(issue, model, residual_points, triangles, face_ids, catalogue=None, material="aluminium"):
    """Credit a full circular OD band only after radial blade/holder clearance."""
    if issue.get('kind') != 'swept_residual' or issue.get('diagnosis') != 'finite cutter, shank/holder or depth limit':
        return None
    bbox = np.asarray(issue.get('bbox_mm'), float)
    if bbox.shape != (2, 3):
        return None
    inside = np.all((residual_points >= bbox[0] - .001) & (residual_points <= bbox[1] + .001), axis=1)
    points = residual_points[inside]
    if len(points) < 1000:
        return None
    radii = np.linalg.norm(points[:, :2], axis=1)
    zmin, zmax = float(points[:, 2].min()), float(points[:, 2].max())
    if zmax - zmin < .6:
        return None
    for face in model['faces']:
        if (face['type'] != 'Cylinder' or face.get('internal') or
                face.get('u_span_rad', 0) < 2 * math.pi - .01):
            continue
        axis = np.asarray(face.get('axis'), float)
        origin = np.asarray(face.get('axis_origin_mm'), float)
        if axis.shape != (3,) or origin.shape != (3,) or abs(axis[2]) < .995 or np.linalg.norm(origin[:2]) > .05:
            continue
        limits = np.asarray(face['axial_range_mm'], float)
        zface = sorted((origin + axis * limits[:, None])[:, 2])
        radius = float(face['radius_mm'])
        if (zmin < zface[0] - .05 or zmax > zface[1] + .05 or
            float(radii.min()) < radius - .08 or float(radii.max()) > radius + 1.2):
            continue
        # A 0.6 mm blade can be positioned within this 0.8+ mm axial band.
        # The holder's inner rim must remain outside the assumed stock radius.
        zbox = np.asarray(model['bbox_mm'], float)
        stock_radius = float(np.linalg.norm(triangles[:, :, :2], axis=2).max()) + 1.
        if catalogue is not None:
            from ..tool_selection import process_tool
            from ..catalogue import label
            needed=stock_radius-radius
            row=process_tool(catalogue,material,'grooving',width=zface[1]-zface[0],depth=needed,internal=False)
            if row is None:continue
            return {'method':'Full circular OD band; catalogue width and reach match; no swept lathe geometry',
                    'face_id':int(face['face']),'tool':label(row),'catalogue_id':row['id'],
                    'insert_width_mm':row['groove_width_mm'],'radial_reach_mm':row['reach_mm'],
                    'width_mm':zface[1]-zface[0],'depth_mm':needed,
                    'target_radius_mm':radius,'target_z_range_mm':zface,'sample_count':int(len(points))}
        blade_reach, holder_radius = 16., 6.
        if zface[1] - zface[0] < .6 or radius + blade_reach - holder_radius < stock_radius + .1:
            continue
        # The full cutter-width slab must be open, including all triangle
        # extrema.  Boundary-crossing triangles fail conservatively.
        hit = ((triangles[:, :, 2].min(axis=1) < zface[1] - 1e-5) &
               (triangles[:, :, 2].max(axis=1) > zface[0] + 1e-5))
        if not hit.any() or float(np.linalg.norm(triangles[hit, :, :2], axis=2).max()) > radius + .05:
            continue
        return {'method': 'full-circle external turning band, all saved residual points',
                'face_id': int(face['face']), 'tool': 'OD_GROOVE_BLADE_W0.6_REACH16_HOLDER_D12',
                'insert_width_mm': .6, 'radial_reach_mm': blade_reach,
                'holder_diameter_mm': 2*holder_radius,
                'stock_radius_with_allowance_mm': stock_radius,
                'radial_entry': 'outside all 360 degrees',
                'sample_count': int(len(points)),
                'sample_radius_range_mm': [float(radii.min()), float(radii.max())],
                'sample_z_range_mm': [zmin, zmax],
                'target_radius_mm': radius, 'target_z_range_mm': zface,
                'corner_note': 'Exact R0 shoulder transitions become the selected insert nose radius; confirm drawing.'}
    return None


def annular_process_review(issue, model, residual_points=None, triangles=None, face_ids=None):
    """Bound a finite end-mill alarm to a coaxial turning candidate, not green."""
    if issue.get('kind') != 'swept_residual' or issue.get('diagnosis') not in ('finite cutter, shank/holder or depth limit', 'occluded ledge / undercut') or issue.get('feature_kind') == 'pin_groove':
        return False
    occluded = issue.get('diagnosis') == 'occluded ledge / undercut'
    if not occluded and not issue.get('line_of_sight_setups'):
        return False
    point = np.asarray(issue.get('point_mm'), float)
    bbox = np.asarray(issue.get('bbox_mm'), float)
    if point.shape != (3,) or bbox.shape != (2, 3):
        return False
    radial = float(np.linalg.norm(point[:2]))
    if occluded:
        if residual_points is None or triangles is None or face_ids is None:
            return False
        owned = np.all((residual_points >= bbox[0] - .001) & (residual_points <= bbox[1] + .001), axis=1)
        if owned.any():
            return False  # Sampled undercuts need a complete reach proof.
    for face in model['faces']:
        if face['type'] not in ('Cylinder', 'Cone', 'Toroid'):
            continue
        axis = np.asarray(face.get('axis'), float)
        origin = np.asarray(face.get('axis_origin_mm'), float)
        if axis.shape != (3,) or origin.shape != (3,) or abs(axis[2]) < .995 or np.linalg.norm(origin[:2]) > .05:
            continue
        radius = float(face.get('radius_mm') or np.linalg.norm(np.asarray(face['center_mm'][:2])))
        if abs(radial - radius) > (.35 if occluded else 3.5):
            continue
        limits = np.asarray(face.get('axial_range_mm', []), float)
        if occluded and (limits.shape != (2,) or not np.isfinite(limits).all()):
            continue
        if limits.shape == (2,):
            zface = sorted((origin + axis * limits[:, None])[:, 2])
            if bbox[1, 2] < zface[0] - .2 or bbox[0, 2] > zface[1] + .2:
                continue
            if occluded:
                if face['type'] != 'Cylinder' or face.get('internal') or min(abs(point[2]-zface[0]), abs(point[2]-zface[1])) > .05:
                    continue
                surface = triangles[face_ids == int(face['face'])]
                if not len(surface) or np.linalg.norm(surface.reshape(-1, 3) - point, axis=1).min() > .5:
                    continue
        return True
    return False


def _ring_section(triangles, z, floor_radius, internal):
    """Nearest neighboring wall in each angular sector of a STEP section."""
    crossing = triangles[(triangles[:, :, 2].min(axis=1) <= z) &
                         (triangles[:, :, 2].max(axis=1) >= z)]
    result = np.full(36, -np.inf if internal else np.inf)
    for a, b in ((0, 1), (1, 2), (2, 0)):
        delta = crossing[:, b, 2] - crossing[:, a, 2]
        valid = np.abs(delta) > 1e-10
        fraction = np.zeros(len(delta))
        fraction[valid] = (z - crossing[valid, a, 2]) / delta[valid]
        valid &= (fraction >= 0) & (fraction <= 1)
        if not valid.any():
            continue
        points = crossing[valid, a] + fraction[valid, None] * (crossing[valid, b] - crossing[valid, a])
        radii = np.linalg.norm(points[:, :2], axis=1)
        valid_radius = radii < floor_radius - .02 if internal else radii > floor_radius + .02
        points, radii = points[valid_radius], radii[valid_radius]
        sectors = np.floor((np.arctan2(points[:, 1], points[:, 0]) + math.pi) * 36 / (2 * math.pi)).astype(int) % 36
        if internal:
            np.maximum.at(result, sectors, radii)
        else:
            np.minimum.at(result, sectors, radii)
    if not np.isfinite(result).all():
        return None
    return [float(result.min()), float(result.max())]


def _projected_min_radius(triangles):
    xy = triangles[:, :, :2]
    result = np.linalg.norm(xy, axis=2).min(axis=1)
    for a, b in ((0, 1), (1, 2), (2, 0)):
        edge = xy[:, b] - xy[:, a]
        length2 = np.einsum('ij,ij->i', edge, edge)
        fraction = np.clip(-np.einsum('ij,ij->i', xy[:, a], edge) / np.maximum(length2, 1e-20), 0, 1)
        closest = xy[:, a] + fraction[:, None] * edge
        result = np.minimum(result, np.linalg.norm(closest, axis=1))
    # A triangulated disk can cover the axis without any edge approaching it.
    cross = lambda x, y: x[:, 0] * y[:, 1] - x[:, 1] * y[:, 0]
    ab = cross(xy[:, 1] - xy[:, 0], -xy[:, 0])
    bc = cross(xy[:, 2] - xy[:, 1], -xy[:, 1])
    ca = cross(xy[:, 0] - xy[:, 2], -xy[:, 2])
    inside = ((ab >= -1e-8) & (bc >= -1e-8) & (ca >= -1e-8)) | ((ab <= 1e-8) & (bc <= 1e-8) & (ca <= 1e-8))
    result[inside] = 0
    return result


def _bore_section_min(triangles, z):
    crossing = triangles[(triangles[:, :, 2].min(axis=1) <= z) &
                         (triangles[:, :, 2].max(axis=1) >= z)]
    sectors = np.full(36, np.inf)
    for a, b in ((0, 1), (1, 2), (2, 0)):
        delta = crossing[:, b, 2] - crossing[:, a, 2]
        valid = np.abs(delta) > 1e-10
        fraction = np.zeros(len(delta))
        fraction[valid] = (z - crossing[valid, a, 2]) / delta[valid]
        valid &= (fraction >= 0) & (fraction <= 1)
        if not valid.any():
            continue
        points = crossing[valid, a] + fraction[valid, None] * (crossing[valid, b] - crossing[valid, a])
        radii = np.linalg.norm(points[:, :2], axis=1)
        bins = np.floor((np.arctan2(points[:, 1], points[:, 0]) + math.pi) * 36 / (2 * math.pi)).astype(int) % 36
        np.minimum.at(sectors, bins, radii)
    return float(sectors.min()) if np.isfinite(sectors).all() else None


def _ring_entry_clearance(triangles, model, lo, hi, radius, before, after, internal, entry):
    if internal:
        entry_radius = float((before if entry == 0 else after)[0])
        end = float(model['bbox_mm'][0 if entry == 0 else 1][2])
        start = lo if entry == 0 else hi
        corridor = triangles[(triangles[:, :, 2].max(axis=1) >= min(end, start) - .001) &
                             (triangles[:, :, 2].min(axis=1) <= max(end, start) + .001)]
        if len(corridor) == 0 or np.any(_projected_min_radius(corridor) < entry_radius - .1):
            return None
        # Every axial section must retain an open, nearly constant bore.
        aperture = entry_radius
        for z in np.linspace(end + .05 * np.sign(start - end),
                             start - .05 * np.sign(start - end),
                             max(3, int(abs(start - end) / .25) + 1)):
            section = _bore_section_min(triangles, float(z))
            if section is None or section < entry_radius - .1:
                return None
            aperture = min(aperture, section)
        return aperture
    # A radial OD tool needs the entire floor-width slab exposed from outside.
    low, high = lo + 1e-5, hi - 1e-5
    interior = triangles[(triangles[:, :, 2].max(axis=1) > low) &
                         (triangles[:, :, 2].min(axis=1) < high)]
    if len(interior) == 0:
        return None
    # Exact polygon clipping at both axial slab planes catches narrow ridges
    # that a finite number of sampled sections could miss.
    inside = (interior[:, :, 2] >= low) & (interior[:, :, 2] <= high)
    radii = np.linalg.norm(interior[:, :, :2], axis=2)
    max_radius = float(radii[inside].max()) if inside.any() else 0.
    for z in (low, high):
        for a, b in ((0, 1), (1, 2), (2, 0)):
            delta = interior[:, b, 2] - interior[:, a, 2]
            valid = np.abs(delta) > 1e-10
            fraction = np.zeros(len(delta))
            fraction[valid] = (z - interior[valid, a, 2]) / delta[valid]
            valid &= (fraction >= 0) & (fraction <= 1)
            if valid.any():
                points = interior[valid, a] + fraction[valid, None] * (interior[valid, b] - interior[valid, a])
                max_radius = max(max_radius, float(np.linalg.norm(points[:, :2], axis=1).max()))
    if max_radius > radius + .08:
        return None
    return float('inf')


def annular_groove_proof(issue, model, residual_points, triangles, face_ids):
    """Own a sampled full-ring relief only with two measured shoulder profiles."""
    if (issue.get('kind') != 'swept_residual' or
            issue.get('diagnosis') not in ('finite cutter, shank/holder or depth limit',
                                           'occluded ledge / undercut') or
            issue.get('feature_kind') == 'pin_groove'):
        return None
    box = np.asarray(issue.get('bbox_mm'), float)
    if box.shape != (2, 3):
        return None
    owned = np.all((residual_points >= box[0] - .001) & (residual_points <= box[1] + .001), axis=1)
    points = residual_points[owned]
    if len(points) < 100:
        return None
    point_radii = np.linalg.norm(points[:, :2], axis=1)
    for face in model['faces']:
        if face.get('type') != 'Cylinder' or face.get('u_span_rad', 0) < 2 * math.pi - 1e-4:
            continue
        axis = np.asarray(face.get('axis'), float)
        origin = np.asarray(face.get('axis_origin_mm'), float)
        axial = np.asarray(face.get('axial_range_mm'), float)
        if (axis.shape != (3,) or origin.shape != (3,) or axial.shape != (2,) or
                abs(np.linalg.norm(axis) - 1) > 1e-6 or abs(axis[2]) < 1 - 1e-6 or
                np.linalg.norm(origin[:2]) > .01):
            continue
        lo, hi = sorted((origin + axis * axial[:, None])[:, 2])
        width = hi - lo
        radius = float(face['radius_mm'])
        internal = bool(face.get('internal'))
        if (width <= .05 or points[:, 2].min() < lo - .05 or points[:, 2].max() > hi + .05 or
                (not internal and point_radii.min() < radius - .12) or
                (not internal and point_radii.max() < radius + .05) or
                (internal and point_radii.max() > radius + .12)):
            continue
        surface = triangles[face_ids == int(face['face'])]
        if len(surface) < 12:
            continue
        vertices = surface.reshape(-1, 3)
        angles = np.arctan2(vertices[:, 1], vertices[:, 0])
        bins = np.floor((angles + math.pi) * 36 / (2 * math.pi)).astype(int) % 36
        if len(np.unique(bins)) != 36:
            continue
        before = _ring_section(triangles, lo - .05, radius, internal)
        after = _ring_section(triangles, hi + .05, radius, internal)
        if before is None or after is None:
            continue
        # A true groove has a recessed floor and shoulders on both sides.
        if internal:
            if before[1] > radius - .04 or after[1] > radius - .04:
                continue
            depths = [radius - before[1], radius - after[1]]
            entry = int(np.argmin(depths))  # smallest bore-entry step
        else:
            if before[0] < radius + .04 or after[0] < radius + .04:
                continue
            depths = [before[0] - radius, after[0] - radius]
            entry = int(np.argmax(depths))  # full tool penetration from largest shoulder
        depth = float(depths[entry])
        if (depth <= 0 or point_radii.max() > max(radius, before[1], after[1]) + .1 or
                (internal and point_radii.min() < (before if entry == 0 else after)[0] - .1)):
            continue
        aperture = _ring_entry_clearance(triangles, model, lo, hi, radius, before, after, internal, entry)
        if aperture is None:
            continue
        return {'method': 'full-angular STEP cylinder, neighboring sections and owned residual',
                'face_id': int(face['face']), 'internal': internal,
                'floor_radius_mm': radius, 'z_range_mm': [float(lo), float(hi)],
                'width_mm': float(width), 'depth_mm': depth,
                'before_radius_range_mm': before, 'after_radius_range_mm': after,
                'entry_side': 'before' if entry == 0 else 'after',
                'entry_radius_mm': float((before if entry == 0 else after)[0 if internal else 1]),
                'minimum_entry_aperture_mm': float(aperture) if internal else None,
                'angular_bins': 36, 'sample_count': int(len(points)),
                'sample_radius_range_mm': [float(point_radii.min()), float(point_radii.max())],
                'sample_z_range_mm': [float(points[:, 2].min()), float(points[:, 2].max())],
                'amber': bool(width < .5 - 1e-6 or depth > 3 * width + 1e-6),
                'tool': 'INTERNAL_GROOVE_W_MATCH' if internal else 'EXTERNAL_GROOVE_W_MATCH'}
    return None


def annotate_pin_grooves(issues, model):
    """Identify a blind, capped, partial cylinder from its STEP topology."""
    by_id = {int(f['face']): f for f in model['faces']}
    ends = {}
    for edge in model.get('concave_edges', []):
        if edge.get('curve') != 'Circle' or len(edge.get('faces', [])) != 2:
            continue
        a, b = map(int, edge['faces'])
        for cylinder_id, cap_id in ((a, b), (b, a)):
            cylinder, cap = by_id.get(cylinder_id), by_id.get(cap_id)
            if cylinder and cap and cylinder['type'] == 'Cylinder' and cap['type'] == 'Plane':
                ends.setdefault(cylinder_id, set()).add(round(float(edge['point_mm'][2]), 2))
    cylinders = []
    for face in model['faces']:
        if face['type'] != 'Cylinder' or not face.get('internal') or face.get('u_span_rad', 0) >= 2*math.pi - .01:
            continue
        axis = np.asarray(face.get('axis'), float)
        origin = np.asarray(face.get('axis_origin_mm'), float)
        if axis.shape != (3,) or origin.shape != (3,) or abs(axis[2]) < .995:
            continue
        limits = np.asarray(face['axial_range_mm'], float)
        zrange = sorted((origin + axis * limits[:, None])[:, 2])
        cap_levels = ends.get(int(face['face']), ())
        if not all(any(abs(level - endpoint) < .05 for level in cap_levels)
                   for endpoint in zrange):
            continue
        cylinders.append((face, origin, zrange))
    for issue in issues:
        if (issue.get('kind') != 'swept_residual' or
                issue.get('diagnosis') != 'occluded ledge / undercut'):
            continue
        bbox = np.asarray(issue.get('bbox_mm'), float)
        if bbox.shape != (2, 3):
            continue
        matched = [(f, origin, zrange) for f, origin, zrange in cylinders
                   if np.all(origin[:2] >= bbox[0, :2] - .25)
                   and np.all(origin[:2] <= bbox[1, :2] + .25)
                   and bbox[0, 2] <= zrange[0] + .25 and bbox[1, 2] >= zrange[1] - .25]
        if not matched:
            continue
        face, origin, zrange = matched[0]
        diameter = 2 * float(face['radius_mm'])
        issue.update({'issue_group_key': f'closed_pin_groove_D{diameter:g}_L{zrange[1]-zrange[0]:.2f}',
                      'place_id': 'pin_groove_' + str(min(f['face'] for f, _, _ in matched)),
                      'feature_kind': 'pin_groove', 'diameter_mm': diameter,
                      'closed_ends': True})
