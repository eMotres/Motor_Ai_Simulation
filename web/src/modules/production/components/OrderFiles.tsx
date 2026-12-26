/**
 * The valid files of a placed order and their history (owner 2026-12-26).  A published revision moves the file it replaces into the history by itself; a draft
 * changes nothing.  "Issued" and "confirmed" are two things: each shows its day, and how it is known in the tooltip.  What happened outside the application
 * (handed over, confirmed by mail) a person writes down here.  The package of an earlier file set stays available with exactly its files.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Paper, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { useRememberedView } from '../../../lib/useRememberedView';
import { downloadFile, productionApi } from '../api';
import { canNote, fileStateChip, setLabelDates } from '../orderFiles';
import type { OrderFileRow, OrderFilesView, ProdCtx } from '../types';

const btn = { textTransform: 'none' as const };
const chip = { height: 20, fontSize: 11 };

export const OrderFilesTable: React.FC<{ rows: OrderFileRow[]; lang: 'en' | 'zh'; writer: boolean; past?: boolean; onOpen: (r: OrderFileRow) => void; onNote: (r: OrderFileRow, state: 'issued' | 'confirmed') => void }> = ({ rows, lang, writer, past, onOpen, onNote }) => {
  const { t } = useTranslation('production');
  return (
    <>
      {rows.map((r, i) => (
        <Box key={`${r.file_id}-${r.part_id}-${i}`} data-testid={past ? 'order-file-old' : 'order-file'} sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap', py: 0.4, borderBottom: '1px solid var(--line-soft)' }}>
          <Typography sx={{ fontSize: 12.5, minWidth: 140 }}>{r.position}. {r.name[lang] || r.name.en || r.name.zh || r.part_id}</Typography>
          <Button size="small" sx={{ ...btn, p: 0, minWidth: 0, fontSize: 12.5, textAlign: 'left', overflowWrap: 'anywhere' }} onClick={() => onOpen(r)}>{r.file}</Button>
          {r.revision && <Chip size="small" variant="outlined" sx={chip} label={t('parts.revision', { rev: r.revision })} />}
          <Box sx={{ flex: 1 }} />
          {past && <Tooltip title={r.replaced_by ? t('orders.files.replacedBy', { name: r.replaced_by }) : t('orders.files.withdrawn')}>
            <Chip size="small" color="warning" variant="outlined" sx={chip} label={t('orders.files.until', { date: (r.until ?? '').slice(0, 10) })} /></Tooltip>}
          {(['issued', 'confirmed'] as const).map((s) => {
            const c = fileStateChip(r, s);
            const may = writer && canNote(r, s);
            return (
              <Tooltip key={s} title={c.known ? [t(`orders.files.how.${c.known.how}`), c.known.by, c.known.note].filter(Boolean).join(' - ') : may ? t(`orders.files.noteTip.${s}`) : ''}>
                <Chip size="small" sx={chip} color={c.color} variant={c.known ? 'filled' : 'outlined'} data-testid={`order-file-${s}`} data-state={c.label}
                  label={`${t(`orders.files.${c.label}`)}${c.known?.at ? ` ${c.known.at.slice(0, 10)}` : ''}`} onClick={may ? () => onNote(r, s) : undefined} />
              </Tooltip>
            );
          })}
        </Box>
      ))}
    </>
  );
};

const OrderFiles: React.FC<{ ctx: ProdCtx; orderId: string; lang: 'en' | 'zh'; onChanged: () => void }> = ({ ctx, orderId, lang, onChanged }) => {
  const { t } = useTranslation('production');
  const [data, setData] = useState<OrderFilesView | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [past, setPast] = useRememberedView<boolean>('production.order.fileHistory', false, (v) => (typeof v === 'boolean' ? v : null));
  const [note, setNote] = useState<{ row: OrderFileRow; state: 'issued' | 'confirmed'; on: string; text: string } | null>(null);
  const fail = useCallback((e: unknown) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })), [t]);
  useEffect(() => {
    let alive = true;
    productionApi.orderFiles(ctx.die, ctx.config, orderId).then((d) => { if (alive) setData(d); }).catch((e) => { if (alive) fail(e); });
    return () => { alive = false; };
  }, [ctx.die, ctx.config, orderId, fail]);
  const run = async (fn: () => Promise<OrderFilesView | void>) => {
    setBusy(true); setErr(null);
    try { const d = await fn(); if (d) setData(d); return true; } catch (e) { fail(e); return false; } finally { setBusy(false); }
  };
  if (!data) return err ? <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert> : null;
  if (!data.active.length && !data.history.length) return null;
  const writer = ctx.canOrder;
  const open = (r: OrderFileRow) => { void downloadFile(ctx.die, ctx.config, r.file_id, r.file).catch((e) => { if ((e as { code?: string })?.code !== 'file.superseded') fail(e); }); };
  const noted = note && note.row[note.state]?.how === 'noted';
  const save = async (off: boolean) => {
    if (!note) return;
    if (await run(() => productionApi.noteOrderFile(ctx.die, ctx.config, orderId, { file_id: note.row.file_id, state: note.state, ...(off ? { off: true } : { on: note.on, note: note.text }) }))) setNote(null);
  };
  const table = { lang, writer, onOpen: open, onNote: (row: OrderFileRow, state: 'issued' | 'confirmed') => setNote({ row, state, on: row[state]?.at?.slice(0, 10) ?? new Date().toISOString().slice(0, 10), text: row[state]?.note ?? '' }) };
  return (
    <Paper variant="outlined" data-testid="order-files" sx={{ bgcolor: 'var(--panel-2)', p: 1.25, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
        <Typography sx={{ fontSize: 13, fontWeight: 800 }}>{t('orders.files.title')}</Typography>
        <HelpTip title={t('orders.files.tip')} />
        <Box sx={{ flex: 1 }} />
        {data.history.length > 0 && <Button size="small" sx={btn} data-testid="order-files-history" aria-expanded={past} onClick={() => setPast(!past)}>{t('orders.files.history', { count: data.history.length })}</Button>}
      </Box>
      {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      {data.behind.length > 0 && (
        <Alert severity="warning" sx={{ fontSize: 12.5 }} data-testid="order-files-behind"
          action={writer ? <Button size="small" color="inherit" sx={btn} disabled={busy} data-testid="order-files-renew" onClick={() => void run(() => productionApi.renewOrderFiles(ctx.die, ctx.config, orderId)).then((ok) => { if (ok) onChanged(); })}>{t('orders.files.renew')}</Button> : undefined}>
          {t('orders.files.behind')}
          {data.behind.map((b, i) => <div key={i}>{b.old} → {b.new ?? t('orders.files.withdrawn')}</div>)}
        </Alert>
      )}
      <OrderFilesTable rows={data.active} {...table} />
      {past && data.history.length > 0 && (
        <Box data-testid="order-files-past" sx={{ mt: 1 }}>
          <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap', mb: 0.5 }}>
            {data.sets.slice(0, -1).map((s) => (
              <Tooltip key={s.no} title={t('orders.files.setTip')}>
                <Button size="small" variant="outlined" sx={btn} disabled={busy} onClick={() => void run(() => productionApi.downloadOrderSet(ctx.die, ctx.config, orderId, s.no))}>{t('orders.files.set', { dates: setLabelDates(s) })}</Button>
              </Tooltip>
            ))}
          </Box>
          <OrderFilesTable rows={data.history} past {...table} />
        </Box>
      )}
      <Dialog open={!!note} onClose={() => setNote(null)} fullWidth maxWidth="xs">
        {note && (
          <>
            <DialogTitle sx={{ fontSize: 15 }}>{t(`orders.files.noteTitle.${note.state}`)}</DialogTitle>
            <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
              <Typography sx={{ fontSize: 13, overflowWrap: 'anywhere' }}>{note.row.file}</Typography>
              <TextField size="small" type="date" label={t('orders.files.on')} value={note.on} onChange={(e) => setNote({ ...note, on: e.target.value })} slotProps={{ inputLabel: { shrink: true } }} />
              <TextField size="small" label={t(`orders.files.how.${note.state === 'issued' ? 'handed' : 'answered'}`)} value={note.text} required={note.state === 'confirmed'} onChange={(e) => setNote({ ...note, text: e.target.value })} />
              {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
            </DialogContent>
            <DialogActions>
              {noted && <Button sx={btn} color="warning" disabled={busy} onClick={() => void save(true)}>{t('orders.files.takeBack')}</Button>}
              <Button sx={btn} onClick={() => setNote(null)}>{t('cancel')}</Button>
              <Button sx={btn} variant="contained" disabled={busy || !note.on || (note.state === 'confirmed' && note.text.trim().length < 3)} data-testid="order-file-note-save" onClick={() => void save(false)}>{t('save')}</Button>
            </DialogActions>
          </>
        )}
      </Dialog>
    </Paper>
  );
};

export default OrderFiles;
