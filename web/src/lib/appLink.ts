/** Deep links into the app and how they survive sign-in (owner 2026-10-26: a link from an activity e-mail must open THAT page
 *  right after sign-in).
 *
 *  Pure (no React, no window): `node --test` imports this file.  The shapes mirror the server's allow-list
 *  (`return_path.safe_app_path`, tests/test_production_share_link.py): the server re-validates everything it is given; this file
 *  decides what the browser parses from the address bar, hands to the sign-up (`next`) and remembers across a sign-in.
 *
 *    /production/<die>/<config>                         the production
 *    /production/<die>/<config>/<tab>[?item=<id>]       one of its tabs (bom, 3d, tooling, assembly, timeline, documents,
 *                                                       discussion, proposals, changes, ...); documents also take since= / ids=
 *    /projects/<id>[/<view>][?die=&config=&item=]       a development project, a view (specification, motors, messages, notes, ...),
 *                                                       a motor step (die + config)
 *    /projects/<id>/configure?die=&config=              that motor of the project in Configure
 *
 *  ONLY same-origin relative paths of these shapes are ever accepted or produced - never a URL, never `//host` (no open redirect).
 *  A link GRANTS NOTHING: the app asks the server who the caller is after sign-in. */
import { parseProductionLink, validDay, knownQueryLength, MAX_LINK_IDS } from './productionLink.ts';

export const PRODUCTION_TABS = ['bom', '3d', 'tooling', 'assembly', 'timeline', 'documents', 'discussion', 'proposals', 'changes', 'tests', 'specification', 'orders',
  'quotes', 'certification', 'checklist'] as const;
export type ProductionTabId = (typeof PRODUCTION_TABS)[number];
export const PROJECT_VIEWS = ['specification', 'schemas', 'motors', 'strength', 'messages', 'notes', 'documents', 'configure', 'production', 'quote', 'cost', 'model3d', 'machining',
  'contract', 'certification'] as const;
export type ProjectViewId = (typeof PROJECT_VIEWS)[number];

export type AppLink =
  | { kind: 'new'; zh: boolean; handoff?: string }
  | { kind: 'production'; die: string; config: string; tab?: ProductionTabId; item?: string; since?: string; ids?: string[]; invalidIds?: true }
  | { kind: 'project'; id: string; view?: ProjectViewId; die?: string; config?: string; item?: string };

const SEG = /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$/;
const PROJECT_ID = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const ITEM = /^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$/;
const HANDOFF = /^[A-Za-z0-9_-]{16,64}$/;
const MAX_LEN = 280;

const goodName = (s: string) => SEG.test(s) && !s.includes('..');

/** Parse the address bar (`pathname` + `search`); null when it is not an app link.  Unknown query keys (`signin`, `verify`, ...) are ignored. */
export function parseAppLink(pathname: string, search = ''): AppLink | null {
  if (typeof pathname !== 'string' || typeof search !== 'string' || pathname.length + knownQueryLength(search, ['item', 'since', 'die', 'config', 'new', 'handoff']) > MAX_LEN) return null;
  if (/[\u0000-\u001f\u007f\\]/.test(pathname + search) || pathname.startsWith('//')) return null;
  const q = new URLSearchParams(search);
  const item = q.get('item');
  if (item !== null && !ITEM.test(item)) return null;

  // /projects?new=spec (and under /zh-cn/): the "describe your motor" link of the launch mail; with &handoff=<token> the values the
  // assistant gathered for a visitor (owner 2026-11-11): after the sign-up the specification is created with them
  const fresh = /^(\/zh-cn)?\/projects\/?$/i.exec(pathname);
  if (fresh) {
    if (q.get('new') !== 'spec') return null;
    const handoff = q.get('handoff');
    return { kind: 'new', zh: !!fresh[1], ...(handoff && HANDOFF.test(handoff) ? { handoff } : {}) };
  }

  const prod =/^\/production\/([^/]+)\/([^/]+)(?:\/([a-z0-9]+))?\/?$/.exec(pathname);   // a tab may hold a digit: '3d'
  if (prod) {
    const tab = prod[3];
    if (tab !== undefined && !(PRODUCTION_TABS as readonly string[]).includes(tab)) return null;
    if (tab === 'documents') {
      const link = parseProductionLink(pathname, search);
      if (!link) return null;
      return { kind: 'production', die: link.die, config: link.config, tab: 'documents', ...(link.since ? { since: link.since } : {}),
        ...(link.ids ? { ids: link.ids } : {}), ...(link.invalidIds ? { invalidIds: true as const } : {}), ...(item ? { item } : {}) };
    }
    if (q.has('since') || q.has('ids')) return null;                // those belong to the documents tab only
    let die: string; let config: string;
    try { die = decodeURIComponent(prod[1]); config = decodeURIComponent(prod[2]); } catch { return null; }
    if (!goodName(die) || !goodName(config)) return null;
    return { kind: 'production', die, config, ...(tab ? { tab: tab as ProductionTabId } : {}), ...(item ? { item } : {}) };
  }

  const proj = /^\/projects\/([^/]+)(?:\/([a-z0-9]+))?\/?$/.exec(pathname);
  if (proj) {
    const id = proj[1];
    if (id.length > 64 || !PROJECT_ID.test(id)) return null;
    const view = proj[2];
    if (view !== undefined && !(PROJECT_VIEWS as readonly string[]).includes(view)) return null;
    const die = q.get('die'); const config = q.get('config');
    if ((die === null) !== (config === null)) return null;         // a motor step needs both
    if (die !== null && config !== null && (!goodName(die) || !goodName(config))) return null;
    return { kind: 'project', id, ...(view ? { view: view as ProjectViewId } : {}),
      ...(die !== null && config !== null ? { die, config } : {}), ...(item ? { item } : {}) };
  }
  return null;
}

