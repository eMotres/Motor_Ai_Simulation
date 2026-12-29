// node --test: the editor's take memory and the header a write carries (lib/takes.ts).
import test from 'node:test';
import assert from 'node:assert/strict';
import { TAKE_KEY, TAKE_HEADER, TAKE_REPORT_EVENT, readTake, writeTake, takeHeaderFor, refusalCode, refusalMessage, openTakeReportIfHeld } from '../takes.ts';

const mem = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) }; };

test('a stored take is read back, anything else reads as no take', () => {
  const s = mem();
  assert.equal(readTake(s), null);
  writeTake({ id: 'tk_1', die: 'D', config: 'C', purpose: 'p' }, s);
  assert.deepEqual(readTake(s), { id: 'tk_1', die: 'D', config: 'C', purpose: 'p' });
  s.setItem(TAKE_KEY, '{"id":3}');
  assert.equal(readTake(s), null);
  s.setItem(TAKE_KEY, 'not json');
  assert.equal(readTake(s), null);
  assert.equal(readTake({ getItem() { throw new Error('blocked'); } }), null);
});

test('every API request carries the take id while a take is held (reads too), none without a take', () => {
  const s = mem();
  assert.deepEqual(takeHeaderFor('POST', s), {});
  writeTake({ id: 'tk_9', die: 'D', config: 'C' }, s);
  assert.deepEqual(takeHeaderFor('POST', s), { [TAKE_HEADER]: 'tk_9' });
  assert.deepEqual(takeHeaderFor('patch', s), { [TAKE_HEADER]: 'tk_9' });
  assert.deepEqual(takeHeaderFor('GET', s), { [TAKE_HEADER]: 'tk_9' });                  // the holder's READS select the layer too
  writeTake(null, s);
  assert.deepEqual(takeHeaderFor('DELETE', s), {});
});

test('a structured refusal is read by its code and message', () => {
  const b = { detail: { code: 'take_required', message: 'take it first' } };
  assert.equal(refusalCode(b), 'take_required');
  assert.equal(refusalMessage(b, 'x'), 'take it first');
  assert.equal(refusalCode({ detail: 'plain' }), '');
  assert.equal(refusalMessage({ detail: 'plain' }, 'x'), 'plain');
  assert.equal(refusalMessage(null, 'fallback'), 'fallback');
});

test('the editor\'s Save opens the take report only while a take is held', () => {
  const s = mem();
  const seen = [];
  const target = { dispatchEvent: (e) => { seen.push(e.type); return true; } };
  assert.equal(openTakeReportIfHeld(s, target), false);
  assert.deepEqual(seen, []);
  writeTake({ id: 'tk_1', die: 'D', config: 'C' }, s);
  assert.equal(openTakeReportIfHeld(s, target), true);
  assert.deepEqual(seen, [TAKE_REPORT_EVENT]);
  assert.equal(openTakeReportIfHeld(s, null), false);
});

import { approveTake, canApproveTake, headlineKey, APPROVER_NUMBERS } from '../takes.ts';

test('the approve button shows for an approver only, while the take needs an approval and has none', () => {
  const need = { needs_approval: true, approved: false };
  assert.equal(canApproveTake({ can_manage: true }, need), true);
  assert.equal(canApproveTake({ can_manage: false }, need), false);
  assert.equal(canApproveTake(null, need), false);
  assert.equal(canApproveTake({ can_manage: true }, { needs_approval: true, approved: true }), false);
  assert.equal(canApproveTake({ can_manage: true }, { needs_approval: false, approved: false }), false);
  assert.equal(canApproveTake({ can_manage: true }, null), false);
});

test('approving sends the report hash to the take', async () => {
  const calls = [];
  globalThis.fetch = async (url, init) => { calls.push([String(url), init]); return { ok: true, json: async () => ({ approval: {} }) }; };
  await approveTake('tk_1', 'abc123');
  assert.match(calls[0][0], /\/api\/take\/tk_1\/approve$/);
  assert.equal(calls[0][1].method, 'POST');
  assert.deepEqual(JSON.parse(calls[0][1].body), { hash: 'abc123' });
});

test('the approver numbers are found by their words', () => {
  const b = { 'numbers.T_shaft_Nm': 5, 'numbers.efficiency': 91, 'em.total_loss_W': 300 };
  assert.equal(headlineKey(b, APPROVER_NUMBERS.find((n) => n.id === 'shaft').words), 'numbers.T_shaft_Nm');
  assert.equal(headlineKey(b, APPROVER_NUMBERS.find((n) => n.id === 'vline').words), '');
});

test('the shaft column shows a torque or stays empty, never the watts of a shaft context', () => {
  const words = APPROVER_NUMBERS.find((n) => n.id === 'shaft').words;
  const run = { 'numbers.shaft_conv': 1, 'shaft_context.P_torque_embedded_W': 2.023, 'shaft_context.shaft_k3d': 0.96, 'numbers.P_out_shaft_W': 700 };
  assert.equal(headlineKey(run, words), '');
  assert.equal(headlineKey({ ...run, 'numbers.T_shaft_Nm': 0.61 }, words), 'numbers.T_shaft_Nm');
  assert.equal(headlineKey({ T_shaft_Nm: 0.61 }, words), 'T_shaft_Nm');
  assert.equal(headlineKey({ 'point.shaft_torque_Nm': 0.61 }, words), 'point.shaft_torque_Nm');
});
