/** The state of the strength page: it stays while the user looks at another tab, so a set-up that is being written is not lost. */
import { create } from 'zustand';
import { strengthApi, StrengthApiError, type ProjectRow } from './api';
import { emptyDraft, fromRun, type Draft, type RememberedView } from './plain';
import { bodyMeshes, fieldMesh, type BodyMesh, type FieldMesh } from './scene';
import { readFields, type FieldArray } from './strf';
import type { Excitation, Geometry, Run, RunRow, Source } from './types';

type SourceRef = Pick<Source, 'kind' | 'id'>;
export interface Fields { mesh: FieldMesh; arrays: Record<string, FieldArray> }
/** What a copied set-up needs a look at after its faces were looked for on another revision. */
export type Rebased = Pick<ReturnType<typeof fromRun>, 'changed' | 'lost'>;

interface State {
  projects: ProjectRow[] | null; project: string;
  sources: Source[]; runs: RunRow[]; canEdit: boolean; staff: boolean;
  source: SourceRef | null; geometryKey: string | null; geometry: Geometry | null; meshes: BodyMesh[] | null;
  /** the bodies of the file by their place in it, when they are known: the choice of what is computed */
  fileBodies: Array<{ id: number; name: string }> | null;
  run: Run | null; fields: Fields | null; draft: Draft | null; rebased: Rebased | null;
  /** a set-up that was being written when a run was opened: "New run" brings it back */
  kept: Pick<State, 'source' | 'geometryKey' | 'geometry' | 'meshes' | 'fileBodies' | 'draft' | 'rebased'> | null;
  reading: boolean; loading: boolean; starting: boolean; applying: boolean; upload: number | null; error: string | null;
  loadProjects: () => Promise<void>;
  openProject: (project: string, want?: { source?: SourceRef | null; run?: string | null }) => Promise<void>;
  openSource: (s: SourceRef, bodies?: number[]) => Promise<void>;
  openRun: (id: string) => Promise<void>;
  newRun: () => void;
  copyRun: () => Promise<void>;
  addFile: (f: File) => Promise<void>;
  start: (setup: Parameters<typeof strengthApi.start>[2], name: string) => Promise<void>;
  stop: () => Promise<void>;
  /** a new engine or drive for the open, finished run: its table of speeds is made again from the stored modes, nothing is computed */
  applyExcitation: (e: Excitation) => Promise<void>;
  setDraft: (d: Draft) => void;
  clearError: () => void;
}

const POLL_MS = 1500;
const wait = (ms: number) => new Promise<void>((r) => { setTimeout(r, ms); });
const text = (e: unknown): string => (e instanceof Error ? e.message : String(e));
/** Every opening of something else makes the answers still on their way worthless. */
let turn = 0;

const CLEAN = { geometryKey: null, geometry: null, meshes: null, fileBodies: null, run: null, fields: null, draft: null, rebased: null, reading: false, loading: false, error: null } as const;
export const isBusy = (s: string | undefined): boolean => s === 'queued' || s === 'running' || s === 'stopping';

