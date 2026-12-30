import test from 'node:test';
import assert from 'node:assert/strict';
import { startAdaptiveStatusLoop } from '../statusLoop.ts';

function clock() {
  let now = 0;
  let next = 1;
  const timers = new Map();
  const listeners = new Map();
  let focused = true;
  let hidden = false;
  const eventTarget = () => ({
    addEventListener(name, fn) { if (!listeners.has(name)) listeners.set(name, new Set()); listeners.get(name).add(fn); },
    removeEventListener(name, fn) { listeners.get(name)?.delete(fn); },
  });
  const win = eventTarget();
  win.setTimeout = (fn, ms) => { const id = next++; timers.set(id, { fn, at: now + ms }); return id; };
  win.clearTimeout = id => timers.delete(id);
  const doc = eventTarget();
  Object.defineProperty(doc, 'hidden', { get: () => hidden });
  doc.hasFocus = () => focused;
  const oldWindow = globalThis.window;
  const oldDocument = globalThis.document;
  const oldNow = Date.now;
  globalThis.window = win;
  globalThis.document = doc;
  Date.now = () => now;
  async function advance(ms) {
    const end = now + ms;
    for (let n = 0; n < 1000; n++) {
      const due = [...timers].filter(([, t]) => t.at <= end).sort((a,b) => a[1].at-b[1].at)[0];
      if (!due) break;
      now = due[1].at;
      timers.delete(due[0]);
      due[1].fn();
      await Promise.resolve();
      await Promise.resolve();
    }
    now = end;
    await Promise.resolve();
    await Promise.resolve();
  }
  function fire(name) { for (const fn of listeners.get(name) || []) fn(); }
  return {
    advance, fire, timers,
    focus(value) { focused = value; fire(value ? 'focus' : 'blur'); },
    hide(value) { hidden = value; fire('visibilitychange'); },
    restore() { globalThis.window = oldWindow; globalThis.document = oldDocument; Date.now = oldNow; },
  };
}

test('idle polling slows off page or unfocused, then asks once on return', async () => {
  const c = clock();
  try {
    const state = { active: false, busy: false };
    const calls = [];
    const loop = startAdaptiveStatusLoop(async () => { calls.push(Date.now()); return { base: 1500, busy: false, failures: 0, retryAfter: null }; }, () => state, 1500);
    await c.advance(0);
    assert.deepEqual(calls, [0]);
    await c.advance(14999);
    assert.deepEqual(calls, [0]);
    await c.advance(1);
    assert.deepEqual(calls, [0,15000]);
    state.active = true; loop.update();
    await c.advance(0);
    assert.deepEqual(calls, [0,15000,15000]);
    await c.advance(1500);
    assert.equal(calls.length, 4);
    c.focus(false);
    await c.advance(14999);
    assert.equal(calls.length, 4);
    c.focus(true); c.hide(false);
    await c.advance(0);
    assert.equal(calls.length, 5);
    loop.stop();
    assert.equal(c.timers.size, 0);
  } finally { c.restore(); }
});

test('busy, queued, and local Run keep cadence while another page or window has the attention', async () => {
  const c = clock();
  try {
    const state = { active: false, busy: false };
    let responseBusy = true;
    const calls = [];
    const loop = startAdaptiveStatusLoop(async () => { calls.push(Date.now()); return { base: 350, busy: responseBusy, failures: 0, retryAfter: null }; }, () => state, 350);
    await c.advance(0);
    c.focus(false);
    await c.advance(700);
    assert.deepEqual(calls, [0,350,700]);
    responseBusy = false;
    state.busy = true; loop.update();
    await c.advance(350);
    assert.equal(calls.length, 5);
    state.busy = false; loop.update();
    await c.advance(14999);
    assert.equal(calls.length, 5);
    loop.stop();
  } finally { c.restore(); }
});

test('an in-flight return coalesces, and an error backoff starts when response ends', async () => {
  const c = clock();
  try {
    const state = { active: false, busy: false };
    let complete;
    const calls = [];
    let first = true;
    const loop = startAdaptiveStatusLoop(async () => {
      calls.push(Date.now());
      if (first) { first = false; return new Promise(resolve => { complete = resolve; }); }
      return { base: 1500, busy: false, failures: 0, retryAfter: null };
    }, () => state, 1500);
    c.focus(false); c.focus(true); c.hide(false);
    await c.advance(500);
    assert.deepEqual(calls, [0]);
    complete({ base: 1500, busy: false, failures: 1, retryAfter: '3' });
    await c.advance(0);
    loop.wake();
    await c.advance(14999);
    assert.deepEqual(calls, [0]);
    await c.advance(1);
    assert.deepEqual(calls, [0,15500]);
    loop.stop();
  } finally { c.restore(); }
});
