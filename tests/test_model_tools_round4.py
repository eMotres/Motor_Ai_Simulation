import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / 'model_tools.py'
if not SOURCE.exists():
    SOURCE = HERE.parent / 'src/motor_ai_sim/machining/model_tools.py'
spec = importlib.util.spec_from_file_location('round4_model_tools', SOURCE)
model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(model)


def test_catalogue_article_is_one_piece_across_stages_and_legacy_slots():
    ops = [
        {'catalogue_id': 'A', 'stage': 'rough', 'tool_slots': ['A:rough']},
        {'catalogue_id': 'A', 'stage': 'finish', 'tool_slots': ['A:finish']},
        {'stage': 'rough', 'tool_slots': ['B:rough']},
        {'stage': 'finish', 'tool_slots': ['B:finish']},
        {'required_tool': True, 'tool_slots': ['required:drill:3']},
        {'required_tool': True, 'tool_slots': ['required:drill:4']},
    ]
    assert model._piece_slots(ops) == frozenset({'A', 'B', 'required:drill:3', 'required:drill:4'})


def _candidate(ids, time):
    return {'operations': [{'catalogue_id': i, 'machine': 'mill', 'type': 'milling', 'stage': 'rough'} for i in ids],
            'totals': {'total_min': time, 'complete': True}, 'coverage_complete': True}


def test_part_minimum_then_model_union_then_time_with_cap():
    parts = [
        {'id': 'p1', 'selected_machine_route': 'mill', 'machine_routes': [
            {'id': 'mill', 'feasible': True, 'totals': {'total_min': 100}, 'fastest_checked_machine_min': 100,
             'candidate_frontier': [_candidate(['A'], 110), _candidate(['B'], 100),
                                    _candidate(['C'], 116)]}]},
        {'id': 'p2', 'selected_machine_route': 'mill', 'machine_routes': [
            {'id': 'mill', 'feasible': True, 'totals': {'total_min': 100}, 'fastest_checked_machine_min': 100,
             'candidate_frontier': [_candidate(['A'], 105), _candidate(['D'], 100),
                                    _candidate(['D', 'E'], 101)]}]},
    ]
    result = model.select_model_routes(parts)
    assert result['physical_piece_slots'] == ['A']
    assert result['physical_piece_count'] == 1
    assert result['machine_min'] == 215
    assert [part['cutter_selection']['selected_piece_count'] for part in parts] == [1, 1]
    assert all(part['cutter_selection']['growth_pct'] <= 15 for part in parts)


def test_common_list_counts_one_article_and_records_both_stages():
    parts = [{'id': 'p', 'name': 'part', 'selected_machine_route': 'mill',
              'machine_routes': [{'id': 'mill', 'operations': [
                  {'catalogue_id': 'A', 'tool': 'A', 'stage': 'rough', 'tool_slots': ['A:rough']},
                  {'catalogue_id': 'A', 'tool': 'A', 'stage': 'finish', 'tool_slots': ['A:finish']},
              ]}]}]
    rows = model.build_common_list(parts, {'tools': [{'id': 'A', 'maker': 'M', 'article': 'a'}]})
    assert rows[0]['pieces'] == 1
    assert rows[0]['physical_piece_slots'] == ['A']
    assert rows[0]['stages'] == ['rough', 'finish']
    assert rows[0]['uses'] == [{'part_id': 'p', 'stage': 'finish'}, {'part_id': 'p', 'stage': 'rough'}]


def test_slower_process_can_win_with_fewer_pieces_inside_global_cap():
    parts = [{'id': 'p', 'selected_machine_route': 'mill', 'machine_routes': [
        {'id': 'mill', 'feasible': True, 'totals': {'total_min': 100},
         'candidate_frontier': [_candidate(['A', 'B'], 100)]},
        {'id': 'lathe_mill', 'feasible': True, 'totals': {'total_min': 110},
         'candidate_frontier': [_candidate(['C'], 110), _candidate(['D'], 116)]},
    ]}]
    result = model.select_model_routes(parts)
    assert parts[0]['selected_machine_route'] == 'lathe_mill'
    assert result['physical_piece_slots'] == ['C']
    assert abs(parts[0]['cutter_selection']['time_limit_min'] - 115) < 1e-8


def test_cross_route_time_breaks_tie_after_piece_and_union():
    parts = [{'id': 'p', 'selected_machine_route': 'mill', 'machine_routes': [
        {'id': 'mill', 'feasible': True, 'totals': {'total_min': 100},
         'candidate_frontier': [_candidate(['A'], 105)]},
        {'id': 'lathe_mill', 'feasible': True, 'totals': {'total_min': 110},
         'candidate_frontier': [_candidate(['A'], 110)]},
    ]}]
    model.select_model_routes(parts)
    assert parts[0]['selected_machine_route'] == 'mill'


def test_time_cap_reports_cheapest_smaller_piece_witness_and_cost():
    parts = [{'id': 'p', 'selected_machine_route': 'mill', 'machine_routes': [
        {'id': 'mill', 'feasible': True, 'totals': {'total_min': 100},
         'candidate_frontier': [_candidate(['A', 'B'], 100)],
         'time_cap_rejections': [{'physical_piece_slots': ['C'], 'tool_count': 1,
                                  'total_min': 120}]},
    ]}]
    model.select_model_routes(parts)
    rejection = parts[0]['cutter_selection']['time_cap_rejections'][0]
    assert rejection['piece_count'] == 1
    assert rejection['machine_min'] == 120
    assert abs(rejection['additional_min'] - 5) < 1e-8
    assert abs(rejection['growth_pct'] - 20) < 1e-8
