// The rotor of a flow result as it was calculated: the body that the stored air leaves free inside.
//
// The solver may count with another number of poles than the motor has, and it stores the air at the end of the run, when the rotor has turned.  The rotor of the
// application stands at its zero position, so it does not fit under this air.  The inner edge of the air does: it is the surface of the rotor that was calculated.
// No three.js here, so node tests it as it is.
import type { FlowPart, FlowRepeat, FlowStack } from './flowCut';

/** A piece of the rotor's surface in the cross-section: from angle a0 to a1 [rad], r0 and r1 = radius at its two ends [mm]. */
export interface RotorStep { a0: number; a1: number; r0: number; r1: number; /** the floor of a recess: the face of a magnet */ magnet: boolean }
/** The steps go once round `sector` [rad] and repeat `count` times; `magnets` = magnets on the whole circle, 0 when the surface has no recesses. */
export interface CalculatedRotor { sector: number; count: number; steps: RotorStep[]; magnets: number }
/** A body with its surface and with two levels, the ends, so that any plane shows it cut like the air (`cutStack`). */
export interface RotorBody { skin: FlowPart; stack: FlowStack }

const TURN = 2 * Math.PI, RECESS = 1e-3;                     // a step this share of the radius below the highest one is the floor of a recess

/** The surface of the rotor under one cut across the shaft; null when the air does not close round it. */
export function calculatedRotor(cut: FlowPart, repeat: FlowRepeat | null): CalculatedRotor | null {
  const { positions: p, index } = cut;
  if (cut.mode !== 'triangles' || !index) return null;
  const points = p.length / 3, count = repeat && repeat.count > 1 ? repeat.count : 1, sector = count > 1 ? repeat!.angle_deg * Math.PI / 180 : TURN;
  const r = (i: number): number => Math.hypot(p[3 * i], p[3 * i + 1]), at = (i: number): number => Math.atan2(p[3 * i + 1], p[3 * i]);
  const border = new Map<number, readonly [number, number, number] | null>();      // an edge of one triangle only is the border of the air; the third corner tells its side
  for (let t = 0; t + 2 < index.length; t += 3) for (let e = 0; e < 3; e += 1) {
    const i = index[t + e], j = index[t + (e + 1) % 3], key = Math.min(i, j) * points + Math.max(i, j);
    border.set(key, border.has(key) ? null : [i, j, index[t + (e + 2) % 3]]);
  }
  const pieces: Omit<RotorStep, 'magnet'>[] = [];
  for (const edge of border.values()) {
    if (!edge) continue;
    let [i, j] = edge, wide = at(j) - at(i);
    wide -= TURN * Math.round(wide / TURN);
    if (wide < 0) { [i, j] = [j, i]; wide = -wide; }
    const r0 = r(i), r1 = r(j), mean = (r0 + r1) / 2;
    if (r(edge[2]) <= mean || wide * mean <= Math.abs(r1 - r0)) continue;           // the air lies inside of this edge, or the edge is the side of a recess or of the sector
    const a0 = ((at(i) % sector) + sector) % sector, a1 = a0 + wide, over = a1 - sector;
    if (over <= 1e-9) { pieces.push({ a0, a1, r0, r1 }); continue; }
    const rs = r1 - (over / wide) * (r1 - r0);
    pieces.push({ a0, a1: sector, r0, r1: rs }, { a0: 0, a1: over, r0: rs, r1 });
  }
  pieces.sort((a, b) => a.r0 + a.r1 - b.r0 - b.r1);           // from inside: the first ones that close the circle are the rotor, what follows lies farther out
  let sum = 0, n = 0;
  while (n < pieces.length && sum < sector * (1 - 1e-4)) { sum += pieces[n].a1 - pieces[n].a0; n += 1; }
  if (sum < sector * (1 - 1e-4) || sum > sector * (1 + 1e-4)) return null;
  const top = Math.max(...pieces.slice(0, n).map((s) => Math.max(s.r0, s.r1)));
  const steps = pieces.slice(0, n).filter((s) => s.a1 - s.a0 > 1e-9).sort((a, b) => a.a0 - b.a0).map((s) => ({ ...s, magnet: (s.r0 + s.r1) / 2 < top * (1 - RECESS) }));
  return { sector, count, steps, magnets: count * steps.filter((s, i) => s.magnet && !steps[(i + steps.length - 1) % steps.length].magnet).length };
}

