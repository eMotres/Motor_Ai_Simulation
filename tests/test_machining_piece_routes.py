"""Physical magazine-piece accounting and checked rest-machining contracts."""
import json
from pathlib import Path
from dataclasses import asdict

import numpy as np
import pytest

from motor_ai_sim.machining.catalogue import seed, select_cutters


def _planner():
    from motor_ai_sim.machining.planner import machine_routes
    return machine_routes


def test_turning_two_stages_one_insert():
    planner = _planner()
    operations = [dict(type='turning', machine='lathe', setup='T1', tool='insert-A',
                       catalogue_id='insert-A', cutting_min=2., removed_mm3=100.,
                       finished_area_mm2=20.)]
    rates = {'turning': {'finish_area_mm2_min': 20., 'radial_stock_left_mm': .2},
             'roughing': {'rest_skin_mm': .2}}
    staged = planner._annotate_stages(operations, rates)
    assert [op['stage'] for op in staged] == ['rough', 'finish']
    totals = planner.machine_totals(staged, seed()['machine'])
    assert totals['tool_count'] == 1
    assert totals['tool_allowance_min'] == 2.
    assert {slot for op in staged for slot in op['tool_slots']} == set(totals['physical_piece_slots'])


def test_multislot_turning_placeholder_remains_two_physical_inserts():
    planner = _planner()
    rows = [dict(type='turning', machine='lathe', setup='T1', tool=None,
                 cutting_min=1., stage='rough',
                 tool_slots=['unselected:external turning', 'unselected:boring']),
            dict(type='turning', machine='lathe', setup='T1', tool=None,
                 cutting_min=1., stage='finish',
                 tool_slots=['unselected:external turning', 'unselected:boring'])]
    totals = planner.machine_totals(rows, seed()['machine'])
    assert totals['tool_count'] == 2
    assert totals['rough_tool_count'] == 2 and totals['finish_tool_count'] == 2
    assert all(len(op['tool_slots']) == 2 and 'tool_piece_slot' not in op for op in rows)
    assert {slot for op in rows for slot in op['tool_slots']} == set(totals['physical_piece_slots'])


def test_small_shared_only_when_checked_narrow_place():
    planner = _planner()
    common = dict(machine='mill', setup='S1', tool='small-A', catalogue_id='small-A',
                  milling_selection=True, diameter_mm=2., cutting_min=1.)
    shared = [dict(common, stage=stage, small_place_checked=True)
              for stage in ('rough', 'finish')]
    totals = planner.machine_totals(shared, seed()['machine'])
    assert totals['tool_count'] == 1
    assert [op['tool_piece_slot'] for op in shared] == ['small-A:shared_small'] * 2
    assert all(op['operation_note'] == 'one small cutter for both' for op in shared)
    unproved = [dict(common, stage=stage) for stage in ('rough', 'finish')]
    assert planner.machine_totals(unproved, seed()['machine'])['tool_count'] == 2


def test_small_piece_finishes_open_surface_after_checked_narrow_precut():
    planner = _planner()
    base = dict(machine='mill', setup='S1', tool='small-A', catalogue_id='small-A',
                milling_selection=True, diameter_mm=2., cutting_min=1.)
    rows = [dict(base, stage='rough', small_place_checked=True),
            dict(base, stage='finish', small_place_checked=True),
            dict(base, stage='finish', small_place_checked=False)]
    total = planner.machine_totals(rows, seed()['machine'])
    assert total['tool_count'] == 1
    assert all(row['tool_piece_slot'] == 'small-A:shared_small' for row in rows)
    assert rows[-1]['small_place_checked'] is False


def test_large_rougher_and_finisher_are_distinct_pieces():
    planner = _planner()
    common = dict(machine='mill', setup='S1', tool='large-A', catalogue_id='large-A',
                  milling_selection=True, diameter_mm=12., cutting_min=1.)
    rows = [dict(common, stage='rough'), dict(common, stage='finish')]
    assert planner.machine_totals(rows, seed()['machine'])['tool_count'] == 2
    assert rows[1]['tool_piece_slot'] == 'large-A:finish'


def test_rest_pass_time_counts_width_and_depth_traversals():
    planner = _planner()
    # 120 mm3 across a 30 mm2 wall is an inferred 4 mm rest band.
    # A 10 mm deep band at 2 mm axial and 1 mm radial engagement needs
    # four width traversals by five depth traversals over 3 mm of path.
    result = planner._rest_pass_time(120., 30., 10., 1., 2., 60., 6.)
    assert result['width_mm'] == 4.
    assert result['path_mm'] == 3.
    assert result['width_passes'] == 4
    assert result['depth_passes'] == 5
    assert result['cutting_min'] == 1.


def test_checked_corner_route_finishes_every_assigned_surface(tmp_path):
    planner = _planner()
    catalogue = seed()
    cutters = select_cutters(catalogue, 'aluminium')
    large = next(tool for tool in cutters if tool.diameter == 12 and tool.corner_radius == 0)
    small = next(tool for tool in cutters if tool.diameter == 2 and tool.corner_radius == 0)
    records = [asdict(large), asdict(small)]
    setup = {'id': 'S1', 'direction': [0, 0, 1],
             'cutter_coverage': [{'cutter': tool.name} for tool in (large, small)]}
    check = {'catalogue_snapshot': catalogue, 'input': {'cutters': records},
             'setups': [setup], 'turning': {'axis': [0, 0, 1], 'axis_origin_mm': [0, 0, 0]},
             'declared_threads': []}
    faces = [{'face': 1, 'type': 'Plane', 'normal': [0, 0, 1]},
             {'face': 2, 'type': 'Cylinder', 'internal': True, 'radius_mm': 1.,
              'axis': [0, 0, 1], 'axis_origin_mm': [0, 0, 0], 'u_span_rad': np.pi / 2}]
    witnesses = {'faces': np.array([1, 2]), 'areas': np.array([1000., 1.]),
                 'cutter': np.array([0, 1]), 'setup': np.array([0, 0])}
    np.savez(tmp_path / 'tool_reach.npz', **{'0_0': np.packbits([True, False]),
                                          '0_1': np.packbits([True, True])})
    data = {'stock_variants': [{'id': 'box_milling', 'stock': {'turned_faces': []},
                                'route': [], 'estimate': {'milling_removed_volume_mm3': 100000.}}],
            'process_tools': records, 'issues': [], 'regions': []}
    rates_path = Path(__file__).parents[1] / 'src/motor_ai_sim/machining/default_rates.json'
    rates = json.loads(rates_path.read_text())
    rates['machine'] = catalogue['machine']
    result = planner.add_machine_routes(data, check, {'faces': faces}, witnesses, tmp_path, rates)
    route = next(item for item in result['machine_routes'] if item['id'] == 'mill')
    assert sum(op.get('finished_area_mm2') or 0 for op in route['operations']) == 1001.
    assert sum(op.get('removed_mm3') or 0 for op in route['operations']) == pytest.approx(100000.)
    assert all(op['ae_mm'] <= .3 * op['diameter_mm'] + 1e-9
               for op in route['operations'] if op.get('rest_removed_mm3'))
