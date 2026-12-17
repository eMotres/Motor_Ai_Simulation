// Who may create / change orders and see purchase prices (owner 2026-11-30: «OEM имеет права для заказов», «Инженер только для просмотра»): the right "orders and prices"
// is NAMED here for the factory's (OEM) members of a production - never by role.  The production owner and the admins hold it without being listed.  In `legacy` mode
// every engineer still has it too (nothing changed yet); an admin switches the production to `explicit` (engineers view only) once the holders are named (the dry run
// `GET /api/admin/production/rights-migration` lists who would lose or gain what).
import React, { useState } from 'react';
import { Alert, Box, Checkbox, FormControlLabel, MenuItem, Paper, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import type { Production } from '../types';

// Admin -> Production access only (owner 2026-12-17: «Эти все настройки лучше делать в админке. Все права на производство, на цены, на посмотреть»)
const OrderRightsCard: React.FC<{ prod: Production; die: string; config: string; onChanged: () => void }> = ({ prod, die, config, onChanged }) => {
  const { t } = useTranslation('production');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const mode = prod.order_rights ?? 'legacy';
  const factory = prod.members.filter((m) => m.role === 'oem');
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null);
    try { await fn(); onChanged(); } catch (e) { setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); } finally { setBusy(false); }
  };
  return (
    <Paper variant="outlined" data-testid="order-rights" sx={{ bgcolor: 'var(--panel-2)', p: 1.25, display: 'flex', flexDirection: 'column', gap: 0.75, mt: 1.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t('rights.title')}</Typography>
        <HelpTip title={t('rights.tip')} />
        {(
          <TextField select size="small" label={t('rights.mode')} value={mode} disabled={busy} sx={{ minWidth: 200 }} InputLabelProps={{ shrink: true }}
            onChange={(e) => void run(() => productionApi.setOrderRightsMode(die, config, e.target.value as 'legacy' | 'explicit'))} inputProps={{ 'data-testid': 'order-rights-mode' }}>
            <MenuItem value="legacy">{t('rights.legacy')}</MenuItem>
            <MenuItem value="explicit">{t('rights.explicit')}</MenuItem>
          </TextField>
        )}
      </Box>
      {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      {mode === 'legacy' && <Typography sx={{ fontSize: 12.5, color: 'var(--text-2)' }}>{t('rights.legacyNow')}</Typography>}
      {factory.length === 0 && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('rights.noFactory')}</Typography>}
      {factory.map((m) => {
        const held = (m.rights ?? []).includes('orders_prices');
        return (
          <FormControlLabel key={m.email} sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{m.email}</Typography>}
            control={<Checkbox size="small" checked={held} disabled={busy} data-testid="order-rights-member"
              onChange={(e) => void run(() => productionApi.setMemberRights(die, config, m.email, e.target.checked ? ['orders_prices'] : []))} />} />
        );
      })}
    </Paper>
  );
};

export default OrderRightsCard;
