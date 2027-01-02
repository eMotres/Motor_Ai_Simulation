"""Checked intermediate tools and bounded, measured rest-tool simplification."""
from __future__ import annotations
import copy
import math
from .planning import mill_time

MILLING = ('roughing', 'milling')


def cutter_set(candidate):
    """Treat last-tool 1/1.5 mm and same-diameter articles as one search family."""
    return tuple(sorted({(str(o.get('setup')), str(o.get('machine', 'mill')),
                          str(max(1.5, float(o['diameter_mm']))) if o.get('diameter_mm')
                          else str(o.get('catalogue_id') or o.get('tool')))
                         for o in candidate['operations'] if o.get('type') in MILLING}))


def clear_path_choices(candidate):
    # Ownership changes when a cutter is added/removed. Never reuse its old
    # selected-path fingerprint, even when the remaining operation is unchanged.
    for op in candidate['operations']:
        op.pop('automatic_path_key', None)


def with_intermediates(part, candidate, rates):
    """Use only catalogue tools with an accepted setup reach/holding record."""
    result = copy.deepcopy(candidate)
    tools = part.get('process_tools', [])
    inserted = []
    for setup in part.get('setups', []):
        sid = setup['id']
        rough = sorted((o for o in result['operations'] if o.get('setup') == sid
                        and o.get('type') == 'roughing' and o.get('diameter_mm')),
                       key=lambda o: -o['diameter_mm'])
        existing = {float(o['diameter_mm']) for o in rough}
        wanted = {d for large, small in zip(rough, rough[1:])
                  if small['diameter_mm'] < large['diameter_mm']/2
                  for d in (6., 4., 3.) if small['diameter_mm'] < d < large['diameter_mm']}
        coverage = {c['cutter']: c for c in setup.get('cutter_coverage', [])}
        for diameter in sorted(wanted-existing, reverse=True):
            available = []
            for tool in tools:
                holding = coverage.get(tool.get('name'), {})
                stickout = holding.get('needed_stickout_mm')
                if (tool.get('kind', 'endmill') != 'endmill' or not tool.get('catalogue_id')
                        or tool.get('diameter') != diameter or tool.get('corner_radius', 0)
                        or holding.get('refused_beyond_8D') or not holding.get('reachable_area_mm2')
                        or stickout is None or not math.isfinite(float(stickout))
                        or stickout < max(tool.get('reach', 0), tool.get('flute_length', 0))-1e-8
                        or stickout > tool.get('stickout', 0)+1e-8):
                    continue
                available.append((tool, holding))
            if not available:
                continue
            tool, holding = min(available, key=lambda x: (-x[1]['reachable_area_mm2'],
                                                        x[1]['needed_stickout_mm'], x[0]['catalogue_id']))
            regions = sorted({r for o in rough for r in o.get('regions', [])})
            faces = sorted({f for o in rough for f in o.get('surface_faces', [])})
            allowance = float(rates.get('roughing', {}).get('rest_skin_mm', 0.))
            for mode, kind in (('rough', 'roughing'), ('finish', 'milling')):
                if any(o.get('setup') == sid and o.get('type') == kind
                       and o.get('catalogue_id') == tool['catalogue_id'] for o in result['operations']):
                    continue
                basis = mill_time(0., 0., diameter, rates, tool, mode=mode)
                op = dict(id=f'intermediate-{sid}-{tool["catalogue_id"]}-{mode}',
                          type=kind, stage=mode, title='Bulk roughing' if mode == 'rough' else 'Finishing',
                          machine='mill', setup=sid, side_up=setup['direction'], regions=regions,
                          region_weights={}, surface_faces=faces, milling_selection=True,
                          tool=tool['name'], catalogue_id=tool['catalogue_id'], diameter_mm=diameter,
                          corner_radius_mm=0., needed_stickout_mm=holding['needed_stickout_mm'],
                          collet_size=tool.get('collet_size'), needs_slim_nut=holding.get('needs_slim_nut', False),
                          allowance_mm=allowance, remaining_stock_after_mm=allowance if mode == 'rough' else 0.,
                          cutting_min=0., assumed=True, intermediate_cutter=True,
                          stock_basis='remaining reference-owned cells after larger checked tools',
                          tool_slots=[tool['catalogue_id']])
                for key in ('rpm', 'feed_mm_min', 'ap_mm', 'ae_mm', 'mrr_mm3_min', 'finish_rate_mm2_min',
                            'cutting_mode', 'cutting_source', 'cutting_data_assumed'):
                    op[key] = basis[key]
                position = max(i for i, old in enumerate(result['operations']) if old.get('setup') == sid) + 1
                result['operations'].insert(position, op)
            inserted.append({'setup':sid, 'catalogue_id':tool['catalogue_id'], 'diameter_mm':diameter})
    clear_path_choices(result)
    result['intermediate_cutters'] = inserted
    return result


