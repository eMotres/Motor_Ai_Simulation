// 3-D assembly in the application's own viewer.  The rotation is computed here from the assembly's own speed ratios and orbit data
// (pose.ts, the core's pose formula), so playing makes no server call.  Opens in the isometric view; the parts are hidden and shown in THE part tree (eye per part, per stage, per group).
import { useEffect, useMemo, useRef, useState } from 'react';
import { Box, Button, Chip, IconButton, Slider, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from '@mui/material';
import VisibilityIcon from '@mui/icons-material/Visibility';
import VisibilityOffIcon from '@mui/icons-material/VisibilityOff';
import { useTranslation } from 'react-i18next';
import { UnifiedViewer } from '../../viewer3d';
import { buildParts } from '../mesh';
import { DEFAULT_VIEW, buildConstructionParts, dimsText, envelope, hiddenKeysOf, highlightKeys, memberOfKey, pickRow, rowOfKey, tableRows, toggleRow, totalMassKg } from '../construction';
import { poseAt } from '../pose';
import type { AssemblyResult } from '../types';
import { Lbl } from './parts';

const MAX_ANGLE = 720;

export default function AssemblyView({ assembly, sourceKey, busy }: { assembly: AssemblyResult | null; sourceKey: string; busy: boolean }) {
  const { t } = useTranslation('gears');
  const [angle, setAngle] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [pickedRow, setPickedRow] = useState<string | null>(null);                  // the row lit in the view (every instance of its part)
  const rowEls = useRef<Record<string, HTMLElement | null>>({});
  useEffect(() => {                                                                  // Esc clears the highlight
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') setPickedRow(null); };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, []);
  const [hiddenRows, setHiddenRows] = useState<ReadonlySet<string>>(new Set());     // the eyes of the part table: per viewer session

  useEffect(() => {
    if (!playing) return undefined;
    const h = window.setInterval(() => setAngle((cur) => (cur + 6) % MAX_ANGLE), 60);
    return () => window.clearInterval(h);
  }, [playing]);

  const pose = useMemo(() => (assembly ? poseAt(assembly, angle) : null), [assembly, angle]);
  const hasConstruction = (assembly?.construction?.length ?? 0) > 0;
  const view = DEFAULT_VIEW;
  const parts = useMemo(() => (assembly ? [...buildParts(assembly, pose, new Set()), ...buildConstructionParts(assembly, pose, view, angle)] : null), [assembly, pose, view, angle]);
  const rows = useMemo(() => tableRows(assembly, view), [assembly, view]);
  const hiddenNames = useMemo(() => hiddenKeysOf(rows, hiddenRows), [rows, hiddenRows]);
  const env = useMemo(() => envelope(assembly, view), [assembly, view]);
  const lit = useMemo(() => highlightKeys(rows, pickedRow), [rows, pickedRow]);
  const pickedData = rows.find((r) => r.id === pickedRow) ?? null;
  const info = pickedData?.kind === 'construction' ? memberOfKey(assembly, pickedData.selectKey) : null;
  useEffect(() => { if (pickedRow) rowEls.current[pickedRow]?.scrollIntoView?.({ block: 'nearest' }); }, [pickedRow]);       // a part picked in the view brings its row into sight
  const onViewPick = (name: string | null) => setPickedRow(rowOfKey(rows, name)?.id ?? null);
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
      {hasConstruction && env && (
        <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }} data-testid="gears-envelope">{t('construction.envelope', { od: Math.round(env.od_mm * 10) / 10, length: Math.round(env.length_mm * 10) / 10 })}</Typography>
      )}
      <Box sx={{ height: 440, border: '1px solid var(--line)', borderRadius: 1, position: 'relative' }}>
        <UnifiedViewer sourceKey={sourceKey} resetKey={sourceKey} activeParts={parts} toolbarSpec="full" initialView="iso" hiddenNames={hiddenNames} highlightNames={lit} onSceneSelect={onViewPick}
          contextLostText={t('viewerLost')} noViewText={t('noAssembly')} />
      </Box>
      {info && (
        <Box data-testid="gears-part-info" sx={{ border: '1px solid var(--line)', borderRadius: 1, p: 1, display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
          <Typography sx={{ fontSize: 13, fontWeight: 600 }}>{info.name}</Typography>
          <Typography sx={{ fontSize: 12 }}>{dimsText(info)} mm</Typography>
          <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('construction.massOne', { kg: info.mass_kg })}</Typography>
          {info.derived && <Tooltip title={info.derived_fields.join('\n')}><Chip size="small" color="warning" variant="outlined" label={t('construction.derived')} data-testid="gears-part-derived" sx={{ height: 20, fontSize: 11 }} /></Tooltip>}
        </Box>
      )}
      {rows.length > 0 && (
        <Box data-testid="gears-part-list" sx={{ overflow: 'auto', maxHeight: 260 }}>
          <Table size="small" sx={{ '& td, & th': { fontSize: 12, py: 0.3 } }}>
            <TableHead><TableRow>
              <TableCell padding="checkbox">
                <Tooltip title={t('construction.showAll')}><span>
                  <IconButton size="small" disabled={hiddenRows.size === 0} aria-label={t('construction.showAll')} data-testid="gears-show-all" onClick={() => setHiddenRows(new Set())}><VisibilityIcon fontSize="small" /></IconButton>
                </span></Tooltip>
              </TableCell>
              {['name', 'dims', 'count', 'mass'].map((k) => <TableCell key={k}>{t(`construction.col.${k}`)}</TableCell>)}<TableCell />
            </TableRow></TableHead>
            <TableBody>
              {rows.map((r) => {
                const off = hiddenRows.has(r.id);
                const label = r.kind === 'gear' ? `${t('construction.stageShort', { n: r.stage + 1 })} ${t(`role.${r.role}`, { defaultValue: r.role })}${r.count > 1 ? ` x${r.count}` : ''}` : r.name;
                return (
                  <TableRow key={r.id} ref={(el: HTMLElement | null) => { rowEls.current[r.id] = el; }} hover selected={pickedRow === r.id} onClick={() => setPickedRow(pickRow(pickedRow, r.id))} sx={{ cursor: 'pointer', opacity: off ? 0.45 : 1 }} data-testid="gears-part-row" data-hidden={off ? 'true' : undefined}>
                    <TableCell padding="checkbox" onClick={(e) => e.stopPropagation()}>
                      <IconButton size="small" aria-label={t(off ? 'construction.show' : 'construction.hide', { name: label })} aria-pressed={!off} data-testid="gears-part-eye" onClick={() => setHiddenRows((h) => toggleRow(h, r.id))}>
                        {off ? <VisibilityOffIcon fontSize="small" /> : <VisibilityIcon fontSize="small" />}
                      </IconButton>
                    </TableCell>
                    <TableCell>{label}{r.bearing_name ? ` (${r.bearing_name})` : ''}</TableCell>
                    <TableCell>{r.dims}</TableCell><TableCell>{r.count}</TableCell><TableCell>{r.mass_kg === null ? '' : <Tooltip title={r.mass_estimate ? t('construction.massEstimate') : ''}><span>{r.mass_estimate ? '\u2248 ' : ''}{Math.round(r.mass_kg * 1e4) / 1e4} kg</span></Tooltip>}</TableCell>
                    <TableCell>
                      {r.derived && <Tooltip title={r.derived_fields.join('\n')}><Chip size="small" color="warning" variant="outlined" label={t('construction.derived')} sx={{ height: 18, fontSize: 10.5 }} /></Tooltip>}
                      {r.flags.map((fl) => (
                        <Tooltip key={fl} title={t(`construction.flagTip.${fl}`, { defaultValue: '' })}>
                          <Chip size="small" color="warning" variant="outlined" label={t(`construction.flag.${fl}`, { defaultValue: fl })} data-testid="gears-part-flag" sx={{ height: 18, fontSize: 10.5, ml: 0.5 }} />
                        </Tooltip>
                      ))}
                    </TableCell>
                  </TableRow>
                );
              })}
              {hasConstruction && <TableRow><TableCell /><TableCell colSpan={3} sx={{ fontWeight: 600 }}>{t('construction.total')}</TableCell><TableCell colSpan={2} sx={{ fontWeight: 600 }}>{Math.round(totalMassKg(assembly, view) * 1e3) / 1e3} kg</TableCell></TableRow>}
            </TableBody>
          </Table>
        </Box>
      )}
    </Box>
  );
}
