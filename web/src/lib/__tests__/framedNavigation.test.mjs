import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { framedNavigator as navigation } from '../framedNavigation.ts';
const t = test;

t('account changes hide the persistent editor before the reset effect runs', () => {
  const app = readFileSync(new URL('../../App.tsx', import.meta.url), 'utf8');
  assert.match(app, /<PersistentEditorHostProvider accountReady=\{accountIdentity === editorIdentity\}>/);
});

function harness({ unsaved = null, answer = true, release = true } = {}) {
  let pathname = '/projects/old';
  const sent = [], replaced = [], calls = [];
  const parent = { postMessage: (body, origin) => sent.push([body, origin]) };
  const history = { state: { marker: 1 }, replaceState: (state, _title, path) => {
    assert.equal(state, history.state);
    replaced.push(path); pathname = path;
  } };
  let question = unsaved;
  let active = true;
  const receive = navigation({
    current: () => pathname,
    report: () => pathname,
    active: () => active,
    question: () => question,
    ask: async (text) => { calls.push(['ask', text]); return answer; },
    accept: () => { calls.push(['accept']); question = null; },
    release: async () => { calls.push(['release']); return release; },
    open: (path) => history.replaceState(history.state, '', path),
    send: (body) => parent.postMessage(body, 'https://chat.aerostator.com'),
  });
  return { receive, sent, replaced, calls, deactivate: () => { active = false; } };
}

t('clean navigation replaces the address and answers without an unsaved question', async () => {
  const h = harness();
  await h.receive('/production/die/config');
  assert.deepEqual(h.replaced, ['/production/die/config']);
  assert.deepEqual(h.calls, [['release']]);
  assert.deepEqual(h.sent, [[{ aerostatorPage: '/production/die/config', opens: true }, 'https://chat.aerostator.com']]);
});

t('unsaved navigation asks before release and reports the accepted page', async () => {
  const h = harness({ unsaved: 'Discard changes?' });
  await h.receive('/projects/new');
  assert.deepEqual(h.calls, [['ask', 'Discard changes?'], ['release'], ['accept']]);
  assert.deepEqual(h.sent.map(([body]) => body), [{ aerostatorAsks: true }, { aerostatorPage: '/projects/new' }]);
});

t('cancel reports the old page, keeps the address, and leaves the turn alone', async () => {
  const h = harness({ unsaved: 'Discard changes?', answer: false });
  await h.receive('/projects/new');
  assert.deepEqual(h.calls, [['ask', 'Discard changes?']]);
  assert.deepEqual(h.replaced, []);
  assert.deepEqual(h.sent.map(([body]) => body), [{ aerostatorAsks: true }, { aerostatorPage: '/projects/old' }]);
});

t('a rejected turn release also reports the old page', async () => {
  const h = harness({ unsaved: 'Discard changes?', release: false });
  await h.receive('/projects/new');
  assert.deepEqual(h.replaced, []);
  assert.deepEqual(h.calls, [['ask', 'Discard changes?'], ['release']]);
  assert.deepEqual(h.sent.map(([body]) => body), [{ aerostatorAsks: true }, { aerostatorPage: '/projects/old' }]);
});

t('latest request wins while an earlier question is pending', async () => {
  let decide;
  let current = '/projects/old';
  const sent = [], opened = [];
  const receive = navigation({
    current: () => current, report: () => current, active: () => true, question: () => 'Unsaved',
    ask: () => new Promise((resolve) => { decide = resolve; }), accept: () => {},
    release: async () => true, open: (path) => { current = path; opened.push(path); }, send: (body) => sent.push(body),
  });
  const first = receive('/projects/first');
  await Promise.resolve();
  const second = receive('/projects/second');
  decide(true);
  await first;
  await Promise.resolve();
  decide(true);
  await second;
  assert.deepEqual(opened, ['/projects/second']);
  assert.deepEqual(sent, [{ aerostatorAsks: true }, { aerostatorPage: '/projects/old' }, { aerostatorAsks: true }, { aerostatorPage: '/projects/second' }]);
});

test('the project page in the frame of the chat brings its own host for the editor', () => {
  const embed = readFileSync(new URL('../../modules/development/components/ProjectEmbed.tsx', import.meta.url), 'utf8');
  assert.match(embed, /<PersistentEditorHostProvider><ProjectModel3D viewOnly /);
});
