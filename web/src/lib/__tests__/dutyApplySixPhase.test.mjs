import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

const src = readFileSync(new URL('../dutyApply.ts', import.meta.url), 'utf8');
const start = src.indexOf('const six = Number(');
const end = src.indexOf('} : undefined;', start);
/** The winding a duty load sends, computed by the lines of dutyApply.ts themselves. */
const winding = new Function('p', `${ts.transpile(src.slice(start, end + 14), { target: ts.ScriptTarget.ES2022 })}\nreturn windingForLoad;`);

test('a duty load sends the six-phase split with the connection, and phases 3 otherwise', () => {
  assert.ok(start > 0 && end > start);
  assert.deepEqual(winding({ sim: { connection: '2P' }, winding: { phases: 6, layers: 2, set1_paths: '0,2' } }),
    { connection: '2P', layers: 2, phases: 6, set1_paths: '0,2', set_neutrals: 'isolated' });
  assert.equal(winding({ sim: { connection: '2P' }, winding: { phases: '6', set_neutrals: 'common' } }).set_neutrals, 'common');
  assert.deepEqual(winding({ sim: { connection: '4S' }, winding: { phases: 3, layers: 1, set1_paths: '0,2' } }), { connection: '4S', layers: 1, phases: 3 });
  assert.equal(winding({ sim: { connection: '4S' } }).phases, 3);           // always sent, so an earlier six-phase one is cleared
  assert.equal(winding({ sim: {}, winding: { phases: 6 } }), undefined);
});

test('geometry and winding go to the server in one call', () => {
  assert.match(src, /updateGeometryViaApi\(p\.geometry, \{ winding: windingForLoad \}\)/);
});
