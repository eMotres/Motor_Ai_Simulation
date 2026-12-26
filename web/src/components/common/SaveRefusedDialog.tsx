import React, { useEffect, useState } from 'react';
import { Dialog, DialogTitle, DialogContent, DialogActions, Button, Box, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { useMotorStore } from '../../stores/motorStore';
import { shownDiff, type SaveRefusal } from '../../lib/saveRefusal';
import { applySheetWrite, planSheetWrite, sheetKeysOf, sheetWritable, type SheetPlan } from '../../lib/sheetWrite';

/** "Not saved": a refused motor save cannot be missed (owner 2026-12-09: a sweep point was applied, the Save was refused, the motor was left
 *  as if saved).  Says what happened, lists the differing keys and what to do next in our terms; no "save as new die" is offered here. */
const SaveRefusedDialog: React.FC<{
  refusal: SaveRefusal | null; onClose: () => void;
  /** The caller may change the sheet of a die (an admin session): the way out of a new-die refusal is offered, through the guarded route. */
  canWriteSheet?: boolean;
  /** The sheet was written: the caller repeats its Save. */
  onSheetWritten?: () => void;
}> = ({ refusal, onClose, canWriteSheet = false, onSheetWritten }) => {
  const { t } = useTranslation('common');
  const schema = useMotorStore((s) => s.parameterSchema);
  const nameOf = (key: string) => schema?.find((p) => p.name === key);
  const shown = (line: string) => shownDiff(line, nameOf);
  const [plan, setPlan] = useState<SheetPlan | null>(null);
  const [failed, setFailed] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setPlan(null); setFailed('');
    if (!refusal || refusal.kind !== 'newDie' || !refusal.die || !canWriteSheet) return undefined;
    let live = true;
    void planSheetWrite(refusal.die, sheetKeysOf(refusal.diffs)).then((p) => { if (live) setPlan(p); });
    return () => { live = false; };
  }, [refusal, canWriteSheet]);
  const write = async () => {
    if (!plan) return;
    setBusy(true);
    const why = await applySheetWrite(plan);
    setBusy(false);
    if (why) { setFailed(why); return; }
    onClose();
    onSheetWritten?.();
  };
  return (
    <Dialog open={!!refusal} onClose={onClose} data-testid="save-refused-dialog"
      PaperProps={{ sx: { bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 2, minWidth: 420, maxWidth: 640 } }}>
      <DialogTitle sx={{ color: '#fca5a5', fontSize: '1rem', fontWeight: 700 }}>{t('saveRefused.title')}</DialogTitle>
      <DialogContent>
        {refusal && (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
            <Typography sx={{ color: 'var(--text-0)', fontSize: 14 }}>
              {refusal.kind === 'newDie' ? t('saveRefused.newDie', { die: refusal.die })
                : refusal.kind === 'build' ? t('saveRefused.build')
                : t('saveRefused.other', { reason: refusal.message })}
            </Typography>
            {refusal.diffs.length > 0 && (
              <Box component="ul" data-testid="save-refused-diffs" sx={{ m: 0, pl: 2.5, color: 'var(--text-1)', fontSize: 13 }}>
                {refusal.diffs.map((x) => <li key={x}>{shown(x)}</li>)}
              </Box>
            )}
            {refusal.syncNote && (
              <Typography data-testid="save-refused-sync" sx={{ color: 'var(--text-1)', fontSize: 13 }}>{t('saveRefused.sync', { reason: refusal.syncNote })}</Typography>
            )}
            {plan && refusal.kind === 'newDie' && (
              <Box data-testid="save-refused-sheet" sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                {plan.locked && <Typography sx={{ color: '#fca5a5', fontSize: 13 }}>{t('saveRefused.sheetLocked', { die: plan.die })}</Typography>}
                {plan.configs.length > 1 && <Typography sx={{ color: '#fca5a5', fontSize: 13 }}>{t('saveRefused.sheetShared', { die: plan.die, names: plan.configs.join(', ') })}</Typography>}
                {plan.refusal && !plan.locked && <Typography sx={{ color: '#fca5a5', fontSize: 13 }}>{t('saveRefused.sheetNo', { reason: plan.refusal })}</Typography>}
                {sheetWritable(plan) && (
                  <>
                    <Typography sx={{ color: 'var(--text-1)', fontSize: 13 }}>{t('saveRefused.sheetPlan', { die: plan.die })}</Typography>
                    <Box component="ul" sx={{ m: 0, pl: 2.5, color: 'var(--text-1)', fontSize: 13 }}>{plan.lines.map((x) => <li key={x}>{shown(x)}</li>)}</Box>
                  </>
                )}
                {plan.dropped.length > 0 && <Typography sx={{ color: 'var(--text-2)', fontSize: 12 }}>{t('saveRefused.sheetDropped', { keys: plan.dropped.map((k) => nameOf(k)?.label || k.replace(/_/g, ' ')).join(', ') })}</Typography>}
                {failed && <Typography sx={{ color: '#fca5a5', fontSize: 13 }}>{t('saveRefused.sheetFailed', { reason: failed })}</Typography>}
              </Box>
            )}
            {refusal.kind !== 'other' && (
              <Typography sx={{ color: 'var(--text-1)', fontSize: 13 }}>{t('saveRefused.next')}</Typography>
            )}
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        {plan && sheetWritable(plan) && (
          <Button color="warning" variant="outlined" disabled={busy} data-testid="save-refused-write-sheet" onClick={() => void write()} sx={{ textTransform: 'none' }}>
            {t('saveRefused.sheetButton', { die: plan.die })}
          </Button>
        )}
        <Button variant="contained" autoFocus onClick={onClose} sx={{ textTransform: 'none' }}>{t('saveRefused.close')}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default SaveRefusedDialog;
