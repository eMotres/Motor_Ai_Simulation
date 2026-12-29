import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Box, Button, Chip, CircularProgress, Tooltip, Typography } from '@mui/material';
import BackToListButton from '../../../components/common/BackToListButton';
import SubTabs from '../../../components/common/SubTabs';
import { useNarrow } from '../../../components/common/useNarrow';
import { HeaderTabs } from '../../../components/common/PanelHeader';
import ChatLink from '../../../components/common/ChatLink';
import { OwnTabIcon } from '../../../components/common/FramedShell';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { RevisionLabel } from '../../../components/common/MotorRevisionText';
import { useAuth } from '../../../contexts/AuthContext';
import AssemblyProcess from './AssemblyProcess';
import BilingualText, { useContentLang } from './BilingualText';
import BomTable from './BomTable';
import ToConfirmPanel from './ToConfirmPanel';
import ConfirmStatusLine from './ConfirmStatusLine';
import type { ConfirmStatus } from '../confirmations';
import OrderQuantityEdit from './OrderQuantityEdit';
import ChangesPanel from './ChangesPanel';
import DiscussionPanel from './DiscussionPanel';
import CertificationPanel from './CertificationPanel';
import ChecklistPanel from './ChecklistPanel';
import SpecificationTab from './SpecificationTab';
import { OurQuotesPanel, SupplierQuotes } from './QuotesPanel';
import FactoryAckBanner from './FactoryAckBanner';
import FactoryTabs, { PhoneBack } from './FactoryTabs';
import FactoryDownloads from './FactoryDownloads';
import { factoryAckRole } from '../factoryAck';
import DocumentsPanel from './DocumentsPanel';
import Model3DTab, { type Model3DSelection } from './Model3DTab';
import ProductionNdaGate from './ProductionNdaGate';
import ProductionListPage from './ProductionListPage';
import LegacyProposals from './LegacyProposals';
import ToolingFiles from './ToolingFiles';
import { TimelineView } from './TimelineView';
import TestsPanel from '../../tests/components/TestsPanel';
import { downloadFile, fetchFileBlob, ProductionApiError, productionApi } from '../api';
import { canEditRole, displayText, legacyTab, modelItemOf, modelSelectionOf, plainDocuments, productionRole, remarkCounts, unackedFiles, unackedRevisions, VIEWER_TABS, visibleProductionTabs } from '../helpers';
import { useAssistantPlace } from '../../../lib/assistantPlace';
import { OPEN_PRODUCTION_EVENT, type OpenProductionDetail } from '../../../lib/openProduction';
import { shortTitle } from '../../../lib/stripContext.ts';
import { useTabContextStore } from '../../../stores/tabContextStore';
import { pageAddress } from '../pageAddress';
import OrdersPanel from './OrdersPanel';
import { productionAccessHref } from '../../../lib/adminLink';
import ShopOrdersBlock from './ShopOrderDialog';
import { isShopOrderId } from '../shopOrders';
import { isProductionLinkPath, parseProductionLink, type ProductionLink } from '../../../lib/productionLink';
import { appLinkPath, isAppLinkPath, parseAppLink, peekBareAtLoad, clearBareAtLoad } from '../../../lib/appLink';
import { isFramed, placeStorage, reportFramedPageStatus, tellFrameHost } from '../../../lib/framed';
import { useHistoryLevel } from '../../../lib/historyLevels';
import { useUIStore } from '../../../stores/uiStore';
import MotorDesignation from '../../../components/common/MotorDesignation';
import { ProductionLifecycleChip } from '../../../components/common/ProductionLifecycle';
import { DisplayStateMenu } from '../../../components/common/DisplayStateControl';
import { productionStateKey } from '../../../lib/displayState';
import { displayStateApi, useDisplayStates } from '../../../lib/displayStateApi';
import { productionUnreadKey } from '../../../lib/unreadMessages';
import { useUnreadCounts } from '../../../lib/useUnreadMessages';
import type {
  BomRow, DocumentRec, Part, ProcessSection, Production, Proposal, Revision, Thread,
} from '../types';
import { productionTabKey } from '../supplierOrders';

