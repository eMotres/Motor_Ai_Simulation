// node --test - the 3-D window is tall and not wide (owner 2026-12-01), the model re-fits when the window changes size, and every viewer frame uses the one rule.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..');       // web/src
const read = (...p) => readFileSync(path.join(root, ...p), 'utf8').replace(/\r\n/g, '\n');
let F = null;
try { F = await import('../frame.ts'); } catch { /* old Node */ }
const t = F ? test : test.skip;

t('at 1456x815 and at 1366x768 the frame is tall (>= 590 px), about square, and never a low wide band', () => {
  for (const [vw, vh] of [[1456, 815], [1366, 768]]) {
    const h = F.frameHeightPx(vh), w = F.frameWidthPx(vh, vw - 80);
    assert.ok(h >= 590 && h <= 0.8 * vh, `${vw}x${vh}: height ${h}`);
    assert.ok(w <= 1.15 * h && w >= 0.9 * h, `${vw}x${vh}: width ${w} for height ${h}`);
    assert.ok(w < vw - 80, 'narrower than the column: no horizontal scroll');
  }
});

t('a phone gets the whole column and at least 420 px of height; a huge screen is capped', () => {
  assert.equal(F.frameWidthPx(640, 360), 360);
  assert.ok(Math.abs(F.frameHeightPx(640) - 499.2) < 1e-6);
  assert.equal(F.frameHeightPx(300), 420);
  assert.equal(F.frameHeightPx(3000), 1100);
});

t('the CSS strings carry the same numbers as the functions', () => {
  assert.equal(F.FRAME_HEIGHT_CSS, 'clamp(420px, 78vh, 1100px)');
  assert.equal(F.FRAME_MAX_WIDTH_CSS, 'max(88vh, 640px)');
});

test('the project 3D model tab, the Production 3D tab and both project boxes use the one frame', () => {
  const prod = read('modules', 'production', 'components', 'Model3DTab.tsx');
  const proj = read('components', 'model3d', 'ProjectModel3D.tsx');
  assert.match(prod, /\.\.\.viewerFrameSx/);
  assert.equal((proj.match(/\.\.\.viewerFrameSx/g) ?? []).length, 2);
  assert.ok(!/height: \{ xs: 420, md: (620|640) \}/.test(prod + proj), 'no second fixed height left');
});

test('the viewer re-fits on a size change while the camera is untouched, and stops when the user moves it', () => {
  const mv = read('modules', 'viewer3d', 'internal', 'modelViewer.ts');
  assert.match(mv, /this\.pristine && this\.root && \(Math\.abs\(w - this\.fitW\)/);
  assert.match(mv, /c\.addEventListener\('start', \(\) => \{ this\.pristine = false; \}\)/);
  assert.match(mv, /this\.pristine = true; this\.fitW = /);
});
