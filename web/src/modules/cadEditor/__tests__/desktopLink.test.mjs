import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { desktopAddress, desktopTarget, desktopTip, offersDesktop } from '../desktopLink.ts';

const ID = 'prj-0123456789abcdef', WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)';

test('the address names one project model and nothing else', () => {
  assert.equal(desktopAddress(ID), `aerostator-solidcraft:${ID}`);
  for (const bad of ['', 'ciano14-40', `${ID} & calc`, `${ID}"`, '../x', 'PRJ-0123456789ABCDEF']) assert.equal(desktopAddress(bad), null);
});

test('offered to editors on Windows, for an assembly as well', () => {
  const yes = { canEdit: true, modelId: ID, userAgent: WINDOWS };
  assert.equal(offersDesktop(yes), true);
  for (const no of [{ canEdit: false }, { modelId: undefined }, { modelId: 'x' }, { userAgent: 'Mozilla/5.0 (iPhone)' }]) {
    assert.equal(offersDesktop({ ...yes, ...no }), false);
  }
  assert.equal(desktopTip(0), 'cad.desktopTip');
  assert.equal(desktopTip(3), 'cad.desktopTipParts');
});

test('in the frame of the chat the link opens a window of its own: its frame-src stops a program in the frame and in the top window', () => {
  const page = readFileSync(new URL('../../../components/model3d/ProjectCadModels.tsx', import.meta.url), 'utf8');
  const at = page.indexOf('data-testid="cad-desktop"');
  assert.ok(at > 0);
  assert.match(page.slice(at - 500, at), /target=\{desktopTarget\(isFramed\(\)\)\}/);
  assert.equal(desktopTarget(true), '_blank');
  assert.equal(desktopTarget(false), '_top');
});
