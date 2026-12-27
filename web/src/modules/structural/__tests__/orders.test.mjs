// Engine orders on the strength page without a browser: the typed card -> excitation, the soft stiffness of a support, the diagram as numbers, the texts.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import * as P from '../plain.ts';
import * as O from '../orders.ts';

const here = path.dirname(fileURLToPath(import.meta.url));
const near = (a, b, e = 1e-6) => assert.ok(Math.abs(a - b) <= e, `${a} is not ${b}`);
const ALU = { name: 'Aluminium 6061', E: 69000, nu: 0.33, rho: 2700, yield_mpa: 276, alpha: 23.6e-6 };
const geo = { bodies: [{ id: 0, name: 'Block', volume: 1000, area: 600, faces: [0, 1], centre: [0, 0, 0], box: [0, 0, 0, 1, 1, 1] }], faces: [{ id: 0, body: 0, type: 'plane', area: 100, centre: [0, 0, 0], box: [0, 0, 0, 1, 1, 0] }],
  bodies_in_file: 1, box: [0, 0, 0, 10, 10, 10], diagonal: 17, wall: 2, size: 2 };

/** Engine B of the reference case as the server makes it: first mode 382 Hz on the stiff support, 329 Hz on the soft one, 800-3200 rpm, working 3060, margin 0. */
const table = (over = {}) => ({
  two_supports: true, margin_pct: 0, close_pct: 10, margins: [{ mode: 1, support: 'stiff', margin_pct: 0, mesh_pct: 0 }], rpm_min: 800, rpm_max: 3200, orders: [2, 4, 6, 8], off: [], modes: 1, known_to_hz: 329, needed_hz: 474.0741, enough: false, verified_rpm: 2220.75, missing: [{ what: 'modes', known_hz: 329, needed_hz: 474.0741, limit: false }], not_entered: [0.5, 1, 1.5, 2.5],
  pairs: [], bands: [{ state: 'close', from: 2220.75, to: 2467.5 }, { state: 'support', from: 2467.5, to: 2865 }, { state: 'close', from: 2865, to: 3200 }], clear: [{ from: 800, to: 2220.75 }], by_order: [],
  working: [{ rpm: 3060, state: 'close', nearest: { mode: 1, order: 8, rpm: 2865, distance_pct: 6.806, support: 'stiff', between: false }, made_by: [] }], ...over,
});

test('the typed engine becomes an excitation, and the first wrong field is named', () => {
  const e = { ...P.newExcitation(), rpmMin: '800', rpmMax: '3200', working: '3060, 3000;3000' };
  assert.deepEqual(P.excitationOf(e), { excitation: { name: 'Engine', orders: [2, 4, 6, 8], off: [], rpm_min: 800, rpm_max: 3200, working: [3000, 3060], margin_pct: 10 } });
  assert.deepEqual(P.excitationOf({ ...e, orders: '0.5 1.5, 2' }).excitation.orders, [0.5, 1.5, 2]);
  const bad = (change) => P.excitationOf({ ...e, ...change }).missing;
  assert.equal(bad({ orders: '' }), 'excOrders'); assert.equal(bad({ orders: '2, x' }), 'excOrders'); assert.equal(bad({ orders: '0, 2' }), 'excOrders');
  assert.equal(bad({ orders: Array.from({ length: 25 }, (_, i) => i + 1).join(',') }), 'excOrders');
  assert.equal(bad({ rpmMin: '3200' }), 'excRange'); assert.equal(bad({ rpmMax: '' }), 'excRange');
  assert.equal(bad({ working: '' }), 'excWorking'); assert.equal(bad({ working: '799' }), 'excWorking'); assert.equal(bad({ working: '3201' }), 'excWorking');
  assert.equal(bad({ margin: '51' }), 'excMargin'); assert.equal(bad({ margin: '-1' }), 'excMargin');
  assert.equal(P.excitationOf({ ...e, margin: '' }).excitation.margin_pct, 10);
  assert.deepEqual(P.excitationDraft(P.excitationOf(e).excitation).working, '3000, 3060');
});

