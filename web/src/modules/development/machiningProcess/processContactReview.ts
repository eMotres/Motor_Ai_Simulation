/** Display adjudication of replay contacts. Raw records remain in the sidecar. */
export type ContactRecord = {
  operation_id?: string; setup_id?: string; category?: string; against?: string;
  component?: string; point_mm?: number[]; tick?: number; color?: string;
  assumed_fixture?: boolean; assumed_geometry?: boolean;
  sampled_target_cells?: number; physical_contact_confirmed?: boolean;
  verified_penetration_mm?: number; [key: string]: unknown;
};

export type ReviewedContact = {
  classification: string; displayColor: 'red' | 'amber'; reason: string;
  point_mm?: number[]; operation_id?: string; tick?: number;
  original: ContactRecord;
};

export function classifyProcessContact(c: ContactRecord, resolutionMm: number, deepTargetCells?: number | null): Pick<ReviewedContact, 'classification' | 'displayColor' | 'reason'> {
  const category = c.category ?? c.against;
  const component = c.component;
  let classification: string;
  let reason: string;
  if (c.physical_contact_confirmed === true && typeof c.verified_penetration_mm === 'number' &&
      Number.isFinite(c.verified_penetration_mm) && Number.isFinite(resolutionMm) &&
      resolutionMm > 0 && c.verified_penetration_mm > resolutionMm) {
    classification = 'confirmed_physical'; reason = 'Independently verified penetration exceeds replay resolution';
  } else if (['clamp', 'fixture', 'assumed vise jaw'].includes(category ?? '') || c.assumed_fixture) {
    classification = 'assumed_fixture'; reason = 'Fixture position is assumed; sampled overlap requires clamp verification';
  } else if (component === 'cutter' && category === 'part' && c.sampled_target_cells != null) {
    classification = deepTargetCells === 0 ? 'target_surface_grid' : 'target_removal_unresolved';
    reason = deepTargetCells === 0
      ? 'Target voxels were swept, but the saved STEP-triangle depth check found no removal beyond one replay cell'
      : 'Target cells were swept; deep-target evidence is unavailable or positive';
  } else if (['holder', 'nut', 'collet', 'spindle_nose'].includes(component ?? '') && c.assumed_geometry) {
    classification = 'assumed_assembly'; reason = 'Sampled envelope uses assumed axial placement or assembly contour; physical clearance unverified';
  } else if (component === 'shank' && ['stock', 'part'].includes(category ?? '')) {
    classification = c.assumed_geometry ? 'shank_geometry_unresolved' : 'shank_clearance_unresolved';
    reason = c.assumed_geometry
      ? 'Shank or free-length geometry is assumed'
      : 'Selected shank sample touches remaining material; axial boundary or neck and exact path clearance is unverified';
  } else if (['stock', 'part', 'remaining stock'].includes(category ?? '')) {
    classification = 'unresolved_material_contact'; reason = 'Material overlap reported without sufficient independent path and component provenance';
  } else {
    classification = 'unknown'; reason = 'Insufficient provenance for a physical contact claim';
  }
  return {classification, displayColor: classification === 'confirmed_physical' ? 'red' : 'amber', reason};
}

export function reviewProcessContacts(process: {
  collisions?: ContactRecord[]; calculation?: {volume_check?: {target_cells_removed_beyond_one_cell?: number | null}};
  resolution_mm?: number;
}): ReviewedContact[] {
  const deep = process.calculation?.volume_check?.target_cells_removed_beyond_one_cell;
  const resolution = process.resolution_mm ?? 0.2;
  return (process.collisions ?? []).map(original => ({
    ...classifyProcessContact(original, resolution, deep), original,
    point_mm: original.point_mm, operation_id: original.operation_id, tick: original.tick,
  }));
}

/** Correct only an explicitly assumed pair of vise jaws for display.
 * Stock bbox is world-aligned; each corner is projected into the setup frame.
 * The raw fixture solids and contact audit stay unchanged.
 */
export function correctAssumedViseSetups<T extends {
  frame:number[][]; stock_bbox_mm:number[][];
  fixtures?:Array<{assumed?:boolean;kind?:string;shape_assumption?:string;frame?:number[][];
    center_world_mm:number[];size_mm:number[];label?:string}>;
}>(setups:T[]):T[] {
  return setups.map(setup => {
    const fixtures = setup.fixtures;
    const frame = setup.frame;
    const bounds = setup.stock_bbox_mm;
    if (!fixtures || fixtures.length !== 2 || frame?.length !== 3 || bounds?.length !== 2 ||
        fixtures.some(f => !f.assumed || f.kind !== 'box' || !['vice','soft_jaws'].includes(f.shape_assumption ?? '') ||
          f.center_world_mm?.length !== 3 || f.size_mm?.length !== 3)) return setup;
    const local = (world:number[]) => frame.map(row => row.reduce((sum,v,i) => sum + v*world[i], 0));
    const world = (point:number[]) => [0,1,2].map(j => frame.reduce((sum,row,i) => sum + row[j]*point[i], 0));
    const corners:number[][] = [];
    for (const ix of [0,1]) for (const iy of [0,1]) for (const iz of [0,1])
      corners.push(local([bounds[ix][0],bounds[iy][1],bounds[iz][2]]));
    const lo = Math.min(...corners.map(p => p[1]));
    const hi = Math.max(...corners.map(p => p[1]));
    const mid = (lo+hi)/2;
    const signed = fixtures.map(f => local(f.center_world_mm)[1] < mid ? -1 : 1);
    if (signed[0] === signed[1]) return setup;
    const corrected = fixtures.map((f,i) => {
      const centre = local(f.center_world_mm);
      const fixtureFrame = f.frame?.length === 3 ? f.frame : [[1,0,0],[0,1,0],[0,0,1]];
      const halfY = fixtureFrame.reduce((sum,row,k) =>
        sum + Math.abs(frame[1].reduce((dot,v,j) => dot+v*row[j],0))*f.size_mm[k]/2,0);
      centre[1] = signed[i] < 0 ? lo-halfY : hi+halfY;
      return {...f, center_world_mm:world(centre), label:'clamps assumed; corrected display placement'};
    });
    return {...setup, fixtures:corrected};
  });
}
