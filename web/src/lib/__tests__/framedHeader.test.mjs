import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as F from '../framed.ts';

const source = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

test('only the chat parent and current path can supply plain tree titles', () => {
  const parent = {};
  const event = (origin, source, path, titles, controlsWidth) => ({ origin, source, data: { aerostatorHeader: 1, path, titles, controlsWidth } });
  const good = event(F.FRAME_HOST, parent, '/projects/p1', ['Cobot', 'Robomotor', 'Motor'], 144);
  assert.deepEqual(F.framedHeaderContext(good, '/projects/p1', parent), { path: '/projects/p1', titles: ['Cobot', 'Robomotor', 'Motor'], controlsWidth: 144 });
  assert.equal(F.framedHeaderContext(good, '/projects/p2', parent), null);
  assert.equal(F.framedHeaderContext({ ...good, origin: 'https://other.example' }, '/projects/p1', parent), null);
  assert.equal(F.framedHeaderContext({ ...good, source: {} }, '/projects/p1', parent), null);
  assert.equal(F.framedHeaderContext(event(F.FRAME_HOST, parent, '/projects/p1', ['<b>Motor</b>'], 144), '/projects/p1', parent)?.titles[0], '<b>Motor</b>');
  for (const bad of [[], [''], ['x'.repeat(201)], Array(65).fill('x'), ['Motor', { html: 'x' }]])
    assert.equal(F.framedHeaderContext(event(F.FRAME_HOST, parent, '/projects/p1', bad, 144), '/projects/p1', parent), null);
  for (const width of [0, 39, 401, NaN, 44.5])
    assert.equal(F.framedHeaderContext(event(F.FRAME_HOST, parent, '/projects/p1', ['Motor'], width), '/projects/p1', parent), null);
});

test('header request and readiness target only the known chat origin', () => {
  const sent = [];
  const parent = { postMessage: (message, origin) => sent.push([message, origin]) };
  const win = { parent, location: { pathname: '/projects/p1', search: '' } };
  win.self = win; win.top = {};
  globalThis.window = win;
  try {
    F.postFramedHeader('/projects/p1', { request: true });
    F.postFramedHeader('/projects/p1', { ready: true, controlsWidth: 144 });
    F.postFramedHeader('/preferences', { request: true });
    assert.deepEqual(sent, [
      [{ aerostatorHeader: 1, path: '/projects/p1', request: true }, F.FRAME_HOST],
      [{ aerostatorHeader: 1, path: '/projects/p1', ready: true, controlsWidth: 144 }, F.FRAME_HOST],
    ]);
  } finally { delete globalThis.window; }
});

test('the existing section menu is retained in the 40px framed row and the host corner is reserved', () => {
  const app = source('../../App.tsx');
  const header = source('../../components/common/PanelHeader.tsx');
  const shell = source('../../components/common/FramedShell.tsx');
  assert.match(app, /<PanelHeader[\s\S]*framed=\{framed\}/);
  assert.doesNotMatch(app, /<FramedBar/);
  assert.match(header, /height: 40, minHeight: 40/);
  assert.match(header, /pr: `\$\{controlsWidth \+ 8\}px`/);
  assert.match(header, /data-header-tabs/);
  assert.match(shell, /framedHeaderContext\(event, path, window.parent\)/);
  assert.match(shell, /<bdi dir="ltr">/);
  assert.match(shell, /postFramedHeader\(path, \{ ready: false/);
  assert.match(shell, /framed-back-compact/);
  assert.match(header, /MuiTabs-scrollButtons/);
  assert.match(source('../../modules/production/components/ProductionPage.tsx'), /\(factory \|\| isFramed\(\)\) && narrow/);
  assert.match(source('../../modules/production/components/ProductionPage.tsx'), /window\.dispatchEvent\(new Event\('framed-address'\)\)/);
});
