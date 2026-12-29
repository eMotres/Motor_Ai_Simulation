export type ProfileDifference = { name: string; model: unknown; catalogue: unknown };
export type CadProfile = {
  locked: boolean; locked_keys: string[]; /** worked out by the model itself: never an input field */ derived_keys?: string[]; die: string | null; configs: string[];
  in_production: boolean; can_unlock: boolean; differs: boolean;
  differences: ProfileDifference[]; warnings: string[]; unlock_expires_at?: number | string | null;
  unlock_name?: string | null; unlock_name_kind?: 'die' | 'model'; no_catalogue_config?: boolean;
  model_values?: Record<string, number | null>; model_expressions?: Record<string, unknown>;
};

/** SolidCraft lists evaluated numeric values. A unit suffix on an equivalent value is harmless. */
export function profileValueChanged(oldValue: unknown, newValue: unknown): boolean {
  const numeric = (value: unknown) => {
    if (typeof value === 'number') return Number.isFinite(value) ? value : null;
    if (typeof value !== 'string') return null;
    const match = /^\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*(?:mm|deg)?\s*$/i.exec(value);
    return match ? Number(match[1]) : null;
  };
  const oldNumber = numeric(oldValue);
  const newNumber = numeric(newValue);
  if (oldNumber !== null && newNumber !== null)
    return Math.abs(oldNumber - newNumber) > 1e-9;
  return oldValue !== newValue;
}

export function lockedParameterNames(parameters: ReadonlyArray<{ name: string }>, locked: ReadonlySet<string>): string[] {
  return parameters.filter((parameter) => locked.has(parameter.name)).map((parameter) => parameter.name);
}

/** Missing and newly introduced locked names count as edits, including a rename away. */
export function changedProfileNames(
  baseline: Readonly<Record<string, unknown>>, current: Readonly<Record<string, unknown>>, locked: ReadonlySet<string>,
): string[] {
  return [...locked].filter((name) => {
    if (Object.hasOwn(baseline, name) !== Object.hasOwn(current, name)) return true;
    return Object.hasOwn(baseline, name) && profileValueChanged(baseline[name], current[name]);
  }).sort();
}

/** The server leaves a value null when it cannot work out its formula (sqrt, sin, "1 deg"): the value SolidCraft opens the version with stands for it. */
export function filledProfileBaseline(
  baseline: Readonly<Record<string, number | null>>, opened: Readonly<Record<string, number | null>>,
): Record<string, number | null> {
  return Object.fromEntries(Object.entries(baseline).map(([name, value]) => [name, value === null && Object.hasOwn(opened, name) ? opened[name] : value]));
}

/** Only changed locked parameters are sent to SolidCraft; free work stays in the document. */
export function profileRestoreChanges(
  baseline: Readonly<Record<string, unknown>>, current: Readonly<Record<string, unknown>>, locked: ReadonlySet<string>,
  expressions: Readonly<Record<string, unknown>> = {},
): Record<string, string> {
  return Object.fromEntries(changedProfileNames(baseline, current, locked)
    .filter((name) => Object.hasOwn(baseline, name) && (expressions[name] != null || baseline[name] !== null))
    .map((name) => [name, String(expressions[name] ?? baseline[name])]));
}

/** API timestamps are Unix seconds; local UI timers use milliseconds. */
export function profileExpiryMs(value: number | string | null | undefined): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value * 1000 : 0;
  if (typeof value === 'string') { const parsed = Date.parse(value); return Number.isFinite(parsed) ? parsed : 0; }
  return 0;
}

/** The polled server expiry controls both the chip and locked parameter access. */
export function profileUnlockActive(expiresAt: number, now: number, mayEdit: boolean): boolean {
  return mayEdit && expiresAt > now;
}

/** A polled null revokes an earlier grant, even if a local or profile reply still has it. */
export function profileUnlockExpiry(polled: number | string | null | undefined,
  profile: number | string | null | undefined, localMs: number): number {
  if (polled !== undefined) return profileExpiryMs(polled);
  if (profile !== undefined) return profileExpiryMs(profile);
  return localMs;
}
