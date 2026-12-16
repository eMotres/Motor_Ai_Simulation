import React, { useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';

/** "What is your name?" (owner 2026-12-03: the account name is mandatory).  `required`: an account that has none must give it before going on - the window cannot
 *  be closed, only the account can be left (Sign out).  Otherwise it is the "Change name" window of the account menu. */
const NameDialog: React.FC<{ open: boolean; required?: boolean; current?: string; onSave: (name: string) => Promise<void>; onClose?: () => void; onSignOut?: () => void }> =
  ({ open, required, current = '', onSave, onClose, onSignOut }) => {
    const { t } = useTranslation('common');
    const [name, setName] = useState(current);
    const [err, setErr] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);
    const bad = !name.trim() || name.includes('@');
    const save = async () => {
      if (bad || busy) return;
      setBusy(true); setErr(null);
      try { await onSave(name.trim()); onClose?.(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
    };
    return (
      <Dialog open={open} onClose={required ? undefined : onClose} disableEscapeKeyDown={required} fullWidth maxWidth="xs">
        <DialogTitle>{t('name.title')}</DialogTitle>
        <DialogContent>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, pt: 0.5 }}>
            <Typography sx={{ fontSize: 13, color: 'var(--text-2)' }}>{t('name.lead')}</Typography>
            <TextField autoFocus size="small" fullWidth label={t('name.label')} value={name} inputProps={{ maxLength: 80, autoComplete: 'name' }}
              error={name.includes('@')} onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); void save(); } }} />
            {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
          </Box>
        </DialogContent>
        <DialogActions>
          {required && onSignOut && <Button size="small" sx={{ textTransform: 'none' }} onClick={onSignOut}>{t('account.signOut')}</Button>}
          {!required && onClose && <Button size="small" sx={{ textTransform: 'none' }} onClick={onClose}>{t('name.cancel')}</Button>}
          <Button size="small" variant="contained" sx={{ textTransform: 'none' }} disabled={bad || busy} onClick={() => void save()}>{t('name.save')}</Button>
        </DialogActions>
      </Dialog>
    );
  };

export default NameDialog;
