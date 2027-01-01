"""Animation sidecars obey existing project/generation and money boundaries."""
import json

import pytest

from motor_ai_sim.machining.process.artifact import copy_artifact, describe_artifact, read_artifact
from motor_ai_sim.machining.storage import atomic_json
from tests.test_project_machining_api import api  # Shared isolated fixture, no live API.


def install(api):
    client, root, result, key = api
    folder = root / 'prj-test/v0002/generations' / result['generation'] / 'parts' / key
    value = {'schema_version': 1, 'is_nc_program': False, 'operations': [],
             'stock': {'valid': False}, 'owner_cost': 12}
    atomic_json(folder / 'process.json', value)
    record = json.loads((folder / 'part.json').read_text())
    record['process'] = describe_artifact(folder)
    atomic_json(folder / 'part.json', record)
    url = f'/api/projects/p1/machining/prj-test/v0002/{key}/process.json'
    return client, folder, record, url, result


def test_process_lazy_get_is_project_scoped_and_price_filtered(api):
    client, _, _, url, result = install(api)
    response = client.get(url, params={'result_sha256': result['result_sha256']})
    assert response.status_code == 200
    assert 'owner_cost' not in response.json()
    assert client.get(url, headers={'x-role': 'admin'}).json()['owner_cost'] == 12
    assert client.get(url.replace('/p1/', '/p2/')).status_code == 404
    assert client.get(url, headers={'x-role': 'oem'}).status_code == 404
    assert client.get(url, params={'result_sha256': 'stale'}).status_code == 409


def test_old_part_has_no_process_endpoint(api):
    client, _, _, key = api
    assert client.get(f'/api/projects/p1/machining/prj-test/v0002/{key}/process.json').status_code == 404


def test_changed_process_bytes_are_rejected(api):
    client, folder, _, url, _ = install(api)
    (folder / 'process.json').write_text('{}')
    assert client.get(url).status_code == 404


def test_worker_copy_keeps_hash_and_legacy_noop(api, tmp_path):
    _, folder, record, _, _ = install(api)
    destination = tmp_path / 'generation'
    destination.mkdir()
    copy_artifact(folder, destination, record)
    assert read_artifact(destination, record['process']) == (folder / 'process.json').read_bytes()
    copy_artifact(folder, tmp_path / 'absent', {})
    assert not (tmp_path / 'absent').exists()


def test_process_exactly_three_million_bytes_is_refused(tmp_path):
    (tmp_path / 'process.json').write_bytes(b' ' * 3_000_000)
    with pytest.raises(ValueError, match='size limit'):
        describe_artifact(tmp_path)


def test_process_sources_participate_in_engine_cache(monkeypatch):
    from motor_ai_sim.machining import worker
    original = worker.file_hash
    before = worker.engine_hash()
    monkeypatch.setattr(worker, 'file_hash', lambda p: 'changed' if p.parent.name == 'process' else original(p))
    assert worker.engine_hash() != before
