import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Alert, Box, Button, Chip, CircularProgress, Dialog, DialogContent, DialogTitle, IconButton, InputAdornment, MenuItem, TextField, ToggleButton, ToggleButtonGroup, Tooltip } from '@mui/material';
import CheckIcon from '@mui/icons-material/Check';
import CloseIcon from '@mui/icons-material/Close';
import MotorThumbnail from '../../../components/catalog/MotorThumbnail';
import { useNarrow } from '../../../components/common/useNarrow';
import type { DieThumbs } from '../../../lib/dieThumbs';
import { fetchDieThumbs } from '../../../lib/familyTree';
import { applyCatalogDuty } from '../../../lib/catalogDutyApply';
import { canWriteServer } from '../../../lib/localAuth';
import { useUIStore } from '../../../stores/uiStore';
import { developmentApi } from '../api';
import { ASKED, UNIT, askedQuery, fieldError, fieldsOf, isMissing, missingText, offText, value, type AskedKey, type Cooling, type Fields, type NearMotor, type Nearest } from '../nearestMotors';
import { filterPickerCatalog, groupPickerCatalog, pickerDisplayLabel, pickerReasonKey } from '../pickerModel';
import type { ProjectMotorPickerItem } from '../types';

type T = (key: string, args?: Record<string, unknown>) => string;
type Tab = 'nearest' | 'catalog' | 'project';
const GOOD = '#16a34a', BAD = '#dc2626', LINE = '1px solid var(--line-soft)';
const UNIT_SX = { '& .MuiTypography-root': { fontSize: 12, color: 'var(--text-3)' } } as const;
const FIRST = 4;                       // of the nearly fitting ones; the rest behind "Show all"

interface Column { key: string; tip?: string; miss?: AskedKey; text: (m: NearMotor, t: T) => ReactNode }
const COLUMNS: Column[] = [
  { key: 'rpm', miss: 'speed_rpm', text: (m) => value(m.speed_rpm, 0) },
  { key: 'kw', text: (m) => value(m.power_w === null ? null : m.power_w / 1000) },
  { key: 'kwkg', tip: 'kwkg', text: (m) => value(m.kw_per_kg, 2) },
  { key: 'eff', text: (m) => value(m.efficiency_pct, 1) },
  { key: 'ripple', text: (m, t) => (m.ripple_pct !== null && !m.ripple_final ? <Tooltip title={t('requirements.note.ripple_not_final')}><span>≈ {value(m.ripple_pct, 1)}</span></Tooltip> : value(m.ripple_pct, 1)) },
  { key: 'voltage', tip: 'voltage', miss: 'voltage_v', text: (m) => value(m.voltage_v) },
  { key: 'diameter', tip: 'diameter', miss: 'diameter_mm', text: (m) => value(m.diameter_mm) },
  { key: 'length', tip: 'length', miss: 'length_mm', text: (m) => value(m.length_mm) },
  { key: 'mass', tip: 'mass', miss: 'mass_kg', text: (m, t) => (m.mass_active_only ? <Tooltip title={t('nearest.activeOnly')}><span>{value(m.mass_kg)} *</span></Tooltip> : value(m.mass_kg)) },
];
const tone = (bad: boolean) => (bad ? { color: BAD, fontWeight: 700 } : {});