export const useStrengthStore = create<State>((set, get) => {
  /** The STEP as bodies, faces and triangles, waiting for the short job that reads it. */
  async function geometryOf(project: string, key: string, mine: number): Promise<boolean> {
    for (;;) {
      const r = await strengthApi.reading(project, key);
      if (turn !== mine) return false;
      if (r.status === 'done' && r.geometry) {
        const surface = readFields(await strengthApi.surface(project, key));
        if (turn !== mine) return false;
        set({ geometryKey: key, geometry: r.geometry, meshes: bodyMeshes(surface, r.geometry) });
        return true;
      }
      if (!isBusy(r.status)) {
        set({ error: r.error || 'The STEP file could not be read', fileBodies: r.list ?? get().fileBodies });
        return false;
      }
      await wait(POLL_MS);
      if (turn !== mine) return false;
    }
  }

  async function refreshRuns(project: string, mine: number): Promise<void> {
    const l = await strengthApi.runs(project);
    if (turn === mine) set({ runs: l.runs, canEdit: l.can_edit, staff: l.staff });
  }

  async function follow(project: string, id: string, mine: number): Promise<void> {
    for (;;) {
      await wait(POLL_MS);
      if (turn !== mine) return;
      const run = await strengthApi.run(project, id).catch((e: unknown) => { if (e instanceof StrengthApiError && e.status < 500) throw e; return null; });
      if (turn !== mine) return;
      if (!run) continue;                                 // the server is busy or restarting: asked again
      set({ run });
      if (isBusy(run.status)) continue;
      await refreshRuns(project, mine);
      if (run.status === 'done') await results(project, run, mine);
      return;
    }
  }

  async function results(project: string, run: Run, mine: number): Promise<void> {
    const arrays = readFields(await strengthApi.fields(project, run.id));
    if (turn === mine) set({ fields: { arrays, mesh: fieldMesh(arrays, run.setup.bodies.length) } });
  }

  const guarded = async (mine: number, work: () => Promise<void>): Promise<void> => {
    try { await work(); } catch (e) { if (turn === mine) set({ error: text(e) }); } finally { if (turn === mine) set({ loading: false, reading: false, starting: false }); }
  };

  return {
    projects: null, project: '', sources: [], runs: [], canEdit: false, staff: false, source: null, starting: false, applying: false, upload: null, kept: null, ...CLEAN,
    loadProjects: async () => { try { set({ projects: await strengthApi.projects() }); } catch (e) { set({ error: text(e) }); } },
    openProject: async (project, want) => {
      const mine = ++turn;
      set({ ...CLEAN, project, sources: [], runs: [], source: null, kept: null, loading: !!project });
      if (!project) return;
      await guarded(mine, async () => {
        const [s] = await Promise.all([strengthApi.sources(project), refreshRuns(project, mine)]);
        if (turn !== mine) return;
        set({ sources: s.sources, canEdit: s.can_edit });
        const src = want?.source && s.sources.some((x) => x.kind === want.source!.kind && x.id === want.source!.id) ? want.source : null;
        if (want?.run && get().runs.some((r) => r.id === want.run)) await get().openRun(want.run);
        else if (src) await get().openSource(src);
      });
    },
    openSource: async (s, bodies) => {
      const mine = ++turn, project = get().project, known = get().source, list = get().fileBodies;
      const same = known?.kind === s.kind && known.id === s.id;
      set({ ...CLEAN, source: { kind: s.kind, id: s.id }, fileBodies: same ? list : null, reading: true });
      await guarded(mine, async () => {
        const r = await strengthApi.read(project, s, bodies);
        if (turn !== mine || !await geometryOf(project, r.key, mine)) return;
        const g = get().geometry!;
        set({ draft: emptyDraft(g), ...(bodies ? {} : { fileBodies: g.bodies.map((b) => ({ id: b.id, name: b.name })) }) });
      });
    },
    openRun: async (id) => {
      const mine = ++turn, { project, source, geometryKey, geometry, meshes, fileBodies, draft, rebased, kept } = get();
      const written = draft && (draft.supports.length || draft.loads.length || draft.masses.length || draft.joints.length);
      set({ ...CLEAN, loading: true, kept: written ? { source, geometryKey, geometry, meshes, fileBodies, draft, rebased } : kept });
      await guarded(mine, async () => {
        const run = await strengthApi.run(project, id);
        if (turn !== mine) return;
        set({ run, source: { kind: run.source.kind, id: run.source.id } });
        const done = run.status === 'done' ? results(project, run, mine) : Promise.resolve();
        await Promise.all([geometryOf(project, run.geometry, mine), done]);
        if (turn === mine && isBusy(run.status)) { set({ loading: false }); await follow(project, id, mine); }
      });
    },
    newRun: () => {
      const { source, geometry, kept } = get();
      if (kept) { turn += 1; set({ ...CLEAN, ...kept, kept: null }); }
      else if (geometry) { turn += 1; set({ run: null, fields: null, rebased: null, error: null, loading: false, draft: emptyDraft(geometry) }); }
      else if (source) void get().openSource(source);
    },
    copyRun: async () => {
      const { run, geometry, project } = get();
      if (!run) return;
      const mine = ++turn, name = run.name;
      if (!run.current) {
        if (geometry) set({ run: null, fields: null, error: null, loading: false, rebased: null, draft: fromRun(name, run.setup, geometry, null).draft });
        return;
      }
      set({ ...CLEAN, source: { kind: run.current.kind, id: run.current.id }, reading: true });
      await guarded(mine, async () => {
        const r = await strengthApi.read(project, run.current!);
        if (turn !== mine || !await geometryOf(project, r.key, mine)) return;
        const m = await strengthApi.match(project, run.id, r.key);
        if (turn !== mine) return;
        const { draft, changed, lost } = fromRun(name, run.setup, get().geometry!, m);
        set({ draft, rebased: { changed, lost } });
      });
    },
    addFile: async (f) => {
      const project = get().project;
      set({ upload: 0, error: null });
      try {
        const s = await strengthApi.upload(project, f, (x) => set({ upload: x }));
        if (get().project !== project) return;
        set({ sources: [s, ...get().sources] });
        void get().openSource(s);
      } catch (e) { set({ error: text(e) }); } finally { set({ upload: null }); }
    },
    start: async (setup, name) => {
      const { project, geometryKey } = get();
      if (!geometryKey) return;
      const mine = ++turn;
      set({ starting: true, error: null });
      await guarded(mine, async () => {
        const r = await strengthApi.start(project, geometryKey, setup, name);
        if (turn !== mine) return;
        const run = await strengthApi.run(project, r.id);
        if (turn !== mine) return;
        set({ run, fields: null, starting: false, rebased: null });
        await refreshRuns(project, mine);
        if (run.status === 'done') await results(project, run, mine); else await follow(project, r.id, mine);
      });
    },
    stop: async () => {
      const { run, project } = get();
      if (run) try { await strengthApi.stop(project, run.id); } catch (e) { set({ error: text(e) }); }
    },
    applyExcitation: async (e) => {
      const { project, run } = get();
      if (!run) return;
      set({ applying: true, error: null });
      try {
        await strengthApi.change(project, run.id, { excitation: e });
        const fresh = await strengthApi.run(project, run.id);
        if (get().run?.id === run.id) set({ run: fresh });
      } catch (err) { set({ error: text(err) }); } finally { set({ applying: false }); }
    },
    setDraft: (draft) => set({ draft }),
    clearError: () => set({ error: null }),
  };
});

export const rememberedOf = (s: Pick<State, 'project' | 'source' | 'run'>): RememberedView => ({ project: s.project, source: s.source, run: s.run?.id ?? null });
