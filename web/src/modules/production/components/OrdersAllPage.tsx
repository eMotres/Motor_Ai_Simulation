// The Orders menu (owner 2026-12-17: «Убери меню overview, а вместо нее сделай меню orders, где будут все выданные ордера ... ордер, там проект,
// на который он ссылается, там сумма ордера ... кто исполнитель»).  One list of every order the caller may see; the server decides the rows
// and whether money is in them (GET /api/orders).  A row opens the order in its production.
import React, { useEffect, useMemo, useState } from 'react';
import { Box, Button, Chip, CircularProgress, MenuItem, Paper, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { appLinkPath } from '../../../lib/appLink';
import { NARROW } from '../../../lib/narrowLayout';
import { productionApi } from '../api';
import { eurText, rateText, totalsToEur } from '../eurView';
import { useEurRates } from '../useEurRates';
import SubTabs from '../../../components/common/SubTabs';
import StockPanel from './StockPanel';
import { choices, EMPTY_FILTER, filterOrders, productionOf, showsMoney, totalsByCurrency, type AllOrderRow, type OrdersFilter } from '../ordersAll';

const money = (v: number, cur: string) => `${v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${cur}`;

const OrdersAllPage: React.FC = () => {
  const { t } = useTranslation('production');
  const [rows, setRows] = useState<AllOrderRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [f, setF] = useState<OrdersFilter>(EMPTY_FILTER);
  const [view, setView] = useState<'orders' | 'stock'>('orders');
  const load = () => {
    setLoading(true); setErr(null);
    productionApi.allOrders().then(setRows).catch((e) => setErr(e instanceof Error ? e.message : String(e))).finally(() => setLoading(false));
  };
  useEffect(load, []);
  const all = rows ?? [];
  const shown = useMemo(() => filterOrders(all, f), [all, f]);
  const opts = useMemo(() => choices(all), [all]);
  const withMoney = showsMoney(all);
  const eur = useEurRates(withMoney);
  const eurSum = totalsToEur(Object.fromEntries(totalsByCurrency(shown).map((x) => [x.currency, x.amount])), eur);
  const open = (r: AllOrderRow) => {
    const path = appLinkPath({ kind: 'production', die: r.die, config: r.config, tab: 'orders', item: r.id });
    if (path) window.location.assign(path);
  };
  const select = (key: keyof OrdersFilter, label: string, values: string[], show: (v: string) => string = (v) => v) => (
    <TextField select size="small" label={label} value={f[key] as string} onChange={(e) => setF({ ...f, [key]: e.target.value })} sx={{ minWidth: 150 }}
      inputProps={{ 'data-testid': `orders-filter-${key}` }}>
      <MenuItem value="">{t('ordersAll.any')}</MenuItem>
      {values.map((v) => <MenuItem key={v} value={v}>{show(v)}</MenuItem>)}
    </TextField>
  );
  return (
    <Box sx={{ p: 2, display: 'flex', flexDirection: 'column', gap: 1.5 }} data-testid="orders-all">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Typography sx={{ fontSize: 17, fontWeight: 800 }}>{t('ordersAll.title')}</Typography>
        <HelpTip title={t('ordersAll.tip')} />
        <Box sx={{ flex: 1 }} />
        <Button size="small" startIcon={<RefreshIcon sx={{ fontSize: 16 }} />} disabled={loading} onClick={load} sx={{ textTransform: 'none' }}>{t('refresh')}</Button>
      </Box>
      <SubTabs value={view} onChange={(v) => setView(v as 'orders' | 'stock')} ariaLabel={t('ordersAll.title')}
        items={[{ id: 'orders', label: t('ordersAll.title') }, { id: 'stock', label: t('stock.title') }]} />
      {view === 'stock' ? <StockPanel /> : <>
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
        <TextField size="small" label={t('ordersAll.search')} value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} inputProps={{ 'data-testid': 'orders-search' }} />
        {select('status', t('ordersAll.col.status'), opts.status, (v) => t(`orders.status.${v}`, v))}
        {select('supplier', t('ordersAll.col.supplier'), opts.supplier)}
        {select('production', t('ordersAll.col.production'), opts.production)}
        {select('year', t('ordersAll.year'), opts.year)}
        <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setF({ ...f, newestFirst: !f.newestFirst })} data-testid="orders-sort">
          {f.newestFirst ? t('ordersAll.newestFirst') : t('ordersAll.oldestFirst')}
        </Button>
        {withMoney && totalsByCurrency(shown).map((x) => <Chip key={x.currency} size="small" label={money(x.amount, x.currency)} data-testid="orders-total" />)}
        {eur && eurSum !== null && <Chip size="small" variant="outlined" label={`≈ ${money(eurSum, 'EUR')}`} title={rateText(eur)} data-testid="orders-total-eur" />}
      </Box>
      {loading && <Box sx={{ display: 'flex', gap: 1, color: 'var(--text-3)' }}><CircularProgress size={16} /><Typography sx={{ fontSize: 13 }}>{t('loading')}</Typography></Box>}
      {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
      {rows && !loading && (
        <Paper sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'auto' }}>
          <Table size="small" sx={{ [NARROW]: { minWidth: 900 }, '& td, & th': { borderColor: 'var(--panel)', fontSize: 12.5 },
            '& th': { color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', fontSize: 10, letterSpacing: '0.04em' } }}>
            <TableHead>
              <TableRow>
                <TableCell>{t('ordersAll.col.number')}</TableCell><TableCell>{t('ordersAll.col.production')}</TableCell>
                <TableCell>{t('ordersAll.col.project')}</TableCell><TableCell>{t('ordersAll.col.supplier')}</TableCell>
                <TableCell align="center">{t('ordersAll.col.status')}</TableCell><TableCell>{t('ordersAll.col.created')}</TableCell>
                <TableCell>{t('ordersAll.col.placed')}</TableCell><TableCell align="right">{t('ordersAll.col.lines')}</TableCell>
                <TableCell align="right">{t('ordersAll.col.pieces')}</TableCell>
                {withMoney && <TableCell align="right">{t('ordersAll.col.total')}</TableCell>}
                {eur && <TableCell align="right" title={rateText(eur)}>{t('ordersAll.col.totalEur')}</TableCell>}
              </TableRow>
            </TableHead>
            <TableBody>
              {shown.map((r) => (
                <TableRow key={`${r.die}/${r.config}/${r.id}`} hover tabIndex={0} sx={{ cursor: 'pointer' }} data-testid="orders-row" onClick={() => open(r)}
                  onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(r); } }}>
                  <TableCell sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>{r.number}{(r.kind === 'shop' || r.shop_order_number) && <Typography component="span" sx={{ ml: 0.75, fontSize: 11.5, fontWeight: 400, color: 'var(--text-3)' }}>{r.shop_order_number || t('ordersAll.shop')}</Typography>}</TableCell>
                  <TableCell>{productionOf(r)}</TableCell>
                  <TableCell sx={{ color: r.project ? 'var(--text-1)' : 'var(--text-4)' }}>{r.project ? r.project.title : t('ordersAll.none')}</TableCell>
                  <TableCell>{r.supplier}</TableCell>
                  <TableCell align="center"><Chip size="small" label={r.kind === 'shop' ? t(`shopOrders.status.${r.status}`, r.status) : t(`orders.status.${r.status}`, r.status)} sx={{ height: 18, fontSize: 10.5 }} /></TableCell>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>{String(r.created_at ?? '').slice(0, 10)}</TableCell>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>{r.placed_on ?? ''}{r.paid ? ` · ${t('ordersAll.paid')}` : ''}{r.received ? ` · ${t('ordersAll.received')}` : ''}</TableCell>
                  <TableCell align="right">{r.lines}</TableCell><TableCell align="right">{r.pieces}</TableCell>
                  {withMoney && <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{Object.entries(r.totals ?? {}).map(([c, v]) => money(v, c)).join(' · ')}</TableCell>}
                  {eur && <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{eurText(totalsToEur(r.totals, eur))}</TableCell>}
                </TableRow>
              ))}
              {shown.length === 0 && <TableRow><TableCell colSpan={9 + (withMoney ? 1 : 0) + (eur ? 1 : 0)} sx={{ textAlign: 'center', color: 'var(--text-4)', py: 3 }}>{t('ordersAll.empty')}</TableCell></TableRow>}
            </TableBody>
          </Table>
        </Paper>
      )}
      </>}
    </Box>
  );
};

export default OrdersAllPage;
