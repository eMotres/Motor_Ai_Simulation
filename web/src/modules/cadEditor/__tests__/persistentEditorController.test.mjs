import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createEditorController, guardLeaseCall } from '../persistentEditorController.ts';

test('the previous turn finishes release before a different owner appears', async () => {
  const events = [];
  let finish;
  const host = createEditorController((owner) => events.push(`owner:${owner}`));
  await host.acquire('project:p:m1', async () => { events.push('release:start'); await new Promise((done) => { finish = done; }); events.push('release:done'); return true; });
  const next = host.acquire('admin:m2', () => true);
  await Promise.resolve();
  assert.equal(host.current().owner, 'project:p:m1');
  finish();
  await next;
  assert.deepEqual(events, ['owner:project:p:m1', 'release:start', 'release:done', 'owner:null', 'owner:admin:m2']);
});

test('a refused owner transfer keeps the old owner and its generation', async () => {
  const host = createEditorController();
  const old = await host.acquire('project:p:m1', () => false);
  assert.equal(await host.acquire('admin:m2', () => true), null);
  assert.deepEqual(host.current(), { owner: old.owner, generation: old.generation });
});

test('old leases and handles cannot act after release or replacement', async () => {
  const host = createEditorController();
  const old = await host.acquire('project:p:m1', () => true);
  let resolve;
  const work = guardLeaseCall(() => host.current().generation === old.generation, () => new Promise((done) => { resolve = done; }));
  await host.releaseCurrent(true);
  await host.acquire('admin:m2', () => true);
  resolve('old bytes');
  await assert.rejects(work, /Editor owner changed/);
  await assert.rejects(() => guardLeaseCall(() => host.current().generation === old.generation, async () => 'old bytes'), /Editor owner changed/);
  await old.release();
  assert.equal(host.current().owner, 'admin:m2');
});

test('confirmed route release skips only confirmation and still awaits turn release', async () => {
  const seen = [];
  const host = createEditorController();
  await host.acquire('project:p:m1', async (confirmed) => { seen.push(confirmed); return true; });
  assert.equal(await host.releaseCurrent(true), true);
  assert.deepEqual(seen, [true]);
  assert.equal(host.current().owner, null);
});

test('account reset hides the old owner before its release finishes', async () => {
  let finish;
  const host = createEditorController();
  const old = await host.acquire('old-account', () => new Promise((done) => { finish = done; }));
  host.forceReset();
  assert.equal(host.current().owner, null);
  assert.notEqual(host.current().generation, old.generation);
  const fresh = await host.acquire('new-account', () => true);
  assert.equal(host.current().owner, 'new-account');
  await Promise.resolve();
  finish(true);
  await Promise.resolve();
  assert.equal(host.current().owner, 'new-account');
  await fresh.release();
});

test('a release queued before account reset cannot clear the new owner', async () => {
  let finish;
  const host = createEditorController();
  const pending = new Promise((done) => { finish = done; });
  await host.acquire('old-account', () => pending);
  const transferring = host.acquire('other-old-owner', () => true);
  await Promise.resolve();
  const staleRelease = host.releaseCurrent(true);
  host.forceReset();
  const fresh = await host.acquire('new-account', () => true);
  finish(true);
  assert.equal(await transferring, null);
  assert.equal(await staleRelease, true);
  assert.equal(host.current().owner, 'new-account');
  await fresh.release();
});

test('the permanent host guards every page handle and retains one iframe for same-account navigation', () => {
  const host = readFileSync(new URL('../persistentEditorHost.tsx', import.meta.url), 'utf8');
  for (const method of ['save', 'exportText', 'change', 'section', 'during']) assert.match(host, new RegExp(`${method}: \\([^\\n]*checked\\(`));
  assert.match(host, /<SolidCraftEditor key=\{picture\.engineEpoch\}/);
  assert.match(host, /retainFrameOnClose ownershipEpoch=\{generation\}/);
  assert.match(host, /reset: async \(\) => \{ controller\.forceReset\(\)/);
});
