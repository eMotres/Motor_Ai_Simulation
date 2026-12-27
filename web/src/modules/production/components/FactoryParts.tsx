/**
 * The parts list as the FACTORY reads it: the category filter and a search, PDF and STEP in the row, one column for the state of the purchase, the
 * open part beside the list; on a phone a card per part and the part over the whole screen.  Prices, ticks for an order and the save are the ones
 * of BomTable (it holds the state); the editors keep their own table.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Box, Button, Checkbox, Chip, Dialog, InputAdornment, Paper, Table, TableBody, TableCell, TableHead, TableRow, TextField, Tooltip, Typography } from '@mui/material';
import SearchIcon from '@mui/icons-material/Search';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { useNarrow, useViewportWidth } from '../../../components/common/useNarrow';
import { useHistoryLevel } from '../../../lib/historyLevels';
import { downloadFile, openFileInNewWindow } from '../api';
import { afterMaterial, GROUP_COLOUR, materialText, oneCurrency, partMatches, rowFiles } from '../factoryParts';
import { DEFAULT_CURRENCY, formatAmount, formatMoney, formatReceiptTime, formatShortDate, getStatusColor, isServiceCategory } from '../helpers';
import { shopOrderText } from '../shopOrders';
import PartName from './PartName';
import type { BomRow, CategoriesData, CostRow, DocumentRec, Part, ProcurementLine, ProdCtx } from '../types';

interface Group { id: string; items: Array<{ row: BomRow; index: number }> }
interface Props {
  ctx: ProdCtx; groups: Group[]; byId: Map<string, Part>; numbers: string[]; documents: DocumentRec[]; lang: 'en' | 'zh'; tooling: boolean; orderQuantity: number;
  money: boolean; canPrice: boolean; costMap: Map<string, CostRow>; procMap: Map<string, ProcurementLine>; onUnitPrice: (partId: string, value: string) => void; onOpenOrder?: (id: string) => void;
  /** the ticks of an order: only who may order here gets the categories from the server */
  cats: CategoriesData | null; picked: ReadonlySet<string>; onPick: (ids: string[], on: boolean) => void;
  selected: string | null; onSelect: (partId: string) => void; panel: React.ReactNode;
}

const FILE_BUTTON = { textTransform: 'none', minWidth: 0, fontSize: 11, fontWeight: 600, lineHeight: '18px', px: 0.75, py: 0.1 } as const;
/** Below this width the open part covers the list instead of standing beside it. */
const BESIDE_FROM = 1100;

