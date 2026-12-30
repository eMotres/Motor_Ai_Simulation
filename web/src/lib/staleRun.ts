/** Why a saved run is not its duty's latest answer (server run_currency): a coupled result of the same operating point was
 *  solved after it, it was solved at another operating point than the duty states now, it was solved with the coils on the teeth
 *  between the wound ones (before 26 December 2026), its winding is not copper and was solved with other conductor data than its
 *  card has now, or it is a coupled run from before the air-gap heat-transfer correction. */
export interface RunSuperseded { reason: string; coupled_at?: string | null;
  current_arms?: number | null; rpm?: number | null; gamma_deg?: number | null }

const solvedAt = (p: RunSuperseded): string => [
  typeof p.current_arms === 'number' ? `${Number(p.current_arms.toFixed(1))} A` : '',
  typeof p.rpm === 'number' ? `${Number(p.rpm.toFixed(0))} rpm` : '',
  typeof p.gamma_deg === 'number' ? `γ ${Number(p.gamma_deg.toFixed(1))}°` : '',
].filter(Boolean).join(', ');

/** The words the run chip's tooltip uses for a stale run. */
export const staleRunWords = (r: { superseded?: RunSuperseded | null },
  beforeBestAngle = 'Solved with field weakening, which is not used any more; solve it again.'): string =>
  r.superseded?.reason === 'before_best_angle'
    ? beforeBestAngle
    : r.superseded?.reason === 'newer_coupled'
    ? `a newer coupled result exists${r.superseded.coupled_at ? ` (${r.superseded.coupled_at})` : ''}; save the run again`
    : r.superseded?.reason === 'other_point'
      ? `solved at another operating point (${solvedAt(r.superseded)}); run this one and save it`
      : r.superseded?.reason === 'before_coil_placement'
        ? 'solved before 26 December 2026 with the coils on the teeth between the wound ones; solve it again'
      : r.superseded?.reason === 'before_winding_material'
        ? 'solved with other data of the winding conductor than its material card has now; solve it again'
      : r.superseded?.reason === 'before_gap_fix'
        ? 'solved before the air-gap heat-transfer correction'
        : 'solved on a different build/materials';
