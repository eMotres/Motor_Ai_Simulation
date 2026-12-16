/** "Write these values into the sheet of die X" - the way out of a refused motor save for the one who may change the sheet (owner 2026-12-09:
 *  the unlocked die's sheet must be changeable from the web interface, no agent in between).  It goes through the guarded route the structure tool
 *  uses (PATCH /api/family/die/{die}/geometry): admin only, a locked die refused, every configuration of the die validated, the write audited.
 *  This file only reads that route's dry run into a plan and sends the real write; it decides nothing the server does not.  Pure apart from fetch. */

export interface SheetPlan {
  die: string;
  /** What will be sent: die input keys -> the value on screen. */
  keys: Record<string, number>;
  /** "key: stored -> on screen", from the dry run. */
  lines: string[];
  /** Keys the sheet does not take (a configuration, motor, derived or identity key): they stay where they are. */
  dropped: string[];
  /** Every configuration of the die: more than one = the die is shared and is not written from here. */
  configs: string[];
  locked: boolean;
  /** A refusal that ends the plan (not an admin, the new sheet does not fit, a network error). */
  refusal: string;
}

const apiBase = (): string => ((import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_URL) ?? 'http://localhost:8001';

/** "slot_depth: 12 -> 13" lines (saveRefusal.diffLine) -> {slot_depth: 13}; a line that does not parse is not a key. */
export function sheetKeysOf(lines: string[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const l of lines) {
    const m = /^(\S+?):\s*(.*?)\s*->\s*(-?\d+(?:\.\d+)?(?:e-?\d+)?)\s*$/i.exec(String(l).trim());
    if (m) out[m[1]] = Number(m[3]);
  }
  return out;
}

const url = (die: string): string => `${apiBase()}/api/family/die/${encodeURIComponent(die)}/geometry`;
const post = (die: string, keys: Record<string, number>, dryRun: boolean, f: typeof fetch): Promise<Response> =>
  f(url(die), { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ keys, dry_run: dryRun }) });

const detailOf = async (r: Response): Promise<unknown> => {
  try { return (await r.json())?.detail; } catch { return undefined; }
};
const textOf = (d: unknown, fallback: string): string =>
  typeof d === 'string' ? d : (d && typeof d === 'object' && typeof (d as { message?: unknown }).message === 'string' ? (d as { message: string }).message : fallback);

export async function planSheetWrite(die: string, wanted: Record<string, number>, f: typeof fetch = fetch): Promise<SheetPlan> {
  const plan: SheetPlan = { die, keys: { ...wanted }, lines: [], dropped: [], configs: [], locked: false, refusal: '' };
  if (!Object.keys(plan.keys).length) { plan.refusal = 'no key of the sheet differs'; return plan; }
  try {
    for (let pass = 0; pass < 2; pass += 1) {
      const r = await post(die, plan.keys, true, f);
      if (r.ok) {
        const out = await r.json();
        plan.configs = Object.keys(out?.configurations ?? {});
        plan.lines = (out?.changed ?? []).map((k: string) => `${k}: ${out.before?.[k]} -> ${out.after?.[k]}`);
        return plan;
      }
      const d = await detailOf(r);
      if (r.status === 422 && d && typeof d === 'object' && Array.isArray((d as { keys?: unknown }).keys) && pass === 0) {
        for (const b of (d as { keys: Array<{ key: string }> }).keys) { plan.dropped.push(b.key); delete plan.keys[b.key]; }
        if (!Object.keys(plan.keys).length) { plan.refusal = 'the sheet takes none of these keys'; return plan; }
        continue;                                     // once more with the keys the sheet takes
      }
      if (r.status === 409 && /locked/i.test(textOf(d, ''))) plan.locked = true;
      else plan.refusal = r.status === 403 ? 'only an admin may change a die\'s sheet' : textOf(d, `HTTP ${r.status}`);
      return plan;
    }
  } catch (e) {
    plan.refusal = e instanceof Error ? e.message : String(e);
  }
  return plan;
}

/** The real write.  Returns '' when the sheet was written, else the reason. */
export async function applySheetWrite(plan: SheetPlan, f: typeof fetch = fetch): Promise<string> {
  try {
    const r = await post(plan.die, plan.keys, false, f);
    if (r.ok) return '';
    return textOf(await detailOf(r), `HTTP ${r.status}`);
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
}

/** May the plan be offered as a button: nothing refused, not locked, a die of one configuration, something to write. */
export const sheetWritable = (p: SheetPlan): boolean => !p.refusal && !p.locked && p.configs.length <= 1 && p.lines.length > 0;
