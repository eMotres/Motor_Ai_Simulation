/** The framed application's breadcrumb, own-tab action, and access fallback. */
import React, { useEffect, useMemo, useState } from 'react';
import { Alert, Box, Button, CircularProgress, CssBaseline, IconButton, Snackbar, ThemeProvider, Tooltip, Typography } from '@mui/material';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import { useTranslation } from 'react-i18next';
import BackToListButton from './BackToListButton';
import { buildAppTheme, loadThemeMode } from '../../theme';
import { FRAME_HOST, FRAMED_PAGE_STATUS, OWN_TAB_EVENT, currentFramedPageStatus, ownTabHref, framedHeaderContext, framedReportPath, postFramedHeader, type FramedPageStatus, type OwnTabDetail } from '../../lib/framed';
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

/** The compact own-tab action in the shared panel header. */
export const OwnTabIcon: React.FC = () => {
  const { t } = useTranslation('common');
  const [href, setHref] = useState(ownTabHref);
  const refresh = () => setHref(ownTabHref());
  return (
    <Tooltip title={t('framed.openApp')}>
      <IconButton data-framed-open data-testid="framed-open-icon" component="a" href={href} target="_blank" rel="noopener" aria-label={t('framed.openApp')} color="primary" size="small"
        onPointerEnter={refresh} onPointerDown={refresh} onFocus={refresh}
        onClick={(e: React.MouseEvent<HTMLAnchorElement>) => { e.currentTarget.href = ownTabHref(); }} sx={{ flexShrink: 0, width: 32, height: 32 }}><OpenInNewIcon sx={{ fontSize: 18 }} /></IconButton>
    </Tooltip>
  );
};

/** Chat owns the tree wording and the right-hand controls; the application owns this row and its real menu. */
export const FramedTitle: React.FC<{ activeTab: string; routeEpoch: number; onContext: (width: number, ready: boolean, unavailable?: boolean) => void }> = ({ activeTab, routeEpoch, onContext }) => {
  const samePage = (a: string | null, b: string | null) => a?.replace(/\/model3d$/, '') === b?.replace(/\/model3d$/, '');
  const [path, setPath] = useState(() => framedReportPath(window.location.pathname));
  const [context, setContext] = useState<ReturnType<typeof framedHeaderContext>>(null);
  const [page, setPage] = useState<{ tab: string; path: string | null; status: FramedPageStatus } | null>(currentFramedPageStatus);
  useEffect(() => {
    const changed = () => setPath(framedReportPath(window.location.pathname));
    const status = (event: Event) => {
      const detail = (event as CustomEvent).detail;
      if (detail && ['development', 'production'].includes(detail.tab) && ['loading', 'ready', 'unavailable'].includes(detail.status)) setPage(detail);
    };
    window.addEventListener('framed-address', changed);
    window.addEventListener(FRAMED_PAGE_STATUS, status);
    setPage(currentFramedPageStatus());
    return () => { window.removeEventListener('framed-address', changed); window.removeEventListener(FRAMED_PAGE_STATUS, status); };
  }, []);
  useEffect(() => {
    setPath(framedReportPath(window.location.pathname));
    postFramedHeader(path, { request: true });
    const receive = (event: MessageEvent) => {
      if (event.origin === FRAME_HOST && event.source === window.parent && event.data?.aerostatorHeader === 1 && event.data?.probe === true) {
        postFramedHeader(path, { request: true });
        return;
      }
      const next = framedHeaderContext(event, path, window.parent);
      if (next) setContext(next);
    };
    window.addEventListener('message', receive);
    return () => window.removeEventListener('message', receive);
  }, [path, routeEpoch]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (page?.tab === activeTab && samePage(page.path, path) && page.status === 'unavailable') {
      onContext(context?.controlsWidth ?? 44, false, true);
      postFramedHeader(path, { ready: false, controlsWidth: context?.controlsWidth ?? 44 });
    }
  }, [page, activeTab, path, context, onContext]);
  useEffect(() => {
    if (!context || context.path !== path) return;
    if (activeTab !== 'compare' && (page?.tab !== activeTab || !samePage(page.path, path) || page.status !== 'ready')) return;
    const tabs = document.querySelector('[data-testid="panel-header"] [data-header-tabs]');
    if (!tabs) return;
    let announced = false;
    const check = () => {
      // Projects and productions claim the chat row only after their actual menu has mounted.
      if (activeTab !== 'compare' && !tabs.querySelector('[role="tablist"]')) {
        announced = false;
        return;
      }
      if (announced) return;
      announced = true;
      onContext(context.controlsWidth, true);
      requestAnimationFrame(() => {
        // the row has just become narrower: bring the open page's name back into sight
        const strip = tabs.querySelector<HTMLElement>('.MuiTabs-scroller'), chosen = strip?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
        if (strip && chosen) strip.scrollLeft = chosen.offsetLeft - Math.max(0, (strip.clientWidth - chosen.offsetWidth) / 2);
        const row = document.querySelector<HTMLElement>('[data-testid="panel-header"]');
        if (row?.getBoundingClientRect().height === 40 && Math.round(parseFloat(getComputedStyle(row).paddingRight)) === context.controlsWidth + 8 &&
            framedReportPath(window.location.pathname) === path && (activeTab === 'compare' || !!tabs.querySelector('[role="tablist"]')))
          postFramedHeader(path, { ready: true, controlsWidth: context.controlsWidth });
      });
    };
    check();
    const observer = new MutationObserver(check);
    observer.observe(tabs, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [context, path, activeTab, page, onContext]);
  const titles = context?.titles ?? [];
  return <Tooltip title={titles.join(' › ')}><Box data-testid="framed-project-path" sx={{ display: 'flex', minWidth: 0, overflow: 'hidden', whiteSpace: 'nowrap', fontSize: 13 }}>
    {titles.length > 1 && <><Box component="span" sx={{ minWidth: 12, overflow: 'hidden', textOverflow: 'ellipsis', opacity: .58, flex: '0 100 auto', direction: 'rtl', textAlign: 'left' }}><bdi dir="ltr">{titles.slice(0, -1).join(' › ')}</bdi></Box><Box component="span" aria-hidden="true" sx={{ flexShrink: 0, px: .25 }}>›</Box></>}
    {/* never shrinks with the path: a fraction of a pixel less already puts three dots into the name */}
    <Box component="strong" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', flex: '0 0 auto', maxWidth: titles.length > 1 ? 'calc(100% - 22px)' : '100%' }}>{titles.at(-1) ?? ''}</Box>
  </Box></Tooltip>;
};

export const FramedBack: React.FC<{ onClick: () => void }> = ({ onClick }) => {
  const { t } = useTranslation('common');
  const label = t('framed.back');
  return <><Box sx={{ display: { xs: 'none', sm: 'block' } }}><BackToListButton testId="framed-back" label={label} onClick={onClick} /></Box>
    <Tooltip title={label}><IconButton data-testid="framed-back-compact" aria-label={label} onClick={onClick} color="primary" sx={{ display: { xs: 'inline-flex', sm: 'none' }, width: 36, height: 36, flexShrink: 0 }}><ArrowBackIcon sx={{ fontSize: 20 }} /></IconButton></Tooltip></>;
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
