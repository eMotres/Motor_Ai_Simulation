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
if (previous) require.extensions['.ts'] = previous;
else delete require.extensions['.ts'];

test('raw and zlib removal payloads decode little-endian uint32 samples', async () => {
  const bytes = Buffer.from([1,0,0,0, 0x78,0x56,0x34,0x12, 0xff,0xff,0xff,0xff]);
  const raw = await replay.decodeRemovalPayload(bytes.toString('base64'), 3, 'uint32le');
  const zipped = await replay.decodeRemovalPayload(deflateSync(bytes).toString('base64'), 3, 'zlib+uint32le');
  assert.deepEqual([...raw], [1, 0x12345678, 0xffffffff]);
  assert.deepEqual([...zipped], [...raw]);
});

test('removal payload rejects shape mismatch and operation offsets preserve stored paths', async () => {
  await assert.rejects(() => replay.decodeRemovalPayload(Buffer.alloc(4).toString('base64'), 2, 'uint32le'), /length/);
  assert.deepEqual(replay.operationSampleOffsets([{path:[1,2]}, {path:[]}, {path:[3]}]), [0,2,2]);
});
