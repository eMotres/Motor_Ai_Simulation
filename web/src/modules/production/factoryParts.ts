/** The parts of a production as the FACTORY reads them: which files stand in a row, the category filter, the search, the phone's tabs.
 *  Pure (no React): `node --test` imports it. */
import { currentPartStepId, currentPdfDrawings } from './helpers.ts';
import type { DocumentRec, Part } from './types';

/** The four pages a factory opens every day; the others stand under "More" on a phone, in their usual order. */
const DAILY = ['bom', 'orders', 'discussion', 'changes'];
export function splitPhoneTabs(tabs: readonly string[]): { main: string[]; more: string[] } {
  const main = DAILY.filter((id) => tabs.includes(id));
  const more = tabs.filter((id) => !main.includes(id));
  // one page alone under "More" would cost a press more than its own tab
  return more.length === 1 ? { main: [...main, ...more], more: [] } : { main, more };
}

/** The current files of a part for its row: every current PDF drawing and the part's own STEP; a replaced file never appears. */
export function rowFiles(part: Part | undefined, documents: readonly DocumentRec[]): { pdfs: Array<{ file_id: string; name: string }>; step: string | null } {
  if (!part) return { pdfs: [], step: null };
  return { pdfs: currentPdfDrawings(part.drawing_files ?? [], documents).map((d) => ({ file_id: d.file_id, name: d.name ?? '' })), step: currentPartStepId(part, documents) };
}

/** The colour dot of a category (the same colours as the server's production/categories.py; the label always stands beside it). */
export const GROUP_COLOUR: Readonly<Record<string, string>> = {
  cnc: '#2563eb', lamination: '#7c3aed', magnet: '#dc2626', coil: '#ea580c', copper_plate: '#b45309', fr4_insulation: '#16a34a', fastener: '#64748b',
  board: '#0d9488', print3d: '#0891b2', tooling_setup: '#be185d', other: '#9ca3af',
};

const words = (v: unknown): string => (v && typeof v === 'object' ? Object.values(v as Record<string, unknown>).filter((x) => typeof x === 'string').join(' ') : typeof v === 'string' ? v : '');

/** Does a part answer the search?  Every typed word must be in its name, material, finish or specification (either language) or be its number. */
export function partMatches(part: Part | undefined, number: string, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const hay = [number, words(part?.name), words(part?.material), words(part?.material_i18n), words(part?.spec), words(part?.spec_i18n), words(part?.coating)].join(' ').toLowerCase();
  return q.split(/\s+/).every((w) => hay.includes(w));
}

/** Material and finish of a part, in the page's language with the other language as the fallback. */
export function materialText(part: Part | undefined, lang: 'en' | 'zh'): { material: string; finish: string } {
  if (!part) return { material: '', finish: '' };
  const other = lang === 'zh' ? 'en' : 'zh';
  const c = part.coating;
  return {
    material: part.material_i18n?.[lang] || part.material_i18n?.[other] || part.material || '',
    finish: (c && typeof c === 'object' ? c[lang] || c[other] : c) || '',
  };
}

/** What stands lighter after the material in a row: the finish, and for a part without one its specification ("60 laminations, bonded"). */
export const afterMaterial = (part: Part | undefined, lang: 'en' | 'zh'): string =>
  materialText(part, lang).finish || part?.spec_i18n?.[lang] || part?.spec_i18n?.[lang === 'zh' ? 'en' : 'zh'] || part?.spec || '';

/** The one currency of the prices on screen, for the column header; null when they differ (then each price names its own). */
export function oneCurrency(list: ReadonlyArray<string>): string | null {
  const s = new Set(list);
  return s.size === 1 ? [...s][0] : null;
}
