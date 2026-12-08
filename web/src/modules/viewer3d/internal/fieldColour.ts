// The colours of a solved field on a surface: a normalised value 0..1 -> a band -> RGB, the same ramp and the same band-centre rule as the field maps'
// shader (components/simulation/fieldView.ts BAND_FRAG), so a field painted through `ActiveMeshPart.vertexColours` reads exactly like the map beside it.
// The host owns the value -> 0..1 mapping (linear, log, rank, fixed edges: its FieldScale); the module owns what a 0..1 value looks like.

export type Rgb = [number, number, number];

/** The jet ramp, 0..1 per channel. */
export function jet(t: number): Rgb {
  const x = Math.max(0, Math.min(1, t));
  return [
    Math.max(0, Math.min(1, 1.5 - Math.abs(4 * x - 3))),
    Math.max(0, Math.min(1, 1.5 - Math.abs(4 * x - 2))),
    Math.max(0, Math.min(1, 1.5 - Math.abs(4 * x - 1))),
  ];
}

/** The colour a normalised value takes: `bands` > 0 paints the centre colour of its band, 0 a continuous ramp (as the shader's uBands). */
export function fieldRgb(t: number, bands: number): Rgb {
  const x = Math.max(0, Math.min(1, t));
  return jet(bands > 0.5 ? (Math.floor(x * bands) + 0.5) / bands : x);
}

/** Flat r,g,b triples for `vertexColours`: one per normalised value (NaN draws as the lowest band). */
export function fieldVertexColours(normalised: ArrayLike<number>, bands: number): number[] {
  const out = new Array<number>(normalised.length * 3);
  for (let i = 0; i < normalised.length; i += 1) {
    const [r, g, b] = fieldRgb(Number.isFinite(normalised[i]) ? normalised[i] : 0, bands);
    out[3 * i] = r; out[3 * i + 1] = g; out[3 * i + 2] = b;
  }
  return out;
}
