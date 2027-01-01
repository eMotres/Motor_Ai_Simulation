/** Localize known producer diagnostics; preserve unknown source evidence. */
export const processMessageKeys:Record<string,string> = {
  "Replay and checker have not been compared.": "processNotCompared",
  "Paths are calculated from the supplied setup height fields; discretisation is reported.": "processCalculatedPaths",
  "This is a visualization record, not an NC program.": "notNc",
  "Fixture solids are assumed from the selected setup; check clamp placement before machining.": "processAssumedFixture",
  "No stored checker height fields are available, so no path or material removal is claimed.": "operationPathUnavailable",
  "Fixture geometry is absent; holder and clamp collision safety is not certified.": "collisionUnknown",
  "A target voxel centre was removed by the sweep.": "processContactTarget",
  "Non-cutting tool assembly envelope intersects retained target geometry.": "processContactPart",
  "Non-cutting tool assembly envelope intersects stock remaining at this route tick.": "processContactStock",
  "Sampled cutter-centre assembly envelope overlaps assumed clamp.": "processContactClamp",
  "Tool assembly sample intersects an assumed fixture AABB; check clamp geometry.": "processContactClamp",
  "Selected-route replay and checker differ by at least 2% or remove target cells; inspect Details.": "processComparisonFailure",
  "Rapid witness tip occupies stock at this route tick.": "processRapidContact",
  "collet": "component_collet",
  "nut": "component_nut",
  "holder": "component_holder",
  "spindle_nose": "component_spindle_nose",
  "cutter": "component_cutter",
  "shank": "component_shank",
  "part": "processPart",
  "stock": "processStock",
  "clamp": "processClamp",
  "fixture": "processClamp"
};

export function processMessage(text:string,t:(key:string,vars?:Record<string,unknown>)=>string,agrees?:boolean|null):string {
  if(arguments.length>=3&&processMessageKeys[text]==='processComparisonFailure'&&agrees!==false)return t('machining.processNotCompared');
  const counted=text.match(/^(\d+) target voxel centres removed by (?:selected drill|profile turning)\.$/);
  if(counted)return t("machining.processTargetRemoval",{count:Number(counted[1])});
  return processMessageKeys[text]?t(`machining.${processMessageKeys[text]}`):text;
}
