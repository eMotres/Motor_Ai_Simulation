// Admin -> Production access drawer: the confirmation of changes for one production (owner 2026-12-17).  Off: choose A (new revisions only) or
// B (also the current files), whether our engineers answer, a dry run (items per member), then switch on.  On: the status, engineers on/off,
// members excluded, switch off (the answers stay).
import React, { useEffect, useState } from 'react';
import { Box, Button, Checkbox, FormControlLabel, MenuItem, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../common/HelpTip';
import { productionApi } from '../../../modules/production/api';
import ConfirmStatusLine from '../../../modules/production/components/ConfirmStatusLine';
import type { ConfirmStatus } from '../../../modules/production/confirmations';
import type { Member } from '../../../modules/production/types';

const ConfirmSettings: React.FC<{ die: string; config: string; members: Member[] }> = ({ die, config, members }) => {
  const { t } = useTranslation('admin');
  const [st, setSt] = useState<ConfirmStatus | null>(null);
  const [mode, setMode] = useState<'A' | 'B'>('A');
  const [engineers, setEngineers] = useState(false);
  const [dry, setDry] = useState<Record<string, number> | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = () => { productionApi.confirmStatus(die, config).then(setSt).catch((e) => setErr(e instanceof Error ? e.message : String(e))); };
  useEffect(() => { setDry(null); load(); }, [die, config]); // eslint-disable-line react-hooks/exhaustive-deps
  const run = async (body: Record<string, unknown>) => {
    setBusy(true); setErr(null);
    try { const r = await productionApi.adminConfirmations(die, config, body); if (r.dry_run) setDry(r.items_per_member ?? {}); else { setDry(null); load(); } }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const exclude = new Set(st?.settings?.exclude ?? []);
  return (
    <Box data-testid="confirm-settings" sx={{ mt: 2, display: 'flex', flexDirection: 'column', gap: 0.75 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
        <Typography sx={{ fontSize: 11, color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase' }}>{t('production.confirm.title')}</Typography>
        <HelpTip title={t('production.confirm.tip')} />
      </Box>
      {st && !st.enabled && (
        <>
          <TextField select size="small" label={t('production.confirm.mode')} value={mode} onChange={(e) => { setMode(e.target.value as 'A' | 'B'); setDry(null); }}>
            <MenuItem value="A">{t('production.confirm.modeA')}</MenuItem>
            <MenuItem value="B">{t('production.confirm.modeB')}</MenuItem>
          </TextField>
          <FormControlLabel control={<Checkbox size="small" checked={engineers} onChange={(e) => { setEngineers(e.target.checked); setDry(null); }} />}
            label={<Typography sx={{ fontSize: 12.5 }}>{t('production.confirm.engineers')}</Typography>} />
          <Box sx={{ display: 'flex', gap: 1 }}>
            <Button size="small" variant="outlined" disabled={busy} sx={{ textTransform: 'none' }} data-testid="confirm-dry" onClick={() => void run({ mode, engineers, dry_run: true })}>{t('production.confirm.dryRun')}</Button>
            <Button size="small" variant="contained" disabled={busy || dry === null} sx={{ textTransform: 'none' }} data-testid="confirm-on" onClick={() => void run({ mode, engineers, dry_run: false })}>{t('production.confirm.switchOn')}</Button>
          </Box>
          {dry && (Object.keys(dry).length
            ? Object.entries(dry).map(([em, n]) => <Typography key={em} sx={{ fontSize: 12 }}>{t('production.confirm.perMember', { email: em, count: n })}</Typography>)
            : <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('production.confirm.nobody')}</Typography>)}
        </>
      )}
      {st?.enabled && (
        <>
          <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{t('production.confirm.onSince', { mode: st.settings?.mode ?? 'A', at: String(st.settings?.enabled_at ?? '').slice(0, 16).replace('T', ' ') })}</Typography>
          <ConfirmStatusLine block={st.production} label={t('production.confirm.status')} testId="confirm-settings-status" />
          <FormControlLabel control={<Checkbox size="small" checked={!!st.settings?.engineers} disabled={busy} onChange={(e) => void run({ engineers: e.target.checked })} />}
            label={<Typography sx={{ fontSize: 12.5 }}>{t('production.confirm.engineers')}</Typography>} />
          <Typography sx={{ fontSize: 12, fontWeight: 700 }}>{t('production.confirm.answering')}</Typography>
          {members.filter((m) => m.role === 'oem' || st.settings?.engineers).map((m) => (
            <FormControlLabel key={m.email} sx={{ m: 0 }} control={<Checkbox size="small" checked={!exclude.has(m.email.toLowerCase())} disabled={busy}
              onChange={(e) => { const next = new Set(exclude); if (e.target.checked) next.delete(m.email.toLowerCase()); else next.add(m.email.toLowerCase()); void run({ exclude: [...next] }); }} />}
              label={<Typography sx={{ fontSize: 12.5 }}>{m.email}</Typography>} />
          ))}
          <Button size="small" color="warning" disabled={busy} sx={{ textTransform: 'none', alignSelf: 'flex-start' }}
            onClick={() => { if (window.confirm(t('production.confirm.offConfirm'))) void run({ enabled: false }); }}>{t('production.confirm.switchOff')}</Button>
        </>
      )}
      {err && <Typography sx={{ fontSize: 11, color: '#f87171' }}>{err}</Typography>}
    </Box>
  );
};

export default ConfirmSettings;
