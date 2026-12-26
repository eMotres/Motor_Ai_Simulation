import React, { useMemo, useEffect, useState, useRef } from 'react';
import { splitWarnings, useGeometryWarningStore, type GeometryWarning } from '../../stores/geometryWarningStore';

/** the warnings of each geometry key, so a cached mesh brings its own warning back (and a feasible one clears it) */
const warningCache = new Map<string, GeometryWarning[]>();
import { PART_COLORS } from '../../lib/partColors';
import * as THREE from 'three';
import { useMotorStore, useUIStore, useBuildTimingStore } from '../../stores/motorStore';
import { usePartStates } from '../materials/usePartStates';
import { CONSTRUCTION_SAVED } from '../../lib/cadParams';

// ─── Per-part accounting: an EXCLUDED part is INVISIBLE ──────────────────────
// "it should be invisible" — no ghost outline, no selectable body, nothing.
// The backend already drops an excluded part's mesh from /api/geometry/mesh*
// (routes/geometry._drop_excluded_meshes), which alone makes it undrawable.
// This is the second gate, and the one that covers the CLIENT-MODE user whose
// states live in a browser overlay and never reach that route: strip the keys
// out of the geometry map, so every `geometries.<key> && …` guard below is
// false and every `Object.entries(geometries).filter(...)` finds nothing.

/** mesh-data key → the part whose state governs it (null = not governed). */
function partOfMeshKey(key: string): string | null {
  if (key === 'stator_core') return 'stator_core';
  if (key === 'rotor_core')  return 'rotor_core';
  if (key === 'shaft')       return 'shaft';
  if (key === 'sleeve')      return 'sleeve';
  if (key.startsWith('magnet_')) return 'magnet';
  if (key.startsWith('coil_'))   return 'slot';
  return null;
}

/** The set of part keys the user has EXCLUDED (empty on a normal machine). */
function useExcludedParts(): Set<string> {
  const { states } = usePartStates();
  return useMemo(() => new Set(
    Object.entries(states || {})
      .filter(([, v]) => v === 'excluded')
      .map(([k]) => k)), [states]);
}

/** Drop every mesh belonging to an excluded part. */
function withoutExcluded<T>(m: Record<string, T> | null,
                            excluded: Set<string>): Record<string, T> | null {
  if (!m || excluded.size === 0) return m;
  const out: Record<string, T> = {};
  for (const [k, v] of Object.entries(m)) {
    const part = partOfMeshKey(k);
    if (part && excluded.has(part)) continue;
    out[k] = v;
  }
  return out;
}

const API_BASE_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

export interface ComponentMeshData {
  vertices: number[] | number[][];
  faces?: number[][];
  /** runs of consecutive vertices ([first, count]) that are the part's own edges (a wound strip) */
  edges?: number[][];
  /** no mesh of its own: the part named here, turned about the shaft */
  same_as?: string;
  rotation_deg?: number;
}

/** what the server drew for the winding (motor_ai_sim.coil_view) and why it is not the real coil, if it is not */
export interface CoilsDrawn { kind: 'wound' | 'envelope' | 'straight'; reason: string | null; links_not_drawn: boolean; key: string }

export type AllMeshData = Record<string, ComponentMeshData>;

interface MaterialProps {
  color: string;
  metalness: number;
  roughness: number;
}

// ─── Shared fetch hook ───────────────────────────────────────────────────────
// All mesh components call this — only ONE network request is made per geometry
// change (subsequent calls within the same render cycle reuse the in-flight promise).
// Exported so a tree can read coil/magnet counts without extra fetches.

const meshCache = new Map<string, AllMeshData>();
let inflightRequest: Promise<AllMeshData> | null = null;
let inflightGeometryKey = '';

export function useMotorMesh() {
  const { geometry, connectedToApi, setGeometryUpdating } = useMotorStore();
  const { setMesh3dTime } = useBuildTimingStore();
  const [data, setData] = useState<AllMeshData | null>(null);

  const geometryKey = JSON.stringify(geometry);

  useEffect(() => {
    if (!connectedToApi) {
      setData(null);
      return;
    }

    const cached = meshCache.get(geometryKey);
    if (cached) {
      setData(cached);
      setGeometryUpdating(false);
      return;
    }

    if (!inflightRequest || inflightGeometryKey !== geometryKey) {
      inflightGeometryKey = geometryKey;
      const t0 = performance.now();
      inflightRequest = fetch(`${API_BASE_URL}/api/geometry/mesh`)
        .then(res => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          return res.json() as Promise<AllMeshData>;
        })
        .then(result => {
          setMesh3dTime(parseFloat(((performance.now() - t0) / 1000).toFixed(2)));
          meshCache.set(geometryKey, result);
          if (meshCache.size > 3) {
            meshCache.delete(meshCache.keys().next().value!);
          }
          return result;
        })
        .catch(err => {
          console.error('Failed to fetch motor mesh:', err);
          return null as unknown as AllMeshData;
        })
        .finally(() => {
          inflightRequest = null;
        });
    }

    inflightRequest.then(result => {
      if (result) setData(result);
      setGeometryUpdating(false);   // clear the build indicator on settle (success OR failure)
    });
  }, [connectedToApi, geometryKey]);

  return data;
}

