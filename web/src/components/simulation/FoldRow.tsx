/** One folded setting of the Electromagnetic page: its name, the value in force, and the controls when opened (owner 2026-12-26).
 *  A refusal inside a closed row is still shown under it: a red line never hides behind a chevron. */
import React from 'react';
import { Box, Typography } from '@mui/material';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import { useRememberedView } from '../../lib/useRememberedView';

const flag = (raw: unknown): boolean | null => (typeof raw === 'boolean' ? raw : null);

const FoldRow: React.FC<{ id: string; label: string; value: React.ReactNode; alert?: string | null; children: React.ReactNode }> = ({ id, label, value, alert, children }) => {
  const [open, setOpen] = useRememberedView<boolean>(`simulation.fold.${id}`, false, flag);
  return (
    <Box data-testid={`sim-fold-${id}`} sx={{ borderBottom: '1px solid var(--line-soft)', '&:last-child': { borderBottom: 0 } }}>
      <Box component="button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        sx={{ width: '100%', display: 'flex', alignItems: 'center', gap: 0.75, px: 1, py: 1, minHeight: 36, border: 0, bgcolor: 'transparent', cursor: 'pointer',
          textAlign: 'left', font: 'inherit', color: 'var(--text-1)', '&:hover': { bgcolor: 'var(--panel)' } }}>
        <ChevronRightIcon sx={{ fontSize: 16, color: 'var(--text-3)', transform: open ? 'rotate(90deg)' : 'none', transition: 'transform .12s' }} />
        <Typography component="span" sx={{ fontSize: 12.5, fontWeight: 600, flexShrink: 0 }}>{label}</Typography>
        <Typography component="span" sx={{ fontSize: 12, color: 'var(--text-3)', ml: 'auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{value}</Typography>
      </Box>
      {alert && <Typography sx={{ fontSize: 11.5, color: '#f87171', px: 1, pb: 1 }}>{alert}</Typography>}
      {open && <Box sx={{ px: 1, pb: 1.5, pt: 0.5, display: 'flex', flexDirection: 'column', gap: 1.25 }}>{children}</Box>}
    </Box>
  );
};

export default FoldRow;
