// The places the assistant opens (page.open): id -> the texts of the page itself that lead to the place, in order.  The server holds the same ids
// (src/motor_ai_sim/assistant_pages.py); tests/test_assistant_pages.py compares the two and looks every key up in both languages.
import { appLinkPath, type AppLink } from './appLink.ts';

export const ASSISTANT_PAGES: Record<string, string[]> = {
  bom: ['production:tabs.bom'],
  part_add: ['production:tabs.bom', 'production:parts.add'],
  part_delete: ['production:tabs.bom'],
  bom_excel: ['production:tabs.bom', 'production:bomExcel.upload'],
  invoice: ['production:tabs.bom', 'production:invoice.open'],
  shop_orders: ['production:tabs.orders', 'production:shopOrders.title'],
  order_suppliers: ['production:tabs.bom', 'production:order.addSupplier'],
  order_quotations: ['production:tabs.orders', 'production:orders.quotations.title'],
  quotes: ['production:tabs.quotes'],
  documents: ['production:tabs.documents', 'production:docs.upload'],
  document_site: ['production:tabs.documents', 'production:docs.site.button'],
  changes: ['production:tabs.changes'],
  confirmations: ['production:confirm.productionLabel'],
  timeline: ['production:tabs.timeline'],
  baseline: ['production:tabs.timeline', 'production:timeline.freezeBaseline'],
  assembly: ['production:tabs.assembly'],
  checklist: ['production:tabs.checklist'],
  tests: ['production:tabs.tests'],
  test_delete: ['production:tabs.tests', 'production:tests.delete'],
  discussion: ['production:tabs.discussion'],
  model3d: ['production:tabs.3d'],
  tooling: ['production:tabs.tooling'],
  production_specification: ['production:tabs.specification'],
  production_certification: ['production:tabs.certification'],
  lifecycle: ['common:tabs.production'],
  project_new: ['common:tabs.development', 'development:newProject'],
  project_specification: ['development:tabs.specification'],
  specification_submit: ['development:tabs.specification', 'development:submit'],
  project_motors: ['development:tabs.motors'],
  motor_unlink: ['development:tabs.motors', 'development:unlink'],
  motor_revisions: ['development:tabs.motors', 'development:revisions.new'],
  project_documents: ['development:tabs.documents', 'development:documents.upload'],
  documents_release: ['development:tabs.documents', 'development:documents.makeCurrent'],
  project_cover: ['development:tabs.documents', 'development:documents.coverClear'],
  project_messages: ['development:tabs.messages'],
  project_production: ['development:tabs.production'],
  production_link: ['development:tabs.production', 'development:productionView.link'],
  agent_changes: ['development:agentPending.title'],
  contract: ['contract:tab'],
  project_certification: ['certification:tab'],
  quote: ['development:tabs.quote'],
  project_model3d: ['common:tabs.model3d'],
  project_schemas: ['development:tabs.schemas'],
  project_strength: ['development:tabs.strength'],
  cost_share: ['development:tabs.cost', 'development:costEstimate.share.share'],
  companies: ['common:tabs.admin', 'admin:nav.directory'],
  digests: ['common:tabs.admin', 'admin:nav.digests'],
  notices: ['common:tabs.admin', 'admin:nav.mailing'],
  support_requests: ['common:tabs.admin', 'admin:nav.signups'],
  agent_drafts: ['common:tabs.admin', 'admin:nav.agentActivity'],
  decisions: ['common:tabs.admin', 'common:tabs.overview', 'common:ownerQueue.tab'],
  catalog: ['common:tabs.motors'],
  my_motors: ['common:tabs.motors', 'motors:myMotors'],
  configure: ['common:tabs.compare'],
  projects: ['common:tabs.development'],
  productions: ['common:tabs.production'],
  designer: ['common:tabs.designer'],
  materials: ['common:tabs.materials'],
  simulation: ['common:tabs.simulation'],
  saved_simulations: ['common:tabs.comparePoints'],
  gears: ['common:tabs.gears'],
  propellers: ['common:tabs.propellers'],
  schemas: ['common:tabs.schemas'],
};

export interface AssistantPage { page: string; where: string; view: string; die?: string; config?: string; project_id?: string }

/** The address of the place; null for a tab of the application itself, which has no address, and for a card that names no place. */
export function assistantPageHref(p: AssistantPage, zh = false): string | null {
  if (p.where === 'production' && p.die && p.config) return appLinkPath({ kind: 'production', die: p.die, config: p.config, ...(p.view ? { tab: p.view } : {}) } as AppLink);
  if (p.where === 'project' && p.view === 'new') return appLinkPath({ kind: 'new', zh });
  if (p.where === 'project' && p.project_id) return appLinkPath({ kind: 'project', id: p.project_id, ...(p.view ? { view: p.view } : {}) } as AppLink);
  if (p.where === 'admin' && /^[A-Za-z0-9]{1,32}$/.test(p.view)) return `/?${new URLSearchParams({ tab: 'admin', section: p.view }).toString()}`;
  return null;
}
