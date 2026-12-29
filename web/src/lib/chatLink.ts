/** The link "Chat" of a project or a production (owner 2026-12-29: the factory asked whether production has a way into the chat).
 *
 *  Pure: `node --test` imports this file.  It names only what the page itself is: a production never names its project, whose id may carry a
 *  customer's name.  The chat finds the room among those its reader is in; none = it opens as ever.  A link grants nothing. */
export const CHAT_URL = 'https://chat.aerostator.com';

export type ChatPlace = { project: string } | { die: string; config: string };

export function chatHref(place: ChatPlace): string {
  return 'project' in place ? `${CHAT_URL}/#project=${encodeURIComponent(place.project)}`
    : `${CHAT_URL}/#production=${encodeURIComponent(place.die)}/${encodeURIComponent(place.config)}`;
}
