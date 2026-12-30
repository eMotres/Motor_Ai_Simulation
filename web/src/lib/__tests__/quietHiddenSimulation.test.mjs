import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { startAdaptiveStatusLoop } from '../statusLoop.ts';

// Independent scheduler checks with milliseconds on a deterministic clock.
function harness(t, initialFocus = true) {
  let now = 0, serial = 0, focused = initialFocus, hidden = false;
  const timers = new Map();
  const w = new EventTarget(), d = new EventTarget();
  const originals = { window: globalThis.window, document: globalThis.document, now: Date.now };
  w.setTimeout = (fn, delay) => { timers.set(++serial, { fn, at: now + delay }); return serial; };
  w.clearTimeout = id => timers.delete(id);
  d.hasFocus = () => focused;
  Object.defineProperty(d, 'hidden', { get: () => hidden });
  globalThis.window = w; globalThis.document = d; Date.now = () => now;
  t.after(() => { globalThis.window = originals.window; globalThis.document = originals.document; Date.now = originals.now; });
  const flush = async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); };
  return {
    timers, flush,
    focus(value) { focused = value; w.dispatchEvent(new Event(value ? 'focus' : 'blur')); },
    hide(value) { hidden = value; d.dispatchEvent(new Event('visibilitychange')); },
    async advance(ms) {
      await flush();
      const end = now + ms;
      for (let n = 0; n < 1000; n++) {
        const due = [...timers].filter(([, v]) => v.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) { now = end; await flush(); return; }
        now = due[1].at; timers.delete(due[0]); due[1].fn(); await flush();
      }
      assert.fail('timer did not settle');
    },
  };
}
const answer = (base = 1500, extra = {}) => ({ base, busy: false, failures: 0, retryAfter: null, ...extra });

test('family context keeps five seconds in focus, fifteen away, and wakes on return', async t => {
  const c = harness(t), calls = [];
  const loop = startAdaptiveStatusLoop(async () => { calls.push(Date.now()); return answer(5000); },
    () => ({ active: true, busy: false }), 5000);
  await c.advance(5000);
  assert.deepEqual(calls, [0, 5000]);
  c.focus(false);
  await c.advance(14999);
  assert.equal(calls.length, 2);
  await c.advance(1);
  assert.deepEqual(calls, [0, 5000, 20000]);
  c.focus(true); c.hide(false);
  await c.advance(0);
  assert.deepEqual(calls, [0, 5000, 20000, 20000]);
  loop.stop();
});

test('active and Run signals reach all three stable simulation loops', () => {
  const source = file => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
  const panel = source('../../components/simulation/SimulationPanel.tsx');
  const dashboard = source('../../components/simulation/PhysicsDashboard.tsx');
  const charts = source('../../components/simulation/TransientCharts.tsx');
  const common = source('../../components/common/SolveProgressStrip.tsx');
  const preset = source('../../components/simulation/SolveProgressStrip.tsx');
  const family = source('../../components/common/ActiveFamilyStrip.tsx');
  assert.match(panel, /<PhysicsDashboard active=\{active\}/);
  assert.match(dashboard, /<TransientCharts page active=\{active\}/);
  assert.match(panel, /<SolveProgressStrip active=\{active\} localBusy=\{simBusy\} runSignal=\{runNonce\}/);
  assert.match(panel, /<CommonProgressStrip active=\{active\} localBusy=\{simBusy\} runSignal=\{runNonce\}/);
  assert.match(preset, /active=\{active\} localBusy=\{localBusy\} runSignal=\{runSignal\}/);
  for (const text of [panel, charts, common]) {
    assert.match(text, /startAdaptiveStatusLoop\(/);
    assert.match(text, /\.current\?\.update\(\)/);
  }
  assert.match(family, /startAdaptiveStatusLoop\(/);
  assert.match(family, /base: 5000/);
  assert.match(common, /backendActivity = backendBusy \|\| !!j\.field_busy\?\.solving \|\| !!j\.field_busy\?\.queued/);
  assert.match(common, /busy: backendActivity, failures, retryAfter/);
  assert.doesNotMatch(panel, /\}, \[fieldJobs > 0\]\)/);
  assert.doesNotMatch(common, /\}, \[p\?\.running, p\?\.queued/);
});

test('focus and visibility together wake an off-page poll exactly once', async t => {
  const c = harness(t, false), calls = [];
  const state = { active: false, busy: false };
  const loop = startAdaptiveStatusLoop(async () => { calls.push(Date.now()); return answer(); }, () => state, 1500);
  await c.advance(5000);
  assert.deepEqual(calls, [0]);
  c.focus(true); c.hide(false);
  await c.advance(0);
  assert.deepEqual(calls, [0, 5000]);
  await c.advance(14999);
  assert.equal(calls.length, 2);
  await c.advance(1);
  assert.deepEqual(calls, [0, 5000, 20000]);
  loop.stop();
});

