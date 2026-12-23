/**
 * "On the site" (owner 2026-12-23): a global admin shows this PDF on the public site as the manual, declaration or datasheet of one shop SKU.  The window
 * first shows what the PDF tells about itself (author, paths, internal names in red); the yes is bound to exactly that file.  The link of a SKU and kind
 * never changes; a newer file of the document waits here for its own yes.
 */
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Table, TableBody, TableCell, TableRow, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { ProductionApiError, productionApi } from '../api';
import type { DocumentRec, ProdCtx, PublicDocKind, PublicReview, PublicTitle } from '../types';

const KINDS: PublicDocKind[] = ['manual', 'declaration', 'datasheet'];
const LANGS = ['en', 'sl', 'zh'] as const;
/** the refusals with their own text; any other one shows what the server said */
const KNOWN = ['archived', 'priced', 'internal', 'superseded', 'not_pdf', 'too_large', 'encrypted_pdf', 'unreadable_pdf', 'file_changed', 'marked_elsewhere', 'die_name_in_title', 'wrong_region'];

const PublicDocDialog: React.FC<{ ctx: ProdCtx; doc: DocumentRec; onClose: () => void; onDone: () => void }> = ({ ctx, doc, onClose, onDone }) => {
  const { t } = useTranslation('production');
  const [seen, setSeen] = useState<PublicReview | null>(null);
  const [sku, setSku] = useState('');
  const [kind, setKind] = useState<PublicDocKind>('manual');
  const [title, setTitle] = useState<PublicTitle>({ en: '', sl: '', zh: '' });
  const [order, setOrder] = useState('0');
  const [revision, setRevision] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const why = (e: unknown) => (e instanceof ProductionApiError && e.code && KNOWN.includes(e.code)
    ? t(`docs.site.refused.${e.code}`) : t('failed', { reason: e instanceof Error ? e.message : String(e) }));

  useEffect(() => {
    let live = true;
    productionApi.publicReview(ctx.die, ctx.config, doc.id).then((r) => {
      if (!live) return;
      const m = r.public;
      setSeen(r);
      setRevision(m && m.state !== 'waiting' ? m.revision : r.revision);
      if (m) { setSku(m.sku); setKind(m.kind); setTitle({ en: m.title.en || '', sl: m.title.sl || '', zh: m.title.zh || '' }); setOrder(String(m.order)); }
    }).catch((e) => { if (live) setErr(why(e)); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ctx.die, ctx.config, doc.id]);

  const state = seen?.public?.state;
  const ready = Boolean(seen && sku.trim() && revision.trim() && LANGS.every((l) => title[l].trim()) && /^\d{1,3}$/.test(order.trim()));
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null);
    try { await fn(); onDone(); } catch (e) { setErr(why(e)); } finally { setBusy(false); }
  };
  const approve = () => run(async () => {
    if (!seen) return;
    const body = { sku: sku.trim(), kind, title, order: Number(order), revision: revision.trim(), sha256: seen.sha256 };
    try { await productionApi.publicApprove(ctx.die, ctx.config, doc.id, body); }
    catch (e) {
      if (!(e instanceof ProductionApiError) || e.code !== 'slot_taken') throw e;
      if (!window.confirm(t('docs.site.replaceConfirm', { sku: body.sku, kind: t(`docs.site.kinds.${kind}`) }))) throw e;
      await productionApi.publicApprove(ctx.die, ctx.config, doc.id, { ...body, replace: true });
    }
  });

  return (
    <Dialog open onClose={busy ? undefined : onClose} maxWidth="sm" fullWidth data-testid="public-doc-dialog">
      <DialogTitle sx={{ fontSize: 15, display: 'flex', alignItems: 'center', gap: 0.5 }}>{t('docs.site.title')}<HelpTip title={t('docs.site.tip')} /></DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
        <Typography sx={{ fontSize: 13, wordBreak: 'break-word' }}>{doc.name}</Typography>
        {!seen && !err && <Box sx={{ display: 'flex', gap: 1, color: 'var(--text-3)' }}><CircularProgress size={16} /><Typography sx={{ fontSize: 13 }}>{t('loading')}</Typography></Box>}
        {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
        {seen && (
          <>
            {state === 'waiting' && <Alert severity="warning" sx={{ fontSize: 12.5 }}>{t('docs.site.waitingText', { rev: seen.public?.revision })}</Alert>}
            {state === 'blocked' && <Alert severity="warning" sx={{ fontSize: 12.5 }}>{t('docs.site.blockedText')}</Alert>}
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
              <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t('docs.site.inside', { pages: seen.pdf.pages })}</Typography><HelpTip title={t('docs.site.insideTip')} />
            </Box>
            <Table size="small" sx={{ '& td': { fontSize: 12.5, borderColor: 'var(--line-soft)', wordBreak: 'break-word' } }}>
              <TableBody>
                {seen.pdf.fields.map((f, i) => (
                  <TableRow key={`${f.key}-${i}`} data-flag={f.flag ?? undefined}>
                    <TableCell sx={{ width: 130, color: 'var(--text-3)' }}>{f.key}</TableCell>
                    <TableCell title={f.flag ? t(`docs.site.flag.${f.flag}`) : undefined} sx={f.flag ? { color: '#f87171', fontWeight: 700 } : undefined}>{f.value}</TableCell>
                  </TableRow>
                ))}
                {seen.pdf.attachments.length > 0 && (
                  <TableRow data-flag="attachment">
                    <TableCell sx={{ color: 'var(--text-3)' }}>{t('docs.site.attachments')}</TableCell>
                    <TableCell sx={{ color: '#f87171', fontWeight: 700 }}>{seen.pdf.attachments.join(', ')}</TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
            <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
              <TextField size="small" label={t('docs.site.sku')} value={sku} onChange={(e) => setSku(e.target.value)} sx={{ flex: '1 1 140px' }} inputProps={{ 'data-testid': 'public-doc-sku' }} />
              <TextField select size="small" label={t('docs.site.kind')} value={kind} onChange={(e) => setKind(e.target.value as PublicDocKind)} sx={{ flex: '1 1 140px' }}>
                {KINDS.map((k) => <MenuItem key={k} value={k}>{t(`docs.site.kinds.${k}`)}</MenuItem>)}
              </TextField>
              <TextField size="small" label={t('docs.site.revision')} value={revision} onChange={(e) => setRevision(e.target.value)} sx={{ width: 100 }} inputProps={{ maxLength: 12 }} />
              <TextField size="small" label={t('docs.site.order')} title={t('docs.site.orderTip')} value={order} onChange={(e) => setOrder(e.target.value)}
                error={!/^\d{1,3}$/.test(order.trim())} sx={{ width: 90 }} inputProps={{ inputMode: 'numeric' }} />
            </Box>
            {LANGS.map((l) => (
              <TextField key={l} size="small" label={t(`docs.site.titleIn.${l}`)} value={title[l]} onChange={(e) => setTitle({ ...title, [l]: e.target.value })} inputProps={{ maxLength: 160 }} />
            ))}
          </>
        )}
      </DialogContent>
      <DialogActions>
        {state && (
          <Button size="small" color="error" disabled={busy} sx={{ textTransform: 'none', mr: 'auto' }} data-testid="public-doc-off"
            onClick={() => { if (window.confirm(t('docs.site.offConfirm'))) void run(() => productionApi.publicTakeDown(ctx.die, ctx.config, doc.id)); }}>{t('docs.site.off')}</Button>
        )}
        <Button size="small" disabled={busy} sx={{ textTransform: 'none' }} onClick={onClose}>{t('docs.site.close')}</Button>
        <Button size="small" variant="contained" disabled={busy || !ready} sx={{ textTransform: 'none' }} data-testid="public-doc-approve" onClick={() => void approve()}>
          {t(state === 'waiting' ? 'docs.site.showNew' : state ? 'docs.site.save' : 'docs.site.show')}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default PublicDocDialog;
