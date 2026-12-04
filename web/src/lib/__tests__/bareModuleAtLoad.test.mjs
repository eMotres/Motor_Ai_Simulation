// node --test — "the URL beats the restored state" (owner 2026-12-04): a page load at /projects or /production shows that module's LIST once; the restore of the
// remembered project / production asks takeBareAtLoad first.  The flag is read when the module is imported, so each address gets its own instance.
import test from 'node:test';
import assert from 'node:assert/strict';

const load = async (pathname, search, tag) => {
  globalThis.window = { location: { pathname, search } };
  try { return await import(`../appLink.ts?${tag}`); } catch { return null; } finally { delete globalThis.window; }
};

const projects = await load('/projects', '', 'projects');
const production = await load('/production', '', 'production');
const root = await load('/', '', 'root');
const deep = await load('/projects/my-project', '', 'deep');
const t = projects ? test : test.skip;                      // old Node: no .ts imports

t('Projects: a load at /projects restores nothing, once; the next restore works as before', () => {
  assert.equal(projects.takeBareAtLoad('development'), true);
  assert.equal(projects.takeBareAtLoad('development'), false);
  assert.equal(projects.takeBareAtLoad('production'), false);
});

t('Production: a load at /production shows the list, once, and leaves Projects alone', () => {
  assert.equal(production.takeBareAtLoad('development'), false);
  assert.equal(production.takeBareAtLoad('production'), true);
  assert.equal(production.takeBareAtLoad('production'), false);
});

t('the bare root and a deep link do not ask for a list: the restored place (or the link) applies', () => {
  for (const m of [root, deep]) { assert.equal(m.takeBareAtLoad('development'), false); assert.equal(m.takeBareAtLoad('production'), false); }
});

// owner screen check 2026-12-04: /production still opened the last production - the lazy Production tab is mounted more than once while the page loads, and the
// first mount used the flag up.  The production restore must ask without using it up, and stop only when the reader has chosen.
t('Production: every mount of the page during the load sees the bare address; choosing a production ends it', async () => {
  const m = await load('/production', '', 'production-mounts');
  assert.equal(m.peekBareAtLoad('production'), true);
  assert.equal(m.peekBareAtLoad('production'), true);            // the second mount of the same load
  assert.equal(m.peekBareAtLoad('development'), false);
  m.clearBareAtLoad('production');
  assert.equal(m.peekBareAtLoad('production'), false);
});
