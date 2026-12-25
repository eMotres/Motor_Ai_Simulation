/** Discussion as a group chat (owner 2026-12-03): a general thread and one thread per part; bubbles (own right, others left) with name and role, day dividers, image
 *  thumbnails, replies, a pinned composer, live polling; messages keep their attachments and the original/translation toggle. */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Box, Button, Chip, Dialog, Divider, FormControlLabel, MenuItem, Switch, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import BilingualText, { useContentLang } from './BilingualText';
import HelpTip from '../../../components/common/HelpTip';
import { downloadFile, fetchFileBlob, productionApi } from '../api';
import { activeThreads, allowedStates, chatAuthor, enterSends, findItem, groupRemarks, itemLabels, localDayKey, groupView, initialThreadKey, isClosedState, isImageName, isSystemMessage, makeBilingual, messageSignature, remarkCounts, remarkState, replyQuote, orderThreads, threadChoices, threadKeyOf } from '../helpers';
import { REMARK_STATES } from '../helpers';
import type { RemarkState } from '../helpers';
import { accumulateHighlight, refreshUnread, unreadLabel } from '../../../lib/unreadMessages';
import { pageVisible } from '../../../lib/pageVisible';
import { dropPrepared, preparedFor } from '../../../lib/preparedMessage';
import { appLinkPath } from '../../../lib/appLink';
import type { Attachment, Lang, Member, Message, Part, ProdCtx, Thread } from '../types';

/** The scroll position that puts `el` at the TOP of the list box with a small margin (measured on screen: the offsets of the nested boxes do not share a parent). */
const topOf = (box: HTMLElement, el: HTMLElement): number => Math.max(0, box.scrollTop + el.getBoundingClientRect().top - box.getBoundingClientRect().top - 8);

const POLL_MS = 15_000;      // new messages while the tab is visible: one small list request per 15 s, nothing while the page is hidden

const badge = (n: number) => (n > 0 ? <Chip size="small" color="primary" label={unreadLabel(n)} sx={{ ml: 1, height: 16, fontSize: 10 }} /> : null);

/** An image attachment shown whole (owner 2026-12-03: a factory screenshot with dimensions must be readable): the full width of the bubble, never cropped, at most
 *  420 px high on a desktop.  Loaded only when it comes near the view (a long thread does not pull every file at once); the space is reserved until then.  A click
 *  opens it at full size.  Same file route and rights as a download. */
const ImageAttachment: React.FC<{ a: Attachment; die: string; config: string; onLoaded?: () => void }> = ({ a, die, config, onLoaded }) => {
  const { t } = useTranslation('production');
  const host = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const el = host.current;
    if (!el || near) return;
    if (typeof IntersectionObserver === 'undefined') { setNear(true); return; }
    const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { setNear(true); io.disconnect(); } }, { rootMargin: '400px' });
    io.observe(el);
    return () => io.disconnect();
  }, [near]);
  useEffect(() => {
    if (!near) return;
    let made: string | null = null, live = true;
    fetchFileBlob(die, config, a.file_id).then((b) => { if (!live) return; made = URL.createObjectURL(b); setUrl(made); }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; if (made) URL.revokeObjectURL(made); };
  }, [near, die, config, a.file_id]);
  if (failed) return <Button size="small" sx={{ textTransform: 'none', fontSize: 11, p: 0, minWidth: 0 }} onClick={() => void downloadFile(die, config, a.file_id, a.name)}>{a.name}</Button>;
  return (
    <>
      <Tooltip title={`${a.name} · ${t('discussion.openFull')}`}>
        <Box ref={host} component="button" type="button" onClick={() => url && setOpen(true)} aria-label={a.name}
          sx={{ p: 0, border: '1px solid var(--line-soft)', borderRadius: 1, bgcolor: 'var(--panel)', cursor: url ? 'zoom-in' : 'default', overflow: 'hidden', display: 'block', width: '100%', minHeight: url ? 0 : 200 }}>
          {url && <Box component="img" src={url} alt={a.name} onLoad={onLoaded} sx={{ display: 'block', width: '100%', height: 'auto', maxHeight: { xs: 'none', sm: 420 }, objectFit: 'contain' }} />}
        </Box>
      </Tooltip>
      <Dialog open={open} onClose={() => setOpen(false)} maxWidth={false} PaperProps={{ sx: { m: 1, maxWidth: '96vw', maxHeight: '96vh', bgcolor: 'var(--panel)' } }}>
        {url && <Box component="img" src={url} alt={a.name} onClick={() => setOpen(false)} sx={{ display: 'block', maxWidth: '96vw', maxHeight: '96vh', objectFit: 'contain', cursor: 'zoom-out' }} />}
      </Dialog>
    </>
  );
};

