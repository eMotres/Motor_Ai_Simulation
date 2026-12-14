// node --test - the browser's ONE machine merge (lib/mergeMachine.ts) is the server's merge_machine (identity refactor step 4).
// The cases and the Python answers are in fixtures/mergeMachineCases.json, written and checked by
// tests/test_identity_storage.py; the key lists are pinned to the Python registry there too.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { mergeMachine, OPTIONAL_KEYS, describesWholeMachine, readRibRootFilletR, RIB_ROOT_FILLET } from '../mergeMachine.ts';

const fixture = JSON.parse(readFileSync(new URL('./fixtures/mergeMachineCases.json', import.meta.url), 'utf8'));
const src = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

const tsOpts = (o) => ({
  ...(o.whole !== undefined ? { whole: o.whole } : {}),
  ...(o.keep_none !== undefined ? { keepNone: o.keep_none } : {}),
  ...(o.reset !== undefined ? { reset: o.reset } : {}),
  ...(o.null_names_notch !== undefined ? { nullNamesNotch: o.null_names_notch } : {}),
});

// a case is [base, patch, options, keys dropped from {...base, ...patch}, keys set]: rebuild the server's exact answer
const replay = (cases) => {
  for (const [b, p, o, drop, setKeys] of cases) {
    const base = structuredClone(fixture.machines[b]);
    const patch = structuredClone(fixture.machines[p]);
    const want = { ...base, ...patch };
    for (const k of drop) delete want[k];
    Object.assign(want, setKeys);
    const name = `${b} | ${p} | ${o}`;
    assert.deepStrictEqual(mergeMachine(base, patch, tsOpts(fixture.options[o])), want, name);
    assert.deepStrictEqual(base, fixture.machines[b], `${name}: base not mutated`);
    assert.deepStrictEqual(patch, fixture.machines[p], `${name}: patch not mutated`);
  }
};

test('every fixture case merges to what the server merges', () => {
  assert.equal(fixture.plain.length, 3 * 11 * 6);
  replay(fixture.plain);
});

// the synthetic canonicalised key of the Python test (absent = off; on above 1e-4), added to the mirror for these cases only
const readZzz = (g) => {
  const raw = g?.zzz_test_key;
  if (raw === null || raw === undefined || raw === '' || typeof raw === 'boolean') return 0;
  const v = typeof raw === 'number' ? raw : (typeof raw === 'string' && raw.trim() !== '' ? Number(raw.trim()) : NaN);
  return v === v && v > 1e-4 ? v : 0;
};

test('a canonicalised key: every off spelling is absent, an on string is its number, as on the server', () => {
  assert.ok(fixture.zzz.length >= 40);
  OPTIONAL_KEYS.push({ name: 'zzz_test_key', scope: 'die', resetOnWholeLoad: false, resetOnWholePreset: false,
                       resetOnWholeBuilder: false, canonicaliseOff: true, absent: 0, read: readZzz });
  try {
    replay(fixture.zzz);
  } finally {
    OPTIONAL_KEYS.pop();
  }
});

test('a partial edit is the plain spread it always was; a whole machine drops the previous bore margin', () => {
  const base = { tooth_width: 1, wire_bore_margin: 0.05, magnet_flat: 1, stator_outer_notches: false };
  const out = mergeMachine(base, { tooth_width: 1.1 });
  assert.deepStrictEqual(out, { ...base, tooth_width: 1.1 });
  assert.deepStrictEqual(Object.keys(out), Object.keys(base));
  const forced = mergeMachine(base, { tooth_width: 1.1 }, { whole: true });
  assert.equal('wire_bore_margin' in forced, false);
  assert.equal('stator_outer_notches' in forced, false);      // a whole machine silent on the flag is notched
  assert.equal(forced.magnet_flat, 1);                         // not a load-reset key (the payload always names it)
  assert.equal(describesWholeMachine({ tooth_width: 1 }), false);
});

test('a null value says nothing (the PUT rule); undefined never crosses JSON and is absent', () => {
  const base = { tooth_width: 1, air_gap: 0.1 };
  assert.deepStrictEqual(mergeMachine(base, { tooth_width: null, air_gap: undefined }), base);
});

