import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createPackedCache } from '../packedCache.ts';
import { shouldResetPackedSession } from '../packedSession.ts';

const bytes = (text) => new TextEncoder().encode(text);
const sha = async (data) => createHash('sha256').update(data).digest('hex');
const ticket = async (data) => ({ path: '/api/cad-editor/open/fresh/model.sc', packed_sha256: await sha(data) });
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };

function fakeStorage() {
  const entries = new Map();
  const calls = { open: 0, match: 0, put: 0, delete: 0 };
  const cache = {
    keys: async () => [...entries.keys()].map((url) => new Request(url)),
    match: async (key) => { calls.match++; const data = entries.get(typeof key === 'string' ? key : key.url); return data ? new Response(data.bytes, { headers: data.headers }) : undefined; },
    put: async (key, response) => { calls.put++; entries.set(typeof key === 'string' ? key : key.url, { bytes: new Uint8Array(await response.arrayBuffer()), headers: Object.fromEntries(response.headers) }); },
    delete: async (key) => { calls.delete++; return entries.delete(typeof key === 'string' ? key : key.url); },
  };
  return { entries, calls, cache, storage: { open: async () => { calls.open++; return cache; } } };
}

function setup(store, source, extras = {}) {
  let account = 'one@example.test', downloads = 0;
  const cache = createPackedCache({ cacheStorage: store.storage, accountIdentity: () => account, sha256: sha, withLock: work => work(),
    fetcher: async () => { downloads++; return new Response(source); }, ...extras });
  return { cache, get downloads() { return downloads; }, account: (next) => { account = next; } };
}

test('every opening asks for a fresh ticket before lookup; a verified hit skips download', async () => {
  const store = fakeStorage(), source = bytes('packed-a'), client = setup(store, source);
  let tickets = 0;
  const ask = async () => { tickets++; return ticket(source); };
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
  const downloads = client.downloads;
  await assert.rejects(client.cache.open(async () => { throw new Error('forbidden'); }), /forbidden/);
  await assert.rejects(client.cache.open(async () => ({ path: '/api/cad-editor/open/x', packed_sha256: 'bad' })), /invalid packed ticket/);
  assert.equal(client.downloads, downloads);
  assert.equal([...store.entries.keys()].filter(key => key.includes('/item/')).length, 0);
});

test('corrupt hit is deleted and replaced only by verified network bytes', async () => {
  const store = fakeStorage(), source = bytes('packed-a'), client = setup(store, source);
  await client.cache.open(() => ticket(source));
  const item = [...store.entries.keys()].find((key) => key.includes('/item/'));
  store.entries.set(item, { bytes: bytes('corrupt'), headers: {} });
  assert.deepEqual(await client.cache.open(() => ticket(source)), source);
  assert.equal(client.downloads, 2);
  assert.deepEqual(store.entries.get(item).bytes, source);
  const wrong = setup(fakeStorage(), bytes('not-the-ticket'));
  await assert.rejects(wrong.cache.open(() => ticket(source)), /packed hash mismatch/);
});

test('FIFO and byte budgets persist through a new helper instance', async () => {
  const store = fakeStorage();
  let source = bytes('one');
  const make = () => createPackedCache({ cacheStorage: store.storage, accountIdentity: () => 'same', sha256: sha,
    fetcher: async () => new Response(source), maxFiles: 2, maxBytes: 6, withLock: work => work() });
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
    fetcher: async () => new Response(source), maxFiles: 8, maxBytes: 5, withLock: work => work() });
  await cache.open(() => ticket(source));
  source = bytes('two'); await cache.open(() => ticket(source));
  const items = [...store.entries.values()].map(value => value.bytes).filter((value) => value.byteLength === 3);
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
    fetcher: async () => new Response(source), withLock: work => work() });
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

test('without Web Locks, verified network bytes are used without writes', async () => {
  const store = fakeStorage(), source = bytes('packed-a');
  const cache = createPackedCache({ cacheStorage: store.storage, accountIdentity: () => 'same', sha256: sha,
    fetcher: async () => new Response(source), withLock: async () => { throw new Error('unavailable'); } });
  assert.deepEqual(await cache.open(() => ticket(source)), source);
  assert.equal(store.calls.put, 0);
});

test('concurrent openings with the same hash share one download after separate fresh tickets', async () => {
  const store = fakeStorage(), source = bytes('same-content'), started = deferred(), release = deferred();
  let downloads = 0, asks = 0;
  const cache = createPackedCache({ cacheStorage: store.storage, accountIdentity: () => 'same', sha256: sha,
    withLock: work => work(), fetcher: async () => { downloads++; started.resolve(); await release.promise; return new Response(source); } });
  const open = () => cache.open(async () => { asks++; return ticket(source); });
  const first = open(), second = open();
  await started.promise; release.resolve();
  assert.deepEqual(await first, source); assert.deepEqual(await second, source);
  assert.equal(asks, 2); assert.equal(downloads, 1);
});