// ─── Geometry helpers ────────────────────────────────────────────────────────

/**
 * Build a Three.js BufferGeometry from CadQuery STL vertices+faces.
 * Uses non-indexed (per-triangle) vertices so each face gets its own
 * vertex normals — this eliminates spike artifacts on sharp CAD edges.
 */
export function buildGeometry(data: ComponentMeshData): THREE.BufferGeometry {
  const verts = data.vertices;
  let flatPos: number[];
  if (verts.length > 0 && Array.isArray(verts[0])) {
    flatPos = (verts as number[][]).flat();
  } else {
    flatPos = verts as number[];
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(flatPos, 3));

  if (data.faces && data.faces.length > 0) {
    const idx: number[] = [];
    for (const face of data.faces) idx.push(face[0], face[1], face[2]);
    geo.setIndex(idx);
    // Non-indexed = each triangle owns its vertices → flat CAD normals, no spikes
    const ni = geo.toNonIndexed();
    ni.computeVertexNormals();
    return ni;
  }

  geo.computeVertexNormals();
  return geo;
}

// ─── API mesh components ─────────────────────────────────────────────────────

export const ApiStatorMesh: React.FC<{ materialProps?: MaterialProps; visible?: boolean }> = ({ materialProps, visible = true }) => {
  const { envIntensity } = useUIStore();
  const meshData = useMotorMesh();

  const excluded = useExcludedParts();

  const geo = useMemo(() => {
    if (meshData?.stator_core && !excluded.has('stator_core'))
      return buildGeometry(meshData.stator_core);
    return null;
  }, [meshData, excluded]);

  if (!geo) return null;

  return (
    <mesh geometry={geo} castShadow receiveShadow visible={visible}>
      <meshStandardMaterial
        color={materialProps?.color || PART_COLORS.statorIron}
        metalness={materialProps?.metalness ?? 0.9}
        roughness={materialProps?.roughness ?? 0.3}
        envMapIntensity={envIntensity * 1.5}
      />
    </mesh>
  );
};

export const ApiRotorMesh: React.FC<{ materialProps?: MaterialProps; visible?: boolean }> = ({ materialProps, visible = true }) => {
  const { envIntensity } = useUIStore();
  const meshData = useMotorMesh();

  const excluded = useExcludedParts();

  const geo = useMemo(() => {
    if (meshData?.rotor_core && !excluded.has('rotor_core'))
      return buildGeometry(meshData.rotor_core);
    return null;
  }, [meshData, excluded]);

  if (!geo) return null;

  return (
    <mesh geometry={geo} castShadow receiveShadow visible={visible}>
      <meshStandardMaterial
        color={materialProps?.color || PART_COLORS.rotorIron}
        metalness={materialProps?.metalness ?? 0.9}
        roughness={materialProps?.roughness ?? 0.3}
        envMapIntensity={envIntensity * 1.5}
      />
    </mesh>
  );
};

export const ApiShaftMesh: React.FC<{ visible?: boolean }> = ({ visible = true }) => {
  const { envIntensity } = useUIStore();
  const meshData = useMotorMesh();

  const excluded = useExcludedParts();

  const geo = useMemo(() => {
    if (meshData?.shaft && !excluded.has('shaft'))
      return buildGeometry(meshData.shaft);
    return null;
  }, [meshData, excluded]);

  if (!geo) return null;

  return (
    <mesh geometry={geo} castShadow receiveShadow visible={visible}>
      <meshStandardMaterial
        color={PART_COLORS.shaft} metalness={0.95} roughness={0.25}
        envMapIntensity={envIntensity * 1.5}
      />
    </mesh>
  );
};

