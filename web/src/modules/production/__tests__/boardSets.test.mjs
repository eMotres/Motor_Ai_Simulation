// node --test: the file set of a circuit board (modules/production/boardSets.ts).  Owner 2026-12-25: the files of ONE revision are recorded together, an unchanged
// file goes into a new revision knowingly, and a board is ordered only after the person chose the variant and confirmed every warning.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { answersBody, answersReady, boardQuestions, firstAnswers, firstForm, formBody, formProblem, otherRevision, paramBody, paramShown, paramWrong, plainRevision, variantNames, warningsOf } from '../boardSets.ts';

const file = (id, role, revision, extra = {}) => ({ file_id: id, name: `${id}.zip`, role, revision, own: true, uploaded_at: '2026-01-02T00:00:00Z', ...extra });
const roles = ['gerber', 'drill', 'bom', 'cpl', '3d', 'schematic', 'notes'];

test('a revision is compared without the word before it', () => {
  assert.deepEqual(['rev1C4', 'Rev 1c4', 'REV_1c4', 'revision 1c4', '1C4', 'v2', 'V2.1', 'vent'].map(plainRevision), ['1c4', '1c4', '1c4', '1c4', '1c4', '2', '2.1', 'vent']);
  assert.equal(otherRevision({ revision: '1c2' }, 'rev1c4'), true);
  assert.equal(otherRevision({ revision: '1c4' }, 'rev1c4'), false);
  assert.equal(otherRevision({ revision: null }, 'rev1c4'), false);
  assert.equal(otherRevision({ revision: '1c2' }, ' '), false);
});

test('a first set: the own files with a known role, the revision of the Gerber file, assembly when there is a BOM', () => {
  const f = firstForm({ roles, sets: [], files: [file('g', 'gerber', '1c4'), file('b', 'bom', '1c4'), file('x', null, null), file('o', 'cpl', '1c4', { own: false })] });
  assert.deepEqual(f.rows.map((r) => r.use), [true, true, false, false]);
  assert.equal(f.revision, '1c4'); assert.equal(f.assembly, true);
  assert.equal(firstForm({ roles, sets: [], files: [file('g', 'gerber', null)] }).assembly, false);
});

test('the next set: the files of the current one stay with their role and variants, a newer own file comes in, an old one that was left out does not', () => {
  const set = { id: 's', revision: '1c2', assembly: true, created_at: '2026-01-05T00:00:00Z', files: [{ file_id: 'b', role: 'bom', variants: ['A', 'B'] }, { file_id: 'gone', role: 'gerber', variants: [] }] };
  const f = firstForm({ roles, sets: [set], files: [file('new', 'gerber', '1c4', { uploaded_at: '2026-01-09T00:00:00Z' }), file('b', 'notes', '1c2'), file('left', 'cpl', '1c2')] });
  assert.deepEqual(f.rows.map((r) => [r.use, r.role, r.variants]), [[true, 'gerber', ''], [true, 'bom', 'A, B'], [false, 'cpl', '']]);
  assert.equal(f.revision, '1c4');
});

test('what is missing is named, and only the ticked files go out; "not changed" only for another revision', () => {
  let f = firstForm({ roles, sets: [], files: [file('g', 'gerber', '1c4'), file('b', 'bom', '1c2'), file('x', null, null)] });
  assert.equal(formProblem(f), null);
  assert.equal(formProblem({ ...f, revision: ' ' }), 'revision');
  assert.equal(formProblem({ ...f, rows: f.rows.map((r) => ({ ...r, use: false })) }), 'files');
  assert.equal(formProblem({ ...f, rows: f.rows.map((r) => ({ ...r, use: true })) }), 'role');
  f = { ...f, rows: f.rows.map((r) => ({ ...r, unchanged: true, variants: 'A, B，A' })) };
  assert.deepEqual(formBody(f), { revision: '1c4', assembly: true, files: [
    { file_id: 'g', role: 'gerber', variants: ['A', 'B'], unchanged: false }, { file_id: 'b', role: 'bom', variants: ['A', 'B'], unchanged: true }] });
  assert.deepEqual(variantNames(' , '), []);
});

