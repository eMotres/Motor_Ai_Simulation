import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { assumedLine, assumedText, bearingRingText, bearingRingWarning, cardsText, changeText, coolingText, dateText, differenceText, endsText, hasMarks, kindText, markText, markUnit, missingText, numberText, quantityText } from '../points3dModel.ts';
import { bearingRingRows } from '../run3dModel.ts';

const en = JSON.parse(readFileSync(new URL('../../../locales/en/field3d.json', import.meta.url), 'utf8')).points;
const zh = JSON.parse(readFileSync(new URL('../../../locales/zh-CN/field3d.json', import.meta.url), 'utf8')).points;
const require = createRequire(import.meta.url);
const i18next = require('i18next');
const ICU = require('i18next-icu');
const instance = (i18next.default ?? i18next).createInstance();
instance.use(ICU.default ?? ICU);
void instance.init({ lng: 'en', fallbackLng: false, resources: { en: { field3d: { points: en } } }, defaultNS: 'field3d', ns: ['field3d'], initAsync: false });
const words = instance.t.bind(instance);

test('locale blocks have matching keys, including all comparison quantities', () => {
  const keys = (value, prefix = '') => Object.entries(value).flatMap(([key, child]) => typeof child === 'object' ? keys(child, `${prefix}${key}.`) : [`${prefix}${key}`]);
  assert.deepEqual(keys(en).sort(), keys(zh).sort());
  for (const key of ['torque_shaft_Nm', 'torque_mean_Nm', 'efficiency_pct', 'torque_ripple_pct', 'voltage_line_peak_V', 'loss_total_W', 'winding_C', 'magnet_C', 'magnet_lost_pct']) assert.ok(en.quantities[key]);
});

test('finite values get units and absent or invalid values stay absent', () => {
  assert.equal(numberText(12.3456, 'W'), '12.346 W');
  assert.equal(numberText(0, '%'), '0 %');
  for (const value of [null, undefined, NaN, Infinity, '0']) assert.equal(numberText(value), '—');
});

test('differences have two decimals at most and are points between two per cent values', () => {
  assert.equal(differenceText({ unit: 'N·m', diff: -1.23456, diff_unit: '%' }, words), '-1.23 %');
  assert.equal(differenceText({ unit: '%', diff: 0.456789, diff_unit: '%' }, words), '0.46 points');
  assert.equal(differenceText({ unit: '°C', diff: -9.99999, diff_unit: '°C' }, words), '-10 °C');
  assert.equal(differenceText({ unit: '%', diff: -0.0004, diff_unit: '%' }, words), '0 points');
  for (const diff of [null, undefined, NaN]) assert.equal(differenceText({ unit: '%', diff, diff_unit: '%' }, words), '—');
});

test('a 2-D torque or voltage says whether the ends of the stack are in it', () => {
  assert.equal(endsText({ two_d: 9.5, two_d_ends: 'with' }, words), '2-D with end correction');
  assert.equal(endsText({ two_d: 10, two_d_ends: 'without' }, words), '2-D without end correction');
  for (const row of [{ two_d: 90, two_d_ends: null }, { two_d: 90 }, { two_d: null, two_d_ends: 'with' }]) assert.equal(endsText(row, words), '');
});

test('the date is short, without seconds and marks of the machine format', () => {
  const text = dateText('2026-03-04T12:34:56.789012Z', 'en-GB');
  assert.match(text, /^[345] Mar 2026, \d{2}:\d{2}$/);
  for (const absent of [null, undefined, '', 'yesterday']) assert.equal(dateText(absent), '—');
});

test('marks use units inferred from backend keys and localized labels', () => {
  const t = words;
  assert.equal(markUnit('magnet_lost_pct'), '%');
  assert.equal(markUnit('winding_C'), '°C');
  assert.equal(markUnit('voltage_line_peak_V'), 'V');
  assert.equal(markText({ key: 'magnet_lost_pct', value: 2.6, limit: 2 }, t), 'Magnet lost for good 2.6 %, limit 2 %');
  assert.equal(markText({ key: 'winding_C', value: 130, limit: 120 }, t), 'Winding temperature 130 °C, limit 120 °C');
});

test('kinds, omissions, and changes have readable words', () => {
  const t = words;
  assert.equal(kindText('coupled', t), '3-D with heating');
  assert.equal(missingText('bearing_card', t), 'no bearing card stored: bearing friction not included');
  assert.equal(quantityText('torque_shaft_Nm', t), 'Shaft torque');
  assert.equal(changeText({ key: 'material', part: 'magnet', from: 'A', to: 'B' }, t), 'material magnet: A → B');
  assert.equal(changeText({ key: 'geometry', part: 'length', from: 16, to: 17, unit: 'mm' }, t), 'length: 16 → 17 mm');
});

