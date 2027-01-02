import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {deflateSync,inflateSync} from 'node:zlib';
import ts from '../../../../node_modules/typescript/lib/typescript.js';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),
  {compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const codec=require('./processPathCodec.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];
const vector=JSON.parse(readFileSync(new URL('./path_codec_vectors.json',import.meta.url),'utf8'));

test('Python zlib float64 path decodes without coordinate or timing rounding',async()=>{
  const decoded=await codec.decodeCompactPath(vector.encoded);
  assert.deepEqual(decoded.primitives,vector.primitives);
  assert.deepEqual(decoded.timing.records,vector.timing.records);
  assert.equal(decoded.timing.total_minutes,vector.timing.total_minutes);
  assert.deepEqual(decoded.frame,vector.frame);
});

test('declared count and decompressed byte length are bounded',async()=>{
  await assert.rejects(codec.decodeCompactPath({...vector.encoded,count:100_001}),/header/);
  await assert.rejects(codec.decodeCompactPath({...vector.encoded,count:vector.encoded.count+1}),/length/);
  await assert.rejects(codec.decodeCompactPath({...vector.encoded,data_base64:'?'}),/base64/);
  await assert.rejects(codec.decodeCompactPath({...vector.encoded,data_base64:'A'.repeat(4_100_000)}),/header/);
});

test('valid noncanonical zlib level preserves the same path',async()=>{
  const raw=inflateSync(Buffer.from(vector.encoded.data_base64,'base64'));
  const alternative={...vector.encoded,data_base64:deflateSync(raw,{level:1}).toString('base64')};
  assert.notEqual(alternative.data_base64,vector.encoded.data_base64);
  const decoded=await codec.decodeCompactPath(alternative);
  assert.deepEqual(decoded.primitives,vector.primitives);
});

test('nonfinite binary values and invalid interval fail closed',async()=>{
  const raw=inflateSync(Buffer.from(vector.encoded.data_base64,'base64'));
  raw.writeDoubleLE(Number.NaN,8);
  await assert.rejects(codec.decodeCompactPath({...vector.encoded,data_base64:deflateSync(raw).toString('base64')}),/Nonfinite/);
  const later=inflateSync(Buffer.from(vector.encoded.data_base64,'base64'));
  later.writeDoubleLE(1000,136+8+14*8);
  await assert.rejects(codec.decodeCompactPath({...vector.encoded,data_base64:deflateSync(later).toString('base64')}),/timing/);
});

