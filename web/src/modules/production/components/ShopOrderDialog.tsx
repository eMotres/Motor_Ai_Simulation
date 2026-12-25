// Shop orders on the production's Orders tab (Orders design PR 2, owner 2026-12-17: our orders must match the ERP's): purchases on an
// outside shop (DigiKey, MISUMI, ...).  A shop is a name, not a company: nothing here is sent to anybody.  Prices and fees show only when
// the server returns them (the order-price view); writers (the orders-and-prices right) create and edit.
import React, { useEffect, useState } from 'react';
import {
  Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, MenuItem, Paper, Table, TableBody, TableCell, TableHead,
  TableRow, TextField, Typography,
} from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import { allocationOk, draftProblems, draftTotal, emptyLine, landedByTarget, lineCents, SHOP_CURRENCIES, SHOP_STATES, withPart, type ShopFee, type ShopLine, type ShopOrder } from '../shopOrders';
import { eurText, rateText, toEur } from '../eurView';
import { useEurRates } from '../useEurRates';
import type { Part, ProdCtx } from '../types';

interface Draft { shop: string; shop_order_number: string; ordered_on: string; received_on: string; currency: string; status: string; notes: string; lines: ShopLine[]; fees: ShopFee[] }
const fromOrder = (o: ShopOrder | null): Draft => o
  ? { shop: o.shop, shop_order_number: o.shop_order_number, ordered_on: o.ordered_on ?? '', received_on: o.received_on ?? '', currency: o.currency,
      status: o.status, notes: o.notes, lines: o.lines.map((l) => ({ ...l })), fees: o.fees.map((f) => ({ ...f })) }
  : { shop: '', shop_order_number: '', ordered_on: new Date().toISOString().slice(0, 10), received_on: '', currency: 'EUR', status: 'ordered', notes: '',
      lines: [emptyLine()], fees: [{ label: 'Shipping', amount: '' }] };

