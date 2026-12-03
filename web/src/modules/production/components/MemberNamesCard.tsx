// The participants of the production with the name each one is shown under in the Discussion (owner 2026-12-03: real names instead of the address).  Editors and
// the owner type the name (and, when they wish, the Chinese one); an empty field removes it and the page falls back to the account's own name.
import React, { useState } from 'react';
import { Alert, Box, Paper, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import type { Member, ProdCtx } from '../types';

const Row: React.FC<{ m: Member; ctx: ProdCtx; onSaved: () => void; onError: (e: string | null) => void }> = ({ m, ctx, onSaved, onError }) => {
  const { t } = useTranslation('production');
  const [name, setName] = useState(m.name ?? '');
  const [zh, setZh] = useState(m.name_zh ?? '');
  const dirty = name.trim() !== (m.name ?? '') || zh.trim() !== (m.name_zh ?? '');
  const save = () => {
    if (!dirty) return;
    onError(null);
    void productionApi.setMemberName(ctx.die, ctx.config, m.email, name.trim(), zh.trim()).then(onSaved)
      .catch((e) => onError(t('failed', { reason: e instanceof Error ? e.message : String(e) })));
  };
  return (
    <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
      <Tooltip title={m.email}><Typography sx={{ fontSize: 12.5, width: { xs: '100%', sm: 110 }, flex: '0 0 auto' }}>{t(`role.${m.role}`, { defaultValue: m.role })}</Typography></Tooltip>
      <TextField size="small" label={t('members.name')} value={name} onChange={(e) => setName(e.target.value)} onBlur={save} inputProps={{ maxLength: 80 }} sx={{ flex: '1 1 160px' }} />
      <TextField size="small" label={t('members.nameZh')} value={zh} onChange={(e) => setZh(e.target.value)} onBlur={save} inputProps={{ maxLength: 80 }} sx={{ flex: '1 1 160px' }} />
    </Box>
  );
};

const MemberNamesCard: React.FC<{ members: Member[]; ctx: ProdCtx; onChanged: () => void }> = ({ members, ctx, onChanged }) => {
  const { t } = useTranslation('production');
  const [err, setErr] = useState<string | null>(null);
  if (!members.length) return null;
  return (
    <Paper variant="outlined" data-testid="member-names" sx={{ bgcolor: 'var(--panel-2)', p: 1.25, display: 'flex', flexDirection: 'column', gap: 0.75, mt: 1.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t('members.title')}</Typography>
        <HelpTip title={t('members.tip')} />
      </Box>
      {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      {members.map((m) => <Row key={`${m.email}|${m.name ?? ''}|${m.name_zh ?? ''}`} m={m} ctx={ctx} onSaved={onChanged} onError={setErr} />)}
    </Paper>
  );
};

export default MemberNamesCard;
