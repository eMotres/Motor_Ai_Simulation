// Small shared pieces of the 3-D Simulation page.
import React, { useCallback } from 'react';
import { Box, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import { useMotorStore } from '../../stores/motorStore';
import { fmt, type Change } from './run3dModel';

/** The words for values that differ; a length has the name and the unit it has in Geometry. */
export function useChangeWords(): { say: (c: Change) => string; list: (cs: Change[]) => string } {
  const { t } = useTranslation('field3d'), schema = useMotorStore((s) => s.parameterSchema);
  const say = useCallback((c: Change): string => {
    const field = c.key === 'geometry' && c.part ? schema.find((p) => p.name === c.part) : undefined, u = c.unit || field?.unit || '';
    const v = (x: unknown): string => (x === null || x === undefined ? t('change.none') : typeof x === 'number' ? fmt(x, 4) : String(x)), unit = u === 'deg' ? '°' : u ? ` ${u}` : '';
    const what = c.key === 'material' ? t('change.material', { part: t(`matPart.${c.part}`, { defaultValue: c.part ?? '' }) })
      : c.key === 'geometry' ? (c.part ? t('change.geometryKey', { key: field?.label || c.part }) : t('change.geometry')) : t(`change.${c.key}`, { defaultValue: c.key });
    return c.from === null && c.to === null ? what : `${what} (${v(c.from)} → ${v(c.to)}${unit})`;
  }, [t, schema]);
  const list = useCallback((cs: Change[]): string => cs.slice(0, 3).map(say).join(', ') + (cs.length > 3 ? ` ${t('change.more', { n: cs.length - 3 })}` : ''), [t, say]);
  return { say, list };
}

export const Card: React.FC<{ title: string; tip?: string; right?: React.ReactNode; testId?: string; /** its place on the page; the body fills the card */ place?: { gridArea: string; order: number }; children: React.ReactNode }> = ({ title, tip, right, testId, place, children }) => (
  <Box data-testid={testId} sx={{ ...(place ? { ...place, display: 'flex', flexDirection: 'column' } : {}), bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, p: 1.25, minWidth: 0 }}>
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mb: 0.75, minHeight: 30 }}>
      <Typography component="h3" sx={{ fontSize: 14, fontWeight: 700 }}>{title}</Typography>{tip && <HelpTip title={tip} />}<Box sx={{ flex: 1 }} />{right}
    </Box>
    {children}
  </Box>
);
export const Row: React.FC<{ label: string; tip?: string; muted?: boolean; children: React.ReactNode }> = ({ label, tip, muted, children }) => (
  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.25, minHeight: 32 }}>
    <Tooltip title={tip ?? ''} placement="top" arrow enterTouchDelay={0}><Typography sx={{ fontSize: 13, flex: 1, minWidth: 0, color: muted ? 'text.disabled' : 'text.primary', cursor: tip ? 'help' : 'default' }}>{label}</Typography></Tooltip>
    {children}
  </Box>
);
