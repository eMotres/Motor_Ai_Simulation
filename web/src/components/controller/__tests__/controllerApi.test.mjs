/**
 * The Controller tab's pure helpers, tested without a browser.
 *
 * `polyline` is what draws the waveform card, and a chart that silently
 * collapses is worse than no chart: what is pinned here is that a flat trace
 * still draws (it must not divide by a zero span), that the polyline spans the
 * full width, and that the y axis is INVERTED the way SVG needs — the largest
 * value nearest the top. `fmt`/`pct` are pinned on the one thing a client-
 * facing table must never do: print a made-up number where there is none.
 *
 * The helpers are re-implemented verbatim below rather than imported: the
 * module is TypeScript and reads `import.meta.env`, which `node --test` cannot
 * load (the same reason as common/__tests__/progressStrip.test.mjs). Changing
 * `controllerApi.ts` therefore has to change this file too — and that is the
 * moment someone has to justify the new behaviour.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { uiForms, indexOfUi, hasUi } from '../../../i18n/__tests__/uiText.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));

/* ── verbatim copies of the shipped helpers ──────────────────────────────── */

function polyline(values, w, h, pad = 2) {
  if (!values.length) return '';
  let lo = Infinity; let hi = -Infinity;
  for (const v of values) { if (v < lo) lo = v; if (v > hi) hi = v; }
  if (!isFinite(lo) || !isFinite(hi)) return '';
  const span = hi - lo || 1;
  const n = values.length;
  return values.map((v, i) => {
    const x = (i / Math.max(n - 1, 1)) * w;
    const y = pad + (1 - (v - lo) / span) * (h - 2 * pad);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
}

const fmt = (v, digits = 1, dash = '—') =>
  (v === null || v === undefined || Number.isNaN(Number(v)))
    ? dash : Number(v).toLocaleString(undefined, { maximumFractionDigits: digits,
                                                   minimumFractionDigits: digits });

const pct = (v, digits = 2) =>
  (v === null || v === undefined) ? '—' : `${(Number(v) * 100).toFixed(digits)} %`;

function statusLine(res, err) {
  if (err) return err;
  return res?.solved_for || null;
}

/* ── polyline ────────────────────────────────────────────────────────────── */

test('polyline spans the full width and inverts y for SVG', () => {
  const pts = polyline([0, 1], 600, 100).split(' ').map(p => p.split(',').map(Number));
  assert.equal(pts.length, 2);
  assert.equal(pts[0][0], 0);
  assert.equal(pts[1][0], 600);
  // 0 is the smallest value, so it sits at the BOTTOM (largest y).
  assert.ok(pts[0][1] > pts[1][1]);
});

test('polyline keeps the trace inside the padded box', () => {
  const pts = polyline([-5, 0, 5], 100, 50, 2).split(' ').map(p => p.split(',').map(Number));
  for (const [, y] of pts) {
    assert.ok(y >= 2 - 1e-9 && y <= 48 + 1e-9, `y ${y} escaped the box`);
  }
});

test('a flat trace still draws — no division by a zero span', () => {
  const s = polyline([7, 7, 7], 300, 60);
  assert.ok(s.length > 0);
  assert.ok(!s.includes('NaN'));
});

test('an empty or non-finite series draws nothing rather than NaN', () => {
  assert.equal(polyline([], 300, 60), '');
  assert.equal(polyline([NaN, NaN], 300, 60), '');
});

test('one sample does not divide by zero', () => {
  const s = polyline([3], 300, 60);
  assert.ok(s.startsWith('0.0,'));
  assert.ok(!s.includes('NaN'));
});

/* ── fmt / pct ───────────────────────────────────────────────────────────── */

test('a missing number prints an em dash, never a zero', () => {
  assert.equal(fmt(null), '—');
  assert.equal(fmt(undefined), '—');
  assert.equal(fmt('not a number'), '—');
  assert.equal(pct(null), '—');
  assert.equal(pct(undefined), '—');
});

test('fmt keeps the digits it is asked for', () => {
  assert.equal(fmt(0, 0), '0');
  assert.equal(fmt(2625.6, 0), '2,626');
  assert.equal(fmt(0.07, 3), '0.070');
});

test('pct is a fraction turned into per cent', () => {
  assert.equal(pct(0.99045), '99.05 %');
  assert.equal(pct(1), '100.00 %');
  assert.equal(pct(0.9771, 3), '97.710 %');
});

/* ── settings persistence (owner 2026-09-22) ────────────────────────────────
 * "when saving the motor, the current controller should also be saved with
 * all its settings" — the tab's own FORM, saved WITH the configuration, restored
 * when the tab reads it back. Verbatim copies of `formStateFromSettings` /
 * `settingsForSave`, same reason as the helpers above (TS + import.meta.env).
 */

const toFormNumber = (v) => (v === null || v === undefined) ? '' : v;
const toSaveNumber = (v) => (v === '' ? null : v);

function formStateFromSettings(block, fallback) {
  if (!block || Object.keys(block).length === 0) return fallback;
  const cooling = block.cooling || {};
  const rows = block.mapping || [];
  const mapping = {};
  for (const m of rows) mapping[m.coil] = `${m.bridge}/${m.leg}`;
  // A per-bridge override in the saved block (API/CLI, or an older save) is
  // ignored — the web only ever shows/writes the one global devices_parallel.
  return {
    device: block.device || fallback.device,
    topology: block.topology || fallback.topology,
    setSplit: block.set_split || fallback.setSplit,
    hbMod: block.h_bridge_modulation || fallback.hbMod,
    pwmMod: block.pwm_modulation || fallback.pwmMod,
    nPar: block.devices_parallel ?? fallback.nPar,
    rg: toFormNumber(block.r_g_ext_ohm),
    vgsOff: toFormNumber(block.v_gs_off_V),
    dead: toFormNumber(block.dead_time_us),
    fsw: toFormNumber(block.f_carrier_hz),
    vdc: toFormNumber(block.v_dc_V),
    coolant: cooling.coolant || fallback.coolant,
    flow: toFormNumber(cooling.flow_lpm),
    tin: toFormNumber(cooling.t_in_c),
    rtim: toFormNumber(cooling.r_tim_k_w),
    coolingMode: cooling.mode || fallback.coolingMode,
    airSpeed: toFormNumber(cooling.air_speed_mps),
    tAmbient: toFormNumber(cooling.t_ambient_c),
    areaBasis: cooling.plate_area_cm2 != null ? 'plate'
      : cooling.heatsink_area_cm2_per_device != null ? 'heatsink' : fallback.areaBasis,
    areaCm2: toFormNumber(cooling.plate_area_cm2 != null ? cooling.plate_area_cm2
                                                          : cooling.heatsink_area_cm2_per_device),
    finEff: toFormNumber(cooling.fin_efficiency),
    emissivity: toFormNumber(cooling.emissivity),
    mapping: rows.length ? mapping : fallback.mapping,
  };
}

function settingsForSave(s) {
  const mapping = Object.entries(s.mapping).map(([coil, v]) => {
    const [bridge, leg] = String(v).split('/');
    return { coil: Number(coil), bridge: bridge || 'INV1', leg: leg || 'A' };
  });
  return {
    device: s.device || null,
    topology: s.topology,
    set_split: s.setSplit,
    h_bridge_modulation: s.hbMod,
    pwm_modulation: s.pwmMod,
    devices_parallel: s.nPar === '' ? 1 : s.nPar,
    // ALWAYS {} — the whole-replace PATCH clears any per-bridge override a
    // saved block held, since the web has only the one global count now.
    devices_parallel_by_bridge: {},
    r_g_ext_ohm: toSaveNumber(s.rg),
    v_gs_off_V: toSaveNumber(s.vgsOff),
    dead_time_us: toSaveNumber(s.dead),
    f_carrier_hz: toSaveNumber(s.fsw),
    v_dc_V: toSaveNumber(s.vdc),
    cooling: { mode: s.coolingMode, coolant: s.coolant, flow_lpm: toSaveNumber(s.flow),
              t_in_c: toSaveNumber(s.tin), r_tim_k_w: toSaveNumber(s.rtim),
              air_speed_mps: toSaveNumber(s.airSpeed), t_ambient_c: toSaveNumber(s.tAmbient),
              heatsink_area_cm2_per_device: s.areaBasis === 'heatsink' ? toSaveNumber(s.areaCm2) : null,
              plate_area_cm2: s.areaBasis === 'plate' ? toSaveNumber(s.areaCm2) : null,
              fin_efficiency: toSaveNumber(s.finEff), emissivity: toSaveNumber(s.emissivity) },
    mapping,
  };
}

// Verbatim copy of controllerApi.ts's DEFAULT_CONTROLLER_FORM (owner
// 2026-09-24: the default is 1, not a guess at how many devices a real
// stack needs — see that constant's own doc for the "resets to 4" bug this
// fixed). Owner 2026-09-25: coolant/flow/tin/airSpeed/tAmbient default to
// blank ('') — they INHERIT the Thermal tab's own settings by default, the
// same "blank means not overridden" convention fsw/vdc already use here.
// 2026-12-24: the gate drive, the dead time and the thermal interface are
// blank too — blank is the chosen DEVICE's own value, not one SiC family's.
const DEFAULT_FORM = {
  device: '', topology: 'one_3ph', setSplit: 'series_split', hbMod: 'unipolar',
  pwmMod: 'sine',
  nPar: 1, rg: '', vgsOff: '', dead: '', fsw: '', vdc: '',
  coolant: '', flow: '', tin: '', rtim: '',
  coolingMode: 'liquid', airSpeed: '', tAmbient: '', areaBasis: 'heatsink',
  areaCm2: '', finEff: 0.75, emissivity: 0.9,
  mapping: {},
};

test('an empty saved block leaves the tab at its own defaults', () => {
  assert.deepEqual(formStateFromSettings(null, DEFAULT_FORM), DEFAULT_FORM);
  assert.deepEqual(formStateFromSettings({}, DEFAULT_FORM), DEFAULT_FORM);
  assert.deepEqual(formStateFromSettings(undefined, DEFAULT_FORM), DEFAULT_FORM);
});

test('a saved block restores the panel state field by field', () => {
  const block = {
    device: 'IMCQ120R004M2H', topology: 'two_3ph', set_split: 'power_split',
    h_bridge_modulation: 'bipolar', devices_parallel: 3,
    devices_parallel_by_bridge: { INV2: 6 }, r_g_ext_ohm: 4.7, v_gs_off_V: -5,
    dead_time_us: 1.0, f_carrier_hz: 24000, v_dc_V: 750.4,
    cooling: { coolant: 'oil', flow_lpm: 10, t_in_c: 55, r_tim_k_w: 0.02 },
    mapping: [{ coil: 1, bridge: 'INV1', leg: 'A' }, { coil: 2, bridge: 'INV2', leg: 'B' }],
    // couple_with_em: an old saved block may still carry this (the removed
    // "Couple with EM" checkbox) — it must be silently ignored on read, not
    // restored into any panel state.
    couple_with_em: true,
  };
  const s = formStateFromSettings(block, DEFAULT_FORM);
  assert.equal(s.device, 'IMCQ120R004M2H');
  assert.equal(s.topology, 'two_3ph');
  assert.equal(s.setSplit, 'power_split');
  assert.equal(s.nPar, 3);
  // A per-bridge override in the block (from the API/CLI) has no seat in the
  // panel state at all — the web only shows/edits the one global count.
  assert.equal(s.parByBridge, undefined);
  assert.equal(s.rg, 4.7);
  assert.equal(s.fsw, 24000);
  assert.equal(s.vdc, 750.4);
  assert.equal(s.coolant, 'oil');
  assert.equal(s.flow, 10);
  assert.deepEqual(s.mapping, { 1: 'INV1/A', 2: 'INV2/B' });
  assert.equal(s.coupleWithEm, undefined,
    'the removed "Couple with EM" checkbox must not be restored into panel state');
});

test('settingsForSave always clears a per-bridge override — the global '
   + 'count is the only one the web ever writes', () => {
  const edited = { ...DEFAULT_FORM, nPar: 5 };
  const saved = settingsForSave(edited);
  assert.deepEqual(saved.devices_parallel_by_bridge, {});
  assert.equal(saved.devices_parallel, 5);
});

test('a blank saved carrier/DC link restores as blank — "the duty\'s own"', () => {
  const block = { device: 'X', topology: 'one_3ph', devices_parallel: 1,
    f_carrier_hz: null, v_dc_V: null };
  const s = formStateFromSettings(block, DEFAULT_FORM);
  assert.equal(s.fsw, '');
  assert.equal(s.vdc, '');
});

test('settingsForSave round-trips through formStateFromSettings', () => {
  const edited = { ...DEFAULT_FORM, device: 'IMCQ120R004M2H', nPar: 3,
    fsw: 24000, vdc: '', mapping: { 1: 'INV1/A' } };
  const saved = settingsForSave(edited);
  assert.equal(saved.v_dc_V, null);           // blank -> null on the wire
  assert.equal(saved.f_carrier_hz, 24000);
  assert.deepEqual(saved.mapping, [{ coil: 1, bridge: 'INV1', leg: 'A' }]);
  assert.equal('couple_with_em' in saved, false,
    'the web must never send the removed "Couple with EM" flag');

  const restored = formStateFromSettings(saved, DEFAULT_FORM);
  assert.equal(restored.device, 'IMCQ120R004M2H');
  assert.equal(restored.nPar, 3);
  assert.equal(restored.fsw, 24000);
  assert.equal(restored.vdc, '');
  assert.deepEqual(restored.mapping, { 1: 'INV1/A' });
});

/* ── controllerSolveBody — the wire payload (owner 2026-09-22, third round:
 * "Error: v_dc_V is required" — «check everything») ─────────────────────────────
 * Every machine/point value (V_dc, carrier, current, power, connection) is
 * resolved server-side; the tab must never send '' or null for a blank
 * number box, only OMIT the key entirely, or the route reads "the request
 * provided this field" and the server-side fallback chain never runs.
 */

const blank = (v) => (v === '' ? undefined : v);

function controllerSolveBody(s, customRows) {
  const mode = s.coolingMode || 'liquid';
  const cooling = { mode };
  if (mode === 'liquid') {
    // Blank ('') is "inherit the Thermal tab's coolant" — never sent as an
    // empty string (owner 2026-09-25's per-field inheritance).
    if (s.coolant) cooling.coolant = s.coolant;
    cooling.flow_lpm = blank(s.flow);
    cooling.t_in_c = blank(s.tin);
  } else {
    cooling.t_ambient_c = blank(s.tAmbient);
    cooling.fin_efficiency = blank(s.finEff);
    if (s.areaBasis === 'plate') cooling.plate_area_cm2 = blank(s.areaCm2);
    else cooling.heatsink_area_cm2_per_device = blank(s.areaCm2);
    if (mode === 'air_forced') cooling.air_speed_mps = blank(s.airSpeed);
    if (mode === 'air_still') cooling.emissivity = blank(s.emissivity);
  }
  return {
    device: s.device,
    devices_parallel: blank(s.nPar),
    topology: s.topology, set_split: s.setSplit, h_bridge_modulation: s.hbMod,
    pwm_modulation: s.pwmMod,
    r_g_ext_ohm: blank(s.rg),
    v_gs_off_V: blank(s.vgsOff),
    dead_time_us: blank(s.dead),
    f_carrier_hz: blank(s.fsw),
    v_dc_V: blank(s.vdc),
    r_tim_k_w: blank(s.rtim),
    cooling,
    mapping: s.topology === 'custom' ? customRows : undefined,
  };
}

test('a blank V_dc/carrier/R_g/dead-time is OMITTED from the wire, never null', () => {
  const s = { ...DEFAULT_FORM, vdc: '', fsw: '', rg: '', vgsOff: '', dead: '',
    rtim: '', flow: '', tin: '' };
  const body = controllerSolveBody(s, []);
  const json = JSON.stringify(body);
  for (const key of ['v_dc_V', 'f_carrier_hz', 'r_g_ext_ohm', 'v_gs_off_V',
                      'dead_time_us', 'r_tim_k_w']) {
    assert.equal(body[key], undefined, `${key} must be undefined, not a blank string`);
    assert.ok(!json.includes(`"${key}"`), `${key} leaked into the JSON wire body`);
  }
  // cooling is a nested object — its own blanks must vanish the same way
  // (JSON.stringify drops an undefined-valued key even inside a sub-object).
  assert.equal(body.cooling.flow_lpm, undefined);
  assert.equal(body.cooling.t_in_c, undefined);
  assert.ok(!json.includes('flow_lpm'));
  assert.ok(!json.includes('"t_in_c"'));
  assert.ok(!json.includes('null'), 'no field may cross the wire as null either');
});

test('a fresh form types no gate drive, dead time or thermal interface for '
   + 'the device — each part has its own', () => {
  const src = readFileSync(join(HERE, '..', 'controllerApi.ts'), 'utf8');
  const start = src.indexOf('export const DEFAULT_CONTROLLER_FORM');
  const block = src.slice(start, src.indexOf('};', start));
  for (const key of ['rg', 'vgsOff', 'dead', 'rtim', 'vgsOn', 'rgOff']) {
    assert.ok(new RegExp(`\\b${key}: ''`).test(block), `${key} must start blank`);
  }
  const body = JSON.stringify(controllerSolveBody({ ...DEFAULT_FORM, device: 'X' }, []));
  for (const key of ['r_g_ext_ohm', 'v_gs_off_V', 'dead_time_us', 'r_tim_k_w']) {
    assert.ok(!body.includes(`"${key}"`), `${key} must not be sent unless typed`);
  }
  // … and the empty boxes show the number the solve will take instead.
  const panel = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  for (const key of ['r_g_ext_ohm', 'v_gs_on_V', 'v_gs_off_V', 'dead_time_us', 'r_tim_k_w']) {
    assert.ok(panel.includes(`placeholder={ownValue('${key}')}`), `${key} has no placeholder`);
    assert.ok(src.includes(`${key}: number | null`), `${key} missing in DeviceRow.defaults`);
  }
});

test('a real zero (V_GS off = 0 V) is sent, never mistaken for blank', () => {
  const s = { ...DEFAULT_FORM, vgsOff: 0, rg: 0 };
  const body = controllerSolveBody(s, []);
  assert.equal(body.v_gs_off_V, 0);
  assert.equal(body.r_g_ext_ohm, 0);
  assert.ok(JSON.stringify(body).includes('"v_gs_off_V":0'));
});

test('filled fields cross the wire exactly as typed', () => {
  const s = { ...DEFAULT_FORM, vdc: 750.4, fsw: 24000, rg: 4.7 };
  const body = controllerSolveBody(s, []);
  assert.equal(body.v_dc_V, 750.4);
  assert.equal(body.f_carrier_hz, 24000);
  assert.equal(body.r_g_ext_ohm, 4.7);
});

test('the solve body never carries a per-bridge override — only the global '
   + 'devices_parallel crosses the wire', () => {
  const body = controllerSolveBody(DEFAULT_FORM, []);
  assert.equal(body.devices_parallel_by_bridge, undefined);
  assert.ok(!JSON.stringify(body).includes('devices_parallel_by_bridge'));
  assert.equal(body.devices_parallel, DEFAULT_FORM.nPar);
});

test('a custom mapping is sent only for the custom topology', () => {
  const rows = [{ coil: 1, bridge: 'INV1', leg: 'A' }];
  const custom = controllerSolveBody({ ...DEFAULT_FORM, topology: 'custom' }, rows);
  assert.deepEqual(custom.mapping, rows);
  const notCustom = controllerSolveBody({ ...DEFAULT_FORM, topology: 'one_3ph' }, rows);
  assert.equal(notCustom.mapping, undefined);
});

/* ── cooling.mode payload (owner 2026-09-22 evening) ─────────────────────────
 * "need to add air cooling and wind speed, like in
 * the thermal simulation" — the same liquid / forced-air / still-air choice the
 * thermal tab already offers, now for the device heatsink/plate
 * (``ControllerCoolingSpec`` on the backend, ``inverter.losses.COOLING_MODES``).
 * ``ControllerCoolingSpec`` ignores whatever a mode does not use, but the
 * wire body only ever sends what the CHOSEN mode reads, per mode.
 */

test('cooling mode "liquid" with nothing overridden OMITS coolant/flow/inlet '
   + '— they inherit from Thermal server-side', () => {
  const body = controllerSolveBody({ ...DEFAULT_FORM, coolingMode: 'liquid' }, []);
  assert.equal(body.cooling.mode, 'liquid');
  for (const k of ['coolant', 'flow_lpm', 't_in_c', 'air_speed_mps', 't_ambient_c',
                    'heatsink_area_cm2_per_device', 'plate_area_cm2',
                    'fin_efficiency', 'emissivity']) {
    assert.equal(body.cooling[k], undefined, `${k} must not be sent`);
  }
});

test('cooling mode "liquid" sends an OVERRIDDEN coolant/flow/inlet, never an '
   + 'air field', () => {
  const s = { ...DEFAULT_FORM, coolingMode: 'liquid', coolant: 'oil', flow: 10, tin: 55 };
  const body = controllerSolveBody(s, []);
  assert.equal(body.cooling.coolant, 'oil');
  assert.equal(body.cooling.flow_lpm, 10);
  assert.equal(body.cooling.t_in_c, 55);
  for (const k of ['air_speed_mps', 't_ambient_c', 'heatsink_area_cm2_per_device',
                    'plate_area_cm2', 'fin_efficiency', 'emissivity']) {
    assert.equal(body.cooling[k], undefined, `${k} must not be sent in liquid mode`);
  }
});

test('cooling mode "air_forced" sends an OVERRIDDEN wind speed/ambient, area '
   + 'and fin efficiency — never the coolant/flow/inlet triple or emissivity', () => {
  const s = { ...DEFAULT_FORM, coolingMode: 'air_forced', airSpeed: 6, tAmbient: 35 };
  const body = controllerSolveBody(s, []);
  assert.equal(body.cooling.mode, 'air_forced');
  assert.equal(body.cooling.air_speed_mps, 6);
  assert.equal(body.cooling.t_ambient_c, 35);
  assert.equal(body.cooling.fin_efficiency, 0.75);
  // default area basis is "heatsink" (per device) with a blank area — the
  // backend's own 40 cm^2/device default then applies.
  assert.equal(body.cooling.heatsink_area_cm2_per_device, undefined);
  assert.equal(body.cooling.plate_area_cm2, undefined);
  for (const k of ['coolant', 'flow_lpm', 't_in_c', 'emissivity']) {
    assert.equal(body.cooling[k], undefined, `${k} must not be sent in air_forced mode`);
  }
});

test('cooling mode "air_forced" with nothing overridden OMITS wind speed/'
   + 'ambient — they inherit from Thermal server-side', () => {
  const body = controllerSolveBody({ ...DEFAULT_FORM, coolingMode: 'air_forced' }, []);
  assert.equal(body.cooling.air_speed_mps, undefined);
  assert.equal(body.cooling.t_ambient_c, undefined);
});

test('cooling mode "air_still" sends emissivity and no air speed', () => {
  const s = { ...DEFAULT_FORM, coolingMode: 'air_still', emissivity: 0.85 };
  const body = controllerSolveBody(s, []);
  assert.equal(body.cooling.mode, 'air_still');
  assert.equal(body.cooling.emissivity, 0.85);
  assert.equal(body.cooling.air_speed_mps, undefined,
    'air_still has no fan — air_speed_mps is a forced-air-only field');
  assert.equal(body.cooling.t_ambient_c, undefined,
    'nothing overridden — ambient inherits from Thermal server-side');
});

test('area basis "plate" sends plate_area_cm2 instead of the per-device area', () => {
  const s = { ...DEFAULT_FORM, coolingMode: 'air_forced', areaBasis: 'plate', areaCm2: 120 };
  const body = controllerSolveBody(s, []);
  assert.equal(body.cooling.plate_area_cm2, 120);
  assert.equal(body.cooling.heatsink_area_cm2_per_device, undefined);
});

test('a saved air-cooling block round-trips through formStateFromSettings / '
   + 'settingsForSave, including the area basis it was saved with', () => {
  const block = {
    device: 'X', topology: 'one_3ph', devices_parallel: 1,
    cooling: { mode: 'air_still', t_ambient_c: 30, emissivity: 0.8,
              plate_area_cm2: 150, fin_efficiency: 0.6 },
  };
  const s = formStateFromSettings(block, DEFAULT_FORM);
  assert.equal(s.coolingMode, 'air_still');
  assert.equal(s.tAmbient, 30);
  assert.equal(s.emissivity, 0.8);
  assert.equal(s.areaBasis, 'plate');
  assert.equal(s.areaCm2, 150);
  assert.equal(s.finEff, 0.6);

  const saved = settingsForSave(s);
  assert.equal(saved.cooling.mode, 'air_still');
  assert.equal(saved.cooling.plate_area_cm2, 150);
  assert.equal(saved.cooling.heatsink_area_cm2_per_device, null);
});

test('an old configuration with no saved cooling.mode restores as "liquid" '
   + '— bit-identical with every save from before 2026-09-22', () => {
  const block = { device: 'X', topology: 'one_3ph', devices_parallel: 1,
    cooling: { coolant: 'oil', flow_lpm: 10, t_in_c: 55 } };
  const s = formStateFromSettings(block, DEFAULT_FORM);
  assert.equal(s.coolingMode, 'liquid');
  assert.equal(s.coolant, 'oil');
});

/* ── the resolved point pre-fills Carrier/DC link, never silently overrides
 * (owner 2026-09-22 evening screenshots: "we need to take these values from
 * the electromagnetic simulation or the battery and draw the values") ────
 * The panel shows the resolved value as a PLACEHOLDER (``carrierPlaceholder``
 * / ``vdcPlaceholder`` below, verbatim copies of the JSX prop expressions —
 * see ControllerPanel.tsx's Carrier/DC-link ``<Num>`` rows) while the actual
 * form field stays at its blank-means-"the duty's own" sentinel, so
 * ``controllerSolveBody`` keeps omitting the key exactly as it already does
 * (tested above) — the prefill is cosmetic, not a hidden default that would
 * stop a real duty-side change from being picked up on the next resolve. An
 * EDITED value is a deliberate override and crosses the wire as typed,
 * whether or not it matches the point.
 */

function carrierPlaceholder(point) {
  return point && point.f_carrier_hz != null ? fmt(point.f_carrier_hz, 0) : undefined;
}
function vdcPlaceholder(point) {
  return point && point.v_dc_V != null ? fmt(point.v_dc_V, 0) : undefined;
}

test('a resolved point renders as a placeholder, formatted like every other number', () => {
  const point = { f_carrier_hz: 24000, v_dc_V: 750.4, sources: {} };
  assert.equal(carrierPlaceholder(point), '24,000');
  assert.equal(vdcPlaceholder(point), '750');
});

test('no resolved point (no duty loaded yet) leaves the placeholder undefined', () => {
  assert.equal(carrierPlaceholder(null), undefined);
  assert.equal(vdcPlaceholder({ f_carrier_hz: null, v_dc_V: null }), undefined);
});

test('a blank Carrier/DC-link field is OMITTED from the solve even with a '
   + 'point resolved and shown as a placeholder — the prefill never becomes '
   + 'a hidden value the wire sends on its own', () => {
  const point = { f_carrier_hz: 24000, v_dc_V: 750.4, sources: {} };
  assert.equal(carrierPlaceholder(point), '24,000'); // shown…
  const body = controllerSolveBody({ ...DEFAULT_FORM, fsw: '', vdc: '' }, []); // …but blank stays blank
  assert.equal(body.f_carrier_hz, undefined);
  assert.equal(body.v_dc_V, undefined);
});

test('typing over the placeholder sends the typed value as a deliberate '
   + 'override, even when it differs from the resolved point', () => {
  const body = controllerSolveBody({ ...DEFAULT_FORM, fsw: 48000, vdc: 800 }, []);
  assert.equal(body.f_carrier_hz, 48000);
  assert.equal(body.v_dc_V, 800);
  const saved = settingsForSave({ ...DEFAULT_FORM, fsw: 48000, vdc: 800 });
  assert.equal(saved.f_carrier_hz, 48000, 'the override is what gets saved with the configuration');
  assert.equal(saved.v_dc_V, 800);
});

/* ── controllerMirrorApplies (owner 2026-09-22, second round) ───────────────
 * "when saving the motor, the current controller should also be saved" — not
 * only the Controller tab's own button. ActiveFamilyStrip's "Save to duty"
 * reads the `ctrl.settings` localStorage mirror and PATCHes it in the SAME
 * flow, but only when the tag matches the motor actually being saved — a
 * mirror left over from a different motor must never land on this one.
 */

function controllerMirrorApplies(mirrored, die, config) {
  return !!mirrored && !!mirrored.block
    && mirrored.die === die && mirrored.config === config;
}

test('a mirror tagged for the motor being saved applies', () => {
  const mirrored = { die: 'CIANO14 50 edited', config: 'L15',
    block: { device: 'IMCQ120R004M2H' } };
  assert.equal(controllerMirrorApplies(mirrored, 'CIANO14 50 edited', 'L15'), true);
});

test('a mirror from a DIFFERENT motor never applies', () => {
  const mirrored = { die: 'CIANO14 50 edited', config: 'L15',
    block: { device: 'IMCQ120R004M2H' } };
  assert.equal(controllerMirrorApplies(mirrored, 'CIANO 150_40', 'L35'), false);
  assert.equal(controllerMirrorApplies(mirrored, 'CIANO14 50 edited', 'L20'), false);
});

test('nothing mirrored yet (the Controller tab was never opened) never applies', () => {
  assert.equal(controllerMirrorApplies(null, 'CIANO14 50 edited', 'L15'), false);
  assert.equal(controllerMirrorApplies(undefined, 'CIANO14 50 edited', 'L15'), false);
  assert.equal(controllerMirrorApplies({ die: 'X', config: 'Y', block: null },
    'X', 'Y'), false);
});

/* ── readControllerMirror / saveControllerFromMirror (owner 2026-09-22, third
 * round: the Coupled panel's "inverter (Controller)" stayed DISABLED for
 * CIANO14 50 edited / L15 although the owner had set the Controller tab up —
 * `GET /api/controller/settings` answered `{}`, the api log showed GETs
 * only, never a PATCH). `readControllerMirror` is what the Drive selector's
 * gating now reads INSTEAD of (or alongside) that GET, and
 * `saveControllerFromMirror` is what fires the missing PATCH itself, on the
 * SAME `ctrl.settings` mirror `controllerMirrorApplies` above already
 * guards — so it inherits the same die/config tag rule for free.
 */

function readControllerMirror(store, die, config) {
  try {
    const raw = store['ctrl.settings'];
    const mirrored = raw ? JSON.parse(raw) : null;
    return controllerMirrorApplies(mirrored, die, config) ? mirrored.block : null;
  } catch { return null; }
}

async function saveControllerFromMirror(store, die, config, patch) {
  const block = readControllerMirror(store, die, config);
  if (!block || !block.device) return null;
  try {
    const saved = await patch(die, config, block);
    return { ok: true, block: saved ?? block };
  } catch (e) { return { ok: false, error: String(e) }; }
}

test('readControllerMirror returns the tagged block\'s device, and null on '
   + 'a stale/missing/deviceless one', () => {
  const store = { 'ctrl.settings': JSON.stringify(
    { die: 'CIANO14 50 edited', config: 'L15', block: { device: 'IMCQ120R004M2H' } }) };
  assert.deepEqual(readControllerMirror(store, 'CIANO14 50 edited', 'L15'),
    { device: 'IMCQ120R004M2H' });
  assert.equal(readControllerMirror(store, 'CIANO14 50 edited', 'L20'), null,
    'a mirror tagged for a different configuration must not leak into this one');
  assert.equal(readControllerMirror({}, 'CIANO14 50 edited', 'L15'), null);
});

test('saveControllerFromMirror is a no-op (null) when nothing is chosen on '
   + 'the Controller tab for this configuration — never an error the caller '
   + 'has to show, since the gating already keeps the option disabled then', async () => {
  assert.equal(await saveControllerFromMirror({}, 'CIANO14 50 edited', 'L15',
    async () => { throw new Error('must not be called'); }), null);
  const noDevice = { 'ctrl.settings': JSON.stringify(
    { die: 'CIANO14 50 edited', config: 'L15', block: { device: null } }) };
  assert.equal(await saveControllerFromMirror(noDevice, 'CIANO14 50 edited', 'L15',
    async () => { throw new Error('must not be called'); }), null);
});

test('saveControllerFromMirror PATCHes the live mirror and reports what the '
   + 'server saved — this is the missing write: a device chosen but never '
   + 'explicitly saved on the Controller tab now reaches the server the '
   + 'moment "inverter" is picked, with no prior Solve required', async () => {
  const store = { 'ctrl.settings': JSON.stringify(
    { die: 'CIANO14 50 edited', config: 'L15', block: { device: 'IMCQ120R004M2H',
      topology: 'one_3ph', f_carrier_hz: 24000 } }) };
  let patched = null;
  const patch = async (die, config, block) => {
    patched = { die, config, block };
    return { ...block, saved_at: '2026-09-22T21:00:00' };
  };
  const res = await saveControllerFromMirror(store, 'CIANO14 50 edited', 'L15', patch);
  assert.deepEqual(patched, { die: 'CIANO14 50 edited', config: 'L15',
    block: { device: 'IMCQ120R004M2H', topology: 'one_3ph', f_carrier_hz: 24000 } });
  assert.equal(res.ok, true);
  assert.equal(res.block.device, 'IMCQ120R004M2H');
  assert.equal(res.block.saved_at, '2026-09-22T21:00:00');
});

test('saveControllerFromMirror reports a failed PATCH (a 4xx, a network drop) '
   + 'as {ok: false, error}, never a swallowed exception', async () => {
  const store = { 'ctrl.settings': JSON.stringify(
    { die: 'CIANO14 50 edited', config: 'L15', block: { device: 'IMCQ120R004M2H' } }) };
  const res = await saveControllerFromMirror(store, 'CIANO14 50 edited', 'L15',
    async () => { throw new Error('controller.devices_parallel must be at least 1'); });
  assert.equal(res.ok, false);
  assert.match(res.error, /devices_parallel/);
});

/* ── ActiveFamilyStrip's "Save to duty" — the actual missing-PATCH root
 * cause (owner 2026-09-22, third round).  `readControllerMirror` above is
 * gating; THIS is why the write itself never fired: "Save to duty" tags the
 * PATCH's applicability check against `cfgName`, the configuration's name
 * AFTER a possible auto-rename (a die-defining geometry change moves the
 * duty to a new configuration automatically, mid-save) — but the Controller
 * tab's mirror was written under `targetConfig`, the name that was active
 * BEFORE that same save renamed it, because the rename is a RESULT of this
 * save, unknowable beforehand.  Every other post-save concern in that
 * function (the duty-op overlay, the duty-cycle overlay) already clears
 * BOTH names for exactly this reason; the controller mirror check alone
 * compared only the post-rename name, so a same-save rename silently
 * dropped the PATCH — zero network traffic, matching the owner's api log
 * (GETs only). Source-checked here (not re-implemented): ActiveFamilyStrip
 * imports import.meta.env and JSX, which `node --test` cannot load. */
test('ActiveFamilyStrip checks the controller mirror against BOTH the '
   + 'pre-rename (targetConfig) and post-rename (cfgName) configuration '
   + 'name, not cfgName alone', () => {
  const fs = readFileSync(
    join(HERE, '..', '..', 'common', 'ActiveFamilyStrip.tsx'), 'utf8');
  const start = fs.indexOf("const raw = localStorage.getItem('ctrl.settings');");
  assert.ok(start > 0, 'the controller-mirror save block must exist');
  const end = fs.indexOf('} catch { /* the controller mirror is best-effort', start);
  const block = fs.slice(start, end);
  assert.ok(block.includes('controllerMirrorApplies(mirrored, tDie, targetConfig)'),
    'must check the PRE-rename name the mirror was actually tagged with');
  assert.ok(block.includes('controllerMirrorApplies(mirrored, tDie, cfgName)'),
    'must also check the POST-rename name (an edit made after the rename)');
});

/* ── "Devices / switch" default + survives a machine switch (owner
 * 2026-09-24, CIANO14/CIANO28 duties): "keeps resetting to 4" and "his value
 * must stick".  Root cause: ControllerPanel built the `fallback` argument to
 * `formStateFromSettings` from its OWN LIVE STATE at the moment
 * `dieCtx.die`/`dieCtx.config` changed — so a configuration that had never
 * saved a controller block silently inherited whatever a PREVIOUSLY loaded
 * machine had left in `nPar` (or, on first load ever, the panel's original
 * `useState` seed of 4).  Fixed by introducing `DEFAULT_CONTROLLER_FORM`, a
 * module-level constant (nPar: 1) used for BOTH the panel's initial
 * `useState`s and that `fallback` — neither can drift from the other, and
 * neither can carry a different machine's edits across a switch.
 * ControllerPanel.tsx / controllerApi.ts both import.meta.env, so this is
 * source-checked rather than re-implemented, the same way the
 * ActiveFamilyStrip test above is. */
test('DEFAULT_CONTROLLER_FORM (controllerApi.ts) defaults devices/switch to '
   + '1, not 4', () => {
  const src = readFileSync(join(HERE, '..', 'controllerApi.ts'), 'utf8');
  const start = src.indexOf('export const DEFAULT_CONTROLLER_FORM');
  assert.ok(start > 0, 'DEFAULT_CONTROLLER_FORM must exist');
  const end = src.indexOf('};', start);
  const block = src.slice(start, end);
  assert.ok(/nPar:\s*1\b/.test(block),
    'the shipped default for "Devices / switch" must be 1');
});

test('ControllerPanel seeds "Devices / switch" from DEFAULT_CONTROLLER_FORM, '
   + 'never a bare literal', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  assert.ok(src.includes("useState<Nullable>(DEFAULT_CONTROLLER_FORM.nPar)"),
    'nPar must be seeded from the shared default, not an inline number');
  assert.ok(!/useState<Nullable>\(4\)/.test(src),
    'no state may be seeded with the old hardcoded default of 4');
});

test('ControllerPanel restores a saved/missing controller block against '
   + 'DEFAULT_CONTROLLER_FORM, never against its own live state (the cross- '
   + 'machine leak)', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  const start = src.indexOf('const block = await getControllerSettings(');
  assert.ok(start > 0, 'the settings-loading effect must exist');
  const end = src.indexOf('setDevice(next.device)', start);
  const block = src.slice(start, end);
  assert.ok(block.includes('formStateFromSettings(block, DEFAULT_CONTROLLER_FORM)'),
    'the fallback for an empty/partial saved block must be the shared '
    + 'default constant, never an object assembled from live `useState`s '
    + '(that object silently carries a different machine\'s edits across '
    + 'a die/config switch)');
});

