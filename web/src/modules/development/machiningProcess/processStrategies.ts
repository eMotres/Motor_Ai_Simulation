export const STRATEGIES = ['Linear clearing', 'Circular', 'Spiral', 'Helical bore', 'Contour', 'Slot'] as const;
export type MachiningStrategy = typeof STRATEGIES[number];
export type StrategyCandidate = {strategy: string; minutes: number | null; accepted?: boolean; reason?: string; axis?: 'X' | 'Y'};

/** Stable translation key for strategy data emitted by the machining worker. */
export function strategyKey(strategy: string | null | undefined): string | null {
  if (!strategy) return null;
  const key = strategy.toLowerCase().replace(/\s+/g, '_');
  return STRATEGIES.some(value => value.toLowerCase().replace(/\s+/g, '_') === key) ? `strategy_${key}` : null;
}

export function strategyLabel(strategy: string | null | undefined, t: (key: string) => string, axis?: string | null): string {
  const key = strategyKey(strategy);
  if (!key) return t('machining.strategyUnknown');
  const label = t(`machining.${key}`);
  return key === 'strategy_linear_clearing' && (axis === 'X' || axis === 'Y') ? `${label} (${axis})` : label;
}

export function strategyCandidatesTooltip(
  candidates: StrategyCandidate[] | undefined,
  t: (key: string, vars?: Record<string, unknown>) => string,
): string {
  if (!candidates?.length) return '';
  return candidates.map(candidate => {
    const minutes = candidate.minutes;
    const hasTime = typeof minutes === 'number' && Number.isFinite(minutes);
    const key = !hasTime ? 'machining.strategyRejectedNoTime'
      : candidate.accepted === false ? 'machining.strategyRejected' : 'machining.strategyCandidate';
    return t(key, {strategy: strategyLabel(candidate.strategy, t, candidate.axis),
      minutes: hasTime ? minutes.toFixed(2) : '', reason: t('machining.strategyRejectedDefault')});
  }).join('\n');
}
