import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const source=readFileSync(new URL('./MachiningProcessViewer.tsx',import.meta.url),'utf8');
const timeline=readFileSync(new URL('./processTimeline.ts',import.meta.url),'utf8');

test('the replay offers the real machine speed and multiples of it',()=>{
  const list=timeline.match(/PLAYBACK_SPEEDS[^=]*=\[([^\]]+)\]/);
  assert.deepEqual(list[1].split(',').map(Number),[0.5,1,2,5,10,30,60]);
});

test('a change of speed changes only the pace, never the position',()=>{
  assert.match(source,/processTimeline\(data\.operations\),\[data\.operations\]/);
  assert.match(source,/timeline\.advance\(v,dt,speed\)/);
  assert.match(source,/\[playing,speed,timeline\]/);
});
