/** The torque of the holder-strength line on the Mechanical tab.
 *
 * An empty field names no torque: the server then takes the one of the motor's loaded duty (its stored result, its
 * last run, its duty point) and says which, or answers 422 when there is none.  Until 2026-12-24 the page sent
 * 1 N·m, the value of the 40 mm prototype, for every motor.
 */
export function holderTorqueParam(text: string): number | undefined {
  const s = text.trim();
  if (!s) return undefined;
  const v = Number(s);
  return Number.isFinite(v) && v >= 0 ? v : undefined;
}

/** The server's sentence when it refused for want of a torque (the 422's `torque_nm` entry), else null. */
export function noTorqueReason(body: unknown): string | null {
  const detail = (body as { detail?: { invalid_parameters?: { field?: string; message?: string }[] } } | null)?.detail;
  const list = Array.isArray(detail?.invalid_parameters) ? detail.invalid_parameters : [];
  return list.find((p) => p?.field === 'torque_nm')?.message ?? null;
}
