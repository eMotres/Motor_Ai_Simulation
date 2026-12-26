// The page knows its own build (2026-12-26: a tab restored from the browser's cache took the server's build for its own and stayed old).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { changedModules, mayReloadFor, ownBuild, parseBuild, RELOADED_FOR_KEY } from '../pageBuild.ts';
import { stampDist, stampHtml } from '../../../scripts/stamp-build.mjs';

const read = (p) => readFileSync(new URL(`../../../../${p}`, import.meta.url), 'utf8');
/** the tag as a browser reads it */
const doc = (html) => ({ querySelector: () => {
  const m = /<meta name="app-build" content="([^"]*)"/.exec(html);
  return m ? { getAttribute: () => m[1].replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&amp;/g, '&') } : null;
} });
const OLD = { build: 'aaa', modules: { core: '1', production: '1' } };

test('the image build writes the same build into the page and into build.json', () => {
  const dist = mkdtempSync(join(tmpdir(), 'dist-'));
  try {
    const shell = '<!doctype html>\n<html>\n  <head>\n    <title>x</title>\n<script type="module" src="/assets/index-Ab_1.js"></script></head></html>';
    mkdirSync(join(dist, 'zh-cn'));
    for (const f of ['index.html', 'zh-cn/index.html']) writeFileSync(join(dist, f), shell);
    writeFileSync(join(dist, 'other.html'), '<html><head></head></html>');
    writeFileSync(join(dist, '.modules.json'), JSON.stringify(OLD.modules));
    assert.equal(stampDist(dist, 'aaa').length, 2);
    for (const f of ['index.html', 'zh-cn/index.html']) assert.deepEqual(ownBuild(doc(readFileSync(join(dist, f), 'utf8'))), OLD);
    assert.deepEqual(parseBuild(readFileSync(join(dist, 'build.json'), 'utf8')), OLD);
    assert.ok(!readFileSync(join(dist, 'other.html'), 'utf8').includes('app-build'));
    assert.ok(!existsSync(join(dist, '.modules.json')));
  } finally { rmSync(dist, { recursive: true }); }
});

test('a page is stamped once', () => {
  const twice = stampHtml(stampHtml('<html><head></head></html>', OLD), { ...OLD, build: 'bbb' });
  assert.equal(twice.match(/app-build/g).length, 1);
  assert.equal(ownBuild(doc(twice)).build, 'bbb');
});

test('an old page is seen as old at its very first look at the server', () => {
  assert.deepEqual([...changedModules(OLD, { build: 'bbb', modules: { core: '2', production: '1' } })], ['core']);
  assert.deepEqual([...changedModules(OLD, { build: 'bbb', modules: { core: '1', production: '2' } })], ['production']);
  assert.deepEqual([...changedModules(OLD, { build: 'bbb', modules: null })], ['core']);
  assert.equal(changedModules(OLD, OLD).size, 0);
});

test('without the tag (a local start) the page has no build of its own', () => {
  assert.equal(ownBuild(doc('<html><head></head></html>')), null);
  for (const raw of ['', 'x', '{}', '{"build":""}', null]) assert.equal(parseBuild(raw), null);
});

test('one reload for each build: no loop when the page is still the old one, none at all without storage', () => {
  const mem = new Map();
  const storage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
  assert.equal(mayReloadFor(storage, 'bbb'), true);
  assert.equal(mem.get(RELOADED_FOR_KEY), 'bbb');
  assert.equal(mayReloadFor(storage, 'bbb'), false);
  assert.equal(mayReloadFor(storage, 'ccc'), true, 'the next release gets its own attempt');
  assert.equal(mayReloadFor(null, 'bbb'), false);
  assert.equal(mayReloadFor({ getItem: () => null, setItem: () => { throw new Error('blocked'); } }, 'bbb'), false);
  assert.equal(mayReloadFor({ getItem: () => null, setItem: () => {} }, 'bbb'), false, 'a storage that forgets cannot stop a loop');
});

test('no browser keeps a page shell, and the image stamps it', () => {
  const nginx = read('deploy/nginx.conf');
  assert.ok(!/Cache-Control "no-cache"/.test(nginx));
  for (const at of ['location = / {', 'location = /index.html {', 'location = /zh-cn/ {', 'location = /zh-cn/index.html {']) {
    const block = nginx.slice(nginx.indexOf(at)); assert.ok(/Cache-Control "no-store"/.test(block.slice(0, block.indexOf('\n    }'))), at);
  }
  assert.ok(/stamp-build\.mjs dist "\$\{BUILD_ID\}"/.test(read('deploy/Dockerfile.web')));
});
