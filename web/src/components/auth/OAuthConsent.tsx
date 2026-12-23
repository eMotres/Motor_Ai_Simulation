// OAuth consent page for MCP connectors (Stage 2, docs/MCP_2026-09-28.md).
// /oauth/authorize (API) redirects here with ?request=<id>; the signed-in owner
// sees the client name + scopes and approves or denies.  The API answers with
// the client's redirect URL (code or access_denied) and the browser goes there.
// One of OUR applications (OpenID Connect, docs/OPENID_CONNECT.md) asks only who signs in: no consent, the page signs the person in and goes on.
import React, { useEffect, useState } from 'react';
import { Box, Button, Paper, Typography, Chip, Alert, CircularProgress, Checkbox } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { useAuth } from '../../contexts/AuthContext';
import { getSessionSid, getStoredToken } from '../../lib/localAuth';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001').replace(/\/$/, '');

const SCOPE_TEXT: Record<string, string> = {
  'catalog:read': 'Read the materials and dies catalog',
  'machines:read': 'Read your machines and their saved results',
  'designs:write': 'Create draft machines in your workspace (never your saved motors or open machine)',
  simulate: 'Queue simulations of those drafts in your job queue (daily fair-use limit)',
  'projects:read': 'Read the specification form and your own development projects',
  'projects:write': 'Open development projects in your name and fill their specification; a submission waits for you to confirm it',
  'projects:submit': 'Submit and confirm for you without asking first (specification submit, order placement, acknowledgements); never commercial terms or agreements',
  'productions:read': 'Read what you still have to confirm in your productions (files and changes); never answers for you',
};
const WRITE_SCOPES = ['designs:write', 'simulate', 'projects:write', 'projects:submit'];
/** submit delegation: never ticked by default; shown but not grantable while the server has it off */
const SUBMIT_SCOPE = 'projects:submit';
const SUBMIT_OFF = 'Not available yet: this agent will prepare submissions and you confirm them in AeroStator.';

interface Req {
  client_name: string; client_uri?: string | null; redirect_host: string; scopes: string[]; account: string;
  scope_descriptions?: Record<string, string>;
  /** may projects:submit be granted now (server AGENT_SUBMIT_DELEGATION) */
  submit_delegation?: boolean;
  /** Resumed from a sign-up confirmation link (bound to this account). */
  started_by_sign_up?: boolean;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getStoredToken();
  const r = await fetch(`${API}/api/oauth/requests/${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
  });
  if (!r.ok) {
    let msg = `HTTP ${r.status}`;
    try { msg = ((await r.json()) as { detail?: string }).detail ?? msg; } catch { /* keep */ }
    throw new Error(msg);
  }
  return r.json() as Promise<T>;
}

/** Sign-in to one of our own applications: sign in (again when the application wants a new sign-in), then straight on to it. */
const SignOn: React.FC<{ rid: string; app: string }> = ({ rid, app }) => {
  const { t } = useTranslation('common');
  const { user, resolved, signIn } = useAuth();
  const [reauth, setReauth] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // the address, not the object: /api/me renews the object while the answer below is still on its way
  const who = user?.email;
  // the session: a new one with every sign-in, also of the same address; the silent renewal of the token keeps it
  const sid = getSessionSid();
  useEffect(() => {
    if (!who) return;
    let gone = false;
    setReauth(false); setErr(null);
    call<{ redirect?: string; reauth?: boolean }>(`${encodeURIComponent(rid)}/sign-on`, { method: 'POST' })
      .then((j) => {
        if (gone) return;
        if (j.redirect) window.location.replace(j.redirect); else setReauth(true);
      })
      .catch((e) => { if (!gone) setErr(e instanceof Error ? e.message : String(e)); });
    return () => { gone = true; };
  }, [who, sid, rid]);

  const returnTo = `/agent-consent?request=${encodeURIComponent(rid)}`;
  return (
    <>
      <Typography variant="h6" sx={{ fontSize: 17, mb: 2 }}>{t('signOn.title', { app })}</Typography>
      {err && <Alert severity="error" sx={{ mb: 2 }}>{err}</Alert>}
      {(user && !reauth && !err) || (!user && !resolved) ? <CircularProgress size={20} /> : (
        <Box sx={{ display: 'flex', gap: 1 }}>
          <Button variant="contained" onClick={() => { void signIn({ returnTo }); }}>{t(user ? 'signOn.again' : 'signOn.signIn')}</Button>
          {!user && <Button variant="outlined" onClick={() => { void signIn({ mode: 'register', returnTo }); }}>{t('signOn.create')}</Button>}
        </Box>
      )}
    </>
  );
};

const Frame: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <Box sx={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center',
    bgcolor: 'var(--bg-0, #111)', p: 2 }}>
    <Paper sx={{ p: 3, maxWidth: 440, width: '100%' }}>{children}</Paper>
  </Box>
);

const OAuthConsent: React.FC = () => {
  const rid = new URLSearchParams(window.location.search).get('request') ?? '';
  // undefined = not known yet; null = an AI app (or an expired request): the consent page
  const [app, setApp] = useState<string | null | undefined>(rid ? undefined : null);
  useEffect(() => {
    if (!rid) return;
    fetch(`${API}/oauth/requests/${encodeURIComponent(rid)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((j: { client_name?: string } | null) => setApp(j?.client_name ?? null))
      .catch(() => setApp(null));
  }, [rid]);
  if (app === undefined) return <Frame><CircularProgress size={20} /></Frame>;
  return app ? <Frame><SignOn rid={rid} app={app} /></Frame> : <AgentConsent rid={rid} />;
};

