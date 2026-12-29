import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const project = readFileSync(new URL('../../../components/model3d/ProjectCadModels.tsx', import.meta.url), 'utf8');
const admin = readFileSync(new URL('../CadEditorPage.tsx', import.meta.url), 'utf8');

test('both opening paths guard native source fallback and require a version-scoped Open anyway', () => {
  assert.match(project, /const source = async \(n: number\)[\s\S]*?needsPackedCopy\(sourceSize\(n\), allowLargeSource\.current === `\$\{key\}:\$\{n\}`\)/);
  assert.match(project, /allowLargeSource\.current = `\$\{waitingForPacked\.key\}:\$\{waitingForPacked\.target\}`/);
  assert.match(admin, /const source = async \(\)[\s\S]*?needsPackedCopy\(displayed\.size, allowLargeSource\.current === `\$\{id\}:\$\{displayed\.version\}`\)/);
  assert.match(admin, /allowLargeSource\.current = `\$\{preparingOpen\.id\}:\$\{preparingOpen\.target\}`/);
  assert.match(admin, /if \(!answer\.packed\) return;/);
});

test('project idle prefetch checks permission, hierarchy, and fresh-ticket helper', () => {
  assert.match(project, /relatedProjectIds\(await developmentApi\.list\(\), prefetchRoot\.projectId\)/);
  assert.match(project, /if \(!access\.can_edit\) continue;/);
  assert.match(project, /prefetchPackedTargets\(targets, \(\) => live && !document\.hidden\)/);
  assert.match(project, /requestIdleCallback\(begin/);
});