test('a late 429 retains Retry-After across focus, page activation and Run', async t => {
  const c = harness(t, false), calls = [];
  const state = { active: false, busy: false };
  let respond;
  const loop = startAdaptiveStatusLoop(() => {
    calls.push(Date.now());
    return new Promise(resolve => { respond = resolve; });
  }, () => state, 350);
  await c.advance(5000);
  respond(answer(350, { failures: 1, retryAfter: '30' }));
  await c.flush();
  state.active = true; state.busy = true;
  c.focus(true); loop.update(); loop.wake(); c.hide(false);
  await c.advance(29999);
  assert.deepEqual(calls, [0]);
  await c.advance(1);
  assert.deepEqual(calls, [0, 35000]);
  loop.stop();
  respond(answer());
  await c.flush();
  assert.equal(c.timers.size, 0);
});

test('a local run wakes quiet polling and its progress stays fast off-page', async t => {
  const c = harness(t, false), calls = [];
  const state = { active: false, busy: false };
  const loop = startAdaptiveStatusLoop(async () => {
    calls.push(Date.now()); return answer(state.busy ? 350 : 1500);
  }, () => state, 1500);
  await c.advance(1000);
  state.busy = true; loop.update(); loop.wake();
  await c.advance(0);
  assert.deepEqual(calls, [0, 1000]);
  await c.advance(700);
  assert.deepEqual(calls, [0, 1000, 1350, 1700]);
  state.busy = false; loop.update();
  await c.advance(14999);
  assert.equal(calls.length, 4);
  await c.advance(1);
  assert.deepEqual(calls, [0, 1000, 1350, 1700, 16700]);
  loop.stop();
});

test('running in a window without the focus retains base cadence through completion', async t => {
  const c = harness(t), calls = [];
  const state = { active: false, busy: false };
  let backendBusy = true;
  const loop = startAdaptiveStatusLoop(async () => {
    calls.push(Date.now()); return answer(350, { busy: backendBusy });
  }, () => state, 350);
  await c.flush();
  c.focus(false);
  await c.advance(700);
  assert.deepEqual(calls, [0, 350, 700]);
  backendBusy = false;
  await c.advance(350);
  assert.deepEqual(calls, [0, 350, 700, 1050]);
  await c.advance(14999);
  assert.equal(calls.length, 4);
  await c.advance(1);
  assert.deepEqual(calls, [0, 350, 700, 1050, 16050]);
  loop.stop();
});

test('return during an in-flight poll does not overlap or add a redundant request', async t => {
  const c = harness(t, false), calls = [];
  const state = { active: false, busy: false };
  let respond;
  const loop = startAdaptiveStatusLoop(() => {
    calls.push(Date.now()); return new Promise(resolve => { respond = resolve; });
  }, () => state, 1500);
  await c.advance(2000);
  state.active = true; loop.update(); c.focus(true); c.hide(false);
  respond(answer());
  await c.advance(1499);
  assert.deepEqual(calls, [0]);
  await c.advance(1);
  assert.deepEqual(calls, [0, 3500]);
  loop.stop(); respond(answer()); await c.flush();
  c.focus(false); c.focus(true); c.hide(false);
  await c.advance(100000);
  assert.equal(calls.length, 2);
  assert.equal(c.timers.size, 0);
});

test('a hidden document asks nothing, idle or during a solve, and once when it is shown, with the focus or without', async t => {
  for (const busy of [false, true]) for (const focus of [true, false]) {
    const c = harness(t), calls = [];
    const loop = startAdaptiveStatusLoop(async () => { calls.push(Date.now()); return answer(350, { busy }); }, () => ({ active: true, busy }), 350);
    await c.advance(0);
    c.hide(true); c.focus(false); loop.update(); loop.wake();
    await c.advance(600000);
    assert.deepEqual(calls, [0]);
    if (focus) c.focus(true);
    c.hide(false);
    await c.advance(0);
    assert.deepEqual(calls, [0, 600000]);
    await c.advance(busy || focus ? 350 : 15000);
    assert.equal(calls.length, 3);
    loop.stop();
  }
});

test('a loop that begins in a hidden document waits, and an answer that comes while hidden starts no timer', async t => {
  const c = harness(t), calls = [];
  let respond;
  c.hide(true);
  const loop = startAdaptiveStatusLoop(() => { calls.push(Date.now()); return new Promise(r => { respond = r; }); }, () => ({ active: true, busy: false }), 1500);
  await c.advance(60000);
  assert.deepEqual(calls, []);
  c.hide(false); await c.advance(0);
  assert.deepEqual(calls, [60000]);
  c.hide(true); respond(answer()); await c.advance(60000);
  assert.equal(c.timers.size, 0);
  assert.equal(calls.length, 1);
  c.hide(false); await c.advance(0);
  assert.equal(calls.length, 2);
  loop.stop();
});