test('warning chip detects marks on any result', () => {
  assert.equal(hasMarks([{ marks: [] }, {}]), false);
  assert.equal(hasMarks([{ marks: [] }, { marks: [{ key: 'magnet_lost_pct' }] }]), true);
});

test('cooling changes name the boundary values and manual coefficient', () => {
  const from = { outer: { mode: 'air', air_speed_mps: 10, t_sink_c: 40 } };
  const to = { outer: { mode: 'air', air_speed_mps: 15, t_sink_c: 40 } };
  assert.equal(changeText({ key: 'cooling', from, to }, words), 'cooling: air 10 m/s at 40 °C → air 15 m/s at 40 °C');
  assert.equal(coolingText({ outer: { mode: 'manual', h_conv: 20 }, inner: { mode: 'sealed' } }, words), 'manual, heat transfer 20 W/(m²·K); inside: sealed');
  assert.equal(changeText({ key: 'cooling', from: null, to }, words), 'cooling: none → air 15 m/s at 40 °C');
});

test('cooling words are translated into Chinese', () => {
  const translated = (i18next.default ?? i18next).createInstance();
  translated.use(ICU.default ?? ICU);
  void translated.init({ lng: 'zh-CN', fallbackLng: false, resources: { 'zh-CN': { field3d: { points: zh } } }, defaultNS: 'field3d', ns: ['field3d'], initAsync: false });
  const t = translated.t.bind(translated);
  assert.equal(coolingText({ outer: { mode: 'air', air_speed_mps: 10, t_sink_c: 40 } }, t), '空气 10 m/s，温度 40 °C');
  assert.equal(coolingText({ outer: { mode: 'manual', h_conv: 20 }, inner: { mode: 'sealed' } }, t), '手动, 传热系数 20 W/(m²·K); 内部：密封');
});

test('ring temperatures and the strict 20 K clearance note use real values', () => {
  const ring = bearingRingRows([{ end: 'A', inner_ring_C: 90, outer_ring_C: 65 }])[0];
  assert.equal(bearingRingText(ring, words), 'Bearing A: inner ring 90 °C, outer ring 65 °C');
  assert.equal(bearingRingWarning({ ...ring, difference_K: 20 }, words), null);
  assert.equal(bearingRingWarning({ ...ring, difference_K: 20.1 }, words), 'Inner and outer ring differ by 20.1 K: the running clearance of the bearing decides here, check it before the grease life.');
  const translated = (i18next.default ?? i18next).createInstance();
  translated.use(ICU.default ?? ICU);
  void translated.init({ lng: 'zh-CN', fallbackLng: false, resources: { 'zh-CN': { field3d: { points: zh } } }, defaultNS: 'field3d', ns: ['field3d'], initAsync: false });
  const t = translated.t.bind(translated);
  assert.equal(bearingRingText(ring, t), '轴承 A：内圈 90 °C，外圈 65 °C');
  assert.equal(bearingRingWarning({ ...ring, difference_K: 20.1 }, t), '内外圈温差为 20.1 K：此时轴承的运转游隙起决定作用，请先检查游隙，再评估润滑脂寿命。');
});

