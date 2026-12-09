import React from 'react';
import { Dialog, DialogTitle, DialogContent, DialogActions, Button, Box, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import type { SaveRefusal } from '../../lib/saveRefusal';

/** "Not saved": a refused motor save cannot be missed (owner 2026-12-09: a sweep point was applied, the Save was refused, the motor was left
 *  as if saved).  Says what happened, lists the differing keys and what to do next in our terms; no "save as new die" is offered here. */
const SaveRefusedDialog: React.FC<{ refusal: SaveRefusal | null; onClose: () => void }> = ({ refusal, onClose }) => {
  const { t } = useTranslation('common');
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
              <Box component="ul" data-testid="save-refused-diffs" sx={{ m: 0, pl: 2.5, color: 'var(--text-1)', fontSize: 13, fontFamily: 'monospace' }}>
                {refusal.diffs.map((x) => <li key={x}>{x}</li>)}
              </Box>
            )}
            {refusal.syncNote && (
              <Typography data-testid="save-refused-sync" sx={{ color: 'var(--text-1)', fontSize: 13 }}>{t('saveRefused.sync', { reason: refusal.syncNote })}</Typography>
            )}
            {refusal.kind !== 'other' && (
              <Typography sx={{ color: 'var(--text-1)', fontSize: 13 }}>{t('saveRefused.next')}</Typography>
            )}
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        <Button variant="contained" autoFocus onClick={onClose} sx={{ textTransform: 'none' }}>{t('saveRefused.close')}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default SaveRefusedDialog;
