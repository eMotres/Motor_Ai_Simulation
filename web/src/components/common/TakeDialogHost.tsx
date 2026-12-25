// The one "Take this motor" step of the editor's Save (owner 2026-11-30: the same rule and the same interface for people and agents).
// A save into an existing catalogue motor is refused with `take_required`; the strip asks (lib/takes.askTake), this host shows the question - what
// the take is for - takes the motor through POST /api/take and answers the strip, which repeats its save with the take id on it.
import React, { useCallback, useEffect, useState } from 'react';
import { Button, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { TAKE_ASK_EVENT, takeMotor } from '../../lib/takes';

interface Ask { die: string; config: string; resolve: (ok: boolean) => void }

const TakeDialogHost: React.FC = () => {
  const { t } = useTranslation('common');
  const [ask, setAsk] = useState<Ask | null>(null);
  const [purpose, setPurpose] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [replace, setReplace] = useState(false);
  const [overParked, setOverParked] = useState(false);

  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<Ask>).detail;
      if (!d) return;
      setAsk(d); setPurpose(''); setError(null); setReplace(false); setOverParked(false);
    };
    window.addEventListener(TAKE_ASK_EVENT, on);
    return () => window.removeEventListener(TAKE_ASK_EVENT, on);
  }, []);

  const close = useCallback((ok: boolean) => { ask?.resolve(ok); setAsk(null); }, [ask]);

  const take = useCallback(async () => {
    if (!ask) return;
    setBusy(true); setError(null);
    try {
      await takeMotor(ask.die, ask.config, purpose.trim(), replace, overParked);
      close(true);
    } catch (e) {
      const err = e as Error & { code?: string };
      if (err.code === 'unsaved_work') setReplace(true);
      if (err.code === 'parked') setOverParked(true);
      setError(err.message);
    } finally { setBusy(false); }
  }, [ask, purpose, replace, overParked, close]);

  return (
    <Dialog open={!!ask} onClose={() => !busy && close(false)} maxWidth="xs" fullWidth>
      <DialogTitle>{t('take.title', { defaultValue: 'Take this motor' })}</DialogTitle>
      <DialogContent>
        <Typography sx={{ fontSize: 13, mb: 1.5 }}>{ask ? `${ask.die} / ${ask.config}` : ''}</Typography>
        <TextField autoFocus fullWidth size="small" value={purpose} onChange={(e) => setPurpose(e.target.value)}
          label={t('take.purpose', { defaultValue: 'What for' })} disabled={busy} />
        {error && <Typography role="alert" sx={{ color: '#ef4444', fontSize: 13, mt: 1.5 }}>{error}</Typography>}
      </DialogContent>
      <DialogActions>
        <Button onClick={() => close(false)} disabled={busy}>{t('take.cancel', { defaultValue: 'Cancel' })}</Button>
        <Button variant="contained" onClick={() => void take()} disabled={busy || !purpose.trim()}>
          {replace ? t('take.replace', { defaultValue: 'Replace my work and take' }) : overParked ? t('take.overParked', { defaultValue: 'Take it all the same' }) : t('take.take', { defaultValue: 'Take' })}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default TakeDialogHost;
