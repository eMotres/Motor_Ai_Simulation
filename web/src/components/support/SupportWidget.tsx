/**
 * SupportWidget — floating "Help & feedback" launcher available to every user.
 *
 * Every question and every problem goes through the assistant (owner 2026-10-05):
 *  - Ask:     chat with the in-app assistant. It answers, asks for what is missing
 *             and, for a bug / feature request / account issue / something it
 *             cannot answer, proposes a TICKET DRAFT. The draft is shown as a card
 *             the user can edit and send; the conversation and a snapshot of the
 *             screen (tab, motor, Configure values, build, browser, recent failed
 *             calls — never a token) are attached.
 *  - Tickets: the signed-in user's own tickets and their status.
 *
 * There is no separate report form. The rules of the conversation are pure and
 * live in lib/supportFlow.ts; answers are rendered as markdown by
 * SupportMarkdown (sanitised: no raw HTML from the model).
 */
import React, { useEffect, useRef, useState } from 'react';
import {
  Box, Paper, IconButton, Tabs, Tab, TextField, Chip, CircularProgress, Typography, Tooltip, Button, FormControlLabel, Switch,
} from '@mui/material';
import ChatBubbleOutlineIcon from '@mui/icons-material/ChatBubbleOutline';
import CloseIcon from '@mui/icons-material/Close';
import SendIcon from '@mui/icons-material/Send';
import AttachFileIcon from '@mui/icons-material/AttachFile';
import { useTranslation } from 'react-i18next';
import { useAuth } from '../../contexts/AuthContext';
import { useUIStore } from '../../stores/uiStore';
import { APP_VERSION, APP_GIT_SHA } from '../../lib/version';
import { askAssistant, submitTicket, listMyTickets, loadConversation, clearConversation, createFromHandoff, type Ticket } from '../../lib/support';
import {
  initialFlow, addUserMessage, receiveReply, editDraft, dismissDraft, runConfirm, nextStep, updateCard, forServer,
  type ChatReply, type FlowState, type SpecCard,
} from '../../lib/supportFlow';
import { buildAnonContext, buildSupportContext, installFailedCallRecorder } from '../../lib/supportContext';
import { useAssistantPlace } from '../../lib/assistantPlace';
import { projectOpenEvent, projectOpenStorageKey } from '../../modules/development/projectOpenIntent';
import { specAssistantApi, SpecAssistantError } from '../../modules/development/specAssistantApi';
import { fileRefusal, FILE_EXTENSIONS } from '../../modules/development/specFile';
import { fillEnabled, type Proposal } from '../../modules/development/specAssistant';
import SupportMarkdown from './SupportMarkdown';
import TicketDraftCard from './TicketDraftCard';
import SpecChatCards from './SpecChatCards';
import InvoiceAssistCard from './InvoiceAssistCard';
import AttachFileIcon from '@mui/icons-material/AttachFile';
import { productionApi, ProductionApiError } from '../../modules/production/api';

const FILL_KEY = 'specAssistant.fill';
const readStore = (k: string): string | null => { try { return window.localStorage.getItem(k); } catch { return null; } };
const writeStore = (k: string, v: string) => { try { window.localStorage.setItem(k, v); } catch { /* storage may be blocked */ } };

/** Open a project's Specification from anywhere: the Projects tab, then the project (the page reads the queued id on mount too). */
function openProjectSpec(setTab: (tab: never) => void, projectId: string) {
  setTab('development' as never);
  try { window.sessionStorage.setItem(projectOpenStorageKey, projectId); } catch { /* the event below still carries the id */ }
  window.setTimeout(() => window.dispatchEvent(new CustomEvent(projectOpenEvent, { detail: { projectId } })), 0);
}

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
// Remember failed calls from the first request on, not from the moment the widget opens.
installFailedCallRecorder(API.replace(/\/$/, ''));

