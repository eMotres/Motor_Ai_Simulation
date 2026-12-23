/**
 * Supplier quotation files of one order, on our side (owner 2026-12-16: «и мы и поставщик может загружать цены»).  Lists every file read for
 * the order - his uploads and ours - with what the site agent read.  A holder of the price right (no factory member) uploads a file the
 * supplier mailed.  What happens after OUR upload waits for the owner's answer (``next`` from the server): the supplier checks and submits
 * it, or our person enters it into the order here.  Until then the proposal is only shown.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Checkbox, Chip, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { downloadUrl, orderQuotationFilePath, productionApi } from '../api';
import { picked, startTicked } from '../quoteImport';
import type { OrderLine, OrderQuotations as Data, ProdCtx } from '../types';

const CELL = { py: 0.5, px: 1, fontSize: 12.5, borderBottom: '1px solid var(--line-soft)', verticalAlign: 'top' } as const;

const OrderQuotations: React.FC<{ ctx: ProdCtx; orderId: string; lines: OrderLine[]; onChanged: () => void }> = ({ ctx, orderId, lines, onChanged }) => {
  const { t } = useTranslation('production');
  const [data, setData] = useState<Data | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [ticks, setTicks] = useState<Record<string, Set<string>>>({});
  const load = useCallback(() => {
    productionApi.orderQuotations(ctx.die, ctx.config, orderId).then((d) => {
      setData(d);
      setTicks(Object.fromEntries(d.imports.map((x) => [x.id, startTicked(x)])));
    }).catch(() => setData(null));                     // no price right: the section is not shown
  }, [ctx.die, ctx.config, orderId]);
  useEffect(load, [load]);
  if (!data || (!data.imports.length && !data.can_upload)) return null;
  const name = (pid: string) => { const l = lines.find((x) => x.part_id === pid); return l ? (l.name.en || l.name.zh || pid) : pid; };
  const run = (fn: () => Promise<unknown>) => { setBusy(true); setErr(null); fn().then(() => { load(); onChanged(); }).catch((e) => setErr(e instanceof Error ? e.message : String(e))).finally(() => setBusy(false)); };
  return (
    <Box data-testid="order-quotations" sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
        <Typography sx={{ fontSize: 13, fontWeight: 800 }}>{t('orders.quotations.title')}</Typography>
        <HelpTip title={t('orders.quotations.tip')} />
        <Box sx={{ flex: 1 }} />
        {data.can_upload && (
          <Button size="small" variant="outlined" component="label" disabled={busy} sx={{ textTransform: 'none' }} data-testid="order-quotation-upload">
            {t('orders.quotations.upload')}
            <input hidden type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.xlsx,.xlsm"
              onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) run(() => productionApi.uploadSupplierQuotation(ctx.die, ctx.config, orderId, f)); }} />
          </Button>
        )}
      </Box>
      {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      {data.imports.slice().reverse().map((imp) => {
        const ours = !!imp.uploaded_by;
        const sel = ticks[imp.id] ?? new Set<string>();
        return (
          <Box key={imp.id} sx={{ p: 1, border: '1px solid var(--line-soft)', borderRadius: 1.5 }} data-testid={`order-quotation-${imp.id}`}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 0.5 }}>
              <Button size="small" sx={{ textTransform: 'none', p: 0, minWidth: 0 }} onClick={() => void downloadUrl(orderQuotationFilePath(ctx.die, ctx.config, orderId, imp.id), imp.name)}>{imp.name}</Button>
              <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{imp.at.slice(0, 16).replace('T', ' ')}</Typography>
              <Chip size="small" variant="outlined" label={ours ? t('orders.quotations.byUs', { who: imp.uploaded_by }) : t('orders.quotations.bySupplier', { who: imp.supplier ?? '' })} sx={{ height: 18, fontSize: 10.5 }} />
              {imp.status === 'failed' && <Chip size="small" color="error" label={t(`quotes.import.error.${imp.error ?? 'other'}`, t('quotes.import.error.other'))} sx={{ height: 18, fontSize: 10.5 }} />}
              {imp.accepted && <Chip size="small" color="success" variant="outlined" label={t('orders.quotations.accepted', { at: imp.accepted.at.slice(0, 10) })} sx={{ height: 18, fontSize: 10.5 }} />}
              {ours && imp.status === 'ready' && data.next !== 'ours' && (
                <Tooltip title={data.next === 'supplier' ? t('orders.quotations.supplierStepTip') : t('orders.quotations.waitingTip')}>
                  <Chip size="small" color="info" variant="outlined" label={data.next === 'supplier' ? t('orders.quotations.supplierStep') : t('orders.quotations.waiting')} sx={{ height: 18, fontSize: 10.5 }} />
                </Tooltip>
              )}
            </Box>
            {imp.status === 'ready' && (
              <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse' }}>
                <tbody>
                  {imp.lines.map((l) => (
                    <Box component="tr" key={l.part_id}>
                      {ours && data.next === 'ours' && <Box component="td" sx={{ ...CELL, width: 36 }}>
                        <Checkbox size="small" disabled={!l.values} checked={sel.has(l.part_id) && !!l.values} inputProps={{ 'aria-label': t('quotes.import.col.use') }}
                          onChange={(e) => { const n = new Set(sel); if (e.target.checked) n.add(l.part_id); else n.delete(l.part_id); setTicks({ ...ticks, [imp.id]: n }); }} />
                      </Box>}
                      <Box component="td" sx={{ ...CELL, fontWeight: 700 }}><Tooltip title={t('quotes.import.readAs', { text: l.source_text })}><span>{name(l.part_id)}</span></Tooltip></Box>
                      <Box component="td" sx={CELL}>{l.values ? `${l.values.breaks.map((b) => `${b.qty}: ${b.unit_price}`).join(' / ')} ${l.values.currency}` : t('quotes.import.unreadable')}</Box>
                      <Box component="td" sx={CELL}>{l.flags.map((f) => <Tooltip key={f} title={t(`quotes.import.flagTip.${f}`)}><Chip size="small" color="warning" label={t(`quotes.import.flag.${f}`)} sx={{ height: 18, fontSize: 10.5, mr: 0.5 }} /></Tooltip>)}</Box>
                    </Box>
                  ))}
                </tbody>
              </Box>
            )}
            {ours && imp.status === 'ready' && data.next === 'ours' && (
              <Button size="small" variant="contained" sx={{ textTransform: 'none', mt: 0.75 }} disabled={busy || sel.size === 0} data-testid={`order-quotation-confirm-${imp.id}`}
                onClick={() => run(() => productionApi.confirmSupplierQuotation(ctx.die, ctx.config, orderId, imp.id, picked(imp, sel, {})))}>
                {t('orders.quotations.confirm', { count: sel.size })}
              </Button>
            )}
          </Box>
        );
      })}
    </Box>
  );
};

export default OrderQuotations;
