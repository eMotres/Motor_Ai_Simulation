// Admin · Motor takes - who holds which catalogue motor, since when and what for (release is one click, audited), the switch that says whose
// saves need a take (agents only / everybody), the approver accounts and the per-account limit (owner 2026-11-30).
import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Paper, Select, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../common/HelpTip';
import TakeReportView from '../../common/TakeReportView';
import { approveTake, canApproveTake, fetchTakeReport, type TakeReport } from '../../../lib/takes';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
const PANEL = { bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, p: 2 } as const;

interface TakeRow { id: string; die: string; config: string; scope: string; holder: string; label?: string; purpose?: string; taken_at: string; age_hours?: number; idle_reminder?: boolean; status?: string; parked_at?: string; approval?: { by: string; at: string } }
interface TakesView {
  takes: TakeRow[]; parked?: TakeRow[]; can_manage: boolean; me: string;
  settings?: { enforce: string; approvers: string[] | null }; limits?: Record<string, number>; default_limit?: number;
}

const send = async (method: string, path: string, body?: unknown): Promise<string | null> => {
  const r = await fetch(`${API}${path}`, { method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
  if (r.ok) return null;
  const d = (await r.json().catch(() => ({}))).detail;
  return typeof d === 'string' ? d : (d?.message ?? `HTTP ${r.status}`);
};

const TakesSection: React.FC = () => {
  const { t } = useTranslation('admin');
  const { t: tc } = useTranslation('common');
  const [view, setView] = useState<TakesView | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [approvers, setApprovers] = useState('');
  const [acct, setAcct] = useState('');
  const [limit, setLimit] = useState('');

  const load = useCallback(async () => {
    try {
      const r = await fetch(`${API}/api/takes`);
      if (!r.ok) { setView(null); setErr(`HTTP ${r.status}`); return; }
      const v = await r.json() as TakesView;
      setView(v); setErr(null);
      setApprovers((cur) => cur || (v.settings?.approvers ?? []).join(', '));
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  }, []);
  useEffect(() => { void load(); const i = setInterval(() => void load(), 15000); return () => clearInterval(i); }, [load]);

  const [open, setOpen] = useState<TakeRow | null>(null);
  const [rep, setRep] = useState<TakeReport | null>(null);
  const [repErr, setRepErr] = useState('');
  const showReport = async (k: TakeRow) => {
    setOpen(k); setRep(null); setRepErr('');
    try { setRep(await fetchTakeReport(k.id)); } catch (e) { setRepErr(e instanceof Error ? e.message : String(e)); }
  };
  const approve = async () => {
    if (!open || !rep) return;
    try { await approveTake(open.id, rep.hash); setRep(await fetchTakeReport(open.id)); setRepErr(''); } catch (e) { setRepErr(e instanceof Error ? e.message : String(e)); }
  };

  const act = async (fn: () => Promise<string | null>) => { setErr(await fn()); await load(); };
  const manage = !!view?.can_manage;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Paper sx={PANEL}>
        <Typography sx={{ fontWeight: 700, mb: 1 }}>
          {t('takes.title', { defaultValue: 'Motor takes' })}
          <HelpTip title={t('takes.tip', { defaultValue: 'One motor = one holder. The holder computes the motor and saves into the same motor; everybody else reads and computes payload-only. An admin releases a take at any time.' })} />
        </Typography>
        {err && <Typography role="alert" sx={{ color: '#ef4444', fontSize: 13, mb: 1 }}>{err}</Typography>}
        <Table size="small">
          <TableHead><TableRow>
            <TableCell>{t('takes.motor', { defaultValue: 'Motor' })}</TableCell>
            <TableCell>{t('takes.holder', { defaultValue: 'Holder' })}</TableCell>
            <TableCell>{t('takes.purpose', { defaultValue: 'What for' })}</TableCell>
            <TableCell>{t('takes.since', { defaultValue: 'Since' })}</TableCell>
            <TableCell />
          </TableRow></TableHead>
          <TableBody>
            {[...(view?.takes ?? []), ...(view?.parked ?? [])].map((k) => (
              <TableRow key={k.id} data-testid="take-row">
                <TableCell>{k.die} / {k.scope === 'die' ? t('takes.wholeMotor', { defaultValue: 'whole motor' }) : k.config}</TableCell>
                <TableCell>{k.status === 'parked' ? (
                  <><Chip size="small" variant="outlined" data-testid="take-row-parked" label={t('takes.parked', { defaultValue: 'Parked' })} sx={{ mr: 1 }} />{k.label || k.holder}
                    <HelpTip title={t('takes.parkedTip', { defaultValue: 'Kept with everything computed in it, on no account. It can be approved and saved as it is; a session resumes it on any free account.' })} /></>
                ) : <>{k.holder}{k.label ? ` · ${k.label}` : ''}</>}</TableCell>
                <TableCell>{k.purpose || '—'}</TableCell>
                <TableCell sx={k.idle_reminder ? { color: '#fbbf24' } : undefined}>{(k.parked_at && k.status === 'parked' ? k.parked_at : k.taken_at).replace('T', ' ').replace('Z', '')}{k.status !== 'parked' && k.age_hours != null ? ` · ${k.age_hours} h` : ''}</TableCell>
                <TableCell>
                  {k.approval && <Typography component="span" data-testid="take-row-approved" sx={{ fontSize: 12, mr: 1 }}>{tc('take.approvedBy', { defaultValue: 'approved by {who}, {at}', who: k.approval.by, at: k.approval.at.replace('T', ' ').replace('Z', '') })}</Typography>}
                  {manage && <Button size="small" data-testid="take-report-btn" onClick={() => void showReport(k)}>{tc('take.report', { defaultValue: 'Report' })}</Button>}
                  <Button size="small" onClick={() => { if (window.confirm(t('takes.releaseConfirm', { defaultValue: 'Release the take of {holder}? Their working copy of {motor} is dropped; the catalogue is not changed.', holder: k.holder || k.label || '?', motor: `${k.die} / ${k.config}` }))) void act(() => send('DELETE', `/api/take/${encodeURIComponent(k.id)}`)); }}>{t('takes.release', { defaultValue: 'Release' })}</Button>
                </TableCell>
              </TableRow>
            ))}
            {view && view.takes.length === 0 && !view.parked?.length && <TableRow><TableCell colSpan={5}>{t('takes.none', { defaultValue: 'No motor is taken.' })}</TableCell></TableRow>}
          </TableBody>
        </Table>
      </Paper>
      <Dialog open={!!open} onClose={() => setOpen(null)} fullWidth maxWidth="md">
        <DialogTitle>{tc('take.reportTitle', { defaultValue: 'Take report' })}: {open?.die} / {open?.config}</DialogTitle>
        <DialogContent>
          {repErr && <Alert severity="error" sx={{ mb: 1 }}>{repErr}</Alert>}
          {rep && <TakeReportView rep={rep} />}
        </DialogContent>
        <DialogActions>
          {canApproveTake(view, rep) && <Button data-testid="take-approve-btn" onClick={() => void approve()}>{tc('take.approve', { defaultValue: 'Approve' })}</Button>}
          <Button onClick={() => { setOpen(null); void load(); }}>{tc('take.cancel', { defaultValue: 'Cancel' })}</Button>
        </DialogActions>
      </Dialog>
      {manage && view?.settings && (
        <Paper sx={PANEL}>
          <Box sx={{ display: 'flex', gap: 2, alignItems: 'center', flexWrap: 'wrap', mb: 2 }}>
            <Typography sx={{ fontSize: 13 }}>{t('takes.enforce', { defaultValue: 'Saves need a take for' })}
              <HelpTip title={t('takes.enforceTip', { defaultValue: 'Agents: agent accounts only. Everybody: the same rule for people and agents (the editor asks "Take this motor" before a save into an existing motor). A new motor nothing is attached to is always free.' })} />
            </Typography>
            <Select size="small" value={view.settings.enforce} onChange={(e) => void act(() => send('PUT', '/api/takes/settings', { name: 'enforce', value: e.target.value }))}>
              <MenuItem value="agents">{t('takes.agents', { defaultValue: 'Agents' })}</MenuItem>
              <MenuItem value="all">{t('takes.everybody', { defaultValue: 'Everybody' })}</MenuItem>
            </Select>
          </Box>
          <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap', mb: 2 }}>
            <TextField size="small" sx={{ minWidth: 340 }} value={approvers} onChange={(e) => setApprovers(e.target.value)}
              label={t('takes.approvers', { defaultValue: 'Approver accounts (comma separated)' })} />
            <Button size="small" variant="outlined" disabled={!approvers.trim()}
              onClick={() => void act(() => send('PUT', '/api/takes/settings', { name: 'approvers', value: approvers.split(',').map((x) => x.trim()).filter(Boolean) }))}>
              {t('takes.save', { defaultValue: 'Save' })}
            </Button>
          </Box>
          <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
            <TextField size="small" value={acct} onChange={(e) => setAcct(e.target.value)} label={t('takes.account', { defaultValue: 'Account' })} />
            <TextField size="small" sx={{ width: 110 }} value={limit} onChange={(e) => setLimit(e.target.value)} type="number"
              label={t('takes.limit', { defaultValue: 'Motors at once' })} />
            <Button size="small" variant="outlined" disabled={!acct.trim()}
              onClick={() => void act(() => send('PUT', '/api/takes/limit', { account: acct.trim(), limit: limit ? Number(limit) : null }))}>
              {t('takes.save', { defaultValue: 'Save' })}
            </Button>
            <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>
              {Object.entries(view.limits ?? {}).map(([a, n]) => `${a}: ${n}`).join(' · ') || `${t('takes.defaultLimit', { defaultValue: 'Default' })}: ${view.default_limit ?? 1}`}
            </Typography>
          </Box>
        </Paper>
      )}
    </Box>
  );
};

export default TakesSection;
