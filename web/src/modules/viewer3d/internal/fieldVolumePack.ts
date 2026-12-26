// How a mesh or a field travels from the server to the browser: "F3D1", the length of a JSON head, the head, then the arrays one after the other.
// head.arrays = { name: { dtype: 'f4'|'i4'|'u4'|'i2'|'u1', shape: [..], offset } }, offsets counted from the start of the data (a multiple of 8).
// Numbers are little-endian, as on every machine that runs a browser.  The writer is src/motor_ai_sim/field3d/pack.py.
export type AnyArray = Float32Array | Float64Array | Int32Array | Uint32Array | Int16Array | Uint8Array;
export interface PackedArray { data: AnyArray; shape: number[] }
export interface Packed { head: Record<string, unknown>; arrays: Record<string, PackedArray> }

const MAKE: Record<string, (b: ArrayBuffer, o: number, n: number) => AnyArray> = {
  f4: (b, o, n) => new Float32Array(b, o, n), f8: (b, o, n) => new Float64Array(b, o, n), i4: (b, o, n) => new Int32Array(b, o, n),
  u4: (b, o, n) => new Uint32Array(b, o, n), i2: (b, o, n) => new Int16Array(b, o, n), u1: (b, o, n) => new Uint8Array(b, o, n),
};
export function packedArrays(buffer: ArrayBuffer): Packed {
  const v = new DataView(buffer);
  if (buffer.byteLength < 8 || v.getUint32(0, false) !== 0x46334431) throw new Error('not a 3-D field file');
  const len = v.getUint32(4, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, len))) as Record<string, unknown>;
  const base = Math.ceil((8 + len) / 8) * 8;
  const arrays: Packed['arrays'] = {};
  for (const [name, a] of Object.entries((head.arrays ?? {}) as Record<string, { dtype: string; shape: number[]; offset: number }>)) {
    const n = a.shape.reduce((s, x) => s * x, 1), make = MAKE[a.dtype];
    if (!make) throw new Error(`array ${name}: unknown type ${a.dtype}`);
    arrays[name] = { data: make(buffer, base + a.offset, n), shape: a.shape };
  }
  return { head, arrays };
}

/** The same the other way (tests, and a picture source that is made in the browser). */
export function pack(head: Record<string, unknown>, arrays: Record<string, { data: AnyArray; shape: number[] }>): ArrayBuffer {
  const name = (a: AnyArray): string => (a instanceof Float32Array ? 'f4' : a instanceof Float64Array ? 'f8' : a instanceof Int32Array ? 'i4' : a instanceof Uint32Array ? 'u4' : a instanceof Int16Array ? 'i2' : 'u1');
  const table: Record<string, { dtype: string; shape: number[]; offset: number }> = {}; let off = 0;
  for (const [k, a] of Object.entries(arrays)) { table[k] = { dtype: name(a.data), shape: a.shape, offset: off }; off = Math.ceil((off + a.data.byteLength) / 8) * 8; }
  const text = new TextEncoder().encode(JSON.stringify({ ...head, arrays: table })), base = Math.ceil((8 + text.length) / 8) * 8;
  const out = new ArrayBuffer(base + off), v = new DataView(out);
  v.setUint32(0, 0x46334431, false); v.setUint32(4, text.length, true); new Uint8Array(out).set(text, 8);
  for (const [k, a] of Object.entries(arrays)) new Uint8Array(out).set(new Uint8Array(a.data.buffer, a.data.byteOffset, a.data.byteLength), base + table[k].offset);
  return out;
}

/** The name of a part in the scene and in the part tree. */
export const sceneNameOf = (part: number): string => `part:${part}`;
