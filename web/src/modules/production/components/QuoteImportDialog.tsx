/**
 * His quotation FILE for one order (owner 2026-12-16): the site agent read it into a proposal per order line.  He sees each proposed price
 * next to his current one, with a mark where the reading is not sure, corrects a price, unticks a line, and then "Save to my prices" (a
 * draft, nothing in the order) or "Save and submit" (his prices go into the order and MOTRES gets one e-mail).  Nothing is saved before.
 */
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import { picked, startTicked } from '../quoteImport';
import type { Bilingual, MyQuotes, QuoteImport, QuoteValues, SupplierOrder } from '../types';
import { useContentLang } from './BilingualText';

const CELL = { py: 0.5, px: 1, fontSize: 12.5, borderBottom: '1px solid var(--line-soft)', verticalAlign: 'top' } as const;
const bi = (v: Bilingual | string | null | undefined, lang: 'en' | 'zh'): string =>
  v == null ? '' : typeof v === 'string' ? v : (lang === 'zh' ? v.zh || v.en : v.en || v.zh) ?? '';
const breaks = (q?: { breaks: Array<{ qty: number; unit_price: number }>; currency: string } | null) =>
  q ? `${q.breaks.map((b) => `${b.qty}: ${b.unit_price}`).join(' / ')} ${q.currency}` : '';

const QuoteImportDialog: React.FC<{ die: string; config: string; order: SupplierOrder; data: MyQuotes; imp: QuoteImport | null; onClose: () => void; onDone: () => void }> =
  ({ die, config, order, data, imp, onClose, onDone }) => {
    const { t } = useTranslation('production');
    const lang = useContentLang();
    const [ticked, setTicked] = useState<Set<string>>(new Set());
    const [edits, setEdits] = useState<Record<string, QuoteValues>>({});
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    useEffect(() => { setTicked(startTicked(imp)); setEdits({}); setErr(null); }, [imp]);
    if (!imp) return null;
    const mine = new Map(data.parts.map((p) => [p.id, p]));
    const lines = new Map(order.lines.map((l) => [l.part_id, l]));
    const go = (submit: boolean) => {
      setBusy(true); setErr(null);
      productionApi.acceptMyQuotation(die, config, order.id, imp.id, picked(imp, ticked, edits), submit)
        .then(() => { onDone(); onClose(); })
        .catch((e) => setErr(e instanceof Error ? e.message : String(e)))
        .finally(() => setBusy(false));
    };
    const setPrice = (pid: string, i: number, s: string) => {
      const base = edits[pid] ?? imp.lines.find((l) => l.part_id === pid)?.values;
      if (!base) return;
      setEdits({ ...edits, [pid]: { ...base, breaks: base.breaks.map((b, j) => (j === i ? { ...b, unit_price: Number(s) } : b)) } });
    };
    const count = Object.keys(picked(imp, ticked, edits)).length;
    return (
      <Dialog open onClose={busy ? undefined : onClose} maxWidth="md" fullWidth data-testid="quote-import-dialog">
        <DialogTitle sx={{ fontSize: 15, display: 'flex', alignItems: 'center', gap: 0.5 }}>
          {t('quotes.import.title', { number: order.number, name: imp.name })}<HelpTip title={t('quotes.import.tip')} />
        </DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
          {imp.status === 'failed' && <Alert severity="error" sx={{ fontSize: 12.5 }}>{t(`quotes.import.error.${imp.error ?? 'other'}`, t('quotes.import.error.other'))}</Alert>}
          {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
          {imp.status === 'ready' && (
            <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse' }}>
              <thead><Box component="tr">
                {(['use', 'part', 'qty', 'read', 'mine'] as const).map((k) => <Box component="th" key={k} sx={{ ...CELL, textAlign: 'left', fontWeight: 700, color: 'var(--text-2)' }}>{t(`quotes.import.col.${k}`)}</Box>)}
              </Box></thead>
              <tbody>
                {imp.lines.map((l) => {
                  const v = edits[l.part_id] ?? l.values;
                  const ln = lines.get(l.part_id);
                  return (
                    <Box component="tr" key={l.part_id} data-testid={`quote-import-line-${l.part_id}`}>
                      <Box component="td" sx={CELL}>
                        <Checkbox size="small" disabled={!v} checked={ticked.has(l.part_id) && !!v}
                          onChange={(e) => { const n = new Set(ticked); if (e.target.checked) n.add(l.part_id); else n.delete(l.part_id); setTicked(n); }}
                          inputProps={{ 'aria-label': t('quotes.import.col.use') }} />
                      </Box>
                      <Box component="td" sx={{ ...CELL, fontWeight: 700 }}>
                        <Tooltip title={t('quotes.import.readAs', { text: l.source_text })}><span>{bi(ln?.name ?? mine.get(l.part_id)?.name, lang) || l.part_id}</span></Tooltip>
                        {l.flags.map((f) => <Tooltip key={f} title={t(`quotes.import.flagTip.${f}`)}><Chip size="small" color="warning" label={t(`quotes.import.flag.${f}`)} sx={{ height: 18, fontSize: 10.5, mr: 0.5, mt: 0.25 }} /></Tooltip>)}
                      </Box>
                      <Box component="td" sx={{ ...CELL, whiteSpace: 'nowrap' }}>{ln ? t('quotes.orders.qty', { qty: ln.qty }) : ''}</Box>
                      <Box component="td" sx={CELL}>
                        {v ? (
                          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
                            {v.breaks.map((b, i) => (
                              <Box key={i} sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                                <Typography sx={{ fontSize: 12, minWidth: 54 }}>{t('quotes.import.from', { qty: b.qty })}</Typography>
                                <TextField size="small" type="number" value={b.unit_price} onChange={(e) => setPrice(l.part_id, i, e.target.value)} sx={{ width: 100 }}
                                  inputProps={{ 'aria-label': t('quotes.unitPrice') }} />
                                <Typography sx={{ fontSize: 12 }}>{v.currency}</Typography>
                              </Box>
                            ))}
                          </Box>
                        ) : <Typography sx={{ fontSize: 12, color: '#f87171' }}>{t('quotes.import.unreadable')}</Typography>}
                      </Box>
                      <Box component="td" sx={{ ...CELL, color: 'var(--text-2)' }}>{breaks(mine.get(l.part_id)?.offer)}</Box>
                    </Box>
                  );
                })}
              </tbody>
            </Box>
          )}
          {imp.unmatched.length > 0 && (
            <Alert severity="info" sx={{ fontSize: 12.5 }}>{t('quotes.import.unmatched')}: {imp.unmatched.join('; ')}</Alert>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={onClose} disabled={busy} sx={{ textTransform: 'none' }}>{t('cancel')}</Button>
          {imp.status === 'ready' && <>
            <Button variant="outlined" disabled={busy || count === 0} onClick={() => go(false)} sx={{ textTransform: 'none' }} data-testid="quote-import-save">{t('quotes.import.save', { count })}</Button>
            <Button variant="contained" disabled={busy || count === 0} onClick={() => go(true)} sx={{ textTransform: 'none' }} data-testid="quote-import-submit">{t('quotes.import.saveSubmit', { count })}</Button>
          </>}
        </DialogActions>
      </Dialog>
    );
  };

export default QuoteImportDialog;
