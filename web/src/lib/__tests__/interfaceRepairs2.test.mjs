// Faults of the design review of 2026-12-26, second part: numbers, times and names as people read them.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { nearAxis } from '../nearAxis.ts';
import { stampText } from '../stampText.ts';
import { shownDiff } from '../saveRefusal.ts';
import { sheetKeysOf } from '../sheetWrite.ts';
import { textWidth } from '../textWidth.ts';
import { routeWires } from '../../components/diagram/routeWires.ts';
import { arrange } from '../../components/diagram/diagramLayout.ts';
import { comparisonRankGroup } from '../../modules/development/comparisonRows.ts';
import { rankedGroups } from '../../components/compare/comparisonModel.ts';

const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), 'utf8');

test('the torque axis stands around the values, with round ticks', () => {
  assert.deepEqual(nearAxis([3.1, 3.18, 3.26]), { domain: [3.1, 3.3], ticks: [3.1, 3.15, 3.2, 3.25, 3.3], digits: 2 });
  for (const v of [[3.1, 3.26], [-0.4, 0.4], [1000, 1040], [0.001, 0.0012], [-3.26, -3.1], [5, 5], [0, 0]]) {
    const a = nearAxis(v);
    assert.ok(a.domain[0] <= Math.min(...v) && a.domain[1] >= Math.max(...v) && a.domain[1] > a.domain[0], String(v));
    assert.ok(a.ticks.length >= 2 && a.ticks.length <= 7, `${v}: ${a.ticks}`);
    assert.equal(new Set(a.ticks.map((x) => x.toFixed(a.digits))).size, a.ticks.length, `ticks read alike: ${a.ticks}`);
  }
  assert.equal(nearAxis([]), null);
  assert.equal(nearAxis([NaN]), null);
});

test('a flat torque is not drawn as a wave', () => {
  const a = nearAxis([5, 5.0001]);
  assert.ok(0.0001 / (a.domain[1] - a.domain[0]) < 0.02, `${a.domain}`);
});

test('a time stamp of the machine is written as people write a time', () => {
  const s = stampText('2026-12-26T09:14:03.123456+00:00', 'en-GB', 'UTC');
  assert.match(s, /26 Dec 2026.*09:14/);
  assert.ok(!/T|\.\d{3}|\+00/.test(s));
  assert.equal(stampText('yesterday'), 'yesterday');
  assert.equal(stampText(null), '');
});

test('"Not saved" names the parameter and rounds; the sheet still gets the exact value', () => {
  const nameOf = (k) => ({ slot_depth: { label: 'Slot depth', unit: 'mm' } })[k];
  const line = 'slot_depth: 12 -> 12.950000000000001';
  assert.equal(shownDiff(line, nameOf), 'Slot depth: 12 → 12.95 mm');
  assert.deepEqual(sheetKeysOf([line]), { slot_depth: 12.950000000000001 });
  assert.equal(shownDiff('tooth2_width: 3.1 -> 3.2'), 'tooth2 width: 3.1 → 3.2');
  assert.equal(shownDiff('air_gap: 0.5 -> 0.50004', nameOf), 'air gap: 0.5 → 0.50004', 'two values never read the same');
  assert.equal(shownDiff('connection: 4S -> 2S'), 'connection: 4S → 2S');
  assert.equal(shownDiff('something odd'), 'something odd');
});

test('a long name of a line keeps off the blocks: the arrangement leaves room for it', () => {
  const node = (id) => ({ id, kind: 'other', title: id, facts: [], x: 0, y: 0, w: 0, h: 0 });
  const label = '3.2 N·m at 2500 rpm, 6.8 N·m at 1500 rpm';
  const d = arrange({ layers: [{ id: 's', title: 'Shaft', kind: 'shaft', color: '#456' }], groups: [], nodes: [node('motor'), node('load')],
    edges: [{ id: 'e', from: 'motor', to: 'load', layer: 's', label }] });
  const at = routeWires(d).get('e').label, w = textWidth(label, 11.5, true) + 12;
  for (const n of d.nodes) assert.ok(at[0] + w / 2 <= n.x || at[0] - w / 2 >= n.x + n.w || at[1] + 9 <= n.y || at[1] - 9 >= n.y + n.h, `${n.id} is covered`);
});

test('the pages', () => {
  const timeline = read('modules/production/components/TimelineView.tsx');
  assert.ok(!/L12|L20|PO \$\{/.test(timeline));
  assert.match(timeline, /productions\.length \?\? 0\) > 1/);
  assert.ok(!/STICKY_TABS/.test(read('modules/production/components/BomTable.tsx')));
  assert.ok(!/<Legend wrapperStyle/.test(read('components/simulation/TransientCharts.tsx')), 'a legend at the bottom lies over the name of the time axis');
  const page = read('modules/development/components/DevelopmentPage.tsx');
  assert.match(page, /data-testid="new-project-error"/);
  assert.ok(!/· \{m\.created_at\}/.test(page));
  for (const l of ['en', 'zh-CN']) {
    const c = JSON.parse(read(`locales/${l}/controller.json`)), a = JSON.parse(read(`locales/${l}/admin.json`));
    assert.ok(c.configure.openMotors);
    for (const r of ['oem_producer', 'supplier', 'customer', 'partner']) assert.ok(a.directory.role[r], `${l} ${r}`);
  }
});

test('a no-load point is ranked against no-load points only, a duty against the same duty', () => {
  const row = (id, duty, T, V) => ({ id, inputs: { duty }, values: { keyTorque: T, V } });
  const rows = [row('a', 'Peak', 6.8, 40), row('b', 'peak', 6.2, 44), row('c', 'No load', 0, 48), row('d', 'cogging', 0, 47)];
  assert.deepEqual(rows.map(comparisonRankGroup), ['peak', 'peak', 'no load', 'no load']);
  const groups = rankedGroups(rows, [{ key: 'V', label: 'V', kind: 'result', better: 'lo', value: (r) => r.values.V }], comparisonRankGroup);
  assert.equal(groups.size, 2);
  assert.deepEqual(groups.get('no load').rows.map((r) => r.id), ['c', 'd']);
});