test('a saved devices-per-switch count survives round-tripping through the '
   + 'shared default fallback, even when "contaminated" state differs', () => {
  // Simulates the exact bug: some OTHER machine left nPar at 6 in the
  // panel's live state; this (different) machine has genuinely saved 1.
  // Restoring against the hard default must ignore the contamination either
  // way — the saved value wins, and a machine with nothing saved shows the
  // stated default, never the leftover 6.
  const savedBlock = { device: 'IMCQ120R004M2H', topology: 'one_3ph',
    devices_parallel: 1 };
  const contaminatedLiveState = { ...DEFAULT_FORM, nPar: 6 };
  const restored = formStateFromSettings(savedBlock, contaminatedLiveState);
  assert.equal(restored.nPar, 1, 'the saved count must win over live state');

  const freshMachineRestored = formStateFromSettings({}, DEFAULT_FORM);
  assert.equal(freshMachineRestored.nPar, DEFAULT_FORM.nPar,
    'a never-configured machine must show the DEFAULT, never a leftover '
    + 'value from whatever machine was loaded before it');
});

/* ── automatic cooling inheritance from Thermal (owner 2026-09-25): "When I
 * set air or liquid, it should take the cooling parameters from Thermal...
 * but it should be possible to change them to make them different" — replaces the 2026-09-24
 * button (`useThermalCooling`/`getCoolingFromThermal`/the chip state), now
 * gone from ControllerPanel entirely. ControllerPanel.tsx imports
 * import.meta.env and JSX, so this is source-checked (not re-implemented),
 * the same way the ActiveFamilyStrip / DEFAULT_CONTROLLER_FORM tests above
 * are. */

