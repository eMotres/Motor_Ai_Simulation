// node --test — the three states of "Parts he sees" (scopeEdit.ts): All / a list / no part, and an unchanged Save writes nothing.
import test from 'node:test';
import assert from 'node:assert/strict';

let S = null;
try { S = await import('../scopeEdit.ts'); } catch { /* old Node */ }
const t = S ? test : test.skip;

t('modes: null is All, [] is no part, a list (also of unknown ids) is a list', () => {
  assert.equal(S.modeOf(null), 'all');
  assert.equal(S.modeOf(undefined), 'all');
  assert.equal(S.modeOf([]), 'none');
  assert.equal(S.modeOf(['cnc']), 'list');
  assert.equal(S.modeOf(['retired_id']), 'list');
});

t('an unchanged Save of an empty or legacy scope writes nothing (never becomes All)', () => {
  assert.equal(S.scopeChanged([], []), false);
  assert.equal(S.scopeChanged(['retired_id'], ['retired_id']), false);
  assert.equal(S.scopeChanged(null, null), false);
  assert.equal(S.scopeChanged(null, []), true);                  // All only when chosen
  assert.equal(S.scopeChanged(['cnc'], ['retired_id']), true);    // the repair
});

t('mode changes: All sends null, no part sends [], a list keeps only known ids', () => {
  const known = ['cnc', 'magnet'];
  assert.equal(S.valueForMode('all', ['cnc'], known), null);
  assert.deepEqual(S.valueForMode('none', ['cnc'], known), []);
  assert.deepEqual(S.valueForMode('list', ['cnc', 'retired_id'], known), ['cnc']);
});

t('two invitations in a row: what the editor shows is what is sent (the value is reset to All after each invite)', () => {
  // the drawer: value -> shown mode (modeOf) and sent categories (categoriesToSend); after an invite the value is null again
  let value = [];                                                 // first factory: "No parts"
  assert.equal(S.modeOf(value), 'none');
  assert.deepEqual(S.categoriesToSend(value), []);
  value = null;                                                   // invited: reset
  assert.equal(S.modeOf(value), 'all');                           // the screen now says All ...
  assert.equal(S.categoriesToSend(value), undefined);             // ... and All (no key) is what the second invite sends
  value = ['cnc'];
  assert.equal(S.modeOf(value), 'list');
  assert.deepEqual(S.categoriesToSend(value), ['cnc']);
});

t('a legacy scalar value is restricted and repairable, never All', () => {
  assert.equal(S.modeOf('retired'), 'list');
  assert.deepEqual(S.valueForMode('list', 'retired', ['cnc']), []);
});
