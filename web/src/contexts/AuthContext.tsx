// Auth context — self-hosted sessions (Google Identity Services or
// email/password → our HS256 token, lib/localAuth.ts). Firebase is gone.
// Roles are ALWAYS resolved server-side via /api/me; nothing client-side is
// trusted for authorization.
import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import Snackbar from '@mui/material/Snackbar';
import Alert from '@mui/material/Alert';
import { AUTH_IDLE_EVENT, installFetchAuth, isIdleClosedToken, setTokenGetter } from '../lib/apiAuth';
import {
  clearSession, getStoredToken, getStoredUser, isGisLoaded, loadGis, storeSession,
  setSessionRole, serverLogout, updateToken, GOOGLE_CLIENT_ID, type SessionUser,
} from '../lib/localAuth';
import LoginDialog from '../components/auth/LoginDialog';
import IdleSignedOutNotice from '../components/auth/IdleSignedOutNotice';
import { pendingEmailLink, requestedAuthMode } from '../lib/localAuth';
import { meFailureAction, meResponseUsable, meRetryDelayMs } from '../lib/authFallback';
import { addressAfterSignIn, isAppLinkPath, rememberReturnTo, takeReturnTo } from '../lib/appLink';
import { isFramed, offerOwnTab } from '../lib/framed';
import { isEmbedPath } from '../lib/embedPage';
import { applyLandingMotor } from '../lib/landingMotorApply';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;

// Install the fetch interceptor at MODULE LOAD, not in an effect: React runs
// child effects BEFORE the provider's, so a panel's first fetch fired from its
// own mount effect would go out WITHOUT the Bearer header and 401 on gated
// endpoints (seen live: the field view hit "your_role: anon" while signed in
// as admin).  The token getter reads localStorage synchronously — no state to
// wait for.
installFetchAuth();
setTokenGetter(async () => getStoredToken());

/** Minimal signed-in user shape (Firebase's User replaced). uid === email. */
export interface AuthUser {
  uid: string;
  email: string;
  displayName: string;
  photoURL?: string;
}

export interface SignInOptions {
  mode?: 'signin' | 'register';
  /** Which sign-in method the dialog opens on (default: e-mail for Chinese browsers,
   *  Google elsewhere when a client id is configured). */
  tab?: 'google' | 'email';
  returnTo?: string;
}

export interface AuthState {
  user: AuthUser | null;
  loading: boolean;
  /** Auth system availability — always true now (self-hosted). */
  enabled: boolean;
  /** Role resolved from the backend (anon/user/admin). */
  role: string;
  /** True when the signed-in account is an admin (or local dev). Gates the admin UI. */
  isAdmin: boolean;
  /** True when the backend enforces auth (production). When false, role restrictions are off. */
  enforced: boolean;
  /** The motor (die + configuration) an admin chose for this account: Configure
   *  opens on it until the user has a choice of his own.  null = none set. */
  defaultMotor: { die: string; config: string } | null;
  /** May this session START a calculation?  From `/api/me` `canSolve`: false for a non-admin while the server setting
   *  MOTRES_SOLVE_ADMIN_ONLY is on (the default, owner 2026-11-04).  Run / Solve buttons are disabled with one tooltip
   *  (components/common/SolveGate); the server refuses the call anyway.  True until `/api/me` says otherwise. */
  canSolve: boolean;
  /** Which provider answers the in-app help chat right now (from `/api/me`; the kind only, never a key).  The chat shows a notice
   *  above its input when it is Gemini (free tier: Google may use the messages). */
  supportProvider: 'gemini' | 'anthropic' | 'none';
  /** Has `/api/me` ANSWERED yet?
   *
   *  `enforced` starts false, so before the first answer every consumer reads
   *  "this backend does not enforce auth" — which for ~100 ms makes an
   *  anonymous visitor to a CLOSED server look signed in.  That window is what
   *  fired the geometry and schema probes at a door that 401s them, red in the
   *  console of the very first page a visitor sees (live, 2026-09-16).  Wait on
   *  this before acting on `enforced`; a restored session (`user`) needs no
   *  wait, so nothing about a signed-in boot changes. */
  resolved: boolean;
  /** Opens the sign-in dialog (Google button + email/password); `mode:
   *  'register'` opens it on "Create account", `returnTo` carries an OAuth
   *  consent page through the sign-up and its confirmation mail. */
  signIn: (opts?: SignInOptions) => Promise<void>;
  logout: () => Promise<void>;
  /** The account has no usable name (empty, or its address).  Informational only: nothing blocks or pops up on it (owner 2026-12-03); the name is set in the account menu. */
  needsName: boolean;
  /** Set the signed-in person's own name (PATCH /api/me/name); rejects with the server's text. */
  setMyName: (name: string) => Promise<void>;
  /** Our backend token (null if signed out). */
  getToken: () => Promise<string | null>;
}

