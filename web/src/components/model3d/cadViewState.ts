import type { CadViewFiles } from '../../modules/development/projectCad';

export const isCadAccessRevoked = (error: unknown): boolean => {
  const status = (error as { status?: unknown })?.status;
  return status === 401 || status === 403 || status === 404;
};

/** Values still in parameter inputs count as unsaved before the editor reports a revision. */
export function hasTypedCadChanges(typed: Record<string, string>, parameters: ReadonlyArray<{ name: string; value: number | null }>): boolean {
  return Object.entries(typed).some(([name, value]) => value !== String(parameters.find((row) => row.name === name)?.value ?? ''));
}

export function chooseCadView(rows: ReadonlyArray<{ version: number; files: CadViewFiles }>) {
  const newest = rows[0] ?? null;
  const ready = rows.find((row) => row.files.state === 'done') ?? null;
  return { newest, ready };
}

/** Which version the editor has to open now: a number, 0 = close it (the whole assembly is shown instead), null = nothing to do.
 *  Changed work in the editor is never replaced; a version that is already there is not opened twice. */
export function designToShow(o: { mayDesign: boolean; pins: number | null; right: string; rightVersion: number; pinnedVersion: number | null; newest: number; basedOn: number;
  unsaved: boolean }): number | null {
  if (!o.mayDesign || o.pins === null || o.unsaved) return null;
  if (o.pins > 0 && o.right !== 'editing') return o.basedOn > 0 ? 0 : null;
  if (o.pinnedVersion !== null) return o.basedOn === o.pinnedVersion ? null : o.pinnedVersion;
  const wanted = Math.max(o.newest, o.right === 'editing' ? o.rightVersion : 0);
  return wanted > o.basedOn ? wanted : null;
}
