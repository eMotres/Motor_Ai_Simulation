import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const file = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'projectCad.ts');
const out = await build({ entryPoints: [file], bundle: true, format: 'esm', write: false, define: { 'import.meta.env': '{}' } });
const { CadError, WriteRight, outcome, cadApi } = await import(`data:text/javascript;base64,${Buffer.from(out.outputFiles[0].text).toString('base64')}`);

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