const STATE_COLOR: Record<RemarkState, 'warning' | 'info' | 'success' | 'error' | 'default'> = { open: 'warning', fixed: 'success', rejected: 'error', answered: 'default' };

/** The message box: the pinned one starts a new remark; an inline one (under a remark) answers it and may set its state in the same request. */
const Composer: React.FC<{
  ctx: ProdCtx; ui: Lang; thread: Thread | null; sel: string; root?: Message; presetState?: RemarkState; stateOptions: RemarkState[]; revisions: string[];
  onSent: (back: Thread) => void; onCancel?: () => void;
}> = ({ ctx, ui, thread, sel, root, presetState, stateOptions, revisions, onSent, onCancel }) => {
  const { t } = useTranslation('production');
  const [text, setText] = useState(() => (root ? '' : preparedFor(ctx)));      // a text the assistant prepared waits here for the person's own send
  const [lang, setLang] = useState<Lang>(ui);
  const [files, setFiles] = useState<File[]>([]);
  const [state, setState] = useState<RemarkState | ''>(presetState ?? '');
  const [fixedIn, setFixedIn] = useState('');
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const stateOnly = !!root && !!state && state !== 'rejected' && !text.trim() && !files.length;      // no text: the state alone is written
  const canSend = !busy && (!!text.trim() || stateOnly);
  const send = async () => {
    if (!canSend) return;
    if (state === 'rejected' && !text.trim()) { setErr(t('discussion.reasonRequired')); return; }
    setBusy(true); setErr(null);
    try {
      const fixed = state === 'fixed' && fixedIn ? fixedIn : undefined;
      let back: Thread;
      if (stateOnly && root && thread) back = await productionApi.setRemarkState(ctx.die, ctx.config, thread.id, root.id, state, fixed);
      else {
        if (!thread && sel.startsWith('order:')) throw new Error('order thread not found');       // an order thread is made by the server when the order is placed
        const th = thread ?? await productionApi.createThread(ctx.die, ctx.config, sel || null);
        back = await productionApi.postMessage(ctx.die, ctx.config, th.id, makeBilingual(text, lang), files, root?.id, root && state ? { state, fixedIn: fixed } : undefined);
      }
      if (!root) dropPrepared();
      setText(''); setFiles([]); if (fileRef.current) fileRef.current.value = '';
      onSent(back);
    } catch (e) { setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); }
    finally { setBusy(false); }
  };
  const onPaste = (e: React.ClipboardEvent) => {
    const imgs = Array.from(e.clipboardData?.items ?? []).filter((i) => i.kind === 'file' && i.type.startsWith('image/')).map((i) => i.getAsFile()).filter((f): f is File => !!f);
    if (!imgs.length) return;
    e.preventDefault();
    setFiles((cur) => [...cur, ...imgs.map((f, i) => new File([f], f.name && f.name !== 'image.png' ? f.name : `pasted_${Date.now()}_${i + 1}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`, { type: f.type }))]);
  };
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}
      onDragOver={(e) => { if (e.dataTransfer?.types?.includes('Files')) e.preventDefault(); }}
      onDrop={(e) => { const dropped = Array.from(e.dataTransfer?.files ?? []); if (!dropped.length) return; e.preventDefault(); setFiles((cur) => [...cur, ...dropped]); }}>
      {files.length > 0 && (
        <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
          {files.map((f, i) => <Chip key={`${f.name}_${i}`} size="small" label={f.name} onDelete={() => setFiles((cur) => cur.filter((_, j) => j !== i))} sx={{ maxWidth: '100%' }} />)}
        </Box>
      )}
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start' }}>
        <TextField size="small" fullWidth multiline minRows={1} maxRows={6} autoFocus={!!root} label={t(state === 'rejected' ? 'discussion.reason' : 'discussion.write')} value={text}
          onChange={(e) => { setText(e.target.value); if (!root) dropPrepared(); }} onPaste={onPaste}
          onKeyDown={(e) => { if (enterSends({ key: e.key, shiftKey: e.shiftKey, isComposing: e.nativeEvent.isComposing, ctrlKey: e.ctrlKey, altKey: e.altKey, metaKey: e.metaKey })) { e.preventDefault(); void send(); } }} />
        <TextField select size="small" value={lang} onChange={(e) => setLang(e.target.value as Lang)} sx={{ width: 96 }}>
          <MenuItem value="en">{t('bilingual.lang.en')}</MenuItem>
          <MenuItem value="zh">{t('bilingual.lang.zh')}</MenuItem>
        </TextField>
      </Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <input ref={fileRef} type="file" multiple hidden onChange={(e) => { const picked = Array.from(e.target.files ?? []); if (picked.length) setFiles((cur) => [...cur, ...picked]); e.target.value = ''; }} />
        <Button size="small" sx={{ textTransform: 'none' }} onClick={() => fileRef.current?.click()}>{t('discussion.attach')}{files.length ? ` (${files.length})` : ''}</Button>
        {root && stateOptions.length > 0 && (
          <TextField select size="small" label={t('discussion.stateLabel')} value={state} onChange={(e) => setState(e.target.value as RemarkState | '')} sx={{ minWidth: 150 }}>
            <MenuItem value="">{t('discussion.noStateChange')}</MenuItem>
            {stateOptions.map((s) => <MenuItem key={s} value={s}>{t(`discussion.state.${s}`)}</MenuItem>)}
          </TextField>
        )}
        {root && state === 'fixed' && revisions.length > 0 && (
          <TextField select size="small" label={t('discussion.fixedIn')} value={fixedIn} onChange={(e) => setFixedIn(e.target.value)} sx={{ minWidth: 150 }}>
            <MenuItem value="">—</MenuItem>
            {revisions.map((r) => <MenuItem key={r} value={r}>{t('discussion.revision', { rev: r })}</MenuItem>)}
          </TextField>
        )}
        <Button size="small" variant="contained" disabled={!canSend} sx={{ textTransform: 'none' }} onClick={() => void send()}>{t('discussion.send')}</Button>
        {onCancel && <Button size="small" sx={{ textTransform: 'none' }} onClick={onCancel}>{t('discussion.cancelReply')}</Button>}
        {err && <Typography sx={{ fontSize: 11, color: '#f87171' }}>{err}</Typography>}
      </Box>
    </Box>
  );
};

