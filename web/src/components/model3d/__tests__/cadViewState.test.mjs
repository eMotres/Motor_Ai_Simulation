import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { IntlMessageFormat } from 'intl-messageformat';
import { assemblyPartLabel, chooseCadView, copyOfferState, failedCadFallback, guardedCadStore, hasTypedCadChanges, isCadAccessRevoked, linkedCadModel, openingCadModel, designToShow, latestVersionAction, mayStoreCad, prepareCadNavigation, shownParameters, versionMark, editBlock, editVersionToOpen, nextEditVersion, openWithoutCopy } from '../cadViewState.ts';
import { wholeSectionCommand } from '../../../modules/cadEditor/editorLifecycle.ts';

test('the page store callback cannot save whole bytes through turn or frame changes', async () => {
  let state = { whole: true, origin: 'whole', right: 'editing', canSave: true };
  const saved = [];
  const store = guardedCadStore(() => state, async (text) => { saved.push(text); return text; }, () => 'Read only');
  for (const next of [
    state,
    { ...state, right: 'lost' },
    { ...state, right: 'editing' },
    { ...state, canSave: true }, // a changed event from the frame
    { ...state, whole: false }, // Edit was pressed; own load has not finished
    { ...state, whole: false, origin: 'unknown' }, // a failed or late own load
  ]) {
    state = next;
    await assert.rejects(() => store('whole bytes'));
  }
  assert.deepEqual(saved, []);
  state = { whole: false, origin: 'own', right: 'editing', canSave: true };
  assert.equal(await store('own bytes'), 'own bytes');
  assert.deepEqual(saved, ['own bytes']);
  assert.equal(mayStoreCad({ whole: true, origin: 'own', right: 'editing', canSave: true }), false);
  assert.equal(mayStoreCad({ whole: false, origin: undefined, right: 'editing', canSave: true }), false);
});

test('section command toggles only the allowed inspect.section payload', () => {
  assert.deepEqual(wholeSectionCommand(false), { plane: 'XZ', offset: 0, flip: true, hatch: true });
  assert.deepEqual(wholeSectionCommand(true), { clear: true });
  assert.equal(Object.keys(wholeSectionCommand(false)).includes('save'), false);
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /await editor\.current\?\.section\(\)/);
  assert.doesNotMatch(page, /editorRef\.current/);
  const editor = readFileSync(new URL('../../../modules/cadEditor/SolidCraftEditor.tsx', import.meta.url), 'utf8');
  assert.match(editor, /execute\('inspect\.section', wholeSectionCommand\(sectionActive\.current\)\)/);
  assert.match(editor, /phaseRef\.current !== 'ready'.*!loadedWhole\.current.*page\.current\.canEdit.*!page\.current\.look/);
});

test('administrator visibility menu uses the server field and inverted customer check', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /list\.can_publish && <>/);
  assert.match(page, /<Menu anchorEl=\{menuAnchor\}/);
  assert.match(page, /cadApi\.visibility\(projectId, model\.id, !model\.for_work\)/);
  assert.match(page, /!model\.for_work \? '✓' : ''/);
});

test('CAD view selection keeps the newest build state and previous ready view distinct', () => {
  const result = chooseCadView([
    { version: 9, files: { state: 'building', message: 'queued' } },
    { version: 8, files: { state: 'done', message: '', view_sha256: 'ready' } },
  ]);
  assert.equal(result.newest.version, 9);
  assert.equal(result.newest.files.state, 'building');
  assert.equal(result.ready.version, 8);
  assert.equal(result.ready.files.view_sha256, 'ready');
  assert.equal(chooseCadView([{ version: 10, files: { state: 'building', message: '' } }]).ready, null);
  assert.equal(chooseCadView([{ version: 11, files: { state: 'done', message: '', view_sha256: 'new' } }]).ready.version, 11);
  assert.equal(chooseCadView([{ version: 12, files: { state: 'done', empty: true, message: 'no own bodies' } }]).ready.version, 12);
  assert.equal(failedCadFallback(true, { version: 4, state: 'failed' }, { version: 2, state: 'done' }), true);
  assert.equal(failedCadFallback(false, { version: 4, state: 'failed' }, { version: 2, state: 'done' }), false, 'SolidCraft is showing the design');
  assert.equal(failedCadFallback(true, { version: 4, state: 'building' }, { version: 2, state: 'done' }), false);
  assert.equal(failedCadFallback(true, { version: 4, state: 'failed' }, { version: 4, state: 'done' }), false);
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /failedCadFallback\(web && basedOn === 0, newestBuild, view\).*data-testid="cad-stale-build"/s);
  assert.match(page, /newestBuild!\.message && <HelpTip title=\{newestBuild!\.message\}/);
});

