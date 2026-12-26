// The one reset of the geometry (interface review 2026-12-26): it loads the open catalogue motor again as stored, and asks first.
//
// The icon it replaces stood in the header of every page, looked like "refresh" and emptied the geometry of the page without a question.
// With no catalogue motor open there is nothing to go back to, so the button is not shown.
import React, { useEffect, useState } from 'react';
import { Button, Snackbar, Tooltip } from '@mui/material';
import SettingsBackupRestoreIcon from '@mui/icons-material/SettingsBackupRestore';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';
import { activeDuty } from '../../lib/dutySettings';
import { applyDutyEverywhere } from '../../lib/dutyApply';
import { canWriteServer } from '../../lib/localAuth';
import { ConfirmDialog, type ConfirmState } from '../common/PromptDialogs';

const tx = nsT('geometry');
const EVENTS = ['sim-settings-restored', 'family-changed', 'motor:active-changed'];

const ResetToStored: React.FC = () => {
  useTranslation('geometry');
  const [motor, setMotor] = useState(() => activeDuty());
  useEffect(() => {
    const on = () => setMotor(activeDuty());
    EVENTS.forEach((ev) => window.addEventListener(ev, on));
    return () => EVENTS.forEach((ev) => window.removeEventListener(ev, on));
  }, []);
  const [ask, setAsk] = useState<ConfirmState | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  if (!motor) return null;
  const name = [motor.die, motor.config, motor.duty].filter(Boolean).join(' / ');

  const load = async () => {
    setBusy(true); setFailed(null);
    try {
      // The question above covered the unsaved work; a running job is still asked about by the load itself.
      const done = await applyDutyEverywhere(motor.die, motor.config, motor.duty, canWriteServer(), null, { released: true });
      if (!done.declined) window.dispatchEvent(new CustomEvent('family-changed'));
    } catch (e) { setFailed(e instanceof Error ? e.message : String(e)); }
    setBusy(false);
  };

  return <>
    <Tooltip title={tx('resetTip', { name })}>
      <span>
        <Button size="small" color="inherit" disabled={busy} data-testid="geometry-reset"
          startIcon={<SettingsBackupRestoreIcon sx={{ fontSize: 14 }} />} sx={{ fontSize: 11, py: 0.25, px: 1, minHeight: 24 }}
          onClick={() => setAsk({ title: tx('resetTitle'), body: tx('resetBody', { name }), confirmLabel: tx('resetYes'),
            cancelLabel: tx('resetNo'), onConfirm: () => { void load(); } })}>
          {tx('reset')}
        </Button>
      </span>
    </Tooltip>
    <ConfirmDialog state={ask} onClose={() => setAsk(null)} />
    <Snackbar open={!!failed} onClose={() => setFailed(null)} message={failed ? tx('resetFailed', { why: failed }) : ''} />
  </>;
};

export default ResetToStored;
