/**
 * ContextFollowNotice - one line at the top when the motor this browser remembered was renamed (the context follows it) or is gone
 * (lib/contextFollow dispatches `context-followed`).  EN + ZH in common:contextFollow.*.
 */
import React, { useEffect, useState } from 'react';
import { Alert, Snackbar } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { CONTEXT_FOLLOW_EVENT, type ContextNotice } from '../../lib/contextFollow';

const ContextFollowNotice: React.FC = () => {
  const { t } = useTranslation('common');
  const [notice, setNotice] = useState<ContextNotice | null>(null);
  useEffect(() => {
    const on = (e: Event) => { const d = (e as CustomEvent<ContextNotice>).detail; if (d?.from) setNotice(d); };
    window.addEventListener(CONTEXT_FOLLOW_EVENT, on);
    return () => window.removeEventListener(CONTEXT_FOLLOW_EVENT, on);
  }, []);
  return (
    <Snackbar open={notice !== null} autoHideDuration={12000} onClose={() => setNotice(null)} anchorOrigin={{ vertical: 'top', horizontal: 'center' }}>
      <Alert severity="info" variant="filled" onClose={() => setNotice(null)} sx={{ fontSize: 14, fontWeight: 600, alignItems: 'center' }}>
        {notice ? t(notice.kind === 'moved' ? 'contextFollow.moved' : 'contextFollow.gone', { from: notice.from, to: notice.to ?? '' }) : ''}
      </Alert>
    </Snackbar>
  );
};

export default ContextFollowNotice;
