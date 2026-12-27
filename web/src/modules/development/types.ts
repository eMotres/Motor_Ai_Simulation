import type { MotorCheck, ProjectRequirements } from './requirementCheck';
export type ProjectStatus = 'spec' | 'design' | 'simulation' | 'quote' | 'prototype' | 'production' | 'closed';
export interface ProjectMember { email: string; role: 'customer' | 'engineer' | 'owner'; pending?: boolean; /** the project owner switched the prices on for this member (owners always see them) */ sees_prices?: boolean }
export interface Completeness { filled?: number; required?: number; filled_required?: number; total_required?: number; answered?: number; unknown?: number; missing?: number; invalid?: number; /** the minimum needed to simulate the machine is given (server rule); Submit stays off while false */ simulation_ready?: boolean; simulation_missing?: Array<{ field: string; field_id: string; section: string; label: string; message: string }>; sections?: Record<string, { filled: number; required: number; total?: number; complete?: boolean }> }
export interface ProjectSummary {
  id: string; title: string; customer_org: string; status: ProjectStatus; owner_engineer?: string;
  members: ProjectMember[]; /** owner / admin only: members and pending invites with their price switch */ member_switches?: ProjectMember[]; /** server capability: staff or a project owner may change who sees the prices */ can_manage_prices?: boolean; /** server capability: MOTRES staff may post an internal (staff-only) message */ can_post_internal?: boolean; linked_motors: Array<{ die: string; config: string }>;
  grant_removal_candidates?: Array<{ email: string; die: string; config: string; reason: string }>;
  can_edit?: boolean; can_edit_spec?: boolean; completeness?: Completeness; notes?: string;
  /** newest submitted specification version (derived by the server; `at` is an ISO UTC stamp); null = none submitted */
  spec_submitted?: { version: number; at: string | null } | null;
  /** the cut-over freeze: the conversation moved to ChatBot; present only while frozen (`url` empty = no link to show) */
  thread_moved?: { url: string };
  /** project-thread messages the caller has not read (list and detail answers) */
  unread_messages?: number;
  /** cache key of the cover image (GET /api/projects/{id}/cover); null = the project has none */
  cover_version?: string | null;
  /** an admin shared the project's quote and the caller may read it (GET /api/projects/{id}/quote); never its numbers */
  quote_shared?: boolean;
  /** the project has a timeline and the caller may read it (GET /api/projects/{id}/timeline) */
  timeline_ready?: boolean;
  /** the project this one is a part of; absent = a main project, or the caller may not open the parent */
  parent_project?: string;
  created_at?: string; updated_at?: string;
}
export type Localized = string | { en?: string; 'zh-CN'?: string };
export interface SchemaColumn { id: string; label: Localized; type?: string; unit?: string }
export interface SchemaItems { type?: string; properties?: SchemaProperty[] }
/** UI-only menu entries of a free text / number value (the backend ignores them): the EN value is stored. */
export type SchemaSuggestion = number | string | { value: string | number; label?: Localized };
export interface SchemaProperty { id: string; suggestions?: SchemaSuggestion[]; label: Localized; short_label?: Localized; help?: Localized; type?: string; unit?: string; allow_range?: boolean; required?: boolean; required_flag?: string; /** required when the answer's cooling medium is this one (coolant inlet / water temperature) */ required_when_cooling_medium?: string; /** required while another property of the answer holds the choice (power supply: DC source voltage) */ required_if_value?: { property: string; equals: unknown }; /** a required property that is not required while another property holds the choice (battery nominal voltage of a DC source) */ required_unless_value?: { property: string; equals: unknown }; min?: number; max?: number; /** shown and counted only while the answer's `od_mode` is this one (4_1: preferred diameter, accepted sizes) */ only_when_od_mode?: string; read_only?: boolean; /** kept in the data, not asked on the page */ ui_hidden?: boolean; /** pre-filled editable default (counted as filled) */ default?: unknown; properties?: SchemaProperty[]; items?: SchemaItems; options?: Array<string | { value: string; label?: Localized }> }
export interface SchemaField { id: string; suggestions?: SchemaSuggestion[]; label: Localized; short_label?: Localized; type?: string; unit?: string; required?: boolean; required_flag?: string; required_mark?: string; min_filled_properties?: number; /** each group needs at least one filled property (e.g. torque OR power) */ required_any?: string[][]; /** asked and required only for these cooling media (or while none is chosen) */ applies_when_cooling_medium?: string[]; /** asked only while one of these media is chosen (not while none is) */ only_when_cooling_medium?: string[]; multiline?: boolean; allow_not_known_yet?: boolean; handled_by?: string; storage_namespace?: 'fields' | 'production'; presentation_group?: string; source_section_id?: string; help?: Localized; options?: Array<string | { value: string; label?: Localized }>; choices?: Array<string | { value: string; label?: Localized }>; columns?: SchemaColumn[]; properties?: SchemaProperty[]; items?: SchemaItems; min?: number; max?: number; allow_range?: boolean; ui_hidden?: boolean; /** [lower, upper] property ids of a structured answer: the lower bound must not exceed the upper (battery, generator output, ambient window) */ ordered_pairs?: Array<[string, string]>; /** the pairs are not judged while another property of the answer holds one of these */ ordered_pairs_unless_value?: { property: string; equals?: unknown; equals_any?: unknown[] } }
export interface SchemaSection { id: string; title: Localized; fields?: SchemaField[]; kind?: string; mission_profile?: boolean; production?: boolean }
export interface DevelopmentSchema { schema_version?: number; sections: SchemaSection[] }
export interface SpecVersion { version: number; author_display_name?: string; created_at?: string }
export interface SpecState { draft: Record<string, unknown>; revision: number; schema_version?: number; schema?: DevelopmentSchema; completeness: Completeness; versions?: SpecVersion[]; version?: number;
  /** the project's name after this save (a project we name follows its specification) */
  project_title?: string;
  /** answers the last save set aside (one bad value never blocks the others): the field and the server's reason */
  rejected?: Array<{ field: string; path?: string; message: string }>;
  /** the newest submitted version, its date, and whether the working draft still equals it (null = never submitted) */
  submitted?: { version: number; submitted_at?: string | null; unchanged: boolean } | null }
