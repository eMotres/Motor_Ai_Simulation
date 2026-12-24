// node --test - a loss of the Compare table and of the field picture has the name and the parts it has on the Simulation card.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const labelOf = (src, key) => src.match(new RegExp(`\\{ key: '${key}',\\s+label: '([^']+)'`))?.[1];

test('P_solid_W is magnets + shaft + sleeve in the summary, so it is not called the magnet loss', () => {
  const py = read('../../../../../src/motor_ai_sim/routes/simulation.py');
  assert.match(py, /"P_solid_W":\s+round\(_Pmag \+ _Pshaft \+ _Psleeve, 1\)/);
  assert.match(py, /"P_mag_W":\s+round\(_Pmag, 1\)/);
  const compare = read('../ComparePanel.tsx');
  assert.equal(labelOf(compare, 'P_solid_W'), 'Rotor eddy loss');
  assert.equal(labelOf(compare, 'P_mag_W'), 'Magnet loss');
});

test('the loss list beside the field picture takes the magnets alone', () => {
  assert.match(read('../../simulation/FemFieldChart.tsx'), /P_mag_eddy_W: computedNumber\(t\.summary\?\.P_mag_W \?\? t\.summary\?\.P_solid_W\)/);
});
