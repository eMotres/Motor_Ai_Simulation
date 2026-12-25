/**
 * Order mode of the BOM (owner 2026-11-30): the parts ticked in the table, a manufacturer from the Directory, "Make order" -> an Excel list and a ZIP
 * of the drawings and models (a DOWNLOAD only: nothing is sent), a PO draft in the Directory, and - as its own later step - "Order placed", which
 * writes the supplier and the order date into the procurement rows.  There is no price anywhere in it.
 */
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Paper, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { todayLocal } from '../../../lib/today';
import { productionApi } from '../api';
import { totalOf } from '../orderEdit';
import { orderReason, preselectSupplier } from '../orderReadiness';
import { boardQuestions } from '../boardSets';
import type { BoardAnswer, BoardQuestion, BomRow, OrderSummary, Part, ProdCtx, SupplierForm, SupplierRec } from '../types';
import BoardOrderDialog from './BoardOrderDialog';
import OrderPlaceDialog from './OrderPlaceDialog';

export const defaultQty = (row: BomRow, orderQuantity: number, tooling: boolean): number =>
  tooling ? Math.max(0, row.qty_per_motor) : (row.order_total || Math.max(0, row.qty_per_motor) * Math.max(0, orderQuantity));

const BomOrder: React.FC<{ ctx: ProdCtx; parts: Part[]; rows: BomRow[]; picked: ReadonlySet<string>; orderQuantity: number; lang: 'en' | 'zh'; onUnpick: (id: string) => void; onDone: () => void; onCreated?: (orderId: string) => void; onClear: () => void; onOpenOrder?: (id: string) => void }> =
  ({ ctx, parts, rows, picked, orderQuantity, lang, onUnpick, onDone, onCreated, onClear, onOpenOrder }) => {
    const { t } = useTranslation('production');
    const [suppliers, setSuppliers] = useState<SupplierRec[]>([]);
    const [supplier, setSupplier] = useState('');
    const [qty, setQty] = useState<Record<string, string>>({});
    const [spares, setSpares] = useState<Record<string, string>>({});
    const [motors, setMotors] = useState(String(ctx.list === 'tooling' ? 1 : Math.max(1, orderQuantity)));
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [made, setMade] = useState<OrderSummary | null>(null);
    const [adding, setAdding] = useState(false);
    const [tried, setTried] = useState(false);          // the person pressed the disabled button: the missing field is shown in red
    const [form, setForm] = useState<SupplierForm>({ legal_name: '', role: 'supplier' });
    const reloadSuppliers = () => productionApi.suppliers(ctx.die, ctx.config).then(setSuppliers);
    const saveSupplier = async () => {
      setBusy(true); setErr(null);
      try {
        const r = await productionApi.addSupplier(ctx.die, ctx.config, form);
        await reloadSuppliers();
        setSupplier(r.supplier.id); setAdding(false); setForm({ legal_name: '', role: 'supplier' });
      } catch (e) { setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); } finally { setBusy(false); }
    };
    const [placeOpen, setPlaceOpen] = useState(false);            // "Ordered": the place window (date, mail, message; OrderPlaceDialog)
    const tooling = ctx.list === 'tooling';
    useEffect(() => {
      void productionApi.suppliers(ctx.die, ctx.config).then((list) => { setSuppliers(list); setSupplier((cur) => preselectSupplier(list, cur)); })
        .catch((e) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })));
    }, [ctx.die, ctx.config]);                                          // eslint-disable-line react-hooks/exhaustive-deps
    const lines = rows.filter((r) => picked.has(r.part_id));
    const nameOf = (id: string) => { const p = parts.find((x) => x.id === id); return p ? (p.name[lang] || p.name.en || p.name.zh || id) : id; };
    const sparesOf = (r: BomRow) => Number(spares[r.part_id] || 0);
    const computed = (r: BomRow) => totalOf(r, Number(motors) || 0, sparesOf(r), tooling);
    const qtyOf = (r: BomRow) => qty[r.part_id] ?? String(computed(r));
    const motorsOk = Number.isInteger(Number(motors)) && Number(motors) > 0;
    const reason = orderReason({ picked: lines.length, supplier, motorsOk,
      qtysOk: lines.every((r) => { const n = Number(qtyOf(r)); return Number.isInteger(n) && n > 0; }),
      sparesOk: lines.every((r) => Number.isInteger(sparesOf(r)) && sparesOf(r) >= 0) });
    const valid = reason === null;
    const fail = (e: unknown) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
    const [boards, setBoards] = useState<{ questions: BoardQuestion[]; given: Record<string, BoardAnswer> } | null>(null);   // circuit boards: the variant and the warnings are answered before the order is made
    const make = async (given?: Record<string, BoardAnswer>) => {
      setBusy(true); setErr(null);
      try { const created = await productionApi.makeOrder(ctx.die, ctx.config, supplier, lines.map((r) => ({ part_id: r.part_id, spares: sparesOf(r), ...(qty[r.part_id] !== undefined && Number(qty[r.part_id]) !== computed(r) ? { qty: Number(qty[r.part_id]) } : {}) })), ctx.list, tooling ? undefined : Number(motors), given); setBoards(null); setMade(created); onDone(); onCreated?.(created.id); }       // the Orders tab count is read again
      catch (e) { const questions = boardQuestions(e); setBoards(questions && { questions, given: given ?? {} }); if (!questions) fail(e); } finally { setBusy(false); }
    };
    const run = (fn: () => Promise<unknown>) => { setErr(null); void fn().catch(fail); };
    return (
      <Paper variant="outlined" data-testid="order-panel" sx={{ bgcolor: 'var(--panel-2)', borderRadius: 1.5, p: 1.25, display: 'flex', flexDirection: 'column', gap: 1 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t('order.title')}</Typography>
          <HelpTip title={t('order.tip')} />
          <TextField select size="small" label={t('order.supplier')} value={supplier} onChange={(e) => setSupplier(e.target.value)} sx={{ minWidth: 260 }} data-testid="order-supplier"
            disabled={!!made} required error={tried && !supplier} InputLabelProps={{ shrink: true }} SelectProps={{ displayEmpty: true }}>
            <MenuItem value="">—</MenuItem>
            <MenuItem value="none" data-testid="order-supplier-none">{t('order.supplierNone')}</MenuItem>
            {suppliers.map((s) => <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
          </TextField>
          {!made && <Button size="small" sx={{ textTransform: 'none' }} data-testid="order-add-supplier" onClick={() => setAdding(true)}>{t('order.addSupplier')}</Button>}
          {!made && supplier !== 'none' && suppliers.find((s) => s.id === supplier)?.own && (
            <Button size="small" sx={{ textTransform: 'none' }} data-testid="order-remove-supplier" title={t('order.removeSupplierTip')}
              onClick={() => run(async () => { setSuppliers(await productionApi.removeSupplier(ctx.die, ctx.config, supplier)); setSupplier(''); })}>{t('order.removeSupplier')}</Button>
          )}
          {!tooling && <TextField size="small" label={t('orders.motors')} value={motors} onChange={(e) => { setMotors(e.target.value); setQty({}); }} disabled={!!made} error={!motorsOk} sx={{ width: 90 }} inputProps={{ 'data-testid': 'order-motors-new' }} />}
          {!made && (
            <span onClick={() => { if (!valid) setTried(true); }} style={{ display: 'inline-flex' }}>
              <Button variant="contained" disabled={!valid || busy} sx={{ textTransform: 'none', fontWeight: 700, px: 2.5 }} data-testid="order-make" onClick={() => void make()}>{t('order.make')}</Button>
            </span>
          )}
          {!made && reason && <Typography role="status" data-testid="order-why" sx={{ fontSize: 12.5, color: '#b45309' }}>{t(`order.why.${reason}`)}</Typography>}
          {!made && <Button size="small" sx={{ textTransform: 'none', color: 'var(--text-3)', ml: 'auto' }} data-testid="order-clear" onClick={onClear}>{t('order.clear')}</Button>}
        </Box>
        {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
        {boards && <BoardOrderDialog ctx={ctx} questions={boards.questions} lang={lang} busy={busy} onClose={() => setBoards(null)} onAnswer={(answer) => void make({ ...boards.given, ...answer })} />}
        <Dialog open={adding} onClose={busy ? undefined : () => setAdding(false)} maxWidth="xs" fullWidth>
          <DialogTitle sx={{ fontSize: 15 }}>{t('order.addSupplier')}</DialogTitle>
          <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, pt: 1 }}>
            <TextField size="small" required label={t('order.f.legal')} value={form.legal_name} onChange={(e) => setForm({ ...form, legal_name: e.target.value })} inputProps={{ maxLength: 120, 'data-testid': 'supplier-legal' }} />
            <TextField size="small" label={t('order.f.local')} value={form.local_name ?? ''} onChange={(e) => setForm({ ...form, local_name: e.target.value })} inputProps={{ maxLength: 120 }} />
            <TextField select size="small" label={t('order.f.role')} value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as SupplierForm['role'] })}>
              <MenuItem value="supplier">{t('order.f.roleSupplier')}</MenuItem>
              <MenuItem value="oem_producer">{t('order.f.roleOem')}</MenuItem>
            </TextField>
            <Box sx={{ display: 'flex', gap: 1 }}>
              <TextField size="small" label={t('order.f.country')} value={form.country ?? ''} onChange={(e) => setForm({ ...form, country: e.target.value })} inputProps={{ maxLength: 2 }} sx={{ width: 90 }} />
              <TextField size="small" label={t('order.f.city')} value={form.city ?? ''} onChange={(e) => setForm({ ...form, city: e.target.value })} inputProps={{ maxLength: 120 }} sx={{ flex: 1 }} />
            </Box>
            <TextField size="small" label={t('order.f.contact')} value={form.contact_person ?? ''} onChange={(e) => setForm({ ...form, contact_person: e.target.value })} inputProps={{ maxLength: 120 }} />
            <TextField size="small" label={t('order.f.email')} value={form.email ?? ''} onChange={(e) => setForm({ ...form, email: e.target.value })} inputProps={{ maxLength: 120 }} />
            <TextField size="small" label={t('order.f.phone')} value={form.phone ?? ''} onChange={(e) => setForm({ ...form, phone: e.target.value })} inputProps={{ maxLength: 120 }} />
            <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('order.addSupplierNote')}</Typography>
          </DialogContent>
          <DialogActions>
            <Button size="small" disabled={busy} sx={{ textTransform: 'none' }} onClick={() => setAdding(false)}>{t('cancel')}</Button>
            <Button size="small" variant="contained" disabled={busy || !form.legal_name.trim()} sx={{ textTransform: 'none' }} data-testid="supplier-save" onClick={() => void saveSupplier()}>{t('save')}</Button>
          </DialogActions>
        </Dialog>
        {lines.length === 0 && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('order.nothingPicked')}</Typography>}
        {lines.length > 0 && (
          <Table size="small" sx={{ '& td, & th': { fontSize: 12.5, py: 0.4, borderColor: 'var(--line-soft)' } }}>
            <TableHead><TableRow><TableCell>{t('col.title')}</TableCell><TableCell sx={{ width: 90 }}>{t('orders.spares')}</TableCell><TableCell sx={{ width: 120 }}>{t('orders.total')}</TableCell><TableCell sx={{ width: 40 }} /></TableRow></TableHead>
            <TableBody>
              {lines.map((r) => (
                <TableRow key={r.part_id}>
                  <TableCell>{nameOf(r.part_id)}</TableCell>
                  <TableCell><TextField size="small" value={spares[r.part_id] ?? ''} placeholder="0" disabled={!!made} onChange={(e) => { setSpares((q) => ({ ...q, [r.part_id]: e.target.value })); setQty((q) => { const n = { ...q }; delete n[r.part_id]; return n; }); }} inputProps={{ 'aria-label': t('orders.spares') }} sx={{ width: 70 }} /></TableCell>
                  <TableCell><TextField size="small" value={qtyOf(r)} disabled={!!made} error={!(Number.isInteger(Number(qtyOf(r))) && Number(qtyOf(r)) > 0)}
                    onChange={(e) => setQty((q) => ({ ...q, [r.part_id]: e.target.value }))} inputProps={{ 'aria-label': t('order.qty') }} sx={{ width: 100 }} /></TableCell>
                  <TableCell>{!made && <Button size="small" sx={{ minWidth: 0, fontSize: 11 }} onClick={() => onUnpick(r.part_id)}>×</Button>}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {made && (
          <Box data-testid="order-result" sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}>
            <Alert severity="success" sx={{ fontSize: 12.5 }} action={onOpenOrder ? <Button size="small" data-testid="order-open" onClick={() => onOpenOrder(made.id)}>{t('orders.open')}</Button> : undefined}>{t('order.made', { supplier: made.supplier.name || t('orders.supplierNone'), number: made.number })}</Alert>
            <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
              <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid="order-xlsx" onClick={() => run(() => productionApi.downloadOrderXlsx(ctx.die, ctx.config, made.id))}>{t('order.excel')}</Button>
              {made.has_package
                ? <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid="order-zip" onClick={() => run(() => productionApi.downloadOrderZip(ctx.die, ctx.config, made.id))}>{t('order.zip', { count: made.files })}</Button>
                : <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }} data-testid="order-no-zip">{t('order.noZip')}</Typography>}
            </Box>
            {made.status === 'cancelled' ? <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('order.discardTip')}</Typography> : made.status === 'draft' ? (
              <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
                <Button size="small" variant="contained" sx={{ textTransform: 'none' }} data-testid="order-placed" onClick={() => setPlaceOpen(true)}>{t('order.placed')}</Button>
                <HelpTip title={t('order.placedTip')} />
                <Button size="small" color="warning" sx={{ textTransform: 'none' }} data-testid="order-discard" title={t('order.discardTip')}
                  onClick={() => run(async () => { const r = await productionApi.discardOrder(ctx.die, ctx.config, made.id); setMade({ ...made, ...r.order }); })}>{t('order.discard')}</Button>
              </Box>
            ) : <Typography sx={{ fontSize: 12.5, color: '#10b981' }}>{t('order.placedDone', { day: made.placed_on ?? '' })}</Typography>}
            <OrderPlaceDialog ctx={ctx} orderId={made.id} open={placeOpen} today={todayLocal()} onClose={() => setPlaceOpen(false)}
              onPlaced={(res) => { setMade({ ...made, ...res.order }); onDone(); }} />
          </Box>
        )}
      </Paper>
    );
  };

export default BomOrder;
