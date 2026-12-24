// node --test - Apply of a sweep point onto a locked family configuration
// (owner 2026-10-30: PUT /api/geometry 423 twice, the button "did nothing").
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { planLockedApply, landPoint, refusedText, draftNotice } from '../sweepApplyLocked.ts';

const CTX = { active: true, die: 'CIANO56 400_80 vadim 6', config: 'L90-2x3ph-Al2O3-15t', duty: 'S1',
              die_locked: true, config_locked: false };
const REFUSED = [{ field: 'tooth_width', reason: "locked by die 'CIANO56 400_80 vadim 6'" },
                 { field: 'cut_width', reason: "locked by die 'CIANO56 400_80 vadim 6'" }];
const OK = { sweepRunning: false };

test('a locked die + no sweep running: the point becomes a draft on the machine on screen, no die', () => {
  const p = planLockedApply(CTX, REFUSED, OK);
  assert.equal(p.kind, 'draft');
  assert.equal(p.from, 'CIANO56 400_80 vadim 6 / L90-2x3ph-Al2O3-15t');
});

test('a locked configuration alone is a lock too', () => {
  const p = planLockedApply({ ...CTX, die_locked: false, config_locked: true }, REFUSED, OK);
  assert.equal(p.kind, 'draft');
});

test('a running sweep blocks it, and the text says why and what to do', () => {
  const p = planLockedApply(CTX, REFUSED, { ...OK, sweepRunning: true });
  assert.equal(p.kind, 'blocked');
  assert.match(p.text, /locked/);
  assert.match(p.text, /tooth_width, cut_width/);
  assert.match(p.text, /still running/);
  assert.match(p.text, /Stop the sweep/);
});

test('a refusal that is not a lock keeps the server reason', () => {
  const p = planLockedApply({ active: false }, [{ field: 'tooth_width', reason: 'out of range' }], OK);
  assert.equal(p.kind, 'blocked');
  assert.match(p.text, /tooth_width: out of range/);
});

test('an unlocked active die is not a lock', () => {
  const p = planLockedApply({ ...CTX, die_locked: false, config_locked: false }, REFUSED, OK);
  assert.equal(p.kind, 'blocked');
});

test('refusedText names fields, drops the placeholder one', () => {
  assert.equal(refusedText(REFUSED), "tooth_width: locked by die 'CIANO56 400_80 vadim 6'; cut_width: locked by die 'CIANO56 400_80 vadim 6'");
  assert.equal(refusedText([{ field: '(geometry)', reason: 'locked' }]), 'locked');
  assert.equal(refusedText(null), '');
});

test('the notice says the point is a draft, the locked die is untouched and a die is saved only on request', () => {
  const t = draftNotice('A / L1');
  assert.ok(t.includes('as a draft') && t.includes('A / L1 is untouched') && t.includes('Save as new die'));
  assert.ok(!/NEW die/.test(t));
});

// ── writing the point (the sweep page and both optimiser pages) ───────────────
/** A server with one locked die: it refuses the geometry until the die is released. */
function page({ ctx = CTX, refuseTwice = false } = {}) {
  const log = [];
  return {
    log,
    deps: {
      update: async (o) => {
        const released = log.includes('release');
        log.push(`put ${Object.keys(o).join(',')}`);
        return released && !refuseTwice ? { ok: true, refused: [] } : { ok: false, refused: REFUSED };
      },
      context: async () => ctx,
      release: async () => { log.push('release'); },
    },
  };
}

test('a point that is written stays where it is', async () => {
  const from = await landPoint({ tooth_width: 11 }, {
    update: async () => ({ ok: true, refused: [] }),
    context: async () => assert.fail('nothing was refused'), release: async () => assert.fail('nothing is locked') });
  assert.equal(from, null);
});

test('a locked die: released first, then the point is written once more, as a draft', async () => {
  const { log, deps } = page();
  assert.equal(await landPoint({ tooth_width: 11 }, deps), 'CIANO56 400_80 vadim 6 / L90-2x3ph-Al2O3-15t');
  assert.deepEqual(log, ['put tooth_width', 'release', 'put tooth_width']);
});

test('a refused geometry is an error and never "applied"', async () => {
  await assert.rejects(landPoint({ tooth_width: 11 }, page({ ctx: { active: false } }).deps), /tooth_width: locked by die/);
  await assert.rejects(landPoint({ tooth_width: 11 }, page({ ctx: null }).deps), /refused the geometry/);
  await assert.rejects(landPoint({ tooth_width: 11 }, page({ refuseTwice: true }).deps), /refused even with no die loaded/);
  const running = page();
  await assert.rejects(landPoint({ tooth_width: 11 }, { ...running.deps, sweepRunning: true }), /still running/);
  assert.deepEqual(running.log, ['put tooth_width']);                       // the loaded machine was not released
});

const src = (f) => readFileSync(new URL(`../../${f}`, import.meta.url), 'utf8');

test('the optimiser applies nothing else when the geometry did not land', () => {
  const store = src('stores/motorStore.ts');
  for (const name of ['applyDescentBest: async', 'applyDescentPoint: async']) {
    const body = store.slice(store.indexOf(name), store.indexOf(name) + 2600);
    const wrote = body.indexOf('await applyRunGeometry(overrides');
    assert.ok(wrote > 0 && wrote < body.indexOf('/api/simulation/config'), name);
    assert.match(body.slice(wrote), /^await applyRunGeometry\(overrides, [^;]+\);\s+if \(!wrote\.ok\) \{ set\(\{ appliedSave: null \}\); return wrote; \}/, name);
  }
  for (const panel of ['DescentPanel', 'AutoOptimizePanel']) {
    const text = src(`components/sweep/${panel}.tsx`);
    assert.ok(!/await applyDescent(Best|Point)\([^)]*\);\s*setApplied\(true\)/.test(text), panel);
  }
});
