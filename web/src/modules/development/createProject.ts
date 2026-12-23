import { projectTypePayload, type ProjectType } from './projectType.ts';

// Pure helpers of the "New project" dialog (owner 2026-10-30: any signed-in account may open its own project).

/** What the create dialog posts: staff name the project and the customer organisation; a customer gives only (optionally) its
 *  company.  The id is never typed (owner 2026-11-11): the server generates it (from the title for staff), makes a customer the
 *  owner and ignores everything else. */
export function createPayload(staff: boolean, v: { title: string; org: string; id: string; type?: ProjectType }):
  { id?: string; title?: string; customer_org: string; project_type?: Exclude<ProjectType, 'motor'> } {
  const title = v.title.trim(); const customer_org = v.org.trim();
  // the project type (staff only): a motor project posts exactly what it posted before
  return staff ? { title, customer_org, ...projectTypePayload(staff, v.type ?? 'motor') } : { customer_org };
}

/** May the dialog's Create button be pressed? */
export function createReady(staff: boolean, v: { title: string; org: string; id: string }): boolean {
  return !staff || (!!v.title.trim() && !!v.org.trim());
}

/** The text of a refused create: the account's open-project limit (HTTP 429, detail.code "project_limit") is shown from the
 *  localised string; every other refusal is the server's own message. */
export function createErrorText(e: unknown, t: (key: string, args?: Record<string, unknown>) => string): string {
  const status = (e as { status?: unknown } | null)?.status;
  const detail = ((e as { body?: unknown } | null)?.body as { detail?: { code?: string; limit?: number } } | null | undefined)?.detail;
  if (status === 429 && detail && typeof detail === 'object' && detail.code === 'project_limit') {
    return t('projectLimit', { count: typeof detail.limit === 'number' ? detail.limit : 5 });
  }
  // the data agreement is accepted at New project (owner 2026-11-05); a cancelled dialog says so, not "to start a simulation"
  if (status === 428 && detail && typeof detail === 'object' && detail.code === 'agreement_required') return t('agreementNeeded');
  return e instanceof Error ? e.message : String(e);
}
