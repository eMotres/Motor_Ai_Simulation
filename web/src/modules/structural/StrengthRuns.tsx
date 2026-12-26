/** The strength runs of one project, as the project page lists them.  Staff open a run in Simulations > Mechanical > Any part; everybody who may see the
 *  run has its one-page report. */
import { useEffect, useState } from 'react';
import { Alert, Box, Button, CircularProgress, Link, Paper, Table, TableBody, TableCell, TableHead, TableRow, Tooltip } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { writeView } from '../../lib/viewMemory';
import { useUIStore } from '../../stores/uiStore';
import { strengthApi } from './api';
import { fmt } from './plain';
import { strengthHref } from './route';
import StateChip from './StateChip';
import { useStrengthStore } from './store';
import type { RunRow } from './types';

/** `simulations`: this account has the Simulations tab, so the runs can be opened and new ones set up there. */
export default function StrengthRuns({ projectId, simulations }: { projectId: string; simulations: boolean }) {
  const { t } = useTranslation('structural');
  const [got, setGot] = useState<{ project: string; rows: RunRow[] } | null>(null);
  const rows = got?.project === projectId ? got.rows : null;
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const ctl = new AbortController();
    strengthApi.runs(projectId, ctl.signal).then((r) => { setGot({ project: projectId, rows: r.runs }); setError(null); }).catch((e: unknown) => { if ((e as { name?: string })?.name !== 'AbortError') setError(e instanceof Error ? e.message : String(e)); });
    return () => ctl.abort();
  }, [projectId]);
  const open = (run: string | null) => (e: React.MouseEvent) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;      // a new browser tab takes the link
    e.preventDefault();
    writeView('mechanical.page', 'part');
    void useStrengthStore.getState().openProject(projectId, { run });
    useUIStore.getState().setActiveTab('mechanical' as never);
  };
  const cell = { fontSize: 13, py: 0.75, whiteSpace: 'nowrap', borderColor: 'var(--line-soft)' } as const;
  if (error) return <Alert severity="error">{error}</Alert>;
  if (!rows) return <Box sx={{ p: 2 }}><CircularProgress size={20} /></Box>;
  return (
    <Paper variant="outlined" sx={{ borderRadius: 2, p: 1.5 }} data-testid="strength-runs">
      {simulations && <Box sx={{ display: 'flex', justifyContent: 'flex-end', mb: 0.5 }}><Button size="small" component="a" href={strengthHref(projectId, null)} onClick={open(null)} sx={{ textTransform: 'none' }}>{t('newRun')}</Button></Box>}
      {rows.length === 0 ? <Alert severity="info">{t('noRuns')}</Alert> : (
        <Box sx={{ overflowX: 'auto' }}>
          <Table size="small">
            <TableHead><TableRow>{[t('run'), t('part'), t('tile.hz'), t('tile.safety'), t('stateColumn'), ''].map((h, i) => <TableCell key={i} align={i === 2 || i === 3 ? 'right' : 'left'} sx={{ ...cell, fontWeight: 600, color: 'var(--text-2)' }}>{h}</TableCell>)}</TableRow></TableHead>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.id} hover>
                  <TableCell sx={cell}>{simulations ? <Link href={strengthHref(projectId, r.id)} onClick={open(r.id)} underline="hover">{r.name}</Link> : r.name}</TableCell>
                  <TableCell sx={cell}>{r.source.name}{r.source.revision ? `, ${t('rev', { n: r.source.revision })}` : ''}</TableCell>
                  <TableCell align="right" sx={cell}>{r.summary?.hz ? `${r.summary.upper_bound ? '≤ ' : ''}${fmt(r.summary.hz)} Hz` : '–'}</TableCell>
                  <TableCell align="right" sx={{ ...cell, ...(r.summary && (r.summary.rules !== 2 || r.summary.edge) ? { color: '#b45309' } : {}) }}>
                    <Tooltip title={!r.summary || r.summary.safety === null ? '' : r.summary.rules !== 2 ? t('note.old') : r.summary.edge ? t('sharpEdge') : ''}><span>{fmt(r.summary?.safety, 2)}</span></Tooltip></TableCell>
                  <TableCell sx={cell}><StateChip run={r} /></TableCell>
                  <TableCell align="right" sx={cell}>
                    {r.status === 'done' && <Button size="small" onClick={() => void strengthApi.report(projectId, r.id, r.name).catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))} sx={{ textTransform: 'none', minWidth: 0 }}>PDF</Button>}
                    {simulations && <Button size="small" component="a" href={strengthHref(projectId, r.id)} onClick={open(r.id)} sx={{ textTransform: 'none' }}>{t('openInSimulations')}</Button>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
    </Paper>
  );
}
