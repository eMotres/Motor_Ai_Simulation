import assert from 'node:assert/strict';
import { test } from 'node:test';
import { advanceStartup, startupTimeoutMs, shouldRetryStartup } from '../editorLifecycle.ts';

test('startup retry policy is one attempt and uses the short post-download stall window', () => {
  assert.equal(startupTimeoutMs({ attempt: 1, downloadFinished: true, serviceWorkerControlled: false }), 45_000);
  assert.equal(startupTimeoutMs({ attempt: 1, downloadFinished: false, serviceWorkerControlled: false }), 120_000);
  assert.equal(startupTimeoutMs({ attempt: 1, downloadFinished: false, serviceWorkerControlled: true }), 45_000);
  assert.equal(startupTimeoutMs({ attempt: 2, downloadFinished: true, serviceWorkerControlled: true }), 120_000);
  assert.equal(shouldRetryStartup(1, true), true);
  assert.equal(shouldRetryStartup(1, false), false);
  assert.equal(shouldRetryStartup(2, true), false);
});

test('deadline follows late service worker control and real progress only', () => {
  let state = advanceStartup({ attempt: 1, now: 10_000, progressAt: 0, previous: null,
    current: null, downloadFinished: false, serviceWorkerControlled: false });
  assert.equal(state.deadline, 120_000);
  state = advanceStartup({ attempt: 1, now: 10_000, progressAt: state.progressAt, previous: null,
    current: null, downloadFinished: state.downloadFinished, serviceWorkerControlled: true });
  assert.equal(state.deadline, 45_000);
  state = advanceStartup({ attempt: 1, now: 20_000, progressAt: state.progressAt, previous: null,
    current: 50, downloadFinished: state.downloadFinished, serviceWorkerControlled: true });
  assert.equal(state.deadline, 65_000);
  state = advanceStartup({ attempt: 1, now: 40_000, progressAt: state.progressAt, previous: 50,
    current: 50, downloadFinished: state.downloadFinished, serviceWorkerControlled: true });
  assert.equal(state.deadline, 65_000);
  state = advanceStartup({ attempt: 1, now: 41_000, progressAt: state.progressAt, previous: 50,
    current: 100, downloadFinished: state.downloadFinished, serviceWorkerControlled: false });
  assert.equal(state.deadline, 86_000);
  assert.equal(state.downloadFinished, true);
  state = advanceStartup({ attempt: 2, now: 60_000, progressAt: state.progressAt, previous: 100,
    current: 100, downloadFinished: state.downloadFinished, serviceWorkerControlled: false });
  assert.equal(state.deadline, 161_000);
});
