/**
 * NotRecordedNotice - ONE visible line when a solve's result was NOT stored because of the take rule (owner 2026-11-30: a refused result must not be silent).
 * The server marks such an answer with `X-Not-Recorded: take_required | held_by | parked` (+ `X-Not-Recorded-Holder`); lib/apiAuth dispatches `result-not-recorded`.
 * "Result not stored: take the motor first" / "... the motor is held by <who>".  EN + zh-CN (common:notRecorded.*).
 */
import React, { useEffect, useState } from 'react';
import { Alert, Snackbar } from '@mui/material';
import { useTranslation } from 'react-i18next';

export const NOT_RECORDED_EVENT = 'result-not-recorded';

const NotRecordedNotice: React.FC = () => {
  const { t } = useTranslation('common');
  const [info, setInfo] = useState<{ code: string; holder: string } | null>(null);
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ code?: string; holder?: string }>).detail;
      if (d?.code) setInfo({ code: d.code, holder: d.holder ?? '' });
    };
    window.addEventListener(NOT_RECORDED_EVENT, on);
    return () => window.removeEventListener(NOT_RECORDED_EVENT, on);
  }, []);
  const text = info ? (info.code === 'held_by' ? t('notRecorded.held_by', { holder: info.holder || '?' }) : info.code === 'parked' ? t('notRecorded.parked') : t('notRecorded.take_required')) : '';
  return (
    <Snackbar open={info !== null} autoHideDuration={12000} onClose={() => setInfo(null)} anchorOrigin={{ vertical: 'top', horizontal: 'center' }}>
      <Alert severity="warning" variant="filled" data-testid="not-recorded" onClose={() => setInfo(null)} sx={{ fontSize: 14, fontWeight: 600, alignItems: 'center' }}>
        {text}
      </Alert>
    </Snackbar>
  );
};

export default NotRecordedNotice;
