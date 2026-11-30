// One quiet line under the strip while this browser holds a take: which motor, what for, and the release (a discard: the catalogue is untouched).
import React, { useEffect, useState } from 'react';
import { Box, Button, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { readTake, releaseTake, TAKE_CHANGED_EVENT, type StoredTake } from '../../lib/takes';

const TakeChip: React.FC = () => {
  const { t } = useTranslation('common');
  const [take, setTake] = useState<StoredTake | null>(() => readTake());
  useEffect(() => {
    const on = () => setTake(readTake());
    window.addEventListener(TAKE_CHANGED_EVENT, on);
    return () => window.removeEventListener(TAKE_CHANGED_EVENT, on);
  }, []);
  if (!take) return null;
  return (
    <Box data-testid="take-chip" sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 2, py: 0.25 }}>
      <Tooltip title={take.purpose || ''}>
        <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{t('take.held', { defaultValue: 'Taken' })}: {take.die} / {take.config}</Typography>
      </Tooltip>
      <Button size="small" onClick={() => { if (window.confirm(t('take.discardConfirm', { defaultValue: 'Discard the working copy of {motor}? Everything edited and computed in it is lost; the catalogue is not changed.', motor: `${take.die} / ${take.config}` }))) void releaseTake(); }}>{t('take.release', { defaultValue: 'Release' })}</Button>
    </Box>
  );
};

export default TakeChip;
