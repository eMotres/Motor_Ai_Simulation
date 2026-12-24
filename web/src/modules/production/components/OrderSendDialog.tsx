/**
 * "Send to supplier" (owner 2026-12-04): the PREVIEW of the order mail and its Send button.  Nothing leaves before Send is pressed here.  The preview shows exactly what
 * the server would send: To (the supplier record's address), CC (editable), Reply-To, subject (editable), the body (editable), the files with their sizes, whether
 * prices ride along, attachment or link, and the earlier sends (a second send asks to confirm).  Send is disabled, with the reason, when it is not possible.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Checkbox, CircularProgress, FormControlLabel, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { productionApi, ProductionApiError } from '../api';
import type { OrderSendPreview, OrderSendRecord, ProdCtx } from '../types';

export const sizeText = (bytes: number): string => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

const OrderSendDialog: React.FC<{ ctx: ProdCtx; orderId: string; open: boolean; onClose: () => void; onSent: () => void }> = ({ ctx, orderId, open, onClose, onSent }) => {
  const { t } = useTranslation('production');
  const [pv, setPv] = useState<OrderSendPreview | null>(null);
  const [to, setTo] = useState('');
  const [saveAddr, setSaveAddr] = useState(false);
  const [cc, setCc] = useState('');
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<OrderSendRecord | null>(null);
  const [confirmAgain, setConfirmAgain] = useState(false);

  const load = useCallback((live: () => boolean) => productionApi.orderSendPreview(ctx.die, ctx.config, orderId).then((p) => {
    if (!live()) return;
    setPv(p); setTo(p.to ?? ''); setSaveAddr(false); setCc(p.cc.join(', ')); setSubject(p.subject); setBody(p.body);
  }).catch((e) => { if (live()) setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); }), [ctx.die, ctx.config, orderId, t]);

  useEffect(() => {
    if (!open) return undefined;
    let live = true;
    setPv(null); setErr(null); setDone(null); setConfirmAgain(false);
    void load(() => live);
    return () => { live = false; };
  }, [open, load]);

  const send = async () => {
    if (!pv) return;
    setBusy(true); setErr(null);
    try {
      const rec = await productionApi.sendOrderMail(ctx.die, ctx.config, orderId, { ...(pv.digest ? { digest: pv.digest } : {}), to: to.trim(), save_address: saveAddr, cc: cc.split(/[,;\s]+/).filter(Boolean), subject, body, confirm_resend: confirmAgain });
      setDone(rec); onSent();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (/already_sent|already sent/i.test(msg)) setConfirmAgain(true);
      else if (e instanceof ProductionApiError && e.code === 'stale_preview') { await load(() => true); setErr(t('orders.send.changed')); }      // the mail as it would go now, to look at again
      else setErr(t('failed', { reason: msg }));
    } finally { setBusy(false); }
  };

  const again = (pv?.previous_sends.length ?? 0) > 0;
  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="md" fullWidth data-testid="order-send-dialog">
      <DialogTitle sx={{ fontSize: 15 }}>{t('orders.send.title')}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, pt: 1 }}>
        {!pv && !err && <Box sx={{ display: 'flex', gap: 1, color: 'var(--text-3)' }}><CircularProgress size={16} /><Typography sx={{ fontSize: 13 }}>{t('loading')}</Typography></Box>}
        {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
        {done && (
          <Alert severity={done.result === 'sent' ? 'success' : 'warning'} data-testid="order-send-result" sx={{ fontSize: 12.5 }}>{t(`orders.send.result.${done.result}`, { to: done.to })}</Alert>
        )}
        {pv && !done && (
          <>
            {pv.disabled.map((r) => <Alert key={r} severity="warning" sx={{ fontSize: 12.5 }} data-testid="order-send-disabled">{t(`orders.send.disabled.${r}`, r)}</Alert>)}
            {again && (
              <Alert severity="info" sx={{ fontSize: 12.5 }} data-testid="order-send-previous">
                {pv.previous_sends.map((s, i) => <div key={i}>{t('orders.send.previous', { at: s.at.slice(0, 16).replace('T', ' '), by: s.by, to: s.to })}</div>)}
                {confirmAgain && <strong>{t('orders.send.confirmAgain')}</strong>}
              </Alert>
            )}
            <TextField size="small" label={t('orders.send.to')} value={to} onChange={(e) => setTo(e.target.value)} error={pv.to_missing === true && !to.trim()}
              placeholder={pv.to_missing ? t('orders.send.toMissing') : undefined} inputProps={{ 'data-testid': 'order-send-to' }} />
            {pv.can_save_address && to.trim() !== '' && to.trim().toLowerCase() !== (pv.to ?? '').toLowerCase() && (
              <FormControlLabel sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{t('orders.send.saveAddress')}</Typography>}
                control={<Checkbox size="small" checked={saveAddr} onChange={(e) => setSaveAddr(e.target.checked)} inputProps={{ 'aria-label': t('orders.send.saveAddress') }} />} />
            )}
            <TextField size="small" label={t('orders.send.cc')} value={cc} onChange={(e) => setCc(e.target.value)} inputProps={{ 'data-testid': 'order-send-cc' }} />
            <TextField size="small" label={t('orders.send.replyTo')} value={pv.reply_to} InputProps={{ readOnly: true }} />
            <TextField size="small" label={t('orders.send.subject')} value={subject} onChange={(e) => setSubject(e.target.value)} />
            <TextField size="small" label={t('orders.send.body')} value={body} onChange={(e) => setBody(e.target.value)} multiline minRows={8} maxRows={18} inputProps={{ 'data-testid': 'order-send-body' }} />
            <Box data-testid="order-send-files" sx={{ fontSize: 12.5 }}>
              <Typography sx={{ fontSize: 12.5, fontWeight: 700 }}>{t(pv.mode === 'link' ? 'orders.send.filesLink' : 'orders.send.files')}</Typography>
              {pv.files.map((f) => (
                <div key={f.name}>{f.name} · {sizeText(f.bytes)}{f.kind === 'package' && pv.mode === 'link' ? ` · ${t('orders.send.asLink', { days: pv.link_days })}` : ''}</div>
              ))}
              {pv.files.find((f) => f.contains) && <Typography sx={{ fontSize: 11.5, color: 'var(--text-3)' }}>{t('orders.send.contains', { count: pv.files.find((f) => f.contains)!.contains!.length })}</Typography>}
              <Typography sx={{ fontSize: 12, mt: 0.5 }} data-testid="order-send-prices">{pv.prices.included ? t('orders.send.pricesYes') : t('orders.send.pricesNo')}</Typography>
              <Typography sx={{ fontSize: 12 }} data-testid="order-send-mode">{t(pv.mode === 'link' ? 'orders.send.modeLink' : 'orders.send.modeAttach', { limit: sizeText(pv.limit_bytes) })}</Typography>
            </Box>
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy} sx={{ textTransform: 'none' }}>{done ? t('orders.send.close') : t('cancel')}</Button>
        {!done && <Button variant="contained" disabled={busy || !pv || !pv.can_send || !to.trim()} onClick={() => void send()} data-testid="order-send-go" sx={{ textTransform: 'none' }}>{confirmAgain ? t('orders.send.sendAgain') : t('orders.send.send')}</Button>}
      </DialogActions>
    </Dialog>
  );
};

export default OrderSendDialog;
