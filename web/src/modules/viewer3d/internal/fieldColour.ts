// The colours of a solved field on a surface: a normalised value 0..1 -> a band -> RGB, the same ramp and the same band-centre rule as the field maps'
// shader (BAND_FRAG below), so a field painted through `ActiveMeshPart.vertexColours` reads exactly like the map beside it.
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

/** Classic commercial FEM rainbow (blue → cyan → green → yellow → red). */
export function jet01(t: number): [number, number, number] {
  const x = Math.max(0, Math.min(1, t));
  return [
    Math.max(0, Math.min(1, 1.5 - Math.abs(4 * x - 3))) * 255,
    Math.max(0, Math.min(1, 1.5 - Math.abs(4 * x - 2))) * 255,
    Math.max(0, Math.min(1, 1.5 - Math.abs(4 * x - 1))) * 255,
  ];
}
/** Colour of band k of n — the legend's swatch, and exactly what the shader
 *  paints inside that band (band CENTRE, same formula). */
export function bandColor(k: number, n: number): [number, number, number] {
  return jet01((Math.min(Math.max(k, 0), n - 1) + 0.5) / n);
}

/** Number of colour bands.  ONE value for every view — "all charts the same"
 *  was the request, and a plot whose band count changes with the quantity is
 *  a plot you cannot compare with the one beside it. */
export const N_BANDS = 11;

/** Flat r,g,b triples for `vertexColours`: one per normalised value (NaN draws as the lowest band). */
export function fieldVertexColours(normalised: ArrayLike<number>, bands: number): number[] {
  const out = new Array<number>(normalised.length * 3);
  for (let i = 0; i < normalised.length; i += 1) {
    const [r, g, b] = fieldRgb(Number.isFinite(normalised[i]) ? normalised[i] : 0, bands);
    out[3 * i] = r; out[3 * i + 1] = g; out[3 * i + 2] = b;
  }
  return out;
}

// The shader of the field maps (band per pixel + an iso-line on every band edge); since stage 4 this is the only copy (components/simulation/fieldView.ts re-exports it).
export const BAND_VERT = `
  attribute float aVal;
  varying float vVal;
  void main() {
    vVal = aVal;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;
export const BAND_FRAG = `
  uniform float uBands;          // 0 = continuous
  uniform float uIso;            // 0..1 — darkness of the band-edge iso-line
  varying float vVal;
  vec3 jet(float x) {
    x = clamp(x, 0.0, 1.0);
    return vec3(clamp(1.5 - abs(4.0 * x - 3.0), 0.0, 1.0),
                clamp(1.5 - abs(4.0 * x - 2.0), 0.0, 1.0),
                clamp(1.5 - abs(4.0 * x - 1.0), 0.0, 1.0));
  }
  void main() {
    float t = clamp(vVal, 0.0, 1.0);
    float band = t;
    if (uBands > 0.5) band = (floor(t * uBands) + 0.5) / uBands;
    vec3 col = jet(band);
    // Iso-line: the band edges ARE iso-levels of the field, so drawing them
    // costs one fwidth().  Screen-space width => the line stays one pixel at
    // every zoom instead of fattening as the user zooms in.
    //
    // NOT at the CLAMPED ends.  vmin and vmax are percentiles, so whole regions
    // sit outside them and clamp to t = 0 or t = 1 exactly — where fract(s) = 0
    // and this drew a full-strength iso-line over every one of those pixels.
    // On this machine that is 52 % of the shaft (its σE² runs 6 decades below
    // the 5-percentile floor) painted a flat dark wash instead of the bottom
    // blue, which reads as "something is filled in here that should be empty",
    // and 1.5 % of the copper — the hottest material on the map — rendered near
    // BLACK instead of red, i.e. the one component the picture exists to show
    // looked cold.  t = 0 and t = 1 are the edges of the DOMAIN, not band
    // edges; there is no iso-level there to draw.
    if (uBands > 0.5 && uIso > 0.0 && t > 0.0 && t < 1.0) {
      float s = t * uBands;
      float d = min(fract(s), 1.0 - fract(s)) / max(fwidth(s), 1e-6);
      col = mix(col, col * 0.30, uIso * (1.0 - smoothstep(0.0, 1.0, d)));
    }
    gl_FragColor = vec4(col, 1.0);
  }
`;
