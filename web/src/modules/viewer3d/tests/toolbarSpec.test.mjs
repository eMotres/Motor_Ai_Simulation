import test from 'node:test';
import assert from 'node:assert/strict';
import { controlsFor, treeStartsCollapsed } from '../internal/toolbarSpec.ts';

test('all four hosts use the same toolbar controls by role', () => {
  const expected = ['navigation', 'cube', 'fit', 'home', 'projection', 'edges'];
  for (const host of ['geometryActive', 'geometryFull', 'materialsFull', 'model3d']) {
    assert.deepEqual(controlsFor('simplified'), expected, `${host} simplified`);
    assert.deepEqual(controlsFor('full'), [...expected, 'tree', 'section', 'explode', 'measure'], `${host} full`);
  }
});

test('shared tree begins collapsed below the viewer breakpoint', () => {
  assert.equal(treeStartsCollapsed(899), true);
  assert.equal(treeStartsCollapsed(900), false);
});

test('every host of the viewer passes one of the two toolbar specs; none draws a toolbar of its own', async () => {
  const { readFileSync, readdirSync, statSync } = await import('node:fs');
  const { join } = await import('node:path');
  const root = new URL('../../..', import.meta.url).pathname;
  const files = [];
  const walk = (d) => { for (const n of readdirSync(d)) { const p = join(d, n); if (statSync(p).isDirectory()) { if (n !== '__tests__' && n !== 'tests') walk(p); } else if (p.endsWith('.tsx')) files.push(p); } };
  walk(root);
  const hosts = files.filter((f) => !f.includes('/modules/viewer3d/') && /<UnifiedViewer\b/.test(readFileSync(f, 'utf8')));
  assert.ok(hosts.length >= 8, `hosts found: ${hosts.length}`);
  for (const f of hosts) {
    const src = readFileSync(f, 'utf8');
    for (const at of [...src.matchAll(/<UnifiedViewer\b/g)].map((x) => x.index)) {
      const m = /toolbarSpec=(?:"([^"]*)"|\{)/.exec(src.slice(at, at + 2500));
      assert.ok(m, `${f}: UnifiedViewer without toolbarSpec`);
      if (m[1] !== undefined) assert.ok(['full', 'simplified', 'field'].includes(m[1]), `${f}: toolbarSpec "${m[1]}"`);
    }
    assert.doesNotMatch(src, /<\w*ViewerToolbar\b|<ToggleButtonGroup[^>]*projection/i, `${f}: its own viewer toolbar`);
  }
});

test('a mesh or field scene gets the same row without section, exploded view and measure', () => {
  const field = controlsFor('field');
  assert.deepEqual(field, [...controlsFor('simplified'), 'tree']);
  for (const gone of ['section', 'explode', 'measure']) assert.ok(!field.includes(gone), gone);
  assert.deepEqual(controlsFor('full').filter((c) => field.includes(c)), field);          // never a control of its own: a subset of the full row, in its order
});

test('one viewer renders one navigation cube: the viewer draws its own and no host adds the old overlay cube', async () => {
  const { readFileSync, readdirSync, statSync } = await import('node:fs');
  const { join } = await import('node:path');
  const root = new URL('../../..', import.meta.url).pathname;
  const viewer = readFileSync(join(root, 'modules/viewer3d/internal/UnifiedViewer.tsx'), 'utf8');
  assert.equal((viewer.match(/<NavigationCube\b/g) ?? []).length, 1);
  const files = [];
  const walk = (d) => { for (const n of readdirSync(d)) { const p = join(d, n); if (statSync(p).isDirectory()) { if (n !== '__tests__' && n !== 'tests') walk(p); } else if (p.endsWith('.tsx')) files.push(p); } };
  walk(root);
  // a file that mounts the shared viewer, directly or through the mesh view, must not mount the old overlay cube beside it
  const hosts = files.filter((f) => /<(UnifiedViewer|FemMeshView|Static3DView)\b/.test(readFileSync(f, 'utf8')) || /(MeshPanel|Static3DPanel)\.tsx$/.test(f));
  assert.ok(hosts.length >= 8);
  for (const f of hosts) assert.doesNotMatch(readFileSync(f, 'utf8'), /<Viewcube\b/, `${f} mounts a second cube`);
});
