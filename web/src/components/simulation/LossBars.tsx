/** The loss card of the Electromagnetic page: where the watts go, and under it the losses over the period. */
import React from 'react';
import { Box } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';
import { emTileRows, tileTooltip, type EmMech, type EmTileSummary } from '../../lib/emResultTiles';
import { lossBars } from '../../lib/simPage';
import LossBarList from '../common/LossBarList';
import PlotCard from './PlotCard';

const tx = nsT('simulation');
const tc = nsT('controller');   // the tiles' own tooltips

interface Props { summary: EmTileSummary; rf?: number; k3dBasis?: '3-D' | '3-D link' | '3-D flux' | null; mech?: EmMech | null; dim?: boolean; off?: boolean; plotRef?: (el: HTMLElement | null) => void }

/** Where the watts go: the loss figures of the same tiles as bars, the largest first. */
const LossBars: React.FC<Props> = ({ summary, mech, k3dBasis, rf, dim, off, plotRef }) => {
  useTranslation(['simulation', 'controller']);
  const bars = lossBars(emTileRows(summary, { rf, k3dBasis, mech }).flat());
  if (!bars.length) return null;
  return (
    <PlotCard area="loss" title={tx('page.lossesW')} note="W" height={null} dim={dim} off={off}>
      <LossBarList bars={bars.map((b) => ({ key: b.key, label: tx(`page.loss.${b.key}`), tip: tileTooltip(b.tile, tc) ?? '', w: b.w, warn: b.tile.level === 'warn' }))} />
      {/* the losses over the period, drawn by the charts of the run */}
      <Box ref={plotRef} data-testid="sim-loss-curve" sx={{ height: 190, mt: 1.5, '&:empty': { display: 'none' } }} />
    </PlotCard>
  );
};
export default LossBars;
