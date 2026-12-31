"""Published tool facts and common company snapshots. No CAD or numerical imports.

Lengths are mm, speed m/min, chip load mm/tooth. Missing facts stay null.
The stock catalogue is immutable; company overrides live in the worker output.
"""
from __future__ import annotations
import copy
import hashlib
import json
import math
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

KINDS = ('square', 'long_reach', 'bull_nose', 'ball_nose', 'chamfer', 'drill',
         'reamer', 'tap', 'thread_mill', 'turning_insert', 'turning_holder',
         'boring_bar', 'grooving', 'thread_turning', 'collet', 'nut', 'holder')
NUMBERS = ('diameter_mm', 'corner_radius_mm', 'flute_length_mm', 'neck_diameter_mm',
           'reach_mm', 'shank_mm', 'overall_length_mm', 'teeth', 'vc_m_min', 'fz_mm',
           'point_angle_deg', 'clamp_min_mm', 'clamp_max_mm', 'price',
           'groove_width_mm', 'groove_depth_mm', 'min_bore_mm', 'pitch_mm',
           'pitch_min_mm', 'pitch_max_mm', 'shank_width_mm', 'shank_height_mm')
TEXT = ('id', 'maker', 'article', 'name', 'kind', 'material_group', 'coating',
        'source_url', 'cutting_source_url', 'checked_on', 'collet_size',
        'thread', 'hole_type', 'provenance', 'dimension_note', 'feed_material')

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()

def seed():
    return json.loads(Path(__file__).with_name('tool_catalogue.json').read_text(encoding='utf-8'))

def snapshot(out: Path):
    path = Path(out) / 'tools.json'
    if path.is_symlink(): raise ValueError('Linked catalogue is not accepted')
    if not path.exists(): return validate(seed())
    if path.stat().st_size>2*1024*1024: raise ValueError('Catalogue is too large')
    stored = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(stored, dict) or set(stored) != {'revision', 'catalogue'}:
        raise ValueError('Malformed tool catalogue store')
    value = validate(stored['catalogue'])
    if stored['revision'] != digest(value): raise ValueError('Catalogue revision does not match contents')
    return value


