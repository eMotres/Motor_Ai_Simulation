// Every access setting of a production lives in Admin -> Production access (owner 2026-12-17); the production page shows admins one
// read-only line with a Manage link and shows engineers, factory members and non-admin owners nothing about rights.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const page = read('../components/ProductionPage.tsx');
const admin = read('../../../components/admin/sections/ProductionAccessSection.tsx');

test('the production page has no rights control and no e-mail settings', () => {
  assert.doesNotMatch(page, /OrderRightsCard|DigestSettings|setOrderRightsMode|setMemberRights|rights\.legacyNow/);
});

test('only an admin sees the read-only access line, and it links to the admin drawer', () => {
  assert.match(page, /isAdmin && <AccessLine /);
  assert.equal((page.match(/<AccessLine /g) ?? []).length, 1);
  assert.match(page, /href=\{productionAccessHref\(die, config\)\}/);
});

test('the admin drawer carries the orders-and-prices right and the e-mail updates', () => {
  assert.match(admin, /<OrderRightsCard prod=\{p\} die=\{row\.die\} config=\{row\.config\}/);
  assert.match(admin, /<DigestSettings target=\{\{ kind: 'production', die: row\.die, config: row\.config \}\} \/>/);
  assert.match(admin, /data-testid="rights-chip"/);
});