test('the store merges through it, locally and on a failed PUT, and marks whole applies', () => {
  const store = src('../../stores/motorStore.ts');
  assert.match(store, /import \{ mergeMachine \} from '\.\.\/lib\/mergeMachine'/);
  assert.match(store, /geometry: mergeMachine\(state\.geometry, params, \{ whole: opts\?\.whole \}\)/);
  assert.match(store, /geometry: mergeMachine\(s\.geometry, params,/);
  assert.doesNotMatch(store, /\{ \.\.\.state\.geometry, \.\.\.params \}/);
  assert.doesNotMatch(store, /\.\.\.\(s\.geometry as Record<string, unknown>\), \.\.\.params/);
  assert.match(store, /\/api\/geometry\$\{opts\?\.winding \? '\/load' : ''\}\$\{wholeQuery\(opts\)\}/);
  assert.match(store, /`\?whole=\$\{opts\.whole \? 1 : 0\}`/);
  assert.match(store, /get\(\)\.updateGeometry\(params, \{ whole: opts\?\.whole \?\? \(opts\?\.winding \? true : undefined\) \}\)/);
});

test('the four whole applies without a winding carry the marker', () => {
  assert.match(src('../dutyApply.ts'), /updateGeometryViaApi\(p\.geometry, \{ whole: true \}\);\s+\/\/ local-mode merge/);
  assert.match(src('../activeWorkspace.ts'), /updateGeometryViaApi\(ws\.geometry, \{ whole: true \}\)/);
  assert.match(src('../../components/compare/ComparePanel.tsx'), /updateGeometryViaApi\(geo as any, \{ whole: true \}\)/);
  assert.match(src('../../components/catalog/MyMotorsPanel.tsx'), /updateGeometryViaApi\(p\.geometry, \{ whole: true \}\)/);
});

// the rib-root fillet reader, the same table as tests/test_rotor_rib_root_fillet.py::test_the_web_mirror_reads_the_fillet_as_python_does
test('the rib-root fillet: every off spelling reads 0, a number or numeric string is its number', () => {
  const offs = [null, undefined, '', ' ', 0, '0', '0.0', 'off', 'false', 'abc', -1, 1e-6, 1e-4, false, true, NaN, Infinity, 'inf', 'nan'];
  for (const v of offs) assert.equal(readRibRootFilletR({ [RIB_ROOT_FILLET]: v }), 0, String(v));
  for (const [v, want] of [[0.5, 0.5], ['0.5', 0.5], [' 0.5 ', 0.5], ['1e0', 1], [2, 2]]) {
    assert.equal(readRibRootFilletR({ [RIB_ROOT_FILLET]: v }), want, String(v));
  }
  const whole = Object.fromEntries(['stator_diameter', 'core_thickness', 'slot_height', 'tooth_width', 'tooth2_width', 'cut_width',
    'air_gap', 'magnet_height', 'rotor_house_height', 'shaft_height', 'num_seg', 'num_slots_per_segment', 'num_poles_per_segment',
    'motor_length', 'num_wires_per_slot', 'wire_width', 'wire_height', 'insulation_thickness'].map((k) => [k, 1]));
  assert.equal(RIB_ROOT_FILLET in mergeMachine({ ...whole, [RIB_ROOT_FILLET]: 0.5 }, whole), false);        // a whole load silent on it: no fillet
  assert.equal(mergeMachine({ ...whole, [RIB_ROOT_FILLET]: 0.5 }, { tooth_width: 2 })[RIB_ROOT_FILLET], 0.5); // a partial edit inherits it
  assert.equal(RIB_ROOT_FILLET in mergeMachine({ ...whole, [RIB_ROOT_FILLET]: 0.5 }, { [RIB_ROOT_FILLET]: 'off' }), false);
  assert.equal(mergeMachine(whole, { [RIB_ROOT_FILLET]: '0.7' })[RIB_ROOT_FILLET], 0.7);
});
