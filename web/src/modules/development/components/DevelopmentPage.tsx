import { matchesFieldReference } from '../reviewPresentation';
import { accumulateHighlight, firstUnreadIndex, refreshUnread, unreadFor, unreadIdsOf, unreadLabel } from '../../../lib/unreadMessages';
import { useUnreadCounts } from '../../../lib/useUnreadMessages';
import { pageVisible } from '../../../lib/pageVisible';
import { dropPrepared, preparedFor } from '../../../lib/preparedMessage';
import { useHistoryLevel } from '../../../lib/historyLevels';
import { useUIStore } from '../../../stores/uiStore';
import SubTabs from '../../../components/common/SubTabs';
import { HeaderRight, HeaderTabs } from '../../../components/common/PanelHeader';
  import ChatLink from '../../../components/common/ChatLink';
  import { OwnTabIcon } from '../../../components/common/FramedShell';
  import { cadApi } from '../projectCad';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
  import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle,
  Divider, FormControlLabel, IconButton, MenuItem, Paper, Select, Stack, Switch, TextField, ToggleButton, ToggleButtonGroup,
  Tooltip, Typography, Checkbox,
} from '@mui/material';
  import AddIcon from '@mui/icons-material/Add';
  import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
  import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
  import HelpTip from '../../../components/common/HelpTip';
  import ViewModeToggle, { useViewMode } from '../../../components/common/ViewModeToggle';
  import { VIEW_MODE_KEYS } from '../../../lib/viewMode';
  import ProjectOverview from './ProjectOverview';
  import ProjectFamily, { ProjectPath } from './ProjectFamily';
  import { ProjectMotorChips } from '../../../components/common/TabContextStrip';
  import { stripContextFor } from '../../../lib/stripContext';
  import { useTabContextStore } from '../../../stores/tabContextStore';
  import BackToListButton from '../../../components/common/BackToListButton';
  import { DisplayStateRowControl, DisplayStateFilter, WokeBadge } from '../../../components/common/DisplayStateControl';
  import { activityAfter, filterCounts, filterRows, stateOf, type DisplayFilter, type DisplayState } from '../../../lib/displayState';
  import { displayStateApi, useDisplayStates } from '../../../lib/displayStateApi';
  import MotorRevisionText from '../../../components/common/MotorRevisionText';
  import MotorDesignation from '../../../components/common/MotorDesignation';
  import { useAuth } from '../../../contexts/AuthContext';
  import { useTranslation } from 'react-i18next';
  import { developmentApi, DevelopmentApiError } from '../api';
  import type { Completeness, DevelopmentSchema, ProjectMotor, ProjectMotorPickerItem, ProjectSnapshot, ProjectSummary, ProjectThreadMessage, SpecSnapshot, SpecState } from '../types';
  import { canApplyMigrationPreview, migrationS1Candidate, type MigrationPreviewView } from '../migrationPresentation';
  import { formatDiffLabel, formatDiffValue, semanticSpecificationDiff } from '../specificationDiff';
  import { createDraftSaveCoordinator, invertedWindowFieldIds, mergeDraftAfterApply, requiredFieldIds, wizardCompleteness, withSpecDefaults, type SpecDraft } from '../wizardState';
import { pointAboveMaximum } from '../speedLimits';
  import type { CatalogController } from '../controllerCatalog';
  import { submitFailureKind, submitFailureKey } from '../submitFailure';
  import { MotorOpenActions } from '../MotorOpenActions';
import { createErrorText, createPayload, createReady } from '../createProject';
import { shownStatus } from '../projectStage';
import AgentPendingPanel from './AgentPendingPanel';
  import { VariantControls } from './VariantControls';
  import { OrderMotorButton } from './OrderMotorButton';
  import { useAssistantPlace } from '../../../lib/assistantPlace';
  import { createFromHandoff } from '../../../lib/support';
  import ProjectDocuments from './ProjectDocuments';
import ProjectProductions from './ProjectProductions';
import { machiningText } from '../machiningText';
  import ProjectModel3DTabLabel from '../../../components/model3d/ProjectModel3DTabLabel';   // tab "3D model" (owner 2026-11-22); the viewer is lazy
  import { lazy as lazyModel3d, Suspense as Model3DSuspense } from 'react';
  import { watchChunkImport as watchModel3dChunk } from '../../../lib/chunkReload';
  import ContractTabLabel from '../../../components/contract/ContractTabLabel';   // section "Contract" (owner 2026-11-22); the section is lazy
  import { useContractVisible } from '../../../components/contract/contractModel';
  import CertificationTabLabel from '../../../components/certification/CertificationTabLabel';   // section "Certification" (owner 2026-12-05); lazy like the Contract one
  import { useCertificationVisible } from '../../../components/certification/certificationModel';
  import { useStrengthVisible } from '../../structural/useStrengthVisible';
  import { hasSimulationUI, tabVisible } from '../../../lib/accessUi';
  import { stampText } from '../../../lib/stampText';
import { mayLeave } from '../../../lib/unsavedPage';
  import { lazy as lazyContract, Suspense as ContractSuspense } from 'react';
  import { watchChunkImport as watchContractChunk } from '../../../lib/chunkReload';
  import CostEstimateWizard from './costEstimate/CostEstimateWizard';
  import ProjectQuote from './ProjectQuote';
  import { hasProductionView, type ProjectProductionEntry } from '../projectProductions';
  import ProjectCover from './ProjectCover';
  import SpecView, { SpecViewSwitch, useSpecViewMode } from './specWizard/SpecView';
  import { useSpecFields } from './specWizard/useSpecFields';
  import { buildWizardSteps, stepCommentRefs } from './specWizard/steps';
  import { wizardProfile } from './specWizard/profile';
  import { ProjectMotorTests } from '../ProjectMotorTests';
  import { ActivityChip } from '../ActivityChip';
  import { ProjectStatusBar, VariantStageBar } from '../StageBar';
  import { useProjectActivity } from '../useProjectActivity';
  import { isRecommended } from '../projectFlags';
  import PersonAddAlt1OutlinedIcon from '@mui/icons-material/PersonAddAlt1Outlined';
  import { RequirementTable } from './RequirementTable';
  import { checkedMotors, type ProjectRequirements } from '../requirementCheck';
  import { openProjectMotor, openProjectMotorByRef } from '../../../lib/openProjectMotor';
  import { isFramed, reportFramedPageStatus, showFramedAddress } from '../../../lib/framed';
  import { headerFlags, latestAndRecommended, motorColor, orderByGroup, variantKey } from '../motorGroups';
  import HistoryIcon from '@mui/icons-material/History';
  import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
  import { useProjectStripContext } from '../projectStripContext';
  import { SharedComparisonTable } from '../../../components/compare/SharedComparisonTable';
  import { comparisonRankGroup, developmentComparisonColumns, developmentComparisonRows } from '../comparisonRows';
  import { specPointRefs } from '../specPoints';
  import { claimProjectOpenIntent, projectOpenEvent, restoreProjectOpenIntent } from '../projectOpenIntent.ts';
  import { snapshotSourceKey } from '../pickerModel';
  import { LinkMotorDialog } from './LinkMotorDialog';
  import { acceptedProjectStatus, allowedProjectStatuses, cancelProjectStatus, pendingStatusForProject, proposeProjectStatus, visibleProjectVersions } from '../motorStatus';
  import { NARROW } from '../../../lib/narrowLayout';
  import { clearView, readView, text, writeView } from '../../../lib/viewMemory';
  import { audienceBlockedReason, choiceFor, fixedAudience, isInternal, reconcileChoice, replyPayload, type AudienceChoice } from '../internalMessage';
  import { MessageAudience } from './MessageAudience';
  import { FRAMED_VIEW_KEY, developmentViewScope, framedKeptView, parseDevelopmentView, restorableView, type DevelopmentView } from '../viewState';
  import { appLinkPath, newProjectIntent, parseAppLink, takeBareAtLoad, type AppLink } from '../../../lib/appLink';
  import DigestSettings from '../../../components/digest/DigestSettings';
  import { PROJECT_TYPES, projectTypeOf, setProjectType, type ProjectType } from '../projectType';
import { hasMotorsTab } from '../projectTabs';
  import ProjectTypeIcon from './ProjectTypeIcon';
  import TypedSpecForm from './TypedSpecForm';
  import ControllerSpecForm from './ControllerSpecForm';
const ProjectModel3D = lazyModel3d(watchModel3dChunk(() => import('../../../components/model3d/ProjectModel3D')));   // tab "3D model" (owner 2026-11-22): the viewer loads when the tab opens
const ProjectCertification = lazyContract(watchContractChunk(() => import('../../../components/certification/ProjectCertification')));   // loads when the tab opens
const ProjectContract = lazyContract(watchContractChunk(() => import('../../../components/contract/ProjectContract')));   // section "Contract" (owner 2026-11-22): loads when the tab opens
const StrengthRuns = lazyModel3d(watchModel3dChunk(() => import('../../structural/StrengthRuns')));   // tab "Strength" (owner 2026-12-26)
const ProjectMachining = lazyModel3d(watchModel3dChunk(() => import('./ProjectMachining')));   // tab "Machining" (owner 2026-12-30): the 3-D viewer loads when the tab opens
const ProjectSchemas = lazyModel3d(watchModel3dChunk(() => import('./ProjectSchemas')));   // tab "Schemas" (owner 2026-12-26): the diagram canvas loads when the tab opens
type ViewTab = 'specification' | 'schemas' | 'motors' | 'strength' | 'messages' | 'documents' | 'production' | 'quote' | 'cost' | 'model3d' | 'machining' | 'contract' | 'certification';
const DEFAULT_DRAFT: SpecDraft = { schema_version: 2, fields: {}, mission_profile: [], production: {} };
/** The ONE progress number everywhere (owner 2026-11-06): the required fields ANSWERED of all required.  A field marked "Answer later" is not
 *  answered; `filled_required` of the API counts it, so it is only the fallback of an answer that has no `answered`. */
