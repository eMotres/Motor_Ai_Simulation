import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addressOf, shouldAutoOpen, openingNeedsGuard, startupDeadline } from '../editorLifecycle.ts';

test('one automatic attempt per selection, including after a failed opening', () => {
  assert.equal(shouldAutoOpen('vehicle', 'vehicle', '', 'idle'), true);
  assert.equal(shouldAutoOpen('vehicle', 'vehicle', 'vehicle', 'idle'), false);
  assert.equal(shouldAutoOpen('vehicle', 'vehicle', '', 'opening'), false);
  assert.equal(shouldAutoOpen('arm', 'arm', 'vehicle', 'idle'), true);
  assert.equal(shouldAutoOpen('arm', 'vehicle', 'vehicle', 'idle'), false);
});

test('opening alone never guards; edits and saving do', () => {
  for (const stage of ['downloading', 'starting', 'opening'])
    assert.equal(openingNeedsGuard(false, false, false, true, stage), false);
  assert.equal(openingNeedsGuard(true, false, false, false, 'opening'), true);
  assert.equal(openingNeedsGuard(false, true, false, false, 'opening'), true);
  assert.equal(openingNeedsGuard(false, false, true, false, 'opening'), true);
  assert.equal(openingNeedsGuard(false, false, false, true, 'saving'), true);
});

test('startup deadline extends on progress but expires on a stall', () => {
  const first = startupDeadline(null, 2, 120_000, 30_000);
  assert.equal(first, 150_000);
  assert.equal(startupDeadline(2, 2, first, 100_000), first);
  assert.equal(startupDeadline(2, 3, first, 149_000), 269_000);
  assert.equal(startupDeadline(3, null, 269_000, 200_000), 269_000);
});

test('an address is used while it is good, then a new one is asked for', async () => {
  const now = Date.now;
  globalThis.location = { origin: 'https://example.org' };
  let asked = 0;
  try {
    let at = 1_000_000;
    Date.now = () => at;
    const link = addressOf('/open/a/v0001.sc', async () => { asked += 1; return `/open/${asked}/v0001.sc`; });
    assert.equal(await link(), 'https://example.org/open/a/v0001.sc');
    at += 80_000;
    assert.equal(await link(), 'https://example.org/open/a/v0001.sc');
    at += 20_000;
    assert.equal(await link(), 'https://example.org/open/1/v0001.sc');
    assert.equal(await link(), 'https://example.org/open/1/v0001.sc');
    assert.equal(asked, 1);
  } finally { Date.now = now; delete globalThis.location; }
});
