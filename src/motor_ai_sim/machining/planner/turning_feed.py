"""Assumed turning feeds per revolution, limited by existing spindle power."""
from __future__ import annotations

import math


def turning_feed(rates, machine, diameter, *, finish=False, internal=False):
    from ..catalogue import material_group
    turning = rates['turning']
    try:
        group = material_group(rates['material'])
    except ValueError:
        group = 'other'
    vc = float(turning['finish_vc_m_min']) * (1. if finish else .75)
    rpm = min(float(turning['rpm_cap']), float(machine.get('rpm_max', turning['rpm_cap'])),
              1000 * vc / (math.pi * max(float(diameter), 1.)))
    ap = float(turning['radial_stock_left_mm']) if finish else 1.5
    effective_vc = rpm * math.pi * max(float(diameter), 1.) / 1000.
    key = 'finish_feed_mm_rev' if finish else ('bore_feed_mm_rev' if internal else 'rough_feed_mm_rev')
    default = .15 if group == 'aluminium' and not internal else .10
    requested = float(turning[key] if finish else turning.get(key, turning.get('feed_mm_rev', default)))
    kc = float(machine.get('specific_cutting_force_N_mm2', {}).get(group, 2100. if group == 'steel' else 800.))
    efficiency = float(machine.get('efficiency', .8))
    limit = float(machine.get('spindle_power_kw', 2.2))
    if not all(math.isfinite(v) and v > 0 for v in (rpm, ap, requested, kc, efficiency, limit)):
        raise ValueError('Turning feed, spindle and power assumptions must be positive and finite')
    requested_mrr = 1000 * effective_vc * ap * requested
    requested_power = requested_mrr * kc / (60e6 * efficiency)
    factor = min(1., limit / max(requested_power, 1e-12))
    feed_rev = requested * factor
    return dict(rpm=rpm, feed_mm_min=rpm*feed_rev, feed_mm_rev=feed_rev, ap_mm=ap, ae_mm=ap,
                requested_feed_mm_rev=requested, effective_vc_m_min=effective_vc,
                estimated_mrr_mm3_min=requested_mrr*factor, power_kw=requested_power*factor,
                power_feed_factor=factor, specific_cutting_force_N_mm2=kc, efficiency=efficiency,
                power_source='existing machine spindle power and specific cutting force assumptions',
                cutting_mode='finish' if finish else 'rough', cutting_data_assumed=True,
                cutting_source='default_rates.json turning feed/revolution assumption; spindle power capped',
                cutting_time_source='initial estimate; replaced by replay path before route selection',
                remaining_stock_before_mm=ap,
                remaining_stock_after_mm=0. if finish else float(turning['radial_stock_left_mm']),
                remaining_stock_source='assumed pass depth and radial finish allowance; not measured remaining wall')
