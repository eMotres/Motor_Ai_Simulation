// The gearbox picker (owner 2026-11-30: «выбирать коробки из списка или из проекта»): a project selector (All projects / Workspace / the projects that have
// gearboxes / "Other project..." from the project list), a search box and a table of the saved gearboxes of that scope.  One component for the Saved panel (manage:
// Open, Archive / Restore) and the "With motor" tab (choose: Open = use it).  The data is the one /api/gears/boxes/index read; nothing here writes except what the
// parent's callbacks do.
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Box, Button, Chip, FormControlLabel, MenuItem, Switch, Table, TableBody, TableCell, TableHead, TableRow, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { developmentApi } from '../../development/api';
import { boxesApi } from '../api';
import { ALL, OTHER, WORKSPACE_SCOPE, boxChips, filterBoxes, ratioText, scopeOptions, stageText } from '../saved';
import type { BoxIndex, BoxIndexItem } from '../types';

/** The index of every saved gearbox, read again whenever `reloadKey` changes. */
export function useBoxIndex(reloadKey: unknown = 0): { index: BoxIndex | null; error: string | null; reload: () => void } {
  const [index, setIndex] = useState<BoxIndex | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const ctl = new AbortController();
    boxesApi.index('all', ctl.signal).then((x) => { setIndex(x); setError(null); }).catch((e) => { if (!ctl.signal.aborted) setError(e instanceof Error ? e.message : String(e)); });
    return () => ctl.abort();
  }, [reloadKey, tick]);
  return { index, error, reload: useCallback(() => setTick((n) => n + 1), []) };
}

interface Props {
  index: BoxIndex | null;
  sel: string; onSel: (v: string) => void;
  showArchived: boolean; onShowArchived?: (v: boolean) => void;
  onOpen: (b: BoxIndexItem) => void;
  /** manage mode: the Archive / Restore button */
  onToggleState?: (b: BoxIndexItem) => void;
  busy?: boolean;
  currentId?: string | null;
  testId?: string;
}