const AuthCtx = createContext<AuthState>({
  user: null, loading: false, enabled: true, role: 'anon', isAdmin: false, enforced: false,
  defaultMotor: null, canSolve: true, supportProvider: 'none', resolved: false,
  signIn: async () => {}, logout: async () => {}, needsName: false, setMyName: async () => {}, getToken: async () => null,
});

export const useAuth = () => useContext(AuthCtx);
/** The context itself, for a test that renders a page as a given role. */
export { AuthCtx };

/** May we call an `/api/*` route that a closed server gates?
 *
 *  Pure, and exported for the node test.  Two conditions, in this order:
 *    • `/api/me` must have ANSWERED — `enforced` starts false, so before the
 *      answer every caller reads "this backend does not enforce auth" and
 *      fires at a door that 401s it.  A RESTORED session (`hasUser`, read
 *      synchronously from localStorage) never waits, so a signed-in boot is
 *      byte for byte what it was.
 *    • and the visitor must be signed in — unless the backend does not
 *      enforce auth at all (the local dev server), where everything is open.
 *
 *  This is the same test `App` applies to the geometry/schema probes
 *  (`!authPending && signedIn`), in one place, for the hooks that fire from
 *  their own mount effect and cannot see App's locals. */
export function apiReady(resolved: boolean, hasUser: boolean, enforced: boolean): boolean {
  if (!resolved && !hasUser) return false;
  return !enforced || hasUser;
}

/** Hook form of `apiReady` — gate every boot-time fetch on it. */
export function useApiReady(): boolean {
  const { user, enforced, resolved } = useAuth();
  return apiReady(resolved, !!user, enforced);
}