test('the old "Use thermal air cooling" button and its chip state are gone '
   + '— replaced by automatic per-field inheritance', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  for (const gone of ['useThermalCooling', 'getCoolingFromThermal',
                       'thermalCool', 'thermalCoolBusy', 'thermalCoolErr',
                       'onCoolingModeChange', 'onAirSpeedChange', 'onTAmbientChange',
                       'DeviceThermostatIcon']) {
    assert.ok(!src.includes(gone), `${gone} must no longer appear — superseded`);
  }
});

test('the tab fetches what each cooling mode would inherit from Thermal, '
   + 're-fetching on a die/config switch and on a Thermal-tab save', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  const start = src.indexOf('const [thermalByMode, setThermalByMode] = useState');
  assert.ok(start > 0, 'the thermalByMode state must exist');
  const end = src.indexOf('const thermalField = ', start);
  assert.ok(end > start, 'the fetch effect must exist');
  const block = src.slice(start, end);
  assert.ok(block.includes('getThermalCooling(dieCtx.die, dieCtx.config)'),
    'must call GET /api/controller/thermal_cooling for the active machine');
  assert.ok(block.includes("addEventListener('thermal-cooling-saved', load)"),
    'must react to a Thermal-tab save, not only poll on mount');
  assert.ok(block.includes("addEventListener('family-changed', load)"),
    'must react to a machine switch');
});