export default function BoxPicker({ index, sel, onSel, showArchived, onShowArchived, onOpen, onToggleState, busy, currentId, testId = 'gears-picker' }: Props) {
  const { t } = useTranslation('gears');
  const [search, setSearch] = useState('');
  const [extra, setExtra] = useState<Array<{ id: string; title: string | null }>>([]);
  const [others, setOthers] = useState<Array<{ id: string; title: string }> | null>(null);
  const [choosing, setChoosing] = useState(false);
  // a selection that no scope row names (a project without gearboxes: picked through "Other project..." or remembered) stays selectable
  const known = (index?.scopes ?? []).some((s) => s.scope === sel);
  const withSel = useMemo(() => (sel !== ALL && sel !== WORKSPACE_SCOPE && !known && !extra.some((e) => e.id === sel) ? [...extra, { id: sel, title: null }] : extra), [extra, sel, known]);
  const options = useMemo(() => scopeOptions(index, withSel), [index, withSel]);
  const rows = useMemo(() => filterBoxes(index?.items ?? [], { scope: sel, search, showArchived }), [index, sel, search, showArchived]);
  const archivedCount = (index?.items ?? []).filter((b) => b.state === 'archived' && (sel === ALL || b.scope === sel)).length;
  const label = (o: ReturnType<typeof scopeOptions>[number]) => (o.kind === 'all' ? t('picker.all', { count: o.count }) : o.kind === 'workspace' ? t('picker.workspace', { count: o.count })
    : t('picker.project', { title: o.title ?? o.value, id: o.value, count: o.count }));
  const startOther = () => {
    setChoosing(true);
    if (others === null) void developmentApi.list().then((ps) => setOthers(ps.map((p) => ({ id: p.id, title: p.title })))).catch(() => setOthers([]));
  };
  const scopeName = (b: BoxIndexItem) => (b.scope === WORKSPACE_SCOPE ? t('workspace') : b.project_title ? `${b.project_title} (${b.scope})` : b.scope);
  return (
    <Box data-testid={testId} sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}>
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <Tooltip title={t('tip.project')}>
          <TextField select size="small" label={t('l.project')} value={choosing ? OTHER : sel} sx={{ minWidth: 240 }} slotProps={{ inputLabel: { shrink: true }, htmlInput: { 'data-testid': `${testId}-scope` } }}
            onChange={(e) => { const v = String(e.target.value); if (v === OTHER) startOther(); else { setChoosing(false); onSel(v); } }}>
            {options.map((o) => <MenuItem key={o.value} value={o.value} data-testid={`${testId}-opt-${o.value}`}>{label(o)}</MenuItem>)}
            <MenuItem value={OTHER} data-testid={`${testId}-opt-other`}>{t('picker.other')}</MenuItem>
          </TextField>
        </Tooltip>
        {choosing && (
          <TextField select size="small" label={t('picker.otherLabel')} value="" sx={{ minWidth: 240 }} slotProps={{ inputLabel: { shrink: true }, htmlInput: { 'data-testid': `${testId}-other` } }}
            onChange={(e) => { const p = (others ?? []).find((x) => x.id === String(e.target.value)); if (p) { setExtra([...extra, { id: p.id, title: p.title }]); setChoosing(false); onSel(p.id); } }}>
            {others === null && <MenuItem disabled value="">{t('picker.loading')}</MenuItem>}
            {(others ?? []).map((p) => <MenuItem key={p.id} value={p.id}>{p.title} ({p.id})</MenuItem>)}
          </TextField>
        )}
        <TextField size="small" label={t('picker.search')} value={search} onChange={(e) => setSearch(e.target.value)} sx={{ width: 180 }} slotProps={{ inputLabel: { shrink: true }, htmlInput: { 'data-testid': `${testId}-search` } }} />
        {onShowArchived && (
          <Tooltip title={t('tip.showArchived')}>
            <FormControlLabel sx={{ m: 0 }} control={<Switch size="small" checked={showArchived} onChange={(_, v) => onShowArchived(v)} slotProps={{ input: { 'aria-label': t('l.showArchived') } }} />}
              label={<Typography sx={{ fontSize: 12 }}>{t('l.showArchived')}{archivedCount ? ` (${archivedCount})` : ''}</Typography>} />
          </Tooltip>
        )}
        {(index?.unreadable?.length ?? 0) > 0 && (
          <Tooltip title={t('tip.unreadable')}><Chip size="small" color="error" variant="outlined" data-testid="gears-unreadable" label={t('unreadable', { count: index!.unreadable.length })} sx={{ height: 22 }} /></Tooltip>
        )}
      </Box>
      {rows.length === 0 ? <Typography data-testid={`${testId}-empty`} sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('noSaved')}</Typography> : (
        <Box sx={{ overflow: 'auto', maxHeight: 360 }}>
          <Table size="small" data-testid={`${testId}-table`} sx={{ '& td, & th': { fontSize: 12.5, py: 0.4 } }}>
            <TableHead><TableRow>
              {['name', 'project', 'stages', 'ratio', 'updated', 'author', 'state'].map((k) => <TableCell key={k}>{t(`picker.col.${k}`)}</TableCell>)}<TableCell />
            </TableRow></TableHead>
            <TableBody>
              {rows.map((b) => (
                <TableRow key={`${b.scope}/${b.id}`} data-testid={`gears-box-${b.id}`} data-state={b.state} data-scope={b.scope} selected={b.id === currentId} sx={{ opacity: b.state === 'archived' ? 0.7 : 1 }}>
                  <TableCell sx={{ fontWeight: 600 }}>{b.name} <Typography component="span" sx={{ fontSize: 11, color: 'var(--text-3)' }}>v{b.version}</Typography></TableCell>
                  <TableCell>{scopeName(b)}</TableCell>
                  <TableCell>{b.stages.map(stageText).join(' + ')}</TableCell>
                  <TableCell>{ratioText(b.ratio)}</TableCell>
                  <TableCell>{b.updated_at.slice(0, 16).replace('T', ' ')}</TableCell>
                  <TableCell>{b.updated_by || b.author}</TableCell>
                  <TableCell>
                    {b.state === 'archived' && <Chip size="small" variant="outlined" label={t('archived')} sx={{ height: 20, fontSize: 11, mr: 0.5 }} />}
                    {boxChips(b).map((c) => (
                      <Tooltip key={c} title={t(`flagTip.${c}`, { defaultValue: c })}>
                        <Chip size="small" variant="outlined" label={t(`flag.${c}`, { defaultValue: c })} data-flag={c}
                          sx={{ height: 20, fontSize: 11, mr: 0.5, color: c === 'response_stale' || c === 'catalogue_changed' || c === 'core_stale' ? 'var(--warn, #ed6c02)' : 'var(--err, #d32f2f)', borderColor: 'currentColor' }} />
                      </Tooltip>
                    ))}
                  </TableCell>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>
                    <Button size="small" disabled={busy} data-testid={`gears-open-${b.id}`} onClick={() => onOpen(b)}>{t('l.open')}</Button>
                    {onToggleState && <Button size="small" disabled={busy} data-testid={`gears-toggle-${b.id}`} onClick={() => onToggleState(b)}>{t(b.state === 'active' ? 'l.archive' : 'l.restore')}</Button>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
    </Box>
  );
}
