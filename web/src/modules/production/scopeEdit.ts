// "Parts he sees" of a factory member (owner 2026-12-15): three states, never mixed up - All (the whole production), a list of part
// categories, and no part.  The PARENT keeps the editing state (mode, chosen ids, touched), so the screen always shows what is sent:
// choosing "Only these categories" opens the picker even while the list is still empty, and an empty list then blocks Save / Add
// ("choose at least one category") instead of sending anything ambiguous.  An untouched Save writes nothing.  Pure, so it is tested
// without a browser.

export type ScopeMode = 'all' | 'list' | 'none';
export interface ScopeState { mode: ScopeMode; cats: string[]; touched: boolean }

/** A stored id as shown and compared: trimmed, lower case ("CNC " is ``cnc``). */
export const normId = (x: unknown): string => String(x).trim().toLowerCase();

/** A member's stored ``categories``: null = All; a list (a legacy scalar is a one-item list: restricted, never All). */
export const storedList = (raw: unknown): string[] | null =>
  raw === null || raw === undefined ? null : (Array.isArray(raw) ? raw : [raw]).map(normId);

/** The editing state of a stored value (untouched). */
export const initScope = (raw: unknown): ScopeState => {
  const l = storedList(raw);
  return l === null ? { mode: 'all', cats: [], touched: false } : { mode: l.length ? 'list' : 'none', cats: l, touched: false };
};

/** A mode was chosen: "Only these categories" keeps the KNOWN ids already chosen (possibly none: the picker opens empty). */
export const chooseMode = (s: ScopeState, mode: ScopeMode, known: readonly string[]): ScopeState =>
  ({ mode, cats: mode === 'list' ? s.cats.filter((id) => known.includes(id)) : [], touched: true });

/** The picker changed: the mode stays "Only these categories", also when the last id was removed. */
export const chooseCats = (_s: ScopeState, cats: string[]): ScopeState => ({ mode: 'list', cats, touched: true });

/** Save / Add is blocked while "Only these categories" has none chosen. */
export const scopeBlocked = (s: ScopeState): boolean => s.mode === 'list' && s.cats.length === 0;

/** The value the state stands for: All = null, no part = [], a list = the ids. */
export const valueOf = (s: ScopeState): string[] | null => (s.mode === 'all' ? null : s.mode === 'none' ? [] : s.cats);

/** What an INVITATION sends: All = no key (the whole production), no part = [], a list = the list. */
export const inviteCategories = (s: ScopeState): string[] | undefined => (s.mode === 'all' ? undefined : s.mode === 'none' ? [] : s.cats);

/** What a SAVE of an existing member writes: nothing when untouched; else the value (null = All, chosen explicitly). */
export const editWrite = (s: ScopeState): { write: false } | { write: true; categories: string[] | null } =>
  (s.touched ? { write: true, categories: valueOf(s) } : { write: false });
