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
