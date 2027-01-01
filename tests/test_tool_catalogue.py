"""Catalogue facts and storage contracts; no CAD or numerical worker needed."""
import copy
import json

import pytest

from motor_ai_sim.machining.catalogue import active, digest, seed, snapshot, validate
from motor_ai_sim.machining.parts import normalize, propose
from motor_ai_sim.machining.storage import atomic_json, public_part


def test_published_inventory_has_sources_and_requested_radius_tools():
    catalogue = seed()
    assert 60 <= len(catalogue['tools']) <= 90
    assert validate(catalogue) == catalogue
    rows = {r['article']: r for r in catalogue['tools']}
    assert (rows['8556090']['diameter_mm'], rows['8556090']['corner_radius_mm']) == (4, 1)
    assert (rows['8556060']['diameter_mm'], rows['8556060']['corner_radius_mm']) == (3, .5)
    assert rows['8750205']['diameter_mm'] == 2.05
    # OSG List 6300, catalogue p.91: EDP 8670500, D5, FL28, L66, shank6.
    assert tuple(rows['8670500'][key] for key in ('diameter_mm', 'flute_length_mm', 'overall_length_mm', 'shank_mm')) == (5, 28, 66, 6)
    assert rows['8331000']['pitch_mm'] == .75
    assert rows['3420.00000']['diameter_mm'] == 34
    assert rows['3220.50000']['diameter_mm'] == 28
    assert rows['3220.50000']['thread'] != rows['3420.00000']['thread']
    for row in rows.values():
        assert row['maker'] and row['article'] and row['source_url'].startswith('https://')
        assert row['checked_on'] == '2026-12-31'
        if row.get('vc_m_min') is not None or row.get('fz_mm') is not None:
            assert row['cutting_source_url'] and row['feed_material']


@pytest.mark.parametrize('key,value', [
    ('diameter_mm', float('nan')), ('diameter_mm', True), ('diameter_mm', -1),
    ('teeth', 2.5), ('enabled', 'false'), ('article', '  '),
    ('source_url', 'javascript:alert(1)'), ('source_url', 'https://user:pass@example.invalid/'),
    ('checked_on', '2026-02-31'), ('id', '../outside'), ('kind', 'made-up'),
])
def test_bad_tool_inputs_are_rejected(key, value):
    catalogue = seed()
    catalogue['tools'][0][key] = value
    with pytest.raises(ValueError):
        validate(catalogue)


def test_unknown_fields_duplicate_ids_and_invalid_machine_rejected():
    for update in ('duplicate', 'unknown', 'rpm', 'force'):
        catalogue = seed()
        if update == 'duplicate': catalogue['tools'].append(copy.deepcopy(catalogue['tools'][0]))
        if update == 'unknown': catalogue['companies'] = {'foreign': {}}
        if update == 'rpm': catalogue['machine']['rpm_min'] = 25000
        if update == 'force': catalogue['machine']['specific_cutting_force_N_mm2'] = {'steel': -1}
        with pytest.raises(ValueError): validate(catalogue)


def test_active_material_and_toggle_do_not_rewrite_published_values():
    catalogue = seed()
    first = catalogue['tools'][0]
    first['enabled'] = False
    original = copy.deepcopy(catalogue)
    assert first['id'] not in {r['id'] for r in active(catalogue, '6061')}
    assert all(r['material_group'] in ('aluminium', 'both') for r in active(catalogue, '6061'))
    assert all(r['material_group'] in ('steel', 'both') for r in active(catalogue, 'stainless steel'))
    with pytest.raises(ValueError): active(catalogue, 'unidentified alloy')
    assert catalogue == original


def test_one_common_snapshot_and_revision_changes(tmp_path):
    a = seed()
    assert snapshot(tmp_path) == a
    a['tools'][0]['enabled'] = False
    atomic_json(tmp_path / 'tools.json', {'revision':digest(a),'catalogue':a})
    assert snapshot(tmp_path) == a
    result=snapshot(tmp_path);result['tools'].clear()
    assert snapshot(tmp_path) == a
    assert digest(a) != digest(seed())
    assert digest(a) == digest(json.loads(json.dumps(a)))
    atomic_json(tmp_path / 'tools.json', {'revision':'stale','catalogue':a})
    with pytest.raises(ValueError,match='revision'):snapshot(tmp_path)


def test_prices_are_removed_without_losing_dimensions():
    catalogue = seed()
    catalogue['tools'][0]['price'] = 12.5
    projected = public_part(catalogue, False)
    assert 'price' not in projected['tools'][0]
    assert projected['tools'][0]['diameter_mm'] == catalogue['tools'][0]['diameter_mm']
    assert public_part(catalogue, True)['tools'][0]['price'] == 12.5


@pytest.mark.parametrize('name', ['Shaft seal 30x52x7', 'O-ring 30x2', 'O ring 20x1',
                                  'O-rings', 'Seals', 'Inserts', 'Bearing 6002', 'Thread insert M3', 'Connector body'])
def test_purchased_part_cannot_be_forced_into_machining(name):
    chosen = normalize({name: {'machined': True, 'material': 'steel'}})
    assert chosen[name]['machined'] is False
    assert name not in propose([{'name': name, 'material': 'steel', 'volume_mm3': 20}])


def test_own_bearing_cap_and_shaft_are_still_selectable():
    chosen = normalize({n: {'machined': True, 'material': 'steel'} for n in ('Bearing cap', 'Test shaft')})
    assert all(row['machined'] for row in chosen.values())
