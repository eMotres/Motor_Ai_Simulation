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
  if (o.pinnedVersion !== null) return o.basedOn === o.pinnedVersion ? null : o.pinnedVersion;
  const wanted = Math.max(o.newest, o.right === 'editing' ? o.rightVersion : 0);
  return wanted > o.basedOn ? wanted : null;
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
  return { behind, offerNewest: o.pinned || (behind && o.unsaved) };
}

/** The parameters shown under the model (owner 2026-12-29: "hide the locked ones, they take much room"): the ones that can be changed, and the locked
 *  ones only when the reader opened them.  The number of locked ones stands on the line that opens them. */
export function shownParameters<T extends { name: string }>(all: ReadonlyArray<T>, locked: ReadonlySet<string>, open: boolean): { shown: T[]; locked: number } {
  const closed = all.filter((one) => locked.has(one.name));
  return { shown: [...all.filter((one) => !locked.has(one.name)), ...(open ? closed : [])], locked: closed.length };
}
