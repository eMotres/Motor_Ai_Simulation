import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {smallCutterLines} from '../machiningLogic.ts';
import {toolFields} from '../machineRoutes.ts';
const read=p=>readFileSync(new URL(p,import.meta.url),'utf8');
const en=JSON.parse(read('../../../locales/en/development.json')).machining;
const zh=JSON.parse(read('../../../locales/zh-CN/development.json')).machining;
const t=(key,values={})=>en[key.replace('machining.','')].replace(/\{(\w+)\}/g,(_,name)=>values[name]);

test('small-cutter verdict names the actual place, radius and local Z',()=>{
  assert.deepEqual(smallCutterLines([{diameter_mm:2,kind:'half_round_notch',radius_mm:1,z_mm:0,count:1}],t),
    ['D2 for: 1 half-round notch, R1, Z0 mm']);
  assert.deepEqual(smallCutterLines([{diameter_mm:1,kind:'recess',z_mm:-3,count:6}],t),
    ['D1 for: 6 recesses, Z-3 mm']);
  assert.deepEqual(smallCutterLines([],t),[]);
});

test('engraving and place text have a full Chinese mirror',()=>{
  for(const key of ['engraving','engravingTool','route_engraving','smallCutterPlace','smallPlace_bore','smallPlace_half_round_notch','smallPlace_inner_corner','smallPlace_recess']){
    assert.ok(zh[key],key);
    assert.deepEqual([...en[key].matchAll(/\{(\w+)\}/g)].map(x=>x[1]).sort(),[...zh[key].matchAll(/\{(\w+)\}/g)].map(x=>x[1]).sort());
  }
});

test('parked source header, kind fields and scroll-to-form remain implemented',()=>{
  const page=read('../components/MachiningTools.tsx');
  assert.match(page,/toolField_overall_length_mm','toolSource'\]/);
  assert.equal(en.toolSource,'Source');assert.ok(zh.toolSource);
  assert.match(page,/toolFields\(draft.kind\)/);
  assert.match(page,/useEffect\(\(\) => \{ if \(draft\) formRef.current\?\.scrollIntoView/);
  assert.ok(toolFields('collet').includes('clamp_max_mm'));
  assert.ok(!toolFields('collet').includes('fz_mm'));
  assert.ok(toolFields('tap').includes('hole_type'));
  assert.ok(!toolFields('tap').includes('groove_width_mm'));
});

test('one part list retains unticked rows and unknown-material status',()=>{
  const page=read('../components/ProjectMachining.tsx');
  assert.match(page,/\(model\?\.parts \?\? \[\]\)\.map/);
  assert.match(page,/checked=\{p\.machined\}/);
  assert.match(page,/!p\.machined \? t\('machining\.notChecked'\)/);
  assert.match(page,/summary\.material_known === false/);
  assert.doesNotMatch(page,/showCandidates|candidateParts/);
});
