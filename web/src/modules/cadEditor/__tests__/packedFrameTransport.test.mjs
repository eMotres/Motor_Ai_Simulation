import test from 'node:test';
import assert from 'node:assert/strict';
import { installPackedFrameTransport } from '../packedFrameTransport.ts';

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
function fakeWindow(url = 'about:blank') {
  const calls = [];
  class FrameResponse extends Response { constructor(body, options) { assert.ok(body instanceof FrameUint8Array); super(body, options); } }
  class FrameUint8Array extends Uint8Array {}
  const win = {
    location: { href: url },
    Uint8Array: FrameUint8Array,
    Response: FrameResponse,
    fetch: async (...args) => { calls.push(args); return new Response('fallback'); },
  };
  return { win, calls };
}
function frame(win) { return { src: '', contentWindow: win }; }

test('installs after a delayed non-blank window and serves bytes in frame realm', async () => {
  const address = 'https://aerostator.com/kept/name.sc';
  const first = fakeWindow(), current = fakeWindow(address);
  const f = frame(first.win);
  let resolve; const bytes = new Promise((r) => { resolve = r; });
  const cleanup = installPackedFrameTransport({ frame: f, address, bytes });
  await wait(60); f.contentWindow = current.win; resolve(new Uint8Array([1, 2])); await wait(60);
  const response = await current.win.fetch(address);
  assert.equal(response.url, address); assert.ok(response instanceof current.win.Response);
  assert.deepEqual([...new Uint8Array(await response.arrayBuffer())], [1, 2]);
  assert.equal(f.src, '');
  cleanup();
});

test('delegates other URLs and cleanup restores only our wrapper', async () => {
  const address = 'https://aerostator.com/kept/name.sc'; const { win, calls } = fakeWindow(address);
  const cleanup = installPackedFrameTransport({ frame: frame(win), address, bytes: Promise.resolve(new Uint8Array([3])) });
  await wait(1); await win.fetch('https://aerostator.com/other', { method: 'POST' });
  assert.equal(calls.length, 1); cleanup(); await win.fetch(address); assert.equal(calls.length, 2);
});

test('byte failure reaches caller and onFailure once', async () => {
  const address = 'https://aerostator.com/kept/name.sc'; const { win } = fakeWindow(address); let failures = 0;
  installPackedFrameTransport({ frame: frame(win), address, bytes: Promise.reject(new Error('bad')), onFailure: () => failures++ });
  await wait(1); await assert.rejects(win.fetch(address), /bad/); assert.equal(failures, 1);
});

test('byte rejection before frame fetch reports once and propagates when fetched', async () => {
  const address = 'https://example.test/part.sc', { win } = fakeWindow('https://example.test/view');
  let failures = 0;
  const cleanup = installPackedFrameTransport({ frame: frame(win), address,
    bytes: Promise.reject(new Error('early')), onFailure: () => failures++ });
  await wait(1); assert.equal(failures, 1);
  await assert.rejects(win.fetch(address), /early/); assert.equal(failures, 1);
  cleanup();
});

test('stale owner rejects delayed bytes without reporting a transport failure', async () => {
  const address = 'https://example.test/part.sc', { win } = fakeWindow('https://example.test/view');
  let resolve, current = true, failures = 0;
  const bytes = new Promise(done => { resolve = done; });
  const cleanup = installPackedFrameTransport({ frame: frame(win), address, bytes,
    isCurrent: () => current, onFailure: () => failures++ });
  const pending = win.fetch(address); current = false; resolve(new Uint8Array([5]));
  await assert.rejects(pending, /stale/); assert.equal(failures, 0);
  cleanup();
});

test('cleanup before late byte failure does not notify', async () => {
  const address = 'https://example.test/part.sc', { win } = fakeWindow('https://example.test/view');
  let reject, failures = 0;
  const bytes = new Promise((_, no) => { reject = no; });
  const cleanup = installPackedFrameTransport({ frame: frame(win), address, bytes, onFailure: () => failures++ });
  cleanup(); reject(new Error('late')); await wait(1);
  assert.equal(failures, 0);
});

test('fetch getter failure reports once and does not leave polling active', async () => {
  const address = 'https://example.test/part.sc', { win } = fakeWindow('https://example.test/view');
  Object.defineProperty(win, 'fetch', { get() { throw new Error('getter failed'); } });
  let failures = 0, polls = 0;
  installPackedFrameTransport({ frame: frame(win), address, bytes: Promise.resolve(new Uint8Array()),
    onFailure: () => failures++, poll: () => { polls++; return 0; } });
  await wait(1); assert.equal(failures, 1); assert.equal(polls, 0);
});
