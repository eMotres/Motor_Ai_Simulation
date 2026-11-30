// 3-D assembly in the application's own viewer.  The rotation is computed here from the assembly's own speed ratios and orbit data
// (pose.ts, the core's pose formula), so playing makes no server call.  Opens in the isometric view; every stage can be hidden.
import { useEffect, useMemo, useState } from 'react';
import { Box, Button, Chip, Slider, Table, TableBody, TableCell, TableHead, TableRow, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { UnifiedViewer } from '../../viewer3d';
import { buildParts } from '../mesh';
import { GROUPS, buildConstructionParts, dimsText, envelope, memberOfKey, partList, totalMassKg, type ConstructionGroup, type ConstructionView } from '../construction';
import { poseAt } from '../pose';
import type { AssemblyResult } from '../types';
import { Lbl } from './parts';

const MAX_ANGLE = 720;

export default function AssemblyView({ assembly, sourceKey, busy }: { assembly: AssemblyResult | null; sourceKey: string; busy: boolean }) {
  const { t } = useTranslation('gears');
  const [angle, setAngle] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [hidden, setHidden] = useState<ReadonlySet<number>>(new Set());
  const [master, setMaster] = useState(true);                                     // the Construction toggle: on by default when the answer has members
  const [groups, setGroups] = useState<ReadonlySet<ConstructionGroup>>(new Set(GROUPS));
  const [picked, setPicked] = useState<string | null>(null);

  useEffect(() => {
    if (!playing) return undefined;
    const h = window.setInterval(() => setAngle((cur) => (cur + 6) % MAX_ANGLE), 60);
    return () => window.clearInterval(h);
  }, [playing]);

  const stages = useMemo(() => [...new Set((assembly?.members ?? []).map((m) => m.stage_index))].sort((a, b) => a - b), [assembly]);
  const pose = useMemo(() => (assembly ? poseAt(assembly, angle) : null), [assembly, angle]);
  const hasConstruction = (assembly?.construction?.length ?? 0) > 0;
  const view: ConstructionView = useMemo(() => ({ master, groups, hiddenStages: hidden }), [master, groups, hidden]);
  const parts = useMemo(() => (assembly ? [...buildParts(assembly, pose, hidden), ...buildConstructionParts(assembly, pose, view, angle)] : null), [assembly, pose, hidden, view, angle]);
  const list = useMemo(() => partList(assembly, view), [assembly, view]);
  const env = useMemo(() => envelope(assembly, view), [assembly, view]);
  const info = memberOfKey(assembly, picked);
  const shownStages = stages.filter((s) => !hidden.has(s));
  return (
    <Box data-testid="gears-assembly" sx={{ display: 'flex', flexDirection: 'column', gap: 1, minHeight: 0 }}>
      <Box sx={{ display: 'flex', gap: 2, alignItems: 'center', flexWrap: 'wrap' }}>
        <Typography sx={{ fontSize: 13 }}><Lbl k="inputAngle" /></Typography>
        <Slider size="small" min={0} max={MAX_ANGLE} step={1} value={angle} disabled={!assembly} onChange={(_, v) => setAngle(v as number)}
          sx={{ width: 260 }} aria-label={t('l.inputAngle')} data-testid="gears-angle" />
        <Typography sx={{ fontSize: 13, width: 56 }}>{angle}&deg;</Typography>
        <Button size="small" variant="outlined" disabled={!assembly} onClick={() => setPlaying((p) => !p)} data-testid="gears-play">{playing ? t('l.pause') : t('l.play')}</Button>
        {busy && <Typography sx={{ fontSize: 12 }}>{t('calculating')}</Typography>}
      </Box>
      {stages.length > 1 && (
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }} data-testid="gears-stage-toggles">
          <Typography sx={{ fontSize: 13 }}><Lbl k="showStages" /></Typography>
          <ToggleButtonGroup size="small" value={shownStages} aria-label={t('l.showStages')}
            onChange={(_, next: number[]) => setHidden(new Set(stages.filter((s) => !next.includes(s))))}>
            {stages.map((s) => (
              <Tooltip key={s} title={t('tip.stageToggle')}><ToggleButton value={s} sx={{ textTransform: 'none', py: 0.3, px: 1 }} data-testid={`gears-stage-toggle-${s}`}>{s + 1}</ToggleButton></Tooltip>
            ))}
          </ToggleButtonGroup>
        </Box>
      )}
      {hasConstruction && (
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }} data-testid="gears-construction-toggles">
          <Tooltip title={t('construction.tip')}>
            <ToggleButton size="small" value="construction" selected={master} onChange={() => setMaster(!master)} sx={{ textTransform: 'none', py: 0.3, px: 1 }} data-testid="gears-construction-master">{t('construction.title')}</ToggleButton>
          </Tooltip>
          <ToggleButtonGroup size="small" value={[...groups]} disabled={!master} aria-label={t('construction.title')}
            onChange={(_, next: ConstructionGroup[]) => setGroups(new Set(next))}>
            {GROUPS.map((g) => <ToggleButton key={g} value={g} sx={{ textTransform: 'none', py: 0.3, px: 1 }} data-testid={`gears-construction-${g}`}>{t(`construction.group.${g}`)}</ToggleButton>)}
          </ToggleButtonGroup>
          {env && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }} data-testid="gears-envelope">{t('construction.envelope', { od: Math.round(env.od_mm * 10) / 10, length: Math.round(env.length_mm * 10) / 10 })}</Typography>}
        </Box>
      )}
      <Box sx={{ height: 440, border: '1px solid var(--line)', borderRadius: 1, position: 'relative' }}>
        <UnifiedViewer sourceKey={sourceKey} resetKey={sourceKey} activeParts={parts} toolbarSpec={hasConstruction ? 'full' : 'simplified'} initialView="iso"
          selectedKey={picked} onSelectedKeyChange={setPicked} contextLostText={t('viewerLost')} noViewText={t('noAssembly')} />
      </Box>
      {info && (
        <Box data-testid="gears-part-info" sx={{ border: '1px solid var(--line)', borderRadius: 1, p: 1, display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
          <Typography sx={{ fontSize: 13, fontWeight: 600 }}>{info.name}</Typography>
          <Typography sx={{ fontSize: 12 }}>{dimsText(info)} mm</Typography>
          <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('construction.massOne', { kg: info.mass_kg })}</Typography>
          {info.derived && <Tooltip title={info.derived_fields.join('\n')}><Chip size="small" color="warning" variant="outlined" label={t('construction.derived')} data-testid="gears-part-derived" sx={{ height: 20, fontSize: 11 }} /></Tooltip>}
        </Box>
      )}
      {hasConstruction && list.length > 0 && (
        <Box data-testid="gears-part-list" sx={{ overflow: 'auto', maxHeight: 260 }}>
          <Table size="small" sx={{ '& td, & th': { fontSize: 12, py: 0.3 } }}>
            <TableHead><TableRow>{['name', 'dims', 'count', 'mass'].map((k) => <TableCell key={k}>{t(`construction.col.${k}`)}</TableCell>)}<TableCell /></TableRow></TableHead>
            <TableBody>
              {list.map(({ member: m, dims, count }) => (
                <TableRow key={m.member_id} hover selected={picked?.split('#')[0] === m.member_id} onClick={() => setPicked(count > 1 ? `${m.member_id}#0` : m.member_id)} sx={{ cursor: 'pointer' }} data-testid="gears-part-row">
                  <TableCell>{m.name}{m.bearing_name ? ` (${m.bearing_name})` : ''}</TableCell>
                  <TableCell>{dims}</TableCell><TableCell>{count}</TableCell><TableCell>{Math.round(m.mass_kg * 1e4) / 1e4} kg</TableCell>
                  <TableCell>
                    {m.derived && <Tooltip title={m.derived_fields.join('\n')}><Chip size="small" color="warning" variant="outlined" label={t('construction.derived')} sx={{ height: 18, fontSize: 10.5 }} /></Tooltip>}
                    {m.flags.map((fl) => <Chip key={fl} size="small" color="warning" variant="outlined" label={t(`construction.flag.${fl}`, { defaultValue: fl })} sx={{ height: 18, fontSize: 10.5, ml: 0.5 }} />)}
                  </TableCell>
                </TableRow>
              ))}
              <TableRow><TableCell colSpan={3} sx={{ fontWeight: 600 }}>{t('construction.total')}</TableCell><TableCell colSpan={2} sx={{ fontWeight: 600 }}>{Math.round(totalMassKg(assembly, view) * 1e3) / 1e3} kg</TableCell></TableRow>
            </TableBody>
          </Table>
        </Box>
      )}
    </Box>
  );
}
