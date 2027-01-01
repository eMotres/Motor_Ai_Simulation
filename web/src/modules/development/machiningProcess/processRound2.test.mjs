import test from 'node:test';
import assert from 'node:assert/strict';
import { deflateSync } from 'node:zlib';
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
const replay = require('./processReplay.ts');
const { machiningText } = require('../machiningText.ts');
if (previous) require.extensions['.ts'] = previous;
else delete require.extensions['.ts'];

test('uint16 raw and deflated global time fields decode little-endian with retained sentinel', async () => {
  const field = Buffer.from([1,0, 0x34,0x12, 0xff,0xff]);
  assert.deepEqual([...await replay.decodeRemovalPayload(field.toString('base64'),3,'uint16le')],[1,0x1234,65535]);
  assert.deepEqual([...await replay.decodeRemovalPayload(deflateSync(field).toString('base64'),3,'zlib+uint16le')],[1,0x1234,65535]);
});

test('greedy time-field mesher emits surface rectangles, not one cube per voxel', () => {
  const field = new Uint32Array([65535,65535,1,1]);
  const surface = replay.buildRemovalSurface(field,[2,2,1],1,[0,0,0],0,65535,1);
  assert.equal(surface.positions.length / 18,6);
  const after = replay.buildRemovalSurface(field,[2,2,1],1,[0,0,0],1,65535,1);
  const area=(positions)=>{let result=0;for(let i=0;i<positions.length;i+=18)for(const offset of [0,9]){const a=[positions[i+offset+3]-positions[i+offset],positions[i+offset+4]-positions[i+offset+1],positions[i+offset+5]-positions[i+offset+2]],b=[positions[i+offset+6]-positions[i+offset],positions[i+offset+7]-positions[i+offset+1],positions[i+offset+8]-positions[i+offset+2]],cross=[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];result+=Math.hypot(...cross)/2;}return result;};
  assert.equal(area(surface.positions),16);
  assert.equal(area(after.positions),10); // two retained cells remain after sampled removal
});

test('greedy surface respects asymmetric x/y/z indexing and display bounds', () => {
  const shape=[3,2,1],field=new Uint32Array(shape[0]*shape[1]*shape[2]).fill(65535);field[5]=1;
  const surface=replay.buildRemovalSurface(field,shape,0.5,[10,-2,4],1,65535,1);
  assert.equal(surface.positions.length/18,10);
  for(let i=0;i<surface.positions.length;i+=3){
    assert.ok(surface.positions[i]>=10&&surface.positions[i]<=11.5);
    assert.ok(surface.positions[i+1]>=-2&&surface.positions[i+1]<=-1);
    assert.ok(surface.positions[i+2]>=4&&surface.positions[i+2]<=4.5);
  }
});

test('compact zero cells stay absent while legacy uint32 tick 65535 remains removable', () => {
  const compact=new Uint32Array([0,1,65535]);
  const compactSurface=replay.buildRemovalSurface(compact,[3,1,1],1,[0,0,0],0,65535,1);
  assert.equal(Math.min(...compactSurface.positions.filter((_,i)=>i%3===0)),1);
  const legacy=new Uint32Array([0xffffffff,65535,0]);
  const legacySurface=replay.buildRemovalSurface(legacy,[3,1,1],1,[0,0,0],65535,0xffffffff,0);
  assert.equal(Math.max(...legacySurface.positions.filter((_,i)=>i%3===0)),1);
});

test('round two machining labels resolve in Slovenian and Russian', () => {
  const fallback=(key)=>`MISSING:${key}`;
  for(const language of ['sl','ru'])for(const key of ['processNumericalFailure','fixtureCheck','notNc']){
    const text=machiningText(language,key,{difference:'3.2%',count:4},fallback);
    assert.ok(!text.startsWith('MISSING:'),`${language} missing ${key}`);
  }
});
