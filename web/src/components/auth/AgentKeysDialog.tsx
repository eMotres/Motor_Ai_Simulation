import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert, Box, Button, Checkbox, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, Table, TableBody, TableCell, TableHead, TableRow, TextField, Tooltip, Typography } from '@mui/material';
import { getStoredToken } from '../../lib/localAuth';

/** submit delegation (agent_actions.SUBMIT_SCOPE): never ticked by default, grantable only while the server enables it */
const SUBMIT_SCOPE = 'projects:submit';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001').replace(/\/$/, '');
interface KeyRow { id: string; name: string; prefix: string; scopes: string[]; created_at: number; last_used_at: number | null; active: boolean }
interface GrantRow { id: string; client_name: string; scopes: string[]; created_at: number; last_used_at: number | null; revoked_at: number | null; active: boolean }
const when = (value?: number | null) => value ? new Date(value * 1000).toLocaleString(undefined, { dateStyle: 'short', timeStyle: 'short' }) : '—';

async function call<T>(base: string, path = '', init?: RequestInit): Promise<T> {
  const token = getStoredToken();
  const response = await fetch(`${API}${base}${path}`, { ...init, headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) } });
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try { message = ((await response.json()) as { detail?: string }).detail ?? message; } catch { /* keep status */ }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

const AgentKeysDialog: React.FC<{ open: boolean; onClose: () => void; targetEmail?: string }> = ({ open, onClose, targetEmail }) => {
  const { t } = useTranslation('common');
  const generation = useRef(0);
  const [rows, setRows] = useState<KeyRow[]>([]);
  const [grants, setGrants] = useState<GrantRow[]>([]);
  const [allScopes, setAllScopes] = useState<string[]>([]);
  const [scopeText, setScopeText] = useState<Record<string, string>>({});
  const [simPerDay, setSimPerDay] = useState<number | null | undefined>();
  // submit delegation (projects:submit) can be granted only while the server enables it; until then the box is shown but disabled
  const [submitDelegation, setSubmitDelegation] = useState(false);
  const [scopeNote, setScopeNote] = useState<string | null>(null);
  const [scopes, setScopes] = useState<string[]>([]);
  const [name, setName] = useState('');
  const [fresh, setFresh] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const keyBase = targetEmail ? `/api/auth/users/${encodeURIComponent(targetEmail)}/agent-keys` : '/api/agent_keys';

  const load = useCallback(async (ticket: number) => {
    setBusy(true); setErr(null);
    try {
      const data = await call<{ keys: KeyRow[]; scopes: string[]; default_scopes?: string[]; scope_descriptions?: Record<string, string>; limits?: { simulations_per_day?: number | null }; submit_delegation?: boolean }>(keyBase);
      if (ticket !== generation.current) return;
      setRows(data.keys); setAllScopes(data.scopes); setScopeText(data.scope_descriptions ?? {}); setSimPerDay(data.limits?.simulations_per_day);
      setSubmitDelegation(data.submit_delegation === true);
      // owner 2026-11-29: "Normal web API" is ticked by default wherever it is offered (agent accounts)
      const defaults = [...(data.default_scopes ?? data.scopes), ...(data.scopes.includes('web_api') ? ['web_api'] : [])]
        .filter((scope, i, all) => all.indexOf(scope) === i && scope !== SUBMIT_SCOPE);   // submit delegation is never a default
      setScopes((current) => current.filter((scope) => data.scopes.includes(scope)).length ? current.filter((scope) => data.scopes.includes(scope)) : defaults);
      if (!targetEmail) {
        const oauth = await call<{ grants: GrantRow[] }>('/api/oauth/grants');
        if (ticket !== generation.current) return;
        setGrants(oauth.grants);
      }
    } catch (error) {
      if (ticket === generation.current) setErr(error instanceof Error ? error.message : String(error));
    } finally { if (ticket === generation.current) setBusy(false); }
  }, [keyBase, targetEmail]);

  useEffect(() => {
    const ticket = ++generation.current;
    setRows([]); setGrants([]); setAllScopes([]); setScopeText({}); setSimPerDay(undefined); setScopes([]); setName(''); setFresh(null); setErr(null); setBusy(false);
    setSubmitDelegation(false); setScopeNote(null);
    if (open) void load(ticket);
    return () => { generation.current += 1; };
  }, [open, targetEmail, load]);

  const close = () => { generation.current += 1; setFresh(null); onClose(); };
  const create = async () => {
    const ticket = generation.current; setBusy(true); setErr(null); setFresh(null); setScopeNote(null);
    try {
      const data = await call<{ token: string; scope_note?: string }>(keyBase, '', { method: 'POST', body: JSON.stringify({ name, scopes }) });
      if (ticket !== generation.current) return;
      setFresh(data.token); setScopeNote(data.scope_note ?? null); setName(''); await load(ticket);
    } catch (error) { if (ticket === generation.current) setErr(error instanceof Error ? error.message : String(error)); }
    finally { if (ticket === generation.current) setBusy(false); }
  };
  const remove = async (base: string, id: string) => {
    const ticket = generation.current; setBusy(true); setErr(null);
    try { await call(base, `/${encodeURIComponent(id)}`, { method: 'DELETE' }); if (ticket === generation.current) await load(ticket); }
    catch (error) { if (ticket === generation.current) setErr(error instanceof Error ? error.message : String(error)); }
    finally { if (ticket === generation.current) setBusy(false); }
  };

  return <Dialog open={open} onClose={close} maxWidth="md" fullWidth>
    <DialogTitle sx={{ fontSize: '1rem' }}>
      {targetEmail ? t('account.agentKeysFor', { email: targetEmail }) : t('account.agentKeysTitle')}
      <Tooltip arrow title={allScopes.includes('web_api') || rows.some((row) => row.scopes.includes('web_api')) ? t('account.agentWebApiDialogTooltip') : t('account.agentKeysTooltip')}>
        <Typography component="span" sx={{ ml: 1, fontSize: 12, color: 'var(--text-2)', cursor: 'help' }}>ⓘ</Typography>
      </Tooltip>
    </DialogTitle>
    <DialogContent sx={{ pt: '8px !important' }}>
      {err && <Alert severity="error" sx={{ mb: 1, fontSize: 12 }}>{err}</Alert>}
      {scopeNote && <Alert severity="info" sx={{ mb: 1, fontSize: 12 }}>{scopeNote}</Alert>}
      {fresh && <Alert severity="success" sx={{ mb: 1, fontSize: 12, wordBreak: 'break-all' }} action={<Button size="small" onClick={() => void navigator.clipboard?.writeText(fresh)}>{t('account.copy')}</Button>}>
        {t('account.agentKeyShownOnce')} <code>{fresh}</code>
      </Alert>}
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', mb: 1, flexWrap: 'wrap' }}>
        <TextField size="small" label={t('account.agentKeyName')} value={name} onChange={(e) => setName(e.target.value)} placeholder={t('account.agentKeyNamePlaceholder')} sx={{ minWidth: 220 }} />
        {allScopes.map((scope) => <FormControlLabel key={scope} sx={{ '& .MuiFormControlLabel-label': { fontSize: 12 } }}
          control={<Checkbox size="small" checked={scopes.includes(scope)} disabled={scope === SUBMIT_SCOPE && !submitDelegation}
            onChange={() => setScopes((current) => current.includes(scope) ? current.filter((item) => item !== scope) : [...current, scope])} />}
          label={<Tooltip arrow title={(scope === 'web_api' ? t('account.agentWebApiDescription') : scopeText[scope] ?? scope) + (scope === 'simulate' && simPerDay !== undefined ? ` — ${simPerDay === null ? t('account.unlimited') : t('account.perDay', { count: simPerDay })}` : '')
            + (scope === SUBMIT_SCOPE && !submitDelegation ? ` — ${t('account.submitDelegationOff')}` : '')}><span>{scope === 'web_api' ? t('account.agentWebApiScope') : scope}</span></Tooltip>} />)}
        <Button size="small" variant="contained" disabled={busy || !scopes.length} onClick={() => void create()}>{t('account.createAgentKey')}</Button>
        {busy && <CircularProgress size={16} />}
      </Box>
      <Table size="small" sx={{ '& td, & th': { fontSize: 12 } }}>
        <TableHead><TableRow>
          <TableCell>{t('account.name')}</TableCell><TableCell>{t('account.key')}</TableCell>
          <TableCell>{t('account.scopes')}</TableCell><TableCell>{t('account.created')}</TableCell>
          <TableCell>{t('account.lastUsed')}</TableCell><TableCell />
        </TableRow></TableHead>
        <TableBody>
          {rows.map((row) => <TableRow key={row.id} sx={{ opacity: row.active ? 1 : 0.5 }}>
            <TableCell>{row.name}</TableCell><TableCell><code>{row.prefix}…</code></TableCell>
            <TableCell>{row.scopes.map((scope) => <Chip key={scope} size="small" label={scope} sx={{ mr: 0.5, fontSize: 10 }} />)}</TableCell>
            <TableCell>{when(row.created_at)}</TableCell><TableCell>{when(row.last_used_at)}</TableCell>
            <TableCell align="right">{row.active
              ? <Button size="small" color="error" onClick={() => void remove(keyBase, row.id)}>{t('account.revoke')}</Button>
              : <Typography component="span" sx={{ fontSize: 12 }}>{t('account.revoked')}</Typography>}
            </TableCell>
          </TableRow>)}
          {!rows.length && <TableRow><TableCell colSpan={6}><Typography sx={{ fontSize: 12 }}>{t('account.noAgentKeys')}</Typography></TableCell></TableRow>}
        </TableBody>
      </Table>
      {!targetEmail && <><Typography sx={{ fontSize: 13, fontWeight: 600, mt: 2, mb: 0.5 }}>
        {t('account.connectedApps')}
        <Tooltip arrow title={t('account.connectedAppsTooltip')}>
          <Typography component="span" sx={{ ml: 1, fontSize: 12, color: 'var(--text-2)', cursor: 'help' }}>ⓘ</Typography>
        </Tooltip>
      </Typography>
        <Table size="small" sx={{ '& td, & th': { fontSize: 12 } }}>
          <TableHead><TableRow>
            <TableCell>{t('account.app')}</TableCell><TableCell>{t('account.scopes')}</TableCell>
            <TableCell>{t('account.connected')}</TableCell><TableCell>{t('account.lastUsed')}</TableCell><TableCell />
          </TableRow></TableHead><TableBody>
          {grants.map((grant) => <TableRow key={grant.id} sx={{ opacity: grant.active ? 1 : 0.5 }}>
            <TableCell>{grant.client_name}</TableCell>
            <TableCell>{grant.scopes.map((scope) => <Chip key={scope} size="small" label={scope} sx={{ mr: 0.5, fontSize: 10 }} />)}</TableCell>
            <TableCell>{when(grant.created_at)}</TableCell><TableCell>{when(grant.last_used_at)}</TableCell>
            <TableCell align="right">{grant.active
              ? <Button size="small" color="error" onClick={() => void remove('/api/oauth/grants', grant.id)}>{t('account.disconnect')}</Button>
              : <Typography component="span" sx={{ fontSize: 12 }}>{grant.revoked_at ? t('account.revoked') : t('account.expired')}</Typography>}
            </TableCell>
          </TableRow>)}
          {!grants.length && <TableRow><TableCell colSpan={5}><Typography sx={{ fontSize: 12 }}>{t('account.noConnectedApps')}</Typography></TableCell></TableRow>}
        </TableBody></Table></>}
    </DialogContent>
    <DialogActions><Button onClick={close}>{t('account.close')}</Button></DialogActions>
  </Dialog>;
};
export default AgentKeysDialog;
