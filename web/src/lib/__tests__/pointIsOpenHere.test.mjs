// node --test: a browser that finds a motor loaded elsewhere shows "= on point" in the header; the pages below must then know the same point.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { transformSync } from 'esbuild';

const src = readFileSync(new URL('../familyFollow.ts', import.meta.url), 'utf8');
const fn = src.slice(src.indexOf('export function pointIsOpenHere'));
const { code } = transformSync(fn.slice(0, fn.indexOf('\n}\n') + 3), { loader: 'ts', format: 'esm' });
const { pointIsOpenHere } = await import(`data:text/javascript,${encodeURIComponent(code)}`);

const ctx = { active: true, can_write: true, die: 'D 1', config: 'L1', duty: 'rated' };
const applied = { die: 'D 1', config: 'L1', duty: 'rated', at: null, appliedAt: 1 };

test('the point of the header is the open point when the panel stands on it and none is open', () => {
  assert.equal(pointIsOpenHere(ctx, applied, null, true), true);
});

test('nothing is claimed for another point, a changed panel, a released motor, a reader or a point that is open already', () => {
  assert.equal(pointIsOpenHere(ctx, applied, null, false), false);
  assert.equal(pointIsOpenHere(ctx, applied, { duty: 'peak' }, true), false);
  assert.equal(pointIsOpenHere(ctx, null, null, true), false);
  assert.equal(pointIsOpenHere(ctx, { ...applied, released: true }, null, true), false);
  for (const other of [{ die: 'D 2' }, { config: 'L2' }, { duty: 'peak' }, { duty: null }, { active: false }, { can_write: false }])
    assert.equal(pointIsOpenHere({ ...ctx, ...other }, applied, null, true), false, JSON.stringify(other));
  assert.equal(pointIsOpenHere(null, applied, null, true), false);
});
