// The movable cuts under the picture: across the shaft, along it, or in any direction.
import React from 'react';
import { Box, Button, Checkbox, FormControlLabel, IconButton, MenuItem, Select, Slider, TextField, Tooltip } from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import { useTranslation } from 'react-i18next';
import { fmt, travel, typed, type Reach, type SectionDef, type SectionKind } from './flowModel';
import { smallInput } from './flowUi';

const Num: React.FC<{ label: string; unit: string; value: number; lo: number; hi: number; onCommit: (v: number) => void }> = ({ label, unit, value, lo, hi, onCommit }) => (
  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, minWidth: 0 }}>
    <Slider size="small" aria-label={label} value={value} min={lo} max={hi} step={(hi - lo) / 200} onChange={(_, v) => onCommit(v as number)} sx={{ width: { xs: 110, sm: 140 }, mx: 1 }} />
    <TextField key={value} size="small" defaultValue={fmt(value)} slotProps={{ htmlInput: { 'aria-label': label, inputMode: 'decimal', style: { textAlign: 'right' } } }} sx={{ width: 66, ...smallInput }}
      onBlur={(e) => { const v = typed(e.target.value); if (typeof v === 'number' && v >= lo && v <= hi) onCommit(v); else e.target.value = fmt(value); }} onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} />
    <Box component="span" sx={{ fontSize: 13 }}>{unit}</Box>
  </Box>
);

const FlowSections: React.FC<{ list: SectionDef[]; reach: Reach; note: string; onChange: (l: SectionDef[]) => void }> = ({ list, reach, note, onChange }) => {
  const { t } = useTranslation('flow'), set = (id: string, p: Partial<SectionDef>): void => onChange(list.map((s) => (s.id === id ? { ...s, ...p } : s)));
  const add = (): void => { const n = 1 + Math.max(0, ...list.map((s) => Number(s.id.slice(1)) || 0)); onChange([...list, { id: `s${n}`, kind: 'free', pos: 0, turn: 0, tilt: 0, on: true, away: false }]); };
  return <Box data-testid="flow-sections" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
    {list.map((s) => { const [lo, hi] = travel(s.kind, reach), pos = Math.min(hi, Math.max(lo, s.pos)); return <Box key={s.id} data-section={s.id} sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', columnGap: 1.25, rowGap: 0.5 }}>
      <Checkbox size="small" checked={s.on} onChange={(e) => set(s.id, { on: e.target.checked })} slotProps={{ input: { 'aria-label': t('cut.on') } }} sx={{ p: 0.25 }} />
      <Tooltip title={note} arrow placement="top"><Select size="small" value={s.kind} onChange={(e) => { const kind = e.target.value as SectionKind, [a, b] = travel(kind, reach); set(s.id, { kind, pos: (a + b) / 2 }); }} inputProps={{ 'aria-label': t('cut.kind') }} sx={{ ...smallInput, fontSize: 13, minWidth: 150 }}>
        {(['z', 'x', 'y', 'free'] as const).map((k) => <MenuItem key={k} value={k} sx={{ fontSize: 13 }}>{t(`cut.${k}`)}</MenuItem>)}
      </Select></Tooltip>
      {s.kind === 'free' && <><Tooltip title={t('cut.turnTip')} arrow><Box><Num label={t('cut.turn')} unit="°" value={s.turn} lo={-180} hi={180} onCommit={(turn) => set(s.id, { turn })} /></Box></Tooltip><Tooltip title={t('cut.tiltTip')} arrow><Box><Num label={t('cut.tilt')} unit="°" value={s.tilt} lo={-90} hi={90} onCommit={(tilt) => set(s.id, { tilt })} /></Box></Tooltip></>}
      <Tooltip title={t(s.kind === 'z' ? 'cut.posZTip' : 'cut.posTip')} arrow><Box><Num label={t('cut.pos')} unit="mm" value={pos} lo={lo} hi={hi} onCommit={(p) => set(s.id, { pos: p })} /></Box></Tooltip>
      <Tooltip title={t('cut.awayTip')} arrow><FormControlLabel control={<Checkbox size="small" checked={s.away} onChange={(e) => set(s.id, { away: e.target.checked })} sx={{ p: 0.25 }} />} label={t('cut.away')} slotProps={{ typography: { fontSize: 13 } }} sx={{ mx: 0 }} /></Tooltip>
      {list.length > 1 && <IconButton size="small" aria-label={t('cut.remove')} onClick={() => onChange(list.filter((x) => x.id !== s.id))}><DeleteOutlineIcon sx={{ fontSize: 18 }} /></IconButton>}
    </Box>; })}
    {list.length < 4 && <Box><Button size="small" onClick={add} sx={{ textTransform: 'none', fontSize: 13 }}>{t('cut.add')}</Button></Box>}
  </Box>;
};
export default FlowSections;
