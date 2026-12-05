// node --test: a motor another account's take holds (owner 2026-12-05): which take covers a motor, who holds it in words, the take inside a refused answer,
// and the sentence of the load (EN and ZH).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { heldTakeOf, heldWho, takeCovering } from '../takes.ts';
import { heldText } from '../heldText.ts';

const T = { id: 'tk_1', die: 'CIANOFA10 200', config: 'L155', scope: 'config', holder: 'agent1@example.test', label: 'US · ferrite', purpose: 'recompute', taken_at: '2026-12-05T07:00:00Z' };
const EN = JSON.parse(readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../locales/en/motors.json'), 'utf8')).held;
const ZH = JSON.parse(readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../locales/zh-CN/motors.json'), 'utf8')).held;
const tr = (dict) => (key, o = {}) => (dict[key.replace('held.', '')] ?? key).replace(/\{(\w+)\}/g, (_m, k) => String(o[k]));

test('takeCovering: the motor itself, or every motor of a die-level take; nothing else', () => {
  assert.equal(takeCovering([T], 'CIANOFA10 200', 'L155'), T);
  assert.equal(takeCovering([T], 'CIANOFA10 200', 'L100'), null);
  assert.equal(takeCovering([T], 'OTHER', 'L155'), null);
  const dieTake = { ...T, scope: 'die', config: '' };
  assert.equal(takeCovering([dieTake], 'CIANOFA10 200', 'L100'), dieTake);
  assert.equal(takeCovering(null, 'a', 'b'), null);
});

test('heldWho names the label and the holder, or the holder alone', () => {
  assert.equal(heldWho(T), 'US · ferrite (agent1@example.test)');
  assert.equal(heldWho({ ...T, label: '' }), 'agent1@example.test');
  assert.equal(heldWho({ ...T, label: null }), 'agent1@example.test');
});

test('heldTakeOf reads the take out of a held_by refusal and nothing else', () => {
  assert.equal(heldTakeOf({ detail: { code: 'held_by', take: T, message: 'x' } }), T);
  assert.equal(heldTakeOf({ detail: { code: 'take_limit', take: T } }), null);
  assert.equal(heldTakeOf({ detail: 'held' }), null);
  assert.equal(heldTakeOf(null), null);
  assert.equal(heldTakeOf({ detail: { code: 'held_by' } }), null);
});

test('the sentence of the load says who, since when, why, that it opens on release, and that the previous motor stays loaded', () => {
  const en = heldText(tr(EN), T);
  assert.match(en, /^Held by US · ferrite \(agent1@example\.test\) since .+ — recompute; it opens when released\. The motor that was loaded before is still loaded\.$/);
  assert.ok(!heldText(tr(EN), T, false).includes('still loaded'));
  assert.match(heldText(tr(EN), { ...T, purpose: '' }), /— no purpose given;/);
  const zh = heldText(tr(ZH), T);
  assert.ok(zh.includes('US · ferrite (agent1@example.test)') && zh.includes('recompute') && zh.includes('仍保持加载'), zh);
});

test('the load refuses with that sentence, not "cannot activate": the activate failure throws HeldError before the generic message', () => {
  const s = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../dutyApply.ts'), 'utf8');
  assert.match(s, /if \(held\) throw new HeldError\(heldText\(nsT\('motors'\), held\)\)/);
  assert.match(s, /if \(e instanceof HeldError\) throw e;/);
});
