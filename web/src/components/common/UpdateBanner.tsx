// Soft updates (2026-10-18): a deploy never takes away the page somebody works in.  When the served build differs from the build of this
// page, a small bar offers "A new version is available - Reload"; the page takes the new version by itself only when nothing can be lost
// (lib/quietReload.ts).  When the server announces a short API restart (/api/notice), a bar says so beforehand.  /build.json and the build
// in the page itself are written at build time (web/scripts/stamp-build.mjs, BUILD_ID).
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Box, Button, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { useUIStore } from '../../stores/motorStore';
import { needsRest, quietReload, type ReloadMoment } from '../../lib/quietReload';
import { changedModules, mayReloadFor, ownBuild, parseBuild, type Build } from '../../lib/pageBuild';
import { pageAtRest } from '../../lib/pageAtRest';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
const isPhone = () => window.matchMedia('(max-width: 767.95px)').matches;
const session = (): Storage | null => { try { return window.sessionStorage; } catch { return null; } };
/** a production-only update concerns only the Production tab (owner 2026-10-18); core changes concern everybody */
const concerns = (changed: ReadonlySet<string>, tab: string) => changed.has('core') || (changed.has('production') && tab === 'production');
const visible = () => typeof document === 'undefined' || document.visibilityState === 'visible';

const UpdateBanner: React.FC = () => {
  const { t, i18n } = useTranslation('common');
  // the build of this page: its own tag, or (a page without one) the first build.json that was read
  const loaded = useRef<Build | null>(ownBuild(document));
  const served = useRef<{ build: string; changed: ReadonlySet<string> } | null>(null);
  // which modules changed since this page loaded; with no module data (an old build.json) a new build is "core"
  const [changed, setChanged] = useState<ReadonlySet<string>>(new Set());
  const { activeTab } = useUIStore();
  const hiddenAt = useRef<number | null>(null);
  const typed = useRef(false);
  const tab = useRef<string>(activeTab);
  tab.current = activeTab;
  const takeNew = useCallback(async (moment: ReloadMoment, awayMs = 0) => {
    const now = served.current;
    if (!now) return;
    const phone = isPhone();
    // at the start every difference counts: the page as a whole is an old one
    const may = () => quietReload({ applies: moment === 'start' || concerns(now.changed, tab.current), phone, moment, awayMs, typed: typed.current });
    if (!may() || (needsRest({ phone, moment }) && !(await pageAtRest())) || !may()) return;      // typed while the question was open
    if (visible() && mayReloadFor(session(), now.build)) window.location.reload();
  }, []);
  const [notice, setNotice] = useState<{ en?: string; zh?: string } | null>(null);

  useEffect(() => {
    let alive = true, firstRead = true, seen = false;
    const readBuild = (moment: ReloadMoment, awayMs = 0) => {   // awayMs: this reading is the one of coming back to the page after that time
      if (!visible()) return;
      fetch(`/build.json?t=${Date.now()}`, { cache: 'no-store' })
        .then((r) => (r.ok ? r.json() : null))
        .then((j) => {
          const b = parseBuild(j);
          if (!alive || !b) return;
          // the first answer in a page that was just opened, or that was opened in the background and is looked at now
          const first = firstRead; firstRead = false;
          if (loaded.current === null) { loaded.current = b; return; }
          const diff = changedModules(loaded.current, b);
          served.current = diff.size ? { build: b.build, changed: diff } : null;
          setChanged(diff);
          if (diff.size) void takeNew(first && (!seen || performance.now() < 60_000) ? 'start' : moment, awayMs);
          seen = true;
        })
        .catch(() => { /* local dev or offline: no bar */ });
    };
    const readNotice = () => {
      if (!visible()) return;
      fetch(`${API}/api/notice`, { cache: 'no-store' })
        .then((r) => (r.ok ? r.json() : null))
        .then((j) => { if (alive) setNotice(j?.notice?.message ?? null); })
        .catch(() => { /* the restart itself: keep the last answer */ });
    };
    if (visible()) { readBuild('start'); seen = true; }
    readNotice();
    const a = setInterval(() => readBuild('poll'), 120000);
    const b = setInterval(readNotice, 30000);
    const onShow = () => {
      if (!visible()) { hiddenAt.current = Date.now(); return; }
      const awayMs = hiddenAt.current === null ? 0 : Date.now() - hiddenAt.current;
      hiddenAt.current = null;
      readBuild('back', awayMs); readNotice();
    };
    // anything typed or chosen since the page was loaded may be unsaved work: then only the bar is shown
    const onInput = () => { typed.current = true; };
    const onPick = (e: Event) => { if ((e.target as Element | null)?.closest?.('[role="option"], [role="dialog"]')) typed.current = true; };
    document.addEventListener('visibilitychange', onShow);
    document.addEventListener('input', onInput, true);
    document.addEventListener('click', onPick, true);
    return () => { alive = false; clearInterval(a); clearInterval(b); document.removeEventListener('visibilitychange', onShow); document.removeEventListener('input', onInput, true); document.removeEventListener('click', onPick, true); };
  }, []);

  const firstTab = useRef(true);
  useEffect(() => {
    if (firstTab.current) { firstTab.current = false; return; }
    void takeNew('section');
  }, [activeTab, takeNew]);

  const newBuild = concerns(changed, activeTab);
  const zh = (i18n.resolvedLanguage ?? 'en').startsWith('zh');
  const noticeText = notice ? ((zh ? notice.zh : notice.en) || notice.en || '') : '';
  if (!newBuild && !noticeText) return null;
  return (
    // On a phone the bar stands at the top left: a page that is wider than the screen makes the browser enlarge the area
    // "fixed" refers to, and a bar at its bottom centre then lies outside the screen (2026-12-24).
    <Box sx={{ position: 'fixed', top: { xs: 8, sm: 'auto' }, bottom: { xs: 'auto', sm: 16 }, left: { xs: 8, sm: '50%' },
      transform: { xs: 'none', sm: 'translateX(-50%)' }, zIndex: 2000,
      display: 'flex', flexDirection: 'column', gap: 1, maxWidth: { xs: 'calc(100vw - 16px)', sm: 'calc(100vw - 32px)' } }}>
      {noticeText && (
        <Box sx={{ bgcolor: '#1e3a8a', color: '#fff', px: 2, py: 1, borderRadius: 1.5, boxShadow: 3 }}>
          <Typography sx={{ fontSize: 13 }}>{noticeText}</Typography>
        </Box>
      )}
      {newBuild && (
        <Box sx={{ bgcolor: 'var(--panel)', border: '1px solid var(--line-soft)', px: 2, py: 0.75, borderRadius: 1.5,
          boxShadow: 3, display: 'flex', alignItems: 'center', gap: 1.5 }}>
          <Typography sx={{ fontSize: 13 }}>{t('update.newVersion')}</Typography>
          <Button size="small" variant="contained" onClick={() => window.location.reload()} sx={{ textTransform: 'none' }}>
            {t('update.reload')}
          </Button>
        </Box>
      )}
    </Box>
  );
};

export default UpdateBanner;