export const ApiMagnetsMesh: React.FC<{ visible?: boolean }> = ({ visible = true }) => {
  const { envIntensity } = useUIStore();
  const { magnetVisibility } = useUIStore();
  const meshData = useMotorMesh();

  const excluded = useExcludedParts();

  const magnetEntries = useMemo(() => {
    if (!meshData || excluded.has('magnet')) return null;
    const keys = Object.keys(meshData)
      .filter(k => k.startsWith('magnet_'))
      .sort((a, b) => parseInt(a.split('_')[1]) - parseInt(b.split('_')[1]));
    if (keys.length === 0) return null;
    return keys.map((key, i) => ({
      geometry: buildGeometry(meshData[key]),
      poleIndex: i,
      direction: i % 2 === 0 ? 'outward' : 'inward',
    }));
  }, [meshData, excluded]);

  if (!magnetEntries) return null;

  return (
    <group visible={visible}>
      {magnetEntries.map(({ geometry: geo, poleIndex, direction }) => (
        <mesh key={poleIndex} geometry={geo} castShadow receiveShadow
          visible={magnetVisibility[poleIndex] ?? true}>
          <meshStandardMaterial
            color={direction === 'outward' ? '#ef4444' : '#3b82f6'}
            metalness={0.7} roughness={0.5}
            envMapIntensity={envIntensity * 1.5}
            side={THREE.DoubleSide}
          />
        </mesh>
      ))}
    </group>
  );
};

export const ApiCoilsMesh: React.FC<{ materialProps?: MaterialProps; visible?: boolean }> = ({ materialProps, visible = true }) => {
  const { envIntensity } = useUIStore();
  const { coilVisibility } = useUIStore();
  const meshData = useMotorMesh();

  const phaseColors = [...PART_COLORS.copperPhases];

  const excluded = useExcludedParts();

  const coilEntries = useMemo(() => {
    if (!meshData || excluded.has('slot')) return [];
    const keys = Object.keys(meshData)
      .filter(k => k.startsWith('coil_'))
      .sort((a, b) => parseInt(a.split('_')[1]) - parseInt(b.split('_')[1]));
    return keys.map((key, i) => ({
      geometry: buildGeometry(meshData[key]),
      slotIndex: i,
      phase: i % 3,
    }));
  }, [meshData, excluded]);

  return (
    <group visible={visible}>
      {coilEntries.map(({ geometry: geo, slotIndex, phase }) => (
        <mesh key={`coil-${slotIndex}`} geometry={geo} castShadow receiveShadow
          visible={coilVisibility[slotIndex] ?? true}>
          <meshStandardMaterial
            toneMapped={false}
            color={materialProps?.color || phaseColors[phase]}
            metalness={0}
            roughness={materialProps?.roughness ?? 0.6}
            envMapIntensity={0}
            side={THREE.DoubleSide}
          />
        </mesh>
      ))}
    </group>
  );
};

// ─── Extruded mesh hook (2D + server-side extrusion, no CadQuery) ────────────

const meshExtrudedCache = new Map<string, AllMeshData>();
let inflightRequestExt: Promise<AllMeshData> | null = null;
let inflightGeometryKeyExt = '';

// The leads and the bend radius of the coils belong to the loaded CONFIGURATION, not to the geometry (coil_build.coil_parameters on the server):
// another configuration loaded, or its construction saved, and a kept mesh may show the coils of the one before.
const COIL_EVENTS = ['family-changed', CONSTRUCTION_SAVED];
let coilsEpoch = 0;                     // an answer asked for before the last of these events is shown until the next one comes, but never kept
if (typeof window !== 'undefined') for (const ev of COIL_EVENTS) window.addEventListener(ev, () => { coilsEpoch += 1; meshExtrudedCache.clear(); inflightGeometryKeyExt = ''; });

/** The coils entry of a mesh answer (absent from an answer of an older server, or when the winding is excluded). */
export const coilsDrawn = (data: AllMeshData | null): CoilsDrawn | null => (data?._coils as unknown as CoilsDrawn | undefined) ?? null;

