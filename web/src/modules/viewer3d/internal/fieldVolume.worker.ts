// The background thread of the 3-D field view.  Requests: {id, op, ...}; answers: {id, ok, ...}.  All the arithmetic is in fieldVolumeJob.ts.
import { PictureMaker, buffersOf, type PictureRequest } from './fieldVolumeJob.ts';

export type VolumeMessage =
  | { id: number; op: 'mesh'; mesh: ArrayBuffer; coil: ArrayBuffer | null }
  | { id: number; op: 'field'; name: string; buffer: ArrayBuffer }
  | { id: number; op: 'drop' }
  | { id: number; op: 'picture'; request: PictureRequest };

const maker = new PictureMaker();
const post = (m: unknown, t: Transferable[] = []): void => (self as unknown as { postMessage: (m: unknown, t: Transferable[]) => void }).postMessage(m, t);
self.onmessage = (e: MessageEvent<VolumeMessage>) => {
  const m = e.data;
  try {
    if (m.op === 'mesh') post({ id: m.id, ok: true, info: maker.load(m.mesh, m.coil) });
    else if (m.op === 'field') { maker.field(m.name, m.buffer); post({ id: m.id, ok: true }); }
    else if (m.op === 'drop') { maker.dropFields(); post({ id: m.id, ok: true }); }
    else { const t = performance.now(), a = maker.picture(m.request); a.ms.total = performance.now() - t; post({ id: m.id, ok: true, answer: a }, buffersOf(a)); }
  } catch (x) { post({ id: m.id, ok: false, error: x instanceof Error ? x.message : String(x) }); }
};
