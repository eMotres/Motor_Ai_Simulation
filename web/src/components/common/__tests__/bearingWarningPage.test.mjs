import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (part) => readFileSync(new URL(part, import.meta.url), 'utf8');
const alert = src('../BearingWarningAlert.tsx');
const thermal = src('../../thermal/ThermalPanel.tsx');
const summary = src('../../simulation/SummaryTable.tsx');
const run3d = src('../../static3d/Run3DPage.tsx');
const facts = src('../../static3d/Run3DTables.tsx');
const locales = ['en', 'zh-CN'].map((lang) => JSON.parse(src(`../../../locales/${lang}/common.json`)).bearingWarning);

test('warning code drives the visible text and tooltip in both languages', () => {
  assert.match(alert, /useTranslation\('common'\)/);
  assert.match(alert, /bearingWarning\.\$\{warning\.code\}/);
  assert.doesNotMatch(alert, /warning\.message/);
  for (const locale of locales) {
    for (const key of ['bearing_card_missing', 'bearing_loss_unresolved', 'cards', 'detail', 'detailPathOff', 'mechanicalLoss', 'noneNamed', 'noneNamedTip']) {
      assert.equal(typeof locale[key], 'string', key);
      assert.ok(locale[key].length, key);
    }
    assert.match(locale.bearing_card_missing, /saved|保存/);
  }
  assert.match(alert, /overflowWrap: 'anywhere'/);
  assert.match(alert, /'& \.MuiAlert-message': \{ minWidth: 0, overflowWrap: 'anywhere' \}/);
});

test('every result page mounts the loud warning before folded details', () => {
  assert.equal((thermal.match(/<BearingWarningAlert/g) ?? []).length, 2);
  assert.match(thermal, /\{err && <Alert[^\n]+\n\s*<BearingWarningAlert/);
  assert.match(summary, /<BearingWarningAlert[^\n]+\n\s*\{coupledRows\}/);
  assert.match(summary, /\[\(s as unknown as \{ warnings\?: unknown \}\)\.warnings, \(s as unknown as \{ coupling\?: \{ warnings\?: unknown \} \}\)\.coupling\?\.warnings\]\.flat\(\)/);
  assert.match(run3d, /<BearingWarningAlert warnings=\{\(doc/);
  assert.match(facts, /filter\(\(w\): w is string => typeof w === 'string'\)/);
});

test('unassigned-bearing label sits with the thermal loss tiles', () => {
  assert.match(thermal, /bearings_status === 'none_named'/);
  assert.match(thermal, /<Tile label=\{txc\('bearingWarning.mechanicalLoss'\)\} value=\{fmt\([^\n]+P_mech_total_W, 1\)\} unit="W" inlineLabel=\{txc\('bearingWarning.noneNamed'\)\} tooltip=\{txc\('bearingWarning.noneNamedTip'\)\}/);
  assert.match(thermal, /\{inlineLabel && <Typography component="span"/);
  assert.ok(thermal.indexOf("inlineLabel={txc('bearingWarning.noneNamed')}") < thermal.indexOf("<Tile label={tx('totalLoss')}"));
});
