/**
 * The result of the assistant's invoice step (owner 2026-11-30): what it read -> what it set -> what it did not match.  The lines in the second block were NOT
 * written (another currency, a quantity that does not agree, a price far from the current one, a match by name): each shows the part it was probably matched to and
 * an Apply button - the person's click is the existing confirm.  One button gives back everything this invoice changed.
 */
import { useState } from 'react';
import { Box, Button, CircularProgress, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { productionApi } from '../../modules/production/api';
import type { InvoiceAssistLine, InvoiceAssistReport } from '../../modules/production/types';

export interface InvoiceCard { die: string; config: string; report: InvoiceAssistReport }

const cell = { fontSize: 12.5, py: 0.25, pr: 1, verticalAlign: 'top' } as const;
const money = (v: number | null, cur: string | null) => (v == null ? '–' : `${v} ${cur ?? ''}`.trim());

export default function InvoiceAssistCard({ card, lang }: { card: InvoiceCard; lang: string }) {
  const { t } = useTranslation('support');
  const { die, config, report } = card;
  const zh = lang.toLowerCase().startsWith('zh');
  const [done, setDone] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [undone, setUndone] = useState<{ n: number; skipped: number } | null>(null);
  const name = (l: InvoiceAssistLine) => (zh && l.part.name_zh ? l.part.name_zh : l.part.name) || l.part_id;
  const reasonText = (l: InvoiceAssistLine) => t(`invoice.reason.${l.reason}`, { defaultValue: l.reason ?? '', expected: l.qty_expected ?? '', got: l.qty_invoice ?? '' });
  const apply = async (l: InvoiceAssistLine) => {
    setBusy(l.line_id); setError('');
    try { await productionApi.confirmInvoice(die, config, report.proposal_id, { lines: [{ line_id: l.line_id }] }); setDone((s) => new Set(s).add(l.line_id)); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    setBusy(null);
  };
  const undo = async () => {
    setBusy('undo'); setError('');
    try { const r = await productionApi.undoInvoice(die, config, report.proposal_id); setUndone({ n: r.restored.length, skipped: r.skipped.length }); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    setBusy(null);
  };
  const head = (
    <Typography sx={{ fontWeight: 700, fontSize: 12.5, mt: 0.5 }}>{t('invoice.title', { date: report.invoice_date ?? '' })}</Typography>
  );
  const rows = (lines: InvoiceAssistLine[], asked: boolean) => (
    <Box component="table" sx={{ borderCollapse: 'collapse', width: '100%' }}>
      <tbody>
        {lines.map((l) => (
          <Box component="tr" key={l.line_id} data-testid={asked ? 'invoice-asked' : 'invoice-applied'} sx={{ borderTop: '1px solid var(--line-soft)' }}>
            <Box component="td" sx={cell}>
              <Typography sx={{ fontSize: 12.5, fontWeight: 600 }}>{name(l)}</Typography>
              <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{t('invoice.readAs')}: {l.source_text}</Typography>
              {asked && <Typography sx={{ fontSize: 12, color: '#f59e0b' }}>{reasonText(l)}</Typography>}
              {asked && l.match === 'name' && <Typography sx={{ fontSize: 12 }}>{t('invoice.suggested')} {name(l)}{l.part.spec ? ` (${l.part.spec})` : ''}</Typography>}
            </Box>
            <Box component="td" sx={cell}>
              {money(l.piece_price, l.currency)}
              {l.old_piece_price != null && <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{t('invoice.was', { price: money(l.old_piece_price, l.old_currency) })}</Typography>}
            </Box>
            <Box component="td" sx={cell}>{l.lead_time_days != null ? t('invoice.days', { n: l.lead_time_days }) : '–'}{l.ordered_on ? ` · ${l.ordered_on}` : ''}</Box>
            {asked && (
              <Box component="td" sx={cell}>
                {done.has(l.line_id) ? <Typography sx={{ fontSize: 12, fontStyle: 'italic' }}>{t('invoice.appliedOne')}</Typography>
                  : <Button size="small" data-testid="invoice-apply" disabled={busy !== null || undone !== null} onClick={() => void apply(l)} sx={{ textTransform: 'none' }}>
                    {busy === l.line_id ? <CircularProgress size={14} /> : t('invoice.apply')}</Button>}
              </Box>
            )}
          </Box>
        ))}
      </tbody>
    </Box>
  );
  return (
    <Box data-testid="invoice-card" sx={{ mt: 0.6, border: '1px solid var(--line)', borderLeft: '3px solid #16a34a', borderRadius: 1, p: 0.8, bgcolor: 'var(--panel-2)' }}>
      {head}
      {report.applied.length > 0 && <><Typography sx={{ fontSize: 12.5, mt: 0.5 }}>{t('invoice.applied')}</Typography>{rows(report.applied, false)}</>}
      {report.questions.length > 0 && <><Typography sx={{ fontSize: 12.5, mt: 0.75 }}>{t('invoice.asked')}</Typography>{rows(report.questions, true)}</>}
      {report.unmatched.length > 0 && (
        <>
          <Typography sx={{ fontSize: 12.5, mt: 0.75 }}>{t('invoice.unmatched')}</Typography>
          {report.unmatched.map((u, i) => (
            <Typography key={i} sx={{ fontSize: 12, color: 'var(--text-2)' }}>
              {u.source.text} — {t(`invoice.reason.${u.reason}`, { defaultValue: u.reason })}
            </Typography>
          ))}
        </>
      )}
      <Typography sx={{ fontSize: 12, color: 'var(--text-2)', mt: 0.75 }}>{t('invoice.paymentNote')}</Typography>
      {error && <Typography role="alert" sx={{ fontSize: 12, color: '#f87171' }}>{error}</Typography>}
      {undone
        ? <Typography sx={{ fontSize: 12, fontStyle: 'italic' }}>{t('invoice.undone', { n: undone.n })}{undone.skipped ? ` ${t('invoice.undoSkipped', { n: undone.skipped })}` : ''}</Typography>
        : (report.applied.length > 0 || done.size > 0) && (
          <Button size="small" data-testid="invoice-undo" disabled={busy !== null} onClick={() => void undo()} sx={{ textTransform: 'none', mt: 0.5 }}>
            {busy === 'undo' ? <CircularProgress size={14} /> : t('invoice.undo')}
          </Button>
        )}
    </Box>
  );
}
