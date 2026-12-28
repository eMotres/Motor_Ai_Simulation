// What the server refuses, with its reasons: wrong settings and points (`problems`), a motor that cannot be built (`warnings`).
import type { GeometryWarning } from '../../stores/geometryWarningStore';
import type { Problem } from './run3dModel';

export class RequestError extends Error {
  readonly problems: Problem[];
  /** why the motor cannot be built, in the form of the Geometry page */
  readonly warnings: GeometryWarning[];
  constructor(message: string, problems: Problem[] = [], warnings: GeometryWarning[] = []) { super(message); this.problems = problems; this.warnings = warnings; }
}
export function refusalOf(status: number, body: string): RequestError {
  let d: { error?: unknown; problems?: unknown; warnings?: unknown } | string | null | undefined;
  try { d = (JSON.parse(body) as { detail?: typeof d } | null)?.detail; } catch { /* not JSON: the raw text below */ }
  const list = <T>(v: unknown): T[] => (Array.isArray(v) ? v as T[] : []);
  if (typeof d === 'string') return new RequestError(d);
  return d && typeof d.error === 'string' ? new RequestError(d.error, list<Problem>(d.problems), list<GeometryWarning>(d.warnings)) : new RequestError(`HTTP ${status}: ${body.slice(0, 400)}`);
}
