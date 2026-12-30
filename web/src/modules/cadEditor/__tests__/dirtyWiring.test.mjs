import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const sources = {
  editor: new URL('../SolidCraftEditor.tsx', import.meta.url),
  host: new URL('../persistentEditorHost.tsx', import.meta.url),
  admin: new URL('../CadEditorPage.tsx', import.meta.url),
  project: new URL('../../../components/model3d/ProjectCadModels.tsx', import.meta.url),
};
const file = (name) => readFileSync(sources[name], 'utf8');

test('lease proxy and both discard paths verify content before replacement', () => {
  assert.match(file('host'), /verifyChanges: \(\) => checked\(\(editor\) => editor\.verifyChanges\(\)\)/);
  assert.match(file('editor'), /verifyChanges\(\): Promise<boolean>/);
  assert.match(file('project'), /const verified = editor\.current \? await editor\.current\.verifyChanges\(\) : dirty/);
  assert.match(file('admin'), /const changed = editor\.current \? await editor\.current\.verifyChanges\(\) : dirty/);
  const editor = file('editor');
  assert.match(editor, /tracker\.current = trackersByFrame\.current\.get\(key\) \?\? createDesignTracker\(\)/);
  assert.match(editor, /if \(warmOpening\.current\) \{[\s\S]*?openingTracker\.observe\(openingRevision\)/);
  assert.match(editor, /if \(generation\.current !== still \|\| openingTracker !== tracker\.current\) return;/);
  assert.match(editor, /if \(still !== generation\.current \|\| result === null\) return true;/);
});
