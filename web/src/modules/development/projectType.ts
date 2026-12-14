// The project type (coordinator 2026-11-23; owner 2026-12-13): Motor (every earlier project; the key is absent), Controller, Propeller or
// Other (a rig, fixture, tool ...); every type but the motor is internal for now.  Staff choose it in the New project dialog; afterwards only an
// admin changes it, because it swaps the whole specification form.
const API = (import.meta.env?.VITE_API_URL ?? 'http://localhost:8001') as string;

export type ProjectType = 'motor' | 'controller' | 'propeller' | 'other';
export const PROJECT_TYPES: readonly ProjectType[] = ['motor', 'controller', 'propeller', 'other'];

/** The type of a project summary: the stored type when the server sends a known one, else `motor`. */
export function projectTypeOf(project: object | null | undefined): ProjectType {
  const value = (project as { project_type?: unknown } | null | undefined)?.project_type;
  return typeof value === 'string' && (PROJECT_TYPES as readonly string[]).includes(value) ? value as ProjectType : 'motor';
}

/** What the create dialog adds to its payload: nothing for a motor project (the request stays as before). */
export function projectTypePayload(staff: boolean, type: ProjectType): { project_type?: Exclude<ProjectType, 'motor'> } {
  return staff && type !== 'motor' ? { project_type: type } : {};
}

/** The type filter of the project list: every type, or one of them. */
export type TypeFilter = 'all' | ProjectType;
export const TYPE_FILTERS: readonly TypeFilter[] = ['all', ...PROJECT_TYPES];

/** The projects the type filter shows (all of them for `all`). */
export function filterByType<P extends object>(projects: readonly P[], filter: TypeFilter): P[] {
  return filter === 'all' ? [...projects] : projects.filter((p) => projectTypeOf(p) === filter);
}

/** PATCH the type of a project (admins only; the server refuses everybody else with 403). */
export async function setProjectType<T>(projectId: string, type: ProjectType): Promise<T> {
  const r = await fetch(`${API}/api/projects/${encodeURIComponent(projectId)}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ project_type: type }),
  });
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new Error(typeof detail === 'string' ? detail : `HTTP ${r.status}`);
  }
  return data as T;
}

/** The project list in groups, Motors, Controllers, Propellers, Other (owner 2026-11-23, 2026-12-13), each keeping the order it was
 *  given in; an empty group is left out. */
export function groupByType<P extends object>(projects: readonly P[]): { type: ProjectType; projects: P[] }[] {
  return PROJECT_TYPES.map((type) => ({ type, projects: projects.filter((p) => projectTypeOf(p) === type) })).filter((g) => g.projects.length > 0);
}