export function useMotorMeshExtruded() {
  const { geometry, connectedToApi, setGeometryUpdating } = useMotorStore();
  const { setMeshExtTime, setMesh2dTime } = useBuildTimingStore();
  const [data, setData] = useState<AllMeshData | null>(null);
  const [coilsAsked, setCoilsAsked] = useState(0);
  const geometryKey = JSON.stringify(geometry);
  useEffect(() => {
    const again = () => setCoilsAsked((n) => n + 1);
    for (const ev of COIL_EVENTS) window.addEventListener(ev, again);
    return () => { for (const ev of COIL_EVENTS) window.removeEventListener(ev, again); };
  }, []);

  useEffect(() => {
    if (!connectedToApi) { setData(null); return; }
    const cached = meshExtrudedCache.get(geometryKey);
    if (cached) { useGeometryWarningStore.getState().setWarnings(warningCache.get(`ext:${geometryKey}`) ?? []); setData(cached); setGeometryUpdating(false); return; }

    if (!inflightRequestExt || inflightGeometryKeyExt !== geometryKey) {
      inflightGeometryKeyExt = geometryKey;
      const epoch = coilsEpoch;
      inflightRequestExt = fetch(`${API_BASE_URL}/api/geometry/mesh_extruded?coils=wound`)
        .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json() as Promise<AllMeshData>; })
        .then(result => {
          // extract timing then strip from mesh data
          const timing = (result as any)._timing;
          if (timing?.extruded_s != null) setMeshExtTime(timing.extruded_s);
          if (timing?.mesh2d_s   != null) setMesh2dTime(timing.mesh2d_s);
          const { _timing: _, ...withWarnings } = result as any;
          const { warnings, rest: meshOnly } = splitWarnings(withWarnings);
          warningCache.set(`ext:${geometryKey}`, warnings);
          useGeometryWarningStore.getState().setWarnings(warnings);     // the machine is drawn; the window says what does not fit
          if (epoch === coilsEpoch) meshExtrudedCache.set(geometryKey, meshOnly as AllMeshData);
          return meshOnly as AllMeshData;
        })
        .catch(err => { console.error('Failed to fetch extruded mesh:', err); return null as unknown as AllMeshData; })
        .finally(() => { inflightRequestExt = null; });
    }
    let live = true;
    inflightRequestExt.then(result => {
      // asked again only because the configuration may have changed, and it is the same machine: the scene (and the camera) stays
      if (result && live) setData((old) => (old && coilsDrawn(old) && coilsDrawn(old)?.key === coilsDrawn(result)?.key ? old : result));
      setGeometryUpdating(false);   // clear on settle (success OR failure)
    });
    return () => { live = false; };
  }, [connectedToApi, geometryKey, coilsAsked]);

  return data;
}