/** The canonical path (+ query) of a link; null when a part is not valid. */
export function appLinkPath(link: AppLink): string | null {
  if (link.kind === 'new') return `${link.zh ? '/zh-cn' : ''}/projects?new=spec${link.handoff && HANDOFF.test(link.handoff) ? `&handoff=${link.handoff}` : ''}`;
  if (link.kind === 'project') {
    if (!PROJECT_ID.test(link.id) || link.id.length > 64) return null;
    if (link.view && !(PROJECT_VIEWS as readonly string[]).includes(link.view)) return null;
    const q: string[] = [];
    if (link.die || link.config) {
      if (!link.die || !link.config || !goodName(link.die) || !goodName(link.config)) return null;
      q.push(`die=${encodeURIComponent(link.die)}`, `config=${encodeURIComponent(link.config)}`);
    }
    if (link.item) { if (!ITEM.test(link.item)) return null; q.push(`item=${link.item}`); }
    return `/projects/${link.id}${link.view ? `/${link.view}` : ''}${q.length ? `?${q.join('&')}` : ''}`;
  }
  if (!goodName(link.die) || !goodName(link.config)) return null;
  if (link.tab && !(PRODUCTION_TABS as readonly string[]).includes(link.tab)) return null;
  if ((link.since || link.ids?.length) && link.tab !== 'documents') return null;
  const q: string[] = [];
  if (link.since) { if (!validDay(link.since)) return null; q.push(`since=${link.since}`); }
  if (link.ids?.length) {
    if (link.ids.length > MAX_LINK_IDS || !link.ids.every((i) => /^[A-Za-z0-9_-]{1,40}$/.test(i))) return null;
    q.push(`ids=${link.ids.join(',')}`);
  }
  if (link.item) { if (!ITEM.test(link.item)) return null; q.push(`item=${link.item}`); }
  const base = `/production/${encodeURIComponent(link.die)}/${encodeURIComponent(link.config)}${link.tab ? `/${link.tab}` : ''}`;
  return q.length ? `${base}?${q.join('&')}` : base;
}

/** Is this address-bar path an app link at all (cheap test for the sign-in dialog and the router)? */
export function isAppLinkPath(pathname: string, search = ''): boolean {
  if (/^(\/zh-cn)?\/projects\/?$/i.test(pathname)) return new URLSearchParams(search).get('new') === 'spec';
  return /^\/(production\/[^/]+\/[^/]+(\/[a-z0-9]+)?|projects\/[^/]+(\/[a-z0-9]+)?)\/?$/.test(pathname);
}

/** What the Projects page does with a `/projects?new=spec` link (owner 2026-11-11): every account gets the New project dialog; a
 *  customer account then lands, after Create, on the new project's specification with the assistant open in fill mode; a staff
 *  account (which manages projects itself) just gets the dialog.  The link is consumed once: the address bar is set to
 *  `consumeTo`, so Back / reload never creates a second project. */
export function newProjectIntent(link: AppLink | null, staff: boolean): { openDialog: boolean; openSpecAfterCreate: boolean; consumeTo: string; handoff?: string } | null {
  if (!link || link.kind !== 'new') return null;
  // the assistant's hand-off (owner 2026-11-11): no dialog - the project is created with the gathered values and opens at once
  if (link.handoff) return { openDialog: false, openSpecAfterCreate: true, consumeTo: '/', handoff: link.handoff };
  return { openDialog: true, openSpecAfterCreate: !staff, consumeTo: '/' };
}

