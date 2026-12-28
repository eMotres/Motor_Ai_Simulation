// The switch "Arrows" with its density for every electromagnetic 2-D field picture, and the arrows laid over the quantity shown.
import React, { useCallback, useMemo, useState } from 'react';
import { Button, MenuItem, Select, Tooltip } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { FLAT_ARROWS_PER_RADIUS, bArrows, DENSITIES, gapOf, type Density } from '../../lib/bArrows';
import { useRememberedView } from '../../lib/useRememberedView';
import { oneOf } from '../../lib/viewMemory';
import type { MapView } from '../../modules/viewer3d';
import type { FieldOutput } from '../common/fieldOutput';
import type { FemPayload } from './fem-types';
import { classOf } from './fieldView';

const TURNS = [2, 3, 6], STANDS = [1];   // rotor iron, magnets, sleeve; stator iron (classOf)
type Shown = Pick<FemPayload, 'vertices' | 'triangles' | 'A_z_per_node' | 'domain_per_tri'>;

export function useFieldArrows(payload: Shown | null | undefined): { over: (out: FieldOutput) => FieldOutput; control: React.ReactNode; onView: (v: MapView) => void; missing: string | null } {
  const { t } = useTranslation('simulation');
  const [on, setOn] = useRememberedView<boolean>('simulation.field.arrows', false, (v) => (typeof v === 'boolean' ? v : null));
  const [density, setDensity] = useRememberedView<Density>('simulation.field.arrowDensity', 'medium', oneOf(DENSITIES));
  const gap = useMemo(() => (on && payload?.vertices?.length ? gapOf(payload, (i) => { const c = classOf(payload.domain_per_tri[i]); return TURNS.includes(c) ? 1 : STANDS.includes(c) ? 2 : 0; }) : null), [on, payload]);
  // Closer in, the arrows stand closer too, so that as many are on the screen as before; only what is shown, with a margin to move in, is worked out.
  const [near, setNear] = useState<{ level: number; box: number[] | null }>({ level: 1, box: null });
  const onView = useCallback(({ zoom, box }: MapView) => setNear((was) => {
    const level = Math.min(64, Math.max(1, 2 ** Math.round(Math.log2(zoom)))), [x0, x1, y0, y1] = box.map((v) => v / 1000), w = x1 - x0, h = y1 - y0;
    if (level === 1) return was.level === 1 ? was : { level: 1, box: null };
    if (was.level === level && was.box && x0 >= was.box[0] && x1 <= was.box[1] && y0 >= was.box[2] && y1 <= was.box[3]) return was;
    return { level, box: [x0 - 0.5 * w, x1 + 0.5 * w, y0 - 0.5 * h, y1 + 0.5 * h] };
  }), []);
  const arrows = useMemo(() => {
    if (!on || !payload?.vertices?.length) return null;
    // the density follows the motor, not the air around it
    let R = 0; payload.triangles.forEach((tri, i) => { if (classOf(payload.domain_per_tri[i])) for (const n of tri) R = Math.max(R, Math.hypot(payload.vertices[n][0], payload.vertices[n][1])); });
    return R ? bArrows(payload, { step: R / FLAT_ARROWS_PER_RADIUS[density] / near.level, S: 1000, gap, box: near.box, z: 1.6 }) : null;
  }, [on, payload, density, gap, near]);
  const over = (out: FieldOutput): FieldOutput => (!arrows || !out.geometry ? out : { ...out, overlays: [...(out.overlays ?? []),
    { key: `b-edge-${density}`, positions: arrows.edge, color: 0x0b1220, filled: true }, { key: `b-fill-${density}`, positions: arrows.fill, color: 0xffffff, filled: true }] });
  const control = <>
    <Tooltip title={t('field.arrowsTip')} arrow><Button size="small" aria-pressed={on} data-testid="field-arrows" onClick={() => setOn(!on)} variant={on ? 'contained' : 'outlined'} disableElevation sx={{ minWidth: 0, textTransform: 'none' }}>{t('field.arrows')}</Button></Tooltip>
    {on && <Select size="small" value={density} onChange={(e) => setDensity(e.target.value as Density)} inputProps={{ 'aria-label': t('field.arrowDensity') }} data-testid="field-arrow-density">{DENSITIES.map((d) => <MenuItem key={d} value={d}>{t(`field.arrowStep.${d}`)}</MenuItem>)}</Select>}
  </>;
  return { over, control, onView, missing: on && !arrows && near.level === 1 && !!payload?.vertices?.length ? t('field.arrowsMissing') : null };
}
