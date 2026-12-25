/**
 * The file set of ONE revision of a circuit board (owner 2026-12-25): what the "Record the file set" form starts with, what it sends, and the answers a
 * person gives before a board goes into an order (the variant, the warnings).  The server decides; these are the same rules shown on the page.
 */
import type { BoardAnswer, BoardFile, BoardInfo, BoardParams, BoardQuestion, BoardSet, BoardWarning } from './types';

/** ``rev 1C4`` / ``v2`` / ``1c4`` -> ``1c4`` / ``2``: the revision as the server compares it. */
export const plainRevision = (text: string): string => text.trim().toLowerCase().replace(/^(rev(ision)?[\s_.-]*|v(?=\d))/, '');

/** The file carries another revision than the set: it goes in with the mark "not changed", or the order warns. */
export const otherRevision = (file: Pick<BoardFile, 'revision'>, revision: string): boolean => !!file.revision && !!revision.trim() && file.revision !== plainRevision(revision);

export interface SetRow { file: BoardFile; use: boolean; role: string; variants: string; unchanged: boolean }
/** What is typed for the board itself; "" = not given. */
export type ParamForm = Record<keyof BoardParams, string>;
export interface SetForm { revision: string; assembly: boolean; rows: SetRow[]; params: ParamForm }

/** number -> [from, to, whole], as the server checks them */
export const PARAM_NUMBERS = { layers: [1, 64, true], thickness_mm: [0.1, 10, false], copper_oz: [0.25, 20, false], inner_copper_oz: [0.25, 20, false] } as const;
const PARAM_CHOICES = ['finish', 'colour', 'sides'] as const;
const PARAM_KEYS = [...(Object.keys(PARAM_NUMBERS) as Array<keyof typeof PARAM_NUMBERS>), ...PARAM_CHOICES];
const typed = (text: string) => text.trim().replace(',', '.');

/** The field belongs to this board: the inner copper to one with more than two layers, the sides to an assembled one. */
export const paramShown = (form: SetForm, key: keyof BoardParams): boolean => (key === 'inner_copper_oz' ? Number(typed(form.params.layers)) > 2 : key === 'sides' ? form.assembly : true);

export function paramWrong(form: SetForm, key: keyof typeof PARAM_NUMBERS): boolean {
  const text = typed(form.params[key]);
  const [low, high, whole] = PARAM_NUMBERS[key];
  const n = Number(text);
  return paramShown(form, key) && !!text && !(n >= low && n <= high && (!whole || Number.isInteger(n)));
}

/** Only what is given and belongs to this board. */
export const paramBody = (form: SetForm): BoardParams => Object.fromEntries(PARAM_KEYS.filter((k) => paramShown(form, k) && typed(form.params[k]))
  .map((k) => [k, k in PARAM_NUMBERS ? Number(typed(form.params[k])) : form.params[k]]));

/** The form as it opens: the files of the current set that are still current, the part's own files that came after it, and for a first set every own file whose
 *  name says what it is.  Every proposal is changed by the person. */
export function firstForm(info: BoardInfo): SetForm {
  const now = info.sets[0];
  const rows = info.files.map((file): SetRow => {
    const was = now?.files.find((f) => f.file_id === file.file_id);
    const fresh = file.own && !!file.role && (!now || file.uploaded_at > now.created_at);
    return { file, use: !!was || fresh, role: was?.role ?? file.role ?? '', variants: (was?.variants ?? []).join(', '), unchanged: false };
  });
  const gerbers = rows.filter((r) => r.use && r.role === 'gerber' && r.file.revision).sort((a, b) => b.file.uploaded_at.localeCompare(a.file.uploaded_at));
  return { revision: gerbers[0]?.file.revision ?? now?.revision ?? '', assembly: now ? now.assembly : rows.some((r) => r.use && (r.role === 'bom' || r.role === 'cpl')), rows,
    params: Object.fromEntries(PARAM_KEYS.map((k) => [k, String(now?.params?.[k] ?? '')])) as ParamForm };
}

export const variantNames = (text: string): string[] => [...new Set(text.split(/[,;，；]/).map((v) => v.trim()).filter(Boolean))];

/** Why the form cannot be saved yet; null = it can. */
export function formProblem(form: SetForm): 'revision' | 'files' | 'role' | 'params' | null {
  if (!form.revision.trim()) return 'revision';
  const used = form.rows.filter((r) => r.use);
  if (!used.length) return 'files';
  if (used.some((r) => !r.role)) return 'role';
  return (Object.keys(PARAM_NUMBERS) as Array<keyof typeof PARAM_NUMBERS>).some((k) => paramWrong(form, k)) ? 'params' : null;
}

export const formBody = (form: SetForm) => ({
  revision: form.revision.trim(), assembly: form.assembly, ...(Object.keys(paramBody(form)).length ? { params: paramBody(form) } : {}),
  files: form.rows.filter((r) => r.use).map((r) => ({ file_id: r.file.file_id, role: r.role, variants: variantNames(r.variants), unchanged: r.unchanged && otherRevision(r.file, form.revision) })),
});

// ── the answers before an order ──────────────────────────────────────────────

export interface Answer { variant: string | null; confirmed: string[] }
export type Answers = Record<string, Answer>;

/** A board with one variant is not asked for it. */
export const firstAnswers = (questions: BoardQuestion[]): Answers =>
  Object.fromEntries(questions.map((q) => [q.part_id, { variant: q.set?.variants.length === 1 ? q.set.variants[0].name : q.set ? null : '', confirmed: [] }]));

const chosen = (set: BoardSet | null, a: Answer | undefined) => set?.variants.find((v) => v.name === a?.variant);

/** What the person confirms for the chosen variant.  A board without a recorded set has one warning: it goes with the ordinary files of the part. */
export const warningsOf = (q: BoardQuestion, a: Answer | undefined): BoardWarning[] => (q.set ? chosen(q.set, a)?.warnings ?? [] : [{ key: 'no_set', code: 'no_set' }]);

/** Every board has its variant with a Gerber file, and every warning of that variant is ticked. */
export const answersReady = (questions: BoardQuestion[], answers: Answers): boolean => questions.every((q) => {
  const a = answers[q.part_id];
  return !!a && (!q.set || !!chosen(q.set, a)?.gerber) && warningsOf(q, a).every((w) => a.confirmed.includes(w.key));
});

/** The body field ``boards``: only the warnings that were shown for the chosen variant are confirmed. */
export const answersBody = (questions: BoardQuestion[], answers: Answers): Record<string, BoardAnswer> => Object.fromEntries(questions.map((q) => {
  const a = answers[q.part_id];
  return [q.part_id, { set_id: q.set?.id ?? '', variant: a?.variant ?? '', confirmed: warningsOf(q, a).map((w) => w.key).filter((k) => a?.confirmed.includes(k)) }];
}));

/** The questions a refused call came back with (409 ``board_confirm``); null for any other error. */
export function boardQuestions(error: unknown): BoardQuestion[] | null {
  const e = error as { code?: unknown; detail?: { boards?: unknown } } | null;
  return e?.code === 'board_confirm' && Array.isArray(e.detail?.boards) && e.detail.boards.length ? (e.detail.boards as BoardQuestion[]) : null;
}