def validate(value):
    if not isinstance(value, dict) or not isinstance(value.get('tools'), list) or len(value['tools']) > 500:
        raise ValueError('A catalogue with at most 500 tools is required')
    result = copy.deepcopy(value)
    if set(result) - {'schema_version', 'meaning', 'machine', 'tools'} or result.get('schema_version') != 'machining.tools/1':
        raise ValueError('Unsupported catalogue schema')
    if not isinstance(result.get('meaning', ''), str) or len(result.get('meaning', '')) > 2000:
        raise ValueError('Invalid catalogue description')
    ids = set()
    for row in result['tools']:
        if not isinstance(row, dict) or set(row) - set(TEXT + NUMBERS + ('enabled',)):
            raise ValueError('Unknown tool field')
        if not isinstance(row.get('enabled'), bool): raise ValueError('Tool enabled must be boolean')
        for key in TEXT:
            val = row.get(key)
            if val is not None and (not isinstance(val, str) or len(val) > 1000 or not all(c.isprintable() for c in val)):
                raise ValueError('Invalid tool text: ' + key)
        if not row.get('id') or row['id'] in ids or not row.get('article') or not row.get('name'):
            raise ValueError('Unique tool id, article and name are required')
        if not re.fullmatch(r'[a-zA-Z0-9._-]{1,150}', row['id']): raise ValueError('Invalid tool id')
        if not row['article'].strip() or not row['name'].strip(): raise ValueError('Article and name are required')
        ids.add(row['id'])
        if row.get('kind') not in KINDS or row.get('material_group') not in (None, 'aluminium', 'steel', 'both'):
            raise ValueError('Invalid kind or material group')
        for key in NUMBERS:
            val = row.get(key)
            if val is not None and (isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0 or val > 1e7):
                raise ValueError('Invalid tool number: ' + key)
        for key in ('diameter_mm', 'flute_length_mm', 'reach_mm', 'shank_mm', 'overall_length_mm', 'teeth', 'vc_m_min', 'fz_mm'):
            if row.get(key) == 0: raise ValueError('Tool number must be positive: ' + key)
        if row.get('teeth') is not None and row['teeth'] != int(row['teeth']): raise ValueError('Teeth must be an integer')
        d, r = row.get('diameter_mm'), row.get('corner_radius_mm')
        if d and r is not None and r > d / 2: raise ValueError('Corner radius exceeds half the diameter')
        length = row.get('overall_length_mm')
        if length and any(row.get(k) and row[k] > length for k in ('flute_length_mm', 'reach_mm')):
            raise ValueError('Cutting length exceeds overall length')
        if row['kind'] in ('square', 'long_reach', 'bull_nose', 'ball_nose') and row.get('reach_mm') and row.get('flute_length_mm') and row['reach_mm'] < row['flute_length_mm']:
            raise ValueError('Reach is shorter than flutes')
        for low, high in [('clamp_min_mm','clamp_max_mm'), ('pitch_min_mm','pitch_max_mm')]:
            if row.get(low) is not None and row.get(high) is not None and row[low] > row[high]:
                raise ValueError('Invalid tool limits')
        if row.get('point_angle_deg') is not None and not 0 < row['point_angle_deg'] <= 180:
            raise ValueError('Invalid point angle')
        if row.get('checked_on'):
            date.fromisoformat(row['checked_on'])
        for key in ('source_url', 'cutting_source_url'):
            if row.get(key):
                url = urlsplit(row[key])
                if url.scheme != 'https' or not url.hostname or url.username or url.password:
                    raise ValueError('Source must be an https URL without credentials')
    # Machine profiles are installation data, not inferred tool facts.
    machine = result.get('machine')
    if not isinstance(machine, dict): raise ValueError('Machine profile is required')
    allowed = {'spindle_power_kw', 'rpm_min', 'rpm_max', 'clamping_length_mm', 'collet_size',
               'nut_id', 'nut_thread', 'body_diameter_mm', 'body_start_mm', 'source',
               'holding_status', 'specific_cutting_force_N_mm2', 'power_source', 'assumed', 'efficiency',
               'rapid_fraction', 'tool_change_min', 'tap_rpm'}
    if set(machine) - allowed: raise ValueError('Unknown machine field')
    for key in ('spindle_power_kw', 'rpm_min', 'rpm_max', 'clamping_length_mm', 'body_diameter_mm', 'body_start_mm'):
        v = machine.get(key)
        if isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) or v <= 0:
            raise ValueError('Invalid machine field: ' + key)
    for key, default in [('rapid_fraction', .15), ('tool_change_min', .4), ('tap_rpm', 300.)]:
        v = machine.get(key, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or v > (1 if key == 'rapid_fraction' else 60 if key == 'tool_change_min' else machine['rpm_max']):
            raise ValueError('Invalid machine field: ' + key)
        if key == 'tap_rpm' and v == 0: raise ValueError('Tap speed must be positive')
    if machine['rpm_min'] > machine['rpm_max']: raise ValueError('Invalid spindle speed limits')
    if machine.get('collet_size') not in ('ER20', 'ER25', 'ER32'): raise ValueError('Invalid collet size')
    if not isinstance(machine.get('assumed'), bool): raise ValueError('Machine assumption flag is required')
    for key in ('nut_id', 'nut_thread', 'source', 'holding_status', 'power_source'):
        val = machine.get(key)
        if val is not None and (not isinstance(val, str) or len(val) > 2000 or not all(c.isprintable() for c in val)):
            raise ValueError('Invalid machine text')
    efficiency = machine.get('efficiency', .8)
    if isinstance(efficiency, bool) or not isinstance(efficiency, (int,float)) or not 0 < efficiency <= 1:
        raise ValueError('Invalid efficiency')
    forces = machine.get('specific_cutting_force_N_mm2', {})
    if not isinstance(forces, dict) or set(forces) - {'aluminium', 'steel'}:
        raise ValueError('Invalid cutting force data')
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 100000 for v in forces.values()):
        raise ValueError('Invalid cutting force')
    if forces and not machine.get('power_source'): raise ValueError('Cutting force source is required')
    return result

def material_group(material):
    text = str(material).lower()
    if 'steel' in text: return 'steel'
    if any(v in text for v in ('aluminium', 'aluminum', '6061', '6082', '7075')): return 'aluminium'
    raise ValueError('No tool material group for ' + str(material))

