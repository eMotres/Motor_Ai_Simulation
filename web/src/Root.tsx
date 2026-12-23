/**
 * Chooses what the page boots into.
 *
 *   - a signed-out visitor on a backend that enforces auth  -> `LandingShell`, which is in
 *     the first-load bundle and needs no engineering code;
 *   - anybody signed in, or a backend that does not enforce auth (the local dev server)
 *     -> `App`, the whole workspace, as a LAZY chunk;
 *   - /embed/project/<id> -> the read-only project page for the chat's frame, signed in or not;
 *   - inside the chat's frame (lib/framed) -> the same workspace on the addresses the frame has, else one sentence with a link;
 *   - /agent-consent, /preferences and the legal texts (/terms, /privacy, /platform-agreement) -> their own small pages, also lazy.
 *
 * Why: the workspace pulls three.js, recharts, the flow editor, the FEM viewers and the
 * admin tools (~1.2 MB gzip).  A first-time visitor in mainland China on a slow
 * cross-border link used to wait for all of it before the landing could even mount.
 * `App` itself is unchanged and still draws its own landing for the one case it can meet
 * one (a sign-out while it is mounted is handled here: `user` becomes null, `Root` swaps
 * back to the shell).
 */
import React, { Suspense, lazy, useEffect } from 'react';
import { useAuth } from './contexts/AuthContext';
import { isPreferencesPath } from './lib/commPrefsLogic';
import { matchLegalPage } from './lib/legalLogic';
import LandingShell from './components/landing/LandingShell';
import { showsLandingShell } from './lib/rootGate';
import { watchChunkImport } from './lib/chunkReload';
import { resolveSchemasRoute } from './lib/schemasRoute';
import { parseAppLink } from './lib/appLink';
import { embedProjectId, isEmbedPath } from './lib/embedPage';
import { framedAddress, isFramed } from './lib/framed';
import { FramedPage, useFramedSession } from './components/common/FramedShell';
import AgreementHost from './components/agreement/AgreementHost';
import TermsUpdateLine from './components/auth/TermsUpdateLine';

const App = lazy(watchChunkImport(() => import('./App')));
const OAuthConsent = lazy(watchChunkImport(() => import('./components/auth/OAuthConsent')));
const CommPrefsPage = lazy(watchChunkImport(() => import('./components/auth/CommPrefsPage')));
// the Terms of Use, Privacy Policy and Platform Agreement, read-only, readable signed out (/terms, /privacy, /platform-agreement, also under /zh-cn/)
// How to read a MOTRES motor name (owner 2026-11-16): public, signed out too (/motor-names, /zh-cn/motor-names)
const MotorNamesPage = lazy(watchChunkImport(() => import('./components/help/MotorNamesPage')));
const LegalPage = lazy(watchChunkImport(() => import('./components/auth/LegalPage')));
// the door behind a shared production-documents link: asks the server whether the caller is a member before the workspace opens
const ShareLinkEntry = lazy(watchChunkImport(() => import('./modules/production/components/ShareLinkEntry')));

// one project, read-only, for the frame beside the chat (/embed/project/<id>, owner 2026-12-23)
const ProjectEmbed = lazy(watchChunkImport(() => import('./modules/development/components/ProjectEmbed')));

const Loading: React.FC = () => (
  <div role="status" aria-live="polite" style={{
    minHeight: '100vh', display: 'grid', placeItems: 'center', fontFamily: 'Inter, system-ui, sans-serif',
    color: '#44443f', background: '#f7f6f3',
  }}>
    <span>AeroStator Core…</span>
  </div>
);

const Root: React.FC = () => {
  const { user, resolved, enforced } = useAuth();
  const path = window.location.pathname;
  // read ONCE: the Production page rewrites the address bar later, and the tree must not change shape (that would remount App)
  const [entryLink] = React.useState(() => {
    const l = parseAppLink(window.location.pathname, window.location.search);
    return l && l.kind === 'production' ? { die: l.die, config: l.config } : null;   // any tab of a production passes the door
  });
  // Inside the chat's frame: decided ONCE, like the entry link (the pages rewrite the address later)
  const [framed] = React.useState(isFramed);
  const [frameClosed] = React.useState(() => isFramed() && !isEmbedPath(window.location.pathname) && !framedAddress(window.location.pathname, window.location.search));
  useFramedSession(framed && !isEmbedPath(path), user?.email);
  useEffect(() => {
    const route = resolveSchemasRoute(window.location.href);
    if (route.redirected) window.history.replaceState(null, '', route.href);
  }, []);
  if (frameClosed) return <FramedPage kind="closed" />;
  // OAuth consent for MCP connectors (docs/MCP_2026-09-28.md) and the communication
  // preferences (mailed link, account menu) are pages of their own.
  if (path === '/agent-consent') return <Suspense fallback={<Loading />}><OAuthConsent /></Suspense>;
  if (isPreferencesPath(path)) return <Suspense fallback={<Loading />}><CommPrefsPage /></Suspense>;
  const legalKind = matchLegalPage(path);
  if (legalKind) return <Suspense fallback={<Loading />}><LegalPage kind={legalKind} /></Suspense>;
  if (/^(?:\/zh-cn)?\/motor-names\/?$/i.test(path)) return <Suspense fallback={<Loading />}><MotorNamesPage /></Suspense>;
  if (isEmbedPath(path)) return <Suspense fallback={<Loading />}><ProjectEmbed projectId={embedProjectId(path)} /></Suspense>;
  if (showsLandingShell(!!user, resolved, enforced)) return framed ? <FramedPage kind="signedOut" /> : <LandingShell />;
  // A link to a production page or one of its tabs (owner 2026-10-19, 2026-10-26): the link grants nothing, the server decides (a stranger gets a
  // one-line "request access" page with no names).  A signed-out visitor got the landing above, with the sign-in dialog open.
  const shareLink = user ? entryLink : null;
  if (shareLink) {
    return (
      <Suspense fallback={<Loading />}>
        <ShareLinkEntry link={shareLink}><Suspense fallback={<Loading />}><App /></Suspense></ShareLinkEntry>
        {!framed && <AgreementHost />}
        {!framed && <TermsUpdateLine />}
      </Suspense>
    );
  }
  return <><Suspense fallback={<Loading />}><App /></Suspense>{!framed && <><AgreementHost /><TermsUpdateLine /></>}</>;
};

export default Root;
