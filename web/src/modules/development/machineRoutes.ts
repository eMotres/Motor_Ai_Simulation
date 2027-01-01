export type MachineOperation = {
  strategy?: string | null;
  strategy_axis?: 'X' | 'Y' | null;
  path_length_mm?: number | null;
  strategy_candidates?: Array<{strategy: string; minutes: number | null; accepted?: boolean; reason?: string; axis?: 'X' | 'Y'}>;
  stage?: 'rough' | 'finish' | 'other' | string;
  cutting_mode?: 'rough' | 'finish' | string; cutting_data_assumed?: boolean;
  catalogue_id?: string; allowance_mm?: number | null; allowance_source?: string | null;
  finish_allowance_source?: string | null;
  cutting_source?: string | null; remaining_stock_source?: string | null;
  remaining_stock_before_mm?: number | null; remaining_stock_after_mm?: number | null;
  tool_slots?: string[]; tool_piece_slot?: string; small_shared_piece?: boolean; operation_note?: string;
  required_tool?:boolean;required_reach_mm?:number;
  id: string; sequence: number; type: string; operations?: string[]; title: string;
  machine: 'lathe' | 'mill' | 'engraving'; setup: string; side_up?: number[] | null; regions?: string[];
  tool?: string | null; article?: string | null; source_url?: string | null; diameter_mm?: number | null;
  rpm?: number | null; feed_mm_min?: number | null; ap_mm?: number | null; ae_mm?: number | null;
  removed_mm3?: number | null; finished_area_mm2?: number | null; needed_stickout_mm?: number | null;
  collet_size?: string | null; needs_slim_nut?: boolean; assumed?: boolean; thread?: string; holes?: number;
  cutting_min: number | null; other_min: number | null; total_min: number | null;
};
export type MachineTotals = { cutting_min: number; other_min: number; total_min: number; complete: boolean;
  setup_count: number; tool_count: number; tools: string[]; physical_piece_slots?: string[]; rough_tool_count?: number; finish_tool_count?: number;
  setups: Array<{setup: string; cutting_min: number; other_min: number; total_min: number; complete: boolean}> };
export type MachineRoute = { id: 'lathe'|'mill'|'lathe_mill'; feasible: boolean; fastest?: boolean;
  reason_code: string; reason_count?: number; unknown_tool_count?: number; operations: MachineOperation[]; totals: MachineTotals;
  region_colors?: Record<string,string>; tool_colors?: Record<string,string>; tool_allowance_each_min?: number };
export const routeIds = ['lathe','mill','lathe_mill'] as const;
export function chooseMachineRoute(routes: MachineRoute[], remembered: unknown, selected?: unknown): MachineRoute | undefined {
  const valid = routes.filter(r => r.feasible && r.totals.complete && Number.isFinite(r.totals.total_min));
  return valid.find(r => r.id === remembered) ?? valid.find(r => r.id === selected) ?? valid.reduce<MachineRoute|undefined>((best,r) =>
    !best || r.totals.total_min < best.totals.total_min ? r : best, undefined);
}
export function operationTotals(rows: MachineOperation[]) {
  return rows.reduce((a,r) => ({cutting_min:a.cutting_min+(r.cutting_min??0),other_min:a.other_min+(r.other_min??0),
    total_min:a.total_min+(r.total_min??0),complete:a.complete && r.total_min!=null}),
    {cutting_min:0,other_min:0,total_min:0,complete:true});
}
export function setupSide(direction?: number[] | null): string {
  if (!direction || direction.length!==3) return 'sideUnknown';
  if (direction[2]>.999) return 'sideTop';
  if (direction[2]<-.999) return 'sideBottom';
  return 'sideIndex';
}
export function toolFields(kind: string): string[] {
  const common=['maker','article','name','source_url','checked_on','dimension_note'];
  const cut=['coating','vc_m_min','fz_mm','cutting_source_url','feed_material'];
  const rotating=['diameter_mm','flute_length_mm','reach_mm','shank_mm','overall_length_mm','teeth'];
  const groups:Record<string,string[]>={
    square:[...rotating,'corner_radius_mm',...cut],long_reach:[...rotating,'neck_diameter_mm','corner_radius_mm',...cut],
    bull_nose:[...rotating,'corner_radius_mm','neck_diameter_mm',...cut],ball_nose:[...rotating,'corner_radius_mm','neck_diameter_mm',...cut],
    chamfer:[...rotating,'point_angle_deg',...cut],drill:[...rotating,'point_angle_deg',...cut],
    reamer:[...rotating,...cut],tap:[...rotating,'thread','pitch_mm','hole_type',...cut],
    thread_mill:[...rotating,'min_bore_mm','pitch_min_mm','pitch_max_mm',...cut],
    turning_insert:['corner_radius_mm',...cut],turning_holder:['overall_length_mm','shank_width_mm','shank_height_mm'],
    boring_bar:['min_bore_mm','reach_mm','shank_mm','overall_length_mm',...cut],
    grooving:['groove_width_mm','groove_depth_mm','min_bore_mm','reach_mm','shank_mm','overall_length_mm',...cut],
    thread_turning:['min_bore_mm','pitch_mm','pitch_min_mm','pitch_max_mm','reach_mm','shank_mm','overall_length_mm',...cut],
    collet:['collet_size','clamp_min_mm','clamp_max_mm','diameter_mm','overall_length_mm'],
    nut:['collet_size','diameter_mm','overall_length_mm','thread'],holder:['collet_size','diameter_mm','overall_length_mm','shank_mm','thread']};
  return [...common,...(groups[kind]??[])];
}
