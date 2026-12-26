/** The cards of the Electromagnetic page: one name, one short note, the picture (owner 2026-12-26). */
import React from 'react';
import { Box, Tooltip, Typography } from '@mui/material';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';
import { useRememberedView } from '../../lib/useRememberedView';

const tx = nsT('simulation');
export const CARD_SX = { bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, p: 1.75, minWidth: 0, boxSizing: 'border-box' } as const;

const PlotCard: React.FC<{ area: string; title: string; note?: string; tip?: string; height?: number | null; dim?: boolean; off?: boolean; children: React.ReactNode }> = ({ area, title, note, tip, height = 260, dim, off, children }) => (
  <Box data-testid={`sim-card-${area}`} sx={{ ...CARD_SX, gridArea: area, display: 'flex', flexDirection: 'column', alignItems: 'flex-start', ...(off ? { opacity: 0.35, pointerEvents: 'none' } : dim ? { opacity: 0.55 } : {}) }}>
    <Tooltip title={tip ?? ''} placement="top-start">
      <Box sx={{ display: 'inline-flex', alignItems: 'baseline', gap: 1, flexWrap: 'wrap', mb: 1, ...(tip ? { cursor: 'help' } : {}) }}>
        <Typography component="h3" sx={{ fontSize: 13.5, fontWeight: 700, color: 'var(--text-1)' }}>{title}</Typography>
        {note && <Typography component="span" sx={{ fontSize: 12, color: 'var(--text-3)' }}>{note}</Typography>}
      </Box>
    </Tooltip>
    {/* the picture fills the card: its row in the grid may be taller */}
    <Box sx={{ position: 'relative', width: '100%', flex: 1, ...(height ? { minHeight: height } : {}) }}>
      {height ? <Box sx={{ position: 'absolute', inset: 0 }}>{children}</Box> : children}
    </Box>
  </Box>
);

/** The charts an engineer opens now and then: folded, remembered, drawn only when open. */
export const MoreCharts: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  useTranslation('simulation');
  const [open, setOpen] = useRememberedView<boolean>('simulation.moreCharts', false, (raw) => (typeof raw === 'boolean' ? raw : null));
  return (
    <Box data-testid="sim-more-charts" sx={{ ...CARD_SX, gridArea: 'more', p: 0 }}>
      <Box component="button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        sx={{ width: '100%', display: 'flex', alignItems: 'center', gap: 0.75, px: 1.5, py: 1.25, minHeight: 40, border: 0, bgcolor: 'transparent', cursor: 'pointer', font: 'inherit', color: 'var(--text-1)' }}>
        <ChevronRightIcon sx={{ fontSize: 16, color: 'var(--text-3)', transform: open ? 'rotate(90deg)' : 'none' }} />
        <Typography component="span" sx={{ fontSize: 13, fontWeight: 700 }}>{tx('page.moreCharts')}</Typography>
      </Box>
      {open && (
        <Box sx={{ px: 1.75, pb: 3, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 440px), 1fr))', columnGap: 2, rowGap: 4.5 }}>
          {children}
        </Box>
      )}
    </Box>
  );
};

export default PlotCard;