export interface SpecSnapshot { version: number; schema_version?: number; schema?: DevelopmentSchema; author_display_name?: string; created_at?: string; spec?: Record<string, unknown>; draft?: Record<string, unknown> }
export interface ProjectThreadMessage { id?: string; author_display_name?: string; created_at: string; text: string; field_ref?: string; row_id?: string; version?: number; revision?: number; resolved?: boolean; resolved_at?: string; resolved_by?: string; /** not read by the caller yet (server flag) */ unread?: boolean; /** only who sees the prices gets this message */ price_restricted?: boolean; /** an internal message: MOTRES staff only (owner 2026-11-24) */ staff_only?: boolean }
export interface ResultProvenance {
  kind: 'estimate' | 'solve' | 'unknown'; source?: string; run_id?: string;
  revision?: string; input_fingerprint?: string; geometry_fingerprint?: string;
  materials_fingerprint?: string; solver_version?: string;
}
export interface MotorResult { duty?: string; has_result?: boolean; can_open_configure?: boolean; can_open_simulation?: boolean; operating_point?: Record<string, unknown>; electromagnetic?: Record<string, unknown>; stored_results?: Record<string, unknown>; comparison?: Record<string, unknown>; provenance?: ResultProvenance; result_provenance?: string; torque_Nm?: number; power_W?: number; efficiency_pct?: number; losses_W?: number; temperatures_C?: Record<string, number> | number; computed_at?: string }
/** `canonical_die` is used for link management; `die` is the caller's ordinary resolver alias for opening. */
/** A staff mark on a linked motor: who set it and when (`report_commit`: the code the reviewer looked at). */
export interface StaffFlag { by?: string; at?: string; report_commit?: string }
export interface ProjectMotor { /** the motor against the specification: MOTRES staff only, absent for everybody else */ requirements?: MotorCheck | null; /** staff checked this variant's report: members may download it */ report_reviewed?: StaffFlag | null; /** THE recommended variant of the project (one at a time, a staff choice) */ recommended?: StaffFlag | null; die: string; canonical_die?: string; config: string; /** when the variant joined the project (ISO); absent on a legacy row: "Latest" ranks it older than any stamped variant */ linked_at?: string | null; status?: 'current' | 'trial'; available?: boolean; can_open_configure?: boolean; /** any stored duty result: Configure opens as a points-only card */ can_open_points?: boolean; configure_duty?: string | null; can_open_simulation?: boolean; simulation_duty?: string | null; duties?: Array<string | { name?: string | null }>; default_duty?: string | null; results?: MotorResult[]; kind?: 'history'; snapshot_id?: string; created_at?: string; author_display_name?: string; note?: string; source?: string }
/** GET /api/projects/{id}/motors; `requirements`: the specification's rows, MOTRES staff only. */
export interface ProjectMotorsAnswer { motors: ProjectMotor[]; requirements?: ProjectRequirements | null }
/** One stored duty point of the points-only Configure card: stored numbers only. */
export interface MotorPoint { duty: string; /** the light panel of the point's final stored result (steps feed): lib/resultsPanel.finalComparison merges it into `comparison` */ panel?: StoredPanel | null; has_result?: boolean; operating_point?: Record<string, unknown>; electromagnetic?: Record<string, unknown>; comparison?: Record<string, unknown>; stored_results?: Record<string, unknown> }
/** One design step (linked motor) of a project with its stored points; `note` is the engineers' short design-step note. */
export interface MotorPointVariant { /** staff marks of the variant (recommended / report reviewed) */ report_reviewed?: StaffFlag | null; recommended?: StaffFlag | null; step: number; die: string; canonical_die: string; config: string; status: 'current' | 'trial'; note: string; points: MotorPoint[] }
export interface MotorPointsAnswer { project_id: string; variants: MotorPointVariant[]; selected: { die: string; config: string } | null }
/** Where a stored block came from (every field is optional: an old row has no solver stamp). */
export interface StoredProvenance { computed_at?: string; recorded_at?: string; code_version?: string; app_version?: string; image?: string; geometry_fingerprint?: string; mesh_size_mm?: number; n_triangles?: number; element_order?: number }
export type FieldKind = 'em' | 'thermal' | 'rotor_stress';
export interface StoredThermal {
  /** the DUTY's temperatures: the converged coupled loop at the duty's own point, else the steady temperature map; `kind` says which */
  duty_temps?: { kind: 'coupled' | 'thermal'; winding_c?: number; magnet_c?: number; magnet_max_c?: number; /** hottest winding element (a run to the limits that settled inside every limit states it) */ winding_max_c?: number; /** the settled state came from a run to the limits that ended inside every limit */ from_limit_run?: boolean; bearing_c?: number; housing_c?: number; converged?: boolean; drive?: string; /** the coupled loop's OWN electromagnetic numbers (its torque / losses at its own temperatures) */ em?: { torque_nm?: number; p_loss_total_w?: number; efficiency_pct?: number }; provenance?: StoredProvenance };
  /** an S1 / limit-search state of the coupled loop: shown on its own line, never as the duty's temperature */
  limit_search?: { kind: string; solve_to?: 'continuous' | 'limits' | string; mode?: string; /** false = the run settled inside every limit (a steady state); true = a part really reached a limit */ reached_limit?: boolean; winding_c?: number; magnet_c?: number; provenance?: StoredProvenance };
  s1?: { ok?: boolean; feasible?: boolean; I_cont_A_rms?: number; limiting_part?: string; limits_c?: Record<string, number>; provenance?: StoredProvenance };
  s2?: { within_limits?: boolean; limiting_part?: string; time_to_limit_s?: number; limits_c?: Record<string, number>; starts?: Record<string, { time_to_limit_s?: number }>; provenance?: StoredProvenance };
  cycle?: Record<string, unknown>;
  /** air speed over the housing the duty's steady map was solved with (m/s), when the map states it */
  cooling_air_speed_mps?: number;
  provenance?: StoredProvenance;
}
export interface StoredRotorStress { case?: string; sf_min?: number; sf_min_part?: string; sf_min_p05?: number; overspeed_factor?: number; max_displacement_um?: number; rotor_od_growth_um?: number; interference_mm?: number; proof_rpm?: number; limit_speed_rpm?: number;
  /** the load case of the record, from its own fields */
  worst_case?: { rpm?: number; torque_nm?: number; loads?: string; case?: string;
    /** the magnetic pull of the case (2026-10-26): `em` (the duty's field) or `uniform` (an estimate), its peak pressure */
    pull_source?: 'em' | 'uniform'; pull_mpa?: number; pull_per_pole_n?: number; pull_label?: string; pull_estimate?: boolean };
  /** the load case the retention verdict was reached under, when it carried a pull */
  load_case?: string;
  /** the speed the solve was asked at (the proof case may run above it) */
  request_rpm?: number;
  filed_under?: string; records?: number;
  /** superseded = made before the contact repair (#422); unknown = no date */
  solver_status?: 'current' | 'superseded' | 'unknown';
  /** differs = another machine print than the newest EM / thermal record of the motor */
  geometry_status?: 'match' | 'differs' | 'unknown';
  stale?: boolean;
  /** the contact did not settle with friction: the factors are of the rotor with frictionless joints */
  without_friction?: boolean;
  /** [speeds solved without friction, of all] of the limit-speed search; absent when none was */
  limit_speed_without_friction?: [number, number];
  retention?: { status?: string; verdict?: string; message?: string }; magnet_retention?: Record<string, unknown>; air_gap?: Record<string, number>; parts?: Record<string, { material?: string; safety_factor?: number; von_mises_max_mpa?: number; strength_mpa?: number }>; provenance?: StoredProvenance }
