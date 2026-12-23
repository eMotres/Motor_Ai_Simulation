// node --test: the read-only project page for the chat's frame (/embed/project/<id>).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const read = (p) => fs.readFileSync(path.join(SRC, p), 'utf8');
const out = await build({ entryPoints: [path.join(SRC, 'lib/embedPage.ts')], bundle: true, format: 'esm', write: false });
const { embedProjectId, isEmbedPath, sessionMoved } = await import(`data:text/javascript;base64,${Buffer.from(out.outputFiles[0].text).toString('base64')}`);

test('only /embed/project/<id> is the embed page', () => {
  assert.equal(embedProjectId('/embed/project/pump-drive-2'), 'pump-drive-2');
  assert.equal(embedProjectId('/embed/project/pump-drive-2/'), 'pump-drive-2');
  for (const p of ['/embed/project/', '/embed/project/A', '/embed/project/a--b', '/embed/project/a/b', '/embed/project/..', '/projects/a', '/embed/production/a', `/embed/project/${'a'.repeat(65)}`, null]) {
    assert.equal(embedProjectId(p), null, String(p));
  }
});

test('the application never renders on an address that may be framed', () => {
  for (const p of ['/embed', '/embed/project/', '/embed/project/A', '/embed/project/a/b']) assert.equal(isEmbedPath(p), true, p);
  for (const p of ['/', '/projects/a', '/embedded']) assert.equal(isEmbedPath(p), false, p);
  const root = read('Root.tsx');
  const at = root.indexOf('if (isEmbedPath(path)) return');
  assert.ok(at > 0 && at < root.indexOf('if (showsLandingShell('));
});

test('the page starts again only when the account in the browser changed', () => {
  assert.equal(sessionMoved(null, undefined), false);
  assert.equal(sessionMoved('a@example.com', 'A@example.com'), false);
  assert.equal(sessionMoved(null, 'a@example.com'), true);
  assert.equal(sessionMoved('a@example.com', null), true);
});

test('the page changes nothing on the server', () => {
  const page = read('modules/development/components/ProjectEmbed.tsx');
  const calls = [...page.matchAll(/developmentApi\.(\w+)/g)].map((m) => m[1]);
  assert.deepEqual([...new Set(calls)].sort(), ['documents', 'get', 'motors']);
  assert.doesNotMatch(page, /\bfetch\(|method:/);
  assert.match(page, /<ProjectModel3D viewOnly /);
});
