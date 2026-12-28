/** What the application draws around itself inside the chat's frame (lib/framed): one small link to AeroStator instead of the header and the
 *  menu, the notice for an action that opens in a tab of its own, and the page shown instead of a view the frame does not have. */
import React, { useEffect, useMemo, useState } from 'react';
import { Alert, Box, Button, CircularProgress, CssBaseline, IconButton, Snackbar, ThemeProvider, Tooltip, Typography } from '@mui/material';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import { useTranslation } from 'react-i18next';
import BackToListButton from './BackToListButton';
import { buildAppTheme, loadThemeMode } from '../../theme';
import { OWN_TAB_EVENT, ownTabHref, type OwnTabDetail } from '../../lib/framed';
import { getStoredUser } from '../../lib/localAuth';
import { sessionMoved } from '../../lib/embedPage';

/** A link to the page the frame shows now, in a tab of its own.  The address is read at the click: the page moves on without a render here. */
export const OwnTabButton: React.FC<{ label: string; variant?: 'text' | 'contained'; testId: string }> = ({ label, variant = 'text', testId }) => {
  const [href, setHref] = useState(ownTabHref);
  const refresh = () => setHref(ownTabHref());
  return (
    <Button size="small" variant={variant} component="a" href={href} target="_blank" rel="noopener" endIcon={<OpenInNewIcon />} data-testid={testId}
      onPointerEnter={refresh} onPointerDown={refresh} onFocus={refresh}
      onClick={(e: React.MouseEvent<HTMLAnchorElement>) => { e.currentTarget.href = ownTabHref(); }}
      sx={{ textTransform: 'none', whiteSpace: 'nowrap' }}>{label}</Button>
  );
};

/** The same link as a sign at the end of a page's own row; the line of FramedBar goes while it is shown (App: `:has`). */
export const OwnTabIcon: React.FC = () => {
  const { t } = useTranslation('common');
  const [href, setHref] = useState(ownTabHref);
  const refresh = () => setHref(ownTabHref());
  return (
    <Tooltip title={t('framed.openApp')}>
      <IconButton data-framed-open data-testid="framed-open-icon" component="a" href={href} target="_blank" rel="noopener" aria-label={t('framed.openApp')} color="primary"
        onPointerEnter={refresh} onPointerDown={refresh} onFocus={refresh}
        onClick={(e: React.MouseEvent<HTMLAnchorElement>) => { e.currentTarget.href = ownTabHref(); }} sx={{ flexShrink: 0 }}><OpenInNewIcon sx={{ fontSize: 18 }} /></IconButton>
    </Tooltip>
  );
};

/** The top line of a framed app: "Open in AeroStator" and, on a page reached from the project that has no arrow of its own, the way back. */
export const FramedBar: React.FC<{ onBack?: () => void }> = ({ onBack }) => {
  const { t } = useTranslation('common');
  return (
    <Box data-testid="framed-bar" sx={{ display: 'flex', alignItems: 'center', flexShrink: 0, px: 1, borderBottom: '1px solid', borderColor: 'divider', bgcolor: 'background.paper' }}>
      {onBack && <BackToListButton testId="framed-back" label={t('framed.back')} onClick={onBack} />}
      <Box sx={{ flex: 1 }} />
      <OwnTabButton label={t('framed.openApp')} testId="framed-open-app" />
    </Box>
  );
};

/** "This opens in a tab of its own", with the link: a refused action never moves the frame. */
export const FramedNotice: React.FC = () => {
  const { t } = useTranslation('common');
  const [href, setHref] = useState<string | null>(null);
  useEffect(() => {
    const on = (e: Event) => setHref((e as CustomEvent<OwnTabDetail>).detail?.href ?? ownTabHref());
    window.addEventListener(OWN_TAB_EVENT, on);
    return () => window.removeEventListener(OWN_TAB_EVENT, on);
  }, []);
  const close = () => setHref(null);
  return (
    <Snackbar open={href !== null} autoHideDuration={9000} onClose={(_, why) => { if (why !== 'clickaway') close(); }} anchorOrigin={{ vertical: 'top', horizontal: 'center' }}>
      <Alert severity="info" variant="filled" onClose={close} data-testid="framed-own-tab" sx={{ fontSize: 14, fontWeight: 600, alignItems: 'center' }}
        action={<Button size="small" color="inherit" component="a" href={href ?? '/'} target="_blank" rel="noopener" endIcon={<OpenInNewIcon />} onClick={close}
          sx={{ textTransform: 'none', whiteSpace: 'nowrap' }}>{t('framed.openApp')}</Button>}>
        {t('framed.ownTab')}
      </Alert>
    </Snackbar>
  );
};

const FramedMessage: React.FC<{ kind: 'signedOut' | 'closed' }> = ({ kind }) => {
  const { t } = useTranslation('common');
  return (
    <Box data-testid={`framed-${kind}`} sx={{ textAlign: 'center', p: 2 }}>
      <Typography sx={{ mb: 1.5 }}>{t(kind === 'signedOut' ? 'framed.signedOut' : 'framed.ownTab')}</Typography>
      <OwnTabButton variant="contained" label={t(kind === 'signedOut' ? 'framed.signIn' : 'framed.openApp')} testId="framed-page-open" />
    </Box>
  );
};

/** The body while the asked page is not (yet) one this account has: the account's memberships are still being read; if it never comes, the link. */
export const FramedWaiting: React.FC = () => {
  const [late, setLate] = useState(false);
  useEffect(() => { const id = setTimeout(() => setLate(true), 8000); return () => clearTimeout(id); }, []);
  return late ? <FramedMessage kind="closed" /> : <CircularProgress size={18} sx={{ m: 2 }} />;
};

/** The whole frame when there is nothing to show in it: signed out, or an address the frame does not have. */
export const FramedPage: React.FC<{ kind: 'signedOut' | 'closed' }> = ({ kind }) => {
  const theme = useMemo(() => buildAppTheme(loadThemeMode()), []);
  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <Box sx={{ minHeight: '100vh', display: 'grid', placeItems: 'center', bgcolor: 'var(--panel)', color: 'var(--text-0)' }}>
        <FramedMessage kind={kind} />
      </Box>
    </ThemeProvider>
  );
};

/** The frame follows this browser's session: signed in, out or over to another account in another tab, the frame starts again as that visitor. */
export function useFramedSession(framed: boolean, email: string | null | undefined): void {
  useEffect(() => {
    if (!framed) return;
    const check = () => { if (document.visibilityState !== 'hidden' && sessionMoved(email, getStoredUser()?.email)) window.location.reload(); };
    window.addEventListener('storage', check);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    return () => { window.removeEventListener('storage', check); window.removeEventListener('focus', check); document.removeEventListener('visibilitychange', check); };
  }, [framed, email]);
}
