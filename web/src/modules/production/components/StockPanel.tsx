// Stock (Orders design PR 4, owner 2026-12-17: «да нужно сделать склад»): what was bought on a shop for stock and arrived, at its landed unit
// cost in the order's currency, with corrections.  The server decides who reads it and whether costs are in it (GET /api/stock).
import React, { useEffect, useMemo, useState } from 'react';
import { Box, Button, Checkbox, CircularProgress, FormControlLabel, Paper, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import { filterStock, sourceText, type StockItem } from '../stock';

const StockPanel: React.FC = () => {
  const { t } = useTranslation('production');
  const [items, setItems] = useState<StockItem[] | null>(null);
  const [canCorrect, setCanCorrect] = useState(false);
  const [money, setMoney] = useState(false);
  const [q, setQ] = useState('');
  const [onlyIn, setOnlyIn] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [edit, setEdit] = useState<{ item: StockItem; delta: string; reason: string; location: string } | null>(null);
  const load = () => {
    productionApi.stock().then((r) => { setItems(r.items); setMoney(r.money); setCanCorrect(r.can_correct); }).catch((e) => setErr(e instanceof Error ? e.message : String(e)));
  };
  useEffect(load, []);
  const shown = useMemo(() => filterStock(items ?? [], q, onlyIn), [items, q, onlyIn]);
  const save = async () => {
    if (!edit) return;
    setErr(null);
    try {
      const delta = Number(edit.delta || 0);
      await productionApi.correctStock({ item: edit.item.key, qty_delta: Number.isInteger(delta) ? delta : NaN, reason: edit.reason,
        ...(edit.location !== edit.item.location ? { location: edit.location } : {}) });
      setEdit(null); load();
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  };
  if (!items && !err) return <Box sx={{ display: 'flex', gap: 1 }}><CircularProgress size={16} /><Typography sx={{ fontSize: 13 }}>{t('loading')}</Typography></Box>;
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }} data-testid="stock">
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <TextField size="small" label={t('stock.search')} value={q} onChange={(e) => setQ(e.target.value)} inputProps={{ 'data-testid': 'stock-search' }} />
        <FormControlLabel control={<Checkbox size="small" checked={onlyIn} onChange={(e) => setOnlyIn(e.target.checked)} />} label={<Typography sx={{ fontSize: 12.5 }}>{t('stock.onlyInStock')}</Typography>} />
        <HelpTip title={t('stock.tip')} />
      </Box>
      {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
      <Paper sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'auto' }}>
        <Table size="small" sx={{ '& td, & th': { borderColor: 'var(--panel)', fontSize: 12.5 }, '& th': { color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', fontSize: 10 } }}>
          <TableHead><TableRow>
            <TableCell>{t('stock.item')}</TableCell><TableCell>{t('shopOrders.code')}</TableCell><TableCell>{t('shopOrders.mpn')}</TableCell>
            <TableCell align="right">{t('stock.qty')}</TableCell>{money && <TableCell align="right">{t('stock.unitCost')}</TableCell>}
            <TableCell>{t('stock.sources')}</TableCell><TableCell>{t('stock.location')}</TableCell>{canCorrect && <TableCell />}
          </TableRow></TableHead>
          <TableBody>
            {shown.map((it) => (
              <TableRow key={it.key} data-testid="stock-row">
                <TableCell>{it.description || it.code}</TableCell><TableCell>{it.code}</TableCell><TableCell>{it.mpn}</TableCell>
                <TableCell align="right" sx={{ fontWeight: 700 }}>{it.qty}{it.corrections ? <Typography component="span" sx={{ ml: 0.5, fontSize: 11, color: 'var(--text-3)' }}>({t('stock.corrected', { count: it.corrections })})</Typography> : null}</TableCell>
                {money && <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{Object.entries(it.unit_cost ?? {}).map(([c, v]) => `${v.toFixed(4)} ${c}`).join(' · ')}</TableCell>}
                <TableCell sx={{ color: it.partly_received ? '#b45309' : undefined }}>{it.sources.map((s) => sourceText(s, t('stock.partly'))).join(', ')}</TableCell>
                <TableCell>{it.location}</TableCell>
                {canCorrect && <TableCell><Button size="small" sx={{ textTransform: 'none' }} data-testid="stock-correct"
                  onClick={() => setEdit({ item: it, delta: '', reason: '', location: it.location })}>{t('stock.correct')}</Button></TableCell>}
              </TableRow>
            ))}
            {shown.length === 0 && <TableRow><TableCell colSpan={8} sx={{ textAlign: 'center', color: 'var(--text-4)', py: 3 }}>{t('stock.empty')}</TableCell></TableRow>}
          </TableBody>
        </Table>
      </Paper>
      {edit && (
        <Paper variant="outlined" sx={{ p: 1.25, display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }} data-testid="stock-edit">
          <Typography sx={{ fontSize: 12.5, fontWeight: 700 }}>{edit.item.description || edit.item.code}: {edit.item.qty}</Typography>
          <TextField size="small" label={t('stock.delta')} value={edit.delta} sx={{ width: 110 }} onChange={(e) => setEdit({ ...edit, delta: e.target.value })} />
          <TextField size="small" label={t('stock.reason')} value={edit.reason} sx={{ minWidth: 220 }} onChange={(e) => setEdit({ ...edit, reason: e.target.value })} />
          <TextField size="small" label={t('stock.location')} value={edit.location} onChange={(e) => setEdit({ ...edit, location: e.target.value })} />
          <Button size="small" variant="contained" sx={{ textTransform: 'none' }} onClick={() => { void save(); }}>{t('shopOrders.save')}</Button>
          <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setEdit(null)}>{t('shopOrders.close')}</Button>
        </Paper>
      )}
    </Box>
  );
};

export default StockPanel;
