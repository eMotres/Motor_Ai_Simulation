import test from 'node:test';
import assert from 'node:assert/strict';
import { BoxGeometry, DecrementWrapStencilOp, Group, IncrementWrapStencilOp, NotEqualStencilFunc, Mesh, MeshStandardMaterial, Plane, Vector3 } from 'three';
import { MAX_BUCKETS, SectionCap, capPose, colourBuckets } from '../internal/sectionCap.ts';

const model = (colours) => {
  const root = new Group();
  const node = new Group(); node.name = 'Model'; root.add(node);
  colours.forEach((c, i) => { const m = new Mesh(new BoxGeometry(1, 1, 1), new MeshStandardMaterial({ color: c })); m.name = `Part_${i + 1}`; m.position.x = i * 3; node.add(m); });
  root.updateMatrixWorld(true);
  return { root, node };
};

test('colours share a bucket by value, and the colours beyond the limit share the last one', () => {
  const b = colourBuckets([1, 2, 1, 3]);
  assert.deepEqual([...b.entries()], [[1, 0], [2, 1], [3, 2]]);
  const many = colourBuckets(Array.from({ length: MAX_BUCKETS + 5 }, (_, i) => i));
  assert.equal(Math.max(...many.values()), MAX_BUCKETS - 1);
});

test('the cap plane lies on the section plane and faces the kept side', () => {
  const plane = new Plane(new Vector3(-1, 0, 0), 12);        // keeps x <= 12
  const { point, target } = capPose(plane);
  assert.deepEqual([point.x, point.y, point.z].map((v) => v + 0), [12, 0, 0]);
  assert.deepEqual([target.x - point.x, target.y - point.y, target.z - point.z].map((v) => v + 0), [-1, 0, 0]);
});

test('a cut builds two stencil copies per body and one cap per colour, drawn in order; off draws nothing', () => {
  const plane = new Plane(new Vector3(0, 0, -1), 0);
  const cap = new SectionCap(plane);
  const { root } = model([0xff0000, 0xff0000, 0x00ff00]);
  cap.update(root, false, 10);
  assert.equal(cap.group.visible, false);
  assert.equal(cap.group.children.length, 0);                 // never cut, nothing built
  cap.update(root, true, 10);
  assert.equal(cap.group.visible, true);
  const copies = cap.group.children.filter((c) => c.geometry.type === 'BoxGeometry');
  const caps = cap.group.children.filter((c) => c.geometry.type === 'PlaneGeometry');
  assert.equal(copies.length, 6);
  assert.equal(caps.length, 2);
  const m = (c) => c.material;
  assert.ok(copies.every((c) => m(c).colorWrite === false && m(c).stencilWrite && m(c).depthTest === false && m(c).clippingPlanes[0] === plane));
  assert.equal(copies.filter((c) => m(c).stencilZPass === IncrementWrapStencilOp).length, 3);   // back faces count up
  assert.equal(copies.filter((c) => m(c).stencilZPass === DecrementWrapStencilOp).length, 3);   // front faces count down
  assert.ok(caps.every((c) => m(c).stencilFunc === NotEqualStencilFunc && m(c).stencilRef === 0 && !m(c).clippingPlanes?.length));   // NotEqual 0, not clipped
  const order = (list) => list.map((c) => c.renderOrder);
  assert.ok(Math.max(...order(copies.filter((c) => c.renderOrder < 20))) < Math.min(...order(caps)));
  assert.notEqual(caps[0].renderOrder, caps[1].renderOrder);
  assert.ok(!cap.group.children.some((c) => c.raycast !== undefined && c.raycast.toString().length > 20));
});

test('a hidden body or a hidden group has no stencil copies drawn, and a moved body moves its copies', () => {
  const plane = new Plane(new Vector3(0, 0, -1), 0);
  const cap = new SectionCap(plane);
  const { root, node } = model([1, 2, 3]);
  cap.update(root, true, 10);
  node.children[1].visible = false;
  node.children[2].position.x += 100; root.updateMatrixWorld(true);
  cap.update(root, true, 10);
  const shown = cap.group.children.filter((c) => c.geometry.type === 'BoxGeometry' && c.visible);
  assert.equal(shown.length, 4);
  const moved = cap.group.children.filter((c) => c.geometry.type === 'BoxGeometry' && c.matrix.elements[12] > 100);
  assert.equal(moved.length, 2);
  node.visible = false;
  cap.update(root, true, 10);
  assert.equal(cap.group.children.filter((c) => c.geometry.type === 'BoxGeometry' && c.visible).length, 0);
});

test('reset removes everything and a new model builds again', () => {
  const cap = new SectionCap(new Plane(new Vector3(0, 0, -1), 0));
  cap.update(model([1]).root, true, 10);
  cap.reset();
  assert.equal(cap.group.children.length, 0);
  cap.update(model([1, 2]).root, true, 10);
  assert.equal(cap.group.children.filter((c) => c.geometry.type === 'BoxGeometry').length, 4);
});
