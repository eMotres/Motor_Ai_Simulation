import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const { pollDelay } = await import('../pollDelay.ts');

test('pollDelay preserves normal cadence and applies bounded exponential backoff', () => {
  for (const normal of [350, 1500, 2000, 4000]) {
    assert.equal(pollDelay(normal, 0, null), normal);
    assert.equal(pollDelay(normal, 0, '60'), normal);
  }
  assert.deepEqual([1, 2, 3, 4, 5, 6, 20].map(n => pollDelay(350, n, null)),
    [2000, 4000, 8000, 16000, 30000, 30000, 30000]);
  assert.equal(pollDelay(Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER, null), Number.MAX_SAFE_INTEGER);
  assert.equal(pollDelay(4000, 1, null), 4000);
  assert.equal(pollDelay(1500, 0, '60'), 1500);
  assert.equal(pollDelay(2000, 0, '60'), 2000);
  assert.equal(pollDelay(40000, 1, null), 40000);
  assert.equal(pollDelay(70000, 1, null), 70000);
});

test('pollDelay accepts whole second Retry-After, capped at 60 seconds', () => {
  assert.equal(pollDelay(350, 1, '3'), 3000);
  assert.equal(pollDelay(350, 1, '2'), 2000);
  assert.equal(pollDelay(350, 2, '2'), 4000);
  assert.equal(pollDelay(350, 1, '0'), 2000);
  assert.equal(pollDelay(350, 1, ' 3 '), 3000);
  assert.equal(pollDelay(350, 1, '999999999999999999999'), 60000);
  assert.equal(pollDelay(350, 1, '60'), 60000);
  assert.equal(pollDelay(350, 1, '61'), 60000);
  assert.equal(pollDelay(70000, 1, '999'), 70000);
  assert.equal(pollDelay(350, 1, '9'.repeat(400)), 60000);
  for (const value of ['', '   ', '-1', '+2', '1.5', '1e2', '2 seconds', 'NaN', 'Infinity', 'tomorrow', 'Wed, 21 Oct 2015 07:28:00 GMT', null])
    assert.equal(pollDelay(350, 1, value), 2000);
});

test('the three target pollers use pollDelay and count refusal failures', () => {
  const files = [
    '../../components/simulation/TransientCharts.tsx',
    '../../components/common/SolveProgressStrip.tsx',
    '../../components/simulation/SimulationPanel.tsx',
  ].map(path => fs.readFileSync(new URL(path, import.meta.url), 'utf8'));
  const normals = ['misses > 3 ? 1500 : 350', 'p?.running || p?.queued ? 350 : 1500', 'fieldJobs > 0 ? 2000 : 4000'];
  files.forEach((source, index) => {
    assert.match(source, /import \{ pollDelay \} from ['"]\.\.\/\.\.\/lib\/pollDelay['"]/);
    assert.match(source, /pollDelay\(/);
    assert.match(source, /failures = Math\.min\(failures \+ 1, 99\)/);
    assert.match(source, /failures = 0/);
    assert.match(source, /!r\.ok/);
    assert.ok(source.includes(`pollDelay(${normals[index]}, failures`));
    assert.ok((source.match(/failures = Math\.min\(failures \+ 1, 99\)/g) || []).length >= 2);
    assert.ok((source.match(/failures = 0/g) || []).length >= 2);
  });
});