test('access revocation is distinct from a transient network failure', () => {
  for (const status of [401, 403, 404]) assert.equal(isCadAccessRevoked({ status }), true);
  assert.equal(isCadAccessRevoked({ status: 500 }), false);
  assert.equal(isCadAccessRevoked(new TypeError('offline')), false);
});

test('assembly navigation uses the access-filtered part title without exposing identifiers', () => {
  assert.equal(assemblyPartLabel({ title: 'Motor', project_title: 'Other project' }), 'Motor');
  assert.equal(assemblyPartLabel({ title: ' ', project_title: 'Gearbox' }), 'Gearbox');
  assert.equal(assemblyPartLabel({ title: '', project_title: '' }), 'Part');
});

test('part navigation resolves access before leaving, then uses the part project and newest model', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /prepareCadNavigation\(/);
  assert.match(page, /projectId=\{target\?\.projectId \?\? projectId\}/);
  assert.match(page, /initialModelId=\{target\?\.modelId \?\? rootId\}/);
  assert.match(page, /pinnedByAssembly=\{target\?\.pin\}/);
  assert.match(page, /String\(pinnedByAssembly\)\.padStart\(4, '0'\)/);
});

test('navigation keeps the old right and design on denial, failed load, or cancelled discard', async () => {
  const events = [];
  const load = async () => { events.push('load'); return { models: [{ id: 'motor' }] }; };
  const visible = (list) => list.models.some((model) => model.id === 'motor');
  const leave = async () => { events.push('leave'); return true; };
  assert.deepEqual(await prepareCadNavigation(load, visible, leave), { models: [{ id: 'motor' }] });
  assert.deepEqual(events, ['load', 'leave']);
  events.length = 0;
  assert.equal(await prepareCadNavigation(load, () => false, leave), null);
  assert.deepEqual(events, ['load']);
  events.length = 0;
  assert.equal(await prepareCadNavigation(load, visible, async () => { events.push('cancel'); return false; }), null);
  assert.deepEqual(events, ['load', 'cancel']);
  events.length = 0;
  await assert.rejects(() => prepareCadNavigation(async () => { events.push('load'); throw new Error('offline'); }, visible, leave));
  assert.deepEqual(events, ['load']);
  events.length = 0;
  let activeSource = 'assembly';
  const sourceAtStart = activeSource;
  assert.equal(await prepareCadNavigation(async () => {
    events.push('load'); activeSource = 'another model'; return { models: [{ id: 'motor' }] };
  }, visible, async () => {
    if (activeSource !== sourceAtStart) return false;
    return leave();
  }), null);
  assert.deepEqual(events, ['load'], 'a stale switch never releases the newly selected model');
});

test('typed parameter input counts as unsaved before the SDK revision changes', () => {
  const rows = [{ name: 'length', value: 10 }];
  assert.equal(hasTypedCadChanges({}, rows), false);
  assert.equal(hasTypedCadChanges({ length: '10' }, rows), false);
  assert.equal(hasTypedCadChanges({ length: '11' }, rows), true);
  assert.equal(hasTypedCadChanges({ length: '' }, rows), true);
});

const seen = (o) => designToShow({ mayDesign: true, whole: false, right: 'none', rightVersion: 0, pinnedVersion: null, newest: 3, basedOn: 0, unsaved: false, ...o });

