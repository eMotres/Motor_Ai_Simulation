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
    from ..model_tools import select_model_routes
    from ..process.fixed_strategy import PathBudgetExceeded
    updated=copy.deepcopy(part)
    cache={}
    reference_cache={} if reference_cache is None else reference_cache
    evidence=[]
    candidates=[(r['id'],i,c) for r in updated.get('machine_routes',[]) if r.get('feasible')
                for i,c in enumerate(r.get('candidate_frontier') or [r])]
    fastest=sorted(candidates,key=lambda row:row[2]['totals']['total_min'])[:2]
    fewest=min(candidates,key=lambda row:(row[2]['totals']['tool_count'],row[2]['totals']['total_min'])) if candidates else None
    selected={(r,i) for r,i,_ in fastest+([fewest] if fewest else [])}
    priority={key:n for n,key in enumerate(dict.fromkeys((r,i) for r,i,_ in fastest+([fewest] if fewest else [])))}
    deadline=time.perf_counter()+120.  # reserve the rest of the 4-minute budget for final replay/checking
    route_order=sorted(updated.get('machine_routes',[]),key=lambda r:min(
        [rank for (rid,_),rank in priority.items() if rid==r['id']],default=99))
    for route in route_order:
        if not route.get('feasible'):
            continue
        measured=[]
        skipped=[]
        ranked=sorted(enumerate(route.get('candidate_frontier') or [route]),key=lambda row:priority.get((route['id'],row[0]),99))
        for index,candidate in ranked:
            if (route['id'],index) not in selected:
                continue
            item=copy.deepcopy(candidate)
            order_milling_stages(item['operations'])
            if any(o.get('type') in ('roughing','milling') for o in item['operations']):
                trial=copy.deepcopy(part)
                chosen=next(r for r in trial['machine_routes'] if r['id']==route['id'])
                chosen['operations']=copy.deepcopy(item['operations'])
                chosen['totals']=copy.deepcopy(item['totals'])
                trial.update(selected_machine_route=route['id'],fixed_strategies=True,
                             _strategy_timing_only=True,_strategy_path_cache=cache,
                             _strategy_reference_cache=reference_cache,_prune_empty_strategy_operations=True,
                             _strategy_deadline=deadline)
                started=time.perf_counter()
                try:
                    evaluate(trial)
                except PathBudgetExceeded:
                    skipped.append(index)
                    evidence.append({'route':route['id'],'candidate':index,
                        'seconds':time.perf_counter()-started,'status':'path build budget exceeded'})
                    if progress:
                        progress(evidence)
                    continue
                if any(not o.get('path_time_source') for o in chosen['operations'] if o.get('type') in ('roughing','milling')):
                    raise ValueError('Route timing requires every milling operation to have a built path')
                evidence.append({'route':route['id'],'candidate':index,'seconds':time.perf_counter()-started,
                                 'minutes':chosen['totals']['total_min']})
                if progress:
                    progress(evidence)
                item['operations']=chosen['operations'];item['totals']=chosen['totals']
                item['time_source']='timed milling paths; unchanged ancillary operations'
                item['optimality_proven']=False
            measured.append(item)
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
    updated['path_route_timing']={'scope':'At most three retained candidates: planner two fastest plus fewest tools; automatic path times select within this bounded scope.',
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
