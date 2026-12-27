// node --test: the factory's layout of a production - files in the row, the filter, the phone's tabs - and that only the factory gets it.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as F from '../factoryParts.ts';
import { factoryAckLine } from '../factoryAck.ts';

const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const part = { id: 'p1', name: { en: 'Front holder', zh: '前支架' }, material: 'Al 6061-T6', material_i18n: { en: 'Al 6061-T6', zh: '铝 6061-T6' }, spec: 'seat J7', coating: { en: 'anodised', zh: '阳极氧化' },
  drawing_files: [{ file_id: 'a', name: 'holder_A.pdf', kind: 'pdf' }, { file_id: 'b', name: 'holder_B.pdf', kind: 'pdf' }, { file_id: 'c', name: 'old.pdf', kind: 'pdf', stale: true }, { file_id: 'd', name: 'x.dxf', kind: 'dxf' }],
  optional_step: { file_id: 's', name: 'holder.step' } };

test('a row offers the current drawings and the own STEP, never a replaced file', () => {
  assert.deepEqual(F.rowFiles(part, []), { pdfs: [{ file_id: 'a', name: 'holder_A.pdf' }, { file_id: 'b', name: 'holder_B.pdf' }], step: 's' });
  assert.deepEqual(F.rowFiles(part, [{ file_id: 'a', name: 'holder_A.pdf', status: 'superseded' }, { file_id: 's', name: 'holder.step', status: 'superseded' }]), { pdfs: [{ file_id: 'b', name: 'holder_B.pdf' }], step: null });
  assert.equal(F.rowFiles({ ...part, optional_step: { file_id: 's', stale: true } }, []).step, null);
  assert.deepEqual(F.rowFiles(undefined, []), { pdfs: [], step: null });
});

test('the search reads name, number, material and finish in both languages; every word must fit', () => {
  for (const q of ['', 'front', '前支架', '14', '6061 HOLDER', '阳极', 'j7']) assert.equal(F.partMatches(part, '14', q), true, q);
  for (const q of ['back', 'holder steel']) assert.equal(F.partMatches(part, '14', q), false, q);
  assert.equal(F.partMatches(undefined, '3', '3'), true);
});

test('material and finish come in the language of the page, else in the other one', () => {
  assert.deepEqual(F.materialText(part, 'zh'), { material: '铝 6061-T6', finish: '阳极氧化' });
  assert.deepEqual(F.materialText({ ...part, material_i18n: { en: 'Steel', zh: '' }, coating: 'zinc' }, 'zh'), { material: 'Steel', finish: 'zinc' });
  assert.deepEqual(F.materialText({ ...part, material_i18n: undefined, coating: null }, 'en'), { material: 'Al 6061-T6', finish: '' });
  assert.equal(F.afterMaterial(part, 'zh'), '阳极氧化');
  assert.equal(F.afterMaterial({ ...part, coating: null, spec_i18n: { en: '60 laminations', zh: '' } }, 'zh'), '60 laminations');
});

test('the phone shows the daily pages and puts the rest under More, losing none', () => {
  const tabs = ['bom', '3d', 'specification', 'orders', 'documents', 'discussion', 'changes'];
  const s = F.splitPhoneTabs(tabs);
  assert.deepEqual(s, { main: ['bom', 'orders', 'discussion', 'changes'], more: ['3d', 'specification', 'documents'] });
  assert.deepEqual([...s.main, ...s.more].sort(), [...tabs].sort());
  assert.deepEqual(F.splitPhoneTabs(['bom', 'documents', 'discussion']), { main: ['bom', 'discussion', 'documents'], more: [] });      // one page needs no menu
});

test('one currency goes into the header, several stay at their prices', () => {
  assert.equal(F.oneCurrency(['CNY', 'CNY']), 'CNY');
  assert.equal(F.oneCurrency(['CNY', 'USD']), null);
  assert.equal(F.oneCurrency([]), null);
});

test('the banner line names every version that waits and what the newest one says', () => {
  assert.deepEqual(factoryAckLine([{ number: '1.0', summary: { en: 'Seat J7', zh: '轴承座 J7' } }]), { zh: '版本 1.0 待确认', en: 'Version 1.0 to confirm', what: { zh: '轴承座 J7', en: 'Seat J7' } });
  const two = factoryAckLine([{ number: '1.0', summary: { en: 'a' } }, { number: '1.1', summary: { en: 'b' } }]);
  assert.equal(two.zh, '版本 1.0、1.1 待确认'); assert.equal(two.what.zh, 'b');
});

test('the colours are the ones of the server list', () => {
  const py = readFileSync(new URL('../../../../../src/motor_ai_sim/production/categories.py', import.meta.url), 'utf8');
  const server = Object.fromEntries([...py.matchAll(/\{"id": "(\w+)".*?"colour": "(#[0-9a-f]{6})"/g)].map((m) => [m[1], m[2]]));
  assert.ok(Object.keys(server).length >= 10);
  for (const [id, c] of Object.entries(server)) assert.equal(F.GROUP_COLOUR[id], c, id);
});

test('only the factory gets the layout; the ticks and the prices keep their rights', () => {
  const bom = src('../components/BomTable.tsx');
  assert.match(bom, /const factory = view === 'table' && ctx\.role === 'oem';/);
  assert.match(bom, /cats=\{canPick \? cats : null\}/);
  assert.match(bom, /canPrice=\{canPrice\}/);
  assert.match(src('../components/ProductionPage.tsx'), /const factory = role === 'oem';/);
  assert.doesNotMatch(src('../components/FactoryCosts.tsx'), /marginPct|price_per_motor/);                       // our margin is never on the factory's page
});

test('choosing a part keeps the history marker, so Back closes the part and not the production', () => {
  assert.doesNotMatch(src('../components/BomTable.tsx'), /replaceState\(\{\}/);                                  // lib/historyLevels keeps its depth in history.state
  assert.match(src('../components/FactoryParts.tsx'), /useHistoryLevel\(covers,/);
});