test('the values of the board: only what is given goes out, the inner copper with more than two layers, the sides with assembly', () => {
  const f = firstForm({ roles, sets: [], files: [file('g', 'gerber', '1c4'), file('b', 'bom', '1c4')] });
  const g = (params, extra = {}) => ({ ...f, ...extra, params: { ...f.params, ...params } });
  assert.deepEqual(paramBody(f), {}); assert.equal('params' in formBody(f), false);
  assert.deepEqual(formBody(g({ layers: '4', thickness_mm: '1,6', inner_copper_oz: '0.5', finish: 'enig', sides: 'both' })).params, { layers: 4, thickness_mm: 1.6, inner_copper_oz: 0.5, finish: 'enig', sides: 'both' });
  assert.deepEqual(paramBody(g({ layers: '2', inner_copper_oz: '0.5', sides: 'both' }, { assembly: false })), { layers: 2 });
  assert.equal(paramShown(f, 'inner_copper_oz'), false);
  for (const [k, v] of [['layers', '2.5'], ['layers', '0'], ['thickness_mm', 'x'], ['copper_oz', '21']]) { assert.equal(paramWrong(g({ [k]: v }), k), true); assert.equal(formProblem(g({ [k]: v })), 'params'); }
  const set = { id: 's', revision: '1', assembly: true, created_at: '2026-01-05T00:00:00Z', files: [], params: { layers: 6, colour: 'black' } };
  assert.deepEqual(paramBody(firstForm({ roles, sets: [set], files: [] })), { layers: 6, colour: 'black' });      // the next revision starts from the values of the current one
});

const two = { part_id: 'p', name: { en: 'Board', zh: '' }, reason: 'choose', set: { id: 's1', variants: [
  { name: 'A', gerber: true, warnings: [{ key: 'no_cpl', code: 'no_cpl' }] }, { name: 'B', gerber: true, warnings: [] }, { name: 'C', gerber: false, warnings: [] }] } };
const plain = { part_id: 'q', name: { en: 'PCB', zh: '' }, reason: 'no_set', set: null };

test('an order goes on only with a variant that has a Gerber file and with every warning of it ticked', () => {
  const a = firstAnswers([two]);
  assert.equal(a.p.variant, null); assert.equal(answersReady([two], a), false);
  assert.equal(answersReady([two], { p: { variant: 'A', confirmed: [] } }), false);
  assert.equal(answersReady([two], { p: { variant: 'A', confirmed: ['no_cpl'] } }), true);
  assert.equal(answersReady([two], { p: { variant: 'B', confirmed: [] } }), true);
  assert.equal(answersReady([two], { p: { variant: 'C', confirmed: [] } }), false);
  assert.deepEqual(answersBody([two], { p: { variant: 'B', confirmed: ['no_cpl'] } }), { p: { set_id: 's1', variant: 'B', confirmed: [] } });     // a tick of another variant is not sent
});

test('one variant is not asked; a board without a set is confirmed as ordinary files', () => {
  const one = { ...two, set: { id: 's2', variants: [{ name: '', gerber: true, warnings: [] }] } };
  assert.equal(answersReady([one], firstAnswers([one])), true);
  assert.deepEqual(warningsOf(plain, undefined).map((w) => w.key), ['no_set']);
  assert.equal(answersReady([one, plain], firstAnswers([one, plain])), false);
  assert.deepEqual(answersBody([plain], { q: { variant: '', confirmed: ['no_set'] } }), { q: { set_id: '', variant: '', confirmed: ['no_set'] } });
});

test('only the refusal for boards opens the questions', () => {
  assert.deepEqual(boardQuestions({ code: 'board_confirm', detail: { boards: [plain] } }), [plain]);
  for (const e of [null, new Error('x'), { code: 'board_confirm', detail: null }, { code: 'board_confirm', detail: { boards: [] } }, { code: 'changed_meanwhile', detail: { boards: [plain] } }]) assert.equal(boardQuestions(e), null);
});

test('every role, problem and warning has its text in both languages', () => {
  const warn = ['no_drill', 'no_bom', 'no_cpl', 'several_bom', 'several_cpl', 'replaced', 'other_revision', 'no_set', 'not_placed', 'not_in_bom'];
  for (const l of ['en', 'zh-CN']) {
    const d = JSON.parse(readFileSync(new URL(`../../../locales/${l}/production.json`, import.meta.url), 'utf8'));
    for (const k of roles) assert.ok(d.boards.role[k], `${l} role ${k}`);
    for (const k of warn) assert.ok(d.boards.warn[k], `${l} warn ${k}`);
    for (const k of ['revision', 'files', 'role', 'params']) assert.ok(d.boards.problem[k]);
    assert.ok(d.orders.place.disabled.board && d.bom.group.board);
  }
});
