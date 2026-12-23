// node --test - the Electromagnetic field view shows the loaded point's OWN stored map (2026-12-21).
// A loaded catalogue point whose duty has fields/em.npz showed "field not solved for this machine" on the EM tab: the
// stored-map fallback (lib/storedPointResult + StoredPointMap) was used by the Thermal and Mechanical tabs only.
// Also: two dies whose names read alike ("X 150_35" and "X 150_35 new") are two points - the key carries the die's
// stored name, so the lookup reads the loaded die's file.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

let R = null;
try { R = await import('../resultOwner.ts'); } catch { /* old Node */ }
const t = R ? test : test.skip;

t('two dies whose names read alike are two points, and the key gives back the loaded die', () => {
  const a = R.pointKeyOf({ die: 'CIANO28 150_35', config: 'L35', duty: 'rated' });
  const b = R.pointKeyOf({ die: 'CIANO28 150_35 new', config: 'L35', duty: 'rated' });
  assert.notEqual(a, b);
  assert.equal(R.pointOfKey(b).die, 'CIANO28 150_35 new');
});

test('the EM field view looks the stored em map up and draws it read-only until Re-solve', () => {
  const src = readFileSync(new URL('../../components/simulation/FemFieldChart.tsx', import.meta.url), 'utf8');
  assert.match(src, /loadStoredPoint\(pointKey, 'em'/);
  assert.match(src, /<StoredPointMap stored=\{stored\} what="electromagnetic">/);
  // never for the animation viewer's frames (payloadOverride), never while a field of its own is on screen
  assert.match(src, /const showStored = !payload && !busy && !azProbing && !payloadOverride/);
  const lib = readFileSync(new URL('../storedPointResult.ts', import.meta.url), 'utf8');
  assert.match(lib, /export type StoredKind = FieldKind;/);
});
