import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const source=readFileSync(new URL('./MachiningProcessViewer.tsx',import.meta.url),'utf8');
const timeline=readFileSync(new URL('./processTimeline.ts',import.meta.url),'utf8');

test('the replay offers the usual multiples of its normal speed',()=>{
  const list=timeline.match(/PLAYBACK_SPEEDS[^=]*=\[([^\]]+)\]/);
  assert.deepEqual(list[1].split(',').map(Number),[0.5,1,2,4,8,16]);
});

test('a change of speed changes only the pace, never the position',()=>{
  assert.match(source,/processTimeline\(data\.operations\),\[data\.operations\]/);
  assert.match(source,/v\+dt\*speed\/timeline\.total/);
  assert.match(source,/\[playing,speed,timeline\.total\]/);
});
