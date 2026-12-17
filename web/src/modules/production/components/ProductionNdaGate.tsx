// The NDA gate of a production with the action in it (owner 2026-12-17: «все действия были очевидные»): no NDA yet = one line
// and the button that opens the online NDA on the spot; NDA signed but the applicant verification not complete = where the
// person stands (VerificationStatus: in progress / what we need, with the reply link), never "sign the NDA" again.
// Who passes the gate is unchanged: the server still answers 403 nda_required until model3d.can_download says yes.
import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import VerificationStatus from '../../../components/model3d/VerificationStatus';
import { parseAccess, type AccessInfo } from '../../../lib/verification';
import { ndaGateKind } from '../helpers';

// the NDA form (and the auth context behind it) loads on the first click, not with every production page
const NdaDialog = lazy(() => import('../../../components/model3d/NdaDialog'));

const API = ((import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '');

const ProductionNdaGate: React.FC<{ onSigned: () => void; testId?: string }> = ({ onSigned, testId = 'production-nda' }) => {
  const { t } = useTranslation('production');
  const [access, setAccess] = useState<AccessInfo | null>(null);
  const [open, setOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetch(`${API}/api/nda/mine`);
      const j = r.ok ? ((await r.json()) as { signed?: boolean; access?: unknown }) : null;
      const a = parseAccess(j?.access, false);
      setAccess(j?.signed === true ? { ...a, nda_signed: true } : a);
    } catch { setAccess(parseAccess(null, false)); }          // unknown = offer the NDA; the server decides anyway
  }, []);
  useEffect(() => { void load(); }, [load]);

  const kind = ndaGateKind(access);
  return (
    <>
      <Alert severity={kind === 'verification' ? 'info' : kind === 'denied' ? 'error' : 'warning'} data-testid={testId} data-kind={kind}
        sx={{ fontSize: 12.5, alignItems: 'center', '& .MuiAlert-message': { width: '100%' } }}>
        {kind === 'denied' && access ? (
          <VerificationStatus access={access} />
        ) : kind === 'verification' && access ? (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>{t('nda.signedChecking')} <HelpTip title={t('nda.signedCheckingTip')} /></Box>
            <VerificationStatus access={access} />
          </Box>
        ) : (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>{t('nda.required')} <HelpTip title={t('nda.requiredTip')} /></Box>
            {kind === 'sign' && (
              <Button size="small" variant="contained" onClick={() => setOpen(true)} data-testid={`${testId}-sign`} sx={{ textTransform: 'none' }}>
                {t('nda.sign')}
              </Button>
            )}
          </Box>
        )}
      </Alert>
      {open && <Suspense fallback={null}><NdaDialog open={open} onClose={() => setOpen(false)} onSigned={() => { void load(); onSigned(); }} /></Suspense>}
    </>
  );
};

export default ProductionNdaGate;
