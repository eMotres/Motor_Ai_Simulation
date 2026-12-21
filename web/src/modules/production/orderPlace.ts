// The place window (owner 2026-12-16): one confirmation places the order, posts the message and sends the mail.  Pure, so it is tested without a browser.
import type { OrderPlacePreview } from './types';

/** Whether the mail can go with the typed To: the server's reasons are empty and there is an address. */
export const mailPossible = (pv: Pick<OrderPlacePreview, 'mail'>, to: string): boolean => pv.mail.can_send && to.trim() !== '';

/** The starting value of "Send the mail": yes when it can go and was not sent before (a second send is a choice, never a default). */
export const sendByDefault = (pv: Pick<OrderPlacePreview, 'mail'>): boolean =>
  mailPossible(pv, pv.mail.to ?? '') && pv.mail.previous_sends.length === 0;

/** What the one button does: place + message + mail, or place + message only (no address, mail off, or the mail cannot go). */
export const placeAction = (pv: Pick<OrderPlacePreview, 'mail'>, to: string, send: boolean): 'place_mail' | 'place_only' =>
  send && mailPossible(pv, to) ? 'place_mail' : 'place_only';