test('a still-blank (not overridden) field shows the inherited value as a '
   + 'placeholder and a "from Thermal" chip, with a reset once overridden', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  assert.ok(src.includes("<Num v={airSpeed} set={setAirSpeed}"),
    'Wind speed must go through the plain setter now (no wrapper needed — '
    + 'blank IS "not overridden")');
  assert.ok(src.includes("thermalField('air_forced', 'air_speed_mps')"),
    'Wind speed\'s placeholder must read the air_forced inheritance');
  assert.ok(src.includes("{airSpeed !== '' && <ResetToThermal onReset={() => setAirSpeed('')} />}"),
    'an overridden Wind speed must offer a reset back to blank (inherited)');
  assert.ok(src.includes("thermalHint('air_forced', 'air_speed_mps', airSpeed !== '',"),
    'the chip/note must be shown only while the field is NOT overridden');
  assert.ok(src.includes("{coolant !== '' && <ResetToThermal onReset={() => setCoolant('')} />}"),
    'Coolant must offer the same reset once overridden');
});

test('the Coolant select offers an explicit "(from Thermal)" option for the '
   + 'inherited (blank) state, never a silently-selected real fluid', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  const start = indexOfUi(src, uiForms('<Row label=', 'Coolant', '', { quoted: true }));
  const end = src.indexOf('</Row>', start);
  assert.ok(start > 0 && end > start, 'the Coolant row must exist');
  const block = src.slice(start, end);
  assert.ok(block.includes('<MenuItem value="" sx={{ fontSize: 12, fontStyle: \'italic\' }}>(from Thermal)</MenuItem>'),
    'a blank option must exist so the select can represent "inherited"');
});

