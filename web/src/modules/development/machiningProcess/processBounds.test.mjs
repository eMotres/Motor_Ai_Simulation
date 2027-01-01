import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';

const require = createRequire(import.meta.url);
const source = readFileSync(new URL('./processReplay.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
}}).outputText;
const exports = {};
new Function('exports', 'require', compiled)(exports, require);

test('viewer accepts producer grid bounds before validating payload length', async () => {
  await assert.rejects(exports.decodeRemovalPayload('', 21_600_000, 'uint16le'),
    /length does not match/);
  await assert.rejects(exports.decodeRemovalPayload('', 60_000_000, 'uint16le'),
    /Unsupported voxel field size/);
});

test('cutter follows route ticks after display path thinning', () => {
  const path=[{x:0,y:0,z:0,tick:1},{x:8,y:0,z:0,tick:9},{x:9,y:0,z:0,tick:10}];
  assert.deepEqual(exports.pointAtRouteTick(path,5,.9),{x:4,y:0,z:0});
  assert.deepEqual(exports.pointAtRouteTick(path,20,1),path[2]);
  assert.equal(exports.pointAtRouteTick([],0,0),undefined);
});

test('sampled deep-cut message resolves without damaged Unicode in all page languages', () => {
  for (const language of ['en','zh-CN']) {
    const text=JSON.parse(readFileSync(new URL(`../../../locales/${language}/development.json`,import.meta.url),'utf8')).machining.processDeepRemoval;
    assert.ok(text.includes('{volume}'));
    assert.ok(!text.includes('???'));
  }
  const source=readFileSync(new URL('../machiningText.ts',import.meta.url),'utf8');
  const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
  const languageExports={};
  new Function('exports','require',compiled)(languageExports,require);
  for(const language of ['sl','ru']){
    const text=languageExports.machiningText(language,'processDeepRemoval',{volume:'0.125'},()=> 'MISSING');
    assert.ok(text.includes('0.125'));
    assert.ok(!text.includes('???'));
    assert.notEqual(text,'MISSING');
  }
});
