// node --test — what the application may show and do inside the chat's frame.  Closed by default: a new page, address or write that is
// not named here opens in a tab of its own, and putting one on a list means changing this file too.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const SRC = new URL('../../', import.meta.url);
const read = (p) => readFileSync(new URL(p, SRC), 'utf8');
let F = null;
try { F = await import('../framed.ts'); } catch { /* old Node */ }
const t = F ? test : test.skip;

t('the pages of the frame are the project, the motor in Configure and its production; every other tab of the app is refused', () => {
  assert.deepEqual([...F.FRAMED_TABS], ['development', 'compare', 'production']);
  const tabs = [...read('App.tsx').matchAll(/\{ id: '([A-Za-z0-9]+)', label: '/g)].map((m) => m[1]);
  assert.ok(tabs.length >= 20 && tabs.includes('admin') && tabs.includes('orders'), tabs.join());
  assert.deepEqual(tabs.filter(F.framedTabAllowed).sort(), ['compare', 'development', 'production']);
  for (const other of ['', 'Development', 'admin2', null, undefined, 3]) assert.equal(F.framedTabAllowed(other), false);
  assert.ok(F.framedTabAllowed(F.FRAMED_HOME_TAB));
});

t('the addresses of the frame: one project or one production, nothing else', () => {
  for (const ok of ['/projects/p-1', '/projects/p-1/documents', '/projects/p-1/configure', '/projects/p-1/model3d', '/projects/p-1/certification',
    '/production/CIANO14%2040%20new/L12', '/production/CIANO14%2040%20new/L12/quotes']) assert.equal(F.framedAddress(ok), true, ok);
  assert.equal(F.framedAddress('/projects/p-1/configure', '?die=CIANO14%2040%20new&config=L12'), true);
  for (const [path, search] of [['/'], ['/zh-cn/'], ['/projects'], ['/projects', '?new=spec'], ['/production'], ['/agent-consent'], ['/oauth/authorize'],
    ['/preferences'], ['/platform-agreement'], ['/terms'], ['/motor-names'], ['/invite'], ['/projects/p-1/admin'], ['/projects/p-1/members'],
    ['/production/a/b/secrets'], ['/production/a'], ['//evil.example/projects/p-1'], ['/index.html']]) assert.equal(F.framedAddress(path, search), false, path + (search ?? ''));
});

t('incoming frame navigation requires the host, parent source, and one exact route', () => {
  const parent = {};
  const event = (path, origin = F.FRAME_HOST, source = parent) => ({ origin, source, data: { aerostatorOpen: path } });
  for (const path of ['/projects/p-1', '/projects/p-1/model3d', '/production/die/config']) assert.equal(F.framedIncomingPath(event(path), parent), path);
  for (const path of ['/projects/p-1/documents', '/projects/p-1/model3d/x', '/projects', '/production/die', '/production/die/config/x', '/projects/a%2Fb']) assert.equal(F.framedIncomingPath(event(path), parent), null);
  assert.equal(F.framedIncomingPath(event('/projects/p-1', 'https://evil.example'), parent), null);
  assert.equal(F.framedIncomingPath(event('/projects/p-1', F.FRAME_HOST, {}), parent), null);
  assert.equal(F.framedIncomingPath({ ...event('/projects/p-1'), data: { aerostatorPage: '/projects/p-1' } }, parent), null);
  for (const path of ['/production/a%2Fb/c', '/production/a/%5Cc', '/projects/%2e%2e']) assert.equal(F.framedIncomingPath(event(path), parent), null);
});

t('chat page reports use only canonical project and production routes', () => {
  assert.equal(F.framedReportPath('/projects/p-1/documents'), '/projects/p-1');
  assert.equal(F.framedReportPath('/projects/p-1/model3d'), '/projects/p-1/model3d');
  assert.equal(F.framedReportPath('/production/die/config/bom'), '/production/die/config');
  assert.equal(F.framedReportPath('/projects/a%2Fb'), null);
  assert.equal(F.framedReportPath('/'), null);
});

const P = '/api/projects/p-1';
const M = '/api/production/CIANO14%2040%20new/L12';

const ALLOWED = [
  ['POST', `${P}/cad/models`], ['PUT', `${P}/cad/models/prj-1`], ['PATCH', `${P}/cad/models/prj-1`], ['POST', `${P}/cad/models/prj-1/right`], ['POST', `${P}/cad/models/prj-1/right/release`],
  ['POST', '/api/cad-editor/models/prj-1/profile-unlock'],
  ['POST', `${P}/cad/models/prj-1/versions/2/packed`], ['POST', `${P}/cad/models/prj-1/versions/2/whole`], ['PUT', `${P}/cad/models/prj-1/parts`],
  ['PUT', `${P}/schemas/main`], ['PUT', `${P}/spec`], ['PUT', `${P}/type-spec`], ['PUT', `${P}/controller-spec`], ['PUT', `${P}/controller-sim`], ['POST', `${P}/spec/assistant`],
  ['POST', `${P}/spec/proposals/x1/apply`], ['POST', `${P}/spec/proposals/x1/undo`], ['POST', `${P}/spec/proposals/x1/dismiss`],
  ['POST', `${P}/thread`], ['POST', `${P}/thread/read`], ['POST', `${P}/thread/m1/resolve`], ['PATCH', `${P}/motors/note`], ['POST', `${P}/documents`],
  ['POST', '/api/model3d/CIANO14%2040%20new/L12/model.step/subset'], ['POST', `${M}/revisions/preview`], ['POST', `${M}/bom/import`], ['PUT', `${M}/bom`],
  ['POST', `${M}/parts`], ['PATCH', `${M}/parts/p1`], ['PUT', `${M}/schedule`], ['POST', `${M}/schedule/baseline`], ['PUT', `${M}/assembly_process`],
  ['PUT', `${M}/process`], ['PUT', `${M}/checklist`], ['POST', `${M}/assembly_process/template`], ['POST', `${M}/assembly/default`],
  ['POST', `${M}/documents`], ['POST', `${M}/threads`], ['POST', `${M}/threads/t1/read`], ['POST', `${M}/threads/t1/messages`],
  ['PUT', `${M}/threads/t1/messages/m1/state`], ['POST', `${M}/translate/retry`], ['POST', `${M}/translate/confirm`],
  ['POST', '/api/activity/heartbeat'], ['POST', '/api/auth/heartbeat'], ['PUT', '/api/me/last_motor'],
];

const OWN_TAB = [
  // sign-in, account, agreements, keys, consent
  ['POST', '/api/auth/login'], ['POST', '/api/auth/google'], ['POST', '/api/auth/register'], ['POST', '/api/auth/password'], ['PATCH', '/api/me/name'],
  ['POST', '/api/account/export'], ['DELETE', '/api/account/deletion'], ['POST', '/api/agreement/accept'], ['POST', '/api/nda/sign'],
  ['POST', '/api/agent-keys'], ['POST', '/oauth/consent'], ['POST', '/api/admin/users'], ['DELETE', '/api/admin/users/a'],
  // a project: creation, status, submit, orders, approvals, people, prices, deletion, who sees a document
  ['POST', '/api/projects'], ['PATCH', P], ['DELETE', P], ['POST', `${P}/spec/submit`], ['POST', `${P}/spec/migration/apply`], ['POST', `${P}/order-requests`],
  ['POST', `${P}/members`], ['DELETE', `${P}/members`], ['PATCH', `${P}/members/sees_prices`], ['POST', `${P}/motors`], ['DELETE', `${P}/motors`],
  ['PATCH', `${P}/motors/status`], ['PATCH', `${P}/motors/recommended`], ['PATCH', `${P}/motors/report_reviewed`], ['PUT', `${P}/documents/release`],
  ['PATCH', `${P}/documents/release`], ['PATCH', `${P}/documents/d1`], ['DELETE', `${P}/documents/d1`], ['PUT', `${P}/cover`], ['PUT', `${P}/cost_estimate`],
  ['DELETE', `${P}/spec/assistant/history`], ['POST', `${P}/productions/link`], ['POST', `${P}/cad/models/prj-1/publish`], ['POST', `${P}/cad/models/prj-1/projects`],
  // a production: orders, release, approvals, people, prices, deletion
  ['POST', `${M}/revisions`], ['POST', `${M}/revisions/3/ack`], ['PATCH', `${M}/documents/d1`], ['POST', `${M}/documents/d1/archive`],
  ['DELETE', `${M}/documents/d1`], ['DELETE', `${M}/parts/p1`], ['POST', `${M}/bom/remove-missing`], ['PATCH', `${M}/order-quantity`], ['PUT', `${M}/costs`],
  ['PUT', `${M}/procurement`], ['POST', `${M}/invoices/parse`], ['POST', `${M}/orders`], ['PATCH', `${M}/orders/o1`], ['POST', `${M}/shop-orders`],
  ['POST', `${M}/members`], ['POST', `${M}/request_access`], ['POST', `${M}/files/f1/share`], ['POST', `${M}/offers/o1/choose`],
  ['PATCH', `${M}/threads/t1`], ['PUT', `${M}/motor_test_sheet/settings`], ['DELETE', M], ['POST', '/api/stock/corrections'],
  // the catalog and calculations
  ['PATCH', '/api/catalog/x/configure_limits'], ['POST', '/api/family/save'], ['PATCH', '/api/family/die/x'], ['POST', '/api/jobs/x/cancel'],
  ['POST', '/api/cad-editor/models/catalogue-1/profile-unlock'],
  ['POST', '/api/take'], ['PATCH', '/api/agent_designs/x'], ['POST', '/api/fusion/import'], ['PUT', '/api/sweep/config'], ['PATCH', '/api/mesh/config'],
];

t('writes: what the frame may send', () => {
  for (const [m, p] of ALLOWED) assert.equal(F.framedWriteAllowed(m, p), true, `${m} ${p}`);
  assert.equal(F.framedWriteAllowed('put', `${P}/spec/`), true);
  for (const [m, re] of F.FRAMED_WRITES) assert.ok(ALLOWED.some(([am, ap]) => am === m && re.test(ap)), `${m} ${re} is not named in this test`);
});

t('the editor may work on a part in another project within the same frame', () => {
  const part = '/api/projects/other-project/cad/models/part-2';
  for (const [method, suffix] of [
    ['POST', '/right'], ['POST', '/right/release'], ['PUT', ''], ['PATCH', ''],
    ['POST', '/versions/4/packed'], ['POST', '/versions/4/whole'], ['PUT', '/parts'],
  ]) assert.equal(F.framedWriteAllowed(method, part + suffix), true, `${method} ${suffix}`);
  for (const [method, suffix] of [
    ['DELETE', '/right'], ['PUT', '/right/release'], ['PUT', '/versions/4/whole'],
    ['POST', '/publish'], ['POST', '/projects'], ['PUT', '/versions/4/packed'],
  ]) assert.equal(F.framedWriteAllowed(method, part + suffix), false, `${method} ${suffix}`);
  for (const bad of [
    '/api/projects/other-project/../p1/cad/models/part-2/right',
    '/api/projects/other-project%2fp1/cad/models/part-2/right',
    '/api/projects/other-project/cad/models/part-2%5cright',
  ]) assert.equal(F.framedWriteAllowed('POST', bad), false, bad);
});

t('writes: everything else opens in a tab of its own', () => {
  for (const [m, p] of OWN_TAB) assert.equal(F.framedWriteAllowed(m, p), false, `${m} ${p}`);
  // an allowed path with another method, a longer path, another spelling
  for (const [, p] of ALLOWED) for (const m of ['DELETE', 'TRACE', '']) if (m) assert.equal(F.framedWriteAllowed(m, p), false, `${m} ${p}`);
  for (const p of [`${P}/spec/x`, `/x${P}/spec`, `${P}/../p-2/spec`, `${P}%2f..%2fspec`, `/api/projects/a%5Cb/spec`]) assert.equal(F.framedWriteAllowed('PUT', p), false, p);
  assert.equal(F.framedWriteAllowed('PUT', `${P}/cad/models/prj-1/versions/2/whole`), false);
  assert.equal(F.framedWriteAllowed('POST', `${P}/cad/models/prj-1/versions/2/whole/extra`), false);
  assert.equal(F.framedWriteAllowed('PATCH', `${P}/cad/models/prj-1/publish`), false);
  assert.equal(F.framedWriteAllowed('PATCH', `${P}/cad/models/prj-1/versions/2`), false);
  for (const m of ['GET', 'get', 'HEAD', 'OPTIONS', undefined]) assert.equal(F.framedWriteAllowed(m, '/api/admin/users'), true);
});

t('only what the app sends by itself is refused without a word', () => {
  for (const p of ['/api/sweep/config', '/api/mesh/config', '/api/geometry', '/api/me/preferences', '/api/family/deactivate', '/api/presets/from_applied']) assert.equal(F.framedWriteQuiet(p), true, p);
  for (const [m, p] of OWN_TAB) if (!/^\/api\/(sweep|mesh)\//.test(p)) assert.equal(F.framedWriteQuiet(p), false, `${m} ${p}`);
});

t('outside a frame nothing changes', () => {
  assert.equal(F.isFramed(), false);                                     // no window
  const g = globalThis;
  const win = { location: { href: 'https://a.example/projects/p-1', pathname: '/projects/p-1', search: '' }, dispatchEvent: (e) => { seen.push(e.detail.href); } };
  const seen = [];
  win.self = win; win.top = win;
  g.window = win;
  try {
    assert.equal(F.isFramed(), false);
    assert.equal(F.framedRefusal('DELETE', '/api/projects/p-1'), null);
    win.top = {};
    assert.equal(F.isFramed(), true);
    assert.equal(F.framedRefusal('GET', '/api/projects/p-1'), null);
    assert.equal(F.framedRefusal('PUT', 'https://a.example/api/projects/p-1/spec?x=1'), null);
    assert.equal(F.framedRefusal('DELETE', '/api/projects/p-1').status, 403);
    assert.equal(F.framedRefusal('PUT', '/api/sweep/config').status, 403);
    assert.deepEqual(seen, ['/projects/p-1']);                           // one notice, with the page it was asked on
    Object.defineProperty(win, 'top', { get() { throw new Error('denied'); } });
    assert.equal(F.isFramed(), true);
  } finally { delete g.window; }
});

t('the chat is told which page its window shows: the address, to the chat alone', () => {
  const g = globalThis;
  const sent = [];
  const win = { location: { href: 'https://a.example/projects/p-1', pathname: '/projects/p-1', search: '' }, history: { state: null, replaceState() {} },
    parent: { postMessage: (m, to) => sent.push([m, to]) } };
  win.self = win; win.top = win;
  g.window = win;
  try {
    F.showFramedAddress('/projects/p-2');
    assert.deepEqual(sent, []);                                          // an ordinary tab tells nobody
    win.top = {};
    F.showFramedAddress('/projects/p-2/model3d?item=x');
    F.tellFrameHost('/production/Die%20one/L12');
    for (const other of ['/', '/projects', '/preferences', null]) F.tellFrameHost(other);
    assert.deepEqual(sent, [[{ aerostatorPage: '/projects/p-2/model3d', opens: true }, 'https://chat.aerostator.com'], [{ aerostatorPage: '/production/Die%20one/L12', opens: true }, 'https://chat.aerostator.com']]);
    F.suppressFrameAnnouncement('/production/Die%20one/L12');
    F.tellFrameHost('/production/Die%20one/L12/bom');
    assert.equal(sent.length, 2);
    F.tellFrameHost('/projects/p-2');
    assert.deepEqual(sent.at(-1), [{ aerostatorPage: '/projects/p-2', opens: true }, F.FRAME_HOST]);
  } finally { delete g.window; }
  assert.ok(readFileSync(new URL('../../../../deploy/nginx.conf', import.meta.url), 'utf8').includes(`frame-ancestors ${F.FRAME_HOST}`));
});

t('the frame starts on the page of its address and keeps an address it may be reloaded on', () => {
  assert.equal(F.framedStartTab('/projects/p-1/documents'), 'development');
  assert.equal(F.framedStartTab('/production/a/b/bom'), 'production');
  assert.equal(F.framedStartTab('/'), 'development');
  const g = globalThis;
  const wrote = [];
  const state = { level: 2 };
  const win = { location: { href: 'https://a.example/projects/p-1', pathname: '/projects/p-1', search: '' }, history: { state, replaceState: (s, _t, u) => wrote.push([s, u]) } };
  win.self = win; win.top = win;
  win.localStorage = { name: 'local' }; win.sessionStorage = { name: 'session' };
  g.window = win;
  try {
    F.showFramedAddress('/projects/p-1/motors');
    assert.deepEqual(wrote, []);                                         // an ordinary tab keeps its own rules
    assert.equal(F.placeStorage().name, 'local');
    win.top = {};
    F.showFramedAddress('/projects/p-1/motors');
    F.showFramedAddress('/projects/p-1');                                // already there
    F.showFramedAddress('/');                                            // the app root may not be framed
    F.showFramedAddress(null);
    assert.deepEqual(wrote, [[state, '/projects/p-1/motors']]);
    assert.equal(F.placeStorage().name, 'session');                      // the ordinary tabs of this browser keep their place
    win.location.pathname = '//evil.example/x';
    assert.equal(F.ownTabHref(), '/evil.example/x');
  } finally { delete g.window; }
});

t('both transports ask before they send', () => {
  assert.match(read('lib/apiAuth.ts'), /framedRefusal\(/);
  assert.match(read('lib/uploadXhr.ts'), /framedRefusal\(/);
});

t('every write of the project editor, except publishing, is allowed beside the chat', () => {
  // A new request of the editor that is missing in the list closes the editor in the chat (2026-12-29: the packed copy).
  const calls = [...(read('modules/development/projectCad.ts') + read('modules/development/projectCadAssembly.ts')).matchAll(/call<[^\n]*?>\([^,\n]+, (`[^`]*`|'[^']*'), '(POST|PUT|PATCH|DELETE)'/g)]
    .map(([, path, method]) => [method, path.slice(1, -1).replace(/\$\{[^}]*version[^}]*\}/g, '2').replace(/\$\{[^}]*\}/g, 'prj-1')]);
  assert.ok(calls.length >= 6, `calls found: ${JSON.stringify(calls)}`);
  for (const [method, path] of calls) {
    const want = !path.endsWith('/publish');
    assert.equal(F.framedWriteAllowed(method, `/api/projects/p1/cad/models${path}`), want, `${method} ${path}`);
  }
});
