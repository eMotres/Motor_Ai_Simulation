export type ReplayPath = { path: ReadonlyArray<unknown> };

/** Decode the worker's documented little-endian uint32 removal field. */
export function decodeRemovalField(encoded: string, expected: number): Uint32Array {
  if (!Number.isSafeInteger(expected) || expected < 0) throw new RangeError('Invalid voxel count');
  const raw = atob(encoded);
  if (raw.length !== expected * 4) throw new Error('Voxel field length does not match stock shape');
  const out = new Uint32Array(expected);
  for (let i = 0; i < expected; i++) {
    const j = i * 4;
    out[i] = (raw.charCodeAt(j) | (raw.charCodeAt(j + 1) << 8) | (raw.charCodeAt(j + 2) << 16) | (raw.charCodeAt(j + 3) << 24)) >>> 0;
  }
  return out;
}

/** Base64 raw or zlib-deflate uint32le field; DecompressionStream runs in the browser's worker-backed codec. */
export async function decodeRemovalPayload(encoded: string, expected: number, encoding: 'uint32le' | 'zlib+uint32le'): Promise<Uint32Array> {
  if (encoding === 'uint32le') return decodeRemovalField(encoded, expected);
  if (typeof DecompressionStream === 'undefined') throw new Error('Browser does not support deflate process data');
  const raw = atob(encoded), bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'));
  const decompressed = await new Response(stream).arrayBuffer();
  if (decompressed.byteLength !== expected * 4) throw new Error('Decompressed voxel field length does not match stock shape');
  const view = new DataView(decompressed), out = new Uint32Array(expected);
  for (let i = 0; i < expected; i++) out[i] = view.getUint32(i * 4, true);
  return out;
}

/** Global sample offsets preserve the worker's earliest-removal indices. */
export function operationSampleOffsets(operations: ReadonlyArray<ReplayPath>): number[] {
  let offset = 0;
  return operations.map((operation) => {
    const start = offset;
    offset += operation.path.length;
    return start;
  });
}