test('assumptions use stored source ahead of the locale reason in both languages', () => {
  const translated = (i18next.default ?? i18next).createInstance();
  translated.use(ICU.default ?? ICU);
  void translated.init({ lng: 'zh-CN', fallbackLng: false, resources: { 'zh-CN': { field3d: { points: zh } } }, defaultNS: 'field3d', ns: ['field3d'], initAsync: false });
  const zhWords = translated.t.bind(translated);
  const row = { what: 'sheet_resistivity', value: 0.55e-6, unit: 'Ohm m' };
  assert.equal(assumedText(row, words), 'electrical sheet resistivity 0.55 µOhm m (typical of silicon steel, the steel card states none)');
  assert.equal(assumedText({ ...row, value: 0.5e-6 }, words), 'electrical sheet resistivity 0.50 µOhm m (typical of silicon steel, the steel card states none)');
  assert.equal(assumedText({ ...row, source: 'card note' }, words), 'electrical sheet resistivity 0.55 µOhm m (card note)');
  assert.equal(assumedText(row, zhWords), '电工钢片电阻率 0.55 µOhm m (硅钢典型值，钢材卡未给出)');
  assert.equal(assumedText({ ...row, source: '材料说明' }, zhWords), '电工钢片电阻率 0.55 µOhm m (材料说明)');
  assert.equal(assumedText({ what: 'inside_air_film', value: 42.6, unit: 'W/(m2 K)' }, words), 'film inside the motor 43 W/(m2 K) (calculated, not measured)');
  assert.equal(assumedText({ what: 'inside_air_film', value: 42.6, source: '实测' }, zhWords), '电机内部空气膜 43 W/(m2 K) (实测)');
  assert.equal(assumedText({ what: 'seat_resistance', value: 0.0002, unit: 'm2 K/W' }, words), 'seat resistance 0.0002 m2 K/W (the seat resistance was not provided)');
  assert.equal(assumedLine([row, { what: 'inside_air_film', value: 42, source: 'calculated' }], words),
    'Assumed: electrical sheet resistivity 0.55 µOhm m (typical of silicon steel, the steel card states none); film inside the motor 42 W/(m2 K) (calculated)');
  assert.equal(assumedLine([{ ...row, source: '材料说明' }, { what: 'inside_air_film', value: 42 }], zhWords),
    '假设: 电工钢片电阻率 0.55 µOhm m (材料说明); 电机内部空气膜 42 W/(m2 K) (计算值，非测量值)');
});

test('assumption line is empty without rows and valueless rows contain only their names', () => {
  const translated = (i18next.default ?? i18next).createInstance();
  translated.use(ICU.default ?? ICU);
  void translated.init({ lng: 'zh-CN', fallbackLng: false, resources: { 'zh-CN': { field3d: { points: zh } } }, defaultNS: 'field3d', ns: ['field3d'], initAsync: false });
  const zhWords = translated.t.bind(translated);
  assert.equal(assumedLine([], words), '');
  assert.equal(assumedLine(undefined, zhWords), '');
  assert.equal(assumedText({ what: 'inside_air_faces', value: null, source: 'given' }, words), 'inside air faces');
  assert.equal(assumedText({ what: 'inside_air_faces', value: null, source: '给定' }, zhWords), '内部空气端面');
  assert.equal(assumedLine([{ what: 'unknown', value: 1 }], words), '');
  assert.equal(assumedLine([{ what: 'holder_geometry', value: null }, { what: 'inside_air_faces', value: null }], words), 'Assumed: holder geometry; inside air faces');
  assert.equal(assumedLine([{ what: 'holder_geometry', value: null }, { what: 'inside_air_faces', value: null }], zhWords), '假设: 支架几何; 内部空气端面');
});

test('every known assumption name and inside-air omission have locale words', () => {
  for (const locale of [en, zh]) {
    for (const name of ['sheet_resistivity', 'inside_air_film', 'inside_air_faces', 'holder_geometry', 'seat_resistance']) {
      assert.equal(typeof locale.assumed[name], 'string');
      assert.ok(locale.assumed[name].length);
      assert.equal(typeof locale.assumedReasons[name], 'string');
      assert.ok(locale.assumedReasons[name].length);
    }
    assert.ok(locale.missing.inside_air);
  }
  assert.equal(missingText('inside_air', words), 'heat path through the air inside the motor');
});

test('cards of the library that have other values now are named with what changed, in both languages', () => {
  const cards = [{ part: 'bearing', card: 'B1', what: ['friction', 'size'] }, { part: 'lubricant', card: 'G1', what: ['gone'] }];
  const zhWords = instance.getFixedT('zh', 'field3d');
  instance.addResourceBundle('zh', 'field3d', { points: zh }, true, true);
  assert.equal(cardsText(cards, words), `Card values have changed since the calculation: bearing B1 (${en.card.what.friction}, ${en.card.what.size}); grease G1 (${en.card.what.gone})`);
  assert.ok(cardsText(cards, zhWords).includes(`轴承 B1（${zh.card.what.friction}`));
  assert.equal(cardsText([], words), '');
  assert.equal(cardsText(null, words), '');
  assert.ok(cardsText([{ part: 'something', card: 'X', what: ['new_group'] }], words).endsWith('something X (new_group)'));
});

test('every group of a card has a word', () => {
  for (const group of ['curve', 'losses', 'conductivity', 'heat', 'remanence', 'temperature', 'size', 'friction', 'viscosity', 'gone']) assert.ok(en.card.what[group] && zh.card.what[group], group);
});
