import { useCallback, useEffect, useRef, useState } from 'react';
import { Box, Button, Dialog, DialogContent, DialogTitle, Table, TableBody, TableCell, TableHead, TableRow } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog, type ConfirmState } from '../common/PromptDialogs';
import { fetchPoint3d, removePoint3d, type Point3dView } from './run3dApi';
import { assumedLine, bearingRingText, bearingRingWarning, cardsText, changeText, dateText, differenceText, endsText, hasMarks, kindText, markText, missingText, numberText, quantityText } from './points3dModel';
import { bearingRingRows } from './run3dModel';
import { useRememberedView } from '../../lib/useRememberedView';

const cell = { fontSize: 12.5, py: 0.4, px: 0.65 } as const;

function MotorPoints3d({ die, config }: { die: string; config: string }) {
  const { t, i18n } = useTranslation('field3d');
  const [data, setData] = useState<{ rows: Point3dView[]; can_write: boolean } | null>(null);
  const [ask, setAsk] = useState<ConfirmState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useRememberedView<boolean>(`static3d.points.open.${die}.${config}`, false, (v) => typeof v === 'boolean' ? v : null);
  const generation = useRef(0);
  const load = useCallback(() => {
    const request = ++generation.current;
    void fetchPoint3d(die, config).then((value) => {
      if (request === generation.current) { setData(value); setError(null); }
    }).catch((e: unknown) => {
      if (request === generation.current) { setData(null); setError(String((e as Error)?.message ?? e)); }
    });
  }, [die, config]);
  useEffect(() => {
    load();
    window.addEventListener('family-changed', load);
    return () => { generation.current += 1; window.removeEventListener('family-changed', load); };
  }, [load]);
  if (!data?.rows.length) return null;
  const remove = (duty: string) => setAsk({
    title: t('points.removeTitle'), confirmLabel: t('points.remove'), cancelLabel: t('points.cancel'),
    onConfirm: () => { void removePoint3d(die, config, duty).then(load).catch((e: unknown) => setError(String((e as Error)?.message ?? e))); },
  });
  return <>
    <Box component="button" type="button" aria-label={t('points.button')} onClick={() => setOpen(true)}
      sx={{ font: 'inherit', fontSize: 12, fontWeight: 600, px: 0.7, py: '1px', borderRadius: '3px', cursor: 'pointer', lineHeight: 1.6,
        color: hasMarks(data.rows) ? 'var(--warning, #f59e0b)' : 'var(--text-3)', bgcolor: 'transparent',
        border: '1px solid var(--line-soft)', '&:hover': { borderColor: 'var(--text-2)' } }}>{t('points.button')}</Box>
    <Dialog open={open} onClose={() => setOpen(false)} maxWidth="md" fullWidth
      PaperProps={{ sx: { bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)' } }}>
      <DialogTitle sx={{ fontSize: 16, color: 'var(--text-0)' }}>{t('points.title')}
        <Button size="small" onClick={() => setOpen(false)} sx={{ float: 'right', textTransform: 'none' }}>{t('points.close')}</Button>
      </DialogTitle>
      <DialogContent>
        {error && <Box role="alert" sx={{ color: 'error.main', fontSize: 13, mb: 1 }}>{error}</Box>}
        {data.rows.map((r) => <Box key={r.duty} sx={{ mb: 1.5, p: 1, bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1 }}>
          {r.outdated.length > 0 && <Box role="alert" sx={{ color: 'error.main', fontSize: 13, fontWeight: 700, mb: 0.5 }}>
            {t('points.outdated')}: {r.outdated.map((c) => changeText(c, t)).join('; ')}
          </Box>}
          <Box sx={{ fontSize: 13, fontWeight: 700, color: 'var(--text-0)', mb: 0.5 }}>{r.duty} — {kindText(r.kind, t)}</Box>
          <Box>
            <Table size="small"><TableHead><TableRow>
              <TableCell sx={cell}>{t('points.quantity')}</TableCell><TableCell sx={cell}>{t('points.twoD')}</TableCell>
              <TableCell sx={cell}>{t('points.threeD')}</TableCell><TableCell sx={cell}>{t('points.difference')}</TableCell>
            </TableRow></TableHead><TableBody>{r.rows.map((x) => <TableRow key={x.key}>
              <TableCell sx={cell}>{quantityText(x.key, t)}</TableCell><TableCell sx={{ ...cell, color: r.outdated.length ? 'text.disabled' : 'text.primary' }}>{numberText(x.two_d, x.unit)}
                {endsText(x, t) && <Box sx={{ fontSize: 11.5, lineHeight: '14px', color: 'text.secondary' }}>{endsText(x, t)}</Box>}</TableCell>
              <TableCell sx={{ ...cell, color: r.outdated.length ? 'text.disabled' : 'text.primary' }}>{numberText(x.three_d, x.unit)}</TableCell><TableCell sx={{ ...cell, color: r.outdated.length ? 'text.disabled' : 'text.primary' }}>{differenceText(x, t)}</TableCell>
            </TableRow>)}</TableBody></Table>
          </Box>
          {bearingRingRows(r.bearing_rings).map((ring) => <Box key={ring.end} sx={{ fontSize: 12.5, mt: 0.5 }}>
            <Box sx={{ color: r.outdated.length ? 'text.disabled' : 'text.primary' }}>{bearingRingText(ring, t)}</Box>
            {bearingRingWarning(ring, t) && <Box role="alert" sx={{ color: 'warning.main' }}>{bearingRingWarning(ring, t)}</Box>}
          </Box>)}
          {r.marks.map((m) => <Box key={m.key} sx={{ color: 'warning.main', fontSize: 12.5, mt: 0.5 }}>{markText(m, t)}</Box>)}
          {!!r.missing.length && <Box sx={{ fontSize: 12.5, mt: 0.5 }}>{t('points.missingLabel')}: {r.missing.map((m) => missingText(m, t)).join(', ')}</Box>}
          {!!r.assumed?.length && <Box sx={{ fontSize: 12.5, mt: 0.5, color: r.outdated.length ? 'text.disabled' : 'text.primary' }}>{assumedLine(r.assumed, t)}</Box>}
          {r.other_bearings && <Box sx={{ fontSize: 12.5, mt: 0.5 }}>{t('points.bearings', { run: r.other_bearings.run.map((name) => name || t('points.none')).join(', '), stored: r.other_bearings.stored.map((name) => name || t('points.none')).join(', ') })}</Box>}
          {!!r.other_cards?.length && <Box role="alert" sx={{ color: 'warning.main', fontSize: 12.5, mt: 0.5 }}>{cardsText(r.other_cards, t)}</Box>}
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1.5, mt: 0.5, fontSize: 12.5 }}>
            <Box>{t('points.version')}: {String(r.solver?.version ?? '—')}</Box>
            <Box>{t('points.date')}: {dateText(r.adopted_utc, i18n.language)}</Box>
            {r.note && <Box>{t('points.note')}: {r.note}</Box>}
          </Box>
          {data.can_write && <Button size="small" color="error" onClick={() => remove(r.duty)} sx={{ fontSize: 12, textTransform: 'none', mt: 0.5 }}>{t('points.remove')}</Button>}
        </Box>)}
      </DialogContent>
    </Dialog>
    <ConfirmDialog state={ask} onClose={() => setAsk(null)} />
  </>;
}

export default function Points3d({ die, config }: { die: string; config: string }) {
  return <MotorPoints3d key={`${die}\u0000${config}`} die={die} config={config} />;
}