/* ── "Couple with EM" checkbox removed (owner 2026-09-25): «all coupling
 * needs to be configured through the menu in Electromagnetic» — all coupling (drive,
 * Solve to, Re-run) is configured ONLY in the EM-side Coupled panel. The
 * Controller tab's checkbox only ever SAVED a flag the backend never read
 * (`src/motor_ai_sim/routes/family.py` stored `couple_with_em` and nothing
 * consumed it), so it is a dead control, gone along with its state/HelpTip.
 * The backend field itself is untouched (back-compat; an old saved block may
 * still carry it, tolerated and ignored on read — see formStateFromSettings
 * above). ControllerPanel.tsx imports import.meta.env and JSX, so this is
 * source-checked, the same way the other "gone" test above is. */
test('the "Couple with EM" checkbox, its state and its HelpTip are gone from '
   + 'ControllerPanel — all coupling now lives in the EM-side Coupled menu', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  for (const gone of ['coupleWithEm', 'setCoupleWithEm', 'Couple with EM']) {
    assert.ok(!src.includes(gone), `${gone} must no longer appear`);
  }
});

test('controllerSolveBody / settingsForSave never send couple_with_em on '
   + 'the wire', () => {
  const src = readFileSync(join(HERE, '..', 'controllerApi.ts'), 'utf8');
  const saveStart = src.indexOf('export function settingsForSave');
  const saveEnd = src.indexOf('\n}', saveStart);
  assert.ok(!src.slice(saveStart, saveEnd).includes('couple_with_em'),
    'settingsForSave must not write couple_with_em into the saved block');
  const bodyStart = src.indexOf('export function controllerSolveBody');
  const bodyEnd = src.indexOf('\n}', bodyStart);
  assert.ok(!src.slice(bodyStart, bodyEnd).includes('couple_with_em'),
    'the solve body must not send couple_with_em either');
});

