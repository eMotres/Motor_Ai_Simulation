// An account with no motor open: the viewer draws nothing instead of the machine its workspace started on.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('../UnifiedActiveMotorScene.tsx', import.meta.url), 'utf8');

test('no motor: the scene is not mounted, so it asks the server for no shape', () => {
  const outer = src.slice(src.indexOf('const UnifiedActiveMotorScene'), src.indexOf('const Scene'));
  assert.match(outer, /geometry === null/);
  assert.match(outer, /status === 'loading'/);                      // a motor still being restored keeps the scene
  assert.match(outer, /noMotor && !restoring \? null : <Scene/);
  assert.doesNotMatch(outer, /useActiveViewerAdapter/);             // the hook that fetches stays inside
});