def active(catalogue, material):
    group = material_group(material)
    return [t for t in catalogue['tools'] if t['enabled'] and t.get('material_group') in (group, 'both')]

def label(t):
    name = f"{t.get('maker') or ''} {t['article']}".strip()
    if t.get('diameter_mm'): name += f", D{t['diameter_mm']:g}"
    if t.get('corner_radius_mm'): name += f" R{t['corner_radius_mm']:g}"
    if t.get('reach_mm') or t.get('flute_length_mm'):
        name += f", reach {t.get('reach_mm') or t['flute_length_mm']:g}"
    return name

def select_cutters(catalogue, material):
    """Collect complete real tools; per-setup selection bounds swept work.

    Missing neck dimensions use the larger shank envelope immediately above
    the flute. Missing holding installation data refuses the check.
    """
    from .checker.kernel import Cutter
    machine = catalogue['machine']
    active_rows = [r for r in catalogue['tools'] if r['enabled']]
    nut = next((r for r in active_rows if r['id'] == machine.get('nut_id') and r['kind'] == 'nut'), None)
    if not nut or not nut.get('diameter_mm') or not nut.get('overall_length_mm'):
        raise ValueError('An active dimensioned collet nut is required')
    if nut.get('collet_size') != machine['collet_size']: raise ValueError('Nut and collet sizes differ')
    if not machine.get('nut_thread') or nut.get('thread') != machine['nut_thread']:
        raise ValueError('Nut thread does not match the chuck')
    body = machine.get('body_diameter_mm')
    offset = machine.get('body_start_mm')
    if not body or offset is None: raise ValueError('Measure the spindle body contour before checking')
    candidates = []
    for t in active(catalogue, material):
        if t['kind'] not in ('square', 'long_reach', 'bull_nose', 'ball_nose'): continue
        if any(not t.get(k) for k in ('diameter_mm', 'flute_length_mm', 'shank_mm', 'overall_length_mm')): continue
        if t.get('corner_radius_mm') is None: continue
        collet = next((r for r in active_rows if r['kind'] == 'collet' and r.get('collet_size') == machine['collet_size']
                       and r.get('clamp_min_mm') is not None and r.get('clamp_max_mm') is not None
                       and r['clamp_min_mm'] <= t['shank_mm'] <= r['clamp_max_mm']), None)
        if not collet: continue
        from .tool_selection import minimum_grip
        stickout = t['overall_length_mm'] - minimum_grip(t['shank_mm'])
        # A neck diameter alone does not establish a longer reach.
        # Unknown reach falls back to the published flute, with shank above it.
        reach = (t.get('reach_mm') or t['flute_length_mm']) if t.get('neck_diameter_mm') else t['flute_length_mm']
        if stickout < reach: continue
        c = Cutter(label(t), t['diameter_mm'], t['corner_radius_mm'], t['flute_length_mm'],
                   t['shank_mm'], stickout, max(nut['diameter_mm'], body), True,
                   neck_diameter=(t['shank_mm'] if 'taper' in (t.get('dimension_note') or '').lower() else t.get('neck_diameter_mm') or t['shank_mm']), reach=reach,
                   holder_steps=[(nut['diameter_mm'], 0.), (body, offset)],
                   catalogue_id=t['id'], collet_size=machine['collet_size'],
                   vc_m_min=t.get('vc_m_min'), fz_mm=t.get('fz_mm'), teeth=t.get('teeth'),
                   cutting_source=t.get('cutting_source_url') if material_group(material) in (t.get('feed_material') or '') else None, overall_length=t['overall_length_mm'])
        # A slim ER assembly is a separate chuck/thread option, never a nut
        # screwed onto the incompatible standard M25 thread.
        slim=next((r for r in active_rows if r['kind']=='nut' and r.get('collet_size')==machine['collet_size']
                   and r.get('diameter_mm')==28 and r.get('overall_length_mm')),None)
        if slim and nut['diameter_mm']>28:
            c.slim_holder_steps=[(28.,0.),(body,offset)]
        candidates.append(c)
    if not candidates: raise ValueError('No active dimensioned milling tool with a matching collet')
    return sorted(candidates, key=lambda c: (-c.diameter, c.corner_radius, c.reach, c.stickout, c.name))
