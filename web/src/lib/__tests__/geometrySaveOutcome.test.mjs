// node --test — what motorStore.updateGeometryViaApi does with each answer of PUT /api/geometry.  Drives the REAL store.
//
// The property that matters: only a status that means "the backend is NOT
// REACHABLE" may queue the edit and mark the client disconnected, because
// App.tsx retries every 5 s while disconnected and fetchGeometryFromApi replays
// the queue.  A 500 is an answer, not an outage — queueing it produced the
// endless `PUT /api/geometry → 500` seen on production 2026-09-16, whose every
// replay rewrote the geometry object and made the Geometry tab blink.  A 401,
// 403 or 409 did the same and told the caller "applied".
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadStore, reset, sent, serve } from '../../stores/__tests__/motorStoreHarness.mjs';

const useMotorStore = await loadStore();
const REFUSALS = [400, 401, 403, 409, 422, 423, 429, 500];
const OUTAGES = ['network', 502, 503, 504];

async function save(status, detail = 'the reason of the server') {
  reset();
  globalThis.__storeWriter = true;
  useMotorStore.setState({ connectedToApi: true, pendingGeometryEdits: null, geometryParamErrors: null, error: null, geometry: { tooth_width: 8 } });
  serve((m) => {
    if (m !== 'PUT') return { json: {} };
    if (status === 'network') throw new Error('fetch failed');
    return status === 200 ? { json: { tooth_width: 9, geometry_validation: null } } : { status, json: { detail } };
  });
  const outcome = await useMotorStore.getState().updateGeometryViaApi({ tooth_width: 9 });
  const s = useMotorStore.getState();
  return { ok: outcome.ok, refused: outcome.refused, queue: s.pendingGeometryEdits !== null, connected: s.connectedToApi,
    surfaced: !!(s.error || s.geometryParamErrors?.length), screen: s.geometry.tooth_width, errors: s.geometryParamErrors };
}

test('an answered refusal is surfaced once, never queued, and nothing of it stays on the screen', async () => {
  for (const status of REFUSALS) {
    const o = await save(status);
    assert.deepEqual({ ok: o.ok, queue: o.queue, connected: o.connected, surfaced: o.surfaced, screen: o.screen },
      { ok: false, queue: false, connected: true, surfaced: true, screen: 8 }, `status ${status}`);
    assert.ok(o.refused.length > 0, `status ${status} names what was refused`);
  }
});

test('the server\'s own sentence reaches the user, also from an answer with a structured detail', async () => {
  const o = await save(409, { error: 'die transition not allowed', message: 'the edit would move to another die' });
  assert.match(o.errors[0].message, /refused this edit \(409\) — the edit would move to another die\. Nothing was written\./);
  assert.match(o.refused[0].reason, /the edit would move to another die/);
  assert.match((await save(500)).errors[0].message, /could not save this edit \(500\) — the reason of the server\. Nothing was written\./);
});

test('a real outage still queues, shows the edit and reconnects', async () => {
  for (const status of OUTAGES) {
    const o = await save(status);
    assert.deepEqual({ ok: o.ok, queue: o.queue, connected: o.connected, screen: o.screen },
      { ok: true, queue: true, connected: false, screen: 9 }, `status ${status}`);
  }
});

test('a successful save queues nothing and shows no error', async () => {
  const o = await save(200);
  assert.deepEqual({ ok: o.ok, queue: o.queue, connected: o.connected, surfaced: o.surfaced, screen: o.screen },
    { ok: true, queue: false, connected: true, surfaced: false, screen: 9 });
});

test('a queued edit the server refuses after the reconnect leaves the queue: no loop', async () => {
  await save(503);
  serve((m) => (m === 'PUT' ? { status: 403, json: { detail: 'not allowed' } } : { json: { tooth_width: 8 } }));
  await useMotorStore.getState().fetchGeometryFromApi();
  await useMotorStore.getState().fetchGeometryFromApi();
  assert.equal(sent('PUT', '/api/geometry').length, 2, 'the first try and one replay');
  assert.equal(useMotorStore.getState().geometry.tooth_width, 8, 'the server\'s machine is shown again');
});