const completenessNumbers = (c?: Completeness) => ({ filled: c?.answered ?? c?.filled_required ?? c?.filled ?? 0, total: c?.total_required ?? c?.required ?? 0 });
/** The customer-side words of a refused value (the server's text is English and technical). */
/** The buttons of a row stay in view while a table wider than the window is scrolled; on a phone they would take half of it. */
const STAYS_RIGHT = { position: { md: 'sticky' }, right: 0, zIndex: 1, bgcolor: 'var(--panel)', boxShadow: { md: '-1px 0 0 var(--line-soft)' } } as const;
const rejectedText = (tr: (key: string) => string, message: string) => /outside allowed range/.test(message) ? tr('saveRejected.range') : /number required/.test(message) ? tr('saveRejected.number') : tr('saveRejected.other');
/** The submitted version of a loaded specification: its number, its date and the revision at which the draft equals it (null = changed since). */
const submittedFrom = (project: string, sp: SpecState) => sp.submitted ? { project, version: sp.submitted.version, at: sp.submitted.submitted_at ?? null, atRevision: sp.submitted.unchanged ? sp.revision : null } : null;
const normaliseDraft = (value: unknown): SpecDraft => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return { ...DEFAULT_DRAFT, fields: {}, production: {} };
  const d = value as SpecDraft;
  return withSpecDefaults({ ...DEFAULT_DRAFT, ...d, fields: { ...(d.fields ?? {}) }, production: { ...((d.production && typeof d.production === 'object') ? d.production as object : {}) }, mission_profile: Array.isArray(d.mission_profile) ? d.mission_profile : [] });
};
/** Project list, specification wizard and collaboration views for the Development tab. */
export default function DevelopmentPage() {
  // 'controller' too: the Supply step's battery block reads it (useTranslation suspends until a namespace is loaded; asking for it here
  // makes that wait happen when the page opens, not in the middle of a click on the Supply step after a reload)
  const { t: tr, i18n } = useTranslation(['development', 'controller', 'controllerProject']);
  const ct = (key: string, args?: Record<string, unknown>) => tr(key, { ns: 'controllerProject', ...args });
  const { user, isAdmin, role, enforced, canSolve } = useAuth();
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [selected, setSelected] = useState<ProjectSummary | null>(null);
  const [schema, setSchema] = useState<DevelopmentSchema | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [view, setView] = useState<ViewTab>('specification');
  const viewRef = useRef(view); viewRef.current = view;
  const contractVisible = useContractVisible(selected?.id);   // the server decides (staff, owner, members who see prices); null = not known yet
  useEffect(() => { if (view === 'contract' && contractVisible === false) setView('specification'); }, [view, contractVisible]);
  const strengthVisible = useStrengthVisible(selected?.id, isAdmin || role === 'engineer');
  useEffect(() => { if (view === 'strength' && strengthVisible === false) setView('specification'); }, [view, strengthVisible]);
  const certificationVisible = useCertificationVisible(selected?.id);   // the server decides (members, staff; never a factory account); null = not known yet
  useEffect(() => { if (view === 'certification' && certificationVisible === false) setView('specification'); }, [view, certificationVisible]);   // a remembered Contract view the caller may not open
  const [viewMode, setViewMode] = useViewMode(VIEW_MODE_KEYS.development, 'cards');
  // a closed project leaves the list; the box brings the closed ones back (owner 2026-11-12)
  const [showClosed, setShowClosed] = useState(false);
  const unreadCounts = useUnreadCounts();
  const projectUnread = (p: ProjectSummary) => unreadFor(unreadCounts, 'projects', p.id, p.unread_messages);
  const [shownUnread, setShownUnread] = useState<ReadonlySet<string>>(new Set());   // messages that were unread when the thread was opened
  const markedUpToRef = useRef('');
  const [visibleTick, setVisibleTick] = useState(0);
  const [createOpen, setCreateOpen] = useState(false);
  const requestAssistantOpen = useAssistantPlace((s) => s.requestOpen);
  const setAssistantProject = useAssistantPlace((s) => s.setProject);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [linkOpen, setLinkOpen] = useState(false);
  const [renameTo, setRenameTo] = useState<string | null>(null);   // the rename dialog of staff: open while not null
  const [title, setTitle] = useState('');
  const [org, setOrg] = useState('');
  const [newType, setNewType] = useState<ProjectType>('motor');
  const [pendingType, setPendingType] = useState<ProjectType | null>(null);
  const [projectId, setProjectId] = useState('');
  const [email, setEmail] = useState('');
  const [memberRole, setMemberRole] = useState('customer');
  const [memberPrices, setMemberPrices] = useState(false);
  const [messageRestricted, setMessageRestricted] = useState(false);
  const [audienceState, setAudienceState] = useState<AudienceChoice | null>(null);          // staff's explicit audience of the composer (internalMessage.ts)
  const [reviewTargetId, setReviewTargetId] = useState<string | null>(null);   // the note the user clicked to answer (null = a new note)
  const [reviewAudienceState, setReviewAudienceState] = useState<AudienceChoice | null>(null);   // the same for the field / section review dialog
  const [picker, setPicker] = useState<{ this_project: ProjectMotorPickerItem[]; catalog: ProjectMotorPickerItem[] }>({ this_project: [], catalog: [] });
  const [snapshots, setSnapshots] = useState<ProjectSnapshot[]>([]);
  const [showAllVersions, setShowAllVersions] = useState(false);
  // the variant header rows span the whole (wide) comparison table; their content is pinned to the visible width of the
  // Motors view so the controls stay on the page while the table itself scrolls sideways (owner 2026-10-27)
  const motorsViewRef = useRef<HTMLDivElement | null>(null);
  const [motorsViewW, setMotorsViewW] = useState(0);
  const [unlinkTarget, setUnlinkTarget] = useState<ProjectMotor | null>(null);
  const [pendingProjectStatus, setPendingProjectStatus] = useState<import('../motorStatus').PendingProjectStatus | null>(null);
  const [historyDetail, setHistoryDetail] = useState<ProjectMotor | null>(null);
  const [spec, setSpec] = useState<SpecState | null>(null);
  const [migrationPreview, setMigrationPreview] = useState<Awaited<ReturnType<typeof developmentApi.migrationPreview>>['preview'] | null>(null);
  const [migrationOpen, setMigrationOpen] = useState(false);
  const [migrationAck, setMigrationAck] = useState(false);
  const [migrationBusy, setMigrationBusy] = useState(false);
  const [step, setStep] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [submitError, setSubmitError] = useState<string[]>([]);
  const [submittedVersion, setSubmittedVersion] = useState<{ project: string; version: number } | null>(null);
  const [submitConflict, setSubmitConflict] = useState(false);
  // the newest submitted version, kept for good (loaded with the specification): shown on the Review page after a reload too
  const [submitted, setSubmitted] = useState<{ project: string; version: number; at: string | null; atRevision: number | null } | null>(null);
  // answers the server refused at the last save (one bad value never blocks the rest): field id -> customer-side reason
  const [rejected, setRejected] = useState<Record<string, string>>({});
  const saveResultRef = useRef<(project: string, result: SpecState) => void>(() => {});
  // "New project" asked from another page (a new account's first screen)
  useEffect(() => {
    const open = () => { try { sessionStorage.removeItem('development.newProject'); } catch { /* storage blocked */ } setError(''); setCreateOpen(true); };
    try { if (sessionStorage.getItem('development.newProject')) open(); } catch { /* storage blocked */ }
    if (isFramed()) return;                                   // the frame shows one project; a new one starts in a tab of its own
    window.addEventListener('development:new-project', open);
    return () => window.removeEventListener('development:new-project', open);
  }, []);
  const [catalog, setCatalog] = useState<CatalogController[]>([]);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [messages, setMessages] = useState<ProjectThreadMessage[]>([]);
  // the productions of the linked motors (owner 2026-11-02: derived on the server from linked_motors) and the board / assembly
  // productions linked by hand (owner 2026-12-14)
  const [productions, setProductions] = useState<ProjectProductionEntry[]>([]);
  const [productionsRev, setProductionsRev] = useState(0);
  useEffect(() => {
    const id = selected?.id;
    setProductions([]);
    if (!id) return;
    let live = true;
    void developmentApi.productions(id).then((rows) => { if (live) setProductions(rows); }).catch(() => { /* no production view */ });
    return () => { live = false; };
  }, [selected?.id, productionsRev]);
  const [message, setMessage] = useState('');
  const [messageFieldRef, setMessageFieldRef] = useState('');
  useEffect(() => {                                 // a text the assistant prepared: into the field, sent only by the person
    const text = view === 'messages' && selected ? preparedFor({ project_id: selected.id }) : '';
    if (text) { dropPrepared(); setMessage(text); }
  }, [view, selected?.id]);
  const [reviewField, setReviewField] = useState('');
  const [reviewComment, setReviewComment] = useState('');
  const [fieldReviewOpen, setFieldReviewOpen] = useState(false);
  const [reloadPreview, setReloadPreview] = useState<{ project: string; token: string; fresh: SpecState } | null>(null);
  const [motors, setMotors] = useState<ProjectMotor[]>([]);
  const [requirements, setRequirements] = useState<ProjectRequirements | null>(null);   // the specification's rows: the server sends them to staff only
  const [pickedMotor, setPickedMotor] = useState('');
  useProjectStripContext(selected, motors);   // the strip under the tabs names this project and its motors
  const activity = useProjectActivity(view === 'motors' || view === 'specification' ? selected?.id : null);   // live runs, queue place + ETA and the five stages of the project's motors: one poll per project, 30 s, only while the page is visible
  const activityRows = activity.rows;
  useEffect(() => {
    const el = motorsViewRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => setMotorsViewW(el.clientWidth));
    ro.observe(el);
    setMotorsViewW(el.clientWidth);
    return () => ro.disconnect();
  }, [view, selected?.id]);
  const projectEpochRef = useRef(0);
  const projectOpenEpochRef = useRef(0);
  const projectOpenInFlightRef = useRef('');
  const motorLoadEpochRef = useRef(0);
  const failedOpenIntentRef = useRef('');
  const [versions, setVersions] = useState<SpecSnapshot[]>([]);
  const [compareVersions, setCompareVersions] = useState<[number, number] | null>(null);
  const [versionA, setVersionA] = useState<SpecSnapshot | null>(null);
  const [versionB, setVersionB] = useState<SpecSnapshot | null>(null);
  const [lang, setLang] = useState(i18n.resolvedLanguage || document.documentElement.lang || 'en');
  const canManageGlobally = isAdmin || role === 'engineer';
  // Active / Parked / Archived (owner 2026-11-16): staff only; customers keep the "show closed" box exactly as before
  const { states: displayStates, reload: reloadDisplayStates } = useDisplayStates(canManageGlobally);
  const [displayFilter, setDisplayFilter] = useState<DisplayFilter>('active');        // never remembered: a list opens on Active after a look at the archive
  const projectState = (p: ProjectSummary) => stateOf(displayStates?.projects, p.id);
  const projectWoke = (p: ProjectSummary) => activityAfter(displayStates?.projects[p.id], [p.updated_at, p.spec_submitted?.at], projectUnread(p));
  const setProjectState = async (p: ProjectSummary, next: DisplayState, reason: string) => {
    try { await displayStateApi.set({ kind: 'project', project_id: p.id }, next, reason); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    reloadDisplayStates();
  };
  const staffLists = canManageGlobally && !!displayStates;
  const canEditSpec = !!selected && selected.can_edit_spec === true;
  const canEditProject = !!selected && (canManageGlobally || selected.can_edit === true);
  const canManageProjectMotors = canManageGlobally && canEditProject;
  const profile = spec ? wizardProfile(spec.draft as SpecDraft) : 'industrial';
  const sections = useMemo(() => schema ? buildWizardSteps(schema, profile, { staff: canManageGlobally }) : [], [schema, profile, canManageGlobally]);
  // the catalogue of complete controllers (read-only reference data); the picker degrades to free text without it
  useEffect(() => {
    if (!user?.email) return;
    let live = true;
    void developmentApi.controllerCatalog().then((rows) => { if (live) setCatalog(rows); }).catch(() => { if (live) setCatalog([]); });
    return () => { live = false; };
  }, [user?.email]);
  const completeness = spec ? wizardCompleteness(sections, spec.draft as SpecDraft) : undefined;
  const completeCounts = completenessNumbers(completeness);
  const draftRef = useRef<SpecDraft>(DEFAULT_DRAFT);
  const revisionRef = useRef(0);
  const saveCoordinator = useMemo(() => createDraftSaveCoordinator<SpecDraft>(async (project, draft, revision) => {
    const result = await developmentApi.saveDraft(project, draft as Record<string, unknown>, revision);
    saveResultRef.current(project, result);
    return result;
  }), []);
  const saveFailed = useRef(false);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const projectToken = useRef('');
  const currentProject = selected?.id ?? '';
  const currentProjectRef = useRef(currentProject);
  currentProjectRef.current = currentProject;
  const isCurrentProject = (id: string, token: string) => projectToken.current === token && currentProjectRef.current === id;
  useEffect(() => {
    const onLang = (lng: string) => setLang(lng);
    i18n.on('languageChanged', onLang);
    return () => { i18n.off('languageChanged', onLang); };
  }, [i18n]);
  const refreshProjects = useCallback(async () => {
    const epoch = projectEpochRef.current;
    setLoading(true); setError('');
    try {
      const [list, s] = await Promise.all([developmentApi.list(), developmentApi.schema()]);
      if (epoch === projectEpochRef.current) { setProjects(list); if (!currentProjectRef.current) setSchema(s); }
    } catch (e) { if (epoch === projectEpochRef.current) setError(e instanceof Error ? e.message : String(e)); }
    finally { if (epoch === projectEpochRef.current) setLoading(false); }
  }, []);
  // Only when the account really changed.  An effect also re-runs without any change (React's StrictMode replays every effect of a
  // subtree that comes back from a Suspense fallback): that replay used to run this reset and throw the customer out to the project list.
  const resetForIdentity = useRef<string | null>(null);
  useEffect(() => {
    const identity = user?.email ?? '';
    if (resetForIdentity.current === identity) return;
    resetForIdentity.current = identity;
    if (saveTimer.current) { clearTimeout(saveTimer.current); saveTimer.current = null; }
    projectEpochRef.current += 1;
    projectOpenEpochRef.current += 1;
    projectOpenInFlightRef.current = '';
    failedOpenIntentRef.current = '';
    projectToken.current = `identity:${user?.email ?? 'signed-out'}:${Date.now()}`;
    setHistoryDetail(null);
    currentProjectRef.current = '';
    setSelected(null); setSpec(null); setProjects([]); setMessages([]); setMotors([]); setRequirements(null); setSnapshots([]); setShowAllVersions(false); setPendingProjectStatus(null); setVersions([]); setCompareVersions(null);
    setReloadPreview(null); setMigrationOpen(false); setMigrationPreview(null); setMigrationAck(false); setFieldReviewOpen(false); setReviewField(''); setReviewComment('');    setError(''); setBusy(false); setLinkOpen(false); setUnlinkTarget(null); setSubmitError([]); setFieldErrors({});
    draftRef.current = { ...DEFAULT_DRAFT }; revisionRef.current = 0;
    // this reset cancels an open already in flight: a project link not yet opened must survive it (the link used to land on the list)
    if (linkTarget.current) { try { sessionStorage.setItem('development.openProject', linkTarget.current.id); } catch { /* storage blocked */ } }
    if (user?.email) void refreshProjects();
  }, [user?.email, refreshProjects]);
  const loadProject = useCallback(async (p: ProjectSummary, requestedEpoch?: number): Promise<boolean> => {
    if (!mayLeave()) return true;                         // a diagram with unsaved changes stays open
    const openEpoch = requestedEpoch ?? ++projectOpenEpochRef.current;
    if (selected && spec) {
      try { await flushSaveRef.current(); }
      catch {
        if (openEpoch !== projectOpenEpochRef.current) return true;
        setError(tr('saveFailedShort')); return false;
      }
    }
    if (openEpoch !== projectOpenEpochRef.current) return true;
    const identityEpoch = projectEpochRef.current;
    setSelected(p); setView('specification'); setStep(0); setSpec(null); setMessages([]); setMotors([]); setRequirements(null); setSnapshots([]); setShowAllVersions(false); setPendingProjectStatus(null); setError(''); setBusy(false); setLinkOpen(false); setUnlinkTarget(null); setHistoryDetail(null); motorLoadEpochRef.current += 1; setSubmitError([]);
    setReloadPreview(null); setMigrationOpen(false); setMigrationPreview(null); setMigrationAck(false); setFieldReviewOpen(false); setReviewField(''); setReviewComment('');    setVersions([]); setCompareVersions(null); setVersionA(null); setVersionB(null); setFieldErrors({}); setRejected({}); setSubmitted(null); setMessageFieldRef('');
    const token = `${p.id}:${Date.now()}`; projectToken.current = token; currentProjectRef.current = p.id;
    try {
      const [detail, sp] = await Promise.all([developmentApi.get(p.id), developmentApi.spec(p.id)]);
      if (projectToken.current !== token || identityEpoch !== projectEpochRef.current) return true;      void developmentApi.thread(p.id).then((thread) => { if (projectToken.current === token && currentProjectRef.current === p.id) setMessages(thread); }).catch(() => {});
      {
        const versionSchema = sp.schema ?? await developmentApi.schema(sp.schema_version ?? 1);
        if (projectToken.current !== token || identityEpoch !== projectEpochRef.current) return true;
        setSchema(versionSchema);
      }
      const loadedDraft = { ...normaliseDraft(sp.draft), schema_version: sp.schema_version ?? 1 };
      setSelected(detail); setSpec({ ...sp, draft: loadedDraft }); setSubmitted(submittedFrom(p.id, sp));
      draftRef.current = loadedDraft; revisionRef.current = sp.revision; saveCoordinator.setRevision(p.id, sp.revision);
      return true;
    } catch (e) {
      if (projectToken.current !== token || identityEpoch !== projectEpochRef.current) return true;
      setError(e instanceof Error ? e.message : String(e)); return false;
    }
  }, [selected, spec]);
  // A reload reopens the same project, tab and card (lib/viewMemory.ts).  Once per identity, after the project list is
  // known; a pending "open this project" link wins; a project that is gone or no longer visible is dropped silently.
  const viewRestoredFor = useRef('');
  const restoringView = useRef(false);
  const [pendingView, setPendingView] = useState<DevelopmentView | null>(null);
  useEffect(() => {
    const identity = user?.email;
    if (!identity || loading || selected || viewRestoredFor.current === identity) return;
    viewRestoredFor.current = identity;
    if (takeBareAtLoad('development')) return;           // the address was /projects: the list shows, the remembered project does not open (the URL wins, owner 2026-12-04)
    let linkPending = false;
    try { linkPending = !!sessionStorage.getItem('development.openProject'); } catch { /* storage blocked */ }
    const saved = readView(developmentViewScope(identity), parseDevelopmentView);
    const known = saved ? projects.find((item) => item.id === saved.project) : undefined;
    if (!saved || !known || linkPending) { if (saved && !known) clearView(developmentViewScope(identity)); return; }
    restoringView.current = true;
    void loadProject(known).then((opened) => {
      if (opened) { setPendingView(saved); return; }
      restoringView.current = false;
      clearView(developmentViewScope(identity)); setSelected(null); setSpec(null); setError('');
    });
  }, [user?.email, loading, projects, selected, loadProject]);
  useEffect(() => {
    if (!pendingView || !selected || !spec || selected.id !== pendingView.project) return;
    const next = restorableView(pendingView, sections.map((item) => item.id), canManageGlobally);
    setPendingView(null);
    setStep(next.step);
    if (next.view === 'specification') { setView('specification'); if (next.step > 0) showCard(next.step); } else void openTab(next.view);
    restoringView.current = false;
  }, [pendingView, selected, spec, sections.length, canManageGlobally]);
  useEffect(() => {
    const identity = user?.email;
    if (!identity || viewRestoredFor.current !== identity || restoringView.current || pendingView) return;
    if (selected) writeView(developmentViewScope(identity), { project: selected.id, view, step, stepId: sections[step]?.id });
    else clearView(developmentViewScope(identity));
  }, [user?.email, selected?.id, view, step, pendingView]);
  // in the chat's frame the address follows the project and its view: a reload comes back here
  const shown = (useUIStore((s) => s.activeTab) as string) === 'development';
  useEffect(() => {
    if (shown && selected && !linkTarget.current) showFramedAddress(appLinkPath({ kind: 'project', id: selected.id, view }));
  }, [shown, selected?.id, view]);
  // A link to a project (/projects/<id>[/<view>][?die=&config=], e.g. from an activity e-mail): open that project once, on the view
  // the link names.  Read from the address bar once at mount; the link then leaves the bar (a reload goes back to the remembered view).
  const linkSchema = useRef('');                         // .../schemas?item=<id>: the diagram the link named
  const linkTarget = useRef<Extract<AppLink, { kind: 'project' }> | null>(null);
  const linkRead = useRef(false);
  const linkItem = useRef<{ id: string; item: string } | null>(null);     // the document the link names; the documents view takes it once
  const linkModel = useRef<{ id: string; item: string } | null>(null);    // .../model3d?item=<model>.v<number>: the model editor takes it once
  const openSpecAfterCreate = useRef(false);        // set by /projects?new=spec for a customer account: after Create open the specification + assistant
  useEffect(() => {
    if (linkRead.current) return;
    linkRead.current = true;
    let link: AppLink | null = null;
    try { link = parseAppLink(window.location.pathname, window.location.search); } catch { /* no window */ }
    if (link && link.kind === 'new') {
      // /projects?new=spec (the launch mail's "Describe your motor"): the New project dialog; consumed at once so Back / reload cannot make a second project
      const intent = newProjectIntent(link, canManageGlobally);
      if (intent) {
        openSpecAfterCreate.current = intent.openSpecAfterCreate;
        setCreateOpen(intent.openDialog);
        try { window.history.replaceState(window.history.state, '', intent.consumeTo); } catch { /* no history */ }
        if (intent.handoff) {
          // the assistant's hand-off after a sign-up: create the project with the gathered values, open its Specification and the chat
          void createFromHandoff(intent.handoff).then(async (made) => {
            openSpecAfterCreate.current = false;
            await refreshProjects();
            window.dispatchEvent(new CustomEvent(projectOpenEvent, { detail: { projectId: made.project.id } }));
            requestAssistantOpen();
          }).catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
        }
      }
      return;
    }
    if (!link || link.kind !== 'project') return;
    linkTarget.current = link;
    linkItem.current = link.view === 'documents' && link.item ? { id: link.id, item: link.item } : null;
    linkModel.current = link.view === 'model3d' && link.item ? { id: link.id, item: link.item } : null;
    if (user?.email) viewRestoredFor.current = user.email;       // the link wins over the remembered project
    try { sessionStorage.setItem('development.openProject', link.id); } catch { /* the event below still carries the id */ }
    window.dispatchEvent(new CustomEvent(projectOpenEvent, { detail: { projectId: link.id } }));
    try { if (!isFramed() && appLinkPath(link) === window.location.pathname + window.location.search) window.history.replaceState(window.history.state, '', '/'); } catch { /* no history */ }
  }, []);
  useEffect(() => {
    const openProject = async (projectId: string | null | undefined): Promise<boolean> => {
      if (!projectId) return true;
      if (projectOpenInFlightRef.current === projectId) return true;
      if (selected?.id === projectId && spec) { setView('specification'); return true; }
      projectOpenInFlightRef.current = projectId;
      const openEpoch = ++projectOpenEpochRef.current;
      try {
        const known = projects.find((p) => p.id === projectId);
        if (known) return await loadProject(known, openEpoch);
        const project = await developmentApi.get(projectId);
        if (openEpoch !== projectOpenEpochRef.current) return true;
        return await loadProject(project, openEpoch);
      } catch (e) {
        if (openEpoch !== projectOpenEpochRef.current) return true;
        setError(e instanceof Error ? e.message : String(e)); return false;
      } finally {
        if (projectOpenInFlightRef.current === projectId) projectOpenInFlightRef.current = '';
      }
    };
    const openClaimed = (projectId: string) => {
      void openProject(projectId).then((opened) => {
        if (!opened) {
          failedOpenIntentRef.current = projectId;
          try { restoreProjectOpenIntent(sessionStorage, projectId); } catch { /* storage unavailable */ }
        }
      });
    };
    const consumePending = () => {
      try {
        const queued = sessionStorage.getItem('development.openProject');
        if (queued && queued === failedOpenIntentRef.current) return;
        const pending = claimProjectOpenIntent(sessionStorage);
        if (pending) openClaimed(pending);
      } catch { /* session storage is unavailable in some embedded contexts */ }
    };
    const onOpenProject = (event: Event) => {
      const projectId = (event as CustomEvent<{ projectId?: string }>).detail?.projectId;
      if (!projectId) return;
      failedOpenIntentRef.current = '';
      try { claimProjectOpenIntent(sessionStorage, projectId); } catch { /* the event still carries the project id */ }
      openClaimed(projectId);
    };
    consumePending();
    window.addEventListener(projectOpenEvent, onOpenProject);
    return () => window.removeEventListener(projectOpenEvent, onOpenProject);
  }, [projects, selected?.id, spec, loadProject]);
  const enqueueSave = useCallback((project: string, value: SpecDraft, token: string) => {
    setSaving(true); setSaveError(''); saveFailed.current = false;
    const current = () => projectToken.current === token && currentProjectRef.current === project;
    const pending = saveCoordinator.enqueue(project, value, current).then(() => {
      if (!current()) return;
      revisionRef.current = saveCoordinator.revision(project);
      setSpec((old) => old ? { ...old, revision: revisionRef.current, completeness: wizardCompleteness(sections, draftRef.current) } : old);
    }).catch((e: unknown) => {
      saveFailed.current = true;
      if (current()) setSaveError(tr('saveFailedShort'));
      throw e;
    }).finally(() => { if (current() && value === draftRef.current && !saveTimer.current) setSaving(false); });
    return pending;
  }, [saveCoordinator, sections, tr]);
  const flushSave = useCallback(async () => {
    if (saveTimer.current) { clearTimeout(saveTimer.current); saveTimer.current = null; }
    if (!selected || !spec || !canEditSpec) return;
    const project = selected.id; const token = projectToken.current; const snapshot = draftRef.current;
    await enqueueSave(project, snapshot, token);
    await saveCoordinator.flush();
    if (saveFailed.current) throw new Error('Draft save failed');
  }, [selected, spec, canEditSpec, enqueueSave, saveCoordinator]);
  const flushSaveRef = useRef<() => Promise<void>>(async () => {});
  flushSaveRef.current = flushSave;
  const reloadDraft = async () => {
    if (!selected) return;
    const project = selected.id, token = projectToken.current;
    if (saveTimer.current) { clearTimeout(saveTimer.current); saveTimer.current = null; }
    await saveCoordinator.flush().catch(() => {});
    try {
      const fresh = await developmentApi.spec(project);
      if (projectToken.current === token && currentProjectRef.current === project) setReloadPreview({ project, token, fresh });
    } catch { if (projectToken.current === token) setError(tr('reloadFailed')); }
  };
  // Apply of an assistant proposal: the server's draft moved on, not the person's.  The form follows it without a question, whatever was typed
  // meanwhile stays and is saved on top at the new revision.
  const applyBaseRef = useRef<SpecDraft | null>(null);
  const flushBeforeApply = useCallback(async () => { await flushSave(); applyBaseRef.current = draftRef.current; }, [flushSave]);
  const reloadAfterApply = async () => {
    if (!selected) return;
    const project = selected.id, token = projectToken.current;
    try {
      const fresh = await developmentApi.spec(project);
      if (!isCurrentProject(project, token)) return;
      if (saveTimer.current) { clearTimeout(saveTimer.current); saveTimer.current = null; }
      await saveCoordinator.flush().catch(() => {});
      if (!isCurrentProject(project, token)) return;
      const server = { ...normaliseDraft(fresh.draft), schema_version: fresh.schema_version ?? 1 };
      const { draft, unsaved } = mergeDraftAfterApply(applyBaseRef.current ?? draftRef.current, draftRef.current, server);
      draftRef.current = draft; revisionRef.current = fresh.revision; saveCoordinator.setRevision(project, fresh.revision);
      saveFailed.current = false; setSaveError(''); setSaving(false);
      if (!unsaved) { setFieldErrors({}); setRejected({}); setSubmitError([]); }
      if (fresh.schema) setSchema(fresh.schema);
      setSpec({ ...fresh, draft }); setSubmitted(submittedFrom(project, fresh));
      if (unsaved) void enqueueSave(project, draft, token).catch(() => {});
    } catch { if (projectToken.current === token) setError(tr('reloadFailed')); }
  };
  // ONE assistant (owner 2026-11-11): while a project's Specification is shown, the chat bubble works on it (fill, Undo, submit)
  const reloadAfterApplyRef = useRef(reloadAfterApply);
  reloadAfterApplyRef.current = reloadAfterApply;
  const setAssistantSpec = useAssistantPlace((s) => s.setSpec);
  const projectKind = projectTypeOf(selected);
  const isController = projectKind === 'controller';      // the controller form: no motor assistant, no motor completeness
  const isMotorProject = projectKind === 'motor';         // the motor specification, its completeness and its status bar (propeller / other: their own forms)
  const motorsTab = hasMotorsTab(projectKind, Math.max(motors.length, selected?.linked_motors?.length ?? 0));   // the tabs follow the project's type (owner 2026-12-24)
  useEffect(() => { if (view === 'motors' && selected && !motorsTab) setView('specification'); }, [view, selected, motorsTab]);   // a remembered or linked Motors view
  const specShown = view === 'specification' && !!selected && !!spec && isMotorProject;
  useEffect(() => {
    if (!specShown || !selected) { setAssistantSpec(null); return undefined; }
    setAssistantSpec({ projectId: selected.id, title: selected.title, schema, beforeApply: flushBeforeApply,
      onChanged: () => { void reloadAfterApplyRef.current(); } });
    return () => setAssistantSpec(null);
  }, [specShown, selected?.id, selected?.title, schema, flushBeforeApply, setAssistantSpec]);
  const confirmReload = () => {
    if (!reloadPreview || reloadPreview.token !== projectToken.current || reloadPreview.project !== currentProjectRef.current) return;
    const { fresh, project } = reloadPreview;
    const draft = { ...normaliseDraft(fresh.draft), schema_version: fresh.schema_version ?? 1 };
    draftRef.current = draft; revisionRef.current = fresh.revision; saveCoordinator.setRevision(project, fresh.revision);
    saveFailed.current = false; setSaveError(''); setSaving(false); setFieldErrors({}); setRejected({}); setSubmitError([]);
    if (fresh.schema) setSchema(fresh.schema);
    setSpec({ ...fresh, draft }); setSubmitted(submittedFrom(project, fresh)); setReloadPreview(null);
  };
  const requestMigrationPreview = async () => {
    if (!selected || !spec || !canEditSpec || (spec.schema_version ?? 1) >= 2) return;
    const id = selected.id, token = projectToken.current;
    setMigrationBusy(true); setError('');
    try {
      await flushSave();
      if (!isCurrentProject(id, token)) return;
      const result = await developmentApi.migrationPreview(id);
      if (!isCurrentProject(id, token)) return;
      setMigrationPreview(result.preview); setMigrationAck(!result.preview.requires_acknowledgement); setMigrationOpen(true);
    } catch (e) { if (isCurrentProject(id, token)) setError(e instanceof Error ? e.message : String(e)); }
    finally { if (isCurrentProject(id, token)) setMigrationBusy(false); }
  };
  const applyMigration = async () => {
    if (!selected || !migrationPreview || !canApplyMigrationPreview(migrationPreview as MigrationPreviewView, revisionRef.current, migrationAck)) return;
    const id = selected.id, token = projectToken.current;
    setMigrationBusy(true); setError('');
    try {
      // Fetch the immutable target schema before mutating the saved draft or local refs.
      const nextSchema = await developmentApi.schema(2);      if (!isCurrentProject(id, token)) return;      if (!canApplyMigrationPreview(migrationPreview as MigrationPreviewView, revisionRef.current, migrationAck)) {        setError(tr('migration.stale')); return;      }
      const result = await developmentApi.migrationApply(id, { revision: migrationPreview.source_revision, source_sha256: migrationPreview.source_sha256, acknowledge_point: migrationAck });
      if (!isCurrentProject(id, token)) return;
      const draft = { ...normaliseDraft(result.draft), schema_version: result.schema_version };
      setSchema(nextSchema);      draftRef.current = draft; revisionRef.current = result.revision; saveCoordinator.setRevision(id, result.revision);
      saveFailed.current = false;
      setSpec((old) => old ? { ...old, draft, revision: result.revision, schema_version: result.schema_version, schema: nextSchema, completeness: result.completeness } : old);
      setReloadPreview(null); setMigrationOpen(false); setMigrationPreview(null); setMigrationAck(false);
    } catch (e) { if (isCurrentProject(id, token)) { if (e instanceof DevelopmentApiError && e.status === 409) { setError(tr('migration.stale')); } else setError(e instanceof Error ? e.message : String(e)); } }
    finally { if (isCurrentProject(id, token)) setMigrationBusy(false); }
  };
  const updateDraft = useCallback((fn: (d: SpecDraft) => SpecDraft) => {
    if (!selected || !spec || !canEditSpec || busy || migrationBusy || !!reloadPreview) return;
    const next = fn(draftRef.current); draftRef.current = next;    setSaving(true);
    setSpec((old) => old ? { ...old, draft: next, completeness: wizardCompleteness(sections, next) } : old);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    const p = selected.id; const token = projectToken.current;
    saveTimer.current = setTimeout(() => { saveTimer.current = null; void enqueueSave(p, draftRef.current, token).catch(() => {}); }, 650);
  }, [selected, spec, canEditSpec, sections, enqueueSave, busy, migrationBusy, reloadPreview]);
  useEffect(() => () => { if (saveTimer.current) clearTimeout(saveTimer.current); }, []);
  const showCard = (index: number) => { if (sections[index]) setStep(index); };
  /** Ask the wizard to open a field: it goes to the field's step, opens its group and focuses the first input. */
  const [reveal, setReveal] = useState<{ field: string; n: number } | null>(null);
  const revealField = (fieldId: string) => setReveal((old) => ({ field: fieldId, n: (old?.n ?? 0) + 1 }));
  // the Specification's Table | Wizard view: decided once per opened project, the switch in the project title row (owner 2026-11-18)
  const specView = useSpecViewMode(user?.email ? developmentViewScope(user.email) : null, selected?.id ?? null, spec ? spec.draft as SpecDraft : null, reveal);
  const onSubmitSpec = async () => {
    if (!selected || !spec) return;
    const missing = [...new Set([...requiredFieldIds(sections, draftRef.current), ...invertedWindowFieldIds(sections, draftRef.current), ...(pointAboveMaximum(draftRef.current) ? ['1_6'] : [])])];    if (missing.length) {      setSubmitError(missing.map((id) => `${label(sections.flatMap((s) => s.fields).find((f) => f.id === id)?.short_label ?? id)}: ${tr('validationError')}`));      setFieldErrors(Object.fromEntries(missing.map((id) => [id, tr('validationError')])));      revealField(missing[0]);      return;    }
    if (saveTimer.current) { clearTimeout(saveTimer.current); saveTimer.current = null; }
    setBusy(true); setSubmitError([]); setSubmitConflict(false); setFieldErrors({}); setSubmittedVersion(null);
    const token = projectToken.current;
    const project = selected.id;
    let requestSubmitted = false;
    try {
      const result = await saveCoordinator.submit<Awaited<ReturnType<typeof developmentApi.submitSpec>>>(project, draftRef.current, () => projectToken.current === token && currentProjectRef.current === project, (revision) => { requestSubmitted = true; return developmentApi.submitSpec(project, revision); });
      if (projectToken.current !== token || currentProjectRef.current !== project) return;
      if (typeof result.revision === 'number') revisionRef.current = result.revision;
      else { const refreshed = await developmentApi.spec(project); if (projectToken.current !== token) return; revisionRef.current = refreshed.revision; saveCoordinator.setRevision(project, refreshed.revision); }
      setSpec((old) => old ? { ...old, version: result.version, completeness: result.completeness, revision: (result as any).revision ?? old.revision } : old);
      setSubmittedVersion({ project, version: result.version });
      // the project shows "Specification submitted" at once (list, header), without a reload
      const marker = { version: result.version, at: result.submitted_at ?? new Date().toISOString() };
      setSelected((s) => (s && s.id === project ? { ...s, spec_submitted: marker } : s));
      setProjects((list) => list.map((p) => (p.id === project ? { ...p, spec_submitted: marker } : p)));
      setSubmitted({ project, version: result.version, at: result.submitted_at ?? null, atRevision: typeof result.revision === 'number' ? result.revision : revisionRef.current });
      await loadSpecHistory(project, token);
    } catch (e) {
      const body = e instanceof DevelopmentApiError ? e.body as { detail?: unknown } : null;
      const detail = body?.detail as { errors?: Array<{ field?: string; section?: string; message?: string }>; message?: string } | null;
      const errors = detail && Array.isArray(detail.errors) ? detail.errors : [];
      const fieldForError = (path: string) => {
        const all = sections.flatMap((section) => section.fields ?? []);
        return all.find((candidate) => path.includes(candidate.id)) ?? (path.toLowerCase().includes('mission') ? all.find((candidate) => candidate.id === 'mission_profile') : undefined);
      };
      const fieldLabel = (path: string) => { const field = fieldForError(path); return field ? label(field.short_label ?? field.label) : tr('specification'); };
      const byField = Object.fromEntries(errors.filter((x) => x.field).flatMap((x) => { const field = fieldForError(x.field!); return field ? [[field.id, tr('validationError')]] : []; }));
      setFieldErrors(byField);
      const firstInvalid = Object.keys(byField)[0];
      if (firstInvalid) revealField(firstInvalid);
      if (!requestSubmitted) setSubmitConflict(submitFailureKind(e) === 'conflict');
      setSubmitError(!requestSubmitted ? [tr(submitFailureKey(e))] : errors.length ? errors.map((x) => x.field ? `${fieldLabel(x.field)}: ${tr('validationError')}` : tr('validationError')) : [tr('submitFailed')]);
    } finally { setBusy(false); }
  };
  const loadSpecHistory = async (id: string, token = projectToken.current) => {
    try {
      const rows = await developmentApi.versions(id);
      if (projectToken.current !== token || currentProjectRef.current !== id) return;
      const snaps = await Promise.all((rows.versions ?? []).map((v) => developmentApi.version(id, v.version)));
      if (projectToken.current === token && currentProjectRef.current === id) setVersions(snaps);
    } catch { /* history remains as the API supplied in the spec response */ }
  };
  const showAllVersionsRef = useRef(showAllVersions);
  showAllVersionsRef.current = showAllVersions;
  const loadProjectMotors = async (id: string, token: string, showAll = showAllVersionsRef.current) => {
    const epoch = ++motorLoadEpochRef.current;
    try {
      const [result, history] = await Promise.all([
        developmentApi.motorsAnswer(id, showAll),
        showAll ? developmentApi.snapshots(id) : Promise.resolve([] as ProjectSnapshot[]),
      ]);
      if (epoch === motorLoadEpochRef.current && projectToken.current === token && currentProjectRef.current === id && showAllVersionsRef.current === showAll) {
        setMotors(result.motors); setRequirements(result.requirements?.rows.length ? result.requirements : null); setSnapshots(history);
        setPickedMotor(user?.email ? readView(`${developmentViewScope(user.email)}.motor.${id}`, (v) => text(v) ?? null) ?? '' : '');
      }
    } catch (e) {
      if (epoch === motorLoadEpochRef.current && projectToken.current === token && currentProjectRef.current === id) setError(e instanceof Error ? e.message : String(e));
    }
  };
  useEffect(() => { if (selected?.id) { const token = projectToken.current; void loadSpecHistory(selected.id, token); } }, [selected?.id]);
  useEffect(() => { const on = () => setVisibleTick((n) => n + 1); document.addEventListener('visibilitychange', on); return () => document.removeEventListener('visibilitychange', on); }, []);
  // Unread messages (owner 2026-10-28): highlighted while the Messages tab is open, marked read on the server once they are shown
  // (never while the page is hidden); leaving the tab drops the highlight, the next visit shows them as read.
  useEffect(() => {
    const id = selected?.id;
    if (view !== 'messages' || !id) { setShownUnread((s) => (s.size ? new Set() : s)); markedUpToRef.current = ''; return; }
    const flagged = unreadIdsOf(messages);
    if (flagged.length) setShownUnread((s) => accumulateHighlight(s, flagged));
    const last = messages[messages.length - 1]?.id;
    if (!flagged.length || !last || markedUpToRef.current === `${id}:${last}` || !pageVisible()) return;
    markedUpToRef.current = `${id}:${last}`;
    void developmentApi.markThreadRead(id, last).then(() => refreshUnread()).catch(() => { markedUpToRef.current = ''; });
  }, [view, selected?.id, messages, visibleTick]);
  const openTab = async (tab: ViewTab) => {
    if (tab !== view && !mayLeave()) return;
    setView(tab); if (!selected) return;
    const id = selected.id; const token = projectToken.current;
    try {
      if (tab === 'messages') { const result = await developmentApi.thread(id); if (projectToken.current === token && currentProjectRef.current === id) setMessages(result); }
      if (tab === 'motors' || tab === 'model3d') await loadProjectMotors(id, token);   // 3D model: the linked configurations (owner 2026-11-22)
    } catch (e) { if (projectToken.current === token && currentProjectRef.current === id) setError(e instanceof Error ? e.message : String(e)); }
  };
  // beside the chat the next room's project opens on the view that was open here; this stands BEFORE the link below, which reads it
  useEffect(() => { if (isFramed() && selected && spec && !linkTarget.current) writeView(FRAMED_VIEW_KEY, view); }, [view, selected?.id, spec]);
  // ...and once that project is loaded, show the view the link named (a motor step opens the Motors view)
  useEffect(() => {
    const link = linkTarget.current;
    if (!link || !selected || !spec || selected.id !== link.id) return;
    linkTarget.current = null;
    linkSchema.current = link.view === 'schemas' ? link.item ?? '' : '';
    const kept = isFramed() ? readView(FRAMED_VIEW_KEY, framedKeptView) : null;
    const wanted: ViewTab = (link.view === 'notes' ? 'messages' : link.view === 'configure' ? 'motors' : link.view) ?? (link.die ? 'motors' : kept || 'specification');   // an old link to the Internal notes tab opens Messages
    const next: ViewTab = wanted;
    if (next === 'specification') setView('specification'); else void openTab(next);
    // beside the chat a room shows the model of its project first (owner 2026-12-28), when it has one and nobody chose another view meanwhile
    if (isFramed() && !link.view && !link.die && !kept) {
      void cadApi.list(link.id).then((list) => {
        if (list.models.length > 0 && currentProjectRef.current === link.id && viewRef.current === 'specification') void openTab('model3d');
      }).catch(() => undefined);
    }
    // .../configure?die=&config=: that motor of the project in Configure, over the project's Motors view
    if (link.view === 'configure' && link.die && link.config) {
      openProjectMotorByRef({ id: selected.id, title: selected.title }, { die: link.die, config: link.config }).catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
    }
  }, [selected, spec, canManageGlobally]);
  const changeShowAllVersions = (value: boolean) => {
    setShowAllVersions(value);
    showAllVersionsRef.current = value;
    if (selected) void loadProjectMotors(selected.id, projectToken.current, value);
  };
  const confirmProjectStatus = async () => {
    const pending = pendingStatusForProject(pendingProjectStatus, selected?.id ?? '');
    const acceptedStatus = acceptedProjectStatus(pending, selected?.id ?? '', selected?.status ?? 'spec');
    if (!pending || !selected || acceptedStatus === null) { setPendingProjectStatus((value) => cancelProjectStatus(value)); return; }
    const id = selected.id; const token = projectToken.current;
    setBusy(true); setError('');
    try {
      const updated = await developmentApi.update(id, { status: acceptedStatus });
      if (!isCurrentProject(id, token) || updated.status !== pending.proposed) return;
      setSelected(updated); setPendingProjectStatus((value) => cancelProjectStatus(value)); await refreshProjects();
    } catch (err) {
      if (isCurrentProject(id, token)) setError(err instanceof Error ? err.message : String(err));
    } finally { if (isCurrentProject(id, token)) setBusy(false); }
  };
  const changeMotorStatus = async (motor: ProjectMotor, status: 'current' | 'trial') => {
    if (!selected) return;
    const id = selected.id; const token = projectToken.current;
    setBusy(true); setError('');
    try {
      await developmentApi.setMotorStatus(id, motor.canonical_die ?? motor.die, motor.config, status);
      if (isCurrentProject(id, token)) { await loadProjectMotors(id, token); await refreshProjects(); }
    } catch (err) { if (isCurrentProject(id, token)) setError(err instanceof Error ? err.message : String(err)); }
    finally { if (isCurrentProject(id, token)) setBusy(false); }
  };
  const submitCreate = async () => {
    setBusy(true); setError('');
    try {
      // a customer sends only the title and company: the server makes the id and the account becomes the project owner
      const p = await developmentApi.create(createPayload(canManageGlobally, { title, org, id: projectId, type: newType }));
      const openSpec = openSpecAfterCreate.current && !canManageGlobally;
      openSpecAfterCreate.current = false;
      if (openSpec) {                                // the assistant opens in fill mode on the new project's first specification step
        try { window.localStorage.setItem('specAssistant.fill', '1'); } catch { /* storage blocked */ }
      }
      setCreateOpen(false); setTitle(''); setOrg(''); setProjectId(''); setNewType('motor'); await refreshProjects(); await loadProject(p);
      if (openSpec) { setView('specification'); setStep(0); requestAssistantOpen(); }
    }
    catch (e) { setError(createErrorText(e, tr)); } finally { setBusy(false); }
  };
  const submitType = async () => {
    const next = pendingType;
    if (!selected || !next) return;
    const id = selected.id; const token = projectToken.current;
    setBusy(true); setError('');
    try {
      const updated = await setProjectType<ProjectSummary>(id, next);
      if (!isCurrentProject(id, token)) return;
      setSelected(updated); setProjects((list) => list.map((p) => (p.id === id ? updated : p))); setPendingType(null);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const submitParent = async (parent: string) => {
    if (!selected) return;
    const id = selected.id; const token = projectToken.current;
    setBusy(true); setError('');
    try {
      const updated = await developmentApi.update(id, { parent_project: parent });
      setProjects((list) => list.map((p) => (p.id === id ? { ...p, parent_project: updated.parent_project } : p)));
      if (isCurrentProject(id, token)) setSelected(updated);
    } catch (e) { if (isCurrentProject(id, token)) setError(e instanceof Error ? e.message : String(e)); }
    finally { if (isCurrentProject(id, token)) setBusy(false); }
  };
  const submitRename = async () => {
    const name = renameTo?.trim();
    if (!selected || !name) return;
    const id = selected.id; const token = projectToken.current;
    setBusy(true); setError('');
    try {
      const updated = await developmentApi.update(id, { title: name });
      if (!isCurrentProject(id, token)) return;
      setSelected(updated); setProjects((list) => list.map((p) => (p.id === id ? { ...p, title: updated.title } : p))); setRenameTo(null);
    } catch (e) { if (isCurrentProject(id, token)) setError(e instanceof Error ? e.message : String(e)); }
    finally { if (isCurrentProject(id, token)) setBusy(false); }
  };
  // who decides about the prices: the server says (MOTRES staff and the project owner), the page does not derive it
  const canSetPrices = !!selected && selected.can_manage_prices === true;
  const canPostInternal = !!selected && selected.can_post_internal === true;   // the server capability, never a client guess
  const audience = choiceFor(audienceState, selected?.id ?? '', user?.email ?? '');   // a choice made under another project or account is gone
  const audienceBlocked = audienceBlockedReason(canPostInternal, audience);
  // a transition of project or identity DROPS the stored choices (never masks them), and so does a change of the review target
  useEffect(() => { setAudienceState((cur) => reconcileChoice(cur, selected?.id ?? '', user?.email ?? '')); setReviewAudienceState((cur) => reconcileChoice(cur, selected?.id ?? '', user?.email ?? '')); setReviewTargetId(null); }, [selected?.id, user?.email]);
  const switchPrices = async (member: string, value: boolean) => {
    if (!selected) return;
    setBusy(true); setError('');
    try { await developmentApi.setSeesPrices(selected.id, member, value); await loadProject(selected); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const submitInvite = async () => {
    if (!selected) return;
    setBusy(true); setError('');
    try { await developmentApi.invite(selected.id, email.trim(), memberRole, canSetPrices && memberRole !== 'owner' ? memberPrices : undefined); setInviteOpen(false); setEmail(''); setMemberPrices(false); await loadProject(selected); await refreshProjects(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const submitLink = async (item: ProjectMotorPickerItem) => {
    if (!selected) return;
    const id = selected.id; const token = projectToken.current;
    const isCurrent = () => projectToken.current === token && currentProjectRef.current === id;
    setBusy(true); setError('');
    try { await developmentApi.linkMotor(id, item.die, item.config); if (isCurrent()) { setLinkOpen(false); await loadProjectMotors(id, token); await refreshProjects(); } }
    catch (e) { if (isCurrent()) setError(e instanceof Error ? e.message : String(e)); } finally { if (isCurrent()) setBusy(false); }
  };
  const restoreMotor = async (item: ProjectMotorPickerItem) => { if (!selected) return; const id = selected.id; const token = projectToken.current; const isCurrent = () => projectToken.current === token && currentProjectRef.current === id; setBusy(true); setError(''); try { await developmentApi.linkMotor(id, item.die, item.config); const choices = await developmentApi.motorPicker(id); if (isCurrent()) { setPicker(choices); await loadProjectMotors(id, token); await refreshProjects(); } } catch (e) { if (isCurrent()) setError(e instanceof Error ? e.message : String(e)); } finally { if (isCurrent()) setBusy(false); } };
  const confirmUnlink = async () => { if (!selected || !unlinkTarget) return; const id = selected.id; const token = projectToken.current; const isCurrent = () => projectToken.current === token && currentProjectRef.current === id; const target = unlinkTarget; setBusy(true); setError(''); try { await developmentApi.unlinkMotor(id, target.canonical_die ?? target.die, target.config); const choices = await developmentApi.motorPicker(id); if (isCurrent()) { setUnlinkTarget(null); setPicker(choices); await loadProjectMotors(id, token); await refreshProjects(); } } catch (e) { if (isCurrent()) setError(e instanceof Error ? e.message : String(e)); } finally { if (isCurrent()) setBusy(false); } };
  const postMessage = async () => {
    if (!selected || !message.trim() || audienceBlocked !== null) return;
    const id = selected.id; const token = projectToken.current; setBusy(true); setError('');
    try { await developmentApi.postMessage(id, message.trim(), messageFieldRef || undefined, {}, canSetPrices && messageRestricted, isInternal(canPostInternal, audience)); const thread = await developmentApi.thread(id); if (projectToken.current === token && currentProjectRef.current === id) { setMessage(''); setMessageFieldRef(''); setMessageRestricted(false); setAudienceState(null); setMessages(thread); } }
    catch (e) { if (projectToken.current === token && currentProjectRef.current === id) setError(e instanceof Error ? e.message : String(e)); } finally { if (projectToken.current === token) setBusy(false); }
  };
  const reviewThread = reviewField ? messages.filter((m) => reviewRefs(reviewField).some((ref) => matchesFieldReference(m.field_ref, ref))) : [];
  const reviewParent = reviewTargetId ? reviewThread.find((m) => m.id === reviewTargetId) : undefined;   // the answer goes INSIDE the note the user chose: the server inherits its marks
  const reviewAudience = choiceFor(reviewAudienceState, selected?.id ?? '', user?.email ?? '');
  const reviewAudienceBlocked = audienceBlockedReason(canPostInternal, reviewAudience, reviewParent);
  const postFieldReview = async () => {    if (!selected || !reviewField || !reviewComment.trim() || reviewAudienceBlocked !== null) return;    const id = selected.id, token = projectToken.current;    const rowId = reviewField.startsWith('mission_profile:') ? reviewField.slice('mission_profile:'.length) : undefined;    setBusy(true); setError('');    try {      if (canEditSpec) await flushSave();      if (projectToken.current !== token || currentProjectRef.current !== id) return;      await developmentApi.postMessage(id, reviewComment.trim(), reviewField, { revision: revisionRef.current, row_id: rowId, reply_to: replyPayload(reviewParent, canPostInternal, reviewAudience).reply_to }, false, replyPayload(reviewParent, canPostInternal, reviewAudience).staff_only);      const thread = await developmentApi.thread(id);      if (projectToken.current === token && currentProjectRef.current === id) { setReviewComment(''); setReviewAudienceState(null); setReviewTargetId(null); setMessages(thread); }    }    catch (e) { if (projectToken.current === token && currentProjectRef.current === id) setError(e instanceof Error ? e.message : String(e)); }    finally { if (projectToken.current === token) setBusy(false); }  };  const resolveReviewMessage = async (messageId: string, resolved: boolean) => {    if (!selected) return;    const id = selected.id, token = projectToken.current;    try { await developmentApi.resolveMessage(id, messageId, resolved); const thread = await developmentApi.thread(id); if (projectToken.current === token && currentProjectRef.current === id) setMessages(thread); }    catch (e) { if (projectToken.current === token) setError(e instanceof Error ? e.message : String(e)); }  };  function reviewRefs(ref: string): string[] { const card = ref.startsWith('section:') ? sections.find((item) => stepCommentRefs(item).includes(ref)) : undefined; return card ? stepCommentRefs(card) : [ref]; }  const openFieldReview = (fieldRef: string) => {    setReviewField(fieldRef); setReviewTargetId(null); setReviewAudienceState(null);    setFieldReviewOpen(true);  };
  const fields = useSpecFields({ tr, lang, draftRef, updateDraft, spec, steps: sections, profile, canEditSpec, busy, migrationBusy, fieldErrors: { ...fieldErrors, ...rejected }, messages, catalog, openFieldReview, projectId: selected?.id });
  const { label, sectionTitle } = fields;
  // a customer never reads the name of the commercial stage (no price talk while designing)
  const statusText = (status: string, sub?: ProjectSummary['spec_submitted']) => !canManageGlobally && status === 'quote' ? tr('statusCustomerQuote') : tr(`status.${shownStatus(status, sub)}`);
  // the answers the server set aside at the last save, named at the top of the form; the rest of the form is saved
  saveResultRef.current = (project, result) => {
    if (currentProjectRef.current !== project) return;
    const name = result.project_title;
    if (name) {   // we name the project from its specification: the name on the page and in the list follows at once
      setSelected((cur) => (cur && cur.id === project && cur.title !== name ? { ...cur, title: name } : cur));
      setProjects((list) => (list.some((p) => p.id === project && p.title !== name) ? list.map((p) => (p.id === project ? { ...p, title: name } : p)) : list));
    }
    setRejected(Object.fromEntries((result.rejected ?? []).map((item) => [item.field, rejectedText(tr, item.message)])));
  };
  const rejectedNote = Object.keys(rejected).length
    ? tr('saveRejected.title', { fields: Object.keys(rejected).map((id) => { const f = sections.flatMap((s) => s.fields).find((x) => x.id === id); return f ? label(f.short_label ?? f.label) : id; }).join(', ') })
    : '';
  // UP one level, the same from the back arrow in the fixed header row, the button above the project and the browser's Back
  const backToList = async () => { if (!mayLeave()) return; try { await flushSave(); setSelected(null); setSpec(null); setPendingProjectStatus(null); void refreshProjects(); } catch { setError(tr('saveFailedShort')); } };
  // the phone's / browser's Back closes the open project instead of leaving the app (lib/historyLevels); only while this tab is shown
  const tabShown = (useUIStore((s) => s.activeTab) as string) === 'development';
  useEffect(() => {
    if (tabShown) reportFramedPageStatus('development', selected && spec ? 'ready' : error ? 'unavailable' : 'loading');
  }, [tabShown, selected, spec, loading, error]);
  useHistoryLevel(!!selected && tabShown && !isFramed(), () => { void backToList(); });
  // Keep the normal-help locator current on every project subtab. The backend
  // validates membership before attaching any project guide text.
  useEffect(() => {
    const id = selected?.id;
    if (!tabShown || !id || id.length > 120 || !/^[a-z0-9][a-z0-9._-]*$/i.test(id)) {
      setAssistantProject(null);
      return undefined;
    }
    setAssistantProject({ projectId: id });
    return () => setAssistantProject(null);
  }, [tabShown, selected?.id, setAssistantProject]);
  const stripProject = useTabContextStore((state) => state.project);
  if (loading) return <Box sx={{ p: 3, display: 'flex', gap: 1, alignItems: 'center' }}><CircularProgress size={18} /><Typography>{tr('loading')}</Typography></Box>;
  if (!selected && isFramed()) return <Box sx={{ p: 2.5 }}>{error ? <Alert severity="error">{error}</Alert> : <CircularProgress size={18} />}</Box>;
  if (!selected) return <Box sx={{ p: 2.5, overflowY: 'auto', height: '100%' }}>
    <HeaderRight tab="development">{staffLists && <DisplayStateFilter value={displayFilter} onChange={setDisplayFilter} counts={filterCounts(projects, projectState, projectWoke)} />}{!staffLists && projects.some((p) => p.status === 'closed') && <FormControlLabel sx={{ mr: 0.5 }} control={<Checkbox size="small" data-testid="projects-show-closed" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />} label={<Typography sx={{ fontSize: 12 }}>{tr('showClosed')}</Typography>} />}<HelpTip title={tr('titleTip')} /><ViewModeToggle mode={viewMode} onChange={setViewMode} /><Button size="small" startIcon={<AddIcon />} onClick={() => { setError(''); setCreateOpen(true); }}>{tr('newProject')}</Button></HeaderRight>
    {error && !createOpen && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
    {projects.length === 0 ? <Typography sx={{ color: 'var(--text-3)', fontSize: 13 }}>{tr('noProjects')}</Typography> : <ProjectOverview projects={staffLists ? filterRows(projects, displayFilter, projectState) : showClosed ? projects : projects.filter((p) => p.status !== 'closed')} rowExtra={staffLists ? (p) => <><WokeBadge show={projectWoke(p)} /><DisplayStateRowControl rec={displayStates?.projects[p.id]} busy={busy} onChange={(next, reason) => setProjectState(p, next, reason)} /></> : undefined} mode={viewMode} unread={projectUnread} email={user?.email ?? ''} language={lang} onOpen={(p) => void loadProject(p)} t={tr} />}
    <CreateDialog open={createOpen} busy={busy} error={error} staff={canManageGlobally} title={title} org={org} id={projectId} type={newType} onTitle={setTitle} onOrg={setOrg} onId={setProjectId} onType={setNewType} onClose={() => { setCreateOpen(false); setError(''); }} onSubmit={() => void submitCreate()} t={tr} ct={ct} />
  </Box>;
  // "+ Link motor", "Latest / All versions" and the activity chip of the Motors & results page: they sit in the SAME row as "Updates by e-mail"
  // (DigestSettings `actions`) when that row is shown, else in a row of their own (owner 2026-11-26)
  const linkMotorButton = canManageGlobally && <Button size="small" startIcon={<AddIcon />} onClick={async () => { if (selected) { try { setPicker(await developmentApi.motorPicker(selected.id)); setLinkOpen(true); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } } }}>{tr('linkMotor')}</Button>;
  const motorsActions = view === 'motors' && !isController ? <>
        <ActivityChip rows={activityRows} t={tr} />
        {linkMotorButton}
        <Tooltip title={requirements ? tr('requirements.versionsTip') : tr('versionView.tip')}><ToggleButtonGroup exclusive size="small" value={showAllVersions ? 'all' : 'latest'} onChange={(_, next: 'latest' | 'all' | null) => { if (next) changeShowAllVersions(next === 'all'); }} aria-label={tr('versionView.label')}>
          <ToggleButton value="latest" sx={{ textTransform: 'none', px: 1.2, py: 0.2, fontSize: 11 }}>{tr('versionView.latest')}</ToggleButton>
          <ToggleButton value="all" sx={{ textTransform: 'none', px: 1.2, py: 0.2, fontSize: 11 }}>{tr('versionView.all')}</ToggleButton>
        </ToggleButtonGroup></Tooltip>
</> : view === 'specification' && !motorsTab ? linkMotorButton : null;
  // ONE row above the content (owner 2026-12-28): subprojects and motors at the left, the settings of the project at the right.  The name stands in the
  // header row beside the sub-tabs.  The model editor has no such row: a press on a subproject there left the model (owner 2026-12-29).
  const motorStrip = stripContextFor({ tab: 'development', project: stripProject?.id === selected.id ? stripProject : null, production: null });
  const canMachining = canManageGlobally || selected.members.some((member) => member.email === user?.email && member.role === 'engineer');
  const family = <ProjectFamily project={selected} projects={projects} staff={canManageGlobally} busy={busy} onOpen={(p) => void loadProject(p)} onParent={(id) => void submitParent(id)} ct={ct} />;
  return <Box sx={{ px: 2, py: 1, overflowY: 'auto', height: '100%', width: '100%' }}>
    {view !== 'model3d' && <Box data-testid="project-bar" sx={{ display: 'flex', alignItems: 'center', columnGap: 1, rowGap: 0.5, mb: 1, flexWrap: 'wrap' }}>
      {family}
      {!isFramed() && motorStrip.kind === 'project' && <ProjectMotorChips ctx={motorStrip} />}
      <Box sx={{ flex: 1 }} />
      {isAdmin ? <ProjectTypeSelect value={projectTypeOf(selected)} busy={busy} onChange={setPendingType} ct={ct} /> : !isMotorProject && <Chip size="small" data-testid="project-type-chip" icon={<ProjectTypeIcon type={projectKind} size={15} />} label={ct(`type.${projectKind}`)} />}{view === 'specification' && isMotorProject && specView.mode && <SpecViewSwitch mode={specView.mode} onChange={specView.byHand} tr={tr} />}{view !== 'specification' && isMotorProject && <Chip size="small" label={tr('completeness', { filled: completeCounts.filled, total: completeCounts.total })} />}{!canEditSpec && view !== 'specification' && isMotorProject && <Tooltip title={tr('specReadOnlyTip')}><Chip size="small" label={tr('specReadOnly')} /></Tooltip>}{staffLists && <DisplayStateRowControl rec={displayStates?.projects[selected.id]} busy={busy} onChange={(next, reason) => setProjectState(selected, next, reason)} />}<HelpTip title={tr(canManageGlobally ? 'projectStatusTip' : 'projectStatusTipCustomer')} />{canManageGlobally && allowedProjectStatuses(canManageGlobally, selected.status).length > 1 ? <><Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{tr('statusLabel')}</Typography><Select size="small" value={selected.status} disabled={busy} onChange={(e) => setPendingProjectStatus(proposeProjectStatus(selected.id, selected.status, e.target.value as ProjectSummary['status']))} aria-label={tr('statusLabel')}>{allowedProjectStatuses(canManageGlobally, selected.status).map((s) => <MenuItem key={s} value={s}>{tr(`status.${s}`)}</MenuItem>)}</Select></> : <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{tr('statusLabel')}: {statusText(selected.status, selected.spec_submitted)}</Typography>}{!canManageGlobally && canEditProject && ['spec', 'design', 'simulation'].includes(selected.status) && <Button size="small" disabled={busy} onClick={() => setPendingProjectStatus(proposeProjectStatus(selected.id, selected.status, 'closed'))}>{tr('closeProject')}</Button>}{canManageGlobally && canEditSpec && <DigestSettings compact target={{ kind: 'project', id: selected.id }} />}{canManageGlobally && canEditProject && <Button size="small" data-testid="invite-head" startIcon={<PersonAddAlt1OutlinedIcon />} onClick={() => setInviteOpen(true)}>{tr('invite')}</Button>}
      {canManageGlobally && motorsActions && <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 1.5, rowGap: 0.5 }} data-testid="staff-actions">{motorsActions}</Box>}
    </Box>}
    {canEditSpec && !canManageGlobally && <DigestSettings target={{ kind: 'project', id: selected.id }} actions={motorsActions} />}
    
    {error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
    <HeaderTabs tab="development">
      {/* the ONE way back to the project list (owner 2026-11-18: "leave one"): in the fixed header row, so it never scrolls away */}
      <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0, [NARROW]: { flexWrap: isFramed() ? 'nowrap' : 'wrap' } }}>
      {!isFramed() && <BackToListButton testId="project-back" label={tr('back')} tip={tr('backTip')} onClick={() => void backToList()} />}
      {/* beside the chat its own head names the project: the tabs begin at the edge */}
      {!isFramed() && <Box data-header-title sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flexShrink: 0, maxWidth: '45%', minWidth: 0, overflow: 'hidden', whiteSpace: 'nowrap', mr: 1, [NARROW]: { flex: '1 1 0', maxWidth: 'none', mr: 0 } }}>{selected.cover_version && <ProjectCover projectId={selected.id} version={selected.cover_version} height={26} alt={selected.title} sx={{ width: 39, flexShrink: 0, mr: 0.5 }} />}<ProjectPath project={selected} projects={projects} onOpen={(p) => void loadProject(p)} /><Tooltip title={selected.customer_org || ''}><Typography sx={{ fontSize: 15, fontWeight: 800, color: 'var(--text-0)', overflow: 'hidden', textOverflow: 'ellipsis' }}>{selected.title}</Typography></Tooltip>{canManageGlobally && <Tooltip title={tr('renameProjectTip')}><IconButton size="small" data-testid="rename-project" aria-label={tr('renameProject')} disabled={busy} onClick={() => setRenameTo(selected.title)} sx={{ color: 'var(--text-3)' }}><EditOutlinedIcon sx={{ fontSize: 16 }} /></IconButton></Tooltip>}</Box>}
      <Box sx={{ minWidth: 0, flex: 1, [NARROW]: isFramed() ? { flex: '1 1 0' } : { flex: '1 1 100%', order: 1 } }}>
      <SubTabs value={view} onChange={(v) => void openTab(v)} ariaLabel={selected.title} items={[
        { id: 'specification', label: tr('tabs.specification') },
        { id: 'schemas' as const, label: tr('tabs.schemas') },   // the interactive diagrams of the project (owner 2026-12-26)
        ...(motorsTab ? [{ id: 'motors' as const, label: isController ? ct('tabs.controllerSim') : tr('tabs.motors') }] : []),   // owner 2026-11-23: "Controller sim"
        ...(strengthVisible ? [{ id: 'strength' as const, label: tr('tabs.strength') }] : []),   // the strength runs of the project (owner 2026-12-26)
        { id: 'messages', label: projectUnread(selected) > 0 ? <Tooltip title={tr('unread.tip', { count: projectUnread(selected) })}><span>{tr('tabs.messages')} <Chip size="small" color="primary" label={unreadLabel(projectUnread(selected))} sx={{ height: 16, fontSize: 10, ml: 0.5 }} /></span></Tooltip> : tr('tabs.messages') },
        { id: 'documents' as const, label: tr('tabs.documents') },
        { id: 'model3d' as const, label: <ProjectModel3DTabLabel /> },   // the SAME viewer as Configure (owner 2026-11-22)
        ...(canMachining ? [{ id: 'machining' as const, label: machiningText(i18n.language,'tab',undefined,()=>tr('tabs.machining')) }] : []),
        ...(hasProductionView(productions) || (canManageProjectMotors && !isMotorProject) ? [{ id: 'production' as const, label: tr('tabs.production') }] : []),
        // the quote an admin shared (owner 2026-11-03): read-only, for the project's members (the server decides who may read it)
        ...(selected.quote_shared ? [{ id: 'quote' as const, label: tr('tabs.quote') }] : []),
        // ADMIN ONLY (owner 2026-11-02): the project cost estimate; never for the customer, a viewer, the factory or an agent
        ...(certificationVisible ? [{ id: 'certification' as const, label: <CertificationTabLabel /> }] : []),   // what safety testing and certification the customer needs (owner 2026-12-05)
        ...(contractVisible ? [{ id: 'contract' as const, label: <ContractTabLabel /> }] : []),   // next to Cost estimate (owner 2026-11-22)
        ...(isAdmin ? [{ id: 'cost' as const, label: tr('tabs.cost') }] : []),
      ]} />
      </Box>
      {isFramed() && <OwnTabIcon />}
      <ChatLink place={{ project: selected.id }} />
      </Box>
    </HeaderTabs>
    {view === 'specification' && selected && isMotorProject && <ProjectStatusBar data={activity} t={tr} />}
    {view === 'specification' && isController && <ControllerSpecForm key={selected.id} projectId={selected.id} projectTitle={selected.title} lang={lang} ct={ct} memoryScope={null} />}
    {view === 'specification' && (projectKind === 'propeller' || projectKind === 'other') && <TypedSpecForm key={selected.id} projectId={selected.id} projectTitle={selected.title} lang={lang} ct={ct} />}
    {isMotorProject && <AgentPendingPanel key={selected.id} projectId={selected.id} onDone={() => { void loadProject(selected); }} />}
    {view === 'specification' && isMotorProject && <Box sx={{ minWidth: 0 }}>
      {!schema || !spec || !selected ? <CircularProgress size={18} /> : <SpecView key={selected.id} mode={specView.mode ?? 'wizard'} onOpenWizard={specView.openWizard} onRevealField={revealField} memoryScope={user?.email ? `${developmentViewScope(user.email)}.optional.${selected.id}` : null}
        project={selected} step={step} onStep={showCard} completeness={completeness} saving={saving} saveError={saveError}
        onRetrySave={() => void enqueueSave(selected.id, draftRef.current, projectToken.current).catch(() => {})} onReloadDraft={() => void reloadDraft()}
        rejectedNote={rejectedNote} submittedInfo={submitted?.project === selected.id ? { version: submitted.version, at: submitted.at, changed: submitted.atRevision === null || spec.revision !== submitted.atRevision || saving } : null}
        submitError={submitError} submitConflict={submitConflict} submittedVersion={submittedVersion?.project === selected.id ? submittedVersion.version : null} submitBusy={busy || saving} onSubmit={() => void onSubmitSpec()}
        reveal={specView.wizardReveal} messages={messages} onOpenFieldReview={openFieldReview}
        env={{ tr, lang, draft: draftRef.current, profile, spec, steps: sections, canEditSpec, busy, migrationBusy, updateDraft, fields, fieldErrors: { ...fieldErrors, ...rejected } }}
        history={<VersionHistory versions={versions} onCompare={(a, b) => { setCompareVersions([a, b]); setVersionA(versions.find((v) => v.version === a) ?? null); setVersionB(versions.find((v) => v.version === b) ?? null); }} t={tr} />}
        banner={canEditSpec && (spec.schema_version ?? 1) < 2 ? <Alert severity="warning" action={<Button color="inherit" size="small" disabled={migrationBusy || saving} onClick={() => void requestMigrationPreview()}>{tr('migration.action')}</Button>}>{tr('migration.body')}</Alert> : null}
        assistant={() => null} />}
    </Box>}
    {view === 'motors' && isController && <ControllerSpecForm key={`sim-${selected.id}`} mode="results" projectId={selected.id} lang={lang} ct={ct}
      linkedMotors={motors.filter((m) => m.kind !== 'history')} memoryScope={user?.email ? `${developmentViewScope(user.email)}.controllerSimStep.${selected.id}` : null} />}
    {view === 'motors' && !isController && <Box>
      {!canEditSpec && !canManageGlobally && <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', flexWrap: 'wrap', columnGap: 1.5, rowGap: 0.5, mb: 1 }} data-testid="motors-header-row">{motorsActions}</Box>}
      {canEditProject && !!selected.grant_removal_candidates?.length && <Tooltip title={<Stack spacing={0.4}><Typography sx={{ fontSize: 11 }}>{tr('grantReviewTip')}</Typography>{selected.grant_removal_candidates.map((candidate) => <Typography key={`${candidate.email}/${candidate.die}/${candidate.config}`} sx={{ fontSize: 11 }}>{candidate.email} · {candidate.die}/{candidate.config} · {tr(`grantReason.${candidate.reason}`)}</Typography>)}</Stack>}><Alert severity="info" sx={{ mb: 1, py: 0 }}>{tr('grantReviewCount', { count: selected.grant_removal_candidates.length })}</Alert></Tooltip>}
      {(() => {
        // ONE group per geometry variant (name + step note once in its header, a colour accent per die), its duties as compact sub-rows;
        // history snapshots sit under their variant and show only in "All versions" (owner 2026-10-26)
        const versions = visibleProjectVersions(motors, snapshots, showAllVersions);
        // staff: every requirement beside every motor of the project, the best first; the points below are the chosen motor's
        const checked = requirements ? checkedMotors(motors) : [];
        const picked = checked.find((m) => variantKey(m) === pickedMotor) ?? checked[0] ?? null;
        const visibleMotors = picked ? orderByGroup(versions).filter((m) => variantKey(m) === variantKey(picked)) : showAllVersions ? orderByGroup(versions) : latestAndRecommended(versions);
        const pick = (m: ProjectMotor) => { setPickedMotor(variantKey(m)); if (user?.email) writeView(`${developmentViewScope(user.email)}.motor.${selected.id}`, variantKey(m)); };
        const openMotor = (m: ProjectMotor, duty?: string) => void openProjectMotor({ id: selected.id, title: selected.title }, m, duty).catch((e) => setError(e instanceof Error ? e.message : String(e)));
        const rows = developmentComparisonRows(visibleMotors, specPointRefs(spec?.draft as SpecDraft | undefined));
        const rowMotors = rows.map((r) => r.motor);
        const stepNote = (m: ProjectMotor) => m.note ? <Typography data-testid="step-note" sx={{ fontSize: 13, color: 'var(--text-2)', whiteSpace: 'normal', maxWidth: 640 }}>{m.note}</Typography> : null;
        const headerRow = (colSpan: number, accent: string, indent: boolean, content: React.ReactNode, strong = false) => <Box component="tr"><Box component="td" colSpan={colSpan} data-recommended={strong ? 'true' : undefined} sx={{ pl: indent ? 3.2 : 1.6, pr: 1.1, py: 0.55, bgcolor: strong ? 'rgba(245,158,11,0.10)' : 'var(--panel-2)', borderTop: indent ? undefined : '1px solid var(--line-soft)', borderBottom: '1px solid var(--line-soft)', boxShadow: strong ? `inset 9px 0 0 ${accent}` : `inset 4px 0 0 ${accent}`, whiteSpace: 'normal' }}><Box sx={{ position: 'sticky', left: 0, width: motorsViewW ? Math.max(motorsViewW - 48, 280) : '100%', maxWidth: motorsViewW ? Math.max(motorsViewW - 48, 280) : undefined, boxSizing: 'border-box' }}>{content}</Box></Box></Box>;
        const groupHeader = (r: (typeof rows)[number], colSpan: number) => {
          const live = motors.find((m) => variantKey(m) === variantKey(r.motor)) ?? null;
          const note = live ?? r.motor;
          return headerRow(colSpan, motorColor(r.motor), false, <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap>
            <Box component="span" aria-hidden sx={{ width: 9, height: 9, borderRadius: '50%', flex: '0 0 9px', bgcolor: motorColor(r.motor) }} />
            <Stack spacing={0.1} sx={{ minWidth: 0, flex: '1 1 260px' }}>
              <Typography sx={{ fontSize: 12.5, fontWeight: 700, color: 'var(--text-0)', overflowWrap: 'anywhere' }} data-testid="variant-name">{r.variant}<MotorRevisionText die={r.motor.die} config={r.motor.config} canonicalDie={r.motor.canonical_die} /><MotorDesignation die={r.motor.die} config={r.motor.config} size={11} /></Typography>
              {stepNote(note)}
              {live && <VariantStageBar data={activity} motor={live} t={tr} />}
            </Stack>
            {live && selected && <VariantControls projectId={selected.id} motor={live} staff={canManageGlobally} busy={busy} t={tr} showAll={showAllVersions}
              onChanged={async () => { await loadProjectMotors(selected.id, projectToken.current); }} />}
            {live && selected && !picked && <OrderMotorButton projectId={selected.id} motor={live} canOrder={canEditProject} t={tr} lang={lang} />}
            {live && selected && <ProjectMotorTests projectId={selected.id} motor={live} showAll={showAllVersions} t={tr} />}
            {live && <ActivityChip rows={activityRows} motor={live} t={tr} />}
            {live && <Stack direction="row" spacing={0.5} alignItems="center">
              <span>{canManageProjectMotors ? <Select size="small" value={live.status === 'trial' ? 'trial' : 'current'} disabled={busy} onChange={(e) => void changeMotorStatus(live, e.target.value as 'current' | 'trial')} aria-label={tr('motorStatus.label')} sx={{ minWidth: 90 }}><MenuItem value="current">{tr('motorStatus.current')}</MenuItem><MenuItem value="trial">{tr('motorStatus.trial')}</MenuItem></Select> : <Chip size="small" label={tr(`motorStatus.${live.status === 'trial' ? 'trial' : 'current'}`)} />}</span>
              <HelpTip title={tr('motorStatus.tip')} />
              {canManageProjectMotors && <Tooltip title={tr('unlink')}><span><IconButton size="small" aria-label={tr('unlink')} disabled={busy} onClick={() => setUnlinkTarget(live)} sx={{ color: 'var(--text-3)' }}><DeleteOutlineIcon sx={{ fontSize: 18 }} /></IconButton></span></Tooltip>}
            </Stack>}
          </Stack>, isRecommended(live));
        };
        const historyHeader = (r: (typeof rows)[number], colSpan: number) => headerRow(colSpan, motorColor(r.motor), true, <Stack direction="row" alignItems="center" spacing={0.8} flexWrap="wrap" useFlexGap data-testid="history-header">
          <Chip size="small" variant="outlined" icon={<HistoryIcon sx={{ fontSize: 14 }} />} label={tr('snapshots.history')} sx={{ height: 20, fontSize: 10.5 }} />
          <Typography sx={{ fontSize: 12, color: 'var(--text-1)' }}>{[r.motor.created_at ? new Date(r.motor.created_at).toLocaleString() : '', r.motor.author_display_name, r.motor.source ? snapshotSourceLabel(r.motor.source, tr) : ''].filter(Boolean).join(' · ')}</Typography>
          {r.estimate && <Chip size="small" label={tr('comparison.estimate')} />}
          <Tooltip title={tr('snapshots.details')}><IconButton size="small" aria-label={tr('snapshots.details')} onClick={() => setHistoryDetail(r.motor)} sx={{ color: 'var(--text-3)' }}><InfoOutlinedIcon sx={{ fontSize: 16 }} /></IconButton></Tooltip>
          {stepNote(r.motor)}
        </Stack>);
        return <Box ref={motorsViewRef} sx={{ minWidth: 0, pb: 8 /* the last row can be scrolled above the chat button */ }}>
        {picked && requirements && <>
          <RequirementTable requirements={requirements} motors={checked} picked={picked} onPick={pick} onOpen={(m) => openMotor(m, m.results?.find((r) => r.has_result)?.duty)} activity={activityRows} t={tr}
            actions={(m) => <OrderMotorButton projectId={selected.id} motor={m} canOrder={canEditProject} t={tr} lang={lang} />} />
          <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 1 }} data-testid="points-of-motor">
            <Typography sx={{ fontSize: 14, fontWeight: 700, color: 'var(--text-0)' }}>{tr('requirements.points')}</Typography>
            {checked.length > 1 && <Select size="small" value={variantKey(picked)} onChange={(e) => { const m = checked.find((x) => variantKey(x) === e.target.value); if (m) pick(m); }} inputProps={{ 'aria-label': tr('requirements.motor') }} sx={{ minWidth: 0 }}>{checked.map((m) => <MenuItem key={variantKey(m)} value={variantKey(m)}>{m.die} / {m.config}</MenuItem>)}</Select>}
          </Stack>
        </>}
        {visibleMotors.length === 0 ? <Typography sx={{ color: 'var(--text-3)', fontSize: 12 }}>{tr('noMotors')}</Typography> : <SharedComparisonTable rows={rows} columns={developmentComparisonColumns(tr, rows)} rowKey={(r) => r.id} rankGroup={comparisonRankGroup} rowLabel={() => <span />} labelHeader="" rowAccent={(r) => motorColor(r.motor)} onRowClick={(r) => { if (!r.history) void openProjectMotor({ id: selected.id, title: selected.title }, r.motor, r.result.duty).catch((e) => setError(e instanceof Error ? e.message : String(e))); }} headInGroups renderGroupHeader={(r, index, _all, colSpan, headRow) => { const flags = headerFlags(rowMotors, index); return flags.group || flags.history ? <>{flags.group && groupHeader(r, colSpan)}{flags.group && headRow}{flags.history && historyHeader(r, colSpan)}</> : null; }} showAllInputs inputHeaderColor="var(--text-2)" resultHeaderColor="var(--text-2)" enableColumnPicker columnPickerTitle={tr('comparison.columns')} columnPickerLabel={tr('comparison.chooseColumns')} empty={<Typography>{tr('noResults')}</Typography>} renderHeadEnd={() => <Box component="th" sx={{ px: 1, py: 0.65, fontSize: 10, color: 'var(--text-3)', borderBottom: '1px solid var(--line-soft)', textAlign: 'left', ...STAYS_RIGHT, bgcolor: 'var(--panel-2)' }}>{tr('comparison.actions')}</Box>} renderRowEnd={(r) => <Box component="td" onClick={(e) => e.stopPropagation()} sx={{ px: 0.5, borderBottom: '1px solid var(--app-bg)', whiteSpace: 'nowrap', cursor: 'default', ...STAYS_RIGHT }}>{r.history ? null : <MotorOpenActions motor={r.motor} duty={r.result.duty} engineer={canManageGlobally} t={tr} projectId={selected.id} projectTitle={selected.title} showAll={showAllVersions} />}</Box>} />}
      </Box>; })()}
    </Box>}
    {view === 'messages' && <Box><Stack spacing={0.8} sx={{ mb: 1 }}>{messages.map((m, i) => <Box key={`${m.created_at}-${i}`}>{i === firstUnreadIndex(messages, shownUnread) && <Divider sx={{ mb: 0.8, fontSize: 10.5 }}><Chip size="small" color="primary" label={tr('unread.new')} sx={{ height: 16, fontSize: 10 }} /></Divider>}<Paper sx={{ p: 1, bgcolor: m.staff_only ? 'var(--internal-tint, rgba(255, 193, 7, 0.12))' : 'var(--panel-2)', ...(m.staff_only ? { borderLeft: '3px solid', borderLeftColor: 'warning.main' } : {}), ...(m.id && shownUnread.has(m.id) ? { borderLeft: '3px solid', borderLeftColor: 'primary.main' } : {}) }}><Typography sx={{ fontSize: 10, color: 'var(--text-3)' }}>{m.author_display_name || tr('projectMember')} · {stampText(m.created_at, i18n.language)}</Typography><Typography sx={{ fontSize: 12, whiteSpace: 'pre-wrap', color: 'var(--text-1)' }}>{m.text}</Typography>{m.field_ref && <Chip size="small" label={m.field_ref} />}{m.staff_only && <Tooltip title={tr('internalMessageTip')}><Chip size="small" color="warning" label={tr('internalMessage')} sx={{ ml: 0.5 }} /></Tooltip>}{m.price_restricted && <Tooltip title={tr('priceRestrictedTip')}><Chip size="small" label={tr('priceRestricted')} sx={{ ml: 0.5 }} /></Tooltip>}</Paper></Box>)}</Stack>{selected.thread_moved ? <Alert severity="info" sx={{ fontSize: 12 }}>{tr('threadMoved')}{selected.thread_moved.url && <> <a href={selected.thread_moved.url} target="_blank" rel="noopener noreferrer">{selected.thread_moved.url}</a></>}</Alert> : <><Box sx={{ display: 'flex', gap: 1 }}><TextField size="small" fullWidth multiline maxRows={4} value={message} onChange={(e) => setMessage(e.target.value)} placeholder={tr('writeMessage')} /><Select size="small" displayEmpty value={messageFieldRef} onChange={(e) => setMessageFieldRef(e.target.value)}><MenuItem value="">{tr('noFieldReference')}</MenuItem>{sections.flatMap((section) => (section.fields ?? []).map((f) => <MenuItem key={`${section.id}:${f.id}`} value={`${section.id}:${f.id}`}>{label(f.short_label ?? f.label)}</MenuItem>))}</Select><Tooltip title={audienceBlocked ? tr(audienceBlocked) : ''}><span><Button disabled={busy || !message.trim() || audienceBlocked !== null} onClick={() => void postMessage()}>{tr('send')}</Button></span></Tooltip></Box>{canPostInternal && <Box sx={{ mt: 0.5 }}><MessageAudience value={audience} fixed={null} onChange={(value) => setAudienceState({ project: selected.id, identity: user?.email ?? '', value })} t={tr} /></Box>}{canSetPrices && <Tooltip title={tr('priceRestrictedTip')}><FormControlLabel sx={{ ml: 0 }} control={<Switch size="small" checked={messageRestricted} onChange={(e) => setMessageRestricted(e.target.checked)} />} label={<Typography sx={{ fontSize: 12 }}>{tr('priceRestricted')}</Typography>} /></Tooltip>}<Typography sx={{ mt: 0.5, fontSize: 10.5, color: 'var(--text-4)' }}>{tr('noEmail')}</Typography></>}</Box>}
    {view === 'strength' && strengthVisible && <Model3DSuspense fallback={<CircularProgress size={18} />}><StrengthRuns projectId={selected.id} simulations={tabVisible('mechanical', { signedIn: true, fullUI: hasSimulationUI(enforced, isAdmin, role), isAdmin, canSolve })} /></Model3DSuspense>}
    {view === 'schemas' && <Model3DSuspense fallback={<CircularProgress size={18} />}><ProjectSchemas key={selected.id} projectId={selected.id} projectTitle={selected.title} language={i18n.language} takeLinkItem={() => { const id = linkSchema.current; linkSchema.current = ''; return id; }} t={tr} /></Model3DSuspense>}
    {view === 'documents' && <ProjectDocuments projectId={selected.id} language={i18n.language} t={tr} takeLinkItem={(id) => { const l = linkItem.current; if (l?.id !== id) return undefined; linkItem.current = null; return l.item; }} onCoverChange={(version) => { setSelected((cur) => (cur && cur.id === selected.id ? { ...cur, cover_version: version } : cur)); }} />}
    {view === 'model3d' && <Model3DSuspense fallback={<CircularProgress size={18} />}><ProjectModel3D projectId={selected.id} controller={isController} motors={[...motors.filter((m) => m.kind !== 'history' && m.recommended), ...motors.filter((m) => m.kind !== 'history' && !m.recommended)]} language={i18n.language} takeLinkItem={(id) => { const l = linkModel.current; if (l?.id !== id) return undefined; linkModel.current = null; return l.item; }} onMachiningOpen={() => void openTab('machining')} /></Model3DSuspense>}
    {view === 'machining' && canMachining && <Model3DSuspense fallback={<CircularProgress size={18} /></Model3DSuspense>}><ProjectMachining projectId={selected.id} t={tr} language={i18n.language} canEdit={canEditProject || canManageGlobally} /></Model3DSuspense>}
    {view === 'certification' && certificationVisible && <ContractSuspense fallback={<CircularProgress size={18} />}><ProjectCertification projectId={selected.id} isAdmin={isAdmin} /></ContractSuspense>}
    {view === 'contract' && contractVisible && <ContractSuspense fallback={<CircularProgress size={18} />}><ProjectContract projectId={selected.id} isAdmin={isAdmin} /></ContractSuspense>}
    {view === 'production' && <ProjectProductions projectId={selected.id} entries={productions} language={i18n.language} t={tr}
      canLink={canManageProjectMotors} onChanged={() => setProductionsRev((n) => n + 1)} />}
    {view === 'quote' && selected.quote_shared && <ProjectQuote key={selected.id} projectId={selected.id} t={tr} />}
    {view === 'cost' && isAdmin && <CostEstimateWizard key={selected.id} projectId={selected.id} language={i18n.language} t={tr} who={user?.email ?? 'admin'}
      onShared={(value) => setSelected((cur) => (cur && cur.id === selected.id ? { ...cur, quote_shared: value } : cur))} />}
    <TypeDialog value={pendingType} busy={busy} onClose={() => setPendingType(null)} onSubmit={() => void submitType()} ct={ct} />
    <RenameDialog value={renameTo} busy={busy} onChange={setRenameTo} onClose={() => setRenameTo(null)} onSubmit={() => void submitRename()} t={tr} />
    <InviteDialog open={inviteOpen} busy={busy} email={email} role={memberRole} onEmail={setEmail} onRole={setMemberRole} prices={memberPrices} onPrices={setMemberPrices} canSetPrices={canSetPrices} members={selected?.member_switches ?? []} onSwitch={(m: string, v: boolean) => void switchPrices(m, v)} onClose={() => setInviteOpen(false)} onSubmit={() => void submitInvite()} t={tr} />
    <LinkMotorDialog open={linkOpen} busy={busy} error={error} projectId={selected.id} picker={picker} onClose={() => setLinkOpen(false)} onSubmit={(item: ProjectMotorPickerItem) => void submitLink(item)} onRestore={(item: ProjectMotorPickerItem) => void restoreMotor(item)} t={tr} />
    <Dialog open={!!unlinkTarget} onClose={() => !busy && setUnlinkTarget(null)}><DialogTitle>{tr('unlink')} {unlinkTarget?.die} / {unlinkTarget?.config}?</DialogTitle><DialogContent>{tr('unlinkConfirm')}</DialogContent><DialogActions><Button disabled={busy} onClick={() => setUnlinkTarget(null)}>{tr('cancel')}</Button><Button color="error" disabled={busy} onClick={() => void confirmUnlink()}>{tr('unlink')}</Button></DialogActions></Dialog>
    <Dialog open={!!pendingStatusForProject(pendingProjectStatus, selected.id)} onClose={() => !busy && setPendingProjectStatus((value) => cancelProjectStatus(value))}><DialogTitle>{tr('confirmProjectStatus.title')}</DialogTitle><DialogContent>{tr('confirmProjectStatus.body', { status: pendingProjectStatus ? tr(`status.${pendingProjectStatus.proposed}`) : '' })}</DialogContent><DialogActions><Button disabled={busy} onClick={() => setPendingProjectStatus((value) => cancelProjectStatus(value))}>{tr('cancel')}</Button><Button disabled={busy} variant="contained" onClick={() => void confirmProjectStatus()}>{tr('confirmProjectStatus.confirm')}</Button></DialogActions></Dialog>
        <Dialog open={fieldReviewOpen} onClose={() => setFieldReviewOpen(false)} fullWidth maxWidth="sm"><DialogTitle>{reviewField.startsWith('section:') ? tr('sectionReview') : tr('fieldReview')}: {reviewField.startsWith('mission_profile:') ? tr('field.missionProfileRow', { row: reviewField.slice('mission_profile:'.length) }) : (() => { const id = reviewField.split('.').pop(); const field = sections.flatMap((section) => section.fields).find((item) => item.id === id); if (field) return label(field.short_label ?? field.label); if (reviewField.startsWith('section:')) { const section = sections.find((item) => item.id === reviewField.slice('section:'.length)); return section ? sectionTitle(section.title) : tr('sectionReview'); } return reviewField; })()}</DialogTitle><DialogContent><Stack spacing={0.8} sx={{ pt: 0.5 }}>{messages.filter((message) => reviewRefs(reviewField).some((ref) => matchesFieldReference(message.field_ref, ref))).map((message, index) => <Paper key={message.id ?? `${message.created_at}-${index}`} variant="outlined" sx={{ p: 1 }}><Typography sx={{ fontSize: 10, color: 'var(--text-3)' }}>{message.author_display_name || tr('projectMember')} · {message.version ? `v${message.version}` : tr('currentDraft')}</Typography><Typography sx={{ fontSize: 12, whiteSpace: 'pre-wrap' }}>{message.text}</Typography>{message.staff_only && <Chip size="small" color="warning" label={tr('internalMessage')} sx={{ mr: 0.5 }} />}{message.resolved && <Chip size="small" label={tr('resolved')} />}{canEditSpec && message.id && <Button size="small" variant={message.id === reviewTargetId ? 'contained' : 'text'} onClick={() => { setReviewTargetId(message.id === reviewTargetId ? null : message.id!); setReviewAudienceState(null); }}>{tr('answerNote')}</Button>}{canEditSpec && message.id && <Button size="small" onClick={() => void resolveReviewMessage(message.id!, !message.resolved)}>{message.resolved ? tr('reopen') : tr('resolve')}</Button>}</Paper>)}{!messages.some((message) => reviewRefs(reviewField).some((ref) => matchesFieldReference(message.field_ref, ref))) && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{tr('noFieldComments')}</Typography>}{canEditSpec && <><TextField size="small" multiline minRows={3} value={reviewComment} onChange={(event) => setReviewComment(event.target.value)} placeholder={tr('writeFieldReview')} />{canPostInternal && <MessageAudience value={reviewAudience} fixed={fixedAudience(canPostInternal, reviewParent)} onChange={(value) => setReviewAudienceState({ project: selected.id, identity: user?.email ?? '', value })} t={tr} />}<Tooltip title={reviewAudienceBlocked ? tr(reviewAudienceBlocked) : ''}><span><Button disabled={busy || !reviewComment.trim() || reviewAudienceBlocked !== null} onClick={() => void postFieldReview()}>{tr('addFieldReview')}</Button></span></Tooltip></>}</Stack></DialogContent><DialogActions><Button onClick={() => setFieldReviewOpen(false)}>{tr('close')}</Button></DialogActions></Dialog>    <Dialog open={!!historyDetail} onClose={() => setHistoryDetail(null)} fullWidth maxWidth="sm"><DialogTitle>{tr('snapshots.history')} · {historyDetail?.die} / {historyDetail?.config}</DialogTitle><DialogContent><Stack spacing={0.7} sx={{ pt: 0.5 }}><Typography variant="body2">{historyDetail?.author_display_name} · {historyDetail?.created_at ? new Date(historyDetail.created_at).toLocaleString() : ''}</Typography>{historyDetail?.source && <Typography variant="body2">{tr('snapshots.source')}: {snapshotSourceLabel(historyDetail.source, tr)}</Typography>}{historyDetail?.note && <Tooltip title={historyDetail.note}><Typography variant="body2" noWrap sx={{ maxWidth: '100%' }}>{historyDetail.note}</Typography></Tooltip>}</Stack></DialogContent><DialogActions><Button onClick={() => setHistoryDetail(null)}>{tr('close')}</Button></DialogActions></Dialog>
    {canEditProject && !canManageGlobally && <Button size="small" sx={{ mt: 1 }} onClick={() => setInviteOpen(true)}>{tr('invite')}</Button>}
    {compareVersions && <VersionDiffDialog open onClose={() => setCompareVersions(null)} a={versionA} b={versionB} t={tr} schema={schema} lang={lang} />}
    <Dialog open={!!reloadPreview} onClose={() => setReloadPreview(null)} fullWidth maxWidth="md">
      <DialogTitle>{tr('reloadReview')}</DialogTitle><DialogContent>
        <Typography variant="body2" sx={{ mb: 1 }}>{tr('reloadConfirm')}</Typography>
        {reloadPreview && semanticSpecificationDiff(draftRef.current, reloadPreview.fresh.draft, { before: schema ?? undefined, after: reloadPreview.fresh.schema }).map((entry, index) => <Box key={index} sx={{ py: 0.6, borderBottom: '1px solid var(--line-soft)' }}>
          <Typography sx={{ fontSize: 12, fontWeight: 600 }}>{formatDiffLabel(entry, reloadPreview.fresh.schema ?? schema ?? undefined, lang, key => tr(key.replace('versionDiff.property.', 'diffProperty.')))}</Typography>
          <Typography sx={{ fontSize: 12 }}>{tr('reloadLocal')}: {formatDiffValue(entry.before, entry, schema ?? undefined, lang, tr)} · {tr('reloadServer')}: {formatDiffValue(entry.after, entry, reloadPreview.fresh.schema ?? schema ?? undefined, lang, tr)}</Typography>
        </Box>)}
      </DialogContent><DialogActions><Button onClick={() => setReloadPreview(null)}>{tr('cancel')}</Button><Button color="warning" onClick={confirmReload}>{tr('reloadDraft')}</Button></DialogActions>
    </Dialog>
    <Dialog open={migrationOpen} onClose={() => !migrationBusy && setMigrationOpen(false)} fullWidth maxWidth="sm">
      <DialogTitle>{tr('migration.title')}</DialogTitle>
      <DialogContent><Stack spacing={1.2} sx={{ pt: 0.5 }}>
        <Typography variant="body2">{tr('migration.body')}</Typography>
        {(() => {          const candidate = migrationS1Candidate(migrationPreview as MigrationPreviewView | null);          const old = (migrationPreview?.draft.provenance as Record<string, unknown> | undefined)?.schema_migrations as Array<Record<string, unknown>> | undefined;          const previous = old?.at(-1)?.legacy_1_4;          const oldAnswer = previous && typeof previous === 'object' ? previous as Record<string, unknown> : {}; const oldPoint = oldAnswer.value && typeof oldAnswer.value === 'object' ? oldAnswer.value as Record<string, unknown> : oldAnswer;          const rangeValue = (key: string) => {            const x = oldPoint[key];            if (x && typeof x === 'object') { const outer = x as Record<string, unknown>; const r = outer.value && typeof outer.value === 'object' ? outer.value as Record<string, unknown> : outer; const min = r.minimum ?? r.min ?? r.from; const max = r.maximum ?? r.max ?? r.to; return `${min ?? '—'}–${max ?? '—'}`; }            return x == null ? '—' : String(x);          };          const stale = !!migrationPreview && migrationPreview.source_revision !== revisionRef.current;          return <Paper variant="outlined" sx={{ p: 1.2, bgcolor: 'var(--panel-2)' }}>            <Typography sx={{ fontSize: 12, fontWeight: 700, mb: 0.5 }}>{tr('migration.preview')}</Typography>            <Typography sx={{ fontSize: 12 }}>{label(schema?.sections.find((s) => s.id === '1')?.fields?.find((f) => f.id === '1_4')?.short_label ?? schema?.sections.find((s) => s.id === '1')?.fields?.find((f) => f.id === '1_4')?.label) || tr('specification')}</Typography>            {candidate ? <Stack direction="row" spacing={1.2} flexWrap="wrap"><Typography sx={{ fontSize: 12 }}>{tr('field.torque')}: {candidate.torque_Nm} N·m</Typography><Typography sx={{ fontSize: 12 }}>{tr('field.speed')}: {candidate.speed_rpm} rpm</Typography><Typography sx={{ fontSize: 12 }}>{tr('field.power')}: {candidate.shaft_power_W.toFixed(2)} W</Typography></Stack> : <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{tr('unknown')}</Typography>}            {previous !== undefined && <><Typography sx={{ fontSize: 11, color: 'var(--text-3)' }}>{tr('migration.retainedRange')}: {tr('field.torque')} {rangeValue('torque_Nm')} N·m · {tr('field.speed')} {rangeValue('speed_rpm')} rpm</Typography><Typography sx={{ fontSize: 11, color: 'var(--text-3)' }}>{tr('migration.legacyInputPower')}: {rangeValue('input_power_W')} W &#183; {tr('migration.legacyOutputPower')}: {rangeValue('output_power_W')} W</Typography></>}            {migrationPreview?.issues.map((issue, i) => { const key = `migration.issues.${issue.code}`; const translated = tr(key); return <Typography key={`${issue.code}-${i}`} role="status" sx={{ fontSize: 12, mt: 0.5 }}>{translated === key ? tr('migration.issueFallback') : translated}</Typography>; })}            {stale && <Alert severity="warning">{tr('migration.stale')}</Alert>}          </Paper>
;        })()}
        {migrationPreview?.requires_acknowledgement && <FormControlLabel control={<Checkbox checked={migrationAck} onChange={(e) => setMigrationAck(e.target.checked)} />} label={<Typography sx={{ fontSize: 12 }}>{tr('migration.ack')}</Typography>} />}
      </Stack></DialogContent>
      <DialogActions><Button disabled={migrationBusy} onClick={() => setMigrationOpen(false)}>{tr('migration.cancel')}</Button><Button variant="contained" disabled={migrationBusy || !migrationPreview || !canApplyMigrationPreview(migrationPreview as MigrationPreviewView, revisionRef.current, migrationAck)} onClick={() => void applyMigration()}>{migrationBusy ? <CircularProgress size={16} /> : tr('migration.apply')}</Button></DialogActions>
    </Dialog>
  </Box>;
}
/** Staff name the project and the customer organisation; a customer gives (optionally) its company.  The server always generates the id. */
function CreateDialog({ open, busy, error, staff, title, org, id, type, onTitle, onOrg, onType, onClose, onSubmit, t, ct }: any) { return <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm"><DialogTitle sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>{t('newProject')}<HelpTip title={t(staff ? 'newProjectTipStaff' : 'newProjectTip')} /></DialogTitle><DialogContent><Stack spacing={1.2} sx={{ pt: 1 }}>{staff && <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}><TextField select fullWidth label={ct('type.label')} value={type} onChange={(e) => onType(e.target.value as ProjectType)} inputProps={{ 'data-testid': 'new-project-type' }}>{PROJECT_TYPES.map((v) => <MenuItem key={v} value={v}><Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75 }}><ProjectTypeIcon type={v} size={16} />{ct(`type.${v}`)}</Box></MenuItem>)}</TextField><HelpTip title={ct('type.createTip')} /></Box>}{staff && <TextField label={t('projectTitle')} value={title} onChange={(e) => onTitle(e.target.value)} autoFocus inputProps={{ maxLength: 120 }} />}<TextField label={staff ? t('customerOrg') : t('yourCompany')} value={org} onChange={(e) => onOrg(e.target.value)} inputProps={{ maxLength: 120 }} />{error && <Alert severity="error" data-testid="new-project-error">{error}</Alert>}</Stack></DialogContent><DialogActions><Button onClick={onClose}>{t('cancel')}</Button><Button disabled={busy || !createReady(staff, { title, org, id })} onClick={onSubmit}>{t('create')}</Button></DialogActions></Dialog>; }
/** Staff give a project its name; from then on it no longer follows the specification (the server clears `auto_title`). */
/** The project type of an open project (admins only): Motor / Controller / Propeller / Other; a change is confirmed first. */
function ProjectTypeSelect({ value, busy, onChange, ct }: { value: ProjectType; busy: boolean; onChange: (v: ProjectType) => void; ct: (key: string) => string }) {
  return <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}><Select size="small" value={value} disabled={busy} data-testid="project-type-select" aria-label={ct('type.label')} onChange={(e) => { const next = e.target.value as ProjectType; if (next !== value) onChange(next); }}>{PROJECT_TYPES.map((v) => <MenuItem key={v} value={v}><Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75 }}><ProjectTypeIcon type={v} size={16} />{ct(`type.${v}`)}</Box></MenuItem>)}</Select><HelpTip title={ct('type.switchTip')} /></Box>;
}
function TypeDialog({ value, busy, onClose, onSubmit, ct }: { value: ProjectType | null; busy: boolean; onClose: () => void; onSubmit: () => void; ct: (key: string, args?: Record<string, unknown>) => string }) {
  return <Dialog open={value !== null} onClose={() => !busy && onClose()} fullWidth maxWidth="xs"><DialogTitle>{ct('type.confirmTitle', { type: value ? ct(`type.${value}`) : '' })}</DialogTitle><DialogContent>{ct('type.confirmBody')}</DialogContent><DialogActions><Button disabled={busy} onClick={onClose}>{ct('type.cancel')}</Button><Button disabled={busy} variant="contained" data-testid="project-type-confirm" onClick={onSubmit}>{ct('type.confirm')}</Button></DialogActions></Dialog>;
}
function RenameDialog({ value, busy, onChange, onClose, onSubmit, t }: { value: string | null; busy: boolean; onChange: (v: string) => void; onClose: () => void; onSubmit: () => void; t: (key: string) => string }) { return <Dialog open={value !== null} onClose={() => !busy && onClose()} fullWidth maxWidth="xs"><DialogTitle>{t('renameProject')}</DialogTitle><DialogContent><TextField label={t('projectTitle')} value={value ?? ''} onChange={(e) => onChange(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && value?.trim()) { e.preventDefault(); onSubmit(); } }} autoFocus fullWidth inputProps={{ maxLength: 120 }} sx={{ mt: 1 }} /></DialogContent><DialogActions><Button disabled={busy} onClick={onClose}>{t('cancel')}</Button><Button disabled={busy || !value?.trim()} onClick={onSubmit}>{t('save')}</Button></DialogActions></Dialog>; }
function InviteDialog({ open, busy, email, role, onEmail, onRole, prices, onPrices, canSetPrices, members, onSwitch, onClose, onSubmit, t }: any) { return <Dialog open={open} onClose={onClose} fullWidth maxWidth="xs"><DialogTitle>{t('invite')}</DialogTitle><DialogContent><Stack spacing={1.2} sx={{ pt: 1 }}><TextField label={t('email')} value={email} onChange={(e) => onEmail(e.target.value)} /><Select value={role} onChange={(e) => onRole(e.target.value)}>{['customer', 'engineer', 'owner'].map((v) => <MenuItem key={v} value={v}>{t(`memberRole.${v}`)}</MenuItem>)}</Select>{canSetPrices && role !== 'owner' && <Tooltip title={t('seesPricesTip')}><FormControlLabel control={<Switch size="small" checked={!!prices} onChange={(e) => onPrices(e.target.checked)} />} label={t('seesPrices')} /></Tooltip>}{canSetPrices && (members ?? []).filter((m: any) => m.role !== 'owner').map((m: any) => <Tooltip key={m.email} title={t('seesPricesTip')}><FormControlLabel control={<Switch size="small" disabled={busy} checked={m.sees_prices === true} onChange={(e) => onSwitch(m.email, e.target.checked)} />} label={`${m.email} · ${t('seesPrices')}`} /></Tooltip>)}</Stack></DialogContent><DialogActions><Button onClick={onClose}>{t('cancel')}</Button><Button disabled={busy || !email.includes('@')} onClick={onSubmit}>{t('invite')}</Button></DialogActions></Dialog>; }
function snapshotSourceLabel(source: string, t: (key: string) => string): string { return t(snapshotSourceKey(source) ?? 'snapshots.sourceOther'); }
function VersionHistory({ versions, onCompare, t }: { versions: SpecSnapshot[]; onCompare: (a: number, b: number) => void; t: (key: string, args?: Record<string, unknown>) => string }) { const [a, setA] = useState('');
  const [b, setB] = useState(''); return <Box><Typography sx={{ fontSize: 12, fontWeight: 700, mb: 0.5 }}>{t('history')}</Typography>{versions.length === 0 ? <Typography sx={{ fontSize: 11, color: 'var(--text-4)' }}>{t('noVersions')}</Typography> : <Box sx={{ display: 'flex', gap: 0.7, alignItems: 'center', flexWrap: 'wrap' }}><Select size="small" value={a} displayEmpty onChange={(e) => setA(e.target.value)}><MenuItem value="">{t('versionA')}</MenuItem>{versions.map((v) => <MenuItem key={v.version} value={String(v.version)}>v{v.version}</MenuItem>)}</Select><Select size="small" value={b} displayEmpty onChange={(e) => setB(e.target.value)}><MenuItem value="">{t('versionB')}</MenuItem>{versions.map((v) => <MenuItem key={v.version} value={String(v.version)}>v{v.version}</MenuItem>)}</Select><Button size="small" disabled={!a || !b || a === b} onClick={() => onCompare(Number(a), Number(b))}>{t('compare')}</Button>{versions.map((v) => <Chip key={v.version} size="small" label={`v${v.version} · ${v.author_display_name || t('projectMember')}`} title={stampText(v.created_at)} />)}</Box>}</Box>; }
