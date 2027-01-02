"""Replace retained route-frontier estimates with actual milling path times."""
from __future__ import annotations
import copy
import time


def order_milling_stages(operations):
    """Keep setups/ancillary positions; rough then finish, largest first."""
    for setup in dict.fromkeys(o.get('setup') for o in operations):
        indices=[i for i,o in enumerate(operations) if o.get('setup')==setup and o.get('type') in ('roughing','milling')]
        ordered=sorted((operations[i] for i in indices),key=lambda o:(
            0 if o.get('type')=='roughing' or o.get('stage')=='rough' else 1,
            -float(o.get('diameter_mm') or 0)))
        for i,o in zip(indices,ordered):
            operations[i]=o


def retime_frontiers(part, evaluate, rates, *, progress=None, reference_cache=None):
    """evaluate(trial_part) builds paths/ownership only, never loser replays.

    Selection retains the existing checked candidate scope and 15% tool rule.
    No estimated milling candidate participates in the final comparison.
    """
    from ..model_tools import select_model_routes, _bulk_rougher_count, _milling_ids
    from ..process.fixed_strategy import PathBudgetExceeded
    updated=copy.deepcopy(part)
    cache={}
    reference_cache={} if reference_cache is None else reference_cache
    evidence=[]
    from .intermediate_cutters import with_intermediates, simplify_intermediates, cutter_set
    routes=[r for r in updated.get('machine_routes',[]) if r.get('feasible')]
    measured_by_route={r['id']:[] for r in routes}
    skipped_by_route={r['id']:[] for r in routes}
    ranked={r['id']:sorted(enumerate(r.get('candidate_frontier') or [r]),
                          key=lambda row:row[1]['totals']['total_min']) for r in routes}
    # Reserve one enriched candidate per machine-route class. In particular
    # lathe+mill cannot lose its slot to extra mill variants.
    routes.sort(key=lambda r:ranked[r['id']][0][1]['totals']['total_min'])
    seen=set()
    deadline=time.perf_counter()+500.

    def measure(route, index, candidate, phase):
        item=copy.deepcopy(candidate)
        key=(route['id'],cutter_set(item))
        milling=any(o.get('type') in ('roughing','milling') for o in item['operations'])
        turning=any(str(o.get('type','')).startswith('turning') for o in item['operations'])
        if key in seen or ((milling or turning) and len(evidence)>=4):
            return None
        seen.add(key)
        order_milling_stages(item['operations'])
        if milling or turning:
            trial=copy.deepcopy(part)
            chosen=next(r for r in trial['machine_routes'] if r['id']==route['id'])
            chosen['operations']=copy.deepcopy(item['operations'])
            chosen['totals']=copy.deepcopy(item['totals'])
            trial.update(selected_machine_route=route['id'],fixed_strategies=True,
                         _strategy_timing_only=True,_strategy_path_cache=cache,
                         _strategy_reference_cache=reference_cache,_prune_empty_strategy_operations=True,
                         _strategy_deadline=deadline)
            started=time.perf_counter()
            row={'route':route['id'],'candidate':index,'phase':phase,'cutter_set':key[1]}
            try:
                evaluate(trial)
            except PathBudgetExceeded:
                skipped_by_route[route['id']].append(index)
                row.update(seconds=time.perf_counter()-started,status='path build budget exceeded')
                evidence.append(row)
                if progress:
                    progress(evidence)
                return None
            if any(not o.get('path_time_source') for o in chosen['operations'] if o.get('type') in ('roughing','milling') or str(o.get('type','')).startswith('turning')):
                raise ValueError('Route timing requires every milling/turning operation to have a built path')
            row.update(seconds=time.perf_counter()-started,minutes=chosen['totals']['total_min'])
            evidence.append(row)
            if progress:
                progress(evidence)
            item['operations']=chosen['operations'];item['totals']=chosen['totals']
            item['time_source']='timed milling and turning paths; unchanged ancillary operations'
            item['optimality_proven']=False
        item['bulk_rougher_count']=_bulk_rougher_count(item['operations'])
        item['milling_tool_ids']=_milling_ids(item['operations'])
        measured_by_route[route['id']].append(item)
        return item

    for position,route in enumerate(routes):
        index,base=ranked[route['id']][0]
        proposed=with_intermediates(part,base,rates)
        item=measure(route,index,proposed,'enriched')
        # Simplify while this measured class still has time available. Reserve
        # one slot for every remaining milling class before spending another.
        remaining=sum(any(o.get('type') in ('roughing','milling') or str(o.get('type','')).startswith('turning')
                          for o in ranked[r['id']][0][1]['operations']) for r in routes[position+1:])
        if item and len(evidence)<4-remaining:
            simpler=simplify_intermediates(item,input_operations=proposed['operations'])
            if simpler:
                measure(route,index,simpler,'pruned intermediates')
    alternatives=sorted(((r,i,c) for r in routes for i,c in ranked[r['id']]),
                        key=lambda row:row[2]['totals']['total_min'])
    for route,index,candidate in alternatives:
        measure(route,index,candidate,'original frontier')
    for route in routes:
        measured=measured_by_route[route['id']]
        skipped=skipped_by_route[route['id']]
        route['path_budget_skipped_candidates']=skipped
        if not measured:
            route['candidate_frontier']=[]
            route['totals']=dict(route['totals'],total_min=None,complete=False)
            route['fastest_checked_machine_min']=None
            continue
        fastest=min(c['totals']['total_min'] for c in measured)
        eligible=[c for c in measured if c['totals']['total_min']<=1.15*fastest+1e-8]
        best=min(eligible,key=lambda c:(c['totals']['tool_count'],c['totals']['total_min']))
        route.update(candidate_frontier=measured,operations=copy.deepcopy(best['operations']),
                     totals=copy.deepcopy(best['totals']),fastest_checked_machine_min=fastest,
                     optimality_proven=False,time_cap_rejections=[],time_source='retained candidates timed from paths')
        _cost_basis(updated,route,rates)
    updated['machine_routes']=[r for r in updated.get('machine_routes',[]) if not r.get('feasible') or r.get('candidate_frontier')]
    if not any(r.get('feasible') for r in updated.get('machine_routes',[])):
        raise PathBudgetExceeded('No retained route has a buildable strategy path')
    updated['part_cutter_optimization']=select_model_routes([updated])
    selected=next((r for r in updated.get('machine_routes',[]) if r['id']==updated.get('selected_machine_route')),None)
    if selected:
        refresh_path_cost(updated,selected)
    updated['fixed_strategies']=True
    updated['_prune_empty_strategy_operations']=True
    updated['path_route_timing']={'scope':'At most four distinct cutter sets: reserved best enriched candidate per machine-route class, immediate measured-cell intermediate pruning, then original frontier alternatives; 1/1.5 mm variants share one search family.',
                                 'evaluations':evidence}
    part.clear();part.update(updated)
    return cache


