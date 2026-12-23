// node --test - a STORED thermal map opens on a linear °C axis; the live Thermal tab keeps Equalised (owner 2026-12-21).
// A stored quarter map of a 24s/20p stator read as "stitched in pieces": its rank-equalised colour bar put a 2 K seam step and
// a 113 vs 115 C tooth into different bands, across a stator whose whole spread was 102..116 C.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

test('the stored viewer draws the temperature on a linear scale', () => {
  const src = read('../StoredFieldViewer.tsx');
  assert.match(src, /thermalOutputs\(payload as never, m\.id, \{ eqTemp: false, showFlux: false \}\)/);
  assert.doesNotMatch(src, /eqTemp: true/);
});

test('the adapter maps eqTemp false to a linear scale, and the live tab still passes its own switch', () => {
  const ad = read('../../thermal/fieldAdapters.ts');
  assert.match(ad, /scale = opts\.eqTemp\s*\n\s*\? rankScale\(/);
  assert.match(ad, /: linScale\(sorted\[0\]/);
  const live = read('../../thermal/ThermalMap.tsx');
  assert.match(live, /thermalOutputs\(res, view, \{ eqTemp, showFlux \}\)/);
});
