import type { CadViewFiles } from '../../modules/development/projectCad';

export const isCadAccessRevoked = (error: unknown): boolean => {
  const status = (error as { status?: unknown })?.status;
  return status === 401 || status === 403 || status === 404;
};

/** Saving is allowed only for the current own design; a whole assembly is always display-only. */
export function mayStoreCad(o: { whole: boolean; origin: 'own' | 'whole' | 'unknown'; right: string; canSave: boolean }): boolean {
  return !o.whole && o.origin === 'own' && o.right === 'editing' && o.canSave;
}

/** Use this at the store callback so every turn and frame event checks the current document. */
export function guardedCadStore<T extends unknown[], R>(state: () => { whole: boolean; origin: 'own' | 'whole' | 'unknown'; right: string; canSave: boolean },
  store: (...args: T) => Promise<R>, refusal: () => string): (...args: T) => Promise<R> {
  return (...args) => mayStoreCad(state()) ? store(...args) : Promise.reject(new Error(refusal()));
}

/** Values still in parameter inputs count as unsaved before the editor reports a revision. */
export function hasTypedCadChanges(typed: Record<string, string>, parameters: ReadonlyArray<{ name: string; value: number | null }>): boolean {
  return Object.entries(typed).some(([name, value]) => value !== String(parameters.find((row) => row.name === name)?.value ?? ''));
}

export function chooseCadView(rows: ReadonlyArray<{ version: number; files: CadViewFiles }>) {
  const newest = rows[0] ?? null;
  const ready = rows.find((row) => row.files.state === 'done') ?? null;
  return { newest, ready };
}

/** A previous picture is only described as a failed fallback after the newest build actually failed. */
export function failedCadFallback(webShown: boolean, newest: { version: number; state: CadViewFiles['state'] } | null,
  shown: { version: number; state: CadViewFiles['state'] } | null): boolean {
  return webShown && !!newest && !!shown && shown.state === 'done' && shown.version < newest.version && newest.state === 'failed';
}

/** Stable, compact labels used by the assembly breadcrumb.  The server has
 * already removed parts the reader cannot open; do not make a second guess in
 * the client or expose an id in the control row. */
export function assemblyPartLabel(part: { title?: string; project_title?: string }, fallback = 'Part'): string {
  return String(part.title ?? '').trim() || String(part.project_title ?? '').trim() || fallback;
}

/** Resolve the next model while the old design and right are intact. */
export async function prepareCadNavigation<T>(load: () => Promise<T>, visible: (list: T) => boolean,
  mayLeave: () => Promise<boolean>): Promise<T | null> {
  const list = await load();
  if (!visible(list) || !(await mayLeave())) return null;
  return list;
}

/** Which version the editor has to open now: a number or null = nothing to do.
 *  Changed work in the editor is never replaced; a version that is already there is not opened twice. */
export function designToShow(o: { mayDesign: boolean; whole: boolean; right: string; rightVersion: number; pinnedVersion: number | null; newest: number; basedOn: number;
  unsaved: boolean }): number | null {
  if (!o.mayDesign || o.unsaved) return null;
  // Only mounting a model or link may open implicitly.  History selection and
  // returning to newest send their own explicit wishes from the page.
  return o.basedOn === 0 ? o.pinnedVersion ?? o.newest : null;
}

/** Editing begins on the newest version alone (owner 2026-12-29: a turn taken on an older picture blocks everybody and nothing can be stored).
 *  '' = it may begin; else why not: the newest version is still being opened, or an older one was chosen. */
export function editBlock(o: { waiting: boolean; shown: number; newest: number }): '' | 'preparing' | 'older' {
  if (o.waiting) return 'preparing';
  return o.shown > 0 && o.shown < o.newest ? 'older' : '';
}

/** An Edit press on an older or whole picture explicitly opens newest own bytes before taking the right. */
export function editVersionToOpen(o: { shown: number; newest: number; whole: boolean; history: boolean }): number | null {
  return o.whole || o.history || o.shown < o.newest ? o.newest : null;
}