/** 3D extruded motor — same colours as the 3D CadQuery view, rendered solid. */
export const ApiMotorExtruded: React.FC = () => {
  const { componentVisibility, magnetVisibility, coilVisibility, metalness, roughness, envIntensity, selectedPart, setSelectedPart } = useUIStore();
  const meshData = useMotorMeshExtruded();
  const excluded = useExcludedParts();

  const geometries = useMemo(() => {
    // Excluded parts are stripped BEFORE any geometry is built, so nothing
    // downstream can render, outline or hit-test them.
    const src = withoutExcluded(meshData, excluded);
    if (!src) return null;
    const out: Record<string, THREE.BufferGeometry> = {};
    for (const [key, data] of Object.entries(src)) {
      if (!(data as any).vertices) continue;
      out[key] = buildGeometry(data);
    }
    return out;
  }, [meshData, excluded]);

  if (!geometries) return null;

  const sel = (part: string) => selectedPart === part;
  const click = (part: string) => (e: any) => { e.stopPropagation(); setSelectedPart(sel(part) ? null : part as any); };
  const emissive = (part: string, color: string) => sel(part) ? color : '#000000';
  const emissiveIntensity = (part: string) => sel(part) ? 0.5 : 0;

  return (
    <group>
      {geometries.shaft && componentVisibility.shaft && (
        <mesh geometry={geometries.shaft} onClick={click('shaft')}>
          <meshStandardMaterial color={PART_COLORS.shaft} metalness={metalness} roughness={roughness} envMapIntensity={envIntensity * 1.5} side={THREE.DoubleSide}
            emissive={emissive('shaft', '#64748b')} emissiveIntensity={emissiveIntensity('shaft')} />
        </mesh>
      )}
      {/* Carbon-fibre retaining sleeve — only in the payload when the machine
          has one (and never when it is EXCLUDED: the server drops the key). */}
      {geometries.sleeve && componentVisibility.sleeve && (
        <mesh geometry={geometries.sleeve} onClick={click('sleeve')}>
          <meshStandardMaterial color={PART_COLORS.sleeve} metalness={0.15} roughness={0.55} envMapIntensity={envIntensity} side={THREE.DoubleSide}
            emissive={emissive('sleeve', '#a78bfa')} emissiveIntensity={emissiveIntensity('sleeve')} />
        </mesh>
      )}
      {geometries.rotor_core && componentVisibility.rotor && (
        <mesh geometry={geometries.rotor_core} onClick={click('rotor')}>
          <meshStandardMaterial color={PART_COLORS.rotorIron} metalness={metalness} roughness={roughness} envMapIntensity={envIntensity * 1.5} side={THREE.DoubleSide}
            emissive={emissive('rotor', '#3b82f6')} emissiveIntensity={emissiveIntensity('rotor')} />
        </mesh>
      )}
      {geometries.stator_core && componentVisibility.stator && (
        <mesh geometry={geometries.stator_core} onClick={click('stator')}>
          <meshStandardMaterial color={PART_COLORS.statorIron} metalness={metalness} roughness={roughness} envMapIntensity={envIntensity * 1.5} side={THREE.DoubleSide}
            emissive={emissive('stator', '#3b82f6')} emissiveIntensity={emissiveIntensity('stator')} />
        </mesh>
      )}
      {componentVisibility.magnets && Object.entries(geometries)
        .filter(([k]) => k.startsWith('magnet_'))
        .sort(([a], [b]) => parseInt(a.split('_')[1]) - parseInt(b.split('_')[1]))
        .map(([key, geo]) => {
          const idx = parseInt(key.split('_')[1]);
          return (
            <mesh key={key} geometry={geo} visible={magnetVisibility[idx] ?? true} onClick={click('magnets')}>
              <meshStandardMaterial toneMapped={false} color={idx % 2 === 0 ? PART_COLORS.magnetN : PART_COLORS.magnetS} metalness={0} roughness={0.85} envMapIntensity={0} side={THREE.DoubleSide}
                emissive={emissive('magnets', '#ef4444')} emissiveIntensity={emissiveIntensity('magnets')} />
            </mesh>
          );
        })
      }
      {componentVisibility.coils && Object.entries(geometries)
        .filter(([k]) => k.startsWith('coil_'))
        .sort(([a], [b]) => parseInt(a.split('_')[1]) - parseInt(b.split('_')[1]))
        .map(([key, geo]) => {
          const idx = parseInt(key.split('_')[1]);
          return (
            <mesh key={key} geometry={geo} visible={coilVisibility[idx] ?? true} onClick={click('coils')}>
              <meshStandardMaterial toneMapped={false} color={PART_COLORS.copper} metalness={0} roughness={0.8} envMapIntensity={0} side={THREE.DoubleSide}
                emissive={emissive('coils', '#f59e0b')} emissiveIntensity={emissiveIntensity('coils')} />
            </mesh>
          );
        })
      }
      {/* Insulation (Nomex/ceramic) — green, between coils and iron */}
      {geometries.slot_insulation && componentVisibility.slot_insulation && (
        <mesh geometry={geometries.slot_insulation} onClick={click('slot_insulation')}>
          <meshStandardMaterial toneMapped={false} color={PART_COLORS.slotLiner} metalness={0} roughness={0.9} envMapIntensity={0}
            side={THREE.DoubleSide}
            emissive={emissive('slot_insulation', '#3fae5a')} emissiveIntensity={emissiveIntensity('slot_insulation')} />
        </mesh>
      )}
      {/* Wire enamel (polyimide) — orange, wraps each conductor */}
      {geometries.wire_insulation && componentVisibility.wire_insulation && (
        <mesh geometry={geometries.wire_insulation} onClick={click('wire_insulation')}>
          <meshStandardMaterial toneMapped={false} color={PART_COLORS.enamel} metalness={0} roughness={0.85} envMapIntensity={0}
            side={THREE.DoubleSide}
            emissive={emissive('wire_insulation', '#d98a3a')} emissiveIntensity={emissiveIntensity('wire_insulation')} />
        </mesh>
      )}
      {/* Sliding-band air rings — translucent so the user can see them as distinct domains */}
      {geometries.in_band && componentVisibility.in_band && (
        <mesh geometry={geometries.in_band} onClick={click('in_band')}>
          <meshStandardMaterial color={PART_COLORS.inBand} transparent opacity={0.12}
            metalness={0} roughness={1} envMapIntensity={envIntensity * 0.5}
            side={THREE.DoubleSide}
            emissive={emissive('in_band', '#22c55e')} emissiveIntensity={emissiveIntensity('in_band')} />
        </mesh>
      )}
      {geometries.out_band && componentVisibility.out_band && (
        <mesh geometry={geometries.out_band} onClick={click('out_band')}>
          <meshStandardMaterial color={PART_COLORS.outBand} transparent opacity={0.12}
            metalness={0} roughness={1} envMapIntensity={envIntensity * 0.5}
            side={THREE.DoubleSide}
            emissive={emissive('out_band', '#a855f7')} emissiveIntensity={emissiveIntensity('out_band')} />
        </mesh>
      )}
    </group>
  );
};

