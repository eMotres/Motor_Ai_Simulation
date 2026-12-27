// The answers of /api/structural (src/motor_ai_sim/routes/structural.py) and the set-up it takes (structural/setup.py).
export type Vec = [number, number, number];

export interface Source { kind: 'model3d' | 'document' | 'upload' | 'motor'; id: string; name: string; revision: string; sha256: string; size: number | null; at: string | null; newest?: boolean }

export interface HoleEnd { centre: Vec; normal: Vec; plane: number | null }
export interface Face {
  id: number; body: number; type: 'plane' | 'cylinder' | 'cone' | 'sphere' | 'torus' | 'other'; area: number; centre: Vec; box: number[];
  normal?: Vec; axis?: Vec; point?: Vec; radius?: number; hole?: boolean; ends?: HoleEnd[];
}
export interface Body { id: number; name: string; volume: number; area: number; faces: [number, number]; centre: Vec; box: number[] }
export interface Geometry { bodies: Body[]; faces: Face[]; bodies_in_file: number; box: number[]; diagonal: number; wall: number; size: number; source: Source }
export type Status = 'queued' | 'running' | 'done' | 'failed' | 'stopped' | 'interrupted' | 'stopping';
export interface Reading { key: string; status: Status; geometry?: Geometry; error?: string | null; list?: Array<{ id: number; name: string; volume?: number }> | null }

export interface Material { name: string; E: number; nu: number; rho: number; yield_mpa: number | null; alpha: number | null }
export type SupportKind = 'fixed' | 'bolts' | 'roller' | 'slide';
export interface Support { kind: SupportKind; name: string; faces: number[]; k?: Vec; k_soft?: Vec; free?: Vec; hold?: 'seat' | 'wall' | 'both'; end?: 0 | 1 | 'both'; seat_d?: number }
export type LoadKind = 'force' | 'torque' | 'pressure' | 'g' | 'temperature';
export interface Load { kind: LoadKind; name: string; case: string; faces?: number[]; vector?: Vec; mpa?: number; dT?: number; bodies?: number[] }
export interface Mass { name: string; faces: number[]; kg: number; centre: Vec; inertia: Vec; link: 'rigid' | 'spread' }
export interface Joint { name: string; a: number; b: number; k: Vec }
/** What shakes the assembly: vibrations per revolution (half orders too), the speed range, the speeds it works at, the margin round every crossing (structural/orders.py). */
export interface Excitation { name: string; orders: number[]; off: number[]; rpm_min: number; rpm_max: number; working: number[]; margin_pct: number }
export interface Setup { excitation?: Excitation; bodies: Array<{ material: Material | null }>; supports: Support[]; joints: Joint[]; loads: Load[]; masses: Mass[]; modes: number; mesh: { size: number }; power_w: number | null; cases?: string[] }

