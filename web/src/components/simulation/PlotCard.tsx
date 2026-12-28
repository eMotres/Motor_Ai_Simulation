/** The cards of the Electromagnetic page: one name, one short note, the picture (owner 2026-12-26). */
import React from 'react';
import { Box, Tooltip, Typography } from '@mui/material';

export const CARD_SX = { bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, p: 1.75, minWidth: 0, boxSizing: 'border-box' } as const;

const PlotCard: React.FC<{ area: string; title: string; /** stands in the place of the title: the list the chart is chosen from */ head?: React.ReactNode; note?: string; tip?: string; height?: number | null; dim?: boolean; off?: boolean; children: React.ReactNode }> = ({ area, title, head, note, tip, height = 260, dim, off, children }) => (
  <Box data-testid={`sim-card-${area}`} sx={{ ...CARD_SX, gridArea: area, display: 'flex', flexDirection: 'column', alignItems: 'flex-start', ...(off ? { opacity: 0.35, pointerEvents: 'none' } : dim ? { opacity: 0.55 } : {}) }}>
    <Tooltip title={tip ?? ''} placement="top-start">
      <Box sx={{ display: 'inline-flex', alignItems: 'baseline', gap: 1, flexWrap: 'wrap', mb: 1, ...(tip ? { cursor: 'help' } : {}) }}>
        {head ?? <Typography component="h3" sx={{ fontSize: 13.5, fontWeight: 700, color: 'var(--text-1)' }}>{title}</Typography>}
        {note && <Typography component="span" sx={{ fontSize: 12, color: 'var(--text-3)' }}>{note}</Typography>}
      </Box>
    </Tooltip>
    {/* the picture fills the card: its row in the grid may be taller */}
    <Box sx={{ position: 'relative', width: '100%', flex: 1, ...(height ? { minHeight: height } : {}) }}>
      {height ? <Box sx={{ position: 'absolute', inset: 0 }}>{children}</Box> : children}
    </Box>
  </Box>
);

export default PlotCard;