test('who may edit gets the design in the editor at once, without a turn; the others keep the web view', () => {
  assert.equal(seen({}), 3);
  assert.equal(seen({ right: 'waiting' }), 3);
  assert.equal(seen({ mayDesign: false }), null);
});

test('a version is opened once and a newer poll never replaces it', () => {
  assert.equal(seen({ basedOn: 3 }), null);
  assert.equal(seen({ basedOn: 3, newest: 4 }), null);
  assert.equal(seen({ basedOn: 3, newest: 4, unsaved: true }), null);
  assert.equal(seen({ basedOn: 4 }), null, 'the own save stands there before the list knows it');
  assert.equal(seen({ basedOn: 3, right: 'editing', rightVersion: 5 }), null);
});

test('latest action stays singular and names the newest version', () => {
  assert.equal(latestVersionAction({ shown: 23, newest: 24, copy: 'building' }), 'preparing');
  assert.equal(latestVersionAction({ shown: 23, newest: 24, copy: null }), 'preparing');
  assert.equal(latestVersionAction({ shown: 23, newest: 24, copy: 'done' }), 'ready');
  assert.equal(latestVersionAction({ shown: 23, newest: 25, copy: 'done' }), 'ready');
  assert.equal(latestVersionAction({ shown: 24, newest: 24, copy: 'done' }), 'none');
  assert.equal(latestVersionAction({ shown: 24, newest: 24, copy: 'building', sameVersionWhole: true }), 'preparing');
  assert.equal(latestVersionAction({ shown: 24, newest: 24, copy: 'done', sameVersionWhole: true }), 'ready');
  assert.equal(latestVersionAction({ shown: 23, newest: 24, copy: 'failed' }), 'ready');
});

test('copy failure and timeout make only the explicit offer ready', () => {
  assert.equal(copyOfferState({ ready: false, code: 'packed_building', shown: 22, seconds: 10 }), 'preparing');
  assert.equal(copyOfferState({ ready: true, code: '', shown: 22, seconds: 10 }), 'ready');
  assert.equal(copyOfferState({ ready: false, code: 'packed_failed', shown: 22, seconds: 0 }), 'ready');
  assert.equal(copyOfferState({ ready: false, code: 'whole_failed', shown: 22, seconds: 0 }), 'ready');
  assert.equal(copyOfferState({ ready: false, code: 'whole_building', shown: 22, seconds: 300 }), 'ready');
});

test('Edit targets newest own version, including a newer one discovered during opening', () => {
  assert.equal(editVersionToOpen({ shown: 22, newest: 24, whole: true, history: false }), 24);
  assert.equal(editVersionToOpen({ shown: 22, newest: 24, whole: false, history: true }), 24);
  assert.equal(editVersionToOpen({ shown: 22, newest: 24, whole: false, history: false }), 24);
  assert.equal(editVersionToOpen({ shown: 24, newest: 24, whole: false, history: false }), null);
  assert.equal(editVersionToOpen({ shown: 24, newest: 25, whole: false, history: false }), 25);
  assert.equal(nextEditVersion(24, 25, false), 25);
  assert.equal(nextEditVersion(24, 25, true), null, 'the take response alone handles its newer version');
});

test('newest button interpolates version through the ICU formatter in both languages', () => {
  for (const language of ['en', 'zh-CN']) {
    const cad = JSON.parse(readFileSync(new URL(`../../../locales/${language}/model3d.json`, import.meta.url), 'utf8')).cad;
    for (const key of ['latestPreparing', 'latestReady']) {
      const actual = new IntlMessageFormat(cad[key], language).format({ version: 24 });
      assert.match(actual, /24/);
      assert.doesNotMatch(actual, /\{version\}/);
    }
  }
});

