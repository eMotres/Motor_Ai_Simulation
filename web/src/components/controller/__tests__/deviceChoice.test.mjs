// node --test: the Controller page never chooses a power device by itself.
// It took the first card of the list (an 800 A IGBT module) for every configuration without a stored one, and the
// auto-save then wrote it into the configuration.  Now the field stays empty and red, and Solve stays off.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('../ControllerPanel.tsx', import.meta.url), 'utf8');

test('no device is picked for the user', () => {
  assert.doesNotMatch(src, /setDevice\(\s*p\s*=>/);
  assert.doesNotMatch(src, /setDevice\([^)]*first/);
});

test('an empty device field is marked and Solve is off', () => {
  assert.match(src, /error=\{devices\.length > 0 && !device\}/);
  assert.match(src, /disabled=\{busy \|\| !device\}/);
});