// 'process' merged into the Assembly tab (owner 2026-10-18): the graph on top, the process document below it
// 'tests' (owner 2026-10-26): bench tests of this configuration against the simulation (modules/tests)
// 'proposals' (owner 2026-11-15) is gone: Discussion and Changes stay.  An old link or remembered tab 'proposals' opens Discussion (see legacyTab).
// 'quotes' (owner 2026-12-15): supplier quotes - the category-scoped supplier enters his own, our side compares them (QuotesPanel)
const TABS = ['bom', '3d', 'specification', 'orders', 'quotes', 'tooling', 'assembly', 'timeline', 'documents', 'certification', 'checklist', 'tests', 'discussion', 'changes'] as const;
type TabId = typeof TABS[number];
/** what a factory member limited to part categories (a CNC supplier) opens: his parts, their files and threads, and his quotes */
const SCOPED_TABS: readonly TabId[] = ['bom', 'quotes', 'documents', 'checklist', 'discussion', 'changes'];

// Where the user stopped (owner 2026-10-18): the open production and its sub-tab survive a page reload.  Browser
// storage only (a per-viewer convenience); every access guarded, a missing or stale entry falls back to the list.
const LAST_KEY = 'production.last.v1';
const FRAMED_RETURN_KEY = 'production.framedReturn.v1';
const TAB_KEY = productionTabKey;              // shared with My parts' "orders waiting" link (supplierOrders.ts)
function readStore<T>(key: string): T | null {
  try { const v = placeStorage().getItem(key); return v ? (JSON.parse(v) as T) : null; } catch { return null; }
}
function writeStore(key: string, v: unknown): void {
  try { if (v == null) placeStorage().removeItem(key); else placeStorage().setItem(key, JSON.stringify(v)); } catch { /* storage off */ }
}

interface Data {
  parts: Part[]; bom: BomRow[]; toolingBom: BomRow[]; process: ProcessSection[]; documents: DocumentRec[];
  threads: Thread[]; proposals: Proposal[]; revisions: Revision[];
}
const EMPTY: Data = { parts: [], bom: [], toolingBom: [], process: [], documents: [], threads: [], proposals: [], revisions: [] };

/** The shared documents link this page load was opened with, if the address bar holds a valid one (read once, at mount). */
function linkFromAddressBar(): ProductionLink | null {
  try { return parseProductionLink(window.location.pathname, window.location.search); } catch { return null; }
}

/** Any production link in the address bar (a tab and an item too, e.g. from an activity e-mail), read once at mount. */
function appLinkFromAddressBar() {
  try { const l = parseAppLink(window.location.pathname, window.location.search); return l && l.kind === 'production' ? l : null; } catch { return null; }
}

/** Admins only: who has access, read-only, and the way to Admin -> Production access where every right is set (owner 2026-12-17). */
const AccessLine: React.FC<{ prod: Production; die: string; config: string }> = ({ prod, die, config }) => {
  const { t } = useTranslation('production');
  const holders = prod.members.filter((m) => m.role === 'oem' && (m.rights ?? []).includes('orders_prices')).length;
  return (
    <Box data-testid="production-access-line" sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 1.5 }}>
      <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>
        {t('access.line', { members: prod.members.length, rights: (prod.order_rights ?? 'legacy') === 'explicit' ? t('access.named', { count: holders }) : t('access.everyEngineer') })}
      </Typography>
      <Button size="small" href={productionAccessHref(die, config)} {...(isFramed() ? { target: '_blank', rel: 'noopener' } : {})} data-testid="production-access-manage" sx={{ textTransform: 'none', fontSize: 12 }}>{t('access.manage')}</Button>
    </Box>
  );
};