test('the set-up carries an excitation only when the card is on, and a soft stiffness only then', () => {
  const g = geo;
  const d = { ...P.emptyDraft(g), bodies: [ALU], supports: [{ kind: 'fixed', name: 'Mount', faces: [0], k: [2e5, 2e5, 2e5], k_soft: [1e5, 1e5, 1e5] }], modes: '4' };
  const off = P.toSetup(d, g).setup;
  assert.equal('excitation' in off, false); assert.equal('k_soft' in off.supports[0], false); assert.deepEqual(off.supports[0].k, [2e5, 2e5, 2e5]);
  const on = P.toSetup({ ...d, excitation: { ...P.newExcitation(), rpmMin: '800', rpmMax: '3200', working: '3060' } }, g).setup;
  assert.equal(on.excitation.margin_pct, 10); assert.deepEqual(on.supports[0].k_soft, [1e5, 1e5, 1e5]);
  assert.equal(P.toSetup({ ...d, excitation: { ...P.newExcitation(), rpmMin: '800' } }, g).missing, 'excRange');
  assert.equal(P.toSetup({ ...d, modes: '0', excitation: { ...P.newExcitation(), rpmMin: '800', rpmMax: '3200', working: '3060' }, loads: [{ kind: 'g', name: 'G', case: '', vector: [0, 0, -1] }] }, g).missing, 'excModes');
  // a stored run comes back as the card
  const back = P.draftOf('Run', on);
  assert.equal(back.excitation.orders, '2, 4, 6, 8'); assert.equal(back.excitation.rpmMax, '3200'); assert.equal(P.draftOf('Run', off).excitation, null);
});

test('the soft stiffness of a support: empty = none, never above the stiffness, in N/mm in the set-up', () => {
  const form = (v) => ({ kind: 'fixed', v: { ...P.newForm('fixed', geo, []).v, name: 'Mount', stiff: 'spring', kx: '200', ky: '200', kz: '400', ...v } });
  const row = (v) => P.toRow(form(v), [0], geo, 'S');
  assert.equal(row({}).row.k_soft, undefined);
  assert.deepEqual(row({ sx: '100', sy: '100', sz: '400' }).row.k_soft, [1e5, 1e5, 4e5]);
  assert.deepEqual(row({ sx: '100', sy: '', sz: '100' }).bad, ['sy']);
  assert.deepEqual(row({ sx: '300', sy: '100', sz: '100' }).bad, ['sx', 'sy', 'sz']);
  assert.deepEqual(row({ sx: '0', sy: '0', sz: '0' }).bad, ['sx', 'sy', 'sz']);
  const rigid = row({ stiff: 'rigid', sx: '50', sy: '50', sz: '50' }).row;                         // a rigid support is the stiff end: any soft value is below it
  assert.equal(rigid.k, undefined); assert.deepEqual(rigid.k_soft, [5e4, 5e4, 5e4]);
});

test('the diagram of engine B: axis, rays, the band from the soft to the stiff mode, the shaded speeds and the working speed', () => {
  assert.equal(O.axisTop(table(), [382], [329]), 1.15 * (8 * 3200) / 60);                               // the highest order at the highest speed, not the last mode
  assert.equal(O.axisTop({ orders: [2], off: [], rpm_max: 3200 }, [382, 9000], [329]), 1.15 * 382);     // a high last mode does not stretch the axis
  assert.equal(O.axisTop({ orders: [2], off: [8], rpm_max: 3200 }, [100], []), 1.15 * 8 * 3200 / 60);   // a switched-off order is still drawn, so the axis holds it
  const m = O.plotModel(table(), [382], [329]), f = m.frame, X = (v) => f.x + (v - 800) / 2400 * f.width, Y = (hz) => f.y + f.height - hz / m.yMax * f.height;
  near(m.yMax, 490.6667, 1e-3);
  assert.deepEqual(m.rays.map((r) => r.label), ['order 2', 'order 4', 'order 6', 'order 8']);
  near(m.rays[3].x1, X(800)); near(m.rays[3].x2, X(3200)); near(m.rays[3].y2, Y(8 * 3200 / 60)); near(m.rays[3].y1, Y(8 * 800 / 60));
  assert.equal(m.modes.length, 1);
  near(m.modes[0].y, Y(382)); near(m.modes[0].ySoft, Y(329)); assert.ok(m.modes[0].y < m.modes[0].ySoft);        // the stiff line lies higher
  assert.deepEqual(m.shades.map((b) => b.state), ['close', 'support', 'close']); near(m.shades[1].x, X(2467.5)); near(m.shades[1].width, X(2865) - X(2467.5));
  assert.deepEqual(m.working.map((w) => [w.rpm, w.state]), [[3060, 'close']]); near(m.working[0].x, X(3060));
  assert.ok(m.xTicks.length >= 3 && m.yTicks.length >= 3 && m.xTicks.every((t) => t.at >= f.x - 1e-6 && t.at <= f.x + f.width + 1e-6));
  assert.ok(m.yTicks.every((t) => t.at >= f.y - 1e-6 && t.at <= f.y + f.height + 1e-6));
  // no soft set: one line, no band; a mode above the axis is not drawn
  const one = O.plotModel(table({ two_supports: false }), [382, 5000], []);
  assert.equal(one.modes.length, 1); assert.equal(one.modes[0].ySoft, null);
});

