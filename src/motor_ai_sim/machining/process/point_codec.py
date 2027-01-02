"""Timed-polyline codec: 0.01 mm coordinates and 1 ms cumulative times, zlib.

New records are six int32 values: XYZ deltas, time delta, motion and level.
The legacy scratch float64 encoding remains readable. Maximum decoded size
is bounded. Local tip Z rounds upward; path timing precedes quantisation.
"""
import base64
import math
import struct
import zlib
import numpy as np

FORMAT = struct.Struct('<BI4d')
MOTIONS = ('cut', 'rapid', 'plunge')
ENCODING = 'zlib+timed-polyline-v1'
MAX_POINTS = 500_000


def encode_points(primitives, timing, frame):
    if not primitives:
        return None
    if len(primitives) > MAX_POINTS:
        raise ValueError('Timed polyline exceeds point limit')
    # Remove only collinear intermediate vertices at identical feed. This
    # preserves every position versus time and all turn/level/motion boundaries.
    keep = []
    for i, (p, row) in enumerate(zip(primitives, timing['records'])):
        if i+1 < len(primitives):
            q, later = primitives[i+1], timing['records'][i+1]
            if p['motion']==q['motion'] and p['level']==q['level'] and abs(row['feed_mm_min']-later['feed_mm_min'])<1e-8:
                a = [p['end_mm'][k]-p['start_mm'][k] for k in range(3)]
                b = [q['end_mm'][k]-q['start_mm'][k] for k in range(3)]
                aa, bb = sum(v*v for v in a), sum(v*v for v in b)
                dot = sum(x*y for x,y in zip(a,b))
                if dot>0 and abs(aa*bb-dot*dot)<=1e-18*max(1., aa*bb):
                    continue
        keep.append(i)
    xyz = np.asarray([primitives[i]['end_mm'] for i in keep], float)
    xyz[:, :2] = np.rint(xyz[:, :2]*100)
    xyz[:, 2] = np.ceil(xyz[:, 2]*100-1e-8)  # tip rounding never lowers Z
    start = np.asarray(primitives[0]['start_mm'], float)
    start[:2] = np.rint(start[:2]*100)
    start[2] = np.ceil(start[2]*100-1e-8)
    milliseconds = np.rint([timing['records'][i]['end_min']*60000 for i in keep])
    values = np.column_stack((np.diff(np.vstack((start, xyz)), axis=0),
        np.diff(np.r_[0., milliseconds]), [MOTIONS.index(primitives[i]['motion']) for i in keep],
        [primitives[i]['level'] for i in keep]))
    if not np.isfinite(values).all() or np.max(np.abs(values)) >= 2**31:
        raise ValueError('Delta polyline integer limit')
    raw = values.astype('<i4').tobytes()
    return {'encoding': 'zlib+delta-points-v1', 'count': len(keep), 'stride_bytes': 24,
            'start_mm': (start/100).tolist(), 'frame': frame,
            'coordinate_quantum_mm': .01, 'time_quantum_seconds': .001,
            'total_minutes': float(milliseconds[-1]/60000),
            'data_base64': base64.b64encode(zlib.compress(raw, 9)).decode('ascii')}


def decode_points(value):
    if value.get('encoding') == 'zlib+delta-points-v1':
        count = value.get('count')
        if type(count) is not int or not 1 <= count <= MAX_POINTS or value.get('stride_bytes') != 24:
            raise ValueError('Invalid delta polyline point count')
        packed = base64.b64decode(value['data_base64'], validate=True)
        decoder = zlib.decompressobj()
        raw = decoder.decompress(packed, count*24+1)
        if len(raw) != count*24 or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError('Delta polyline length mismatch')
        values = np.frombuffer(raw, '<i4').reshape(-1, 6)
        if np.any(values[:, 3] < 0) or np.any((values[:, 4] < 0)|(values[:, 4]>2)) or np.any(values[:, 5]<0):
            raise ValueError('Invalid delta point')
        xyz = np.cumsum(values[:, :3].astype(np.int64), axis=0)*.01+value['start_mm']
        minutes = np.cumsum(values[:, 3].astype(np.int64))/60000
        if abs(minutes[-1]-value['total_minutes'])>1e-9:
            raise ValueError('Delta polyline total mismatch')
        return [{'point_mm': p.tolist(), 'minute': float(t), 'motion': MOTIONS[m], 'level': int(level)}
                for p,t,m,level in zip(xyz,minutes,values[:,4],values[:,5])]
    if value.get('encoding') != ENCODING or value.get('stride_bytes') != FORMAT.size:
        raise ValueError('Unsupported timed polyline')
    count = value.get('count')
    if type(count) is not int or not 1 <= count <= MAX_POINTS:
        raise ValueError('Invalid timed polyline point count')
    compressed = base64.b64decode(value['data_base64'], validate=True)
    if len(compressed) > 3_000_000:
        raise ValueError('Timed polyline compressed-size limit')
    decoder = zlib.decompressobj()
    raw = decoder.decompress(compressed, count*FORMAT.size+1)
    if len(raw) != count*FORMAT.size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError('Timed polyline length mismatch')
    rows, previous = [], 0.
    for motion, level, x, y, z, minute in FORMAT.iter_unpack(raw):
        if motion >= len(MOTIONS) or not all(map(math.isfinite, (x, y, z, minute))) or minute < previous:
            raise ValueError('Invalid timed point')
        rows.append({'point_mm': [x, y, z], 'minute': minute, 'motion': MOTIONS[motion], 'level': level})
        previous = minute
    if abs(previous-value['total_minutes']) > 1e-9:
        raise ValueError('Timed polyline total mismatch')
    return rows
