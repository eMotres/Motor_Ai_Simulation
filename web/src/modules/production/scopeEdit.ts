// "Parts he sees" of a factory member (owner 2026-12-15): three states, never mixed up - All (null, chosen explicitly), a list of part
// categories, and no part ([]).  Pure, so the admin drawer's decisions are tested without a browser.

export type ScopeMode = 'all' | 'list' | 'none';

/** The editor's mode for a stored value: null = All; [] = no part; a list = those categories (unknown ids included: they read as none). */
export const modeOf = (value: unknown): ScopeMode => (value === null || value === undefined ? 'all' : Array.isArray(value) && value.length === 0 ? 'none' : 'list');

/** What a mode change sends: All = null, no part = [], a list keeps the KNOWN ids of the current value. */
export const valueForMode = (mode: ScopeMode, current: unknown, known: readonly string[]): string[] | null =>
  mode === 'all' ? null : mode === 'none' ? [] : (Array.isArray(current) ? current : []).filter((id): id is string => typeof id === 'string' && known.includes(id));

/** Does Save change anything?  An unchanged Save never writes (an empty or legacy scope never turns into All by itself). */
export const scopeChanged = (next: string[] | null, stored: unknown): boolean => JSON.stringify(next) !== JSON.stringify(stored ?? null);

/** What an invitation sends for the value the editor SHOWS: All = no key (the whole production), no part = [], a list = the list. */
export const categoriesToSend = (value: string[] | null): string[] | undefined => (value === null ? undefined : value);
