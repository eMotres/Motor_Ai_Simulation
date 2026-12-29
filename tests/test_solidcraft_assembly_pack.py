"""Assembly snapshot, placement, and linked-body command regressions."""
import hashlib
import json
import math
from pathlib import Path

import pytest

from motor_ai_sim.cad import solidcraft_assembly as A
from motor_ai_sim.cad import solidcraft_build as B
from motor_ai_sim.cad import solidcraft_queue as Q


ZERO = {"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]}


def _mat_axis(axis, angle, translation):
    x, y, z = axis
    c, s = math.cos(angle), math.sin(angle)
    return [[c + x*x*(1-c), x*y*(1-c)-z*s, x*z*(1-c)+y*s, translation[0]],
            [y*x*(1-c)+z*s, c+y*y*(1-c), y*z*(1-c)-x*s, translation[1]],
            [z*x*(1-c)-y*s, z*y*(1-c)+x*s, c+z*z*(1-c), translation[2]], [0, 0, 0, 1]]


@pytest.mark.parametrize("angles", [[0, 0, 0], [90, 45, 180], [180, 0, 0], [0, 180, 0], [0, 0, 180], [0, 180, 90], [0, 179.99999, 0], [45, 70, 179.99999], [-30, 180, 65]])
def test_axis_angle_rebuilds_xyz_matrix(angles):
    m = A.matrix({"position_mm": [4, -2, 8], "rotation_deg": angles})
    axis, angle = A.axis_angle(m)
    actual = _mat_axis(axis, angle, [4, -2, 8])
    for row, expected in zip(actual, m):
        assert row == pytest.approx(expected, abs=1e-6)


def test_nested_placement_is_product_in_xyz_order():
    first = A.matrix({"position_mm": [10, 0, 0], "rotation_deg": [0, 0, 90]})
    second = A.matrix({"position_mm": [5, 0, 0], "rotation_deg": [90, 0, 0]})
    result = A.multiply(first, second)
    assert [row[3] for row in result[:3]] == pytest.approx([10, 5, 0])
    axis, angle = A.axis_angle(result)
    for got, want in zip(_mat_axis(axis, angle, [10, 5, 0]), result):
        assert got == pytest.approx(want, abs=1e-8)


def test_xyz_order_matches_independent_axis_products():
    angles = [30, 45, 70]
    rows = [
        _mat_axis([1, 0, 0], math.radians(angles[0]), [0, 0, 0]),
        _mat_axis([0, 1, 0], math.radians(angles[1]), [0, 0, 0]),
        _mat_axis([0, 0, 1], math.radians(angles[2]), [0, 0, 0]),
    ]
    expected = [[sum(rows[0][i][k] * rows[1][k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    expected = [[sum(expected[i][k] * rows[2][k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    actual = A.matrix({"position_mm": [0, 0, 0], "rotation_deg": angles})
    for got, want in zip(actual, expected):
        assert got == pytest.approx(want, abs=1e-12)


def _version(models, model, number, parts=None, content=b'{}', projects=('project-one',)):
    d = models / model
    d.mkdir(parents=True, exist_ok=True)
    (d / 'model.json').write_text(json.dumps({"id": model, "projects": projects}))
    path = d / f'v{number:04d}.sc'
    path.write_bytes(content)
    sha = hashlib.sha256(content).hexdigest()
    meta = {"sha256": sha}
    if parts is not None:
        meta.update(parts=parts, assembly_sha256=A.digest(sha, parts))
    path.with_suffix('.meta.json').write_text(json.dumps(meta))
    return path


def _ref(model, version=1, project='project-one', place=ZERO):
    return {"project_id": project, "model_id": model, "version": version, "place": place}


def test_snapshot_verifies_all_nested_sources_and_stages_json_and_sc(tmp_path):
    models, temp = tmp_path / 'models', tmp_path / 'job'
    temp.mkdir()
    _version(models, 'prj-leaf', 1, content=b'PK\x03\x04')
    _version(models, 'prj-child', 2, [_ref('prj-leaf')])
    _version(models, 'prj-root', 3, [_ref('prj-child', 2)])
    meta, pins = A.snapshot(models, 'prj-root', 3, temp)
    assert meta['assembly_sha256']
    assert [p['version'] for p in pins] == [2, 1]
    assert [p['path'].suffix for p in pins] == ['.json', '.sc']
    assert len({p['path'] for p in pins}) == 2
    for pin in pins:
        assert hashlib.sha256(pin['path'].read_bytes()).hexdigest() == pin['sha256']
    (models / 'prj-leaf' / 'v0001.sc').write_bytes(b'changed')
    with pytest.raises(ValueError, match='hash mismatch'):
        A.snapshot(models, 'prj-root', 3, temp)


def test_snapshot_rejects_bad_digest_reference_and_limits(tmp_path):
    models, temp = tmp_path / 'models', tmp_path / 'job'
    temp.mkdir()
    _version(models, 'prj-leaf', 1)
    _version(models, 'prj-root', 1, [_ref('prj-leaf', project='hidden-project')])
    with pytest.raises(ValueError, match='project mismatch'):
        A.snapshot(models, 'prj-root', 1, temp)
    _version(models, 'prj-root', 1, [_ref('prj-leaf')] * (A.MAX_DIRECT_PARTS + 1))
    with pytest.raises(ValueError, match='parts'):
        A.snapshot(models, 'prj-root', 1, temp)
    _version(models, 'prj-root', 1, [_ref('prj-root')])
    with pytest.raises(ValueError, match='nesting'):
        A.snapshot(models, 'prj-root', 1, temp)


def test_snapshot_enforces_depth_and_instance_limits(tmp_path):
    models, temp = tmp_path / 'models', tmp_path / 'job'
    temp.mkdir()
    for n in range(A.MAX_DEPTH + 2, 0, -1):
        parts = [_ref(f'prj-{n+1}')] if n < A.MAX_DEPTH + 2 else []
        _version(models, f'prj-{n}', 1, parts)
    with pytest.raises(ValueError, match='nesting'):
        A.snapshot(models, 'prj-1', 1, temp)
    _version(models, 'prj-leaf', 1)
    _version(models, 'prj-branch', 1, [_ref('prj-leaf')] * A.MAX_DIRECT_PARTS)
    _version(models, 'prj-root', 1, [_ref('prj-branch')] * 5)
    with pytest.raises(ValueError, match='instances'):
        A.snapshot(models, 'prj-root', 1, temp)


def test_pack_commands_name_and_detach_only_generated_pins(tmp_path, monkeypatch):
    made = {}
    monkeypatch.setattr(B, 'export', lambda source, outs, extra, cli, script: made.update(json.loads(Path(script).read_text())))
    own = tmp_path / 'own.json'
    own.write_text(json.dumps({"components": [{"name": "Motor v16"}]}))
    (tmp_path / 'pin.json').write_text('{"features":[]}')
    pin = {"path": tmp_path / 'pin.json', "title": "Motor", "version": 16,
           "matrix": A.matrix({"position_mm": [7, 0, 0], "rotation_deg": [0, 0, 90]})}
    B._pack_commands(own, tmp_path / 'whole.sc', [pin, pin], None)
    commands = made['commands']
    assert [x['command'] for x in commands] == [
        'component.insert_design', 'component.activate', 'component.break_link', 'component.activate'] * 2 + ['file.save_as']
    assert commands[0]['params']['angle'] == '90 deg'
    assert commands[0]['params']['name'] == 'Motor v16 #2'
    assert commands[2]['params']['component'] == commands[0]['params']['name']
    assert commands[4]['params']['name'] == 'Motor v16 #3'
    assert commands[6]['params']['component'] == commands[4]['params']['name']
    assert all(commands[i]['params']['component'] == 'root' for i in (1, 3, 5, 7))
    assert commands[-1]['params']['linked_bodies'] is True
    B._pack_commands(own, tmp_path / 'open.sc', [], None)
    assert len(made['commands']) == 1 and 'linked_bodies' not in made['commands'][0]['params']


def test_whole_manifest_uses_verified_snapshot_and_linked_command(tmp_path, monkeypatch):
    models, temp, out = tmp_path / 'models', tmp_path / 'job', tmp_path / 'out'
    temp.mkdir()
    _version(models, 'prj-pin', 1, content=b'{"features":[]}')
    source = _version(models, 'prj-root', 1, [_ref('prj-pin')], content=b'{"features":[],"name":"root"}')
    commands = []
    def fake_export(source_path, outputs, extra, cli, script):
        commands.extend(json.loads(Path(script).read_text())['commands'])
        Path(commands[-1]['params']['path']).write_bytes(b'packed linked bodies')
    monkeypatch.setattr(B, 'export', fake_export)
    monkeypatch.setattr(B.SC, 'version', lambda cli: '0.75.0')
    record = B.pack_whole(str(source), str(out), str(models), 'prj-root', 'v0001.sc')
    assert record['pins'] == [{k: record['pins'][0][k] for k in ('project_id', 'model_id', 'version', 'sha256', 'assembly_sha256')}]
    assert record['pins'][0]['version'] == 1
    assert record['source_sha256'] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert record['assembly_sha256'] == json.loads(source.with_suffix('.meta.json').read_text())['assembly_sha256']
    assert [row['command'] for row in commands if row['command'] == 'component.break_link'] == ['component.break_link']
    assert record['packing_revision'] == 2
    assert (out / 'whole.sc').read_bytes() == b'packed linked bodies'


def test_whole_queue_and_retry_are_isolated(tmp_path):
    models, out = tmp_path / 'models', tmp_path / 'out'
    _version(models, 'prj-root', 1, [])
    assert Q.to_whole(models, out) == [('prj-root', 'v0001.sc')]
    d = Q.folder(out, 'prj-root', 'v0001.sc')
    d.mkdir(parents=True)
    (d / 'whole.json').write_text(json.dumps({"state": "failed"}))
    (d / 'open.json').write_text(json.dumps({"state": "done"}))
    assert Q.to_whole(models, out) == []
    Q.main(['retry', 'prj-root', 'v0001.sc', '--models', str(models), '--out', str(out)])
    assert Q.to_whole(models, out) == [('prj-root', 'v0001.sc')]
    assert not (d / 'open.json').exists()


def test_old_linked_whole_is_queued_once_for_new_packing_revision(tmp_path):
    models, out = tmp_path / 'models', tmp_path / 'out'
    _version(models, 'prj-root', 1, [])
    d = Q.folder(out, 'prj-root', 'v0001.sc')
    d.mkdir(parents=True)
    record = d / 'whole.json'
    record.write_text(json.dumps({'state': 'done'}))
    assert Q.to_whole(models, out) == [('prj-root', 'v0001.sc')]
    record.write_text(json.dumps({'state': 'done', 'packing_revision': 2}))
    assert Q.to_whole(models, out) == []
    record.write_text(json.dumps({'state': 'failed'}))
    assert Q.to_whole(models, out) == []


def test_whole_failure_preserves_open_and_render_files(tmp_path, monkeypatch):
    models, out = tmp_path / 'models', tmp_path / 'out'
    _version(models, 'prj-root', 1, [])
    d = Q.folder(out, 'prj-root', 'v0001.sc')
    d.mkdir(parents=True)
    for name in ('open.sc', 'open.json', 'view.glb', 'manifest.json'):
        (d / name).write_bytes(name.encode())
    monkeypatch.setattr(Q, '_run', lambda cmd, limit, env: (1, 'failed command'))
    record = Q.pack_one(models, out, 'prj-root', 'v0001.sc', whole=True)
    assert record['state'] == 'failed' and not (d / 'whole.sc').exists()
    for name in ('open.sc', 'open.json', 'view.glb', 'manifest.json'):
        assert (d / name).read_bytes() == name.encode()


def test_whole_interruption_limit_and_timeout(tmp_path, monkeypatch):
    models, out = tmp_path / 'models', tmp_path / 'out'
    _version(models, 'prj-root', 1, [])
    d = Q.folder(out, 'prj-root', 'v0001.sc')
    d.mkdir(parents=True)
    (d / 'whole.json').write_text(json.dumps({'state': 'building', 'interrupted': Q.MAX_INTERRUPTED - 1}))
    assert Q.pack_one(models, out, 'prj-root', 'v0001.sc', whole=True)['state'] == 'failed'
    (d / 'whole.json').unlink()
    monkeypatch.setattr(Q, '_run', lambda cmd, limit, env: (None, ''))
    assert 'stopped after' in Q.pack_one(models, out, 'prj-root', 'v0001.sc', whole=True)['message']


def test_whole_queue_publishes_once_and_keeps_two_newest(tmp_path, monkeypatch):
    monkeypatch.setattr(Q, 'KEEP_PACKED', 2)          # the rule is tested with two; the worker keeps six
    models, out = tmp_path / 'models', tmp_path / 'out'
    for version in (1, 2, 3):
        _version(models, 'prj-root', version, [])
    assert Q.to_whole(models, out) == [('prj-root', 'v0003.sc')]
    def fake_run(cmd, limit, env):
        target = Path(cmd[4])
        target.mkdir(parents=True, exist_ok=True)
        (target / 'whole.sc').write_bytes(b'packed')
        (target / 'whole.json').write_text(json.dumps({'source_sha256': 'a' * 64, 'assembly_sha256': 'b' * 64,
                                                      'pins': [], 'sha256': hashlib.sha256(b'packed').hexdigest(),
                                                      'program': '0.75.0', 'packing_revision': 2}))
        return 0, ''
    monkeypatch.setattr(Q, '_run', fake_run)
    for version in (1, 2, 3):
        rec = Q.pack_one(models, out, 'prj-root', f'v{version:04d}.sc', whole=True)
        assert rec['state'] == 'done' and rec['pins'] == []
    assert [(out / 'prj-root' / f'v{version:04d}' / 'whole.sc').exists() for version in (1, 2, 3)] == [False, True, True]
    assert Q.to_whole(models, out) == []


def test_whole_accepts_exact_depth_and_instance_boundaries(tmp_path):
    models, temp = tmp_path / 'models', tmp_path / 'job'
    temp.mkdir()
    for number in range(A.MAX_DEPTH + 1, 0, -1):
        parts = [_ref(f'prj-{number+1}')] if number <= A.MAX_DEPTH else []
        _version(models, f'prj-{number}', 1, parts)
    assert len(A.snapshot(models, 'prj-1', 1, temp)[1]) == A.MAX_DEPTH
    _version(models, 'prj-leaf', 1)
    _version(models, 'prj-branch', 1, [_ref('prj-leaf')] * 63)
    _version(models, 'prj-root', 1, [_ref('prj-branch')] * 4)
    assert len(A.snapshot(models, 'prj-root', 1, temp)[1]) == A.MAX_INSTANCES


def test_whole_stop_clears_its_record_and_keeps_own_pack(tmp_path, monkeypatch):
    models, out = tmp_path / 'models', tmp_path / 'out'
    source = _version(models, 'prj-root', 1, [])
    before = source.read_bytes()
    folder = Q.folder(out, 'prj-root', 'v0001.sc')
    folder.mkdir(parents=True)
    (folder / 'open.sc').write_bytes(b'own')
    (folder / 'open.json').write_text('{"state":"done"}')
    def stopped(*args):
        raise SystemExit(0)
    monkeypatch.setattr(Q, '_run', stopped)
    with pytest.raises(SystemExit):
        Q.pack_one(models, out, 'prj-root', 'v0001.sc', whole=True)
    assert not (folder / 'whole.json').exists()
    assert (folder / 'open.sc').read_bytes() == b'own'
    assert json.loads((folder / 'open.json').read_text()) == {'state': 'done'}
    assert source.read_bytes() == before
    assert Q.to_whole(models, out) == [('prj-root', 'v0001.sc')]


def test_whole_pass_follows_own_pack(tmp_path, monkeypatch):
    order = []
    monkeypatch.setattr(Q, 'todo', lambda *args, **kwargs: [])
    pending = iter([[('prj-root', 'v0001.sc')], []])
    monkeypatch.setattr(Q, 'to_pack', lambda *args: next(pending, []))
    monkeypatch.setattr(Q, 'to_whole', lambda *args: [('prj-root', 'v0001.sc')])
    def packed(*args, **kwargs):
        order.append('whole' if kwargs.get('whole') else 'open')
        return {'state': 'done', 'message': ''}
    monkeypatch.setattr(Q, 'pack_one', packed)
    Q.one_pass(tmp_path / 'models', tmp_path / 'out')
    assert order == ['open', 'whole']
