// The "Motors & results" header is ONE compact row (owner 2026-11-26): the project-stage block (status line, bar and the lone (i)) is
// gone from this page; "+ Link motor" and "Latest / All versions" share one row; the per-motor progress bar in each card stays.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const page = readFileSync(new URL('../components/DevelopmentPage.tsx', import.meta.url), 'utf8');

test('no project-stage status block on the motors view (it stays on the specification view)', () => {
  assert.match(page, /\{view === 'specification' && selected && isMotorProject && <ProjectStatusBar data=\{activity\} t=\{tr\} \/>\}/);
  assert.equal((page.match(/<ProjectStatusBar\b/g) ?? []).length, 1);
});

test('"+ Link motor", "Latest / All versions" and the activity chip sit in the SAME row as "Updates by e-mail"; a row of their own only without it', () => {
  assert.match(page, /tr\('linkMotor'\)[\s\S]*const motorsActions = view === 'motors' && !isController \? <>[\s\S]*\{linkMotorButton\}[\s\S]*versionView\.tip[\s\S]*<\/> : /);
  assert.match(page, /<DigestSettings target=\{\{ kind: 'project', id: selected\.id \}\} actions=\{motorsActions\} \/>/);
  assert.match(page, /\{!canEditSpec && !canManageGlobally && <Box [^\n]*data-testid="motors-header-row">\{motorsActions\}<\/Box>\}/);
  // staff (owner 2026-12-26): name, state, mail and invitation in the header row on every tab; a customer keeps the block
  assert.match(page, /\{canEditSpec && !canManageGlobally && <DigestSettings /);
  assert.match(page, /\{canManageGlobally && motorsActions && <Box [^\n]*data-testid="staff-actions">\{motorsActions\}<\/Box>\}/);
  assert.match(page, /\{canManageGlobally && canEditSpec && <DigestSettings compact target=/);
  const digest = readFileSync(new URL('../../../components/digest/DigestSettings.tsx', import.meta.url), 'utf8');
  assert.match(digest, /\{actions\}\n\s+\{!compact && <Button size="small"[^\n]*aria-expanded/);           // before the Settings button, in the title row
  assert.match(digest, /data-testid="digest-actions"/);                                         // never lost while the settings load or fail
  assert.match(page, /<VariantStageBar data=\{activity\} motor=\{live\} t=\{tr\} \/>/);
  assert.doesNotMatch(page, /<Stack direction="row" alignItems="center" spacing=\{1\} sx=\{\{ mb: 0\.7 \}\}><ActivityChip/);
});

test('the buttons of a point stay in view while the wide table is scrolled, and the chat button does not cover the last row', () => {
  assert.match(page, /const STAYS_RIGHT = \{ position: \{ md: 'sticky' \}, right: 0, zIndex: 1, bgcolor: 'var\(--panel\)'/);
  assert.match(page, /renderHeadEnd=\{\(\) => <Box component="th" sx=\{\{[^}]*\.\.\.STAYS_RIGHT[^}]*\}\}>\{tr\('comparison\.actions'\)\}/);
  assert.match(page, /renderRowEnd=\{\(r\) => <Box component="td"[^>]*> e\.stopPropagation\(\)\} sx=\{\{[^}]*\.\.\.STAYS_RIGHT \}\}>/);
  assert.match(page, /<Box ref=\{motorsViewRef\} sx=\{\{ minWidth: 0, pb: 8 /);
});