function VersionDiffDialog({ open, onClose, a, b, t, schema, lang }: { open: boolean; onClose: () => void; a: SpecSnapshot | null; b: SpecSnapshot | null; t: (key: string, args?: Record<string, unknown>) => string; schema: DevelopmentSchema | null; lang: string }) {
  const before = a?.spec ?? a?.draft;  const after = b?.spec ?? b?.draft;  const diff = useMemo(() => semanticSpecificationDiff(before, after, {    before: a?.schema ?? schema ?? undefined,    after: b?.schema ?? schema ?? undefined,  }), [a, b, schema]);
  return <Dialog open={open} onClose={onClose} fullWidth maxWidth="md"><DialogTitle>{t('versionDiff')} · {t('versionFrom', { version: a?.version ?? '?' })} → {t('versionTo', { version: b?.version ?? '?' })}</DialogTitle><DialogContent>{diff.length ? diff.map((entry, index) => {    const fieldLabel = formatDiffLabel(entry, b?.schema ?? a?.schema ?? schema ?? undefined, lang, (key) => t(key.replace('versionDiff.property.', 'diffProperty.')));    const row = entry.rowId ? [...(Array.isArray(after?.mission_profile) ? after.mission_profile : []), ...(Array.isArray(before?.mission_profile) ? before.mission_profile : [])].find((item: any) => String(item.row_id ?? '') === entry.rowId) : undefined;    const label = row?.phase ? `${String(row.phase)} · ${fieldLabel}` : fieldLabel;    return <Box key={`${entry.namespace}:${entry.fieldId}:${entry.rowId ?? ''}:${entry.path}:${index}`} sx={{ py: 0.8, borderBottom: '1px solid var(--line-soft)' }}><Typography sx={{ fontWeight: 700, fontSize: 12 }}>{label}</Typography><Typography sx={{ fontSize: 10, color: 'var(--text-3)' }}>{t(`versionChange.${entry.change}`)}</Typography><Typography sx={{ fontSize: 11, color: 'var(--text-2)' }}>{t('versionBefore')}: {formatDiffValue(entry.before, entry, a?.schema ?? schema ?? undefined, lang, t)}</Typography><Typography sx={{ fontSize: 11, color: 'var(--text-1)' }}>{t('versionAfter')}: {formatDiffValue(entry.after, entry, b?.schema ?? schema ?? undefined, lang, t)}</Typography></Box>;  }) : <Typography sx={{ fontSize: 12 }}>{t('noDiff')}</Typography>}</DialogContent><DialogActions><Button onClick={onClose}>{t('close')}</Button></DialogActions></Dialog>;
}
