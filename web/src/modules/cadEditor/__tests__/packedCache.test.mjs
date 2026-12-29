import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createPackedCache } from '../packedCache.ts';

const bytes = (text) => new TextEncoder().encode(text);
const sha = async (data) => createHash('sha256').update(data).digest('hex');
const ticket = async (data) => ({ path: '/api/cad-editor/open/fresh/model.sc', packed_sha256: await sha(data) });
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };

function fakeStorage() {
  const entries = new Map();
  const calls = { open: 0, match: 0, put: 0, delete: 0 };
  const cache = {
    keys: async () => [...entries.keys()].map((url) => new Request(url)),
    match: async (key) => { calls.match++; const data = entries.get(typeof key === 'string' ? key : key.url); return data ? new Response(data) : undefined; },
    put: async (key, response) => { calls.put++; entries.set(typeof key === 'string' ? key : key.url, new Uint8Array(await response.arrayBuffer())); },
    delete: async (key) => { calls.delete++; return entries.delete(typeof key === 'string' ? key : key.url); },
  };
  return { entries, calls, cache, storage: { open: async () => { calls.open++; return cache; } } };
}

function setup(store, source, extras = {}) {
  let account = 'one@example.test', downloads = 0;
  const cache = createPackedCache({ cacheStorage: store.storage, accountIdentity: () => account, sha256: sha,
    fetcher: async () => { downloads++; return new Response(source); }, ...extras });
  return { cache, get downloads() { return downloads; }, account: (next) => { account = next; } };
}

test('every opening asks for a fresh ticket before lookup; a verified hit skips download', async () => {
  const store = fakeStorage(), source = bytes('packed-a'), client = setup(store, source);
  let tickets = 0;
  const ask = async () => { tickets++; assert.equal(store.calls.match, tickets === 1 ? 0 : 2); return ticket(source); };
  assert.deepEqual(await client.cache.open(ask), source);
  const firstMatches = store.calls.match;
  assert.deepEqual(await client.cache.open(async () => { tickets++; assert.equal(store.calls.match, firstMatches); return ticket(source); }), source);
  assert.equal(tickets, 2);
  assert.equal(client.downloads, 1);
  assert.equal([...store.entries.keys()].filter((key) => key.includes('/item/')).length, 1);
  assert.ok([...store.entries.keys()].every((key) => !key.includes('one%40example') && !key.includes('/open/fresh/')));
});

test('a refused or malformed fresh ticket never reads warm cached bytes', async () => {
  const store = fakeStorage(), source = bytes('packed-a'), client = setup(store, source);
  await client.cache.open(() => ticket(source));
  const before = { ...store.calls }, downloads = client.downloads;
  await assert.rejects(client.cache.open(async () => { throw new Error('forbidden'); }), /forbidden/);
  await assert.rejects(client.cache.open(async () => ({ path: '/api/cad-editor/open/x', packed_sha256: 'bad' })), /invalid packed ticket/);
  assert.deepEqual(store.calls, before);
  assert.equal(client.downloads, downloads);
});

test('corrupt hit is deleted and replaced only by verified network bytes', async () => {
  const store = fakeStorage(), source = bytes('packed-a'), client = setup(store, source);
  await client.cache.open(() => ticket(source));
  const item = [...store.entries.keys()].find((key) => key.includes('/item/'));
  store.entries.set(item, bytes('corrupt'));
  assert.deepEqual(await client.cache.open(() => ticket(source)), source);
  assert.equal(client.downloads, 2);
  assert.deepEqual(store.entries.get(item), source);
  const wrong = setup(fakeStorage(), bytes('not-the-ticket'));
  await assert.rejects(wrong.cache.open(() => ticket(source)), /packed hash mismatch/);
});