/* ── statusLine ──────────────────────────────────────────────────────────── */
// Owner 2026-09-22 production bug: "Error: p_ac_W is required" with no clue
// where to type it. The backend now refuses with one plain sentence instead,
// and a successful solve says which point of the duty it is FOR (the S1
// point beats out the setpoint that was typed on the Simulation tab).

test('an error always wins the status line, even with a stale solved_for', () => {
  const res = { solved_for: 'solved for the duty’s steady point: 10.0 A rms · 1.00 kW in' };
  assert.equal(statusLine(res, 'run the Simulation/coupled solve for this duty first'),
    'run the Simulation/coupled solve for this duty first');
});

test('a solved duty prints which point it was solved for', () => {
  const res = { solved_for: 'solved for the S1 point: 48.6 A rms · 1.99 kW in' };
  assert.equal(statusLine(res, null), 'solved for the S1 point: 48.6 A rms · 1.99 kW in');
});

test('nothing solved yet and no error is a blank status line, never "null"', () => {
  assert.equal(statusLine(null, null), null);
  assert.equal(statusLine({}, null), null);
});

/* ── staleResultFields / staleResultLine (owner 2026-09-25, "Devices /
 * switch keeps resetting to 4") ─────────────────────────────────────────
 * The screenshot showed the form reading "4" next to a results card saying
 * "1 device(s) per switch" — a result served from history (or simply left
 * on screen after an edit with no re-Solve) can describe settings the form
 * no longer shows. Verbatim copies, same reason as every other helper here.
 */