/** The whole rotor as bodies between z0 and z1 [mm]: the iron from the radius `bore` outwards, the magnets under the floors of the recesses down to the radius `under`.
 *  One ring, not copies of a sector: neighbours have the same corner points, so a plane through the shaft that meets a seam finds neither a hole nor a second face. */
export function rotorBodies(rotor: CalculatedRotor, size: { bore: number; under: number; z0: number; z1: number }): { iron: RotorBody; magnets: RotorBody | null } {
  const low = Math.min(...rotor.steps.map((s) => Math.min(s.r0, s.r1))), bore = Math.min(size.bore, 0.98 * low), under = Math.min(Math.max(size.under, bore), 0.99 * low);
  const make = (name: string) => {
    const flat: number[] = [], skin: number[] = [];
    const xy = (a: number, r: number): [number, number] => [r * Math.cos(a), r * Math.sin(a)];
    const quad = (a: number[], b: number[], c: number[], d: number[]): void => { skin.push(...a, ...b, ...c, ...a, ...c, ...d); };
    return {
      /** the area between radius `ri` and a step: both ends of the body, and what a plane may cut */
      fill: (s: RotorStep, ri: number, r0: number, r1: number): void => {
        const a = xy(s.a0, ri), b = xy(s.a0, r0), c = xy(s.a1, r1), d = xy(s.a1, ri);          // a1 is the a0 of the next step, to the last digit
        flat.push(...a, ...b, ...c, ...a, ...c, ...d);
        for (const z of [size.z0, size.z1]) quad([...a, z], [...b, z], [...c, z], [...d, z]);
      },
      /** the surface over the line from (a0, r0) to (a1, r1) */
      wall: (a0: number, r0: number, a1: number, r1: number): void => { const a = xy(a0, r0), b = xy(a1, r1); quad([...a, size.z0], [...b, size.z0], [...b, size.z1], [...a, size.z1]); },
      body: (): RotorBody => {
        const count = flat.length / 2, index = Uint32Array.from({ length: count }, (_, i) => i);
        const level = (z: number): FlowPart => ({ name, mode: 'triangles', index, positions: Float32Array.from({ length: 3 * count }, (_, i) => (i % 3 === 2 ? z : flat[2 * Math.floor(i / 3) + (i % 3)])), fields: { [BODY]: new Float32Array(count) } });
        return { skin: { name, mode: 'triangles', index: null, positions: Float32Array.from(skin), fields: {} }, stack: { levels: [level(size.z0), level(size.z1)], z: [size.z0, size.z1], index, count } };
      },
    };
  };
  const iron = make('rotor'), magnets = make('magnet'), ring = Array.from({ length: rotor.count }, (_, k) => rotor.steps.map((s) => ({ ...s, a0: s.a0 + k * rotor.sector }))).flat();
  ring.map((s, i) => ({ ...s, a1: ring[(i + 1) % ring.length].a0 })).forEach((s, i, all) => {
    const next = all[(i + 1) % all.length];
    iron.fill(s, bore, under, under);                        // parted at one radius all round: corners that meet leave no dots between the triangles
    const at = s.magnet ? magnets : iron;
    at.fill(s, under, s.r0, s.r1); at.wall(s.a0, s.r0, s.a1, s.r1);
    iron.wall(s.a0, bore, s.a1, bore);
    if (Math.abs(next.r0 - s.r1) > 1e-6 * s.r1) iron.wall(s.a1, s.r1, s.a1, next.r0);
  });
  return { iron: iron.body(), magnets: rotor.magnets ? magnets.body() : null };
}
/** The name of the empty value that lets `cutStack` cut a body. */
export const BODY = 'body';
