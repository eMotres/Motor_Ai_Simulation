/** A link that names a motor: says that it is being opened, or in one sentence why it was not (lib/openLinkedMotor). */
import React, { useSyncExternalStore } from 'react';
import { Button, CircularProgress, Dialog, DialogActions, DialogContent } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { linkedMotorState, setLinkedMotor, subscribeLinkedMotor } from '../../lib/linkedMotor';

const LinkedMotorDialog: React.FC = () => {
  const { t } = useTranslation('common');
  const s = useSyncExternalStore(subscribeLinkedMotor, linkedMotorState, linkedMotorState), opening = s.status === 'opening';
  if (s.status === 'idle') return null;
  const close = () => { if (!opening) setLinkedMotor('idle'); };
  return (
    <Dialog open onClose={close} maxWidth="xs" fullWidth data-testid="linked-motor" sx={{ zIndex: 1250 }}>
      <DialogContent role={opening ? 'status' : 'alert'} sx={{ display: 'flex', alignItems: 'center', gap: 1.5, fontSize: 14, overflowWrap: 'anywhere' }}>
        {opening && <CircularProgress size={18} sx={{ flexShrink: 0 }} />}
        <span>{t(`linkedMotor.${s.status}`, { motor: `${s.die} / ${s.config}`, reason: s.reason })}</span>
      </DialogContent>
      {!opening && <DialogActions><Button variant="contained" size="small" onClick={close}>{t('linkedMotor.close')}</Button></DialogActions>}
    </Dialog>
  );
};
export default LinkedMotorDialog;