/** The motor a project is given: the ones nearest to its specification first (staff), the whole catalog, the ones it had before. */
export function LinkMotorDialog({ open, busy, error, projectId, picker, onClose, onSubmit, onRestore, t }: {
  open: boolean; busy: boolean; error: string; projectId: string; picker: { this_project: ProjectMotorPickerItem[]; catalog: ProjectMotorPickerItem[] };
  onClose: () => void; onSubmit: (item: ProjectMotorPickerItem) => void; onRestore: (item: ProjectMotorPickerItem) => void; t: T;
}) {
  const narrow = useNarrow();
  const [tab, setTab] = useState<Tab>('nearest');
  const [query, setQuery] = useState('');
  const [fields, setFields] = useState<Fields | null>(null);
  const [answer, setAnswer] = useState<Nearest | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState('');
  const [all, setAll] = useState(false);
  const [thumbs, setThumbs] = useState<DieThumbs>({});
  const asked = useRef(0);             // the newest question: an older answer that comes later is dropped
  const wait = useRef<number | undefined>(undefined);
  const groups = useMemo(() => groupPickerCatalog(filterPickerCatalog(picker.catalog, query)), [picker.catalog, query]);

  const ask = async (q: string | null, first = false) => {
    const mine = ++asked.current;
    setLoading(true); setFailed('');
    try {
      const got = await developmentApi.nearestMotors(projectId, q);
      if (asked.current !== mine) return;
      setAnswer(got);
      if (first) setFields(fieldsOf(got.asked));
    } catch (e) {
      if (asked.current === mine) { setAnswer(null); setFailed(e instanceof Error ? e.message : String(e)); if (first) setFields(fieldsOf({})); }
    } finally { if (asked.current === mine) setLoading(false); }
  };
  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    setTab('nearest'); setQuery(''); setAll(false); setFields(null); setAnswer(null);
    void ask(null, true);
    void fetchDieThumbs().then((th) => { if (alive) setThumbs(th); });
    return () => { alive = false; asked.current += 1; window.clearTimeout(wait.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, projectId]);
  const change = (next: Fields) => {
    setFields(next); setAll(false);
    window.clearTimeout(wait.current); asked.current += 1; setLoading(false);
    const q = askedQuery(next);
    if (q === null) { setAnswer(null); return; }
    setLoading(true);
    wait.current = window.setTimeout(() => void ask(q), 500);
  };
  const openMotor = (m: NearMotor) => {
    setFailed('');
    void applyCatalogDuty(m.die, m.config, m.duty, canWriteServer(), () => { onClose(); useUIStore.getState().setActiveTab('compare' as never); })
      .catch((e) => setFailed(e instanceof Error ? e.message : String(e)));
  };

  const linkButton = (item: ProjectMotorPickerItem, main = false) => <Tooltip title={item.disabled ? t(pickerReasonKey(item.reason ?? 'linked_elsewhere')) : ''}><span>
    <Button size="small" variant={main ? 'contained' : 'outlined'} disabled={busy || item.disabled} onClick={() => onSubmit(item)} sx={{ minWidth: 0, px: 1.5 }}>{t('link')}</Button></span></Tooltip>;
  const actions = (m: NearMotor, main: boolean) => <Box sx={{ display: 'flex', gap: 0.5, justifyContent: 'flex-end' }}>
    <Button size="small" disabled={busy} onClick={() => openMotor(m)} sx={{ minWidth: 0 }}>{t('requirements.openMotor')}</Button>{linkButton({ die: m.die, config: m.config, disabled: m.disabled }, main)}</Box>;
  const result = (m: NearMotor) => (m.missing.length ? <Box component="span" sx={{ color: m.missing.every((x) => x.unknown) ? 'var(--text-2)' : BAD, fontWeight: 600 }}>{missingText(m, t)}</Box>
    : <Tooltip title={[m.mass_active_only ? t('nearest.activeOnly') : '', t('nearest.fitsTip')].filter(Boolean).join(' ')}><Chip size="small" icon={<CheckIcon />} label={t(m.mass_active_only ? 'nearest.fitsActive' : 'nearest.fitsAll')} sx={{ height: 22, fontWeight: 600, color: GOOD, bgcolor: 'rgba(22,163,74,0.12)', '& .MuiChip-icon': { color: GOOD, fontSize: 15 } }} /></Tooltip>);
  const name = (m: NearMotor) => <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
    <Box sx={{ flex: 'none', lineHeight: 0 }}><MotorThumbnail slots={m.slots ?? 12} poles={m.poles ?? 14} size={30} thumbSvg={thumbs[m.die]} alt="" lazy /></Box>
    <Tooltip title={t('requirements.duty', { duty: m.duty })}><Box component="span" sx={{ fontWeight: 700, color: 'var(--text-0)', overflowWrap: 'anywhere' }}>{m.die} / {m.config}</Box></Tooltip></Box>;
  const margin = (m: NearMotor) => (m.torque_margin_pct === undefined ? '' : offText(m.torque_margin_pct));

  const fits = answer?.fits ?? [], nearly = answer?.nearly ?? [];
  const parts = [{ id: 'fits', title: fits.length ? t('nearest.fits', { count: fits.length }) : t('nearest.fitsNone'), rows: fits }, { id: 'nearly', title: t('nearest.nearly', { count: nearly.length }), rows: all ? nearly : nearly.slice(0, FIRST) }]
    .filter((p) => p.id === 'fits' || p.rows.length > 0);
  const cell = { px: 1, py: 0.8, borderBottom: LINE, textAlign: 'right', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' } as const;
  const headCell = { ...cell, fontSize: 12, fontWeight: 600, color: 'var(--text-2)' } as const;
  const table = <Box component="table" data-testid="nearest-table" sx={{ width: '100%', borderCollapse: 'separate', borderSpacing: 0, fontSize: 13, color: 'var(--text-1)' }}>
    <thead><tr><Box component="th" sx={{ ...headCell, textAlign: 'left' }}>{t('requirements.motor')}</Box><Box component="th" colSpan={2} sx={headCell}>{t('nearest.col.torque')}</Box>
      {COLUMNS.map((c) => <Box component="th" key={c.key} sx={headCell}>{c.tip ? <Tooltip title={t(`nearest.tip.${c.tip}`)}><span>{t(`nearest.col.${c.key}`)}</span></Tooltip> : t(`nearest.col.${c.key}`)}</Box>)}
      <Box component="th" sx={{ ...headCell, textAlign: 'left' }}>{t('nearest.col.result')}</Box><Box component="th" sx={headCell} /></tr></thead>
    {parts.map((part) => <tbody key={part.id}>
      <tr><Box component="td" colSpan={COLUMNS.length + 5} sx={{ px: 1, py: 0.6, fontSize: 12, fontWeight: 700, bgcolor: 'var(--panel-2)', borderBottom: LINE }}>{part.title}</Box></tr>
      {part.rows.map((m, i) => { const low = isMissing(m, 'torque_nm'); return <Box component="tr" key={`${m.die}/${m.config}`} data-testid="nearest-row" sx={part.id === 'fits' && i === 0 ? { bgcolor: 'rgba(37,99,235,0.07)' } : undefined}>
        <Box component="td" sx={{ ...cell, textAlign: 'left', whiteSpace: 'normal', minWidth: 190 }}>{name(m)}</Box>
        <Box component="td" sx={{ ...cell, fontWeight: 700, ...tone(low) }}>{value(m.torque_nm)}</Box><Box component="td" sx={{ ...cell, pl: 0, fontSize: 12, color: 'var(--text-3)', ...tone(low) }}>{margin(m)}</Box>
        {COLUMNS.map((c) => <Box component="td" key={c.key} sx={{ ...cell, ...tone(!!c.miss && isMissing(m, c.miss)) }}>{c.text(m, t)}</Box>)}
        <Box component="td" sx={{ ...cell, textAlign: 'left', whiteSpace: 'normal', minWidth: 130 }}>{result(m)}</Box><Box component="td" sx={cell}>{actions(m, part.id === 'fits' && i === 0)}</Box>
      </Box>; })}
    </tbody>)}
  </Box>;
  const cards = <Box data-testid="nearest-cards">{parts.map((part) => <Box key={part.id}>
    <Box sx={{ py: 0.75, fontSize: 13, fontWeight: 700 }}>{part.title}</Box>
    {part.rows.map((m, i) => <Box key={`${m.die}/${m.config}`} data-testid="nearest-row" sx={{ border: LINE, borderRadius: 1.5, p: 1.25, mb: 1, fontSize: 13 }}>
      {name(m)}
      <Box sx={{ my: 0.75 }}>{result(m)}</Box>
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', columnGap: 2, rowGap: 0.3, fontVariantNumeric: 'tabular-nums' }}>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1 }}><Box sx={{ color: 'var(--text-3)' }}>{t('nearest.col.torque')}</Box><Box sx={{ fontWeight: 700, ...tone(isMissing(m, 'torque_nm')) }}>{value(m.torque_nm)}</Box></Box>
        {COLUMNS.map((c) => <Box key={c.key} sx={{ display: 'flex', justifyContent: 'space-between', gap: 1 }}><Box sx={{ color: 'var(--text-3)' }}>{t(`nearest.col.${c.key}`)}</Box><Box sx={tone(!!c.miss && isMissing(m, c.miss))}>{c.text(m, t)}</Box></Box>)}
      </Box>
      <Box sx={{ mt: 1 }}>{actions(m, part.id === 'fits' && i === 0)}</Box>
    </Box>)}
  </Box>)}</Box>;

  const nearestTab = !fields ? <Box sx={{ py: 4, textAlign: 'center' }}><CircularProgress size={22} /></Box> : <>
    <Box sx={{ display: 'grid', gridTemplateColumns: narrow ? 'repeat(2, minmax(0, 1fr))' : 'repeat(7, minmax(0, 1fr))', alignItems: 'stretch', '& .MuiInputBase-root': { height: 38 }, gap: 1.25, pt: 1, mb: 1.5 }}>
      {ASKED.map((k) => { const bad = fieldError(k, fields[k]); return <Tooltip key={k} title={bad ? t('nearest.needNumber') : t(`nearest.askTip.${k}`)}>
        <TextField size="small" label={t(`nearest.ask.${k}`)} value={fields[k]} error={bad} onChange={(e) => change({ ...fields, [k]: e.target.value })}
          inputProps={{ inputMode: 'decimal' }} InputProps={{ endAdornment: <InputAdornment position="end" sx={UNIT_SX}>{UNIT[k]}</InputAdornment> }} /></Tooltip>; })}
      <TextField select size="small" label={t('nearest.ask.cooling')} value={fields.cooling} onChange={(e) => change({ ...fields, cooling: e.target.value as Cooling })} SelectProps={{ displayEmpty: true }} InputLabelProps={{ shrink: true }}>
        {(['', 'air', 'liquid'] as const).map((c) => <MenuItem key={c} value={c}>{t(`nearest.cooling.${c || 'any'}`)}</MenuItem>)}
      </TextField>
    </Box>
    {failed && <Alert severity="error" sx={{ mb: 1 }}>{failed}</Alert>}
    {answer ? <Box sx={{ opacity: loading ? 0.5 : 1, ...(narrow ? {} : { border: LINE, borderRadius: 1.5, overflowX: 'auto' }) }}>{narrow ? cards : table}</Box>
      : loading ? <Box sx={{ py: 4, textAlign: 'center' }}><CircularProgress size={22} /></Box> : null}
    {!all && nearly.length > FIRST && <Button size="small" sx={{ mt: 1 }} onClick={() => setAll(true)}>{t('nearest.showAll', { count: nearly.length })}</Button>}
  </>;
  const catalogTab = <>
    <TextField size="small" fullWidth placeholder={t('picker.search')} value={query} onChange={(e) => setQuery(e.target.value)} sx={{ mb: 1 }} />
    {groups.map(([die, items]) => <Box key={die}><Box sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-2)', py: 0.5 }}>{die}</Box>
      {items.map((item) => <Box key={item.config} data-testid="catalog-row" sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.4, borderBottom: LINE, fontSize: 13 }}>
        <Box sx={{ flex: 1, minWidth: 0 }}><b>{item.config}</b> · {pickerDisplayLabel(item, t)}</Box>{linkButton(item)}</Box>)}</Box>)}
  </>;
  const projectTab = picker.this_project.map((item) => <Box key={`${item.die}/${item.config}`} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.5, borderBottom: LINE, fontSize: 13 }}>
    <Tooltip title={[item.unlinked_by, item.unlinked_at].filter(Boolean).join(' · ')}><Box sx={{ flex: 1, minWidth: 0 }}><b>{item.die} / {item.config}</b> · {pickerDisplayLabel(item, t)}</Box></Tooltip>
    <Tooltip title={item.disabled ? t(pickerReasonKey(item.reason)) : ''}><span><Button size="small" variant="outlined" disabled={busy || item.disabled} onClick={() => onRestore(item)}>{t('picker.restore')}</Button></span></Tooltip></Box>);

  return <Dialog open={open} onClose={() => !busy && onClose()} fullWidth fullScreen={narrow} maxWidth="xl" PaperProps={{ sx: narrow ? undefined : { maxWidth: 1260, alignSelf: 'flex-start', mt: 8 } }}>
    <DialogTitle sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap', pr: 7 }}>{t('linkMotor')}
      <ToggleButtonGroup exclusive size="small" color="primary" value={tab} onChange={(_, next: Tab | null) => { if (next) setTab(next); }} aria-label={t('linkMotor')} sx={narrow ? { width: '100%' } : undefined}>
        {([['nearest', t(narrow ? 'nearest.tabShort' : 'nearest.tab')], ['catalog', t('nearest.tabCatalog', { count: picker.catalog.length })], ['project', t('nearest.tabProject', { count: picker.this_project.length })]] as const).map(([id, label]) =>
          <ToggleButton key={id} value={id} disabled={id === 'project' && !picker.this_project.length} sx={{ textTransform: 'none', px: 1.5, py: 0.4, fontSize: 13, ...(narrow ? { flex: 1 } : {}) }}>{label}</ToggleButton>)}
      </ToggleButtonGroup>
      <IconButton aria-label={t('nearest.close')} disabled={busy} onClick={onClose} sx={{ position: 'absolute', right: 10, top: 12 }}><CloseIcon /></IconButton>
    </DialogTitle>
    <DialogContent>{error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}{tab === 'nearest' ? nearestTab : tab === 'catalog' ? catalogTab : projectTab}</DialogContent>
  </Dialog>;
}
