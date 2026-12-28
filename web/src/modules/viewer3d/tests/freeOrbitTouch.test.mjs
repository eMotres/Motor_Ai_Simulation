// Two fingers on a 3-D view (owner 2026-12-28): spread = larger, together = pan, the finger that stays goes on turning without a jump.
import test from 'node:test';
import assert from 'node:assert/strict';
let O, T;
try { O = await import('../internal/freeOrbit.ts'); T = await import('three'); } catch { /* older Node, or no packages */ }
const t = O && T ? test : test.skip;

const view = (camera) => {
  const on = {};
  const dom = { style: {}, clientHeight: 400, addEventListener: (k, f) => { on[k] = f; }, removeEventListener: (k) => { delete on[k]; }, setPointerCapture() {}, releasePointerCapture() {} };
  const c = new O.FreeOrbitControls(camera, dom);
  const send = (type, id, x, y, more = {}) => on[type]({ pointerId: id, pointerType: 'touch', button: 0, shiftKey: false, clientX: x, clientY: y, ...more });
  return { c, dom, send };
};
const ortho = () => { const cam = new T.OrthographicCamera(-50, 50, 50, -50, 0.1, 1000); cam.position.set(0, 0, 100); cam.up.set(0, 1, 0); cam.lookAt(0, 0, 0); return cam; };

t('the browser leaves the fingers to the view', () => { assert.equal(view(ortho()).dom.style.touchAction, 'none'); });

t('spreading two fingers to twice the distance shows twice the size, without turning', () => {
  const cam = ortho(), { c, send } = view(cam), q = cam.quaternion.clone();
  send('pointerdown', 1, 100, 200); send('pointerdown', 2, 200, 200);
  assert.equal(c.pinched, true);
  send('pointermove', 1, 50, 200); send('pointermove', 2, 250, 200);
  assert.ok(Math.abs(cam.zoom - 2) < 1e-9, String(cam.zoom));
  assert.ok(cam.quaternion.angleTo(q) < 1e-9);
  assert.ok(c.target.length() < 1e-6 + 100 / 400 * 50, 'the middle stayed: only the way between the two moves was panned');
  send('pointermove', 1, 100, 200); send('pointermove', 2, 200, 200);
  assert.ok(Math.abs(cam.zoom - 1) < 1e-9);
});

t('a perspective camera comes nearer by the same factor', () => {
  const cam = new T.PerspectiveCamera(40, 1, 0.1, 1000); cam.position.set(0, 0, 100); cam.lookAt(0, 0, 0);
  const { c, send } = view(cam);
  send('pointerdown', 1, 100, 100); send('pointerdown', 2, 100, 200); send('pointermove', 2, 100, 300);
  assert.ok(Math.abs(cam.position.distanceTo(c.target) - 50) < 1e-6);
});

t('two fingers moving together pan', () => {
  const cam = ortho(), { c, send } = view(cam);
  send('pointerdown', 1, 100, 200); send('pointerdown', 2, 200, 200);
  send('pointermove', 1, 100, 240); send('pointermove', 2, 200, 240);
  assert.ok(Math.abs(c.target.y - 40 * 100 / 400) < 0.6, String(c.target.y));
});

t('the finger that stays turns on without a jump, and the next single touch is a tap again', () => {
  const cam = ortho(), { c, send } = view(cam);
  send('pointerdown', 1, 100, 200); send('pointerdown', 2, 300, 200);
  send('pointerup', 1, 100, 200);
  const q = cam.quaternion.clone();
  send('pointermove', 2, 300, 200);
  assert.ok(cam.quaternion.angleTo(q) < 1e-9);
  send('pointermove', 2, 340, 200);
  assert.ok(Math.abs(cam.quaternion.angleTo(q) - Math.PI * 40 / 400) < 1e-6);
  assert.equal(c.pinched, true);
  send('pointerup', 2, 340, 200);
  send('pointerdown', 3, 10, 10);
  assert.equal(c.pinched, false);
});

t('the mouse is as before', () => {
  const cam = ortho(), { c, send } = view(cam), q = cam.quaternion.clone(), m = { pointerType: 'mouse' };
  send('pointerdown', 1, 0, 0, m); send('pointermove', 1, 40, 0, m); send('pointerup', 1, 40, 0, m);
  assert.ok(Math.abs(cam.quaternion.angleTo(q) - Math.PI * 40 / 400) < 1e-6);
  assert.equal(c.pinched, false);
});