const AgentConsent: React.FC<{ rid: string }> = ({ rid }) => {
  const { user, resolved, signIn } = useAuth();
  const [req, setReq] = useState<Req | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Stage 3: the owner may untick scopes — the grant then carries only these.
  const [picked, setPicked] = useState<string[]>([]);

  useEffect(() => {
    if (!user || !rid) return;
    call<Req>(encodeURIComponent(rid))
      .then((r) => { setReq(r); setPicked(r.scopes.filter((s) => s !== SUBMIT_SCOPE)); })   // submit delegation: the person ticks it
      .catch((e) => setErr(String(e.message ?? e)));
  }, [user, rid]);

  const decide = async (approve: boolean) => {
    setBusy(true); setErr(null);
    try {
      const j = await call<{ redirect: string }>(encodeURIComponent(rid), {
        method: 'POST', body: JSON.stringify(approve ? { approve, scopes: picked } : { approve }),
      });
      window.location.assign(j.redirect);
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); setBusy(false); }
  };

  let body: React.ReactNode;
  if (!rid) body = <Alert severity="error">Missing authorization request.</Alert>;
  else if (!resolved && !user) body = <CircularProgress size={20} />;
  else if (!user) {
    // Sign-up happens HERE, in the browser window the AI app opened — never
    // in the chat.  The consent path rides through the sign-up and its
    // confirmation mail, so the user lands back on this page and continues.
    const returnTo = `/agent-consent?request=${encodeURIComponent(rid)}`;
    body = (
      <>
        <Typography sx={{ mb: 2, fontSize: 14 }}>
          Sign in to connect an AI app to your account — or create an account first.
        </Typography>
        <Box sx={{ display: 'flex', gap: 1 }}>
          <Button variant="contained" onClick={() => { void signIn({ returnTo }); }}>Sign in</Button>
          <Button variant="outlined" onClick={() => { void signIn({ mode: 'register', returnTo }); }}>
            Create account
          </Button>
        </Box>
        <Typography sx={{ fontSize: 11, color: 'var(--text-2)', mt: 2 }}>
          A new e-mail account works after you open the confirmation link we send; it brings you back here.
        </Typography>
      </>
    );
  } else if (err) body = <Alert severity="error">{err}</Alert>;
  else if (!req) body = <CircularProgress size={20} />;
  else {
    body = (
      <>
        <Typography sx={{ fontSize: 15, mb: 1 }}>
          <b>{req.client_name}</b> wants{req.scopes.some((s) => WRITE_SCOPES.includes(s)) ? ' ' : ' read-only '}
          access to your eMotres account <b>{req.account}</b>.
        </Typography>
        <Typography sx={{ fontSize: 12, color: 'var(--text-2)', mb: 1.5 }}>
          It will return to <b>{req.redirect_host}</b>. Untick what you do not want to allow.
        </Typography>
        {req.started_by_sign_up && (
          <Alert severity="warning" sx={{ mb: 1.5, fontSize: 12 }}>
            You reached this page from the confirmation e-mail of your new account. Allow only if you
            started connecting <b>{req.client_name}</b> ({req.redirect_host}) yourself just now.
          </Alert>
        )}
        <Box sx={{ mb: 2 }}>
          {req.scopes.map((s) => (
            <Box key={s} sx={{ display: 'flex', gap: 1, alignItems: 'center', mb: 0.5 }}>
              <Checkbox size="small" sx={{ p: 0.25 }} checked={picked.includes(s)} disabled={s === SUBMIT_SCOPE && !req.submit_delegation}
                onChange={() => setPicked((cur) => (cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s]))} />
              <Chip size="small" label={s} sx={{ fontSize: 11 }} />
              <Typography sx={{ fontSize: 13 }}>{req.scope_descriptions?.[s] ?? SCOPE_TEXT[s] ?? s}
                {s === SUBMIT_SCOPE && !req.submit_delegation && <Box component="span" sx={{ display: 'block', color: 'warning.main', fontSize: 12 }}>{SUBMIT_OFF}</Box>}</Typography>
            </Box>
          ))}
        </Box>
        <Box sx={{ display: 'flex', gap: 1 }}>
          <Button variant="contained" disabled={busy || !picked.length} onClick={() => { void decide(true); }}>Allow</Button>
          <Button variant="outlined" disabled={busy} onClick={() => { void decide(false); }}>Deny</Button>
        </Box>
        <Typography sx={{ fontSize: 11, color: 'var(--text-2)', mt: 2 }}>
          Disconnect any time under Access for agents.
        </Typography>
      </>
    );
  }

  return (
    <Frame>
      <Typography variant="h6" sx={{ fontSize: 17, mb: 2 }}>Connect an AI app</Typography>
      {body}
    </Frame>
  );
};

export default OAuthConsent;
