/** Where a run stands: waiting, running, failed, or finished and still about the part of today. */
import { Chip, Tooltip } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { isBusy } from './store';
import type { RunRow } from './types';

export default function StateChip({ run }: { run: Pick<RunRow, 'status' | 'outdated' | 'why' | 'revision' | 'phase' | 'position'> }) {
  const { t } = useTranslation('structural');
  if (run.status !== 'done') {
    const label = run.status === 'queued' && run.position ? t('state.queuedAt', { n: run.position }) : run.status === 'running' && run.phase ? t(`phase.${run.phase}`) : t(`state.${run.status}`);
    return <Chip size="small" label={label} color={isBusy(run.status) ? 'info' : 'error'} variant="outlined" data-testid="run-state" />;
  }
  return run.outdated
    ? <Tooltip title={t(`why.${run.why ?? 'changed'}`)}><Chip size="small" color="error" variant="outlined" label={run.revision ? t('state.outdatedBy', { revision: run.revision }) : t('state.outdated')} data-testid="run-state" /></Tooltip>
    : <Chip size="small" color="success" variant="outlined" label={t('state.upToDate')} data-testid="run-state" />;
}