def _cost_basis(part,route,rates):
    hourly=(rates.get('hourly_EUR') or {}).get('machine')
    variant=next((v for v in part.get('stock_variants',[]) if v.get('id')==route.get('stock_variant')),None)
    if hourly is None or variant is None:
        return
    original=variant.get('estimate') or {}
    material=((original.get('owner_cost') or {}).get('material') or {}).get('nominal')
    if material is None:
        return
    retained=[o for o in variant.get('route',[]) if o.get('included') and o.get('minutes') and o.get('rate_class')!='machine']
    route['path_cost_basis']={'material':material,'machine_hourly':hourly,
        'retained_minutes':sum(o['minutes']['nominal'] for o in retained),
        'retained_cost':sum(o['minutes']['nominal']/60*rates['hourly_EUR'][o['rate_class']] for o in retained),
        'range_factors':rates['range_factors'],'currency':rates.get('currency')}
    refresh_path_cost(part,route,select=False)


def refresh_path_cost(part,route,*,select=True):
    basis=route.get('path_cost_basis')
    if not basis:
        return
    from .planning import interval
    minutes=route['totals']['total_min']
    process=basis['retained_cost']+minutes/60*basis['machine_hourly']
    cost={'visibility':'project_owner_only','currency':basis['currency'],
          'source':'timed machine paths plus retained material and handling assumptions',
          'material':interval(basis['material'],basis),'process':interval(process,basis),
          'total':interval(basis['material']+process,basis)}
    route['owner_cost']=cost
    if select:
        variant=next((v for v in part.get('stock_variants',[]) if v.get('id')==route.get('stock_variant')),None)
        if variant:
            estimate=copy.deepcopy(variant.get('estimate') or {})
            estimate.update(minutes=interval(minutes+basis['retained_minutes'],basis),owner_cost=copy.deepcopy(cost),
                            machine_time_source='selected timed-path route')
            part['estimate']=estimate
