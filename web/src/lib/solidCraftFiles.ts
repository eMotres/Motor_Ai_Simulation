// The files made from a stored SolidCraft model: pure helpers (no React, no fetch) so node --test can pin them.
/** configs: one model that serves several configurations of the motor, with the parameter values of each. */
export interface SolidCraftModel { id: string; die: string; config: string; version: string; configs?: Record<string, Record<string, string>> }
export interface SolidCraftFiles {
  /** lost = the worker went away during the build; it is taken up again by the next one */
  state: 'waiting' | 'building' | 'lost' | 'failed' | 'done';
  message: string;
  bodies?: number;
  built_at?: string;
  view_sha256?: string;
}
export type ModelSource = 'present' | 'solidcraft';

export const solidCraftModelOf = (models: readonly SolidCraftModel[] | null | undefined, die: string | null, config: string | null): SolidCraftModel | null =>
  models?.find((m) => !!die && m.die === die && (m.configs ? Object.keys(m.configs) : [m.config]).includes(config ?? '')) ?? null;
export const viewShown = (f: SolidCraftFiles | null | undefined): boolean => f?.state === 'done';
export const waitsForFiles = (f: SolidCraftFiles): boolean => f.state !== 'done' && f.state !== 'failed';
/** What the viewer shows: the present model, unless an administrator chose the other one and it exists. */
export const shownSource = (chosen: ModelSource, available: boolean): ModelSource => (available && chosen === 'solidcraft' ? 'solidcraft' : 'present');
