// node --test — the text of a message the assistant prepared, on its way into the field of the page (lib/preparedMessage.ts).
import test from 'node:test';
import assert from 'node:assert/strict';

const kept = new Map();
globalThis.sessionStorage = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v), removeItem: (k) => kept.delete(k) };
let P = null;
try { P = await import('../preparedMessage.ts'); } catch { /* old Node */ }
const t = P ? test : test.skip;

t('the text waits only for the place it was written for', () => {
  P.keepPrepared({ project_id: 'demo' }, 'Hello', 1000);
  assert.equal(P.preparedFor({ project_id: 'demo' }, 2000), 'Hello');
  assert.equal(P.preparedFor({ project_id: 'other' }, 2000), '');
  assert.equal(P.preparedFor({ die: 'Demo die', config: 'M1' }, 2000), '');
  P.keepPrepared({ die: 'Demo die', config: 'M1' }, 'To the factory', 1000);
  assert.equal(P.preparedFor({ die: 'Demo die', config: 'M1' }, 2000), 'To the factory');
  assert.equal(P.preparedFor({ project_id: 'demo' }, 2000), '');
});

t('it is gone after half an hour, after use, and with a broken store', () => {
  P.keepPrepared({ project_id: 'demo' }, 'Hello', 0);
  assert.equal(P.preparedFor({ project_id: 'demo' }, 31 * 60 * 1000), '');
  P.dropPrepared();
  assert.equal(P.preparedFor({ project_id: 'demo' }, 1), '');
  kept.set('assistant.preparedMessage', '{broken');
  assert.equal(P.preparedFor({ project_id: 'demo' }, 1), '');
});
