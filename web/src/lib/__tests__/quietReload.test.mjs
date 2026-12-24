// node --test: a phone that comes back takes a new version by itself, nobody else is reloaded (owner 2026-12-24)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { quietReload, AWAY_MS } from '../quietReload.ts';

const back = { core: true, phone: true, awayMs: AWAY_MS, typed: false };
test('a phone coming back after a minute with nothing typed takes the new version', () => assert.equal(quietReload(back), true));
test('every other case keeps the page and shows the bar', () => {
  for (const change of [{ core: false }, { phone: false }, { awayMs: AWAY_MS - 1 }, { awayMs: 0 }, { typed: true }])
    assert.equal(quietReload({ ...back, ...change }), false, JSON.stringify(change));
});
