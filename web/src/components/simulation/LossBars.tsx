/** The loss card of the Electromagnetic page: where the watts go, and under it the losses over the period. */
import React from 'react';
import { Box, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';
import { emTileRows, tileTooltip, type EmMech, type EmTileSummary } from '../../lib/emResultTiles';
import { lossBars } from '../../lib/simPage';
import { Tip } from '../common/ResultTiles';
import PlotCard from './PlotCard';

const tx = nsT('simulation');
const tc = nsT('controller');   // the tiles' own tooltips

interface Props { summary: EmTileSummary; rf?: number; k3dBasis?: '3-D' | '3-D link' | '3-D flux' | null; mech?: EmMech | null; dim?: boolean; off?: boolean; plotRef?: (el: HTMLElement | null) => void }

/** Where the watts go: the loss figures of the same tiles as bars, the largest first. */
const LossBars: React.FC<Props> = ({ summary, mech, k3dBasis, rf, dim, off, plotRef }) => {
  useTranslation(['simulation', 'controller']);
  const bars = lossBars(emTileRows(summary, { rf, k3dBasis, mech }).flat());
  if (!bars.length) return null;
  const top = bars[0].w;
  return (
    <PlotCard area="loss" title={tx('page.lossesW')} note="W" height={null} dim={dim} off={off}>
      <Box sx={{ display: 'grid', gridTemplateColumns: 'auto 1fr', columnGap: 1.25, rowGap: 1.25, alignItems: 'center' }}>
        {bars.map((b) => (
          <React.Fragment key={b.key}>
            <Typography sx={{ fontSize: 12, color: 'var(--text-2)', textAlign: 'right' }}>{tx(`page.loss.${b.key}`)}</Typography>
            <Tip title={tileTooltip(b.tile, tc)}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
                <Box sx={{ height: 18, width: `calc((100% - 60px) * ${b.w / top})`, minWidth: 3, bgcolor: 'var(--brand)', borderRadius: '2px 4px 4px 2px' }} />
                <Typography sx={{ fontSize: 12, fontWeight: 700, color: b.tile.level === 'warn' ? 'warning.main' : 'var(--text-1)', whiteSpace: 'nowrap' }}>{b.w >= 100 ? b.w.toFixed(0) : b.w >= 0.1 ? b.w.toFixed(1) : b.w.toPrecision(1)}</Typography>
              </Box>
            </Tip>
          </React.Fragment>
        ))}
      </Box>
      {/* the losses over the period, drawn by the charts of the run */}
      <Box ref={plotRef} data-testid="sim-loss-curve" sx={{ height: 190, mt: 1.5, '&:empty': { display: 'none' } }} />
    </PlotCard>
  );
};
export default LossBars;
