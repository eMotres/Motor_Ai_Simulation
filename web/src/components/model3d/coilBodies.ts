// The coils of the mesh answer (/api/geometry/mesh_extruded?coils=wound, motor_ai_sim.coil_view) as parts of the viewer.  The server sends ONE
// coil body and an angle for every other coil; each coil stays a part of its own (its row, its eye, its highlight) over the same vertices.
import type { AllMeshData, ComponentMeshData } from '../viewer3d/ApiMotorMesh';

/** what the server drew for the winding and why it is not the real coil, if it is not; `key` is the same for the same picture */
export interface CoilsDrawn { kind: 'wound' | 'envelope' | 'straight'; reason: string | null; links_not_drawn: boolean; key: string }
/** The coils entry of a mesh answer (absent from an answer of an older server, or when the winding is excluded). */
export const coilsDrawn = (data: AllMeshData | null): CoilsDrawn | null => (data?._coils as unknown as CoilsDrawn | undefined) ?? null;

export interface BodyData extends ComponentMeshData { creaseDeg?: number; instances?: Array<{ rotationZ: number }>; explodeMm?: number }

/** bends are smooth, the edges of a strip (90 deg) stay sharp */
const COIL_CREASE_DEG = 40;

const points = (m: ComponentMeshData | undefined): number[][] => (Array.isArray(m?.vertices?.[0]) ? m!.vertices as number[][] : []);

/** Every part of the answer with a mesh of its own: a coil that is only `same_as` gets the body it names and its angle. */
export function coilBodies(data: AllMeshData): Record<string, BodyData> {
  const drawn = coilsDrawn(data);
  const out: Record<string, BodyData> = {};
  // exploded, a whole coil stands clear of the core it was wound on, not half in its yoke (coil_0 is on the tooth at +Y: its inner side is its smallest y)
  const outer = points(data.stator_core).reduce((r, p) => Math.max(r, Math.hypot(p[0], p[1])), 0);
  const inner = points(data.coil_0).reduce((y, p) => Math.min(y, p[1]), Infinity);
  const explodeMm = outer > inner ? 1.05 * outer - inner : undefined;
  for (const [key, mesh] of Object.entries(data)) {
    if (key.startsWith('_')) continue;
    const body = mesh.same_as ? data[mesh.same_as] : mesh;
    if (!body?.vertices) continue;
    out[key] = !key.startsWith('coil_') || !drawn || drawn.kind === 'straight' ? body
      : { ...body, creaseDeg: COIL_CREASE_DEG, explodeMm, instances: [{ rotationZ: (mesh.rotation_deg ?? 0) * Math.PI / 180 }] };
  }
  return out;
}

/** What the tooltip of the Windings row says when the picture is not the whole coil; undefined for the real coil. */
export function coilsHint(data: AllMeshData | null, t: (key: string, values?: Record<string, string>) => string): string | undefined {
  const drawn = coilsDrawn(data);
  if (!drawn) return undefined;
  if (drawn.kind === 'wound') return drawn.links_not_drawn ? t('coilLinks') : undefined;
  return t(drawn.kind === 'envelope' ? 'coilEnvelope' : 'coilStraight', { reason: t(`coilWhy.${drawn.reason ?? 'not_buildable'}`) });
}