/** A right-take response owns its version transition while the request is in flight. */
export function nextEditVersion(intent: number, newest: number, taking: boolean): number | null {
  return !taking && newest > intent ? newest : null;
}

/** The quick copy of a version will not come, or has been waited for long enough: the stored design itself is opened.  With an older version on the
 *  screen there is something to look at, an empty page waits a minute. */
export const EMPTY_WAIT_S = 60;
export const OLDER_WAIT_S = 300;
export function openWithoutCopy(o: { code: string; shown: number | null; seconds: number }): boolean {
  return o.code === 'packed_failed' || o.seconds >= (o.shown === null ? EMPTY_WAIT_S : OLDER_WAIT_S);
}


/** Readiness includes a finished copy and the documented stored-source fallbacks. */
export function copyOfferState(o: { ready: boolean; code: string; shown: number | null; seconds: number }): 'ready' | 'preparing' {
  return o.ready || o.code === 'whole_failed' || openWithoutCopy(o) ? 'ready' : 'preparing';
}

/** Projects that open with their main assembly each time, not with the model looked at last. */
const MAIN_CAD_MODELS: Readonly<Record<string, string>> = { cobot: 'prj-36c77f1558ade8c5', 'robomotor-gearbox': 'prj-6921e000a194448b' };

/** The model a project opens with when the address names none: its main assembly, then the one looked at last, then the first. */
export function openingCadModel<T extends { id: string }>(projectId: string, models: ReadonlyArray<T>, remembered: string | null): T | null {
  const main = Object.hasOwn(MAIN_CAD_MODELS, projectId) ? MAIN_CAD_MODELS[projectId] : null;
  return models.find((model) => model.id === main) ?? models.find((model) => model.id === remembered) ?? models[0] ?? null;
}

/** /projects/<id>/model3d?item=<model>[.v<version>] opens that model, and an older version of it, once (owner 2026-12-29: two versions to compare by link).
 *  A model the reader does not have in this project opens nothing special. */
export function linkedCadModel(item: string | undefined, models: ReadonlyArray<{ id: string }>): { id: string; version: number | null } | null {
  const match = /^(prj-[0-9a-f]{16})(?:\.v([1-9]\d{0,3}))?$/.exec(item ?? '');
  return match && models.some((model) => model.id === match[1]) ? { id: match[1], version: match[2] ? Number(match[2]) : null } : null;
}

/** The version named above the editor (owner 2026-12-29: "how do we know that I am editing the latest version?").  Behind = a newer one exists; the button
 *  that opens it stands there when the page does not open it by itself: an older version was chosen, or changed work stands in the editor. */
export function versionMark(o: { shown: number; newest: number; pinned: boolean; unsaved: boolean }): { behind: boolean; offerNewest: boolean } | null {
  if (o.shown <= 0) return null;
  const behind = o.shown < o.newest;
  return { behind, offerNewest: o.pinned || behind };
}

/** State for the single latest-version control.  A copy in flight is visible
 * immediately, but cannot replace the document until the person presses it. */
export function latestVersionAction(o: { shown: number; newest: number; copy: 'waiting' | 'building' | 'lost' | 'failed' | 'done' | null; sameVersionWhole?: boolean }): 'none' | 'preparing' | 'ready' {
  if (o.shown <= 0 || (o.newest <= o.shown && !o.sameVersionWhole)) return 'none';
  return o.copy === 'done' || o.copy === 'failed' ? 'ready' : 'preparing';
}

/** The parameters shown under the model (owner 2026-12-29: "hide the locked ones, they take much room"): the ones that can be changed, and the locked
 *  ones only when the reader opened them.  The number of locked ones stands on the line that opens them.  What the model works out itself is no input
 *  and stands with the locked ones; `locked` holds both. */
export function shownParameters<T extends { name: string }>(all: ReadonlyArray<T>, locked: ReadonlySet<string>, open: boolean): { shown: T[]; locked: number } {
  const closed = all.filter((one) => locked.has(one.name));
  return { shown: [...all.filter((one) => !locked.has(one.name)), ...(open ? closed : [])], locked: closed.length };
}
