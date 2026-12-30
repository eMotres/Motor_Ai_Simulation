// Flight (Simulation > Flight): the shapes of /api/flight (staff only).  Pure types.
export type FrameSource = 'placeholder' | 'measured' | 'cad';
export const FRAME_KEYS = ['mass_kg', 'inertia_kgm2', 'arm_m', 'drag_area_m2', 'rotor_inertia_kgm2'] as const;
export type FrameKey = typeof FRAME_KEYS[number];

export interface FlightOptions {
  motors: { die: string | null; config: string | null; card_id: string | null; name: string; kind: 's1' | 'estimate' | 'duties'; label: string | null; I_max_A: number | null; application: 'propeller' | null; unusable: string | null; map_bus_v: number | null }[];
  propellers: { id: string; model: string; diameter_mm: number }[];
  chemistries: Record<string, { label: string; v_nom: number; v_min: number; v_max: number }>;
  max_steps: number; motor_filter?: { field: string; propeller: number; not_set: number; left_out: number }; frame_keys: string[]; model: string; note: string;
}

export interface FlightSeries {
  t: number[]; psi: number[]; pos_err_m: number[]; x: number[][]; rpm: number[][]; I_phase_A: (number | null)[][]; P_elec_W: (number | null)[][];
  Q_Nm: number[][]; torque_margin: number[][]; V_bus: number[]; I_bus_A: number[]; soc: number[]; tilt_deg: number[];
}

export interface FlightSummary {
  max_attitude_error_psi: number; pos_err_rms_m: number; pos_err_max_m: number; final_attitude_error_psi: number; final_pos_err_m: number;
  min_bus_voltage_V: number; peak_phase_current_A: number; peak_phase_current_extrapolated_A: number | null; peak_bus_current_A: number; allocation_saturated_steps: number;
  torque_limited_steps: number; map_extrapolated_steps: number; speed_unreached_steps?: number; torque_limited_steps_per_rotor: number[]; energy_Wh: number; mean_power_W: number;
  flight_time_at_mean_power_min: number | null; soc_end: number; orthonormality_max: number;
  hover_trim: { thrust_N: number; omega_rad_s: number; rpm: number; torque_Nm: number };
}

export interface FlightRun {
  schema: string; model: string; note: string; dt_s: number; steps: number; input_hash: string; mass_kg: number;
  motor: { kind: string; source: string; labels?: string[]; voltage_limit_modelled: boolean; angle_unverified?: boolean };
  propeller: { kind: string; inflow_modelled: boolean };
  inputs_placeholder: string[]; warnings: string[]; summary: FlightSummary; series: FlightSeries;
}

/** A mission over the request cap runs as a queue job: its state while it waits / runs, then the stored run. */
export interface BatchState { run_id: string; status: 'queued' | 'running' | 'done' | 'stopped' | 'failed' | 'interrupted'; done?: number; total?: number; steps?: number; position?: number; error?: string; run?: FlightRun }