export interface StoredMechanical { rotor_stress?: StoredRotorStress; modes?: { frequencies_hz?: number[]; provenance?: StoredProvenance }; critical_speeds?: { verdict?: string; rated_rpm?: number; critical_speeds?: Array<{ rpm?: number }>; provenance?: StoredProvenance } }
/** The results panel of a stored point (server: motor_view.build_panel): the electromagnetic summary the Configure tiles read,
 *  with the point's FINAL stored result in it (the coupled loop's numbers and temperatures where one exists), the temperatures
 *  around the winding, and where each half came from. */
export interface StoredPanel {
  summary: Record<string, unknown>;
  cooling?: { housing_c?: number; air_speed_mps?: number; coolant_c?: number };
  /** the configuration's saved cogging torque, as the flat `cogging_*` keys of the comparison row */
  cogging?: Record<string, unknown>;
  source: { em: 'coupled' | 'em_run'; thermal: 'coupled' | 'thermal' | null; drive: 'sine' | 'inverter'; f_carrier_hz?: number; em_winding_c?: number; /** solved before 26 December 2026 with the coils on the teeth between the wound ones (24, 48 slots) */ older_coils?: boolean };
}
export interface MotorViewDuty extends MotorPoint { /** where the EM tiles come from: the EM run (fixed winding temperature) or, with no EM torque stored, the coupled loop */ sources?: { em?: { kind?: 'em_run' | 'coupled'; coil_temp_c?: number; magnet_temp_c?: number } }; em_run?: { numbers?: Record<string, number>; provenance?: StoredProvenance } | null; /** the results panel of the point: one tile list everywhere */ panel?: StoredPanel | null; thermal?: StoredThermal | null; mechanical?: StoredMechanical | null; fields?: Partial<Record<FieldKind, { provenance?: StoredProvenance; point?: Record<string, number>; /** the map states no speed: it sits in the duty's own run folder but cannot be tied to the point */ unstamped?: boolean }>>; kinds?: string[]; /** the point's stored result was solved on another build than the configuration's current one (the Motors row's build-stamp rule); null/absent = unknown */ build_stale?: boolean | null; /** records filed under this duty that were left out (another point, superseded, impossible numbers) - diagnostics, never drawn */ hidden_records?: Array<{ kind: string; reason: string; value?: string; /** a map left out as another point: the speed it was solved at, and the point's */ field_rpm?: number; point_rpm?: number }> }
/** `mode`: full = a passport exists (ordinary Configure); points = stored points only (points-limited Configure); empty = nothing stored. */
export interface MotorView { die: string; config: string; configure_available: boolean; configure_duties: string[]; mode: 'full' | 'points' | 'empty'; duties: MotorViewDuty[]; solver_now?: { code_version?: string; version?: string } }
/** One stored field map: the payload has the shape the tab adapter of its kind draws. */
/** What the temperature map of a short-time duty shows: the state the motor would settle at if the load never stopped, or the moment a part
 *  reaches its limit.  All values from the stored record; absent for a continuous duty. */
