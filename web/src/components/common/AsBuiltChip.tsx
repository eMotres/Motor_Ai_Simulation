// "As built - read only" (config_as_built on the server): one small chip, the explanation in its tooltip (no caption line).
// The server sends ``as_built`` only for a built configuration: {since} for every reader, {since, by, reason} for an editor,
// {since: null, unknown: true} while the store cannot be read.  Absent / null = nothing is drawn.
import React from 'react';
import { Chip, Tooltip } from '@mui/material';
import { useTranslation } from 'react-i18next';

export interface AsBuilt { since?: string | null; by?: string; reason?: string; unknown?: boolean }

const day = (iso?: string | null) => (iso ? String(iso).slice(0, 10) : '');

const AsBuiltChip: React.FC<{ asBuilt?: AsBuilt | null; testId?: string }> = ({ asBuilt, testId = 'as-built-chip' }) => {
  const { t } = useTranslation('common');
  if (!asBuilt) return null;
  const tip = asBuilt.unknown ? t('asBuilt.unknown')
    : asBuilt.by || asBuilt.reason ? t('asBuilt.tipFull', { since: day(asBuilt.since), by: asBuilt.by ?? '', reason: asBuilt.reason ?? '' })
      : t('asBuilt.tip', { since: day(asBuilt.since) });
  return (
    <Tooltip title={tip}>
      <Chip size="small" color="success" variant="outlined" label={t('asBuilt.chip')} data-testid={testId}
        sx={{ height: 18, fontSize: 10.5, fontWeight: 700, '& .MuiChip-label': { px: 0.75 } }} />
    </Tooltip>
  );
};

export default AsBuiltChip;
