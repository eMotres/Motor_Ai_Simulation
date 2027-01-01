import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const catalogue = JSON.parse(readFileSync(new URL('../../../../../src/motor_ai_sim/machining/tool_catalogue.json', import.meta.url), 'utf8'));

test('catalogue is a browser-readable table of published facts, not synthetic cutter defaults', () => {
  assert.ok(catalogue.tools.length >= 60 && catalogue.tools.length <= 90);
  assert.equal(new Set(catalogue.tools.map(t => t.id)).size, catalogue.tools.length);
  for (const t of catalogue.tools) {
    assert.ok(t.article && t.maker && t.checked_on);
    assert.equal(new URL(t.source_url).protocol, 'https:');
    assert.equal(typeof t.enabled, 'boolean');
    for (const field of ['diameter_mm','flute_length_mm','shank_mm','overall_length_mm','vc_m_min','fz_mm']) {
      assert.ok(t[field] === null || (Number.isFinite(t[field]) && t[field] > 0), `${t.article}: ${field}`);
    }
  }
  const normal = catalogue.tools.find(t => t.article === '3420.00000');
  const slim = catalogue.tools.find(t => t.article === '3220.50000');
  assert.equal(normal.diameter_mm, 34);
  assert.equal(slim.diameter_mm, 28);
  assert.notEqual(normal.thread, slim.thread);
  assert.equal(catalogue.machine.assumed, true);
});
