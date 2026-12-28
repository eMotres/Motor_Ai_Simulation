// The watts as bars, one line per part: the loss card of the Electromagnetic pages, 2-D and 3-D.
import React from 'react';
import { Box, Typography } from '@mui/material';
import { Tip } from './ResultTiles';

export interface LossBar {
  key: string; label: string; tip: string; warn?: boolean;
  /** null: not calculated, `text` stands in the place of the bar */
  w: number | null; text?: string;
  /** a second share of the same bar (AC of the copper), W, contained in `w` */
  more?: number;
  /** the same loss from another calculation, as a thin bar under the first, W */
  beside?: number | null;
}
const watts = (w: number): string => (w >= 100 ? w.toFixed(0) : w >= 0.1 ? w.toFixed(1) : w === 0 ? '0' : w.toPrecision(1));

const LossBarList: React.FC<{ bars: LossBar[] }> = ({ bars }) => {
  const top = Math.max(1e-9, ...bars.flatMap((b) => [b.w ?? 0, b.beside ?? 0])), wide = (w: number): string => `calc((100% - 60px) * ${w / top})`;
  return (
    <Box sx={{ display: 'grid', gridTemplateColumns: 'auto 1fr', columnGap: 1.25, rowGap: 1.25, alignItems: 'center' }}>
      {bars.map((b) => (
        <React.Fragment key={b.key}>
          <Typography sx={{ fontSize: 12, color: 'var(--text-2)', textAlign: 'right' }}>{b.label}</Typography>
          <Tip title={b.tip}>
            <Box data-loss={b.key} sx={{ minWidth: 0 }}>
              {b.w === null ? <Typography sx={{ fontSize: 12, fontStyle: 'italic', color: 'text.secondary' }}>{b.text}</Typography> : <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
                <Box sx={{ height: 18, width: wide(b.w), minWidth: b.w > 0 ? 3 : 0, bgcolor: 'var(--brand)', borderRadius: '2px 4px 4px 2px', overflow: 'hidden', display: 'flex', justifyContent: 'flex-end' }}>
                  {!!b.more && <Box data-testid="loss-more" sx={{ width: `${(100 * b.more) / Math.max(b.w, 1e-9)}%`, bgcolor: 'rgba(255,255,255,.45)' }} />}
                </Box>
                <Typography sx={{ fontSize: 12, fontWeight: 700, color: b.warn ? 'warning.main' : 'var(--text-1)', whiteSpace: 'nowrap' }}>{watts(b.w)}</Typography>
              </Box>}
              {typeof b.beside === 'number' && <Box data-testid="loss-beside" sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 0.25 }}>
                <Box sx={{ height: 5, width: wide(b.beside), minWidth: b.beside > 0 ? 3 : 0, bgcolor: 'text.disabled', borderRadius: '1px 2px 2px 1px' }} />
                <Typography sx={{ fontSize: 11, lineHeight: 1, color: 'text.secondary', whiteSpace: 'nowrap' }}>{watts(b.beside)}</Typography>
              </Box>}
            </Box>
          </Tip>
        </React.Fragment>
      ))}
    </Box>
  );
};
export default LossBarList;
