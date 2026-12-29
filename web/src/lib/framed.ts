/** The application inside another MOTRES site's frame (owner 2026-12-23: the whole project opens beside the chat).
 *
 *  Pure (no React; `window` only behind guards): `node --test` imports this file.  Three lists decide what a framed page may do, and all
 *  three are closed by default: a page, an address or a write that is not listed here opens in a tab of its own.  Adding something to a
 *  list is a decision, held by lib/__tests__/framed.test.mjs.
 *
 *  - FRAMED_TABS: the pages of the app the frame shows;
 *  - framedAddress: the addresses it may be opened (and reloaded) on, the same ones deploy/nginx.conf lets the chat frame;
 *  - FRAMED_WRITES: the requests that change something.  Reading is never limited: the frame shows exactly what the visitor's own
 *    session shows in a tab, and the server decides that.  The list GRANTS NOTHING either, it only takes away. */
import { parseAppLink } from './appLink.ts';

/** Is this page shown inside a frame?  A window that will not tell is treated as framed. */
export function isFramed(): boolean {
  if (typeof window === 'undefined') return false;
  try { return window.self !== window.top; } catch { return true; }
}

export const FRAMED_TABS = ['development', 'compare', 'production'] as const;
/** The page a framed app starts on and falls back to */
export const FRAMED_HOME_TAB = 'development';
/** The tab an address opens on: a production on its own page, everything else on the project */
export const framedStartTab = (pathname: string): string => (/^\/production\//.test(pathname) ? 'production' : FRAMED_HOME_TAB);
export const framedTabAllowed = (tab: unknown): boolean => typeof tab === 'string' && (FRAMED_TABS as readonly string[]).includes(tab);

/** May the frame stand on this address?  One project (any of its views) or one production; never a list, a landing page or an account page. */
export function framedAddress(pathname: string, search = ''): boolean {
  const kind = parseAppLink(pathname, search)?.kind;
  return kind === 'project' || kind === 'production';
}

const PROJECT = '/api/projects/[^/]+';
const PRODUCTION = '/api/production/[^/]+/[^/]+';
const at = (path: string) => new RegExp(`^${path}/?$`);

/** Everything a framed page may write: filling in a specification, notes and messages, documents, the working tables of a production.
 *  Not here, so in a tab of its own: who sees a document, submitting, ordering, approving, releasing, deleting, members and rights, prices, agreements, the
 *  account, administration, the catalog and every calculation. */
export const FRAMED_WRITES: ReadonlyArray<readonly [method: string, path: RegExp]> = [
  // one project
  ['PUT', at(`${PROJECT}/spec`)],
  ['PUT', at(`${PROJECT}/type-spec`)],
  ['PUT', at(`${PROJECT}/controller-(?:spec|sim)`)],
  ['POST', at(`${PROJECT}/spec/assistant`)],
  ['POST', at(`${PROJECT}/spec/proposals/[^/]+/(?:apply|undo|dismiss)`)],
  ['POST', at(`${PROJECT}/thread`)],
  ['POST', at(`${PROJECT}/thread/read`)],
  ['POST', at(`${PROJECT}/thread/[^/]+/resolve`)],
  ['PATCH', at(`${PROJECT}/motors/note`)],
  ['POST', at(`${PROJECT}/documents`)],
  ['PUT', at(`${PROJECT}/schemas/[^/]+`)],
  // the editor stands beside the chat (owner 2026-12-28): the turn to write and a draft; publishing and showing a model elsewhere are not here
  ['POST', at(`${PROJECT}/cad/models`)],
  ['PUT', at(`${PROJECT}/cad/models/[^/]+`)],
  ['PATCH', at(`${PROJECT}/cad/models/[^/]+`)], // administrator's model visibility menu
  ['POST', at(`${PROJECT}/cad/models/[^/]+/right(?:/release)?`)],
  // opening a saved version (its copy with finished bodies) and keeping the places of an assembly's parts
  ['POST', at(`${PROJECT}/cad/models/[^/]+/versions/[0-9]+/packed`)],
  ['POST', at(`${PROJECT}/cad/models/[^/]+/versions/[0-9]+/whole`)],
  ['PUT', at(`${PROJECT}/cad/models/[^/]+/parts`)],
  // one production
  ['POST', at(`/api/model3d/[^/]+/[^/]+/model\\.step/subset`)],
  ['POST', at(`${PRODUCTION}/revisions/preview`)],
  ['POST', at(`${PRODUCTION}/bom/import`)],
  ['PUT', at(`${PRODUCTION}/bom`)],
  ['POST', at(`${PRODUCTION}/parts`)],
  ['PATCH', at(`${PRODUCTION}/parts/[^/]+`)],
  ['PUT', at(`${PRODUCTION}/schedule`)],
  ['POST', at(`${PRODUCTION}/schedule/baseline`)],
  ['PUT', at(`${PRODUCTION}/(?:assembly_process|process|checklist)`)],
  ['POST', at(`${PRODUCTION}/assembly_process/template`)],
  ['POST', at(`${PRODUCTION}/assembly/default`)],
  ['POST', at(`${PRODUCTION}/documents`)],
  ['POST', at(`${PRODUCTION}/threads`)],
  ['POST', at(`${PRODUCTION}/threads/[^/]+/(?:read|messages)`)],
  ['PUT', at(`${PRODUCTION}/threads/[^/]+/messages/[^/]+/state`)],
  ['POST', at(`${PRODUCTION}/translate/(?:retry|confirm)`)],
  // the session is in use, and which motor this account has open
  ['POST', at('/api/(?:activity|auth)/heartbeat')],
  ['PUT', at('/api/me/last_motor')],
];

/** Writes the app sends by itself (remembered settings, the shared machine): refused like the rest, without a word to the reader. */
const QUIET: readonly RegExp[] = [
  /^\/api\/(?:sweep|mesh|geometry|simulation|winding|presets|settings|panel[-_]settings|optimization|optimizable|analytics|landing)(?:\/|$)/,
  /^\/api\/me\/(?!name(?:\/|$))/,
  /^\/api\/family\/(?:deactivate|activate|cancel_running)\/?$/,
];

const READS = ['GET', 'HEAD', 'OPTIONS'];

/** May a framed page send this request?  `pathname` without host and query, as sent. */
export function framedWriteAllowed(method: string | undefined, pathname: string): boolean {
  const m = (method || 'GET').toUpperCase();
  if (READS.includes(m)) return true;
  if (/%2f|%5c|\\|\/\.{1,2}(?:\/|$)|\/%2e/i.test(pathname)) return false;    // one spelling of a path only
  return FRAMED_WRITES.some(([want, path]) => want === m && path.test(pathname));
}

export const framedWriteQuiet = (pathname: string): boolean => QUIET.some((q) => q.test(pathname));

// -- "this opens in a tab of its own" ---------------------------------------------------------------------------------------------------

export const OWN_TAB_EVENT = 'framed-own-tab';
export interface OwnTabDetail { href: string }

/** The address of the page the frame shows now, for a link that opens it in a tab of its own. */
export function ownTabHref(): string {
  try { return `/${window.location.pathname.replace(/^\/+/, '')}${window.location.search}`; } catch { return '/'; }
}

/** Browser storage of a remembered place: inside the frame its own, so that the ordinary tabs of this browser keep theirs.  May throw, like the storages. */
export const placeStorage = (): Storage => (isFramed() ? window.sessionStorage : window.localStorage);

/** Keep the address bar of the frame on what it shows, so that a reload comes back to it: every framed page calls this instead of leaving
 *  the address at the root, which the frame may not open.  Outside a frame, or for an address it does not have, nothing happens. */
export function showFramedAddress(path: string | null): void {
  if (!path || !isFramed()) return;
  tellFrameHost(path);
  try {
    const [pathname, query = ''] = path.split('?');
    if (!framedAddress(pathname, query ? `?${query}` : '')) return;
    if (path !== window.location.pathname + window.location.search) window.history.replaceState(window.history.state, '', path);
  } catch { /* no history API */ }
}

/** The one site that may frame the app (deploy/nginx.conf, frame-ancestors) */
export const FRAME_HOST = 'https://chat.aerostator.com';
const registeredHosts = new WeakSet<object>();
let answeredPath: string | null = null;

/** A remounted page must not duplicate the navigation acknowledgement. */
export function suppressFrameAnnouncement(path: string): void { answeredPath = framedReportPath(path); }

/** Chat contract names the project or production, with one optional model view. */
export function framedReportPath(path: string): string | null {
  const pathname = path.split('?')[0];
  if (!framedAddress(pathname)) return null;
  const project = /^\/projects\/([^/?#]+)(?:\/(model3d))?(?:\/|$)/.exec(pathname);
  const production = /^\/production\/([^/?#]+)\/([^/?#]+)(?:\/|$)/.exec(pathname);
  const canonical = project ? `/projects/${project[1]}${project[2] ? '/model3d' : ''}`
    : production ? `/production/${production[1]}/${production[2]}` : null;
  if (!canonical) return null;
  try {
    for (const part of canonical.slice(1).split('/')) {
      const decoded = decodeURIComponent(part);
      if (!decoded || decoded === '.' || decoded === '..' || /[\\/\u0000-\u001f]/.test(decoded)) return null;
    }
  } catch { return null; }
  return canonical;
}

/** Register even when the page has not selected a project yet; child pages may register first. */
export function registerFrameHost(path: string): void {
  try { if (!registeredHosts.has(window.parent)) tellFrameHost(path); } catch { /* no parent */ }
}

/** Strict route accepted from the chat host for in-place navigation. */
export function framedIncomingPath(event: { origin?: unknown; source?: unknown; data?: unknown }, parent: unknown = typeof window === 'undefined' ? null : window.parent): string | null {
  if (event.origin !== FRAME_HOST || event.source !== parent || !event.data || typeof event.data !== 'object') return null;
  const path = (event.data as { aerostatorOpen?: unknown }).aerostatorOpen;
  if (typeof path !== 'string' || !/^\/(?:projects\/[^/?#]+(?:\/model3d)?|production\/[^/?#]+\/[^/?#]+)$/.test(path)) return null;
  try {
    for (const part of path.slice(1).split('/')) {
      const decoded = decodeURIComponent(part);
      if (!decoded || decoded === '.' || decoded === '..' || /[\\/\u0000-\u001f]/.test(decoded)) return null;
    }
  } catch { return null; }
  if (!framedAddress(path)) return null;
  return path;
}

/** Tell the chat which page its window shows now, so that its menu names that page and not the one it opened (owner 2026-12-29).  The address
 *  only, never a title: the chat knows the names its reader may see.  The browser hands the message to FRAME_HOST and to nobody else. */
export function tellFrameHost(path: string | null): void {
  if (!path || !isFramed()) return;
  const pathname = framedReportPath(path);
  if (!pathname) return;
  if (answeredPath === pathname) return;
  answeredPath = null;
  try {
    const parent = window.parent;
    parent.postMessage({ aerostatorPage: pathname, opens: true }, FRAME_HOST);
    registeredHosts.add(parent);
  } catch { /* no such parent */ }
}

/** Say that this action opens in a tab of its own, with the link (components/common/FramedShell).  Never a redirect of the frame. */
export function offerOwnTab(href: string = ownTabHref()): void {
  try { window.dispatchEvent(new CustomEvent<OwnTabDetail>(OWN_TAB_EVENT, { detail: { href } })); } catch { /* no window */ }
}

/** The request layer's one question: the answer a framed page gets instead of sending `method url`, or null = send it. */
export function framedRefusal(method: string | undefined, url: string): Response | null {
  if (!isFramed()) return null;
  let path = '';
  try { path = new URL(url, window.location.href).pathname; } catch { return null; }
  if (framedWriteAllowed(method, path)) return null;
  if (!framedWriteQuiet(path)) offerOwnTab();
  return new Response(JSON.stringify({ detail: 'This action opens in a tab of its own.', reason: 'framed' }),
    { status: 403, headers: { 'Content-Type': 'application/json' } });
}
