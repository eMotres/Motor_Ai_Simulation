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
import BackToListButton from '../../../components/common/BackToListButton';
import HistoryIcon from '@mui/icons-material/History';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import UndoIcon from '@mui/icons-material/Undo';
import HelpTip from '../../../components/common/HelpTip';
import { todayLocal } from '../../../lib/today';
import NestingPreview from './NestingPreview';
import OrderSendDialog from './OrderSendDialog';
import { useParamsText } from './BoardSet';
import BoardOrderDialog from './BoardOrderDialog';
import OrderPlaceDialog from './OrderPlaceDialog';
import OrderFiles from './OrderFiles';
import OrderQuotations from './OrderQuotations';
import { PartDetailPanel, ExtraDetailPanel } from './PartCard';
import { useRememberedView } from '../../../lib/useRememberedView';
import { canEditPrices, canViewCosts } from '../helpers';
import OrderAddPicker, { type AddData } from './OrderAddPicker';
import { carryPrices, initEdit, isDirty, missingParts, payload, removePart, sameBase, saveProblem, summarise, totalOf, undoRemove, type EditState, type TypedPrice, clearEmptyTotal, totalShown } from '../orderEdit';
import { productionApi, ProductionApiError } from '../api';
import { boardQuestions } from '../boardSets';
import { incomplete, totalText } from '../orderTotals';
import { eurText, rateText, toEur, totalsToEur } from '../eurView';
import { useEurRates } from '../useEurRates';
import type { BoardAnswer, BoardQuestion, NestingSettings, OrderDetail, OrderLine, OrderStatus, OrderSummary, ProdCtx, SupplierRec, Part, DocumentRec, Thread, ProcurementData, CostsData, CategoriesData, BomRow, CostRow } from '../types';

const STATUS_COLOR: Record<OrderStatus, 'default' | 'info' | 'success' | 'error'> = { draft: 'default', ordered: 'info', paid: 'success', cancelled: 'error' };
const CURRENCIES = ['CNY', 'EUR', 'USD'];