def simplify_intermediates(candidate, *, input_operations=None):
    """Propose removals one at a time; final acceptance always requires retiming.

    Transfer each inserted operation's owned cells to the next smaller tool
    using that tool's measured minutes/cell. Missing measurements retain the
    tool. This is a ranking estimate, never a published route time.
    """
    result = copy.deepcopy(candidate)
    original = candidate['operations'] if input_operations is None else input_operations
    estimates = []
    total = float(candidate['totals']['total_min'])
    while True:
        choices = []
        identities = {o.get('catalogue_id') for o in result['operations'] if o.get('intermediate_cutter')}
        for ident in identities:
            # Do not remove an article that also belongs to the original route.
            if any(o.get('catalogue_id') == ident and not o.get('intermediate_cutter')
                   for o in original):
                continue
            owned = [o for o in result['operations'] if o.get('catalogue_id') == ident]
            increase = 0.; transfers = []
            for op in owned:
                following = [o for o in result['operations'] if o.get('setup') == op.get('setup')
                             and o.get('type') == op.get('type')
                             and 0 < float(o.get('diameter_mm') or 0) < op['diameter_mm']
                             and o.get('removed_cells', 0) > 0]
                if not following:
                    break
                smaller = max(following, key=lambda o:o['diameter_mm'])
                motion = sum(float(smaller.get(k) or 0.) for k in ('cutting_min','plunge_min','rapid_min'))
                transferred = float(op.get('removed_cells') or 0)*motion/smaller['removed_cells']
                increase += transferred-float(op['total_min'])
                transfers.append((smaller, op, transferred))
            else:
                choices.append((increase, str(ident), transfers))
        if not choices:
            break
        increase, ident, transfers = min(choices, key=lambda x:(x[0],x[1]))
        if increase > .15*float(candidate['totals']['total_min'])+1e-8:
            break
        # Keep the whole proposed simplification inside the original 15% cap.
        if total+increase > 1.15*float(candidate['totals']['total_min'])+1e-8:
            break
        total += increase
        estimates.append({'catalogue_id':ident,'estimated_increase_min':increase,
                          'estimated_total_min':total,'basis':'measured next-smaller path minutes per owned cell'})
        for smaller, op, transferred in transfers:
            smaller['removed_cells'] += op.get('removed_cells',0)
            smaller['cutting_min'] = float(smaller.get('cutting_min') or 0)+transferred
            smaller['total_min'] = float(smaller.get('total_min') or 0)+transferred
        result['operations'] = [o for o in result['operations'] if o.get('catalogue_id') != ident]
    # Rebuild from the pre-timing operations: an operation that was empty
    # under a larger inserted cutter may own work once that cutter is removed.
    removed = {row['catalogue_id'] for row in estimates}
    result['operations'] = copy.deepcopy([o for o in original if o.get('catalogue_id') not in removed])
    result['intermediate_pruning_estimates'] = estimates
    clear_path_choices(result)
    return result if estimates else None
