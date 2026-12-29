import type { CadRight, CadVersion, CadViewState } from './projectCad';
import { invalidateCadReads, sharedCadRead } from './sharedCadReads.ts';

const API = ((import.meta.env?.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '');
const enc = encodeURIComponent;

export type CadAssemblyVec3 = [number, number, number];

export interface CadAssemblyPlace {
  position_mm: CadAssemblyVec3;
  rotation_deg: CadAssemblyVec3;
}

export interface CadAssemblyPart {
  project_id: string;
  model_id: string;
  version: number;
  place: CadAssemblyPlace;
  project_title: string;
  title: string;
  newer_version: number | null;
}

export interface CadAssemblyFiles {
  state: CadViewState;
  message: string;
  view_sha256?: string;
  built_at?: string;
}

export interface CadAssemblySceneNode {
  project_id: string;
  model_id: string;
  version: number;
  title: string;
  place: CadAssemblyPlace;
  files: CadAssemblyFiles;
  children: CadAssemblySceneNode[];
  restricted?: boolean;
  complete?: boolean;
}

export interface CadAssembly {
  parts: CadAssemblyPart[];
  scene: CadAssemblySceneNode;
  restricted: boolean;
}

export interface CadAssemblySave extends CadVersion {
  right: CadRight;
}

export class CadAssemblyError extends Error {
  status: number;
  code: string;
  version: number | null;
  constructor(message: string, status: number, code = '', version: number | null = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.version = version;
  }
}

async function call<T>(projectId: string, path: string, method = 'GET', body?: unknown, ticket?: string): Promise<T> {
  const headers = {
    ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    ...(ticket ? { 'X-CAD-Ticket': ticket } : {}),
  };
  const response = await fetch(`${API}/api/projects/${enc(projectId)}/cad/models${path}`, body === undefined
    ? { method, headers }
    : { method, headers, body: JSON.stringify(body) });
  const answer = await response.json().catch(() => null);
  if (response.ok) { if (method !== 'GET') invalidateCadReads(); return answer as T; }
  const detail = answer?.detail;
  throw new CadAssemblyError(
    typeof detail === 'string' ? detail : detail?.message ?? `HTTP ${response.status}`,
    response.status,
    detail?.code ?? '',
    detail?.version ?? null,
  );
}

const tuple = (value: unknown): CadAssemblyVec3 => {
  if (!Array.isArray(value) || value.length !== 3 || !value.every((one) => typeof one === 'number' && Number.isFinite(one))) {
    return [0, 0, 0];
  }
  return [value[0] as number, value[1] as number, value[2] as number];
};

export function normalizeAssemblyPart(part: CadAssemblyPart): CadAssemblyPart {
  return {
    project_id: String(part.project_id),
    model_id: String(part.model_id),
    version: Number.isInteger(part.version) && part.version > 0 ? part.version : 1,
    project_title: String(part.project_title ?? ''),
    title: String(part.title ?? ''),
    newer_version: Number.isInteger(part.newer_version) && (part.newer_version as number) > 0 ? part.newer_version : null,
    place: {
      position_mm: tuple(part.place?.position_mm),
      rotation_deg: tuple(part.place?.rotation_deg),
    },
  };
}

export function assemblyPartsEqual(left: readonly CadAssemblyPart[], right: readonly CadAssemblyPart[]): boolean {
  const pins = (parts: readonly CadAssemblyPart[]) => parts.map((part) => ({
    project_id: part.project_id, model_id: part.model_id, version: part.version, place: part.place,
  }));
  return JSON.stringify(pins(left)) === JSON.stringify(pins(right));
}

export function readyAssemblyNodes(root: CadAssemblySceneNode): CadAssemblySceneNode[] {
  const out: CadAssemblySceneNode[] = [];
  const visit = (node: CadAssemblySceneNode) => {
    if (node.files.state === 'done') out.push(node);
    node.children.forEach(visit);
  };
  visit(root);
  return out;
}

export function assemblyIsIncomplete(root: CadAssemblySceneNode): boolean {
  return readyAssemblyNodes(root).length !== countAssemblyNodes(root);
}

export function assemblyIsRestricted(root: CadAssemblySceneNode): boolean {
  return root.restricted === true || root.children.some(assemblyIsRestricted);
}

function countAssemblyNodes(root: CadAssemblySceneNode): number {
  return 1 + root.children.reduce((total, child) => total + countAssemblyNodes(child), 0);
}

export function assemblyFingerprint(root: CadAssemblySceneNode): string {
  const visit = (node: CadAssemblySceneNode): unknown => ({
    project_id: node.project_id,
    model_id: node.model_id,
    version: node.version,
    place: node.place,
    files: { state: node.files.state, view_sha256: node.files.view_sha256 ?? null },
    restricted: node.restricted === true,
    complete: node.complete === true,
    children: node.children.map(visit),
  });
  return JSON.stringify(visit(root));
}

export const assemblyApi = {
  get: (projectId: string, modelId: string, version: number) =>
    sharedCadRead(`assembly:${projectId}:${modelId}:${version}`, () => call<CadAssembly>(projectId, `/${enc(modelId)}/versions/${version}/assembly`)),
  saveParts: (projectId: string, modelId: string, ticket: string, basedOn: number, parts: readonly CadAssemblyPart[], note: string) =>
    call<CadAssemblySave>(projectId, `/${enc(modelId)}/parts`, 'PUT', {
      ticket,
      based_on: basedOn,
      parts: parts.map(({ project_id, model_id, version, place }) => ({ project_id, model_id, version, place })),
      note,
    }, ticket),
  viewUrl: (projectId: string, modelId: string, version: number) =>
    `${API}/api/projects/${enc(projectId)}/cad/models/${enc(modelId)}/versions/${version}/view.glb`,
};