const ProductionPage: React.FC<{ die: string; config: string; onBack?: () => void; /** what the back arrow says (default: All productions) */ backLabel?: string; link?: ProductionLink | null;
  /** the tab a link named (not documents: that one comes with `link`) and the item inside it */
  initialTab?: TabId | 'proposals'; itemId?: string }> = ({ die, config, onBack, backLabel, link: linkProp = null, initialTab, itemId }) => {
  const { t } = useTranslation('production');
  const ui = useContentLang();
  const { user, isAdmin, role: accountRole } = useAuth();
  const email = user?.email ?? '';
  const setAssistantProduction = useAssistantPlace((s) => s.setProduction);
  useEffect(() => { setAssistantProduction({ die, config }); return () => setAssistantProduction(null); }, [die, config, setAssistantProduction]);
  // Active / Parked / Archived (owner 2026-11-16): staff only, never shown to the factory
  const { states: displayStates, reload: reloadDisplayStates } = useDisplayStates(isAdmin || accountRole === 'engineer');
  const unreadCounts = useUnreadCounts();
  const unreadDiscussion = unreadCounts?.productions[productionUnreadKey(die, config)] ?? 0;
  const [prod, setProd] = useState<Production | null>(null);
  const [data, setData] = useState<Data>(EMPTY);
  const openRemarks = (data?.threads ?? []).reduce((n, th) => n + remarkCounts(th.messages).open, 0);       // beside the unread count, never instead of it
  // a shared link (since= / ids=) opens the Documents sub-tab; "Clear" / "Show all" drops its filter for this visit
  const [link, setLink] = useState<ProductionLink | null>(linkProp);
  const [tab, setTabState] = useState<TabId>(() => {
    if (linkProp) return 'documents';
    if (initialTab) return legacyTab(initialTab) as TabId;
    const saved = readStore<string>(TAB_KEY(die, config));
    const k = saved ? legacyTab(saved) : null;
    return k && (TABS as readonly string[]).includes(k) ? (k as TabId) : 'bom';
  });
  const setTab = (v: TabId) => { setTabState(v); writeStore(TAB_KEY(die, config), v); };
  // The selected assembly step: from the link (/production/<die>/<config>/assembly?item=<step id>), a click on a step chip in Documents,
  // or a click on the graph.  While the Assembly tab shows one, the address bar carries its link, so a reload and a copy both keep it.
  const [stepSel, setStepSel] = useState<string | null>(() => (!linkProp && initialTab === 'assembly' && itemId ? itemId : null));
  const openStep = (id: string) => { setStepSel(id); setTab('assembly'); };
  // The 3D tab's selection (a step or a part): set by "Show in 3D" on a BOM row, a part card or an assembly step, or by a 3d link;
  // while one is chosen the address bar carries it (pageAddress).
  const [modelSel, setModelSel] = useState<Model3DSelection>(() => (!linkProp && initialTab === '3d' ? modelSelectionOf(itemId) : { stepId: null, partId: null }));
  const showStepIn3D = (id: string) => { setModelSel({ stepId: id, partId: null }); setTab('3d'); };
  // the Orders menu opens one order in its production (/production/<die>/<config>/orders?item=<order id>)
  const [orderSel, setOrderSel] = useState<string | null>(() => (!linkProp && initialTab === 'orders' && itemId ? itemId : null));
  const ordersDirty = React.useRef(false);                                            // a draft order has unsaved position changes: leaving the Orders tab asks first
  // "open its parts in the BOM": the BOM reads ?part= when it opens, so the first part of the order is selected there
  const showPartsInBom = (ids: string[]) => {
    try { const u = new URL(window.location.href); if (ids[0]) u.searchParams.set('part', ids[0]); window.history.replaceState(window.history.state, '', u); } catch { /* the address bar is a convenience */ }
    setTab('bom');
  };
  const showPartIn3D = (id: string) => { setModelSel({ stepId: null, partId: id }); setTab('3d'); };
  // While the page was entered by a link its address stays that link (reload / copy from the bar both work); leaving the
  // Documents view or the link's filter returns the bar to the app root.
  const pageShown = (useUIStore((s) => s.activeTab) as string) === 'production';
  useEffect(() => {
    if (isFramed() && !pageShown) return;                       // kept mounted behind the project: the frame's address is the project's now
    try {
      const want = pageAddress({ die, config, tab, stepSel, hasEntryLink: !!linkProp, link, initialTab, itemId, modelItem: modelItemOf(modelSel), framed: isFramed() });
      if (want === 'ROOT') {
        if (isProductionLinkPath(window.location.pathname) || isAppLinkPath(window.location.pathname)) window.history.replaceState(window.history.state, '', '/');
      } else if (want && want !== window.location.pathname + window.location.search) window.history.replaceState(window.history.state, '', want);
    } catch { /* no history API */ }
    if (pageShown) {
      tellFrameHost(appLinkPath({ kind: 'production', die, config }));
      if (isFramed()) window.dispatchEvent(new Event('framed-address'));
    }
  }, [linkProp, tab, link, die, config, initialTab, itemId, stepSel, modelSel, pageShown]);
  const [loading, setLoading] = useState(true);
  const [nda, setNda] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (pageShown) reportFramedPageStatus('production', prod && !loading ? 'ready' : !loading && (err || nda) ? 'unavailable' : 'loading');
  }, [pageShown, prod, loading, err, nda]);

  const [ordersOpen, setOrdersOpen] = useState(0);
  const reload = useCallback(async () => {
    try {
      const p = await productionApi.get(die, config);
      if (p.access === 'project') {
        // a member of the project that links this motor: read-only documents and the customer-visible threads, nothing else
        const [documents, threads] = await Promise.all([productionApi.documents(die, config), productionApi.threads(die, config)]);
        setProd(p);
        setData({ ...EMPTY, documents, threads });
        setTabState((cur) => ((VIEWER_TABS as readonly string[]).includes(cur) ? cur : 'documents'));
        setErr(null); setNda(false);
        return;
      }
      const [parts, bom, toolingBom, process, documents, threads, proposals, revisions] = await Promise.all([
        productionApi.parts(die, config), productionApi.bom(die, config), productionApi.bom(die, config, 'tooling').catch(() => [] as BomRow[]),
        p.scope ? Promise.resolve([] as ProcessSection[]) : productionApi.process(die, config),          // a scoped supplier has no process
        productionApi.documents(die, config), productionApi.threads(die, config), productionApi.proposals(die, config),
        productionApi.revisions(die, config),
      ]);
      setProd(p);
      setData({ parts, bom, toolingBom, process, documents, threads, proposals, revisions });
      setErr(null);
      setNda(false);
    } catch (e) {
      if (e instanceof ProductionApiError && e.ndaRequired) setNda(true);
      else setErr(t('errors.load', { reason: e instanceof Error ? e.message : String(e) }));
    } finally { setLoading(false); }
  }, [die, config, t]);
  useEffect(() => { setLoading(true); void reload(); }, [reload]);
  // a link to one revision / proposal: scroll to it once the tab has drawn it
  const scrolledTo = React.useRef('');
  useEffect(() => {
    if (!itemId || loading || scrolledTo.current === `${tab}:${itemId}`) return;
    const el = document.querySelector(`[data-item-id="${CSS.escape(itemId)}"]`);
    if (el) { scrolledTo.current = `${tab}:${itemId}`; el.scrollIntoView({ block: 'center' }); }
  }, [itemId, loading, tab, data]);

  const role = productionRole(prod, email, isAdmin);
  // the strip above the page names this production's motor with its title when that is short (lib/stripContext.shortTitle)
  const stripTitle = shortTitle(displayText(prod?.title, ui).text);
  // ... and the product revision of the motor ("Rev A"), which the production itself carries (no catalogue visibility needed)
  const stripRev = prod?.product_revision?.rev ?? '';
  useEffect(() => {
    const cur = useTabContextStore.getState().production;
    if (cur && cur.die === die && cur.config === config && ((cur.title ?? '') !== stripTitle || (cur.rev ?? '') !== stripRev)) {
      useTabContextStore.getState().setProduction({ die, config, ...(stripTitle ? { title: stripTitle } : {}), ...(stripRev ? { rev: stripRev } : {}) });
    }
  }, [die, config, stripTitle, stripRev]);
  const ctx = useMemo(() => ({
    die, config, role, email, uiLang: ui, canEdit: canEditRole(role), canOrder: (canEditRole(role) && (prod?.can_order_and_price ?? true)) || (role === 'oem' && !!prod?.can_order_and_price), costView: prod?.cost_view, productType: prod?.product_type ?? 'motor',
    reload: () => { void reload(); },
  }), [die, config, role, email, ui, reload, prod?.product_type]);
  // the separate tooling / fixtures order list (owner 2026-10-19): same table, ?list=tooling
  const toolingCtx = useMemo(() => ({ ...ctx, list: 'tooling' as const }), [ctx]);
  // the Orders tab shows how many orders are open (not cancelled); read again whenever the page reloads - a new order, a status change - for the editors only
  useEffect(() => {
    if (!prod || !ctx.canEdit || prod.access === 'project') return;
    productionApi.orders(die, config).then((o) => setOrdersOpen(o.filter((x) => x.status !== 'cancelled').length)).catch(() => setOrdersOpen(0));
  }, [prod, ctx.canEdit, die, config]);
  // the confirmation status (owner / engineers / admins): one line for the production, one per revision in the Changes tab
  const [confirm, setConfirm] = useState<ConfirmStatus | null>(null);
  useEffect(() => {
    if (!prod || !ctx.canEdit || prod.access === 'project') { setConfirm(null); return; }
    productionApi.confirmStatus(die, config).then(setConfirm).catch(() => setConfirm(null));
  }, [prod, ctx.canEdit, die, config]);
  const toolingPartIds = useMemo(() => data.toolingBom.map((r) => r.part_id), [data.toolingBom]);
  // the specification table is the motor's: an electronics production has none
  const visibleTabs = (prod?.scope
    ? TABS.filter((id) => SCOPED_TABS.includes(id))
    : visibleProductionTabs(TABS, role, data.toolingBom.length, role === 'oem' && !!prod?.can_order_and_price)
      .filter((id) => id !== 'quotes' || canEditRole(role) || (role === 'oem' && !!prod?.can_order_and_price)))
    .filter((id) => id !== 'specification' || prod?.product_type !== 'electronics');
  // a remembered tab this caller no longer has (a scoped supplier) falls back to the first one he has
  useEffect(() => { if (prod && visibleTabs.length && !visibleTabs.includes(tab)) setTabState(visibleTabs[0]); }, [prod, tab, visibleTabs]);
  // only the FACTORY has anything to acknowledge here (owner 2026-12-08): the owner, the engineers and the admins publish the revisions themselves
  const ackPending = prod && factoryAckRole(ctx.role) ? unackedRevisions(data.revisions, email) : [];
  const toAck = ackPending.length;
  const narrow = useNarrow();
  const factory = role === 'oem';                              // the factory's own layout of the head, the tabs and the parts
  const discussionLabel = `${t('tabs.discussion')} (${[unreadDiscussion > 0 ? String(unreadDiscussion) : '', openRemarks > 0 ? t('discussion.openShort', { count: openRemarks }) : ''].filter(Boolean).join(' · ')})`;
  const openTab = (v: TabId) => { if (v !== 'orders' && ordersDirty.current && !window.confirm(t('orders.unsavedLeave'))) return; if (v === 'orders') setOrderSel(null); setTab(v); };

  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 1.5, flexWrap: 'wrap' }}>
        <Typography sx={{ fontSize: 16, fontWeight: 800, color: 'var(--text-0)' }}>{die} / {config}<RevisionLabel rev={prod?.product_revision?.rev} />{prod && prod.product_type !== 'electronics' && <MotorDesignation die={die} config={config} />}{prod && <ProductionLifecycleChip die={die} config={config} isAdmin={isAdmin} />}</Typography>
        {prod && (
          <>
            {prod.spec_config && prod.spec_config !== config && <Tooltip title={t('spec.tip', { spec: prod.spec_config, built: config })}>
              <Chip size="small" color="info" variant="outlined" label={t('spec.chip', { spec: prod.spec_config })} sx={{ height: 18, fontSize: 10.5, fontWeight: 700 }} />
            </Tooltip>}
            <Chip size="small" label={t('parts.revision', { rev: prod.current_revision })} sx={{ height: 18, fontSize: 10.5, fontWeight: 700, bgcolor: 'var(--panel)', color: 'var(--text-2)' }} />
            {factory && <Tooltip title={t('col.orderQty')}><Chip size="small" data-testid="order-qty-value" label={t('factory.motors', { count: prod.order_quantity })} sx={{ height: 18, fontSize: 10.5, fontWeight: 700, bgcolor: 'var(--panel)', color: 'var(--text-2)' }} /></Tooltip>}
            {(!factory || prod.status !== 'active') && <Chip size="small" label={t(`status.${prod.status}`)} sx={{ height: 18, fontSize: 10.5, fontWeight: 700, bgcolor: 'var(--panel)', color: 'var(--text-2)' }} />}
            {displayStates && <DisplayStateMenu rec={displayStates.productions[productionStateKey(die, config)]}
              onChange={async (next, reason) => { try { await displayStateApi.set({ kind: 'production', die, config }, next, reason); } finally { reloadDisplayStates(); } }} />}
            {role && !factory && <Chip size="small" label={t(`role.${role}`)} sx={{ height: 18, fontSize: 10.5, fontWeight: 700, bgcolor: 'var(--panel)', color: 'var(--text-3)' }} />}
            <Box sx={{ minWidth: 0 }}><BilingualText value={prod.title} size={13} canConfirm={ctx.canEdit} die={die} config={config}
              tref={{ entity: 'production', entity_id: `${die}/${config}`, field: 'title' }} onChanged={ctx.reload} /></Box>
            {factory && <FactoryDownloads ctx={ctx} />}
          </>
        )}
      </Box>

      {prod && !loading && (
        // owner 2026-10-17: the tab menu stays fixed while the page scrolls; since 2026-10-30 it is in the shared header row
        <HeaderTabs tab="production">
          {/* the way out stays in the fixed menu (owner 2026-11-06): on a phone the link above scrolls away with the page */}
          <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
            {onBack && ((factory || isFramed()) && narrow ? <PhoneBack label={backLabel ?? t('back')} onClick={onBack} /> : <BackToListButton testId="production-back" label={backLabel ?? t('back')} onClick={onBack} />)}
            <Box sx={{ minWidth: 0, flex: 1 }}>
              {factory ? <FactoryTabs value={tab} tabs={visibleTabs} onChange={(v) => openTab(v as TabId)} onReselect={(v) => { if (v === 'orders') setOrderSel(null); }}
                counts={{ changes: toAck > 0 ? { n: toAck, urgent: true, tip: `${t('tabs.changes')} (${toAck})` } : undefined,
                  discussion: unreadDiscussion > 0 || openRemarks > 0 ? { n: unreadDiscussion || openRemarks, urgent: unreadDiscussion > 0, tip: discussionLabel } : undefined }} />
              : <SubTabs value={tab} onChange={openTab} onReselect={(v) => { if (v === 'orders') setOrderSel(null); }} ariaLabel={t('title')}
                items={visibleTabs.map((id) => ({ id, label: id === 'changes' && toAck > 0 ? `${t('tabs.changes')} (${toAck})` : id === 'discussion' && (unreadDiscussion > 0 || openRemarks > 0) ? discussionLabel : id === 'orders' && ordersOpen > 0 ? `${t('tabs.orders')} (${ordersOpen})` : t(`tabs.${id}`) }))} />}
            </Box>
            {isFramed() && <OwnTabIcon />}
            <ChatLink place={{ die, config }} />
          </Box>
        </HeaderTabs>
      )}

      {loading && <Box sx={{ display: 'flex', gap: 1.5, color: 'var(--text-3)', py: 3 }}><CircularProgress size={18} /><Typography sx={{ fontSize: 13 }}>{t('loading')}</Typography></Box>}
      {nda && <ProductionNdaGate onSigned={() => { void reload(); }} />}
      {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}

      {prod && !loading && (
        <>
          {/* until the revision is acknowledged this stays on every tab (owner 2026-11-15: nobody read the drawing change) */}
          {/* confirmation of every change (owner 2026-12-17): the person's own list, and for the owner / engineers / admins one status line */}
          <ToConfirmPanel ctx={ctx} lang={ui === 'zh' ? 'zh' : 'en'} />
          {confirm?.enabled && <Box sx={{ mb: 1 }}><ConfirmStatusLine block={confirm.production} label={t('confirm.productionLabel')} testId="confirm-status-production" /></Box>}
          {toAck > 0 && tab !== 'changes' && (
            <FactoryAckBanner die={die} config={config} pending={ackPending} onOpenChanges={() => setTab('changes')} onDone={() => { void ctx.reload(); }} />
          )}

          {tab === 'bom' && (
            <>
              {!factory && <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1 }}>
                <OrderQuantityEdit die={die} config={config} value={prod.order_quantity} canEdit={ctx.canEdit} onSaved={reload} />
                <HelpTip title={t('bom.tip')} />
              </Box>}
              <BomTable
                rows={data.bom}
                parts={data.parts}
                orderQuantity={prod.order_quantity}
                ctx={ctx}
                shareCostsWithOem={prod.share_costs_with_oem}
                documents={data.documents}
                threads={data.threads}
                onPartChanged={reload}
                onShowIn3D={visibleTabs.includes('3d') ? showPartIn3D : undefined}
                onOpenOrder={(id) => { setOrderSel(id); setTab('orders'); }}
              />
            </>
          )}
          {tab === 'orders' && (ctx.canEdit || ctx.canOrder) && <><OrdersPanel ctx={ctx} openId={isShopOrderId(orderSel) ? null : orderSel} onOpen={setOrderSel} onShowInBom={showPartsInBom} onShowIn3D={showPartIn3D} onChanged={reload} onDirty={(d) => { ordersDirty.current = d; }} />
            {(orderSel === null || isShopOrderId(orderSel)) && <ShopOrdersBlock ctx={ctx} parts={data.parts} openId={isShopOrderId(orderSel) ? orderSel : null} onOpened={() => setOrderSel(null)} />}
            {orderSel === null && isAdmin && <AccessLine prod={prod} die={die} config={config} />}</>}
          {tab === '3d' && <Model3DTab ctx={ctx} parts={data.parts} selection={modelSel} onSelect={setModelSel} />}
          {tab === 'tooling' && (
            <>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1 }}>
                <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('tabs.tooling')}</Typography>
                <HelpTip title={t('bom.toolingTip')} />
              </Box>
              <BomTable
                rows={data.toolingBom}
                parts={data.parts}
                orderQuantity={1}
                ctx={toolingCtx}
                shareCostsWithOem={prod.share_costs_with_oem}
                documents={data.documents}
                threads={data.threads}
                onPartChanged={reload}
              />
              <ToolingFiles ctx={toolingCtx} rows={data.toolingBom} parts={data.parts} />
            </>
          )}
          {tab === 'assembly' && <AssemblyProcess ctx={ctx} parts={data.parts} sections={data.process} documents={data.documents} stepId={stepSel} onStepChange={setStepSel} onShowIn3D={showStepIn3D} />}
          {tab === 'timeline' && <TimelineView ctx={ctx} prod={prod} />}
          {tab === 'documents' && <DocumentsPanel documents={plainDocuments(data.documents)} parts={data.parts} ctx={ctx} sections={data.process} link={link} onLinkChange={setLink} unackedFiles={unackedFiles(data.revisions, ctx.email)}
            toolingPartIds={toolingPartIds} onOpenStep={openStep} />}
          {tab === 'certification' && <CertificationPanel documents={data.documents} ctx={ctx} />}
          {tab === 'specification' && <SpecificationTab die={die} config={config} />}
          {tab === 'quotes' && (prod.scope
            ? <SupplierQuotes die={die} config={config} />
            : <OurQuotesPanel die={die} config={config} bom={data.bom} orderQuantity={prod.order_quantity} />)}
          {tab === 'checklist' && <ChecklistPanel ctx={ctx} documents={data.documents} />}
          {tab === 'tests' && <TestsPanel die={die} config={config} source={{ kind: 'production' }}
            onOpenDocument={(fileId, name) => { void downloadFile(die, config, fileId, name).catch((e) => setErr(String(e))); }}
            onLoadDocument={(fileId, onProgress) => fetchFileBlob(die, config, fileId, onProgress)} />}
          {tab === 'discussion' && <DiscussionPanel threads={data.threads} parts={data.parts} ctx={ctx} members={prod.members} revisions={data.revisions.map((r) => r.number)} focusItem={initialTab === 'discussion' ? itemId : undefined} />}
          {tab === 'discussion' && ctx.canEdit && <LegacyProposals proposals={data.proposals} parts={data.parts} />}
          {tab === 'changes' && <ChangesPanel revisions={data.revisions} currentRevision={prod.current_revision} ctx={ctx} members={prod.members} confirm={confirm} />}
        </>
      )}
    </Box>
  );
};

