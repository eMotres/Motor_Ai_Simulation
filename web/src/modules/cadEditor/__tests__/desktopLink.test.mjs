import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { desktopAddress, offersDesktop } from '../desktopLink.ts';

const ID = 'prj-0123456789abcdef', WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)';

test('the address names one project model and nothing else', () => {
  assert.equal(desktopAddress(ID), `aerostator-solidcraft:${ID}`);
  for (const bad of ['', 'ciano14-40', `${ID} & calc`, `${ID}"`, '../x', 'PRJ-0123456789ABCDEF']) assert.equal(desktopAddress(bad), null);
});

test('offered to editors on Windows, for a model that is one file', () => {
  const yes = { canEdit: true, modelId: ID, parts: 0, whole: false, userAgent: WINDOWS };
  assert.equal(offersDesktop(yes), true);
  for (const no of [{ canEdit: false }, { modelId: undefined }, { modelId: 'x' }, { parts: 3 }, { whole: true }, { userAgent: 'Mozilla/5.0 (iPhone)' }]) {
    assert.equal(offersDesktop({ ...yes, ...no }), false);
  }
});

test('the link leaves through the top window: the frame of the chat may show only this site', () => {
  const page = readFileSync(new URL('../../../components/model3d/ProjectCadModels.tsx', import.meta.url), 'utf8');
  const at = page.indexOf('data-testid="cad-desktop"');
  assert.ok(at > 0);
  assert.match(page.slice(at - 500, at), /target="_top"/);
});
