// Who may create / change orders and see prices (owner 2026-11-30): the right "orders and prices" of the engineers of a production.  The production owner and the
// admins hold it without being listed; an engineer holds it when checked here.  In `legacy` mode every engineer still has it (nothing changed yet); an admin
// switches the production to `explicit` once the holders are named (the dry run `GET /api/admin/production/rights-migration` lists who would lose it).
import React, { useState } from 'react';
import { Alert, Box, Checkbox, FormControlLabel, MenuItem, Paper, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import type { Production, ProdCtx } from '../types';

const OrderRightsCard: React.FC<{ prod: Production; ctx: ProdCtx; onChanged: () => void }> = ({ prod, ctx, onChanged }) => {
  const { t } = useTranslation('production');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const mode = prod.order_rights ?? 'legacy';
  const engineers = prod.members.filter((m) => m.role === 'engineer');
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null);
    try { await fn(); onChanged(); } catch (e) { setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); } finally { setBusy(false); }
  };
  return (
    <Paper variant="outlined" data-testid="order-rights" sx={{ bgcolor: 'var(--panel-2)', p: 1.25, display: 'flex', flexDirection: 'column', gap: 0.75, mt: 1.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t('rights.title')}</Typography>
        <HelpTip title={t('rights.tip')} />
        {ctx.role === 'admin' && (
          <TextField select size="small" label={t('rights.mode')} value={mode} disabled={busy} sx={{ minWidth: 200 }} InputLabelProps={{ shrink: true }}
            onChange={(e) => void run(() => productionApi.setOrderRightsMode(ctx.die, ctx.config, e.target.value as 'legacy' | 'explicit'))} inputProps={{ 'data-testid': 'order-rights-mode' }}>
            <MenuItem value="legacy">{t('rights.legacy')}</MenuItem>
            <MenuItem value="explicit">{t('rights.explicit')}</MenuItem>
          </TextField>
        )}
      </Box>
      {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      {mode === 'legacy' && <Typography sx={{ fontSize: 12.5, color: '#b45309' }}>{t('rights.legacyNow')}</Typography>}
      {engineers.length === 0 && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('rights.noEngineers')}</Typography>}
      {engineers.map((m) => {
        const held = (m.rights ?? []).includes('orders_prices');
        return (
          <FormControlLabel key={m.email} sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{m.email}</Typography>}
            control={<Checkbox size="small" checked={held} disabled={busy} data-testid="order-rights-member"
              onChange={(e) => void run(() => productionApi.setMemberRights(ctx.die, ctx.config, m.email, e.target.checked ? ['orders_prices'] : []))} />} />
        );
      })}
    </Paper>
  );
};

export default OrderRightsCard;