test('FIFO and byte budgets persist through a new helper instance', async () => {
  const store = fakeStorage();
  let source = bytes('one');
  const make = () => createPackedCache({ cacheStorage: store.storage, accountIdentity: () => 'same', sha256: sha,
    fetcher: async () => new Response(source), maxFiles: 2, maxBytes: 6 });
  const first = make();
  await first.open(() => ticket(source));
  source = bytes('two'); await first.open(() => ticket(source));
  source = bytes('one'); await make().open(() => ticket(source)); // hit must not promote the oldest
  source = bytes('six'); await make().open(() => ticket(source));
  const keys = [...store.entries.keys()].filter((key) => key.includes('/item/'));
  assert.equal(keys.length, 2);
  assert.ok(!keys.some((key) => key.endsWith(createHash('sha256').update('one').digest('hex'))));
  assert.ok(keys.some((key) => key.endsWith(createHash('sha256').update('two').digest('hex'))));
});

test('byte budget evicts before adding a new item even with free file slots', async () => {
  const store = fakeStorage();
  let source = bytes('one');
  const cache = createPackedCache({ cacheStorage: store.storage, accountIdentity: () => 'same', sha256: sha,
    fetcher: async () => new Response(source), maxFiles: 8, maxBytes: 5 });
  await cache.open(() => ticket(source));
  source = bytes('two'); await cache.open(() => ticket(source));
  const items = [...store.entries.values()].filter((value) => value.byteLength === 3);
  assert.deepEqual(items, [bytes('two')]);
});

test('reset physically removes own entries and rejects a pending ticket even for the same account', async () => {
  const store = fakeStorage(), source = bytes('packed-a'), client = setup(store, source);
  await client.cache.open(() => ticket(source));
  const waiting = deferred();
  const pending = client.cache.open(() => waiting.promise);
  await client.cache.reset();
  assert.equal(store.entries.size, 0);
  waiting.resolve(await ticket(source));
  await assert.rejects(pending, /account changed/);
});

test('account change during cache hashing rejects stale bytes and clears previous account', async () => {
  const store = fakeStorage(), source = bytes('packed-a');
  let account = 'first', hold = false, started;
  const wait = deferred();
  const cache = createPackedCache({ cacheStorage: store.storage, accountIdentity: () => account,
    sha256: async (data) => { if (hold && data.length === source.length) { started?.(); await wait.promise; } return sha(data); },
    fetcher: async () => new Response(source) });
  await cache.open(() => ticket(source));
  hold = true;
  const hashing = new Promise((done) => { started = done; });
  const pending = cache.open(() => ticket(source));
  await hashing;
  account = 'second';
  await cache.reset();
  wait.resolve();
  await assert.rejects(pending, /account changed/);
  assert.equal(store.entries.size, 0);
});

test('reset during download invalidates its bytes before use', async () => {
  const store = fakeStorage(), source = bytes('packed-a'), waiting = deferred(), started = deferred();
  const client = setup(store, source, { fetcher: async () => { started.resolve(); await waiting.promise; return new Response(source); } });
  const pending = client.cache.open(() => ticket(source));
  await started.promise;
  await client.cache.reset();
  waiting.resolve();
  await assert.rejects(pending, /account changed/);
  assert.equal([...store.entries.keys()].filter((key) => key.includes('/item/')).length, 0);
});

test('reset during a pending put clears its eventual write and rejects stale bytes', async () => {
  const store = fakeStorage(), source = bytes('packed-a'), waiting = deferred(), started = deferred();
  const original = store.cache.put;
  store.cache.put = async (key, response) => {
    if (String(key).includes('/item/')) { started.resolve(); await waiting.promise; }
    return original(key, response);
  };
  const client = setup(store, source);
  const pending = client.cache.open(() => ticket(source));
  await started.promise;
  const clearing = client.cache.reset();
  waiting.resolve();
  await clearing;
  await assert.rejects(pending, /account changed/);
  assert.equal(store.entries.size, 0);
});

test('unavailable storage and oversized files use verified network without caching', async () => {
  const source = bytes('oversized');
  const broken = setup({ storage: { open: async () => { throw new Error('denied'); } } }, source);
  assert.deepEqual(await broken.cache.open(() => ticket(source)), source);
  const store = fakeStorage(), oversized = setup(store, source, { maxBytes: 3 });
  assert.deepEqual(await oversized.cache.open(() => ticket(source)), source);
  assert.equal([...store.entries.keys()].filter((key) => key.includes('/item/')).length, 0);
});
