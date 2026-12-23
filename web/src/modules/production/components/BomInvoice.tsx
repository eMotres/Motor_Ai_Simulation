/**
 * A factory invoice read by the server agent (owner 2026-11-30).  Upload (or pick an invoice document), "Read" makes a PROPOSAL: nothing is
 * written to the costs or the timeline until the editor confirms lines.  Shown only to who may edit the costs (the same check as PUT costs).
 */
import React, { useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Select, Table, TableBody, TableCell,
  TableHead, TableRow, TextField, Typography,
} from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import { currencyOptions } from '../helpers';
import { useContentLang } from './BilingualText';
import type { DocumentRec, InvoiceEdit, InvoiceLine, InvoiceProposal, InvoiceProposalSummary, Part, ProdCtx } from '../types';

type Draft = { price: string; currency: string; lead: string; on: boolean };

const BomInvoice: React.FC<{ ctx: ProdCtx; parts: Part[]; hasUnsavedEdits: boolean; onDone: () => void }> = ({ ctx, parts, hasUnsavedEdits, onDone }) => {
  const { t } = useTranslation('production');
  const ui = useContentLang();
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [held, setHeld] = useState<string[]>([]);              // confirmed lines whose price a placed order holds: only their lead time was written
  const [docs, setDocs] = useState<DocumentRec[]>([]);
  const [list, setList] = useState<InvoiceProposalSummary[]>([]);
  const [prop, setProp] = useState<InvoiceProposal | null>(null);
  const [draft, setDraft] = useState<Record<string, Draft>>({});

  const fail = (e: unknown) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
  const partName = (id: string) => { const p = parts.find((x) => x.id === id); return p ? (p.name[ui] || p.name.en || p.name.zh || id) : id; };

  const load = async () => {
    try {
      const [d, l] = await Promise.all([productionApi.documents(ctx.die, ctx.config), productionApi.invoices(ctx.die, ctx.config)]);
      setDocs(d.filter((x) => x.kind === 'invoice' && !x.archived_at));
      setList(l);
    } catch (e) { fail(e); }
  };
  useEffect(() => { if (open) void load(); }, [open]);        // eslint-disable-line react-hooks/exhaustive-deps

  const show = (p: InvoiceProposal) => {
    setProp(p);
    setDraft(Object.fromEntries(p.lines.filter((l) => l.status === 'pending').map((l) => [l.line_id, {
      price: l.piece_price == null ? '' : String(l.piece_price), currency: l.currency ?? 'CNY',
      lead: l.lead_time_days == null ? '' : String(l.lead_time_days), on: !l.flags.some((f) => f !== 'qty_mismatch'),
    }])));
  };
  const run = async (fn: () => Promise<void>) => { setBusy(true); setErr(null); try { await fn(); } catch (e) { fail(e); } finally { setBusy(false); } };

  const read = (docId: string) => run(async () => {
    const p = await productionApi.readInvoice(ctx.die, ctx.config, docId, ctx.list);
    if (p.status === 'failed') setErr(t('invoice.readFailed', { reason: t(`invoice.error.${p.error}`, String(p.error)) }));
    else show(p);
    await load();
  });
  const upload = (file: File) => run(async () => {
    const doc = await productionApi.uploadDocument(ctx.die, ctx.config, file, null, null, undefined, undefined, 'invoice');
    await read(doc.id);
  });
  const edit = (l: InvoiceLine): InvoiceEdit => {
    const d = draft[l.line_id];
    const e: InvoiceEdit = { line_id: l.line_id };
    if (d.price.trim() !== String(l.piece_price ?? '')) e.piece_price = d.price.trim() === '' ? null : Number(d.price);
    if (d.currency !== (l.currency ?? 'CNY')) e.currency = d.currency;
    if (d.lead.trim() !== String(l.lead_time_days ?? '')) e.lead_time_days = d.lead.trim() === '' ? null : Number(d.lead);
    return e;
  };
  const confirm = (all: boolean) => run(async () => {
    if (!prop) return;
    const lines = prop.lines.filter((l) => l.status === 'pending' && (all || draft[l.line_id]?.on)).map(edit);
    if (!lines.length) return;
    const r = await productionApi.confirmInvoice(ctx.die, ctx.config, prop.id, { lines });
    show(r.proposal);
    setHeld((r.skipped ?? []).map((x) => `${partName(x.part_id)} (${x.order})`));
    onDone();
    await load();
  });
  const discard = () => run(async () => { if (prop) { await productionApi.discardInvoice(ctx.die, ctx.config, prop.id); setProp(null); await load(); } });
  const pending = prop?.lines.filter((l) => l.status === 'pending') ?? [];

  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
      <Button size="small" sx={{ textTransform: 'none' }} disabled={hasUnsavedEdits} onClick={() => setOpen(true)}>{t('invoice.open')}</Button>
      <HelpTip title={t('invoice.tip')} />
      <Dialog open={open} onClose={busy ? undefined : () => { setOpen(false); setProp(null); setErr(null); setHeld([]); }} maxWidth="lg" fullWidth>
        <DialogTitle sx={{ fontSize: 15 }}>{t('invoice.title')}</DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
          {held.length > 0 && <Alert severity="warning" sx={{ fontSize: 12.5 }} onClose={() => setHeld([])} data-testid="invoice-held">{t('invoice.held', { list: held.join(', ') })}</Alert>}
          {!prop && (
            <>
              <Box sx={{ display: 'flex', gap: 1 }}>
                <Button size="small" variant="outlined" disabled={busy} sx={{ textTransform: 'none' }} onClick={() => input.current?.click()}>{t('invoice.upload')}</Button>
                <input ref={input} type="file" hidden accept=".pdf,.xlsx,.xlsm,.png,.jpg,.jpeg,.webp,.gif"
                  onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void upload(f); }} />
              </Box>
              {docs.map((d) => {
                const mine = list.filter((p) => p.doc_id === d.id);
                return (
                  <Box key={d.id} sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', fontSize: 13 }}>
                    <Box sx={{ minWidth: 220 }}>{d.name}</Box>
                    <Button size="small" disabled={busy} sx={{ textTransform: 'none' }} onClick={() => { void read(d.id); }}>{t('invoice.read')}</Button>
                    {mine.map((p) => (
                      <Button key={p.id} size="small" disabled={busy || p.status === 'failed' || p.status === 'discarded'} sx={{ textTransform: 'none' }}
                        onClick={() => { void run(async () => show(await productionApi.invoice(ctx.die, ctx.config, p.id))); }}>
                        {t(`invoice.status.${p.status}`)} · {p.pending}/{p.lines}
                      </Button>
                    ))}
                  </Box>
                );
              })}
            </>
          )}
          {prop && (
            <>
              <Typography sx={{ fontSize: 13 }}>{prop.doc_name}{prop.invoice_date ? ` · ${prop.invoice_date}` : ''}</Typography>
              <Table size="small" sx={{ '& td, & th': { fontSize: 12.5, borderColor: 'var(--line-soft)', py: 0.5 } }}>
                <TableHead>
                  <TableRow>
                    <TableCell sx={{ width: 40 }} />
                    <TableCell>{t('invoice.col.part')}</TableCell>
                    <TableCell>{t('invoice.col.source')}</TableCell>
                    <TableCell sx={{ width: 110 }}>{t('invoice.col.price')}</TableCell>
                    <TableCell sx={{ width: 70 }}>{t('invoice.col.qty')}</TableCell>
                    <TableCell sx={{ width: 110 }}>{t(ctx.list ? 'invoice.col.storedPiece' : 'invoice.col.storedMotor')}</TableCell>
                    <TableCell sx={{ width: 90 }}>{t('invoice.col.currency')}</TableCell>
                    <TableCell sx={{ width: 90 }}>{t('invoice.col.lead')}</TableCell>
                    <TableCell>{t('invoice.col.flags')}</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {prop.lines.map((l) => {
                    const d = draft[l.line_id];
                    const done = l.status !== 'pending' || !d;
                    return (
                      <TableRow key={l.line_id} sx={done ? { opacity: 0.55 } : undefined}>
                        <TableCell>{!done && <Checkbox size="small" checked={d.on} onChange={(e) => setDraft({ ...draft, [l.line_id]: { ...d, on: e.target.checked } })} />}</TableCell>
                        <TableCell>{partName(l.part_id)}</TableCell>
                        <TableCell>{l.source.line_no}. {l.source.text}{l.qty_invoice != null ? ` ×${l.qty_invoice}` : ''}</TableCell>
                        <TableCell>{done ? l.piece_price : <TextField size="small" value={d.price} onChange={(e) => setDraft({ ...draft, [l.line_id]: { ...d, price: e.target.value } })} />}</TableCell>
                        <TableCell>{l.qty_per_motor || '—'}</TableCell>
                        <TableCell>{(() => {
                          const piece = done ? l.piece_price : (d.price.trim() === '' ? null : Number(d.price));
                          if (piece == null || !Number.isFinite(piece)) return '—';
                          if (l.price_from_order) return l.price_from_order;
                          if (ctx.list) return piece;
                          if (l.price_basis === 'per_order') return Math.round(piece * l.qty_expected * 1e6) / 1e6;
                          return l.qty_per_motor > 0 ? Math.round(piece * l.qty_per_motor * 1e6) / 1e6 : '—';
                        })()}</TableCell>
                        <TableCell>{done ? l.currency : (
                          <Select size="small" value={d.currency} onChange={(e) => setDraft({ ...draft, [l.line_id]: { ...d, currency: String(e.target.value) } })}>
                            {currencyOptions(d.currency).map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
                          </Select>)}</TableCell>
                        <TableCell>{done ? l.lead_time_days : <TextField size="small" value={d.lead} onChange={(e) => setDraft({ ...draft, [l.line_id]: { ...d, lead: e.target.value } })} />}</TableCell>
                        <TableCell>
                          {l.status === 'applied' && <Chip size="small" color="success" label={t('invoice.applied')} />}
                          {l.flags.map((f) => <Chip key={f} size="small" color="warning" sx={{ mr: 0.5 }} label={t(`invoice.flag.${f}`, { expected: l.qty_expected })} />)}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
              {prop.unmatched.length > 0 && (
                <Alert severity="info" sx={{ fontSize: 12.5 }}>
                  <Box sx={{ fontWeight: 600, mb: 0.5 }}>{t('invoice.unmatched')}</Box>
                  {prop.unmatched.map((u) => (
                    <Box key={u.source.line_no}>{u.source.line_no}. {u.source.text} — {t(`invoice.reason.${u.reason}`, u.reason)}{u.unit_price != null ? ` (${u.unit_price} ${u.currency ?? ''})` : ''}</Box>
                  ))}
                </Alert>
              )}
            </>
          )}
        </DialogContent>
        <DialogActions>
          {prop && <Button size="small" disabled={busy} sx={{ textTransform: 'none' }} onClick={() => setProp(null)}>{t('back')}</Button>}
          {prop && prop.status === 'ready' && <Button size="small" color="warning" disabled={busy} sx={{ textTransform: 'none' }} onClick={() => { void discard(); }}>{t('invoice.discard')}</Button>}
          {prop && pending.length > 0 && (
            <>
              <Button size="small" variant="outlined" disabled={busy || !pending.some((l) => draft[l.line_id]?.on)} sx={{ textTransform: 'none' }} onClick={() => { void confirm(false); }}>{t('invoice.confirmSelected')}</Button>
              <Button size="small" variant="contained" disabled={busy} sx={{ textTransform: 'none' }} onClick={() => { void confirm(true); }}>{t('invoice.confirmAll')}</Button>
            </>
          )}
          <Button size="small" disabled={busy} sx={{ textTransform: 'none' }} onClick={() => { setOpen(false); setProp(null); setErr(null); setHeld([]); }}>{t('cancel')}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default BomInvoice;
