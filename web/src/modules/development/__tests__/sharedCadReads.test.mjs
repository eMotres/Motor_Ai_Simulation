import test from 'node:test';
import assert from 'node:assert/strict';
import { sharedCadRead, invalidateCadReads, resetCadReads } from '../sharedCadReads.ts';

const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };

test('slow metadata GET is shared while pending and for a short interval after resolution', async () => {
  resetCadReads();
  const slow = deferred(); let asks = 0;
  const ask = () => { asks++; return slow.promise; };
  const first = sharedCadRead('models:project', ask);
  await Promise.resolve();
  const concurrent = sharedCadRead('models:project', ask, Date.now() + 10_000);
  assert.equal(first, concurrent);
  assert.equal(asks, 1);
  slow.resolve({ models: [] });
  await first;
  assert.equal(await sharedCadRead('models:project', ask), await first);
  assert.equal(asks, 1);
});

test('mutation clears reusable answer while an in-flight reader may finish; session reset rejects stale answer', async () => {
  resetCadReads();
  const first = deferred();
  const old = sharedCadRead('files:p:m:1', () => first.promise);
  invalidateCadReads();
  const fresh = sharedCadRead('files:p:m:1', async () => 'new');
  first.resolve('old');
  assert.equal(await old, 'old');
  assert.equal(await fresh, 'new');
  const next = deferred();
  const stale = sharedCadRead('assembly:p:m:1', () => next.promise);
  await Promise.resolve();
  resetCadReads();
  next.resolve('stale');
  await assert.rejects(stale, /account changed/);
});
