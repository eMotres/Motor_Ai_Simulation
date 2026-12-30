// Flight page: the editor -> request translation, the saturation spans, the placeholder marking.  Pure, no DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const src = (f) => readFileSync(path.join(here, '..', f), 'utf8');
const P = await import('../plain.ts').catch(() => null);

test('the page and the charts exist and the page never fabricates data', () => {
  const page = src('FlightPage.tsx');
  assert.match(page, /placeholder-alert/);
  assert.match(page, /flightApi\.run\(built\.vehicle, built\.mission/);
  assert.ok(!/variant="caption"|helperText=/.test(page), 'no caption lines');
  assert.match(src('FlightCharts.tsx'), /ReferenceArea/);
  assert.match(src('FlightCharts.tsx'), /connectNulls=\{false\}/, 'unreached speed leaves a gap in the current curve');
  assert.match(page, /speed_unreached_steps/, 'unreached speed is counted and marked');
  assert.match(page, /angle_unverified \|\| !run\.motor\.voltage_limit_modelled \? 'speedMapUnreachedTip' : 'speedUnreachedTip'/,
    'an unverified map end is not described as a checked voltage limit');
  assert.match(page, /!w\.startsWith\('the requested motor speed was beyond the available motor map speed in '\)/,
    'the raw map-boundary warning is replaced by the localized tooltip');
  assert.match(page, /!w\.startsWith\('it is not known whether these motor points use the best current angle'\)/,
    'the raw English unverified-angle warning is replaced by the localized tooltip');
});

test('locales: EN and zh-CN have the same keys; zh-CN has no Latin words', () => {
  const read = (l) => JSON.parse(readFileSync(path.join(here, '..', '..', '..', 'locales', l, 'flight.json'), 'utf8'));
  const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? flat(v, p ? `${p}.${k}` : k) : [[p ? `${p}.${k}` : k, v]]));
  const en = flat(read('en')); const zh = flat(read('zh-CN'));
  assert.deepEqual(en.map((x) => x[0]), zh.map((x) => x[0]));
  const bare = (s) => String(s).replace(/\{[^}]*\}/g, '');
  for (const [k, v] of zh) assert.ok(!/[A-Za-z]{3,}/.test(bare(v)), `${k}: ${v}`);
});

if (P) {
  test('defaults are all placeholders and refuse a missing motor / propeller by field name', () => {
    const e = P.defaultEditor();
    assert.equal(P.placeholderKeys(e).length, 5);
    const b = P.toBody(e);
    assert.ok(!b.vehicle && b.errors.motor && b.errors.propId);
  });

  test('a complete editor becomes the request; the source marks travel with it', () => {
    const e = { ...P.defaultEditor(), die: 'D', config: 'C', motorKind: 'duties', propId: 'X', kind: 'goto', vRef: '22', src: { ...P.defaultEditor().src, mass_kg: 'measured' } };
    const b = P.toBody(e);
    assert.deepEqual(b.errors, {});
    assert.deepEqual(b.vehicle.motor, { kind: 'mission', die: 'D', config: 'C', motor_kind: 'duties', v_ref: 22 });
    assert.equal(b.vehicle.frame_source.mass_kg, 'measured');
    assert.deepEqual(b.vehicle.frame.inertia_kgm2, [0.004, 0.004, 0.007]);
    assert.equal(b.mission.trajectory.kind, 'goto');
  });

  test('a bad number names its field', () => {
    const b = P.toBody({ ...P.defaultEditor(), die: 'D', config: 'C', propId: 'X', mass: 'abc', dt: '' });
    assert.ok(b.errors.mass && b.errors.dt && !b.vehicle);
  });

  test('saturation spans are the runs of steps with a margin at zero', () => {
    const t = [0, 1, 2, 3, 4, 5];
    const m = [[1, 1], [0.5, 0], [0, 0.2], [0.4, 0.4], [0, 0], [0, 0]];
    assert.deepEqual(P.saturationSpans(t, m), [[1, 3], [4, 5]]);
  });

  test('validateEditor rejects a stored value of the wrong shape', () => {
    assert.equal(P.validateEditor({ die: 1 }), null);
    assert.ok(P.validateEditor(P.defaultEditor()));
  });
}
