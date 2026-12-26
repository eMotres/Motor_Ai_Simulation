/** The link of one strength run: the Mechanical page of the Simulations tab with this run open.  Pure for node --test. */
export interface StrengthTarget { project: string; run: string | null }

const PARAM = 'strength';

export function strengthHref(project: string, run: string | null): string {
  return `/?tab=mechanical&${PARAM}=${encodeURIComponent(project)}${run ? `/${encodeURIComponent(run)}` : ''}`;
}

export function strengthRoute(input: string): StrengthTarget | null {
  const url = new URL(input, 'https://strength.invalid');
  const v = url.searchParams.get(PARAM);
  if (url.searchParams.get('tab') !== 'mechanical' || !v) return null;
  const [project, run] = v.split('/');
  if (!/^[\w.-]{1,120}$/.test(project) || (run && !/^str-[0-9a-f]{12}$/.test(run))) return null;
  return { project, run: run || null };
}

/** The address without this link, once it is opened (a reload then returns to where the user went on). */
export function withoutStrength(input: string): string {
  const url = new URL(input, 'https://strength.invalid');
  url.searchParams.delete(PARAM); url.searchParams.delete('tab');
  return `${url.pathname}${url.search}${url.hash}`;
}