/** The top-level Production tab: the list, and one production once opened. */
export const ProductionTab: React.FC = () => {
  // opened by a shared documents link: that production (and its filter) wins over the remembered one
  const [entry, setEntry] = useState<ProductionLink | null>(linkFromAddressBar);
  // a link to another tab of a production (activity e-mails): that production, that tab, that item - read once
  const [appEntry, setAppEntry] = useState(appLinkFromAddressBar);
  const [sel, setSelState] = useState<{ die: string; config: string } | null>(() => {
    if (entry) return { die: entry.die, config: entry.config };
    if (appEntry) return { die: appEntry.die, config: appEntry.config };
    if (peekBareAtLoad('production')) return null;                  // the address was /production: the list shows (the URL wins, owner 2026-12-04)
    const v = readStore<{ die?: unknown; config?: unknown }>(LAST_KEY);
    return v && typeof v.die === 'string' && typeof v.config === 'string' ? { die: v.die, config: v.config } : null;
  });
  const setSel = (v: { die: string; config: string } | null) => { clearBareAtLoad('production'); setSelState(v); writeStore(LAST_KEY, v); };       // the reader chose: the address no longer decides
  // opened from a project ("Open in Production"): going up returns to that project, not to the production list (mobile audit 2026-11:
  // test -> Production -> project -> projects list)
  const [returnTab, setReturnTabState] = useState<string | null>(() => (isFramed() && sel && readStore<string>(FRAMED_RETURN_KEY) === `${sel.die}|${sel.config}` ? 'development' : null));
  const setReturnTab = (tab: string | null, of?: { die: string; config: string }) => {
    setReturnTabState(tab);
    if (isFramed()) writeStore(FRAMED_RETURN_KEY, tab && of ? `${of.die}|${of.config}` : null);         // a reload inside the frame keeps the way back to the project
  };
  const { t } = useTranslation('production');
  const goUp = () => {
    setEntry(null); setAppEntry(null); setSel(null);
    if (returnTab) { const to = returnTab; setReturnTab(null); useUIStore.getState().setActiveTab(to as never); }
  };
  // the phone's / browser's Back goes up from an open production instead of leaving the app (lib/historyLevels)
  const tabShown = (useUIStore((s) => s.activeTab) as string) === 'production';
  useEffect(() => { if (isFramed() && tabShown && !sel) reportFramedPageStatus('production', 'unavailable'); }, [tabShown, sel]);
  const canGoUp = !isFramed() || returnTab !== null;              // the frame has no list of productions: only a project it was opened from
  useHistoryLevel(!!sel && tabShown && canGoUp, goUp);
  // "Open in Production" from a project (lib/openProduction): the tab may already be mounted, so it listens
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<OpenProductionDetail>).detail;
      if (d && typeof d.die === 'string' && typeof d.config === 'string') { setEntry(null); setAppEntry(null); setSel({ die: d.die, config: d.config }); setReturnTab(typeof d.from === 'string' ? d.from : null, d); }
    };
    window.addEventListener(OPEN_PRODUCTION_EVENT, on);
    return () => window.removeEventListener(OPEN_PRODUCTION_EVENT, on);
  }, []);
  // the strip under the tabs names THIS production's motor, not the live machine (lib/stripContext.ts)
  useEffect(() => {
    useTabContextStore.getState().setProduction(sel ? { die: sel.die, config: sel.config } : null);
    return () => { useTabContextStore.getState().setProduction(null); };
  }, [sel?.die, sel?.config]);
  return (
    // No top padding on the scroller itself: a sticky child sticks below the scroller's padding, and rows showed
    // through that gap above the fixed tab menu (owner 2026-10-18).  The padding lives on the inner box.
    <Box sx={{ overflowY: 'auto', height: '100%' }}>
      <Box sx={{ px: 3, pt: 3, pb: 3 }}>
        {sel
          ? <ProductionPage key={`${sel.die}|${sel.config}`} die={sel.die} config={sel.config} onBack={canGoUp ? goUp : undefined} backLabel={returnTab === 'development' ? t('backToProject') : undefined}
              link={entry && entry.die === sel.die && entry.config === sel.config ? entry : null}
              initialTab={appEntry && appEntry.tab && appEntry.tab !== 'documents' && appEntry.die === sel.die && appEntry.config === sel.config ? appEntry.tab : undefined}
              itemId={appEntry && appEntry.die === sel.die && appEntry.config === sel.config ? appEntry.item : undefined} />
          : isFramed() ? null : <ProductionListPage onOpen={(p) => { setEntry(null); setAppEntry(null); setReturnTab(null); setSel({ die: p.die, config: p.config }); }} />}
      </Box>
    </Box>
  );
};

export default ProductionPage;
