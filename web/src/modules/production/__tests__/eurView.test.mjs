import { test } from 'node:test';
import assert from 'node:assert/strict';
import { eurBeside, eurText, inChina, rateText, toEur, totalsToEur } from '../eurView.ts';

const fx = { date: '2026-12-21', rates: { CNY: 8, USD: 1.25 } };

test('units per 1 EUR: the amount is divided by the rate', () => {
  assert.equal(toEur(600, 'CNY', fx), 75);
  assert.equal(toEur(10, 'EUR', fx), 10);
  assert.equal(toEur(10, 'GBP', fx), null);
  assert.equal(toEur(NaN, 'CNY', fx), null);
});

test('several currencies are one EUR amount; an unknown rate gives none, never a partial sum', () => {
  assert.equal(totalsToEur({ CNY: 600, USD: 12.5, EUR: 5 }, fx), 90);
  assert.equal(totalsToEur({ CNY: 600, GBP: 1 }, fx), null);
  assert.equal(totalsToEur({}, fx), null);
  assert.equal(totalsToEur(undefined, fx), null);
  assert.equal(eurText(null), '—');
  assert.equal(eurText(75), '75.00 EUR');
  assert.match(rateText(fx), /2026-12-21: 1 EUR = 8 CNY/);
});

test('beside a BOM amount: nothing when it is in EUR alone, zero, or a currency has no rate', () => {
  assert.equal(eurBeside({ CNY: 640 }, fx), 80);
  assert.equal(eurBeside({ CNY: 640, EUR: 20 }, fx), 100);
  assert.equal(eurBeside({ EUR: 20 }, fx), null);
  assert.equal(eurBeside({ EUR: 20, CNY: 0 }, fx), null);
  assert.equal(eurBeside({ CNY: 0 }, fx), null);
  assert.equal(eurBeside({ CNY: 640, GBP: 1 }, fx), null);
  assert.equal(eurBeside({ CNY: 640 }, null), null);
});

test('mainland China by the time zone of the computer', () => {
  assert.equal(inChina('Asia/Shanghai'), true);
  assert.equal(inChina('Europe/Zagreb'), false);
  assert.equal(inChina('Asia/Hong_Kong'), false);
  assert.equal(inChina(undefined), false);
});
