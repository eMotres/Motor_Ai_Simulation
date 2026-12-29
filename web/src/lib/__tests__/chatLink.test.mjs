// node --test — the link into the chat names the page and nothing else.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

let L = null;
try { L = await import('../chatLink.ts'); } catch { /* old Node */ }
const t = L ? test : test.skip;

t('a production names its die and configuration, a project its id', () => {
  assert.equal(L.chatHref({ die: 'CIANO14 40 new', config: 'L12' }), 'https://chat.aerostator.com/#production=CIANO14%2040%20new/L12');
  assert.equal(L.chatHref({ die: 'a/b#c', config: '?d' }), 'https://chat.aerostator.com/#production=a%2Fb%23c/%3Fd');
  assert.equal(L.chatHref({ project: 'p-1' }), 'https://chat.aerostator.com/#project=p-1');
});

t('the production page gives the link no project, and neither page shows it inside the chat', () => {
  const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), 'utf8');
  assert.match(read('modules/production/components/ProductionPage.tsx'), /<ChatLink place=\{\{ die, config \}\} \/>/);
  assert.match(read('modules/development/components/DevelopmentPage.tsx'), /<ChatLink place=\{\{ project: selected\.id \}\} \/>/);
  assert.match(read('components/common/ChatLink.tsx'), /if \(isFramed\(\)\) return null;/);
});
