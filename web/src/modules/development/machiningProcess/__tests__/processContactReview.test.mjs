import assert from 'node:assert/strict';
import {test} from 'node:test';
import {classifyProcessContact, correctAssumedViseSetups, reviewProcessContacts} from '../processContactReview.ts';

test('a contact witness at a target bound does not prove a boundary artefact', () => {
  const c = classifyProcessContact({category:'part', component:'shank', point_mm:[0,0,0], color:'red'}, .2, 0);
  assert.equal(c.classification, 'shank_clearance_unresolved');
  assert.equal(c.displayColor, 'amber');
});

test('only independently verified penetration beyond resolution is red', () => {
  const c = {category:'part', component:'shank', physical_contact_confirmed:true};
  assert.equal(classifyProcessContact({...c, verified_penetration_mm:.1}, .2).displayColor, 'amber');
  assert.equal(classifyProcessContact({...c, verified_penetration_mm:.3}, .2).displayColor, 'red');
  assert.equal(classifyProcessContact({...c, verified_penetration_mm:Infinity}, .2).displayColor, 'amber');
  assert.equal(classifyProcessContact({...c, verified_penetration_mm:NaN}, .2).displayColor, 'amber');
});

test('target surface voxels and assumed fixtures remain visible in review', () => {
  const rows = reviewProcessContacts({resolution_mm:.2,
    calculation:{volume_check:{target_cells_removed_beyond_one_cell:0}},
    collisions:[{category:'part',component:'cutter',sampled_target_cells:3,point_mm:[1,2,3]},
      {category:'clamp',component:'cutter',assumed:true}]});
  assert.deepEqual(rows.map(x=>x.classification), ['target_surface_grid','assumed_fixture']);
  assert.deepEqual(rows[0].original.point_mm, [1,2,3]);
});

test('assumed vise jaws move outside stock in a rotated setup frame', () => {
  const frame = [[0,1,0],[-1,0,0],[0,0,1]];
  const jaw = (x) => ({assumed:true,kind:'box',shape_assumption:'vice',
    frame,center_world_mm:[x,0,0],size_mm:[10,4,8]});
  const original = {frame,stock_bbox_mm:[[-10,-5,-3],[10,5,3]],fixtures:[jaw(-8),jaw(8)]};
  const [corrected] = correctAssumedViseSetups([original]);
  assert.deepEqual(original.fixtures.map(f=>f.center_world_mm[0]), [-8,8]);
  assert.deepEqual(corrected.fixtures.map(f=>f.center_world_mm[0]), [-12,12]);
  assert.deepEqual(corrected.fixtures.map(f=>f.center_world_mm.slice(1)), [[0,0],[0,0]]);
});

test('fixture local Y half-width controls outside placement when setup Y is world Z', () => {
  const frame = [[1,0,0],[0,0,1],[0,-1,0]];
  const jaw = (z) => ({assumed:true,kind:'box',shape_assumption:'soft_jaws',frame,
    center_world_mm:[0,0,z],size_mm:[12,4,8]});
  const [corrected] = correctAssumedViseSetups([{frame,
    stock_bbox_mm:[[-10,-5,-3],[10,5,3]],fixtures:[jaw(-2),jaw(2)]}]);
  const zs = corrected.fixtures.map(f=>f.center_world_mm[2]);
  assert.deepEqual(zs, [-5,5]);
  assert.equal(zs[0]+4/2, -3);
  assert.equal(zs[1]-4/2, 3);
});

test('unverified fixture types are not repositioned', () => {
  const setup={frame:[[1,0,0],[0,1,0],[0,0,1]],stock_bbox_mm:[[-2,-2,-2],[2,2,2]],
    fixtures:[{assumed:true,kind:'box',shape_assumption:'chuck',center_world_mm:[0,-1,0],size_mm:[1,1,1]},
      {assumed:true,kind:'box',shape_assumption:'chuck',center_world_mm:[0,1,0],size_mm:[1,1,1]}]};
  assert.equal(correctAssumedViseSetups([setup])[0], setup);
});
