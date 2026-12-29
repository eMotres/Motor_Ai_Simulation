import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const file = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'projectCadAssembly.ts');
const out = await build({ entryPoints: [file], bundle: true, format: 'esm', write: false, define: { 'import.meta.env': '{}' } });
const { assemblyApi, assemblyFingerprint, assemblyIsIncomplete, assemblyPartsEqual, normalizeAssemblyPart } =
  await import(`data:text/javascript;base64,${Buffer.from(out.outputFiles[0].text).toString('base64')}`);

const place = { position_mm: [1, 2, 3], rotation_deg: [4, 5, 6] };
const part = (version = 2) => ({ project_id: 'project-synthetic', model_id: 'model-synthetic', version, place, project_title: 'Synthetic project', title: 'Synthetic model', newer_version: null });
const scene = (state = 'done', empty = false) => ({ ...part(), files: { state, empty, message: state }, children: [] });

test('assembly GET uses the project CAD assembly route and never requests source text', async () => {
  const previous = globalThis.fetch;
  let url = '';
  globalThis.fetch = async (input) => { url = String(input); return new Response(JSON.stringify({ parts: [], scene: scene(), restricted: false }), { status: 200 }); };
  try { await assemblyApi.get('project-synthetic', 'model-synthetic', 2); }
  finally { globalThis.fetch = previous; }
  assert.equal(url, 'http://localhost:8001/api/projects/project-synthetic/cad/models/model-synthetic/versions/2/assembly');
  assert.doesNotMatch(url, /source|\.json/);
});

test('assembly save sends only references, placement, ticket and note', async () => {
  const previous = globalThis.fetch;
  let options;
  globalThis.fetch = async (_url, init) => { options = init; return new Response(JSON.stringify({ number: 3, right: { editor: null, since: null, waiting: 0, mine: false } }), { status: 200 }); };
  try { await assemblyApi.saveParts('project-synthetic', 'model-synthetic', 'ticket-synthetic', 2, [part()], 'synthetic note'); }
  finally { globalThis.fetch = previous; }
  assert.equal(options.method, 'PUT');
  assert.equal(options.headers['X-CAD-Ticket'], 'ticket-synthetic');
  const body = JSON.parse(options.body);
  assert.deepEqual(body, { ticket: 'ticket-synthetic', based_on: 2, parts: [{ project_id: 'project-synthetic', model_id: 'model-synthetic', version: 2, place }], note: 'synthetic note' });
  assert.equal(Object.keys(body.parts[0]).sort().join(','), 'model_id,place,project_id,version');
});

test('placement normalization is finite and detects incomplete nested scene metadata', () => {
  const normalized = normalizeAssemblyPart({ ...part(), place: { position_mm: [Number.NaN, 2, 3], rotation_deg: [4, 5, 6] } });
  assert.deepEqual(normalized.place.position_mm, [0, 0, 0]);
  assert.equal(assemblyIsIncomplete({ ...scene(), children: [{ ...scene('building'), children: [] }] }), true);
  assert.equal(assemblyIsIncomplete({ ...scene('done', true), children: [{ ...scene(), children: [] }] }), false);
  assert.equal(assemblyIsIncomplete(scene('building', true)), true);
  assert.equal(assemblyIsIncomplete({ ...scene('done', true), children: [{ ...scene(), restricted: true }] }), true);
  assert.equal(assemblyIsIncomplete(scene()), false);
  assert.equal(assemblyPartsEqual([part()], [part()]), true);
  assert.equal(assemblyPartsEqual([part()], [{ ...part(), project_title: 'Renamed project', title: 'Renamed model', newer_version: 3 }]), true);
  assert.equal(assemblyPartsEqual([part()], [part(3)]), false);
  assert.notEqual(assemblyFingerprint(scene()), assemblyFingerprint({ ...scene(), place: { position_mm: [9, 2, 3], rotation_deg: [4, 5, 6] } }));
  assert.notEqual(assemblyFingerprint(scene()), assemblyFingerprint({ ...scene(), restricted: true }));
  assert.notEqual(assemblyFingerprint(scene()), assemblyFingerprint(scene('done', true)));
});
