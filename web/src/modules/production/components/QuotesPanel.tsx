/**
 * Quotes (owner 2026-12-15, TASK_oem_category_scope_and_quotes PR B).
 *  - A factory member limited to part categories (a CNC supplier): his parts, and per part HIS quote - unit price per quantity break,
 *    currency, lead time, MOQ, tooling / NRE, validity, a note and his quotation file.  He never sees another supplier's quote or any price
 *    of ours.
 *    Above them, the placed orders of his own company (owner 2026-12-16): every line, also a part outside his categories, with his quote
 *    state; an order still waiting for his prices is highlighted, and "Enter price" opens the same quote form on that line.
 *  - Our side: every quote of a part side by side (admins, the production's owner, the holder of the orders right), with "Copy to cost"
 *    (the chosen break goes into the part's cost row with the quote as its source).  An engineer without the right sees the state only.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Box, Button, Chip, IconButton, MenuItem, TextField, Tooltip, Typography } from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { downloadUrl, productionApi, quoteFilePath } from '../api';
import type { Bilingual, BomRow, MyQuotes, OurQuotes, QuoteImport, QuoteState, QuoteValues, SupplierOrder } from '../types';
import { submitLabel, unpricedTotal, waitingFirst, waitingOf } from '../supplierOrders';
import { useContentLang } from './BilingualText';
import QuoteImportDialog from './QuoteImportDialog';

const CELL = { py: 0.5, px: 1, fontSize: 12.5, borderBottom: '1px solid var(--line-soft)', verticalAlign: 'top' } as const;
const STATE_COLOR: Record<QuoteState, string> = { not_quoted: '#9ca3af', quoted: '#16a34a', expired: '#d97706' };

const bi = (v: Bilingual | string | null | undefined, lang: 'en' | 'zh'): string =>
  v == null ? '' : typeof v === 'string' ? v : (lang === 'zh' ? v.zh || v.en : v.en || v.zh) ?? '';

const StateChip: React.FC<{ state: QuoteState }> = ({ state }) => {
  const { t } = useTranslation('production');
  return <Chip size="small" label={t(`quotes.state.${state}`)} sx={{ height: 18, fontSize: 10.5, fontWeight: 700, color: STATE_COLOR[state], bgcolor: `${STATE_COLOR[state]}1f` }} />;
};

const EMPTY: QuoteValues = { breaks: [{ qty: 1, unit_price: 0 }], currency: 'CNY', lead_time_days: null, moq: null, tooling_nre: null, valid_until: null, note: '' };
const num = (s: string): number | null => (s.trim() === '' ? null : Number(s));

const QuoteForm: React.FC<{ die: string; config: string; partId: string; currencies: string[]; initial: QuoteValues | null; hasFile: boolean; fileName?: string;
  onDone: () => void }> = ({ die, config, partId, currencies, initial, hasFile, fileName, onDone }) => {
  const { t } = useTranslation('production');
  const [v, setV] = useState<QuoteValues>(initial ?? EMPTY);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = (fn: () => Promise<unknown>) => { setBusy(true); setErr(null); fn().then(onDone).catch((e) => setErr(e instanceof Error ? e.message : String(e))).finally(() => setBusy(false)); };
  const setBreak = (i: number, k: 'qty' | 'unit_price', s: string) => setV({ ...v, breaks: v.breaks.map((b, j) => (j === i ? { ...b, [k]: Number(s) } : b)) });
  return (
    <Box sx={{ p: 1, bgcolor: 'var(--panel-2)', borderRadius: 1, mt: 0.5 }} data-testid={`quote-form-${partId}`}>
      {v.breaks.map((b, i) => (
        <Box key={i} sx={{ display: 'flex', gap: 1, mb: 0.5, alignItems: 'center' }}>
          <TextField size="small" type="number" label={t('quotes.qty')} value={b.qty} onChange={(e) => setBreak(i, 'qty', e.target.value)} sx={{ width: 110 }} />
          <TextField size="small" type="number" label={t('quotes.unitPrice')} value={b.unit_price} onChange={(e) => setBreak(i, 'unit_price', e.target.value)} sx={{ width: 140 }} />
          {v.breaks.length > 1 && <IconButton size="small" aria-label={t('quotes.removeBreak')} onClick={() => setV({ ...v, breaks: v.breaks.filter((_, j) => j !== i) })}><CloseIcon sx={{ fontSize: 15 }} /></IconButton>}
        </Box>
      ))}
      <Button size="small" sx={{ textTransform: 'none', mb: 0.5 }} onClick={() => setV({ ...v, breaks: [...v.breaks, { qty: (v.breaks[v.breaks.length - 1]?.qty ?? 0) * 10 || 10, unit_price: 0 }] })}>{t('quotes.addBreak')}</Button>
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 0.5 }}>
        <TextField select size="small" label={t('quotes.currency')} value={v.currency} onChange={(e) => setV({ ...v, currency: e.target.value })} sx={{ width: 100 }}>
          {currencies.map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
        </TextField>
        <TextField size="small" type="number" label={t('quotes.leadDays')} value={v.lead_time_days ?? ''} onChange={(e) => setV({ ...v, lead_time_days: num(e.target.value) })} sx={{ width: 120 }} />
        <TextField size="small" type="number" label={t('quotes.moq')} value={v.moq ?? ''} onChange={(e) => setV({ ...v, moq: num(e.target.value) })} sx={{ width: 100 }} />
        <TextField size="small" type="number" label={t('quotes.nre')} value={v.tooling_nre ?? ''} onChange={(e) => setV({ ...v, tooling_nre: num(e.target.value) })} sx={{ width: 130 }} />
        <TextField size="small" type="date" label={t('quotes.validUntil')} InputLabelProps={{ shrink: true }} value={v.valid_until ?? ''} onChange={(e) => setV({ ...v, valid_until: e.target.value || null })} sx={{ width: 160 }} />
      </Box>
      <TextField size="small" fullWidth label={t('quotes.note')} value={v.note} inputProps={{ maxLength: 500 }} onChange={(e) => setV({ ...v, note: e.target.value })} sx={{ mb: 0.75 }} />
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <Button size="small" variant="contained" disabled={busy} sx={{ textTransform: 'none' }} data-testid={`quote-save-${partId}`}
          onClick={() => run(() => productionApi.putMyQuote(die, config, partId, v))}>{t('quotes.save')}</Button>
        {initial && (
          <>
            <Button size="small" component="label" disabled={busy} sx={{ textTransform: 'none' }}>
              {t('quotes.attach')}
              <input hidden type="file" onChange={(e) => { const f = e.target.files?.[0]; if (f) run(() => productionApi.uploadMyQuoteFile(die, config, partId, f)); }} />
            </Button>
            {hasFile && <Button size="small" sx={{ textTransform: 'none' }} onClick={() => void downloadUrl(quoteFilePath(die, config, partId), fileName || 'quotation')}>{fileName || t('quotes.file')}</Button>}
            <Button size="small" disabled={busy} sx={{ textTransform: 'none', color: '#f87171' }}
              onClick={() => { if (window.confirm(t('quotes.deleteConfirm'))) run(() => productionApi.deleteMyQuote(die, config, partId)); }}>{t('quotes.delete')}</Button>
          </>
        )}
      </Box>
      {err && <Typography sx={{ fontSize: 12, color: '#f87171', mt: 0.5 }}>{err}</Typography>}
    </Box>
  );
};

const breaksText = (q: { breaks: Array<{ qty: number; unit_price: number }>; currency: string }) =>
  `${q.breaks.map((b) => `${b.qty}: ${b.unit_price}`).join(' / ')} ${q.currency}`;

type MyPart = MyQuotes['parts'][number];

const formFor = (die: string, config: string, p: MyPart, currencies: string[], onDone: () => void) => (
  <QuoteForm die={die} config={config} partId={p.id} currencies={currencies} hasFile={!!p.offer?.file} fileName={p.offer?.file?.name}
    initial={p.offer ? { breaks: p.offer.breaks, currency: p.offer.currency, lead_time_days: p.offer.lead_time_days, moq: p.offer.moq,
      tooling_nre: p.offer.tooling_nre, valid_until: p.offer.valid_until, note: p.offer.note } : null}
    onDone={onDone} />
);

/** His company's placed orders: each line with his quote state; an order with a line still unpriced is highlighted. */
const SupplierOrders: React.FC<{ die: string; config: string; orders: SupplierOrder[]; data: MyQuotes; onDone: () => void }> = ({ die, config, orders, data, onDone }) => {
  const { t } = useTranslation('production');
  const lang = useContentLang();
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ id: string; ok: boolean; text: string } | null>(null);
  const [imp, setImp] = useState<{ order: SupplierOrder; rec: QuoteImport } | null>(null);
  /** his quotation file: read by the site agent into a proposal he checks in the dialog (nothing saved before his click) */
  const importFile = (o: SupplierOrder, f: File) => {
    setBusy(o.id); setMsg({ id: o.id, ok: true, text: t('quotes.import.reading') });
    productionApi.importMyQuotation(die, config, o.id, f)
      .then((rec) => { setMsg(null); setImp({ order: o, rec }); })
      .catch((e) => setMsg({ id: o.id, ok: false, text: e instanceof Error ? e.message : String(e) }))
      .finally(() => setBusy(null));
  };
  const parts = new Map(data.parts.map((p) => [p.id, p]));
  const waiting = unpricedTotal(orders);
  const money = (p?: { unit_price: number; currency: string } | null) => (p ? `${p.unit_price} ${p.currency}` : '');
  /** "Submit prices": he is shown what goes in and what has no price, then his prices go into the order at once (owner 2026-12-16) */
  const submit = (o: SupplierOrder) => {
    const priced = o.lines.filter((ln) => ln.price_now);
    const none = o.lines.filter((ln) => !ln.price_now);
    const text = [t('quotes.orders.submitConfirm', { number: o.number, count: priced.length }),
      ...priced.map((ln) => `${bi(ln.name, lang)}: ${money(ln.price_now)}`),
      ...(none.length ? ['', t('quotes.orders.submitWithout'), ...none.map((ln) => `${bi(ln.name, lang)}: ${t(`quotes.orders.noPrice.${ln.no_price ?? 'no_quote'}`)}`)] : [])].join('\n');
    if (typeof window !== 'undefined' && !window.confirm(text)) return;
    setBusy(o.id); setMsg(null);
    productionApi.submitMyPrices(die, config, o.id)
      .then((r) => { setMsg({ id: o.id, ok: true, text: t('quotes.orders.submitted', { count: r.changed.length }) }); onDone(); })
      .catch((e) => setMsg({ id: o.id, ok: false, text: e instanceof Error ? e.message : String(e) }))
      .finally(() => setBusy(null));
  };
  return (
    <Box sx={{ mb: 2 }} data-testid="supplier-orders">
      {imp && <QuoteImportDialog die={die} config={config} order={imp.order} data={data} imp={imp.rec} onClose={() => setImp(null)} onDone={onDone} />}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mb: 1 }}>
        <Typography sx={{ fontSize: 14, fontWeight: 800, color: 'var(--text-0)' }}>{t('quotes.orders.title')}</Typography>
        <HelpTip title={t('quotes.orders.tip')} />
        {waiting > 0 && <Chip size="small" color="warning" label={t('quotes.orders.waiting', { count: waiting })} sx={{ height: 20, fontSize: 11, fontWeight: 700 }} data-testid="supplier-orders-waiting" />}
      </Box>
      {waitingFirst(orders).map((o) => (
        <Box key={o.id} data-testid={`supplier-order-${o.id}`} sx={{ mb: 1.25, p: 1, borderRadius: 1.5, bgcolor: 'var(--panel)',
          border: waitingOf(o) > 0 ? '2px solid #d97706' : '1px solid var(--line-soft)' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5, flexWrap: 'wrap' }}>
            <Typography sx={{ fontSize: 13.5, fontWeight: 800, color: 'var(--text-0)' }}>{t('quotes.orders.order', { number: o.number })}</Typography>
            {o.placed_on && <Typography sx={{ fontSize: 12.5, color: 'var(--text-2)' }}>{o.placed_on}</Typography>}
            <Chip size="small" label={t(`orders.status.${o.status}`)} sx={{ height: 18, fontSize: 10.5 }} />
            {o.unpriced > 0
              ? <Chip size="small" color="warning" label={t('quotes.orders.unpriced', { count: o.unpriced })} sx={{ height: 18, fontSize: 10.5, fontWeight: 700 }} />
              : <Chip size="small" color="success" label={t('quotes.orders.allPriced')} sx={{ height: 18, fontSize: 10.5, fontWeight: 700 }} />}
            {(o.pending ?? 0) > 0 && <Chip size="small" color="warning" variant="outlined" label={t('quotes.orders.pending', { count: o.pending })} sx={{ height: 18, fontSize: 10.5, fontWeight: 700 }} data-testid={`supplier-order-pending-${o.id}`} />}
            {o.submitted_at && <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{t('quotes.orders.lastSubmit', { at: o.submitted_at.slice(0, 16).replace('T', ' ') })}</Typography>}
            {o.supplier_note && <Tooltip title={o.supplier_note}><Chip size="small" variant="outlined" label={t('quotes.orders.note')} sx={{ height: 18, fontSize: 10.5 }} /></Tooltip>}
            <Box sx={{ flex: 1 }} />
            <Tooltip title={t('quotes.import.buttonTip')}>
              <Button size="small" variant="outlined" component="label" disabled={busy !== null} sx={{ textTransform: 'none' }} data-testid={`supplier-order-import-${o.id}`}>
                {t('quotes.import.button')}
                <input hidden type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.xlsx,.xlsm" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) importFile(o, f); }} />
              </Button>
            </Tooltip>
            <Tooltip title={t('quotes.orders.submitTip')}><span>
              <Button size="small" variant="contained" sx={{ textTransform: 'none' }} data-testid={`supplier-order-submit-${o.id}`}
                disabled={busy !== null || !o.lines.some((ln) => ln.price_now) || (!!o.submitted_at && !(o.pending ?? 0))}
                onClick={() => submit(o)}>{t(`quotes.orders.${submitLabel(o)}`)}</Button>
            </span></Tooltip>
          </Box>
          {msg?.id === o.id && <Typography sx={{ fontSize: 12, mb: 0.5, color: msg.ok ? '#16a34a' : '#f87171' }}>{msg.text}</Typography>}
          <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse' }}>
            <tbody>
              {o.lines.map((ln) => {
                const key = `${o.id}|${ln.part_id}`;
                const part = parts.get(ln.part_id);
                return (
                  <React.Fragment key={key}>
                    <Box component="tr" data-testid={`supplier-order-line-${o.id}-${ln.part_id}`}>
                      <Box component="td" sx={{ ...CELL, width: 34, color: 'var(--text-2)' }}>{String(ln.position).padStart(2, '0')}</Box>
                      <Box component="td" sx={{ ...CELL, fontWeight: 700, color: 'var(--text-0)' }}>{bi(ln.name, lang)}</Box>
                      <Box component="td" sx={{ ...CELL, whiteSpace: 'nowrap' }}>{t('quotes.orders.qty', { qty: ln.qty })}</Box>
                      <Box component="td" sx={{ ...CELL, whiteSpace: 'nowrap' }}>
                        {ln.price_now ? money(ln.price_now) : (ln.state === 'quoted' && ln.no_price ? t(`quotes.orders.noPrice.${ln.no_price}`) : '')}
                      </Box>
                      <Box component="td" sx={CELL}>
                        {ln.pending
                          ? <Tooltip title={ln.submitted ? t('quotes.orders.lineChangedTip', { price: money(ln.submitted) }) : t('quotes.orders.lineNewTip')}>
                              <Chip size="small" color="warning" variant="outlined" label={t('quotes.orders.notSubmitted')} sx={{ height: 18, fontSize: 10.5 }} /></Tooltip>
                          : ln.submitted ? <Chip size="small" color="success" variant="outlined" label={t('quotes.orders.lineSubmitted')} sx={{ height: 18, fontSize: 10.5 }} />
                            : <StateChip state={ln.state} />}
                      </Box>
                      <Box component="td" sx={{ ...CELL, textAlign: 'right' }}>
                        {part && <Button size="small" variant={ln.state === 'quoted' ? 'text' : 'contained'} sx={{ textTransform: 'none' }} data-testid={`supplier-order-price-${o.id}-${ln.part_id}`}
                          onClick={() => setOpen(open === key ? null : key)}>{part.offer ? t('quotes.edit') : t('quotes.enter')}</Button>}
                      </Box>
                    </Box>
                    {open === key && part && (
                      <Box component="tr"><Box component="td" colSpan={6} sx={{ ...CELL, borderBottom: 0 }}>
                        {formFor(die, config, part, data.currencies, () => { setOpen(null); onDone(); })}
                      </Box></Box>
                    )}
                  </React.Fragment>
                );
              })}
            </tbody>
          </Box>
        </Box>
      ))}
    </Box>
  );
};

