import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const file = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'cadAssemblyScene.ts');
const out = await build({ entryPoints: [file], bundle: true, format: 'esm', write: false, define: { 'import.meta.env': '{}' } });
const { applyAssemblyPlace, intrinsicXYZ } = await import(`data:text/javascript;base64,${Buffer.from(out.outputFiles[0].text).toString('base64')}`);

test('assembly placement uses millimetres and intrinsic XYZ degrees', async () => {
  const { Group } = await import('three');
  const group = new Group();
  applyAssemblyPlace(group, { position_mm: [10, 20, 30], rotation_deg: [90, 45, 180] });
  assert.deepEqual([group.position.x, group.position.y, group.position.z], [10, 20, 30]);
  assert.equal(group.rotation.order, 'XYZ');
  assert.deepEqual(intrinsicXYZ([90, 45, 180]).map((value) => Number(value.toFixed(8))), [Math.PI / 2, Math.PI / 4, Math.PI].map((value) => Number(value.toFixed(8))));
});