test('v22 remains open through v23 and v24 preparation and own save adopts its picture', () => {
  const opened = { basedOn: 22, newest: 22 };
  assert.equal(seen(opened), null);
  assert.equal(seen({ ...opened, newest: 23 }), null);
  assert.equal(latestVersionAction({ shown: 22, newest: 23, copy: 'building' }), 'preparing');
  assert.equal(seen({ ...opened, newest: 24 }), null);
  assert.equal(latestVersionAction({ shown: 22, newest: 24, copy: 'done' }), 'ready');
  assert.equal(seen({ basedOn: 25, newest: 25, right: 'editing' }), null);
  assert.equal(seen({ basedOn: 25, newest: 24, right: 'editing' }), null);
});

test('whole preparation and own save cannot issue an unsolicited editor wish', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  const offer = page.slice(page.indexOf('const offerKey ='), page.indexOf('const web ='));
  const store = page.slice(page.indexOf('const store = guardedCadStore'), page.indexOf('const change ='));
  assert.match(offer, /cadApi\.whole\(projectId, picked, newest\)/);
  assert.doesNotMatch(offer, /setWish\(|openVersion\(/);
  assert.match(store, /setBasedOn\(got\.number\)/);
  assert.doesNotMatch(store, /setWish\(|openVersion\(/);
  assert.doesNotMatch(page, /whole && basedOn > 0 && originRef\.current !== 'whole'/);
});

test('history opens once on explicit selection and never loops after a fallback', () => {
  assert.equal(seen({ basedOn: 0, pinnedVersion: 1 }), 1);
  assert.equal(seen({ basedOn: 3, pinnedVersion: 1 }), null);
  assert.equal(seen({ basedOn: 1, pinnedVersion: 1 }), null);
  assert.equal(seen({ basedOn: 1 }), null);
});

test('an assembly of other models opens in the editor too, and is seen whole on request', () => {
  assert.equal(seen({ whole: true }), 3);
  assert.equal(seen({ whole: true, basedOn: 3 }), null);
  assert.equal(seen({ whole: true, basedOn: 3, newest: 4 }), null);
  assert.equal(seen({ whole: true, basedOn: 3, unsaved: true }), null);
});

test('there is one picture of the model on the page: the web view only where the editor is not', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /if \(pinsKnown\) wholeMode\.current\.whole = !!pinned;/);
  assert.match(page, /const whole = mayDesign && wholeOf !==/);
  assert.match(page, /const web = !mayDesign;/);
  assert.match(page, /version=\{assemblyVersion\} view=\{web\}/);
  assert.match(page, /if \(!mine \|\| pinnedRef\.current !== null \|\| currentVersions\.current\.basedOn !== currentVersions\.current\.newest\) return;[\s\S]*mine\.take\(\)/);
  assert.doesNotMatch(page, /mine\.now\.state !== 'none' && mine\.now\.state !== 'lost'/);
  assert.match(page, /onOrigin: \(next\) =>/);
  assert.match(page, /guardedCadStore\(/);
  assert.match(page, /cad-whole-preparing/);
  const list = readFileSync(new URL('../ProjectCadAssembly.tsx', import.meta.url), 'utf8');
  assert.ok(list.indexOf('if (!view) {') > 0 && list.indexOf('if (!view) {') < list.indexOf('loader.build('), 'no geometry is loaded for a picture nobody sees');
});

test('the viewer remains interactive and whole origin stays protected until own opening succeeds', () => {
  const editor = readFileSync(new URL('../../../modules/cadEditor/SolidCraftEditor.tsx', import.meta.url), 'utf8');
  assert.match(editor, /if \(next\.whole\) loadedWhole\.current = true/);
  assert.match(editor, /loadedWhole\.current = !!design\.current\?\.whole/);
  assert.match(editor, /if \(loadedWhole\.current\) throw new Error\(tr\('noRight'\)\)/);
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /look: whole \|\|/);
  assert.match(page, /usePersistentEditorSlot\(/);
  assert.match(page, /cad-project-slot/);
});

test('the CAD control row stays a single scrollable line at narrow widths', () => {
  const shell = readFileSync(new URL('../ProjectModel3D.tsx', import.meta.url), 'utf8');
  assert.match(shell, /source === 'parametric'.*overflowX: 'auto'/s);
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /flexWrap: 'nowrap', overflowX: 'auto'/);
});

test('looking and pointer movement never take the write turn; a real design change does', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  const editor = readFileSync(new URL('../../../modules/cadEditor/SolidCraftEditor.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(page, /onPointerEnter=.*mine\.take|near.*mine\.take/s);
  assert.match(page, /if \(!isDirty\) return;[\s\S]*mine\.take\(\)/);
  assert.match(page, /editingElsewhere/);
  assert.match(page, /source !== activeSelection\.current/);
  assert.match(page, /cad-discard-look/);
  assert.doesNotMatch(editor, /const mark = \(\) =>[^\n]*onChanged/);
  assert.match(editor, /key !== savedRevision\.current\) page\.current\.onChanged\?\.\(true\)/);
});

test('preparation text exists in both languages at the key used by the page', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /t\('cad\.preparing'\)/);
  for (const language of ['en', 'zh-CN']) {
    const locale = JSON.parse(readFileSync(new URL(`../../../locales/${language}/model3d.json`, import.meta.url), 'utf8'));
    assert.equal(typeof locale.cad.preparing, 'string');
    assert.ok(locale.cad.preparing.length > 0);
    assert.ok(locale.cad.wholeReadOnly.length > 0);
  }
});

