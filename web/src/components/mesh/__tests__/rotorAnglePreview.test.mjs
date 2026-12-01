// node --test - the Mesh tab's "Rotor angle" slider (preview only) must redraw the mesh.
// 2026-12-01: the slider moved its number and nothing else.  With the Rebuild button gone (89a22205) the debounced auto-rebuild effect is the only
// thing that re-fetches the mesh, and its dependency list did not name rotorAngle.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const src = readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'MeshPanel.tsx'), 'utf8').replace(/\r\n/g, '\n');

test('the auto-rebuild effect depends on the rotor angle', () => {
  const at = src.indexOf('const densityFirstRun = useRef(true);');
  assert.ok(at > 0, 'the auto-rebuild effect exists');
  const end = src.indexOf(']);', at);
  const deps = src.slice(src.lastIndexOf('}, [cfgLoaded', end), end);
  assert.match(deps, /\brotorAngle\b/, 'rotorAngle must be a dependency of the effect that calls fetchFemMesh');
  assert.match(deps, /\bmeshSizeMm\b/, 'the other mesh settings stay (guards the slice)');
});

test('the build request carries the rotor angle (so a rebuild draws the rotated rotor)', () => {
  assert.match(src, /rotor_angle_deg:\s+rotorAngle\.toString\(\)/);
});

test('the slider writes the state the effect watches', () => {
  assert.match(src, /onChange=\{\(_, v\) => setRotorAngle\(v as number\)\}/);
});
