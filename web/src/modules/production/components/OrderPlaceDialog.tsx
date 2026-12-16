/**
 * "Ordered" with the supplier told in the same click (owner 2026-12-16).  One window shows the order date, the mail exactly as Send would send it
 * (To, CC, subject and body editable; the files; no prices) and the message that goes into the order's own thread in the Discussion, with who
 * of the supplier reads it.  ONE button places the order, posts the message and sends the mail; with no address (or "Send the mail" off) it
 * places and posts only.  The server refuses the step when the order changed since this window opened.
 */
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, Checkbox, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import { mailPossible, placeAction, sendByDefault } from '../orderPlace';
import type { OrderPlacePreview, OrderPlaceResult, ProdCtx } from '../types';
import { sizeText } from './OrderSendDialog';

const OrderPlaceDialog: React.FC<{ ctx: ProdCtx; orderId: string; open: boolean; today: string; onClose: () => void; onPlaced: (res: OrderPlaceResult) => void }> =
  ({ ctx, orderId, open, today, onClose, onPlaced }) => {
    const { t } = useTranslation('production');
    const [pv, setPv] = useState<OrderPlacePreview | null>(null);
    const [day, setDay] = useState(today);
    const [send, setSend] = useState(false);
    const [to, setTo] = useState('');
    const [saveAddr, setSaveAddr] = useState(false);
    const [cc, setCc] = useState('');
    const [subject, setSubject] = useState('');
    const [body, setBody] = useState('');
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [done, setDone] = useState<OrderPlaceResult | null>(null);

    useEffect(() => {
      if (!open) return undefined;
      let live = true;
      setPv(null); setErr(null); setDone(null); setDay(today);
      productionApi.orderPlacePreview(ctx.die, ctx.config, orderId).then((p) => {
        if (!live) return;
        setPv(p); setTo(p.mail.to ?? ''); setSaveAddr(false); setCc(p.mail.cc.join(', ')); setSubject(p.mail.subject); setBody(p.mail.body); setSend(sendByDefault(p));
      }).catch((e) => { if (live) setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); });
      return () => { live = false; };
    }, [open, ctx.die, ctx.config, orderId, today, t]);

    const action = pv ? placeAction(pv, to, send) : 'place_only';
    const place = async () => {
      if (!pv) return;
      setBusy(true); setErr(null);
      try {
        const res = await productionApi.placeOrder(ctx.die, ctx.config, orderId, {
          digest: pv.digest, ...(day ? { ordered_on: day } : {}),
          mail: action === 'place_mail'
            ? { send: true, to: to.trim(), save_address: saveAddr, cc: cc.split(/[,;\s]+/).filter(Boolean), subject, body, confirm_resend: pv.mail.previous_sends.length > 0 }
            : { send: false },
        });
        setDone(res); onPlaced(res);
      } catch (e) { setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); } finally { setBusy(false); }
    };

    const mailResult = done?.mail.result;
    return (
      <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="md" fullWidth data-testid="order-place-dialog">
        <DialogTitle sx={{ fontSize: 15, display: 'flex', alignItems: 'center', gap: 0.5 }}>{t('orders.place.title')}<HelpTip title={t('orders.place.tip')} /></DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, pt: 1 }}>
          {!pv && !err && <Box sx={{ display: 'flex', gap: 1, color: 'var(--text-3)' }}><CircularProgress size={16} /><Typography sx={{ fontSize: 13 }}>{t('loading')}</Typography></Box>}
          {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
          {done && (
            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }} data-testid="order-place-result">
              <Alert severity="success" sx={{ fontSize: 12.5 }}>{t('orders.place.done', { number: done.order.number })}</Alert>
              <Alert severity="success" sx={{ fontSize: 12.5 }}>{t('orders.place.messagePosted')}</Alert>
              {mailResult === 'sent' && <Alert severity="success" sx={{ fontSize: 12.5 }}>{t('orders.send.result.sent', { to: 'to' in done.mail ? done.mail.to : '' })}</Alert>}
              {mailResult === 'skipped' && <Alert severity="info" sx={{ fontSize: 12.5 }}>{t('orders.place.mailSkipped')}</Alert>}
              {(mailResult === 'failed' || mailResult === 'not_configured') && <Alert severity="warning" sx={{ fontSize: 12.5 }} data-testid="order-place-mail-failed">{t('orders.place.mailFailed')}</Alert>}
            </Box>
          )}
          {pv && !done && (
            <>
              {pv.disabled.map((r) => <Alert key={r} severity="warning" sx={{ fontSize: 12.5 }}>{t(`orders.place.disabled.${r}`, r)}</Alert>)}
              <TextField size="small" type="date" label={t('order.placedOn')} value={day} onChange={(e) => setDay(e.target.value)} InputLabelProps={{ shrink: true }} sx={{ maxWidth: 200 }} />
              <Typography sx={{ fontSize: 13, fontWeight: 800, mt: 0.5 }}>{t('orders.place.mailHead')}</Typography>
              {pv.mail.disabled.map((r) => <Alert key={r} severity="warning" sx={{ fontSize: 12.5 }} data-testid="order-place-mail-disabled">{t(`orders.send.disabled.${r}`, r)}</Alert>)}
              {pv.mail.to_missing && !to.trim() && <Alert severity="error" sx={{ fontSize: 12.5 }} data-testid="order-place-no-address">{t('orders.place.noAddress')}</Alert>}
              {pv.mail.previous_sends.length > 0 && (
                <Alert severity="info" sx={{ fontSize: 12.5 }}>
                  {pv.mail.previous_sends.map((s, i) => <div key={i}>{t('orders.send.previous', { at: s.at.slice(0, 16).replace('T', ' '), by: s.by, to: s.to })}</div>)}
                </Alert>
              )}
              <FormControlLabel sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{t('orders.place.sendMail')}</Typography>}
                control={<Checkbox size="small" checked={send && mailPossible(pv, to)} disabled={!mailPossible(pv, to)} onChange={(e) => setSend(e.target.checked)}
                  inputProps={{ 'aria-label': t('orders.place.sendMail'), 'data-testid': 'order-place-send' } as React.InputHTMLAttributes<HTMLInputElement>} />} />
              <TextField size="small" label={t('orders.send.to')} value={to} onChange={(e) => setTo(e.target.value)} error={pv.mail.to_missing === true && !to.trim()}
                placeholder={pv.mail.to_missing ? t('orders.send.toMissing') : undefined} inputProps={{ 'data-testid': 'order-place-to' }} />
              {pv.mail.can_save_address && to.trim() !== '' && to.trim().toLowerCase() !== (pv.mail.to ?? '').toLowerCase() && (
                <FormControlLabel sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{t('orders.send.saveAddress')}</Typography>}
                  control={<Checkbox size="small" checked={saveAddr} onChange={(e) => setSaveAddr(e.target.checked)} inputProps={{ 'aria-label': t('orders.send.saveAddress') }} />} />
              )}
              <TextField size="small" label={t('orders.send.cc')} value={cc} onChange={(e) => setCc(e.target.value)} />
              <TextField size="small" label={t('orders.send.subject')} value={subject} onChange={(e) => setSubject(e.target.value)} />
              <TextField size="small" label={t('orders.send.body')} value={body} onChange={(e) => setBody(e.target.value)} multiline minRows={6} maxRows={14} />
              <Box sx={{ fontSize: 12.5 }}>
                <Typography sx={{ fontSize: 12.5, fontWeight: 700 }}>{t(pv.mail.mode === 'link' ? 'orders.send.filesLink' : 'orders.send.files')}</Typography>
                {pv.mail.files.map((f) => <div key={f.name}>{f.name} · {sizeText(f.bytes)}</div>)}
                <Typography sx={{ fontSize: 12, mt: 0.5 }}>{t('orders.send.pricesNo')}</Typography>
              </Box>
              <Typography sx={{ fontSize: 13, fontWeight: 800, mt: 0.5 }}>{t('orders.place.messageHead')}</Typography>
              {pv.readers_missing
                ? <Alert severity="warning" sx={{ fontSize: 12.5 }} data-testid="order-place-no-readers">{t('orders.place.noReaders')}</Alert>
                : <Typography sx={{ fontSize: 12.5 }} data-testid="order-place-readers">{t('orders.place.readers', { list: pv.readers.join(', ') })}</Typography>}
              <Box data-testid="order-place-message" sx={{ whiteSpace: 'pre-wrap', fontSize: 12.5, p: 1, bgcolor: 'var(--panel-2)', borderRadius: 1, border: '1px solid var(--line-soft)' }}>
                {pv.message[action === 'place_mail' ? 'mail' : 'no_mail'].en}{'\n\n--------\n\n'}<span lang="zh-CN">{pv.message[action === 'place_mail' ? 'mail' : 'no_mail'].zh}</span>
              </Box>
            </>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={onClose} disabled={busy} sx={{ textTransform: 'none' }}>{done ? t('orders.send.close') : t('cancel')}</Button>
          {!done && (
            <Button variant="contained" disabled={busy || !pv || !pv.can_place} onClick={() => void place()} data-testid="order-place-go" sx={{ textTransform: 'none' }}>
              {t(action === 'place_mail' ? 'orders.place.goMail' : 'orders.place.goMessage')}
            </Button>
          )}
        </DialogActions>
      </Dialog>
    );
  };

export default OrderPlaceDialog;
