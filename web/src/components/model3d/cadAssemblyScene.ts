import { Box3, Group, Mesh, type Material, type Object3D } from 'three';
import { makeGltfLoader } from '../../modules/viewer3d';
import type { ObjectSceneAdapter } from '../../modules/viewer3d';
import { assemblyApi, readyAssemblyNodes, type CadAssemblyFiles, type CadAssemblySceneNode } from '../../modules/development/projectCadAssembly';
import type { PartGroup } from '../../modules/viewer3d';

const RAD = Math.PI / 180;
const ASSEMBLY_COLOUR = '#64748b';

// GLBs from the CAD view route already use the viewer contract: right-handed millimetres, Z up.
// Keep the values in that coordinate system; converting metres or changing the up axis here would double-transform the model.
export function intrinsicXYZ(rotation_deg: readonly [number, number, number]): [number, number, number] {
  return [rotation_deg[0] * RAD, rotation_deg[1] * RAD, rotation_deg[2] * RAD];
}

export function applyAssemblyPlace(group: Group, place: CadAssemblySceneNode['place']): void {
  group.position.set(...place.position_mm);
  group.rotation.order = 'XYZ';
  group.rotation.set(...intrinsicXYZ(place.rotation_deg));
}

function disposeObject(root: Object3D): void {
  root.traverse((object) => {
    const mesh = object as Mesh;
    if (!mesh.isMesh) return;
    mesh.geometry.dispose();
    for (const material of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) (material as Material).dispose();
  });
}

function cloneOwned(source: Object3D): Object3D {
  const clone = source.clone(true);
  clone.traverse((object) => {
    const mesh = object as Mesh;
    if (!mesh.isMesh) return;
    mesh.geometry = mesh.geometry.clone();
    mesh.material = Array.isArray(mesh.material) ? mesh.material.map((material) => material.clone()) : mesh.material.clone();
  });
  return clone;
}

interface ParsedSource { root: Object3D }

export class AssemblySceneAccessError extends Error {
  readonly status: number;
  constructor(status: number) { super(`GLB HTTP ${status}`); this.status = status; }
}

export interface AssemblySceneBuild {
  scene: ObjectSceneAdapter | null;
  errors: string[];
}

function filesKey(files: CadAssemblyFiles): string {
  return `${files.state}:${files.view_sha256 ?? ''}`;
}

function nodeKey(node: CadAssemblySceneNode): string {
  return `${node.project_id}\u0000${node.model_id}\u0000${node.version}\u0000${filesKey(node.files)}`;
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

export class AssemblySceneLoader {
  private readonly cache = new Map<string, ParsedSource>();

  async build(rootNode: CadAssemblySceneNode, signal?: AbortSignal): Promise<AssemblySceneBuild> {
    const ready = readyAssemblyNodes(rootNode);
    const needed = new Set(ready.map(nodeKey));
    for (const [key, source] of this.cache) {
      if (!needed.has(key)) {
        disposeObject(source.root);
        this.cache.delete(key);
      }
    }
    const errors: string[] = [];
    const assembly = new Group();
    assembly.name = 'Assembly';
    const groups: PartGroup[] = [];

    const visit = async (node: CadAssemblySceneNode, path: string, parent: Group): Promise<boolean> => {
      signal?.throwIfAborted();
      const group = new Group();
      group.name = `assembly:${path}`;
      applyAssemblyPlace(group, node.place);
      parent.add(group);
      let hasGeometry = false;
      if (node.files.state === 'done' && node.files.empty !== true) {
        try {
          const source = await this.source(node, signal);
          group.add(cloneOwned(source));
          hasGeometry = true;
        } catch (error) {
          if (isAbort(error) || error instanceof AssemblySceneAccessError) throw error;
          errors.push('A stored model could not be loaded.');
        }
      }
      for (let index = 0; index < node.children.length; index += 1) {
        if (await visit(node.children[index], `${path}.${index}`, group)) hasGeometry = true;
      }
      if (!hasGeometry) { parent.remove(group); return false; }
      return true;
    };

    try {
      if (await visit(rootNode, '0', assembly)) {
        const bounds = new Box3().setFromObject(assembly);
        const rootGroup = assembly.children[0];
        if (rootGroup) {
          groups.push({ name: rootGroup.name, family: 'assembly', explode: 0, children: [rootGroup.name], colour: ASSEMBLY_COLOUR });
        }
        return {
          scene: { root: assembly, groups, box: { min: [bounds.min.x, bounds.min.y, bounds.min.z], max: [bounds.max.x, bounds.max.y, bounds.max.z] } },
          errors,
        };
      }
    } catch (error) {
      disposeObject(assembly);
      throw error;
    }
    disposeObject(assembly);
    return { scene: null, errors };
  }

  dispose(): void {
    for (const source of this.cache.values()) disposeObject(source.root);
    this.cache.clear();
  }

  private async source(node: CadAssemblySceneNode, signal?: AbortSignal): Promise<Object3D> {
    const key = nodeKey(node);
    const cached = this.cache.get(key);
    if (cached) return cached.root;
    const response = await fetch(assemblyApi.viewUrl(node.project_id, node.model_id, node.version), { signal });
    if (!response.ok) {
      if ([401, 403, 404].includes(response.status)) throw new AssemblySceneAccessError(response.status);
      throw new Error(`GLB HTTP ${response.status}`);
    }
    const buffer = await response.arrayBuffer();
    signal?.throwIfAborted();
    const parsed = await makeGltfLoader().parseAsync(buffer, '');
    try { signal?.throwIfAborted(); } catch (error) { disposeObject(parsed.scene); throw error; }
    this.cache.set(key, { root: parsed.scene });
    return parsed.scene;
  }
}

export function disposeAssemblyScene(scene: ObjectSceneAdapter | null): void {
  if (scene) disposeObject(scene.root);
}
