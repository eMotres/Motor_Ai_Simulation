// SPDX-License-Identifier: Apache-2.0
// Copyright (C) MOTRES d.o.o. and contributors
/** The words for a warning the geometry routes attach to a mesh (`_warnings`, geometry_validation.slot_mouth_infeasibility): the winding
 *  does not fit across the slot, the picture is drawn all the same (`refused`: the 3-D model of routes/static3d.py is not).  The numbers are the server's; nothing is computed here. */
import type { GeometryWarning } from '../stores/geometryWarningStore';

type T = (key: string, values?: Record<string, string | number>) => string;

const num = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

export function geometryWarningText(w: GeometryWarning, t: T, refused = false): string {
  const end = refused ? 'Refused' : '';
  if (w.code === 'wire_too_wide_for_slot' && num(w.max) && num(w.turns)) {
    if (w.field === 'wire_width' && num(w.value)) return t(`pictureWarning.wire${end}`, { value: String(w.value), max: w.max.toFixed(2), turns: w.turns });
    if (w.field === 'wire_split' && num(w.wire_split) && num(w.over_mm)) return t(`pictureWarning.split${end}`, { n: w.wire_split, max: w.max, over: w.over_mm.toFixed(2) });
  }
  return w.message;       // a warning this page does not know yet is shown in the server's own words
}
