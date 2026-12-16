import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mailPossible, placeAction, sendByDefault } from '../orderPlace.ts';

const pv = (over = {}) => ({ mail: { can_send: true, to: 'sales@supplier.example.com', previous_sends: [], ...over } });

test('the mail goes only when the server allows it and there is an address', () => {
  assert.equal(mailPossible(pv(), 'sales@supplier.example.com'), true);
  assert.equal(mailPossible(pv(), '  '), false);
  assert.equal(mailPossible(pv({ can_send: false }), 'sales@supplier.example.com'), false);
});

test('send by default only for a first send with an address', () => {
  assert.equal(sendByDefault(pv()), true);
  assert.equal(sendByDefault(pv({ to: null })), false);
  assert.equal(sendByDefault(pv({ previous_sends: [{ at: '2026-12-15' }] })), false);
  assert.equal(sendByDefault(pv({ can_send: false })), false);
});

test('the one button: with the mail or without it, never a mail that cannot go', () => {
  assert.equal(placeAction(pv(), 'sales@supplier.example.com', true), 'place_mail');
  assert.equal(placeAction(pv(), 'sales@supplier.example.com', false), 'place_only');
  assert.equal(placeAction(pv({ to: null }), '', true), 'place_only');
  assert.equal(placeAction(pv({ can_send: false }), 'x@y.example.com', true), 'place_only');
});