function staleResultFields(s, res) {
  if (!res) return [];
  const out = [];
  if (s.device && res.device != null && s.device !== res.device) out.push('device');
  if (s.topology && res.topology?.preset != null && s.topology !== res.topology.preset)
    out.push('topology');
  if (s.nPar !== '' && res.settings?.devices_parallel != null
      && s.nPar !== res.settings.devices_parallel) out.push('N');
  if (s.dead !== '' && res.settings?.dead_time_us != null
      && s.dead !== res.settings.dead_time_us) out.push('dead time');
  if (s.rg !== '' && res.settings?.r_g_ext_ohm != null
      && s.rg !== res.settings.r_g_ext_ohm) out.push('R_G');
  if (s.vgsOff !== '' && res.settings?.v_gs_off_V != null
      && s.vgsOff !== res.settings.v_gs_off_V) out.push('V_GS off');
  if (s.fsw !== '' && res.point?.f_carrier_hz != null
      && s.fsw !== res.point.f_carrier_hz) out.push('carrier');
  if (s.vdc !== '' && res.point?.v_dc_V != null
      && s.vdc !== res.point.v_dc_V) out.push('DC link');
  if (s.coolingMode && res.thermal?.cooling_mode != null
      && s.coolingMode !== res.thermal.cooling_mode) out.push('cooling');
  // A result from before the choice existed carries no pwm_modulation: sine.
  if (s.pwmMod && res.settings && s.pwmMod !== (res.settings.pwm_modulation || 'sine'))
    out.push('modulation');
  return out;
}

function staleResultLine(fields, res) {
  if (!fields.length || !res) return null;
  if (fields.length === 1 && fields[0] === 'N') {
    return `result for N=${res.settings?.devices_parallel} — press Solve`;
  }
  return `result computed with a different ${fields.join(', ')} — press Solve`;
}