// ─── 2D flat mesh hook + component ───────────────────────────────────────────

const mesh2dCache = new Map<string, AllMeshData>();
let inflightRequest2d: Promise<AllMeshData> | null = null;
let inflightGeometryKey2d = '';

export function useMotorMesh2d() {
  const { geometry, connectedToApi, setGeometryUpdating } = useMotorStore();
  const [data, setData] = useState<AllMeshData | null>(null);
  const geometryKey = JSON.stringify(geometry);

  useEffect(() => {
    if (!connectedToApi) { setData(null); return; }
    const cached = mesh2dCache.get(geometryKey);
    if (cached) { useGeometryWarningStore.getState().setWarnings(warningCache.get(`2d:${geometryKey}`) ?? []); setData(cached); setGeometryUpdating(false); return; }

    if (!inflightRequest2d || inflightGeometryKey2d !== geometryKey) {
      inflightGeometryKey2d = geometryKey;
      inflightRequest2d = fetch(`${API_BASE_URL}/api/geometry/mesh2d`)
        .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json() as Promise<AllMeshData>; })
        .then(result => {
          const { warnings, rest } = splitWarnings(result as unknown as Record<string, unknown>);
          warningCache.set(`2d:${geometryKey}`, warnings);
          useGeometryWarningStore.getState().setWarnings(warnings);
          mesh2dCache.set(geometryKey, rest as unknown as AllMeshData);
          return rest as unknown as AllMeshData;
        })
        .catch(err => { console.error('Failed to fetch 2d mesh:', err); return null as unknown as AllMeshData; })
        .finally(() => { inflightRequest2d = null; });
    }
    inflightRequest2d.then(result => { if (result) setData(result); setGeometryUpdating(false); });
  }, [connectedToApi, geometryKey]);

  return data;
}

// Colors per component type — kept in sync with 3D material defaults above
// (shaft=#505050, stator/rotor fallback=#7f8c8d, magnets/coils identical)
const COLORS_2D: Record<string, string> = {
  shaft: PART_COLORS.shaft,
  rotor_core: PART_COLORS.rotorIron,
  stator_core: PART_COLORS.statorIron,
};
const getMagnetColor2d = (index: number) => index % 2 === 0 ? PART_COLORS.magnetN : PART_COLORS.magnetS;
const getCoilColor2d   = (index: number) => PART_COLORS.copperPhases[index % 3];

