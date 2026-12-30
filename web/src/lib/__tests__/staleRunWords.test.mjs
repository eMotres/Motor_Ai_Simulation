import test from 'node:test';
import assert from 'node:assert/strict';
import { staleRunWords } from '../staleRun.ts';

test('a run of another operating point says which one', () => {
  const t = staleRunWords({ superseded: { reason: 'other_point', current_arms: 60.914, rpm: 3000, gamma_deg: 0 } });
  assert.match(t, /another operating point \(60\.9 A, 3000 rpm, γ 0°\)/);
  assert.match(staleRunWords({ superseded: { reason: 'other_point', rpm: 1500, current_arms: null } }), /\(1500 rpm\)/);
});

test('the other reasons keep their words', () => {
  assert.equal(staleRunWords({ superseded: { reason: 'before_best_angle' } }),
    'Solved with field weakening, which is not used any more; solve it again.');
  assert.equal(staleRunWords({ superseded: { reason: 'before_best_angle' } }, 'translated reason'), 'translated reason');
  assert.equal(staleRunWords({ superseded: { reason: 'before_gap_fix' } }), 'solved before the air-gap heat-transfer correction');
  assert.equal(staleRunWords({}), 'solved on a different build/materials');
  assert.match(staleRunWords({ superseded: { reason: 'before_coil_placement' } }), /before 26 December 2026 .*coils.*solve it again/);
  assert.match(staleRunWords({ superseded: { reason: 'before_winding_material' } }), /winding conductor .*material card.*solve it again/);
  assert.match(staleRunWords({ superseded: { reason: 'newer_coupled', coupled_at: 'T' } }), /newer coupled result exists \(T\)/);
});
