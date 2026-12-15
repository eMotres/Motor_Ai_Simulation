// node --test — "Parts he sees" (scopeEdit.ts): three states kept by the parent; the picker opens from All and from No parts; an empty
// list blocks Save / Add; what the screen shows is what is sent; an untouched Save writes nothing; legacy values stay restricted.
import test from 'node:test';
import assert from 'node:assert/strict';

let S = null;
try { S = await import('../scopeEdit.ts'); } catch { /* old Node */ }
const t = S ? test : test.skip;
const KNOWN = ['cnc', 'magnet', 'other'];

t('stored values: null is All, [] is no part, a list (also a legacy scalar, mixed case) is a list', () => {
  assert.deepEqual(S.initScope(null), { mode: 'all', cats: [], touched: false });
  assert.deepEqual(S.initScope([]), { mode: 'none', cats: [], touched: false });
  assert.deepEqual(S.initScope([' CNC ']), { mode: 'list', cats: ['cnc'], touched: false });
  assert.deepEqual(S.initScope('Retired'), { mode: 'list', cats: ['retired'], touched: false });
});

t('All -> Categories and No parts -> Categories open the picker empty, and Add / Save is blocked until one is chosen', () => {
  for (const start of [S.initScope(null), S.initScope([])]) {
    const s = S.chooseMode(start, 'list', KNOWN);
    assert.equal(s.mode, 'list');                                  // the picker is shown (mode list), not "No parts"
    assert.deepEqual(s.cats, []);
    assert.equal(S.scopeBlocked(s), true);                         // nothing ambiguous can be sent
    const chosen = S.chooseCats(s, ['cnc']);
    assert.equal(S.scopeBlocked(chosen), false);
    assert.deepEqual(S.inviteCategories(chosen), ['cnc']);
  }
});

t('removing the last category keeps the picker (blocked), re-adding one unblocks it', () => {
  let s = S.chooseCats(S.initScope(['cnc']), []);
  assert.equal(s.mode, 'list');
  assert.equal(S.scopeBlocked(s), true);
  s = S.chooseCats(s, ['magnet']);
  assert.equal(S.scopeBlocked(s), false);
  assert.deepEqual(S.valueOf(s), ['magnet']);
});

t('two invitations in a row: what is shown is what is sent (the state is reset to All after each)', () => {
  let s = S.chooseMode(S.initScope(null), 'none', KNOWN);          // first factory: "No parts"
  assert.equal(s.mode, 'none');
  assert.deepEqual(S.inviteCategories(s), []);
  s = S.initScope(null);                                         // invited: reset
  assert.equal(s.mode, 'all');
  assert.equal(S.inviteCategories(s), undefined);                // All (no key) is what the second invite sends
});

t('an untouched Save writes nothing (an empty, a legacy or a mixed-case value never changes by itself)', () => {
  for (const raw of [[], 'Retired', [' CNC '], ['retired_id'], null]) {
    assert.deepEqual(S.editWrite(S.initScope(raw)), { write: false });
  }
  assert.deepEqual(S.editWrite(S.chooseMode(S.initScope([]), 'all', KNOWN)), { write: true, categories: null });   // All only when chosen
  assert.deepEqual(S.editWrite(S.chooseCats(S.initScope('Retired'), ['cnc'])), { write: true, categories: ['cnc'] });   // the repair
});
