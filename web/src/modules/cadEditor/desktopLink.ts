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

/** Only the Windows computer has the helper; a model that is put together from other models is not one file, so it stays on the page. */
export function offersDesktop(o: { canEdit: boolean; modelId: string | undefined; parts: number; whole: boolean; userAgent: string }): boolean {
  return o.canEdit && !!o.modelId && desktopAddress(o.modelId) !== null && o.parts === 0 && !o.whole && /Windows NT/.test(o.userAgent);
}