const ShopOrderEditor: React.FC<{ ctx: ProdCtx; parts: Part[]; order: ShopOrder | null; money: boolean; onClose: () => void; onSaved: () => void }> =
  ({ ctx, parts, order, money, onClose, onSaved }) => {
    const { t } = useTranslation('production');
    const [d, setD] = useState<Draft>(() => fromOrder(order));
    const [paste, setPaste] = useState('');
    const eur = useEurRates(money);
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [skipped, setSkipped] = useState<Array<{ row: number; reason: string }>>([]);
    const [noPrice, setNoPrice] = useState(0);
    const [allocAt, setAllocAt] = useState<number | null>(null);          // the line whose allocation is being edited
    const [targets, setTargets] = useState<Array<{ die: string; config: string }>>([]);
    useEffect(() => { if (ctx.canOrder) productionApi.list().then((ps) => setTargets(ps.map((p) => ({ die: p.die, config: p.config })))).catch(() => setTargets([])); }, [ctx.canOrder]);
    const home = `${ctx.die} / ${ctx.config}`;
    const allocText = (l: ShopLine) => {
      if (!l.allocations && !Number(l.to_stock || 0)) return t('shopOrders.allocAll');
      const parts = (l.allocations ?? []).map((a) => `${`${a.die} / ${a.config}` === home ? t('shopOrders.here') : a.config} ${a.qty}`);
      if (Number(l.to_stock || 0)) parts.push(`${t('shopOrders.stock')} ${l.to_stock}`);
      return parts.join(' · ');
    };
    const startAlloc = (i: number) => {
      const l = d.lines[i];
      if (!l.allocations) setLine(i, { allocations: [{ die: ctx.die, config: ctx.config, part_id: l.part_id, qty: Number(l.qty) || 1 }], to_stock: 0 });
      setAllocAt(i);
    };
    const edit = ctx.canOrder;                           // writers only; a reader sees the order as it is
    const problems = draftProblems(d);
    const setLine = (i: number, patch: Partial<ShopLine>) => setD({ ...d, lines: d.lines.map((l, j) => (j === i ? { ...l, ...patch } : l)) });
    const importPaste = async () => {
      setBusy(true); setErr(null);
      try {
        const got = await productionApi.parseShopLines(ctx.die, ctx.config, paste);
        const keep = d.lines.filter((l) => l.code.trim() || l.description.trim());
        setD({ ...d, lines: [...keep, ...got.lines.map((l) => ({ ...emptyLine(), ...l }))] });
        setSkipped(got.skipped); setNoPrice(got.no_price ?? 0); setPaste('');
      } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
    };
    const save = async () => {
      setBusy(true); setErr(null);
      try {
        const body = { ...d, ordered_on: d.ordered_on || null, received_on: d.received_on || null,
          lines: d.lines.map((l) => ({ ...l, part_id: l.part_id || '' })), fees: d.fees.filter((f) => String(f.amount ?? '').trim() !== '') };
        if (order) await productionApi.updateShopOrder(ctx.die, ctx.config, order.id, body); else await productionApi.createShopOrder(ctx.die, ctx.config, body);
        onSaved();
      } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
    };
    const field = (key: keyof Draft, label: string, extra: object = {}) => (
      <TextField size="small" label={label} value={d[key] as string} disabled={!edit} onChange={(e) => setD({ ...d, [key]: e.target.value })} {...extra} />
    );
    return (
      <Dialog open onClose={onClose} maxWidth="lg" fullWidth data-testid="shop-order-dialog">
        <DialogTitle sx={{ fontSize: 16, display: 'flex', alignItems: 'center', gap: 1 }}>
          {order ? `${order.number} · ${order.shop}` : t('shopOrders.new')}<HelpTip title={t('shopOrders.tip')} />
        </DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', pt: 1 }}>
            {field('shop', t('shopOrders.shop'), { inputProps: { 'data-testid': 'shop-name' } })}
            {field('shop_order_number', t('shopOrders.shopNumber'))}
            {field('ordered_on', t('shopOrders.orderedOn'), { type: 'date', InputLabelProps: { shrink: true } })}
            {field('currency', t('shopOrders.currency'), { select: true, sx: { minWidth: 100 }, children: SHOP_CURRENCIES.map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>) })}
            {field('status', t('shopOrders.state'), { select: true, sx: { minWidth: 160 }, children: SHOP_STATES.map((s) => <MenuItem key={s} value={s}>{t(`shopOrders.status.${s}`)}</MenuItem>) })}
            {field('received_on', t('shopOrders.receivedOn'), { type: 'date', InputLabelProps: { shrink: true } })}
          </Box>
          <Paper variant="outlined" sx={{ overflow: 'auto' }}>
            <Table size="small" sx={{ '& td, & th': { fontSize: 12, py: 0.25 } }}>
              <TableHead><TableRow>
                <TableCell>{t('shopOrders.code')}</TableCell><TableCell>{t('shopOrders.mpn')}</TableCell><TableCell>{t('shopOrders.description')}</TableCell>
                <TableCell>{t('shopOrders.part')}</TableCell><TableCell align="right">{t('shopOrders.qty')}</TableCell><TableCell>{t('shopOrders.allocation')}</TableCell>
                {money && <TableCell align="right">{t('shopOrders.unitPrice')}</TableCell>}{money && <TableCell align="right"><span title={t('shopOrders.lineTotalTip')}>{t('shopOrders.lineTotal')}</span></TableCell>}{edit && <TableCell />}
              </TableRow></TableHead>
              <TableBody>
                {d.lines.map((l, i) => (
                  <TableRow key={l.line_id ?? `new-${i}`} data-testid="shop-line">
                    <TableCell><TextField variant="standard" value={l.code} disabled={!edit} onChange={(e) => setLine(i, { code: e.target.value })} /></TableCell>
                    <TableCell><TextField variant="standard" value={l.mpn} disabled={!edit} onChange={(e) => setLine(i, { mpn: e.target.value })} /></TableCell>
                    <TableCell sx={{ minWidth: 200 }}><TextField variant="standard" fullWidth value={l.description} disabled={!edit} onChange={(e) => setLine(i, { description: e.target.value })} /></TableCell>
                    <TableCell sx={{ minWidth: 150 }}>
                      <TextField variant="standard" select fullWidth value={l.part_id} disabled={!edit} onChange={(e) => setLine(i, withPart(l, e.target.value, ctx))}>
                        <MenuItem value="">{t('shopOrders.noPart')}</MenuItem>
                        {parts.map((p) => <MenuItem key={p.id} value={p.id}>{p.name.en || p.name.zh || p.id}</MenuItem>)}
                      </TextField>
                    </TableCell>
                    <TableCell align="right" sx={{ width: 80 }}><TextField variant="standard" value={l.qty} disabled={!edit} inputProps={{ inputMode: 'numeric', style: { textAlign: 'right' } }} onChange={(e) => setLine(i, { qty: e.target.value })} /></TableCell>
                    <TableCell sx={{ minWidth: 140 }}>
                      <Button size="small" disabled={!edit} data-testid="shop-alloc" onClick={() => startAlloc(i)}
                        sx={{ textTransform: 'none', fontSize: 11.5, color: allocationOk(l) ? 'var(--text-2)' : '#f87171', justifyContent: 'flex-start' }}>{allocText(l)}</Button>
                    </TableCell>
                    {money && <TableCell align="right" sx={{ width: 100 }}><TextField variant="standard" value={l.unit_price ?? ''} disabled={!edit} inputProps={{ inputMode: 'decimal', style: { textAlign: 'right' } }} onChange={(e) => setLine(i, { unit_price: e.target.value })} /></TableCell>}
                    {money && <TableCell align="right" sx={{ width: 100 }}><TextField variant="standard" value={l.line_total ?? ''} placeholder={(lineCents({ ...l, line_total: null }) / 100).toFixed(2)} disabled={!edit} inputProps={{ inputMode: 'decimal', style: { textAlign: 'right' } }} onChange={(e) => setLine(i, { line_total: e.target.value })} /></TableCell>}
                    {edit && <TableCell sx={{ width: 36 }}><IconButton size="small" aria-label={t('shopOrders.removeLine')} onClick={() => setD({ ...d, lines: d.lines.filter((_, j) => j !== i) })}><DeleteOutlineIcon sx={{ fontSize: 16 }} /></IconButton></TableCell>}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Paper>
          {allocAt !== null && d.lines[allocAt] && (() => {
            const i = allocAt, l = d.lines[i], allocs = l.allocations ?? [];
            const setAllocs = (a: typeof allocs) => setLine(i, { allocations: a });
            return (
              <Paper variant="outlined" sx={{ p: 1.25, display: 'flex', flexDirection: 'column', gap: 0.75 }} data-testid="shop-alloc-editor">
                <Typography sx={{ fontSize: 12.5, fontWeight: 700 }}>{t('shopOrders.allocFor', { line: l.code || l.description, qty: l.qty })}</Typography>
                {allocs.map((a, k) => (
                  <Box key={k} sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
                    <TextField select size="small" sx={{ minWidth: 260 }} value={`${a.die}\u0000${a.config}`}
                      onChange={(e) => { const [die, config] = e.target.value.split('\u0000'); setAllocs(allocs.map((x, j) => (j === k ? { die, config, part_id: `${die} / ${config}` === home ? l.part_id : '', qty: x.qty } : x))); }}>
                      {[{ die: ctx.die, config: ctx.config }, ...targets.filter((p) => `${p.die} / ${p.config}` !== home)].map((p) => (
                        <MenuItem key={`${p.die}/${p.config}`} value={`${p.die}\u0000${p.config}`}>{`${p.die} / ${p.config}`}</MenuItem>))}
                    </TextField>
                    <TextField size="small" label={t('shopOrders.qty')} value={a.qty} sx={{ width: 90 }} onChange={(e) => setAllocs(allocs.map((x, j) => (j === k ? { ...x, qty: e.target.value } : x)))} />
                    <IconButton size="small" aria-label={t('shopOrders.removeLine')} onClick={() => setAllocs(allocs.filter((_, j) => j !== k))}><DeleteOutlineIcon sx={{ fontSize: 16 }} /></IconButton>
                  </Box>
                ))}
                <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
                  <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setAllocs([...allocs, { die: ctx.die, config: ctx.config, part_id: l.part_id, qty: 1 }])}>{t('shopOrders.addAlloc')}</Button>
                  <TextField size="small" label={t('shopOrders.toStock')} value={l.to_stock ?? 0} sx={{ width: 110 }} onChange={(e) => setLine(i, { to_stock: e.target.value })} />
                  {!allocationOk(l) && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{t('shopOrders.err.allocation')}</Typography>}
                  <Box sx={{ flex: 1 }} />
                  <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} onClick={() => setAllocAt(null)}>{t('shopOrders.done')}</Button>
                </Box>
              </Paper>
            );
          })()}
          {money && order?.landed && order.landed.length > 0 && (
            <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap', alignItems: 'center' }} data-testid="shop-landed">
              <Typography sx={{ fontSize: 12, fontWeight: 700 }}>{t('shopOrders.landed')}</Typography><HelpTip title={t('shopOrders.landedTip')} />
              {landedByTarget(order.landed).map((x) => <Chip key={x.target} size="small" label={`${x.target === 'stock' ? t('shopOrders.stock') : x.target}: ${x.amount.toFixed(2)} ${x.currency}`} />)}
            </Box>
          )}
          {edit && (
            <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start', flexWrap: 'wrap' }}>
              <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setD({ ...d, lines: [...d.lines, emptyLine()] })}>{t('shopOrders.addLine')}</Button>
              <TextField size="small" multiline minRows={2} maxRows={6} sx={{ flex: 1, minWidth: 260 }} label={t('shopOrders.paste')} value={paste}
                onChange={(e) => setPaste(e.target.value)} inputProps={{ 'data-testid': 'shop-paste' }} />
              <Button size="small" variant="outlined" disabled={busy || !paste.trim()} sx={{ textTransform: 'none' }} onClick={() => { void importPaste(); }}>{t('shopOrders.import')}</Button>
            </Box>
          )}
          {noPrice > 0 && <Typography sx={{ fontSize: 12, color: '#f87171' }} data-testid="shop-no-price">{t('shopOrders.noPrice', { count: noPrice })}</Typography>}
          {skipped.length > 0 && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{t('shopOrders.skipped', { list: skipped.map((s) => `${s.row}: ${s.reason}`).join('; ') })}</Typography>}
          {money && (
            <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
              {d.fees.map((f, i) => (
                <Box key={i} sx={{ display: 'flex', gap: 0.5 }}>
                  <TextField size="small" label={t('shopOrders.fee')} value={f.label} disabled={!edit} onChange={(e) => setD({ ...d, fees: d.fees.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} />
                  <TextField size="small" label={d.currency} value={f.amount ?? ''} disabled={!edit} sx={{ width: 100 }} onChange={(e) => setD({ ...d, fees: d.fees.map((x, j) => (j === i ? { ...x, amount: e.target.value } : x)) })} />
                </Box>
              ))}
              {edit && <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setD({ ...d, fees: [...d.fees, { label: '', amount: '' }] })}>{t('shopOrders.addFee')}</Button>}
              <Box sx={{ flex: 1 }} />
              <Typography sx={{ fontWeight: 700 }} data-testid="shop-total">{t('shopOrders.total')}: {draftTotal(d.lines, d.fees).toFixed(2)} {d.currency}{eur && d.currency !== 'EUR' ? ` ≈ ${eurText(toEur(draftTotal(d.lines, d.fees), d.currency, eur))}` : ''}</Typography>
            </Box>
          )}
          <TextField size="small" multiline minRows={1} label={t('shopOrders.notes')} value={d.notes} disabled={!edit} onChange={(e) => setD({ ...d, notes: e.target.value })} />
          {edit && problems.length > 0 && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{problems.map((p) => t(p)).join(' · ')}</Typography>}
          {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
        </DialogContent>
        <DialogActions>
          <Button size="small" onClick={onClose} sx={{ textTransform: 'none' }}>{t('shopOrders.close')}</Button>
          {edit && <Button size="small" variant="contained" disabled={busy || problems.length > 0} sx={{ textTransform: 'none' }} data-testid="shop-save" onClick={() => { void save(); }}>{t('shopOrders.save')}</Button>}
        </DialogActions>
      </Dialog>
    );
  };

/** The production's shop orders under its Orders tab: the list, "New shop order" for writers, the editor; `openId` opens one (the Orders menu). */
const ShopOrdersBlock: React.FC<{ ctx: ProdCtx; parts: Part[]; openId: string | null; onOpened: () => void }> = ({ ctx, parts, openId, onOpened }) => {
  const { t } = useTranslation('production');
  const [rows, setRows] = useState<ShopOrder[]>([]);
  const [money, setMoney] = useState(false);
  const [open, setOpen] = useState<ShopOrder | 'new' | null>(null);
  const eur = useEurRates(money && rows.length > 0);
  const load = () => { productionApi.shopOrders(ctx.die, ctx.config).then((r) => { setRows(r.orders); setMoney(r.money); }).catch(() => setRows([])); };
  useEffect(load, [ctx.die, ctx.config]);
  useEffect(() => { if (openId) { const o = rows.find((r) => r.id === openId); if (o) { setOpen(o); onOpened(); } } }, [openId, rows]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!rows.length && !ctx.canOrder) return null;
  return (
    <Box sx={{ mt: 2 }} data-testid="shop-orders">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.75 }}>
        <Typography sx={{ fontSize: 13.5, fontWeight: 700 }}>{t('shopOrders.title')}</Typography>
        <HelpTip title={t('shopOrders.tip')} />
        {ctx.canOrder && <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid="shop-new" onClick={() => setOpen('new')}>{t('shopOrders.new')}</Button>}
      </Box>
      {rows.length > 0 && (
        <Paper variant="outlined" sx={{ overflow: 'auto' }}>
          <Table size="small" sx={{ '& td, & th': { fontSize: 12.5 } }}>
            <TableHead><TableRow>
              <TableCell>{t('ordersAll.col.number')}</TableCell><TableCell>{t('shopOrders.shop')}</TableCell><TableCell>{t('shopOrders.shopNumber')}</TableCell>
              <TableCell>{t('shopOrders.orderedOn')}</TableCell><TableCell align="center">{t('shopOrders.state')}</TableCell>
              <TableCell align="right">{t('ordersAll.col.lines')}</TableCell>{money && <TableCell align="right">{t('shopOrders.total')}</TableCell>}
              {eur && <TableCell align="right" title={rateText(eur)}>{t('ordersAll.col.totalEur')}</TableCell>}
            </TableRow></TableHead>
            <TableBody>
              {rows.map((o) => (
                <TableRow key={o.id} hover sx={{ cursor: 'pointer' }} onClick={() => setOpen(o)} data-testid="shop-row">
                  <TableCell sx={{ fontWeight: 700 }}>{o.number}</TableCell><TableCell>{o.shop}</TableCell><TableCell>{o.shop_order_number}</TableCell>
                  <TableCell>{o.ordered_on ?? ''}</TableCell>
                  <TableCell align="center"><Chip size="small" label={t(`shopOrders.status.${o.status}`)} sx={{ height: 18, fontSize: 10.5 }} /></TableCell>
                  <TableCell align="right">{o.lines.length}</TableCell>
                  {money && <TableCell align="right">{o.total !== undefined ? `${o.total.toFixed(2)} ${o.currency}` : ''}</TableCell>}
                  {eur && <TableCell align="right">{eurText(o.total !== undefined ? toEur(o.total, o.currency, eur) : null)}</TableCell>}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Paper>
      )}
      {open && <ShopOrderEditor ctx={ctx} parts={parts} money={money || ctx.canOrder} order={open === 'new' ? null : open}
        onClose={() => setOpen(null)} onSaved={() => { setOpen(null); load(); }} />}
    </Box>
  );
};

export default ShopOrdersBlock;
