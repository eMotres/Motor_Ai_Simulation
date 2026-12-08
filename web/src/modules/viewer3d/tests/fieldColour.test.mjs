import test from 'node:test';
import assert from 'node:assert/strict';
import { fieldRgb, fieldVertexColours, jet } from '../internal/fieldColour.ts';

// What the field maps' legend shows for 11 bands (components/simulation/fieldView.ts bandColor(k, 11), 0..255 rounded), taken from that function when
// this module was written: the painted field must keep reading like the map beside it.
const LEGEND_11 = [[0, 0, 174], [0, 12, 255], [0, 104, 255], [0, 197, 255], [35, 255, 220], [128, 255, 128], [220, 255, 35], [255, 197, 0], [255, 104, 0], [255, 12, 0], [174, 0, 0]];
const to255 = (rgb) => rgb.map((c) => Math.round(c * 255));

test('a banded value takes the legend swatch of its band', () => {
  LEGEND_11.forEach((swatch, k) => {
    assert.deepEqual(to255(fieldRgb((k + 0.25) / 11, 11)), swatch, `band ${k}`);
    assert.deepEqual(to255(fieldRgb((k + 0.9) / 11, 11)), swatch, `band ${k} (upper part)`);
  });
});

test('the ramp: a continuous value, and the ends', () => {
  assert.deepEqual(fieldRgb(0.37, 0), jet(0.37));                               // 0 bands: a continuous ramp
  assert.deepEqual(to255(jet(0)), [0, 0, 128]);
  assert.deepEqual(to255(jet(1)), [128, 0, 0]);
  assert.deepEqual(to255(jet(0.5)), [128, 255, 128]);
  assert.deepEqual(fieldRgb(1, 11), jet(1));                                    // exactly 1: the shader's band index is `bands`, its centre clamps to the ramp's end
});

test('a fixed payload gives a fixed RGB array (pinned)', () => {
  const rgb = fieldVertexColours([0, 0.25, 0.5, 1, NaN, -3, 7], 11);
  assert.equal(rgb.length, 21);
  assert.deepEqual(rgb.slice(0, 3), fieldRgb(0, 11));
  assert.deepEqual(rgb.slice(12, 15), rgb.slice(0, 3));                         // NaN draws as the lowest band
  assert.deepEqual(rgb.slice(15, 18), rgb.slice(0, 3));                         // clamped below
  assert.deepEqual(rgb.slice(18, 21), rgb.slice(9, 12));                        // clamped above = value 1
  assert.deepEqual(rgb.slice(0, 3).map((c) => Math.round(c * 1e4) / 1e4), [0, 0, 0.6818]);
  assert.deepEqual(rgb.slice(9, 12).map((c) => Math.round(c * 1e4) / 1e4), [0.5, 0, 0]);
});

test('the band shader is the field maps\' shader, character for character', async () => {
  const { readFileSync } = await import('node:fs');
  const { BAND_FRAG, BAND_VERT } = await import('../internal/fieldColour.ts');
  const source = readFileSync(new URL('../../../components/simulation/fieldView.ts', import.meta.url), 'utf8');
  const literal = (name) => new RegExp(`export const ${name} = \`([\\s\\S]*?)\``).exec(source)?.[1];
  assert.equal(BAND_VERT, literal('BAND_VERT'));
  assert.equal(BAND_FRAG, literal('BAND_FRAG'));
});
