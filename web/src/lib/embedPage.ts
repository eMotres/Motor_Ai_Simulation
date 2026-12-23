/** The read-only project page another MOTRES site shows in a frame (/embed/project/<id>; owner 2026-12-23: the project opens beside the
 *  chat).  Pure (no React, no window): `node --test` imports this file.  Only this address may be framed (deploy/nginx.conf), and the
 *  link GRANTS NOTHING: the page reads the project with the visitor's own session and the server decides what is in the answers. */
const EMBED = /^\/embed\/project\/([a-z0-9]+(?:-[a-z0-9]+)*)\/?$/;

/** Any address the server lets another site frame.  The app itself must never render on one, whatever stands after the prefix. */
export const isEmbedPath = (pathname: unknown): boolean => typeof pathname === 'string' && /^\/embed(?:\/|$)/i.test(pathname);

/** The project id of an embed address, or null for any other address. */
export function embedProjectId(pathname: unknown): string | null {
  if (typeof pathname !== 'string') return null;
  const id = EMBED.exec(pathname)?.[1];
  return id && id.length <= 64 ? id : null;
}

/** Signed in, signed out or changed account in another tab: the page must start again with the session the browser holds now. */
export const sessionMoved = (shown: string | null | undefined, stored: string | null | undefined): boolean =>
  (shown || '').toLowerCase() !== (stored || '').toLowerCase();