export interface Resultant { force: Vec; moment: Vec; point: Vec }
/** What the common face of two bonded bodies carries across it; `opens` = a real contact without glue or bolts would open there. */
export interface Pull { a: number; b: number; area: number; pull_n: number; press_n: number; pull_mpa: number; pull_area: number; opens: boolean }
export interface CaseResult {
  case: string; u: number; u_at: Vec; stress: number | null; nodal: number; peak: number; safety: number | null; safety_body: number | null;
  bodies: Array<{ body: number; stress: number | null; nodal: number; peak: number; safety: number | null }>;
  reactions: Array<Resultant & { support: string; holes?: Resultant[] }>; joints: Array<Resultant & { joint: string }>; balance: number;
  edge?: boolean; at?: Vec | null; pulls?: Pull[];
}
export interface Mode { hz: number; share: number[]; error?: number; change?: number | null; mark?: boolean }
/** One mode against one order of the orders that are on: where they meet (rpm) with the soft and the stiff support. */
export interface OrderPair { mode: number; order: number; stiff_rpm: number | null; soft_rpm: number | null }
export interface Crossing { mode: number; order: number; rpm: number; distance_pct: number; support: 'stiff' | 'soft'; between: boolean }
/** blocked = within the margin of a crossing; support = between the soft and the stiff crossing (depends on the real support); close = outside both but within `close_pct` of a crossing; unknown = no crossing found, but not enough computed to say there is none; clear = none. */
export type SpeedState = 'blocked' | 'support' | 'close' | 'unknown' | 'clear';
export interface WorkingSpeed { rpm: number; state: SpeedState; nearest: Crossing | null; made_by: Array<{ mode: number; order: number }> }
export interface Band { state: Exclude<SpeedState, 'clear'>; from: number; to: number }
/** The least margin of a mode on one support, % of the crossing; `mesh_pct` = the difference between the two meshes, null = not compared. */
export interface ModeMargin { mode: number; support: 'stiff' | 'soft'; margin_pct: number; mesh_pct: number | null }
/** What "clear" still lacks. */
export type MissingEvidence = { what: 'no_modes' | 'support' | 'mesh' | 'same_mesh' } | { what: 'apart'; mesh_pct: number } | { what: 'modes'; known_hz: number; needed_hz: number; limit: boolean };
export interface OrderRow { order: number; blocked: Array<{ mode: number; from: number; to: number }>; support: Array<{ mode: number; from: number; to: number }>; close: Array<{ mode: number; from: number; to: number }> }
export interface OrdersTable {
  two_supports: boolean; margin_pct: number; close_pct: number; margins: ModeMargin[]; rpm_min: number; rpm_max: number; orders: number[]; off: number[]; modes: number; known_to_hz: number; needed_hz: number | null; enough: boolean;
  /** no speed above this is clear; 0 = none at all */
  verified_rpm: number; missing: MissingEvidence[]; not_entered: number[];
  /** `rpm` = the first and last whole speed of a clear range that no band holds; null when there is none. */
  pairs: OrderPair[]; bands: Band[]; clear: Array<{ from: number; to: number; rpm: [number, number] | null }>; by_order: OrderRow[]; working: WorkingSpeed[];
}
export interface MeshNote { nodes: number; elements: number; size: number; overlap_mm3?: number }
export interface MeshRow { what: 'hz' | 'u' | 'stress' | 'peak'; coarse: number; fine: number; change: number; mark: boolean; case?: string; edge?: boolean }
/** `schema` structural-result-1 = computed before the stress beside rollers and in small radii was repaired (26 December 2026). */
export interface Result {
  schema?: string; same_mesh?: boolean; bonded?: Array<[number, number]>; apart?: number[][]; no_yield?: number[];
  fine: { cases: CaseResult[]; modes: Mode[]; nodes: number; elements: number; unknowns: number; clear_mm: number; hot_mm3: number };
  coarse: { cases: CaseResult[]; modes: Mode[]; nodes: number; elements: number; unknowns: number };
  two_meshes: MeshRow[]; upper_bound: string[]; mass: { kg: number; centre: Vec; inertia_kgm2: number[][]; bodies_kg: number[] };
  orders?: OrdersTable; soft?: { modes: Mode[]; coarse?: Mode[] };
  balance: number; power_per_mass: number | null; meshes?: { fine?: MeshNote; coarse?: MeshNote }; seconds?: number;
}
export interface Summary { hz: number | null; upper_bound: boolean; safety: number | null; stress: number | null; peak: number | null; u: number | null; kg: number; marks: number; edge?: boolean; rules?: number }
export interface RunRow {
  id: string; name: string; source: Source; geometry: string; created_at: string; finished_at?: string | null; summary: Summary | null; error?: string | null;
  phase?: 'mesh' | 'solve' | 'report' | null; status: Status; position?: number | null; outdated: boolean; why: 'gone' | 'changed' | 'newer' | null; revision: string | null; current?: Pick<Source, 'kind' | 'id' | 'name' | 'revision'> | null;
  archived?: boolean; internal?: boolean; author?: string;
}
export interface Run extends RunRow { setup: Setup; signatures?: Record<string, unknown>; result?: Result; pdf?: boolean }
export interface FaceMatch { state: 'same' | 'changed' | 'lost'; face: number | null; moved_mm?: number; area_change?: number }
export interface Matched { faces: Record<string, FaceMatch>; bodies: Array<number | null> }
