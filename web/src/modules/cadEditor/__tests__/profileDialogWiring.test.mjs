import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const page = readFileSync(new URL('../../../components/model3d/ProjectCadModels.tsx', import.meta.url), 'utf8');
const api = readFileSync(new URL('../../development/projectCad.ts', import.meta.url), 'utf8');

test('one press of an administrator unlocks the profile, without anything to type', () => {
  const button = page.slice(page.indexOf('{profile?.locked && profile.can_unlock && !whole && <Button'), page.indexOf('{unlockActive && <Chip'));
  assert.ok(button.includes('data-testid="cad-unlock-profile"'));
  assert.ok(button.includes('onClick={unlockProfile}'));
  assert.ok(button.includes('disabled={working || unlockActive || displayedVersion !== newest}'));
  assert.ok(!page.includes('cad-profile-unlock-dialog'));
  assert.ok(page.includes('const locked = derived || (lockedNames.has(p.name) && !unlockActive);'));   // a calculated value is no input field, unlocked or not
  assert.ok(page.includes("cadApi.unlockProfile(picked, profile?.unlock_name ?? profile?.die ?? '', 'Unlocked with one press')"));
  assert.ok(page.includes("profile?.no_catalogue_config && <Alert severity=\"info\""));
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

test('the three second model poll wins over stale local or profile state', () => {
  assert.ok(api.includes('unlock_expires_at?: number | string | null'));
  assert.ok(page.includes('const polledUnlockExpiry = model?.profile?.unlock_expires_at;'));
  assert.ok(page.includes('profileUnlockExpiry(polledUnlockExpiry, profile?.unlock_expires_at'));
  assert.ok(page.includes('profileUnlockActive(unlockExpiry, unlockClock, list.can_edit && capable)'));
  assert.ok(page.includes('{unlockActive && <Chip'));
  assert.ok(page.includes('const locked = derived || (lockedNames.has(p.name) && !unlockActive);'));
});