const STATUS_COLOR: Record<string, string> = {
  open: '#60a5fa', in_progress: '#fbbf24', resolved: '#4ade80', closed: 'var(--text-3)',
};
const TYPE_COLOR: Record<string, string> = {
  bug: '#f87171', feature: '#a78bfa', question: 'var(--text-2)', account: '#38bdf8',
};
const BODY = { fontSize: 13, lineHeight: 1.45 } as const;

const SupportWidget: React.FC = () => {
  const { user, supportProvider } = useAuth();
  const { t, i18n } = useTranslation('support');
  const { t: tc } = useTranslation('common');
  const { t: td } = useTranslation('development');
  const activeTab = useUIStore((s) => s.activeTab) as string;
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<'ask' | 'tickets'>('ask');
  // "New ticket" in My tickets: back to Ask with the box focused and a prompt that says what to write
  const [newTicket, setNewTicket] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const startNewTicket = () => { setNewTicket(true); setTab('ask'); };
  useEffect(() => { if (newTicket && tab === 'ask') window.setTimeout(() => inputRef.current?.focus(), 0); }, [newTicket, tab]);

  // chat + the ticket draft: one pure state (lib/supportFlow.ts)
  const [flow, setFlow] = useState<FlowState>(initialFlow);
  const flowRef = useRef(flow);
  flowRef.current = flow;
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [failed, setFailed] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  // tickets
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [loadingTickets, setLoadingTickets] = useState(false);
  const [ticketsFailed, setTicketsFailed] = useState(false);

  // the snapshot of the screen that rides with a message and a ticket
  const context = () => buildSupportContext({
    tab: activeTab, lang: i18n.resolvedLanguage ?? i18n.language ?? 'en',
    appVersion: APP_VERSION, appGitSha: APP_GIT_SHA,
    userAgent: typeof navigator !== 'undefined' ? navigator.userAgent : '',
  });

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [flow, sending, open, tab]);

  useEffect(() => {
    if (!(open && tab === 'tickets' && user)) return;
    setLoadingTickets(true); setTicketsFailed(false);
    listMyTickets().then(setTickets).catch(() => { setTickets([]); setTicketsFailed(true); })
      .finally(() => setLoadingTickets(false));
  }, [open, tab, user, flow.draft?.status]);

  // a visitor has no tickets tab
  useEffect(() => { if (!user && tab === 'tickets') setTab('ask'); }, [user, tab]);

  // ONE assistant (owner 2026-11-11): inside a project's Specification the same chat works on the form (fill, Undo, submit)
  // the Projects page stays mounted behind other tabs: the spec mode holds only while that tab is the one shown
  const placeSpec = useAssistantPlace((s) => s.spec);
  const placeProject = useAssistantPlace((s) => s.project);
  const placeProduction = useAssistantPlace((s) => s.production);
  const spec = activeTab === 'development' ? placeSpec : null;
  const openRequest = useAssistantPlace((s) => s.openRequest);
  const setActiveTab = useUIStore((s) => s.setActiveTab) as unknown as (tab: never) => void;
  const lang = i18n.resolvedLanguage ?? i18n.language;
  const placeKey = user ? (spec ? `spec:${spec.projectId}` : 'help') : 'visitor';
  const [canApply, setCanApply] = useState(false);
  const [fileUpload, setFileUpload] = useState(false);
  const [fileLimits, setFileLimits] = useState<{ maxBytes?: number; extensions?: string[] }>({});
  const [fileError, setFileError] = useState('');
  const fileInput = useRef<HTMLInputElement | null>(null);
  const [fill, setFill] = useState(() => fillEnabled(readStore(FILL_KEY)));
  const [busyId, setBusyId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  // the invoice step (Production tab): the paperclip is offered only to who the server lets read and set prices (the same check as the screen)
  const [canInvoice, setCanInvoice] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const invoicePlace = user && activeTab === 'production' ? placeProduction : null;
  useEffect(() => {
    let live = true;
    setCanInvoice(false);
    if (!open || !invoicePlace) return undefined;
    productionApi.invoices(invoicePlace.die, invoicePlace.config).then(() => { if (live) setCanInvoice(true); }).catch(() => { /* no right: no paperclip */ });
    return () => { live = false; };
  }, [open, invoicePlace?.die, invoicePlace?.config]);
  const loadedFor = useRef('');

  useEffect(() => { if (openRequest > 0) { setOpen(true); setTab('ask'); } }, [openRequest]);
  // the kept conversation of this place, loaded when the chat opens there (a visitor keeps only this tab's chat)
  useEffect(() => {
    if (!open || !user || loadedFor.current === placeKey) return;
    loadedFor.current = placeKey;
    let live = true;
    loadConversation(spec?.projectId).then((msgs) => { if (live && loadedFor.current === placeKey) setFlow({ msgs, draft: null }); })
      .catch(() => { if (live) setFlow(initialFlow()); });
    return () => { live = false; };
  }, [open, user, placeKey, spec?.projectId]);
  useEffect(() => {
    setCanApply(false); setFileUpload(false); setFileError('');
    if (!spec?.projectId) return;
    let live = true;
    specAssistantApi.status(spec.projectId).then((s) => {
      if (!live) return;
      setCanApply(!!s.can_apply);
      setFileUpload(!!s.file_upload);          // the attach control exists only for who may edit the specification, in a motor project
      setFileLimits({ maxBytes: s.file_max_bytes, extensions: s.file_extensions });
    }).catch(() => { /* no fill switch */ });
    return () => { live = false; };
  }, [spec?.projectId]);

  const afterReply = async (reply: ChatReply) => {
    const step = nextStep(reply);
    if (step?.kind === 'open-spec') { loadedFor.current = ''; openProjectSpec(setActiveTab, step.projectId); }
    else if (step?.kind === 'create') await createNow(step.token);
    else if (step?.kind === 'reload') spec?.onChanged?.();
  };
  const ask = async (msgs: FlowState['msgs']) => {
    const reply = await askAssistant(msgs, user ? context() : buildAnonContext({ tab: activeTab, lang: i18n.resolvedLanguage ?? i18n.language ?? 'en' }), lang, spec ? { projectId: spec.projectId, fill: fill && canApply }
      : activeTab === 'development' && placeProject ? { projectHelpId: placeProject.projectId }
        : activeTab === 'production' && placeProduction ? { production: placeProduction } : undefined);
    setFlow((f) => receiveReply(f, reply));
    await afterReply(reply);
  };
  /** The hand-off waits for the Platform Agreement (or a retry): the create call opens the dialog and is repeated after acceptance. */
  const createNow = async (token: string) => {
    if (creating) return;
    setCreating(true); setFailed(false);
    try {
      const made = await createFromHandoff(token);
      setFlow((f) => ({ ...f, msgs: f.msgs.map((m) => (m.handoff?.token === token ? { ...m, handoff: undefined } : m)) }));
      loadedFor.current = '';
      openProjectSpec(setActiveTab, made.project.id);
    } catch { setFailed(true); }
    setCreating(false);
  };

  const attachInvoice = async (file: File) => {
    if (!invoicePlace || sending) return;
    const { die, config } = invoicePlace;
    setFlow((f) => ({ ...f, msgs: [...f.msgs, { role: 'user', content: t('invoice.attached', { name: file.name }) }] }));
    setSending(true); setFailed(false);
    const say = (content: string, extra: Partial<FlowState['msgs'][number]> = {}) => setFlow((f) => ({ ...f, msgs: [...f.msgs, { role: 'assistant', content, ...extra }] }));
    try {
      const doc = await productionApi.uploadDocument(die, config, file, null, null, undefined, undefined, 'invoice');
      const report = await productionApi.assistInvoice(die, config, doc.id);
      if (report.status !== 'ready') say(t('invoice.failed', { reason: report.error ?? '?' }));
      else say(t('invoice.summary', { applied: report.applied.length, asked: report.questions.length, unmatched: report.unmatched.length }), { invoice: { die, config, report } });
    } catch (e) {
      if (e instanceof ProductionApiError && e.status === 403) say(t('invoice.noRight'));
      else say(t('invoice.failed', { reason: e instanceof Error ? e.message : String(e) }));
    } finally { setSending(false); }
  };

  const send = async () => {
    const text = input.trim();
    if (!text || sending) return;
    const next = addUserMessage(flowRef.current, text);
    setFlow(next); setNewTicket(false); setInput(''); setSending(true); setFailed(false);
    try {
      await ask(next.msgs);
    } catch {
      setFailed(true);
    } finally {
      setSending(false);
    }
  };
  /** In an empty Specification chat: the assistant reads the form and asks the first missing field. */
  const startSpec = async () => {
    if (sending) return;
    setSending(true); setFailed(false);
    try { await ask([]); } catch { setFailed(true); } finally { setSending(false); }
  };
  const clearChat = async () => {
    if (sending) return;
    setSending(true);   // a message typed while the clear is on its way would be wiped with the old chat
    try { await clearConversation(spec?.projectId); setFlow(initialFlow()); } catch { setFailed(true); } finally { setSending(false); }
  };
  /** An attached specification file: checked here, then read by the server, which answers with proposal cards (never filled in). */
  const attach = async (file: File | undefined) => {
    if (!file || !spec || sending) return;
    const why = fileRefusal(file.name, file.size, fileLimits.maxBytes, fileLimits.extensions ?? FILE_EXTENSIONS);
    if (why) { setFileError(td(`specAssistant.file${why === 'doc' ? 'Doc' : why === 'macro' ? 'Macro' : why === 'type' ? 'Type' : why === 'size' ? 'Size' : 'Empty'}`)); return; }
    const next = addUserMessage(flowRef.current, file.name);
    setFlow(next); setFileError(''); setSending(true); setFailed(false);
    try {
      const out = await specAssistantApi.sendFile(spec.projectId, file, lang, forServer(flowRef.current.msgs));
      setFlow((f) => receiveReply(f, { reply: out.reply, source: out.source, ticketDraft: null, mode: 'spec', proposals: out.proposals as unknown as SpecCard[], applied: [] }));
      spec.onChanged?.();
    } catch (e) {
      setFlow((f) => ({ ...f, msgs: f.msgs.slice(0, -1) }));
      setFileError(e instanceof SpecAssistantError && e.status !== 500 ? e.message : td('specAssistant.fileFailed'));
    } finally { setSending(false); if (fileInput.current) fileInput.current.value = ''; }
  };
  const toggleFill = (on: boolean) => { setFill(on); writeStore(FILL_KEY, on ? '1' : '0'); };
  const cardOp = async (p: Proposal, op: 'undo' | 'apply' | 'dismiss') => {
    if (!spec) return;
    setBusyId(p.id); setFailed(false);
    try {
      if (op !== 'dismiss') await spec.beforeApply?.();
      let card: SpecCard;
      if (op === 'undo') card = (await specAssistantApi.undo(spec.projectId, p.id)).proposal as unknown as SpecCard;
      else if (op === 'dismiss') card = (await specAssistantApi.dismiss(spec.projectId, p.id)).proposal as unknown as SpecCard;
      else {
        const fresh = await specAssistantApi.proposals(spec.projectId);
        card = (await specAssistantApi.apply(spec.projectId, p.id, fresh.revision)).proposal as unknown as SpecCard;
      }
      setFlow((f) => updateCard(f, card));
      if (op !== 'dismiss') spec.onChanged?.();
    } catch { setFailed(true); }
    setBusyId(null);
  };

  const confirm = () => { void runConfirm(flowRef.current, submitTicket, context(), setFlow); };

  if (!open) {
    return (
      <Tooltip title={t('title')} placement="left">
        <IconButton
          aria-label={t('title')}
          onClick={() => setOpen(true)}
          sx={{
            position: 'fixed', bottom: 20, right: 20, zIndex: 1300,
            width: 52, height: 52, bgcolor: '#2563eb', color: '#fff',
            boxShadow: '0 4px 16px rgba(0,0,0,0.4)', '&:hover': { bgcolor: '#1d4ed8' },
            // on a phone the specification's Back / Next bar fills the bottom of the screen: the bubble sits IN the bar's free right end
            // (mobile audit 2026-11: lifted above the bar it covered the input right above it), never over Next or a field
            // (the wizard stacks below 900 px, a 768 px tablet included: there the bubble sat on Next)
            'body:has([data-wizard-bar]) &': { bottom: 7 },
          }}
        >
          <ChatBubbleOutlineIcon />
        </IconButton>
      </Tooltip>
    );
  }

  const draftOpen = !!flow.draft;

  return (
    <Paper sx={{
      position: 'fixed', bottom: 20, right: 20, zIndex: 1300,
      width: 'min(420px, calc(100vw - 32px))', height: 'min(640px, calc(100vh - 40px))',
      display: 'flex', flexDirection: 'column', overflow: 'hidden',
      bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 2,
      boxShadow: '0 10px 40px rgba(0,0,0,0.5)',
    }}>
      {/* header */}
      <Box sx={{ display: 'flex', alignItems: 'center', px: 1.5, py: 1, bgcolor: 'var(--panel-2)', borderBottom: '1px solid var(--line-soft)' }}>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography sx={{ fontSize: 15, fontWeight: 800, color: 'var(--text-0)' }}>{t('title')}</Typography>
          {spec && <Typography data-testid="assistant-place" sx={{ fontSize: 12, color: 'var(--text-2)', overflowWrap: 'anywhere' }}>{t('place.spec', { title: spec.title })}</Typography>}
        </Box>
        {user && flow.msgs.length > 0 && tab === 'ask' && (
          <Tooltip title={t('clearTip')}><Button size="small" data-testid="assistant-clear" onClick={() => void clearChat()} sx={{ textTransform: 'none', fontSize: 12, minWidth: 0 }}>{t('clear')}</Button></Tooltip>
        )}
        <IconButton size="small" aria-label={t('close')} onClick={() => setOpen(false)} sx={{ color: 'var(--text-3)' }}>
          <CloseIcon sx={{ fontSize: 20 }} />
        </IconButton>
      </Box>
      {spec && canApply && tab === 'ask' && (
        <Tooltip title={t('fillTip')} placement="bottom-start">
          <FormControlLabel sx={{ px: 1.5, m: 0, borderBottom: '1px solid var(--line-soft)' }} label={<Typography sx={{ fontSize: 13 }}>{t('fillForMe')}</Typography>}
            control={<Switch size="small" data-testid="assistant-fill" checked={fill} onChange={(e) => toggleFill(e.target.checked)} />} />
        </Tooltip>
      )}

      {user && (
        <Tabs value={tab} onChange={(_, v) => setTab(v)} variant="fullWidth"
          sx={{ minHeight: 40, borderBottom: '1px solid var(--line-soft)', '& .MuiTab-root': { minHeight: 40, fontSize: 13, textTransform: 'none' } }}>
          <Tab label={t('tabAsk')} value="ask" />
          <Tab label={t('tabTickets')} value="tickets" />
        </Tabs>
      )}

      {/* ASK */}
      {tab === 'ask' && (
        <>
          <Box ref={scrollRef} sx={{ flex: 1, overflowY: 'auto', p: 1.5, display: 'flex', flexDirection: 'column', gap: 1 }}>
            <Typography data-testid="ai-notice" sx={{ ...BODY, fontSize: 12, color: 'var(--text-2)' }}>{t('aiNotice', { ns: 'common' })}</Typography>
            <Box sx={{ alignSelf: 'flex-start', maxWidth: '88%', bgcolor: 'var(--line-soft)', color: 'var(--text-0)', px: 1.25, py: 0.85, borderRadius: 1.5, ...BODY }}>
              {spec ? t('greetingSpec') : user ? t('greeting') : t('greetingVisitor')}
            </Box>
            {spec && flow.msgs.length === 0 && !sending && (
              <Button size="small" variant="outlined" data-testid="assistant-start" onClick={() => void startSpec()} sx={{ alignSelf: 'flex-start', textTransform: 'none', fontSize: 13 }}>{t('start')}</Button>
            )}
            {flow.msgs.map((m, i) => (
              <Box key={i} sx={{ alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start', maxWidth: '92%', display: 'flex', flexDirection: 'column' }}>
                <Box sx={{
                  bgcolor: m.role === 'user' ? 'var(--line-accent)' : 'var(--line-soft)', color: 'var(--text-0)',
                  px: 1.25, py: 0.85, borderRadius: 1.5, ...BODY,
                  ...(m.role === 'user' ? { whiteSpace: 'pre-wrap', wordBreak: 'break-word' } : {}),
                }}>
                  {m.role === 'assistant' ? <SupportMarkdown text={m.content} /> : m.content}
                </Box>
                {(m.applied?.length || m.proposals?.length) ? (
                  <SpecChatCards applied={m.applied as unknown as Proposal[]} proposals={m.proposals as unknown as Proposal[]} schema={spec?.schema ?? null}
                    lang={lang} canApply={canApply} busyId={busyId}
                    onUndo={(p) => void cardOp(p, 'undo')} onApply={(p) => void cardOp(p, 'apply')} onDismiss={(p) => void cardOp(p, 'dismiss')} />
                ) : null}
                {m.invoice && <InvoiceAssistCard card={m.invoice} lang={lang} />}
                {m.handoff?.status === 'sign_up' && m.handoff.path && (
                  <Button variant="contained" size="small" data-testid="assistant-signup" href={m.handoff.path} sx={{ mt: 0.75, alignSelf: 'flex-start', textTransform: 'none', fontSize: 13 }}>{t('handoff.signUp')}</Button>
                )}
                {m.handoff && m.handoff.status !== 'sign_up' && user && (
                  <Button variant="contained" size="small" data-testid="assistant-create" disabled={creating} onClick={() => void createNow(m.handoff!.token)} sx={{ mt: 0.75, alignSelf: 'flex-start', textTransform: 'none', fontSize: 13 }}>
                    {creating ? <CircularProgress size={14} /> : t('handoff.create')}
                  </Button>
                )}
              </Box>
            ))}
            {draftOpen && (
              <TicketDraftCard flow={flow} signedIn={!!user}
                onEdit={(p) => setFlow((f) => editDraft(f, p))}
                onSend={confirm}
                onDismiss={() => setFlow((f) => dismissDraft(f))} />
            )}
            {sending && (
              <Box sx={{ alignSelf: 'flex-start', display: 'flex', alignItems: 'center', gap: 1, color: 'var(--text-2)', px: 1 }}>
                <CircularProgress size={14} /> <Typography sx={BODY}>{t('thinking')}</Typography>
              </Box>
            )}
            {failed && (
              <Typography sx={{ ...BODY, color: '#f87171' }} role="alert">{t('failed')}</Typography>
            )}
            {fileError && (
              <Typography data-testid="assistant-file-error" sx={{ ...BODY, color: '#f87171' }} role="alert">{fileError}</Typography>
            )}
          </Box>
          {/* every assistant says it is one (Terms of Use); when the help chat runs on the Gemini API free tier it also says that Google
              may use the messages (Privacy Policy section 5) */}
          <Box sx={{ px: 1.25, pt: 0.75, borderTop: '1px solid var(--line-soft)' }}>
            <Typography sx={{ fontSize: 12, lineHeight: 1.4, color: 'var(--text-2)' }} data-testid="ai-disclosure">{tc('legal.aiDisclosure')}</Typography>
            {supportProvider === 'gemini' && (
              <Typography sx={{ fontSize: 12, lineHeight: 1.4, color: 'var(--text-2)' }} data-testid="support-gemini-notice">
                {t('geminiNotice')}
              </Typography>
            )}
          </Box>
          <Box sx={{ display: 'flex', gap: 0.75, p: 1 }}>
            {spec && canApply && fileUpload && (
              <>
                <input ref={fileInput} type="file" hidden data-testid="assistant-file-input" accept={(fileLimits.extensions ?? [...FILE_EXTENSIONS]).join(',')}
                  onChange={(e) => void attach(e.target.files?.[0])} />
                <Tooltip title={td('specAssistant.attachTip')} placement="top">
                  <span>
                    <IconButton aria-label={td('specAssistant.attach')} data-testid="assistant-attach" disabled={sending} onClick={() => fileInput.current?.click()}>
                      <AttachFileIcon sx={{ fontSize: 22 }} />
                    </IconButton>
                  </span>
                </Tooltip>
              </>
            )}
            <TextField
              value={input} onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send(); } }}
              placeholder={newTicket ? t('newTicketPlaceholder') : t('placeholder')} inputRef={inputRef} size="small" fullWidth multiline maxRows={4}
              sx={{ '& .MuiInputBase-root': { bgcolor: 'var(--panel-2)' } }}
            />
            {canInvoice && (
              <>
                <input ref={fileRef} type="file" hidden accept=".pdf,.xlsx,.png,.jpg,.jpeg,application/pdf,image/*" data-testid="invoice-file"
                  onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void attachInvoice(f); }} />
                <Tooltip title={t('invoice.attach')}>
                  <span><IconButton aria-label={t('invoice.attach')} data-testid="invoice-attach" disabled={sending} onClick={() => fileRef.current?.click()}><AttachFileIcon sx={{ fontSize: 20 }} /></IconButton></span>
                </Tooltip>
              </>
            )}
            <IconButton aria-label={t('send')} onClick={() => void send()} disabled={!input.trim() || sending} sx={{ color: '#60a5fa' }}>
              <SendIcon sx={{ fontSize: 22 }} />
            </IconButton>
          </Box>
        </>
      )}

      {/* MY TICKETS */}
      {tab === 'tickets' && user && (
        <Box sx={{ flex: 1, overflowY: 'auto', p: 1.5 }}>
          <Button size="small" variant="outlined" onClick={startNewTicket} data-testid="new-ticket" sx={{ mb: 1, textTransform: 'none' }}>{t('tickets.new')}</Button>
          {loadingTickets ? (
            <Box sx={{ display: 'flex', justifyContent: 'center', mt: 4 }}><CircularProgress size={22} /></Box>
          ) : ticketsFailed ? (
            <Typography sx={{ ...BODY, color: '#f87171', textAlign: 'center', mt: 4 }}>{t('tickets.loadFailed')}</Typography>
          ) : tickets.length === 0 ? (
            <Typography sx={{ ...BODY, color: 'var(--text-2)', textAlign: 'center', mt: 4 }}>{t('tickets.empty')}</Typography>
          ) : tickets.map((k) => (
            <Box key={k.id} sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1, p: 1.25, mb: 1 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mb: 0.5 }}>
                <Chip label={t(`type.${k.type}`, { defaultValue: k.type })} size="small"
                  sx={{ height: 22, fontSize: 12, bgcolor: 'var(--panel-2)', color: TYPE_COLOR[k.type] ?? 'var(--text-2)' }} />
                <Box sx={{ flex: 1 }} />
                <Chip label={t(`status.${k.status || 'open'}`, { defaultValue: (k.status || 'open').replace('_', ' ') })} size="small"
                  sx={{ height: 22, fontSize: 12, bgcolor: 'var(--panel-2)', color: STATUS_COLOR[k.status] ?? 'var(--text-2)' }} />
              </Box>
              <Typography sx={{ ...BODY, color: 'var(--text-0)', fontWeight: 600 }}>{k.title}</Typography>
              {k.description && <Typography sx={{ ...BODY, color: 'var(--text-2)', mt: 0.25 }}>{k.description}</Typography>}
            </Box>
          ))}
        </Box>
      )}
    </Paper>
  );
};

export default SupportWidget;
