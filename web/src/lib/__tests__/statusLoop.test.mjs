import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { onScreen, startStatusLoop, statusDue } from '../statusLoop.ts';

const due = (since, more = {}) => statusDue({ hidden: false, focused: true, since, base: 3000, slow: 15000, ...more });

test('a window in front asks at every step, one beside it at every fifth, a hidden one never', () => {
  assert.equal(due(3000), true);
  assert.equal(due(2990), true);
  assert.equal(due(200), false);                          // focus and visibility arrive together: one question
  assert.equal(due(3000, { focused: false }), false);
  assert.equal(due(12000, { focused: false }), false);
  assert.equal(due(15000, { focused: false }), true);
  assert.equal(due(60000, { hidden: true }), false);
});

test('behind another page of the application nothing is asked; shown again it asks at once', async (t) => {
  t.mock.timers.enable({ apis: ['Date', 'setInterval'] });
  const saved = ['window', 'document', 'ResizeObserver'].map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]);
  t.after(() => { for (const [k, d] of saved) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; } });
  let shown = true, resized = null, seen = null;
  globalThis.window = { setInterval, clearInterval, addEventListener() {}, removeEventListener() {} };
  globalThis.document = { hidden: false, hasFocus: () => true, addEventListener() {}, removeEventListener() {} };
  globalThis.ResizeObserver = class { constructor(f) { resized = f; } observe(e) { seen = e; } disconnect() { resized = null; } };
  const box = { getClientRects: () => (shown ? [{}] : []) };
  let asked = 0;
  const stop = startStatusLoop(() => { asked += 1; }, { current: box });
  assert.equal(seen, box);
  t.mock.timers.tick(3000); t.mock.timers.tick(3000);
  assert.equal(asked, 2);
  shown = false;
  for (let i = 0; i < 200; i += 1) t.mock.timers.tick(3000);
  assert.equal(asked, 2);
  shown = true; resized();
  assert.equal(asked, 3);
  stop();
  assert.equal(resized, null);
  assert.equal(onScreen(null), true);                     // no element yet: as before
});

test('every status loop of the model editor knows the box of its page', () => {
  for (const name of ['ProjectCadModels', 'ProjectCadAssembly']) {
    const calls = readFileSync(new URL(`../../components/model3d/${name}.tsx`, import.meta.url), 'utf8').match(/startStatusLoop\(.*$/gm);
    assert.ok(calls.length > 0);
    for (const c of calls) assert.match(c, /, (props\.)?place[,)]/, c);
  }
});