const DiscussionPanel: React.FC<{ threads: Thread[]; parts: Part[]; ctx: ProdCtx; members?: Member[]; revisions?: string[]; focusItem?: string }> = ({ threads: loaded, parts, ctx, members = [], revisions = [], focusItem }) => {
  const { t } = useTranslation('production');
  const ui = useContentLang();
  // the page's list, replaced by a newer one when the poll (or our own post) brought new messages
  const [threads, setThreads] = useState<Thread[]>(loaded);
  useEffect(() => { setThreads(loaded); }, [loaded]);
  // '' = general, else part id; opens on the thread with unread messages, else the newest one (owner 2026-10-28)
  const [sel, setSel] = useState<string>(() => initialThreadKey(loaded));
  const [err, setErr] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const rowRefs = useRef(new Map<string, HTMLElement>());
  const atBottom = useRef(true);       // the reader is at the end of the list: a late image or a new message keeps it there
  // A numbered link (?item=, a #7 mention, a quote) pins its target to the TOP of the list for a few seconds: images above it load late and change the heights, and
  // the pin puts the target back each time (and keeps every "stay at the end" rule quiet).  The reader's own wheel / touch / key / drag ends the pin.
  const pin = useRef<{ id: string; until: number } | null>(null);
  const alignPin = (): boolean => {
    const p = pin.current, box = listRef.current;
    if (!p || !box) return false;
    if (Date.now() > p.until) { pin.current = null; return false; }
    const el = rowRefs.current.get(p.id);
    if (el) box.scrollTop = topOf(box, el);
    return true;
  };
  const stickToEnd = () => { if (alignPin()) return; const box = listRef.current; if (box && atBottom.current) box.scrollTop = box.scrollHeight; };
  // Unread messages (owner 2026-10-28): `markedIds` = ones already reported read, `shown` = the highlight of the open thread
  const [markedIds, setMarkedIds] = useState<ReadonlySet<string>>(new Set());
  const [shown, setShown] = useState<ReadonlySet<string>>(new Set());
  const shownThread = useRef('');
  const [visibleTick, setVisibleTick] = useState(0);

  const thread = useMemo(() => threads.find((x) => threadKeyOf(x) === sel) ?? null, [threads, sel]);
  const active = useMemo(() => activeThreads(threads), [threads]);
  // a project viewer (owner 2026-11-02) reads the customer-visible threads only and writes nothing
  const viewer = ctx.role === 'viewer';
  const choices = useMemo(() => threadChoices(threads, parts, viewer), [threads, parts, viewer]);
  const partName = (id: string) => choices.find((c) => c.key === id)?.label ?? id;
  const groups = useMemo(() => groupRemarks(thread?.messages ?? []), [thread]);
  const counts = useMemo(() => remarkCounts(thread?.messages ?? []), [thread]);
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [replying, setReplying] = useState<{ rootId: string; state?: RemarkState } | null>(null);
  useEffect(() => { setReplying(null); if (!pendingJump) setExpanded(new Set()); }, [sel]);       // eslint-disable-line react-hooks/exhaustive-deps
  const focused = useRef('');
  useEffect(() => { if (focusItem && focused.current !== focusItem && findItem(threads, focusItem)) { focused.current = focusItem; openItem(focusItem); } },       // eslint-disable-line react-hooks/exhaustive-deps
    [focusItem, threads]);
  useEffect(() => {
    if (!pendingJump) { alignPin(); return; }                                // any later render (a poll, an unfolded remark) keeps the pinned item at the top
    const el = rowRefs.current.get(pendingJump);
    if (el && thread?.messages.some((m) => m.id === pendingJump)) { setPendingJump(null); window.setTimeout(() => jumpTo(pendingJump), 0); }
  });
  const byId = useMemo(() => new Map((thread?.messages ?? []).map((m) => [m.id, m])), [thread]);
  const sorted = thread?.messages ?? [];
  const labels = useMemo(() => itemLabels(thread?.messages ?? []), [thread]);
  // every numbered item the reader can see, in all threads: the targets of "#7" mentions and of ?item= links
  const items = useMemo(() => {
    const out = new Map<string, Message>();
    for (const th of threads) { const lab = itemLabels(th.messages); for (const m of th.messages) { const l = lab.get(m.id); if (l && !m.system) out.set(l, m); } }
    return out;
  }, [threads]);
  const refs = useMemo(() => ({ known: new Set(items.keys()), onOpen: (l: string) => openItem(l), preview: (l: string) => replyQuote(items.get(l), ui, 3, 200) }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [items, ui]);
  const [pendingJump, setPendingJump] = useState<string | null>(null);
  /** Open a numbered item: its thread, its remark unfolded, scrolled to and highlighted (links and "#7" mentions). */
  const openItem = (label: string) => {
    const hit = findItem(threads, label);
    if (!hit) return;
    pin.current = { id: hit.messageId, until: Date.now() + 10_000 };          // set at once: the effects of this render must not scroll to the end
    setSel(hit.threadKey);
    setExpanded((cur) => new Set(cur).add(hit.rootId));
    setOnlyOpen(false);
    setPendingJump(hit.messageId);
  };
  const copyLink = (label: string) => {
    const path = appLinkPath({ kind: 'production', die: ctx.die, config: ctx.config, tab: 'discussion', item: label });
    if (!path) return;
    const url = `${window.location.origin}${path}`;
    void (navigator.clipboard?.writeText(url) ?? Promise.reject(new Error('no clipboard'))).then(() => setCopied(label)).catch(() => { window.prompt(t('discussion.copyLink'), url); });
  };
  const [copied, setCopied] = useState<string | null>(null);
  useEffect(() => { if (!copied) return undefined; const id = window.setTimeout(() => setCopied(null), 1800); return () => window.clearTimeout(id); }, [copied]);

  useEffect(() => { const on = () => setVisibleTick((n) => n + 1); document.addEventListener('visibilitychange', on); return () => document.removeEventListener('visibilitychange', on); }, []);
  // live update: ask for the list while the tab is visible; only a changed list replaces the state
  useEffect(() => {
    let stop = false;
    const tick = async () => {
      if (stop || !pageVisible()) return;
      try {
        const next = await productionApi.threads(ctx.die, ctx.config);
        if (!stop) setThreads((cur) => (messageSignature(cur) === messageSignature(next) ? cur : next));
      } catch { /* the next tick tries again */ }
    };
    const id = window.setInterval(() => { void tick(); }, POLL_MS);
    if (visibleTick) void tick();
    return () => { stop = true; window.clearInterval(id); };
  }, [ctx.die, ctx.config, visibleTick]);

  const unreadOf = (th?: Thread | null) => (th?.unread_ids ?? []).filter((id) => !markedIds.has(id));
  // Showing a thread marks it read on the server (never while the page is hidden); the highlight stays until the thread is left.
  useEffect(() => {
    if (!thread) { shownThread.current = ''; setShown((s) => (s.size ? new Set() : s)); return; }
    const pending = unreadOf(thread);
    if (shownThread.current !== thread.id) { shownThread.current = thread.id; setShown(new Set(pending)); }
    else if (pending.length) setShown((s) => accumulateHighlight(s, pending));
    const last = thread.messages[thread.messages.length - 1]?.id;
    if (!pending.length || !last || !pageVisible()) return;
    void productionApi.markThreadRead(ctx.die, ctx.config, thread.id, last)
      .then(() => { setMarkedIds((m) => accumulateHighlight(m, pending)); return refreshUnread(); })
      .catch(() => { /* the next visit marks it */ });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [thread, markedIds, visibleTick, ctx.die, ctx.config]);

  // The list opens on the first unread message, else at the end; a new message scrolls to the end only when the reader was already there.
  const openedFor = useRef('');
  const lastCount = useRef(0);
  useEffect(() => {
    const box = listRef.current;
    if (!box || !thread) { openedFor.current = ''; lastCount.current = 0; return; }
    if (pin.current) { openedFor.current = thread.id; lastCount.current = thread.messages.length; return; }      // a link decides where the list stands
    if (openedFor.current !== thread.id) {
      openedFor.current = thread.id; lastCount.current = thread.messages.length;
      const firstUnread = thread.messages.find((m) => shown.has(m.id));
      const el = firstUnread ? rowRefs.current.get(firstUnread.id) : null;
      if (el) box.scrollTop = topOf(box, el); else box.scrollTop = box.scrollHeight;
      return;
    }
    if (thread.messages.length > lastCount.current && box.scrollHeight - box.scrollTop - box.clientHeight < 160) box.scrollTop = box.scrollHeight;
    lastCount.current = thread.messages.length;
  }, [thread, shown]);

  const onSent = (back: Thread) => {
    setThreads((cur) => (cur.some((x) => x.id === back.id) ? cur.map((x) => (x.id === back.id ? { ...x, messages: back.messages } : x)) : [...cur, back]));
    setReplying(null);
    ctx.reload();
  };
  const reopen = (m: Message) => {
    if (!thread) return;
    void productionApi.setRemarkState(ctx.die, ctx.config, thread.id, m.id, 'open').then(onSent)
      .catch((e) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })));
  };
  const jumpTo = (id: string) => {
    const el = rowRefs.current.get(id), box = listRef.current;
    if (!el || !box) return;
    pin.current = { id, until: Date.now() + 10_000 };
    atBottom.current = false;
    box.scrollTop = topOf(box, el);                                           // at once, not smooth: a smooth scroll is cut short by the layout changes of late images
    el.animate([{ outline: '2px solid var(--mui-palette-primary-main, #1976d2)' }, { outline: '2px solid transparent' }], { duration: 2500 });
  };
  const fmtTime = (iso: string) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? iso.slice(11, 16) : d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }); };
  const fmtDay = (iso: string) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? iso.slice(0, 10) : d.toLocaleDateString(undefined, { weekday: 'short', year: 'numeric', month: 'short', day: 'numeric' }); };
  const roleLabel = (r: string | null) => (r ? t(`role.${r}`, { defaultValue: r }) : '');
  const setRef = (id: string) => (el: HTMLElement | null) => { if (el) rowRefs.current.set(id, el); else rowRefs.current.delete(id); };
  const quoteBox = (m: Message | undefined, own: boolean, onClick?: () => void) => (
    <Box onClick={onClick} sx={{ borderLeft: '3px solid var(--mui-palette-primary-main, #1976d2)', bgcolor: own ? 'rgba(255,255,255,0.12)' : 'var(--panel)', borderRadius: 0.75, px: 0.9, py: 0.4, mb: 0.5, cursor: onClick ? 'pointer' : 'default', minWidth: 0 }}>
      <Typography sx={{ fontSize: 11, fontWeight: 600, color: 'var(--text-3)' }}>{m && labels.get(m.id) ? `#${labels.get(m.id)} ` : ''}{m ? chatAuthor(m.author_email, members, thread?.names, !viewer).name : t('discussion.quoteGone')}</Typography>
      <Typography sx={{ fontSize: 12, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', color: 'var(--text-2)' }}>{m ? replyQuote(m, ui) : ''}</Typography>
    </Box>
  );
  const nameOf = (email: string) => chatAuthor(email, members, thread?.names, !viewer).name;
  const stateChip = (m: Message) => {
    const st = remarkState(m);
    return <Chip size="small" color={STATE_COLOR[st]} variant={st === 'open' ? 'outlined' : 'filled'} label={t(`discussion.state.${st}`)} sx={{ height: 20, fontSize: 11 }} />;
  };

  const numberChip = (label: string | undefined) => (label ? (
    <Tooltip title={copied === label ? t('discussion.linkCopied') : t('discussion.copyLink')}>
      <Box component="span" role="button" tabIndex={0} onClick={(e: React.MouseEvent) => { e.stopPropagation(); copyLink(label); }}
        onKeyDown={(e: React.KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.stopPropagation(); copyLink(label); } }}
        sx={{ fontWeight: 700, color: 'var(--mui-palette-primary-main, #1976d2)', cursor: 'pointer', mr: 0.5, '&:hover': { textDecoration: 'underline' } }}>#{label}</Box>
    </Tooltip>
  ) : null);

  /** One message as a bubble: own on the right, others on the left; `nested` = an answer under its remark. */
  const bubble = (m: Message, nested: boolean, rootId: string) => {
    const own = m.author_email.toLowerCase() === ctx.email.toLowerCase();
    const who = chatAuthor(m.author_email, members, thread?.names, !viewer);
    const quoted = !nested && m.reply_to ? byId.get(m.reply_to) : undefined;
    const images = m.attachments.filter((a) => isImageName(a.name)), others = m.attachments.filter((a) => !isImageName(a.name));
    return (
      <Box key={m.id} ref={setRef(m.id)}
        sx={{ alignSelf: own ? 'flex-end' : 'flex-start', maxWidth: { xs: '100%', sm: '85%' }, width: images.length ? { xs: '100%', sm: '85%' } : undefined, minWidth: 0, display: 'flex', flexDirection: 'column', alignItems: own ? 'flex-end' : 'flex-start', '&:hover .reply-btn': { opacity: 1 } }}>
        <Typography sx={{ fontSize: 11, color: 'var(--text-3)', mb: 0.25, px: 0.5 }}>
          {numberChip(labels.get(m.id))}<Tooltip title={viewer ? '' : m.author_email}><b>{own ? t('discussion.you') : who.name}</b></Tooltip>{who.role ? ` · ${roleLabel(who.role)}` : ''} · {fmtTime(m.created_at)}
          {shown.has(m.id) && <Chip size="small" color="primary" label={t('unread.new')} sx={{ ml: 0.75, height: 15, fontSize: 9.5 }} />}
        </Typography>
        <Box sx={{ bgcolor: own ? 'var(--mui-palette-primary-main, #1976d2)' : 'var(--panel)', color: own ? '#fff' : 'inherit', border: own ? 'none' : '1px solid var(--line-soft)',
          alignSelf: images.length ? 'stretch' : undefined, borderRadius: 2, borderTopRightRadius: own ? 0.5 : 2, borderTopLeftRadius: own ? 2 : 0.5, px: 1.25, py: 0.75, minWidth: 0, maxWidth: '100%', overflowWrap: 'anywhere' }}>
          {quoted !== undefined || (!nested && m.reply_to) ? quoteBox(quoted, own, quoted ? () => jumpTo(quoted.id) : undefined) : null}
          <BilingualText chat refs={refs} value={m.text} canConfirm={ctx.canEdit} die={ctx.die} config={ctx.config}
            tref={{ entity: 'thread', entity_id: thread!.id, field: 'text', message_id: m.id }} onChanged={ctx.reload} />
          {images.length > 0 && (
            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, mt: 0.5 }}>
              {images.map((a) => <ImageAttachment key={a.file_id} a={a} die={ctx.die} config={ctx.config} onLoaded={stickToEnd} />)}
            </Box>
          )}
          {others.length > 0 && (
            <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mt: 0.5 }}>
              {others.map((a) => (
                <Button key={a.file_id} size="small" sx={{ textTransform: 'none', fontSize: 11, p: 0, minWidth: 0, color: own ? '#fff' : undefined, textDecoration: 'underline' }}
                  onClick={() => void downloadFile(ctx.die, ctx.config, a.file_id, a.name)}>{a.name}</Button>
              ))}
            </Box>
          )}
        </Box>
        {nested && !viewer && (
          <Button className="reply-btn" size="small" onClick={() => setReplying({ rootId })}
            sx={{ textTransform: 'none', fontSize: 11, minWidth: 0, py: 0, px: 0.5, color: 'var(--text-3)', opacity: { xs: 1, sm: 0.35 }, '&:focus-visible': { opacity: 1 } }}>{t('discussion.reply')}</Button>
        )}
      </Box>
    );
  };
  const stateLine = (m: Message) => {
    const c = m.state_change;
    return (
      <Box key={m.id} ref={setRef(m.id)} sx={{ alignSelf: 'center', textAlign: 'center', color: 'var(--text-3)', fontSize: 11.5, py: 0.15 }}>
        {labels.get(m.id) ? `#${labels.get(m.id)}: ` : ''}{nameOf(m.author_email)} · {c ? `${t(`discussion.state.${c.from || 'open'}`)} → ${t(`discussion.state.${c.to}`)}${c.fixed_in ? ` (${t('discussion.revision', { rev: c.fixed_in })})` : ''}` : ''} · {fmtTime(m.created_at)}
      </Box>
    );
  };
  const noticeLine = (m: Message) => (
    <Box key={m.id} ref={setRef(m.id)} sx={{ alignSelf: 'center', maxWidth: '92%', textAlign: 'center', color: 'var(--text-3)', fontSize: 11.5, py: 0.25 }}>
      <BilingualText value={m.text} size={11.5} /> <Box component="span" sx={{ opacity: 0.7 }}>· {fmtTime(m.created_at)}</Box>
    </Box>
  );

  let lastDay = '';
  const listItems: React.ReactNode[] = [];
  for (const g of groups) {
    const view = groupView(g, { onlyOpen, expanded, unread: shown });
    if (view === 'hidden') continue;
    const first = g.kind === 'remark' ? g.remark : g.message;
    const day = localDayKey(first.created_at);
    if (day !== lastDay) { lastDay = day; listItems.push(<Divider key={`day_${first.id}`} sx={{ fontSize: 11, color: 'var(--text-3)', my: 0.5 }}>{fmtDay(first.created_at)}</Divider>); }
    if (g.kind === 'notice') { listItems.push(noticeLine(g.message)); continue; }
    const rem = g.remark, st = remarkState(rem);
    const editor = ctx.canEdit, author = rem.author_email.toLowerCase() === ctx.email.toLowerCase();
    const allowed = viewer ? [] : allowedStates({ editor, author, current: st });
    if (view === 'folded') {
      listItems.push(
        <Box key={rem.id} ref={setRef(rem.id)} role="button" tabIndex={0} onClick={() => setExpanded((cur) => new Set(cur).add(rem.id))}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') setExpanded((cur) => new Set(cur).add(rem.id)); }}
          sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1, py: 0.5, border: '1px solid var(--line-soft)', borderRadius: 1.5, bgcolor: 'var(--panel)', cursor: 'pointer', minWidth: 0 }}>
          {stateChip(rem)}
          <Typography sx={{ fontSize: 12, fontWeight: 600, flex: '0 0 auto' }}>{labels.get(rem.id) ? `#${labels.get(rem.id)} ` : ''}{nameOf(rem.author_email)}</Typography>
          <Typography noWrap sx={{ fontSize: 12, color: 'var(--text-2)', flex: 1, minWidth: 0 }}>{replyQuote(rem, ui, 1, 90)}</Typography>
          {g.replies.some((r) => !r.state_change) && <Typography sx={{ fontSize: 11, color: 'var(--text-3)' }}>{g.replies.filter((r) => !r.state_change).length}</Typography>}
        </Box>);
      continue;
    }
    listItems.push(
      <Box key={rem.id} sx={{ display: 'flex', flexDirection: 'column', gap: 0.5, border: '1px solid var(--line-soft)', borderRadius: 2, p: { xs: 0.75, sm: 1 }, bgcolor: 'rgba(127,127,127,0.04)', minWidth: 0 }}>
        {bubble(rem, false, rem.id)}
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap', px: 0.5 }}>
          {stateChip(rem)}
          {rem.fixed_in && <Typography sx={{ fontSize: 11.5, color: 'var(--text-2)' }}>{t('discussion.revision', { rev: rem.fixed_in })}</Typography>}
          {st !== 'open' && rem.state_by && <Typography sx={{ fontSize: 11, color: 'var(--text-3)' }}>{nameOf(rem.state_by)}{rem.state_at ? ` · ${fmtDay(rem.state_at)} ${fmtTime(rem.state_at)}` : ''}</Typography>}
          {isClosedState(st) && <Button size="small" sx={{ textTransform: 'none', fontSize: 11, minWidth: 0, py: 0 }} onClick={() => setExpanded((cur) => { const n = new Set(cur); n.delete(rem.id); return n; })}>{t('discussion.fold')}</Button>}
          {!viewer && <Button size="small" sx={{ textTransform: 'none', fontSize: 11, minWidth: 0, py: 0 }} onClick={() => setReplying({ rootId: rem.id })}>{t('discussion.reply')}</Button>}
          {editor && !viewer && REMARK_STATES.filter((s) => s !== 'open' && allowed.includes(s)).map((s) => (
            <Button key={s} size="small" variant="outlined" color={STATE_COLOR[s] === 'default' ? 'inherit' : STATE_COLOR[s]} sx={{ textTransform: 'none', fontSize: 11, minWidth: 0, py: 0, px: 0.9 }}
              onClick={() => setReplying({ rootId: rem.id, state: s })}>{t(`discussion.quick.${s}`)}</Button>
          ))}
          {allowed.includes('open') && <Button size="small" sx={{ textTransform: 'none', fontSize: 11, minWidth: 0, py: 0 }} onClick={() => reopen(rem)}>{t('discussion.reopen')}</Button>}
        </Box>
        {g.replies.length > 0 && (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, ml: { xs: 1, sm: 3 }, pl: { xs: 0.75, sm: 1.25 }, borderLeft: '2px solid var(--line-soft)' }}>
            {g.replies.map((r) => (r.state_change ? stateLine(r) : isSystemMessage(r) ? noticeLine(r) : bubble(r, true, rem.id)))}
          </Box>
        )}
        {replying?.rootId === rem.id && (
          <Box sx={{ ml: { xs: 1, sm: 3 } }}>
            <Composer ctx={ctx} ui={ui} thread={thread} sel={sel} root={rem} presetState={replying.state} stateOptions={allowed} revisions={revisions}
              onSent={onSent} onCancel={() => setReplying(null)} />
          </Box>
        )}
      </Box>);
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
      {/* wraps on a phone (mobile audit 2026-11: the "Factory only" switch ran off the screen) */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <TextField select size="small" label={t('discussion.thread')} value={sel} onChange={(e) => setSel(e.target.value)} sx={{ minWidth: 'min(240px, 100%)', flex: { xs: '1 1 200px', sm: '0 0 auto' } }}>
          <MenuItem value="">{t('discussion.general')}{badge(unreadOf(threads.find((x) => threadKeyOf(x) === '')).length)}</MenuItem>
          {orderThreads(threads).map((o) => <MenuItem key={o.key} value={o.key}>{t('discussion.orderThread', { number: o.number })}{badge(unreadOf(threads.find((x) => threadKeyOf(x) === o.key)).length)}</MenuItem>)}
          {choices.map((c) => <MenuItem key={c.key} value={c.key}>{c.label}{badge(unreadOf(threads.find((x) => threadKeyOf(x) === c.key)).length)}</MenuItem>)}
        </TextField>
        <HelpTip title={t(viewer ? 'discussion.viewerTip' : 'discussion.tip')} />
        {ctx.canEdit && thread && (
          <Tooltip title={t('discussion.customerVisibleTip')}>
            <Chip size="small" clickable variant={thread.customer_visible ? 'filled' : 'outlined'} color={thread.customer_visible ? 'primary' : 'default'}
              label={t(thread.customer_visible ? 'discussion.customerVisible' : 'discussion.factoryOnly')}
              onClick={() => { void productionApi.setThreadCustomerVisible(ctx.die, ctx.config, thread.id, !thread.customer_visible)
                .then(() => ctx.reload()).catch((e) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }))); }} />
          </Tooltip>
        )}
        {counts.total > 0 && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, ml: { sm: 'auto' } }}>
            <Chip size="small" color={counts.open > 0 ? 'warning' : 'success'} variant="outlined" label={t('discussion.openOf', { open: counts.open, total: counts.total })} />
            <FormControlLabel sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12 }}>{t('discussion.onlyOpen')}</Typography>}
              control={<Switch size="small" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} />} />
          </Box>
        )}
      </Box>
      {active.length > 0 && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
          <Typography sx={{ fontSize: 11.5, color: 'var(--text-3)' }}>{t('discussion.active')}</Typography>
          {active.map((a) => {
            const unread = unreadOf(threads.find((x) => threadKeyOf(x) === a.key)).length;
            return (
              <Chip key={a.key || 'general'} size="small" clickable onClick={() => setSel(a.key)}
                variant={a.key === sel ? 'filled' : 'outlined'} color={unread > 0 ? 'error' : a.key === sel ? 'primary' : 'default'}
                title={a.last.slice(0, 16).replace('T', ' ')}
                label={`${a.key.startsWith('order:') ? t('discussion.orderThread', { number: orderThreads(threads).find((o) => o.key === a.key)?.number ?? '' }) : a.key ? partName(a.key) : t('discussion.general')} · ${a.count}${unread > 0 ? ` · ${unreadLabel(unread)}` : ''}`} />
            );
          })}
        </Box>
      )}
      {/* the list scrolls inside the panel; the composer below stays in view */}
      <Box ref={listRef} onWheel={() => { pin.current = null; }} onTouchStart={() => { pin.current = null; }} onPointerDown={() => { pin.current = null; }} onKeyDown={() => { pin.current = null; }} onScroll={(e) => { const b = e.currentTarget; atBottom.current = b.scrollHeight - b.scrollTop - b.clientHeight < 160; }}
        sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, overflowY: 'auto', height: { xs: 'calc(100dvh - 380px)', sm: 'min(62vh, 620px)' }, minHeight: 240, p: { xs: 0.75, sm: 1.25 },
          bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5 }}>
        {sorted.length === 0 && <Typography sx={{ fontSize: 13, color: 'var(--text-4)' }}>{t('discussion.none')}</Typography>}
        {listItems}
      </Box>
      {err && <Typography sx={{ fontSize: 11, color: '#f87171' }}>{err}</Typography>}
      {!viewer && (
        <Composer key={`${sel}|pinned`} ctx={ctx} ui={ui} thread={thread} sel={sel} stateOptions={[]} revisions={revisions}
          onSent={(back) => { onSent(back); if (listRef.current) { const box = listRef.current; atBottom.current = true; window.setTimeout(() => { box.scrollTop = box.scrollHeight; }, 0); } }} />
      )}
    </Box>
  );
};

export default DiscussionPanel;
