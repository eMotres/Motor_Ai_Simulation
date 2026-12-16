// node --test: a motor with no stored duty loads through the same apply (owner 2026-12-05): the payload is asked without a duty,
// the activate call carries none, and no duty name is filed as the active one.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const lib = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const read = (f) => readFileSync(resolve(lib, f), 'utf8');

test('fetchDutyPayload leaves the duty query out when there is no duty', () => {
  const s = read('dutyLocalApply.ts');
  assert.match(s, /duty: string \| null\)\s*:\s*Promise<DutyPayload>/);
  assert.match(s, /\$\{duty \? `\?duty=\$\{encodeURIComponent\(duty\)\}` : ''\}/);
});

test('the apply takes a null duty end to end: the entry points, the activate body, the active-duty marker and the stored runs', () => {
  const d = read('dutyApply.ts'); const l = read('dutyLocalApply.ts');
  assert.match(d, /applyDutyEverywhere\(die: string, cfg: string, duty: string \| null,/);
  assert.match(d, /duty: duty \?\? undefined/);                                   // JSON drops it: the server's activate takes none
  assert.match(d, /if \(duty\) setActiveDuty\(die, cfg, duty\); else clearActiveDuty\(\)/);
  assert.match(l, /applyDutyLocal\(die: string, cfg: string, duty: string \| null,/);
  assert.match(l, /if \(duty\) setActiveDuty\(die, cfg, duty\); else clearActiveDuty\(\)/);
  assert.match(l, /if \(duty\) applyDutyCycleBlock\(/);
  assert.match(l, /if \(!duty\) throw new Error\('no duty: no stored runs'\)/);   // caught by the stored-runs try: nothing is fetched
  assert.match(read('catalogDutyApply.ts'), /duty: string \| null, canWrite/);
});

test('the catalog loads a motor whose button has no duty (the old guard only loaded a row with a duty)', () => {
  const f = read('../components/catalog/FamilyCatalog.tsx');
  assert.ok(!/if \(r\?\.duty\) void applyDuty/.test(f));
  assert.match(f, /ratedOf\(die, cfg\)\?\.duty \?\? null/);
});