/** The path to hand to the sign-up (`next`) when the visitor is on a valid link right now; undefined otherwise. */
export function appLinkReturnPath(pathname: string, search = ''): string | undefined {
  const link = parseAppLink(pathname, search);
  return link ? appLinkPath(link) ?? undefined : undefined;
}

/** Same-origin relative path -> canonical link path, anything else (a URL, `//host`, `javascript:`, an unknown route) -> null. */
export function safeReturnTarget(raw: unknown): string | null {
  if (typeof raw !== 'string' || !raw.startsWith('/') || raw.startsWith('//')) return null;
  let u: URL;
  try { u = new URL(raw, 'http://app.invalid'); } catch { return null; }
  if (u.origin !== 'http://app.invalid') return null;
  const link = parseAppLink(u.pathname, u.search);
  return link ? appLinkPath(link) : null;
}

// -- the target that must survive a sign-in -------------------------------------------------------------------------------------------

export const RETURN_KEY = 'app.returnTo.v1';
export interface TargetStorage { getItem(k: string): string | null; setItem(k: string, v: string): void; removeItem(k: string): void }

/** A signed-out visitor landed on an app link: remember the canonical target for after the sign-in (tab-local storage; every
 *  access guarded - a blocked storage just means the address bar has to carry the link, which it does). */
export function rememberReturnTo(storage: TargetStorage | null | undefined, pathname: string, search = ''): string | null {
  const target = appLinkReturnPath(pathname, search) ?? null;
  if (!target || !storage) return target;
  try { storage.setItem(RETURN_KEY, target); } catch { /* storage blocked */ }
  return target;
}

/** The remembered target (re-validated: storage is data, not trust), consumed. */
export function takeReturnTo(storage: TargetStorage | null | undefined): string | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(RETURN_KEY);
    storage.removeItem(RETURN_KEY);
    return safeReturnTarget(raw);
  } catch { return null; }
}

/** What to do right after a sign-in: where must the address bar point so the app opens the remembered page?
 *  null = leave it (it already is an app link, or nothing was remembered). */
export function addressAfterSignIn(currentPathname: string, currentSearch: string, remembered: string | null): string | null {
  if (parseAppLink(currentPathname, currentSearch)) return null;     // the link is still in the bar: nothing to restore
  return safeReturnTarget(remembered);
}

/** The module a BARE module address names (owner 2026-12-04: "the URL wins"): `/projects` and `/production` (also `/zh-cn/projects`, a trailing slash) with nothing after
 *  them.  Such an address shows that module's LIST: the restored last place (the open tab, the open project, the open production) applies only to the bare root `/`.
 *  `/projects?new=spec` is a link of its own (see `parseAppLink`) and is not bare.  A longer path (`/projects/<id>`, `/production/<die>/<config>`) is a deep link. */
export function bareModule(pathname: string, search = ''): 'development' | 'production' | null {
  if (typeof pathname !== 'string') return null;
  if (/^(\/zh-cn)?\/projects\/?$/i.test(pathname)) return new URLSearchParams(search).get('new') === 'spec' ? null : 'development';
  if (/^\/production\/?$/i.test(pathname)) return 'production';
  return null;
}

/** The bare module address this page load was opened with, read once when the page starts (the address bar is reset to `/` after it is used).  A module's own
 *  restore of "where I was" asks `takeBareAtLoad(module)` first: true once when the load named that module's list, so the list shows and nothing is restored. */
const bareAtLoad: { development: boolean; production: boolean } = { development: false, production: false };
try { const m = typeof window !== 'undefined' ? bareModule(window.location.pathname, window.location.search) : null; if (m) bareAtLoad[m] = true; } catch { /* no window */ }
export function takeBareAtLoad(module: 'development' | 'production'): boolean {
  const was = bareAtLoad[module];
  bareAtLoad[module] = false;
  return was;
}

/** Like `takeBareAtLoad`, but it does not use the flag up: a page that may be mounted more than once while the page loads (the lazy Production tab is built, dropped
 *  and built again around sign-in) asks every time and calls `clearBareAtLoad` itself once the reader has chosen something. */
export const peekBareAtLoad = (module: 'development' | 'production'): boolean => bareAtLoad[module];
export const clearBareAtLoad = (module: 'development' | 'production'): void => { bareAtLoad[module] = false; };
