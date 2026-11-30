/**
 * Order mode of the BOM (owner 2026-11-30): the parts ticked in the table, a manufacturer from the Directory, "Make order" -> an Excel list and a ZIP
 * of the drawings and models (a DOWNLOAD only: nothing is sent), a PO draft in the Directory, and - as its own later step - "Order placed", which
 * writes the supplier and the order date into the procurement rows.  There is no price anywhere in it.
 */
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, MenuItem, Paper, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import type { BomRow, OrderSummary, Part, ProdCtx, SupplierRec } from '../types';

export const defaultQty = (row: BomRow, orderQuantity: number, tooling: boolean): number =>
  tooling ? Math.max(0, row.qty_per_motor) : (row.order_total || Math.max(0, row.qty_per_motor) * Math.max(0, orderQuantity));

const BomOrder: React.FC<{ ctx: ProdCtx; parts: Part[]; rows: BomRow[]; picked: ReadonlySet<string>; orderQuantity: number; lang: 'en' | 'zh'; onUnpick: (id: string) => void; onDone: () => void }> =
  ({ ctx, parts, rows, picked, orderQuantity, lang, onUnpick, onDone }) => {
    const { t } = useTranslation('production');
    const [suppliers, setSuppliers] = useState<SupplierRec[]>([]);
    const [supplier, setSupplier] = useState('');
    const [qty, setQty] = useState<Record<string, string>>({});
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [made, setMade] = useState<OrderSummary | null>(null);
    const [day, setDay] = useState('');
    const tooling = ctx.list === 'tooling';
    useEffect(() => { void productionApi.suppliers(ctx.die, ctx.config).then(setSuppliers).catch((e) => setErr(String(e))); }, [ctx.die, ctx.config]);
    const lines = rows.filter((r) => picked.has(r.part_id));
    const nameOf = (id: string) => { const p = parts.find((x) => x.id === id); return p ? (p.name[lang] || p.name.en || p.name.zh || id) : id; };
    const qtyOf = (r: BomRow) => qty[r.part_id] ?? String(defaultQty(r, orderQuantity, tooling));
    const valid = lines.length > 0 && !!supplier && lines.every((r) => { const n = Number(qtyOf(r)); return Number.isInteger(n) && n > 0; });
    const fail = (e: unknown) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
    const make = async () => {
      setBusy(true); setErr(null);
      try { setMade(await productionApi.makeOrder(ctx.die, ctx.config, supplier, lines.map((r) => ({ part_id: r.part_id, qty: Number(qtyOf(r)) })), ctx.list)); }
      catch (e) { fail(e); } finally { setBusy(false); }
    };
    const run = (fn: () => Promise<unknown>) => { setErr(null); void fn().catch(fail); };
    return (
      <Paper variant="outlined" data-testid="order-panel" sx={{ bgcolor: 'var(--panel-2)', borderRadius: 1.5, p: 1.25, display: 'flex', flexDirection: 'column', gap: 1 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t('order.title')}</Typography>
          <HelpTip title={t('order.tip')} />
          <TextField select size="small" label={t('order.supplier')} value={supplier} onChange={(e) => setSupplier(e.target.value)} sx={{ minWidth: 260 }} data-testid="order-supplier"
            disabled={!!made} InputLabelProps={{ shrink: true }} SelectProps={{ displayEmpty: true }}>
            <MenuItem value="">—</MenuItem>
            {suppliers.map((s) => <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
          </TextField>
          {!made && <Button size="small" variant="contained" disabled={!valid || busy} sx={{ textTransform: 'none' }} data-testid="order-make" onClick={() => void make()}>{t('order.make')}</Button>}
        </Box>
        {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
        {lines.length === 0 && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('order.nothingPicked')}</Typography>}
        {lines.length > 0 && (
          <Table size="small" sx={{ '& td, & th': { fontSize: 12.5, py: 0.4, borderColor: 'var(--line-soft)' } }}>
            <TableHead><TableRow><TableCell>{t('col.title')}</TableCell><TableCell sx={{ width: 120 }}>{t('order.qty')}</TableCell><TableCell sx={{ width: 40 }} /></TableRow></TableHead>
            <TableBody>
              {lines.map((r) => (
                <TableRow key={r.part_id}>
                  <TableCell>{nameOf(r.part_id)}</TableCell>
                  <TableCell><TextField size="small" value={qtyOf(r)} disabled={!!made} error={!(Number.isInteger(Number(qtyOf(r))) && Number(qtyOf(r)) > 0)}
                    onChange={(e) => setQty((q) => ({ ...q, [r.part_id]: e.target.value }))} inputProps={{ 'aria-label': t('order.qty') }} sx={{ width: 100, '& input': { fontSize: 12.5, py: 0.3 } }} /></TableCell>
                  <TableCell>{!made && <Button size="small" sx={{ minWidth: 0, fontSize: 11 }} onClick={() => onUnpick(r.part_id)}>×</Button>}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {made && (
          <Box data-testid="order-result" sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}>
            <Alert severity="success" sx={{ fontSize: 12.5 }}>{t('order.made', { supplier: made.supplier.name, number: made.po?.number ?? '' })}</Alert>
            <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
              <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid="order-xlsx" onClick={() => run(() => productionApi.downloadOrderXlsx(ctx.die, ctx.config, made.id))}>{t('order.excel')}</Button>
              {made.has_package
                ? <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid="order-zip" onClick={() => run(() => productionApi.downloadOrderZip(ctx.die, ctx.config, made.id))}>{t('order.zip', { count: made.files })}</Button>
                : <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }} data-testid="order-no-zip">{t('order.noZip')}</Typography>}
            </Box>
            {made.status === 'cancelled' ? <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('order.discardTip')}</Typography> : made.status === 'draft' ? (
              <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
                <TextField size="small" type="date" label={t('order.placedOn')} value={day} onChange={(e) => setDay(e.target.value)} InputLabelProps={{ shrink: true }} sx={{ width: 170 }} />
                <Button size="small" variant="contained" sx={{ textTransform: 'none' }} data-testid="order-placed"
                  onClick={() => run(async () => { const r = await productionApi.orderPlaced(ctx.die, ctx.config, made.id, day || undefined); setMade({ ...made, ...r.order }); onDone(); })}>{t('order.placed')}</Button>
                <HelpTip title={t('order.placedTip')} />
                <Button size="small" color="warning" sx={{ textTransform: 'none' }} data-testid="order-discard" title={t('order.discardTip')}
                  onClick={() => run(async () => { const r = await productionApi.discardOrder(ctx.die, ctx.config, made.id); setMade({ ...made, ...r.order }); })}>{t('order.discard')}</Button>
              </Box>
            ) : <Typography sx={{ fontSize: 12.5, color: '#10b981' }}>{t('order.placedDone', { day: made.placed_on ?? '' })}</Typography>}
          </Box>
        )}
      </Paper>
    );
  };

export default BomOrder;
