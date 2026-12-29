import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { openingSource, sourceScope } from '../projectModelSource.ts';

test('a project with an uploaded model opens on Uploaded; without one on Generated; a remembered choice applies only when it can show something', () => {
  assert.equal(openingSource({ controller: false, remembered: null, liveUploads: 1 }), 'uploaded');
  assert.equal(openingSource({ controller: false, remembered: null, liveUploads: 0 }), 'generated');
  assert.equal(openingSource({ controller: false, remembered: 'generated', liveUploads: 3 }), 'generated');
  assert.equal(openingSource({ controller: false, remembered: 'uploaded', liveUploads: 0 }), 'generated');
});

test('staff open the parametric model directly when one exists', () => {
  assert.equal(openingSource({ controller: false, remembered: 'uploaded', liveUploads: 2, parametric: true, staff: true }), 'parametric');
  assert.equal(openingSource({ controller: false, remembered: 'parametric', pickedNow: 'generated', liveUploads: 2, parametric: true, staff: true }), 'parametric');
  assert.equal(openingSource({ controller: false, remembered: 'parametric', liveUploads: 0, parametric: false, staff: true }), 'generated');
  assert.equal(openingSource({ controller: true, remembered: 'generated', liveUploads: 0, parametric: false, staff: true }), 'uploaded');
  for (const remembered of [null, 'generated', 'uploaded', 'parametric']) {
    for (const pickedNow of [null, 'generated', 'uploaded', 'parametric']) {
      assert.equal(openingSource({ controller: false, remembered, pickedNow, liveUploads: 2, parametric: true, staff: true }), 'parametric');
      assert.equal(openingSource({ controller: false, remembered, pickedNow, liveUploads: 2, parametric: false, staff: true }), 'uploaded');
      assert.equal(openingSource({ controller: false, remembered, pickedNow, liveUploads: 0, parametric: false, staff: true }), 'generated');
    }
  }
});

test('archive the last upload, reopen: Generated; restore it, reopen: the remembered Uploaded again', () => {
  const remembered = 'uploaded';
  assert.equal(openingSource({ controller: false, remembered, liveUploads: 0 }), 'generated');
  assert.equal(openingSource({ controller: false, remembered, liveUploads: 1 }), 'uploaded');
});

test('a choice made now wins, so staff can open Uploaded to add the first model', () => {
  assert.equal(openingSource({ controller: false, pickedNow: 'uploaded', remembered: null, liveUploads: 0 }), 'uploaded');
  assert.equal(openingSource({ controller: false, pickedNow: 'generated', remembered: 'uploaded', liveUploads: 2 }), 'generated');
});

test('a controller project is always Uploaded; switched to a motor project it follows the motor rules', () => {
  assert.equal(openingSource({ controller: true, pickedNow: 'generated', remembered: 'generated', liveUploads: 0 }), 'uploaded');
  assert.equal(openingSource({ controller: false, remembered: null, liveUploads: 0 }), 'generated');
  assert.equal(openingSource({ controller: false, remembered: null, liveUploads: 1 }), 'uploaded');
  assert.equal(sourceScope('p-1'), 'project.model3d.source.p-1');
});

test('the parametric models open only while the server shows them', () => {
  const at = (o) => openingSource({ controller: false, remembered: null, liveUploads: 1, ...o });
  assert.equal(at({ remembered: 'parametric', parametric: true }), 'parametric');
  assert.equal(at({ remembered: 'parametric' }), 'uploaded');
  assert.equal(at({ remembered: 'parametric', liveUploads: 0 }), 'generated');
  assert.equal(at({ pickedNow: 'uploaded', remembered: 'parametric', parametric: true }), 'uploaded');
  assert.equal(at({ controller: true, pickedNow: 'parametric', parametric: true }), 'parametric');
  assert.equal(at({ controller: true, remembered: 'parametric' }), 'uploaded');
  assert.equal(at({ parametric: true }), 'parametric');
});

test('staff open the empty parametric list to add the first model', () => {
  assert.equal(openingSource({ controller: false, pickedNow: 'parametric', remembered: null, liveUploads: 0, parametric: false }), 'parametric');
  assert.equal(openingSource({ controller: false, pickedNow: 'parametric', remembered: 'uploaded', liveUploads: 2 }), 'parametric');
});

test('an available parametric model wins on a fresh visit, while a deliberate switch wins during the visit', () => {
  assert.equal(openingSource({ controller: false, remembered: 'uploaded', liveUploads: 1, parametric: true }), 'parametric');
  assert.equal(openingSource({ controller: false, pickedNow: 'uploaded', remembered: 'uploaded', liveUploads: 1, parametric: true }), 'uploaded');
});

test('staff source controls and customer management stay separate from the parametric viewer', () => {
  const page = readFileSync(new URL('../ProjectModel3D.tsx', import.meta.url), 'utf8');
  assert.match(page, /\{staff \? <Typography[^\n]*>\{t\(source/);
  assert.match(page, /\{staff && <Button[^\n]*data-testid="project-model-customer-models"/);
  assert.match(page, /<DialogContent>\{uploadedManagement\}<\/DialogContent>/);
  assert.equal((page.match(/\{uploadedManagement\}/g) ?? []).length, 1);
  assert.match(page, /<Dialog open=\{staff && customerOpen\}/);
  assert.match(page, /<ProjectCadModels key=\{projectId\}/);
  assert.match(page, /cadResolved !== projectId \|\| uploadResolved !== projectId/);
  assert.match(page, /staff && !parametric/);
});

test('assembly pinned-version notice uses the ICU placeholder in both locales', () => {
  for (const language of ['en', 'zh-CN']) {
    const locale = JSON.parse(readFileSync(new URL(`../../../locales/${language}/model3d.json`, import.meta.url), 'utf8'));
    assert.match(locale.cad.assembly.usesVersion, /v\{version\}/);
    assert.doesNotMatch(locale.cad.assembly.usesVersion, /\{\{version\}\}/);
  }
});