const OrdersPanel: React.FC<{ ctx: ProdCtx; openId: string | null; onOpen: (id: string | null) => void; onShowInBom: (partIds: string[]) => void; onShowIn3D?: (partId: string) => void; onChanged: () => void; onDirty?: (dirty: boolean) => void }> = ({ ctx, openId, onOpen, onShowInBom, onShowIn3D, onChanged, onDirty }) => {
  const { t } = useTranslation('production');
  const [list, setList] = useState<OrderSummary[] | null>(null);
  const withTotals = (list ?? []).some((o) => o.totals !== undefined);    // the Total column only for who sees order prices (the server sends totals to nobody else)
  const eur = useEurRates(withTotals);
  const [detail, setDetail] = useState<OrderDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const lang: 'en' | 'zh' = ctx.uiLang === 'zh' ? 'zh' : 'en';
  const fail = (e: unknown) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
  const loadList = useCallback(() => productionApi.orders(ctx.die, ctx.config).then(setList).catch(fail), [ctx.die, ctx.config]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void loadList(); }, [loadList]);
  useEffect(() => {
    setDetail(null);
    let active = true;
    if (openId) void productionApi.order(ctx.die, ctx.config, openId).then((value) => { if (active) setDetail(value); }).catch((e) => { if (active) fail(e); });
    return () => { active = false; };
  }, [openId, ctx.die, ctx.config]);                                      // eslint-disable-line react-hooks/exhaustive-deps
  const run = async (fn: () => Promise<OrderDetail | unknown>, back = false) => {
    setBusy(true); setErr(null);
    try {
      const r = await fn();
      if (back) onOpen(null);
      else if (openId) setDetail(await productionApi.order(ctx.die, ctx.config, openId));
      await loadList(); onChanged();
      return r;
    } catch (e) {
      // somebody else saved this order since it was opened: nothing was written; the page takes the order as it is now and says so
      const now = openId && e instanceof ProductionApiError && e.code === 'changed_meanwhile' ? await productionApi.order(ctx.die, ctx.config, openId).catch(() => null) : null;
      if (now) setDetail(now); else fail(e);
      return null;
    } finally { setBusy(false); }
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
                {['number', 'supplier', 'date', 'positions', 'pieces', ...(withTotals ? ['total'] : []), ...(eur ? ['totalEur'] : []), 'categories', 'status', 'by'].map((k) => <TableCell key={k} title={k === 'totalEur' && eur ? rateText(eur) : undefined}>{t(`orders.col.${k}`)}</TableCell>)}
              </TableRow></TableHead>
              <TableBody>
                {list.map((o) => (
                  <TableRow key={o.id} hover sx={{ cursor: 'pointer' }} data-testid="order-row" onClick={() => onOpen(o.id)}>
                    <TableCell sx={{ fontWeight: 700 }}>{o.number}{o.shop_order && <Typography component="span" sx={{ ml: 0.75, fontSize: 12, color: 'var(--text-3)' }}>{o.shop_order.number}</Typography>}</TableCell>
                    <TableCell>{o.supplier.name || t('orders.supplierNone')}</TableCell>
                    <TableCell>{o.created_at.slice(0, 10)}</TableCell>
                    <TableCell>{o.lines}</TableCell>
                    <TableCell>{o.pieces}</TableCell>
                    {withTotals && <TableCell sx={{ whiteSpace: 'nowrap' }} data-testid="order-row-total">
                      {totalText(o.totals) || '—'}
                      {o.status !== 'cancelled' && incomplete(o.priced, o.lines) && (
                        <Tooltip title={t('orders.totalIncompleteTip')}><Chip size="small" color="warning" variant="outlined" label={t('orders.totalIncomplete', { priced: o.priced ?? 0, lines: o.lines })} sx={{ ml: 0.5, height: 18, fontSize: 10.5 }} /></Tooltip>
                      )}
                    </TableCell>}
                    {eur && <TableCell sx={{ whiteSpace: 'nowrap' }} data-testid="order-row-total-eur">{eurText(totalsToEur(o.totals, eur))}</TableCell>}
                    <TableCell>{Object.entries(o.categories).map(([c, n]) => <Chip key={c} size="small" label={`${t(`bom.group.${c}`, { defaultValue: c })} ${n}`} sx={{ mr: 0.5, height: 18, fontSize: 10.5 }} />)}</TableCell>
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
  return <OrderView key={`${ctx.die}|${ctx.config}|${detail?.id === openId ? detail.id : 'loading'}`} ctx={ctx} order={detail?.id === openId ? detail : null} lang={lang} busy={busy} err={err} run={run} onBack={() => onOpen(null)} onShowInBom={onShowInBom} onShowIn3D={onShowIn3D} onDirty={onDirty} />;
};

const OrderView: React.FC<{ ctx: ProdCtx; order: OrderDetail | null; lang: 'en' | 'zh'; busy: boolean; err: string | null;
  run: (fn: () => Promise<unknown>, back?: boolean) => Promise<unknown>; onBack: () => void; onShowInBom: (ids: string[]) => void; onShowIn3D?: (partId: string) => void; onDirty?: (dirty: boolean) => void;
}> = ({ ctx, order, lang, busy, err, run, onBack, onShowInBom, onShowIn3D, onDirty }) => {
  const { t } = useTranslation('production');
  const [suppliers, setSuppliers] = useState<SupplierRec[]>([]);
  const [edit, setEdit] = useState<EditState>({ motors: '', supplier: 'none', spares: {}, totals: {}, added: [], removed: [] });   // the working copy of the draft's positions (orderEdit.ts)
  const [picker, setPicker] = useState(false);
  const [addData, setAddData] = useState<AddData | null>(null);
  const [addErr, setAddErr] = useState('');
  const [lastRefusal, setLastRefusal] = useState(false);
  const [savedNote, setSavedNote] = useState(false);
  const selectionScope = `production.order.part.${ctx.email}|${ctx.die}|${ctx.config}|${order?.id ?? 'none'}`;
  const [selectedId, setSelectedId] = useRememberedView<string | null>(selectionScope, null, (raw) => raw === null || typeof raw === 'string' ? raw : null);
  const [cardData, setCardData] = useState<{ key: string; parts: Part[]; rows: BomRow[]; documents: DocumentRec[]; threads: Thread[]; procurement: ProcurementData | null; costs: CostsData | null; categories: CategoriesData | null } | null>(null);
  const [costDraft, setCostDraft] = useState<CostRow | null>(null);
  const [cardCostBusy, setCardCostBusy] = useState(false);
  const [cardError, setCardError] = useState<string | null>(null);
  const cardRequest = useRef(0);
  const cardKey = `${ctx.email}|${ctx.die}|${ctx.config}|${order?.id ?? 'none'}|${order?.list ?? 'motor'}|${ctx.role}|${ctx.canEdit}|${ctx.costView ?? ''}|${ctx.canOrder}`;
  const cardList = order?.list === 'tooling' ? 'tooling' as const : undefined;
  const loadCard = useCallback(async () => {
    const [parts, rows, documents, threads, procurement, costs, categories] = await Promise.all([
      productionApi.parts(ctx.die, ctx.config), productionApi.bom(ctx.die, ctx.config, cardList),
      productionApi.documents(ctx.die, ctx.config).catch(() => [] as DocumentRec[]), productionApi.threads(ctx.die, ctx.config).catch(() => [] as Thread[]),
      productionApi.procurement(ctx.die, ctx.config, cardList).catch(() => null),
      (ctx.costView ? ctx.costView !== 'none' : canViewCosts(ctx.role, false, ctx.canOrder)) ? productionApi.costs(ctx.die, ctx.config, cardList).catch(() => null) : Promise.resolve(null),
      ctx.canOrder ? productionApi.categories(ctx.die, ctx.config).catch(() => null) : Promise.resolve(null),
    ]);
    return { key: cardKey, parts, rows, documents, threads, procurement, costs, categories };
  }, [ctx.die, ctx.config, ctx.costView, ctx.canOrder, cardKey, cardList]);
  useEffect(() => {
    if (!order || !selectedId) return undefined;
    const request = ++cardRequest.current;
    void loadCard().then((data) => { if (cardRequest.current === request) { setCardData(data); setCardError(null); } }).catch((e) => { if (cardRequest.current === request) { setCardData(null); setCardError(t('failed', { reason: e instanceof Error ? e.message : String(e) })); } });
    return () => { cardRequest.current++; };
  }, [order?.id, selectedId, loadCard]);
  const [recv, setRecv] = useState<Record<string, string>>({});
  const [shopNumber, setShopNumber] = useState('');
  const paramsText = useParamsText();
  const [dialog, setDialog] = useState<null | 'paid' | 'cancel' | 'revert' | 'shop'>(null);
  const [day, setDay] = useState(() => todayLocal());          // "when it happened" dates open on today's local day (editable)
  const [sendOpen, setSendOpen] = useState(false);
  const [boards, setBoards] = useState<{ questions: BoardQuestion[]; given: Record<string, BoardAnswer>; save: boolean } | null>(null);   // circuit boards: answered before the draft is saved (``save``) or for the draft as it is
  const [placeOpen, setPlaceOpen] = useState(false);              // "Ordered": one window places the order and tells the supplier (OrderPlaceDialog)
  const [priceReason, setPriceReason] = useState('');                 // why a PLACED order's price changes (recorded in the price history)
  const [recvDay, setRecvDay] = useState(() => todayLocal());     // the day of a receipt
  const [reference, setReference] = useState('');
  const [reason, setReason] = useState('');
  const [proof, setProof] = useState('');
  const [qtys, setQtys] = useState<Record<string, string>>({});      // the quantities of a PLACED order while they are edited (a draft has its own working copy)
  const [prices, setPrices] = useState<Record<string, TypedPrice>>({});
  const file = useRef<HTMLInputElement>(null);
  const [nest, setNest] = useState<NestingSettings | null>(null);
  const [attachKind, setAttachKind] = useState<'invoice' | 'payment_proof' | 'other'>('invoice');
  const shown = useRef<OrderDetail | null>(null);                     // the order that the typed values on the screen were made from
  const ownSave = useRef(false);
  const [moved, setMoved] = useState(false);                          // typed values went because the order was changed elsewhere
  useEffect(() => {                                                   // the same order read again (a nesting in work, a download): what is typed and not saved stays
    if (!order) return;
    const before = shown.current;
    shown.current = order;
    if (!sameBase(before, order)) {
      if (before && !ownSave.current && (isDirty(before, edit) || Object.keys(qtys).length > 0)) setMoved(true);
      setEdit(initEdit(order)); setLastRefusal(false); setQtys({});
    }
    ownSave.current = false;
    if (JSON.stringify(before?.nesting_settings) !== JSON.stringify(order.nesting_settings)) setNest(order.nesting_settings ?? null);
    setPrices((typed) => carryPrices(typed, before, order));
  }, [order]);                                                        // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void productionApi.suppliers(ctx.die, ctx.config).then(setSuppliers).catch(() => undefined); }, [ctx.die, ctx.config]);
  // a nesting that is queued or running is read again every few seconds until it is ready (it is made in the background)
  const pending = order?.nesting?.status === 'queued' || order?.nesting?.status === 'running';
  useEffect(() => {
    if (!pending || !order) return undefined;
    const h = window.setTimeout(() => { void run(async () => undefined); }, 4000);
    return () => window.clearTimeout(h);
  }, [pending, order]);                                                  // eslint-disable-line react-hooks/exhaustive-deps
  const hasPrices = useMemo(() => !!order && order.totals !== undefined, [order]);
  const eur = useEurRates(hasPrices && order?.status !== 'cancelled');
  const lineDirty = !!order && order.status === 'draft' && isDirty(order, edit);
  const dirty = !!costDraft || lineDirty;
  useEffect(() => { onDirty?.(dirty); return () => onDirty?.(false); }, [dirty]);                  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {                                                                         // leaving the page with unsaved changes asks first
    if (!dirty) return undefined;
    const h = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', h);
    return () => window.removeEventListener('beforeunload', h);
  }, [dirty]);
  useEffect(() => {
    if (order && selectedId && cardData?.key === cardKey && (!order.lines.some((line) => line.part_id === selectedId && !edit.removed.includes(line.part_id)) ||
      (!cardData.parts.some((part) => part.id === selectedId) && !cardData.costs?.extras.some((extra) => extra.id === selectedId)))) setSelectedId(null);
  }, [order, selectedId, cardData, cardKey, edit.removed, setSelectedId]);
  if (!order) return <Typography sx={{ fontSize: 13, color: 'var(--text-3)' }}>{err ?? t('loading')}</Typography>;
  const draft = order.status === 'draft';
  const open = order.status === 'ordered' || order.status === 'paid';
  const id = order.id;
  const writer = ctx.canOrder;                                  // creating / changing orders and prices is the orders and prices right (an engineer without it reads)
  const draftEdit = draft && writer;
  const nameOf = (l: OrderLine) => l.name[lang] || l.name.en || l.name.zh || l.part_id;
  const motors = edit.motors;
  const problem = saveProblem(order, edit);
  const sum = summarise(order, edit);
  const saveChanges = (given?: Record<string, BoardAnswer>, save = true) => run(async () => {
    setMoved(false);
    const body = save ? payload(order, edit) : order.version ? { version: order.version } : {};
    try { await productionApi.editOrder(ctx.die, ctx.config, id, { ...body, ...(given ? { boards: given } : {}) }); }
    catch (e) {                                                  // nothing was written: what is typed stays while the boards are answered
      const questions = boardQuestions(e);
      setBoards(questions && { questions, given: given ?? {}, save });
      if (!questions) throw e;
      return;
    }
    setBoards(null); ownSave.current = true; setSavedNote(true);
  });
  const leave = () => { if (dirty && !window.confirm(t('orders.unsavedLeave'))) return; onBack(); };
  const navigate = (action: () => void) => { if (cardCostBusy || (dirty && !window.confirm(t('orders.unsavedLeave')))) return; action(); };
  const selectLine = (partId: string | null) => {
    if (cardCostBusy) return;
    if (costDraft && !window.confirm(t('orders.unsavedLeave'))) return;
    setCostDraft(null); setSelectedId(partId);
  };
  const openPicker = () => {
    setPicker(true);
    if (addData) return;
    setAddErr('');
    const list = order.list ? ('tooling' as const) : undefined;
    void Promise.all([productionApi.bom(ctx.die, ctx.config, list), productionApi.parts(ctx.die, ctx.config), productionApi.categories(ctx.die, ctx.config)])
      .then(([rows, ps, cats]) => setAddData({ bom: rows.map((r) => ({ part_id: r.part_id, qty_per_motor: r.qty_per_motor, per_order: r.per_order, fixed_qty: r.fixed_qty })), parts: Object.fromEntries(ps.map((p) => [p.id, p])), cats }))
      .catch((e) => setAddErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })));
  };
  const extra = (pid: string) => ({ name: addData?.parts[pid]?.name, row: addData?.bom.find((r) => r.part_id === pid) ?? { part_id: pid, qty_per_motor: 0 } });
  const remove = (pid: string) => { const r = removePart(order, edit, pid); setEdit(r.state); setLastRefusal(r.refused === 'last'); };
  const addable = addData ? missingParts(addData.bom, addData.cats, order, edit).length : null;
  const sumText = [sum.added ? t('orders.sum.added', { count: sum.added }) : '', sum.removed ? t('orders.sum.removed', { count: sum.removed }) : '', sum.quantities ? t('orders.sum.quantities', { count: sum.quantities }) : '',
    sum.motors ? t('orders.sum.motors') : '', sum.supplier ? t('orders.sum.supplier') : ''].filter(Boolean).join(', ');
  const invoices = order.attachments.filter((a) => a.kind === 'invoice');
  const priceNow = (l: OrderLine) => ({ unit_price: l.price ? String(l.price.unit_price) : '', currency: l.price?.currency ?? 'CNY' });
  const pricesChanged = order.lines.some((l) => { const p = prices[l.part_id]; return !!p && Number(p.unit_price) > 0 && (p.unit_price !== priceNow(l).unit_price || p.currency !== priceNow(l).currency); });
  const qtyEdit = open && writer;                                // more of a part before it is received in full = a larger quantity here (owner 2026-12-22)
  const newQtys = Object.fromEntries(order.lines.filter((l) => qtys[l.part_id] !== undefined && Number(qtys[l.part_id]) !== l.qty).map((l) => [l.part_id, Number(qtys[l.part_id])]));
  const qtysOk = order.lines.every((l) => newQtys[l.part_id] === undefined || (Number.isInteger(newQtys[l.part_id]) && newQtys[l.part_id] >= Math.max(1, l.received)));
  const btn = { textTransform: 'none' as const };
  const readyCard = cardData?.key === cardKey ? cardData : null;
  const selectedLine = order.lines.find((line) => line.part_id === selectedId);
  const selectedPart = selectedLine && readyCard?.parts.find((part) => part.id === selectedLine.part_id);
  const selectedExtra = !selectedPart && selectedLine && readyCard?.costs?.extras.find((extra) => extra.id === selectedLine.part_id);
  const cardCtx = { ...ctx, list: cardList };
  const refreshCard = () => {
    const request = ++cardRequest.current;
    void loadCard().then((data) => { if (cardRequest.current === request) { setCardData(data); setCardError(null); } }).catch((e) => { if (cardRequest.current === request) setCardError(t('failed', { reason: e instanceof Error ? e.message : String(e) })); });
    ctx.reload();
  };
  const saveCardCost = async () => {
    if (!costDraft || cardCostBusy || !canEditPrices(ctx.role, ctx.canEdit, ctx.canOrder)) return;
    setCardCostBusy(true);
    try {
      const latest = await productionApi.costs(ctx.die, ctx.config, cardList);
      const rows = latest.rows.some((row) => row.part_id === costDraft.part_id)
        ? latest.rows.map((row) => row.part_id === costDraft.part_id ? { ...row, unit_price: costDraft.unit_price, currency: costDraft.currency, note: costDraft.note } : row)
        : [...latest.rows, costDraft];
      await productionApi.saveCosts(ctx.die, ctx.config, { rows, extras: latest.extras, margin_pct: latest.margin_pct ?? 0 }, cardList);
      setCostDraft(null); setCardError(null); refreshCard();
    } catch (e) { setCardError(t('failed', { reason: e instanceof Error ? e.message : String(e) })); }
    finally { setCardCostBusy(false); }
  };
  return (
    <Box data-testid="order-detail" sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <BackToListButton testId="orders-all" label={t('orders.all')} onClick={leave} />
        <Typography sx={{ fontSize: 15, fontWeight: 800 }}>{order.number}</Typography>
        {!!order.number_was?.length && <Typography data-testid="order-number-was" sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('orders.numberWas', { list: order.number_was.join(', ') })}</Typography>}
        <Chip size="small" color={STATUS_COLOR[order.status]} label={t(`orders.status.${order.status}`)} data-testid="order-status" />
        {order.supplier_submit && (
          <Tooltip title={t('orders.supplierSubmitTip', { by: order.supplier_submit.by, count: order.supplier_submit.changes })}>
            <Chip size="small" color={['sent', 'queued'].includes(order.supplier_submit.mail ?? '') ? 'info' : 'warning'} variant="outlined" data-testid="order-supplier-submit"
              label={order.supplier_submit.mail === 'sent' ? t('orders.supplierSubmit', { at: order.supplier_submit.at.slice(0, 16).replace('T', ' ') })
                : order.supplier_submit.mail === 'queued' ? t('orders.supplierSubmitQueued', { at: order.supplier_submit.at.slice(0, 16).replace('T', ' ') })
                : t('orders.supplierSubmitNoMail', { at: order.supplier_submit.at.slice(0, 16).replace('T', ' ') })} />
          </Tooltip>
        )}
        <Typography sx={{ fontSize: 13 }}>{order.supplier.name || t('orders.supplierNone')}</Typography>
        {order.po && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>PO {order.po.number}</Typography>}
        {order.shop_order && (
          <Tooltip title={t('orders.shopNumberTip', { by: order.shop_order.by, at: order.shop_order.at.slice(0, 16).replace('T', ' ') })}>
            <Typography data-testid="order-shop-number" sx={{ fontSize: 12.5, overflowWrap: 'anywhere' }}>{t('orders.shopNumberIs', { number: order.shop_order.number, on: order.shop_order.on })}</Typography>
          </Tooltip>
        )}
        <Box sx={{ flex: 1 }} />
        <Button size="small" variant="outlined" sx={btn} data-testid="order-open-bom" onClick={() => navigate(() => onShowInBom(order.lines.map((l) => l.part_id)))}>{t('orders.openInBom')}</Button>
        <Button size="small" variant="outlined" sx={btn} onClick={() => void run(() => productionApi.downloadOrderXlsx(ctx.die, ctx.config, id))}>{t('order.excel')}</Button>
        <Button size="small" variant="outlined" sx={btn} onClick={() => void run(() => productionApi.downloadOrderZip(ctx.die, ctx.config, id))}>{t('orders.zip')}</Button>
        <Tooltip title={t('orders.sumsTip')}><Button size="small" variant="outlined" sx={btn} data-testid="order-sums" onClick={() => void run(() => productionApi.downloadOrderSums(ctx.die, ctx.config, id))}>{t('orders.sums')}</Button></Tooltip>
        {writer && order.status !== 'cancelled' && (
          <Button size="small" variant="outlined" sx={btn} disabled={busy || dirty} data-testid="order-shop-number-edit"
            onClick={() => { setDay(order.shop_order?.on ?? todayLocal()); setShopNumber(order.shop_order?.number ?? ''); setDialog('shop'); }}>{t('orders.shopNumber')}</Button>
        )}
        {writer && order.status !== 'cancelled' && (
          <Button size="small" variant="contained" color="secondary" sx={btn} disabled={busy || dirty} data-testid="order-send" onClick={() => setSendOpen(true)}>{t('orders.send.button')}</Button>
        )}
      </Box>
      {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      {moved && <Alert severity="warning" sx={{ fontSize: 12.5 }} onClose={() => setMoved(false)} data-testid="order-changed-meanwhile">{t('orders.changedMeanwhile')}</Alert>}
      {order.status === 'cancelled' && <Alert severity="warning" sx={{ fontSize: 12.5 }}>{t('orders.cancelledNote', { reason: order.cancel_reason || '—' })}</Alert>}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
        {draftEdit && <>
          <TextField size="small" label={t('orders.motors')} value={motors} onChange={(e) => setEdit({ ...edit, motors: e.target.value })} sx={{ width: 90 }} inputProps={{ 'data-testid': 'order-motors' }} />
          <TextField select size="small" label={t('order.supplier')} value={edit.supplier} sx={{ minWidth: 240 }} InputLabelProps={{ shrink: true }}
            onChange={(e) => setEdit({ ...edit, supplier: String(e.target.value) })}>
            <MenuItem value="none">{t('order.supplierNone')}</MenuItem>
            {suppliers.map((s) => <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
          </TextField>
          <Button size="small" variant="outlined" disabled={busy || addable === 0} sx={btn} data-testid="order-add-position" onClick={openPicker}>{t('orders.add.button')}</Button>
          <Button size="small" variant="contained" color="secondary" disabled={busy || !lineDirty || problem !== null} sx={btn} data-testid="order-save-lines" onClick={() => void saveChanges()}>{t('orders.saveChanges')}</Button>
          <Tooltip title={dirty ? t('orders.saveFirst') : order.supplier.id ? '' : t('orders.needSupplier')}><span>
            <Button size="small" variant="contained" disabled={busy || !order.supplier.id || dirty} sx={btn} data-testid="order-mark-ordered" onClick={() => setPlaceOpen(true)}>{t('orders.markOrdered')}</Button>
          </span></Tooltip>
          <Button size="small" color="warning" disabled={busy} sx={btn} data-testid="order-delete"
            onClick={() => { if (window.confirm(t('orders.deleteConfirm', { number: order.number }))) void run(() => productionApi.deleteOrder(ctx.die, ctx.config, id), true); }}>{t('orders.delete')}</Button>
        </>}
        {order.status === 'ordered' && writer && <Button size="small" variant="contained" disabled={busy} sx={btn} data-testid="order-mark-paid" onClick={() => { setDay(todayLocal()); setReference(''); setProof(''); setDialog('paid'); }}>{t('orders.markPaid')}</Button>}
        {order.status === 'ordered' && writer && <Button size="small" variant="outlined" disabled={busy} sx={btn} data-testid="order-revert" onClick={() => { setReason(''); setDialog('revert'); }}>{t('orders.revert')}</Button>}
        {(draft || open) && writer && <Button size="small" color="warning" variant="outlined" disabled={busy} sx={btn} data-testid="order-cancel" onClick={() => { setReason(''); setDialog('cancel'); }}>{t('orders.cancel')}</Button>}
        {!draft && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('orders.motorsShown', { n: order.motors })}</Typography>}
        {open && <TextField size="small" type="date" label={t('orders.receivedOn')} value={recvDay} onChange={(e) => setRecvDay(e.target.value)} InputLabelProps={{ shrink: true }} sx={{ width: 160 }} inputProps={{ 'data-testid': 'order-received-on' }} />}
        {qtyEdit && Object.keys(newQtys).length > 0 && <Button size="small" variant="contained" disabled={busy || !qtysOk} sx={btn} data-testid="order-save-quantities"
          onClick={() => void run(async () => { setMoved(false); await productionApi.editOrder(ctx.die, ctx.config, id, { quantities: newQtys, ...(order.version ? { version: order.version } : {}) }); ownSave.current = true; })}>{t('orders.saveQuantities')}</Button>}
      </Box>
      {draftEdit && dirty && <Alert severity="info" sx={{ fontSize: 12.5 }} data-testid="order-change-summary">{t('orders.sum.line', { what: sumText })}{problem ? ` · ${t(`orders.problem.${problem}`)}` : ''}</Alert>}
      {draftEdit && lastRefusal && <Alert severity="warning" sx={{ fontSize: 12.5 }} onClose={() => setLastRefusal(false)} data-testid="order-last-refused">{t('orders.removeLast')}</Alert>}
      {draftEdit && !dirty && savedNote && <Alert severity="success" sx={{ fontSize: 12.5 }} onClose={() => setSavedNote(false)} data-testid="order-saved-note">{t('orders.savedNote')}</Alert>}
      {draftEdit && !!order.board_questions?.length && (
        <Alert severity="warning" sx={{ fontSize: 12.5 }} data-testid="order-board-questions" action={(
          <Tooltip title={dirty ? t('orders.saveFirst') : ''}><span>
            <Button size="small" color="inherit" disabled={busy || dirty} sx={btn} data-testid="order-board-answer" onClick={() => setBoards({ questions: order.board_questions ?? [], given: {}, save: false })}>{t('boards.ask.open')}</Button>
          </span></Tooltip>)}>{t('boards.ask.waiting', { names: order.board_questions.map((q) => q.name[lang] || q.name.en || q.name.zh || q.part_id).join(', ') })}</Alert>
      )}
      {boards && <BoardOrderDialog ctx={ctx} questions={boards.questions} lang={lang} busy={busy} onClose={() => setBoards(null)} onAnswer={(answer) => void saveChanges({ ...boards.given, ...answer }, boards.save)} />}
      {draft && !writer && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('orders.positionsNoRight')}</Typography>}
      {order.status === 'ordered' && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }} data-testid="order-positions-locked">{writer ? t('orders.positionsLockedRevert') : t('orders.positionsLocked')}</Typography>}
      {(order.status === 'paid' || order.status === 'cancelled') && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }} data-testid="order-positions-locked">{t('orders.positionsLocked')}</Typography>}
      <Paper variant="outlined" sx={{ bgcolor: 'var(--panel-2)', overflow: 'auto' }}>
        <Table size="small" sx={{ '& td, & th': { fontSize: 12.5, borderColor: 'var(--line-soft)', py: 0.4 } }}>
          <TableHead><TableRow>
            <TableCell>#</TableCell><TableCell>{t('col.title')}</TableCell><TableCell>{t('orders.perMotor')}</TableCell><TableCell>{t('orders.motors')}</TableCell>
            <TableCell>{t('orders.spares')}</TableCell><TableCell>{t('orders.total')}</TableCell>
            {open && <TableCell>{t('orders.received')}</TableCell>}
            {hasPrices && order.status !== 'cancelled' && <TableCell>{t('orders.unitPrice')}</TableCell>}
            {eur && <TableCell title={rateText(eur)}>{t('orders.unitPriceEur')}</TableCell>}
            {draftEdit && <TableCell />}
          </TableRow></TableHead>
          <TableBody>
            {order.lines.map((l) => { const gone = edit.removed.includes(l.part_id); return (
              <TableRow key={l.part_id} data-testid="order-line" data-removed={gone ? 'true' : undefined}
                tabIndex={gone ? undefined : 0} aria-selected={selectedId === l.part_id}
                onKeyDown={(event) => {
                  if (gone || (event.key !== 'Enter' && event.key !== ' ') || (event.target as HTMLElement).closest('button,input,textarea,select,[role="button"],[role="combobox"]')) return;
                  event.preventDefault(); selectLine(selectedId === l.part_id ? null : l.part_id);
                }}
                selected={selectedId === l.part_id} onClick={(event) => {
                  if (gone || (event.target as HTMLElement).closest('button,input,textarea,select,[role="button"],[role="combobox"]')) return;
                  selectLine(selectedId === l.part_id ? null : l.part_id);
                }}
                sx={{ cursor: gone ? undefined : 'pointer', ...(gone ? { opacity: 0.55, '& td:not(:last-child)': { textDecoration: 'line-through' } } : {}) }}>
                <TableCell>{l.position}</TableCell>
                <TableCell>{nameOf(l)}{l.board?.set_id && (
                  <Tooltip title={[t('boards.lineTip'), paramsText(l.board.params)].filter(Boolean).join(' ')}><Chip size="small" variant="outlined" color="info" data-testid="order-line-board" sx={{ ml: 0.5, height: 18, fontSize: 11 }}
                    label={[t('parts.revision', { rev: l.board.revision }), l.board.variant].filter(Boolean).join(' · ')} /></Tooltip>)}</TableCell>
                <TableCell>{l.per_order ? t('bom.perOrder') : l.qty_per_motor}</TableCell>
                <TableCell>{l.per_order ? '' : draftEdit ? motors : l.motors}</TableCell>
                <TableCell>{draftEdit ? <TextField size="small" value={edit.spares[l.part_id] ?? ''} disabled={gone} onClick={(e) => e.stopPropagation()} onChange={(e) => setEdit({ ...edit, spares: { ...edit.spares, [l.part_id]: e.target.value } })} sx={{ width: 70 }} inputProps={{ 'aria-label': t('orders.spares') }} /> : l.spares}</TableCell>
                <TableCell>
                  {draftEdit ? <TextField size="small" value={totalShown(l, edit)} disabled={gone} onBlur={() => setEdit((s) => clearEmptyTotal(s, l.part_id))} onClick={(e) => e.stopPropagation()} onChange={(e) => setEdit({ ...edit, totals: { ...edit.totals, [l.part_id]: e.target.value } })} sx={{ width: 80 }} inputProps={{ 'aria-label': t('orders.total') }} />
                    : qtyEdit ? <Tooltip title={t('orders.placedQtyTip')}><TextField size="small" value={qtys[l.part_id] ?? String(l.qty)} disabled={busy} error={newQtys[l.part_id] !== undefined && !(Number.isInteger(newQtys[l.part_id]) && newQtys[l.part_id] >= Math.max(1, l.received))}
                      onChange={(e) => setQtys({ ...qtys, [l.part_id]: e.target.value })} sx={{ width: 80 }} inputProps={{ 'aria-label': t('orders.total'), 'data-testid': 'order-placed-qty' }} /></Tooltip> : l.qty}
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
                    {writer ? (<>
                    <TextField size="small" value={prices[l.part_id]?.unit_price ?? ''} onChange={(e) => setPrices({ ...prices, [l.part_id]: { ...(prices[l.part_id] ?? { currency: 'CNY' }), unit_price: e.target.value } })} sx={{ width: 84 }} inputProps={{ 'aria-label': t('orders.unitPrice') }} />
                    <TextField select size="small" value={prices[l.part_id]?.currency ?? 'CNY'} onChange={(e) => setPrices({ ...prices, [l.part_id]: { ...(prices[l.part_id] ?? { unit_price: '' }), currency: String(e.target.value) } })} sx={{ width: 78 }}>
                      {CURRENCIES.map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
                    </TextField>
                    </>) : <Typography component="span" sx={{ fontSize: 12.5 }} data-testid="order-price-readonly">{l.price ? `${l.price.unit_price} ${l.price.currency}` : '—'}</Typography>}
                    {l.price?.source === 'quote' && (
                      <Tooltip title={t('orders.quotePriceTip', { qty: l.price.qty_break ?? '', date: (l.price.quoted_at ?? '').slice(0, 10) })}>
                        <Chip size="small" variant="outlined" color="info" label={t('orders.quotePrice', { date: (l.price.quoted_at ?? '').slice(0, 10) })} sx={{ height: 20, fontSize: 10.5, alignSelf: 'center' }} data-testid="order-price-quote" />
                      </Tooltip>
                    )}
                    {l.price?.break_moved && (
                      <Tooltip title={t('orders.breakMovedTip')}>
                        <Chip size="small" color="warning" variant="outlined" label={t('orders.breakMoved')} sx={{ height: 20, fontSize: 10.5, alignSelf: 'center' }} data-testid="order-price-break-moved" />
                      </Tooltip>
                    )}
                    {l.price?.part_changed && (
                      <Tooltip title={t('orders.partChangedTip')}>
                        <Chip size="small" label={t('orders.partChanged')} sx={{ height: 20, fontSize: 10.5, alignSelf: 'center', color: '#fff', bgcolor: '#d97706' }} data-testid="order-price-part-changed" />
                      </Tooltip>
                    )}
                    {l.price?.replaced && (
                      <Tooltip title={t('orders.replacedTip')}>
                        <Chip size="small" color="warning" sx={{ height: 20, fontSize: 10.5, alignSelf: 'center' }} data-testid="order-price-replaced"
                          label={t('orders.replaced', { price: `${l.price.replaced.unit_price ?? '—'} ${l.price.replaced.currency ?? ''}`, source: t(`orders.priceSource.${l.price.replaced.source}`, l.price.replaced.source) })}
                          onDelete={writer ? () => void run(async () => { await productionApi.dismissReplacedPrice(ctx.die, ctx.config, id, l.part_id); }) : undefined} />
                      </Tooltip>
                    )}
                    {(l.price?.history?.length ?? 0) > 0 && (
                      <Tooltip title={<Box sx={{ fontSize: 11.5 }}>{(l.price?.history ?? []).map((h, i) => <div key={i}>{h.at.slice(0, 10)} · {h.by} · {h.old ? `${h.old.unit_price} ${h.old.currency}` : '—'} → {h.new.unit_price} {h.new.currency}{h.reason ? ` · ${h.reason}` : ''}</div>)}</Box>}>
                        <IconButton size="small" aria-label={t('orders.priceHistory')} data-testid="order-price-history"><HistoryIcon sx={{ fontSize: 16 }} /></IconButton>
                      </Tooltip>
                    )}
                  </Box>
                </TableCell>}
                {eur && <TableCell sx={{ whiteSpace: 'nowrap' }} data-testid="order-price-eur">{eurText(Number(prices[l.part_id]?.unit_price) > 0 ? toEur(Number(prices[l.part_id].unit_price), prices[l.part_id].currency, eur) : null)}</TableCell>}
                {draftEdit && <TableCell sx={{ whiteSpace: 'nowrap' }}>{gone
                  ? <Button size="small" sx={btn} startIcon={<UndoIcon sx={{ fontSize: 16 }} />} disabled={busy} data-testid="order-line-undo" onClick={() => setEdit(undoRemove(edit, l.part_id))}>{t('orders.undo')}</Button>
                  : <Button size="small" sx={btn} color="inherit" startIcon={<DeleteOutlineIcon sx={{ fontSize: 16 }} />} disabled={busy} data-testid="order-line-remove" aria-label={t('orders.removeLine', { name: nameOf(l) })} onClick={() => remove(l.part_id)}>{t('orders.remove')}</Button>}</TableCell>}
              </TableRow>
            ); })}
            {draftEdit && edit.added.map((pid, i) => { const x = extra(pid); const sp = Number(edit.spares[pid] || 0); return (
              <TableRow key={`new-${pid}`} data-testid="order-line-new">
                <TableCell>{order.lines.length + i + 1}</TableCell>
                <TableCell>{(x.name && (x.name[lang] || x.name.en || x.name.zh)) || pid} <Chip size="small" color="info" label={t('orders.new')} sx={{ ml: 0.5, height: 18, fontSize: 10 }} /></TableCell>
                <TableCell>{x.row.per_order ? t('bom.perOrder') : x.row.qty_per_motor}</TableCell>
                <TableCell>{x.row.per_order ? '' : motors}</TableCell>
                <TableCell><TextField size="small" value={edit.spares[pid] ?? ''} onChange={(e) => setEdit({ ...edit, spares: { ...edit.spares, [pid]: e.target.value } })} sx={{ width: 70 }} inputProps={{ 'aria-label': t('orders.spares') }} /></TableCell>
                <TableCell>{Number.isFinite(sp) ? totalOf(x.row, Number(motors) || 0, sp, !!order.list) : '—'}</TableCell>
                {hasPrices && <TableCell />}
                {eur && <TableCell />}
                <TableCell><Button size="small" sx={btn} color="inherit" startIcon={<DeleteOutlineIcon sx={{ fontSize: 16 }} />} disabled={busy} data-testid="order-line-remove" onClick={() => remove(pid)}>{t('orders.remove')}</Button></TableCell>
              </TableRow>
            ); })}
          </TableBody>
        </Table>
      </Paper>
      {draftEdit && <OrderAddPicker open={picker} onClose={() => setPicker(false)} data={addData} error={addErr} order={order} edit={edit} setEdit={setEdit} lang={lang} />}
      {hasPrices && order.status !== 'cancelled' && (
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }} data-testid="order-prices">
          {writer && (<>
          {pricesChanged && !draft && <TextField size="small" label={t('orders.priceReason')} value={priceReason} onChange={(e) => setPriceReason(e.target.value)} sx={{ minWidth: 300 }}
            helperText={priceReason.trim().length < 3 ? t('orders.priceReasonHint') : undefined} inputProps={{ maxLength: 300, 'data-testid': 'order-price-reason' }} />}
          <Button size="small" variant={pricesChanged ? 'contained' : 'outlined'} disabled={busy || !pricesChanged || (!draft && priceReason.trim().length < 3)} sx={btn} data-testid="order-save-prices"
            onClick={() => void run(async () => { await productionApi.setOrderPrices(ctx.die, ctx.config, id, Object.fromEntries(Object.entries(prices).filter(([, v]) => Number(v.unit_price) > 0).map(([k, v]) => [k, { unit_price: Number(v.unit_price), currency: v.currency }])), priceReason.trim() || undefined); setPriceReason(''); })}>{t('orders.savePrices')}</Button>
          {invoices.length > 0 && <TextField select size="small" value="" label={t('orders.fromInvoice')} sx={{ minWidth: 220 }} InputLabelProps={{ shrink: true }} SelectProps={{ displayEmpty: true }}
            onChange={(e) => e.target.value && void run(() => productionApi.orderPricesFromInvoice(ctx.die, ctx.config, id, String(e.target.value)))}>
            <MenuItem value="">—</MenuItem>
            {invoices.map((a) => <MenuItem key={a.doc_id} value={a.doc_id}>{a.name}</MenuItem>)}
          </TextField>}
          </>)}
          {order.totals && Object.keys(order.totals).length > 0 && <Typography sx={{ fontSize: 12.5 }}>{t('orders.totals')}: {Object.entries(order.totals).map(([c, v]) => `${v} ${c}`).join(' · ')}{eur && totalsToEur(order.totals, eur) !== null ? ` ≈ ${eurText(totalsToEur(order.totals, eur))}` : ''}</Typography>}
          <HelpTip title={eur ? `${t('orders.pricesTip')} ${rateText(eur)}` : t('orders.pricesTip')} />
        </Box>
      )}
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
      {order.status !== 'draft' && <OrderFiles key={id} ctx={ctx} orderId={id} lang={lang} onChanged={() => void run(async () => undefined)} />}
      {(order.status === 'ordered' || order.status === 'paid') && <OrderQuotations ctx={ctx} orderId={id} lines={order.lines} onChanged={() => void run(async () => undefined)} />}
      <Box sx={{ fontSize: 11.5, color: 'var(--text-3)' }} data-testid="order-history">
        {order.history.map((h, i) => <span key={i}>{i ? ' → ' : ''}{t(`orders.status.${h.status}`, h.status)} ({h.at.slice(0, 10)}, {h.by}{h.reason ? `: ${h.reason}` : ''}{h.quantities ? `: ${h.quantities.map((q) => `${order.lines.filter((l) => l.part_id === q.part_id).map(nameOf)[0] ?? q.part_id} ${q.old} → ${q.new}`).join(', ')}` : ''})</span>)}
      </Box>
      {/* the part card with its drawings comes AFTER the order's own prices, files and history (owner 2026-12-22): below the drawings nobody found Save prices */}
      {cardError && selectedId && <Alert severity="error">{cardError}</Alert>}
      {selectedPart && readyCard && <Box data-testid="order-part-card" aria-busy={cardCostBusy} sx={{ mt: 1.5, pointerEvents: cardCostBusy ? 'none' : undefined }}>
        <PartDetailPanel key={selectedPart.id} part={selectedPart} ctx={cardCtx} orderQuantity={cardList ? 1 : order.motors} allParts={readyCard.parts}
          costRow={costDraft?.part_id === selectedPart.id ? costDraft : readyCard.costs?.rows.find((row) => row.part_id === selectedPart.id)}
          procurementLine={readyCard.procurement?.rows.find((row) => row.part_id === selectedPart.id)}
          categories={readyCard.categories} onCategoryChanged={refreshCard}
          documents={readyCard.documents} threads={readyCard.threads}
          onCostChange={canEditPrices(ctx.role, ctx.canEdit, ctx.canOrder) ? (partId, unitPrice, currency, note) => { if (!cardCostBusy) setCostDraft({ part_id: partId, unit_price: unitPrice, currency, note, order_lock: readyCard.costs?.rows.find((row) => row.part_id === partId)?.order_lock }); } : undefined}
          onProcurementSaved={refreshCard} onChanged={refreshCard} onClose={() => selectLine(null)} onShowIn3D={cardList || !onShowIn3D ? undefined : (partId) => navigate(() => onShowIn3D(partId))} />
        {costDraft?.part_id === selectedPart.id && <Button size="small" variant="contained" disabled={cardCostBusy} onClick={() => void saveCardCost()}>{t('save')}</Button>}
      </Box>}
      {selectedExtra && <Box data-testid="order-extra-card" sx={{ mt: 1.5 }}>
        <ExtraDetailPanel extra={selectedExtra} currency={selectedExtra.currency} onClose={() => selectLine(null)} />
      </Box>}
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
      <OrderSendDialog ctx={ctx} orderId={id} open={sendOpen} onClose={() => setSendOpen(false)} onSent={() => void run(async () => undefined)} />
      <OrderPlaceDialog ctx={ctx} orderId={id} open={placeOpen} today={todayLocal()} onClose={() => setPlaceOpen(false)} onPlaced={() => void run(async () => undefined)} />
      <Dialog open={dialog !== null} onClose={busy ? undefined : () => setDialog(null)} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ fontSize: 15 }}>{dialog ? t(`orders.dialog.${dialog}`) : ''}</DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, pt: 1 }}>
          {dialog === 'paid' && <><Typography sx={{ fontSize: 12.5 }}>{t('orders.paidNote')}</Typography>
            <TextField size="small" type="date" label={t('orders.paidOn')} value={day} onChange={(e) => setDay(e.target.value)} InputLabelProps={{ shrink: true }} />
            <TextField size="small" label={t('orders.reference')} value={reference} onChange={(e) => setReference(e.target.value)} inputProps={{ maxLength: 200 }} />
            <TextField select size="small" label={t('orders.proof')} value={proof} onChange={(e) => setProof(e.target.value)} InputLabelProps={{ shrink: true }} SelectProps={{ displayEmpty: true }}>
              <MenuItem value="">—</MenuItem>
              {order.attachments.filter((a) => a.kind === 'payment_proof').map((a) => <MenuItem key={a.doc_id} value={a.doc_id}>{a.name}</MenuItem>)}
            </TextField></>}
          {dialog === 'shop' && <><Typography sx={{ fontSize: 12.5 }}>{t('orders.shopNumberNote')}</Typography>
            <TextField size="small" label={t('orders.shopNumber')} value={shopNumber} onChange={(e) => setShopNumber(e.target.value)} inputProps={{ maxLength: 80, 'data-testid': 'order-shop-number-field' }} />
            <TextField size="small" type="date" label={t('orders.shopNumberOn')} value={day} onChange={(e) => setDay(e.target.value)} InputLabelProps={{ shrink: true }} /></>}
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
              if (d === 'paid') void run(() => productionApi.payOrder(ctx.die, ctx.config, id, { ...(day ? { paid_on: day } : {}), reference, ...(proof ? { proof_doc_id: proof } : {}) }));
              if (d === 'shop') void run(() => productionApi.setShopOrder(ctx.die, ctx.config, id, { number: shopNumber, ...(day ? { on: day } : {}) }));
              if (d === 'cancel') void run(() => productionApi.cancelOrder(ctx.die, ctx.config, id, reason));
              if (d === 'revert') void run(() => productionApi.revertOrder(ctx.die, ctx.config, id, reason));
            }}>{t('orders.confirm')}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default OrdersPanel;
