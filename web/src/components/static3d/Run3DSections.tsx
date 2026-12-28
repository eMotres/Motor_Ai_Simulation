// Sections under the 3-D view: one line per section (on, where, what it does) and the unrolled surface of a cylinder.
import React, { useEffect, useRef, useState } from 'react';
import { Box, Button, Checkbox, IconButton, Menu, MenuItem, Select, Slider, TextField, Tooltip, Typography } from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import CloseIcon from '@mui/icons-material/Close';
import SwapHorizIcon from '@mui/icons-material/SwapHoriz';
import { useTranslation } from 'react-i18next';
import { stepOf, type FieldSteps } from '../../lib/fieldSteps';
import { anglesOf, fieldRgb, normalFrom, N_BANDS, type FlatMap, type SectionDef } from '../../modules/viewer3d';
import { fmt, freeId, MAX_SECTIONS, modeOf, modesOf, newSection, NEW_KINDS, PICTURE_KINDS, withMode, type Reach, type SectionMode } from './run3dModel';

const NumberField: React.FC<{ value: number; label: string; unit: string; min: number; max: number; onChange: (v: number) => void }> = ({ value, label, unit, min, max, onChange }) => {
  const shown = String(Number(value.toFixed(2))), [text, setText] = useState(shown);
  useEffect(() => { setText(shown); }, [shown]);
  const n = Number(text.trim().replace(',', '.')), bad = text.trim() === '' || !Number.isFinite(n);
  const commit = (): void => { if (!bad && text !== shown) onChange(Math.min(max, Math.max(min, n))); else if (bad) setText(shown); };
  return <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.25 }}><TextField size="small" value={text} error={bad} onChange={(e) => setText(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
    slotProps={{ htmlInput: { 'aria-label': label, inputMode: 'decimal', style: { textAlign: 'right' } } }} sx={{ width: 62 }} /><Typography sx={{ fontSize: 13 }}>{unit}</Typography></Box>;
};

/** The section one moves in the picture itself: which way it cuts, where, and away with it. */
export const PictureSection: React.FC<{ s: SectionDef; reach: Reach; gapR: number; onChange: (s: SectionDef) => void; onKind: (k: typeof PICTURE_KINDS[number]) => void; onClose: () => void; under?: boolean }> = ({ under, s, reach, gapR, onChange, onKind, onClose }) => {
  const { t } = useTranslation('field3d'), R = reach.r, axial = s.kind === 'z', top = Math.max(reach.z1, -reach.z0), lo = s.kind === 'cylinder' ? 0.1 : axial ? -top : -R, hi = axial ? top : R, pos = 'pos' in s ? s.pos : gapR;
  return <Box data-testid="run3d-picture-section" sx={{ ...(under ? { m: 0.75 } : { position: 'absolute', left: 8, right: 200, bottom: 8, zIndex: 6, maxWidth: 520 }), display: 'flex', alignItems: 'center', gap: 0.5, bgcolor: 'var(--overlay)', border: '1px solid', borderColor: 'divider', borderRadius: 1, px: 0.75, py: 0.25 }}>
    <Select size="small" value={s.kind} onChange={(e) => onKind(e.target.value as typeof PICTURE_KINDS[number])} inputProps={{ 'aria-label': t('section.title') }} sx={{ minWidth: 104 }}>{PICTURE_KINDS.map((k) => <MenuItem key={k} value={k} sx={{ fontSize: 13 }}>{t(`section.${k}`)}</MenuItem>)}</Select>
    <Slider size="small" min={lo} max={hi} step={0.05} value={pos} getAriaLabel={() => t('section.move')} onChange={(_, v) => onChange({ ...s, pos: v } as SectionDef)} sx={{ flex: 1, minWidth: 70, mx: 1 }} />
    <NumberField label={t('section.move')} unit="mm" min={lo} max={hi} value={pos} onChange={(v) => onChange({ ...s, pos: v } as SectionDef)} />
    <Tooltip title={t('section.other')} arrow><IconButton size="small" aria-label={t('section.other')} onClick={() => onChange(withMode(s, modeOf(s) === 'cutBack' ? 'cut' : 'cutBack'))}><SwapHorizIcon sx={{ fontSize: 18 }} /></IconButton></Tooltip>
    <IconButton size="small" aria-label={t('section.close')} onClick={onClose}><CloseIcon sx={{ fontSize: 18 }} /></IconButton>
  </Box>;
};

export interface SectionsProps { list: SectionDef[]; reach: Reach; gapR: number; handle: string | null; onHandle: (id: string | null) => void; onChange: (list: SectionDef[]) => void; /** absent: a mesh alone, without a field */ onEndFace?: (side: 'front' | 'rear' | null) => void }
const Run3DSections: React.FC<SectionsProps> = ({ list, reach, gapR, handle, onHandle, onChange, onEndFace }) => {
  const { t } = useTranslation('field3d');
  const [menu, setMenu] = useState<HTMLElement | null>(null), [ends, setEnds] = useState<HTMLElement | null>(null);
  const put = (s: SectionDef): void => onChange(list.map((x) => (x.id === s.id ? s : x)));
  const R = reach.r, Z0 = Math.min(reach.z0, -reach.z1), Z1 = Math.max(reach.z1, -reach.z0);
  const slider = (label: string, value: number | number[], min: number, max: number, step: number, set: (v: number | number[]) => void): React.ReactNode =>
    <Slider size="small" min={min} max={max} step={step} value={value} getAriaLabel={() => label} onChange={(_, v) => set(v)} sx={{ flex: '1 1 140px', minWidth: 120, mx: 1 }} />;
  const where = (s: SectionDef): React.ReactNode => {
    if (s.kind === 'sector') {
      const to = s.to <= s.from ? s.to + 360 : s.to;
      return <>{slider(t('section.sector'), [s.from, to], 0, 720, 1, (v) => { const [a, b] = v as number[]; if (b - a >= 1 && b - a <= 359 && a < 360) put({ ...s, from: a, to: b > 360 ? b - 360 : b }); })}
        <NumberField label={t('section.from')} unit="°" min={0} max={359} value={s.from} onChange={(v) => put({ ...s, from: v })} /><NumberField label={t('section.to')} unit="°" min={0} max={360} value={s.to} onChange={(v) => put({ ...s, to: v })} /></>;
    }
    if (s.kind === 'box') return <Box sx={{ flex: '1 1 200px' }}>{(['X', 'Y', 'Z'] as const).map((name, k) => { const lo = k === 2 ? Z0 : -R, hi = k === 2 ? Z1 : R;
      return <Box key={name} sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}><Typography sx={{ fontSize: 13, width: 14 }}>{name}</Typography>
        {slider(`${t('section.box')} ${name}`, [s.min[k], s.max[k]], lo, hi, 0.1, (v) => { const [a, b] = v as number[], min = [...s.min] as typeof s.min, max = [...s.max] as typeof s.max; min[k] = a; max[k] = b; put({ ...s, min, max }); })}
        <Typography sx={{ fontSize: 13, whiteSpace: 'nowrap', minWidth: 104, textAlign: 'right' }}>{s.min[k].toFixed(1)} … {s.max[k].toFixed(1)} mm</Typography></Box>; })}</Box>;
    const axial = s.kind === 'z', lo = s.kind === 'cylinder' ? 0.1 : axial ? Z0 : -R, hi = axial ? Z1 : R, a = s.kind === 'free' ? anglesOf(s.normal) : null;
    return <>{slider(t(`section.${s.kind}`), s.pos, lo, hi, 0.05, (v) => put({ ...s, pos: v as number }))}
      <NumberField label={`${t(`section.${s.kind}`)}, mm`} unit="mm" min={lo} max={hi} value={s.pos} onChange={(v) => put({ ...s, pos: v })} />
      {s.kind === 'free' && a && <><NumberField label={t('section.tilt')} unit="°" min={0} max={180} value={a.tilt} onChange={(v) => put({ ...s, normal: normalFrom(v, a.turn) })} />
        <NumberField label={t('section.turn')} unit="°" min={0} max={360} value={a.turn} onChange={(v) => put({ ...s, normal: normalFrom(a.tilt < 0.5 ? 30 : a.tilt, v) })} />
        <Button size="small" variant={handle === s.id && s.on ? 'contained' : 'outlined'} disabled={!s.on} onClick={() => onHandle(handle === s.id ? null : s.id)} sx={{ minWidth: 0, px: 1, textTransform: 'none' }}>{t('section.handle')}</Button></>}</>;
  };
  return <Box data-testid="run3d-sections">
    <Box sx={{ display: 'flex', alignItems: 'center', mb: 0.5 }}><Typography component="h3" sx={{ fontSize: 14, fontWeight: 700, flex: 1 }}>{t('section.title')}</Typography>
      {onEndFace && <><Tooltip title={t('section.endFaceTip')} arrow><Button size="small" variant="outlined" data-testid="run3d-end-face" onClick={(e) => setEnds(e.currentTarget)} sx={{ textTransform: 'none', mr: 0.75 }}>{t('section.endFace')}</Button></Tooltip>
      <Menu open={!!ends} anchorEl={ends} onClose={() => setEnds(null)}>{(['front', 'rear'] as const).map((side) => <MenuItem key={side} sx={{ fontSize: 13 }} onClick={() => { setEnds(null); onEndFace(side); }}>{t(`section.${side}`)}</MenuItem>)}
        {list.some((s) => s.id === 'face') && <MenuItem sx={{ fontSize: 13 }} data-testid="run3d-end-face-off" onClick={() => { setEnds(null); onEndFace(null); }}>{t('section.endFaceOff')}</MenuItem>}</Menu></>}
      <Button size="small" variant="outlined" disabled={list.length >= MAX_SECTIONS} onClick={(e) => setMenu(e.currentTarget)} sx={{ textTransform: 'none' }}>{t('section.add')}</Button>
      <Menu open={!!menu} anchorEl={menu} onClose={() => setMenu(null)}>{NEW_KINDS.map((k) => <MenuItem key={k} sx={{ fontSize: 13 }} onClick={() => { const s = newSection(k, freeId(list), reach, gapR); onChange([...list, s]); if (k === 'free') onHandle(s.id); setMenu(null); }}>{t(`section.${k}`)}</MenuItem>)}</Menu></Box>
    {list.map((s) => <Box key={s.id} data-testid={`run3d-section-${s.kind}`} sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', columnGap: 0.75, borderTop: '1px solid', borderColor: 'divider', py: 0.25 }}>
      <Checkbox size="small" checked={s.on} onChange={(e) => put({ ...s, on: e.target.checked })} slotProps={{ input: { 'aria-label': t(`section.${s.kind}`) } }} sx={{ p: 0.5 }} />
      <Typography sx={{ fontSize: 13, fontWeight: 600, width: 84 }}>{t(`section.${s.kind}`)}</Typography>{where(s)}
      <Select size="small" value={modeOf(s)} disabled={modesOf(s).length < 2} onChange={(e) => put(withMode(s, e.target.value as SectionMode))} inputProps={{ 'aria-label': `${t(`section.${s.kind}`)}, ${t('section.mode')}` }} sx={{ minWidth: 116 }}>
        {modesOf(s).filter((m) => m !== 'flat' || onEndFace).map((m) => <MenuItem key={m} value={m}>{t(`mode.${m}`)}</MenuItem>)}</Select>
      <IconButton size="small" aria-label={t('section.remove')} onClick={() => { onChange(list.filter((x) => x.id !== s.id)); if (handle === s.id) onHandle(null); }}><DeleteOutlineIcon sx={{ fontSize: 18 }} /></IconButton>
    </Box>)}
  </Box>;
};
export default Run3DSections;