export const SupplierQuotes: React.FC<{ die: string; config: string }> = ({ die, config }) => {
  const { t } = useTranslation('production');
  const lang = useContentLang();
  const [data, setData] = useState<MyQuotes | null>(null);
  const [orders, setOrders] = useState<SupplierOrder[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    const fail = (e: unknown) => setErr(e instanceof Error ? e.message : String(e));
    productionApi.myQuotes(die, config).then(setData).catch(fail);
    productionApi.myOrders(die, config).then((r) => setOrders(r.orders)).catch(fail);
  }, [die, config]);
  useEffect(load, [load]);
  if (err) return <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>;
  if (!data) return <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('loading')}</Typography>;
  return (
    <Box data-testid="supplier-quotes">
      {orders.length > 0 && <SupplierOrders die={die} config={config} orders={orders} data={data} onDone={load} />}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1 }}>
        <Typography sx={{ fontSize: 14, fontWeight: 800, color: 'var(--text-0)' }}>{t('quotes.mine')}</Typography>
        <HelpTip title={t('quotes.mineTip')} />
      </Box>
      <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse' }}>
        <tbody>
          {data.parts.map((p) => (
            <React.Fragment key={p.id}>
              <Box component="tr" data-testid={`quote-row-${p.id}`}>
                <Box component="td" sx={{ ...CELL, fontWeight: 700, color: 'var(--text-0)' }}>{bi(p.name, lang)}{p.number ? ` · ${p.number}` : ''}
                  {p.from_order && <Tooltip title={t('quotes.fromOrderTip')}><Chip size="small" variant="outlined" label={t('quotes.fromOrder')} sx={{ ml: 0.75, height: 18, fontSize: 10.5 }} /></Tooltip>}</Box>
                <Box component="td" sx={CELL}>{bi(p.material, lang)}</Box>
                <Box component="td" sx={{ ...CELL, whiteSpace: 'nowrap' }}>{p.qty_per_motor != null ? t('quotes.qtyLine', { per: p.qty_per_motor, total: p.order_total ?? 0 }) : ''}</Box>
                <Box component="td" sx={CELL}>{p.offer ? breaksText(p.offer) : ''}</Box>
                <Box component="td" sx={CELL}><StateChip state={p.state} /></Box>
                <Box component="td" sx={{ ...CELL, textAlign: 'right' }}>
                  <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setOpen(open === p.id ? null : p.id)}>{p.offer ? t('quotes.edit') : t('quotes.enter')}</Button>
                </Box>
              </Box>
              {open === p.id && (
                <Box component="tr"><Box component="td" colSpan={6} sx={{ ...CELL, borderBottom: 0 }}>
                  {formFor(die, config, p, data.currencies, load)}
                </Box></Box>
              )}
            </React.Fragment>
          ))}
        </tbody>
      </Box>
    </Box>
  );
};