test('a switched-off order is drawn thin and dashed with "(off)", and the labels at the ray ends do not touch', () => {
  const m = O.plotModel(table({ orders: [2, 4, 6], off: [8] }), [382], [329]);
  assert.deepEqual(m.rays.map((r) => [r.order, r.off, r.label]), [[2, false, 'order 2'], [4, false, 'order 4'], [6, false, 'order 6'], [8, true, 'order 8 (off)']]);
  for (const size of ['wide', 'compact']) {
    const p = O.plotModel(table({ orders: [2, 4, 6], off: [8] }), [382], [329], size), gap = p.font * 1.1;
    const ys = p.rays.map((r) => r.ly).sort((a, b) => a - b);
    assert.ok(ys.every((y, i) => i === 0 || y - ys[i - 1] >= gap - 1e-6), `${size}: ${ys}`);
    assert.ok(p.rays.every((r) => r.lx > p.frame.x + p.frame.width && r.lx + O.PLOTS[size].font * 0.58 * r.label.length <= O.PLOTS[size].width + 1), size);
  }
  // rays that would end at the same height are pushed apart
  assert.deepEqual(O.spread([10, 12, 40], 13, 0, 100), [10, 23, 40]);
  assert.deepEqual(O.spread([95, 96], 13, 0, 100), [87, 100]);
});

test('a mode label keeps a gap to its line and stays out of the way of rays and other labels', () => {
  for (const size of ['wide', 'compact']) {
    const p = O.plotModel(table(), [60, 120, 160, 382], [50, 100, 150, 329], size);
    const w = (l) => l.length * p.font * 0.58, boxes = p.modes.map((q) => ({ x: q.lx, y: q.ly - p.font, width: w(q.label), height: p.font }));
    p.modes.forEach((q, i) => {
      const b = boxes[i], above = q.y - (b.y + b.height), below = b.y - (q.ySoft ?? q.y);
      assert.ok(above >= 4.9 || below >= 4.9, `${size} mode ${q.mode}: ${above} / ${below}`);                 // never on its line or band
      assert.ok(b.x >= p.frame.x && b.x + b.width <= p.frame.x + p.frame.width + 1e-6);
      boxes.slice(0, i).forEach((c) => assert.ok(b.x >= c.x + c.width || c.x >= b.x + b.width || b.y >= c.y + c.height || c.y >= b.y + b.height, `${size}: labels ${i} touch`));
      for (const r of p.rays) { const ya = r.y1 + (r.y2 - r.y1) * (b.x - r.x1) / (r.x2 - r.x1), yb = r.y1 + (r.y2 - r.y1) * (b.x + b.width - r.x1) / (r.x2 - r.x1); assert.ok(Math.max(ya, yb) < b.y || Math.min(ya, yb) > b.y + b.height, `${size}: mode ${q.mode} on ray ${r.order}`); }
    });
  }
});

