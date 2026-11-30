// One quiet line under the strip while this browser holds a take: which motor, what for, and the release (a discard: the catalogue is untouched).
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { approveTake, fetchTakeReport, promoteTake, readTake, releaseTake, TAKE_CHANGED_EVENT, TAKE_REPORT_EVENT, type StoredTake, type TakeReport } from '../../lib/takes';

const TakeChip: React.FC = () => {
  const { t } = useTranslation('common');
  const [take, setTake] = useState<StoredTake | null>(() => readTake());
  useEffect(() => {
    const on = () => setTake(readTake());
    window.addEventListener(TAKE_CHANGED_EVENT, on);
    return () => window.removeEventListener(TAKE_CHANGED_EVENT, on);
  }, []);
  const [open, setOpen] = useState(false);
  const [rep, setRep] = useState<TakeReport | null>(null);
  const [err, setErr] = useState('');
  const fail = (e: unknown) => setErr(e instanceof Error ? e.message : String(e));
  const show = async () => {
    if (!take) return;
    setErr(''); setOpen(true);
    try { setRep(await fetchTakeReport(take.id)); } catch (e) { setRep(null); fail(e); }
  };
  const save = async () => {
    if (!take) return;
    try { await promoteTake(take.id); setOpen(false); } catch (e) { fail(e); }
  };
  const approve = async () => {
    if (!take || !rep) return;
    try { await approveTake(take.id, rep.hash); setRep(await fetchTakeReport(take.id)); setErr(''); } catch (e) { fail(e); }
  };
  useEffect(() => {                                                       // the editor's Save into the take opens the report
    const on = () => { void show(); };
    window.addEventListener(TAKE_REPORT_EVENT, on);
    return () => window.removeEventListener(TAKE_REPORT_EVENT, on);
  });
  if (!take) return null;
  return (
    <Box data-testid="take-chip" sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 2, py: 0.25 }}>
      <Tooltip title={take.purpose || ''}>
        <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{t('take.held', { defaultValue: 'Taken' })}: {take.die} / {take.config}</Typography>
      </Tooltip>
      <Button size="small" onClick={() => { if (window.confirm(t('take.discardConfirm', { defaultValue: 'Discard the working copy of {motor}? Everything edited and computed in it is lost; the catalogue is not changed.', motor: `${take.die} / ${take.config}` }))) void releaseTake(); }}>{t('take.release', { defaultValue: 'Release' })}</Button>
      <Button size="small" onClick={() => void show()}>{t('take.report', { defaultValue: 'Report' })}</Button>
      <Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="md">
        <DialogTitle>{t('take.reportTitle', { defaultValue: 'Take report' })}: {take.die} / {take.config}</DialogTitle>
        <DialogContent>
          {err && <Alert severity="error" sx={{ mb: 1 }}>{err}</Alert>}
          {rep && (
            <Box sx={{ fontSize: 13 }}>
              <Typography sx={{ fontWeight: 600, mb: 1 }}>{rep.class === 'design' ? t('take.classDesign', { defaultValue: 'Design change: needs an approval' }) : t('take.classRecompute', { defaultValue: 'Recompute only' })}{rep.approved ? ` - ${t('take.approved', { defaultValue: 'approved' })}` : ''}</Typography>
              {rep.lines.length === 0 && <Typography>{t('take.nothingChanged', { defaultValue: 'Nothing has changed yet.' })}</Typography>}
              {rep.lines.map((l, i) => <Typography key={i} sx={{ fontFamily: 'monospace', fontSize: 12 }}>{l}</Typography>)}
              {rep.older_sheet_after_save && <Alert severity="warning" sx={{ mt: 1 }}>{t('take.olderSheet', { defaultValue: 'Saving changes the sheet: every other result of this die is marked "older sheet" until it is recomputed.' })}</Alert>}
            </Box>
          )}
        </DialogContent>
        <DialogActions>
          {rep?.needs_approval && !rep.approved && <Button onClick={() => void approve()}>{t('take.approve', { defaultValue: 'Approve' })}</Button>}
          <Button variant="contained" disabled={!rep || (rep.violations?.length ?? 0) > 0} onClick={() => void save()}>{t('take.save', { defaultValue: 'Save into the motor' })}</Button>
          <Button onClick={() => setOpen(false)}>{t('take.cancel', { defaultValue: 'Cancel' })}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default TakeChip;
