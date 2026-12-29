import test from 'node:test';
import assert from 'node:assert/strict';
import { CadError, WriteRight, outcome, cadApi } from '../projectCad.ts';

const answer = (state, place = 0, version = 1) => ({ state, place, version, renew_s: 1000 });
function make(replies, changed) {
  const sent = [], seen = [];
  const calls = {
    take: async () => { sent.push('take'); return { ...answer('waiting', 1), ticket: 'T' }; },
    renew: async (_p, _m, ticket, c) => { sent.push(`renew ${ticket} ${c}`); const r = replies.shift(); if (r instanceof Error) throw r; return r; },
    release: async (_p, _m, ticket) => { sent.push(`release ${ticket}`); return { ok: true }; },
  };
  const right = new WriteRight('p', 'm', (n) => seen.push(`${n.state}/${n.place}/v${n.version}`), changed, calls);
  return { right, sent, seen };
}

test('a waiting window gets its turn and learns the newest version', async () => {
  const { right, sent, seen } = make([answer('editing', 0, 4)], () => true);
  await right.take();
  assert.throws(() => right.key(), /no right/);
  await right.beat();
  assert.equal(right.key(), 'T');
  assert.deepEqual(seen, ['waiting/1/v1', 'editing/0/v4']);
  assert.deepEqual(sent, ['take', 'renew T true']);
  await right.leave();
  assert.deepEqual(sent.at(-1), 'release T');
});

test('a broken network changes nothing, a refusal of the server loses the right', async () => {
  const { right, seen } = make([answer('editing'), new TypeError('network'), new CadError('busy', 503), new CadError('gone', 409, 'write_right')]);
  await right.take();
  await right.beat(); await right.beat(); await right.beat();
  assert.equal(right.now.state, 'editing');
  await right.beat();
  assert.equal(right.now.state, 'lost');
  assert.throws(() => right.key());
  assert.equal(seen.at(-1), 'lost/0/v1');
});

test('one claim serves repeated changes while taking and loss permits a later claim', async () => {
  let resolve;
  let calls = 0;
  const api = {
    take: async () => { calls += 1; if (calls === 1) return new Promise((done) => { resolve = done; }); return { ...answer('editing'), ticket: 'next' }; },
    renew: async () => answer('editing'), release: async () => ({ ok: true }),
  };
  const right = new WriteRight('p', 'm', () => {}, () => false, api);
  const first = right.take(); const second = right.take();
  resolve({ ...answer('waiting', 2), ticket: 'first' });
  await Promise.all([first, second]);
  assert.equal(calls, 1);
  right.lose('another_window');
  assert.equal(right.loss, 'another_window');
  await right.take();
  assert.equal(calls, 2);
  assert.equal(right.loss, null);
  await right.leave();
});

test('a new real change can reclaim a turn before heartbeat reports replacement', async () => {
  let claims = 0;
  let serverTicket = 'none';
  const calls = {
    take: async () => { serverTicket = `ticket-${++claims}`; return { ...answer('editing'), ticket: serverTicket }; },
    renew: async () => answer('editing'),
    release: async (_p, _m, ticket) => { if (serverTicket === ticket) serverTicket = 'none'; return { ok: true }; },
  };
  const right = new WriteRight('p', 'm', () => {}, () => false, calls);
  await right.take();
  assert.equal(right.now.state, 'editing');
  serverTicket = 'other-window';
  await right.take(); // the page's actual revision handler requests this despite stale local `editing` state
  assert.equal(claims, 2);
  assert.equal(right.key(), serverTicket);
  await right.leave();
  assert.equal(serverTicket, 'none');
});

test('a failed claim does not suppress the next real edit', async () => {
  let calls = 0;
  const api = {
    take: async () => { calls += 1; if (calls === 1) throw new TypeError('network'); return { ...answer('editing'), ticket: 'next' }; },
    renew: async () => answer('editing'), release: async () => ({ ok: true }),
  };
  const right = new WriteRight('p', 'm', () => {}, () => false, api);
  await assert.rejects(right.take(), /network/);
  assert.equal(right.now.state, 'none');
  await right.take();
  assert.equal(calls, 2);
  assert.equal(right.now.state, 'editing');
  await right.leave();
});

test('the server loss code distinguishes replacement from expiry', async () => {
  const replacement = make([new CadError('replaced', 409, 'another_window')], () => false).right;
  await replacement.take(); await replacement.beat();
  assert.equal(replacement.loss, 'another_window');
  const expiry = make([new CadError('expired', 409, 'write_right')], () => false).right;
  await expiry.take(); await expiry.beat();
  assert.equal(expiry.loss, 'expired');
});

test('after a save the window has no right and sends no sign of life', async () => {
  const { right, sent } = make([answer('editing')]);
  await right.take(); await right.beat();
  right.saved();
  await right.beat(); await right.leave();
  assert.deepEqual(sent, ['take', 'renew T false']);
});

test('a window closed while it was asking gives the place back', async () => {
  const { right, sent } = make([]);
  const asked = right.take();
  await right.leave();
  await asked;
  assert.deepEqual(sent, ['take', 'release T']);
  assert.equal(right.now.state, 'none');
});

test('leaving during a claim waits for the stale ticket release', async () => {
  let answerTake, answerRelease;
  let releaseStarted;
  const started = new Promise((done) => { releaseStarted = done; });
  const calls = {
    take: () => new Promise((done) => { answerTake = done; }),
    renew: async () => answer('editing'),
    release: () => new Promise((done) => { answerRelease = done; releaseStarted(); }),
  };
  const right = new WriteRight('p', 'm', () => {}, () => false, calls);
  const asked = right.take();
  const leaving = right.leave();
  let left = false;
  void leaving.then(() => { left = true; });
  answerTake({ ...answer('editing'), ticket: 'stale' });
  await started;
  assert.equal(left, false);
  assert.equal(typeof answerRelease, 'function');
  answerRelease({ ok: true });
  await asked;
  await leaving;
  assert.equal(left, true);
  assert.equal(right.now.state, 'none');
});

test('a changed design is always either saved or can be kept', () => {
  const at = (right, basedOn, newest, dirty = true) => outcome({ right, basedOn, newest, dirty });
  assert.equal(at('editing', 2, 2), 'save');
  assert.equal(at('editing', 2, 3), 'rescue');                       // asked again, but somebody stored version 3 meanwhile
  for (const right of ['lost', 'waiting', 'none']) assert.equal(at(right, 2, 2), 'rescue', right);
  for (const right of ['editing', 'lost', 'none']) assert.equal(at(right, 2, 3, false), 'none', right);
  assert.equal(at('editing', 0, 3), 'none');
});

test('opening a source sends the CAD ticket in a header', async () => {
  const previous = globalThis.fetch;
  let options;
  globalThis.fetch = async (_url, init) => { options = init; return new Response(JSON.stringify({ number: 1 }), { status: 200 }); };
  try { await cadApi.open('project', 'model', 1, 'ticket-value'); }
  finally { globalThis.fetch = previous; }
  assert.equal(options.headers['X-CAD-Ticket'], 'ticket-value');
});
