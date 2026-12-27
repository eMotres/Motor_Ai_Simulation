/** Simulations > Mechanical > Any part: stress, movement and natural modes of any part or small assembly given as STEP.  The page computes nothing:
 *  it writes the set-up, starts the job and draws what comes back (/api/structural).  A run belongs to its project. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Chip, CircularProgress, LinearProgress, ListSubheader, MenuItem, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { useMaterialsLibrary } from '../../components/materials/useMaterialsLibrary';
import { useRememberedView } from '../../lib/useRememberedView';
import { strengthApi } from './api';
import { damagedRun, draftOf, excitationOf, fmt, toSetup, usableMaterials, usableResult, validView, worstCase, type ExcitationDraft, type Form, type RememberedView } from './plain';
import { OrdersCard, ResultNotes, ResultTiles, Modes, Reactions, RunChecks, TwoMeshes } from './ResultCards';
import { strengthRoute, withoutStrength } from './route';
import SetupColumn, { BodiesDialog } from './SetupColumn';
import { isBusy, rememberedOf, useStrengthStore } from './store';
import StateChip from './StateChip';
import StrengthView, { type ViewId } from './StrengthView';
import type { Source } from './types';

const KINDS: readonly Source['kind'][] = ['model3d', 'document', 'motor', 'upload'];
const select = { minWidth: 0, '& .MuiSelect-select': { fontSize: 13, py: 0.75 } } as const;
const when = (iso: string): string => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(undefined, { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }); };

export default function AnyPartPage() {
  const { t } = useTranslation('structural');
  const s = useStrengthStore();
  const { library } = useMaterialsLibrary();
  const [remembered, remember] = useRememberedView<RememberedView>('structural.page', { project: '', source: null, run: null }, validView);
  const [picked, setPicked] = useState<number[]>([]);
  const [form, setForm] = useState<Form | null>(null);
  const [view, setView] = useState<ViewId>('setup');
  const [caseIndex, setCase] = useState(0);
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const [missing, setMissing] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const { loadProjects, openProject } = s;

  // first visit of this page session: a link to a run, else what was open last time
  useEffect(() => {
    void loadProjects();
    const link = strengthRoute(window.location.href);
    if (link) { window.history.replaceState(null, '', withoutStrength(window.location.href)); void openProject(link.project, { run: link.run }); }
    else if (!useStrengthStore.getState().project && remembered.project) void openProject(remembered.project, { run: remembered.run, source: remembered.source });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const now = JSON.stringify(rememberedOf(s));
  useEffect(() => { const v = JSON.parse(now) as RememberedView; if (v.project) remember(v); }, [now, remember]);

  // another part or another run: nothing of the last one stays selected
  const shown = `${s.geometryKey ?? ''}|${s.run?.id ?? ''}`;
  useEffect(() => { setPicked([]); setForm(null); setMissing(null); setHidden(new Set()); }, [shown]);
  const cases = usableResult(s.run?.result)?.fine.cases;
  useEffect(() => setCase(worstCase(cases ?? [])), [cases]);
  const hasFields = !!s.fields;
  useEffect(() => { setView(hasFields ? (usableResult(useStrengthStore.getState().run?.result)?.fine.cases.length ? 'stress' : 'mode0') : 'setup'); }, [hasFields, s.run?.id]);

  const run = s.run, g = s.geometry, result = usableResult(run?.result), damaged = damagedRun(run);
  // beside a finished run only the engine or drive can be changed: what is typed there is kept here until Apply
  const [runExc, setRunExc] = useState<ExcitationDraft | null | undefined>(undefined);
  const stored = run?.setup.excitation;
  useEffect(() => setRunExc(undefined), [run?.id, stored]);
  const draft = useMemo(() => (run ? { ...draftOf(run.name, run.setup), ...(runExc !== undefined ? { excitation: runExc } : {}) } : s.draft), [run, s.draft, runExc]);
  const retable = run?.status === 'done' && (result?.fine.modes.length ?? 0) > 0 && s.canEdit;
  const apply = () => {
    const e = draft?.excitation ? excitationOf(draft.excitation) : null;
    if (!e) return;
    if ('missing' in e) { setMissing(t(`missing.${e.missing}`)); return; }
    setMissing(null);
    void s.applyExcitation(e.excitation);
  };
  const materials = useMemo(() => usableMaterials(library), [library]);
  const yields = useMemo(() => draft?.bodies.map((b) => b?.yield_mpa ?? null) ?? [], [draft]);
  const onHidden = useCallback((b: number) => setHidden((h) => { const n = new Set(h); const k = `body_${b}`; if (n.has(k)) n.delete(k); else n.add(k); return n; }), []);
  const busy = isBusy(run?.status);

  const start = () => {
    if (!s.draft || !g) return;
    const r = toSetup(s.draft, g);
    if ('missing' in r) { setMissing(t(`missing.${r.missing}`, { what: r.what ?? '' })); return; }
    setMissing(null);
    void s.start(r.setup, s.draft.name.trim());
  };
  const sourceId = (x: { kind: string; id: string } | null) => (x ? `${x.kind}|${x.id}` : '');
  const known = s.source && s.sources.some((x) => sourceId(x) === sourceId(s.source));
  const overlap = result?.meshes?.fine?.overlap_mm3 ?? 0;

  return (
    <Box sx={{ height: '100%', overflowY: 'auto', p: { xs: 1, md: 1.5 }, display: 'flex', flexDirection: 'column', gap: 1.25 }} data-testid="strength-page">
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <TextField select size="small" label={t('project')} value={s.projects?.some((p) => p.id === s.project) ? s.project : ''} onChange={(e) => void openProject(e.target.value)} InputLabelProps={{ shrink: true }}
          sx={{ ...select, width: { xs: '100%', sm: 200 } }} SelectProps={{ inputProps: { 'aria-label': t('project') } }}>
          {(s.projects ?? []).map((p) => <MenuItem key={p.id} value={p.id} dense>{p.title}</MenuItem>)}
        </TextField>
        <TextField select size="small" label={t('part')} value={known ? sourceId(s.source) : ''} disabled={!s.project} InputLabelProps={{ shrink: true }} sx={{ ...select, width: { xs: '100%', sm: 290 } }}
          SelectProps={{ inputProps: { 'aria-label': t('part') } }}
          onChange={(e) => { const x = s.sources.find((q) => sourceId(q) === e.target.value); if (x) void s.openSource(x); }}>
          {KINDS.flatMap((k) => { const rows = s.sources.filter((x) => x.kind === k); return rows.length ? [<ListSubheader key={k} sx={{ lineHeight: '30px' }}>{t(`source.${k}`)}</ListSubheader>,
            ...rows.map((x) => <MenuItem key={sourceId(x)} value={sourceId(x)} dense sx={{ opacity: x.newest === false ? 0.6 : 1 }}>{x.name}{x.revision ? `, ${t('rev', { n: x.revision })}` : ''}</MenuItem>)] : []; })}
        </TextField>
        {s.canEdit && <><Button size="small" variant="outlined" disabled={!s.project || s.upload !== null} onClick={() => file.current?.click()} sx={{ textTransform: 'none', height: 36 }}>{s.upload !== null ? `${Math.round(100 * s.upload)} %` : t('uploadStep')}</Button>
          <input ref={file} type="file" hidden accept=".step,.stp" data-testid="strength-file" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void s.addFile(f); }} /></>}
        <TextField select size="small" label={t('run')} value={run?.id ?? 'new'} disabled={!s.project} InputLabelProps={{ shrink: true }} sx={{ ...select, width: { xs: '100%', sm: 260 } }} SelectProps={{ inputProps: { 'aria-label': t('run') } }}
          onChange={(e) => { if (e.target.value === 'new') s.newRun(); else void s.openRun(e.target.value); }}>
          <MenuItem value="new" dense>{t('newRun')}</MenuItem>
          {run && !s.runs.some((r) => r.id === run.id) && <MenuItem value={run.id} dense>{run.name}</MenuItem>}
          {s.runs.map((r) => <MenuItem key={r.id} value={r.id} dense>{r.name}, {when(r.created_at)}</MenuItem>)}
        </TextField>
        {run && <StateChip run={run} />}
        {run && s.staff && <Tooltip title={t('internalTip')}><Chip size="small" variant="outlined" label={run.internal ? t('internal') : t('shared')} onClick={() => void strengthApi.change(s.project, run.id, { internal: !run.internal }).then((r) => useStrengthStore.setState({ run: { ...run, internal: r.internal }, runs: s.runs.map((x) => (x.id === r.id ? { ...x, internal: r.internal } : x)) }))} data-testid="run-internal" /></Tooltip>}
        <Box sx={{ flex: 1 }} />
        {run?.status === 'done' && !damaged && run.pdf === false && <Typography sx={{ fontSize: 12.5, color: 'var(--text-2)' }} data-testid="strength-no-pdf">{t(run.setup.excitation ? 'orders.noPdf' : 'noPdf')}</Typography>}
        {run?.status === 'done' && !damaged && run.pdf !== false && <Button size="small" variant="outlined" onClick={() => void strengthApi.report(s.project, run.id, run.name).catch((e: unknown) => useStrengthStore.setState({ error: e instanceof Error ? e.message : String(e) }))} sx={{ textTransform: 'none', height: 36 }}>PDF</Button>}
        {run && !busy && s.canEdit && <Button size="small" variant="outlined" onClick={() => void s.copyRun()} data-testid="copy-run" sx={{ textTransform: 'none', height: 36 }}>{t('copyAsNew')}</Button>}
        {busy && s.canEdit && <Button size="small" color="error" variant="outlined" disabled={run?.status === 'stopping'} onClick={() => void s.stop()} sx={{ textTransform: 'none', height: 36 }}>{t('stop')}</Button>}
        {!run && s.canEdit && <>
          <TextField size="small" label={t('runName')} value={s.draft?.name ?? ''} disabled={!s.draft} onChange={(e) => s.draft && s.setDraft({ ...s.draft, name: e.target.value })} InputLabelProps={{ shrink: true }} sx={{ width: { xs: '100%', sm: 190 } }} />
          <Button size="small" variant="contained" disabled={!s.draft || s.starting} onClick={start} data-testid="start-run" sx={{ textTransform: 'none', height: 36 }}>{t('start')}</Button></>}
      </Box>

      {busy && <LinearProgress aria-label={t('state.running')} sx={{ flexShrink: 0 }} />}
      {s.error && <Alert severity="error" onClose={s.clearError}>{s.error}{!g && (s.fileBodies?.length ?? 0) > 1 && <Button size="small" onClick={() => setChoosing(true)} sx={{ ml: 1, textTransform: 'none' }}>{t('chooseBodies')}</Button>}</Alert>}
      {missing && <Alert severity="error" onClose={() => setMissing(null)} data-testid="strength-missing">{missing}</Alert>}
      {run?.error && <Alert severity="error">{run.error}</Alert>}
      {damaged && <Alert severity="error" data-testid="strength-damaged">{t('damaged')}</Alert>}
      {!!s.rebased?.changed.length && <Alert severity="warning" data-testid="strength-rebased">{t('rebasedChanged', { names: s.rebased.changed.join(', ') })}</Alert>}
      {!!s.rebased?.lost.length && <Alert severity="error" data-testid="strength-lost">{t('rebasedLost', { names: s.rebased.lost.join(', ') })}</Alert>}
      {overlap > 1 && <Alert severity="warning" data-testid="strength-overlap">{t('overlap', { volume: fmt(overlap) })}</Alert>}
      {(s.loading || s.reading) && !g && <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', fontSize: 13 }}><CircularProgress size={18} />{t(s.reading ? 'readingStep' : 'loading')}</Box>}
      {s.project && !s.loading && !s.reading && !g && !s.error && <Alert severity="info">{t(s.sources.length ? 'choosePart' : 'noParts')}</Alert>}

      {g && draft && (
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', lg: '372px minmax(0, 1fr)' }, gap: 1.25, alignItems: 'start' }}>
          <Box sx={{ order: { xs: 2, lg: 1 }, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1.25 }}>
            <SetupColumn geometry={g} draft={draft} readOnly={!!run || !s.canEdit} onChange={(d) => { setMissing(null); if (run) setRunExc(d.excitation); else s.setDraft(d); }} materials={materials} picked={picked} onPicked={setPicked} form={run ? null : form}
              onForm={(f) => { setForm(f); if (f) setView('setup'); }} hidden={hidden} onHidden={onHidden} massOf={result?.mass.bodies_kg} fileBodies={s.fileBodies}
              onBodies={(ids) => s.source && void s.openSource(s.source, ids)}
              excitationEditable={!!retable} onApply={apply} applying={s.applying} />
            {result && run && <RunChecks result={result} setup={run.setup} />}
          </Box>
          <Box sx={{ order: { xs: 1, lg: 2 }, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1.25 }}>
            {result && <ResultTiles result={result} caseIndex={caseIndex} names={g.bodies.map((b) => b.name)} />}
            {result && <ResultNotes result={result} caseIndex={caseIndex} names={g.bodies.map((b) => b.name)} />}
            <StrengthView sourceKey={`structural|${s.project}|${s.geometryKey}`} geometry={g} meshes={s.meshes} draft={draft} picking={!run && s.canEdit} picked={picked} onPicked={setPicked} hidden={hidden}
              result={result} fields={s.fields} yields={yields} view={view} onView={setView} caseIndex={caseIndex} onCase={setCase} />
            {result && run && <OrdersCard result={result} setup={run.setup} />}
            {result && <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'repeat(2, minmax(0, 1fr))' }, gap: 1.25, alignItems: 'start' }}><TwoMeshes result={result} setup={run!.setup} /><Modes result={result} names={g.bodies.map((b) => b.name)} /><Reactions result={result} caseIndex={caseIndex} /></Box>}
          </Box>
        </Box>
      )}
      {choosing && s.fileBodies && s.source && <BodiesDialog bodies={s.fileBodies} chosen={new Set()} onClose={() => setChoosing(false)} onDone={(ids) => { setChoosing(false); void s.openSource(s.source!, ids); }} />}
    </Box>
  );
}
