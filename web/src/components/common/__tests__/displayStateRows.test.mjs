// A list row never carries the three-button switch (owner 2026-11-30: it sat against the name and a click on the row archived a production twice):
// the row shows a label and the "..." menu with a confirmation and a reason; the list filter always opens on Active.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const pages = {
  production: read('../../../modules/production/components/ProductionListPage.tsx'),
  overview: read('../../../modules/overview/OverviewPage.tsx'),
  development: read('../../../modules/development/components/DevelopmentPage.tsx'),
};

test('no list row, page header or overview row renders the switch; they use the row control', () => {
  for (const [name, src] of Object.entries(pages)) {
    assert.doesNotMatch(src, /<DisplayStateControl\b/, name);
    assert.match(src, /<DisplayStateRowControl\b/, name);
  }
});

test('the row control is a label plus the confirming menu, and swallows its clicks', () => {
  const c = read('../DisplayStateControl.tsx');
  const row = c.slice(c.indexOf('export const DisplayStateRowControl'));
  assert.match(row, /<DisplayStateMenu\b/);
  assert.doesNotMatch(row, /ToggleButton/);
  assert.match(row, /onClick=\{stop\}/);
  assert.match(c, /confirmText\.\$\{target\}/);                       // the menu pick opens a confirmation that says what it does
});

test('the list filter is not remembered: it opens on Active', () => {
  for (const [name, src] of Object.entries(pages)) {
    assert.match(src, /useState<DisplayFilter>\('active'\)/, name);
    assert.doesNotMatch(src, /useRememberedView<DisplayFilter>/, name);
  }
});