const FactoryParts: React.FC<Props> = ({ ctx, groups, byId, numbers, documents, lang, tooling, orderQuantity, money, canPrice, costMap, procMap, onUnitPrice, onOpenOrder, cats, picked, onPick, selected, onSelect, panel }) => {
  const { t } = useTranslation('production');
  const narrow = useNarrow();
  const beside = useViewportWidth() >= BESIDE_FROM;
  const [group, setGroup] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [err, setErr] = useState<string | null>(null);

  const all = useMemo(() => groups.flatMap((g) => g.items), [groups]);
  const known = group !== null && groups.some((g) => g.id === group) ? group : null;
  const shown = useMemo(() => groups.filter((g) => known === null || g.id === known)
    .map((g) => ({ ...g, items: g.items.filter((x) => partMatches(byId.get(x.row.part_id), numbers[x.index], query)) })).filter((g) => g.items.length > 0), [groups, known, query, byId, numbers]);
  const chips = groups.some((g) => g.id !== 'other');

  // a link to a part (?part=) brings its row into view once; a click never moves the list
  const list = useRef<HTMLDivElement | null>(null);
  const linked = useRef(selected);
  useEffect(() => { if (linked.current) list.current?.querySelector(`[data-part-row="${CSS.escape(linked.current)}"]`)?.scrollIntoView({ block: 'nearest' }); }, []);
  const covers = !beside && !!panel;
  useHistoryLevel(covers, () => { if (selected) onSelect(selected); });

  const fail = (e: unknown) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
  const files = (part: Part | undefined, big: boolean) => {
    const f = rowFiles(part, documents);
    const sx = big ? { ...FILE_BUTTON, minWidth: 52, minHeight: 48, fontSize: 13 } : FILE_BUTTON;
    return (
      <Box sx={{ display: 'flex', gap: big ? 0.75 : 0.5, flexShrink: 0, flexWrap: 'nowrap' }} onClick={(e) => e.stopPropagation()}>
        {f.pdfs.map((d, i) => (
          <Button key={d.file_id} size="small" variant="outlined" title={d.name} data-testid="row-pdf" sx={sx} onClick={() => { setErr(null); void openFileInNewWindow(ctx.die, ctx.config, d.file_id, 'pdf').catch(fail); }}>
            {i === 0 ? 'PDF' : `PDF ${i + 1}`}</Button>
        ))}
        {f.step && <Button size="small" variant="outlined" title={part?.optional_step?.name} data-testid="row-step" sx={sx}
          onClick={() => { setErr(null); void downloadFile(ctx.die, ctx.config, f.step!, part?.optional_step?.name || `${part!.id}.step`).catch(fail); }}>STEP</Button>}
      </Box>
    );
  };

  const cost = (r: BomRow) => {
    const c = costMap.get(r.part_id);
    const price = c?.unit_price !== undefined ? c.unit_price : (r.unit_price ?? null);
    return { price: price !== null && !Number.isNaN(price) ? price : null, currency: c?.currency || r.currency || DEFAULT_CURRENCY, lock: c?.order_lock, source: c?.price_source };
  };
  const service = (p: Part | undefined) => !tooling && isServiceCategory(p?.category);
  const total = (r: BomRow, p: Part | undefined, price: number | null) => (price === null ? null : price * (service(p) || r.per_order ? 1 : tooling ? r.qty_per_motor : orderQuantity));
  const currency = oneCurrency(all.map(({ row }) => cost(row)).filter((c) => c.price !== null).map((c) => c.currency));
  const amount = (v: number | null, cur: string) => (v === null ? '—' : currency ? formatAmount(v) : formatMoney(v, cur));
  const orderQty = (r: BomRow) => (r.per_order ? (r.fixed_qty ?? r.order_total) : r.order_total);

  const state = (r: BomRow) => {
    const line = procMap.get(r.part_id) || r.procurement || undefined;
    const s = line?.status || 'not_ordered';
    const col = getStatusColor(s);
    const due = line?.need_by || line?.due_on;
    const day = line?.received_on ? formatReceiptTime(line.received_on) : due ? formatShortDate(due) : '';
    const tip = (
      <>
        <div>{t('procurement.colOrdered')}: {formatShortDate(line?.ordered_on || line?.shop?.ordered_on)}</div>
        <div>{t('procurement.colDue')}: {formatShortDate(due)}</div>
        <div>{t('procurement.colReceived')}: {line?.received_qty ?? 0} / {line?.qty_needed ?? orderQty(r)}</div>
        {line?.shop?.orders.map((o, k) => <div key={k}>{shopOrderText(t, o)}</div>)}
      </>
    );
    return (
      <Tooltip title={tip}>
        <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, whiteSpace: 'nowrap' }}>
          <Box component="span" sx={{ px: 0.9, borderRadius: 1, fontSize: 11, lineHeight: '18px', fontWeight: 600, bgcolor: col.bg, color: `color-mix(in srgb, ${col.text} 45%, var(--text-0))`, border: `1px solid ${col.border}` }}>{t(`procurement.status.${s}`, s.replace('_', ' '))}</Box>
          {day && <span style={{ color: line?.is_late ? '#dc2626' : 'var(--text-2)', fontSize: 12 }}>{day}</span>}
        </Box>
      </Tooltip>
    );
  };

  const priceField = (r: BomRow, c: ReturnType<typeof cost>) => (
    <Box sx={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'flex-end' }}>
      {c.lock ? (
        <Tooltip title={t('prices.locked', { number: c.lock.number })}><span>
          <Button size="small" data-testid="price-order" disabled={!onOpenOrder} sx={{ textTransform: 'none', fontSize: 12.5, minWidth: 0, py: 0, px: 0.75 }} onClick={() => onOpenOrder?.(c.lock!.id)}>{amount(c.price, c.currency)}</Button>
        </span></Tooltip>
      ) : canPrice ? (
        <Tooltip title={c.source ? t('prices.source', { number: c.source.number ?? t(`prices.kind.${c.source.kind ?? 'order'}`), date: (c.source.placed_on || c.source.at || '').slice(0, 10) }) : ''}><span>
          <TextField size="small" value={c.price ?? ''} type="number" placeholder="—" onChange={(e) => onUnitPrice(r.part_id, e.target.value)}
            inputProps={{ 'aria-label': tooling ? t('bom.unitPriceTooling') : t('bom.unitPrice'), min: 0, step: 'any', 'data-testid': 'row-price', style: { textAlign: 'right' } }}
            sx={{ width: 84 }} />
        </span></Tooltip>
      ) : c.price === null ? <span style={{ color: '#dc2626' }}>{t('costs.missing')}</span> : <span>{amount(c.price, c.currency)}</span>}
      {!currency && canPrice && !c.lock && c.price !== null && <span style={{ fontSize: 11, color: 'var(--text-2)' }}>{c.currency}</span>}
    </Box>
  );

  const pickable = (id: string) => !!cats && byId.has(id) && !cats.parts[id]?.assembly;
  const tick = (id: string) => (
    <Checkbox size="small" sx={{ p: 0 }} disabled={!pickable(id)} checked={byId.has(id) && picked.has(id)} data-testid="order-pick" inputProps={{ 'aria-label': t('order.pick') }}
      onClick={(e) => e.stopPropagation()} onChange={(e) => onPick([id], e.target.checked)} />
  );
  const shownIds = shown.flatMap((g) => g.items.map((x) => x.row.part_id)).filter(pickable);
  const allTicked = shownIds.length > 0 && shownIds.every((id) => picked.has(id));
  const tickAll = cats && (
    <Tooltip title={t('factory.tickShown')}><Checkbox size="small" sx={{ p: 0 }} data-testid="order-pick-shown" checked={allTicked} indeterminate={!allTicked && shownIds.some((id) => picked.has(id))}
      inputProps={{ 'aria-label': t('factory.tickShown') }} onChange={() => onPick(shownIds, !allTicked)} /></Tooltip>
  );

  const heading = (g: Group) => (
    <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.9, fontWeight: 700, fontSize: 12.5, color: 'var(--text-1)' }}>
      <Box component="span" aria-hidden="true" sx={{ width: 9, height: 9, borderRadius: 0.5, bgcolor: GROUP_COLOUR[g.id] ?? GROUP_COLOUR.other }} />
      {t('bom.groupHeader', { label: t(`bom.group.${g.id}`), count: g.items.length })}
      {!tooling && isServiceCategory(g.id) && <HelpTip title={t('bom.servicePriceTip')} />}
    </Box>
  );
  const finish = (p: Part | undefined) => { const m = materialText(p, lang).material, more = afterMaterial(p, lang); return <><span>{m || (more ? '' : '—')}</span>{more && <span style={{ color: 'var(--text-2)' }}>{m ? (lang === 'zh' ? '，' : ', ') : ''}{more}</span>}</>; };
  const name = (p: Part | undefined) => (p ? <PartName name={p.name} bold /> : <span style={{ color: 'var(--text-4)' }}>{t('bom.unknownPart')}</span>);
  const key = (id: string) => (e: React.KeyboardEvent) => { if (e.key === 'Enter' && e.target === e.currentTarget) onSelect(id); };
  const columns = 7 + (money ? 2 : 0);

  const table = (
    <Paper sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflowX: 'auto' }}>
      <Table size="small" data-testid="factory-table" sx={{ '& td, & th': { borderColor: 'var(--line-soft)', fontSize: 12.5, px: 0.75, py: 0.4 }, '& tbody tr[data-part-row] td': { height: 35 }, '& th': { color: 'var(--text-2)', lineHeight: 1.25 } }}>
        <TableHead>
          <TableRow sx={{ bgcolor: 'var(--panel)' }}>
            <TableCell sx={{ width: cats ? 60 : 38 }}><Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center' }}>{tickAll}#</Box></TableCell>
            <TableCell>{t('bom.part')}</TableCell>
            <TableCell>{t('bom.material')}</TableCell>
            <TableCell align="right" sx={{ width: 52 }}>{t('bom.perMotor')}</TableCell>
            <TableCell align="right" sx={{ width: 58 }}>{t('col.orderQty')}</TableCell>
            <TableCell>{t('factory.drawing')}</TableCell>
            <TableCell>{t('procurement.colStatus')}</TableCell>
            {money && <TableCell align="right" sx={{ width: 100 }}>{tooling ? t('bom.unitPriceTooling') : t('bom.unitPrice')}{currency ? ` ${currency}` : ''} <HelpTip title={tooling ? t('bom.unitPriceToolingTip') : t('costs.unitPriceTip')} /></TableCell>}
            {money && <TableCell align="right">{t('factory.total')}{currency ? ` ${currency}` : ''}</TableCell>}
          </TableRow>
        </TableHead>
        <TableBody>
          {shown.flatMap((g) => [
            chips ? <TableRow key={`g-${g.id}`} data-testid="bom-group"><TableCell colSpan={columns} sx={{ bgcolor: 'var(--panel)' }}>{heading(g)}</TableCell></TableRow> : null,
            ...g.items.map(({ row: r, index }) => {
              const p = byId.get(r.part_id);
              const c = cost(r);
              const own = service(p);
              return (
                <TableRow key={r.part_id} hover tabIndex={0} data-part-row={r.part_id} selected={selected === r.part_id} sx={{ cursor: 'pointer' }} onClick={() => onSelect(r.part_id)} onKeyDown={key(r.part_id)}>
                  <TableCell sx={{ color: 'var(--text-3)' }} onClick={cats ? (e) => e.stopPropagation() : undefined}><Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center' }}>{cats && tick(r.part_id)}{numbers[index]}</Box></TableCell>
                  <TableCell sx={{ minWidth: 168 }}>{name(p)}</TableCell>
                  <TableCell sx={{ color: 'var(--text-1)', minWidth: 110, width: '30%' }}>{finish(p)}</TableCell>
                  <TableCell align="right">{own || r.per_order ? t('bom.perOrder') : r.qty_per_motor}</TableCell>
                  <TableCell align="right" sx={{ fontWeight: 700 }}>{orderQty(r)}</TableCell>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>{files(p, false)}</TableCell>
                  <TableCell>{state(r)}</TableCell>
                  {money && <TableCell align="right" onClick={(e) => e.stopPropagation()}>{own ? amount(c.price === null ? null : orderQuantity > 0 ? c.price / orderQuantity : c.price, c.currency) : priceField(r, c)}</TableCell>}
                  {money && <TableCell align="right" sx={{ whiteSpace: 'nowrap' }} onClick={own ? (e) => e.stopPropagation() : undefined}>{own ? priceField(r, c) : amount(total(r, p, c.price), c.currency)}</TableCell>}
                </TableRow>
              );
            }),
          ])}
        </TableBody>
      </Table>
    </Paper>
  );

  const cards = (
    <Box data-testid="factory-cards" sx={{ display: 'flex', flexDirection: 'column', gap: 1, pb: 8 }}>
      {shown.map((g) => (
        <React.Fragment key={g.id}>
          {chips && <Box data-testid="bom-group" sx={{ mt: 0.5 }}>{heading(g)}</Box>}
          {g.items.map(({ row: r, index }) => {
            const p = byId.get(r.part_id);
            const c = cost(r);
            return (
              <Paper key={r.part_id} role="button" tabIndex={0} data-part-row={r.part_id} onClick={() => onSelect(r.part_id)} onKeyDown={key(r.part_id)}
                sx={{ display: 'flex', alignItems: 'center', gap: 1, p: 1.25, cursor: 'pointer', bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5 }}>
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>{cats && tick(r.part_id)}<span style={{ color: 'var(--text-3)', fontSize: 13 }}>{numbers[index]}</span>{name(p)}</Box>
                  <Box sx={{ fontSize: 13, color: 'var(--text-1)' }}>{finish(p)}</Box>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.9, flexWrap: 'wrap', fontSize: 13, mt: 0.25 }}><b>{t('factory.pieces', { count: orderQty(r) })}</b>{state(r)}
                    {money && c.price !== null && <span style={{ color: 'var(--text-2)' }}>{formatMoney(total(r, p, c.price), c.currency)}</span>}</Box>
                </Box>
                {files(p, true)}
              </Paper>
            );
          })}
        </React.Fragment>
      ))}
    </Box>
  );

  const chip = (id: string | null, label: string, colour?: string) => (
    <Chip key={id ?? 'all'} size="small" clickable color={known === id ? 'primary' : 'default'} variant={known === id ? 'filled' : 'outlined'} aria-pressed={known === id} data-testid={`factory-filter-${id ?? 'all'}`}
      onClick={() => setGroup(id)} label={label} icon={colour ? <span aria-hidden="true" style={{ width: 9, height: 9, borderRadius: 2, background: colour, marginLeft: 8 }} /> : undefined}
      sx={{ fontSize: 12, height: narrow ? 36 : 25, borderRadius: narrow ? 18 : undefined, flexShrink: 0 }} />
  );

  return (
    <Box ref={list} data-testid="factory-parts">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1, flexWrap: narrow ? 'wrap' : 'nowrap' }}>
        <Box sx={{ display: 'flex', gap: 0.75, flex: '1 1 auto', minWidth: 0, ...(narrow ? { overflowX: 'auto', flexBasis: '100%', order: 2 } : { flexWrap: 'wrap' }) }}>
          {chips && [chip(null, t('factory.all', { count: all.length })), ...groups.map((g) => chip(g.id, `${t(`bom.group.${g.id}`)} ${g.items.length}`, GROUP_COLOUR[g.id]))]}
        </Box>
        <TextField size="small" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('factory.search')} inputProps={{ 'aria-label': t('factory.search'), 'data-testid': 'factory-search' }}
          InputProps={{ startAdornment: <InputAdornment position="start"><SearchIcon sx={{ fontSize: 17 }} /></InputAdornment> }} sx={{ width: narrow ? '100%' : 190, flexShrink: 0 }} />
      </Box>
      {err && <Typography role="alert" sx={{ fontSize: 12.5, color: '#dc2626', mb: 1 }}>{err}</Typography>}
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1.5 }}>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          {shown.length === 0 ? <Typography sx={{ fontSize: 13, color: 'var(--text-2)', py: 2 }}>{all.length ? t('factory.nothing') : t('bom.none')}</Typography> : narrow ? cards : table}
        </Box>
        {beside && panel && <Box data-testid="part-card" sx={{ width: 408, flexShrink: 0, position: 'sticky', top: 0, maxHeight: 'calc(100vh - 150px)', overflowY: 'auto' }}>{panel}</Box>}
      </Box>
      <Dialog open={covers} fullScreen={narrow} maxWidth="sm" fullWidth onClose={() => { if (selected) onSelect(selected); }}>{covers && <Box data-testid="part-card" sx={{ overflowY: 'auto' }}>{panel}</Box>}</Dialog>
    </Box>
  );
};

export default FactoryParts;