export interface ShortTimeMap { state: 'steady' | 'limited'; part?: string | null; limit_c?: number | null; time_s?: number | null; start_c?: number | null }
export interface StoredField { short_time_map?: ShortTimeMap; kind: FieldKind; duty: string; payload: Record<string, unknown> & { views: string[] }; provenance: StoredProvenance; point?: Record<string, number>; /** the Motors-view route only: the point's stored result is of another build than the configuration's current one; null/absent = unknown */ build_stale?: boolean | null }
export interface ProjectMotorPickerItem { die: string; config: string; label?: string; diameter_mm?: number; slots?: number; poles?: number; stack_mm?: number; linked_at?: string; unlinked_at?: string; unlinked_by?: string; disabled?: boolean; reason?: string }
export interface ProjectSnapshot { id: string; kind: 'history'; die?: string; config?: string; label?: string; diameter_mm?: number; slots?: number; poles?: number; stack_mm?: number; created_at?: string; author_display_name?: string; note?: string; source?: string; results?: MotorResult[] }

export type DocumentFolder = 'kicad' | 'fabrication' | 'bom' | '3d' | 'docs' | 'calculations';
/** One file of a project's production package (GET /api/projects/{id}/documents). */
export interface ProjectDocument {
  id: string; name: string; folder: DocumentFolder; revision: string; internal: boolean; price_restricted?: boolean; size: number; sha256: string;
  uploader: string; uploaded_at: string; archived: boolean; archived_at?: string | null; is_cover?: boolean;
  /** the document belongs to a superseded release (owner 2026-11-24): listed and readable, greyed */
  superseded?: boolean;
  /** an old version whose file the retention rule removed: listed, nothing to download */
  file_deleted?: boolean;
}
/** One revision group as a release (owner 2026-11-24), computed by the server from what the caller sees. */
export interface DocumentRelease { revision: string; current: boolean; superseded: boolean; count: number; latest_upload: string }
export interface ProjectDocumentList { documents: ProjectDocument[]; folders: DocumentFolder[]; can_edit: boolean; can_restrict?: boolean; is_staff?: boolean; max_bytes: number; cover_version?: string | null;
  releases?: DocumentRelease[]; current_release?: string | null; release_stored?: boolean; release_cleared?: string | null; superseded_download?: boolean }
