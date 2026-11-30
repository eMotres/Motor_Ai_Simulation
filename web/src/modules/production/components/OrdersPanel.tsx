/**
 * The Orders tab (owner 2026-11-30): the orders made from the BOM, their statuses and what happens next.  For the production's editors only.
 * Draft -> Ordered -> Paid, each an explicit button (the server audits who and when); Cancelled needs a reason once an order was placed; a draft
 * can be edited and deleted.  Receipts are written into the procurement row.  Prices are shown only when the server sends them (the price right) and
 * are never in the supplier's Excel / ZIP.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, IconButton, Tooltip, FormControlLabel, Switch, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Paper, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from '@mui/material';
import { useTranslation } from 'react-i18next';
import HistoryIcon from '@mui/icons-material/History';
import HelpTip from '../../../components/common/HelpTip';
import { todayLocal } from '../../../lib/today';
import NestingPreview from './NestingPreview';
import { productionApi } from '../api';
import type { ApplyToBom, NestingSettings, OrderDetail, OrderLine, OrderStatus, OrderSummary, ProdCtx, SupplierRec } from '../types';

const STATUS_COLOR: Record<OrderStatus, 'default' | 'info' | 'success' | 'error'> = { draft: 'default', ordered: 'info', paid: 'success', cancelled: 'error' };
const CURRENCIES = ['CNY', 'EUR', 'USD'];

const OrdersPanel: React.FC<{ ctx: ProdCtx; openId: string | null; onOpen: (id: string | null) => void; onShowInBom: (partIds: string[]) => void; onChanged: () => void }> = ({ ctx, openId, onOpen, onShowInBom, onChanged }) => {
  const { t } = useTranslation('production');
  const [list, setList] = useState<OrderSummary[] | null>(null);
  const [detail, setDetail] = useState<OrderDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const lang: 'en' | 'zh' = ctx.uiLang === 'zh' ? 'zh' : 'en';
  const fail = (e: unknown) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
  const loadList = useCallback(() => productionApi.orders(ctx.die, ctx.config).then(setList).catch(fail), [ctx.die, ctx.config]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void loadList(); }, [loadList]);
  useEffect(() => {
    setDetail(null);
    if (openId) void productionApi.order(ctx.die, ctx.config, openId).then(setDetail).catch(fail);
  }, [openId, ctx.die, ctx.config]);                                      // eslint-disable-line react-hooks/exhaustive-deps
  const run = async (fn: () => Promise<OrderDetail | unknown>, back = false) => {
    setBusy(true); setErr(null);
    try {
      const r = await fn();
      if (back) onOpen(null);
      else if (openId) setDetail(await productionApi.order(ctx.die, ctx.config, openId));
      await loadList(); onChanged();
      return r;
    } catch (e) { fail(e); return null; } finally { setBusy(false); }
  };

  if (!openId) {
    return (
      <Box data-testid="orders-list" sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}><Typography sx={{ fontSize: 14, fontWeight: 700 }}>{t('tabs.orders')}</Typography><HelpTip title={t('orders.tip')} /></Box>
        {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
        {list && list.length === 0 && <Typography sx={{ fontSize: 13, color: 'var(--text-3)' }}>{t('orders.none')}</Typography>}
        {list && list.length > 0 && (
          <Paper variant="outlined" sx={{ bgcolor: 'var(--panel-2)', overflow: 'auto' }}>
            <Table size="small" sx={{ '& td, & th': { fontSize: 12.5, borderColor: 'var(--line-soft)' } }}>
              <TableHead><TableRow>
                {['number', 'supplier', 'date', 'positions', 'pieces', 'categories', 'status', 'by'].map((k) => <TableCell key={k}>{t(`orders.col.${k}`)}</TableCell>)}
              </TableRow></TableHead>
              <TableBody>
                {list.map((o) => (
                  <TableRow key={o.id} hover sx={{ cursor: 'pointer' }} data-testid="order-row" onClick={() => onOpen(o.id)}>
                    <TableCell sx={{ fontWeight: 700 }}>{o.number}</TableCell>
                    <TableCell>{o.supplier.name || t('orders.supplierNone')}</TableCell>
                    <TableCell>{o.created_at.slice(0, 10)}</TableCell>
                    <TableCell>{o.lines}</TableCell>
                    <TableCell>{o.pieces}</TableCell>
                    <TableCell>{Object.entries(o.categories).map(([c, n]) => <Chip key={c} size="small" label={`${c} ${n}`} sx={{ mr: 0.5, height: 18, fontSize: 10.5 }} />)}</TableCell>
                    <TableCell><Chip size="small" color={STATUS_COLOR[o.status]} label={t(`orders.status.${o.status}`)} sx={{ height: 20, fontSize: 11 }} /></TableCell>
                    <TableCell>{o.created_by}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Paper>
        )}
      </Box>
    );
  }
  return <OrderView ctx={ctx} order={detail} lang={lang} busy={busy} err={err} run={run} onBack={() => onOpen(null)} onShowInBom={onShowInBom} />;
};

const OrderView: React.FC<{ ctx: ProdCtx; order: OrderDetail | null; lang: 'en' | 'zh'; busy: boolean; err: string | null;
  run: (fn: () => Promise<unknown>, back?: boolean) => Promise<unknown>; onBack: () => void; onShowInBom: (ids: string[]) => void }> = ({ ctx, order, lang, busy, err, run, onBack, onShowInBom }) => {
  const { t } = useTranslation('production');
  const [suppliers, setSuppliers] = useState<SupplierRec[]>([]);
  const [motors, setMotors] = useState('');
  const [spares, setSpares] = useState<Record<string, string>>({});
  const [totals, setTotals] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState('');
  const [recv, setRecv] = useState<Record<string, string>>({});
  const [dialog, setDialog] = useState<null | 'ordered' | 'paid' | 'cancel' | 'revert'>(null);
  const [day, setDay] = useState(() => todayLocal());          // "when it happened" dates open on today's local day (editable)
  const [priceReason, setPriceReason] = useState('');                 // why a PLACED order's price changes (recorded in the price history)
  const [applyPlan, setApplyPlan] = useState<ApplyToBom | null>(null);   // the dry run of *Apply prices to the BOM*, shown before it is written
  const [recvDay, setRecvDay] = useState(() => todayLocal());     // the day of a receipt
  const [reference, setReference] = useState('');
  const [reason, setReason] = useState('');
  const [proof, setProof] = useState('');
  const [prices, setPrices] = useState<Record<string, { unit_price: string; currency: string }>>({});
  const file = useRef<HTMLInputElement>(null);
  const [nest, setNest] = useState<NestingSettings | null>(null);
  const [attachKind, setAttachKind] = useState<'invoice' | 'payment_proof' | 'other'>('invoice');
  useEffect(() => {
    if (!order) return;
    setMotors(String(order.motors)); setNotes(order.notes ?? ''); setNest(order.nesting_settings ?? null);
    setSpares(Object.fromEntries(order.lines.map((l) => [l.part_id, String(l.spares)])));
    setTotals(Object.fromEntries(order.lines.map((l) => [l.part_id, String(l.qty)])));
    setPrices(Object.fromEntries(order.lines.map((l) => [l.part_id, { unit_price: l.price ? String(l.price.unit_price) : '', currency: l.price?.currency ?? 'CNY' }])));
  }, [order]);
  useEffect(() => { void productionApi.suppliers(ctx.die, ctx.config).then(setSuppliers).catch(() => undefined); }, [ctx.die, ctx.config]);
  // a nesting that is queued or running is read again every few seconds until it is ready (it is made in the background)
  const pending = order?.nesting?.status === 'queued' || order?.nesting?.status === 'running';
  useEffect(() => {
    if (!pending || !order) return undefined;
    const h = window.setTimeout(() => { void run(async () => undefined); }, 4000);
    return () => window.clearTimeout(h);
  }, [pending, order]);                                                  // eslint-disable-line react-hooks/exhaustive-deps
  const hasPrices = useMemo(() => !!order && order.totals !== undefined, [order]);
  if (!order) return <Typography sx={{ fontSize: 13, color: 'var(--text-3)' }}>{err ?? t('loading')}</Typography>;
  const draft = order.status === 'draft';
  const open = order.status === 'ordered' || order.status === 'paid';
  const id = order.id;
  const writer = ctx.canOrder;                                  // creating / changing orders and prices is the orders and prices right (an engineer without it reads)
  const draftEdit = draft && writer;
  const nameOf = (l: OrderLine) => l.name[lang] || l.name.en || l.name.zh || l.part_id;
  const saveLines = () => run(() => productionApi.editOrder(ctx.die, ctx.config, id, {
    motors: Number(motors),
    items: order.lines.map((l) => {
      const typed = Number(totals[l.part_id]);
      const sp = Number(spares[l.part_id] || 0);
      const computed = Number(motors) * l.qty_per_motor + sp;
      return { part_id: l.part_id, spares: sp, ...(Number.isFinite(typed) && typed !== computed && (l.qty_edited || typed !== l.qty) ? { qty: typed } : {}) };
    }),
  }));
  const removeLine = (pid: string) => run(() => productionApi.editOrder(ctx.die, ctx.config, id, { items: order.lines.filter((l) => l.part_id !== pid).map((l) => ({ part_id: l.part_id, spares: l.spares, ...(l.qty_edited ? { qty: l.qty } : {}) })) }));
  const invoices = order.attachments.filter((a) => a.kind === 'invoice');
  const priceNow = (l: OrderLine) => ({ unit_price: l.price ? String(l.price.unit_price) : '', currency: l.price?.currency ?? 'CNY' });
  const pricesChanged = order.lines.some((l) => { const p = prices[l.part_id]; return !!p && Number(p.unit_price) > 0 && (p.unit_price !== priceNow(l).unit_price || p.currency !== priceNow(l).currency); });
  const hasStoredPrice = order.lines.some((l) => !!l.price);
  const btn = { textTransform: 'none' as const };
  return (
    <Box data-testid="order-detail" sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Button size="small" variant="outlined" sx={btn} data-testid="orders-all" onClick={onBack}>← {t('orders.all')}</Button>
        <Typography sx={{ fontSize: 15, fontWeight: 800 }}>{order.number}</Typography>
        <Chip size="small" color={STATUS_COLOR[order.status]} label={t(`orders.status.${order.status}`)} data-testid="order-status" />
        <Typography sx={{ fontSize: 13 }}>{order.supplier.name || t('orders.supplierNone')}</Typography>
        {order.po && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>PO {order.po.number}</Typography>}
        <Box sx={{ flex: 1 }} />
        <Button size="small" variant="outlined" sx={btn} data-testid="order-open-bom" onClick={() => onShowInBom(order.lines.map((l) => l.part_id))}>{t('orders.openInBom')}</Button>
        <Button size="small" variant="outlined" sx={btn} onClick={() => void run(() => productionApi.downloadOrderXlsx(ctx.die, ctx.config, id))}>{t('order.excel')}</Button>
        <Button size="small" variant="outlined" sx={btn} onClick={() => void run(() => productionApi.downloadOrderZip(ctx.die, ctx.config, id))}>{t('orders.zip')}</Button>
      </Box>
      {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      {order.status === 'cancelled' && <Alert severity="warning" sx={{ fontSize: 12.5 }}>{t('orders.cancelledNote', { reason: order.cancel_reason || '—' })}</Alert>}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
        {draftEdit && <>
          <TextField size="small" label={t('orders.motors')} value={motors} onChange={(e) => setMotors(e.target.value)} sx={{ width: 90 }} inputProps={{ 'data-testid': 'order-motors' }} />
          <TextField select size="small" label={t('order.supplier')} value={order.supplier.id ?? 'none'} sx={{ minWidth: 240 }} InputLabelProps={{ shrink: true }}
            onChange={(e) => void run(() => productionApi.editOrder(ctx.die, ctx.config, id, { supplier_id: String(e.target.value) }))}>
            <MenuItem value="none">{t('order.supplierNone')}</MenuItem>
            {suppliers.map((s) => <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
          </TextField>
          <Button size="small" variant="outlined" disabled={busy} sx={btn} data-testid="order-save-lines" onClick={() => void saveLines()}>{t('orders.saveLines')}</Button>
          <Tooltip title={order.supplier.id ? '' : t('orders.needSupplier')}><span>
            <Button size="small" variant="contained" disabled={busy || !order.supplier.id} sx={btn} data-testid="order-mark-ordered" onClick={() => { setDay(todayLocal()); setDialog('ordered'); }}>{t('orders.markOrdered')}</Button>
          </span></Tooltip>
          <Button size="small" color="warning" disabled={busy} sx={btn} data-testid="order-delete"
            onClick={() => { if (window.confirm(t('orders.deleteConfirm', { number: order.number }))) void run(() => productionApi.deleteOrder(ctx.die, ctx.config, id), true); }}>{t('orders.delete')}</Button>
        </>}
        {order.status === 'ordered' && writer && <Button size="small" variant="contained" disabled={busy} sx={btn} data-testid="order-mark-paid" onClick={() => { setDay(todayLocal()); setReference(''); setProof(''); setDialog('paid'); }}>{t('orders.markPaid')}</Button>}
        {order.status === 'ordered' && writer && <Button size="small" variant="outlined" disabled={busy} sx={btn} data-testid="order-revert" onClick={() => { setReason(''); setDialog('revert'); }}>{t('orders.revert')}</Button>}
        {(draft || open) && writer && <Button size="small" color="warning" variant="outlined" disabled={busy} sx={btn} data-testid="order-cancel" onClick={() => { setReason(''); setDialog('cancel'); }}>{t('orders.cancel')}</Button>}
        {!draft && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('orders.motorsShown', { n: order.motors })}</Typography>}
        {open && <TextField size="small" type="date" label={t('orders.receivedOn')} value={recvDay} onChange={(e) => setRecvDay(e.target.value)} InputLabelProps={{ shrink: true }} sx={{ width: 160 }} inputProps={{ 'data-testid': 'order-received-on' }} />}
      </Box>
      <Paper variant="outlined" sx={{ bgcolor: 'var(--panel-2)', overflow: 'auto' }}>
        <Table size="small" sx={{ '& td, & th': { fontSize: 12.5, borderColor: 'var(--line-soft)', py: 0.4 } }}>
          <TableHead><TableRow>
            <TableCell>#</TableCell><TableCell>{t('col.title')}</TableCell><TableCell>{t('orders.perMotor')}</TableCell><TableCell>{t('orders.motors')}</TableCell>
            <TableCell>{t('orders.spares')}</TableCell><TableCell>{t('orders.total')}</TableCell>
            {open && <TableCell>{t('orders.received')}</TableCell>}
            {hasPrices && order.status !== 'cancelled' && <TableCell>{t('orders.unitPrice')}</TableCell>}
            {draftEdit && <TableCell />}
          </TableRow></TableHead>
          <TableBody>
            {order.lines.map((l) => (
              <TableRow key={l.part_id} data-testid="order-line">
                <TableCell>{l.position}</TableCell>
                <TableCell>{nameOf(l)}</TableCell>
                <TableCell>{l.qty_per_motor}</TableCell>
                <TableCell>{draftEdit ? motors : l.motors}</TableCell>
                <TableCell>{draftEdit ? <TextField size="small" value={spares[l.part_id] ?? ''} onChange={(e) => setSpares({ ...spares, [l.part_id]: e.target.value })} sx={{ width: 70 }} inputProps={{ 'aria-label': t('orders.spares') }} /> : l.spares}</TableCell>
                <TableCell>
                  {draftEdit ? <TextField size="small" value={totals[l.part_id] ?? ''} onChange={(e) => setTotals({ ...totals, [l.part_id]: e.target.value })} sx={{ width: 80 }} inputProps={{ 'aria-label': t('orders.total') }} /> : l.qty}
                  {l.qty_edited && <Chip size="small" color="warning" label={t('orders.edited', { computed: l.qty_computed })} title={t('orders.editedTip')} sx={{ ml: 0.5, height: 18, fontSize: 10 }} data-testid="order-edited" />}
                </TableCell>
                {open && <TableCell>
                  <Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center' }}>
                    <span>{l.received} / {l.qty}</span>
                    {l.received < l.qty && <>
                      <TextField size="small" placeholder="+" value={recv[l.part_id] ?? ''} onChange={(e) => setRecv({ ...recv, [l.part_id]: e.target.value })} sx={{ width: 64 }} inputProps={{ 'aria-label': t('orders.receiveQty') }} />
                      <Button size="small" sx={{ ...btn, minWidth: 0 }} disabled={busy || !Number(recv[l.part_id])} data-testid="order-receive"
                        onClick={() => void run(async () => { await productionApi.receiveOrder(ctx.die, ctx.config, id, { part_id: l.part_id, qty: Number(recv[l.part_id]), ...(recvDay ? { date: recvDay } : {}) }); setRecv({ ...recv, [l.part_id]: '' }); })}>{t('orders.receive')}</Button>
                    </>}
                  </Box>
                </TableCell>}
                {hasPrices && order.status !== 'cancelled' && <TableCell>
                  <Box sx={{ display: 'flex', gap: 0.5 }}>
                    <TextField size="small" value={prices[l.part_id]?.unit_price ?? ''} onChange={(e) => setPrices({ ...prices, [l.part_id]: { ...(prices[l.part_id] ?? { currency: 'CNY' }), unit_price: e.target.value } })} sx={{ width: 84 }} inputProps={{ 'aria-label': t('orders.unitPrice') }} />
                    <TextField select size="small" value={prices[l.part_id]?.currency ?? 'CNY'} onChange={(e) => setPrices({ ...prices, [l.part_id]: { ...(prices[l.part_id] ?? { unit_price: '' }), currency: String(e.target.value) } })} sx={{ width: 78 }}>
                      {CURRENCIES.map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
                    </TextField>
                    {(l.price?.history?.length ?? 0) > 0 && (
                      <Tooltip title={<Box sx={{ fontSize: 11.5 }}>{(l.price?.history ?? []).map((h, i) => <div key={i}>{h.at.slice(0, 10)} · {h.by} · {h.old ? `${h.old.unit_price} ${h.old.currency}` : '—'} → {h.new.unit_price} {h.new.currency}{h.reason ? ` · ${h.reason}` : ''}</div>)}</Box>}>
                        <IconButton size="small" aria-label={t('orders.priceHistory')} data-testid="order-price-history"><HistoryIcon sx={{ fontSize: 16 }} /></IconButton>
                      </Tooltip>
                    )}
                  </Box>
                </TableCell>}
                {draftEdit && <TableCell><Button size="small" sx={{ ...btn, minWidth: 0 }} disabled={busy || order.lines.length < 2} onClick={() => void removeLine(l.part_id)}>×</Button></TableCell>}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Paper>
      {hasPrices && order.status !== 'cancelled' && (
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }} data-testid="order-prices">
          {pricesChanged && !draft && <TextField size="small" label={t('orders.priceReason')} value={priceReason} onChange={(e) => setPriceReason(e.target.value)} sx={{ minWidth: 240 }}
            inputProps={{ maxLength: 300, 'data-testid': 'order-price-reason' }} />}
          <Button size="small" variant="outlined" disabled={busy || !pricesChanged || (!draft && priceReason.trim().length < 3)} sx={btn} data-testid="order-save-prices"
            onClick={() => void run(async () => { await productionApi.setOrderPrices(ctx.die, ctx.config, id, Object.fromEntries(Object.entries(prices).filter(([, v]) => Number(v.unit_price) > 0).map(([k, v]) => [k, { unit_price: Number(v.unit_price), currency: v.currency }])), priceReason.trim() || undefined); setPriceReason(''); })}>{t('orders.savePrices')}</Button>
          <Button size="small" variant="outlined" disabled={busy || !hasStoredPrice} sx={btn} data-testid="order-apply-bom"
            onClick={() => void run(async () => { setApplyPlan(await productionApi.applyPricesToBom(ctx.die, ctx.config, id, true)); })}>{t('orders.applyBom')}</Button>
          {invoices.length > 0 && <TextField select size="small" value="" label={t('orders.fromInvoice')} sx={{ minWidth: 220 }} InputLabelProps={{ shrink: true }} SelectProps={{ displayEmpty: true }}
            onChange={(e) => e.target.value && void run(() => productionApi.orderPricesFromInvoice(ctx.die, ctx.config, id, String(e.target.value)))}>
            <MenuItem value="">—</MenuItem>
            {invoices.map((a) => <MenuItem key={a.doc_id} value={a.doc_id}>{a.name}</MenuItem>)}
          </TextField>}
          {order.totals && Object.keys(order.totals).length > 0 && <Typography sx={{ fontSize: 12.5 }}>{t('orders.totals')}: {Object.entries(order.totals).map(([c, v]) => `${v} ${c}`).join(' · ')}</Typography>}
          <HelpTip title={t('orders.pricesTip')} />
        </Box>
      )}
      {order.nesting && (
        <Paper variant="outlined" data-testid="order-nesting" sx={{ bgcolor: 'var(--panel-2)', p: 1.25, display: 'flex', flexDirection: 'column', gap: 0.75 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t('orders.nesting.title')}</Typography>
            <Chip size="small" color={order.nesting.status === 'ready' ? 'success' : order.nesting.status === 'failed' || order.nesting.status === 'blocked' ? 'warning' : 'info'}
              label={t(`orders.nesting.status.${order.nesting.status}`)} data-testid="nesting-status" />
            <HelpTip title={t('orders.nesting.tip')} />
            <Button size="small" variant="outlined" disabled={busy || order.status === 'cancelled'} sx={btn} data-testid="nesting-run" onClick={() => void run(() => productionApi.runNesting(ctx.die, ctx.config, id))}>{t('orders.nesting.run')}</Button>
          </Box>
          {order.nesting.error && <Alert severity="warning" sx={{ fontSize: 12 }}>{order.nesting.error.message}</Alert>}
          {order.nesting.blocked.map((b) => <Alert key={b.part_id} severity="warning" sx={{ fontSize: 12 }} data-testid="nesting-blocked">{b.message}</Alert>)}
          {order.nesting.held.map((h) => <Typography key={h.key} sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('orders.nesting.held', { material: h.material, thickness: h.thickness_mm })}</Typography>)}
          {order.nesting.failed.map((f) => <Alert key={f.key} severity="warning" sx={{ fontSize: 12 }} data-testid="nesting-failed">{f.material ? `${f.material}${f.thickness_mm != null ? ` · ${f.thickness_mm} mm` : ''}` : f.key}: {f.message}</Alert>)}
          {order.nesting.groups.length > 0 && (
            <Table size="small" sx={{ '& td, & th': { fontSize: 12.5, borderColor: 'var(--line-soft)', py: 0.3 } }}>
              <TableHead><TableRow>{['material', 'thickness', 'sheet', 'utilisation', 'gap', 'parts', 'layout'].map((k) => <TableCell key={k}>{t(`orders.nesting.col.${k}`)}</TableCell>)}</TableRow></TableHead>
              <TableBody>
                {order.nesting.groups.map((g, gi) => (
                  <TableRow key={g.key} data-testid="nesting-group">
                    <TableCell>{g.material}</TableCell><TableCell>{g.thickness_mm} mm</TableCell><TableCell>{g.width_mm} × {g.length_mm} mm</TableCell>
                    <TableCell>{(100 * g.utilisation).toFixed(1)} %</TableCell><TableCell>{g.gap_mm} mm</TableCell><TableCell>{g.parts}</TableCell>
                    <TableCell><NestingPreview die={ctx.die} config={ctx.config} orderId={id} index={gi} groupKey={`${order.nesting?.key ?? ''}|${g.key}`} label={`${g.material} ${g.thickness_mm} mm`} /></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {draftEdit && nest && (
            <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
              <TextField size="small" label={t('orders.nesting.width')} value={nest.default_width_mm} onChange={(e) => setNest({ ...nest, default_width_mm: Number(e.target.value) })} sx={{ width: 120 }} inputProps={{ 'data-testid': 'nesting-width' }} />
              <TextField size="small" label={t('orders.nesting.gap')} value={nest.gap_mm} onChange={(e) => setNest({ ...nest, gap_mm: Number(e.target.value) })} sx={{ width: 100 }} />
              <FormControlLabel sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{t('orders.nesting.mirror')}</Typography>} control={<Switch size="small" checked={nest.mirror} onChange={(e) => setNest({ ...nest, mirror: e.target.checked })} />} />
              <Button size="small" variant="outlined" disabled={busy} sx={btn} data-testid="nesting-save" onClick={() => void run(() => productionApi.setNestingSettings(ctx.die, ctx.config, id, nest))}>{t('orders.nesting.save')}</Button>
            </Box>
          )}
        </Paper>
      )}
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start', flexWrap: 'wrap' }}>
        <TextField size="small" multiline minRows={2} label={t('orders.notes')} value={notes} onChange={(e) => setNotes(e.target.value)} sx={{ flex: 1, minWidth: 260 }} disabled={order.status === 'cancelled'} />
        <Button size="small" variant="outlined" sx={btn} disabled={busy || notes === (order.notes ?? '') || order.status === 'cancelled'} onClick={() => void run(() => productionApi.editOrder(ctx.die, ctx.config, id, { notes }))}>{t('save')}</Button>
      </Box>
      {hasPrices && order.status !== 'cancelled' && (
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
          <Typography sx={{ fontSize: 12.5, fontWeight: 700 }}>{t('orders.attachments')}</Typography>
          {order.attachments.map((a) => <Chip key={a.doc_id} size="small" label={`${t(`orders.kind.${a.kind}`)}: ${a.name}`} sx={{ height: 20, fontSize: 11 }} />)}
          <TextField select size="small" value={attachKind} onChange={(e) => setAttachKind(e.target.value as typeof attachKind)} sx={{ width: 170 }}>
            {(['invoice', 'payment_proof', 'other'] as const).map((k) => <MenuItem key={k} value={k}>{t(`orders.kind.${k}`)}</MenuItem>)}
          </TextField>
          <input ref={file} type="file" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void run(() => productionApi.attachToOrder(ctx.die, ctx.config, id, f, attachKind)); }} />
          <Button size="small" variant="outlined" sx={btn} disabled={busy} data-testid="order-attach" onClick={() => file.current?.click()}>{t('orders.attach')}</Button>
        </Box>
      )}
      <Box sx={{ fontSize: 11.5, color: 'var(--text-3)' }} data-testid="order-history">
        {order.history.map((h, i) => <span key={i}>{i ? ' → ' : ''}{t(`orders.status.${h.status}`, h.status)} ({h.at.slice(0, 10)}, {h.by}{h.reason ? `: ${h.reason}` : ''})</span>)}
      </Box>
      <Dialog open={applyPlan !== null} onClose={busy ? undefined : () => setApplyPlan(null)} maxWidth="sm" fullWidth data-testid="order-apply-dialog">
        <DialogTitle sx={{ fontSize: 15 }}>{t('orders.applyBom')}</DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1, pt: 1 }}>
          {applyPlan && applyPlan.changes.length === 0 && <Typography sx={{ fontSize: 12.5 }}>{t('orders.applyNothing')}</Typography>}
          {applyPlan && applyPlan.changes.length > 0 && (
            <Table size="small" sx={{ '& td, & th': { fontSize: 12.5, py: 0.3 } }}>
              <TableHead><TableRow><TableCell>{t('col.title')}</TableCell><TableCell>{t('orders.applyOld')}</TableCell><TableCell>{t('orders.applyNew')}</TableCell></TableRow></TableHead>
              <TableBody>{applyPlan.changes.map((c) => {
                const line = order.lines.find((l) => l.part_id === c.part_id);
                return <TableRow key={c.part_id}><TableCell>{line ? nameOf(line) : c.part_id}</TableCell>
                  <TableCell>{c.old.unit_price ?? '—'} {c.old.currency ?? ''}</TableCell><TableCell>{c.new.unit_price} {c.new.currency}</TableCell></TableRow>;
              })}</TableBody>
            </Table>
          )}
          {applyPlan && applyPlan.skipped.map((x) => <Alert key={x.part_id} severity="warning" sx={{ fontSize: 12 }}>{(order.lines.find((l) => l.part_id === x.part_id) ? nameOf(order.lines.find((l) => l.part_id === x.part_id)!) : x.part_id)}: {t(`orders.applySkip.${x.why}`)}</Alert>)}
          {applyPlan && ctx.list !== 'tooling' && order.list !== 'tooling' && applyPlan.changes.length > 0 && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('orders.applyBasis')}</Typography>}
        </DialogContent>
        <DialogActions>
          <Button size="small" disabled={busy} sx={btn} onClick={() => setApplyPlan(null)}>{t('cancel')}</Button>
          <Button size="small" variant="contained" sx={btn} data-testid="order-apply-confirm" disabled={busy || !applyPlan || applyPlan.changes.length === 0}
            onClick={() => { setApplyPlan(null); void run(async () => { await productionApi.applyPricesToBom(ctx.die, ctx.config, id, false); }); }}>{t('orders.applyDo')}</Button>
        </DialogActions>
      </Dialog>
      <Dialog open={dialog !== null} onClose={busy ? undefined : () => setDialog(null)} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ fontSize: 15 }}>{dialog ? t(`orders.dialog.${dialog}`) : ''}</DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, pt: 1 }}>
          {dialog === 'ordered' && <><Typography sx={{ fontSize: 12.5 }}>{t('orders.orderedNote')}</Typography>
            <TextField size="small" type="date" label={t('order.placedOn')} value={day} onChange={(e) => setDay(e.target.value)} InputLabelProps={{ shrink: true }} /></>}
          {dialog === 'paid' && <><Typography sx={{ fontSize: 12.5 }}>{t('orders.paidNote')}</Typography>
            <TextField size="small" type="date" label={t('orders.paidOn')} value={day} onChange={(e) => setDay(e.target.value)} InputLabelProps={{ shrink: true }} />
            <TextField size="small" label={t('orders.reference')} value={reference} onChange={(e) => setReference(e.target.value)} inputProps={{ maxLength: 200 }} />
            <TextField select size="small" label={t('orders.proof')} value={proof} onChange={(e) => setProof(e.target.value)} InputLabelProps={{ shrink: true }} SelectProps={{ displayEmpty: true }}>
              <MenuItem value="">—</MenuItem>
              {order.attachments.filter((a) => a.kind === 'payment_proof').map((a) => <MenuItem key={a.doc_id} value={a.doc_id}>{a.name}</MenuItem>)}
            </TextField></>}
          {dialog === 'revert' && <><Typography sx={{ fontSize: 12.5 }}>{t('orders.revertNote')}</Typography>
            <TextField size="small" label={t('orders.reason')} value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2} inputProps={{ maxLength: 300, 'data-testid': 'order-revert-reason' }} /></>}
          {dialog === 'cancel' && <><Typography sx={{ fontSize: 12.5 }}>{draft ? t('orders.cancelDraftNote') : t('orders.cancelNote')}</Typography>
            <TextField size="small" label={t('orders.reason')} value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2} inputProps={{ maxLength: 500, 'data-testid': 'order-cancel-reason' }} /></>}
        </DialogContent>
        <DialogActions>
          <Button size="small" disabled={busy} sx={btn} onClick={() => setDialog(null)}>{t('cancel')}</Button>
          <Button size="small" variant="contained" sx={btn} data-testid="order-dialog-ok" disabled={busy || ((dialog === 'cancel' && !draft) || dialog === 'revert') && reason.trim().length < 3}
            onClick={() => {
              const d = dialog; setDialog(null);
              if (d === 'ordered') void run(() => productionApi.orderPlaced(ctx.die, ctx.config, id, day || undefined));
              if (d === 'paid') void run(() => productionApi.payOrder(ctx.die, ctx.config, id, { ...(day ? { paid_on: day } : {}), reference, ...(proof ? { proof_doc_id: proof } : {}) }));
              if (d === 'cancel') void run(() => productionApi.cancelOrder(ctx.die, ctx.config, id, reason));
              if (d === 'revert') void run(() => productionApi.revertOrder(ctx.die, ctx.config, id, reason));
            }}>{t('orders.confirm')}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default OrdersPanel;
