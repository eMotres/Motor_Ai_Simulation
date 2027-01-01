import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';

const require = createRequire(import.meta.url);
const previous = require.extensions['.ts'];
require.extensions['.ts'] = (module, filename) => module._compile(
  ts.transpileModule(readFileSync(filename, 'utf8'), {
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022},
  }).outputText, filename);
const {strategyLabel, strategyCandidatesTooltip} = require('./processStrategies.ts');
const {machiningText} = require('../machiningText.ts');
if (previous) require.extensions['.ts'] = previous; else delete require.extensions['.ts'];

const en = JSON.parse(readFileSync(new URL('../../../locales/en/development.json', import.meta.url), 'utf8')).machining;
const zh = JSON.parse(readFileSync(new URL('../../../locales/zh-CN/development.json', import.meta.url), 'utf8')).machining;
const names = ['Linear clearing', 'Circular', 'Spiral', 'Helical bore', 'Contour', 'Slot'];
const interpolate = (message, vars) => message.replace(/\{(\w+)\}/g, (_, key) => String(vars?.[key] ?? ''));
function translator(language) {
  const catalog = language === 'zh-CN' ? zh : en;
  const fallback = (fullKey, vars) => {
    const key = fullKey.replace(/^machining\./, '');
    assert.equal(typeof catalog[key], 'string', `${language} missing ${key}`);
    return interpolate(catalog[key], vars);
  };
  return (key, vars) => machiningText(language, key.replace(/^machining\./, ''), vars, fallback);
}

for (const language of ['en', 'zh-CN', 'sl', 'ru']) {
  test(`strategy names and candidate results resolve in ${language}`, () => {
    const t = translator(language);
    for (const name of names) {
      const label = strategyLabel(name, t);
      assert.ok(label && !label.startsWith('machining.'), `${language}: ${name}`);
      if (language !== 'en') assert.notEqual(label, name, `${language}: ${name} remained English`);
    }
    assert.equal(strategyLabel('Linear clearing', t, 'X'), `${t('machining.strategy_linear_clearing')} (X)`);
    const unknown = strategyLabel('secret-internal-name', t);
    assert.equal(unknown, t('machining.strategyUnknown'));
    assert.ok(!unknown.includes('secret-internal-name'));
    const tooltip = strategyCandidatesTooltip([
      {strategy:'Circular', minutes:1.25},
      {strategy:'Spiral', minutes:2.5, accepted:false, reason:'secret-backend-reason'},
      {strategy:'Contour', minutes:null, accepted:false, reason:'not-measured'},
      {strategy:'Linear clearing', axis:'Y', minutes:3.25},
    ], t);
    assert.ok(tooltip.includes('1.25'));
    assert.ok(tooltip.includes('2.50'));
    assert.ok(tooltip.includes(`${t('machining.strategy_linear_clearing')} (Y)`));
    assert.ok(tooltip.includes(t('machining.strategyRejectedDefault')));
    assert.ok(tooltip.includes(t('machining.strategyRejectedNoTime', {strategy:t('machining.strategy_contour'), reason:t('machining.strategyRejectedDefault')})));
    assert.ok(!tooltip.includes('secret-backend-reason'));
    assert.ok(!tooltip.includes('machining.strategy'));
  });
}

test('route strategy column and subtotal cells align with the thirteen headers', () => {
  const table = readFileSync(new URL('../components/MachineRouteTable.tsx', import.meta.url), 'utf8');
  const headings = table.match(/const headings=\[([^\]]+)\]/)?.[1].match(/'[^']+'/g) ?? [];
  const span = Number(table.match(/<TableCell colSpan=\{(\d+)\}/)?.[1]);
  assert.equal(headings.length, 13);
  assert.equal(headings[2], "'strategy'");
  assert.equal(span + 3, headings.length);
  assert.match(table, /strategyCandidatesTooltip\(op\.strategy_candidates, t\)/);
});
