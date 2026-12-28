// Beside the chat the next room's project opens on the view that was open (owner 2026-12-28).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { framedKeptView } from '../viewState.ts';

test('only the views one looks at are kept from room to room', () => {
  for (const v of ['model3d', 'schemas', 'documents', 'motors']) assert.equal(framedKeptView(v), v);
  for (const v of ['specification', 'messages', 'notes', 'contract', 'certification', 'other', '', null, 3, {}]) assert.equal(framedKeptView(v), null);
});

test('the page keeps the view only inside a frame, and reads it after the address has had its say', () => {
  const page = readFileSync(new URL('../components/DevelopmentPage.tsx', import.meta.url), 'utf8');
  const write = page.indexOf('writeView(FRAMED_VIEW_KEY, view)'), read = page.indexOf('readView(FRAMED_VIEW_KEY, framedKeptView)');
  assert.ok(write > 0 && read > write, 'the write stands before the link effect, or it would overwrite what that effect reads');
  assert.match(page.slice(write - 90, write), /isFramed\(\) && selected && spec && !linkTarget\.current/);
  assert.match(page.slice(read - 260, read), /link\.view\) \?\? \(link\.die \? 'motors' : \(isFramed\(\)/);
});