function toAuthUser(u: SessionUser | null): AuthUser | null {
  if (!u || !u.email) return null;
  return { uid: u.email, email: u.email, displayName: u.name || u.email, photoURL: u.picture };
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<AuthUser | null>(() => toAuthUser(getStoredUser()));
  // the page inside another site's frame has its own sign-in link (a new tab): no dialog and no notice there
  const [embedded] = useState<boolean>(() => isEmbedPath(window.location.pathname));
  // The session restores synchronously from localStorage — nothing to wait for.
  const loading = false;
  const [role, setRole] = useState<string>('anon');
  const [isAdmin, setIsAdmin] = useState<boolean>(false);
  const [enforced, setEnforced] = useState<boolean>(false);
  const [defaultMotor, setDefaultMotor] = useState<{ die: string; config: string } | null>(null);
  const [supportProvider, setSupportProvider] = useState<'gemini' | 'anthropic' | 'none'>('none');
  const [canSolve, setCanSolve] = useState<boolean>(true);
  const [needsName, setNeedsName] = useState<boolean>(false);
  // Flipped by the first /api/me answer we actually APPLY — never by the
  // store-busy or provisional paths, both of which come back in a moment.
  const [resolved, setResolved] = useState<boolean>(false);
  // A mailed ?verify= / ?reset= link opens the dialog, which consumes it; so
  // does ?signup=1 / ?signin=1 (the links the MCP discovery tools hand out).
  const [loginOpen, setLoginOpen] = useState<boolean>(
    () => !embedded && !isFramed() && (pendingEmailLink() !== null || (requestedAuthMode() !== null && !getStoredUser())));
  const [loginOpts, setLoginOpts] = useState<SignInOptions>(
    () => ({ mode: requestedAuthMode() ?? 'signin' }));
  // A link to a page of the app (a production or one of its tabs, a development project, a motor step - the links in the activity
  // e-mails) opened while signed out: the sign-in dialog opens at once ON that URL (the address bar is never touched), so signing in -
  // by Google or by e-mail and password - or registering and confirming the mail ends on the page.  The canonical target is also
  // remembered for this tab (appLink.ts) in case the address bar loses it on the way.  Once per page load; a visitor who closes
  // the dialog is not asked again.
  const shareDialogShown = React.useRef(false);
  useEffect(() => {
    if (shareDialogShown.current || !resolved || user || !enforced) return;
    if (isFramed()) return;                                            // signing in happens in a tab of its own (components/common/FramedShell)
    if (!isAppLinkPath(window.location.pathname, window.location.search)) return;
    try { rememberReturnTo(window.sessionStorage, window.location.pathname, window.location.search); } catch { /* storage blocked */ }
    shareDialogShown.current = true;
    setLoginOpts({ mode: 'signin' });
    setLoginOpen(true);
  }, [resolved, user, enforced]);
  // One short amber line when the backend could not READ its own auth store —
  // the session is kept and retried, so the user needs to know only that the
  // pause is ours and temporary.
  const [storeBusy, setStoreBusy] = useState(false);
  // One short line when the server closed the session for idling (30 min without use, sessions.py).
  const [idleClosed, setIdleClosed] = useState(false);

  // Ask the backend who we are (the fetch interceptor attaches the token).
  // Also our expiry check: a token the backend SAW and refused (expired / user
  // disabled / secret rotated) signs the session out — see the flags below.
  const loadRoleRef = React.useRef<(() => Promise<void>) | null>(null);
  const meFailuresRef = React.useRef(0);
  const loadRole = useCallback(async () => {
    const requestedToken = getStoredToken();
    try {
      // A hung request is a failure too (a cross-border link can stall for minutes).
      const j = await fetch(`${API}/api/me`, { signal: typeof AbortSignal !== 'undefined' && 'timeout' in AbortSignal ? AbortSignal.timeout(15_000) : undefined }).then((r) => {
        if (!meResponseUsable(r.status)) throw new Error(`/api/me ${r.status}`);
        return r.json();
      });
      // A response for a session cleared by idle handling, or replaced by a
      // fresh sign-in, must not restore its role or renewed token.
      if (getStoredToken() !== requestedToken) return;
      meFailuresRef.current = 0;
      // The backend could not READ users.json / .sessions.json / .auth_secret
      // (a Windows file lock during the atomic replace, an antivirus hold).
      // It never verified our token, so it cannot have rejected it: KEEP the
      // session and come back in 5 s.  Treating this as an expiry is how a
      // valid session could be wiped by a 40 ms file lock.
      if (j.authError === 'store_unavailable') {
        setStoreBusy(true);
        setTimeout(() => { void loadRoleRef.current?.(); }, 5000);
        return;
      }
      setStoreBusy(false);
      // A PROVISIONAL answer — anonymous, but our token was never presented
      // (the mount-time race described below) — must not be applied: doing so
      // set role=anon / enforced=true for the ~1.5 s until the retry, the
      // App's tab guard saw fullUI=false in that window and threw the user
      // off Simulation / Sweep / Geometry onto Compare on EVERY full reload
      // (user 2026-09-13: "why does the tab detach?").  Keep the last known
      // role and let the retry below settle it.
      const _stored0 = getStoredToken();
      const _provisional = _stored0 && !j.email && j.tokenRejected !== true
        && j.tokenPresented !== true;
      if (_provisional) {
        setTimeout(() => { void loadRoleRef.current?.(); }, 1500);
        return;
      }
      setRole(j.role ?? 'anon'); setIsAdmin(Boolean(j.isAdmin)); setEnforced(Boolean(j.enforced));
      setDefaultMotor(j.defaultMotor && j.defaultMotor.die && j.defaultMotor.config
        ? { die: String(j.defaultMotor.die), config: String(j.defaultMotor.config) } : null);
      setCanSolve(j.canSolve !== false);
      setNeedsName(Boolean(j.email) && j.needsName === true);
      if (j.email && typeof j.name === 'string' && j.name) setUser((u) => (u && u.displayName !== j.name ? { ...u, displayName: j.name } : u));
      setSupportProvider(j.supportProvider === 'gemini' || j.supportProvider === 'anthropic' ? j.supportProvider : 'none');
      setResolved(true);
      setSessionRole({ isAdmin: Boolean(j.isAdmin), enforced: Boolean(j.enforced) });
      // Sliding renewal: inside the last 7 days the backend hands back a fresh
      // 30-day token for the SAME session. Swap it in silently.
      if (typeof j.renewedToken === 'string' && j.renewedToken) updateToken(j.renewedToken);
      // Drop the stored session ONLY when the server says it SAW our token and
      // refused it (expired / revoked / account gone).  An answer that is
      // merely anonymous means the request went out without the header — a
      // client-side race, not an expiry — and wiping the session there is what
      // made the login "keep expiring" (2026-08-21).  Older backends send
      // neither flag: fall back to the old test so nothing regresses.
      const stored = getStoredToken();
      const rejected = j.tokenRejected === true
        || (j.tokenRejected === undefined && j.tokenPresented === undefined && stored && !j.email);
      if (stored && rejected) {
        clearSession(String(j.authError ?? 'rejected'), j); setUser(null);
        if (j.authError === 'idle_timeout') setIdleClosed(true);
      }
      else if (stored && !j.email) {
        // eslint-disable-next-line no-console
        console.warn('[auth] /api/me answered anonymous but our token was not '
          + 'presented — keeping the session; retrying role resolution.');
        setTimeout(() => { void loadRoleRef.current?.(); }, 1500);
      }
    } catch {
      // COULD NOT ASK is not "not enforced" (lib/authFallback.ts): only a dev build falls
      // back to Local Mode.  A production build stays unresolved - the signed-out visitor
      // keeps the landing, a restored session keeps its restored user - and asks again.
      if (meFailureAction(import.meta.env.DEV) === 'local-mode') {
        setRole('anon'); setIsAdmin(false); setEnforced(false); setResolved(true);
      } else {
        const wait = meRetryDelayMs(meFailuresRef.current++);
        setTimeout(() => { void loadRoleRef.current?.(); }, wait);
      }
    }
  }, []);
  loadRoleRef.current = loadRole;

  useEffect(() => {
    void loadRole();
  }, [loadRole]);

  // Any answer carrying X-Auth-Reason: idle_timeout for the CURRENT token (lib/apiAuth.ts) ends the session the
  // way a normal sign-out does (token + user forgotten, nothing else wiped) and shows one line with a Sign in button.
  useEffect(() => {
    const onIdle = () => {
      const token = getStoredToken();
      if (!isIdleClosedToken(token)) return;
      clearSession('idle_timeout');
      setUser(null);
      setRole('anon');
      setIsAdmin(false);
      setDefaultMotor(null);
      setIdleClosed(true);
      void loadRoleRef.current?.();
    };
    window.addEventListener(AUTH_IDLE_EVENT, onIdle);
    // The interceptor installs at module load and can receive an answer before
    // this effect mounts. Consume that pending close when the provider appears.
    onIdle();
    return () => window.removeEventListener(AUTH_IDLE_EVENT, onIdle);
  }, []);

  const onSignedIn = useCallback((token: string, u: SessionUser) => {
    storeSession(token, u);
    // Put the remembered page back in the address bar BEFORE the workspace mounts (it reads the link at boot) when the bar no
    // longer holds one; same-origin app paths only (appLink.safeReturnTarget).
    try {
      const restore = addressAfterSignIn(window.location.pathname, window.location.search, takeReturnTo(window.sessionStorage));
      if (restore) window.history.replaceState(null, '', restore);
    } catch { /* storage or history blocked: the address bar carries the link */ }
    // "Open in Configure" on a landing motor card: pass the choice on before the workspace boots
    applyLandingMotor(u.email);
    setUser(toAuthUser(u));
    setLoginOpen(false);
    setIdleClosed(false);
    void loadRole();
  }, [loadRole]);

  const signIn = useCallback(async (opts?: SignInOptions) => {
    if (isFramed()) { offerOwnTab(); return; }
    setLoginOpts({ mode: opts?.mode ?? 'signin', tab: opts?.tab, returnTo: opts?.returnTo });
    setLoginOpen(true);
  }, []);

  const logout = useCallback(async () => {
    // Revoke server-side FIRST, while we still hold the token: a copy of it
    // must stop working the moment the user signs out.
    await serverLogout();
    clearSession('user_signed_out');
    setUser(null);
    if (GOOGLE_CLIENT_ID && isGisLoaded()) {
      // Stop Google from silently re-selecting this account next time.  Only if
      // the script is already on the page: logging out must never fetch it.
      try { (await loadGis()).disableAutoSelect(); } catch { /* not loaded — fine */ }
    }
    void loadRole();
  }, [loadRole]);

  const setMyName = useCallback(async (name: string) => {
    const r = await fetch(`${API}/api/me/name`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
    if (!r.ok) {
      let detail = `HTTP ${r.status}`;
      try { const j = await r.json(); if (typeof j?.detail === 'string') detail = j.detail; } catch { /* keep the status */ }
      throw new Error(detail);
    }
    const j = await r.json();
    const saved = String(j.name ?? name);
    setNeedsName(false);
    setUser((u) => (u ? { ...u, displayName: saved } : u));
    const stored = getStoredUser(); const token = getStoredToken();
    if (stored && token) storeSession(token, { ...stored, name: saved });
  }, []);

  const getToken = useCallback(async () => getStoredToken(), []);

  return (
    <AuthCtx.Provider value={{ user, loading, enabled: true, role, isAdmin, enforced, defaultMotor, canSolve, supportProvider, resolved, signIn, logout, needsName, setMyName, getToken }}>
      {children}
      <LoginDialog open={loginOpen} onClose={() => setLoginOpen(false)} onSignedIn={onSignedIn}
        initialMode={loginOpts.mode} initialTab={loginOpts.tab} returnTo={loginOpts.returnTo} />
      <IdleSignedOutNotice open={idleClosed && !user && !embedded && !isFramed()} onClose={() => setIdleClosed(false)}
        onSignIn={() => { setIdleClosed(false); void signIn(); }} />
      <Snackbar open={storeBusy} anchorOrigin={{ vertical: 'bottom', horizontal: 'left' }}>
        <Alert severity="warning" variant="outlined" sx={{ fontSize: 12, py: 0.25 }}>
          Auth store busy — retrying, your session is kept.
        </Alert>
      </Snackbar>
    </AuthCtx.Provider>
  );
};
