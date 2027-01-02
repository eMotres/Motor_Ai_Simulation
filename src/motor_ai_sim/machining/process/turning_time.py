"""Time the exact stored turning polyline using the viewer's motion convention."""
from __future__ import annotations

import math


def apply_turning_time(source, operation):
    path = operation.get('path') or []
    feed = float(operation.get('feed_mm_min') or source.get('feed_mm_min') or 0.)
    if len(path) < 2 or not math.isfinite(feed) or feed <= 0:
        return False
    cutting = rapid = cut_length = rapid_length = 0.
    for a, b in zip(path, path[1:]):
        distance = math.dist([a[k] for k in ('x', 'y', 'z')], [b[k] for k in ('x', 'y', 'z')])
        if distance < 1e-10:
            continue
        if b.get('kind') in ('rapid', 'retract'):
            rapid_length += distance
            rapid += max(.15 / 60., distance / 5000.)
        else:
            cut_length += distance
            cutting += distance / feed
    timing = dict(cutting_minutes=cutting, rapid_minutes=rapid, plunge_minutes=0.,
                  total_minutes=cutting+rapid)
    operation.update(path_timing=timing, cutting_minutes=cutting, total_minutes=cutting+rapid,
                     turning_feed_path_mm=cut_length, turning_feed_time_min=cutting,
                     path_source='stored turning polyline at feed/revolution times rpm; rapids 5000 mm/min')
    operation.pop('turning_time_mismatch', None)
    source.update(cutting_min=cutting, rapid_min=rapid, plunge_min=0., path_time_certified=True,
                  path_length_mm=cut_length+rapid_length, path_time_source='stored turning polyline',
                  cutting_time_source='stored turning polyline at selected feed; explicit rapid motion')
    return True
