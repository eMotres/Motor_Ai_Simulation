// node --test: when the page takes a new version by itself (owner 2026-12-24 phone, 2026-12-26 computer and a page that starts old)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { quietReload, needsRest, AWAY_MS, AWAY_COMPUTER_MS } from '../quietReload.ts';

const phone = { applies: true, phone: true, moment: 'back', awayMs: AWAY_MS, typed: false };
const computer = { ...phone, phone: false, awayMs: AWAY_COMPUTER_MS };

test('a phone coming back after a minute, a computer after a few minutes', () => {
  assert.equal(quietReload(phone), true);
  assert.equal(quietReload(computer), true);
  assert.equal(quietReload({ ...computer, awayMs: AWAY_MS }), false);
});
test('a computer also when another main section is opened, a phone not', () => {
  assert.equal(quietReload({ ...computer, moment: 'section', awayMs: 0 }), true);
  assert.equal(quietReload({ ...phone, moment: 'section', awayMs: 0 }), false);
});
test('a page that is old at its start reloads, on both', () => {
  for (const s of [phone, computer]) assert.equal(quietReload({ ...s, moment: 'start', awayMs: 0 }), true);
});
test('something typed, nothing new, or no such moment: the page stays and the bar is shown', () => {
  for (const moment of ['start', 'back', 'section', 'poll']) for (const s of [phone, computer]) {
    assert.equal(quietReload({ ...s, moment, typed: true }), false);
    assert.equal(quietReload({ ...s, moment, applies: false }), false);
  }
  for (const s of [phone, computer]) assert.equal(quietReload({ ...s, moment: 'poll' }), false, 'never in the middle of the work');
});
test('a computer asks first whether something is unsaved or running, except in a page that has only just started', () => {
  assert.equal(needsRest({ phone: false, moment: 'back' }), true);
  assert.equal(needsRest({ phone: false, moment: 'section' }), true);
  assert.equal(needsRest({ phone: false, moment: 'start' }), false);
});
