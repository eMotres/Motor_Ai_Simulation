// Which source the project's 3D tab opens on (owner 2026-11-23: "in projects there will be the real model, not the simplified one").

export type ModelSource = 'generated' | 'uploaded' | 'parametric';

/** Staff always work in SolidCraft when it exists. Other readers retain their project-specific choice. */
export function openingSource(o: { controller: boolean; pickedNow?: ModelSource | null; remembered: ModelSource | null; liveUploads: number;
  /** the server lets this person see the parametric models (prototype); a remembered choice falls back silently without it */ parametric?: boolean; staff?: boolean }): ModelSource {
  if (o.staff) return o.parametric ? 'parametric' : o.liveUploads > 0 ? 'uploaded' : o.controller ? 'uploaded' : 'generated';
  const wanted = o.pickedNow ?? o.remembered;
  // A real parametric model is the project's primary 3-D surface on a fresh visit.
  // A click in this visit remains authoritative for viewers with source controls.
  if (!o.pickedNow && o.parametric) return 'parametric';
  // The switch is shown only to those who may see parametric models: pressed in a project without one it opens the empty list with "Add model".
  if (o.pickedNow === 'parametric') return 'parametric';
  if (wanted === 'parametric' && o.parametric) return 'parametric';
  const remembered = o.remembered === 'parametric' ? null : o.remembered;
  if (o.controller) return 'uploaded';
  if (o.pickedNow && o.pickedNow !== 'parametric') return o.pickedNow;
  if (o.liveUploads === 0) return 'generated';
  return remembered ?? 'uploaded';
}

/** The remembered choice is per project, so one project's choice never opens another project on the wrong source. */
export const sourceScope = (projectId: string) => `project.model3d.source.${projectId}`;