test('staleResultFields/staleResultLine are copied verbatim from controllerApi.ts', () => {
  const src = readFileSync(join(HERE, '..', 'controllerApi.ts'), 'utf8');
  assert.ok(src.includes("if (s.nPar !== '' && res.settings?.devices_parallel != null"));
  assert.ok(src.includes(
    "&& s.nPar !== res.settings.devices_parallel) out.push('N');"));
  assert.ok(src.includes(
    "return `result for N=${res.settings?.devices_parallel} — press Solve`;"));
});

test('the reported production case: form N=1, a result solved with N=4', () => {
  const form = { ...DEFAULT_FORM, device: 'IQE050N08NM5SC', nPar: 1 };
  const res = { device: 'IQE050N08NM5SC', topology: { preset: 'one_3ph' },
    settings: { devices_parallel: 4 }, point: {}, thermal: {} };
  const fields = staleResultFields(form, res);
  assert.deepEqual(fields, ['N']);
  assert.equal(staleResultLine(fields, res), 'result for N=4 — press Solve');
});

test('a result that matches every field the form has an opinion on is never '
   + 'flagged stale', () => {
  const form = { ...DEFAULT_FORM, device: 'X', nPar: 1, fsw: 24000, vdc: 750.4 };
  const res = { device: 'X', topology: { preset: 'one_3ph' },
    settings: { devices_parallel: 1 }, point: { f_carrier_hz: 24000, v_dc_V: 750.4 },
    thermal: { cooling_mode: 'liquid' } };
  assert.deepEqual(staleResultFields(form, res), []);
  assert.equal(staleResultLine([], res), null);
});

test('nothing solved yet (res === null) is never flagged stale', () => {
  assert.deepEqual(staleResultFields(DEFAULT_FORM, null), []);
  assert.equal(staleResultLine([], null), null);
});

test('a BLANK form field is never flagged — blank means "the duty\'s own", '
   + 'and the result\'s resolved value is exactly what that asked for', () => {
  const form = { ...DEFAULT_FORM, fsw: '', vdc: '' };
  const res = { device: DEFAULT_FORM.device || null, topology: { preset: form.topology },
    settings: { devices_parallel: form.nPar }, point: { f_carrier_hz: 48000, v_dc_V: 800 },
    thermal: {} };
  assert.deepEqual(staleResultFields(form, res), []);
});

test('two or more mismatched fields get one generic line, still ONE line', () => {
  const form = { ...DEFAULT_FORM, nPar: 1, dead: 0.5 };
  const res = { topology: {}, settings: { devices_parallel: 4, dead_time_us: 1.0 },
    point: {}, thermal: {} };
  const fields = staleResultFields(form, res);
  assert.deepEqual(fields, ['N', 'dead time']);
  const line = staleResultLine(fields, res);
  assert.equal(line, 'result computed with a different N, dead time — press Solve');
});

/* ── three-phase modulation (2026-09-26): sine | svpwm | third_harmonic ── */

test('the PWM modulation is saved, restored and sent on the solve body', () => {
  const edited = { ...DEFAULT_FORM, device: 'X', pwmMod: 'svpwm' };
  const saved = settingsForSave(edited);
  assert.equal(saved.pwm_modulation, 'svpwm');
  assert.equal(formStateFromSettings(saved, DEFAULT_FORM).pwmMod, 'svpwm');
  assert.equal(controllerSolveBody(edited, []).pwm_modulation, 'svpwm');
});

test('an old saved block with no pwm_modulation restores as sine', () => {
  const s = formStateFromSettings({ device: 'X', topology: 'one_3ph' }, DEFAULT_FORM);
  assert.equal(s.pwmMod, 'sine');
});

test('a result solved with another modulation is flagged; an old result '
   + '(no pwm_modulation) reads as sine', () => {
  const res = { topology: {}, settings: { devices_parallel: 1 }, point: {}, thermal: {} };
  assert.deepEqual(staleResultFields({ ...DEFAULT_FORM, pwmMod: 'sine' }, res), []);
  assert.deepEqual(staleResultFields({ ...DEFAULT_FORM, pwmMod: 'svpwm' }, res),
    ['modulation']);
  const res2 = { ...res, settings: { devices_parallel: 1, pwm_modulation: 'svpwm' } };
  assert.deepEqual(staleResultFields({ ...DEFAULT_FORM, pwmMod: 'svpwm' }, res2), []);
});

test('the shipped default modulation is sine, and the helpers above match '
   + 'controllerApi.ts', () => {
  const src = readFileSync(join(HERE, '..', 'controllerApi.ts'), 'utf8');
  const start = src.indexOf('export const DEFAULT_CONTROLLER_FORM');
  const block = src.slice(start, src.indexOf('};', start));
  assert.ok(/pwmMod:\s*'sine'/.test(block), 'default must stay sine');
  assert.ok(src.includes('pwmMod: block.pwm_modulation || fallback.pwmMod,'));
  assert.ok(src.includes('    pwm_modulation: s.pwmMod,'));
  assert.ok(src.includes(
    "if (s.pwmMod && res.settings && s.pwmMod !== (res.settings.pwm_modulation || 'sine'))"));
});

/* ── auto-save wiring (owner 2026-09-25) ─────────────────────────────────
 * ControllerPanel.tsx imports import.meta.env and JSX, so this is
 * source-checked rather than re-implemented, the same way the
 * ActiveFamilyStrip / DEFAULT_CONTROLLER_FORM tests above are.
 */

test('persistSettings is the ONE writer — called by the button, by every '
   + 'Solve, and by the debounced field-change effect', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  assert.ok(src.includes('const persistSettings = useCallback(async () => {'),
    'persistSettings must exist');
  assert.ok(src.includes('await persistSettings();'),
    'the "Save now" button must call it');
  const solveStart = src.indexOf('const solve = async (fresh = false) => {');
  const solveEnd = src.indexOf('\n  };', solveStart);
  assert.ok(src.slice(solveStart, solveEnd).includes('void persistSettings();'),
    'every Solve must persist the settings it runs with — this is the '
    + 'reported bug\'s root cause (Solve alone never saved anything)');
});

test('the debounced auto-save effect is gated on the CURRENT die/config\'s '
   + 'own settings having already loaded — it must never fire mid-switch '
   + 'and PATCH one machine\'s form onto another\'s file', () => {
  const src = readFileSync(join(HERE, '..', 'ControllerPanel.tsx'), 'utf8');
  const start = src.indexOf('const autoSaveTimer = useRef');
  assert.ok(start > 0, 'the debounce timer ref must exist');
  const end = src.indexOf('}, [dieCtx.die, dieCtx.config, device, topology,', start);
  assert.ok(end > start, 'the debounce effect must exist');
  const block = src.slice(start, end);
  assert.ok(block.includes('settingsLoadedFor.current !=='),
    'must check the load-landed gate before scheduling a save');
  assert.ok(block.includes('setTimeout(() => { void persistSettings(); }, 1000)'),
    'must debounce ~1 s after the last edit');
});