export const ApiMotor2dFlat: React.FC = () => {
  const { componentVisibility, magnetVisibility, coilVisibility, selectedPart, setSelectedPart } = useUIStore();
  const meshData = useMotorMesh2d();
  const excluded = useExcludedParts();

  const geometries = useMemo(() => {
    // Same gate as the 3D view: the cross-section must not show a part the
    // machine does not have either.
    const src = withoutExcluded(meshData, excluded);
    if (!src) return null;
    const out: Record<string, THREE.BufferGeometry> = {};
    for (const [key, data] of Object.entries(src)) {
      out[key] = buildGeometry(data);
    }
    return out;
  }, [meshData, excluded]);

  if (!geometries) return null;

  const sel = (part: string) => selectedPart === part;
  const click = (part: string) => (e: any) => { e.stopPropagation(); setSelectedPart(sel(part) ? null : part as any); };
  // 2D flat = engineering drawing: UNLIT exact colors (meshBasicMaterial).
  // The lit standard material washed every color to pastel under the studio
  // environment (ambient+directional+env > 1 clips to white).  Selection is
  // shown by lightening the part's own color instead of an emissive glow.
  const lighten = (hex: string, f = 0.45) => {
    const n = parseInt(hex.slice(1), 16);
    const mix = (c: number) => Math.round(c + (255 - c) * f);
    const r = mix((n >> 16) & 255), g = mix((n >> 8) & 255), b = mix(n & 255);
    return `#${((r << 16) | (g << 8) | b).toString(16).padStart(6, '0')}`;
  };
  const colFor = (part: string, base: string) => (sel(part) ? lighten(base) : base);

  return (
    <group>
      {/* retaining sleeve */}
      {geometries.sleeve && componentVisibility.sleeve && (
        <mesh geometry={geometries.sleeve} onClick={click('sleeve')}>
          <meshBasicMaterial toneMapped={false} color={colFor('sleeve', PART_COLORS.sleeve)} side={THREE.DoubleSide} />
        </mesh>
      )}
      {/* shaft */}
      {geometries.shaft && componentVisibility.shaft && (
        <mesh geometry={geometries.shaft} onClick={click('shaft')}>
          <meshBasicMaterial toneMapped={false} color={colFor('shaft', COLORS_2D.shaft)} side={THREE.DoubleSide} />
        </mesh>
      )}

      {/* rotor_core */}
      {geometries.rotor_core && componentVisibility.rotor && (
        <mesh geometry={geometries.rotor_core} onClick={click('rotor')}>
          <meshBasicMaterial toneMapped={false} color={colFor('rotor', COLORS_2D.rotor_core)} side={THREE.DoubleSide} />
        </mesh>
      )}

      {/* magnets */}
      {componentVisibility.magnets && Object.entries(geometries)
        .filter(([k]) => k.startsWith('magnet_'))
        .sort(([a], [b]) => parseInt(a.split('_')[1]) - parseInt(b.split('_')[1]))
        .map(([key, geo]) => {
          const idx = parseInt(key.split('_')[1]);
          return (
            <mesh key={key} geometry={geo} visible={magnetVisibility[idx] ?? true} onClick={click('magnets')}>
              <meshBasicMaterial toneMapped={false} color={colFor('magnets', getMagnetColor2d(idx))} side={THREE.DoubleSide} />
            </mesh>
          );
        })
      }

      {/* stator_core */}
      {geometries.stator_core && componentVisibility.stator && (
        <mesh geometry={geometries.stator_core} onClick={click('stator')}>
          <meshBasicMaterial toneMapped={false} color={colFor('stator', COLORS_2D.stator_core)} side={THREE.DoubleSide} />
        </mesh>
      )}

      {/* coils */}
      {componentVisibility.coils && Object.entries(geometries)
        .filter(([k]) => k.startsWith('coil_'))
        .sort(([a], [b]) => parseInt(a.split('_')[1]) - parseInt(b.split('_')[1]))
        .map(([key, geo]) => {
          const idx = parseInt(key.split('_')[1]);
          return (
            <mesh key={key} geometry={geo} visible={coilVisibility[idx] ?? true} onClick={click('coils')}>
              <meshBasicMaterial toneMapped={false} color={colFor('coils', getCoilColor2d(idx))} side={THREE.DoubleSide} />
            </mesh>
          );
        })
      }

      {/* insulation (green) + wire enamel (orange) */}
      {geometries.slot_insulation && componentVisibility.slot_insulation && (
        <mesh geometry={geometries.slot_insulation} onClick={click('slot_insulation')}>
          <meshBasicMaterial toneMapped={false} color={colFor('slot_insulation', PART_COLORS.slotLiner)} side={THREE.DoubleSide} />
        </mesh>
      )}
      {geometries.wire_insulation && componentVisibility.wire_insulation && (
        <mesh geometry={geometries.wire_insulation} onClick={click('wire_insulation')}>
          <meshBasicMaterial toneMapped={false} color={colFor('wire_insulation', PART_COLORS.enamel)} side={THREE.DoubleSide} />
        </mesh>
      )}
      {/* Sliding-band: in_band (green) and out_band (purple) — translucent overlays */}
      {geometries.in_band && componentVisibility.in_band && (
        <mesh geometry={geometries.in_band} onClick={click('in_band')}>
          <meshBasicMaterial toneMapped={false} color={colFor('in_band', PART_COLORS.inBand)} transparent opacity={0.12} side={THREE.DoubleSide} />
        </mesh>
      )}
      {geometries.out_band && componentVisibility.out_band && (
        <mesh geometry={geometries.out_band} onClick={click('out_band')}>
          <meshBasicMaterial toneMapped={false} color={colFor('out_band', PART_COLORS.outBand)} transparent opacity={0.12} side={THREE.DoubleSide} />
        </mesh>
      )}
    </group>
  );
};

// ─── Local fallback geometry (used when API is unavailable) ──────────────────

