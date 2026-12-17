// "To confirm" at the top of a production (owner 2026-12-17): every published file and change the signed-in person must answer - seen,
// then agree or disagree with a reason.  A file counts as seen only when he really opened it (the server's own record), so Agree / Disagree
// wait for Open.  An agent can never answer (server).
import React, { useEffect, useState } from 'react';
import { Box, Button, Chip, Paper, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { downloadFile, productionApi } from '../api';
import { openCount, openFirst, type ConfirmItem } from '../confirmations';
import type { ProdCtx } from '../types';

const ToConfirmPanel: React.FC<{ ctx: ProdCtx; lang: 'en' | 'zh' }> = ({ ctx, lang }) => {
  const { t } = useTranslation('production');
  const [items, setItems] = useState<ConfirmItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [why, setWhy] = useState<{ id: string; text: string } | null>(null);
  const [showDone, setShowDone] = useState(false);
  const load = () => { productionApi.confirmMine(ctx.die, ctx.config).then((r) => setItems(r.items)).catch(() => setItems([])); };
  useEffect(load, [ctx.die, ctx.config]);
  const n = openCount(items);
  if (!items.length) return null;
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null);
    try { await fn(); load(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const shown = openFirst(items).filter((i) => showDone || i.state !== 'agreed');
  return (
    <Paper variant="outlined" data-testid="to-confirm" sx={{ p: 1.25, mb: 1.5, borderColor: n ? '#d97706' : 'var(--line-soft)', bgcolor: 'var(--panel-2)' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.75 }}>
        <Typography sx={{ fontSize: 13.5, fontWeight: 800 }}>{t('confirm.title', { count: n })}</Typography>
        <HelpTip title={t('confirm.tip')} />
        <Box sx={{ flex: 1 }} />
        <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setShowDone(!showDone)}>{showDone ? t('confirm.hideDone') : t('confirm.showDone')}</Button>
      </Box>
      {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
      {shown.map((it) => (
        <Box key={it.id} data-testid="to-confirm-item" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap', py: 0.5, borderTop: '1px solid var(--line-soft)' }}>
          <Chip size="small" label={it.rev === 'baseline' ? t('confirm.baseline') : it.rev} sx={{ height: 18, fontSize: 10.5 }} />
          <Typography sx={{ fontSize: 12.5, flex: '1 1 220px' }}>{it.kind === 'file' ? `${it.name ?? ''}${it.version ? ` v${it.version}` : ''}` : (lang === 'zh' ? it.text?.zh || it.text?.en : it.text?.en || it.text?.zh)}</Typography>
          <Chip size="small" label={t(`confirm.state.${it.state}`)} sx={{ height: 18, fontSize: 10.5, color: it.state === 'agreed' ? '#16a34a' : it.state === 'disagreed' ? '#dc2626' : 'var(--text-2)' }} />
          {it.was && <Typography sx={{ fontSize: 11, color: '#dc2626' }}>{t('confirm.was', { reason: it.was.reason ?? '' })}</Typography>}
          {it.state === 'disagreed' && it.reason && <Typography sx={{ fontSize: 11, color: '#dc2626' }}>{it.reason}</Typography>}
          {it.kind === 'file' && it.file_id && <Button size="small" sx={{ textTransform: 'none' }} disabled={busy}
            onClick={() => void run(() => downloadFile(ctx.die, ctx.config, it.file_id!, it.name ?? 'file'))}>{t('confirm.open')}</Button>}
          {it.kind === 'change' && it.state === 'pending' && <Button size="small" sx={{ textTransform: 'none' }} disabled={busy}
            onClick={() => void run(() => productionApi.confirmAnswer(ctx.die, ctx.config, it.id, 'seen'))}>{t('confirm.seen')}</Button>}
          <Button size="small" variant="outlined" color="success" sx={{ textTransform: 'none' }} disabled={busy || (it.kind === 'file' && it.state === 'pending')}
            data-testid="confirm-agree" onClick={() => void run(() => productionApi.confirmAnswer(ctx.die, ctx.config, it.id, 'agreed'))}>{t('confirm.agree')}</Button>
          <Button size="small" variant="outlined" color="error" sx={{ textTransform: 'none' }} disabled={busy || (it.kind === 'file' && it.state === 'pending')}
            onClick={() => setWhy({ id: it.id, text: '' })}>{t('confirm.disagree')}</Button>
          {why?.id === it.id && (
            <Box sx={{ display: 'flex', gap: 0.5, flexBasis: '100%' }}>
              <TextField size="small" fullWidth label={t('confirm.reason')} value={why.text} onChange={(e) => setWhy({ ...why, text: e.target.value })} />
              <Button size="small" variant="contained" color="error" sx={{ textTransform: 'none' }} disabled={busy || !why.text.trim()}
                onClick={() => void run(async () => { await productionApi.confirmAnswer(ctx.die, ctx.config, it.id, 'disagreed', why.text); setWhy(null); })}>{t('confirm.send')}</Button>
            </Box>
          )}
        </Box>
      ))}
    </Paper>
  );
};

export default ToConfirmPanel;
