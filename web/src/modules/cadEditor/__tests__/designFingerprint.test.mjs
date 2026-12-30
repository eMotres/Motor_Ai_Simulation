import test from 'node:test';
import assert from 'node:assert/strict';
import { createDesignTracker, sameDesign } from '../designFingerprint.ts';

const doc = (revision, data = { format: 'solidcraft/104', params: [{ name: 'length', expr: '1', unit: 'mm', comment: '', model: 1 }], features: [{ name: 'body', appearance: { color: '#aaa' } }] }) =>
  ({ document_id: 'd', revision, format: 'json', text: JSON.stringify(data) });
const rev = (revision) => ({ document_id: 'd', revision });

test('presentation and timestamp changes compare clean; saved definitions remain significant', () => {
  const left = JSON.stringify({ features: [{ name: 'a', appearance: { color: '#aaa' } }], metadata: { updated_at: 'one' }, camera: { x: 1 }, visibility: false });
  const right = JSON.stringify({ visibility: true, camera: { x: 2 }, metadata: { updated_at: 'two' }, features: [{ appearance: { color: '#aaa' }, name: 'a' }] });
  assert.equal(sameDesign(left, right), true);
  assert.equal(sameDesign('{}', '{"metadata":{"saved_at":"now"}}'), true);
  assert.equal(sameDesign('{"saved_sections":[]}', '{"saved_sections":[{"name":"cut"}]}'), false);
});

test('tiny dimensions, names, colours, material and component placement are real changes', () => {
  const base = { params: [{ expr: 1 }], sketches: [], features: [], components: [{ name: 'a', transform: [0, 0, 0], material: 'steel', appearance: { color: '#fff' } }] };
  for (const changed of [
    { ...base, params: [{ expr: 1 + 1e-12 }] },
    { ...base, sketches: [{ name: 's' }] },
    { ...base, features: [{ name: 'f' }] },
    { ...base, components: [{ ...base.components[0], transform: [0, 0, 1] }] },
    { ...base, components: [{ ...base.components[0], material: 'aluminium' }] },
    { ...base, components: [{ ...base.components[0], appearance: { color: '#000' } }] },
    { ...base, components: [{ ...base.components[0], name: 'b' }] },
  ]) assert.equal(sameDesign(JSON.stringify(base), JSON.stringify(changed)), false);
  assert.equal(sameDesign('{"n":1.0,"z":-0}', '{"z":0,"n":1}'), true);
  assert.equal(sameDesign('{"__proto__":{"x":1}}', '{"__proto__":{"x":2}}'), false);
  for (const malformed of ['null', '[]', '1e400', '{']) assert.throws(() => sameDesign(malformed, '{}'));
});

test('settled hide/show, late revision and undo to original content resolve clean', async () => {
  const tracker = createDesignTracker();
  tracker.opened(rev(1), doc(1));
  tracker.observe(rev(2));
  assert.equal(tracker.observe(rev(2)).stable, true);
  assert.equal(await tracker.compare(async () => doc(2, { ...JSON.parse(doc(1).text), camera: { x: 9 } }), async () => rev(2)), false);
  tracker.observe(rev(3));
  assert.equal(await tracker.compare(async () => doc(3, JSON.parse(doc(1).text)), async () => rev(3)), false);
});

test('parameter change, comparison race and failed export fail closed', async () => {
  const tracker = createDesignTracker();
  tracker.opened(rev(1), doc(1));
  tracker.observe(rev(2));
  assert.equal(await tracker.compare(async () => doc(2, { params: [{ name: 'length', expr: '2' }] }), async () => rev(2)), true);
  tracker.observe(rev(3));
  assert.equal(await tracker.compare(async () => doc(3), async () => rev(3)), false);
  tracker.observe(rev(4));
  assert.equal(await tracker.compare(async () => doc(4), async () => rev(5)), null);
  tracker.observe(rev(5));
  assert.equal(await tracker.compare(async () => { throw new Error('failed'); }, async () => rev(5)), true);
});

test('unchanged idle revision does not export repeatedly; save rebaselines', async () => {
  const tracker = createDesignTracker();
  tracker.opened(rev(1), doc(1));
  let exports = 0;
  for (let i = 0; i < 10; i++) {
    tracker.observe(rev(1));
    assert.equal(await tracker.compare(async () => { exports++; return doc(1); }, async () => rev(1)), false);
  }
  assert.equal(exports, 0);
  tracker.observe(rev(2));
  const updated = doc(2, { params: [{ name: 'length', expr: '2' }] });
  assert.equal(await tracker.compare(async () => updated, async () => rev(2)), true);
  tracker.saved(updated);
  assert.equal(tracker.dirty, false);
  assert.equal(tracker.savedRevision, 'd:2');
});

test('a view revision is exported once, then idle polls reuse its clean verdict', async () => {
  const tracker = createDesignTracker();
  tracker.opened(rev(1), doc(1));
  tracker.observe(rev(2));
  let count = 0;
  for (let i = 0; i < 10; i++) {
    tracker.observe(rev(2));
    assert.equal(await tracker.compare(async () => { count++; return doc(2); }, async () => rev(2)), false);
  }
  assert.equal(count, 1);
});

test('a fresh full design resets a packed baseline; a warm frame retains its original baseline', async () => {
  const packed = createDesignTracker();
  packed.opened(rev(1), doc(1));
  packed.observe(rev(2));
  assert.equal(await packed.compare(async () => doc(2, { features: [{ name: 'changed' }] }), async () => rev(2)), true);
  // Warm reuse must keep this tracker; it cannot rebaseline from revision 2.
  assert.equal(packed.dirty, true);
  const whole = createDesignTracker();
  whole.opened({ document_id: 'whole', revision: 1 }, { ...doc(1), document_id: 'whole' });
  assert.equal(whole.dirty, false);
  assert.equal(whole.savedRevision, 'whole:1');
});

test('stale comparison and malformed revision cannot publish a clean verdict', async () => {
  const tracker = createDesignTracker();
  tracker.opened(rev(1), doc(1));
  tracker.observe(rev(2));
  let finish;
  const exportLater = () => new Promise((resolve) => { finish = resolve; });
  const waiting = tracker.compare(exportLater, async () => rev(2));
  tracker.observe(rev(3));
  finish(doc(2));
  assert.equal(await waiting, null);
  assert.equal(await tracker.compare(async () => ({ format: 'json', text: doc(1).text }), async () => rev(3)), true);
  tracker.observe(rev(4));
  assert.equal(await tracker.compare(async () => doc(4), async () => { throw new Error('revision failed'); }), true);
});

test('without a base the opened revision is unchanged, every later one counts as changed', async () => {
  const tracker = createDesignTracker();
  tracker.opened(rev(1), null);
  tracker.observe(rev(1));
  assert.equal(await tracker.compare(async () => { throw new Error('not asked for'); }, async () => rev(1)), false);
  tracker.observe(rev(2));
  assert.equal(await tracker.compare(async () => doc(2), async () => rev(2)), true);
  tracker.observe(rev(2));
  assert.equal(tracker.dirty, true);
});

test('ordinary undo to the saved revision resolves without a forced export', async () => {
  const tracker = createDesignTracker();
  tracker.opened(rev(1), doc(1));
  tracker.observe(rev(2));
  assert.equal(await tracker.compare(async () => doc(2, { params: [{ expr: '2' }] }), async () => rev(2)), true);
  tracker.observe(rev(1));
  assert.equal(await tracker.compare(async () => doc(1), async () => rev(1)), false);
});
