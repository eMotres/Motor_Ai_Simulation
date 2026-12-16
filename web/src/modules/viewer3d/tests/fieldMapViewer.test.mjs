import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as THREE from 'three';
import { computeGolden } from './fieldViewerGolden.mjs';
import * as Colour from '../internal/fieldColour.ts';
import * as Scale from '../internal/fieldScale.ts';
import * as Output from '../internal/fieldOutput.ts';

// Captured from the viewer's original code (common/FieldViewer + fieldOutput + simulation/fieldView) before it moved: the moved code must give the same numbers.
const GOLDEN = JSON.parse(readFileSync(new URL('./fixtures/fieldViewerGolden.json', import.meta.url), 'utf8'));

test('colours, scales, nodal geometry, extrema, parts and part restriction equal what the viewer produced before the move', () => {
  const got = JSON.parse(JSON.stringify(computeGolden({ ...Colour, ...Scale, ...Output }, THREE)));
  assert.deepEqual(got, GOLDEN);
});

test('the jet ramp has one definition: the 0..255 ramp of the legend is the 0..1 ramp of the painted field', () => {
  for (const t of [0, 0.1, 0.37, 0.5, 0.9, 1]) assert.deepEqual(Colour.jet01(t), Colour.jet(t).map((c) => c * 255));
});