/** The surface of a cylinder unrolled: angle to the right, the shaft upwards, coloured with the scale of the 3-D view. */
export const UnrolledMap: React.FC<{ map: FlatMap; radius: number; name: string; unit: string; scale: { min: number; max: number } | null; log: boolean; steps?: FieldSteps | null; partName: (id: number) => string }> = ({ map, radius, name, unit, scale, log, steps, partName }) => {
  const { t } = useTranslation('field3d');
  const ref = useRef<HTMLCanvasElement>(null), [at, setAt] = useState<{ x: number; y: number; i: number; j: number } | null>(null);
  useEffect(() => {
    const c = ref.current, x = c?.getContext('2d'); if (!c || !x || !scale || !map.w) return;
    c.width = map.w; c.height = map.h; const img = x.createImageData(map.w, map.h), lo = log ? Math.log(Math.max(scale.min, 1e-300)) : scale.min, hi = log ? Math.log(Math.max(scale.max, 1e-300)) : scale.max;
    for (let j = 0; j < map.h; j++) for (let i = 0; i < map.w; i++) {
      const v = map.data[j * map.w + i], q = 4 * ((map.h - 1 - j) * map.w + i); if (v !== v) continue;
      const f = ((log ? Math.log(Math.max(v, 1e-300)) : v) - lo) / Math.max(hi - lo, 1e-300), [r, g, b] = steps ? steps.colours[stepOf(steps, v)].map((c) => c / 255) : fieldRgb(f, N_BANDS);
      img.data[q] = 255 * r; img.data[q + 1] = 255 * g; img.data[q + 2] = 255 * b; img.data[q + 3] = 255;
    }
    x.putImageData(img, 0, 0);
  }, [map, scale, log, steps]);
  const v = at ? map.data[at.j * map.w + at.i] : NaN, height = map.h * map.dv;
  return <Box data-testid="run3d-unrolled" sx={{ mt: 1 }}>
    <Box sx={{ position: 'relative' }}>
      <canvas ref={ref} aria-label={t('map.label', { name, r: radius.toFixed(2) })} style={{ width: '100%', height: 'clamp(72px, 9vw, 130px)', display: 'block', border: '1px solid var(--line)' }}
        onPointerLeave={() => setAt(null)} onPointerMove={(e) => { const b = e.currentTarget.getBoundingClientRect(), fx = (e.clientX - b.left) / b.width, fy = 1 - (e.clientY - b.top) / b.height;
          setAt({ x: e.clientX - b.left, y: e.clientY - b.top, i: Math.min(map.w - 1, Math.max(0, Math.floor(fx * map.w))), j: Math.min(map.h - 1, Math.max(0, Math.floor(fy * map.h))) }); }} />
      {at && <Box sx={{ position: 'absolute', left: `min(${Math.round(at.x + 12)}px, calc(100% - 170px))`, top: -6, pointerEvents: 'none', bgcolor: 'rgba(17,24,39,.93)', color: '#fff', borderRadius: 1, px: 1, py: 0.5, fontSize: 12, whiteSpace: 'nowrap' }}>
        <b>{v === v ? `${fmt(v)} ${unit}` : t('noValue')}</b><br />{partName(map.reg[at.j * map.w + at.i])}<br />{(map.u0 + (at.i + 0.5) * map.du).toFixed(1)}°, z {(map.v0 + (at.j + 0.5) * map.dv).toFixed(2)} mm</Box>}
    </Box>
    <Box sx={{ display: 'flex', justifyContent: 'space-between', columnGap: 1, fontSize: 13 }}><span>0°</span><span style={{ textAlign: 'center' }}>{t('map.label', { name, r: radius.toFixed(2) })}, {t('map.height', { mm: height.toFixed(1) })}</span><span>360°</span></Box>
  </Box>;
};