test('the phone picture is narrower and its type is not smaller than 11 px at 360 px', () => {
  assert.ok(O.PLOTS.compact.width <= 360 && O.PLOTS.compact.font >= 11 && O.PLOTS.wide.width === 500);
  const scale = 360 / O.PLOTS.compact.width;
  assert.ok(O.PLOTS.compact.font * Math.min(scale, 1) >= 10);
});

test('speeds and orders are written plainly', () => {
  assert.deepEqual([2865.4, 800, null, 1e5].map(O.rpmText), ['2865', '800', '–', '100000']);
  assert.deepEqual([2, 1.5, 0.5, 4.00001].map(O.orderText), ['2', '1.5', '0.5', '4']);
  assert.deepEqual(O.niceTicks(800, 3200, 5), [1000, 1500, 2000, 2500, 3000]);
  assert.ok(O.niceTicks(0, 490, 5).every((v) => v >= 0 && v <= 490));
});

test('the engine texts exist in English and Chinese, the help is short, and the card has no caption line', () => {
  const load = (l) => JSON.parse(readFileSync(path.join(here, '..', '..', '..', 'locales', l, 'structural.json'), 'utf8'));
  const en = load('en'), zh = load('zh-CN');
  assert.deepEqual(Object.keys(en.orders), Object.keys(zh.orders));
  assert.ok(en.orders.cardTip.split(/\s+/).length <= 350 && zh.orders.cardTip.length > 20);
  assert.match(en.orders.assumeStiff, /knock test/);
  for (const k of ['excOrders', 'excOff', 'excRange', 'excWorking', 'excMargin', 'excModes']) assert.ok(en.missing[k] && zh.missing[k], k);
  const src = ['OrdersDiagram.tsx', 'ResultCards.tsx', 'SetupColumn.tsx'].map((f) => readFileSync(path.join(here, '..', f), 'utf8')).join('\n');
  for (const m of src.matchAll(/\bt\('(orders\.[^']+)'/g)) assert.ok(en.orders[m[1].slice(7)] !== undefined, m[1]);
  for (const m of src.matchAll(/'(orders\.[A-Za-z]+)'/g)) assert.ok(en.orders[m[1].slice(7)] !== undefined, m[1]);                 // every key named anywhere, also in a choice
});

test('orders as chips: pressed to switch off, never the last one, and a chip of an order that is no longer typed is gone', () => {
  let e = { ...P.newExcitation(), rpmMin: '800', rpmMax: '3200', working: '3000' };
  assert.deepEqual(P.orderChips(e), [2, 4, 6, 8].map((order) => ({ order, on: true })));            // default: all on
  e = P.toggleOrder(e, 8);
  assert.deepEqual(P.orderChips(e).map((c) => c.on), [true, true, true, false]);
  assert.deepEqual(P.excitationOf(e).excitation.off, [8]);
  assert.deepEqual(P.excitationOf(P.toggleOrder(e, 8)).excitation.off, []);                        // pressed again: on
  e = { ...e, orders: '2, 4, 6' };                                                                 // the text no longer has 8: no chip, the switch is dropped
  assert.deepEqual(P.orderChips(e).map((c) => c.order), [2, 4, 6]); assert.deepEqual(P.excitationOf(e).excitation.off, []);
  const two = P.toggleOrder(P.toggleOrder({ ...P.newExcitation(), orders: '2, 4' }, 2), 4);
  assert.deepEqual(two.off, [2]);                                                                  // 4 stays on: the last order that is on is never switched off
  assert.equal(P.excitationOf({ ...two, off: [2, 4], rpmMin: '1', rpmMax: '2', working: '1' }).missing, 'excOff');
  assert.deepEqual(P.orderChips({ orders: '0.5 x', off: [] }), []);
  const saved = P.toSetup({ ...P.emptyDraft(geo), bodies: [ALU], supports: [{ kind: 'fixed', name: 'M', faces: [0] }], modes: '2', excitation: { ...P.toggleOrder(P.newExcitation(), 8), rpmMin: '800', rpmMax: '3200', working: '3000' } }, geo).setup;
  assert.deepEqual(saved.excitation.off, [8]); assert.deepEqual(P.draftOf('r', saved).excitation.off, [8]);
});

test('the texts of the three states, the counted line and the chips exist in both languages', () => {
  const load = (l) => JSON.parse(readFileSync(path.join(here, '..', '..', '..', 'locales', l, 'structural.json'), 'utf8'));
  const en = load('en').orders, zh = load('zh-CN').orders;
  for (const k of ['stateBlocked', 'stateSupport', 'stateClose', 'stateUnknown', 'stateClear', 'missTitle', 'missSupport', 'missMesh', 'missSame', 'missModes', 'missAbove', 'missLimit', 'screen', 'notEntered', 'mass', 'massAdded', 'massLess', 'extra', 'noPdf', 'blockedLine', 'meshLine', 'closeLine', 'ray', 'rayOff', 'modeLabel', 'modeShort', 'counted', 'countedAll', 'clearSpeeds', 'noClear', 'fromTo', 'chipOn', 'chipOff', 'order']) assert.ok(en[k] && zh[k], k);
  assert.equal(en.stateBlocked, 'blocked'); assert.equal(en.stateSupport, 'depends on the support'); assert.equal(en.stateClear, 'clear'); assert.equal(en.stateClose, 'close to a crossing'); assert.ok(en.marginTip.split(/[.]\s/).length <= 3);
  assert.doesNotMatch(zh.stateSupport + zh.stateBlocked + zh.stateClose, /撑/);                          // the usual term is 支承
  assert.match(en.ordersTip, /four-cylinder four-stroke/); assert.match(en.ordersTip, /2, 4 and 6/); assert.doesNotMatch(en.cardTip, /usually the strong/);
  assert.ok(en.ordersTip.split(/\s+/).length <= 350);
});

test('a clear range is rounded inward, the others outward, a working speed stays as typed', () => {
  assert.deepEqual(O.inside(799.2, 2173.5), ['800', '2173']); assert.deepEqual(O.inside(800, 3200), ['800', '3200']); assert.equal(O.inside(2173.2, 2173.8), null);
  assert.equal(O.outside(2173.5, 3000.1), '2173 – 3001'); assert.equal(O.speedText(3060.5), '3060.5'); assert.equal(O.speedText(3060), '3060');
});

test('a mode that only one support has is drawn as one line, and speeds nobody checked are a shade of their own', () => {
  const m = O.plotModel(table({ bands: [{ state: 'unknown', from: 2220.75, to: 3200 }] }), [382], [329, 360]);
  assert.deepEqual(m.modes.map((q) => [q.mode, q.hz, q.hzSoft]), [[1, 382, 329], [2, 360, null]]);
  assert.equal(m.shades[0].state, 'unknown');
});

test('one tick puts in the orders of unequal cylinders and unbalance, and takes them out again', () => {
  const e = P.newExcitation();
  assert.equal(P.hasExtraOrders(e), false);
  const on = P.toggleExtraOrders({ ...e, off: [1, 8] });
  assert.equal(on.orders, '0.5, 1, 1.5, 2, 2.5, 4, 6, 8'); assert.equal(P.hasExtraOrders(on), true); assert.deepEqual(on.off, [8]);     // ticked = counted
  assert.equal(P.toggleExtraOrders(on).orders, '2, 4, 6, 8');
  assert.equal(P.toggleExtraOrders({ ...e, orders: '2, x' }).orders, '2, x');
});

test('the words say what the check leaves out, and no order is called harmless', () => {
  const load = (l) => JSON.parse(readFileSync(path.join(here, '..', '..', '..', 'locales', l, 'structural.json'), 'utf8'));
  const en = load('en'), zh = load('zh-CN');
  assert.match(en.orders.screen, /orders entered.*torsion.*damping/); assert.match(zh.orders.screen, /扭振.*阻尼/);
  assert.match(en.orders.massLess, /10\.6 %/); assert.match(zh.orders.massLess, /10\.6 %/);
  assert.doesNotMatch(JSON.stringify(en.orders), /harmless|weaker|no danger|\bsafe\b/i); assert.doesNotMatch(JSON.stringify(zh.orders), /无害|较弱|安全/);
  for (const d of [en, zh]) assert.ok(d.row.size && d.meshAsked.includes('{size}') && d.meshAskedTip && d.noPdf);
});
