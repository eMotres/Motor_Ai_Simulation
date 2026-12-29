import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const file = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'cadAssemblyScene.ts');
const out = await build({ entryPoints: [file], bundle: true, format: 'esm', write: false, define: { 'import.meta.env': '{}' } });
const { AssemblySceneLoader, applyAssemblyPlace, intrinsicXYZ } = await import(`data:text/javascript;base64,${Buffer.from(out.outputFiles[0].text).toString('base64')}`);

test('assembly placement uses millimetres and intrinsic XYZ degrees', async () => {
  const { Group } = await import('three');
  const group = new Group();
  applyAssemblyPlace(group, { position_mm: [10, 20, 30], rotation_deg: [90, 45, 180] });
  assert.deepEqual([group.position.x, group.position.y, group.position.z], [10, 20, 30]);
  assert.equal(group.rotation.order, 'XYZ');
  assert.deepEqual(intrinsicXYZ([90, 45, 180]).map((value) => Number(value.toFixed(8))), [Math.PI / 2, Math.PI / 4, Math.PI].map((value) => Number(value.toFixed(8))));
});


test('a finished empty assembly loads only its transformed pinned child', async () => {
  const { BoxGeometry, Group, Mesh, MeshBasicMaterial } = await import('three');
  const place = (position_mm) => ({ position_mm, rotation_deg: [0, 0, 0] });
  const child = { project_id: 'p', model_id: 'part', version: 1, files: { state: 'done' }, place: place([2, 3, 4]), children: [] };
  const parent = { project_id: 'p', model_id: 'assembly', version: 1, files: { state: 'done', empty: true }, place: place([10, 0, 0]), children: [child] };
  const loader = new AssemblySceneLoader();
  const fetched = [];
  loader.source = async (node) => {
    fetched.push(node.model_id);
    const group = new Group();
    group.add(new Mesh(new BoxGeometry(1, 1, 1), new MeshBasicMaterial()));
    return group;
  };
  const built = await loader.build(parent);
  assert.deepEqual(fetched, ['part']);
  assert.deepEqual(built.errors, []);
  assert.deepEqual(built.scene.box.min, [11.5, 2.5, 3.5]);
  assert.deepEqual(built.scene.box.max, [12.5, 3.5, 4.5]);
  loader.dispose();
});
