// node --test - the Stop of the Admin job list: names the row's owner, and says so when nothing was stopped (until 2026-12-24 the
// answer was thrown away, and on the live servers nothing was stopped at all).
import test from 'node:test';
import assert from 'node:assert/strict';

let M = null;
try { M = await import('../stopListedJob.ts'); } catch { /* old Node */ }
const t = M ? test : test.skip;

const answering = (status, body) => {
  const seen = [];
  globalThis.fetch = async (url, init) => {
    seen.push([url, init]);
    return { ok: status < 400, status, json: async () => { if (body === undefined) throw new Error('no JSON'); return body; } };
  };
  return seen;
};

t('the owner of the row goes in the body, never into the address', async () => {
  const seen = answering(200, { cancelled: true, found: true });
  assert.equal(await M.stopListedJob('', '12', 'a@x.com'), '');
  const [url, init] = seen[0];
  assert.equal(url, '/api/admin/cluster/jobs/12/stop');
  assert.equal(init.method, 'POST');
  assert.deepEqual(JSON.parse(init.body), { owner: 'a@x.com' });
});

t('a refusal, a silent worker and a lost connection are shown', async () => {
  answering(503, { detail: 'The compute service does not answer' });
  assert.match(await M.stopListedJob('', '12', 'a@x.com'), /not stopped: The compute service does not answer/);
  answering(502, undefined);
  assert.match(await M.stopListedJob('', '12', 'a@x.com'), /not stopped: HTTP 502/);
  globalThis.fetch = async () => { throw new Error('Failed to fetch'); };
  assert.match(await M.stopListedJob('', '12', 'a@x.com'), /not stopped: Failed to fetch/);
});

t('a job that has ended is no error and no success', async () => {
  answering(200, { cancelled: false, found: false });
  assert.match(await M.stopListedJob('', '12', 'a@x.com'), /not running any more/);
});
