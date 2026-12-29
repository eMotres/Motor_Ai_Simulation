export type AppParameter = { key: string; name: string; value: number | null; unit: string; scale: number; reason: string | null };
export type MotorName = { die: string; config: string };
type StoredModel = { id: string; die?: string; config?: string; configs?: Record<string, unknown> | null };
/** The model the page begins with: the one the person chose while this very motor was in work, else the model of the motor in work (its configuration before another
 *  one of the same die), else the last one chosen, else the first. */
export function firstModel<T extends StoredModel>(models: T[], motor: MotorName | null, last: { id: string; motor: string } | null): T | undefined {
  const chosen = models.find((m) => m.id === last?.id);
  if (!motor) return chosen ?? models[0];
  if (chosen && last?.motor === motorKey(motor)) return chosen;
  const same = models.filter((m) => m.die === motor.die);
  return same.find((m) => m.config === motor.config || (!!m.configs && Object.hasOwn(m.configs, motor.config))) ?? same[0] ?? chosen ?? models[0];
}
export const motorKey = (motor: MotorName | null): string => (motor ? `${motor.die}\n${motor.config}` : '');
export type ModelParameter = { name: string; value: number | null; read_only?: boolean; error?: string | null };
export type ParameterGraph = { edges?: Array<[string, string]> };
export type ParameterRow = AppParameter & { model: number | null; target: number | null; differs: boolean; disabledReason: string | null };

export function drivesGeometry(name: string, graph: ParameterGraph): boolean {
  const users = new Map<string, string[]>();
  for (const edge of graph.edges ?? []) {
    if (!Array.isArray(edge) || edge.length !== 2) continue;
    const [user, used] = edge;
    if (typeof user !== 'string' || typeof used !== 'string') continue;
    users.set(used, [...(users.get(used) ?? []), user]);
  }
  const seen = new Set<string>();
  const todo = [name];
  while (todo.length) {
    const current = todo.pop()!;
    if (seen.has(current)) continue;
    seen.add(current);
    for (const user of users.get(current) ?? []) {
      if (user.startsWith('Feature:')) return true;
      todo.push(user);
    }
  }
  return false;
}

export function parameterRows(app: AppParameter[], model: ModelParameter[], graph: ParameterGraph): ParameterRow[] {
  const found = new Map(model.map((p) => [p.name, p]));
  return app.map((p) => {
    const current = found.get(p.name);
    const modelValue = typeof current?.value === 'number' && Number.isFinite(current.value) ? current.value : null;
    const scale = typeof p.scale === 'number' && Number.isFinite(p.scale) && p.scale !== 0 ? p.scale : NaN;
    const target = p.value !== null && Number.isFinite(p.value) && Number.isFinite(scale) ? p.value / scale : null;
    const sourceReason = p.reason === 'unavailable in application geometry' ? 'unavailable'
      : p.reason === 'excluded by parameter mapping' ? 'excluded'
      : p.reason === 'constant parameter mapping' ? 'constant' : p.reason ? 'unavailable' : null;
    const disabledReason = sourceReason ?? (target === null ? 'invalidTarget'
      : current ? (modelValue === null ? 'invalidModel' : current.read_only ? 'readOnly'
        : current.error ? 'modelError' : !drivesGeometry(p.name, graph) ? 'noGeometry' : null) : 'missing');
    const differs = target !== null && modelValue !== null && Math.abs(target - modelValue) > 1e-8 * Math.max(1, Math.abs(target), Math.abs(modelValue));
    return { ...p, model: modelValue, target, differs, disabledReason };
  });
}

export function expression(value: number, unit: string): string {
  if (!Number.isFinite(value)) throw new Error('Value must be finite');
  return `${value}${unit === 'mm' ? ' mm' : ''}`;
}

/** One stored version of a model, as the history of the page lists it (the newest first). */
export type Version = { version: string; number: number; format: 'sc' | 'json'; size?: number; at: string; author: string; note: string };

/** Is the opened version an older one?  It is for viewing: saved over the newest it would cover what came after it. */
export function isOlder(versions: Version[], opened: string | undefined): boolean {
  return !!opened && versions.length > 0 && versions[0].version !== opened && versions.some((item) => item.version === opened);
}

/** Percent of the editor's own loading bar (its `aria-valuenow`); null when it says nothing usable. */
export function loadPercent(raw: string | null | undefined): number | null {
  if (raw === null || raw === undefined || raw.trim() === '') return null;
  const value = Number(raw);
  return Number.isFinite(value) && value >= 0 && value <= 100 ? Math.floor(value) : null;
}

/** SolidCraft's settings for the colours of the page around it; `page` is the page's background, "#rrggbb". */
export const editorLook = (mode: 'light' | 'dark', page: string): { theme: 'light' | 'dark'; viewport_background: number[] | null } => ({
  theme: mode,
  viewport_background: /^#[0-9a-f]{6}$/i.test(page) ? [1, 3, 5].map((at) => parseInt(page.slice(at, at + 2), 16)) : null,
});