test('a click in the model is no warning about unsaved changes', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /const now = outcome\(\{[^}]*dirty: dirty \|\| typedUnsaved \|\| \(state\.pending && canSave\) \}\);/);
  assert.match(page, /const ownSourceUnsaved = dirty \|\| state\.pending \|\| typedUnsaved;/);
});

test('a link names a model of the project and a version of it, once', () => {
  const models = [{ id: 'prj-618fd8ea92cc6574' }, { id: 'prj-9183c1c4967e89ef' }];
  assert.deepEqual(linkedCadModel('prj-9183c1c4967e89ef.v13', models), { id: 'prj-9183c1c4967e89ef', version: 13 });
  assert.deepEqual(linkedCadModel('prj-618fd8ea92cc6574', models), { id: 'prj-618fd8ea92cc6574', version: null });
  for (const item of [undefined, '', 'prj-0000000000000000.v2', 'prj-9183c1c4967e89ef.v0', 'prj-9183c1c4967e89ef.v12345', 'prj-9183c1c4967e89ef.13', '../prj-9183c1c4967e89ef'])
    assert.equal(linkedCadModel(item, models), null, String(item));
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /setLinked\(null\);/);
  assert.match(page, /useState<number \| null>\(initialVersion\)/);
  assert.match(page, /useRef<number \| null>\(initialVersion\)/);
});

test('the row above the editor names the open version and offers every newer version', () => {
  assert.equal(versionMark({ shown: 0, newest: 8, pinned: false, unsaved: false }), null);
  assert.deepEqual(versionMark({ shown: 8, newest: 8, pinned: false, unsaved: true }), { behind: false, offerNewest: false });
  assert.deepEqual(versionMark({ shown: 7, newest: 8, pinned: false, unsaved: false }), { behind: true, offerNewest: true });
  assert.deepEqual(versionMark({ shown: 7, newest: 8, pinned: false, unsaved: true }), { behind: true, offerNewest: true });
  assert.deepEqual(versionMark({ shown: 7, newest: 8, pinned: true, unsaved: false }), { behind: true, offerNewest: true });
  assert.deepEqual(versionMark({ shown: 8, newest: 8, pinned: true, unsaved: false }), { behind: false, offerNewest: true });
});

test('locked parameters are counted and stand under the model only when opened, after the ones that can be changed', () => {
  const all = ['tooth_width', 'bolt_d', 'air_gap', 'bearing_d'].map((name) => ({ name }));
  const locked = new Set(['tooth_width', 'air_gap', 'not_in_this_model']);
  const names = (open) => shownParameters(all, locked, open).shown.map((one) => one.name);
  assert.deepEqual(names(false), ['bolt_d', 'bearing_d']);
  assert.deepEqual(names(true), ['bolt_d', 'bearing_d', 'tooth_width', 'air_gap']);
  assert.equal(shownParameters(all, locked, false).locked, 2);
  assert.deepEqual(shownParameters(all, new Set(), false), { shown: all, locked: 0 });
});

