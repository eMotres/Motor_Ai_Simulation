import test from 'node:test';
import assert from 'node:assert/strict';
import { cadApi } from '../projectCad.ts';
import { assemblyApi } from '../projectCadAssembly.ts';
import { resetCadReads } from '../sharedCadReads.ts';

test('models, assembly and files GETs share answers; a stored mutation invalidates only metadata', async () => {
  resetCadReads();
  const before = globalThis.fetch;
  const calls = new Map();
  globalThis.fetch = async (url, init) => {
    const key = `${init?.method ?? 'GET'} ${new URL(url).pathname}`;
    calls.set(key, (calls.get(key) ?? 0) + 1);
    if (key.includes('/right')) return Response.json({ state: 'editing', place: 0, version: 1, renew_s: 30, ticket: 'turn' });
    if (key.includes('/assembly')) return Response.json({ parts: [], scene: { project_id: 'p', model_id: 'm', version: 1, children: [] }, restricted: false });
    if (key.includes('/files')) return Response.json({ state: 'done', message: '' });
    if (key.startsWith('PUT')) return Response.json({ number: 2, right: {} });
    return Response.json({ models: [{ id: 'm', version: 1 }], can_edit: true, can_publish: false });
  };
  try {
    await Promise.all([cadApi.list('p'), cadApi.list('p'), cadApi.files('p', 'm', 1), cadApi.files('p', 'm', 1),
      assemblyApi.get('p', 'm', 1), assemblyApi.get('p', 'm', 1)]);
    assert.equal(calls.get('GET /api/projects/p/cad/models'), 1);
    assert.equal(calls.get('GET /api/projects/p/cad/models/m/versions/1/files'), 1);
    assert.equal(calls.get('GET /api/projects/p/cad/models/m/versions/1/assembly'), 1);
    await cadApi.renew('p', 'm', 'turn', false);
    await cadApi.list('p');
    assert.equal(calls.get('GET /api/projects/p/cad/models'), 1);
    await cadApi.save('p', 'm', 'turn', 1, '{}', 'note');
    await cadApi.list('p');
    assert.equal(calls.get('GET /api/projects/p/cad/models'), 2);
  } finally { globalThis.fetch = before; resetCadReads(); }
});
