export type VolumeCheck = { replay_mm3?:number|null; expected_mm3?:number|null; relative_difference_pct?:number|null; checker_selected_uncertain_skin_mm3?:number|null };
const known=(value:unknown):value is number=>typeof value==='number'&&Number.isFinite(value);

/**
 * Difference between the replayed part and the checked part, in percent of the part.
 * The checker states how much of its surface layer is thinner than one grid cell; that layer is not a difference.
 */
export function volumeDifferencePct(check:VolumeCheck|null|undefined):number|null {
  if(!check||!known(check.relative_difference_pct))return null;
  const skin=check.checker_selected_uncertain_skin_mm3;
  if(!known(skin)||skin<0||!known(check.replay_mm3)||!known(check.expected_mm3)||check.expected_mm3<=0)return Math.abs(check.relative_difference_pct);
  return Math.max(0,Math.abs(check.replay_mm3-check.expected_mm3)-skin)/check.expected_mm3*100;
}
