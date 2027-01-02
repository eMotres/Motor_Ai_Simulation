/** The button "Open in SolidCraft": one model in the desktop program, with the same file as the page and the agents (owner 1 January 2027).
 *  The address is answered by a small helper on the person's own computer; it takes the newest version and stores every save as a new one.
 *  The address carries the model's id only: no key, no ticket, no name.  Without the helper the browser simply does nothing. */
export const DESKTOP_SCHEME = 'aerostator-solidcraft';

export function desktopAddress(modelId: string): string | null {
  return /^prj-[0-9a-f]{16}$/.test(modelId) ? `${DESKTOP_SCHEME}:${modelId}` : null;
}

/** Beside the chat the page stands in a frame, and the chat's rule `frame-src` silently stops a program from being started there, through the
 *  frame itself and through the top window (tried with its own header, 1 January 2027).  A window of its own asks; Chrome closes it again. */
export const desktopTarget = (framed: boolean): '_blank' | '_top' => (framed ? '_blank' : '_top');

/** Only the Windows computer has the helper.  An assembly opens too (owner 2 January 2027): its file holds its own parts, the linked models stay
 *  linked on the server when it is saved, and `desktopTip` says that they are edited in their own models. */
export function offersDesktop(o: { canEdit: boolean; modelId: string | undefined; userAgent: string }): boolean {
  return o.canEdit && !!o.modelId && desktopAddress(o.modelId) !== null && /Windows NT/.test(o.userAgent);
}

export const desktopTip = (parts: number): 'cad.desktopTip' | 'cad.desktopTipParts' => (parts > 0 ? 'cad.desktopTipParts' : 'cad.desktopTip');
