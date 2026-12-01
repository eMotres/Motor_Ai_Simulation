// node --test - the direct link /flight opens the Flight tab (not the last used tab).
import test from 'node:test';
import assert from 'node:assert/strict';

let F = null; let M = null;
try { F = await import('../flightRoute.ts'); M = await import('../simulationsMenu.ts'); } catch { /* old Node */ }
const t = F ? test : test.skip;

t('/flight and ?tab=flight select the Flight tab', () => {
  for (const u of ['https://aerostator.com/flight', 'https://aerostator.com/flight/', '/FLIGHT', 'https://x.test/?tab=flight', 'https://x.test/?tab=Flight&a=1', 'https://x.test/flight?x=1#h'])
    assert.equal(F.isFlightRoute(u), true, u);
});
t('other addresses do not', () => {
  for (const u of ['https://x.test/', '/gears', '/flights', '/flight/extra', '?tab=gears', '/production/flight'])
    assert.equal(F.isFlightRoute(u), false, u);
});
t('Flight is a Simulations member, so the bar shows Simulations', () => {
  assert.equal(M.isSimulationTab('flight'), true);
  assert.equal(M.barValue('flight'), 'simulations');
});
