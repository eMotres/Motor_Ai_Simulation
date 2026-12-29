import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const page = readFileSync(new URL('../../../components/model3d/ProjectCadModels.tsx', import.meta.url), 'utf8');
const api = readFileSync(new URL('../../development/projectCad.ts', import.meta.url), 'utf8');

test('the unlock dialog shows affected scope and gates the exact typed die and reason', () => {
  const dialog = page.slice(page.indexOf('data-testid="cad-profile-unlock-dialog"'));
  assert.ok(dialog.includes("'cad.profileDie'"));
  assert.ok(dialog.includes("t('cad.profileConfigurations')"));
  assert.ok(dialog.includes("t('cad.profileProduction')"));
  assert.match(dialog, /disabled=\{busy \|\| !canConfirmProfileUnlock\(unlockDie, profile\?\.unlock_name \?\? profile\?\.die, unlockReason\)\}/);
  assert.ok(dialog.includes("profile?.unlock_name_kind === 'model' ? 'cad.profileTypeModel'"));
  assert.ok(page.includes("profile?.no_catalogue_config && <Alert severity=\"info\""));
  assert.ok(dialog.includes('cadApi.unlockProfile(picked, unlockDie, unlockReason)'));
  assert.ok(api.includes("'/profile-unlock', 'POST', { unlock_name: unlockName, reason }"));
});

test('viewed version profile status and version marks are wired', () => {
  assert.ok(page.includes('cadApi.profile(picked, displayedVersion)'));
  assert.ok(page.includes('v.profile_differs'));
  assert.ok(page.includes('versionsRef.current.find((version) => version.number === displayedVersion)?.profile_differs'));
  assert.ok(page.includes('model?.profile_differs'));
  assert.ok(api.includes("`/profile?version=v${String(version).padStart(4, '0')}.sc`"));
});

test('unknown profile status cannot expose editable fields or save', () => {
  assert.ok(page.includes("const canSave = right.state === 'editing' && basedOn === newest && !!profile"));
  assert.ok(page.includes('{locked || !profile ? <Typography'));
});

test('read-only viewers do not call administrator profile status', () => {
  assert.ok(page.includes('if (!picked || displayedVersion <= 0 || !list.can_edit || !capable) return undefined;'));
});

test('profile endpoint errors use localized messages', () => {
  assert.ok(page.includes("t('cad.profileStatusFailed'"));
  assert.ok(page.includes("t('cad.profileUnlockFailed'"));
  assert.ok(page.includes("t('cad.profileNetwork'"));
});
