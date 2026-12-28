// Small shared pieces of the 3-D Simulation page.
import React, { useCallback, useMemo } from 'react';
import { Box, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import { useMotorStore } from '../../stores/motorStore';
import { PART_COLORS } from '../../lib/partColors';
import { sceneNameOf, type FieldVolumeViewerProps } from '../../modules/viewer3d';
import { fmt, partGroups, type Change, type Region } from './run3dModel';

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

const COLOURS: Record<string, string> = { stator: PART_COLORS.statorIron, rotor: PART_COLORS.rotorIron, magnet: PART_COLORS.magnetS, shaft: PART_COLORS.shaft, sleeve: PART_COLORS.sleeve, coil: PART_COLORS.copper, housing: '#94a3b8', air: '#e5e7eb', other: '#94a3b8' };
/** The parts of a mesh: their names, their colours and the tree beside the picture. */
export function useParts(regions: readonly Region[]): Pick<FieldVolumeViewerProps, 'partName' | 'colours' | 'tree'> {
  const { t } = useTranslation('field3d');
  const partName = useCallback((id: number): string => { const r = regions.find((x) => x.id === id); if (!r) return ''; const n = /_(\d+)$/.exec(r.name)?.[1]; return `${t(`part.${r.kind}`, { defaultValue: r.name })}${r.phase ? ` ${r.phase}` : n !== undefined ? ` ${Number(n) + 1}` : ''}`; }, [regions, t]);
  const colours = useMemo(() => Object.fromEntries(regions.map((r) => [r.id, r.kind === 'coil' && r.phase ? PART_COLORS.copperPhases['ABC'.indexOf(r.phase)] ?? PART_COLORS.copper : COLOURS[r.kind] ?? COLOURS.other])), [regions]);
  const tree = useMemo<FieldVolumeViewerProps['tree']>(() => partGroups(regions).map((g) => ({ key: g.kind, label: t(`group.${g.kind}`), colour: COLOURS[g.kind], sceneNames: g.parts.length === 1 ? [sceneNameOf(g.parts[0].id)] : undefined,
    children: g.parts.length > 1 ? g.parts.map((p) => ({ key: `${g.kind}:${p.id}`, label: partName(p.id), colour: colours[p.id], sceneNames: [sceneNameOf(p.id)] })) : undefined })), [regions, colours, partName, t]);
  return { partName, colours, tree };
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