export const OurQuotesPanel: React.FC<{ die: string; config: string; bom: BomRow[]; orderQuantity: number }> = ({ die, config, bom, orderQuantity }) => {
  const { t } = useTranslation('production');
  const lang = useContentLang();
  const [data, setData] = useState<OurQuotes | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => { productionApi.ourQuotes(die, config).then(setData).catch((e) => setErr(e instanceof Error ? e.message : String(e))); }, [die, config]);
  useEffect(load, [load]);
  const qtyOf = (pid: string) => { const r = bom.find((x) => x.part_id === pid); return Math.max(1, (r?.qty_per_motor ?? 1) * Math.max(1, orderQuantity)); };
  if (err) return <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>;
  if (!data) return <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('loading')}</Typography>;
  const parts = data.parts.filter((p) => p.state !== 'not_quoted' || (p.offers?.length ?? p.count ?? 0) > 0);
  return (
    <Box data-testid="our-quotes">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1 }}>
        <Typography sx={{ fontSize: 14, fontWeight: 800, color: 'var(--text-0)' }}>{t('quotes.title')}</Typography>
        <HelpTip title={data.prices ? t('quotes.ourTip') : t('quotes.stateOnlyTip')} />
      </Box>
      {msg && <Typography sx={{ fontSize: 12, color: '#16a34a', mb: 0.5 }}>{msg}</Typography>}
      {parts.length === 0 && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('quotes.none')}</Typography>}
      <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse' }}>
        <tbody>
          {parts.map((p) => (
            <React.Fragment key={p.part_id}>
              <Box component="tr">
                <Box component="td" colSpan={data.prices ? 7 : 2} sx={{ ...CELL, fontWeight: 800, color: 'var(--text-0)', bgcolor: 'var(--panel)' }}>
                  {bi(p.name, lang)} <StateChip state={p.state} />{!data.prices && p.count ? ` · ${p.count}` : ''}
                </Box>
              </Box>
              {data.prices && (p.offers ?? []).map((o) => (
                <Box component="tr" key={o.id} data-testid={`our-quote-${o.id}`}>
                  <Box component="td" sx={CELL}>{o.supplier}</Box>
                  <Box component="td" sx={CELL}>{breaksText(o)}</Box>
                  <Box component="td" sx={CELL}>{o.lead_time_days != null ? t('quotes.leadShort', { d: o.lead_time_days }) : ''}{o.moq != null ? ` · MOQ ${o.moq}` : ''}{o.tooling_nre != null ? ` · NRE ${o.tooling_nre}` : ''}</Box>
                  <Box component="td" sx={CELL}>{o.valid_until ?? ''} <StateChip state={o.state} /></Box>
                  <Box component="td" sx={CELL}>{o.note ? <Tooltip title={o.note}><span>{o.note.length > 30 ? `${o.note.slice(0, 30)}…` : o.note}</span></Tooltip> : ''}</Box>
                  <Box component="td" sx={CELL}>{o.file && <Button size="small" sx={{ textTransform: 'none' }} onClick={() => void downloadUrl(quoteFilePath(die, config, null, o.id), o.file!.name)}>{o.file.name}</Button>}</Box>
                  <Box component="td" sx={{ ...CELL, textAlign: 'right' }}>
                    <Tooltip title={t('quotes.copyTip', { qty: qtyOf(o.part_id) })}>
                      <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid={`copy-quote-${o.id}`}
                        onClick={() => { productionApi.copyQuoteToCosts(die, config, o.id, qtyOf(o.part_id)).then(() => setMsg(t('quotes.copied'))).catch((e) => setErr(e instanceof Error ? e.message : String(e))); }}>
                        {t('quotes.copy')}
                      </Button>
                    </Tooltip>
                  </Box>
                </Box>
              ))}
            </React.Fragment>
          ))}
        </tbody>
      </Box>
    </Box>
  );
};