function createLocalStatorGeometry(geometry: any): THREE.BufferGeometry {
  const outerR = geometry.stator_outer_radius || (geometry.stator_diameter ? geometry.stator_diameter / 2 : 100);
  const innerR = geometry.stator_inner_radius || (outerR - (geometry.core_thickness || 3.8) - (geometry.slot_height || 16));
  const numSlots = geometry.num_slots || 36;
  const slotHeight = geometry.slot_height || 16;
  const slotWidth = geometry.slot_width || (geometry.tooth_width ? geometry.tooth_width * 0.6 : 4.5);
  const statorWidth = geometry.motor_length || 30;

  const shape = new THREE.Shape();
  shape.absarc(0, 0, outerR, 0, Math.PI * 2, false);

  const innerHole = new THREE.Path();
  const slotAngle = (2 * Math.PI) / numSlots;
  const halfSlotWidthRad = (slotWidth / innerR) / 2;

  for (let i = 0; i < numSlots; i++) {
    const angle = i * slotAngle;
    const slotEnd = angle + halfSlotWidthRad;
    const nextSlotStart = (i + 1) * slotAngle - halfSlotWidthRad;

    if (i === 0) innerHole.moveTo(Math.cos(slotEnd) * innerR, Math.sin(slotEnd) * innerR);

    innerHole.absarc(0, 0, innerR, slotEnd, nextSlotStart, false);
    const slotR = innerR + slotHeight;
    innerHole.lineTo(Math.cos(nextSlotStart) * slotR, Math.sin(nextSlotStart) * slotR);
    innerHole.lineTo(Math.cos(slotEnd) * slotR, Math.sin(slotEnd) * slotR);
    innerHole.lineTo(Math.cos(slotEnd) * innerR, Math.sin(slotEnd) * innerR);
  }

  shape.holes.push(innerHole);
  const extruded = new THREE.ExtrudeGeometry(shape, { depth: statorWidth, bevelEnabled: false });
  extruded.translate(0, 0, -statorWidth / 2);
  return extruded;
}

function createLocalRotorGeometry(geometry: any): THREE.BufferGeometry {
  const outerR = geometry.rotor_outer_radius || 79.55;
  const innerR = geometry.rotor_inner_radius || 64.55;
  const statorWidth = geometry.motor_length || 30;

  const shape = new THREE.Shape();
  shape.absarc(0, 0, outerR, 0, Math.PI * 2, false);
  const hole = new THREE.Path();
  hole.absarc(0, 0, innerR, 0, Math.PI * 2, true);
  shape.holes.push(hole);

  const extruded = new THREE.ExtrudeGeometry(shape, { depth: statorWidth, bevelEnabled: false });
  extruded.translate(0, 0, -statorWidth / 2);
  return extruded;
}

function createLocalShaftGeometry(geometry: any): THREE.BufferGeometry {
  const outerR = geometry.rotor_inner_radius || 64.55;
  const innerR = outerR - (geometry.shaft_height || 3);
  const statorWidth = geometry.motor_length || 30;

  const shape = new THREE.Shape();
  shape.absarc(0, 0, outerR, 0, Math.PI * 2, false);
  const hole = new THREE.Path();
  hole.absarc(0, 0, innerR, 0, Math.PI * 2, true);
  shape.holes.push(hole);

  const extruded = new THREE.ExtrudeGeometry(shape, { depth: statorWidth, bevelEnabled: false });
  extruded.translate(0, 0, -statorWidth / 2);
  return extruded;
}

function createLocalMagnetsGeometry(geometry: any): { geometry: THREE.BufferGeometry; poleIndex: number; direction: string }[] {
  const rotorOuterR = geometry.rotor_outer_radius || 79.55;
  const rotorInnerR = geometry.rotor_inner_radius || 64.55;
  const rotorHouseH = geometry.rotor_house_height || 1.2;
  const numPoles = geometry.num_poles || 42;
  const statorWidth = geometry.motor_length || 30;
  const magFillDown = geometry.magnet_fill_down || 0.9;

  const poleAngle = (2 * Math.PI) / numPoles;
  const magnetInnerR = rotorInnerR + rotorHouseH;
  const magnetOuterR = rotorOuterR - 0.5;
  const halfAngle = (poleAngle * magFillDown) / 2;

  return Array.from({ length: numPoles }, (_, i) => {
    const center = i * poleAngle;
    const shape = new THREE.Shape();
    shape.absarc(0, 0, magnetOuterR, center - halfAngle, center + halfAngle, false);
    shape.absarc(0, 0, magnetInnerR, center + halfAngle, center - halfAngle, true);
    shape.closePath();

    const extruded = new THREE.ExtrudeGeometry(shape, { depth: statorWidth, bevelEnabled: false });
    extruded.translate(0, 0, -statorWidth / 2);

    return { geometry: extruded, poleIndex: i, direction: i % 2 === 0 ? 'outward' : 'inward' };
  });
}

export default ApiStatorMesh;
