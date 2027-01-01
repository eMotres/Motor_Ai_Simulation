import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';

const require = createRequire(import.meta.url);
const previous = require.extensions['.ts'];
require.extensions['.ts'] = (module, filename) => {
  const source = readFileSync(filename, 'utf8');
  const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  module._compile(js, filename);
};
const { machiningText } = require('../machiningText.ts');
if (previous) require.extensions['.ts'] = previous;
else delete require.extensions['.ts'];

const keys = [
  'processTitle','showProcess','processLoading','processUnavailable','notNc','volumeMismatch','collisionDisagreement',
  'missingDimensions','volumeCheck','play','pause','previous','next','speed','progress','minutes','toolUnknown','otherStage',
  'assemblyPositionNote','truncated','volumeUnavailable','stockUnavailable','assemblyDimensions','collisionUnknown','processDetails',
  'processRouteMismatch','fixturesAssumed','neckLengthMissing','limitsSummary','operationPathUnavailable','component_collet',
  'component_nut','component_holder','component_spindle_nose','standardSource','processTargetRemoval','collisionReportLimited',
  'processLimitReached','roughMilling','finishMilling','setup','close',
];

test('all machining process UI keys resolve in all four supported page languages', () => {
  const en = JSON.parse(readFileSync(new URL('../../../locales/en/development.json', import.meta.url), 'utf8')).machining;
  const zh = JSON.parse(readFileSync(new URL('../../../locales/zh-CN/development.json', import.meta.url), 'utf8')).machining;
  const fallback = (key) => `MISSING:${key}`;
  for (const key of keys) {
    assert.equal(typeof en[key], 'string', `English missing ${key}`);
    assert.equal(typeof zh[key], 'string', `Chinese missing ${key}`);
    for (const language of ['sl', 'ru']) {
      const value = machiningText(language, key, {count:3,difference:'2.25',checker:'10',replay:'9',fields:'field',route:'route'}, fallback);
      assert.ok(!value.startsWith('MISSING:'), `${language} missing ${key}`);
    }
  }
});
