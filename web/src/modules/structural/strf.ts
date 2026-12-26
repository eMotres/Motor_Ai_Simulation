/** The binary files of the strength module (src/motor_ai_sim/structural/arrays.py): "STRF1", the length of a JSON head, the head, then plain numbers. */
export interface FieldArray { data: Float32Array | Uint32Array; shape: number[] }

export function readFields(buffer: ArrayBuffer): Record<string, FieldArray> {
  if (buffer.byteLength < 16 || new TextDecoder().decode(new Uint8Array(buffer, 0, 5)) !== 'STRF1') throw new Error('not a field file');
  const n = new DataView(buffer).getUint32(8, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 16, n))) as { arrays: Array<{ name: string; type: 'f32' | 'u32'; shape: number[]; at: number }> };
  return Object.fromEntries(head.arrays.map((a) => {
    const count = a.shape.reduce((p, v) => p * v, 1);
    const at = 16 + n + a.at;                             // the head is padded to four bytes, so every array starts on a whole number
    return [a.name, { shape: a.shape, data: a.type === 'f32' ? new Float32Array(buffer, at, count) : new Uint32Array(buffer, at, count) }];
  }));
}