test('unknown-size legacy entry counts its actual bytes before FIFO eviction', async () => {
  const store = fakeStorage(), old = bytes('1234'), next = bytes('xyz');
  const cache = createPackedCache({ cacheStorage: store.storage, accountIdentity: () => 'same', sha256: sha,
    withLock: work => work(), maxBytes: 6, fetcher: async () => new Response(next) });
  await cache.open(() => ticket(old)).catch(() => undefined); // initializes the owner marker
  const oldHash = await sha(old), nextHash = await sha(next);
  store.entries.set(`https://packed-cache.invalid/item/${oldHash}`, { bytes: old, headers: {} });
  assert.deepEqual(await cache.open(() => ticket(next)), next);
  assert.ok(!store.entries.has(`https://packed-cache.invalid/item/${oldHash}`));
  assert.ok(store.entries.has(`https://packed-cache.invalid/item/${nextHash}`));
});

test('reset signals synchronously while physical deletion is pending', async () => {
  const priorWindow = globalThis.window, priorEvent = globalThis.CustomEvent;
  const events = [];
  globalThis.window = { dispatchEvent: event => { events.push(event.type); } };
  globalThis.CustomEvent = class { constructor(type) { this.type = type; } };
  try {
    const waiting = deferred(), store = fakeStorage(), original = store.cache.delete;
    store.cache.delete = async key => { await waiting.promise; return original(key); };
    const source = bytes('a'), client = setup(store, source);
    await client.cache.open(() => ticket(source));
    const clearing = client.cache.reset();
    assert.deepEqual(events, ['packed-cache-reset']);
    assert.ok(store.entries.size > 0);
    waiting.resolve(); await clearing;
    assert.equal(store.entries.size, 0);
  } finally { globalThis.window = priorWindow; globalThis.CustomEvent = priorEvent; }
});

test('fresh denial removes a known key without invalidating unrelated pending bytes', async () => {
  const store = fakeStorage(), source = bytes('known'), client = setup(store, source);
  await client.cache.preparePacked('model-1', () => ticket(source));
  await client.cache.open(() => ticket(source));
  const pending = client.cache.preparePacked('model-2', () => ticket(source));
  await assert.rejects(client.cache.preparePacked('model-1', async () => { throw new Error('denied'); }), /denied/);
  assert.deepEqual(await (await pending).bytes(), source);
});

test('only opt-in unknown-key not-ready 404 preserves unrelated cached bytes', async () => {
  const store = fakeStorage(), source = bytes('ready'), client = setup(store, source);
  await (await client.cache.preparePacked('ready', () => ticket(source))).bytes();
  const item = [...store.entries.keys()].find(key => key.includes('/item/'));
  const missing = async () => { const error = new Error('not ready'); error.status = 404; throw error; };
  await assert.rejects(client.cache.preparePacked('new', missing, { missingIsUnready: true }), /not ready/);
  assert.ok(store.entries.has(item));
  await assert.rejects(client.cache.preparePacked('ready', missing, { missingIsUnready: true }), /not ready/);
  assert.ok(!store.entries.has(item));
  await (await client.cache.preparePacked('ready', () => ticket(source))).bytes();
  await assert.rejects(client.cache.preparePacked('other', missing), /not ready/);
  assert.equal([...store.entries.keys()].filter(key => key.includes('/item/')).length, 0);
});

test('storage event predicate preserves profile and token renewal, detects account ABA', () => {
  const account = (email, name = '') => JSON.stringify({ email, name });
  const change = (key, oldValue, newValue) => shouldResetPackedSession({ key, oldValue, newValue });
  assert.equal(change('mas.auth.user', account('SAME@EXAMPLE.test', 'before'), account('same@example.test', 'after')), false);
  assert.equal(change('mas.auth.token', 'old', 'renewed'), false);
  assert.equal(change('mas.auth.user', account('one@example.test'), null), true);
  assert.equal(change('mas.auth.user', null, account('one@example.test')), true);
  assert.equal(change('mas.auth.user', account('one@example.test'), account('two@example.test')), true);
  assert.equal(change('mas.auth.token', 'old', null), true);
  assert.equal(change('mas.auth.cacheReset', 'a', 'b'), true);
  assert.equal(change(null, null, null), true);
});

test('owner digest failure keeps the fresh ticket and verified network path', async () => {
  const store = fakeStorage(), source = bytes('packed-a');
  const cache = createPackedCache({ cacheStorage: store.storage, accountIdentity: () => 'same',
    withLock: work => work(), sha256: async data => {
      if (new TextDecoder().decode(data) === 'same') throw new Error('crypto unavailable');
      return sha(data);
    }, fetcher: async () => new Response(source) });
  const prepared = await cache.preparePacked('model', async () => ({ ...(await ticket(source)), label: 'kept' }));
  assert.equal(prepared.ticket.label, 'kept');
  assert.deepEqual(await prepared.bytes(), source);
  assert.equal(store.calls.put, 0);
});
