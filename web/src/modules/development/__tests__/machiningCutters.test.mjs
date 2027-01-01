import test from 'node:test';
import assert from 'node:assert/strict';
import { sortedCutters } from '../machiningCutters.ts';
import { blankBlock } from '../machiningProcess/processScene.ts';

test('tools are listed as mills by diameter, drills, taps',()=>{
  const list=[{tool:'tap',kind:'tap',diameter_mm:3},{tool:'big',kind:'square',diameter_mm:12},{tool:'drill',kind:'drill',diameter_mm:2.5},{tool:'small',kind:'long_reach',diameter_mm:1}];
  assert.deepEqual(sortedCutters(list).map(x=>x.tool),['small','big','drill','tap']);
});

test('the outline is the block of the blank, a round bar has none',()=>{
  const field=new Uint16Array(125);
  for(let z=1;z<4;z++)for(let y=1;y<4;y++)for(let x=0;x<5;x++)field[x+5*(y+5*z)]=7;
  assert.deepEqual(blankBlock(field,[5,5,5],1),{from:[0,1,1],to:[5,4,4]});
  field[0+5*(1+5*1)]=0;
  assert.equal(blankBlock(field,[5,5,5],1),null);
});
