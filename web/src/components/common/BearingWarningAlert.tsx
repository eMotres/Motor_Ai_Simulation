import React from 'react';
import { Alert, Tooltip } from '@mui/material';
import { useTranslation } from 'react-i18next';

export type BearingWarning = {
  code?: string;
  missing_cards?: string[];
  card_names?: string[];
  bearing_node_off?: boolean;
};

/** Use the warning code, never the server's English message, for display. */
export function bearingWarning(warnings: unknown): BearingWarning | null {
  const list = Array.isArray(warnings) ? warnings : [warnings];
  return (list.find((item) => !!item && typeof item === 'object' &&
    (item.code === 'bearing_card_missing' || item.code === 'bearing_loss_unresolved')) ?? null) as BearingWarning | null;
}

export const BearingWarningAlert: React.FC<{ warnings?: unknown; compact?: boolean }> = ({ warnings, compact = false }) => {
  const { t } = useTranslation('common');
  const warning = bearingWarning(warnings);
  if (!warning) return null;
  const names = (warning.missing_cards?.length ? warning.missing_cards : warning.card_names ?? []).filter((name): name is string => typeof name === 'string' && !!name);
  const cards = names.length ? t('bearingWarning.cards', { cards: names.join(', ') }) : '';
  const title = t(`bearingWarning.${warning.code}`) + cards;
  const detail = t(warning.bearing_node_off ? 'bearingWarning.detailPathOff' : 'bearingWarning.detail');
  return <Tooltip title={detail} arrow>
    <Alert severity="warning" data-testid="bearing-loss-warning" sx={{ mb: 1, py: 0, minWidth: 0, maxWidth: '100%', overflowWrap: 'anywhere', '& .MuiAlert-message': { minWidth: 0, overflowWrap: 'anywhere' }, fontSize: compact ? 12 : 13 }}>{title}</Alert>
  </Tooltip>;
};

export default BearingWarningAlert;