test('editing begins on the newest version alone, and no turn is taken before', () => {
  assert.equal(editBlock({ waiting: false, shown: 23, newest: 23 }), '');
  assert.equal(editBlock({ waiting: false, shown: 0, newest: 1 }), '');
  assert.equal(editBlock({ waiting: true, shown: 21, newest: 23 }), 'preparing');
  assert.equal(editBlock({ waiting: true, shown: 23, newest: 23 }), 'preparing');       // nothing stands in the editor yet
  assert.equal(editBlock({ waiting: false, shown: 22, newest: 24 }), 'older', 'an older fallback is on screen and Edit may select newest');
  assert.equal(editBlock({ waiting: false, shown: 21, newest: 23 }), 'older');
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /setEditIntent\(\{ key: activeSelection\.current, version: editTarget, loaded: false \}\)/);
  assert.match(page, /nextEditVersion\(editIntent\.version, newest, takingEdit\.current\)/);
  assert.match(page, /waiting: waitingForPacked\?\.shown === null/);
  assert.match(page, /if \(editTarget !== null\) \{\s*if \(!\(await drop\(\)\)\) return;\s*setPreparingOpen\(null\)/);
  assert.match(page, /disabled=\{working \|\| blocked === 'preparing'\} onClick=\{\(\) => void edit\(\)\}/);
  assert.match(page, /wholeRef\.current \|\| olderShown\.current\) return;\s*setDirty/);
});

test('a copy that will not come is not waited for, and an empty page waits a minute at most', () => {
  assert.equal(openWithoutCopy({ code: 'packed_failed', shown: null, seconds: 0 }), true);
  assert.equal(openWithoutCopy({ code: 'packed_failed', shown: 21, seconds: 0 }), true);
  assert.equal(openWithoutCopy({ code: 'packed_building', shown: null, seconds: 59 }), false);
  assert.equal(openWithoutCopy({ code: 'packed_building', shown: null, seconds: 60 }), true);
  assert.equal(openWithoutCopy({ code: 'packed_building', shown: 21, seconds: 299 }), false);
  assert.equal(openWithoutCopy({ code: 'packed_building', shown: 21, seconds: 300 }), true);
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(page, /packedFailed/);
});

test('the model a link names survives a first drawing that is thrown away, and opens once', () => {
  const host = readFileSync(new URL('../ProjectModel3D.tsx', import.meta.url), 'utf8');
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(host, /takeLinkItem=\{holdLinkItem\} onLinkOpened=\{linkOpened\}/);
  assert.match(page, /useEffect\(\(\) => \{ onLinkOpened\?\.\(\); \}, \[\]\)/);
});

test('a project with a main assembly opens with it, whatever was looked at last', () => {
  const holder = { id: 'prj-1683925b59ee094c' }, arm = { id: 'prj-36c77f1558ade8c5' };
  assert.equal(openingCadModel('cobot', [holder, arm], holder.id), arm);
  assert.equal(openingCadModel('cobot', [holder], null), holder);
  assert.equal(openingCadModel('another', [holder, arm], arm.id), arm);
  assert.equal(openingCadModel('another', [holder, arm], null), holder);
  assert.equal(openingCadModel('constructor', [holder, arm], null), holder);
  assert.equal(openingCadModel('cobot', [], null), null);
  const old = { id: 'prj-508ee620dc6c2c83' }, now = { id: 'prj-6921e000a194448b' };
  assert.equal(openingCadModel('robomotor-gearbox', [old, now], null), now);
  assert.match(readFileSync(new URL('../../../modules/development/components/ProjectMachining.tsx', import.meta.url), 'utf8'), /openingCadModel\(projectId, models\.map/);
});
